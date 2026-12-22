"""Cache SQLite com TTL por API (SPEC §6).

A chave é o SHA-256 de (API, parâmetros canônicos, escopo da conta). O valor é
o JSON da resposta da AWS, que guarda os valores como texto, então nenhum
`Decimal` passa por `float`. O arquivo fica em `~/.secforge-finops/cache.db`
com permissão 600.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

Clock = Callable[[], datetime]

# TTLs da SPEC §6.
TTL_CLOSED_DAYS = timedelta(hours=24)
TTL_CURRENT_DAY = timedelta(hours=1)
TTL_DIMENSIONS = timedelta(days=7)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    key TEXT PRIMARY KEY,
    api TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    payload TEXT NOT NULL
)
"""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def cache_key(api: str, params: Mapping[str, Any], scope: str) -> str:
    canonical = json.dumps(
        {"api": api, "params": params, "scope": scope},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class CacheStore:
    def __init__(self, path: Path, *, clock: Clock = _utcnow) -> None:
        self._path = path
        self._clock = clock
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        new_file = not path.exists()
        self._conn = sqlite3.connect(path)
        if new_file:
            os.chmod(path, 0o600)
        self._conn.execute(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def get(self, key: str) -> Any | None:
        row = self._conn.execute(
            "SELECT expires_at, payload FROM entries WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        expires_at = datetime.fromisoformat(row[0])
        if expires_at <= self._clock():
            return None
        return json.loads(row[1])

    def put(self, key: str, api: str, payload: Any, ttl: timedelta) -> None:
        now = self._clock()
        self._conn.execute(
            "INSERT OR REPLACE INTO entries (key, api, created_at, expires_at, payload) "
            "VALUES (?, ?, ?, ?, ?)",
            (key, api, now.isoformat(), (now + ttl).isoformat(), json.dumps(payload, default=str)),
        )
        self._conn.commit()

    def purge_expired(self) -> int:
        cursor = self._conn.execute(
            "DELETE FROM entries WHERE expires_at <= ?", (self._clock().isoformat(),)
        )
        self._conn.commit()
        return cursor.rowcount
