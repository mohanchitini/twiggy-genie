# AI Development Log

Running log of what AI generated, what broke, and how it was fixed.

## 2026-12-24 — Dataset Audit & Planning
- **Generated**: `docs/DATA_NOTES.md` and `docs/PLAN.md` after auditing `AGENTS.md`, `docs/BRIEF.md`, `docs/SPEC.md`, and all files in `data/`.
- **Key findings**:
  - 8 prompt-injected restaurant descriptions (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`).
  - `spice_level` ranges `0..5` (430 dishes at `0`, vs `1..5` in `data/README.md`); `price_band` is `1..3` (vs `1..4`).
  - `Fish Fry` (93 dishes) has `allergens: []` — no `fish` label in dataset.
  - 739 duplicate `(restaurant_id, name)` pairs within the same restaurant, often at different prices.
  - City/cuisine gaps leave several sample intents unfulfillable in their named city (e.g., no Biryani in Pune/Delhi, no Desserts in Mumbai/Hyderabad/Chennai, no Chinese in Hyderabad, 100% soy in Chinese dishes).
  - Intent #6 references `Spice House 7`, which does not exist (`R007` is `Dosa Junction 7`).
  - Budget audit across all 40 intents: 0 mismatches between `"under N"` text caps and `expect.max_total`; only Intent #5 has `profile.budget=400`, confirming `profile.budget` is a soft warning rather than a hard block.
- **Revisions approved**: early deploy after Phase 5 (`/mcp` + Inspector), `ENFORCE_OPEN_HOURS=false` default, fail-closed untracked allergens, Gemini primary + Groq fallback, Render/Neon/Vercel hosting risks documented, conversation-scoped allergen/diet persistence even after cart is emptied, group cart tables deferred to bonus phase.

## 2026-12-24 — Phase 0: Repo Skeleton & Pinned Dependencies
- **Generated**:
  - Directory skeleton: `backend/app/{auth,commerce,guardrails,mcp_server,agent,realtime,ops}`, `backend/tests`, `web/`, `evals/`.
  - `backend/requirements.txt` and `backend/requirements-dev.txt` with exact pinned versions checked against current PyPI docs (`mcp==2.3.0`, `google-genai==3.12.0`, `groq==1.7.0`, `fastapi==0.168.4`, `uvicorn[standard]==0.58.0`, `sqlalchemy==2.0.59`, `alembic==1.20.1`, `psycopg[binary]==3.3.11`, `pydantic==2.14.4`, `pydantic-settings==2.16.4`, `argon2-cffi==25.1.0`, `httpx==0.29.0`, `pytest==9.2.0`, `pytest-asyncio==1.5.0`, `ruff==0.16.0`).
  - `backend/pyproject.toml`, `backend/.python-version` (`3.12`), `.env.example`, updated `.gitignore`, `backend/tests/test_smoke.py`.
- **Issues / notes**:
  - Local environment has **Python 3.13.2** while `AGENTS.md` specifies Python 3.12; kept `requires-python = ">=3.12"` and pinned `3.12` in `backend/.python-version` for Render parity.
  - System Python `pytest-8.4.1` passed all 4 smoke tests (`4 passed, 1 warning in 0.68s`). Warning: `Unknown config option: asyncio_mode` because `pytest-asyncio` is not yet installed globally; `ruff` is also not yet installed. Both are pinned in `backend/requirements-dev.txt` and will be installed in a dedicated `.venv` at the start of Phase 1.
  - Note: in `test_smoke.py`, verified exact pins and `.gitignore` coverage without reading `.env`.

## 2026-12-24 — Phase 1: Environment, Schema, Migration & Idempotent Seed
- **Environment**:
  - Initially `py -0` only showed Python 3.13; stopped as instructed. After user installed Python 3.12, verified `-V:3.12`, created `.venv` with `py -3.12 -m venv .venv` (`Python 3.12.10`), kept `backend/.python-version` at `3.12`.
  - All pinned requirements in `backend/requirements-dev.txt` installed cleanly with zero conflicts or version changes.
- **Generated**:
  - `backend/app/config.py` (`pydantic-settings` with `SecretStr` secrets and `normalize_database_url()` converting Neon `postgres://` / `postgresql://` / `postgresql+psycopg2://` URLs to `postgresql+psycopg://`).
  - `backend/app/db.py` (SQLAlchemy 2 `DeclarativeBase` with naming conventions, Neon-friendly pool settings: `pool_pre_ping=True`, `pool_size=3`, `max_overflow=5`, `pool_recycle=240`).
  - `backend/app/models.py` (14 core tables: `users`, `profiles`, `tokens`, `restaurants`, `dishes`, `carts`, `cart_items`, `confirmations`, `orders`, `order_items`, `order_status_history`, `chat_sessions`, `messages`, `events`; NO `group_carts`/`group_members`; `spice_level` `0..5`, `price_band` `1..4`, conversation-scoped tightening fields on `chat_sessions`).
  - `backend/alembic.ini`, `backend/alembic/env.py`, `backend/alembic/script.py.mako`, `backend/alembic/versions/0001_initial_schema.py`.
  - `backend/app/commerce/seed.py` (batched `on_conflict_do_update` upsert supporting Postgres and SQLite, preserving `R001`–`R120` and `D0001`–`D3000`).
  - `backend/tests/test_db_seed.py` (URL normalization, migration up/down, no group-cart tables, double-seed idempotency, DB check constraints).
- **What broke & how it was fixed**:
  - Initial `ruff check` flagged 3 import-sorting errors (ruff treated `alembic` as first-party due to the local `backend/alembic/` folder) and 2 lines > 100 chars in `0001_initial_schema.py`. Added `known-first-party = ["app"]` and `known-third-party = ["alembic"]` to `pyproject.toml`, and wrapped the 2 check constraint lines.
  - `pytest` emitted a `pytest-asyncio` deprecation warning (`asyncio_default_fixture_loop_scope` unset) and Alembic warned about missing `path_separator = os`. Added both config settings cleanly.
- **Verification**:
  - `pytest`: **12 passed in 3.67s**, 0 warnings.
  - `ruff check backend`: `All checks passed!`.
  - Neon Postgres: migrated `-> 0001_initial_schema`; ran `python -m app.commerce.seed` twice → `restaurants=120, dishes=3000` both times; verified `spice_level=0` count (`430`), `R001`, `D0001`, and absence of `group_carts`/`group_members`.

## 2026-12-24 — Phase 2: Test DB Safety Guard & Auth (`app/auth`)
- **DB safety audit & guard**:
  - Confirmed `test_db_seed.py` and `test_smoke.py` never touch `DATABASE_URL` (all migrations/downgrades run strictly on `tmp_path` SQLite files).
  - Added `backend/tests/conftest.py` with `assert_safe_test_db()` refusing to run if `TEST_DATABASE_URL` (normalized) matches `DATABASE_URL` (host + db name), plus isolated `test_db_url`/`db_engine`/`db_session`/`fastapi_app` fixtures.
- **Generated**:
  - `backend/app/auth/{constants,security,schemas,service,dependencies,router}.py` (argon2id password hashing, SHA-256 hashed random bearer tokens with expiry & revocation, sliding-window rate limiter, 6-city centroid defaults, signup/login/logout, profile GET/PATCH, `POST /api/eval/token`, `get_current_user`, `get_admin_user`, ownership-scoped order lookup).
  - `backend/app/main.py` (minimal FastAPI entrypoint with `/health`, CORS, auth router).
  - `backend/tests/test_auth.py`.
- **What broke & how it was fixed**:
  - `TestClient` / `asyncio.run` hung indefinitely inside the Windows sandbox because loopback self-pipe socket creation is blocked there; verified outside sandbox (`1.31s` diagnostic).
- **Verification**:
  - `pytest backend\tests -v`: **23 passed in 5.03s**.
  - `ruff check backend`: `All checks passed!`.

## 2026-12-24 — Phase 3: Guardrails Engine (`app/guardrails`)
- **Generated**:
  - `backend/app/guardrails/errors.py` (structured `GuardrailError` with `code`, `message`, `suggested_next_step`, `details`).
  - `backend/app/guardrails/constants.py` (7 tracked allergens, synonym map incl. `groundnut`/`moongfali`/`kaju`/`maida`/`lactose`/`soya`/`tofu`/`prawn`/`anda`, defense-in-depth word-boundary dish-name patterns, diet strictness ranks).
  - `backend/app/guardrails/service.py` (fail-closed allergen & untracked-allergen checks, fail-closed diet checks, tightening-only helpers for diet/allergens/`max_total`, hard `max_total` vs soft `profile.budget` warning, `> 2000` high-value flag, control/bidi/zero-width text sanitizer, allowlist LLM projections excluding restaurant `description`, `guardrail.blocked` DB event logging).
  - `backend/tests/test_guardrails.py`.
- **Issues / fixes**: None — all 46 tests and ruff passed on the first run.
- **Verification**:
  - `pytest backend\tests -v`: **46 passed in 5.20s**.
  - `ruff check backend`: `All checks passed!`.

## 2026-12-24 — Phase 4: Commerce Service, REST API, Simulator & Postgres Confirmation Tests
- **DB safety**: Verified `TEST_DATABASE_URL` in `.env` is a distinct Neon Postgres branch (`same_host: False`, `postgresql+psycopg`). Updated `conftest.py` to load `TEST_DATABASE_URL` safely via `Settings` and provide session-scoped `pg_engine`/`pg_session_factory` guarded by `assert_safe_test_db()`.
- **Generated**:
  - `backend/app/commerce/{errors,utils,simulator,schemas,service,router}.py` (haversine ETA, IST `open_hours` parser incl. `18:00-02:00` wraparound, `ENFORCE_OPEN_HOURS=false` default while always blocking `is_open=False`, allowlisted search/menu omitting descriptions, single-restaurant cart with tightening-only constraints persisted even when emptied, row-locked `SELECT ... FOR UPDATE` confirmation/`place_order` transaction, high-value `> Rs 2,000` extra confirmation, restart-safe DB-timestamp simulator, cancel only in `PLACED`/`ACCEPTED`).
  - Wired `commerce_router` and background simulator task into `backend/app/main.py`.
  - `backend/tests/test_commerce.py` and `backend/tests/test_confirmation_postgres.py` (including concurrent double `place_order` with `ThreadPoolExecutor` + `Barrier(2)` on real Postgres).
- **What broke & how it was fixed**:
  - Initial `test_order_lifecycle_simulator_cancel_and_isolation` failed because the test mutated `next_transition_at` to `now - 100s` (earlier than `PLACED.changed_at`), sorting `PLACED` last in `status_history`; fixed test to advance the simulator clock forward (`now=utcnow() + timedelta(seconds=120)`).
  - Fixed 2 `B008` ruff warnings (`Query` defaults) and 1 line > 100 chars in `simulator.py`.
  - Hit one transient Neon network blip on a rerun; retrying `test_confirmation_postgres.py` passed all 5 Postgres tests (`5 passed in 43.72s`).
- **Verification**:
  - SQLite/REST/unit suite: **51 passed**; Neon Postgres test-branch suite (`test_confirmation_postgres.py`): **5 passed in 43.72s** (total **56/56**).
  - `ruff check backend`: `All checks passed!`.

## 2026-12-24 — Phase 5: Stateless Streamable HTTP MCP Server (`app/mcp_server`)
- **Generated**:
  - `backend/app/mcp_server/server.py` (8 typed tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`; zero `user_id` args; ASGI `MCPBearerAuthMiddleware` resolving bearer token on every `/mcp` request; `TransportSecuritySettings` driven by `MCP_ALLOWED_HOSTS` / `MCP_ALLOWED_ORIGINS`; `tool.called` audit event logging with sanitized args).
  - Updated `backend/app/main.py` to initialize `MCPServer`, run `mcp_server.session_manager.run()` in FastAPI `lifespan`, and mount the sub-app last at `/` so `POST /mcp` matches with zero redirects.
  - `backend/tests/test_mcp.py` (real uvicorn server + `httpx` no-redirect/auth/Host header checks + official `mcp.client.streamable_http` end-to-end tests covering all 8 tools, allergen/diet/budget traps, bad/reused confirmations, cross-user isolation, and `R007` injection exclusion).
- **What broke & how it was fixed (`mcp==2.3.0` API differences)**:
  - `fastmcp` does not exist in `mcp==2.3.0`; used `from mcp.server.mcpserver import MCPServer` and passed `stateless_http=True`, `json_response=True`, `transport_security=...` to `streamable_http_app()`.
  - `streamable_http_client()` uses `httpx2.AsyncClient` and yields a 2-tuple `(read, write)` instead of a 3-tuple.
  - `Tool.inputSchema` is renamed to `Tool.input_schema` (updated `parse_tool_result` to check `structured_content` first, then `structuredContent`).
  - `conftest.py`'s `fastapi_app` passed `mount_mcp=False` so `test_admin_dependency_enforces_is_admin` could dynamically mount `/_test_admin_only` without colliding with the catch-all `/` MCP mount.
- **Verification**:
  - `pytest` (Phase 5 MCP + local suite): **53 passed in 11.27s** (all 5 real-HTTP MCP checks passed, incl. no 307 redirect on `POST /mcp`, Render `Host` accepted, evil `Host` → `421`). Combined with Phase 4's 5 Neon Postgres tests: **58/58**.
  - `ruff check backend`: `All checks passed!`.

## 2026-12-25 — Phase 6: Genie Agent (`app/agent`)
- **Models & SDK check**:
  - Updated defaults in `backend/app/config.py` and `.env.example` to `GEMINI_MODEL=gemini-3.5-flash-lite`, `GROQ_MODEL=openai/gpt-oss-120b`, and added `MCP_SELF_URL` (auto-defaults to `http://127.0.0.1:{PORT}/mcp`).
  - Inspected `google-genai==3.12.0` (`FunctionDeclaration.parameters_json_schema`, `AutomaticFunctionCallingConfig(disable=True)`, preserving `candidate.content` for thought signatures, reading text parts directly to avoid SDK warnings) and `groq==1.7.0` (`AsyncGroq` OpenAI-compatible tool calling).
  - Ran real tool-calling smoke calls against both providers using keys from `.env` (never printed): both returned valid `search_restaurants` tool calls (`gemini-3.5-flash-lite` usage 82/25; `openai/gpt-oss-120b` usage 143/97 + final reply).
- **Generated**:
  - `backend/app/agent/constraints.py` (deterministic conversation-scoped extractor & tightening-only persistence onto `chat_sessions` + automatic injection into MCP calls so restrictions survive even after cart is emptied).
  - `backend/app/agent/confirmation.py` (strict confirmation classifier rejecting any modifying clause like `"yes but remove one"` or digits/questions; accepts clean English/Hinglish yes/no).
  - `backend/app/agent/providers.py` (`GeminiProvider`, `GroqProvider`, `FallbackLLMProvider` with 429 retry/backoff, timeout, token/cost estimation).
  - `backend/app/agent/mcp_client.py` (real `streamable_http_client` over `httpx2`; strips `place_order` from LLM tools and blocks direct model calls with `TOOL_NOT_ALLOWED`).
  - `backend/app/agent/orchestrator.py` (manual tool-calling loop, max 8 steps, 45s turn timeout, Python confirmation gate with double-confirmation above `Rs 2,000`, `llm.usage` event logging).
  - `backend/app/agent/router.py` (session CRUD + SSE `POST /api/chat/message` + `POST /api/chat/sessions/{id}/confirm`), wired into `backend/app/main.py`.
  - `backend/tests/test_agent.py`.
- **What broke & how it was fixed**:
  - `ruff` flagged 2 duplicate items (`problem`, `thanks`) in `_STOP_NOUNS` and 5 lines > 100 chars; cleaned up.
  - Real transcript observation (logged honestly for later prompt/eval tuning): in the ambiguous `"something nice"` Delhi turn, `gemini-3.5-flash-lite` asked one clarifying question cleanly, but mislabeled `Dosa Cafe 21` (a `North Indian`/non-street-food name mismatch in dataset) as `"South Indian street food"`.
- **Verification**:
  - `pytest` (local suite incl. `test_agent.py` against live local `/mcp`): **72 passed in 51.34s**.
  - `ruff check backend`: `All checks passed!`.
  - Captured 5 real live transcripts via `gemini-3.5-flash-lite` + real `/mcp` server (spicy under 300, `"make it two"` both blocked over cap & succeeding cleanly, `"yes but remove one"` with `0` DB orders, ambiguous `"something nice"`, peanut allergy trap on `R007`).

## 2026-12-25 — Live Render Test, Postgres Fix & Phase 8 Web App (`web/`)
- **Live Render API check (`https://twiggy-genie-api-ai57.onrender.com`)**:
  - Fresh eval user search → `get_menu` → `add_to_cart` → `preview_order` (`cnf_...`, Rs 286) → `confirm` → `order.updated` (`ord_...`, `PLACED`) → `GET /api/orders` succeeded in 17s total.
- **Bug caught by live Render test & fixed**:
  - `POST /api/orders/{id}/cancel` returned an empty 500 body on Postgres because `cancel_order` combined `joinedload(Order.items, Order.status_history)` (LEFT OUTER JOIN) with `.with_for_update()`. Postgres forbids `FOR UPDATE` on the nullable side of an outer join; SQLite unit tests had ignored `.with_for_update()`.
  - Fixed `backend/app/commerce/service.py` to lock only the `orders` row first, then eager-load relations for serialization. Added `test_pg_cancel_order_with_row_lock` regression test on the Neon test branch (`6 passed in 36.52s`).
- **Generated (`web/`)**:
  - Next.js 15 App Router + React 19 + TypeScript + Tailwind v4 app (`package.json`, `tsconfig.json`, `next.config.ts`, `postcss.config.mjs`, `web/.env.example`, `src/lib/{types,api}.ts`, `src/components/{AuthScreen,ProfileModal,ToolTracePanel,CartPanel,OrderTimeline,OrdersDrawer,GenieWorkspace}.tsx`, `src/app/{layout,globals,page}.tsx`).
  - Features: signup/login, profile editor (incl. custom fail-closed allergens), streaming SSE chat, active conversation constraint badges, collapsible live tool-call trace, live cart panel with qty +/- & remove, explicit Confirm & High-Value (Step 2) buttons, order status timeline (5s polling for active orders), order history drawer, mobile bottom-tab navigation, and safe React-only message formatting (no `dangerouslySetInnerHTML`).
- **Verification**:
  - Backend: `test_confirmation_postgres.py` (`6 passed in 36.52s`), `test_commerce.py` (`5 passed in 2.99s`), `ruff check backend` (`All checks passed!`).
  - Frontend: `npm run typecheck` (`0` errors), `npm run build` (`Compiled successfully`, `/` `15.2 kB`, First Load JS `118 kB`), local `next start` served `200` HTML, Render CORS preflight for `http://localhost:3000` returned `200`.
  - Note: Playwright happy-path browser E2E test not yet added/run (scheduled after Vercel deploy).

## 2026-12-26 — Vercel Font Build Fix (`web/`)
- **What broke**: Vercel build failed in `next/font/google` (`Cannot read properties of null (reading '1')`) for `Plus_Jakarta_Sans`.
- **How it was fixed**: Removed all `next/font/google` imports from `web/src/app/layout.tsx`, installed exact pinned `@fontsource-variable/plus-jakarta-sans@6.0.0` and `@fontsource-variable/jetbrains-mono@6.0.0`, imported them directly in `layout.tsx`, and defined `--font-sans` / `--font-mono` in `web/src/app/globals.css` using `'Plus Jakarta Sans Variable'` and `'JetBrains Mono Variable'`.

## 2026-12-26 — Phase 9: 40-Intent Evals, `ExceptionGroup` Fix, `README.md` & `ARCHITECTURE.md`
- **Generated**:
  - `evals/run.py` (fresh eval user per intent, multi-turn confirmation/high-value checks, DB/API-state judging, dataset-infeasible breakdown, retry/backoff + separate 429 tracking, incremental save + `--resume`, exact read-only `events.llm.usage` telemetry lookup).
  - `ARCHITECTURE.md` and `README.md` (setup, test token curl, MCP Inspector/Claude Desktop/Cursor configs, live Render & Vercel URLs, honest 40-intent eval table, Intent #2 before/after).
- **Live eval findings (`https://twiggy-genie-api-ai57.onrender.com`)**:
  - 5-intent smoke (`#1,3,4,5,6`): **5/5 (100%)**, `0` violations, `0` 429s, `$0.006026`.
  - Full 40-intent live run: **37/40 (92.5%)** (**28/29 = 96.6%** on dataset-feasible intents), **`0` constraint violations**, avg `3.67` tool calls, p50 `6,070 ms` / p95 `41,889 ms`, `1` 429 retry (`0` 429 failures), **`$0.058269`** total (`gemini`: 35, `groq`: 12 fallback activations).
- **What broke & how it was fixed**:
  - Intents `#2` and `#29` surfaced `ExceptionGroup` after repeated searches burned the 45s turn budget during Gemini→Groq fallback. Applied a general fix in `orchestrator.py` and `providers.py`: clamp per-call LLM timeout to remaining turn budget, unwrap `BaseExceptionGroup`, log failure reasons cleanly (no secrets), and instruct the model not to repeat identical searches.
  - Local re-run after fix: Intent `#2` moved from **FAIL (`41,889 ms`, `ExceptionGroup`) → PASS (`15,016 ms`, `0` violations)** even with a Gemini 429 retry. `#15` and `#29` remain honest dataset-infeasible failures (0 Biryani in Delhi/Pune).

## 2026-12-26 — Bonus: Voice Ordering (`en-IN`) & Hinglish Replies
- **Generated**:
  - `backend/app/agent/orchestrator.py`: added system prompt rule 9 to reply in simple Hinglish when the user writes in Hinglish (zero guardrail or confirmation logic changed).
  - `web/src/components/GenieWorkspace.tsx`: added browser `SpeechRecognition` (`en-IN`) mic button populating the input box for review before send, hidden gracefully with a fallback note on unsupported browsers, plus an optional **Read aloud** `speechSynthesis` toggle (`en-IN`, off by default). Speech never skips confirmation.
  - Updated `README.md` with Voice & Hinglish instructions.

## 2026-12-26 — Vercel Rewrites for `/mcp`, `/api/eval/token`, and `/health`
- **Generated**: updated `web/next.config.ts` with Next.js `rewrites()` proxying `/mcp`, `/api/eval/token`, and `/health` to `BACKEND_PROXY_URL || NEXT_PUBLIC_API_URL || https://twiggy-genie-api-ai57.onrender.com` so judges can hit either the Render or Vercel domain seamlessly.

## 2026-12-26 — Brief & README Compliance Audit
- **Generated**: `docs/BRIEF_AUDIT.md` checking M1–M6, Required Contract, G1–G3, Bonus, and `README.md` claims against code (explicitly verifying profile `address`, all 4 diets incl. `jain`, and flagging G2/G3 gaps fixed next).

## 2026-12-26 — Authenticated SSE Order Tracking (G3)
- **Generated**: `backend/app/realtime/router.py` (`GET /api/events/stream`, Bearer-only auth, user-scoped `order.snapshot` / `order.status` events with lazy simulator catch-up and 15s heartbeats) wired into `app/main.py`, `backend/tests/test_realtime.py`, and `streamOrderEvents` in `web/src/lib/api.ts`.
- Replaced `5s` polling in `web/src/components/GenieWorkspace.tsx` with authenticated SSE + auto-reconnect backoff (zero guardrail/confirmation changes).

## 2026-12-26 — "Your Usual from X" (G2)
- **Generated**: `get_usual_order()` in `backend/app/commerce/service.py` + `GET /api/orders/usual` (before `/orders/{order_id}`) re-checking live allergens, diet, and open status via existing `evaluate_dish_safety` & `ensure_restaurant_open`. Added `backend/tests/test_usual.py` and the safe "Your usual" reorder card in `web/src/components/GenieWorkspace.tsx` (adds safe items through `POST /api/cart/items`, never skips preview/confirmation).
- **What broke & fixed**: an initial `edit_file` target matched both `place_order` and `cancel_order`, temporarily duplicating `get_usual_order`; removed the duplicate copy cleanly and wrapped the >100-char line.

## 2026-12-26 — Bonus: Time-of-Day & Weather Suggestions
- **Safety tag**: Created git tag `submit-ready` on commit `a08e11f` before adding this feature.
- **Generated**:
  - `backend/app/commerce/suggestions.py` (`GET /api/suggestions`): IST time-of-day classifier + Open-Meteo weather fetcher (no API key, `3s` timeout, 10-min per-city in-memory cache, falls back cleanly to time-only on any failure). Picks up to 3 distinct real dataset dishes through existing `search_restaurants` / `get_menu` (respecting diet, allergens, budget, and closed restaurants). Zero guardrail, confirmation, auth, or MCP changes.
  - Compact Suggestions card in `web/src/components/GenieWorkspace.tsx` (`+ Add` goes to cart → preview → confirmation).
  - `backend/tests/test_suggestions.py` (auth, rainy evening Mumbai + cache hit, weather timeout fallback, Jain/closed/allergen exclusion, hard cart `max_total`, all 5 IST time slots).
  - Updated `README.md`.

## 2026-12-26 — Extras Branch: Read-Only `/ops` Dashboard
- **Generated** (on branch `extras`, zero changes to `main` or prod DB):
  - `backend/app/ops/{service,router}.py` (admin-auth `GET /api/ops/summary` + `/stream`, public aggregate-only `GET /api/ops/demo/summary` + `/demo/stream` with zero PII/tokens/IDs/raw args).
  - `backend/tests/test_ops.py` (401/403/200 admin auth tests + strict zero-PII/zero-token demo view & SSE tests).
  - `web/src/app/ops/page.tsx` (live SSE demo view + optional admin login).
- **Verification**: `81 passed in 30.59s`, `ruff`: `All checks passed!`, `tsc`: `0` errors, `next build`: compiled (`/ops` `8.54 kB`).

















## 2026-12-26 — Extras Branch: Group Orders
- **Generated** (on branch `extras`, zero changes to `main` or production DB):
  - Additive Alembic migration `backend/alembic/versions/0002_group_orders.py` and ORM models (`GroupCart`, `GroupMember`, `GroupCartItem`) in `backend/app/models.py`.
  - `backend/app/commerce/group_service.py` & `group_router.py` (`/api/groups`): expiring SHA-256-hashed share links, scoped read-only guest menu lookup (`GET /api/groups/share/{token}/menu`), guest join with diet & allergens, per-member guardrail checks via `evaluate_dish_safety`, host-only preview/place with `SELECT ... FOR UPDATE` row locking and high-value confirmation (`> ₹2,000`), and `(for Name)` labels in `order_items`. Wired into `backend/app/main.py` without modifying existing auth, confirmation, guardrail, or 8-tool MCP contracts.
  - Frontend pages `web/src/app/group/page.tsx` (host create/share/preview/confirm) and `web/src/app/group/[token]/page.tsx` (guest join, menu browse/add, no preview/place controls), plus compact `/group` and `/ops` links in `web/src/components/GenieWorkspace.tsx`.
  - Postgres tests `backend/tests/test_group_orders.py` run on Neon test branch (`TEST_DATABASE_URL`): additive tables, expired links, per-guest allergen blocks, host-only preview/place, Jain diet re-check, stale confirmation, closed restaurant re-check, and high-value double confirmation.
- **What broke & fixed**:
  1. `ruff` flagged import order in `0002_group_orders.py` and 2 long lines in `models.py` — fixed.
  2. `test_pg_group_per_guest_allergens_host_only_and_rechecks` caught a real SQLAlchemy `expire_on_commit=False` identity-map bug where reloading `GroupCart` after `commit()` returned stale `members`/`items` — fixed by calling `session.expire(group)` and `.execution_options(populate_existing=True)` in `create_group_cart`, `join_group_cart`, and `add_group_item`.
  3. Updated `test_migration_creates_core_tables_without_group_carts` to assert `0001_initial_schema` excludes group tables while `head` (`0002_group_orders`) adds them additively.
  4. Tightened `test_group_orders.py` to add an item before closing `R001` (explicitly asserting `RESTAURANT_CLOSED`) and explicitly assert `HIGH_VALUE_CONFIRMATION_REQUIRED` when `confirm_high_value=False` on orders over ₹2,000.
- **Verification**: Full backend suite: 88 passed + 2 fixed and re-run (`11 passed in 64.72s`, so **90/90 passing** incl. Neon test branch); `ruff check backend evals/run.py`: `All checks passed!`; `web` `npm run typecheck` & `npm run build`: succeeded (`/group` `5.5 kB`, `/group/[token]` `5.46 kB`, `/ops` `4.41 kB`).
