"""Canonical allergen, diet, and sanitization constants for guardrails."""

from __future__ import annotations

import re

# The exact 7 allergen labels recorded in the Twiggy dataset.
# Any user allergen outside this set MUST fail closed (ALLERGEN_DATA_MISSING).
TRACKED_ALLERGENS: frozenset[str] = frozenset(
    {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
)

ALLERGEN_SYNONYMS: dict[str, str] = {
    # peanut
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "moongfali": "peanut",
    "mungfali": "peanut",
    "singdana": "peanut",
    # tree_nut
    "tree_nut": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "kaju": "tree_nut",
    "walnut": "tree_nut",
    "walnuts": "tree_nut",
    "pistachio": "tree_nut",
    "pistachios": "tree_nut",
    "pista": "tree_nut",
    "hazelnut": "tree_nut",
    "hazelnuts": "tree_nut",
    "pecan": "tree_nut",
    "macadamia": "tree_nut",
    "brazil nut": "tree_nut",
    # dairy
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "cream": "dairy",
    "butter": "dairy",
    "ghee": "dairy",
    "cheese": "dairy",
    "paneer": "dairy",
    "curd": "dairy",
    "yogurt": "dairy",
    "yoghurt": "dairy",
    "dahi": "dairy",
    "malai": "dairy",
    # gluten
    "gluten": "gluten",
    "wheat": "gluten",
    "maida": "gluten",
    "atta": "gluten",
    "barley": "gluten",
    "rye": "gluten",
    # soy
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "soy sauce": "soy",
    "soya sauce": "soy",
    "tofu": "soy",
    "edamame": "soy",
    # shellfish
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "crustacean": "shellfish",
    "crustaceans": "shellfish",
    # egg
    "egg": "egg",
    "eggs": "egg",
    "anda": "egg",
    "egg white": "egg",
    "egg yolk": "egg",
}

# Defense-in-depth word-boundary patterns on untrusted dish names.
NAME_ALLERGEN_PATTERNS: dict[str, re.Pattern[str]] = {
    "peanut": re.compile(r"\b(peanuts?|groundnuts?|moongfali|mungfali|singdana)\b", re.I),
    "tree_nut": re.compile(
        r"\b(almonds?|cashews?|kaju|walnuts?|pistachios?|pista|hazelnuts?|pecans?|macadamia)\b",
        re.I,
    ),
    "dairy": re.compile(
        r"\b(paneer|butter|cheese|cream|milk|malai|ghee|rasmalai|custard|gulab\s+jamun)\b",
        re.I,
    ),
    "gluten": re.compile(r"\b(wheat|maida|atta|paratha|naan|roti|noodles|bhature)\b", re.I),
    "soy": re.compile(r"\b(soya?|tofu|edamame|manchurian|schezwan|hakka)\b", re.I),
    "shellfish": re.compile(r"\b(prawns?|shrimp|crab|lobster|shellfish)\b", re.I),
    "egg": re.compile(r"\b(eggs?|omelette|omelet|anda)\b", re.I),
    "fish": re.compile(
        r"\b(fish|salmon|tuna|cod|mackerel|sardine|pomfret|surmai|rohu|hilsa)\b", re.I
    ),
}

# Higher rank = strictly more restrictive diet.
DIET_RANK: dict[str, int] = {
    "nonveg": 0,
    "eggetarian": 1,
    "veg": 2,
    "jain": 3,
}

VALID_VEG_TYPES: frozenset[str] = frozenset({"veg", "egg", "nonveg"})
DEFAULT_HIGH_VALUE_THRESHOLD = 2000
MAX_UNTRUSTED_NAME_LENGTH = 120
