"""Último inventário de desperdício, salvo em disco para os planos (SPEC §5, regra 3).

O `waste` (e o `run --weekly` e a tool `list_waste`) grava o relatório aqui. O
planner e o guard só aceitam plano de um achado que está neste inventário, e só se
ele for recente (`remediation.findings_max_age_hours`). O executor ainda relê o
estado real do recurso antes de agir.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from secforge_finops.analysis.waste import WasteReport
from secforge_finops.config import state_dir
from secforge_finops.models import Finding


class InventoryError(Exception):
    """Inventário ausente, velho ou ilegível. Mensagem acionável."""


class InventorySnapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    saved_at: AwareDatetime
    report: WasteReport

    def finding(self, finding_id: str) -> Finding | None:
        for finding in (*self.report.findings, *self.report.informative):
            if finding.id == finding_id:
                return finding
        return None


def inventory_path() -> Path:
    return state_dir() / "findings" / "latest.json"


def save_inventory(report: WasteReport, *, now: datetime, path: Path | None = None) -> Path:
    target = path or inventory_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        target.parent.chmod(0o700)
    snapshot = InventorySnapshot(saved_at=now, report=report)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(snapshot.model_dump_json(indent=2), encoding="utf-8")
    if os.name == "posix":
        tmp.chmod(0o600)
    tmp.replace(target)
    return target


def load_inventory(
    *, now: datetime, max_age: timedelta, path: Path | None = None
) -> InventorySnapshot:
    source = path or inventory_path()
    if not source.exists():
        msg = "nenhum inventário salvo: rode `secforge-finops waste` antes de gerar planos."
        raise InventoryError(msg)
    try:
        snapshot = InventorySnapshot.model_validate_json(source.read_text(encoding="utf-8"))
    except (OSError, ValidationError, ValueError) as exc:
        msg = (
            f"inventário em {source} ilegível ({type(exc).__name__}); rode `secforge-finops waste`."
        )
        raise InventoryError(msg) from exc
    age = now - snapshot.saved_at
    if age > max_age or age < timedelta(0):
        hours = int(max_age.total_seconds() // 3600)
        msg = (
            f"o inventário salvo tem mais de {hours} h (remediation.findings_max_age_hours); "
            "rode `secforge-finops waste` de novo."
        )
        raise InventoryError(msg)
    return snapshot
