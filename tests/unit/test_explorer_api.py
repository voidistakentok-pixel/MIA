"""Explorer parameter validation. These paths must answer 422 without touching the database."""

import uuid

import pytest
from fastapi.testclient import TestClient

from mia.api.app import create_app
from mia.config import Settings

UNREACHABLE = "postgresql+psycopg://u:p@127.0.0.1:1/none"
ASSET = uuid.uuid4()


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(_env_file=None, database_url=UNREACHABLE, data_dir=tmp_path / "d"))
    with TestClient(app) as c:
        yield c


@pytest.mark.parametrize(
    "path",
    [
        "/api/explorer/listings",  # needs symbol, q or asset_class
        f"/api/explorer/listings/{ASSET}/prices?start=2024-02-01&end=2024-01-01",
        f"/api/explorer/listings/{ASSET}/prices?as_of=not-a-date",
        f"/api/explorer/listings/{ASSET}/features?codes=ret_1d,nope",
        f"/api/explorer/listings/{ASSET}/features?start=2024-02-01&end=2024-01-01",
        f"/api/explorer/listings/{ASSET}/prices?adjustment=bogus",
    ],
)
def test_bad_parameters_answer_422_without_database(client, path):
    response = client.get(path)
    assert response.status_code == 422, response.text


def test_feature_registry_needs_no_database(client):
    response = client.get("/api/explorer/features")
    assert response.status_code == 200
    codes = {f["code"] for f in response.json()["features"]}
    assert {"ret_1d", "sma_20", "drawdown"} <= codes
