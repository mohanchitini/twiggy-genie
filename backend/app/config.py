"""Application configuration loaded from environment / repo-root .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_ROOT / ".env"


def normalize_database_url(raw_url: str) -> str:
    """Convert Postgres / Neon connection URLs to SQLAlchemy's psycopg v3 dialect."""
    url = raw_url.strip()
    if not url:
        raise ValueError("DATABASE_URL is empty")
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql+psycopg2://"):
        return "postgresql+psycopg://" + url[len("postgresql+psycopg2://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


class Settings(BaseSettings):
    """Runtime settings for Twiggy Genie backend."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Database
    database_url: SecretStr = Field(default=SecretStr(""))
    test_database_url: SecretStr = Field(default=SecretStr(""))

    # Auth & security
    token_ttl_hours: int = 24
    eval_rate_limit_per_min: int = 120
    admin_email: str = "admin@twiggy.local"
    admin_password: SecretStr = Field(default=SecretStr(""))
    demo_ops_token: SecretStr = Field(default=SecretStr(""))

    # Commerce & simulator
    enforce_open_hours: bool = False
    avg_delivery_speed_kmph: float = 25.0
    simulator_step_seconds: int = 20
    confirmation_ttl_minutes: int = 10
    high_value_threshold: int = 2000

    # MCP transport security & internal agent MCP target
    mcp_allowed_hosts: str = "localhost:*,127.0.0.1:*"
    mcp_allowed_origins: str = "http://localhost:*,http://127.0.0.1:*"
    mcp_self_url: str = ""
    port: int = 8000

    # LLM providers (Gemini primary, Groq fallback)
    gemini_api_key: SecretStr = Field(default=SecretStr(""))
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_api_key: SecretStr = Field(default=SecretStr(""))
    groq_model: str = "openai/gpt-oss-120b"
    llm_timeout_seconds: int = 20
    agent_max_steps: int = 8
    agent_turn_timeout_seconds: int = 45

    # CORS
    cors_origins: str = "http://localhost:3000"

    def get_database_url(self) -> str:
        """Return the normalized SQLAlchemy database URL without logging it."""
        return normalize_database_url(self.database_url.get_secret_value())

    def get_mcp_self_url(self) -> str:
        """Return the /mcp URL Genie calls as an MCP client (local or Render)."""
        explicit = self.mcp_self_url.strip()
        if explicit:
            return explicit
        return f"http://127.0.0.1:{self.port}/mcp"

    @property
    def mcp_allowed_hosts_list(self) -> list[str]:
        return _split_csv(self.mcp_allowed_hosts)

    @property
    def mcp_allowed_origins_list(self) -> list[str]:
        return _split_csv(self.mcp_allowed_origins)

    @property
    def cors_origins_list(self) -> list[str]:
        return _split_csv(self.cors_origins)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
