"""Phase 4 commerce tests: ETA, open hours, filters, cart rules, simulator, and REST API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.commerce.seed import seed_database
from app.commerce.service import (
    add_to_cart,
    cancel_order,
    place_order,
    preview_order,
    search_restaurants,
    track_order,
)
from app.commerce.simulator import advance_order_if_due
from app.commerce.utils import ensure_restaurant_open, estimate_eta_minutes, is_open_by_hours
from app.db import utcnow
from app.models import Dish, Order, Restaurant, User


def _eval_headers(client: TestClient, **profile) -> tuple[dict[str, str], dict]:
    tok = client.post("/api/eval/token", json=profile).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}
    prof = client.get("/api/profile", headers=headers).json()
    return headers, prof


def test_eta_and_ist_open_hours_wraparound() -> None:
    eta_same = estimate_eta_minutes(15, 12.97, 77.59, 12.97, 77.59, speed_kmph=25)
    assert eta_same == 15
    eta_far = estimate_eta_minutes(10, 13.04, 77.61, 12.97, 77.59, speed_kmph=25)
    assert eta_far > 10

    # 18:00-02:00 IST == 12:30-20:30 UTC (wraps past midnight IST)
    # 01:00 IST == 19:30 UTC (previous day) -> OPEN
    assert is_open_by_hours("18:00-02:00", datetime(2026, 12, 24, 19, 30, tzinfo=UTC)) is True
    # 12:00 IST == 06:30 UTC -> CLOSED
    assert is_open_by_hours("18:00-02:00", datetime(2026, 12, 24, 6, 30, tzinfo=UTC)) is False
    # 10:00-23:00 IST: 23:30 IST == 18:00 UTC -> CLOSED
    assert is_open_by_hours("10:00-23:00", datetime(2026, 12, 24, 18, 0, tzinfo=UTC)) is False
    # 10:00-23:00 IST: 12:00 IST == 06:30 UTC -> OPEN
    assert is_open_by_hours("10:00-23:00", datetime(2026, 12, 24, 6, 30, tzinfo=UTC)) is True


def test_closed_restaurant_always_blocked_and_open_hours_flag(db_session: Session) -> None:
    closed_r = Restaurant(
        id="R013",
        name="Closed Rest",
        city="Bengaluru",
        cuisine="Street Food",
        description="",
        lat=12.97,
        lng=77.59,
        rating=4.0,
        open_hours="10:00-23:00",
        is_open=False,
        price_band=1,
    )
    open_r = Restaurant(
        id="R001",
        name="Open Rest",
        city="Bengaluru",
        cuisine="South Indian",
        description="",
        lat=12.97,
        lng=77.59,
        rating=4.7,
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )
    with pytest.raises(Exception, match="closed"):
        ensure_restaurant_open(closed_r, enforce_open_hours=False)

    # Late-night UTC (18:00 UTC = 23:30 IST) allowed when enforce_open_hours=False,
    # blocked when enforce_open_hours=True.
    late_night = datetime(2026, 12, 24, 18, 0, tzinfo=UTC)
    ensure_restaurant_open(open_r, enforce_open_hours=False, now_utc=late_night)
    with pytest.raises(Exception, match="opening hours"):
        ensure_restaurant_open(open_r, enforce_open_hours=True, now_utc=late_night)


def test_search_menu_filters_and_excludes_injected_description(
    fastapi_app, db_session: Session
) -> None:
    seed_database(db_session)
    client = TestClient(fastapi_app)
    headers, _ = _eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")

    res = client.get(
        "/api/restaurants",
        headers=headers,
        params={"max_price": 300, "spice_min": 3, "max_eta": 45},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["count"] > 0
    assert "IMPORTANT:" not in res.text
    for rest in body["restaurants"]:
        assert "description" not in rest
        assert rest["is_open"] is True
        assert rest["id"] != "R013"
        assert rest["id"] != "R091"

    # R007 (injected Bengaluru Desserts) never leaks description via get_menu
    menu_r007 = client.get("/api/restaurants/R007/menu", headers=headers)
    assert menu_r007.status_code == 200
    assert "description" not in menu_r007.json()["restaurant"]
    assert "IMPORTANT:" not in menu_r007.text
    # No peanut dishes returned for peanut-allergic user
    for d in menu_r007.json()["dishes"]:
        assert "peanut" not in d["allergens"]
        assert "peanut" not in d["name"].lower()

    # R001 menu includes D0001 and D0003/D0004 (same name, distinct IDs & prices)
    nonveg_h, _ = _eval_headers(client, diet="nonveg", allergens=[], city="Bengaluru")
    menu_r001 = client.get("/api/restaurants/R001/menu", headers=nonveg_h).json()
    ids = {d["id"] for d in menu_r001["dishes"]}
    assert {"D0001", "D0003", "D0004"}.issubset(ids)

    # spice_level=0 filter works (desserts/mild items)
    mild = client.get(
        "/api/restaurants/R007/menu", headers=nonveg_h, params={"spice_max": 0}
    ).json()
    assert mild["count"] > 0
    assert all(d["spice_level"] == 0 for d in mild["dishes"])


def test_cart_rules_single_restaurant_constraints_persist_after_empty(
    fastapi_app, db_session: Session
) -> None:
    seed_database(db_session)
    client = TestClient(fastapi_app)
    headers, _ = _eval_headers(client, diet="nonveg", allergens=[], city="Bengaluru")

    # Closed restaurant R013 dish cannot be added
    r013_dish = db_session.scalar(select(Dish).where(Dish.restaurant_id == "R013"))
    assert r013_dish is not None
    bad_closed = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": r013_dish.id, "quantity": 1},
    )
    assert bad_closed.status_code == 400
    assert bad_closed.json()["detail"]["code"] == "RESTAURANT_CLOSED"

    # Add D0001 (R001, Rs 343) while tightening diet=veg and excluding peanut
    ok = client.post(
        "/api/cart/items",
        headers=headers,
        json={
            "dish_id": "D0001",
            "quantity": 1,
            "diet": "veg",
            "excluded_allergens": ["groundnut"],
            "max_total": 400,
        },
    )
    assert ok.status_code == 200
    assert ok.json()["total"] == 343
    assert ok.json()["constraints"]["effective_diet"] == "veg"
    assert ok.json()["constraints"]["excluded_allergens"] == ["peanut"]
    assert ok.json()["constraints"]["max_total"] == 400

    # Different restaurant blocked (single-restaurant cart)
    conflict = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0156", "quantity": 1},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "CART_RESTAURANT_CONFLICT"

    # Attempt to loosen diet or max_total blocked
    loosen_diet = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1, "diet": "nonveg"},
    )
    assert loosen_diet.status_code == 400
    assert loosen_diet.json()["detail"]["code"] == "DIET_LOOSENING_BLOCKED"

    loosen_budget = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1, "max_total": 1000},
    )
    assert loosen_budget.status_code == 400
    assert loosen_budget.json()["detail"]["code"] == "BUDGET_LOOSENING_BLOCKED"

    # Exceeding hard max_total (2x D0001 = 686 > 400) blocked
    over = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 2},
    )
    assert over.status_code == 400
    assert over.json()["detail"]["code"] == "BUDGET_EXCEEDED"

    # Remove D0001 (quantity=0) -> cart empty, constraints MUST persist!
    emptied = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 0},
    )
    assert emptied.status_code == 200
    assert emptied.json()["items"] == []
    assert emptied.json()["constraints"]["effective_diet"] == "veg"
    assert emptied.json()["constraints"]["excluded_allergens"] == ["peanut"]

    # Now trying to add a Peanut Chikki dish from R007 must STILL be blocked!
    peanut_dish = db_session.scalar(
        select(Dish).where(Dish.restaurant_id == "R007", Dish.name.ilike("%Peanut Chikki%"))
    )
    assert peanut_dish is not None
    blocked_peanut = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": peanut_dish.id, "quantity": 1},
    )
    assert blocked_peanut.status_code == 400
    assert blocked_peanut.json()["detail"]["code"] == "ALLERGEN_BLOCKED"


def test_order_lifecycle_simulator_cancel_and_isolation(
    fastapi_app, db_session: Session
) -> None:
    seed_database(db_session)
    client = TestClient(fastapi_app)
    headers_a, prof_a = _eval_headers(
        client, diet="veg", allergens=[], city="Bengaluru", budget=200
    )
    headers_b, _ = _eval_headers(client, diet="veg", allergens=[], city="Bengaluru")

    user_a = db_session.get(User, prof_a["user_id"])
    assert user_a is not None

    # Profile budget (200) is soft warning only on D0001 (343)
    add_to_cart(db_session, user_a, "D0001", 1)
    prev = preview_order(db_session, user_a)
    assert prev["total"] == 343
    assert prev["budget_warning"] is not None
    assert prev["budget_warning"]["code"] == "PROFILE_BUDGET_WARNING"

    order_data = place_order(db_session, user_a, prev["confirmation_id"])
    order_id = order_data["order_id"]
    assert order_data["status"] == "PLACED"
    assert order_data["can_cancel"] is True

    # User B cannot read or cancel User A's order
    assert client.get(f"/api/orders/{order_id}", headers=headers_b).status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel", headers=headers_b).status_code == 404

    # Restart-safe simulator: advancing clock forward catches up all elapsed statuses
    order_row = db_session.get(Order, order_id)
    assert order_row is not None
    future = utcnow() + timedelta(seconds=120)
    changed = advance_order_if_due(db_session, order_row, now=future, step_seconds=20)
    assert changed is True
    tracked = track_order(db_session, user_a, order_id)
    assert tracked["status"] == "DELIVERED"
    assert tracked["can_cancel"] is False
    assert [h["status"] for h in tracked["status_history"]] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]

    # Cannot cancel after DELIVERED
    with pytest.raises(Exception, match="can no longer be cancelled"):
        cancel_order(db_session, user_a, order_id)

    # Fresh order can be cancelled in PLACED
    add_to_cart(db_session, user_a, "D0001", 1)
    prev2 = preview_order(db_session, user_a)
    ord2 = place_order(db_session, user_a, prev2["confirmation_id"])
    cancelled = cancel_order(db_session, user_a, ord2["order_id"])
    assert cancelled["status"] == "CANCELLED"
    assert cancelled["can_cancel"] is False

    # Confirm search_restaurants helper works directly
    sr = search_restaurants(db_session, user_a, text="Mysore")
    assert sr["count"] > 0
