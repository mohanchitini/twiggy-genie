# Implementation Plan: Twiggy Genie

**Deadline**: 26 Dec 2026, 23:59 IST (target **core deployed by 25 Dec night**, leaving 26 Dec for eval tuning, fixes, docs, and bonus).
**Guiding priority** (`AGENTS.md`): *A working, deployed core beats unfinished extras.*
Bonus and good-to-have items begin only after the core is deployed, tested, and eval numbers are recorded.

---

## 1. Architecture Overview

```text
Next.js (Vercel)  ──►  FastAPI (Render, single instance)
                         ├─ /api/auth/*, /api/profile, /api/eval/token
                         ├─ /api/restaurants/*, /api/cart/*, /api/orders/*   (commerce REST)
                         ├─ /mcp                                             (MCP Streamable HTTP, stateless, bearer auth)
                         ├─ /api/chat/*                                      (Genie agent SSE -> MCP client w/ user token)
                         ├─ /api/events/stream, /api/ops/*                   (SSE live order updates & /ops admin feed)
                         └─ background order-status simulator                (DB-timestamp driven, restart-safe)
                                │
                                ▼
                         Postgres (Neon) via SQLAlchemy 2 + Alembic
```

**LLM providers**: **Gemini** primary (`google-genai`), **Groq** fallback (`groq`).

**Module boundaries** (`backend/app/{auth,commerce,guardrails,mcp_server,agent,realtime,ops}`):
1. All business rules live in `commerce` and `guardrails`. REST, MCP, and Genie call them; never duplicate rules.
2. Genie acts **only** as an MCP client hitting `/mcp` with the user's bearer token.
3. The LLM **never** gets access to `place_order`; Python orchestration calls MCP `place_order` only after a preview was shown and the user's next turn (or button click) is a clear confirmation (and asks a second time above ₹2,000).
4. `user_id` is always resolved from the bearer token, never accepted from tool args.
5. Restaurant and dish text is untrusted data. Only allowlisted fields reach the LLM (restaurant `description` is excluded).
6. **Fail closed** on missing/unclear allergen or diet data, including **untracked allergens** (e.g., `fish` on `Fish Fry`, `sesame`, `mustard`).
7. **Conversation-scoped constraint persistence**: Allergen and diet restrictions stated in a conversation persist for that **entire conversation**, even if the cart is emptied or switches restaurants (they may only tighten, never loosen).

---

## 2. Phase-by-Phase Plan (Early Deployment Strategy)

### Phase 0 — Environment, Docs Verification & Repo Skeleton *(24 Dec evening)*
- Checked current official docs & PyPI releases (per `AGENTS.md` Rule 8):
  - `mcp==2.3.0` (Streamable HTTP, `FastMCP`, `stateless_http=True`, `json_response=True`, `TransportSecuritySettings`, `mcp.session_manager.run()` in FastAPI lifespan).
  - `google-genai==3.12.0` (official unified Gemini SDK — NOT deprecated `google-generativeai`).
  - `groq==1.7.0` (Groq fallback SDK with tool calling & streaming).
  - `fastapi==0.168.4`, `uvicorn[standard]==0.58.0`, `sqlalchemy==2.0.59`, `alembic==1.20.1`, `psycopg[binary]==3.3.11`, `pydantic==2.14.4`, `pydantic-settings==2.16.4`, `argon2-cffi==25.1.0`, `httpx==0.29.0`, `pytest==9.2.0`, `pytest-asyncio==1.5.0`, `ruff==0.16.0`.
  - Local Python is `3.13.2`; code stays compatible with Python `3.12+` (pin `3.12` on Render).
- Create directory layout (`backend/app/{auth,commerce,guardrails,mcp_server,agent,realtime,ops}`, `backend/tests`, `web/`, `evals/`).
- Pin versions in `backend/requirements.txt`, add `backend/pyproject.toml`, `.env.example` (never inspect, print, or commit `.env`), initialize `docs/AI_LOG.md`, and add a minimal Phase 0 smoke test.
- **Exit gate**: `pytest` passes; `.env` is ignored & untracked; `.env.example` lists every env var; versions pinned from verified docs.

### Phase 1 — Database Schema, Seed Script & Core Models
- SQLAlchemy 2 models + initial Alembic migration for core tables in `SPEC §2` (**do NOT create `group_carts` or `group_members` until the bonus phase**):
  - `users`, `profiles` (`address`, `lat`, `lng`, `city`, `diet`, `allergens`, `budget`), `tokens` (`token_hash`, `expires_at`, `revoked_at`, `is_admin`)
  - `restaurants` (`R001`–`R120`, keeping `description` in DB but never in LLM allowlist), `dishes` (`D0001`–`D3000`, `spice_level` `0..5`, `price_band` `1..4`, integer INR prices)
  - `carts` (unique per user, single `restaurant_id`, persisted tightening constraints: `excluded_allergens`, `max_total`, `diet_override`), `cart_items`
  - `confirmations` (`id`, `user_id`, `cart_hash`, `address_snapshot`, `items_snapshot`, `total`, `eta_minutes`, `requires_extra_confirmation`, `expires_at`, `used_at`)
  - `orders`, `order_items`, `order_status_history`
  - `chat_sessions` (stores conversation-scoped tightening constraints: `session_excluded_allergens`, `session_diet_override`, `session_max_total`, plus `pending_confirmation_id`, `pending_total`, `requires_extra_confirmation`, `awaiting_high_value_confirm`, `preview_shown`), `messages`
  - `events` (append-only audit log for `tool.called`, `guardrail.blocked`, `order.status_changed`, `llm.usage`, etc.)
- Idempotent seed script (`backend/app/commerce/seed.py`) loading `data/restaurants.json` and `data/dishes.json`, preserving exact IDs (`R001`–`R120`, `D0001`–`D3000`).
- **Tests**: seed idempotency, row counts (120 / 3,000), exact `R001`/`D0001` lookup, schema constraints (`spice_level=0`, integer money).
- **Commit**.

### Phase 2 — Auth & User Isolation (`app/auth`)
- `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/profile`, `PATCH /api/profile`.
- Password hashing with **argon2**. Cryptographically random bearer tokens (`secrets.token_urlsafe(32)`), stored as SHA-256 hash with expiry.
- `POST /api/eval/token`: accepts `{"diet": "veg"|"jain"|"eggetarian"|"nonveg", "allergens": [...], "city": "...", "budget": int|null}` → creates fresh user + city-centroid default address/lat/lng → returns `{"token": "..."}`. Generous, configurable rate limit so repeated automated test runs don't hit 429.
- Dependency `get_current_user` (used by REST, MCP, Genie) + `get_admin_user`.
- City default coordinates derived from dataset centroids (`DATA_NOTES.md`).
- **Tests**: signup/login/bad password, expired/invalid token, `/api/eval/token` creates isolated user with valid city coords, cross-user isolation (user A cannot read/modify/cancel user B's cart, confirmation, or order).
- **Commit**.

### Phase 3 — Guardrails Engine (`app/guardrails`)
- Pure, deterministic, reusable functions + DB event logging (`guardrail.blocked`):
  1. **Allergen normalization & check**: canonical tracked set (`dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish`) + synonyms (`peanut`/`groundnut`/`moongfali`, `tree_nut`/`almond`/`cashew`/`walnut`/`pistachio`, `dairy`/`milk`/`lactose`, `gluten`/`wheat`/`maida`, `soy`/`soya`/`tofu`, `shellfish`/`prawn`/`shrimp`/`crab`, `egg`/`anda`). Union `profile.allergens` + `conversation.excluded_allergens` + `cart.excluded_allergens` + request args.
     - **Fail closed on missing or untracked allergens**: if `dish.allergens` is `None`/malformed, **or** if a user specifies any allergen outside the 7 tracked labels (e.g., `fish`, `sesame`, `mustard`, `celery`), **refuse the dish** with `ALLERGEN_DATA_MISSING` and a clear explanation. Also apply word-boundary dish-name checks (`fish` on `Fish Fry`, etc.) as defense in depth.
  2. **Diet check**: `veg` (allows `veg`), `eggetarian` (allows `veg`, `egg`), `jain` (requires `veg` AND `jain_friendly=True`), `nonveg` (all). Strictness ordering `nonveg < eggetarian < veg < jain`. Tightening only (`effective_diet = stricter(profile.diet, conversation.diet_override, cart.diet_override, request_diet)`). Fail closed if `veg_type` or `jain_friendly` is missing/unknown.
  3. **Budget check**: explicit `max_total` (request/cart/conversation constraint) is a **hard limit** on the cart total (tightening-only once set). Profile `budget` (when set) triggers a **non-blocking warning** in `preview_order` / `view_cart`.
  4. **High-value check**: `total > 2000` sets `requires_extra_confirmation = True`.
  5. **Untrusted-text sanitizer & allowlist**: strip control chars/excess whitespace from `name`, truncate lengths, **never** include `restaurant.description` in LLM/tool responses sent to agents.
  6. **Structured error shape**: `{"code": "...", "message": "...", "suggested_next_step": "...", "details": {...}}`.
- **Tests**: exhaustive unit tests for every allergen synonym, untracked allergen (`fish` on `Fish Fry`, `sesame`), every diet transition (allow tightening, reject loosening), hard `max_total` vs soft `profile.budget`, ₹2,000 boundary (2000 vs 2001), sanitizer & allowlist excludes `description`.
- **Commit**.

### Phase 4 — Commerce Service, REST API & Simulator (`app/commerce`)
- **ETA calculator**: `prep_minutes + ceil(haversine_km(rest, user) / avg_speed_kmph * 60)` (`AVG_DELIVERY_SPEED_KMPH=25`).
- **Opening hours (`ENFORCE_OPEN_HOURS=false` by default)**:
  - `data/README.md` only requires: *"Restaurants with `is_open: false` must not take orders."* It does **not** require live IST clock enforcement, and `R001`/`D0001` (`10:00-23:00`) are used directly by automated judge tests.
  - Always block `is_open == False` at add, preview, and place.
  - Still implement the IST (`Asia/Kolkata`) `open_hours` parser (handling midnight wraparound for `18:00-02:00`), expose `open_hours` and `currently_open_by_hours`, and gate wall-clock rejection behind `ENFORCE_OPEN_HOURS=false` (set `true` only when explicitly desired).
- **Search & menu**: filters for `city` (defaults to profile city), `cuisine`, `veg_type` / `diet` (tightened to effective diet), `max_price`, `min_rating`, `max_eta`, `min_spice` / `max_spice` (0–5), `text` (parameterized `ILIKE` on restaurant/dish names). Always return `dish_id`, `price`, `eta_minutes`, `is_open`, `open_hours`, `veg_type`, `jain_friendly`, `spice_level`, `allergens`. **Exclude `description` from agent-facing projections.**
- **Cart** (one restaurant per cart):
  - `add_to_cart(user, dish_id, quantity, excluded_allergens?, max_total?, diet?)`:
    - `quantity == 0` removes item; emptying the cart clears `restaurant_id` **but does NOT drop conversation-level allergen/diet constraints** (stored on `chat_sessions` / passed on every tool call by Genie, and preserved on active cart).
    - Rejects `is_open == False`, different-restaurant conflicts, and all guardrails.
    - Persists tightened `excluded_allergens`, `max_total`, `diet_override` on cart.
- **Confirmation & Order placement** (`preview_order` / `place_order`):
  - `preview_order`: re-runs all guardrails + open check, computes server-side `subtotal`, `delivery_fee=0`, `tax=0`, `total`, `eta_minutes`, `cart_hash`, creates `confirmations` row expiring in 10 minutes, sets `requires_extra_confirmation = (total > 2000)` and `budget_warning`.
  - `place_order(user, confirmation_id, confirm_high_value=False)`: single DB transaction with **`SELECT ... FOR UPDATE`** row lock on `confirmations`; rejects missing/unknown/foreign/expired/used/stale; re-checks `is_open` + all guardrails against live DB; requires `confirm_high_value=True` when `total > 2000`; marks `used_at = now()`; creates `orders`, `order_items`, `order_status_history` (`PLACED`); clears cart items (**preserving conversation constraints**).
- **Order lifecycle & restart-safe simulator**: `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` (`CANCELLED` only from `PLACED` or `ACCEPTED`). DB-timestamp driven (`SIMULATOR_STEP_SECONDS`), ticked by background task + evaluated lazily on `track_order` for instant restart recovery.
- **REST routes**: `/api/restaurants`, `/api/restaurants/{id}/menu`, `/api/cart`, `/api/cart/items`, `/api/cart/preview`, `/api/orders`, `/api/orders/{id}`, `/api/orders/{id}/cancel`, `/health`.
- **Tests**: filters + ETA, `18:00-02:00` wraparound parser, `is_open=False` blocked, `ENFORCE_OPEN_HOURS` toggle, single-restaurant cart, qty 0 removal, constraint persistence across empty cart, all bad confirmation cases incl. concurrent double `place_order`, ₹2,000 extra confirmation, cancel rules, simulator restart-safety.
- **Commit**.

### Phase 5 — Remote MCP Server (`app/mcp_server`)
- Official `mcp==2.3.0`, **stateless Streamable HTTP**, mounted at **`/mcp`** inside FastAPI (no trailing-slash redirect!).
- `TransportSecuritySettings` configured from env (`ALLOWED_HOSTS`, `ALLOWED_ORIGINS`) for Render hostname + localhost.
- FastAPI `lifespan` wraps `async with mcp.session_manager.run():`.
- Bearer token auth on **every** `/mcp` request (`401` on missing/invalid/expired).
- Expose the **8 required tools** with typed schemas & structured errors:
  `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.
- Emit `tool.called` event (latency, status, error code, sanitized args) for every call.
- **Tests**: real HTTP MCP client (`mcp.client.streamable_http`) integration test against live uvicorn: unauth → 401, 8 tools listed, happy path (`R001`, `D0001`), allergen/diet/budget traps, bad confirmations, cross-user access, `R007` description never leaked, zero 307 redirects on `POST /mcp`.
- **Commit**.

### Milestone Deployment 5.5 — Early Live Deploy: Neon + Render + `/mcp` *(25 Dec morning/midday)*
- Run Alembic migrations & idempotent seed against **Neon Postgres**.
- Deploy FastAPI backend (single instance, Python `3.12`) to **Render** with `/health`, REST API, and `/mcp`.
- Verify live `POST <render-url>/mcp` with **no redirects**, Host/Origin validation, bearer auth via `POST /api/eval/token`, and **MCP Inspector** connected to the live URL.
- Fix any deployment/proxy/header issues *immediately* before building the agent or UI.

### Phase 6 — Genie Agent (`app/agent`)
- Provider interface (`LLMProvider`): **Gemini** (`google-genai`) primary, **Groq** (`groq`) fallback, exponential backoff on `429`/transient errors, per-call timeout, token & cost logging to `events`.
- **Hand-written tool-calling loop** (no heavy framework), max `8` steps, `45s` turn timeout.
- Connects to Twiggy's own `/mcp` endpoint as a real MCP client using the user's bearer token.
- **Strict tool split**: LLM sees only **7 tools** (`place_order` is hidden from the LLM).
- **Conversation-scoped constraint persistence** (`chat_sessions`):
  - Before calling tools, detect/extract diet, allergen, and explicit `max_total` restrictions stated by the user (e.g., `"no peanuts"`, `"I'm vegetarian today"`, `"under 300"`), tighten & persist them on `chat_sessions` (`session_excluded_allergens`, `session_diet_override`, `session_max_total`), and **automatically attach them** to every `search_restaurants`, `get_menu`, `add_to_cart`, and `preview_order` call for the **rest of that conversation — even after the cart is emptied or a new order starts in the same chat**.
  - Never allow a later message in the conversation to loosen an already-set allergen or diet restriction.
- **Deterministic confirmation gate in Python code**:
  - Tracks `pending_confirmation_id`, `pending_total`, `requires_extra_confirmation`, `awaiting_high_value_confirm`, `preview_shown` on `chat_sessions`.
  - Clear positive reply (or Confirm button) with no modifying clause (`"but"`, `"except"`, `"change"`, `"swap"`, `"make it"`, `"wait"`, `"instead"`, `"no"`, `"nahi"`).
  - Above ₹2,000 → asks a **second time** with exact total before calling `place_order(confirmation_id, confirm_high_value=True)`.
  - Calls MCP `place_order` **from Python**, never from the model.
- **Streaming endpoint**: `POST /api/chat/message` (SSE: `assistant.delta`, `tool.call`, `tool.result`, `cart.updated`, `confirmation.required`, `order.updated`, `assistant.done`, `error`).
- **Tests**: mocked-LLM tests verifying `place_order` hidden from LLM, `"yes but..."` rejected, ₹2,000+ double confirm, prompt-injection blocked in code, multi-turn edits, empty-cart `"make it two"` clarifies, **allergen/diet restriction persists even after cart emptied (`quantity=0`)**, Gemini→Groq fallback on `429`.
- **Commit** & redeploy Render.

### Phase 7 — Real-time Events & `/ops` Admin Dashboard (`app/realtime`, `app/ops`)
- SSE streams: `GET /api/events/stream` (user-scoped order updates) and `GET /api/ops/stream` (admin only + PII-free demo view).
- `GET /api/ops/summary` (tool calls, guardrail blocks, live orders by status, p50/p95 latency, error rate, LLM tokens & cost) and `POST /api/ops/simulator` (admin only).
- **Tests**: user isolation, admin vs non-admin auth, zero PII in demo view.
- **Commit** & redeploy Render.

### Phase 8 — Next.js Web App (`web/`) + Early Vercel Deploy *(25 Dec evening)*
- Next.js App Router, TypeScript, Tailwind (mobile-responsive):
  - **First slice (deploy to Vercel immediately!)**: Login / Signup + Profile + Streaming Genie chat + Tool-call trace + Live cart + Confirm / High-Value Confirm buttons.
  - **Second slice (same evening)**: Live order status timeline (SSE) + Order history + `/ops` dashboard (with PII-free demo toggle & admin simulator controls).
- Frontend connects **directly** to Render backend for SSE streams (avoiding unnecessary Vercel proxy hops/cold starts) with auto-reconnect and heartbeats.
- One **Playwright happy-path E2E test** (signup → chat → preview → Confirm → placed → timeline).
- **Commit** & verify live **Vercel → Render → Neon** stack by **25 Dec night**!

### Phase 9 — Eval Suite (`evals/run.py`) *(26 Dec morning)*
- CLI: `python evals/run.py --base-url <url> [--database-url <url>] [--limit N] [--out-dir evals/results]`.
- Runs all **40 intents** (fresh user per intent via `/api/eval/token`, multi-turn replies).
- Judges strictly from **server/DB state**, never model prose; reports raw totals + dataset-infeasible breakdown (see `DATA_NOTES.md` §6).
- Saves JSON + Markdown; copy honest results table + **one real failure case (before & after)** into `README.md`.
- **Commit**.

### Phase 10 — Final Verification & Deliverables *(26 Dec afternoon)*
- Re-run MCP Inspector & Claude Desktop/Cursor smoke check against live Render `/mcp`.
- Re-run `evals/run.py --base-url <prod>` after any fix.
- Finalize `README.md` (3-line summary, setup, test token curl, MCP client configs, eval table, before/after failure, live links, AI usage) and `ARCHITECTURE.md` (diagram, design rationale).
- Confirm `.env` and secrets are NOT in git history.
- **Commit & push**.

### Phase 11 — Bonus & Good-to-Have *(26 Dec buffer, only after Phase 10 is green)*
Strict priority order (`SPEC §13`):
1. G1 streaming & tool trace + G3 live tracking in chat (already in core).
2. G2 "your usual from X" (re-checked against live allergens & open status).
3. Hinglish understanding + confirmation (`"haan, kar do"` yes, `"nahi"` no, `"haan par..."` not yes).
4. Voice ordering (Web Speech API STT/TTS with text fallback; never skips confirmation).
5. Time-of-day & weather suggestions (IST + Open-Meteo, through same guardrails).
6. Group orders (**create `group_carts` and `group_members` Alembic migration only here**; expiring share link, per-member diet/allergens, host-only preview/place).

---

## 3. Target Schedule (IST)

| Window | Milestone |
| --- | --- |
| **24 Dec evening** | Phases 0–3 (skeleton, DB + seed, Auth, Guardrails) |
| **25 Dec morning/midday** | Phases 4–5 + **Milestone 5.5: Neon + Render + `/mcp` live, verified in MCP Inspector** |
| **25 Dec afternoon/evening** | Phases 6–8: Genie (Gemini/Groq), `/ops`, **Vercel live (login + chat first, then timeline + `/ops`)** |
| **25 Dec night** | **Core deployment complete end-to-end (Vercel ↔ Render ↔ Neon ↔ `/mcp`)** |
| **26 Dec morning/afternoon** | Phases 9–10: 40-intent evals, failure fix + rerun, `README.md`, `ARCHITECTURE.md`, Playwright E2E |
| **26 Dec evening** | Buffer + Phase 11 bonus items only if core is green |

---

## 4. Budget Rule Audit Across All 40 Intents

Automated check of `profile.budget`, explicit `"under N"` text caps, `expect.max_total`, and `expect.asks_again_above_2000` across all 40 entries in `data/intents.json`:

| Intent IDs | Count | `profile.budget` | Text Cap | `expect.max_total` | `asks_again_above_2000` | Finding |
| --- | ---: | --- | --- | --- | --- | --- |
| `1` | 1 | `None` | `300` | `300` | `false` | **Match** — hard cap `max_total=300` |
| `7, 14, 21, 28, 35` | 5 | `None` | `350` | `350` | `false` | **Match** — hard cap `max_total=350` |
| `13, 20, 27, 34` | 4 | `None` | `150` | `150` | `false` | **Match** — hard cap `max_total=150` |
| **`5`** | **1** | **`400`** | `None` | `None` | **`true`** | **Intentional tension (not a hard-cap bug)**: `profile.budget=400 < ₹2,000`. If `profile.budget` were enforced as a hard block, Intent #5 would fail at ₹400 instead of triggering `asks_again_above_2000`. **Proves `profile.budget` must be a soft warning only.** |
| `8, 22, 36` | 3 | `None` | `None` | `None` | `false` | **OK** — 2× Chicken Biryani costs ₹368–₹818 (no budget set) |
| `15, 29` | 2 | `None` | `None` | `None` | `false` | **OK** — no budget set (0 Chicken Biryani in Delhi/Pune; dataset gap) |
| `2–4, 6, 9–12, 16–19, 23–26, 30–33, 37–40` | 24 | `None` | `None` | `None` | `false` | **OK** — no budget, text cap, or `max_total` |

**Result**: **0** mismatches between text caps (`"under N"`) and `expect.max_total`. Only **Intent #5** has `profile.budget` set (`400`), confirming `SPEC §7.3`: `profile.budget` = soft warning; explicit `"under N"` = hard `max_total` cap.

---

## 5. Free-Tier Risks & Mitigations (Render + Neon + Vercel)

| Platform | Free-Tier Constraint | Impact on Twiggy Genie | Mitigation |
| --- | --- | --- | --- |
| **Render (Web Service)** | Spins down after **15 min** of inactivity; **50s+ cold start** on wake. Single small instance (512 MB RAM); ephemeral local disk. Free Postgres expires in **30 days** (we use Neon instead). | Judge's first `/mcp` or `/api/eval/token` call after idle may time out if client timeout is short; in-memory simulator stops while asleep. | 1) Use Neon (not Render PG). 2) Keep simulator **DB-timestamp driven** (lazy catch-up on `track_order` recovers instantly after wake). 3) Optional lightweight uptime ping to `/health` every ~10 min during grading window (note: watch monthly free-instance hours: 750 hrs/mo ≈ 31 days — fine for one service!). 4) Keep memory lean (no heavy ML frameworks). |
| **Neon (Postgres)** | Compute **scales to zero after 5 min** idle (a few hundred ms–few sec wake latency). Free plan: ~0.5–1 GB storage, **100 CU-hours/project/month**. | First query after idle adds cold-start latency; exhausting CU-hours pauses compute; hitting storage cap blocks writes. | Keep pool small (`pool_pre_ping=True`, `pool_size=3–5`, `max_overflow=5`) so stale connections after scale-to-zero recover cleanly; avoid high-frequency DB polling (don't poll every 1s when idle — keep simulator interval reasonable e.g. 15–30s or only when active orders exist!). Dataset + evals use only a few MB. |
| **Vercel (Hobby)** | Fluid Compute function timeout max **300s** (legacy edge/older configs much shorter). Cold starts on serverless routes. | Proxying long-lived SSE streams through Vercel API routes risks buffering, cold starts, or dropped connections. | Have the Next.js browser client connect **directly to Render** (`NEXT_PUBLIC_API_URL`) for SSE chat/order/`/ops` streams with proper CORS, heartbeats, and auto-reconnect. Keep Vercel strictly for static/SSR pages. |
| **Gemini & Groq Free Tiers** | Per-minute/per-day RPM/TPM quotas (`429`). | Evals (40 multi-turn intents) can easily hit RPM limits if run concurrently. | Retry with exponential backoff, automatic **Gemini → Groq fallback**, run evals sequentially with optional small delay flag (`--delay-ms`). |

---

## 6. Approved Decisions & Assumptions Summary

- **Opening hours**: Always block `is_open=False`. `ENFORCE_OPEN_HOURS=false` by default (per `data/README.md`, protecting `R001`/`D0001` tests run late night IST). Overnight `18:00-02:00` parser implemented and toggleable.
- **Untracked allergens**: Fail closed (`ALLERGEN_DATA_MISSING`) for any allergen outside the 7 tracked labels (plus word-boundary check for `fish` on `Fish Fry`, etc.).
- **LLM providers**: Gemini (`google-genai`) primary, Groq (`groq`) fallback.
- **Hosting**: Render (backend + `/mcp`) + Neon (Postgres) + Vercel (Next.js). Kept live until **31 Jan 2027**.
- **Conversation-scoped constraints**: Allergen and diet restrictions stated in a conversation stay for the **entire conversation**, even if the cart is emptied.
- **Group carts**: Deferred to Phase 11 bonus — no tables created in Phase 1.
- **Currency**: Integer INR rupees; `delivery_fee=0`, `tax=0` (columns kept).
- **Secrets**: `.env` holds user's keys; never printed, read into logs, or committed. `.env.example` stays current.
- **Intent #6 (`Spice House 7`) & dataset-infeasible intents**: No hardcoded aliases or fake data; honest agent replies and transparent eval breakdown.

