"""Pure commerce helpers: haversine ETA, IST open hours, and canonical cart hashing."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, datetime, time, timedelta, timezone
from typing import Any

from app.commerce.errors import CommerceError
from app.config import get_settings
from app.models import Restaurant

EARTH_RADIUS_KM = 6371.0
IST = timezone(timedelta(hours=5, minutes=30))


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return EARTH_RADIUS_KM * c


def estimate_eta_minutes(
    prep_minutes: int,
    rest_lat: float,
    rest_lng: float,
    user_lat: float,
    user_lng: float,
    *,
    speed_kmph: float | None = None,
) -> int:
    """ETA = prep_minutes + ceil(haversine_km / avg_speed_kmph * 60)."""
    speed = speed_kmph if speed_kmph is not None else get_settings().avg_delivery_speed_kmph
    if speed <= 0:
        raise ValueError("Delivery speed must be positive.")
    dist_km = haversine_km(rest_lat, rest_lng, user_lat, user_lng)
    travel_minutes = 0 if dist_km == 0 else max(1, math.ceil((dist_km / speed) * 60))
    return int(prep_minutes) + travel_minutes


def _parse_hhmm(value: str) -> time:
    hh, mm = value.strip().split(":", 1)
    return time(hour=int(hh), minute=int(mm))


def is_open_by_hours(open_hours: str, now_utc: datetime | None = None) -> bool:
    """Return True if now_utc falls inside open_hours (IST), handling overnight wrap."""
    if not open_hours or "-" not in open_hours:
        return False
    try:
        start_s, end_s = open_hours.split("-", 1)
        start = _parse_hhmm(start_s)
        end = _parse_hhmm(end_s)
    except (ValueError, TypeError):
        return False

    ref = now_utc if now_utc is not None else datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    local_time = ref.astimezone(IST).time()

    if start == end:
        return True
    if start < end:
        return start <= local_time < end
    # Overnight window (e.g., 18:00-02:00)
    return local_time >= start or local_time < end


def ensure_restaurant_open(
    restaurant: Restaurant,
    *,
    enforce_open_hours: bool | None = None,
    now_utc: datetime | None = None,
) -> None:
    """Always block is_open=False; enforce live IST open_hours only when enabled."""
    if not restaurant.is_open:
        raise CommerceError(
            status_code=400,
            code="RESTAURANT_CLOSED",
            message=f"'{restaurant.name}' is currently closed and cannot accept orders.",
            suggested_next_step="Search for another open restaurant.",
            details={"restaurant_id": restaurant.id, "open_hours": restaurant.open_hours},
        )
    enforce = (
        enforce_open_hours
        if enforce_open_hours is not None
        else get_settings().enforce_open_hours
    )
    if enforce and not is_open_by_hours(restaurant.open_hours, now_utc=now_utc):
        raise CommerceError(
            status_code=400,
            code="RESTAURANT_CLOSED",
            message=(
                f"'{restaurant.name}' is outside its opening hours "
                f"({restaurant.open_hours} IST)."
            ),
            suggested_next_step="Choose a restaurant that is open right now.",
            details={"restaurant_id": restaurant.id, "open_hours": restaurant.open_hours},
        )


def compute_cart_hash(
    *,
    user_id: str,
    restaurant_id: str,
    items: list[dict[str, Any]],
    address_snapshot: dict[str, Any],
    total: int,
) -> str:
    """Canonical SHA-256 hash binding confirmation to user, items, prices, and address."""
    canonical_items = sorted(
        (
            {
                "dish_id": str(item["dish_id"]),
                "quantity": int(item["quantity"]),
                "unit_price": int(item["unit_price"]),
            }
            for item in items
        ),
        key=lambda x: x["dish_id"],
    )
    payload = {
        "user_id": user_id,
        "restaurant_id": restaurant_id,
        "items": canonical_items,
        "address": str(address_snapshot.get("address", "")),
        "lat": round(float(address_snapshot.get("lat", 0.0)), 6),
        "lng": round(float(address_snapshot.get("lng", 0.0)), 6),
        "city": str(address_snapshot.get("city", "")),
        "total": int(total),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
