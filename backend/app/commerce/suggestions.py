"""Time-of-day (IST) and Open-Meteo weather-based dish suggestions.

Uses only real dataset fields through the existing `commerce.search_restaurants`
and `commerce.get_menu` functions (never bypasses guardrails or closed rules).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.commerce.service import (
    _effective_constraints,
    _require_profile,
    get_menu,
    search_restaurants,
)
from app.commerce.utils import IST
from app.models import Cart, User

logger = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_TIMEOUT_SECONDS = 3.0
WEATHER_CACHE_TTL_SECONDS = 600.0

_RAIN_WEATHER_CODES = frozenset(
    {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
)

_weather_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_cache_lock = threading.Lock()


def clear_weather_cache() -> None:
    """Clear in-memory Open-Meteo cache (used by tests)."""
    with _cache_lock:
        _weather_cache.clear()


def classify_time_slot(now_utc: datetime | None = None) -> tuple[str, str]:
    """Return (slot_key, human_label) based on current IST hour."""
    ref = now_utc if now_utc is not None else datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    hour = ref.astimezone(IST).hour
    if 5 <= hour < 11:
        return ("morning", "morning")
    if 11 <= hour < 16:
        return ("afternoon", "lunchtime")
    if 16 <= hour < 19:
        return ("evening", "evening")
    if 19 <= hour < 23:
        return ("dinner", "dinner time")
    return ("late_night", "late night")


def classify_weather(data: dict[str, Any]) -> dict[str, Any]:
    """Classify Open-Meteo `current` payload into a normalized weather summary."""
    current = data.get("current") if isinstance(data.get("current"), dict) else {}
    temp_raw = current.get("temperature_2m")
    precip_raw = current.get("precipitation")
    code_raw = current.get("weather_code")

    temp_c = float(temp_raw) if isinstance(temp_raw, (int, float)) else None
    precip_mm = float(precip_raw) if isinstance(precip_raw, (int, float)) else 0.0
    code = int(code_raw) if isinstance(code_raw, (int, float)) else None

    if precip_mm > 0 or (code is not None and code in _RAIN_WEATHER_CODES):
        condition = "rainy"
    elif temp_c is not None and temp_c < 20.0:
        condition = "cool"
    elif temp_c is not None and temp_c >= 31.0:
        condition = "hot"
    else:
        condition = "pleasant"

    return {
        "condition": condition,
        "temperature_c": round(temp_c, 1) if temp_c is not None else None,
        "precipitation_mm": round(precip_mm, 1),
        "weather_code": code,
    }


def fetch_open_meteo_weather(city: str, lat: float, lng: float) -> dict[str, Any] | None:
    """Fetch current weather from Open-Meteo with a short timeout and TTL cache.

    Returns None on any network, timeout, HTTP, or payload error.
    """
    cache_key = city.strip().lower()
    now_mono = time.monotonic()
    with _cache_lock:
        cached = _weather_cache.get(cache_key)
        if cached is not None and (now_mono - cached[0]) < WEATHER_CACHE_TTL_SECONDS:
            return cached[1]

    result: dict[str, Any] | None = None
    try:
        resp = httpx.get(
            OPEN_METEO_URL,
            params={
                "latitude": round(lat, 4),
                "longitude": round(lng, 4),
                "current": "temperature_2m,precipitation,weather_code",
                "timezone": "Asia/Kolkata",
            },
            timeout=WEATHER_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        result = classify_weather(resp.json())
    except Exception as exc:  # noqa: BLE001
        logger.warning("Open-Meteo weather fetch failed for %s: %s", city, type(exc).__name__)
        result = None

    with _cache_lock:
        _weather_cache[cache_key] = (now_mono, result)
    return result


def _build_reason(city: str, time_label: str, weather: dict[str, Any] | None) -> str:
    if weather is None:
        return f"{time_label.capitalize()} in {city}"
    cond = weather["condition"]
    if cond == "rainy":
        return f"Rainy {time_label} in {city}"
    if cond == "cool":
        return f"Cool {time_label} in {city}"
    if cond == "hot":
        return f"Warm {time_label} in {city}"
    return f"Pleasant {time_label} in {city}"


def _dish_score(
    dish: dict[str, Any],
    *,
    time_slot: str,
    condition: str | None,
) -> float:
    rating = float(dish.get("rating", 0.0))
    spice = int(dish.get("spice_level", 0))
    eta = int(dish.get("eta_minutes", 30))

    score = rating * 2.0 - eta * 0.03
    if condition in {"rainy", "cool"}:
        # Favor warmer/spicier dishes when rainy or cool
        score += 0.4 * spice
    elif condition == "hot":
        # Favor milder dishes when warm/hot
        score -= 0.35 * spice
    elif time_slot == "morning":
        score -= 0.2 * spice
    elif time_slot in {"evening", "late_night"}:
        score += 0.15 * min(spice, 4)
    return score


def get_contextual_suggestions(
    session: Session,
    user: User,
    *,
    now_utc: datetime | None = None,
    weather_fetcher: Callable[[str, float, float], dict[str, Any] | None] | None = None,
    limit: int = 3,
) -> dict[str, Any]:
    """Return up to 3 safe dishes matched to IST time + optional Open-Meteo weather."""
    profile = _require_profile(session, user)
    cart = session.scalar(select(Cart).where(Cart.user_id == user.id))
    eff_diet, eff_allergens, hard_max = _effective_constraints(profile, cart)

    time_slot, time_label = classify_time_slot(now_utc)
    fetcher = weather_fetcher or fetch_open_meteo_weather
    weather = fetcher(profile.city, profile.lat, profile.lng)
    condition = weather["condition"] if weather else None
    reason = _build_reason(profile.city, time_label, weather)

    # Prefer explicit hard cart max_total first, then soft profile budget.
    target_max_price = hard_max if hard_max is not None else profile.budget

    search_kwargs: dict[str, Any] = {
        "city": profile.city,
        "diet": eff_diet,
        "excluded_allergens": eff_allergens,
        "include_closed": False,
        "limit": 8,
    }
    if target_max_price is not None:
        search_kwargs["max_price"] = target_max_price

    search_res = search_restaurants(session, user, **search_kwargs)
    restaurants = search_res.get("restaurants", [])

    # Soft profile budget fallback only (never loosen hard cart max_total).
    if not restaurants and hard_max is None and target_max_price is not None:
        search_kwargs.pop("max_price", None)
        target_max_price = None
        search_res = search_restaurants(session, user, **search_kwargs)
        restaurants = search_res.get("restaurants", [])

    candidates: list[dict[str, Any]] = []
    for rest in restaurants[:6]:
        menu_res = get_menu(
            session,
            user,
            rest["id"],
            diet=eff_diet,
            excluded_allergens=eff_allergens,
            max_price=target_max_price,
            include_blocked=False,
        )
        for dish in menu_res.get("dishes", []):
            candidates.append(
                {
                    "dish_id": dish["id"],
                    "name": dish["name"],
                    "restaurant_id": rest["id"],
                    "restaurant_name": rest["name"],
                    "cuisine": rest["cuisine"],
                    "price": int(dish["price"]),
                    "spice_level": int(dish["spice_level"]),
                    "veg_type": dish["veg_type"],
                    "jain_friendly": bool(dish["jain_friendly"]),
                    "allergens": list(dish.get("allergens") or []),
                    "rating": float(dish["rating"]),
                    "eta_minutes": int(dish.get("eta_minutes") or rest.get("eta_minutes") or 30),
                }
            )

    candidates.sort(
        key=lambda d: (-_dish_score(d, time_slot=time_slot, condition=condition), d["dish_id"])
    )

    picked: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for dish in candidates:
        name_key = dish["name"].strip().lower()
        if name_key in seen_names:
            continue
        seen_names.add(name_key)
        picked.append(dish)
        if len(picked) >= max(1, min(limit, 3)):
            break

    return {
        "reason": reason,
        "time_slot": time_slot,
        "weather_used": weather is not None,
        "weather": weather,
        "city": profile.city,
        "effective_diet": eff_diet,
        "excluded_allergens": eff_allergens,
        "max_price_applied": target_max_price,
        "suggestions": picked,
    }
