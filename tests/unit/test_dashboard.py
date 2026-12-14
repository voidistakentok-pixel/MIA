"""Dashboard static assets, routing and the text-only rendering rule. No database needed."""

import re

import pytest
from fastapi.testclient import TestClient

from mia.api.app import WEB_DIR, create_app
from mia.config import Settings

WEB_SRC = WEB_DIR.parent / "src"
BUILT = WEB_DIR.is_dir()
needs_build = pytest.mark.skipif(not BUILT, reason="dashboard not built (npm run build)")


def _client(tmp_path) -> TestClient:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u:p@127.0.0.1:1/none",
        data_dir=tmp_path / "data",
    )
    return TestClient(create_app(settings))


def test_root_redirects_to_dashboard(tmp_path):
    with _client(tmp_path) as client:
        response = client.get("/", follow_redirects=False)
    assert response.status_code in (302, 307)
    assert response.headers["location"].rstrip("/") == "/app"


@needs_build
def test_dashboard_index_carries_a_strict_content_security_policy(tmp_path):
    with _client(tmp_path) as client:
        response = client.get("/app/")
    assert response.status_code == 200
    csp = re.search(r'Content-Security-Policy" content="([^"]+)"', response.text)
    assert csp, "index.html must declare a Content-Security-Policy"
    policy = csp.group(1)
    assert "script-src 'self'" in policy
    assert "unsafe-eval" not in policy
    assert "'unsafe-inline'" not in policy.split("script-src")[1].split(";")[0]


@needs_build
def test_dashboard_built_entry_and_assets_are_served(tmp_path):
    with _client(tmp_path) as client:
        html = client.get("/app/").text
        refs = re.findall(r'(?:src|href)="(/app/assets/[^"]+)"', html)
        assert refs, "built index.html must reference its bundles under /app/assets/"
        for ref in refs:
            response = client.get(ref)
            assert response.status_code == 200, ref
            assert len(response.content) > 0, ref


def test_dashboard_never_renders_markup_from_data():
    """Stored text is untrusted. Renderers must use React text nodes, never raw HTML."""
    sources = sorted(WEB_SRC.rglob("*.ts*"))
    assert sources, "dashboard source is missing"
    banned = re.compile(
        r"dangerouslySetInnerHTML|\.(innerHTML|outerHTML|insertAdjacentHTML)\b|document\.write\(|\beval\("
    )
    for path in sources:
        source = path.read_text(encoding="utf-8")
        assert not banned.search(source), f"{path.relative_to(WEB_SRC)} renders markup from text"


def test_dashboard_api_routes_are_registered(tmp_path):
    with _client(tmp_path) as client:
        paths = client.get("/openapi.json").json()["paths"]
    for path in (
        "/api/dashboard/status",
        "/api/dashboard/series",
        "/api/dashboard/series/{code}",
        "/api/dashboard/anomalies",
        "/api/dashboard/reports",
        "/api/dashboard/reports/{report_id}",
        "/api/dashboard/data-quality",
        "/api/dashboard/settings",
    ):
        assert path in paths, path
