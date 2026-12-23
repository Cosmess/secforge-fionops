"""Aprovação e recusa de planos (SPEC §5, regras 5 e 6).

A aprovação fica presa ao `plan_hash` e vale por `remediation.approval_ttl_hours`.
Na CLI, quem aprova digita o ID do recurso (confirmação interativa); no Slack (F8),
só `user_id`s de `approvers.slack_user_ids`. MCP e modo Claude Code não chegam aqui.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from secforge_finops.audit.log import AuditLog
from secforge_finops.config import FinOpsConfig
from secforge_finops.models import OPEN_STATUSES, Approval, PlanRecord, PlanStatus, Rejection
from secforge_finops.remediation.store import PlanStore, is_expired

Channel = Literal["cli", "slack"]


class ApprovalError(Exception):
    """Plano em estado que não aceita a decisão, ou aprovador recusado."""


def approver_allowed(config: FinOpsConfig, approver: str, channel: Channel) -> bool:
    if channel == "cli":
        return approver.startswith("cli:")
    return approver.removeprefix("slack:") in config.approvers.slack_user_ids


def _open_or_fail(
    record: PlanRecord, store: PlanStore, now: datetime, *, allowed: frozenset[PlanStatus]
) -> PlanRecord:
    if is_expired(record, now):
        store.refresh(record, now)
        msg = f"o plano {record.plan.id} expirou; gere outro com `secforge-finops plan`."
        raise ApprovalError(msg)
    if record.status not in allowed:
        states = " ou ".join(sorted(status.value for status in allowed))
        msg = f"o plano {record.plan.id} está {record.status.value}; precisa estar {states}."
        raise ApprovalError(msg)
    return record


def approve(
    record: PlanRecord,
    *,
    config: FinOpsConfig,
    approver: str,
    channel: Channel,
    confirmation: str,
    store: PlanStore,
    audit: AuditLog,
    now: datetime,
) -> PlanRecord:
    plan = record.plan
    try:
        record = _open_or_fail(record, store, now, allowed=frozenset({PlanStatus.PENDING}))
    except ApprovalError as exc:
        audit.append(
            "approval_denied",
            plan_id=plan.id,
            now=now,
            data={"approver": approver, "channel": channel, "reason": str(exc)},
        )
        raise
    if not approver_allowed(config, approver, channel):
        audit.append(
            "approval_denied",
            plan_id=plan.id,
            now=now,
            data={"approver": approver, "channel": channel, "reason": "fora da allowlist"},
        )
        msg = f"aprovador {approver} não está autorizado no canal {channel}"
        raise ApprovalError(msg)
    if confirmation.strip() != plan.params.get("resource_id"):
        audit.append(
            "approval_denied",
            plan_id=plan.id,
            now=now,
            data={"approver": approver, "channel": channel, "reason": "confirmação errada"},
        )
        msg = "a confirmação não confere com o ID do recurso; nada foi aprovado."
        raise ApprovalError(msg)
    approval = Approval.for_plan(
        plan,
        approver=approver,
        channel=channel,
        approved_at=now,
        ttl=timedelta(hours=config.remediation.approval_ttl_hours),
    )
    updated = record.model_copy(
        update={
            "status": PlanStatus.APPROVED,
            "approval": approval,
            "expires_at": approval.expires_at,
        }
    )
    store.save(updated)
    audit.append(
        "plan_approved",
        plan_id=plan.id,
        now=now,
        data={
            "approver": approver,
            "channel": channel,
            "plan_hash": approval.plan_hash,
            "expires_at": approval.expires_at.isoformat(),
        },
    )
    return updated


def reject(
    record: PlanRecord,
    *,
    by: str,
    channel: Channel,
    reason: str,
    store: PlanStore,
    audit: AuditLog,
    now: datetime,
) -> PlanRecord:
    # Recusar um plano já aprovado revoga a aprovação antes da execução.
    record = _open_or_fail(record, store, now, allowed=OPEN_STATUSES)
    rejection = Rejection(by=by, channel=channel, reason=reason[:500], at=now)
    updated = record.model_copy(update={"status": PlanStatus.REJECTED, "rejection": rejection})
    store.save(updated)
    audit.append(
        "plan_rejected",
        plan_id=record.plan.id,
        now=now,
        data={"by": by, "channel": channel, "reason": rejection.reason},
    )
    return updated
