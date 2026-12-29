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
        'id="v3-sidebar-rail"',
        'id="v3-workspace-nav"',
        'data-workspace="radar"',
        'data-workspace="terminal"',
        'data-workspace="risk"',
        'data-workspace="simulation"',
        'data-workspace="reports"',
        'data-workspace="content"',
        'id="workspace-radar"',
        'id="workspace-terminal"',
        'id="workspace-risk"',
        'id="workspace-simulation"',
        'id="workspace-reports"',
        'id="workspace-content"',
        'id="v3-preset-cards"',
        'id="qo-mode-risk"',
        'id="v3-tracker-list"',
        'function positionFloatingPopover',
        'function loadSimulationWorkspace',
        'function loadReportsWorkspace',
        'function switchReportsSubtab',
    ):
        assert token in html, f"Missing v3 UI token: {token}"


def test_v3_header_does_not_clip_popovers_and_uses_fixed_portals():
    client = TestClient(main_app.app)
    ws_css = client.get("/static/css/07-v3-workspace.css").text
    assert "overflow: visible !important;" in ws_css
    assert ".v3-sidebar-rail" in ws_css

    modal_css = client.get("/static/css/04-modals-and-obsidian.css").text
    assert "position: fixed;" in modal_css
    assert "max-height: calc(100vh - 24px);" in modal_css
