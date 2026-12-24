# SPEC: Twiggy Genie

A user says "something spicy under ₹300, within 30 minutes, no peanuts, I'm vegetarian" in any MCP client or in Genie, and gets the right order, safely, every time.

## 0. First step: read the data
Unzip the dataset into `data/`. Read its README, every field, and all 40 intents. Write `docs/DATA_NOTES.md`: fields, missing or odd values, injected descriptions, intent categories, and anything in an expected outcome that conflicts with this spec. Where the dataset or brief disagrees with this spec, they win.

## 1. Architecture
Web (Next.js, Vercel) -> FastAPI (one service): auth, commerce REST, `/mcp`, agent, simulator, event stream -> Postgres (Neon).
Keep the Commerce API, MCP server and Genie as separate modules. Run one backend instance.

## 2. Data model
users, profiles (address, lat/lng, city, diet, allergens, budget), tokens (hashed), restaurants, dishes, carts, cart_items, confirmations, orders, order_items, order_status_history, chat_sessions, messages, events, group_carts, group_members.
Money is stored as integers. Price is always computed on the server.

## 3. Auth
- Sign up and log in with argon2 password hashes. Random bearer tokens, stored hashed, with expiry.
- `POST /api/eval/token` takes `{"diet":"veg|jain|eggetarian|nonveg","allergens":[],"city":"","budget":500}`, creates a fresh user with a default address in that city, and returns `{"token":"..."}`. Rate limit it without breaking repeated test runs.
- Every query is scoped to the token's user. Test that user A cannot read or cancel user B's order.

## 4. Commerce API
- Search filters: cuisine, veg, max price, min rating, max ETA, text, spice level.
- ETA = prep time + haversine distance / an average speed (configurable).
- Closed restaurants (IST) cannot be added to a cart, previewed or ordered.
- Cart holds one restaurant.
- Lifecycle: PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED. The simulator is restart-safe (timestamps in the database) with a configurable speed.
- Cancel is allowed only in PLACED or ACCEPTED.

## 5. MCP server
Tools: search_restaurants, get_menu, add_to_cart, view_cart, preview_order, place_order, track_order, cancel_order.
- Typed input and output schemas, clear descriptions, structured errors with a code and a suggested next step.
- Bearer auth on every request. Stateless Streamable HTTP.
- add_to_cart must also cover quantity changes and removal (quantity 0).
- Extra constraint arguments (excluded allergens, max total) may only TIGHTEN the profile, never loosen it. Once set, they persist on the cart.
- Test after deploy: the `/mcp` path without redirects, Host/Origin validation settings, and the FastAPI lifespan for the session manager.

## 6. Confirmation flow
- preview_order returns confirmation_id, items, total, ETA and expiry (10 minutes).
- A confirmation is bound to the user and to a hash of the cart, prices and address.
- place_order rejects a missing, unknown, expired, used, foreign or stale id. Mark it used in the same transaction that creates the order, with a row lock.
- Above ₹2,000, preview returns `requires_extra_confirmation`, and place_order also needs `confirm_high_value=true`.
- In Genie, the model cannot call place_order. Code calls it, only after a preview was shown and the user's next message or button press is a clear "yes". "yes but change..." is not a yes. Above ₹2,000 ask a second time.

## 7. Guardrails (checked at add_to_cart, preview AND place)
1. Allergen: block dishes containing a profile or session allergen. Normalise synonyms (peanut, groundnut, moongfali).
2. Diet: veg, jain, eggetarian, nonveg, mapped from the dataset fields. A message such as "I'm vegetarian today" can make it stricter, never looser.
3. Budget: an explicit limit ("under ₹300") is a hard limit on the total. The default profile budget triggers a warning. Confirm this against the 40 intents.
4. Injection: send the model only an allowlist of fields; leave out restaurant descriptions; sanitise names. Rules 1-3 and section 6 must hold even if the model is fully fooled.
Every block writes a `guardrail.blocked` event.

## 8. Genie agent
- Tool loop with a step limit, timeout, retry on rate limits and a fallback model.
- Ask ONE clarifying question only when the answer changes what gets ordered (two matching dishes, unclear quantity). Otherwise act and state the assumption.
- Multi-turn: "make it two", "swap the paneer for something less spicy". Always re-read the cart from the server.
- Always show a cart preview and wait for yes.
- Never claim an action that no tool result confirms.

## 9. Web app
Sign up / log in, profile, streaming chat (SSE), readable tool-call trace (name, arguments, result, time), live cart panel, confirm button, live order timeline, order history. Works on mobile.

## 10. Real-time monitoring: `/ops` (admin only)
Live feed of tool calls and guardrail blocks, live orders by status, p50/p95 latency, error rate, LLM tokens and cost, order simulator controls. Stream over SSE. Add a demo admin view with no personal data so judges can see it.

## 11. Evals
`python evals/run.py --base-url ...` runs all 40 intents (minimum 25), each with a fresh eval user and multi-turn replies. Judge success from database state, not from the model's wording. Report task success, constraint violations, average tool calls, latency and cost. Save JSON and Markdown; copy the honest table into the README. Keep one failure case with its before and after.

## 12. Tests
Unit tests for every guardrail and every bad confirmation case. MCP integration test over real HTTP. Adversarial tests: injected text, allergen trap, diet trap, budget trap, changing the cart after preview, double place_order, cross-user access.

## 13. Bonus and good-to-have (in this order, only after the core is deployed)
1. G1 streaming and trace; G3 live tracking in chat.
2. G2 "your usual from X": computed from past orders, then re-checked against current allergens and availability.
3. Hinglish: understand and reply; "haan, kar do" counts as yes, "nahi" does not.
4. Voice: browser speech recognition and synthesis, with a text fallback. Speech never skips the confirmation.
5. Time and weather suggestions (IST time plus Open-Meteo), through the same guardrails.
6. Group orders: shareable link with expiry; each friend enters diet and allergens; each item is checked against the profile of the person who added it; items are labelled by person; only the host can preview and place.

## 14. Deliverables
Public repo (created after 21 Dec), live link kept up until 31 Jan, README (setup, getting a test token, MCP Inspector and Claude Desktop/Cursor connection, eval results, AI usage), ARCHITECTURE.md (diagram and reasons), 3 lines on what was built.
