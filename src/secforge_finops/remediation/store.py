"""Planos em disco: um JSON por plano em `~/.secforge-finops/plans/` (0600).

O arquivo guarda o `ActionPlan`, o achado de origem, o status e a aprovação. Mexer
no plano depois de aprovado muda o `plan_hash`, e o executor aborta.
"""

from __future__ import annotations

import os
import re
import secrets
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from secforge_finops.config import state_dir
from secforge_finops.models import OPEN_STATUSES, PlanRecord, PlanStatus

PLAN_ID_RE = re.compile(r"^plan-[0-9a-f]{12}$")


class PlanStoreError(Exception):
    """Plano inexistente, ID inválido ou arquivo ilegível. Mensagem acionável."""


def new_plan_id() -> str:
    return f"plan-{secrets.token_hex(6)}"


def is_expired(record: PlanRecord, now: datetime) -> bool:
    return record.status in OPEN_STATUSES and now >= record.expires_at


class PlanStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or state_dir() / "plans"

    def _path(self, plan_id: str) -> Path:
        if not PLAN_ID_RE.fullmatch(plan_id):
            msg = f"ID de plano inválido: {plan_id!r} (formato plan-<12 hex>)"
            raise PlanStoreError(msg)
        return self.root / f"{plan_id}.json"

    def save(self, record: PlanRecord) -> Path:
        target = self._path(record.plan.id)
        self.root.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            self.root.chmod(0o700)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(record.model_dump_json(indent=2), encoding="utf-8")
        if os.name == "posix":
            tmp.chmod(0o600)
        tmp.replace(target)
        return target

    def load(self, plan_id: str) -> PlanRecord:
        source = self._path(plan_id)
        if not source.exists():
            msg = f"plano {plan_id} não encontrado; veja `secforge-finops plans`."
            raise PlanStoreError(msg)
        try:
            return PlanRecord.model_validate_json(source.read_text(encoding="utf-8"))
        except (OSError, ValidationError, ValueError) as exc:
            msg = f"plano {plan_id} ilegível ({type(exc).__name__}); gere outro com `plan`."
            raise PlanStoreError(msg) from exc

    def list(self) -> list[PlanRecord]:
        if not self.root.is_dir():
            return []
        records: list[PlanRecord] = []
        for path in sorted(self.root.glob("plan-*.json")):
            try:
                records.append(self.load(path.stem))
            except PlanStoreError:
                continue
        return sorted(records, key=lambda record: record.plan.created_at)

    def open_plan_for(self, finding_id: str, now: datetime) -> PlanRecord | None:
        for record in self.list():
            if (
                record.plan.finding_id == finding_id
                and record.status in OPEN_STATUSES
                and not is_expired(record, now)
            ):
                return record
        return None

    def refresh(self, record: PlanRecord, now: datetime) -> PlanRecord:
        """Marca como expirado o plano aberto cujo prazo passou (e grava)."""
        if is_expired(record, now):
            record = record.model_copy(update={"status": PlanStatus.EXPIRED})
            self.save(record)
        return record
