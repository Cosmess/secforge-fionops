"""Consolidação dos achados de desperdício. Funções puras.

- Um recurso aparece uma vez: se um scanner próprio e uma recomendação da AWS
  apontam o mesmo ARN, fica o achado do scanner (que tem os bloqueios) e a
  recomendação vira detalhe. Assim a economia total não conta o mesmo recurso
  duas vezes.
- Achados com economia estimada abaixo do mínimo saem da lista; os que não têm
  estimativa (EC2 ocioso sem preço) ficam, porque não há como compará-los.
- Achados informativos (opt-in ausente, conta inacessível, scanner com falha)
  ficam separados e não entram na soma.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal

from pydantic import AwareDatetime, BaseModel, ConfigDict

from secforge_finops.analysis.money import total
from secforge_finops.models import Finding, FindingKind, Money

INFORMATIVE_KINDS = frozenset(
    {FindingKind.OPT_IN_MISSING, FindingKind.ACCOUNT_UNREACHABLE, FindingKind.SCAN_FAILED}
)
FAILURE_KINDS = frozenset({FindingKind.ACCOUNT_UNREACHABLE, FindingKind.SCAN_FAILED})
SOURCE_PRIORITY = {"scanner": 0, "compute_optimizer": 1, "cost_optimization_hub": 2, "system": 3}


class WasteReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    generated_at: AwareDatetime
    timezone: str
    min_savings: Money
    findings: tuple[Finding, ...]
    informative: tuple[Finding, ...]
    below_minimum: int
    duplicates_merged: int
    total_savings: Money
    actionable_savings: Money
    actionable_count: int
    counts_by_kind: dict[str, int]
    scanned: tuple[str, ...]
    partial: bool
    warnings: tuple[str, ...] = ()
    paid_calls: dict[str, dict[str, int]] = {}


def _dedupe_key(finding: Finding) -> str:
    return finding.resource_arn or f"{finding.account_id}|{finding.region}|{finding.resource_id}"


def _merge(group: list[Finding]) -> Finding:
    group.sort(key=lambda f: SOURCE_PRIORITY.get(f.source, 9))
    primary, others = group[0], group[1:]
    if not others:
        return primary
    details = dict(primary.details)
    details["tambem_recomendado_por"] = ", ".join(sorted({f.source for f in others}))
    savings = primary.estimated_monthly_savings
    if savings is None:
        candidates = [f.estimated_monthly_savings for f in others if f.estimated_monthly_savings]
        savings = max(candidates, key=lambda m: m.amount) if candidates else None
    return primary.model_copy(update={"details": details, "estimated_monthly_savings": savings})


def _sort_key(finding: Finding) -> tuple[int, Decimal, str]:
    savings = finding.estimated_monthly_savings
    return (
        0 if savings is not None else 1,
        -(savings.amount if savings else Decimal(0)),
        finding.title,
    )


def consolidate(
    findings: Iterable[Finding],
    *,
    min_savings: Money,
    generated_at: datetime,
    timezone: str,
    scanned: Iterable[str],
    warnings: Iterable[str] = (),
    paid_calls: dict[str, dict[str, int]] | None = None,
) -> WasteReport:
    informative: list[Finding] = []
    groups: dict[str, list[Finding]] = {}
    for finding in findings:
        if finding.kind in INFORMATIVE_KINDS:
            informative.append(finding)
        else:
            groups.setdefault(_dedupe_key(finding), []).append(finding)

    merged = [_merge(group) for group in groups.values()]
    duplicates = sum(len(group) - 1 for group in groups.values())
    kept = [
        f
        for f in merged
        if f.estimated_monthly_savings is None or not f.estimated_monthly_savings < min_savings
    ]
    kept.sort(key=_sort_key)

    with_savings = [f.estimated_monthly_savings for f in kept if f.estimated_monthly_savings]
    actionable = [f for f in kept if f.actionable]
    return WasteReport(
        generated_at=generated_at,
        timezone=timezone,
        min_savings=min_savings,
        findings=tuple(kept),
        informative=tuple(sorted(informative, key=lambda f: (f.kind.value, f.title))),
        below_minimum=len(merged) - len(kept),
        duplicates_merged=duplicates,
        total_savings=total(with_savings),
        actionable_savings=total(
            f.estimated_monthly_savings for f in actionable if f.estimated_monthly_savings
        ),
        actionable_count=len(actionable),
        counts_by_kind=dict(Counter(f.kind.value for f in kept)),
        scanned=tuple(sorted(set(scanned))),
        partial=any(f.kind in FAILURE_KINDS for f in informative),
        warnings=tuple(warnings),
        paid_calls=paid_calls or {},
    )
