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
