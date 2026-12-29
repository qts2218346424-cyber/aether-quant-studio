"""Local market data and SMTP fixtures only."""
import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scripts.market_brief import gmail
from src.ai.news_fetcher import NewsFetcher
from src.api import routes_market
from src.integrations.brief_email import build_brief_email
from src.integrations.brief_schedule import BriefSchedule, delivery_status, single_writer
from src.integrations.market_brief import MarketBrief, select_news, BEIJING
from src.strategies.reversal_watch import HOUR_MS, evaluate_watch, liquid_market, scan_sample


def candles(now_ms, *, short=False, confirmed=True):
    end = now_ms // HOUR_MS * HOUR_MS
    bars = []
    for i in range(72):
        o = 110 - 0.13*i
        h, low, c, v = o + .3, o - .3, o - .1, 100
        if i in (69, 70):
            o, h, low, c = 100, 101, 98, 100.5
        if i == 71:
            o, h, low, c, v = 100.5, 102.5, 100, 102, 170 if confirmed else 101
        if short:
            o, h, low, c = 200-o, 200-low, 200-h, 200-c
        ts = end - (72-i) * HOUR_MS
        bars.append([ts, o, h, low, c, v, ts + HOUR_MS - 1])
    return bars + [[end, 1, 10000, 0, 0, 50000, end + HOUR_MS - 1]]


def fixture():
    ms = int(time.time()*1000)
    quotes = [
        {"symbol": "BTCUSDT", "lastPrice": 102, "closeTime": ms, "priceChangePercent": -3.4, "quoteVolume": 32e6},
        {"symbol": "ETHUSDT", "lastPrice": 98, "closeTime": ms, "priceChangePercent": 5.1, "quoteVolume": 34e6},
    ]
    client = SimpleNamespace(
        is_rate_limited=lambda: False, get_all_tickers=AsyncMock(return_value=quotes),
        get_klines=AsyncMock(side_effect=lambda s, iv, n: candles(ms, short=s == "ETHUSDT")),
    )
    news = [{"source": "PANews", "title": "比特币 ETF 资金流入 <tag>", "time": ms-10000, "url": "https://example.org/btc"},
            {"source": "CoinDesk", "title": "Ethereum upgrade", "time": ms-30000, "url": "javascript:void(1)"}]
    return SimpleNamespace(client=client, news_fetcher=SimpleNamespace(fetch_all=AsyncMock(return_value=news),
                           source_status={"PANews":"ok", "CoinDesk":"ok"}), symbols=[])


def sample():
    t = fixture()
    return asyncio.run(MarketBrief(t.client, t.news_fetcher, []).snapshot())


@pytest.mark.parametrize("short", [False, True])
def test_only_closed_bars_recent_extremes_and_volume_confirmation(short):
    ms = int(time.time()*1000)
    q = {"symbol": "SOLUSDT", "price": 98 if short else 102}
    r = evaluate_watch(q, candles(ms, short=short), ms)
    assert r["side"] == ("SHORT" if short else "LONG")
    assert r["stage"] == "CONFIRMED" and r["volume_ratio"] == 1.7
    assert r["invalid"] == (102 if short else 98)
    assert evaluate_watch(q, candles(ms, short=short, confirmed=False), ms)["stage"] == "WATCH"
    assert evaluate_watch({**q, "price": 103 if short else 97}, candles(ms, short=short), ms) is None
    with pytest.raises(ValueError):
        evaluate_watch(q, candles(ms)[:-2], ms)


def test_liquid_quotes_discard_bad_data_and_cover_both_tails():
    now = 1000000
    rows = [dict(symbol=f"Q{i}USDT", lastPrice=10, quoteVolume=3e7+i, priceChangePercent=i-30,
                 closeTime=now) for i in range(60)]
    rows.extend([{**rows[0], "symbol":"AAAUSDT", "closeTime":0},
                 {**rows[0], "symbol":"BBBUSDT", "quoteVolume":10}, {}, {**rows[1], "lastPrice":"nan"}])
    liquid = liquid_market(rows, now)
    assert len(liquid) == 60
    sample_symbols = [x["symbol"] for x in scan_sample(liquid, ["Q25USDT"])]
    assert len(sample_symbols) == 24 and {"Q25USDT","Q0USDT","Q59USDT"} <= set(sample_symbols)


def test_news_item_alignment_age_matching_and_cache():
    f = NewsFetcher()
    rows = f._parse_rss("""<rss><channel><title>feed</title><item><title>Undated</title></item>
    <item><title><![CDATA[Bitcoin & ETH ETF]]></title><link>https://example.org/1</link>
    <pubDate>Wed, 23 Dec 2026 00:00:01 GMT</pubDate></item></channel></rss>""", "PANews")
    now = datetime(2026,12,23,9,tzinfo=BEIJING).timestamp()
    data = select_news(rows + [rows[-1], {"title":"Old", "time":now-86401},
                       {"title":"Future","time":now+1}], [], now)
    assert len(data) == 1 and data[0]["url"].endswith("/1")
    assert data[0]["topic"] == "资金动向" and data[0]["symbols"] == ["BTCUSDT", "ETHUSDT"]
    for name in ("fetch_binance_announcements","fetch_coindesk_rss","fetch_cointelegraph_rss","fetch_theblock_rss"):
        setattr(f, name, AsyncMock(return_value=[]))
    f.fetch_panews_rss = AsyncMock(side_effect=[rows, []])
    asyncio.run(f.fetch_all())
    asyncio.run(f.fetch_all(force=True))
    assert f.source_status["PANews"] == "cached" and f.brief_news[0]["cached"]


def test_brief_api_is_read_only_and_deduplicates(monkeypatch):
    t = fixture()
    app = FastAPI()
    app.include_router(routes_market.router)
    monkeypatch.setattr(routes_market, "get_trader", lambda:t)
    client = TestClient(app)
    snap = client.get("/api/market-brief").json()
    assert snap["market"]["scanned"] == 2 and len(snap["market"]["longs"]) == 1
    assert client.get("/api/market-brief").json()["ts"] == snap["ts"]
    t.client.get_all_tickers.assert_awaited_once()
    title, text, html = build_brief_email(snap, "https://example.org/")
    assert "市场简报" in title and "ETHUSDT" in text and "#chart=BTCUSDT" in html
    assert "&lt;tag&gt;" in html and "javascript:" not in html and "账户余额" not in text
    t.client.get_all_tickers.side_effect = RuntimeError("Binance API Error 451")
    t.market_brief.cached = None
    failed = client.get("/api/market-brief").json()
    assert failed["market"] is None and failed["previous"] and "451" in failed["warnings"][0]
    assert "#chart=" not in build_brief_email(failed,"https://example.org/")[2]


def test_schedule_fail_retry_restart_and_cooldown(tmp_path):
    snap = sample()
    path = tmp_path / "state.json"
    mail = SimpleNamespace(send_email=AsyncMock(side_effect=[{"ok":False},{"ok":True},{"ok":True}]))
    collector = SimpleNamespace(snapshot=AsyncMock(return_value=snap))
    def tick(hour, minute=0):
        instant = datetime(2026,12,23,hour,minute,tzinfo=BEIJING)
        snap["ts"] = instant.timestamp()
        return asyncio.run(BriefSchedule(collector, mail, path=path).tick(instant.astimezone(timezone.utc)))
    with single_writer(path):
        with pytest.raises(RuntimeError), single_writer(path):
            pass
        assert "Gmail" in tick(9)
        assert not tick(9,1)
        assert tick(9,5) == "每日简报"
        assert not tick(9,7)
        assert "暂无新确认" in tick(10)
        assert "盘中提醒" in tick(16)
    assert mail.send_email.await_count == 3
    assert delivery_status(path)["last_delivery"].endswith("2 个确认")


def test_daily_catchup_and_no_alert_for_watch(tmp_path):
    snap = sample()
    for r in snap["market"]["longs"] + snap["market"]["shorts"]:
        r["stage"] = "WATCH"
    mail = SimpleNamespace(send_email=AsyncMock(return_value={"ok":True}))
    job = BriefSchedule(SimpleNamespace(snapshot=AsyncMock(return_value=snap)), mail, path=tmp_path/"state.json")
    for hour in (8,10,11,12):
        dt = datetime(2026,12,23,hour,tzinfo=BEIJING)
        snap["ts"] = dt.timestamp()
        asyncio.run(job.tick(dt))
    mail.send_email.assert_awaited_once()
    assert "市场简报" in mail.send_email.await_args.args[0]


def test_gmail_is_private_env_only(monkeypatch):
    monkeypatch.setenv("AETHER_GMAIL_USER", "bot@example.org")
    monkeypatch.setenv("AETHER_GMAIL_TO", "reader@gmail.com")
    monkeypatch.setenv("AETHER_GMAIL_APP_PASSWORD", "dummy test")
    cfg = gmail()._resolved_email_cfg()
    assert cfg["smtp_host"] == "smtp.gmail.com" and cfg["use_ssl"] and cfg["smtp_port"] == 465
    assert cfg["to_emails"] == ["reader@gmail.com"] and cfg["password"] == "dummytest"
    monkeypatch.delenv("AETHER_GMAIL_APP_PASSWORD")
    with pytest.raises(SystemExit):
        gmail()
