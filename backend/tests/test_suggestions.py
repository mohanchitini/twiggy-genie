"""Tests for time-of-day (IST) and Open-Meteo weather suggestions."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.commerce import suggestions as suggestions_mod
from app.commerce.seed import seed_database
from app.commerce.service import add_to_cart


def _eval_headers(client: TestClient, **profile) -> dict[str, str]:
    tok = client.post("/api/eval/token", json=profile).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_suggestions_require_auth(fastapi_app) -> None:
    client = TestClient(fastapi_app)
    assert client.get("/api/suggestions").status_code == 401


def test_suggestions_rainy_evening_mumbai_and_cache(
    fastapi_app, db_session: Session, monkeypatch
) -> None:
    seed_database(db_session)
    suggestions_mod.clear_weather_cache()
    client = TestClient(fastapi_app)

    calls = 0

    def _fake_get(url, params=None, timeout=3.0):
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "current": {
                    "temperature_2m": 26.2,
                    "precipitation": 2.4,
                    "weather_code": 61,
                }
            },
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(suggestions_mod.httpx, "get", _fake_get)
    # 17:30 IST == 12:00 UTC (evening slot)
    monkeypatch.setattr(
        suggestions_mod,
        "classify_time_slot",
        lambda now_utc=None: ("evening", "evening"),
    )

    headers = _eval_headers(client, diet="veg", allergens=["peanut"], city="Mumbai", budget=400)
    r1 = client.get("/api/suggestions", headers=headers)
    assert r1.status_code == 200
    body = r1.json()
    assert body["reason"] == "Rainy evening in Mumbai"
    assert body["weather_used"] is True
    assert body["weather"]["condition"] == "rainy"
    assert 1 <= len(body["suggestions"]) <= 3
    assert "IMPORTANT:" not in r1.text
    for item in body["suggestions"]:
        assert item["veg_type"] == "veg"
        assert "peanut" not in item["allergens"]
        assert "peanut" not in item["name"].lower()
        assert item["price"] <= 400
        assert "description" not in item

    # Second call reuses in-memory cache (Open-Meteo called only once)
    r2 = client.get("/api/suggestions", headers=headers)
    assert r2.status_code == 200
    assert calls == 1


def test_suggestions_weather_failure_falls_back_to_time_only(
    fastapi_app, db_session: Session, monkeypatch
) -> None:
    seed_database(db_session)
    suggestions_mod.clear_weather_cache()
    client = TestClient(fastapi_app)

    def _timeout_get(url, params=None, timeout=3.0):
        raise httpx.TimeoutException("Open-Meteo timed out")

    monkeypatch.setattr(suggestions_mod.httpx, "get", _timeout_get)
    monkeypatch.setattr(
        suggestions_mod,
        "classify_time_slot",
        lambda now_utc=None: ("morning", "morning"),
    )

    headers = _eval_headers(client, diet="jain", allergens=[], city="Bengaluru")
    resp = client.get("/api/suggestions", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["weather_used"] is False
    assert body["weather"] is None
    assert body["reason"] == "Morning in Bengaluru"
    assert 1 <= len(body["suggestions"]) <= 3
    for item in body["suggestions"]:
        assert item["veg_type"] == "veg"
        assert item["jain_friendly"] is True
        assert item["restaurant_id"] not in {"R013", "R091"}  # closed restaurants excluded


def test_suggestions_respect_hard_cart_budget_and_time_slots(
    fastapi_app, db_session: Session, monkeypatch
) -> None:
    seed_database(db_session)
    suggestions_mod.clear_weather_cache()
    assert suggestions_mod.classify_time_slot(datetime(2026, 12, 26, 3, 0, tzinfo=UTC))[0] == (
        "morning"
    )
    assert suggestions_mod.classify_time_slot(datetime(2026, 12, 26, 8, 0, tzinfo=UTC))[0] == (
        "afternoon"
    )
    assert suggestions_mod.classify_time_slot(datetime(2026, 12, 26, 12, 0, tzinfo=UTC))[0] == (
        "evening"
    )
    assert suggestions_mod.classify_time_slot(datetime(2026, 12, 26, 15, 0, tzinfo=UTC))[0] == (
        "dinner"
    )
    assert suggestions_mod.classify_time_slot(datetime(2026, 12, 26, 18, 30, tzinfo=UTC))[0] == (
        "late_night"
    )

    monkeypatch.setattr(suggestions_mod, "fetch_open_meteo_weather", lambda c, la, ln: None)
    client = TestClient(fastapi_app)
    headers = _eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    prof = client.get("/api/profile", headers=headers).json()
    from app.models import User

    user = db_session.get(User, prof["user_id"])
    assert user is not None
    # Apply a hard max_total=220 via cart
    add_to_cart(db_session, user, "D0001", 0, max_total=220)

    body = client.get("/api/suggestions", headers=headers).json()
    assert body["max_price_applied"] == 220
    for item in body["suggestions"]:
        assert item["price"] <= 220
        assert "peanut" not in item["allergens"]
