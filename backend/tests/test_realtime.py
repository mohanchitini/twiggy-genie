"""Tests for authenticated user-scoped order status SSE stream."""

from __future__ import annotations

import json
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.commerce.seed import seed_database
from app.commerce.service import add_to_cart, place_order, preview_order
from app.db import utcnow
from app.models import Order, User
from app.realtime import router as realtime_router


def _parse_sse(body: str) -> list[tuple[str, dict]]:
    out = []
    ev = None
    data_lines: list[str] = []
    for line in body.splitlines():
        if line.startswith("event:"):
            ev = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
        elif line == "" and ev:
            out.append((ev, json.loads("\n".join(data_lines))))
            ev = None
            data_lines = []
    return out


def test_order_events_stream_requires_auth(fastapi_app) -> None:
    client = TestClient(fastapi_app)
    assert client.get("/api/events/stream?once=true").status_code == 401
    assert (
        client.get(
            "/api/events/stream?once=true",
            headers={"Authorization": "Bearer invalid"},
        ).status_code
        == 401
    )


def test_order_events_stream_is_user_scoped_and_advances_due_orders(
    fastapi_app, db_engine, db_session: Session, monkeypatch
) -> None:
    seed_database(db_session)
    factory = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(realtime_router, "get_session_factory", lambda: factory)

    client = TestClient(fastapi_app)
    tok_a = client.post("/api/eval/token", json={"diet": "veg", "city": "Bengaluru"}).json()[
        "token"
    ]
    tok_b = client.post("/api/eval/token", json={"diet": "veg", "city": "Bengaluru"}).json()[
        "token"
    ]
    prof_a = client.get("/api/profile", headers={"Authorization": f"Bearer {tok_a}"}).json()
    user_a = db_session.get(User, prof_a["user_id"])
    assert user_a is not None

    add_to_cart(db_session, user_a, "D0001", 1)
    prev = preview_order(db_session, user_a)
    order = place_order(db_session, user_a, prev["confirmation_id"])
    oid = order["order_id"]

    # User A sees own order
    r_a = client.get(
        "/api/events/stream?once=true",
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    assert r_a.status_code == 200
    assert "text/event-stream" in r_a.headers["content-type"]
    ev_a = _parse_sse(r_a.text)
    assert ev_a[0][0] == "order.snapshot"
    assert [o["order_id"] for o in ev_a[0][1]["orders"]] == [oid]
    assert ev_a[0][1]["orders"][0]["status"] == "PLACED"

    # User B sees NO orders from User A
    r_b = client.get(
        "/api/events/stream?once=true",
        headers={"Authorization": f"Bearer {tok_b}"},
    )
    assert r_b.status_code == 200
    ev_b = _parse_sse(r_b.text)
    assert ev_b[0][0] == "order.snapshot"
    assert ev_b[0][1]["orders"] == []

    # After elapsed simulator timestamp, stream lazily catches up and emits updated status
    ord_row = db_session.get(Order, oid)
    assert ord_row is not None
    ord_row.created_at = utcnow() - timedelta(minutes=5)
    ord_row.next_transition_at = utcnow() - timedelta(minutes=4)
    db_session.commit()

    r_a2 = client.get(
        "/api/events/stream?once=true",
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    ev_a2 = _parse_sse(r_a2.text)
    assert ev_a2[0][1]["orders"][0]["status"] == "DELIVERED"
