"""Settings of the hosted library, kept outside the plugin folder so they survive updates."""

from __future__ import annotations

import json
import os
import secrets
import tempfile
from typing import Any

from app.core.config import DATA_DIR

FILE = DATA_DIR / "plugin-data" / "hueforge_export" / "feed.json"


def load() -> dict[str, Any]:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    token = data.get("token") if isinstance(data, dict) else None
    token = token if isinstance(token, str) and len(token) >= 32 else ""
    return {"enabled": bool(token) and data.get("enabled") is True, "token": token}


def save(*, enabled: bool, new_token: bool = False) -> dict[str, Any]:
    token = load()["token"]
    if new_token or not token:
        token = secrets.token_urlsafe(32)
    FILE.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp creates the file readable by the owner only.
    handle, temporary = tempfile.mkstemp(dir=FILE.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump({"enabled": enabled, "token": token}, file)
        os.replace(temporary, FILE)
    except BaseException:
        os.unlink(temporary)
        raise
    return load()


def valid_token(token: str) -> bool:
    data = load()
    return data["enabled"] and secrets.compare_digest(token.encode(), data["token"].encode())
