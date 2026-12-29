"""人工待确认队列与防追高滑点校验引擎 (ApprovalQueue)。"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any


def _extract_queue_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(cfg, dict):
        return {}
    if isinstance(cfg.get("hybrid_control"), dict):
        q = cfg["hybrid_control"].get("approval_queue")
        return q if isinstance(q, dict) else {}
    if isinstance(cfg.get("approval_queue"), dict):
        return cfg["approval_queue"]
    return cfg


class ApprovalQueue:
    """管理开仓/加仓/减仓人工待审批卡片，支持超时作废与防追高价格漂移校验。"""

    def __init__(
        self,
        storage_path: str | os.PathLike[str] | None = None,
        cfg: dict[str, Any] | None = None,
    ):
        self.storage_path = Path(storage_path) if storage_path else None
        self.cfg = cfg or {}
        self._lock = threading.RLock()
        self._items: list[dict[str, Any]] = []
        if self.storage_path and self.storage_path.exists():
            self._load_from_disk()

    def update_config(self, cfg: dict[str, Any]) -> None:
        with self._lock:
            self.cfg = cfg or {}

    def _q_cfg(self) -> dict[str, Any]:
        raw = _extract_queue_cfg(self.cfg)
        return {
            "ttl_seconds": max(10, int(raw.get("ttl_seconds", 120))),
            "max_price_drift_pct": max(0.1, float(raw.get("max_price_drift_pct", 1.5))),
            "on_timeout": str(raw.get("on_timeout", "reject")).strip().lower(),
            "max_pending_items": max(1, int(raw.get("max_pending_items", 10))),
        }

    def _load_from_disk(self) -> None:
        if not self.storage_path or not self.storage_path.exists():
            return
        try:
            data = json.loads(self.storage_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                self._items = [item for item in data if isinstance(item, dict)]
        except Exception:
            self._items = []

    def _save_to_disk(self) -> None:
        if not self.storage_path:
            return
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.storage_path.with_suffix(self.storage_path.suffix + ".tmp")
        payload = json.dumps(self._items, ensure_ascii=False, indent=2)
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, self.storage_path)

    def purge_expired(self, now: float | None = None) -> list[dict[str, Any]]:
        """清理超过有效期的待审批条目。"""
        ts = float(now if now is not None else time.time())
        q_cfg = self._q_cfg()
        expired_items: list[dict[str, Any]] = []
        with self._lock:
            changed = False
            for item in self._items:
                if item.get("status") != "pending":
                    continue
                if ts >= float(item.get("expires_at", 0.0)):
                    item["status"] = "auto_approved" if q_cfg["on_timeout"] == "auto_approve" else "expired"
                    item["resolved_at"] = round(ts, 3)
                    item["resolve_reason"] = "审批超时自动放行" if item["status"] == "auto_approved" else "审批超时已作废"
                    expired_items.append(copy.deepcopy(item))
                    changed = True
            if changed:
                self._save_to_disk()
        return expired_items

    def enqueue(
        self,
        *,
        symbol: str,
        action: str,
        side: str,
        signal_price: float,
        suggested_margin_u: float,
        suggested_leverage: int = 3,
        volatility_tier: dict[str, Any] | None = None,
        rule_reasons: list[str] | None = None,
        ai_review: dict[str, Any] | None = None,
        distribution_report: dict[str, Any] | None = None,
        plan_snapshot: dict[str, Any] | None = None,
        ttl_seconds: int | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """入队人工待审批卡片；相同 (symbol, action, side) 覆盖更新并限制队列长度。"""
        ts = float(now if now is not None else time.time())
        q_cfg = self._q_cfg()
        ttl = max(10, int(ttl_seconds if ttl_seconds is not None else q_cfg["ttl_seconds"]))
        sym = str(symbol or "").strip().upper()
        act = str(action or "open").strip().lower()
        side_norm = "LONG" if str(side).upper() in ("LONG", "BUY", "做多") else "SHORT"

        with self._lock:
            self.purge_expired(now=ts)
            # 相同标的同动作同方向去重更新
            for idx, existing in enumerate(self._items):
                if (
                    existing.get("status") == "pending"
                    and existing.get("symbol") == sym
                    and existing.get("action") == act
                    and existing.get("side") == side_norm
                ):
                    existing.update({
                        "signal_price": float(signal_price or 0.0),
                        "suggested_margin_u": round(float(suggested_margin_u or 0.0), 2),
                        "suggested_leverage": max(1, int(suggested_leverage or 1)),
                        "volatility_tier": copy.deepcopy(volatility_tier or {}),
                        "rule_reasons": list(rule_reasons or []),
                        "ai_review": copy.deepcopy(ai_review or {}),
                        "distribution_report": copy.deepcopy(distribution_report or {}),
                        "plan_snapshot": copy.deepcopy(plan_snapshot or {}),
                        "updated_at": round(ts, 3),
                        "expires_at": round(ts + ttl, 3),
                    })
                    self._save_to_disk()
                    return copy.deepcopy(existing)

            # 淘汰超限的最旧 pending
            pending = [it for it in self._items if it.get("status") == "pending"]
            while len(pending) >= q_cfg["max_pending_items"]:
                oldest = pending.pop(0)
                oldest["status"] = "evicted"
                oldest["resolved_at"] = round(ts, 3)
                oldest["resolve_reason"] = "队列已满，被新信号替换"

            record = {
                "approval_id": f"apr_{uuid.uuid4().hex[:10]}",
                "symbol": sym,
                "action": act,
                "side": side_norm,
                "status": "pending",
                "signal_price": float(signal_price or 0.0),
                "suggested_margin_u": round(float(suggested_margin_u or 0.0), 2),
                "suggested_leverage": max(1, int(suggested_leverage or 1)),
                "max_price_drift_pct": q_cfg["max_price_drift_pct"],
                "volatility_tier": copy.deepcopy(volatility_tier or {}),
                "rule_reasons": list(rule_reasons or []),
                "ai_review": copy.deepcopy(ai_review or {}),
                "distribution_report": copy.deepcopy(distribution_report or {}),
                "plan_snapshot": copy.deepcopy(plan_snapshot or {}),
                "created_at": round(ts, 3),
                "updated_at": round(ts, 3),
                "expires_at": round(ts + ttl, 3),
                "resolved_at": None,
                "resolve_reason": "",
                "approved_size_ratio": None,
                "approved_margin_u": None,
                "cooldown_sec": 0,
            }
            self._items.append(record)
            # 控制历史总条数避免无限膨胀
            if len(self._items) > 100:
                self._items = self._items[-100:]
            self._save_to_disk()
            return copy.deepcopy(record)

    def list_pending(self, now: float | None = None) -> list[dict[str, Any]]:
        ts = float(now if now is not None else time.time())
        with self._lock:
            self.purge_expired(now=ts)
            result = []
            for it in self._items:
                if it.get("status") == "pending":
                    copy_it = copy.deepcopy(it)
                    copy_it["remaining_sec"] = max(0, int(round(float(it["expires_at"]) - ts)))
                    result.append(copy_it)
            return result

    def list_recent(self, limit: int = 20, now: float | None = None) -> list[dict[str, Any]]:
        ts = float(now if now is not None else time.time())
        with self._lock:
            self.purge_expired(now=ts)
            items = [copy.deepcopy(it) for it in reversed(self._items[-max(1, int(limit)):])]
            return items

    def approve(
        self,
        approval_id: str,
        *,
        current_price: float,
        size_ratio: float = 1.0,
        custom_margin_u: float | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """人工批准执行：校验未超时与行情未大幅偏离（防追高）。"""
        ts = float(now if now is not None else time.time())
        q_cfg = self._q_cfg()
        with self._lock:
            self.purge_expired(now=ts)
            target = next((it for it in self._items if it.get("approval_id") == approval_id), None)
            if target is None:
                return {"ok": False, "status": "not_found", "error": "审批记录不存在"}
            if target.get("status") != "pending":
                return {
                    "ok": False,
                    "status": target.get("status"),
                    "error": target.get("resolve_reason") or f"该审批单已处于 {target.get('status')} 状态",
                    "item": copy.deepcopy(target),
                }

            sig_price = float(target.get("signal_price") or 0.0)
            cur_price = float(current_price or 0.0)
            max_drift = float(target.get("max_price_drift_pct") or q_cfg["max_price_drift_pct"])
            if sig_price > 0 and cur_price > 0:
                drift_pct = abs(cur_price - sig_price) / sig_price * 100.0
                if drift_pct > max_drift:
                    target["status"] = "stale"
                    target["resolved_at"] = round(ts, 3)
                    target["resolve_reason"] = (
                        f"行情已偏离信号价 {drift_pct:.2f}%（上限 {max_drift:.2f}%），防追高自动作废"
                    )
                    self._save_to_disk()
                    return {
                        "ok": False,
                        "status": "stale",
                        "drift_pct": round(drift_pct, 3),
                        "error": target["resolve_reason"],
                        "item": copy.deepcopy(target),
                    }

            ratio = max(0.1, min(1.0, float(size_ratio or 1.0)))
            base_margin = float(target.get("suggested_margin_u") or 0.0)
            if custom_margin_u is not None and float(custom_margin_u) > 0:
                final_margin = round(float(custom_margin_u), 2)
                if base_margin > 0:
                    ratio = max(0.1, min(1.5, final_margin / base_margin))
            else:
                final_margin = round(base_margin * ratio, 2)

            target["status"] = "approved"
            target["resolved_at"] = round(ts, 3)
            target["resolve_reason"] = f"人工批准执行（比例 {ratio * 100:.0f}%）"
            target["approved_size_ratio"] = round(ratio, 3)
            target["approved_margin_u"] = final_margin
            self._save_to_disk()
            return {
                "ok": True,
                "status": "approved",
                "approved_size_ratio": target["approved_size_ratio"],
                "approved_margin_u": target["approved_margin_u"],
                "item": copy.deepcopy(target),
            }

    def reject(
        self,
        approval_id: str,
        *,
        reason: str = "人工拒绝",
        cooldown_sec: int = 0,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        with self._lock:
            self.purge_expired(now=ts)
            target = next((it for it in self._items if it.get("approval_id") == approval_id), None)
            if target is None:
                return {"ok": False, "status": "not_found", "error": "审批记录不存在"}
            if target.get("status") != "pending":
                return {
                    "ok": False,
                    "status": target.get("status"),
                    "error": target.get("resolve_reason") or f"该审批单已处于 {target.get('status')} 状态",
                    "item": copy.deepcopy(target),
                }
            target["status"] = "rejected"
            target["resolved_at"] = round(ts, 3)
            target["resolve_reason"] = str(reason or "人工拒绝")
            target["cooldown_sec"] = max(0, int(cooldown_sec or 0))
            self._save_to_disk()
            return {
                "ok": True,
                "status": "rejected",
                "cooldown_sec": target["cooldown_sec"],
                "item": copy.deepcopy(target),
            }
