"""v3.0 选币雷达引擎测试：大盘 Regime、标的池分层、相对强度 RS、防追高、5 维评分与路由。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient

import app as main_app
from src.strategies.market_selector import (
    MarketSelector,
    classify_symbol_tier,
    compute_relative_strength,
    evaluate_chase_risk,
    evaluate_market_regime,
)


def _make_klines(closes: list[float], spread: float = 0.004) -> list[list]:
    rows = []
    for idx, c in enumerate(closes):
        o = closes[idx - 1] if idx > 0 else c
        h = max(o, c) * (1.0 + spread)
        l = min(o, c) * (1.0 - spread)
        rows.append([1700000000000 + idx * 3600000, o, h, l, c, 1000.0])
    return rows


def test_evaluate_market_regime_variants():
    # 1. 多头趋势
    bull_closes = [80000.0 + i * 160.0 for i in range(90)]
    bull = evaluate_market_regime(_make_klines(bull_closes, spread=0.002))
    assert bull["regime"] == "BULL_TREND"
    assert bull["allow_long"] is True
    assert bull["allow_short"] is False
    assert bull["size_multiplier"] == 1.0

    # 2. 空头趋势
    bear_closes = [95000.0 - i * 180.0 for i in range(90)]
    bear = evaluate_market_regime(_make_klines(bear_closes, spread=0.002))
    assert bear["regime"] == "BEAR_TREND"
    assert bear["allow_short"] is True
    assert bear["allow_long"] is False

    # 3. 震荡拉锯
    chop_closes = [85000.0 + ((i % 4) - 1.5) * 120.0 for i in range(90)]
    chop = evaluate_market_regime(_make_klines(chop_closes, spread=0.002))
    assert chop["regime"] == "RANGE_CHOP"
    assert chop["size_multiplier"] == 0.7
    assert chop["min_score_delta"] == 8.0

    # 4. 高波动插针
    shock_closes = [85000.0 for _ in range(86)] + [85000.0, 88500.0, 84000.0, 89500.0]
    shock = evaluate_market_regime(_make_klines(shock_closes, spread=0.025))
    assert shock["regime"] == "HIGH_VOL_SHOCK"
    assert shock["size_multiplier"] == 0.5

    # 5. 数据不足
    unknown = evaluate_market_regime([])
    assert unknown["regime"] == "UNKNOWN"


def test_classify_symbol_tier_and_relative_strength():
    assert classify_symbol_tier("BTCUSDT", 10_000_000) == "TIER_1_CORE"
    assert classify_symbol_tier("SOLUSDT", 30_000_000) == "TIER_1_CORE"
    assert classify_symbol_tier("HYPEUSDT", 250_000_000) == "TIER_1_CORE"
    assert classify_symbol_tier("AVAXALTUSDT", 80_000_000) == "TIER_2_LIQUID"
    assert classify_symbol_tier("SMALLUSDT", 8_000_000) == "TIER_3_ALT"

    btc = [100.0 + i * 0.1 for i in range(40)]
    strong_alt = [10.0 + i * 0.15 for i in range(40)]
    rs = compute_relative_strength(strong_alt, btc, change_24h=8.0, btc_change_24h=1.5, bars_per_hour=4)
    assert rs["rs_vs_btc"] > 1.5
    assert rs["rs_label"] == "领涨强势"


def test_evaluate_chase_risk_penalizes_overextended_move():
    # 乖离远超 2.2 ATR
    overextended = [100.0] * 10 + [100.5, 102.0, 105.0, 109.0]
    high_risk = evaluate_chase_risk(overextended, ema21=100.5, atr=1.2, direction="LONG")
    assert high_risk["chase_risk"] == "HIGH"
    assert high_risk["score_adjustment"] < 0

    # 贴近 EMA21 回踩区
    pullback = [100.0] * 10 + [102.0, 101.6, 101.2, 101.0]
    low_risk = evaluate_chase_risk(pullback, ema21=100.4, atr=1.2, direction="LONG")
    assert low_risk["chase_risk"] == "LOW"
    assert low_risk["score_adjustment"] > 0


def test_score_candidate_and_actionable_grades():
    selector = MarketSelector()
    bull_regime = {"regime": "BULL_TREND", "allow_long": True, "allow_short": False, "min_score_delta": 0.0}

    ready = selector.score_candidate(
        direction="LONG",
        tech_score=65.0,
        htf_aligned=True,
        regime=bull_regime,
        rs_info={"rs_vs_btc": 3.5},
        chase_info={"chase_risk": "LOW", "score_adjustment": 8.0},
        smart_money={"score": 35.0, "data_quality": 100},
        intent_info={"intent": "吸筹", "confidence": 75},
    )
    assert ready["actionable"] == "READY"
    assert ready["selection_score"] >= 62.0
    assert set(ready["score_breakdown"].keys()) == {
        "regime_fit", "trend_structure", "relative_strength", "entry_quality", "flow_smart_money"
    }

    # 方向正确但追高过热，只能为 WATCH
    chase_watch = selector.score_candidate(
        direction="LONG",
        tech_score=60.0,
        htf_aligned=True,
        regime=bull_regime,
        rs_info={"rs_vs_btc": 3.0},
        chase_info={"chase_risk": "HIGH", "score_adjustment": -18.0},
    )
    assert chase_watch["actionable"] == "WATCH"

    # 逆大盘单边多头做空，判定 AVOID
    counter_avoid = selector.score_candidate(
        direction="SHORT",
        tech_score=-55.0,
        htf_aligned=False,
        regime=bull_regime,
        rs_info={"rs_vs_btc": 2.0},
        chase_info={"chase_risk": "LOW", "score_adjustment": 0.0},
    )
    assert counter_avoid["actionable"] == "AVOID"


def test_selector_routes_regime_and_radar():
    client = TestClient(main_app.app)
    bull_klines = _make_klines([82000.0 + i * 150.0 for i in range(90)], spread=0.002)

    mock_trader = main_app.trader
    orig_get_regime = mock_trader.get_market_regime
    orig_get_radar = mock_trader.get_selection_radar

    async def fake_regime(force: bool = False):
        return evaluate_market_regime(bull_klines)

    async def fake_radar(limit: int = 12, tier: str = "all", only_ready: bool = False, force: bool = False):
        return {
            "balance": 1000.0,
            "market_regime": evaluate_market_regime(bull_klines),
            "items": [{
                "symbol": "SOLUSDT",
                "tier": "TIER_1_CORE",
                "side_en": "LONG",
                "selection_score": 78.5,
                "actionable": "READY",
            }],
            "summary": {"scanned_count": 20, "matched_count": 1, "ready_count": 1, "watch_count": 0},
        }

    mock_trader.get_market_regime = fake_regime
    mock_trader.get_selection_radar = fake_radar
    try:
        r1 = client.get("/api/selector/regime")
        assert r1.status_code == 200
        assert r1.json()["ok"] is True
        assert r1.json()["regime"] == "BULL_TREND"

        r2 = client.get("/api/selector/radar?limit=10&only_ready=true")
        assert r2.status_code == 200
        payload = r2.json()
        assert payload["market_regime"]["regime"] == "BULL_TREND"
        assert payload["items"][0]["actionable"] == "READY"
    finally:
        mock_trader.get_market_regime = orig_get_regime
        mock_trader.get_selection_radar = orig_get_radar
