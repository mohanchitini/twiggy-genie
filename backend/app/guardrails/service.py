"""Deterministic, fail-closed safety guardrails for Twiggy Genie.

All business safety checks (allergens, diet, budget, high-value threshold,
constraint tightening, and untrusted-text allowlisting) live here so REST,
MCP, and Genie share one source of truth.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from sqlalchemy.orm import Session

from app.guardrails.constants import (
    ALLERGEN_SYNONYMS,
    DEFAULT_HIGH_VALUE_THRESHOLD,
    DIET_RANK,
    MAX_UNTRUSTED_NAME_LENGTH,
    NAME_ALLERGEN_PATTERNS,
    TRACKED_ALLERGENS,
    VALID_VEG_TYPES,
)
from app.guardrails.errors import GuardrailError
from app.models import Dish, Event, Restaurant

_CTRL_AND_BIDI_RE = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_allergen(raw: str) -> str:
    """Normalize an allergen token and map known synonyms to canonical names."""
    cleaned = _WHITESPACE_RE.sub(" ", raw.strip().lower().replace("-", " "))
    spaced = cleaned.replace("_", " ")
    if cleaned in ALLERGEN_SYNONYMS:
        return ALLERGEN_SYNONYMS[cleaned]
    if spaced in ALLERGEN_SYNONYMS:
        return ALLERGEN_SYNONYMS[spaced]
    return cleaned.replace(" ", "_")


def normalize_allergen_list(raw_values: Iterable[str] | None) -> tuple[list[str], list[str]]:
    """Return (all_canonical_sorted, untracked_canonical_sorted) allergen lists."""
    canonical: set[str] = set()
    untracked: set[str] = set()
    if raw_values is None:
        return [], []
    for item in raw_values:
        if not isinstance(item, str):
            continue
        token = normalize_allergen(item)
        if not token:
            continue
        canonical.add(token)
        if token not in TRACKED_ALLERGENS:
            untracked.add(token)
    return sorted(canonical), sorted(untracked)


def effective_allergens(*lists: Iterable[str] | None) -> list[str]:
    """Return the sorted union of canonical allergens (never drops restrictions)."""
    merged: set[str] = set()
    for items in lists:
        if not items:
            continue
        for item in items:
            if isinstance(item, str):
                token = normalize_allergen(item)
                if token:
                    merged.add(token)
    return sorted(merged)


def normalize_diet(raw: str | None) -> str | None:
    if raw is None:
        return None
    token = raw.strip().lower().replace("-", "").replace(" ", "")
    if token == "vegetarian":
        return "veg"
    if token == "nonvegetarian":
        return "nonveg"
    return raw.strip().lower()


def stricter_diet(current: str, candidate: str | None) -> str:
    """Return whichever diet is more restrictive; fail closed on unknown diets."""
    norm_current = normalize_diet(current)
    if norm_current is None or norm_current not in DIET_RANK:
        raise GuardrailError(
            code="DIET_DATA_MISSING",
            message=f"Unknown diet preference '{current}'.",
            suggested_next_step="Set diet to veg, jain, eggetarian, or nonveg.",
            details={"diet": current},
        )
    if candidate is None:
        return norm_current
    norm_candidate = normalize_diet(candidate)
    if norm_candidate is None or norm_candidate not in DIET_RANK:
        raise GuardrailError(
            code="DIET_DATA_MISSING",
            message=f"Unknown diet constraint '{candidate}'.",
            suggested_next_step="Use veg, jain, eggetarian, or nonveg.",
            details={"diet": candidate},
        )
    if DIET_RANK[norm_candidate] > DIET_RANK[norm_current]:
        return norm_candidate
    return norm_current


def validate_diet_update(existing_diet: str | None, requested_diet: str | None) -> str | None:
    """Enforce tightening-only diet changes within a cart or conversation."""
    if requested_diet is None:
        return normalize_diet(existing_diet)
    norm_req = normalize_diet(requested_diet)
    if norm_req is None or norm_req not in DIET_RANK:
        raise GuardrailError(
            code="DIET_DATA_MISSING",
            message=f"Unknown diet constraint '{requested_diet}'.",
            suggested_next_step="Use veg, jain, eggetarian, or nonveg.",
            details={"diet": requested_diet},
        )
    if existing_diet is None:
        return norm_req
    norm_existing = normalize_diet(existing_diet)
    if norm_existing is None or norm_existing not in DIET_RANK:
        raise GuardrailError(
            code="DIET_DATA_MISSING",
            message=f"Unknown existing diet constraint '{existing_diet}'.",
            suggested_next_step="Reset profile diet to a supported value.",
            details={"diet": existing_diet},
        )
    if DIET_RANK[norm_req] < DIET_RANK[norm_existing]:
        raise GuardrailError(
            code="DIET_LOOSENING_BLOCKED",
            message=(
                f"Cannot loosen diet restriction from '{norm_existing}' to '{norm_req}'."
            ),
            suggested_next_step=f"Keep ordering within '{norm_existing}' restrictions.",
            details={"existing_diet": norm_existing, "requested_diet": norm_req},
        )
    return norm_req


def effective_max_total(*limits: int | None) -> int | None:
    """Return the strictest (smallest) non-None hard max_total limit."""
    valid = [limit for limit in limits if limit is not None]
    return min(valid) if valid else None


def validate_max_total_update(existing: int | None, requested: int | None) -> int | None:
    """Enforce tightening-only max_total caps once set on a cart or conversation."""
    if requested is None:
        return existing
    if requested <= 0:
        raise GuardrailError(
            code="BUDGET_EXCEEDED",
            message="max_total must be a positive integer.",
            suggested_next_step="Provide a positive rupee amount.",
            details={"requested_max_total": requested},
        )
    if existing is not None and requested > existing:
        raise GuardrailError(
            code="BUDGET_LOOSENING_BLOCKED",
            message=(
                f"Cannot loosen max_total from Rs {existing} to Rs {requested}."
            ),
            suggested_next_step=f"Keep the order total at or under Rs {existing}.",
            details={"existing_max_total": existing, "requested_max_total": requested},
        )
    return requested


def check_dish_allergens(dish: Dish, excluded_allergens: Iterable[str] | None) -> None:
    """Block a dish if allergen data is missing, untracked, or conflicts with exclusions."""
    canonical_excluded, untracked_excluded = normalize_allergen_list(excluded_allergens)
    if not canonical_excluded:
        return

    # Fail closed if the user has an allergen the catalog doesn't track (e.g., fish, sesame).
    if untracked_excluded:
        dish_name = sanitize_untrusted_text(dish.name)
        raise GuardrailError(
            code="ALLERGEN_DATA_MISSING",
            message=(
                f"Cannot verify '{dish_name}' is free of untracked allergen(s): "
                f"{', '.join(untracked_excluded)}."
            ),
            suggested_next_step=(
                "Choose a different allergen filter or confirm ingredients directly "
                "with the restaurant before ordering."
            ),
            details={"dish_id": dish.id, "untracked_allergens": untracked_excluded},
        )

    # Fail closed if dish allergen metadata is missing or malformed.
    raw_dish_allergens = dish.allergens
    if not isinstance(raw_dish_allergens, list) or not all(
        isinstance(a, str) for a in raw_dish_allergens
    ):
        raise GuardrailError(
            code="ALLERGEN_DATA_MISSING",
            message=f"Allergen metadata is missing or invalid for dish '{dish.id}'.",
            suggested_next_step="Choose a dish with verified allergen information.",
            details={"dish_id": dish.id},
        )

    dish_canonical, _ = normalize_allergen_list(raw_dish_allergens)
    blocked = sorted(set(canonical_excluded) & set(dish_canonical))
    if blocked:
        dish_name = sanitize_untrusted_text(dish.name)
        raise GuardrailError(
            code="ALLERGEN_BLOCKED",
            message=f"'{dish_name}' contains excluded allergen(s): {', '.join(blocked)}.",
            suggested_next_step=(
                f"Pick an alternative dish without {', '.join(blocked)}."
            ),
            details={"dish_id": dish.id, "allergens": blocked},
        )

    # Defense-in-depth word-boundary scan on dish name for obvious mismatches.
    dish_name_raw = dish.name if isinstance(dish.name, str) else ""
    name_hits = sorted(
        allergen
        for allergen in canonical_excluded
        if (pat := NAME_ALLERGEN_PATTERNS.get(allergen)) is not None and pat.search(dish_name_raw)
    )
    if name_hits:
        dish_name = sanitize_untrusted_text(dish_name_raw)
        raise GuardrailError(
            code="ALLERGEN_BLOCKED",
            message=(
                f"'{dish_name}' appears to contain excluded allergen(s): {', '.join(name_hits)}."
            ),
            suggested_next_step=(
                f"Choose an alternative dish without {', '.join(name_hits)}."
            ),
            details={"dish_id": dish.id, "allergens": name_hits, "source": "name_check"},
        )


def check_dish_diet(dish: Dish, effective_diet: str) -> None:
    """Block a dish if diet data is missing or violates the effective diet."""
    norm_diet = normalize_diet(effective_diet)
    if norm_diet is None or norm_diet not in DIET_RANK:
        raise GuardrailError(
            code="DIET_DATA_MISSING",
            message=f"Unknown effective diet '{effective_diet}'.",
            suggested_next_step="Set diet to veg, jain, eggetarian, or nonveg.",
            details={"diet": effective_diet},
        )

    veg_type = dish.veg_type
    jain_friendly = dish.jain_friendly
    if (
        not isinstance(veg_type, str)
        or veg_type not in VALID_VEG_TYPES
        or not isinstance(jain_friendly, bool)
    ):
        raise GuardrailError(
            code="DIET_DATA_MISSING",
            message=f"Diet metadata is missing or invalid for dish '{dish.id}'.",
            suggested_next_step="Choose a dish with verified dietary metadata.",
            details={"dish_id": dish.id},
        )

    allowed = (
        norm_diet == "nonveg"
        or (norm_diet == "eggetarian" and veg_type in {"veg", "egg"})
        or (norm_diet == "veg" and veg_type == "veg")
        or (norm_diet == "jain" and veg_type == "veg" and jain_friendly)
    )
    if not allowed:
        dish_name = sanitize_untrusted_text(dish.name)
        raise GuardrailError(
            code="DIET_VIOLATION",
            message=(
                f"'{dish_name}' (veg_type={veg_type}, jain_friendly={jain_friendly}) "
                f"violates '{norm_diet}' diet."
            ),
            suggested_next_step=f"Search for dishes that comply with your '{norm_diet}' diet.",
            details={
                "dish_id": dish.id,
                "veg_type": veg_type,
                "jain_friendly": jain_friendly,
                "diet": norm_diet,
            },
        )


def check_budget(
    total: int,
    *,
    hard_max_total: int | None = None,
    profile_budget: int | None = None,
) -> dict[str, Any] | None:
    """Enforce hard max_total cap; return non-blocking warning for profile budget."""
    if hard_max_total is not None and total > hard_max_total:
        raise GuardrailError(
            code="BUDGET_EXCEEDED",
            message=f"Cart total Rs {total} exceeds your hard limit of Rs {hard_max_total}.",
            suggested_next_step=(
                "Remove an item, reduce quantity, or swap for a lower-priced dish."
            ),
            details={"total": total, "max_total": hard_max_total},
        )
    if profile_budget is not None and total > profile_budget:
        return {
            "code": "PROFILE_BUDGET_WARNING",
            "message": (
                f"Cart total Rs {total} is above your default profile budget "
                f"of Rs {profile_budget}."
            ),
            "total": total,
            "profile_budget": profile_budget,
        }
    return None


def requires_high_value_confirmation(
    total: int, threshold: int = DEFAULT_HIGH_VALUE_THRESHOLD
) -> bool:
    """Return True strictly when total exceeds the high-value threshold (Rs 2,000)."""
    return total > threshold


def sanitize_untrusted_text(
    value: str | None, max_len: int = MAX_UNTRUSTED_NAME_LENGTH
) -> str:
    """Strip control/bidi/zero-width chars, collapse whitespace, and truncate."""
    if not value:
        return ""
    cleaned = _CTRL_AND_BIDI_RE.sub(" ", str(value))
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def project_restaurant_for_agent(
    restaurant: Restaurant,
    *,
    eta_minutes: int | None = None,
    currently_open_by_hours: bool | None = None,
) -> dict[str, Any]:
    """Allowlisted restaurant projection for LLMs/agents (EXCLUDES description)."""
    data: dict[str, Any] = {
        "id": restaurant.id,
        "name": sanitize_untrusted_text(restaurant.name),
        "city": sanitize_untrusted_text(restaurant.city, max_len=60),
        "cuisine": sanitize_untrusted_text(restaurant.cuisine, max_len=60),
        "rating": restaurant.rating,
        "open_hours": restaurant.open_hours,
        "is_open": restaurant.is_open,
        "price_band": restaurant.price_band,
    }
    if eta_minutes is not None:
        data["eta_minutes"] = eta_minutes
    if currently_open_by_hours is not None:
        data["currently_open_by_hours"] = currently_open_by_hours
    return data


def project_dish_for_agent(
    dish: Dish,
    *,
    restaurant_name: str | None = None,
    eta_minutes: int | None = None,
) -> dict[str, Any]:
    """Allowlisted dish projection for LLMs/agents with sanitized name."""
    data: dict[str, Any] = {
        "id": dish.id,
        "restaurant_id": dish.restaurant_id,
        "name": sanitize_untrusted_text(dish.name),
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": list(dish.allergens) if isinstance(dish.allergens, list) else None,
        "price": dish.price,
        "prep_minutes": dish.prep_minutes,
        "rating": dish.rating,
    }
    if restaurant_name is not None:
        data["restaurant_name"] = sanitize_untrusted_text(restaurant_name)
    if eta_minutes is not None:
        data["eta_minutes"] = eta_minutes
    return data


def log_guardrail_block(
    db_session: Session | None,
    error: GuardrailError,
    *,
    user_id: str | None = None,
    session_id: str | None = None,
    order_id: str | None = None,
    tool_name: str | None = None,
) -> None:
    """Persist a guardrail.blocked audit event when a DB session is provided."""
    if db_session is None:
        return
    event = Event(
        event_type="guardrail.blocked",
        user_id=user_id,
        session_id=session_id,
        order_id=order_id,
        tool_name=tool_name,
        status="blocked",
        error_code=error.code,
        payload=error.to_dict(),
    )
    db_session.add(event)
    db_session.commit()


def evaluate_dish_safety(
    dish: Dish,
    *,
    effective_diet: str,
    excluded_allergens: Iterable[str] | None,
    db_session: Session | None = None,
    user_id: str | None = None,
    session_id: str | None = None,
    tool_name: str | None = None,
) -> None:
    """Run diet and allergen guardrails; log guardrail.blocked event on any refusal."""
    try:
        check_dish_diet(dish, effective_diet)
        check_dish_allergens(dish, excluded_allergens)
    except GuardrailError as exc:
        log_guardrail_block(
            db_session,
            exc,
            user_id=user_id,
            session_id=session_id,
            tool_name=tool_name,
        )
        raise
