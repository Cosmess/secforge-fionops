"""Texto e resumo de um plano para a CLI e o MCP. Puro: só formata o que está salvo."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from secforge_finops.analysis.formatting import format_money, format_utc
from secforge_finops.models import PlanRecord
from secforge_finops.remediation.playbooks import PLAYBOOKS
from secforge_finops.remediation.store import is_expired


def approve_command(plan_id: str) -> str:
    return f"secforge-finops approve {plan_id}"


def summary(record: PlanRecord, now: datetime) -> dict[str, Any]:
    plan = record.plan
    playbook = PLAYBOOKS[plan.playbook_id]
    savings = record.finding.estimated_monthly_savings
    status = "expirado" if is_expired(record, now) else record.status.value
    data: dict[str, Any] = {
        "plan_id": plan.id,
        "status": status,
        "playbook_id": plan.playbook_id,
        "action": playbook.title,
        "finding_id": plan.finding_id,
        "finding_title": record.finding.title,
        "resource_id": plan.params.get("resource_id", ""),
        "resource_arn": plan.resource_arn,
        "account_id": plan.account_id,
        "region": plan.region,
        "estimated_monthly_savings": format_money(savings) if savings else None,
        "reversibility": playbook.reversibility,
        "steps": [step.description for step in playbook.steps(plan)],
        "plan_hash": plan.plan_hash(),
        "created_at": plan.created_at.isoformat(),
        "expires_at": record.expires_at.isoformat(),
        "expires": format_utc(record.expires_at),
        "approved_by": record.approval.approver if record.approval else None,
        "rejected_by": record.rejection.by if record.rejection else None,
        "last_execution": (
            {
                "status": record.executions[-1].status,
                "at": record.executions[-1].at.isoformat(),
                "message": record.executions[-1].message,
            }
            if record.executions
            else None
        ),
    }
    if status == "pendente":
        data["next_step"] = (
            f"O operador aprova no terminal com `{approve_command(plan.id)}` "
            "(confirmação digitando o ID do recurso)."
        )
    return data


def describe(record: PlanRecord, now: datetime) -> str:
    data = summary(record, now)
    lines = [
        f"## Plano {data['plan_id']} ({data['status']})",
        "",
        f"- Ação: {data['action']} (`{data['playbook_id']}`)",
        f"- Recurso: `{data['resource_id']}` em {data['account_id']}/{data['region']}",
        f"- ARN: `{data['resource_arn']}`",
        f"- Achado: {data['finding_title']} (`{data['finding_id']}`)",
    ]
    if data["estimated_monthly_savings"]:
        lines.append(f"- Economia estimada: {data['estimated_monthly_savings']}/mês")
    lines += [
        f"- Reversibilidade: {data['reversibility']}",
        f"- Expira em: {data['expires']}",
        f"- plan_hash: `{data['plan_hash']}`",
    ]
    if data["approved_by"]:
        lines.append(f"- Aprovado por: {data['approved_by']}")
    if data["rejected_by"]:
        lines.append(f"- Recusado por: {data['rejected_by']}")
    lines += ["", "Passos (cada chamada passa antes por DryRun):"]
    lines += [f"{index}. {step}" for index, step in enumerate(data["steps"], start=1)]
    if data["last_execution"]:
        last = data["last_execution"]
        lines += ["", f"Última execução: {last['status']} em {last['at']}: {last['message']}"]
    if "next_step" in data:
        lines += ["", data["next_step"]]
    return "\n".join(lines) + "\n"
