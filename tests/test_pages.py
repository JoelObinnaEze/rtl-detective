import json
import re

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.pages import build
from backend.service import RunManager


ORIGIN = "https://joelobinnaeze.github.io"


def test_pages_package_is_static_and_matches_public_api(tmp_path):
    dest = tmp_path / "site"
    build(dest)
    assert {p.name for p in dest.iterdir()} == {
        "index.html", "app.js", "trace.js", "styles.css", "favicon.svg", "examples.json", "rasterion.json"
    }
    html = (dest / "index.html").read_text(encoding="utf-8")
    assert 'data-api-origin="https://rtl-detective.onrender.com"' in html
    assert not re.search(r'(?:src|href)="/', html)
    for asset in ("app.js", "trace.js", "styles.css", "favicon.svg"):
        assert f'"./{asset}?v=' in html
    manager = RunManager(tmp_path / "runs")
    try:
        client = TestClient(create_app(manager))
        for name, route in (("examples", "/api/examples"), ("rasterion", "/api/captures/rasterion")):
            assert json.loads((dest / f"{name}.json").read_text()) == client.get(route).json()
        assert all("source" not in item and "expected" not in item for item in manager.examples())
    finally:
        manager.shutdown()


def test_pages_cors_allows_run_preflight_without_credentials(tmp_path):
    manager = RunManager(tmp_path)
    try:
        client = TestClient(create_app(manager))
        headers = {"Origin": ORIGIN, "Access-Control-Request-Method": "POST",
                   "Access-Control-Request-Headers": "content-type,idempotency-key"}
        response = client.options("/api/runs", headers=headers)
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == ORIGIN
        assert "access-control-allow-credentials" not in response.headers
        for route in ("/api/health", "/api/runs/unknown/artifacts/report.json"):
            response = client.get(route, headers={"Origin": ORIGIN})
            assert response.headers["access-control-allow-origin"] == ORIGIN
        denied = client.options("/api/runs", headers={**headers, "Origin": "https://elsewhere.github.io"})
        assert denied.status_code == 400
        assert "access-control-allow-origin" not in denied.headers
    finally:
        manager.shutdown()
