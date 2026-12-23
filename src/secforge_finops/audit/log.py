"""Auditoria append-only em JSONL com hash encadeado (SPEC §5, regra 10).

Cada linha guarda `prev` (o hash da linha anterior) e `hash` (SHA-256 do JSON
canônico da própria linha sem o campo `hash`). `verify()` refaz a corrente e aponta
a primeira linha adulterada. Detecta adulteração acidental, não protege contra quem
tem acesso à máquina. Nunca entram segredos: só IDs, ARNs, status e mensagens.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from secforge_finops.config import state_dir

GENESIS = "0" * 64


def audit_path() -> Path:
    return state_dir() / "audit" / "audit.jsonl"


def _digest(entry: Mapping[str, Any]) -> str:
    raw = json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Verification:
    ok: bool
    entries: int
    message: str


@contextlib.contextmanager
def _locked(handle: TextIO) -> Iterator[None]:
    if os.name != "posix":  # pragma: no cover - sem flock fora de POSIX
        yield
        return
    import fcntl  # noqa: PLC0415 - só existe em POSIX

    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    try:
        yield
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class AuditLog:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or audit_path()

    def append(
        self, event: str, *, plan_id: str, now: datetime, data: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            self.path.parent.chmod(0o700)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "r+", encoding="utf-8") as handle, _locked(handle):
            handle.seek(0)
            seq, prev = 0, GENESIS
            for line in handle:
                if line.strip():
                    last = json.loads(line)
                    seq, prev = int(last["seq"]), str(last["hash"])
            entry: dict[str, Any] = {
                "seq": seq + 1,
                "ts": now.astimezone(UTC).isoformat(),
                "event": event,
                "plan_id": plan_id,
                "data": dict(data or {}),
                "prev": prev,
            }
            entry["hash"] = _digest(entry)
            handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return entry

    def entries(self, plan_id: str | None = None) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows = [
            json.loads(line)
            for line in self.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        return [row for row in rows if plan_id is None or row.get("plan_id") == plan_id]

    def verify(self) -> Verification:
        if not self.path.exists():
            return Verification(ok=True, entries=0, message="auditoria vazia")
        prev, count = GENESIS, 0
        for number, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
                stored = entry.pop("hash")
            except (ValueError, KeyError, AttributeError):
                return Verification(False, count, f"linha {number}: JSON inválido")
            if entry.get("prev") != prev:
                return Verification(False, count, f"linha {number}: corrente quebrada (prev)")
            if entry.get("seq") != count + 1:
                return Verification(False, count, f"linha {number}: sequência fora de ordem")
            if _digest(entry) != stored:
                return Verification(False, count, f"linha {number}: hash não confere")
            prev, count = stored, count + 1
        return Verification(ok=True, entries=count, message=f"{count} entradas íntegras")
