"""v3.0 极简四大聚焦工作区 UI 与前端资源契约测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient

import app as main_app
from src.paths import load_frontend_bundle_text


def test_v3_workspace_static_assets_served():
    client = TestClient(main_app.app)
    r_css = client.get("/static/css/07-v3-workspace.css")
    assert r_css.status_code == 200
    assert "v3-workspace-nav" in r_css.text

    r_js = client.get("/static/js/07-v3-workspace.js")
    assert r_js.status_code == 200
    assert "switchWorkspace" in r_js.text


def test_v3_four_workspaces_and_risk_presets_present():
    html = load_frontend_bundle_text()
    for token in (
        'id="v3-workspace-nav"',
        'data-workspace="radar"',
        'data-workspace="terminal"',
        'data-workspace="risk"',
        'data-workspace="content"',
        'id="workspace-radar"',
        'id="workspace-terminal"',
        'id="workspace-risk"',
        'id="workspace-content"',
        'id="v3-preset-cards"',
        'id="qo-mode-risk"',
        'id="v3-tracker-list"',
    ):
        assert token in html, f"Missing v3 UI token: {token}"
