"""2H 波段、高位滞涨做空、禁左侧接飞刀、closePosition 保护单与 AI 限价挂单单元测试。"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import numpy as np
from fastapi.testclient import TestClient

import app as main_app
from src.core.binance_client import BinanceFuturesClient
from src.strategies.market_selector import MarketSelector
from src.strategies.opportunity_detectors import (
    SETUP_TYPES,
    TickerAnomalyTracker,
    detect_overextended_short,
    detect_structure_reversal,
)


def _make_klines(closes: np.ndarray, highs=None, lows=None, opens=None, vols=None):
    n = len(closes)
    if opens is None:
        opens = np.concatenate([[closes[0]], closes[:-1]])
    if highs is None:
        highs = np.maximum(opens, closes) * 1.005
    if lows is None:
        lows = np.minimum(opens, closes) * 0.995
    if vols is None:
        vols = np.full(n, 1000.0)
    rows = []
    for i in range(n):
        rows.append([1700000000000 + i * 7200000, opens[i], highs[i], lows[i], closes[i], vols[i], 0, 0, 0, 0, 0, 0])
    return rows


def test_place_protective_stop_uses_close_position_true():
    client = BinanceFuturesClient({
        "api_key": "k",
        "api_secret": "s",
        "live_trading_enabled": True,
        "paper_trading": False,
    })
    captured = {}

    async def fake_req(method, path, params=None, signed=False):
        captured["method"] = method
        captured["path"] = path
        captured["params"] = dict(params or {})
        return {"algoId": "123456", "algoStatus": "NEW"}

    async def _run():
        with patch.object(client, "_price_tick", return_value=Decimal("0.01")), \
             patch.object(client, "_position_side", return_value="LONG"), \
             patch.object(client, "_request", side_effect=fake_req):
            res = await client.place_protective_stop(
                "BTCUSDT", "LONG", "STOP_MARKET", 65000.0, "SELL", close_position=True
            )
            assert res["algoId"] == "123456"
            assert captured["path"] == "/fapi/v1/algoOrder"
            assert captured["params"]["closePosition"] == "true"
            assert captured["params"]["workingType"] == "MARK_PRICE"
            assert "quantity" not in captured["params"]
            assert "reduceOnly" not in captured["params"]

    asyncio.run(_run())


def test_overextended_short_detects_rally_rejection_and_anomaly_keeps_gainers():
    assert "OVEREXTENDED_SHORT" in SETUP_TYPES
    tracker = TickerAnomalyTracker()
    tickers = [
        {"symbol": "RALLYUSDT", "lastPrice": "10", "quoteVolume": "80000000", "priceChangePercent": "28"},
        {"symbol": "DUMPUSDT", "lastPrice": "10", "quoteVolume": "80000000", "priceChangePercent": "-28"},
    ]
    sc = tracker.record_and_score(tickers, btc_change_24h=1.0, now_ts=1000.0)
    assert sc["RALLYUSDT"]["pre_score"] > sc["DUMPUSDT"]["pre_score"]

    # 构造 2H 连续大涨后高位放量长上影滞涨
    base = np.linspace(100.0, 108.0, 50)
    rally = np.array([110, 113, 117, 122, 126, 129, 132, 133, 131.5, 130.8])
    closes = np.concatenate([base, rally])
    opens = np.concatenate([[100.0], closes[:-1]])
    opens[-1] = 132.5
    highs = np.maximum(opens, closes) + 0.5
    highs[-1] = 137.0  # 长上影线拒涨
    lows = np.minimum(opens, closes) - 0.3
    vols = np.concatenate([np.full(58, 1000.0), np.array([2200.0, 2500.0])])

    res = detect_overextended_short(
        closes, highs, lows, vols, atr=3.0, opens=opens, change_24h=28.0
    )
    assert res is not None
    assert res["setup_type"] == "OVEREXTENDED_SHORT"
    assert res["side_en"] == "SHORT"
    assert res["trigger_price"] >= closes[-1]


def test_downtrend_knife_catch_blocked_in_structure_reversal():
    # 构造陡峭下跌趋势，末端虽超卖但不收阳企稳，不应盲目左侧做多
    closes = np.linspace(120.0, 80.0, 80)
    opens = np.concatenate([[120.5], closes[:-1] + 0.3])
    highs = opens + 0.2
    lows = closes - 0.2
    vols = np.full(80, 1500.0)
    res = detect_structure_reversal(
        closes, highs, lows, vols, rsi_arr=None, atr=1.2,
        regime={"regime": "RANGE_CHOP"}, opens=opens,
    )
    assert res is None or res["side_en"] != "LONG"


def test_market_selector_allows_overextended_short_in_bull_trend():
    sel = MarketSelector({})
    g = sel.score_candidate(
        direction="SHORT",
        tech_score=-80.0,
        htf_aligned=False,
        regime={"regime": "BULL_TREND", "allow_long": True, "allow_short": False, "min_score_delta": 0.0},
        rs_info={"rs_vs_btc": 12.0},
        chase_info={"chase_risk": "HIGH", "score_adjustment": -18.0},
        setup_type="OVEREXTENDED_SHORT",
    )
    assert g["actionable"] == "READY"
    assert g["score_breakdown"]["regime_fit"] >= 70.0
    assert g["score_breakdown"]["entry_quality"] >= 80.0


def test_limit_recommend_and_routes():
    closes = np.linspace(100.0, 118.0, 80)
    kl = _make_klines(closes)

    async def fake_klines(sym, iv, limit=120):
        return kl

    async def fake_ticker(sym):
        return {"symbol": sym, "lastPrice": "118.5"}

    with patch.object(main_app.trader.client, "get_klines", side_effect=fake_klines), \
         patch.object(main_app.trader.client, "get_ticker", side_effect=fake_ticker), \
         patch.object(main_app.trader.client, "_price_tick", return_value=Decimal("0.1")):
        client = TestClient(main_app.app)
        r_long = client.get("/api/limit/recommend?symbol=BTCUSDT&side=LONG")
        assert r_long.status_code == 200
        dl = r_long.json()
        assert dl["ok"] is True
        assert dl["limit_price"] < dl["current_price"]
        assert dl["sl"] < dl["limit_price"] < dl["tp"]

        r_short = client.get("/api/limit/recommend?symbol=BTCUSDT&side=SHORT")
        assert r_short.status_code == 200
        ds = r_short.json()
        assert ds["ok"] is True
        assert ds["limit_price"] > ds["current_price"]
        assert ds["tp"] < ds["limit_price"] < ds["sl"]
