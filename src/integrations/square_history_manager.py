"""Square Post History & Social Media Analytics Manager.

负责存储币安广场已发布作品记录，提供自媒体每日运营复盘数据统计与币种轮换冷却分析。
"""

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
HISTORY_FILE = DATA_DIR / "square_posts_history.json"


def _read_history() -> list[dict[str, Any]]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not HISTORY_FILE.is_file():
        # 尝试从 square_auto_publish.json 导入初始记录
        auto_state_file = DATA_DIR / "square_auto_publish.json"
        if auto_state_file.is_file():
            try:
                state_data = json.loads(auto_state_file.read_text(encoding="utf-8"))
                succ = state_data.get("last_success")
                if succ and succ.get("id"):
                    init_item = [{
                        "id": str(succ.get("id")),
                        "published_at": state_data.get("last_success_at") or datetime.now().isoformat(timespec="seconds"),
                        "date": (state_data.get("last_success_at") or datetime.now().isoformat())[:10],
                        "symbol": str(succ.get("symbol") or state_data.get("last_symbol") or "TAKEUSDT").upper(),
                        "sentiment": str(succ.get("sentiment") or "BULLISH").upper(),
                        "post_type": "spot_analysis",
                        "title": succ.get("title") or "短线异动与量化分析",
                        "summary": "【看涨 · 做多 BULLISH】$TAKE 实盘量价共振与支撑防守",
                        "link": succ.get("link") or "",
                        "cover_type": state_data.get("last_cover_type") or "ai",
                        "images_count": int(succ.get("images_count") or 2),
                        "publish_mode": succ.get("publish_mode") or "post",
                    }]
                    _write_history(init_item)
                    return init_item
            except Exception:
                pass
        return []
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write_history(posts: list[dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".sq-hist-", suffix=".tmp", dir=DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(posts, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, HISTORY_FILE)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _safe_float_opt(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def record_published_post(post_info: dict[str, Any]) -> dict[str, Any]:
    """记录一篇新发布的广场作品到自媒体作品库（支持观点点位锚定与连载追踪）。"""
    now = datetime.now()
    entry_price = _safe_float_opt(post_info.get("entry_price"))
    sl = _safe_float_opt(post_info.get("sl"))
    tp1 = _safe_float_opt(post_info.get("tp1"))
    tp2 = _safe_float_opt(post_info.get("tp2"))
    sentiment = str(post_info.get("sentiment") or "BULLISH").upper()
    direction = str(post_info.get("direction") or ("SHORT" if sentiment == "BEARISH" else "LONG")).upper()
    if direction not in ("LONG", "SHORT"):
        direction = "LONG"

    has_thesis = entry_price is not None and (sl is not None or tp1 is not None)
    default_status = "ACTIVE" if has_thesis else "UNTRACKED"
    tracking_status = str(post_info.get("tracking_status") or default_status).upper()

    item = {
        "id": str(post_info.get("id") or ""),
        "published_at": post_info.get("published_at") or now.isoformat(timespec="seconds"),
        "date": post_info.get("date") or now.strftime("%Y-%m-%d"),
        "symbol": str(post_info.get("symbol") or "BTCUSDT").upper(),
        "sentiment": sentiment,
        "post_type": str(post_info.get("post_type") or "spot_analysis"),
        "column_type": str(post_info.get("column_type") or "setup_deep_dive"),
        "title": str(post_info.get("title") or ""),
        "summary": str(post_info.get("summary") or "")[:150],
        "link": str(post_info.get("link") or ""),
        "cover_type": str(post_info.get("cover_type") or "canvas"),
        "images_count": int(post_info.get("images_count", 0)),
        "publish_mode": str(post_info.get("publish_mode") or "post"),
        # v3.0 观点兑现追踪元数据
        "direction": direction,
        "entry_price": entry_price,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "tracking_status": tracking_status,
        "current_price": _safe_float_opt(post_info.get("current_price")) or entry_price,
        "max_favorable_pct": float(post_info.get("max_favorable_pct") or 0.0),
        "max_adverse_pct": float(post_info.get("max_adverse_pct") or 0.0),
        "realized_pct": post_info.get("realized_pct"),
        "realized_r": post_info.get("realized_r"),
        "resolved_at": post_info.get("resolved_at"),
        "followup_post_id": post_info.get("followup_post_id"),
        "parent_post_id": post_info.get("parent_post_id"),
    }
    history = _read_history()
    # 避免相同 id 重复记录
    if item["id"]:
        history = [p for p in history if str(p.get("id")) != item["id"]]
    history.insert(0, item)
    # 若为复盘连载贴，回填原帖的 followup_post_id
    parent_id = item.get("parent_post_id")
    if parent_id and item.get("id"):
        for p in history:
            if str(p.get("id")) == str(parent_id):
                p["followup_post_id"] = item["id"]
                break
    # 保留最近 500 篇作品记录
    if len(history) > 500:
        history = history[:500]
    _write_history(history)
    return item


def get_post_by_id(post_id: str) -> dict[str, Any] | None:
    """按作品 ID 查询历史帖子。"""
    target = str(post_id or "").strip()
    if not target:
        return None
    for p in _read_history():
        if str(p.get("id")) == target:
            return p
    return None


def update_post_record(post_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    """更新指定作品记录并原子写盘。"""
    target = str(post_id or "").strip()
    if not target:
        return None
    history = _read_history()
    updated_item = None
    for idx, p in enumerate(history):
        if str(p.get("id")) == target:
            merged = dict(p)
            merged.update(updates)
            history[idx] = merged
            updated_item = merged
            break
    if updated_item is not None:
        _write_history(history)
    return updated_item


def get_trackable_posts(limit: int = 100) -> list[dict[str, Any]]:
    """获取所有带有观点锚定 metadata 的作品。"""
    history = _read_history()
    tracked = [
        p for p in history
        if p.get("entry_price") and (p.get("sl") or p.get("tp1") or p.get("tracking_status") not in (None, "UNTRACKED"))
    ]
    return tracked[:limit]


def get_published_posts(limit: int = 50) -> list[dict[str, Any]]:
    """获取最近已发布的广场作品流水。"""
    history = _read_history()
    return history[:limit]


def get_daily_analytics() -> dict[str, Any]:
    """汇总自媒体每日运营与作品表现复盘数据。"""
    history = _read_history()
    today_str = datetime.now().strftime("%Y-%m-%d")

    today_posts = [p for p in history if p.get("date") == today_str]
    total_count = len(history)
    today_count = len(today_posts)

    # 币种分布统计（全部与今日）
    symbol_dist: dict[str, int] = {}
    today_symbol_dist: dict[str, int] = {}
    for p in history:
        sym = p.get("symbol") or "UNKNOWN"
        symbol_dist[sym] = symbol_dist.get(sym, 0) + 1
    for p in today_posts:
        sym = p.get("symbol") or "UNKNOWN"
        today_symbol_dist[sym] = today_symbol_dist.get(sym, 0) + 1

    # 情绪分布（看多 vs 看空）
    bullish_cnt = sum(1 for p in history if p.get("sentiment") == "BULLISH")
    bearish_cnt = sum(1 for p in history if p.get("sentiment") == "BEARISH")

    # 最近已发布的币种（用于轮换冷却）
    recent_symbols = []
    seen = set()
    for p in history:
        sym = p.get("symbol")
        if sym and sym not in seen:
            recent_symbols.append(sym)
            seen.add(sym)
            if len(recent_symbols) >= 8:
                break

    # 今日是否已发布“每日大盘复盘作品”
    has_daily_review_today = any(
        p.get("post_type") == "daily_review" or "每日复盘" in p.get("title", "")
        for p in today_posts
    )

    # 最近 7 天的每日发帖篇数
    daily_trend: dict[str, int] = {}
    for p in history[:100]:
        d = p.get("date")
        if d:
            daily_trend[d] = daily_trend.get(d, 0) + 1

    return {
        "today_str": today_str,
        "today_posts_count": today_count,
        "total_posts_count": total_count,
        "recent_symbols": recent_symbols,
        "symbol_distribution": symbol_dist,
        "today_symbol_distribution": today_symbol_dist,
        "bullish_count": bullish_cnt,
        "bearish_count": bearish_cnt,
        "has_daily_review_today": has_daily_review_today,
        "daily_trend": daily_trend,
        "latest_posts": history[:15],
    }
