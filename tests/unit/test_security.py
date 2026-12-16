"""API perimeter: API key, rate limits, audit log, security headers and production startup rule.

Uses an unreachable database URL. Only the probe route and the public paths are exercised, so no
database is needed. The probe route is added after the app is built and sits under /api/.
"""

import logging

import pytest
from fastapi.testclient import TestClient

from mia.api.app import create_app
from mia.api.security import FixedWindowLimiter, key_matches
from mia.config import Settings

KEY = "test-key-0123456789"


def _settings(tmp_path, **overrides) -> Settings:
    base = {
        "_env_file": None,
        "database_url": "postgresql+psycopg://u:p@127.0.0.1:1/none",
        "data_dir": tmp_path / "data",
    }
    base.update(overrides)
    return Settings(**base)


def _client(tmp_path, **overrides) -> TestClient:
    app = create_app(_settings(tmp_path, **overrides))

    @app.get("/api/_probe")
    async def probe() -> dict[str, str]:
        return {"ok": "yes"}

    return TestClient(app, raise_server_exceptions=False)


def test_no_key_configured_leaves_api_open(tmp_path):
    with _client(tmp_path) as client:
        assert client.get("/api/_probe").status_code == 200


def test_api_key_is_required_on_api_routes(tmp_path):
    with _client(tmp_path, api_key=KEY) as client:
        missing = client.get("/api/_probe")
        wrong = client.get("/api/_probe", headers={"X-API-Key": "nope"})
        right = client.get("/api/_probe", headers={"X-API-Key": KEY})
    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert right.status_code == 200
    assert KEY not in missing.text and KEY not in wrong.text


def test_health_and_dashboard_stay_public_when_key_is_set(tmp_path):
    with _client(tmp_path, api_key=KEY) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/app/").status_code == 200


def test_production_refuses_to_start_without_a_key(tmp_path):
    with pytest.raises(RuntimeError, match="MIA_API_KEY"):
        create_app(_settings(tmp_path, app_env="production"))
    create_app(_settings(tmp_path, app_env="production", api_key=KEY))


def test_per_ip_rate_limit_returns_429(tmp_path):
    with _client(tmp_path, rate_limit_per_minute=2) as client:
        codes = [client.get("/api/_probe").status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_unauthenticated_attempts_also_consume_the_rate_limit(tmp_path):
    with _client(tmp_path, api_key=KEY, rate_limit_per_minute=2) as client:
        codes = [client.get("/api/_probe").status_code for _ in range(3)]
    assert codes == [401, 401, 429]


def test_ask_has_its_own_stricter_limit(tmp_path):
    with _client(tmp_path, ask_rate_limit_per_minute=1) as client:
        first = client.post("/api/agents/ask", json={"question": "x"})
        second = client.post("/api/agents/ask", json={"question": "x"})
    assert first.status_code != 429  # reaches the handler; the database is unreachable here
    assert second.status_code == 429


def test_responses_carry_security_headers_and_no_store_on_api(tmp_path):
    with _client(tmp_path) as client:
        api = client.get("/api/_probe")
        page = client.get("/app/")
    for response in (api, page):
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["Referrer-Policy"] == "no-referrer"
    assert api.headers["Cache-Control"] == "no-store"


def test_every_api_request_is_written_to_the_audit_log(tmp_path):
    # configure_logging() clears root handlers, so caplog is unusable; listen on the audit logger.
    captured: list[logging.LogRecord] = []

    class _Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record)

    handler = _Collect(level=logging.INFO)
    audit = logging.getLogger("mia.audit")
    audit.addHandler(handler)
    try:
        with _client(tmp_path, api_key=KEY) as client:
            client.get("/api/_probe")
            client.get("/api/_probe", headers={"X-API-Key": KEY})
    finally:
        audit.removeHandler(handler)
    assert [r.outcome for r in captured] == ["unauthenticated", "ok"]
    assert [r.status for r in captured] == [401, 200]
    assert all(r.path == "/api/_probe" and r.method == "GET" for r in captured)
    assert not any(KEY in str(r.__dict__) for r in captured)


def test_limiter_window_resets_after_a_minute():
    now = [0.0]
    limiter = FixedWindowLimiter(1, clock=lambda: now[0])
    assert limiter.allow("a") is True
    assert limiter.allow("a") is False
    assert limiter.allow("b") is True
    now[0] = 61.0
    assert limiter.allow("a") is True


def test_zero_limit_disables_the_limiter():
    limiter = FixedWindowLimiter(0)
    assert all(limiter.allow("a") for _ in range(1000))


def test_key_comparison():
    assert key_matches(KEY, KEY) is True
    assert key_matches(None, KEY) is False
    assert key_matches("", KEY) is False
    assert key_matches(KEY + "x", KEY) is False


def test_cors_allows_listed_origin_preflight_without_key(tmp_path):
    settings_kwargs = {
        "api_key": KEY,
        "cors_origins": "https://mia.example.com/, https://other.test",
    }
    with _client(tmp_path, **settings_kwargs) as client:
        ok = client.options(
            "/api/_probe",
            headers={
                "Origin": "https://mia.example.com",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "x-api-key",
            },
        )
        assert ok.status_code == 200
        assert ok.headers["access-control-allow-origin"] == "https://mia.example.com"
        assert "x-api-key" in ok.headers["access-control-allow-headers"].lower()

        denied = client.options(
            "/api/_probe",
            headers={"Origin": "https://evil.test", "Access-Control-Request-Method": "GET"},
        )
        assert "access-control-allow-origin" not in denied.headers


def test_cors_off_by_default(tmp_path):
    with _client(tmp_path, api_key=KEY) as client:
        res = client.get("/health", headers={"Origin": "https://mia.example.com"})
        assert "access-control-allow-origin" not in res.headers
