"""Tests for 'your usual from X' (G2) with live allergen, diet, and open-status re-checks."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.commerce.seed import seed_database
from app.commerce.service import add_to_cart, cancel_order, place_order, preview_order
from app.models import Dish, Restaurant, User


def _new_user(client: TestClient, **profile) -> tuple[dict[str, str], dict]:
    tok = client.post("/api/eval/token", json=profile).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}
    prof = client.get("/api/profile", headers=headers).json()
    return headers, prof


def test_usual_order_rechecks_allergens_diet_and_open_status(
    fastapi_app, db_session: Session
) -> None:
    seed_database(db_session)
    client = TestClient(fastapi_app)
    headers_a, prof_a = _new_user(client, diet="nonveg", allergens=[], city="Bengaluru")
    headers_b, _ = _new_user(client, diet="veg", allergens=[], city="Bengaluru")
    user_a = db_session.get(User, prof_a["user_id"])
    assert user_a is not None

    # No past orders yet
    empty = client.get("/api/orders/usual", headers=headers_a)
    assert empty.status_code == 200
    assert empty.json()["found"] is False

    # Place a cancelled order at R001 -> must be ignored
    add_to_cart(db_session, user_a, "D0001", 1)
    p0 = preview_order(db_session, user_a)
    o0 = place_order(db_session, user_a, p0["confirmation_id"])
    cancel_order(db_session, user_a, o0["order_id"])
    assert client.get("/api/orders/usual", headers=headers_a).json()["found"] is False

    # Place a real order containing Peanut Chikki at R007 (while non-allergic)
    peanut_dish = db_session.scalar(
        select(Dish).where(Dish.restaurant_id == "R007", Dish.name.ilike("%Peanut Chikki%"))
    )
    assert peanut_dish is not None
    add_to_cart(db_session, user_a, peanut_dish.id, 1)
    p1 = preview_order(db_session, user_a)
    place_order(db_session, user_a, p1["confirmation_id"])

    # Initially safe & reorderable
    usual_ok = client.get(
        "/api/orders/usual", headers=headers_a, params={"restaurant": "Dosa Junction 7"}
    ).json()
    assert usual_ok["found"] is True
    assert usual_ok["restaurant"]["id"] == "R007"
    assert usual_ok["can_reorder"] is True
    assert len(usual_ok["items_safe"]) == 1
    assert usual_ok["items_blocked"] == []
    assert "description" not in usual_ok["restaurant"]

    # Cross-user isolation: User B never sees User A's usual
    assert client.get("/api/orders/usual", headers=headers_b).json()["found"] is False

    # User develops a peanut allergy -> usual dish MUST now be blocked!
    client.patch("/api/profile", headers=headers_a, json={"allergens": ["peanut"]})
    usual_all = client.get("/api/orders/usual", headers=headers_a).json()
    assert usual_all["can_reorder"] is False
    assert usual_all["items_safe"] == []
    assert usual_all["items_blocked"][0]["reason"]["code"] == "ALLERGEN_BLOCKED"

    # Clear allergy, switch to R001 non-jain dish D0001, then switch diet to jain -> blocked!
    client.patch("/api/profile", headers=headers_a, json={"allergens": [], "diet": "veg"})
    add_to_cart(db_session, user_a, "D0001", 1)
    p2 = preview_order(db_session, user_a)
    place_order(db_session, user_a, p2["confirmation_id"])
    add_to_cart(db_session, user_a, "D0001", 1)
    p3 = preview_order(db_session, user_a)
    place_order(db_session, user_a, p3["confirmation_id"])

    client.patch("/api/profile", headers=headers_a, json={"diet": "jain"})
    usual_jain = client.get("/api/orders/usual", headers=headers_a).json()
    assert usual_jain["restaurant"]["id"] == "R001"
    assert usual_jain["order_count"] == 2
    assert usual_jain["can_reorder"] is False
    assert usual_jain["items_blocked"][0]["reason"]["code"] == "DIET_VIOLATION"

    # Closed restaurant -> cannot reorder even if dish passes diet!
    client.patch("/api/profile", headers=headers_a, json={"diet": "veg"})
    r001 = db_session.get(Restaurant, "R001")
    assert r001 is not None
    r001.is_open = False
    db_session.commit()
    usual_closed = client.get("/api/orders/usual", headers=headers_a).json()
    assert usual_closed["is_open_for_order"] is False
    assert usual_closed["can_reorder"] is False
    assert usual_closed["closed_reason"]["code"] == "RESTAURANT_CLOSED"
