"""Group orders tests executed on real Postgres (Neon test branch TEST_DATABASE_URL).

Covers additive migration 0002_group_orders, expired links, per-guest allergen
and diet checks, host-only preview/place, re-checks at preview & place, stale
confirmation detection, and high-value double confirmation.
"""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect
from sqlalchemy.orm import Session, sessionmaker

from app.commerce.seed import seed_database
from app.db import get_db, utcnow
from app.main import create_app
from app.models import GroupCart, GroupMember, Restaurant


def _make_pg_client(pg_engine: Engine, pg_session_factory: sessionmaker[Session]) -> TestClient:
    assert pg_engine.dialect.name == "postgresql"
    app = create_app(start_background_tasks=False, mount_mcp=False)

    def _override_db():
        s = pg_session_factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def test_pg_group_tables_exist_additively(pg_engine: Engine) -> None:
    assert pg_engine.dialect.name == "postgresql"
    tables = set(inspect(pg_engine).get_table_names())
    assert {"group_carts", "group_members", "group_cart_items"}.issubset(tables)


def test_pg_group_expired_link_rejected(
    pg_engine: Engine, pg_session_factory: sessionmaker[Session]
) -> None:
    client = _make_pg_client(pg_engine, pg_session_factory)
    host_tok = client.post(
        "/api/eval/token", json={"diet": "veg", "city": "Bengaluru"}
    ).json()["token"]

    created = client.post(
        "/api/groups",
        headers={"Authorization": f"Bearer {host_tok}"},
        json={"ttl_minutes": 10, "restaurant_id": "R001"},
    ).json()
    share_tok = created["share_token"]
    gid = created["group"]["group_id"]
    host_mem_tok = created["host_member_token"]

    # Expire in DB
    with pg_session_factory() as s:
        g = s.get(GroupCart, gid)
        assert g is not None
        g.expires_at = utcnow() - timedelta(minutes=1)
        s.commit()

    assert client.get(f"/api/groups/share/{share_tok}").json()["detail"]["code"] == "GROUP_EXPIRED"
    join = client.post(
        f"/api/groups/share/{share_tok}/join",
        json={"display_name": "Late Guest", "diet": "veg", "allergens": []},
    )
    assert join.status_code == 400
    assert join.json()["detail"]["code"] == "GROUP_EXPIRED"

    add = client.post(
        f"/api/groups/{gid}/items",
        headers={"Authorization": f"Bearer {host_mem_tok}"},
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert add.status_code == 400
    assert add.json()["detail"]["code"] == "GROUP_EXPIRED"

    prev = client.post(
        f"/api/groups/{gid}/preview",
        headers={"Authorization": f"Bearer {host_tok}"},
    )
    assert prev.status_code == 400
    assert prev.json()["detail"]["code"] == "GROUP_EXPIRED"


def test_pg_group_per_guest_allergens_host_only_and_rechecks(
    pg_engine: Engine, pg_session_factory: sessionmaker[Session]
) -> None:
    with pg_session_factory() as s:
        seed_database(s)
    client = _make_pg_client(pg_engine, pg_session_factory)

    host_tok = client.post(
        "/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru"}
    ).json()["token"]
    stranger_tok = client.post(
        "/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru"}
    ).json()["token"]

    # Pick a peanut dish (Lemon Rice or similar) & a safe veg dish from R001
    with pg_session_factory() as s:
        from sqlalchemy import select

        from app.models import Dish

        peanut_dish = s.scalar(
            select(Dish).where(Dish.restaurant_id == "R001", Dish.name.ilike("%Lemon Rice%"))
        )
        assert peanut_dish is not None
        peanut_id = peanut_dish.id

    created = client.post(
        "/api/groups",
        headers={"Authorization": f"Bearer {host_tok}"},
        json={"ttl_minutes": 60, "restaurant_id": "R001"},
    ).json()
    share_tok = created["share_token"]
    gid = created["group"]["group_id"]
    host_mem_tok = created["host_member_token"]

    # Guest A (peanut allergy, veg) joins
    ga = client.post(
        f"/api/groups/share/{share_tok}/join",
        json={"display_name": "Priya", "diet": "veg", "allergens": ["groundnut"]},
    )
    assert ga.status_code == 201
    ga_tok = ga.json()["guest_token"]
    ga_id = ga.json()["member_id"]

    # Guest A blocked from peanut dish
    bad_all = client.post(
        f"/api/groups/{gid}/items",
        headers={"Authorization": f"Bearer {ga_tok}"},
        json={"dish_id": peanut_id, "quantity": 1},
    )
    assert bad_all.status_code == 400
    assert bad_all.json()["detail"]["code"] == "ALLERGEN_BLOCKED"

    # Guest A adds safe veg dish D0001
    ok_a = client.post(
        f"/api/groups/{gid}/items",
        headers={"Authorization": f"Bearer {ga_tok}"},
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert ok_a.status_code == 200
    assert any(
        i["dish_id"] == "D0001" and i["added_by"] == "Priya" for i in ok_a.json()["items"]
    )

    # Host (nonveg, no peanut allergy) CAN add peanut dish for themselves
    ok_h = client.post(
        f"/api/groups/{gid}/items",
        headers={"Authorization": f"Bearer {host_mem_tok}"},
        json={"dish_id": peanut_id, "quantity": 1},
    )
    assert ok_h.status_code == 200

    # Guests and non-host users CANNOT preview or place!
    assert (
        client.post(
            f"/api/groups/{gid}/preview", headers={"Authorization": f"Bearer {ga_tok}"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"/api/groups/{gid}/preview", headers={"Authorization": f"Bearer {stranger_tok}"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/groups/{gid}/place",
            headers={"Authorization": f"Bearer {ga_tok}"},
            json={"confirmation_id": "cnf_fake"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"/api/groups/{gid}/place",
            headers={"Authorization": f"Bearer {stranger_tok}"},
            json={"confirmation_id": "cnf_fake"},
        ).status_code
        == 403
    )

    # Preview re-checks guardrails: tighten Priya to jain in DB -> preview MUST block D0001!
    with pg_session_factory() as s:
        priya = s.get(GroupMember, ga_id)
        assert priya is not None
        priya.diet = "jain"
        s.commit()

    blocked_prev = client.post(
        f"/api/groups/{gid}/preview", headers={"Authorization": f"Bearer {host_tok}"}
    )
    assert blocked_prev.status_code == 400
    assert blocked_prev.json()["detail"]["code"] == "DIET_VIOLATION"

    # Restore Priya to veg -> preview works!
    with pg_session_factory() as s:
        priya = s.get(GroupMember, ga_id)
        assert priya is not None
        priya.diet = "veg"
        s.commit()

    prev = client.post(
        f"/api/groups/{gid}/preview", headers={"Authorization": f"Bearer {host_tok}"}
    )
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]

    # Mutate group cart after preview -> stale confirmation rejected!
    client.post(
        f"/api/groups/{gid}/items",
        headers={"Authorization": f"Bearer {ga_tok}"},
        json={"dish_id": "D0001", "quantity": 2},
    )
    stale = client.post(
        f"/api/groups/{gid}/place",
        headers={"Authorization": f"Bearer {host_tok}"},
        json={"confirmation_id": conf_id},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "CONFIRMATION_STALE"

    # Fresh preview & place succeeds, with member labels preserved in order_items!
    prev2 = client.post(
        f"/api/groups/{gid}/preview", headers={"Authorization": f"Bearer {host_tok}"}
    ).json()
    placed = client.post(
        f"/api/groups/{gid}/place",
        headers={"Authorization": f"Bearer {host_tok}"},
        json={"confirmation_id": prev2["confirmation_id"], "confirm_high_value": True},
    )
    assert placed.status_code == 201
    order = placed.json()
    assert order["status"] == "PLACED"
    assert any("(for Priya)" in item["dish_name"] for item in order["items"])

    # Closed restaurant re-check sanity (using separate group with an item inside)
    g2_created = client.post(
        "/api/groups",
        headers={"Authorization": f"Bearer {host_tok}"},
        json={"ttl_minutes": 10, "restaurant_id": "R001"},
    ).json()
    g2 = g2_created["group"]["group_id"]
    g2_host_mem_tok = g2_created["host_member_token"]
    assert (
        client.post(
            f"/api/groups/{g2}/items",
            headers={"Authorization": f"Bearer {g2_host_mem_tok}"},
            json={"dish_id": "D0001", "quantity": 1},
        ).status_code
        == 200
    )
    with pg_session_factory() as s:
        r1 = s.get(Restaurant, "R001")
        assert r1 is not None
        r1.is_open = False
        s.commit()
    try:
        r_closed = client.post(
            f"/api/groups/{g2}/preview", headers={"Authorization": f"Bearer {host_tok}"}
        )
        assert r_closed.status_code == 400
        assert r_closed.json()["detail"]["code"] == "RESTAURANT_CLOSED"
    finally:
        with pg_session_factory() as s:
            r1 = s.get(Restaurant, "R001")
            assert r1 is not None
            r1.is_open = True
            s.commit()

    # High-value double confirmation check on a > Rs 2000 group order
    g3_created = client.post(
        "/api/groups",
        headers={"Authorization": f"Bearer {host_tok}"},
        json={"ttl_minutes": 10, "restaurant_id": "R001"},
    ).json()
    g3 = g3_created["group"]["group_id"]
    g3_host_mem_tok = g3_created["host_member_token"]
    # Add 20 units of D0001 so total clearly exceeds Rs 2000
    add_big = client.post(
        f"/api/groups/{g3}/items",
        headers={"Authorization": f"Bearer {g3_host_mem_tok}"},
        json={"dish_id": "D0001", "quantity": 20},
    )
    assert add_big.status_code == 200
    assert add_big.json()["total"] > 2000
    big_prev = client.post(
        f"/api/groups/{g3}/preview", headers={"Authorization": f"Bearer {host_tok}"}
    ).json()
    assert big_prev["requires_extra_confirmation"] is True
    blocked_hv = client.post(
        f"/api/groups/{g3}/place",
        headers={"Authorization": f"Bearer {host_tok}"},
        json={"confirmation_id": big_prev["confirmation_id"], "confirm_high_value": False},
    )
    assert blocked_hv.status_code == 400
    assert blocked_hv.json()["detail"]["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    ok_hv = client.post(
        f"/api/groups/{g3}/place",
        headers={"Authorization": f"Bearer {host_tok}"},
        json={"confirmation_id": big_prev["confirmation_id"], "confirm_high_value": True},
    )
    assert ok_hv.status_code == 201
    assert ok_hv.json()["status"] == "PLACED"
