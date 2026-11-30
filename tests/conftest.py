import pytest

from apex.platform.config import reload_settings


@pytest.fixture(autouse=True)
def _reset_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    # Prevent cross-test leakage from OPS env toggles.
    for key in [
        "AUTH_ENABLED",
        "AUTH_API_TOKEN",
        "AUTH_ROLE",
        "RATE_LIMIT_ENABLED",
        "RATE_LIMIT_REQUESTS_PER_WINDOW",
        "RATE_LIMIT_WINDOW_SECONDS",
        "SIMULATION_QUOTA_PER_WINDOW",
        "SIMULATION_QUOTA_WINDOW_SECONDS",
        "METRICS_ENABLED",
    ]:
        monkeypatch.delenv(key, raising=False)
    reload_settings()
    yield
    reload_settings()
