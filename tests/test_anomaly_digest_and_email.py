"""单元测试：自动链上异动解析、低频定时巡检、SMTP 邮件简报与前端配置面板。"""

from __future__ import annotations

import asyncio
import smtplib
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import routes_trading
from src.core import config as cfg_mod
from src.core.approval_queue import ApprovalQueue
from src.core.trader import Trader
from src.integrations.email_notifier import EmailNotifier, build_anomaly_digest_email
from src.integrations.onchain_monitor import parse_onchain_messages
from src.strategies.distribution_radar import DistributionRadar
from tests.conftest import load_frontend_bundle_text


def test_parse_onchain_messages_matches_target_tickers_without_false_positives():
    messages = [
        {"source": "TG:lookonchain", "text": "Wintermute deposited 5,000,000 $PEPE to Binance 10 mins ago."},
        {"source": "TG:EmberCN", "text": "某巨鲸大额解锁 SOL 200,000 枚并准备转出"},
        {"source": "TG:noise", "text": "The issue is finally SOLVED and deposited to Binance."},
    ]
    alerts = parse_onchain_messages(messages, ["PEPEUSDT", "SOLUSDT"])

    symbols = [a["symbol"] for a in alerts]
    assert "PEPEUSDT" in symbols
    assert "SOLUSDT" in symbols
    # "SOLVED" 不应误匹配 SOLUSDT
    assert all("SOLVED" not in a["summary"] for a in alerts)
    pepe_alert = next(a for a in alerts if a["symbol"] == "PEPEUSDT")
    assert pepe_alert["type"] == "exchange_inflow"
    assert pepe_alert["severity"] == "high"


def test_email_notifier_builds_digest_and_sends_via_smtp_ssl(monkeypatch):
    sent_records = []

    class _FakeSMTPSSL:
        def __init__(self, host, port, timeout=15, context=None):
            assert context.check_hostname
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def login(self, user, pwd):
            sent_records.append(("login", user, pwd))

        def sendmail(self, sender, recipients, msg_str):
            sent_records.append(("sendmail", sender, recipients, msg_str))

    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSMTPSSL)

    notifier = EmailNotifier({
        "notifications": {
            "email": {
                "enabled": True,
                "smtp_host": "smtp.qq.com",
                "smtp_port": 465,
                "use_ssl": True,
                "username": "bot@qq.com",
                "password": "auth-code-123",
                "to_emails": ["user@qq.com"],
                "subject_prefix": "[苍穹量枢]",
            }
        }
    })
    ready, msg = notifier.is_ready()
    assert ready is True and msg == "OK"

    subj, txt, html_body = build_anomaly_digest_email({
        "generated_at": "2026-12-12 09:00:00",
        "reason": "每日定时简报 (09:00)",
        "balance": 5000.0,
        "unrealized_pnl": 120.5,
        "reports": [
            {
                "symbol": "PEPEUSDT",
                "in_position": True,
                "score": 82,
                "level": "danger",
                "label": "高危出货",
                "human_summary": "🔴 高危出货预警（82分）：监测到做市商向币安转入代币。",
            }
        ],
        "onchain_alerts": [
            {"symbol": "PEPEUSDT", "summary": "[TG:lookonchain] 转入 500 万 PEPE 至币安"}
        ],
        "pending_approvals": [],
    })
    assert "高危出货预警" in subj
    assert "PEPEUSDT" in txt
    assert "PEPEUSDT" in html_body

    res = asyncio.run(notifier.send_email(subj, txt, html_body))
    assert res["ok"] is True
    assert res["recipients"] == ["user@qq.com"]
    assert sent_records[0] == ("login", "bot@qq.com", "auth-code-123")
    assert sent_records[1][1] == "bot@qq.com"


def test_trader_run_anomaly_digest_and_notification_routes(tmp_path, monkeypatch):
    t = Trader.__new__(Trader)
    t.cfg = {
        "proxy": "",
        "notifications": {
            "email": {
                "enabled": True,
                "smtp_host": "smtp.qq.com",
                "smtp_port": 465,
                "use_ssl": True,
                "username": "bot@qq.com",
                "password": "secret-password",
                "to_emails": ["trader@qq.com"],
            },
            "anomaly_digest": {
                "enabled": True,
                "schedule_times": ["09:00", "15:00", "21:00"],
                "onchain_channels": ["lookonchain"],
                "max_scan_symbols": 5,
            },
        },
    }
    t.symbols = ["PEPEUSDT"]
    t.position_symbols = ["PEPEUSDT"]
    t.watch_symbols = lambda: ["PEPEUSDT"]
    t.approval_queue = ApprovalQueue(storage_path=tmp_path / "approvals.json", cfg=t.cfg)
    t.distribution_radar = DistributionRadar(t.cfg)
    t.latest_distribution_reports = {}
    t.onchain_alerts = {}
    t.latest_smart_money = {}
    t.klines_cache = {
        "PEPEUSDT": {
            "closes": [0.0095, 0.0096, 0.0097, 0.0098, 0.0100],
            "highs": [0.0096, 0.0097, 0.0098, 0.0099, 0.0103],
            "lows": [0.0094, 0.0095, 0.0096, 0.0097, 0.0098],
            "volumes": [100] * 11 + [250],
        }
    }
    t.funding_rates = {"PEPEUSDT": 0.0007}

    class _FakeClient:
        async def get_account(self):
            return {"totalWalletBalance": "2000", "totalUnrealizedProfit": "50"}

        async def get_positions(self):
            return [{"symbol": "PEPEUSDT", "positionAmt": "10000"}]

    t.client = _FakeClient()

    async def _fake_announcements():
        return [{"source": "币安公告", "title": "Binance Will Add Monitoring Tag to PEPE", "url": "https://binance.com"}]

    t.news_fetcher = SimpleNamespace(fetch_binance_announcements=_fake_announcements)

    async def _fake_derivatives(sym):
        return {
            "long_short": {"available": True, "ratio": 1.8},
            "top_trader": {"available": True, "ratio": 0.85, "change_24h_pct": -7.0},
            "open_interest": {"available": True, "change_1h_pct": -3.0},
            "taker_ratio": {"available": True, "buy_sell_ratio": 0.78},
        }

    t.market_sentiment = SimpleNamespace(get_derivatives=_fake_derivatives)

    sent_emails = []

    class _FakeNotifier:
        def update_config(self, cfg):
            pass

        def is_ready(self):
            return True, "OK"

        async def send_email(self, subject, text_body, html_body=None, ignore_enabled=False):
            sent_emails.append({"subject": subject, "text": text_body, "html": html_body})
            return {"ok": True, "recipients": ["trader@qq.com"]}

    t.email_notifier = _FakeNotifier()

    async def _fake_collect(symbols, announcements=None):
        return parse_onchain_messages(
            [{"source": "币安公告", "title": (announcements or [{}])[0].get("title", "")}],
            symbols,
        )

    t.onchain_fetcher = SimpleNamespace(collect_alerts=_fake_collect, update_settings=lambda **kw: None)

    app = FastAPI()
    app.include_router(routes_trading.router)
    monkeypatch.setattr(routes_trading, "get_trader", lambda: t)
    client = TestClient(app)

    # 1. GET 配置时密码必须脱敏为 ***
    r_get = client.get("/api/notifications/config")
    assert r_get.status_code == 200
    assert r_get.json()["notifications"]["email"]["password"] == "***"

    # 2. 更新调度时间且传 *** 时，不应覆盖掉已有真实密码
    r_post = client.post("/api/notifications/config", json={
        "email": {"password": "***"},
        "anomaly_digest": {"schedule_times": "08:30,20:30"},
    })
    assert r_post.status_code == 200
    assert t.cfg["notifications"]["email"]["password"] == "secret-password"
    assert t.cfg["notifications"]["anomaly_digest"]["schedule_times"] == ["08:30", "20:30"]

    # 3. 立即执行一次全量巡检并推送邮件
    r_run = client.post("/api/anomaly_digest/run", json={"send_email": True})
    assert r_run.status_code == 200
    body = r_run.json()
    assert body["ok"] is True
    assert body["email"]["ok"] is True
    assert len(sent_emails) == 1
    assert "PEPEUSDT" in sent_emails[0]["text"]
    assert body["snapshot"]["reports"][0]["level"] == "danger"


def test_normalized_config_and_frontend_email_panel():
    norm = cfg_mod.load_normalized_config()
    assert "notifications" in norm
    assert norm["notifications"]["anomaly_digest"]["schedule_times"] == ["09:00", "15:00", "21:00"]

    bundle = load_frontend_bundle_text()
    for token in (
        "v3-email-digest-card",
        "v3-email-username",
        "v3-email-password",
        "v3-digest-times",
        "saveEmailDigestConfig",
        "sendTestDigestEmail",
        "runAnomalyDigestNow",
        "/api/notifications/config",
        "/api/notifications/test_email",
        "/api/anomaly_digest/run",
    ):
        assert token in bundle, f"缺少邮件巡检前端锚点: {token}"
