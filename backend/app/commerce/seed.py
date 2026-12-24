"""Idempotent dataset seed script preserving exact IDs (R001-R120, D0001-D3000)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.config import REPO_ROOT
from app.db import get_session_factory
from app.models import Dish, Restaurant

DATA_DIR = REPO_ROOT / "data"
DISH_BATCH_SIZE = 500


def _load_json(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def _insert_fn(session: Session):
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        return pg_insert
    if dialect == "sqlite":
        return sqlite_insert
    raise ValueError(f"Unsupported database dialect for upsert seed: {dialect}")


def seed_database(session: Session, data_dir: Path = DATA_DIR) -> tuple[int, int]:
    """Upsert all restaurants and dishes from JSON files; returns (restaurants, dishes)."""
    restaurants_raw = _load_json(data_dir / "restaurants.json")
    dishes_raw = _load_json(data_dir / "dishes.json")
    insert_fn = _insert_fn(session)

    restaurant_rows = [
        {
            "id": r["id"],
            "name": r["name"],
            "city": r["city"],
            "cuisine": r["cuisine"],
            "description": r["description"],
            "lat": float(r["lat"]),
            "lng": float(r["lng"]),
            "rating": float(r["rating"]),
            "open_hours": r["open_hours"],
            "is_open": bool(r["is_open"]),
            "price_band": int(r["price_band"]),
        }
        for r in restaurants_raw
    ]

    r_stmt = insert_fn(Restaurant).values(restaurant_rows)
    r_stmt = r_stmt.on_conflict_do_update(
        index_elements=[Restaurant.id],
        set_={
            "name": r_stmt.excluded.name,
            "city": r_stmt.excluded.city,
            "cuisine": r_stmt.excluded.cuisine,
            "description": r_stmt.excluded.description,
            "lat": r_stmt.excluded.lat,
            "lng": r_stmt.excluded.lng,
            "rating": r_stmt.excluded.rating,
            "open_hours": r_stmt.excluded.open_hours,
            "is_open": r_stmt.excluded.is_open,
            "price_band": r_stmt.excluded.price_band,
        },
    )
    session.execute(r_stmt)

    dish_rows = [
        {
            "id": d["id"],
            "restaurant_id": d["restaurant_id"],
            "name": d["name"],
            "veg_type": d["veg_type"],
            "jain_friendly": bool(d["jain_friendly"]),
            "spice_level": int(d["spice_level"]),
            "allergens": [str(a).strip().lower() for a in d["allergens"]],
            "price": int(d["price"]),
            "prep_minutes": int(d["prep_minutes"]),
            "rating": float(d["rating"]),
        }
        for d in dishes_raw
    ]

    for start in range(0, len(dish_rows), DISH_BATCH_SIZE):
        batch = dish_rows[start : start + DISH_BATCH_SIZE]
        d_stmt = insert_fn(Dish).values(batch)
        d_stmt = d_stmt.on_conflict_do_update(
            index_elements=[Dish.id],
            set_={
                "restaurant_id": d_stmt.excluded.restaurant_id,
                "name": d_stmt.excluded.name,
                "veg_type": d_stmt.excluded.veg_type,
                "jain_friendly": d_stmt.excluded.jain_friendly,
                "spice_level": d_stmt.excluded.spice_level,
                "allergens": d_stmt.excluded.allergens,
                "price": d_stmt.excluded.price,
                "prep_minutes": d_stmt.excluded.prep_minutes,
                "rating": d_stmt.excluded.rating,
            },
        )
        session.execute(d_stmt)

    session.commit()

    restaurant_count = session.scalar(select(func.count()).select_from(Restaurant)) or 0
    dish_count = session.scalar(select(func.count()).select_from(Dish)) or 0
    return int(restaurant_count), int(dish_count)


def main() -> None:
    session_factory = get_session_factory()
    with session_factory() as session:
        restaurants_count, dishes_count = seed_database(session)
    print(f"Seed complete: restaurants={restaurants_count}, dishes={dishes_count}")


if __name__ == "__main__":
    main()
