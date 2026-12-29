"""python -m scripts.market_brief [--preview | --test-email | --serve]"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
from datetime import datetime
from pathlib import Path

from src.ai.news_fetcher import NewsFetcher
from src.core.binance_client import BinanceFuturesClient
from src.core.config import CONFIG_PATH, load_config
from src.integrations.brief_email import build_brief_email
from src.integrations.brief_schedule import BriefSchedule, single_writer
from src.integrations.email_notifier import EmailNotifier
from src.integrations.market_brief import BEIJING, MarketBrief


def gmail() -> EmailNotifier:
    user = os.getenv("AETHER_GMAIL_USER", "").strip()
    dest = os.getenv("AETHER_GMAIL_TO", "").strip() or user
    password = "".join(os.getenv("AETHER_GMAIL_APP_PASSWORD", "").split())
    if not password or not all(re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", s) for s in (user, dest)):
        raise SystemExit("请在推送服务环境中配置 AETHER_GMAIL_USER 和 AETHER_GMAIL_APP_PASSWORD，并检查邮箱格式。")
    return EmailNotifier({"email": {
        "enabled": True, "smtp_host": "smtp.gmail.com", "smtp_port": 465, "use_ssl": True,
        "username": user, "password": password, "to_emails": [dest], "subject_prefix": "[苍穹量枢]",
    }})


def public_collector() -> MarketBrief:
    # 不导入 app / Trader，不启动交易循环，不把账户密钥传给行情客户端。
    cfg = load_config() if Path(CONFIG_PATH).is_file() else {}
    proxy = cfg.get("proxy") or None
    client = BinanceFuturesClient({
        "api_key": "", "api_secret": "", "proxy": proxy,
        "base_url": cfg.get("base_url") or "https://fapi.binance.com",
    })
    symbols = cfg.get("symbols") or []
    if isinstance(symbols, str):
        symbols = symbols.replace("，", ",").split(",")
    return MarketBrief(client, NewsFetcher(proxy), [s.strip().upper() for s in symbols])


async def main(args):
    if args.test_email:
        sent = await gmail().send_email("Gmail 推送测试", "这是一封测试邮件。每日 09:00（北京时间）市场简报，盘中仅提醒新确认信号。")
        if not sent.get("ok"):
            raise SystemExit("Gmail 测试失败，请检查 SMTP 出站连接、账号和应用专用密码。")
        print("Gmail 已接受测试邮件，请检查收件箱。")
        return
    collector = public_collector()
    base = os.getenv("AETHER_WORKBENCH_URL", "").strip()
    try:
        if not args.serve:
            snapshot = await collector.snapshot()
            print(build_brief_email(snapshot, base)[1])
            return
        mailer = gmail()
        with single_writer():
            job = BriefSchedule(collector, mailer, base)
            print("市场简报已启动 · 北京时间 09:00 日报 / 每小时确认检查", flush=True)
            while True:
                now = datetime.now(BEIJING)
                if now.minute == 0 and now.second < 5:  # 给交易所留出小时收盘落库时间
                    await asyncio.sleep(5 - now.second)
                    now = datetime.now(BEIJING)
                message = await job.tick(now)
                if message:
                    print(f"{now:%Y-%m-%d %H:%M} {message}", flush=True)
                await asyncio.sleep(60 - datetime.now(BEIJING).second)
    finally:
        await collector.news.close()
        await collector.client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--preview", action="store_true", help="仅展示本期简报（默认）")
    modes.add_argument("--test-email", action="store_true", help="只发送一封测试邮件")
    modes.add_argument("--serve", action="store_true", help="持续执行定时任务")
    asyncio.run(main(parser.parse_args()))
