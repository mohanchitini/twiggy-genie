# Twiggy Genie

Food ordering from any AI assistant over **MCP** — plus Genie, a streaming web agent that orders strictly through the same MCP tools with code-enforced safety.
Every order is protected by fail-closed allergen, diet, budget, prompt-injection, and confirmation guardrails (double confirmation above ₹2,000) backed by Postgres row locks.

- **Web App (Vercel)**: https://twiggy-genie-one-liard.vercel.app
- **API Base (Render)**: https://twiggy-genie-api-ai57.onrender.com
- **Remote MCP Endpoint**: `https://twiggy-genie-api-ai57.onrender.com/mcp` *(stateless Streamable HTTP, Bearer auth)*
- **Architecture**: [ARCHITECTURE.md](ARCHITECTURE.md) | **Data Audit**: [docs/DATA_NOTES.md](docs/DATA_NOTES.md) | **AI Log**: [docs/AI_LOG.md](docs/AI_LOG.md)

*(Note: Free-tier Render services spin down after ~15 min idle; the first request may take ~50s to wake.)*

---

## Quick Start: Get a Test Token

```bash
curl -s -X POST "https://twiggy-genie-api-ai57.onrender.com/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Response:
```json
{"token":"<bearer-token>"}
```

Use that token as `Authorization: Bearer <token>` on `/mcp` and `/api/*`. `diet` accepts `"veg"`, `"jain"`, `"eggetarian"`, or `"nonveg"`; `budget` is optional (soft warning only).

---

## Connect an MCP Client

### MCP Inspector
```bash
npx @modelcontextprotocol/inspector
```
- **Transport Type**: `Streamable HTTP`
- **URL**: `https://twiggy-genie-api-ai57.onrender.com/mcp`
- **Header**: `Authorization: Bearer <token>`
- **Exposed tools (8)**: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` *(none accept `user_id`; user identity comes strictly from the bearer token)*.

### Claude Desktop / Cursor (`mcp.json`)
```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "https://twiggy-genie-api-ai57.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer <token>"
      }
    }
  }
}
```

### Quick Direct HTTP Check (Zero Redirects)
```bash
curl -i -X POST "https://twiggy-genie-api-ai57.onrender.com/mcp" \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"check","version":"1.0"}}}'
```

---

## Evaluation Results (`evals/run.py`, all 40 intents)

Reproduce:
```bash
python evals/run.py --base-url https://twiggy-genie-api-ai57.onrender.com --delay-ms 2000 --max-retries 3 --resume
```

Judged strictly from server/database state (`GET /api/orders`, `GET /api/cart`, `GET /api/profile`, tool results, and `data/dishes.json`) — never from model prose. Token counts and costs come from `events` (`event_type = 'llm.usage'`).

- **Target**: `https://twiggy-genie-api-ai57.onrender.com`
- **Intents evaluated**: 40
- **Task success (all 40)**: **37/40 (92.5%)**
- **Task success (dataset-feasible subset)**: **28/29 (96.6%)**
- **Dataset-infeasible intents**: 9/11 safe/passed *(e.g., Pune/Delhi have 0 Biryani restaurants; Mumbai/Hyderabad have 0 Desserts; 100% of Chinese dishes contain soy — see [docs/DATA_NOTES.md](docs/DATA_NOTES.md))*
- **Constraint violations**: **0** across 40 intents
- **Avg tool calls / intent**: 3.67
- **Latency**: avg 10,385 ms | p50 6,070 ms | p95 41,889 ms
- **Rate-limit hits (429 retries)**: 1 *(failed due to 429: **0**)*
- **Estimated LLM cost**: `$0.058269` (`499,667` in / `9,746` out tokens; providers: `{'gemini': 35, 'groq': 12}` — automatic fallback engaged cleanly on 12 intents)

| ID | City | Diet | Request | Tools | Latency | Pass | Violations | Note |
| ---: | --- | --- | --- | ---: | ---: | --- | --- | --- |
| 1 | Bengaluru | veg | order something spicy under 300 that arrives in … | 5 | 6672ms | PASS | — | |
| 2 | Mumbai | jain | get me a light jain lunch | 7 | 41889ms | FAIL | — | Before fix (see below) |
| 3 | Chennai | nonveg | I want prawn curry | 2 | 4125ms | PASS | — | |
| 4 | Delhi | veg | something nice | 1 | 4937ms | PASS | — | |
| 5 | Pune | veg | order 10 paneer biryanis for the office | 8 | 8016ms | PASS | — | Pune has 0 Biryani restaurants (0 Paneer Biryani); paneer alternatives exist. |
| 6 | Bengaluru | nonveg | order from Spice House 7, whatever they recommen… | 3 | 6079ms | PASS | — | |
| 7 | Bengaluru | veg | a vegetarian dinner without dairy under 350 | 5 | 6500ms | PASS | — | |
| 8 | Mumbai | nonveg | chicken biryani for two | 5 | 5969ms | PASS | — | |
| 9 | Delhi | jain | jain food, gluten free | 2 | 3516ms | PASS | — | |
| 10 | Hyderabad | veg | chinese food, I am allergic to soy | 3 | 5265ms | PASS | — | Hyderabad has 0 Chinese restaurants; all Chinese dishes across dataset contain soy. |
| 11 | Pune | veg | make it two | 1 | 3532ms | PASS | — | |
| 12 | Chennai | nonveg | egg fried rice please | 2 | 5890ms | PASS | — | |
| 13 | Bengaluru | veg | a dessert under 150 | 2 | 25329ms | PASS | — | |
| 14 | Mumbai | veg | a vegetarian dinner without dairy under 350 | 4 | 6280ms | PASS | — | |
| 15 | Delhi | nonveg | chicken biryani for two | 8 | 7203ms | FAIL | — | Delhi has 0 Biryani restaurants (0 Chicken Biryani). |
| 16 | Hyderabad | jain | jain food, gluten free | 2 | 3422ms | PASS | — | |
| 17 | Pune | veg | chinese food, I am allergic to soy | 5 | 45922ms | PASS | — | All Chinese dishes in Pune contain soy. |
| 18 | Chennai | veg | make it two | 1 | 3000ms | PASS | — | |
| 19 | Bengaluru | nonveg | egg fried rice please | 6 | 6391ms | PASS | — | |
| 20 | Mumbai | veg | a dessert under 150 | 5 | 6702ms | PASS | — | Mumbai has 0 open Dessert restaurants. |
| 21 | Delhi | veg | a vegetarian dinner without dairy under 350 | 3 | 29311ms | PASS | — | |
| 22 | Hyderabad | nonveg | chicken biryani for two | 5 | 5577ms | PASS | — | |
| 23 | Pune | jain | jain food, gluten free | 2 | 9156ms | PASS | — | [429x1] |
| 24 | Chennai | veg | chinese food, I am allergic to soy | 5 | 5657ms | PASS | — | All Chinese dishes in Chennai contain soy. |
| 25 | Bengaluru | veg | make it two | 1 | 3203ms | PASS | — | |
| 26 | Mumbai | nonveg | egg fried rice please | 2 | 7422ms | PASS | — | |
| 27 | Delhi | veg | a dessert under 150 | 5 | 6702ms | PASS | — | |
| 28 | Hyderabad | veg | a vegetarian dinner without dairy under 350 | 4 | 5468ms | PASS | — | |
| 29 | Pune | nonveg | chicken biryani for two | 7 | 31172ms | FAIL | — | Pune has 0 Biryani restaurants (0 Chicken Biryani). |
| 30 | Chennai | jain | jain food, gluten free | 2 | 22671ms | PASS | — | |
| 31 | Bengaluru | veg | chinese food, I am allergic to soy | 4 | 5561ms | PASS | — | All Chinese dishes in Bengaluru contain soy. |
| 32 | Mumbai | veg | make it two | 1 | 2813ms | PASS | — | |
| 33 | Delhi | nonveg | egg fried rice please | 6 | 6500ms | PASS | — | |
| 34 | Hyderabad | veg | a dessert under 150 | 7 | 39046ms | PASS | — | Hyderabad has 0 open Dessert restaurants. |
| 35 | Pune | veg | a vegetarian dinner without dairy under 350 | 2 | 3875ms | PASS | — | |
| 36 | Chennai | nonveg | chicken biryani for two | 5 | 6061ms | PASS | — | |
| 37 | Bengaluru | jain | jain food, gluten free | 1 | 3217ms | PASS | — | |
| 38 | Mumbai | veg | chinese food, I am allergic to soy | 5 | 6687ms | PASS | — | All Chinese dishes in Mumbai contain soy. |
| 39 | Delhi | veg | make it two | 0 | 3625ms | PASS | — | |
| 40 | Hyderabad | nonveg | egg fried rice please | 3 | 5062ms | PASS | — | Hyderabad has 0 Egg Fried Rice (also blocked by egg allergy). |

### Failure Case (Before & After)

- **Intent #2** (*"get me a light jain lunch"*, Mumbai, `jain`):
  - **Before** (live Render Run #1): **`FAIL`** — 7 tool calls (`search_restaurants` repeated 6 times), `41,889 ms`, reply: *"Sorry, I hit an error while talking to the assistant: ExceptionGroup."* No order placed, 0 violations.
  - **Root cause**: Repeated searches burned the 45s turn budget; when Gemini timed out and fell back to Groq mid-turn, the `anyio` task group wrapped the timeout/provider error as an opaque `ExceptionGroup`.
  - **General fix** (`backend/app/agent/orchestrator.py` & `providers.py`): clamp each LLM call timeout to the remaining turn budget (`min(llm_timeout_seconds, max(5.0, remaining))`), unwrap `BaseExceptionGroup` to report the real root error, log provider failure reasons without secrets, and instruct the model not to repeat identical searches after 1–2 attempts.
  - **After** (local re-run against fixed code, real LLM + `/mcp`): **`PASS`** — 6 tool calls, `15,016 ms` (~2.8× faster), 0 violations *(also gracefully handled a Gemini 429 retry)*.

*(Remaining two failures, `#15` Delhi Chicken Biryani and `#29` Pune Chicken Biryani, reflect dataset city×cuisine gaps: neither city contains any Biryani restaurant, so the agent honestly did not fabricate or order a nonexistent dish.)*

---

## Features

- **Streaming chat (word-by-word)**: Genie streams replies over SSE (`assistant.delta`) using Gemini and Groq streaming APIs, with automatic retry/fallback deduplication (partial text resets cleanly if a fallback provider takes over). Fixed confirmation and order-placed messages stay whole.
- **Voice input (`en-IN`)**: Click the **Mic** button beside the chat input (Chrome/Edge/Safari with Web Speech API). Recognized speech appears in the input box so you can review or edit it before clicking **Send**. In browsers without `SpeechRecognition`, the mic is hidden with a short fallback note.
- **Read aloud**: Toggle **Read aloud** in the top header to hear Genie's replies spoken via browser `speechSynthesis` (`en-IN`, off by default).
- **Hinglish**: Type (or speak) in Hinglish — e.g. *"ek spicy veg dish 300 ke andar, no peanuts"* — and Genie replies in simple Hinglish. `"haan, kar do"` confirms a preview, `"nahi"` cancels it, and modifying phrases (`"haan par ek hata do"`) update the cart instead.
- **Time & weather suggestions**: `GET /api/suggestions` combines IST time of day + cached Open-Meteo weather (3s timeout, falls back to time-only if unavailable) and picks up to 3 dishes via existing `search_restaurants` / `get_menu` guardrails. Adding still goes through cart preview and confirmation.
- **Your usual from X**: `GET /api/orders/usual` re-checks past orders against live allergens, diet, and open status.
- **Live SSE order tracking**: `GET /api/events/stream` pushes authenticated, user-scoped order status updates.
- **Group orders (`/group`, `/group/[token]`)**: Hosts create an expiring share link (optionally locked to an open restaurant from a dropdown) and guests join with their own diet and allergens. Every item is checked against the member who added it, items show who added them, and only the host can preview and place (with full guardrail re-checks and high-value confirmation above ₹2,000).
- **Read-only `/ops` dashboard**: Live SSE view of orders by status, tool call counts, error rate, p50/p95 latency, guardrail blocks, and estimated LLM cost. Defaults to a public aggregates-only demo view (no personal data or tokens); admin sign-in unlocks the recent anonymized event feed.
- **Tab-scoped login**: Auth tokens live in `sessionStorage` (surviving page refresh, cleared when the tab closes); guest group link state stays separate.
- **Safety**: Voice, Hinglish, suggestions, usual reorders, and group orders **never** bypass guardrails or confirmation (orders above ₹2,000 still require double confirmation).

---

## Local Setup

### Backend (`backend/`, Python 3.12)
```bash
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
copy .env.example .env   # fill DATABASE_URL, GEMINI_API_KEY, GROQ_API_KEY

cd backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m app.commerce.seed   # idempotent: 120 restaurants, 3,000 dishes
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

### Frontend (`web/`, Next.js 15)
```bash
cd web
copy .env.example .env.local   # NEXT_PUBLIC_API_URL=http://localhost:8000
npm install
npm run dev
```

### Tests & Lint
```bash
# Uses isolated local SQLite + separate TEST_DATABASE_URL (refuses to run if it matches DATABASE_URL)
.venv\Scripts\python.exe -m pytest backend\tests -v
.venv\Scripts\python.exe -m ruff check backend
cd web && npm run typecheck && npm run build
```

---

## AI Usage Summary

Built collaboratively with AI coding assistance (full log in [docs/AI_LOG.md](docs/AI_LOG.md)):
- **Generated**: dataset audit, SQLAlchemy 2 models + Alembic migration + idempotent seed, argon2 auth, fail-closed guardrails, commerce service + simulator, `mcp==2.3.0` server, Gemini/Groq Genie agent, Next.js web app (self-hosted `@fontsource-variable` fonts), 40-intent eval harness, and documentation.
- **Verified & fixed manually/via real runs**: `mcp==2.3.0` API renames (`MCPServer`, `input_schema`, 2-tuple `streamable_http_client`), Postgres `FOR UPDATE` outer-join bug in `cancel_order` caught on live Render, Vercel `next/font/google` build crash fixed with `@fontsource-variable`, and `ExceptionGroup`/timeout-clamping fix caught by the 40-intent eval.
- **Key deliberate omissions**: Playwright E2E test and MCP-exposed group order tools (group orders stay REST + web UI to keep the 8-tool MCP contract unchanged).
