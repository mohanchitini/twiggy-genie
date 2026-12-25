"""Strict deterministic confirmation classifier for Genie's code-level order gate."""

from __future__ import annotations

import re
from typing import Literal

ConfirmationDecision = Literal["yes", "no", "other"]

_MODIFIER_WORDS_RE = re.compile(
    r"\b(but|except|however|change|swap|remove|delete|drop|add|instead|wait|hold|"
    r"make\s+it|without|actually|maybe|later|less|more|different|another|extra|"
    r"qty|quantity|one\s+more|half|double|only|par|lekin|magar|badal|hata)\b",
    re.I,
)

_CLEAR_YES_EXACT: frozenset[str] = frozenset(
    {
        "yes",
        "yes please",
        "yep",
        "yeah",
        "yup",
        "sure",
        "ok",
        "okay",
        "confirm",
        "confirmed",
        "confirm order",
        "place it",
        "place order",
        "place the order",
        "go ahead",
        "proceed",
        "do it",
        "yes go ahead",
        "yes confirm",
        "yes place it",
        "yes place the order",
        "yes order it",
        "order it",
        "looks good",
        "looks good order it",
        "looks good place it",
        "sounds good",
        "haan",
        "ha",
        "haan ji",
        "haan kar do",
        "han kar do",
        "kar do",
        "theek hai kar do",
        "order kar do",
    }
)

_CLEAR_NO_EXACT: frozenset[str] = frozenset(
    {
        "no",
        "nope",
        "nah",
        "cancel",
        "cancel it",
        "stop",
        "never mind",
        "nevermind",
        "dont order",
        "do not order",
        "dont place it",
        "do not place it",
        "nahi",
        "na",
        "nahi chahiye",
        "mat karo",
        "cancel kar do",
    }
)


def classify_confirmation(text: str) -> ConfirmationDecision:
    """Return 'yes' only for an unambiguous confirmation with no modifying clause."""
    raw = text.strip()
    if not raw or "?" in raw:
        return "other"

    # Any modifying word, digit, or negation prevents treating text as a "yes".
    normalized = re.sub(r"[^a-zA-Z0-9\s]", " ", raw.lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()

    if normalized in _CLEAR_NO_EXACT:
        return "no"

    if _MODIFIER_WORDS_RE.search(normalized) or re.search(r"\d", normalized):
        return "other"

    if normalized in _CLEAR_YES_EXACT:
        return "yes"

    return "other"
