"""Decisão de um clique no Slack (SPEC §5, regra 6, F8). Sem rede: o listener só repassa.

Para aprovar ou recusar pelo Slack:

- o `user_id` precisa estar em `approvers.slack_user_ids` (fora disso, recusado e
  auditado, inclusive para recusar);
- o botão leva o `plan_hash` da mensagem; se o plano mudou, o clique é recusado;
- o plano precisa estar pendente e no prazo (expirado é recusado e auditado).

A aprovação vale como a da CLI (presa ao hash, com TTL). Executar continua sendo
`secforge-finops execute`, a menos que `remediation.execute_on_slack_approval`
esteja ligado e o listener receba um `executor`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from secforge_finops.audit.log import AuditLog
from secforge_finops.config import FinOpsConfig
from secforge_finops.models import Execution, PlanRecord, PlanStatus
from secforge_finops.notifiers.slack_plans import (
    ACTION_APPROVE,
    ACTION_REJECT,
    Reply,
    decided_reply,
    parse_value,
)
from secforge_finops.remediation.approvals import ApprovalError, approve, reject
from secforge_finops.remediation.store import PlanStore, PlanStoreError

ExecuteApproved = Callable[[PlanRecord], tuple[PlanRecord, Execution]]
"""Roda o plano aprovado com --execute (só com `execute_on_slack_approval`)."""

ActionHandler = Callable[[str, str, str], Reply]
"""(action_id, value do botão, user_id) → resposta para o Slack."""


def _refuse(
    audit: AuditLog,
    *,
    event: str,
    plan_id: str,
    user_id: str,
    reason: str,
    now: datetime,
) -> Reply:
    audit.append(
        event,
        plan_id=plan_id,
        now=now,
        data={"approver": f"slack:{user_id}", "channel": "slack", "reason": reason},
    )
    return Reply(text=f":no_entry: {reason}", replace=False)


def make_handler(
    config: FinOpsConfig,
    *,
    store: PlanStore,
    audit: AuditLog,
    clock: Callable[[], datetime],
    execute_approved: ExecuteApproved | None = None,
) -> ActionHandler:
    allowlist = set(config.approvers.slack_user_ids)

    def handle(action_id: str, value: str, user_id: str) -> Reply:
        now = clock()
        event = "rejection_denied" if action_id == ACTION_REJECT else "approval_denied"
        parsed = parse_value(value)
        if action_id not in {ACTION_APPROVE, ACTION_REJECT} or parsed is None:
            return _refuse(
                audit,
                event=event,
                plan_id="-",
                user_id=user_id,
                reason="botão desconhecido ou adulterado",
                now=now,
            )
        plan_id, shown_hash = parsed
        if user_id not in allowlist:
            return _refuse(
                audit,
                event=event,
                plan_id=plan_id,
                user_id=user_id,
                reason="você não está em approvers.slack_user_ids",
                now=now,
            )
        try:
            record = store.load(plan_id)
        except PlanStoreError as exc:
            return _refuse(
                audit, event=event, plan_id=plan_id, user_id=user_id, reason=str(exc), now=now
            )
        if record.plan.plan_hash() != shown_hash:
            return _refuse(
                audit,
                event=event,
                plan_id=plan_id,
                user_id=user_id,
                reason="o plano mudou desde esta mensagem; gere outro",
                now=now,
            )
        try:
            if action_id == ACTION_REJECT:
                record = reject(
                    record,
                    by=f"slack:{user_id}",
                    channel="slack",
                    reason="recusado no Slack",
                    store=store,
                    audit=audit,
                    now=now,
                )
                return decided_reply(record, now, f"Recusado por <@{user_id}>.")
            record = approve(
                record,
                config=config,
                approver=f"slack:{user_id}",
                channel="slack",
                confirmation=record.plan.params.get("resource_id", ""),
                store=store,
                audit=audit,
                now=now,
            )
        except ApprovalError as exc:
            # approve() já auditou a recusa; reject() de plano fechado também chega aqui.
            if action_id == ACTION_REJECT:
                audit.append(
                    "rejection_denied",
                    plan_id=plan_id,
                    now=now,
                    data={"approver": f"slack:{user_id}", "channel": "slack", "reason": str(exc)},
                )
            return Reply(text=f":no_entry: {exc}", replace=False)

        approval = record.approval
        expires = approval.expires_at.isoformat() if approval else "?"
        message = f"Aprovado por <@{user_id}>, válido até {expires}."
        if execute_approved is None or not config.remediation.execute_on_slack_approval:
            message += f" Para executar: `secforge-finops execute {plan_id} --execute`."
            return decided_reply(record, now, message)
        record, execution = execute_approved(record)
        message += f" Execução: {execution.status}. {execution.message}"
        if record.status is not PlanStatus.EXECUTED:
            message += " Nada mais roda sem um plano novo."
        return decided_reply(record, clock(), message)

    return handle
