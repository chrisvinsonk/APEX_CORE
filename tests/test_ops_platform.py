from fastapi.testclient import TestClient
from tests.api_support import build_repository

from apex.platform.app import create_app
from apex.platform.config import reload_settings
from apex.platform.dependencies import ApiDependencies
from apex.platform.observability import MetricsRegistry


def test_metrics_endpoint_records_requests(monkeypatch) -> None:
    monkeypatch.setenv('METRICS_ENABLED', 'true')
    reload_settings()
    metrics = MetricsRegistry()
    app = create_app(ApiDependencies(repository=build_repository(), metrics=metrics))
    client = TestClient(app)
    r = client.get('/api/v1/seasons')
    assert r.status_code == 200
    m = client.get('/api/v1/ops/metrics')
    assert m.status_code == 200
    payload = m.json()
    assert 'counters' in payload
    assert any('http.requests' in k for k in payload['counters'])


def test_auth_blocks_mutation_when_enabled(monkeypatch) -> None:
    monkeypatch.setenv('AUTH_ENABLED', 'true')
    monkeypatch.setenv('AUTH_API_TOKEN', 'secret-token')
    monkeypatch.setenv('AUTH_ROLE', 'viewer')
    reload_settings()
    app = create_app(ApiDependencies(repository=build_repository()))
    client = TestClient(app)
    ok = client.get('/api/v1/seasons')
    assert ok.status_code == 200
    blocked = client.post('/api/v1/knowledge/documents', json={})
    assert blocked.status_code == 401
    body = blocked.json()
    assert set(body) == {'code', 'message', 'details', 'request_id'}
    allowed = client.post(
        '/api/v1/knowledge/documents',
        headers={'Authorization': 'Bearer secret-token'},
        json={
            "document_id": "doc-ops",
            "title": "Ops doc",
            "source_url": "https://example.invalid/ops",
            "publisher": "APEX",
            "publication_date": None,
            "license_status": "approved",
            "section": "Ops",
            "page": 1,
            "content_type": "text/markdown",
            "text": "Metrics and tracing record request counts and durations.",
        },
    )
    # viewer cannot mutate
    assert allowed.status_code == 403


def test_rate_limit_returns_stable_429(monkeypatch) -> None:
    monkeypatch.setenv('RATE_LIMIT_ENABLED', 'true')
    monkeypatch.setenv('RATE_LIMIT_REQUESTS_PER_WINDOW', '1')
    monkeypatch.setenv('RATE_LIMIT_WINDOW_SECONDS', '60')
    reload_settings()
    app = create_app(ApiDependencies(repository=build_repository()))
    client = TestClient(app)
    assert client.get('/api/v1/seasons').status_code == 200
    limited = client.get('/api/v1/seasons')
    assert limited.status_code == 429
    body = limited.json()
    assert body['code'] == 'RATE_LIMITED'
    assert set(body) == {'code', 'message', 'details', 'request_id'}


def test_metrics_endpoint_disabled_returns_not_found(monkeypatch) -> None:
    monkeypatch.setenv('METRICS_ENABLED', 'false')
    reload_settings()
    app = create_app(ApiDependencies(repository=build_repository()))
    client = TestClient(app)
    r = client.get('/api/v1/ops/metrics')
    assert r.status_code == 404
    body = r.json()
    assert body['code'] == 'NOT_FOUND'
    assert set(body) == {'code', 'message', 'details', 'request_id'}
