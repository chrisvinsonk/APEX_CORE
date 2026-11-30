"""API-003 telemetry comparison endpoint contracts."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from tests.api_support import DRIVER_ID, SESSION_ID, build_repository, samples

from apex.platform.app import create_app
from apex.platform.dependencies import ApiDependencies

T0 = datetime(2026, 9, 6, 14, 0, tzinfo=UTC)


def _client() -> TestClient:
    return TestClient(create_app(ApiDependencies(repository=build_repository())))


def _sample_rows(lap_number: int, first_speed: float, count: int = 6) -> list[dict[str, object]]:
    return [
        {
            "timestamp_utc": (
                T0 + timedelta(minutes=lap_number - 12, seconds=index)
            ).isoformat().replace("+00:00", "Z"),
            "source_ref": f"fixture:{lap_number}:{index}",
            "speed_kph": first_speed + index,
            "throttle_pct": 100.0,
            "brake_pct": 0.0,
            "gear": 8,
        }
        for index in range(count)
    ]


def _body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "session_id": SESSION_ID,
        "driver_id": DRIVER_ID,
        "reference_lap_number": 12,
        "comparison_lap_number": 13,
        "samples": {
            "12": _sample_rows(12, 280.0),
            "13": _sample_rows(13, 283.0),
        },
    }
    body.update(overrides)
    return body


def test_comparison_post_returns_typed_result_and_get_reuses_it() -> None:
    client = _client()

    created = client.post("/api/v1/telemetry/comparisons", json=_body())
    assert created.status_code == 201
    assert created.headers["Location"].startswith("/api/v1/telemetry/comparisons/cmp-")
    payload = created.json()
    result = payload["result"]
    assert result["status"] == "completed"
    assert result["grid"]["mode"] == "elapsed_time"
    assert result["grid"]["coordinates"] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
    assert result["deltas"]["lap_time_delta_s"]["value"] == -0.5
    assert result["deltas"]["lap_time_delta_s"]["unit"] == "s"
    assert result["deltas"]["speed_delta_kph"]["value"] == 3.0
    assert result["deltas"]["speed_delta_kph"]["unit"] == "kph"
    assert result["deltas"]["telemetry_coverage_pct"]["value"] == 100.0
    assert result["method_version"] == "1.0.0"
    assert result["traces"]["speed_kph"][1]["coverage_pct"] == 100.0

    fetched = client.get(f"/api/v1/telemetry/comparisons/{payload['comparison_id']}")
    assert fetched.status_code == 200
    assert fetched.json() == payload

    replay = client.post("/api/v1/telemetry/comparisons", json=_body())
    assert replay.json()["comparison_id"] == payload["comparison_id"]


def test_missing_session_lap_and_invalid_sample_are_typed_errors() -> None:
    client = _client()

    missing_session = client.post(
        "/api/v1/telemetry/comparisons", json=_body(session_id="missing")
    )
    assert missing_session.status_code == 404
    assert missing_session.json()["code"] == "NOT_FOUND"

    missing_lap = client.post(
        "/api/v1/telemetry/comparisons", json=_body(comparison_lap_number=99)
    )
    assert missing_lap.status_code == 404
    assert missing_lap.json()["details"]["lap_number"] == 99

    invalid = _body()
    invalid_samples = dict(invalid["samples"])  # type: ignore[arg-type]
    invalid_samples["13"] = _sample_rows(13, 283.0)
    invalid_samples["13"][0]["speed_kph"] = -1.0  # type: ignore[index]
    invalid["samples"] = invalid_samples
    bad_request = client.post("/api/v1/telemetry/comparisons", json=invalid)
    assert bad_request.status_code == 422
    assert bad_request.json()["code"] == "VALIDATION_ERROR"


def test_pit_lap_and_empty_samples_return_explicit_data_status() -> None:
    client = _client()

    pit_body = _body(
        comparison_lap_number=14,
        samples={"12": _sample_rows(12, 280.0), "14": _sample_rows(14, 283.0)},
    )
    pit = client.post("/api/v1/telemetry/comparisons", json=pit_body)
    assert pit.status_code == 201
    assert pit.json()["result"]["status"] == "rejected"
    assert pit.json()["result"]["deltas"] is None

    empty_body = _body(samples={"12": [], "13": []})
    empty = client.post("/api/v1/telemetry/comparisons", json=empty_body)
    assert empty.status_code == 201
    assert empty.json()["result"]["status"] == "insufficient"
    assert empty.json()["result"]["grid"]["coordinates"] == []

    missing = client.get("/api/v1/telemetry/comparisons/cmp-unknown")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"


def test_default_app_has_comparisons_but_no_seeded_data() -> None:
    response = TestClient(create_app()).post("/api/v1/telemetry/comparisons", json=_body())
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_canonical_sample_helper_is_unused_by_api_but_valid() -> None:
    assert len(samples(12, 280.0)) == 6
