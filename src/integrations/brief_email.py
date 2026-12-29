"""市场简报的双格式正文；不包含账户、交易方向预填或下单链接。"""
from __future__ import annotations

from html import escape

from src.ai.news_fetcher import article_url


def build_brief_email(snapshot: dict, base_url: str = "", alerts: list[dict] | None = None):
    market = snapshot["market"]
    stamp = snapshot["generated_at"]
    base = article_url(base_url)
    base = base if base.startswith("https://") and "?" not in base and "#" not in base else ""
    if alerts is None:
        title = f"市场简报 · {stamp[5:]}（北京）"
    else:
        names = "、".join(item["symbol"][:-4] for item in alerts)
        title = f"1h 放量确认 · {names} · {stamp[5:]}"
    lines = [title, snapshot["summary"]]
    body = [
        '<!doctype html><html lang="zh-CN"><body style="margin:0;background:#eff3f8">'
        '<div style="max-width:660px;margin:auto;background:white;color:#152238;'
        'font:15px/1.65 Arial,sans-serif;padding:24px">',
        '<div style="font-size:12px;color:#53657d">AETHER QUANT　/　苍穹量枢</div>',
        f'<h2 style="margin:6px 0">{escape(title)}</h2><p>{escape(snapshot["summary"])}</p>',
    ]

    def link(text: str, href: str) -> str:
        return f'<a href="{escape(href)}" style="color:#145ebb">{escape(text)}</a>' if href else escape(text)

    def paragraph(text: str, color: str = "#425675"):
        lines.append(text)
        body.append(f'<p style="margin:6px 0;color:{color}">{escape(text)}</p>')

    for warning in snapshot["warnings"]:
        paragraph(warning, "#99570a")
    if market:
        for q in market["leaders"]:
            paragraph(f'{q["symbol"]}　{q["price"]:.8g}　24h {q["change"]:+.2f}%')
        paragraph(f'小时线截至 {snapshot["bar_end"]}（北京时间） · 完整样本 {market["scanned"]}/{market["requested"]}')
        for side, label, key, color in (("LONG", "低位企稳 · 观察做多", "longs", "#08715a"),
                                        ("SHORT", "高位承压 · 观察做空", "shorts", "#bd3548")):
            rows = market[key] if alerts is None else [r for r in alerts if r["side"] == side]
            if alerts is not None and not rows:
                continue
            lines.extend(["", label])
            body.append(f'<h3 style="margin:20px 0 6px;color:{color}">{label}</h3>')
            if not rows:
                paragraph("本轮没有符合条件的标的。" if market["scanned"] else "小时线不足，暂不判断。")
            for row in rows:
                symbol = row["symbol"]
                url = f"{base}#chart={symbol}" if base else ""
                stage = "放量已确认" if row["stage"] == "CONFIRMED" else "待确认"
                heading = f'{symbol} · {stage} · 现价 {row["price"]:.8g}'
                lines.append(heading + (f"  {url}" if url else ""))
                body.append('<div style="padding:12px;background:#f4f7fa;margin:8px 0">'
                            f'<strong>{link(heading, url)}</strong>')
                paragraph(f'{row["reason"]} · 72h 区间位置 {row["range_pct"]}% · 量比 {row["volume_ratio"]:.2f}×')
                cross, invalid = ("站上", "跌破") if side == "LONG" else ("跌破", "站上")
                paragraph(f'确认：1h 收盘{cross} {row["trigger"]:.8g} 且量比 ≥ 1.2×；'
                          f'失效：{invalid} {row["invalid"]:.8g}。')
                body.append("</div>")
    lines.extend(["", "24h 市场要闻"])
    body.append('<h3 style="margin-bottom:6px">24h 市场要闻</h3>')
    for item in snapshot["news"]:
        tags = " / ".join(sym[:-4] for sym in item["symbols"])
        meta = f'{item["time"]} · {item["source"]} · {item["topic"]}'
        if tags:
            meta += f" · {tags}"
        if item["cached"]:
            meta += " · 缓存"
        url = article_url(item["url"])
        lines.extend([meta, item["title"], url])
        body.append(f'<p><small style="color:#52627a">{escape(meta)}</small><br>'
                    f'{link(item["title"], url)}</p>')
    if base:
        lines.append(f"{base}#brief")
        body.append(f'<p>{link("打开市场工作台 →", base + "#brief")}</p>')
    paragraph("候选是规则筛选结果，并非顶底预测。量比为已收小时成交量与此前 20 小时均量之比。仅供观察，不自动下单。")
    body.append("</div></body></html>")
    return title, "\n".join(lines), "".join(body)
