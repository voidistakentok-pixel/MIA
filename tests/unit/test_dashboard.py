"""Dashboard static assets, routing and the text-only rendering rule. No database needed."""

import re

from fastapi.testclient import TestClient

from mia.api.app import WEB_DIR, create_app
from mia.config import Settings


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


def test_dashboard_scripts_and_styles_are_served(tmp_path):
    with _client(tmp_path) as client:
        for name in ("app.js", "sections.js", "app.css"):
            response = client.get(f"/app/{name}")
            assert response.status_code == 200, name
            assert len(response.content) > 0, name


def test_dashboard_never_renders_markup_from_data():
    """Stored text is untrusted. Every renderer must set text through textContent, never HTML."""
    for name in ("app.js", "sections.js"):
        source = (WEB_DIR / name).read_text(encoding="utf-8")
        banned = re.compile(r"\.(innerHTML|outerHTML|insertAdjacentHTML)\b|document\.write\(")
        assert not banned.search(source), f"{name} renders markup from text"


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
