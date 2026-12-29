"""北京时间的日程和投递记录。独立进程独占写入，网页只读取运行状态。"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from src.integrations.brief_email import build_brief_email
from src.integrations.market_brief import BEIJING
from src.paths import DATA_DIR

STATE_PATH = DATA_DIR / "market-brief-state.json"
COOLDOWN = 6 * 3600


@contextmanager
def single_writer(path: Path = STATE_PATH):
    """进程退出后由 OS 释放锁，防止 systemd 和命令行重复启动。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("市场简报服务已在运行或锁文件不可用") from exc
        yield


def _save(path: Path, state: dict):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        json.dump(state, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def delivery_status(path: Path = STATE_PATH) -> dict:
    now = datetime.now(BEIJING)
    due = now.replace(hour=9, minute=0, second=0, microsecond=0)
    if now >= due:
        due += timedelta(days=1)
    result = {"online": False, "next_daily": due.strftime("%m-%d %H:%M"), "schedule": "09:00"}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        result.update(online=0 <= now.timestamp() - path.stat().st_mtime < 180,
                      last_check=state.get("last_check"), last_delivery=state.get("last_delivery"),
                      error=state.get("error"))
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError):
        result["error"] = "推送状态读取失败"
    return result


class BriefSchedule:
    def __init__(self, collector, notifier, base_url="", path=STATE_PATH):
        self.collector, self.notifier = collector, notifier
        self.base_url, self.path = base_url, path
        self.state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def _failed(self, now, message):
        state = self.state
        state["error"] = message
        state["retry_at"] = now.timestamp() + 300
        _save(self.path, state)
        return message

    async def tick(self, now: datetime):
        now = now.astimezone(BEIJING)
        hour = now.strftime("%Y-%m-%d %H")
        day = now.date().isoformat()
        stamp = now.strftime("%m-%d %H:%M")
        ts = now.timestamp()
        state = self.state
        if state.get("attempt_hour") != hour:
            state.update(attempt_hour=hour, attempts=0, retry_at=0)
        if state.get("done_hour") == hour or state["attempts"] >= 3 or ts < state["retry_at"]:
            if self.path.exists():
                self.path.touch()
            return None

        # 失败不会记作已送达；09:00 服务中断后，最迟在 11:59 合并补发一次。
        daily = 9 <= now.hour < 12 and state.get("daily") != day
        state.update(attempts=state["attempts"] + 1, last_check=stamp)
        try:
            snap = await self.collector.snapshot()
            market = snap["market"]
            if not market or not market["scanned"]:
                if not daily or not any(not item["cached"] for item in snap["news"]):
                    return self._failed(now, "小时行情未就绪，暂缓推送")
            if not -5 <= ts - snap["ts"] < 300 or int(snap["ts"] // 3600) != int(ts // 3600):
                return self._failed(now, "行情快照已过期，暂缓推送")
            if daily and not any(not item["cached"] for item in snap["news"]) and state["attempts"] < 3:
                return self._failed(now, "资讯源未更新，等待重试")

            recent = {k: v for k, v in state.get("cooldowns", {}).items() if ts - v < COOLDOWN}
            rows = market["longs"] + market["shorts"] if market else []
            confirmed = {f'{r["symbol"]}:{r["side"]}': r for r in rows if r["stage"] == "CONFIRMED"}
            alerts = [r for key, r in confirmed.items() if key not in recent]
            result = "小时巡检完成，暂无新确认"
            if daily or alerts:
                message = build_brief_email(snap, self.base_url, None if daily else alerts)
                sent = await self.notifier.send_email(*message)
                if not sent.get("ok"):
                    return self._failed(now, "Gmail 未接受邮件，请检查网络与应用专用密码")
                result = "每日简报" if daily else f"盘中提醒 · {len(alerts)} 个确认"
                state["last_delivery"] = f"{stamp} {result}"
                if daily:
                    state["daily"] = day
                recent.update({key: ts for key in confirmed if daily or key not in recent})
            state.update(done_hour=hour, error=None, cooldowns=recent)
        except Exception as exc:
            return self._failed(now, f"巡检失败（{type(exc).__name__}）")
        _save(self.path, state)
        return result
