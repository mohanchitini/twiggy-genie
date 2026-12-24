# Implementation Plan: Twiggy Genie

**Deadline**: 26 Dec 2026, 23:59 IST (~55 hours from 24 Dec 2026, 16:50 IST).
**Guiding priority** (`AGENTS.md`): *A working, deployed core beats unfinished extras.*
Bonus and good-to-have items begin only after the core is deployed, tested, and eval numbers are recorded.

---

## 1. Architecture Overview

```text
Next.js (Vercel)  ──►  FastAPI (single backend service)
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

**Module boundaries** (`backend/app/{auth,commerce,guardrails,mcp_server,agent,realtime,ops}`):
1. All business rules live in `commerce` and `guardrails`. REST, MCP, and Genie call them; never duplicate rules.
2. Genie acts **only** as an MCP client hitting `/mcp` with the user's bearer token.
3. The LLM **never** gets access to `place_order`; Python orchestration calls MCP `place_order` only after a preview was shown and the user's next turn (or button click) is a clear confirmation (and asks a second time above ₹2,000).
4. `user_id` is always resolved from the bearer token, never accepted from tool args.
5. Restaurant and dish text is untrusted data. Only allowlisted fields reach the LLM (restaurant `description` is excluded).
6. Fail closed on missing/unclear allergen or diet data.

---

## 2. Phase-by-Phase Plan

### Phase 0 — Environment, Docs Verification & Repo Skeleton *(~1.5 hrs)*
- Check current official docs (per `AGENTS.md` Rule 8) before writing SDK code:
  - Official MCP Python SDK (`mcp`) — Streamable HTTP, `FastMCP` / low-level server, stateless mode, FastAPI mount without redirects, `TransportSecuritySettings` (Host/Origin validation), lifespan management.
  - FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, `argon2-cffi` / `pwdlib`, `httpx`.
  - Chosen LLM provider SDK (confirm choice below).
- Create directory layout (`backend/app/{auth,commerce,guardrails,mcp_server,agent,realtime,ops}`, `backend/tests`, `web/`, `evals/`).
- Pin versions in `backend/requirements.txt` (or `pyproject.toml`), configure `ruff`/`pytest`, add `.env.example` (no secrets in git), initialize `docs/AI_LOG.md`.
- **Exit gate**: `pytest` runs cleanly; `.env.example` lists every planned env var; versions pinned from verified docs.

### Phase 1 — Database Schema, Seed Script & Core Models *(~3 hrs)*
- SQLAlchemy 2 models + initial Alembic migration for all tables in `SPEC §2`:
  - `users`, `profiles` (`address`, `lat`, `lng`, `city`, `diet`, `allergens`, `budget`), `tokens` (`token_hash`, `expires_at`, `revoked_at`, `is_admin`)
  - `restaurants` (`R001`–`R120`, keeping `description` in DB but never in LLM allowlist), `dishes` (`D0001`–`D3000`, `spice_level` `0..5`, `price_band` `1..4`, integer INR prices)
  - `carts` (unique per user, single `restaurant_id`, persisted tightening constraints: `excluded_allergens`, `max_total`, `diet_override`), `cart_items`
  - `confirmations` (`id`, `user_id`, `cart_hash`, `address_snapshot`, `items_snapshot`, `total`, `eta_minutes`, `requires_extra_confirmation`, `expires_at`, `used_at`)
  - `orders`, `order_items`, `order_status_history`
  - `chat_sessions`, `messages` (including structured `pending_confirmation_id`, `high_value_confirmed`)
  - `events` (append-only audit log for `tool.called`, `guardrail.blocked`, `order.status_changed`, `llm.usage`, etc.)
  - Reserve `group_carts`, `group_members` in migration or keep schema-ready for bonus (lightweight tables; no UI/logic until bonus phase).
- Idempotent seed script (`backend/app/commerce/seed.py`) loading `data/restaurants.json` and `data/dishes.json`, preserving exact IDs (`R001`–`R120`, `D0001`–`D3000`).
- **Tests**: seed idempotency, row counts (120 / 3,000), exact `R001`/`D0001` lookup, schema constraints (`spice_level=0`, integer money).
- **Commit** after passing tests.

### Phase 2 — Auth & User Isolation (`app/auth`) *(~2.5 hrs)*
- `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/profile`, `PATCH /api/profile`.
- Password hashing with **argon2**. Cryptographically random bearer tokens (`secrets.token_urlsafe(32)`), stored as SHA-256 hash with expiry.
- `POST /api/eval/token`: accepts `{"diet": "veg"|"jain"|"eggetarian"|"nonveg", "allergens": [...], "city": "...", "budget": int|null}` → creates fresh user + city-centroid default address/lat/lng → returns `{"token": "..."}`. Generous, configurable rate limit (e.g., high burst per IP) so repeated automated test runs don't hit 429.
- Dependency `get_current_user` (used by REST, MCP, Genie) + `get_admin_user`.
- City default coordinates derived from actual dataset centroids (documented in `DATA_NOTES.md`).
- **Tests**: signup/login/bad password, expired/invalid token, `/api/eval/token` creates isolated user with valid city coords, cross-user isolation (user A cannot read/modify/cancel user B's cart, confirmation, or order).
- **Commit**.

### Phase 3 — Guardrails Engine (`app/guardrails`) *(~3 hrs)*
- Pure, deterministic, reusable functions + DB event logging (`guardrail.blocked`):
  1. **Allergen normalization & check**: canonical set + synonyms (`peanut`/`groundnut`/`moongfali`, `tree_nut`/`almond`/`cashew`/`walnut`/`pistachio`, `dairy`/`milk`/`lactose`, `gluten`/`wheat`/`maida`, `soy`/`soya`/`tofu`, `shellfish`/`prawn`/`shrimp`/`crab`, `egg`/`anda`). Union profile allergens + cart/session `excluded_allergens`.
     - **Fail closed**: if `dish.allergens` is `None`/malformed, or if a user specifies an allergen **not tracked** by the dataset (e.g., `sesame`, `mustard`, `fish` — remember `Fish Fry` has `allergens: []`!), refuse the dish with a structured error (`ALLERGEN_DATA_MISSING` / `ALLERGEN_BLOCKED`). Secondary word-boundary check on dish name for obvious mismatches (`fish` in `Fish Fry`, `peanut` in `Peanut Chikki`, etc.).
  2. **Diet check**: `veg` (allows `veg`), `eggetarian` (allows `veg`, `egg`), `jain` (requires `veg` AND `jain_friendly=True`), `nonveg` (all). Strictness ordering `nonveg < eggetarian < veg < jain`. Tightening only (`effective_diet = stricter(profile.diet, cart.diet_override, request_diet)`). Fail closed if `veg_type` or `jain_friendly` is missing/unknown.
  3. **Budget check**: explicit `max_total` (request/cart constraint) is a **hard limit** on the cart total (also tightening-only once set on cart). Profile `budget` (when set) triggers a **non-blocking warning** in `preview_order` / `view_cart` (never blocks high-value flows like Intent #5).
  4. **High-value check**: `total > 2000` sets `requires_extra_confirmation = True`.
  5. **Untrusted-text sanitizer & allowlist**: strip control chars/excess whitespace from `name`, truncate lengths, **never** include `restaurant.description` in LLM/tool responses sent to agents.
  6. **Structured error shape**: `{"code": "...", "message": "...", "suggested_next_step": "...", "details": {...}}`.
- **Tests**: exhaustive unit tests for every allergen synonym, untracked allergen (`fish` on `Fish Fry`, `sesame`), every diet transition (allow tightening, reject loosening), hard `max_total` vs soft `profile.budget`, ₹2,000 boundary (2000 vs 2001), sanitizer & allowlist excludes `description`.
- **Commit**.

### Phase 4 — Commerce Service, REST API & Simulator (`app/commerce`) *(~4 hrs)*
- **ETA calculator**: `prep_minutes + ceil(haversine_km(rest, user) / avg_speed_kmph * 60)` (speed configurable via `AVG_DELIVERY_SPEED_KMPH`, default `25`).
- **Open-hours checker**: always block `is_open == False`; implement IST (`Asia/Kolkata`) `open_hours` parser handling midnight wraparound (`18:00-02:00`), gated by `ENFORCE_OPEN_HOURS` (see §4 Open Questions).
- **Search & menu**: filters for `city` (default to user profile city if omitted, or allow explicit override), `cuisine`, `veg_type` / `diet` (default tightened to profile), `max_price`, `min_rating`, `max_eta`, `min_spice` / `max_spice` (0–5), `text` (safe parameterized `ILIKE` on restaurant/dish names). Always return `dish_id`, `price`, `eta_minutes`, `is_open`, `veg_type`, `jain_friendly`, `spice_level`, `allergens`. **Exclude `description` from agent-facing projections.**
- **Cart** (one restaurant per cart):
  - `add_to_cart(user, dish_id, quantity, excluded_allergens?, max_total?, diet?)`:
    - `quantity == 0` removes item (delete empty cart or reset restaurant/constraints carefully — note: keep tightening constraints on active cart unless user explicitly clears cart? Actually clearing/emptying cart resets restaurant_id; decide constraint persistence clearly on `clear_cart` vs item swap — preserve constraints when swapping items within an order!).
    - Rejects closed restaurants, different-restaurant conflicts (structured error suggesting clear/replace or stay), guardrails (allergen, diet, hard `max_total` after recomputed total).
    - Persists tightened `excluded_allergens`, `max_total`, `diet_override` on cart.
- **Confirmation & Order placement** (`preview_order` / `place_order`):
  - `preview_order`: re-runs all guardrails + open check, computes server-side `subtotal`, `delivery_fee=0`, `tax=0`, `total`, `eta_minutes`, `cart_hash = sha256(canonical(user_id, restaurant_id, sorted items w/ server prices, address, lat, lng, total))`, creates `confirmations` row expiring in 10 minutes, sets `requires_extra_confirmation = (total > 2000)` and `budget_warning = (profile.budget is not None and total > profile.budget)`.
  - `place_order(user, confirmation_id, confirm_high_value=False)`:
    - Single DB transaction with **`SELECT ... FOR UPDATE`** row lock on `confirmations` (guarantees no double-order race!).
    - Rejects missing, unknown, foreign (`conf.user_id != user.id`), expired (`now > expires_at`), already-used (`used_at IS NOT NULL`), or stale (`current_cart_hash != conf.cart_hash`).
    - Re-checks closed restaurant + all guardrails against live DB dish/profile data.
    - Rejects `total > 2000` unless `confirm_high_value is True`.
    - Marks `used_at = now()`, inserts `orders`, `order_items` (price snapshots), `order_status_history` (`PLACED`), clears cart, emits `order.placed` event.
- **Order lifecycle & restart-safe simulator**:
  - `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` (and `CANCELLED` only from `PLACED` or `ACCEPTED`).
  - Status timestamps computed/stored in DB using configurable `SIMULATOR_STEP_SECONDS` (e.g., 15–30s default). Background loop inside FastAPI lifespan ticks due orders; `track_order` also evaluates due transitions lazily so restart recovery is immediate and deterministic.
- **REST routes**: `/api/restaurants`, `/api/restaurants/{id}/menu`, `/api/cart`, `/api/cart/items`, `/api/cart/preview`, `/api/orders`, `/api/orders/{id}`, `/api/orders/{id}/cancel`.
- **Tests**: search filters + ETA math, `18:00-02:00` wraparound parser, closed restaurant blocked at add/preview/place, single-restaurant cart, quantity 0 removal, tightening-only constraint persistence, **every bad confirmation case** (missing, unknown, expired, used, foreign, cart modified after preview, address changed after preview, price changed after preview, concurrent double `place_order` race test), ₹2,000 extra confirmation, cancel allowed in `PLACED`/`ACCEPTED` and blocked in `PREPARING`/`OUT_FOR_DELIVERY`/`DELIVERED`, simulator progression & restart-safety.
- **Commit**.

### Phase 5 — Remote MCP Server (`app/mcp_server`) *(~3.5 hrs)*
- Built with official **MCP Python SDK**, **stateless Streamable HTTP**, mounted at **`/mcp`** inside FastAPI (no trailing-slash redirect!).
- Verify and configure `TransportSecuritySettings` / Host & Origin allowlists for deployed hostname + localhost, and wire the session manager into FastAPI's `lifespan`.
- Bearer token auth middleware/context extracting `user_id` from token on **every** `/mcp` request (returns `401` on missing/invalid/expired token).
- Expose the **8 required tools** with typed Pydantic input/output schemas, clear descriptions, and structured errors (`{ok: false, error: {code, message, suggested_next_step}}`):
  1. `search_restaurants`
  2. `get_menu`
  3. `add_to_cart` (supports qty update, `quantity=0` removal, tightening constraints)
  4. `view_cart`
  5. `preview_order`
  6. `place_order` (`confirmation_id`, `confirm_high_value: bool = False`)
  7. `track_order`
  8. `cancel_order`
- Emit `tool.called` event (latency, status, error code, sanitized args — no secrets/tokens) for every call so `/ops` shows live activity.
- **Tests**:
  - Real HTTP MCP client integration test (`mcp.client.streamable_http`) against a live uvicorn instance: unauth → 401, list all 8 tools, happy-path end-to-end (`R001`, `D0001`), allergen trap, diet trap, hard budget trap, `place_order` without/stale/reused confirmation, cross-user `track_order`/`cancel_order`, `R007` description not leaked in tool output.
  - Verify `POST /mcp` works with zero 307 redirects.
  - Verify in MCP Inspector before moving on (document config for Claude Desktop/Cursor too).
- **Commit**.

### Phase 6 — Genie Agent (`app/agent`) *(~4.5 hrs)*
- Provider interface (`LLMProvider`) with concrete adapters (e.g., Gemini + Groq/OpenRouter fallback — confirm in §4 Open Questions), retry with exponential backoff on `429`/transient errors, per-call timeout, token & estimated-cost accounting logged to `events`.
- **Hand-written tool-calling loop** (no heavy framework), max steps (e.g. `8`), total turn timeout (e.g. `45s`).
- Connects to Twiggy's own `/mcp` endpoint using the official MCP client SDK and the user's bearer token.
- **Strict tool split**:
  - LLM sees only **7 tools**: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `track_order`, `cancel_order`.
  - LLM **cannot** see or invoke `place_order`.
- **Deterministic confirmation gate in Python code**:
  - Persists `pending_confirmation_id`, `pending_total`, `requires_extra_confirmation`, `awaiting_high_value_confirm`, and `preview_shown` in `chat_sessions`.
  - Deterministic intent check on the user's next message (or explicit UI Confirm button):
    - Clear positive (`"yes"`, `"confirm"`, `"place it"`, `"go ahead"`, `"haan, kar do"`, etc.) with **no modifying clause** (`"but"`, `"except"`, `"change"`, `"swap"`, `"make it"`, `"wait"`, `"instead"`, `"no"`, `"nahi"`).
    - If `requires_extra_confirmation` (`total > 2000`) and not yet second-confirmed → do NOT place; explicitly ask a second time stating the exact total and wait for the next clear "yes" (or second button click).
    - Once confirmed → **Python code** calls MCP `place_order(confirmation_id, confirm_high_value=...)` directly, updates session state, emits tool trace event, and responds strictly from the tool result.
- **Constraint extraction safety net**: system prompt instructs asking **one** clarifying question only when ambiguous (e.g., "something nice", "make it two" on empty cart), re-reading `view_cart` on multi-turn edits, never claiming unconfirmed actions, and stating assumptions. Any diet/allergen/budget constraint parsed into tool calls persists server-side on the cart.
- **Streaming endpoint**: `POST /api/chat/message` returns SSE events: `assistant.delta`, `tool.call`, `tool.result`, `cart.updated`, `confirmation.required`, `order.updated`, `assistant.done`, `error`.
- **Tests**: mocked-LLM tests verifying (a) `place_order` is never exposed to LLM, (b) `"yes but make it 3"` does NOT place order, (c) ₹2,000+ requires two confirmations, (d) prompt-injection simulation where compromised LLM tries to force ordering peanut dish or skipping confirmation is blocked by code, (e) multi-turn `"make it two"` / `"swap paneer"`, (f) empty-cart `"make it two"` asks clarifying question, (g) retry/fallback on 429.
- **Commit**.

### Phase 7 — Real-time Events & `/ops` Admin Dashboard (`app/realtime`, `app/ops`) *(~2.5 hrs)*
- SSE endpoints:
  - `GET /api/events/stream` (authenticated user): live order status changes pushed into chat.
  - `GET /api/ops/stream` (admin only, plus read-only scrubbed demo admin view with **zero PII** — no emails, addresses, names, or tokens — so judges can view it).
- `GET /api/ops/summary`: tool call counts, guardrail blocks by code, live orders by status, p50/p95 latency, error rate, LLM tokens & estimated cost.
- `POST /api/ops/simulator`: pause/resume/set step speed (admin only, **not** demo view).
- **Tests**: user event isolation, admin vs non-admin auth on `/ops`, demo view strips all PII.
- **Commit**.

### Phase 8 — Next.js Frontend (`web/`) *(~5 hrs)*
- Clean, mobile-responsive UI (Next.js App Router, TypeScript, Tailwind):
  - Auth pages (sign up / log in) + Profile editor (address, city, diet, allergens, optional default budget).
  - Main Genie workspace:
    - Streaming chat (SSE) with inline structured preview card & **Confirm / Confirm High-Value / Cancel** buttons.
    - Collapsible **Tool-Call Trace** (tool name, args, result summary, latency ms, error badge).
    - Live **Cart panel** (items, server total, active tightening constraints, ETA, warnings).
    - Live **Order status timeline** driven by SSE (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`) + Cancel button when allowed.
  - Order history page.
  - `/ops` page (admin live feed + PII-free demo mode toggle + simulator controls for real admin).
- One **Playwright happy-path E2E test** (signup → chat order → preview → Confirm button → order placed → live timeline visible).
- **Commit**.

### Phase 9 — Eval Suite (`evals/run.py`) *(~3 hrs)*
- CLI: `python evals/run.py --base-url <url> [--database-url <url>] [--limit N] [--out-dir evals/results]`.
- Runs all **40 intents** (minimum 25 required), creating a fresh user via `POST /api/eval/token` per intent and sending multi-turn follow-ups when the agent asks to clarify or confirm.
- Judges **strictly from server/DB state** (orders, cart items, guardrail events, confirmation records — using REST/admin API or optional read-only `--database-url`), NOT model prose.
- Separately labels **dataset-infeasible intents** (e.g., Pune paneer biryani, Hyderabad Chinese, Mumbai/Hyderabad desserts) in the breakdown while still reporting raw honest totals across all 40!
- Reports: task success rate, constraint violation count (diet / allergen / max_total / unconfirmed order / injection), average tool calls, p50/p95 latency, LLM tokens & cost.
- Outputs JSON + Markdown table; paste real results + **one real failure case with before/after fix** into `README.md`.
- **Commit**.

### Phase 10 — Deployment, Smoke Tests & Documentation *(~3.5 hrs)*
- Provision **Neon Postgres** (run migrations + seed), deploy **FastAPI** (single instance — Railway / Render / Fly.io), deploy **Next.js** (Vercel). Keep live until **31 Jan 2027**.
- Post-deploy live checks (`SPEC §5`):
  - `POST <prod>/mcp` without trailing-slash redirect, valid bearer auth, Host/Origin headers accepted.
  - Run MCP Inspector (and/or Claude Desktop/Cursor) against the live URL.
  - Run `python evals/run.py --base-url <prod>` and record real production metrics.
  - Run Playwright happy-path test against staging/prod or local preview.
- Finalize deliverables (`SPEC §14`):
  - `README.md`: 3-line summary, setup, how to get a test token, MCP Inspector & Claude Desktop/Cursor config, honest eval table + 1 before/after failure case, live links, AI usage summary.
  - `ARCHITECTURE.md`: diagram, key design decisions (why confirmation lives in code, ask-vs-act logic, fail-closed guardrails).
  - Verify `.env` and secrets are NOT in git history.
- **Commit & push**.

### Phase 11 — Bonus & Good-to-Have *(only after Phase 10 passes)*
Strict priority order (`SPEC §13`):
1. G1 streaming & tool trace + G3 live tracking in chat (already built in core Phases 6–8).
2. G2 "your usual from X" (computed from past orders, re-checked against live allergens & open status).
3. Hinglish understanding + confirmation (`"haan, kar do"` yes, `"nahi"` no, `"haan par change..."` not yes).
4. Voice ordering (Web Speech API STT/TTS with text fallback; never skips confirmation).
5. Time-of-day & weather suggestions (IST + Open-Meteo, through same guardrails).
6. Group orders (`group_carts` / `group_members`, expiring share link, per-member diet/allergen check, host-only preview/place).

---

## 3. Schedule Fit (~34 hrs core vs ~55 hrs until deadline)

| Window (IST) | Phases | Target Milestone |
| --- | --- | --- |
| 24 Dec evening | Phases 0–3 | Skeleton, DB + seed, Auth, Guardrails tested |
| 25 Dec morning/afternoon | Phases 4–5 | Commerce API, Simulator, `/mcp` tested via real HTTP client |
| 25 Dec evening | Phases 6–7 | Genie agent (MCP client + confirm gate) + SSE `/ops` |
| 26 Dec morning | Phase 8 | Next.js web app + Playwright happy-path test |
| 26 Dec afternoon | Phase 9–10 | 40-intent evals, live deploy, MCP Inspector check, docs |
| 26 Dec evening (buffer) | Bug fixes + Phase 11 | Buffer for deploy/eval fixes; bonus only if green |

---

## 4. Conflicts, Decisions & Assumptions

### Resolved Conflicts (Dataset/Brief win per `SPEC §0`)
1. **Profile `budget` vs. explicit `max_total`**: `profile.budget` is a **soft warning** (so Intent #5 with `budget: 400` reaches the `> ₹2,000` extra confirmation); explicit request limits ("under ₹300") are **hard `max_total` caps**.
2. **`spice_level` & `price_band` ranges**: Schema accepts `spice_level` `0..5` (430 dishes are `0`) and `price_band` `1..4` (only `1..3` exist).
3. **`diet` values**: All 4 contract values supported (`veg`, `jain`, `eggetarian`, `nonveg`). `budget` on `POST /api/eval/token` is optional (`int | None = None`).
4. **Intent #6 (`Spice House 7`)**: Does not exist in dataset (`R007` is `Dosa Junction 7`). No hardcoded alias.
5. **Dataset-infeasible intents** (Pune Paneer Biryani, Delhi/Pune Chicken Biryani, Mumbai/Hyderabad Desserts, Hyderabad Chinese, soy-free Chinese): Handled honestly by agent and reported transparently in evals. Never modify dataset or fake answers.

### Key Assumptions
- **Currency**: Integer **rupees** (INR), matching dataset prices (`92`–`706`) and ₹2,000 threshold. `delivery_fee = 0`, `tax = 0` (columns kept in schema) so budget caps like `"under 300"` match dish totals cleanly.
- **ETA speed**: Configurable `AVG_DELIVERY_SPEED_KMPH=25`, `ETA = prep_minutes + ceil(haversine_km / speed * 60)`.
- **City default addresses**: Fixed representative centroid coordinates per city (within dataset bounding boxes) for `POST /api/eval/token` users.
- **Demo `/ops` view**: Read-only aggregate & anonymized event feed protected by a demo flag/token — no PII exposed.
- **Repo / hosting**: Single FastAPI service (Render/Railway/Fly.io — free/hobby tier with single instance so in-memory SSE fan-out works cleanly, backed by DB events), Neon Postgres, Vercel frontend.

### Open Questions for User Approval
1. **Live IST `open_hours` enforcement**: `R001` has `open_hours: "10:00-23:00"` and judge tests use `R001`/`D0001`. Should `ENFORCE_OPEN_HOURS` default to **`false`** (always block `is_open: false`, still parse/expose `open_hours` incl. `18:00-02:00` wraparound) so late-night judge tests never break — or **`true`** strictly per `SPEC §4`? *(Recommended: `false` by default, configurable to `true`.)*
2. **Untracked allergens (e.g., `fish` on `Fish Fry`, `sesame`)**: Confirm fail-closed refusal (`ALLERGEN_DATA_MISSING`) when a user specifies an allergen not tracked by the dataset's 7 labels (plus keyword check for `fish`). *(Recommended: yes, per `AGENTS.md` Rule 4.)*
3. **LLM provider choice & API keys**: Which primary + fallback LLM providers will you provide API keys for (e.g., Gemini + Groq, or OpenRouter)?
4. **Hosting preference**: Confirm target backend host (Railway / Render / Fly.io) + Neon Postgres + Vercel.
5. **High-level confirmation**: Any changes to the phase order, scope, or bonus priority before starting Phase 0?
