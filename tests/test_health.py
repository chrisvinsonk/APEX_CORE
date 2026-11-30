"""Tests for FOUND-008 liveness and readiness endpoints."""

import socket
from datetime import datetime
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from apex.platform import health
from apex.platform.app import app, create_app
from apex.platform.config import APP_NAME, Settings
from apex.platform.health import (
    DependencyCheck,
    DependencyStatus,
    ReadinessStatus,
    _http_check,
    _probe_netloc,
    _tcp_check,
    create_health_router,
    default_probe,
)


def _utc_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None, "health timestamps must carry a UTC offset"
    return parsed


def _app_with_probe(probe: health.Probe) -> FastAPI:
    instance = FastAPI()
    instance.state.settings = Settings(_env_file=None, health_check_timeout_seconds=0.05)
    instance.include_router(create_health_router(probe))
    return instance


def _check(name: str, status: DependencyStatus) -> DependencyCheck:
    return DependencyCheck(name=name, status=status)


def test_liveness_is_dependency_free_and_typed() -> None:
    def forbidden_probe(settings: Settings) -> list[DependencyCheck]:
        raise AssertionError("liveness must not call the dependency probe")

    response = TestClient(_app_with_probe(forbidden_probe)).get("/health/live")
    assert response.status_code == 200

    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == APP_NAME
    assert isinstance(payload["version"], str)
    assert _utc_timestamp(payload["timestamp"]).utcoffset() is not None


def test_readiness_is_ready_when_all_dependencies_are_up() -> None:
    def healthy_probe(settings: Settings) -> list[DependencyCheck]:
        return [_check("postgres", DependencyStatus.UP), _check("redis", DependencyStatus.UP)]

    response = TestClient(_app_with_probe(healthy_probe)).get("/health/ready")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == ReadinessStatus.READY
    assert [item["name"] for item in payload["dependencies"]] == ["postgres", "redis"]
    assert _utc_timestamp(payload["checked_at"]).utcoffset() is not None


def test_readiness_is_degraded_with_503_on_partial_failure() -> None:
    def partial_probe(settings: Settings) -> list[DependencyCheck]:
        return [
            _check("postgres", DependencyStatus.UP),
            DependencyCheck(name="redis", status=DependencyStatus.DOWN, detail="refused"),
        ]

    response = TestClient(_app_with_probe(partial_probe)).get("/health/ready")

    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == ReadinessStatus.DEGRADED
    assert payload["dependencies"][1]["detail"] == "refused"


def test_readiness_handles_empty_probe_result() -> None:
    def empty_probe(settings: Settings) -> list[DependencyCheck]:
        return []

    response = TestClient(_app_with_probe(empty_probe)).get("/health/ready")

    assert response.status_code == 200
    assert response.json()["status"] == ReadinessStatus.READY
    assert response.json()["dependencies"] == []


def test_created_app_exposes_both_health_routes() -> None:
    client = TestClient(create_app())

    assert client.get("/health/live").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    assert "/health/live" in paths
    assert "/health/ready" in paths
    assert client.get("/health/live").headers.get("X-Correlation-ID") is not None


def test_module_level_app_has_health_routes() -> None:
    assert TestClient(app).get("/health/live").status_code == 200


def test_default_probe_reports_down_without_leaking_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*args: object, **kwargs: object) -> object:
        raise OSError("connection refused")

    monkeypatch.setattr(health.socket, "create_connection", refuse)
    monkeypatch.setattr(health, "urlopen", refuse)
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://apex:secret-password@db:5432/apex",
        redis_url="redis://:secret-password@cache:6379/0",
        qdrant_url="http://vector:6333",
        health_check_timeout_seconds=0.05,
    )

    checks = default_probe(settings)

    assert [item.name for item in checks] == ["postgres", "redis", "qdrant"]
    assert all(item.status is DependencyStatus.DOWN for item in checks)
    assert "secret-password" not in str(checks)
    assert checks[0].detail == "db:5432 unreachable (OSError)"
    assert checks[2].detail == "vector:6333 unreachable (OSError)"


def test_tcp_check_detects_a_listening_socket() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]

        result = _tcp_check("local", f"tcp://127.0.0.1:{port}", 1, 0.5)

    assert result.status is DependencyStatus.UP
    assert result.detail == f"127.0.0.1:{port}"


def test_http_check_rejects_unsupported_scheme() -> None:
    result = _http_check("qdrant", "file:///etc/passwd", "/readyz", 0.5)

    assert result.status is DependencyStatus.DOWN
    assert result.detail == "unsupported scheme (file)"


def test_probe_netloc_strips_credentials_and_handles_bad_ports() -> None:
    assert _probe_netloc(urlsplit("redis://user:pass@cache:6379/0"), 6379) == "cache:6379"
    assert _probe_netloc(urlsplit("redis://user:pass@cache:not-a-port/0"), 6379) == "cache:6379"


def test_invalid_health_timeout_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, health_check_timeout_seconds=0)
