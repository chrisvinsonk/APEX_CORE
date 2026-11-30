"""API-001 session catalog endpoint contracts."""

from fastapi.testclient import TestClient
from tests.api_support import MEETING_ID, SESSION_ID, build_repository

from apex.platform.app import create_app
from apex.platform.dependencies import ApiDependencies


def _client() -> TestClient:
    return TestClient(create_app(ApiDependencies(repository=build_repository())))


def test_seasons_and_meetings_are_typed_and_paginated() -> None:
    client = _client()

    seasons = client.get("/api/v1/seasons", params={"limit": 1, "offset": 0})
    assert seasons.status_code == 200
    payload = seasons.json()
    assert payload["total"] == 1
    assert payload["limit"] == 1
    assert payload["offset"] == 0
    assert payload["items"][0]["year"] == 2026
    assert payload["items"][0]["schema_version"] == "1.0.0"

    meetings = client.get("/api/v1/meetings", params={"season": 2026})
    assert meetings.status_code == 200
    assert [item["id"] for item in meetings.json()["items"]] == [MEETING_ID]

    empty = client.get("/api/v1/meetings", params={"season": 1999})
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["total"] == 0


def test_sessions_filter_by_meeting_and_report_empty_pages() -> None:
    client = _client()

    response = client.get("/api/v1/sessions", params={"meeting_id": MEETING_ID})
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [SESSION_ID]

    empty = client.get(
        "/api/v1/sessions",
        params={"meeting_id": MEETING_ID, "offset": 5},
    )
    assert empty.json()["items"] == []
    assert empty.json()["total"] == 1


def test_unknown_meeting_and_invalid_query_use_error_envelope() -> None:
    client = _client()

    missing = client.get("/api/v1/sessions", params={"meeting_id": "missing"})
    assert missing.status_code == 404
    payload = missing.json()
    assert set(payload) == {"code", "message", "details", "request_id"}
    assert payload["code"] == "NOT_FOUND"
    assert payload["details"] == {"meeting_id": "missing"}
    assert payload["request_id"]

    invalid = client.get("/api/v1/seasons", params={"limit": 0})
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "VALIDATION_ERROR"
    assert any(
        error["loc"] == ["query", "limit"] for error in invalid.json()["details"]["errors"]
    )
    assert "value" not in invalid.json()["details"]["errors"][0]

    missing_param = client.get("/api/v1/sessions")
    assert missing_param.status_code == 422
    assert missing_param.json()["code"] == "VALIDATION_ERROR"
