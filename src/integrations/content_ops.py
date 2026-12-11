"""内容运营引擎 v3.0 — 观点实盘兑现追踪器 (SignalOutcomeTracker) 与战绩复盘连载生成。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Awaitable, Callable

import square_history_manager


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def _compute_r(direction: str, entry: float, sl: float | None, target_price: float) -> float:
    sign = 1.0 if direction == "LONG" else -1.0
    move = (target_price - entry) * sign
    if sl and sl > 0:
        risk = abs(entry - sl)
        if risk > 1e-12:
            return round(move / risk, 2)
    pct = (move / entry) * 100.0 if entry > 0 else 0.0
    return round(pct / 2.0, 2)


class SignalOutcomeTracker:
    """追踪已发布观点在实盘价格中的 TP1/TP2/SL 兑现表现与 R 战绩统计。"""

    EXPIRE_HOURS = 48.0

    @classmethod
    def evaluate_post_outcome(
        cls,
        post: dict[str, Any],
        current_price: float,
        high_price: float | None = None,
        low_price: float | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """纯函数评估单条观点的状态迁移与实时盈亏 R 倍数。"""
        entry = _safe_float(post.get("entry_price"))
        cur = _safe_float(current_price)
        if not entry or not cur:
            return dict(post)

        direction = str(post.get("direction") or "LONG").upper()
        if direction not in ("LONG", "SHORT"):
            direction = "LONG"

        sl = _safe_float(post.get("sl"))
        tp1 = _safe_float(post.get("tp1"))
        tp2 = _safe_float(post.get("tp2"))
        status = str(post.get("tracking_status") or "ACTIVE").upper()

        hi = _safe_float(high_price) or cur
        lo = _safe_float(low_price) or cur
        hi = max(hi, cur)
        lo = min(lo, cur)

        prev_fav = float(post.get("max_favorable_pct") or 0.0)
        prev_adv = float(post.get("max_adverse_pct") or 0.0)
        if direction == "LONG":
            fav_now = (hi - entry) / entry * 100.0
            adv_now = (lo - entry) / entry * 100.0
            cur_pct = (cur - entry) / entry * 100.0
        else:
            fav_now = (entry - lo) / entry * 100.0
            adv_now = (entry - hi) / entry * 100.0
            cur_pct = (entry - cur) / entry * 100.0

        max_fav = round(max(prev_fav, fav_now), 2)
        max_adv = round(min(prev_adv, adv_now), 2)

        updated = dict(post)
        updated["current_price"] = round(cur, 8)
        updated["max_favorable_pct"] = max_fav
        updated["max_adverse_pct"] = max_adv

        if status != "ACTIVE":
            return updated

        now_dt = now or datetime.now()
        now_iso = now_dt.isoformat(timespec="seconds")

        # 优先判定止损（风控第一原则：若同一区间先破止损则记止损）
        sl_hit = bool(sl and ((direction == "LONG" and lo <= sl) or (direction == "SHORT" and hi >= sl)))
        tp2_hit = bool(tp2 and ((direction == "LONG" and hi >= tp2) or (direction == "SHORT" and lo <= tp2)))
        tp1_hit = bool(tp1 and ((direction == "LONG" and hi >= tp1) or (direction == "SHORT" and lo <= tp1)))

        if sl_hit and sl is not None:
            updated["tracking_status"] = "SL_HIT"
            updated["realized_pct"] = round(-abs(sl - entry) / entry * 100.0, 2)
            updated["realized_r"] = -1.0
            updated["resolved_at"] = now_iso
        elif tp2_hit and tp2 is not None:
            updated["tracking_status"] = "TP2_HIT"
            updated["realized_pct"] = round(abs(tp2 - entry) / entry * 100.0, 2)
            updated["realized_r"] = _compute_r(direction, entry, sl, tp2)
            updated["resolved_at"] = now_iso
        elif tp1_hit and tp1 is not None:
            updated["tracking_status"] = "TP1_HIT"
            updated["realized_pct"] = round(abs(tp1 - entry) / entry * 100.0, 2)
            updated["realized_r"] = _compute_r(direction, entry, sl, tp1)
            updated["resolved_at"] = now_iso
        else:
            # 检查是否超时到期（48h）
            pub_raw = str(post.get("published_at") or "")
            expired = False
            if pub_raw:
                try:
                    pub_dt = datetime.fromisoformat(pub_raw)
                    if (now_dt - pub_dt).total_seconds() >= cls.EXPIRE_HOURS * 3600.0:
                        expired = True
                except ValueError:
                    pass
            if expired:
                updated["tracking_status"] = "EXPIRED"
                updated["realized_pct"] = round(cur_pct, 2)
                updated["realized_r"] = _compute_r(direction, entry, sl, cur)
                updated["resolved_at"] = now_iso
            else:
                updated["realized_pct"] = round(cur_pct, 2)
                updated["realized_r"] = _compute_r(direction, entry, sl, cur)

        return updated

    @classmethod
    async def refresh_all_active_posts(
        cls,
        price_fetcher: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """批量拉取最新行情并刷新所有 ACTIVE 观点账本状态。"""
        history = square_history_manager._read_history()
        active_indices = [
            idx for idx, p in enumerate(history)
            if str(p.get("tracking_status") or "").upper() == "ACTIVE" and p.get("entry_price")
        ]
        updated_count = 0
        resolved_now: list[dict[str, Any]] = []

        if price_fetcher is None:
            from blog_auto_publish import fetch_live_ticker_async

            async def _default_fetcher(sym: str) -> dict[str, Any]:
                return await fetch_live_ticker_async(sym)

            price_fetcher = _default_fetcher

        symbol_cache: dict[str, dict[str, Any]] = {}
        for idx in active_indices:
            post = history[idx]
            sym = str(post.get("symbol") or "").upper()
            if not sym:
                continue
            if sym not in symbol_cache:
                try:
                    symbol_cache[sym] = await price_fetcher(sym) or {}
                except Exception:
                    symbol_cache[sym] = {}
            ticker = symbol_cache[sym]
            cur_price = _safe_float(ticker.get("price") or ticker.get("lastPrice"))
            if not cur_price:
                continue
            hi = _safe_float(ticker.get("high") or ticker.get("high_24h"))
            lo = _safe_float(ticker.get("low") or ticker.get("low_24h"))
            new_post = cls.evaluate_post_outcome(post, cur_price, high_price=hi, low_price=lo)
            if new_post != post:
                history[idx] = new_post
                updated_count += 1
                if new_post.get("tracking_status") != "ACTIVE":
                    resolved_now.append(new_post)

        if updated_count > 0:
            square_history_manager._write_history(history)

        summary = cls.get_track_record_summary(history)
        summary["updated_count"] = updated_count
        summary["resolved_now"] = resolved_now
        return summary

    @classmethod
    def get_track_record_summary(cls, posts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """汇总可公开验证的内容战绩统计与待发连载队列。"""
        history = posts if posts is not None else square_history_manager._read_history()
        tracked = [
            p for p in history
            if p.get("entry_price") and str(p.get("tracking_status") or "UNTRACKED").upper() != "UNTRACKED"
        ]
        active = [p for p in tracked if p.get("tracking_status") == "ACTIVE"]
        tp1_hits = [p for p in tracked if p.get("tracking_status") == "TP1_HIT"]
        tp2_hits = [p for p in tracked if p.get("tracking_status") == "TP2_HIT"]
        sl_hits = [p for p in tracked if p.get("tracking_status") == "SL_HIT"]
        expired = [p for p in tracked if p.get("tracking_status") == "EXPIRED"]

        resolved = tp1_hits + tp2_hits + sl_hits + expired
        wins = len(tp1_hits) + len(tp2_hits) + sum(1 for p in expired if float(p.get("realized_r") or 0) > 0)
        win_rate = round(wins / len(resolved) * 100.0, 1) if resolved else 0.0
        total_r = round(sum(float(p.get("realized_r") or 0.0) for p in resolved), 2)
        avg_r = round(total_r / len(resolved), 2) if resolved else 0.0

        pending_followup = [
            p for p in resolved
            if not p.get("followup_post_id") and p.get("column_type") != "review_followup"
        ]

        return {
            "total_tracked_count": len(tracked),
            "active_count": len(active),
            "resolved_count": len(resolved),
            "tp1_hit_count": len(tp1_hits),
            "tp2_hit_count": len(tp2_hits),
            "sl_hit_count": len(sl_hits),
            "expired_count": len(expired),
            "win_rate_pct": win_rate,
            "total_realized_r": total_r,
            "avg_r": avg_r,
            "pending_followup_posts": pending_followup[:20],
            "tracked_posts": tracked[:50],
        }


def build_followup_context(parent_post: dict[str, Any]) -> dict[str, Any]:
    """构建战绩复盘连载所需的结构化上下文。"""
    symbol = str(parent_post.get("symbol") or "BTCUSDT").upper()
    direction = str(parent_post.get("direction") or "LONG").upper()
    status = str(parent_post.get("tracking_status") or "ACTIVE").upper()
    entry = _safe_float(parent_post.get("entry_price")) or 0.0
    cur = _safe_float(parent_post.get("current_price")) or entry
    sl = _safe_float(parent_post.get("sl"))
    tp1 = _safe_float(parent_post.get("tp1"))
    tp2 = _safe_float(parent_post.get("tp2"))
    realized_r = float(parent_post.get("realized_r") or 0.0)
    realized_pct = float(parent_post.get("realized_pct") or 0.0)

    status_map = {
        "TP2_HIT": "精准命中第二目标位 TP2，大满贯兑现",
        "TP1_HIT": "顺利触达第一目标位 TP1，减仓锁利并推保本",
        "SL_HIT": "触及防守止损位 SL，严格认赔 1R 离场",
        "EXPIRED": "48 小时周期到期结案",
        "ACTIVE": "仍在结构跟踪区间内运行",
    }
    return {
        "parent_id": parent_post.get("id"),
        "symbol": symbol,
        "cashtag": f"${symbol.replace('USDT', '')}",
        "direction": direction,
        "direction_cn": "做多" if direction == "LONG" else "做空",
        "published_date": parent_post.get("date") or "",
        "parent_title": parent_post.get("title") or "",
        "entry_price": entry,
        "current_price": cur,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "tracking_status": status,
        "status_desc": status_map.get(status, status),
        "realized_r": realized_r,
        "realized_pct": realized_pct,
    }


async def generate_followup_article(
    parent_post: dict[str, Any],
    use_ai: bool = True,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """基于历史观点兑现结果生成高信任度战绩复盘连载稿件（支持 AI 写作与结构化离线兜底）。"""
    ctx = build_followup_context(parent_post)
    sym = ctx["symbol"]
    cash = ctx["cashtag"]
    is_win = ctx["realized_r"] > 0 or ctx["tracking_status"] in ("TP1_HIT", "TP2_HIT")
    sentiment = "BULLISH" if ctx["direction"] == "LONG" else "BEARISH"

    if use_ai:
        try:
            from blog_ai_writer import generate_ai_blog
            pseudo_item = {
                "symbol": sym,
                "side_en": ctx["direction"],
                "price": ctx["current_price"] or ctx["entry_price"],
                "change_24h": ctx["realized_pct"],
                "sl": ctx["sl"],
                "tp1": ctx["tp1"],
                "tp2": ctx["tp2"],
                "score": 65 if is_win else -40,
                "factors": [f"复盘兑现:{ctx['status_desc']}", f"兑现R:{ctx['realized_r']:+.2f}R"],
            }
            res = await generate_ai_blog(
                items=[pseudo_item],
                column_type="review_followup",
                parent_post=ctx,
                cfg=cfg,
            )
            if res.get("ok") and res.get("data"):
                data = dict(res["data"])
                data["parent_post_id"] = ctx["parent_id"]
                data["symbol"] = sym
                data["column_type"] = "review_followup"
                return {"ok": True, "data": data, "context": ctx, "mode": "ai"}
        except Exception:
            pass

    # 结构化零 AI 味复盘连载兜底模板（确保无 Key/离线环境立即可用）
    if is_win:
        title = f"{cash} 兑现复盘｜{ctx['direction_cn']}剧本触达目标，记录一次 {ctx['realized_r']:+.2f}R 执行"
        title_cands = [
            title,
            f"前几天说的 {cash} 位置走出来了：{ctx['status_desc']}",
            f"不马后炮，复盘 {cash} 从入场 {ctx['entry_price']} 到兑现的完整纪律",
        ]
        body = (
            f"回头核对一下 {ctx['published_date']} 发的那篇 {cash} 思路：当时给的参考入场基准在 {ctx['entry_price']}，"
            f"防守止损定在 {ctx['sl']}，第一目标看 {ctx['tp1']}。\n\n"
            f"最新盘面走到了 {ctx['current_price']}，状态已经是「{ctx['status_desc']}」，"
            f"按当时 1R 止损距离测算，这笔结构兑现了 {ctx['realized_r']:+.2f}R（价格幅度 {ctx['realized_pct']:+.2f}%）。\n\n"
            f"复盘下来最核心的不是方向蒙对，而是进场前先把止损和分批减仓位写死：到 1R 先把剩余底仓保护推到保本线上，"
            f"剩下的利润交给市场结构去跑，哪怕后面回撤也不会由盈转亏。"
        )
        hook = f"这波 {cash} 你在 {ctx['tp1']} 附近有跟着落袋吗？下一步你觉得是继续走强还是回调确认？"
    else:
        title = f"{cash} 止损复盘｜错了就认，严格按计划执行 -1R 离场"
        title_cands = [
            title,
            f"不删帖不扛单：{cash} 破位触发 {ctx['sl']} 防守线，复盘哪里看错了",
            f"{cash} 这单做错了，聊聊为什么我宁可认 -1R 也不硬扛",
        ]
        body = (
            f"做交易不能只发赚钱的单子，顺手把 {ctx['published_date']} 那篇 {cash} 的失败剧本也结个案。"
            f"当时参考位在 {ctx['entry_price']}，提前公开写了防守线 {ctx['sl']}。\n\n"
            f"盘面随后没有走出预期结构，现价打到了 {ctx['current_price']}，直接触发 {ctx['status_desc']}，"
            f"净记 {ctx['realized_r']:+.2f}R（{ctx['realized_pct']:+.2f}%）。\n\n"
            f"对我来说，触及预设止损反而是件好事——说明开仓前的证伪逻辑生效了，单笔只亏预先锁死的 1R 预算，"
            f"保住了本金和心态，后面才有余力等下一个高胜率结构。"
        )
        hook = f"遇到 {cash} 这种破位你们一般果断割肉还是会降仓观望？评论区聊聊你的止损习惯。"

    return {
        "ok": True,
        "mode": "template",
        "context": ctx,
        "data": {
            "title": title,
            "title_candidates": title_cands,
            "hook": title_cands[1],
            "body": body,
            "engagement_hook": hook,
            "tags": f"#币安广场 #{cash} #交易复盘 #仓位管理",
            "sentiment": sentiment,
            "symbol": sym,
            "column_type": "review_followup",
            "parent_post_id": ctx["parent_id"],
            "prompt": f"16:9 dark crypto trading review cover for {sym}",
        },
    }
