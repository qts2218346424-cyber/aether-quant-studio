"""小白友好极简交易界面（Simple Mode）与双模切换 UI 契约测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient

import app as main_app
from src.paths import load_frontend_bundle_text


def test_simple_mode_static_assets_served():
    client = TestClient(main_app.app)
    r_css = client.get("/static/css/08-simple-mode.css")
    assert r_css.status_code == 200
    assert "ui-simple-mode" in r_css.text

    r_js = client.get("/static/js/08-simple-mode.js")
    assert r_js.status_code == 200
    assert "function setUiMode" in r_js.text


def test_simple_mode_dom_anchors_and_handlers_present():
    html = load_frontend_bundle_text()
    for token in (
        'id="ui-mode-switcher"',
        'id="btn-ui-mode-simple"',
        'id="btn-ui-mode-pro"',
        'id="btn-simple-guide"',
        'id="simple-top-bar"',
        'id="simple-ai-strip"',
        'id="simple-market-pulse"',
        'id="simple-trade-panel"',
        'id="simple-v-splitter"',
        'id="simple-toggle-trade-btn"',
        'id="simple-bottom-bar"',
        "function setSimpleLayoutPreset",
        "function toggleSimpleTradePanel",
        "function initSimpleSplitter",
        'id="simple-rank-pane"',
        'id="simple-news-pane"',
        'id="simple-onboarding-overlay"',
        'id="simple-toast-container"',
        'id="st-btn-long"',
        'id="st-btn-short"',
        'id="st-margin-crossed"',
        'id="st-margin-isolated"',
        'id="st-margin-input"',
        'id="st-leverage-input"',
        'id="st-preview-card"',
        'id="st-submit-btn"',
        "function setUiMode",
        "function simpleSetMarginMode",
        "function simpleOnLeverageInput",
        "function submitSimpleOrder",
        "function simpleSwitchToPaper",
        "function openSimpleOnboarding",
        "function syncSimpleModeUI",
        "function loadSimpleMarketRegime",
        "function loadSimpleSmartMoney",
        "function loadSimpleRankings",
        "function loadSimpleNews",
    ):
        assert token in html, f"Missing simple mode token: {token}"
