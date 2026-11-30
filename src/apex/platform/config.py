"""Typed, environment-driven configuration with secret-safe presentation."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_NAME = "APEX_CORE"


class AppEnvironment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class LLMProvider(StrEnum):
    DISABLED = "disabled"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    LOCAL = "local"


def _redact_url(value: str) -> str:
    """Return a URL safe to log, replacing any password with ``***``."""
    parts = urlsplit(value)
    if parts.password is None:
        return value
    host = parts.hostname or ""
    if parts.port is not None:
        host = f"{host}:{parts.port}"
    user = parts.username or ""
    return urlunsplit((parts.scheme, f"{user}:***@{host}", parts.path, parts.query, parts.fragment))


class Settings(BaseSettings):
    """Validated application settings.

    Secrets are held as :class:`~pydantic.SecretStr` and must be rendered with
    :meth:`safe_dict` before logging or inclusion in a tool output.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: AppEnvironment = AppEnvironment.DEVELOPMENT
    log_level: LogLevel = LogLevel.INFO
    database_url: str = "postgresql+psycopg://apex:apex@postgres:5432/apex"
    redis_url: str = "redis://redis:6379/0"
    qdrant_url: str = "http://qdrant:6333"
    llm_provider: LLMProvider = LLMProvider.DISABLED
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = ""
    fastf1_cache_dir: Path = Path("/app/.cache/fastf1")
    openf1_live_enabled: bool = False
    health_check_timeout_seconds: float = Field(default=2.0, gt=0.0)
    knowledge_collection: str = "apex_engineering_knowledge"
    knowledge_embedding_model: str = "hash-embed-v1"
    knowledge_embedding_dimensions: int = Field(default=128, ge=8, le=4096)
    knowledge_chunk_max_chars: int = Field(default=1200, ge=200, le=8000)
    knowledge_chunk_overlap_chars: int = Field(default=200, ge=0)
    agent_max_tool_calls: int = Field(default=6, ge=1, le=12)
    strategy_max_candidates: int = Field(default=50, ge=1, le=500)
    strategy_default_simulation_count: int = Field(default=200, ge=1, le=2000)
    strategy_default_seed: int = Field(default=42, ge=0, le=2**31 - 1)
    auth_enabled: bool = False
    auth_api_token: SecretStr = SecretStr("")
    auth_role: str = "viewer"
    rate_limit_enabled: bool = False
    rate_limit_requests_per_window: int = Field(default=120, ge=1, le=10_000)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    simulation_quota_per_window: int = Field(default=20, ge=1, le=10_000)
    simulation_quota_window_seconds: int = Field(default=60, ge=1, le=3600)
    metrics_enabled: bool = True

    @model_validator(mode="after")
    def validate_knowledge_configuration(self) -> Settings:
        if self.knowledge_chunk_overlap_chars >= self.knowledge_chunk_max_chars:
            raise ValueError(
                "KNOWLEDGE_CHUNK_OVERLAP_CHARS must be smaller than "
                "KNOWLEDGE_CHUNK_MAX_CHARS"
            )
        if self.knowledge_embedding_model != "hash-embed-v1":
            raise ValueError("only hash-embed-v1 is available in local deterministic mode")
        return self

    @model_validator(mode="after")
    def validate_llm_configuration(self) -> Settings:
        if self.llm_provider is LLMProvider.DISABLED:
            return self
        if not self.llm_api_key.get_secret_value():
            raise ValueError("LLM_API_KEY is required when LLM_PROVIDER is enabled")
        if not self.llm_model.strip():
            raise ValueError("LLM_MODEL is required when LLM_PROVIDER is enabled")
        return self

    @model_validator(mode="after")
    def validate_auth_configuration(self) -> Settings:
        if self.auth_enabled and not self.auth_api_token.get_secret_value():
            raise ValueError("AUTH_API_TOKEN is required when AUTH_ENABLED is true")
        if self.auth_role not in {"viewer", "editor", "admin"}:
            raise ValueError("AUTH_ROLE must be viewer, editor or admin")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env is AppEnvironment.PRODUCTION

    def safe_dict(self) -> dict[str, object]:
        """Return settings with credential material redacted."""
        values: dict[str, object] = self.model_dump()
        values["llm_api_key"] = "***" if self.llm_api_key.get_secret_value() else ""
        values["auth_api_token"] = (
            "***" if self.auth_api_token.get_secret_value() else ""
        )
        values["database_url"] = _redact_url(self.database_url)
        values["redis_url"] = _redact_url(self.redis_url)
        return values


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()


def reload_settings() -> Settings:
    """Clear the settings cache and read configuration again."""
    get_settings.cache_clear()
    return get_settings()
