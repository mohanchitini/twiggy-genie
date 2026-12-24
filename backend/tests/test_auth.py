"""Phase 2 tests: DB safety guard, argon2 auth, hashed tokens, eval tokens, and isolation."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.dependencies import get_admin_user
from app.auth.router import get_eval_rate_limiter
from app.auth.security import hash_token
from app.auth.service import ensure_admin_user, get_user_order_or_none
from app.db import utcnow
from app.models import Confirmation, Order, Restaurant, Token, User
from tests.conftest import assert_safe_test_db


def test_db_safety_guard_blocks_matching_database_url() -> None:
    with pytest.raises(RuntimeError, match="REFUSING TO RUN TESTS"):
        assert_safe_test_db(
            "postgres://u:p@ep-cool.neon.tech/neondb?sslmode=require",
            "postgresql+psycopg://u:p@ep-cool.neon.tech/neondb?sslmode=require",
        )


def test_db_safety_guard_allows_distinct_database_url() -> None:
    assert_safe_test_db(
        "sqlite:///tmp/test.db",
        "postgresql+psycopg://u:p@ep-cool.neon.tech/neondb?sslmode=require",
    )
    assert_safe_test_db(
        "postgresql+psycopg://u:p@ep-test.neon.tech/testdb",
        "postgresql+psycopg://u:p@ep-prod.neon.tech/neondb",
    )


def test_signup_login_logout_and_hashed_secrets(fastapi_app, db_session: Session) -> None:
    client = TestClient(fastapi_app)

    r = client.post(
        "/api/auth/signup",
        json={
            "email": "Alice@Example.com",
            "password": "strongpassword123",
            "name": "Alice",
            "city": "bengaluru",
            "diet": "veg",
            "allergens": ["Peanut", "peanut", "dairy"],
            "budget": 500,
        },
    )
    assert r.status_code == 201
    body = r.json()
    raw_token = body["token"]
    assert body["profile"]["email"] == "alice@example.com"
    assert body["profile"]["city"] == "Bengaluru"
    assert body["profile"]["allergens"] == ["peanut", "dairy"]
    assert body["profile"]["budget"] == 500

    # Password hashed with argon2; raw token is never persisted.
    user = db_session.scalar(select(User).where(User.email == "alice@example.com"))
    assert user is not None
    assert user.password_hash.startswith("$argon2")
    assert "strongpassword123" not in user.password_hash

    tok_row = db_session.scalar(select(Token).where(Token.user_id == user.id))
    assert tok_row is not None
    assert tok_row.token_hash == hash_token(raw_token)
    assert tok_row.token_hash != raw_token

    # Duplicate email rejected
    dup = client.post(
        "/api/auth/signup",
        json={"email": "alice@example.com", "password": "strongpassword123"},
    )
    assert dup.status_code == 409

    # Bad password & unknown user rejected
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "alice@example.com", "password": "wrong"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "nobody@example.com", "password": "wrong"},
        ).status_code
        == 401
    )

    # Profile works with bearer token
    headers = {"Authorization": f"Bearer {raw_token}"}
    assert client.get("/api/profile", headers=headers).status_code == 200
    assert client.get("/api/profile").status_code == 401
    assert client.get("/api/profile", headers={"Authorization": "Basic xyz"}).status_code == 401

    # Logout revokes token immediately
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/profile", headers=headers).status_code == 401


def test_expired_token_is_rejected(fastapi_app, db_session: Session) -> None:
    client = TestClient(fastapi_app)
    r = client.post(
        "/api/eval/token",
        json={"diet": "jain", "allergens": ["gluten"], "city": "Delhi"},
    )
    assert r.status_code == 200
    token = r.json()["token"]
    tok_row = db_session.scalar(select(Token).where(Token.token_hash == hash_token(token)))
    assert tok_row is not None
    tok_row.expires_at = utcnow() - timedelta(minutes=1)
    db_session.commit()

    resp = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_eval_token_supports_all_diets_and_optional_budget(fastapi_app, diet: str) -> None:
    client = TestClient(fastapi_app)
    r = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": ["shellfish"], "city": "Mumbai"},
    )
    assert r.status_code == 200
    token = r.json()["token"]
    prof = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
    assert prof.status_code == 200
    data = prof.json()
    assert data["diet"] == diet
    assert data["city"] == "Mumbai"
    assert data["budget"] is None
    assert 19.0 <= data["lat"] <= 19.2
    assert 72.7 <= data["lng"] <= 73.0


def test_eval_token_rejects_bad_inputs_and_enforces_rate_limit(fastapi_app) -> None:
    client = TestClient(fastapi_app)
    limiter = get_eval_rate_limiter()
    limiter.reset()
    assert (
        client.post(
            "/api/eval/token",
            json={"diet": "keto", "allergens": [], "city": "Pune"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Atlantis"},
        ).status_code
        == 422
    )

    orig_max = limiter.max_requests
    try:
        limiter.max_requests = 2
        limiter.reset()
        assert client.post("/api/eval/token", json={"city": "Pune"}).status_code == 200
        assert client.post("/api/eval/token", json={"city": "Pune"}).status_code == 200
        assert client.post("/api/eval/token", json={"city": "Pune"}).status_code == 429
    finally:
        limiter.max_requests = orig_max
        limiter.reset()


def test_profile_update_and_cross_user_isolation(fastapi_app, db_session: Session) -> None:
    client = TestClient(fastapi_app)
    tok_a = client.post("/api/eval/token", json={"diet": "veg", "city": "Bengaluru"}).json()[
        "token"
    ]
    tok_b = client.post("/api/eval/token", json={"diet": "nonveg", "city": "Pune"}).json()[
        "token"
    ]
    prof_a = client.get("/api/profile", headers={"Authorization": f"Bearer {tok_a}"}).json()
    prof_b = client.get("/api/profile", headers={"Authorization": f"Bearer {tok_b}"}).json()
    assert prof_a["user_id"] != prof_b["user_id"]

    # User A updating profile never touches User B
    upd = client.patch(
        "/api/profile",
        headers={"Authorization": f"Bearer {tok_a}"},
        json={"address": "New Indiranagar", "budget": 700, "allergens": ["soy"]},
    )
    assert upd.status_code == 200
    assert upd.json()["address"] == "New Indiranagar"
    assert upd.json()["budget"] == 700
    b_after = client.get("/api/profile", headers={"Authorization": f"Bearer {tok_b}"}).json()
    assert b_after["address"] == prof_b["address"]
    assert b_after["budget"] is None

    # User A cannot read User B's order via ownership-scoped helper
    rest = Restaurant(
        id="R001",
        name="R1",
        city="Pune",
        cuisine="South Indian",
        description="",
        lat=18.5,
        lng=73.85,
        rating=4.5,
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )
    conf = Confirmation(
        id="cnf_b",
        user_id=prof_b["user_id"],
        restaurant_id="R001",
        cart_hash="abc",
        address_snapshot={"address": "Pune"},
        items_snapshot=[],
        subtotal=200,
        delivery_fee=0,
        tax=0,
        total=200,
        eta_minutes=20,
        requires_extra_confirmation=False,
        expires_at=utcnow() + timedelta(minutes=10),
    )
    order_b = Order(
        id="ord_b",
        user_id=prof_b["user_id"],
        restaurant_id="R001",
        confirmation_id="cnf_b",
        status="PLACED",
        address_snapshot={"address": "Pune"},
        subtotal=200,
        delivery_fee=0,
        tax=0,
        total=200,
        eta_minutes=20,
    )
    db_session.add_all([rest, conf, order_b])
    db_session.commit()

    assert get_user_order_or_none(db_session, prof_b["user_id"], "ord_b") is not None
    assert get_user_order_or_none(db_session, prof_a["user_id"], "ord_b") is None


def test_admin_dependency_enforces_is_admin(fastapi_app, db_session: Session) -> None:
    @fastapi_app.get("/_test_admin_only")
    def _admin_only(_: User = Depends(get_admin_user)):  # noqa: B008
        return {"admin": True}

    client = TestClient(fastapi_app)
    regular_tok = client.post("/api/eval/token", json={"city": "Chennai"}).json()["token"]
    resp_user = client.get(
        "/_test_admin_only", headers={"Authorization": f"Bearer {regular_tok}"}
    )
    assert resp_user.status_code == 403

    ensure_admin_user(db_session, "admin@test.local", "adminpass123")
    login = client.post(
        "/api/auth/login",
        json={"email": "admin@test.local", "password": "adminpass123"},
    )
    assert login.status_code == 200
    admin_tok = login.json()["token"]
    resp_admin = client.get(
        "/_test_admin_only", headers={"Authorization": f"Bearer {admin_tok}"}
    )
    assert resp_admin.status_code == 200
