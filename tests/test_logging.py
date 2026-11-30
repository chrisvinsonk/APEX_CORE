"""Tests for FOUND-005 structured logging and correlation IDs."""

import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apex.platform.app import create_app
from apex.platform.logging import (
    CORRELATION_ID_HEADER,
    CorrelationIdMiddleware,
    JsonFormatter,
    bind_correlation_id,
    get_correlation_id,
    sanitize_correlation_id,
)


def _app_with_probe() -> FastAPI:
    app = FastAPI()
    app.add_middleware(CorrelationIdMiddleware)

    @app.get("/ping")
    def ping() -> dict[str, str | None]:
        return {"correlation_id": get_correlation_id()}

    return app


def test_valid_caller_id_is_echoed_and_bound() -> None:
    client = TestClient(_app_with_probe())
    response = client.get("/ping", headers={CORRELATION_ID_HEADER: "trace-123"})

    assert response.status_code == 200
    assert response.headers[CORRELATION_ID_HEADER] == "trace-123"
    assert response.json()["correlation_id"] == "trace-123"


def test_missing_or_unsafe_id_is_replaced() -> None:
    client = TestClient(_app_with_probe())

    generated = client.get("/ping")
    generated_id = generated.headers[CORRELATION_ID_HEADER]
    assert sanitize_correlation_id(generated_id) == generated_id
    assert generated.json()["correlation_id"] == generated_id

    replaced = client.get("/ping", headers={CORRELATION_ID_HEADER: "bad header with spaces"})
    replaced_id = replaced.headers[CORRELATION_ID_HEADER]
    assert replaced_id != "bad header with spaces"
    assert sanitize_correlation_id(replaced_id) == replaced_id


def test_context_is_restored_after_request_and_nested_binding() -> None:
    client = TestClient(_app_with_probe())
    client.get("/ping", headers={CORRELATION_ID_HEADER: "trace-123"})
    assert get_correlation_id() is None

    with bind_correlation_id("job-1"):
        assert get_correlation_id() == "job-1"
        with bind_correlation_id("job-2"):
            assert get_correlation_id() == "job-2"
        assert get_correlation_id() == "job-1"
    assert get_correlation_id() is None


def test_request_log_is_json_and_never_contains_query_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="apex.http")
    client = TestClient(_app_with_probe())
    client.get("/ping?api_key=do-not-log", headers={CORRELATION_ID_HEADER: "trace-456"})

    records = [record for record in caplog.records if record.name == "apex.http"]
    assert len(records) == 1
    payload = json.loads(JsonFormatter().format(records[0]))

    assert payload["correlation_id"] == "trace-456"
    assert payload["http_method"] == "GET"
    assert payload["http_path"] == "/ping"
    assert payload["status_code"] == 200
    assert payload["level"] == "DEBUG"
    assert "do-not-log" not in json.dumps(payload)
    assert "api_key" not in json.dumps(payload)


def test_created_app_has_correlation_middleware() -> None:
    response = TestClient(create_app()).get("/openapi.json")
    assert response.status_code == 200
    assert CORRELATION_ID_HEADER in response.headers
