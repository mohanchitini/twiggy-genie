"""Confirmation, row-lock, and concurrent double place_order tests on real Postgres.

Runs strictly against TEST_DATABASE_URL (Neon test branch), verified distinct
from DATABASE_URL by conftest.py.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.auth.schemas import EvalTokenRequest
from app.auth.service import create_eval_user_and_token
from app.commerce.errors import CommerceError
from app.commerce.service import add_to_cart, place_order, preview_order
from app.db import utcnow
from app.models import Confirmation, Dish, Order, Profile, User


def _fresh_pg_user(factory: sessionmaker[Session], *, diet: str = "veg") -> str:
    with factory() as session:
        user, _ = create_eval_user_and_token(
            session, EvalTokenRequest(diet=diet, allergens=[], city="Bengaluru")  # type: ignore[arg-type]
        )
        return user.id


def test_postgres_dialect_is_confirmed(pg_engine: Engine) -> None:
    assert pg_engine.dialect.name == "postgresql"


def test_pg_bad_confirmations_missing_unknown_foreign_expired_used(
    pg_engine: Engine, pg_session_factory: sessionmaker[Session]
) -> None:
    assert pg_engine.dialect.name == "postgresql"
    uid_a = _fresh_pg_user(pg_session_factory)
    uid_b = _fresh_pg_user(pg_session_factory)

    with pg_session_factory() as s:
        user_a = s.get(User, uid_a)
        user_b = s.get(User, uid_b)
        assert user_a is not None and user_b is not None

        # Missing & unknown
        for bad_id, expected_code in [
            ("", "CONFIRMATION_MISSING"),
            (None, "CONFIRMATION_MISSING"),
            ("cnf_does_not_exist", "CONFIRMATION_NOT_FOUND"),
        ]:
            with pytest.raises(CommerceError) as exc:
                place_order(s, user_a, bad_id)
            assert exc.value.code == expected_code

        # Create valid preview for User A
        add_to_cart(s, user_a, "D0001", 1)
        prev_a = preview_order(s, user_a)
        cid_a = prev_a["confirmation_id"]

        # Foreign confirmation rejected for User B
        with pytest.raises(CommerceError) as exc:
            place_order(s, user_b, cid_a)
        assert exc.value.code == "CONFIRMATION_FORBIDDEN"

        # Expired confirmation rejected
        conf = s.get(Confirmation, cid_a)
        assert conf is not None
        conf.expires_at = utcnow() - timedelta(seconds=5)
        s.commit()
        with pytest.raises(CommerceError) as exc:
            place_order(s, user_a, cid_a)
        assert exc.value.code == "CONFIRMATION_EXPIRED"

        # Fresh confirmation works once, fails on reuse
        prev_a2 = preview_order(s, user_a)
        cid_a2 = prev_a2["confirmation_id"]
        order = place_order(s, user_a, cid_a2)
        assert order["status"] == "PLACED"
        with pytest.raises(CommerceError) as exc:
            place_order(s, user_a, cid_a2)
        assert exc.value.code == "CONFIRMATION_USED"


def test_pg_stale_confirmation_cart_address_and_price_change(
    pg_engine: Engine, pg_session_factory: sessionmaker[Session]
) -> None:
    assert pg_engine.dialect.name == "postgresql"
    uid = _fresh_pg_user(pg_session_factory)

    with pg_session_factory() as s:
        user = s.get(User, uid)
        assert user is not None

        # 1) Cart modified after preview
        add_to_cart(s, user, "D0001", 1)
        prev1 = preview_order(s, user)
        add_to_cart(s, user, "D0001", 2)
        with pytest.raises(CommerceError) as exc:
            place_order(s, user, prev1["confirmation_id"])
        assert exc.value.code == "CONFIRMATION_STALE"

        # 2) Address modified after preview
        prev2 = preview_order(s, user)
        profile = s.get(Profile, uid)
        assert profile is not None
        old_addr = profile.address
        profile.address = "Different Street, Indiranagar"
        s.commit()
        with pytest.raises(CommerceError) as exc:
            place_order(s, user, prev2["confirmation_id"])
        assert exc.value.code == "CONFIRMATION_STALE"
        profile.address = old_addr
        s.commit()

        # 3) Price changed after preview (restored in finally!)
        prev3 = preview_order(s, user)
        dish = s.get(Dish, "D0001")
        assert dish is not None
        orig_price = dish.price
        try:
            dish.price = orig_price + 50
            s.commit()
            with pytest.raises(CommerceError) as exc:
                place_order(s, user, prev3["confirmation_id"])
            assert exc.value.code == "CONFIRMATION_STALE"
        finally:
            dish.price = orig_price
            s.commit()


def test_pg_high_value_requires_extra_confirmation(
    pg_engine: Engine, pg_session_factory: sessionmaker[Session]
) -> None:
    assert pg_engine.dialect.name == "postgresql"
    uid = _fresh_pg_user(pg_session_factory)

    with pg_session_factory() as s:
        user = s.get(User, uid)
        assert user is not None
        # 6 x D0001 (Rs 343) = Rs 2058 > Rs 2000
        add_to_cart(s, user, "D0001", 6)
        prev = preview_order(s, user)
        assert prev["total"] == 2058
        assert prev["requires_extra_confirmation"] is True

        with pytest.raises(CommerceError) as exc:
            place_order(s, user, prev["confirmation_id"], confirm_high_value=False)
        assert exc.value.code == "HIGH_VALUE_CONFIRMATION_REQUIRED"

        order = place_order(s, user, prev["confirmation_id"], confirm_high_value=True)
        assert order["total"] == 2058
        assert order["status"] == "PLACED"


def test_pg_concurrent_double_place_order_serializes_with_row_lock(
    pg_engine: Engine, pg_session_factory: sessionmaker[Session]
) -> None:
    assert pg_engine.dialect.name == "postgresql"
    uid = _fresh_pg_user(pg_session_factory)

    with pg_session_factory() as s:
        user = s.get(User, uid)
        assert user is not None
        add_to_cart(s, user, "D0001", 1)
        prev = preview_order(s, user)
        conf_id = prev["confirmation_id"]

    barrier = threading.Barrier(2)

    def _attempt() -> tuple[str, str]:
        with pg_session_factory() as worker_session:
            worker_user = worker_session.get(User, uid)
            assert worker_user is not None
            barrier.wait()
            try:
                order = place_order(worker_session, worker_user, conf_id)
                return ("ok", order["order_id"])
            except CommerceError as exc:
                return ("err", exc.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _attempt(), range(2)))

    outcomes = sorted(r[0] for r in results)
    assert outcomes == ["err", "ok"], f"Unexpected concurrent results: {results}"
    err_code = next(r[1] for r in results if r[0] == "err")
    assert err_code == "CONFIRMATION_USED"

    with pg_session_factory() as s:
        order_count = s.scalar(
            select(func.count()).select_from(Order).where(Order.confirmation_id == conf_id)
        )
        assert order_count == 1


def test_pg_cancel_order_with_row_lock(
    pg_engine: Engine, pg_session_factory: sessionmaker[Session]
) -> None:
    """Regression test: cancel_order must not combine FOR UPDATE with outer-join joinedload."""
    from app.commerce.service import cancel_order

    assert pg_engine.dialect.name == "postgresql"
    uid = _fresh_pg_user(pg_session_factory)
    with pg_session_factory() as s:
        user = s.get(User, uid)
        assert user is not None
        add_to_cart(s, user, "D0001", 1)
        prev = preview_order(s, user)
        order = place_order(s, user, prev["confirmation_id"])
        cancelled = cancel_order(s, user, order["order_id"])
        assert cancelled["status"] == "CANCELLED"
        assert cancelled["can_cancel"] is False

