from fastapi.testclient import TestClient
from tests.api_support import SESSION_ID, build_repository

from apex.platform.app import create_app
from apex.platform.dependencies import ApiDependencies


def test_report_export_requires_input() -> None:
    client = TestClient(create_app(ApiDependencies(repository=build_repository())))
    r = client.post('/api/v1/reports/export', json={})
    assert r.status_code == 422
    body = r.json()
    assert body['code'] == 'VALIDATION_ERROR'
    assert set(body) == {'code', 'message', 'details', 'request_id'}


def test_report_export_for_comparison_contains_provenance() -> None:
    client = TestClient(create_app(ApiDependencies(repository=build_repository())))
    comparison = client.post('/api/v1/telemetry/comparisons', json={
        'session_id': SESSION_ID,
        'reference_lap_number': 12,
        'comparison_lap_number': 13,
        'samples': {
            '12': [
                {
                    'timestamp_utc': f'2026-09-06T14:00:0{i}Z',
                    'source_ref': f'fixture:12:{i}',
                    'speed_kph': 280 + i,
                    'throttle_pct': 100.0,
                    'brake_pct': 0.0,
                    'gear': 8,
                }
                for i in range(6)
            ],
            '13': [
                {
                    'timestamp_utc': f'2026-09-06T14:01:0{i}Z',
                    'source_ref': f'fixture:13:{i}',
                    'speed_kph': 283 + i,
                    'throttle_pct': 100.0,
                    'brake_pct': 0.0,
                    'gear': 8,
                }
                for i in range(6)
            ],
        },
    })
    assert comparison.status_code == 201
    comp_id = comparison.json()['comparison_id']
    report = client.post('/api/v1/reports/export', json={'comparison_id': comp_id})
    assert report.status_code == 200
    body = report.json()
    assert body['comparison'] is not None
    assert body['assumptions']
    assert body['provenance']['inputs']['comparison_id'] == comp_id
