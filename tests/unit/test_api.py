from fastapi.testclient import TestClient

from mia.api.app import create_app
from mia.config import Settings


def _settings(tmp_path, database_url: str) -> Settings:
    return Settings(_env_file=None, database_url=database_url, data_dir=tmp_path / "data")


def test_liveness_does_not_need_database(tmp_path):
    app = create_app(_settings(tmp_path, "postgresql+psycopg://u:p@127.0.0.1:1/none"))
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_readiness_reports_503_when_database_unreachable(tmp_path):
    app = create_app(_settings(tmp_path, "postgresql+psycopg://u:p@127.0.0.1:1/none"))
    with TestClient(app) as client:
        response = client.get("/health/ready")
    body = response.json()
    assert response.status_code == 503
    assert body["status"] == "not_ready"
    assert body["checks"]["database"].startswith("error")
    assert body["checks"]["data_dir"] == "ok"
