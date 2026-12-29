"""找机会引擎 v4.0 单元测试：异动快照漏斗、4 条独立机会赛道与动态分层 ATR。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import numpy as np

from src.strategies.market_selector import MarketSelector
from src.strategies.opportunity_detectors import (
    TIER_MIN_ATR_PCT,
    TickerAnomalyTracker,
    detect_best_opportunity,
    detect_rs_leader,
    detect_squeeze_breakout,
    detect_structure_reversal,
    detect_trend_pullback,
)


def _make_trend_pullback_series() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """构造标准多头趋势后缩量回踩 EMA21 并收阳企稳的 K 线序列。"""
    closes = [100.0 + i * 0.25 for i in range(60)]
    # 末段健康回踩到 EMA21 附近，最后一根收阳企稳
    pull = [114.6, 114.2, 113.8, 113.5, 113.3, 113.7]
    closes.extend(pull)
    closes_arr = np.array(closes, dtype=float)
    opens_arr = np.array([closes[0]] + closes[:-1], dtype=float)
    # 最后一根刻意做成阳线 + 下影线企稳
    opens_arr[-1] = 113.25
    highs_arr = np.maximum(opens_arr, closes_arr) + 0.35
    lows_arr = np.minimum(opens_arr, closes_arr) - 0.35
    lows_arr[-1] = 112.75
    vols_arr = np.array([1000.0] * 60 + [700.0, 680.0, 650.0, 620.0, 600.0, 680.0], dtype=float)
    htf_closes = np.array([90.0 + i * 0.45 for i in range(70)], dtype=float)
    return opens_arr, highs_arr, lows_arr, closes_arr, vols_arr, htf_closes


def test_ticker_anomaly_tracker_rewards_early_movers_and_penalizes_late_pumps():
    tracker = TickerAnomalyTracker()
    frame1 = [
        {"symbol": "SOLUSDT", "lastPrice": "100.0", "quoteVolume": "200000000", "priceChangePercent": "3.0"},
        {"symbol": "PUMPUSDT", "lastPrice": "1.0", "quoteVolume": "50000000", "priceChangePercent": "32.0"},
    ]
    tracker.record_and_score(frame1, btc_change_24h=0.5, now_ts=1000.0)

    # 3 分钟后：SOL 温和启动 +1.2% 且成交额加速；PUMP 已经暴涨 +33%
    frame2 = [
        {"symbol": "SOLUSDT", "lastPrice": "101.2", "quoteVolume": "202000000", "priceChangePercent": "4.2"},
        {"symbol": "PUMPUSDT", "lastPrice": "1.01", "quoteVolume": "50100000", "priceChangePercent": "33.0"},
    ]
    scores = tracker.record_and_score(frame2, btc_change_24h=0.5, now_ts=1180.0)
    assert scores["SOLUSDT"]["short_ret_pct"] == 1.2
    assert scores["SOLUSDT"]["vol_accel"] > 1.0
    assert scores["SOLUSDT"]["pre_score"] > scores["PUMPUSDT"]["pre_score"]


def test_detect_trend_pullback_hits_ready_on_bullish_stabilization():
    opens, highs, lows, closes, vols, htf = _make_trend_pullback_series()
    hit = detect_trend_pullback(
        closes=closes,
        highs=highs,
        lows=lows,
        volumes=vols,
        htf_closes=htf,
        atr=0.75,
        sr={"support": 113.1, "resistance": 118.0},
        regime={"regime": "BULL_TREND"},
        opens=opens,
        rsi_val=48.0,
    )
    assert hit is not None
    assert hit["setup_type"] == "TREND_PULLBACK"
    assert hit["side_en"] == "LONG"
    assert hit["stage"] == "READY"
    assert hit["strength"] >= 68.0


def test_detect_squeeze_breakout_triggers_after_low_volatility_expansion():
    # 先小幅震荡压缩 45 根，随后突然放量向上突破
    rng_closes = [100.0 + (0.4 if i % 2 == 0 else -0.4) for i in range(45)]
    closes = np.array(rng_closes + [100.0, 100.05, 100.0, 100.08, 101.6], dtype=float)
    highs = closes + 0.15
    lows = closes - 0.15
    # 前段波动稍大以形成压缩分位
    highs[:20] += 1.2
    lows[:20] -= 1.2
    vols = np.array([1000.0] * 48 + [1200.0, 3200.0], dtype=float)

    hit = detect_squeeze_breakout(closes, highs, lows, vols, atr=0.35)
    assert hit is not None
    assert hit["setup_type"] == "SQUEEZE_BREAKOUT"
    assert hit["side_en"] == "LONG"
    assert hit["stage"] == "READY"


def test_detect_rs_leader_and_structure_reversal_work_independently():
    closes = np.array([100.0 + i * 0.1 for i in range(65)], dtype=float)
    highs = closes + 0.25
    lows = closes - 0.25
    vols = np.ones(65, dtype=float) * 1000.0

    ema21 = float(np.mean(closes[-21:]))
    rs_hit = detect_rs_leader(
        closes, highs, lows, vols,
        rs_info={"rs_vs_btc": 3.8},
        ema21=ema21,
        atr=1.5,
        regime={"regime": "BULL_TREND"},
    )
    assert rs_hit is not None
    assert rs_hit["setup_type"] == "RS_LEADER"
    assert rs_hit["side_en"] == "LONG"

    # 震荡区超卖 + 触及布林下轨并收阳拒绝 -> 触发结构反转，不被趋势一刀砍死
    rev_closes = np.array([100.0] * 45 + [99.8, 99.6, 99.4, 99.2, 99.0, 98.7, 98.5, 98.3, 98.0, 97.6, 97.2, 96.8, 96.4, 96.0, 96.5], dtype=float)
    rev_highs = rev_closes + 0.2
    rev_lows = rev_closes - 0.2
    rev_lows[-1] = 95.3
    rev_hit = detect_structure_reversal(
        rev_closes, rev_highs, rev_lows, np.ones(60) * 1000.0,
        rsi_arr=None, atr=0.8, regime={"regime": "RANGE_CHOP"},
    )
    assert rev_hit is not None
    assert rev_hit["setup_type"] == "STRUCTURE_REVERSAL"
    assert rev_hit["side_en"] == "LONG"


def test_detect_best_opportunity_prioritizes_trend_pullback():
    opens, highs, lows, closes, vols, htf = _make_trend_pullback_series()
    best, all_hits = detect_best_opportunity(
        closes=closes,
        highs=highs,
        lows=lows,
        volumes=vols,
        htf_closes=htf,
        atr=0.75,
        ema21=float(np.mean(closes[-21:])),
        sr={"support": 113.1, "resistance": 118.0},
        rs_info={"rs_vs_btc": 3.0},
        regime={"regime": "BULL_TREND"},
        opens=opens,
        rsi_val=48.0,
    )
    assert best is not None
    assert best["setup_type"] == "TREND_PULLBACK"
    assert len(all_hits) >= 1


def test_market_selector_recovers_low_atr_tier1_pullback_even_when_legacy_signal_zero():
    assert TIER_MIN_ATR_PCT["TIER_1_CORE"] == 0.45
    opens, highs, lows, closes, vols, htf = _make_trend_pullback_series()
    raw_klines = [
        [1700000000000 + i * 900000, float(opens[i]), float(highs[i]), float(lows[i]), float(closes[i]), float(vols[i])]
        for i in range(len(closes))
    ]
    raw_htf = [
        [1700000000000 + i * 3600000, float(htf[i]), float(htf[i]) + 0.5, float(htf[i]) - 0.5, float(htf[i]), 5000.0]
        for i in range(len(htf))
    ]

    mock_client = MagicMock()
    mock_client.is_rate_limited.return_value = False
    mock_client.rate_limit_remaining_sec.return_value = 0
    mock_client.get_account = AsyncMock(return_value={"availableBalance": "1000", "totalWalletBalance": "1000"})
    mock_client.get_positions = AsyncMock(return_value=[])
    mock_client.get_all_tickers = AsyncMock(return_value=[
        {
            "symbol": "SOLUSDT",
            "quoteVolume": "300000000",
            "lastPrice": str(float(closes[-1])),
            "priceChangePercent": "4.0",
            "bidPrice": str(float(closes[-1]) - 0.01),
            "askPrice": str(float(closes[-1]) + 0.01),
        }
    ])

    async def fake_klines(sym, iv, lim=200):
        if iv in ("1h", "4h"):
            return raw_htf
        return raw_klines

    mock_client.get_klines = AsyncMock(side_effect=fake_klines)
    mock_client.get_funding_rate = AsyncMock(return_value=[{"fundingRate": "0.0001"}])
    mock_client._quantity_rule = AsyncMock(return_value=(0.1, 0.1, 100000, 5.0))
    mock_client.clamp_leverage = AsyncMock(return_value=(5, 20))
    mock_client.quantity_for_notional = AsyncMock(return_value=1.0)

    mock_trader = MagicMock()
    mock_trader.client = mock_client
    mock_trader.symbols = []
    mock_trader.interval = "15m"
    mock_trader.htf_interval = "1h"
    mock_trader.cfg = {"risk": {"max_position_notional_multiple": 6}}
    mock_trader.position_sizer = None
    mock_trader.latest_smart_money = {}
    mock_trader._market_selection_cfg.return_value = {
        "enabled": True,
        "allow_all_symbols": True,
        "max_price": 250000.0,
        "min_atr_pct": 0.45,
        "max_atr_pct": 8.0,
        "min_vol_surge": 0.2,
        "candidate_scan_limit": 36,
    }
    mock_trader._liquidity_cfg.return_value = {
        "enabled": True,
        "min_quote_volume_24h": 3_000_000,
        "max_spread_bps": 8,
    }
    mock_trader._smart_money_cfg.return_value = {"scan_limit": 8}
    mock_trader._closed_kline_rows = lambda rows: rows[:-1] if len(rows) > 1 else rows
    mock_trader._bars_per_hour.return_value = 4
    mock_trader._series_change.return_value = 1.2
    # 故意让老策略返回 signal=0（模拟因子左右互搏被砍死），且 ATR=0.5%（旧门槛 1.2% 会误杀）
    mock_trader.strategy.evaluate.return_value = {
        "signal": 0,
        "score": 18.0,
        "reason": "趋势与反转抵消",
        "factors": [],
        "indicators": {
            "atr": float(closes[-1]) * 0.005,
            "ema21": float(np.mean(closes[-21:])),
            "rsi": 48.0,
            "sr_support": 113.0,
            "sr_resistance": 118.0,
        },
    }
    mock_trader._technical_recommendation_signal.return_value = 0
    mock_trader._calc_recommendation.return_value = (5, 20.0, 1.0, 1.5, 1.5, 112.0, 115.5, 117.0, 119.0)
    mock_trader.market_sentiment.get_derivatives = AsyncMock(return_value={})
    mock_trader.market_sentiment.score_smart_money.return_value = {"score": 25.0, "data_quality": 100, "direction": "LONG"}
    mock_trader._smart_money_decision.return_value = {"pass": True, "score_delta": 5.0, "reason": "聪明钱同向"}

    selector = MarketSelector()
    result = asyncio.run(selector.scan_market(mock_trader, limit=8, force=True))
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["symbol"] == "SOLUSDT"
    assert item["setup_type"] == "TREND_PULLBACK"
    assert item["setup_label"] == "🎯 趋势回踩"
    assert item["setup_stage"] == "READY"
    assert result["summary"]["setup_counts"].get("TREND_PULLBACK") == 1
