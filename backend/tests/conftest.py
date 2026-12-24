"""Shared pytest fixtures and database safety guards.

Tests MUST NEVER run migrations, downgrades, drops, or wipes against the
production/deploy database configured in DATABASE_URL.
"""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings, normalize_database_url
from app.db import get_db
from app.main import create_app


def _db_identity(url: str) -> tuple[str, str, str]:
    normalized = normalize_database_url(url)
    parsed = urlsplit(normalized)
    if parsed.scheme.startswith("sqlite"):
        return ("sqlite", "", parsed.path)
    return (parsed.scheme, (parsed.hostname or "").lower(), parsed.path.lstrip("/"))


def assert_safe_test_db(test_url: str, prod_url: str | None) -> None:
    """Refuse to run tests if test_url points to the same database as DATABASE_URL."""
    if not test_url or not test_url.strip():
        raise RuntimeError("Test database URL must not be empty.")
    if not prod_url or not prod_url.strip():
        return
    if _db_identity(test_url) == _db_identity(prod_url):
        raise RuntimeError(
            "REFUSING TO RUN TESTS: test database matches DATABASE_URL. "
            "Configure a separate TEST_DATABASE_URL or use the default local SQLite test DB."
        )


def _get_prod_database_url_raw() -> str:
    env_val = os.environ.get("DATABASE_URL")
    if env_val:
        return env_val
    # Read from settings (.env) without ever printing or logging the value.
    return get_settings().database_url.get_secret_value()


def _get_test_database_url_raw() -> str:
    env_val = os.environ.get("TEST_DATABASE_URL")
    if env_val is not None and env_val.strip():
        return env_val.strip()
    return get_settings().test_database_url.get_secret_value().strip()


def make_alembic_config(db_url: str) -> Config:
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture(scope="session", autouse=True)
def _verify_test_database_is_isolated() -> None:
    """Guardrail executed once per test session before any DB fixtures run."""
    configured_test_url = _get_test_database_url_raw()
    if configured_test_url:
        assert_safe_test_db(configured_test_url, _get_prod_database_url_raw())


@pytest.fixture()
def test_db_url(tmp_path: Path) -> str:
    """Return an isolated local SQLite DB URL for fast unit tests."""
    return f"sqlite:///{(tmp_path / 'test.db').as_posix()}"


@pytest.fixture(scope="session")
def pg_engine() -> Generator[Engine, None, None]:
    """Session-scoped Postgres engine backed strictly by TEST_DATABASE_URL (Neon test branch)."""
    raw_test_url = _get_test_database_url_raw()
    if not raw_test_url:
        pytest.skip("TEST_DATABASE_URL is not configured.")
    assert_safe_test_db(raw_test_url, _get_prod_database_url_raw())
    url = normalize_database_url(raw_test_url)
    if not url.startswith("postgresql"):
        pytest.skip("TEST_DATABASE_URL is not a PostgreSQL URL.")

    command.upgrade(make_alembic_config(url), "head")
    engine = create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)
    try:
        from app.commerce.seed import seed_database

        with Session(engine) as session:
            seed_database(session)
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def pg_session_factory(pg_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=pg_engine, autoflush=False, expire_on_commit=False)


@pytest.fixture()
def db_engine(test_db_url: str) -> Generator[Engine, None, None]:
    """Yield a migrated SQLAlchemy engine backed strictly by the isolated test DB."""
    command.upgrade(make_alembic_config(test_db_url), "head")
    connect_args = {"check_same_thread": False} if test_db_url.startswith("sqlite") else {}
    engine = create_engine(test_db_url, connect_args=connect_args)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    factory = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def fastapi_app(db_engine: Engine):
    factory = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    app = create_app(start_background_tasks=False, mount_mcp=False)

    def _override_get_db() -> Generator[Session, None, None]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    return app
