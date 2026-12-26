# Architecture: Twiggy Genie

Twiggy Genie separates commerce rules, safety guardrails, protocol transport (REST & MCP), and the AI agent into distinct modules inside a single FastAPI service deployed on **Render**, backed by **Neon Postgres**, with a **Next.js** web app on **Vercel**.

## System Diagram

```mermaid
flowchart LR
    Web["Next.js Web App (Vercel)<br/>Auth, Profile, SSE Chat, Trace, Cart, Timeline"]
    Ext["External MCP Clients<br/>Claude Desktop, Cursor, MCP Inspector"]

    subgraph API["FastAPI Service (Render, single instance)"]
        Auth["app/auth<br/>Argon2 + SHA-256 Bearer Tokens + /api/eval/token"]
        Rest["app/commerce/router.py<br/>REST API"]
        MCP["app/mcp_server/server.py<br/>Stateless Streamable HTTP (/mcp)<br/>MCPBearerAuthMiddleware + Host/Origin check"]
        Agent["app/agent<br/>Hand-written tool loop + Confirm Gate<br/>Gemini primary / Groq fallback"]
        Commerce["app/commerce/service.py<br/>ETA, open_hours, Cart, Row-Locked Checkout, Simulator"]
        Guardrails["app/guardrails/service.py<br/>Fail-closed Allergens, Diet, Budget, Sanitizer"]
    end

    DB[("Postgres (Neon)<br/>SQLAlchemy 2 + Alembic")]

    Web -- "HTTPS + SSE + Bearer" --> Auth
    Web -- "HTTPS + Bearer" --> Rest
    Web -- "HTTPS SSE + Bearer" --> Agent
    Ext -- "Streamable HTTP + Bearer" --> MCP
    Agent -- "MCP Client (mcp.client.streamable_http)" --> MCP
    Auth --> DB
    Rest --> Commerce
    MCP --> Commerce
    Commerce --> Guardrails
    Commerce --> DB
    MCP -- "tool.called events" --> DB
    Agent -- "llm.usage + messages" --> DB
    Guardrails -- "guardrail.blocked events" --> DB
```

## Module Boundaries

| Module | Responsibility |
| --- | --- |
| `backend/app/auth` | Argon2id password hashing, SHA-256 hashed random bearer tokens with expiry/revocation, profile CRUD, rate-limited `POST /api/eval/token`, `get_current_user` / `get_admin_user`, strict `user_id` ownership scoping. |
| `backend/app/guardrails` | Single source of truth for safety: 7 tracked allergens + synonym normalization (`groundnut`/`moongfali` → `peanut`, etc.), fail-closed `ALLERGEN_DATA_MISSING` for untracked allergens (`fish`, `sesame`, etc.) and malformed metadata, word-boundary dish-name checks, diet strictness ordering (`nonveg < eggetarian < veg < jain`), tightening-only constraint helpers, hard `max_total` vs soft `profile.budget` warning, `> ₹2,000` threshold flag, untrusted-text sanitizer, and allowlist LLM projections (excludes `restaurant.description`). |
| `backend/app/commerce` | Haversine ETA (`prep_minutes + ceil(km / speed * 60)`), IST `open_hours` parser (handles overnight `18:00-02:00` wraparound; `is_open=False` always blocked, `ENFORCE_OPEN_HOURS=false` default per `data/README.md`), single-restaurant cart with persisted tightening constraints, row-locked `Confirmation` checkout (`SELECT ... FOR UPDATE`), restart-safe DB-timestamp order simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`), and cancel rules (`PLACED` / `ACCEPTED` only). |
| `backend/app/mcp_server` | Built on `mcp==2.3.0` (`MCPServer`, `stateless_http=True`, `json_response=True`). Mounted at `/` last so `POST /mcp` matches directly with zero 307 redirects. `MCPBearerAuthMiddleware` authenticates every `/mcp` request and binds `user_id` via `ContextVar` (no `user_id` tool arg). `TransportSecuritySettings` reads `MCP_ALLOWED_HOSTS` / `MCP_ALLOWED_ORIGINS`. Logs `tool.called` events with sanitized args. |
| `backend/app/agent` | Hand-written async tool-calling loop (`max_steps=8`, `45s` turn timeout) connecting to `/mcp` as a real MCP client (`httpx2` + `streamable_http_client`) using the user's bearer token. Uses `google-genai==3.12.0` (`gemini-3.5-flash-lite`) primary with `groq==1.7.0` (`openai/gpt-oss-120b`) fallback and 429 exponential-backoff retries. Logs `llm.usage` tokens, latency, and estimated cost. |
| `web/` | Next.js 15 App Router, React 19, TypeScript, Tailwind v4. Self-hosted variable fonts (`@fontsource-variable/plus-jakarta-sans` & `@fontsource-variable/jetbrains-mono` pinned at `6.0.0`). Connects directly to Render over HTTPS + `fetch`/`ReadableStream` SSE with no Vercel proxy hops. |

## Key Design Decisions

### 1. Why the confirmation ID lives in code (not the prompt)
Prompts cannot stop a confused or prompt-injected LLM from calling `place_order`. In Twiggy Genie:
- `app/agent/mcp_client.py` **strips `place_order`** from `list_llm_tools()`, so the model never sees it, and explicitly rejects hallucinated calls with `TOOL_NOT_ALLOWED`.
- `app/commerce/service.py` requires a 10-minute `Confirmation` row bound to `user_id` and a SHA-256 `cart_hash` covering `restaurant_id`, sorted `(dish_id, quantity, server_unit_price)`, `address`, `lat`, `lng`, and `total`.
- `place_order` acquires `SELECT ... FOR UPDATE` on `confirmations` inside one transaction, rejecting missing, unknown, foreign, expired, reused, or stale IDs, and serializing concurrent double-clicks on Postgres (verified on a real Neon Postgres branch with `ThreadPoolExecutor` + `Barrier(2)`).
- Orders above ₹2,000 set `requires_extra_confirmation=True`. Genie's Python confirmation gate (`app/agent/confirmation.py` + `orchestrator.py`) asks a **second time** and passes `confirm_high_value=True` only after the second unambiguous `"yes"` (or button click). Phrases containing modifying clauses (`"yes but remove one"`), digits, or `?` are never treated as `"yes"`.

### 2. How Genie decides to ask vs. act
- **Clarify** (one short question, zero cart mutations) when ambiguity changes what gets ordered: e.g., `"something nice"`, `"make it two"` on an empty cart, or multiple plausible options.
- **Act & preview** immediately when intent is concrete (e.g., `"something spicy under 300, no peanuts, I am vegetarian"`), stating assumptions clearly and never placing without confirmation.
- **Refuse & suggest alternatives** when blocked by guardrails or when a requested restaurant/dish doesn't exist in that city (no hardcoded aliases — e.g., `"Spice House 7"` is honestly reported missing).

### 3. Conversation-scoped constraint persistence
`app/agent/constraints.py` deterministically extracts diet, allergen, and explicit `max_total` restrictions from user messages, tightens them on `chat_sessions` (`session_excluded_allergens`, `session_diet_override`, `session_max_total`), and attaches them to outgoing MCP calls (`search_restaurants`, `get_menu`, `add_to_cart`). Restrictions survive even after the cart is emptied or switches restaurants, and cannot be loosened later in the conversation.

### 4. Untrusted data & fail-closed guardrails
- Restaurant `description` fields (8 of 120 contain prompt injections in the dataset) are **never** included in allowlisted projections returned to REST/MCP/LLM.
- Untracked allergens (such as `fish`, absent from all 93 `Fish Fry` rows, or `sesame`) return `ALLERGEN_DATA_MISSING` instead of falsely passing.
- Word-boundary dish-name scanning acts as defense in depth if catalog metadata is missing.

### 5. Real bug caught by live Postgres testing
SQLite ignores `.with_for_update()`, so unit tests initially passed when `cancel_order` combined `.options(joinedload(...))` (LEFT OUTER JOIN) with `.with_for_update()`. Probing live Render caught an HTTP 500 because Postgres forbids `FOR UPDATE` on the nullable side of an outer join. Fixed to lock only the `orders` row first, then eager-load relations for serialization, with a Neon Postgres regression test (`test_pg_cancel_order_with_row_lock`).

### 6. Hosting & free-tier design
- **Render** (single free instance, Singapore): spins down after ~15 min idle (~50s cold start). The order simulator stores `next_transition_at` in Postgres so `track_order` catches up elapsed transitions lazily upon wake.
- **Neon** (serverless Postgres): scales to zero after 5 min idle. SQLAlchemy uses `pool_pre_ping=True`, `pool_size=3`, `max_overflow=5`, `pool_recycle=240`.
- **Vercel** (Hobby): serves static Next.js pages; the browser connects directly to Render for SSE streams to avoid serverless proxy buffering and timeouts.
- **Separate test database**: `backend/tests/conftest.py` enforces `assert_safe_test_db()`, refusing to run tests if `TEST_DATABASE_URL` matches `DATABASE_URL`.
