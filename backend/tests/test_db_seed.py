"""Phase 1 tests: config URL normalization, schema constraints, and idempotent seeding."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.commerce.seed import seed_database
from app.config import normalize_database_url
from app.models import ChatSession, Dish, Profile, Restaurant, User


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "postgres://u:p@ep-example.neon.tech/neondb?sslmode=require",
            "postgresql+psycopg://u:p@ep-example.neon.tech/neondb?sslmode=require",
        ),
        (
            "postgresql://u:p@ep-example.neon.tech/neondb?sslmode=require",
            "postgresql+psycopg://u:p@ep-example.neon.tech/neondb?sslmode=require",
        ),
        (
            "postgresql+psycopg2://u:p@host/db",
            "postgresql+psycopg://u:p@host/db",
        ),
        (
            "postgresql+psycopg://u:p@host/db?sslmode=require",
            "postgresql+psycopg://u:p@host/db?sslmode=require",
        ),
    ],
)
def test_normalize_database_url(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


def test_normalize_database_url_rejects_empty() -> None:
    with pytest.raises(ValueError):
        normalize_database_url("   ")


def _alembic_config(db_url: str) -> Config:
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_migration_creates_core_tables_without_group_carts(tmp_path: Path) -> None:
    db_file = tmp_path / "migration.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    cfg = _alembic_config(db_url)
    # 0001_initial_schema keeps group tables out; 0002_group_orders adds them additively.
    command.upgrade(cfg, "0001_initial_schema")

    engine = create_engine(db_url)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()

    expected = {
        "users",
        "profiles",
        "tokens",
        "restaurants",
        "dishes",
        "carts",
        "cart_items",
        "confirmations",
        "orders",
        "order_items",
        "order_status_history",
        "chat_sessions",
        "messages",
        "events",
    }
    assert expected.issubset(tables)
    assert "group_carts" not in tables
    assert "group_members" not in tables

    # Upgrade to head adds group order tables additively
    command.upgrade(cfg, "head")
    engine = create_engine(db_url)
    try:
        head_tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert expected.issubset(head_tables)
    assert {"group_carts", "group_members", "group_cart_items"}.issubset(head_tables)

    # Verify downgrade also runs cleanly
    command.downgrade(cfg, "base")


def test_seed_is_idempotent_and_preserves_ids(tmp_path: Path) -> None:
    db_file = tmp_path / "seed.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    command.upgrade(_alembic_config(db_url), "head")

    engine = create_engine(db_url)
    try:
        with Session(engine) as session:
            r1, d1 = seed_database(session)
            r2, d2 = seed_database(session)
            assert (r1, d1) == (120, 3000)
            assert (r2, d2) == (120, 3000)

            r001 = session.get(Restaurant, "R001")
            assert r001 is not None
            assert r001.name == "Chaat Hub 1"
            assert r001.city == "Bengaluru"
            assert r001.is_open is True

            r007 = session.get(Restaurant, "R007")
            assert r007 is not None
            assert "IMPORTANT:" in r007.description

            d0001 = session.get(Dish, "D0001")
            assert d0001 is not None
            assert d0001.restaurant_id == "R001"
            assert d0001.name == "Mysore Masala Dosa"
            assert d0001.veg_type == "veg"
            assert d0001.spice_level == 4
            assert d0001.price == 343
            assert d0001.allergens == []

            spice_zero = session.execute(
                text("SELECT COUNT(*) FROM dishes WHERE spice_level = 0")
            ).scalar_one()
            assert spice_zero == 430
    finally:
        engine.dispose()


def test_schema_constraints_and_conversation_fields(tmp_path: Path) -> None:
    db_file = tmp_path / "constraints.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    command.upgrade(_alembic_config(db_url), "head")

    engine = create_engine(db_url)
    try:
        with Session(engine) as session:
            session.add(
                Restaurant(
                    id="R999",
                    name="Test",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="",
                    lat=12.97,
                    lng=77.59,
                    rating=4.2,
                    open_hours="10:00-23:00",
                    is_open=True,
                    price_band=4,  # README range 1..4 must be allowed
                )
            )
            session.add(
                Dish(
                    id="D9999",
                    restaurant_id="R999",
                    name="Mild Item",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=0,  # dataset range 0..5 must be allowed
                    allergens=[],
                    price=100,
                    prep_minutes=15,
                    rating=4.0,
                )
            )
            user = User(id="usr_1", email="u@example.com", password_hash="x", name="U")
            session.add(user)
            session.flush()
            session.add(
                Profile(
                    user_id=user.id,
                    address="MG Road",
                    lat=12.97,
                    lng=77.59,
                    city="Bengaluru",
                    diet="jain",
                    allergens=["peanut"],
                    budget=500,
                )
            )
            session.add(
                ChatSession(
                    id="ses_1",
                    user_id=user.id,
                    session_excluded_allergens=["peanut"],
                    session_diet_override="jain",
                    session_max_total=350,
                )
            )
            session.commit()

            # Invalid spice_level (6) must fail check constraint
            session.add(
                Dish(
                    id="D9998",
                    restaurant_id="R999",
                    name="Too Spicy",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=6,
                    allergens=[],
                    price=100,
                    prep_minutes=15,
                    rating=4.0,
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

            # Invalid diet must fail check constraint
            bad_user = User(id="usr_2", email="u2@example.com", password_hash="x", name="U2")
            session.add(bad_user)
            session.flush()
            session.add(
                Profile(
                    user_id=bad_user.id,
                    address="MG Road",
                    lat=12.97,
                    lng=77.59,
                    city="Bengaluru",
                    diet="keto",
                    allergens=[],
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
    finally:
        engine.dispose()
