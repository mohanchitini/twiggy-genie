"""Deterministic extraction and enforcement of conversation-scoped constraints.

Restrictions stated during a conversation (diet, allergens, hard max_total) are
persisted on `chat_sessions`, can only tighten (never loosen), and remain active
for the entire conversation even if the cart is emptied.
"""

from __future__ import annotations

import re
from typing import Any

from app.guardrails.constants import ALLERGEN_SYNONYMS
from app.guardrails.errors import GuardrailError
from app.guardrails.service import (
    effective_allergens,
    effective_max_total,
    normalize_allergen,
    stricter_diet,
)
from app.models import ChatSession

_BUDGET_RE = re.compile(
    r"\b(?:under|below|within|less\s+than|max(?:imum)?|up\s*to|upto|at\s+most|budget\s+of?)"
    r"\s*(?:rs\.?|inr|₹)?\s*(\d{2,5})\b",
    re.I,
)

# Negative phrases that imply excluding an allergen (tracked or untracked).
_ALLERGEN_PHRASE_RE = re.compile(
    r"(?:no|without|avoid|exclude|allergic\s+to|allergy\s+to|free\s+of|don'?t\s+want|"
    r"can'?t\s+eat|cannot\s+eat|intolerant\s+to)\s+([a-z][a-z_\-\s]{1,24}?)"
    r"(?=[,.;!?]|\band\b|\bunder\b|\bbelow\b|\bwithin\b|\bi\s+am\b|\bi'?m\b|\bplease\b|"
    r"\bfor\b|\bwith\b|\bthat\b|\bto\b|\bin\b|$)",
    re.I,
)
_ALLERGEN_FREE_RE = re.compile(
    r"\b(gluten|dairy|lactose|soy|soya|peanut|peanuts|groundnut|nut|nuts|tree[\s_\-]?nut|"
    r"egg|eggs|shellfish|fish|sesame|mustard|celery)[\s\-]+free\b",
    re.I,
)

_STOP_NOUNS = frozenset(
    {
        "spicy",
        "spice",
        "thanks",
        "worries",
        "problem",
        "idea",
        "matter",
        "hurry",
        "rush",
        "onion",
        "garlic",
        "sugar",
        "salt",
        "oil",
        "meat",
        "chicken",
        "mutton",
        "nonveg",
        "non veg",
        "non-veg",
        "order",
        "more",
        "wait",
        "change",
        "clue",
        "doubt",
        "preferences",
        "preference",
    }
)

# Common untracked allergens we explicitly recognize & persist so fail-closed triggers.
_EXTRA_KNOWN_ALLERGENS = frozenset({"fish", "sesame", "mustard", "celery", "lupin", "sulfite"})


def extract_conversation_constraints(text: str) -> dict[str, Any]:
    """Deterministically extract diet, allergen, and hard max_total constraints."""
    lower = text.strip().lower()
    diet: str | None = None
    if re.search(r"\bjain\b", lower):
        diet = "jain"
    elif re.search(r"\beggetarian\b", lower):
        diet = "eggetarian"
    elif (
        re.search(
            r"\b(?:i\s+am|i'?m|make\s+it|keep\s+it|strictly|only)\s+(?:a\s+)?veg(?:etarian)?\b",
            lower,
        )
        or re.search(r"\bvegetarian\b", lower)
    ) and not re.search(r"\bnon[\s\-]?veg", lower):
        diet = "veg"

    found_allergens: list[str] = []
    for match in _ALLERGEN_FREE_RE.finditer(lower):
        found_allergens.append(normalize_allergen(match.group(1)))

    for match in _ALLERGEN_PHRASE_RE.finditer(lower):
        raw_phrase = re.sub(r"\s+", " ", match.group(1).strip().lower())
        for part in re.split(r"\s+(?:or|and)\s+", raw_phrase):
            candidate = part.strip(" .,")
            if not candidate or candidate in _STOP_NOUNS:
                continue
            # Check exact synonym or untracked allergen token
            norm = normalize_allergen(candidate)
            first_word = candidate.split(" ", 1)[0]
            first_norm = normalize_allergen(first_word)
            if candidate in ALLERGEN_SYNONYMS or norm in ALLERGEN_SYNONYMS.values():
                found_allergens.append(norm)
            elif candidate in _EXTRA_KNOWN_ALLERGENS or norm in _EXTRA_KNOWN_ALLERGENS:
                found_allergens.append(norm)
            elif first_word in ALLERGEN_SYNONYMS:
                found_allergens.append(first_norm)
            elif first_word in _EXTRA_KNOWN_ALLERGENS:
                found_allergens.append(first_word)

    max_total: int | None = None
    m_budget = _BUDGET_RE.search(lower)
    if m_budget:
        amount = int(m_budget.group(1))
        if amount > 0:
            max_total = amount

    return {
        "diet": diet,
        "allergens": effective_allergens(found_allergens),
        "max_total": max_total,
    }


def merge_session_constraints(chat_session: ChatSession, user_text: str) -> dict[str, Any]:
    """Extract restrictions from user_text and tighten chat_session persistently."""
    extracted = extract_conversation_constraints(user_text)

    if extracted["allergens"]:
        chat_session.session_excluded_allergens = effective_allergens(
            chat_session.session_excluded_allergens, extracted["allergens"]
        )

    if extracted["diet"] is not None:
        current = chat_session.session_diet_override or "nonveg"
        try:
            chat_session.session_diet_override = stricter_diet(current, extracted["diet"])
        except GuardrailError:
            pass

    if extracted["max_total"] is not None:
        chat_session.session_max_total = effective_max_total(
            chat_session.session_max_total, extracted["max_total"]
        )

    return {
        "session_diet_override": chat_session.session_diet_override,
        "session_excluded_allergens": list(chat_session.session_excluded_allergens or []),
        "session_max_total": chat_session.session_max_total,
    }


def apply_session_constraints_to_tool_args(
    tool_name: str,
    args: dict[str, Any],
    chat_session: ChatSession,
) -> dict[str, Any]:
    """Attach persisted conversation constraints to MCP tool args (tightening only)."""
    merged = dict(args)
    session_allergens = list(chat_session.session_excluded_allergens or [])
    session_diet = chat_session.session_diet_override
    session_max = chat_session.session_max_total

    if tool_name in {"search_restaurants", "get_menu", "add_to_cart"}:
        if session_allergens:
            merged["excluded_allergens"] = effective_allergens(
                merged.get("excluded_allergens"), session_allergens
            )
        if session_diet:
            req_diet = merged.get("diet")
            try:
                merged["diet"] = stricter_diet(session_diet, req_diet)
            except GuardrailError:
                merged["diet"] = session_diet

    if tool_name == "add_to_cart" and session_max is not None:
        merged["max_total"] = effective_max_total(merged.get("max_total"), session_max)
    elif tool_name in {"search_restaurants", "get_menu"} and session_max is not None:
        merged["max_price"] = effective_max_total(merged.get("max_price"), session_max)

    return merged
