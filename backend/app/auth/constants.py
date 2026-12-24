"""Canonical city metadata derived from dataset bounding boxes."""

from __future__ import annotations

CITY_DEFAULTS: dict[str, dict[str, float | str]] = {
    "bengaluru": {
        "city": "Bengaluru",
        "lat": 12.9716,
        "lng": 77.5946,
        "address": "MG Road, Indiranagar, Bengaluru",
    },
    "mumbai": {
        "city": "Mumbai",
        "lat": 19.0760,
        "lng": 72.8777,
        "address": "Bandra West, Mumbai",
    },
    "delhi": {
        "city": "Delhi",
        "lat": 28.6139,
        "lng": 77.2090,
        "address": "Connaught Place, New Delhi",
    },
    "hyderabad": {
        "city": "Hyderabad",
        "lat": 17.3850,
        "lng": 78.4867,
        "address": "Banjara Hills, Hyderabad",
    },
    "pune": {
        "city": "Pune",
        "lat": 18.5204,
        "lng": 73.8567,
        "address": "Koregaon Park, Pune",
    },
    "chennai": {
        "city": "Chennai",
        "lat": 13.0827,
        "lng": 80.2707,
        "address": "T. Nagar, Chennai",
    },
}

SUPPORTED_CITIES = tuple(meta["city"] for meta in CITY_DEFAULTS.values())


def resolve_city_defaults(city: str) -> dict[str, float | str]:
    """Return canonical city name, default coordinates, and address."""
    key = city.strip().lower()
    if key not in CITY_DEFAULTS:
        supported = ", ".join(str(c) for c in SUPPORTED_CITIES)
        raise ValueError(f"Unsupported city '{city}'. Supported cities: {supported}.")
    return CITY_DEFAULTS[key]
