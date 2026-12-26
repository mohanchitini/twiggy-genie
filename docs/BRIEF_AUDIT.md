# Brief Compliance Audit (`docs/BRIEF.md`)

Line-by-line check of the implemented codebase against every requirement in `docs/BRIEF.md` and every claim in `README.md`, completed before Items 3 (SSE order stream) and 4 ("your usual from X").

## 1. Required Contract

| Requirement | Status | Evidence in Code |
| --- | --- | --- |
| `POST /api/eval/token` accepts `{diet, allergens, city, budget}` and returns `{token}` | **PASS** | `backend/app/auth/router.py` + `schemas.py` (`diet`: `veg \| jain \| eggetarian \| nonveg`; `budget` optional soft default). Fresh isolated user created per call. |
| MCP endpoint at `/mcp` with bearer token per user | **PASS** | `backend/app/mcp_server/server.py` (`MCPBearerAuthMiddleware`, `stateless_http=True`, mounted last at `/` so zero redirects). Live at Render & proxied via Vercel rewrites. |
| 8 MCP tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` | **PASS** | All 8 registered on `MCPServer` in `server.py`; none accept `user_id`. Verified via `test_mcp.py` and MCP Inspector. |
| Public GitHub repo created after brief unlock | **USER CHECK** | Verify repo visibility and creation date on GitHub before submitting. |
| README explains how to get a test token | **PASS** | `README.md` Quick Start includes copy-paste `curl` command. |

## 2. Mandatory Requirements (M1–M6)

| ID | Requirement | Status | Evidence & Notes |
| --- | --- | --- | --- |
| M1 | Sign up & log in; profile with **address**, **diet (`veg`, `nonveg`, `jain`, `eggetarian`)**, **allergens**, default **budget**; per-user isolation | **PASS** | `backend/app/auth/{router,service,schemas,dependencies}.py`, `models.py` (`profiles` check constraint covers all 4 diets + `address`/`lat`/`lng`/`city`/`allergens`/`budget`), `web/src/components/{AuthScreen,ProfileModal}.tsx`. Changing `address` invalidates pending `confirmation_id` via `cart_hash`. |
| M2 | Commerce API: cuisine, veg, price, rating, ETA = prep + distance travel; menus; carts; lifecycle `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`; closed restaurants blocked | **PASS** | `backend/app/commerce/{service,utils,simulator,router}.py`. `spice_level` supports `0..5`. `is_open=False` always blocked; `ENFORCE_OPEN_HOURS=false` default per `data/README.md` (overnight `18:00-02:00` parser still implemented). |
| M3 | MCP server typed schemas, per-user auth, valid/unexpired `confirmation_id`, works in real MCP client | **PASS** | `mcp==2.3.0`, Postgres `SELECT ... FOR UPDATE` row lock tested on Neon test branch (`test_confirmation_postgres.py`, incl. concurrent double `place_order`), `cancel_order` outer-join fix verified. |
| M4 | Genie agent on same tools, multi-turn, 1 clarifying question when ambiguous, preview + wait for `"yes"` | **PASS** | `backend/app/agent/{mcp_client,orchestrator,confirmation,constraints}.py`. `place_order` stripped from LLM tools; Python gate enforces preview + clear `"yes"` (rejects `"yes but..."`, asks twice `> ₹2,000`). |
| M5 | Guardrails in code: allergen, diet, `> ₹2,000` extra confirm, prompt injection defense | **PASS** | `backend/app/guardrails/service.py`. 7 tracked allergens + synonyms, fail-closed `ALLERGEN_DATA_MISSING` for untracked (`fish`, `sesame`), word-boundary dish-name check, tightening-only conversation persistence even after cart emptied, `description` excluded from LLM projections. |
| M6 | Eval script running ≥25 intents end-to-end; task success, violations, avg tools, latency, cost in README | **PASS** | `evals/run.py` ran **all 40 intents** live on Render: `37/40 (92.5%)`, `28/29 (96.6%)` feasible, `0` violations, `3.67` avg tools, `$0.058269`. |

## 3. Good-to-Have & Bonus

| ID | Feature | Status | Notes |
| --- | --- | --- | --- |
| G1 | Streaming replies with readable tool-call trace | **PASS (partial delta)** | SSE streams `tool.call`, `tool.result`, `cart.updated`, `confirmation.required`, `order.updated` live; `assistant.delta` emits the completed assistant text per turn (not token-by-token). |
| G2 | Preference memory (`"your usual from X"`) | **PASS** | `GET /api/orders/usual` in `backend/app/commerce/router.py` computes most-ordered restaurant & dishes from past non-cancelled orders, re-checks live allergens, diet, and open status (`test_usual.py`), and surfaces a one-click safe reorder card in `GenieWorkspace.tsx`. |
| G3 | Live order tracking pushed over SSE/WebSocket | **PASS** | `GET /api/events/stream` (`backend/app/realtime/router.py`, Bearer auth only, user-scoped `order.snapshot`/`order.status`, lazy simulator catch-up, 15s heartbeats). Replaced `5s` polling in `GenieWorkspace.tsx` (`test_realtime.py`). |
| Bonus | Hinglish | **PASS** | Reply rule in `orchestrator.py`; `"haan, kar do"` / `"nahi"` / modifying-word guards in `confirmation.py`. |
| Bonus | Voice (`en-IN` STT + TTS) | **PASS** | `GenieWorkspace.tsx`: populates input box for review before Send; hidden with fallback note if unsupported; never skips confirmation. |
| Bonus | Time/weather suggestions, Group orders | **Omitted** | Deliberately deferred per `docs/PLAN.md` (`group_carts` tables not created). |

## 4. Other Gaps vs. `docs/SPEC.md` / `AGENTS.md`

- `/ops` admin monitoring dashboard (`SPEC §10`) — omitted to ship a reliable core before deadline.
- One Playwright happy-path browser E2E test (`AGENTS.md`) — omitted (typecheck + production build + real-HTTP API/MCP tests run instead).

## 5. README Claim Check

- Live URLs (`twiggy-genie-one-liard.vercel.app`, `twiggy-genie-api-ai57.onrender.com`, `/mcp`): **match**.
- 8 MCP tool names & no `user_id` argument: **match** `backend/app/mcp_server/server.py`.
- Eval metrics (`37/40`, `28/29`, `0` violations, `3.67` tools, `10,385 ms` avg, `p50 6,070`, `p95 41,889`, `1` 429 retry, `$0.058269`, Intent `#2` before/after): **match** `evals/results/results.json` and local re-run output.
- Voice & Hinglish wording (`"haan, kar do"`, `"nahi"`, `"haan par ek hata do"`): **match** `backend/app/agent/confirmation.py`.
- Note on Vercel rewrites (`/mcp`, `/api/eval/token`, `/health`): landed in commit `bf88011`.
- Note on deliberate omissions: accurately states `/ops`, Playwright E2E, weather suggestions, and group carts.
