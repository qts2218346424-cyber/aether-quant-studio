"""SMTP 邮件简报推送模块 (EmailNotifier)。

支持 QQ 邮箱 / 163 邮箱 / Gmail / 企业邮箱等标准 SMTP SSL (465) 或 STARTTLS (587)，
异步调度发送，不阻塞交易事件循环。
"""

from __future__ import annotations

import asyncio
import html as html_lib
import os
import smtplib
import ssl
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any


def _extract_email_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(cfg, dict):
        return {}
    if isinstance(cfg.get("notifications"), dict):
        em = cfg["notifications"].get("email")
        return em if isinstance(em, dict) else {}
    if isinstance(cfg.get("email"), dict):
        return cfg["email"]
    return cfg


def build_anomaly_digest_email(snapshot: dict[str, Any]) -> tuple[str, str, str]:
    """根据巡检快照生成 (邮件主题, 纯文本正文, HTML 正文)。"""
    ts_str = str(snapshot.get("generated_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    reason = str(snapshot.get("reason") or "定时巡检")
    balance = snapshot.get("balance")
    upnl = snapshot.get("unrealized_pnl")
    reports = list(snapshot.get("reports") or [])
    onchain = list(snapshot.get("onchain_alerts") or [])
    pending = list(snapshot.get("pending_approvals") or [])

    danger_cnt = sum(1 for r in reports if r.get("level") == "danger")
    warn_cnt = sum(1 for r in reports if r.get("level") == "warning")

    if danger_cnt > 0:
        subject = f"🔴 高危出货预警({danger_cnt}) · {reason} ({ts_str[11:16]})"
    elif warn_cnt > 0 or pending:
        subject = f"🟡 派发预警({warn_cnt}) / 待审({len(pending)}) · {reason} ({ts_str[11:16]})"
    else:
        subject = f"🟢 筹码健康 · {reason} ({ts_str[11:16]})"

    # 纯文本正文
    lines = [
        f"苍穹量枢 · 定时异动与主力雷达简报 ({ts_str})",
        f"触发原因：{reason}",
    ]
    if balance is not None:
        lines.append(f"账户余额：{float(balance):.2f} U | 未实现盈亏：{float(upnl or 0):+.2f} U")
    lines.append("")
    lines.append(f"【一、主力出货雷达（共扫描 {len(reports)} 个标的）】")
    if not reports:
        lines.append("- 暂无扫描标的。")
    else:
        for r in reports:
            icon = "🔴" if r.get("level") == "danger" else ("🟡" if r.get("level") == "warning" else "🟢")
            pos_tag = " [持仓中]" if r.get("in_position") else ""
            lines.append(f"- {icon} {r.get('symbol')}{pos_tag} | {r.get('score', 0)}分 ({r.get('label', '')})")
            lines.append(f"  诊断：{r.get('human_summary', '')}")

    lines.append("")
    lines.append(f"【二、链上异动与公告匹配（{len(onchain)} 条）】")
    if not onchain:
        lines.append("- 本轮未发现持仓/关注标的的大额充币、解锁或做市商异动。")
    else:
        for a in onchain[:10]:
            lines.append(f"- [{a.get('symbol')}] {a.get('summary')}")

    lines.append("")
    lines.append(f"【三、人工待确认队列（{len(pending)} 条）】")
    if not pending:
        lines.append("- 当前无待审批请求。")
    else:
        for p in pending[:10]:
            lines.append(
                f"- {p.get('symbol')} {p.get('action')} {p.get('side')} @ {p.get('signal_price')} "
                f"(建议保证金 {p.get('suggested_margin_u')}U)"
            )
    text_body = "\n".join(lines)

    # HTML 正文
    esc = html_lib.escape
    report_rows = []
    for r in reports:
        lvl = r.get("level", "healthy")
        bg = "#fef2f2" if lvl == "danger" else ("#fffbeb" if lvl == "warning" else "#f0fdf4")
        fg = "#b91c1c" if lvl == "danger" else ("#b45309" if lvl == "warning" else "#047857")
        icon = "🔴" if lvl == "danger" else ("🟡" if lvl == "warning" else "🟢")
        pos_tag = '<span style="background:#e0f2fe;color:#0369a1;padding:1px 6px;border-radius:4px;font-size:11px;margin-left:6px;">持仓中</span>' if r.get("in_position") else ""
        report_rows.append(
            f'<div style="padding:10px 12px;margin-bottom:8px;border-radius:8px;background:{bg};border:1px solid #e2e8f0;">'
            f'<div style="font-weight:700;color:{fg};margin-bottom:4px;">{icon} {esc(str(r.get("symbol", "")))} · {esc(str(r.get("label", "")))}（{int(r.get("score", 0))}分）{pos_tag}</div>'
            f'<div style="font-size:13px;color:#334155;line-height:1.5;">{esc(str(r.get("human_summary", "")))}</div>'
            f'</div>'
        )
    if not report_rows:
        report_rows.append('<p style="color:#64748b;font-size:13px;">暂无扫描标的。</p>')

    chain_rows = "".join(
        f'<li style="margin-bottom:6px;font-size:13px;color:#334155;"><strong>{esc(str(a.get("symbol", "")))}</strong>：{esc(str(a.get("summary", "")))}</li>'
        for a in onchain[:10]
    ) or '<li style="color:#64748b;font-size:13px;">本轮未监测到大额充币或解锁异动。</li>'

    pending_rows = "".join(
        f'<li style="margin-bottom:6px;font-size:13px;color:#334155;"><strong>{esc(str(p.get("symbol", "")))}</strong> · {esc(str(p.get("action", "")))} {esc(str(p.get("side", "")))} @ {esc(str(p.get("signal_price", "")))}（建议 {esc(str(p.get("suggested_margin_u", "")))} U）</li>'
        for p in pending[:10]
    ) or '<li style="color:#64748b;font-size:13px;">暂无待人工确认项。</li>'

    bal_line = (
        f'<p style="margin:6px 0 0;font-size:13px;color:#475569;">账户净值：<strong>{float(balance):.2f} U</strong> · 未实现盈亏：<strong>{float(upnl or 0):+.2f} U</strong></p>'
        if balance is not None
        else ""
    )

    html_body = f"""<!DOCTYPE html>
<html lang="zh-CN">
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#f8fafc;padding:20px;color:#0f172a;">
  <div style="max-width:660px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:20px 24px;">
    <h2 style="margin:0 0 4px;font-size:18px;color:#0f172a;">📡 苍穹量枢 · 定时异动与主力雷达简报</h2>
    <p style="margin:0;font-size:12px;color:#64748b;">生成时间：{esc(ts_str)} · 触发方式：{esc(reason)}</p>
    {bal_line}
    <hr style="border:none;border-top:1px solid #e2e8f0;margin:16px 0;">
    <h3 style="margin:0 0 10px;font-size:15px;">一、主力出货雷达（扫描 {len(reports)} 个标的）</h3>
    {"".join(report_rows)}
    <h3 style="margin:16px 0 8px;font-size:15px;">二、链上异动与官方公告匹配</h3>
    <ul style="padding-left:18px;margin:0;">{chain_rows}</ul>
    <h3 style="margin:16px 0 8px;font-size:15px;">三、人工待确认队列</h3>
    <ul style="padding-left:18px;margin:0;">{pending_rows}</ul>
    <p style="margin:18px 0 0;font-size:11px;color:#94a3b8;">本邮件由苍穹量枢低频异动巡检器自动发送，如需批准或调整仓位请返回终端「仓位风控」工作区处理。</p>
  </div>
</body>
</html>"""

    return subject, text_body, html_body


class EmailNotifier:
    """异步 SMTP 邮件发送器。"""

    def __init__(self, cfg: dict[str, Any] | None = None):
        self.cfg = cfg or {}

    def update_config(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg or {}

    def _resolved_email_cfg(self) -> dict[str, Any]:
        raw = _extract_email_cfg(self.cfg)
        pwd_env = str(raw.get("password_env") or "SMTP_PASSWORD")
        pwd = str(raw.get("password") or "").strip() or str(os.environ.get(pwd_env, "")).strip()
        to_raw = raw.get("to_emails")
        if isinstance(to_raw, str):
            to_list = [x.strip() for x in to_raw.replace(";", ",").split(",") if x.strip()]
        elif isinstance(to_raw, list):
            to_list = [str(x).strip() for x in to_raw if str(x).strip()]
        else:
            to_list = []
        username = str(raw.get("username") or "").strip()
        if not to_list and username:
            to_list = [username]
        return {
            "enabled": bool(raw.get("enabled", False)),
            "smtp_host": str(raw.get("smtp_host") or "smtp.qq.com").strip(),
            "smtp_port": int(raw.get("smtp_port") or 465),
            "use_ssl": bool(raw.get("use_ssl", True)),
            "username": username,
            "password": pwd,
            "to_emails": to_list,
            "subject_prefix": str(raw.get("subject_prefix") or "[苍穹量枢·异动简报]").strip(),
        }

    def is_ready(self) -> tuple[bool, str]:
        ec = self._resolved_email_cfg()
        if not ec["enabled"]:
            return False, "邮件推送开关未启用"
        if not ec["smtp_host"] or not ec["username"] or not ec["password"]:
            return False, "SMTP 服务器、发件账号或授权码未配置完整"
        if not ec["to_emails"]:
            return False, "收件人邮箱列表为空"
        return True, "OK"

    def _send_sync(self, subject: str, text_body: str, html_body: str | None = None, *, ignore_enabled: bool = False) -> dict[str, Any]:
        ec = self._resolved_email_cfg()
        if not ignore_enabled and not ec["enabled"]:
            return {"ok": False, "skipped": True, "error": "邮件推送未启用"}
        if not ec["smtp_host"] or not ec["username"] or not ec["password"] or not ec["to_emails"]:
            return {"ok": False, "error": "邮箱发件账号、授权码、SMTP 服务器或收件人未配置完整"}

        full_subject = f"{ec['subject_prefix']} {subject}".strip() if ec["subject_prefix"] else subject
        msg = MIMEMultipart("alternative")
        msg["Subject"] = full_subject
        msg["From"] = ec["username"]
        msg["To"] = ", ".join(ec["to_emails"])
        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        if html_body:
            msg.attach(MIMEText(html_body, "html", "utf-8"))

        tls = ssl.create_default_context()
        if ec["use_ssl"]:
            with smtplib.SMTP_SSL(ec["smtp_host"], ec["smtp_port"], timeout=15, context=tls) as server:
                server.login(ec["username"], ec["password"])
                server.sendmail(ec["username"], ec["to_emails"], msg.as_string())
        else:
            with smtplib.SMTP(ec["smtp_host"], ec["smtp_port"], timeout=15) as server:
                server.ehlo()
                server.starttls(context=tls)
                server.login(ec["username"], ec["password"])
                server.sendmail(ec["username"], ec["to_emails"], msg.as_string())

        return {
            "ok": True,
            "subject": full_subject,
            "recipients": ec["to_emails"],
        }

    async def send_email(
        self,
        subject: str,
        text_body: str,
        html_body: str | None = None,
        *,
        ignore_enabled: bool = False,
    ) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                self._send_sync, subject, text_body, html_body, ignore_enabled=ignore_enabled
            )
        except Exception as exc:
            return {"ok": False, "error": f"邮件发送失败: {exc}"}
