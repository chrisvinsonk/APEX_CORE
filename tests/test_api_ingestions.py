"""API-002 ingestion job endpoint contracts."""

from fastapi.testclient import TestClient
from tests.api_support import FakeIngestor

from apex.platform.app import create_app
from apex.platform.dependencies import ApiDependencies

BODY = {
    "provider": "openf1",
    "session_ref": "9001",
    "meeting_ref": "1250",
    "driver_refs": ["44"],
    "season_year": 2026,
    "raw_payloads": {"laps": "[]"},
}
HEADERS = {"Idempotency-Key": "ingest-1", "X-Correlation-ID": "api-test-1"}


def _client(ingestor: FakeIngestor | None = None) -> TestClient:
    return TestClient(
        create_app(ApiDependencies(ingestor=ingestor if ingestor is not None else FakeIngestor()))
    )


def test_post_returns_202_job_and_status_endpoint_reports_success() -> None:
    ingestor = FakeIngestor()
    client = _client(ingestor)

    created = client.post("/api/v1/ingestions", json=BODY, headers=HEADERS)
    assert created.status_code == 202
    assert created.headers["X-Correlation-ID"] == "api-test-1"
    job = created.json()
    assert job["status"] == "queued"
    assert job["correlation_id"] == "api-test-1"
    assert len(job["input_hash"]) == 64
    assert job["created_at"].endswith("Z")
    assert job["retry_count"] == 0

    fetched = client.get(f"/api/v1/ingestions/{job['job_id']}")
    assert fetched.status_code == 200
    completed = fetched.json()
    assert completed["status"] == "succeeded"
    assert completed["counts"] == {"Lap": 3}
    assert completed["warnings"] == []
    assert completed["started_at"] is not None
    assert completed["finished_at"] is not None
    assert ingestor.calls == ["9001"]


def test_replayed_idempotency_key_does_not_ingest_twice() -> None:
    ingestor = FakeIngestor()
    client = _client(ingestor)

    first = client.post("/api/v1/ingestions", json=BODY, headers=HEADERS).json()
    second = client.post("/api/v1/ingestions", json=BODY, headers=HEADERS).json()

    assert second["job_id"] == first["job_id"]
    assert ingestor.calls == ["9001"]
    assert client.get(f"/api/v1/ingestions/{first['job_id']}").json()["status"] == "succeeded"


def test_failed_job_is_retried_with_same_key_and_records_retry_count() -> None:
    ingestor = FakeIngestor(fail=True)
    client = _client(ingestor)

    first = client.post("/api/v1/ingestions", json=BODY, headers=HEADERS).json()
    assert client.get(f"/api/v1/ingestions/{first['job_id']}").json()["status"] == "failed"
    assert client.get(f"/api/v1/ingestions/{first['job_id']}").json()["error"] == (
        "ProviderTransientError"
    )

    retry = client.post("/api/v1/ingestions", json=BODY, headers=HEADERS).json()
    assert retry["job_id"] == first["job_id"]
    assert retry["retry_count"] == 1
    assert len(ingestor.calls) == 2


def test_partial_ingestion_preserves_warnings() -> None:
    client = _client(FakeIngestor(partial=True))

    created = client.post("/api/v1/ingestions", json=BODY, headers=HEADERS).json()
    job = client.get(f"/api/v1/ingestions/{created['job_id']}").json()

    assert job["status"] == "partial"
    assert job["warnings"] == ["fixture warning"]


def test_missing_key_unknown_job_and_unconfigured_ingestion() -> None:
    client = _client()

    no_key = client.post("/api/v1/ingestions", json=BODY)
    assert no_key.status_code == 422
    assert no_key.json()["code"] == "VALIDATION_ERROR"

    missing = client.get("/api/v1/ingestions/unknown")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"

    unconfigured = TestClient(create_app()).post(
        "/api/v1/ingestions", json=BODY, headers=HEADERS
    )
    assert unconfigured.status_code == 503
    assert unconfigured.json()["code"] == "SOURCE_UNAVAILABLE"
