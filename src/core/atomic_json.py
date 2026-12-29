"""Atomic same-directory replacement for local JSON state."""
import json
import os
import tempfile
from pathlib import Path


def atomic_write_json(destination: Path, payload) -> None:
    name = None
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                         prefix=f".{destination.name}.", delete=False) as stream:
            name = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, destination)
    finally:
        if name is not None:
            name.unlink(missing_ok=True)
