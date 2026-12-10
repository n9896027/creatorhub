from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from desktop.launcher import version

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_VERSION = (ROOT / "desktop-version.txt").read_text(encoding="utf-8").strip()


def with_loopback_peer(application):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)
    return wrapped


def test_health_and_desktop_version_match_single_source():
    client = TestClient(with_loopback_peer(app), base_url="http://127.0.0.1")

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": EXPECTED_VERSION}
    assert version() == EXPECTED_VERSION


def test_built_brand_badges_share_single_source():
    workbench = (ROOT / "app/web/index.html").read_text(encoding="utf-8")
    desktop = (ROOT / "desktop/web/app.js").read_text(encoding="utf-8")

    assert 'id="app-version"' in workbench
    assert f'>v{EXPECTED_VERSION}</span>' in workbench
    assert f'WangpoHub 桌面版 v{EXPECTED_VERSION} · 版本号与 desktop-version.txt 同源' in workbench
    assert "version-badge" in desktop
    assert EXPECTED_VERSION in desktop
    assert "v0.13.1" not in (ROOT / "frontend/html/01-shell-header.html").read_text(encoding="utf-8")
    assert "v0.13.1" not in (ROOT / "frontend/desktop/app.jsx").read_text(encoding="utf-8")
