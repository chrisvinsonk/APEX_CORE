"""OpenAPI and error-contract checks for the Stage 2 API."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from apex.platform.app import create_app

ARTIFACT = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
STAGE2_PATHS = (
    "/api/v1/seasons",
    "/api/v1/meetings",
    "/api/v1/sessions",
    "/api/v1/ingestions",
    "/api/v1/ingestions/{job_id}",
    "/api/v1/telemetry/comparisons",
    "/api/v1/telemetry/comparisons/{comparison_id}",
)


def test_checked_in_openapi_artifact_matches_created_app() -> None:
    generated = create_app().openapi()
    checked_in = json.loads(ARTIFACT.read_text(encoding="utf-8"))

    assert generated == checked_in


def test_openapi_documents_stage2_contracts_and_error_envelope() -> None:
    schema = create_app().openapi()

    for path in STAGE2_PATHS:
        assert path in schema["paths"]
    assert "ErrorEnvelope" in schema["components"]["schemas"]
    assert "IngestionJob" in schema["components"]["schemas"]
    assert "ComparisonResult" in schema["components"]["schemas"]

    post_ingestion = schema["paths"]["/api/v1/ingestions"]["post"]
    assert "202" in post_ingestion["responses"]
    assert post_ingestion["parameters"]
    assert any(
        parameter.get("name") == "Idempotency-Key"
        for parameter in post_ingestion["parameters"]
    )


def test_all_errors_use_the_stable_envelope_shape() -> None:
    client = TestClient(create_app())

    cases = (
        client.get("/api/v1/sessions"),
        client.get("/api/v1/ingestions/missing"),
        client.get("/api/v1/telemetry/comparisons/missing"),
    )
    for response in cases:
        payload = response.json()
        assert set(payload) == {"code", "message", "details", "request_id"}
        assert payload["request_id"]
