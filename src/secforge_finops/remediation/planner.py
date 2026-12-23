"""Planner (SPEC §5, regras 3 e 7, e §5.1): achado do inventário → `ActionPlan` pendente.

Determinístico, sem LLM. Para cada achado pedido:

1. o achado precisa estar no inventário salvo pelo `waste` e ser acionável;
2. o tipo precisa ter playbook, e o playbook estar em `remediation.enabled_playbooks`;
3. se já existe plano aberto para o achado, ele é reaproveitado;
4. o estado atual do recurso é lido pela role reader (`state_reader`) e as
   precondições do playbook rodam de novo; qualquer bloqueio impede o plano;
5. o plano guarda a impressão digital do estado; o executor aborta se ela mudar.

Nada aqui fala com a AWS diretamente nem assume a role executor.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from secforge_finops.agents.guards import check_plan
from secforge_finops.audit.log import AuditLog
from secforge_finops.cache.findings import InventorySnapshot
from secforge_finops.collectors.resource_state import ResourceStateError
from secforge_finops.config import FinOpsConfig
from secforge_finops.models import (
    PLAYBOOK_FOR_KIND,
    ActionPlan,
    Finding,
    PlanRecord,
    PlanStatus,
    ResourceKind,
    ResourceState,
)
from secforge_finops.remediation.playbooks import PLAYBOOKS, Settings
from secforge_finops.remediation.store import PlanStore, new_plan_id

StateReader = Callable[[Finding, ResourceKind], ResourceState]
"""Lê o estado atual do recurso do achado com a role reader."""


class PlannerError(Exception):
    """Remediação desligada ou pedido impossível. Mensagem acionável."""


@dataclass
class Proposal:
    finding_id: str
    record: PlanRecord | None = None
    reused: bool = False
    superseded: str | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.record is not None


def settings_for(config: FinOpsConfig, now: datetime) -> Settings:
    return Settings(
        protected_tag_key=config.remediation.protected_tag_key,
        now=now,
        ebs_unattached_min_days=config.waste.ebs_unattached_min_days,
        snapshot_max_age_days=config.waste.snapshot_max_age_days,
    )


def plannable(inventory: InventorySnapshot) -> list[Finding]:
    """Achados acionáveis com playbook, do maior para o menor valor estimado."""
    candidates = [
        finding
        for finding in inventory.report.findings
        if finding.actionable and finding.kind in PLAYBOOK_FOR_KIND
    ]
    return sorted(
        candidates,
        key=lambda f: (
            -(f.estimated_monthly_savings.amount if f.estimated_monthly_savings else 0),
            f.id,
        ),
    )


def _propose_one(
    finding_id: str,
    *,
    config: FinOpsConfig,
    inventory: InventorySnapshot,
    store: PlanStore,
    audit: AuditLog,
    state_reader: StateReader,
    now: datetime,
) -> Proposal:
    proposal = Proposal(finding_id=finding_id)
    finding = inventory.finding(finding_id)
    if finding is None:
        proposal.problems.append(
            f"o achado {finding_id} não está no último inventário; rode `secforge-finops waste`."
        )
        return proposal
    playbook_id = PLAYBOOK_FOR_KIND.get(finding.kind)
    if playbook_id is None:
        proposal.problems.append(f"achados {finding.kind.value} não têm playbook de remediação")
        return proposal
    if not finding.actionable:
        reasons = "; ".join(finding.blockers) or "achado informativo"
        proposal.problems.append(f"o achado não é acionável: {reasons}")
        return proposal
    if playbook_id not in config.remediation.enabled_playbooks:
        proposal.problems.append(
            f"o playbook {playbook_id} está desligado (remediation.enabled_playbooks)"
        )
        return proposal

    existing = store.open_plan_for(finding.id, now)
    playbook = PLAYBOOKS[playbook_id]
    try:
        state = state_reader(finding, playbook.resource_kind)
    except ResourceStateError as exc:
        if existing is not None:  # o executor relê o recurso antes de agir
            proposal.record, proposal.reused = existing, True
            return proposal
        proposal.problems.append(f"não foi possível ler o recurso: {exc}")
        return proposal
    if existing is not None:
        if playbook.fingerprint(state) == existing.plan.params.get("fingerprint"):
            proposal.record, proposal.reused = existing, True
            return proposal
        # O recurso mudou: o plano aberto (inclusive aprovado) não vale mais.
        store.save(existing.model_copy(update={"status": PlanStatus.SUPERSEDED}))
        audit.append(
            "plan_superseded",
            plan_id=existing.plan.id,
            now=now,
            data={"finding_id": finding.id, "previous_status": existing.status.value},
        )
        proposal.superseded = existing.plan.id
    blockers = playbook.preconditions(state, settings_for(config, now))
    if blockers:
        proposal.problems.extend(blockers)
        audit.append(
            "plan_blocked",
            plan_id="-",
            now=now,
            data={"finding_id": finding.id, "blockers": blockers},
        )
        return proposal

    # Os campos opcionais do achado acionável já foram conferidos pelo modelo.
    if finding.account_id is None or finding.region is None or finding.resource_arn is None:
        proposal.problems.append("o achado não tem conta, região ou ARN")
        return proposal
    plan = ActionPlan(
        id=new_plan_id(),
        playbook_id=playbook_id,
        finding_id=finding.id,
        account_id=finding.account_id,
        region=finding.region,
        resource_arn=finding.resource_arn,
        params={
            "resource_id": finding.resource_id or "",
            "fingerprint": playbook.fingerprint(state),
        },
        created_at=now,
    )
    problems = check_plan(plan, finding, enabled_playbooks=config.remediation.enabled_playbooks)
    if problems:
        proposal.problems.extend(problems)
        return proposal
    record = PlanRecord(
        plan=plan,
        finding=finding,
        status=PlanStatus.PENDING,
        expires_at=now + timedelta(hours=config.remediation.approval_ttl_hours),
    )
    store.save(record)
    audit.append(
        "plan_created",
        plan_id=plan.id,
        now=now,
        data={
            "playbook_id": plan.playbook_id,
            "finding_id": finding.id,
            "resource_arn": plan.resource_arn,
            "plan_hash": plan.plan_hash(),
        },
    )
    proposal.record = record
    return proposal


def propose(
    config: FinOpsConfig,
    *,
    inventory: InventorySnapshot,
    store: PlanStore,
    audit: AuditLog,
    state_reader: StateReader,
    now: datetime,
    finding_ids: Sequence[str] | None = None,
) -> list[Proposal]:
    """Gera planos pendentes. Sem `finding_ids`, para todo achado com playbook ligado."""
    if not config.remediation.enabled:
        msg = (
            "remediação desligada: ligue remediation.enabled na configuração "
            "(e crie a role executor; ver docs/remediacao.md)."
        )
        raise PlannerError(msg)
    if finding_ids is None:
        finding_ids = [
            f.id
            for f in plannable(inventory)
            if PLAYBOOK_FOR_KIND[f.kind] in config.remediation.enabled_playbooks
        ]
    return [
        _propose_one(
            finding_id,
            config=config,
            inventory=inventory,
            store=store,
            audit=audit,
            state_reader=state_reader,
            now=now,
        )
        for finding_id in dict.fromkeys(finding_ids)
    ]
