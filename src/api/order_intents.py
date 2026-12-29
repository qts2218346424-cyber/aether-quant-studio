"""Persistent replay protection for explicit order intent keys."""
from contextlib import closing
import hashlib
import json
import re
import sqlite3
import time

from fastapi import HTTPException
from binance_client import OrderWriteBlocked
from src.paths import DATA_DIR


ORDER_INTENT_DB = DATA_DIR / "api_order_intents.sqlite3"
_INTENT_RETENTION_SECONDS = 7 * 86400


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _ensure_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS intents ("
        "id TEXT PRIMARY KEY, payload TEXT NOT NULL, result TEXT, created_at REAL)"
    )
    cols = {row[1] for row in connection.execute("PRAGMA table_info(intents)").fetchall()}
    if "created_at" not in cols:
        connection.execute("ALTER TABLE intents ADD COLUMN created_at REAL")


def _release_unsubmitted_intent(intent: str) -> None:
    """Release an unsubmitted claim when execution was rejected locally before exchange IO."""
    try:
        with closing(sqlite3.connect(ORDER_INTENT_DB, timeout=2)) as connection, connection:
            connection.execute("DELETE FROM intents WHERE id = ? AND result IS NULL", (intent,))
    except (OSError, sqlite3.Error):
        pass


async def execute_order_intent(route, key, payload, execute):
    if key is None:
        return await execute()
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", key):
        raise HTTPException(status_code=422, detail="Invalid Idempotency-Key")
    try:
        fingerprint = hashlib.sha256(_encode(payload).encode()).hexdigest()
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="Invalid order payload") from None

    intent = hashlib.sha256(f"{route}:{key}".encode()).hexdigest()
    now = time.time()
    try:
        ORDER_INTENT_DB.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(ORDER_INTENT_DB, timeout=2)) as connection, connection:
            _ensure_schema(connection)
            # 仅清理超过保留期的已完成记录，绝不清理 result IS NULL 的待对账记录
            connection.execute(
                "DELETE FROM intents WHERE result IS NOT NULL AND created_at IS NOT NULL AND created_at < ?",
                (now - _INTENT_RETENTION_SECONDS,),
            )
            claimed = connection.execute(
                "INSERT OR IGNORE INTO intents(id, payload, created_at) VALUES (?, ?, ?)",
                (intent, fingerprint, now),
            ).rowcount
            row = connection.execute(
                "SELECT payload, result FROM intents WHERE id = ?", (intent,)
            ).fetchone()
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Order intent store unavailable") from None

    if not claimed:
        if row[0] != fingerprint:
            raise HTTPException(status_code=409, detail="Order intent already exists for different parameters")
        if row[1] is None:
            raise HTTPException(status_code=409, detail="Order intent is pending reconciliation")
        return json.loads(row[1])

    # Persisting the claim before await prevents replay after cancellation or restart.
    try:
        result = await execute()
    except (ValueError, OrderWriteBlocked):
        # 本地参数校验或风控前置否决尚未触达交易所，安全释放占位键
        _release_unsubmitted_intent(intent)
        raise
    except HTTPException as exc:
        if exc.status_code < 500:
            _release_unsubmitted_intent(intent)
        raise

    try:
        with closing(sqlite3.connect(ORDER_INTENT_DB, timeout=2)) as connection, connection:
            connection.execute("UPDATE intents SET result = ? WHERE id = ?", (_encode(result), intent))
    except (OSError, sqlite3.Error, TypeError, ValueError):
        raise HTTPException(status_code=503, detail="Order accepted for reconciliation; do not resubmit") from None
    return result
