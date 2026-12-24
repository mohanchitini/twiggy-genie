"""Phase 0 repository skeleton and dataset sanity checks."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"
BACKEND_DIR = REPO_ROOT / "backend"


def test_required_backend_packages_importable() -> None:
    packages = [
        "app",
        "app.auth",
        "app.commerce",
        "app.guardrails",
        "app.mcp_server",
        "app.agent",
        "app.realtime",
        "app.ops",
    ]
    for pkg in packages:
        module = importlib.import_module(pkg)
        assert module is not None


def test_dataset_files_present_with_expected_counts() -> None:
    restaurants = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
    intents = json.loads((DATA_DIR / "intents.json").read_text(encoding="utf-8"))

    assert len(restaurants) == 120
    assert len(dishes) == 3000
    assert len(intents) == 40
    assert restaurants[0]["id"] == "R001"
    assert dishes[0]["id"] == "D0001"


def test_requirements_are_pinned() -> None:
    req_lines = [
        line.strip()
        for line in (BACKEND_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert req_lines, "requirements.txt must not be empty"
    for line in req_lines:
        assert "==" in line, f"Unpinned dependency: {line}"


def test_env_example_and_gitignore_safety() -> None:
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")

    assert "GEMINI_API_KEY=" in env_example
    assert "GROQ_API_KEY=" in env_example
    assert "DATABASE_URL=" in env_example
    assert "ENFORCE_OPEN_HOURS=false" in env_example
    assert ".env" in gitignore.splitlines()
