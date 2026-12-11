"""v3.0 内容运营闭环测试：观点点位锚定、实盘兑现追踪、战绩连载、无假K线渲染与路由测试。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app as main_app
from src.integrations import blog_auto_publish, square_history_manager
import square_history_manager as legacy_square_history_manager
from src.integrations.blog_ai_writer import _extract_json_payload
from src.integrations.content_ops import SignalOutcomeTracker, generate_followup_article


def test_history_manager_thesis_and_followup_link(tmp_path, monkeypatch):
    hist_file = tmp_path / "square_posts_history.json"
    monkeypatch.setattr(square_history_manager, "DATA_DIR", tmp_path)
    monkeypatch.setattr(square_history_manager, "HISTORY_FILE", hist_file)

    p1 = square_history_manager.record_published_post({
        "id": "post-101",
        "symbol": "SOLUSDT",
        "sentiment": "BULLISH",
        "column_type": "setup_deep_dive",
        "title": "$SOL 回踩结构测试",
        "entry_price": 150.0,
        "sl": 145.0,
        "tp1": 157.5,
        "tp2": 165.0,
        "direction": "LONG",
    })
    assert p1["tracking_status"] == "ACTIVE"
    assert p1["entry_price"] == 150.0

    # 连载贴发布后自动回填原帖的 followup_post_id
    p2 = square_history_manager.record_published_post({
        "id": "post-102",
        "symbol": "SOLUSDT",
        "column_type": "review_followup",
        "title": "$SOL 兑现复盘",
        "parent_post_id": "post-101",
    })
    assert p2["parent_post_id"] == "post-101"
    parent_reloaded = square_history_manager.get_post_by_id("post-101")
    assert parent_reloaded is not None
    assert parent_reloaded["followup_post_id"] == "post-102"


def test_signal_outcome_tracker_state_transitions(tmp_path, monkeypatch):
    hist_file = tmp_path / "square_posts_history.json"
    monkeypatch.setattr(square_history_manager, "DATA_DIR", tmp_path)
    monkeypatch.setattr(square_history_manager, "HISTORY_FILE", hist_file)

    base_long = {
        "id": "t-tp2",
        "symbol": "BTCUSDT",
        "direction": "LONG",
        "entry_price": 80000.0,
        "sl": 78000.0,   # 1R = 2000
        "tp1": 83000.0,  # 1.5R
        "tp2": 85000.0,  # 2.5R
        "tracking_status": "ACTIVE",
        "published_at": datetime.now().isoformat(timespec="seconds"),
    }
    res_tp1 = SignalOutcomeTracker.evaluate_post_outcome(base_long, 83500.0, high_price=83600.0, low_price=79500.0)
    assert res_tp1["tracking_status"] == "TP1_HIT"
    assert res_tp1["realized_r"] == 1.5

    res_tp2 = SignalOutcomeTracker.evaluate_post_outcome(base_long, 85500.0, high_price=85600.0, low_price=79500.0)
    assert res_tp2["tracking_status"] == "TP2_HIT"
    assert res_tp2["realized_r"] == 2.5

    res_sl = SignalOutcomeTracker.evaluate_post_outcome(base_long, 77900.0, high_price=80500.0, low_price=77500.0)
    assert res_sl["tracking_status"] == "SL_HIT"
    assert res_sl["realized_r"] == -1.0

    expired_post = dict(base_long)
    expired_post["published_at"] = (datetime.now() - timedelta(hours=50)).isoformat(timespec="seconds")
    res_exp = SignalOutcomeTracker.evaluate_post_outcome(expired_post, 81000.0, high_price=81200.0, low_price=79500.0)
    assert res_exp["tracking_status"] == "EXPIRED"
    assert res_exp["realized_r"] == 0.5


def test_generate_followup_article_win_and_loss():
    win_post = {
        "id": "p-win",
        "symbol": "ETHUSDT",
        "direction": "LONG",
        "date": "2026-12-10",
        "title": "$ETH 突破回踩计划",
        "entry_price": 3000.0,
        "sl": 2940.0,
        "tp1": 3090.0,
        "tp2": 3180.0,
        "current_price": 3100.0,
        "tracking_status": "TP1_HIT",
        "realized_r": 1.5,
        "realized_pct": 3.0,
    }
    res = asyncio.run(generate_followup_article(win_post, use_ai=False))
    assert res["ok"] is True
    assert len(res["data"]["title_candidates"]) == 3
    assert res["data"]["engagement_hook"]
    assert res["data"]["parent_post_id"] == "p-win"

    loss_post = dict(win_post, id="p-loss", tracking_status="SL_HIT", current_price=2930.0, realized_r=-1.0, realized_pct=-2.0)
    res_loss = asyncio.run(generate_followup_article(loss_post, use_ai=False))
    assert res_loss["ok"] is True
    assert "-1" in res_loss["data"]["title"] or "止损" in res_loss["data"]["title"]


def test_render_kline_data_url_no_fake_candles(monkeypatch):
    # 无 K 线且无法联网时，绝不能伪造随机 K 线，必须切至 data_card 模式
    monkeypatch.setattr(blog_auto_publish, "fetch_live_klines_sync", lambda sym, limit=30: [])
    item_no_klines = {
        "symbol": "SOLUSDT",
        "price": 150.0,
        "side_en": "LONG",
        "sl": 145.0,
        "tp1": 158.0,
        "tp2": 165.0,
    }
    data_url = blog_auto_publish.render_kline_data_url(item_no_klines)
    assert data_url.startswith("data:image/png;base64,")
    assert item_no_klines["kline_mode"] == "data_card"

    # 有真实 K 线序列时正常绘制并标记 real_kline
    item_real = {
        "symbol": "BTCUSDT",
        "price": 85000.0,
        "side_en": "LONG",
        "sl": 83000.0,
        "tp1": 88000.0,
        "recent_closes": [83500 + i * 120 for i in range(15)],
    }
    real_url = blog_auto_publish.render_kline_data_url(item_real)
    assert real_url.startswith("data:image/png;base64,")
    assert item_real["kline_mode"] == "real_kline"


def test_blog_ai_writer_extracts_ab_titles_and_hook():
    payload = _extract_json_payload(
        '{"title":"主标题","title_candidates":["标题A","标题B","标题C"],"hook":"开场","engagement_hook":"你怎么看?","body":"正文","tags":"#币安广场"}'
    )
    assert payload["title_candidates"] == ["标题A", "标题B", "标题C"]
    assert payload["engagement_hook"] == "你怎么看?"


def test_square_tracker_routes(tmp_path, monkeypatch):
    hist_file = tmp_path / "square_posts_history.json"
    for mod in (square_history_manager, legacy_square_history_manager):
        monkeypatch.setattr(mod, "DATA_DIR", tmp_path)
        monkeypatch.setattr(mod, "HISTORY_FILE", hist_file)

    legacy_square_history_manager.record_published_post({
        "id": "route-p1",
        "symbol": "SOLUSDT",
        "direction": "LONG",
        "entry_price": 150.0,
        "sl": 145.0,
        "tp1": 157.5,
    })

    client = TestClient(main_app.app)
    r_sum = client.get("/api/square/tracker/summary")
    assert r_sum.status_code == 200
    assert r_sum.json()["active_count"] == 1

    with patch("blog_auto_publish.fetch_live_ticker_async", new=AsyncMock(return_value={"price": 158.0, "high": 158.5, "low": 149.5})):
        r_ref = client.post("/api/square/tracker/refresh")
        assert r_ref.status_code == 200
        assert r_ref.json()["tp1_hit_count"] == 1

    r_fup = client.post("/api/square/followup/generate", json={"post_id": "route-p1", "use_ai": False})
    assert r_fup.status_code == 200
    assert r_fup.json()["ok"] is True
    assert r_fup.json()["data"]["parent_post_id"] == "route-p1"

    r_miss = client.post("/api/square/followup/generate", json={"post_id": "not-exist"})
    assert r_miss.status_code == 404
