"""Tests for FOUND-004 configuration and secret handling."""

import pytest
from pydantic import ValidationError

from apex.platform.app import create_app
from apex.platform.config import (
    AppEnvironment,
    LLMProvider,
    LogLevel,
    Settings,
    get_settings,
    reload_settings,
)


def test_default_settings_keep_external_access_disabled() -> None:
    settings = Settings(_env_file=None)
    assert settings.app_env is AppEnvironment.DEVELOPMENT
    assert settings.log_level is LogLevel.INFO
    assert settings.llm_provider is LLMProvider.DISABLED
    assert settings.openf1_live_enabled is False


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, log_level="VERBOSE")


def test_invalid_environment_name_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="prod")


def test_enabled_llm_requires_key_and_model() -> None:
    with pytest.raises(ValidationError, match="LLM_API_KEY"):
        Settings(_env_file=None, llm_provider="openai", llm_model="gpt-test")

    with pytest.raises(ValidationError, match="LLM_MODEL"):
        Settings(_env_file=None, llm_provider="openai", llm_api_key="test-key")

    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        llm_api_key="test-key",
        llm_model="gpt-test",
    )
    assert settings.llm_provider is LLMProvider.OPENAI


def test_safe_dict_redacts_secrets_and_url_passwords() -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="local",
        llm_api_key="super-secret-value",
        llm_model="local-test",
        database_url="postgresql+psycopg://apex:db-password@postgres:5432/apex",
        redis_url="redis://:redis-password@redis:6379/0",
    )
    safe = settings.safe_dict()

    assert safe["llm_api_key"] == "***"
    assert "super-secret-value" not in str(safe)
    assert "super-secret-value" not in repr(settings)
    assert safe["database_url"] == "postgresql+psycopg://apex:***@postgres:5432/apex"
    assert safe["redis_url"] == "redis://:***@redis:6379/0"


def test_cached_settings_are_reloaded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    settings = reload_settings()
    assert settings.is_production is True
    assert get_settings() is settings

    monkeypatch.setenv("APP_ENV", "test")
    reloaded = reload_settings()
    assert reloaded.app_env is AppEnvironment.TEST
    assert reloaded is not settings


def test_app_exposes_validated_settings_on_state() -> None:
    app = create_app()
    assert isinstance(app.state.settings, Settings)
