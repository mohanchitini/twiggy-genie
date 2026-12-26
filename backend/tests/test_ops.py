"""Tests for read-only /ops dashboard: admin auth and PII-free aggregate demo view."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.auth.service import ensure_admin_user
from app.commerce.seed import seed_database
from app.commerce.service import add_to_cart, place_order, preview_order
from app.models import Event, User
from app.ops import router as ops_router


def test_ops_admin_endpoints_enforce_auth_and_role(fastapi_app, db_session: Session) -> None:
    client = TestClient(fastapi_app)
    assert client.get("/api/ops/summary").status_code == 401
    assert client.get("/api/ops/stream?once=true").status_code == 401

    reg_tok = client.post("/api/eval/token", json={"city": "Bengaluru"}).json()["token"]
    assert (
        client.get("/api/ops/summary", headers={"Authorization": f"Bearer {reg_tok}"}).status_code
        == 403
    )
    assert (
        client.get(
            "/api/ops/stream?once=true", headers={"Authorization": f"Bearer {reg_tok}"}
        ).status_code
        == 403
    )

    ensure_admin_user(db_session, "admin@ops.local", "adminpass123")
    admin_tok = client.post(
        "/api/auth/login",
        json={"email": "admin@ops.local", "password": "adminpass123"},
    ).json()["token"]
    ok = client.get("/api/ops/summary", headers={"Authorization": f"Bearer {admin_tok}"})
    assert ok.status_code == 200
    body = ok.json()
    assert body["mode"] == "admin"
    assert "recent_events" in body


def test_ops_demo_view_returns_aggregates_only_with_zero_pii(
    fastapi_app, db_engine, db_session: Session, monkeypatch
) -> None:
    seed_database(db_session)
    factory = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(ops_router, "get_session_factory", lambda: factory)

    client = TestClient(fastapi_app)
    signup = client.post(
        "/api/auth/signup",
        json={
            "email": "secret-alice@example.com",
            "password": "secretpassword99",
            "name": "Alice Private",
            "address": "42 Secret Lane, Bengaluru",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanut"],
        },
    ).json()
    tok = signup["token"]
    uid = signup["profile"]["user_id"]
    user = db_session.get(User, uid)
    assert user is not None

    add_to_cart(db_session, user, "D0001", 1)
    prev = preview_order(db_session, user)
    order = place_order(db_session, user, prev["confirmation_id"])

    db_session.add_all(
        [
            Event(
                event_type="tool.called",
                user_id=uid,
                tool_name="search_restaurants",
                status="ok",
                latency_ms=120,
                payload={"args": {"text": "secret-alice@example.com"}},
            ),
            Event(
                event_type="tool.called",
                user_id=uid,
                tool_name="add_to_cart",
                status="error",
                error_code="ALLERGEN_BLOCKED",
                latency_ms=45,
                payload={"args": {"dish_id": "D0156"}},
            ),
            Event(
                event_type="guardrail.blocked",
                user_id=uid,
                error_code="ALLERGEN_BLOCKED",
                payload={"message": "blocked for Alice Private"},
            ),
            Event(
                event_type="llm.usage",
                user_id=uid,
                payload={
                    "provider": "gemini",
                    "prompt_tokens": 1000,
                    "completion_tokens": 200,
                    "estimated_cost_usd": 0.00018,
                },
            ),
        ]
    )
    db_session.commit()

    resp = client.get("/api/ops/demo/summary")
    assert resp.status_code == 200
    raw = resp.text
    data = resp.json()

    assert data["mode"] == "demo"
    assert "recent_events" not in data
    assert data["orders_by_status"]["PLACED"] == 1
    assert data["tool_calls"]["total"] == 2
    assert data["tool_calls"]["errors"] == 1
    assert data["tool_calls"]["error_rate_pct"] == 50.0
    assert data["tool_calls"]["latency_p50_ms"] == 45
    assert data["tool_calls"]["latency_p95_ms"] == 120
    assert data["guardrail_blocks"]["by_code"]["ALLERGEN_BLOCKED"] == 1
    assert data["llm"]["prompt_tokens"] == 1000
    assert data["llm"]["completion_tokens"] == 200
    assert data["llm"]["estimated_cost_usd"] == 0.00018

    # Strict zero-PII & zero-token assertion
    for forbidden in (
        "secret-alice@example.com",
        "Alice Private",
        "42 Secret Lane",
        tok,
        uid,
        order["order_id"],
        prev["confirmation_id"],
        "recent_events",
    ):
        assert forbidden not in raw

    # Demo SSE stream works publicly and also contains zero PII
    sse_resp = client.get("/api/ops/demo/stream?once=true")
    assert sse_resp.status_code == 200
    assert "text/event-stream" in sse_resp.headers["content-type"]
    assert "secret-alice@example.com" not in sse_resp.text
    assert tok not in sse_resp.text
