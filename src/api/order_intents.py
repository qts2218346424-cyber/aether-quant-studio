"""Persistent replay protection for explicit order intent keys."""
from contextlib import closing
import hashlib
import json
import re
import sqlite3

from fastapi import HTTPException
from src.paths import DATA_DIR


ORDER_INTENT_DB = DATA_DIR / "api_order_intents.sqlite3"


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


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
    try:
        ORDER_INTENT_DB.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(ORDER_INTENT_DB, timeout=2)) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS intents ("
                "id TEXT PRIMARY KEY, payload TEXT NOT NULL, result TEXT)"
            )
            claimed = connection.execute(
                "INSERT OR IGNORE INTO intents(id, payload) VALUES (?, ?)", (intent, fingerprint)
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
    result = await execute()
    try:
        with closing(sqlite3.connect(ORDER_INTENT_DB, timeout=2)) as connection, connection:
            connection.execute("UPDATE intents SET result = ? WHERE id = ?", (_encode(result), intent))
    except (OSError, sqlite3.Error, TypeError, ValueError):
        raise HTTPException(status_code=503, detail="Order accepted for reconciliation; do not resubmit") from None
    return result
