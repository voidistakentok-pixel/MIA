"""``/metrics`` exposition and its key gate. Runs with an unreachable database: the scrape must
still answer, and report ``mia_database_up 0``."""

from fastapi.testclient import TestClient

from mia.api.app import create_app
from mia.config import Settings

KEY = "test-key-0123456789"


def _client(tmp_path, **overrides) -> TestClient:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u:p@127.0.0.1:1/none",
        data_dir=tmp_path / "data",
        **overrides,
    )
    return TestClient(create_app(settings))


def test_scrape_counts_requests_by_route_template_and_reports_db_down(tmp_path):
    with _client(tmp_path) as client:
        client.get("/health")
        client.get("/no-such-path")
        response = client.get("/metrics")
    body = response.text
    assert response.status_code == 200
    assert "mia_database_up 0.0" in body
    assert 'mia_http_requests_total{method="GET",route="/health",status="200"} 1.0' in body
    assert 'route="unmatched"' in body
    assert "mia_http_request_seconds_bucket" in body


def test_scrape_requires_key_when_one_is_configured(tmp_path):
    with _client(tmp_path, api_key=KEY) as client:
        assert client.get("/metrics").status_code == 401
        assert client.get("/metrics", headers={"X-API-Key": "wrong"}).status_code == 401
        assert client.get("/metrics", headers={"X-API-Key": KEY}).status_code == 200
