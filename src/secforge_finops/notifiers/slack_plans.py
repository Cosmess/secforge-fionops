"""Mensagens de plano no Slack, com botões Aprovar/Recusar (SPEC §11, F8). Só formata.

O botão leva `<plan-id>|<plan_hash>`: o listener recusa o clique se o plano mudou
desde a mensagem. Todo texto vindo da AWS passa por `escape`. A mensagem sempre
mostra o comando da CLI, porque os botões só funcionam com o `slack-listen` de pé.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from secforge_finops.analysis.formatting import mask_account
from secforge_finops.models import PlanRecord
from secforge_finops.notifiers.base import NotifyError
from secforge_finops.notifiers.slack import MAX_TEXT, escape
from secforge_finops.remediation.describe import approve_command, summary

ACTION_APPROVE = "finops_approve"
ACTION_REJECT = "finops_reject"
_VALUE = re.compile(r"^(plan-[0-9a-f]{12})\|([0-9a-f]{64})$")


@dataclass(frozen=True)
class Reply:
    """Resposta do listener a um clique: substitui a mensagem ou avisa só quem clicou."""

    text: str
    replace: bool
    blocks: list[dict[str, Any]] = field(default_factory=list)


def check_tokens(bot_token: str, app_token: str) -> None:
    if not bot_token.startswith("xoxb-"):
        msg = "o bot token do Slack precisa começar com xoxb-"
        raise NotifyError(msg)
    if not app_token.startswith("xapp-"):
        msg = "o token de app do Slack (Socket Mode) precisa começar com xapp-"
        raise NotifyError(msg)


def button_value(record: PlanRecord) -> str:
    return f"{record.plan.id}|{record.plan.plan_hash()}"


def parse_value(value: str) -> tuple[str, str] | None:
    match = _VALUE.fullmatch(value)
    return (match.group(1), match.group(2)) if match else None


def _text(text: str) -> dict[str, str]:
    return {"type": "mrkdwn", "text": text[:MAX_TEXT]}


def _details(record: PlanRecord, now: datetime) -> list[dict[str, Any]]:
    data = summary(record, now)
    savings = data["estimated_monthly_savings"]
    account = mask_account(data["account_id"])  # como nos relatórios (SPEC §10)
    fields = [
        _text(f"*Ação*\n{escape(data['action'])}"),
        _text(f"*Recurso*\n`{escape(data['resource_id'])}`"),
        _text(f"*Conta/região*\n{escape(account)} / {escape(data['region'])}"),
        _text(f"*Economia estimada*\n{escape(savings) + '/mês' if savings else '-'}"),
    ]
    steps = "\n".join(f"{n}. {escape(step)}" for n, step in enumerate(data["steps"], start=1))
    return [
        {"type": "header", "text": {"type": "plain_text", "text": f"Plano {record.plan.id}"}},
        {"type": "section", "text": _text(f"*{escape(data['finding_title'])}*")},
        {"type": "section", "fields": fields},
        {
            "type": "section",
            "text": _text(f"*Passos* (cada chamada passa antes por DryRun)\n{steps}"),
        },
        {
            "type": "context",
            "elements": [
                _text(f"Reversibilidade: {escape(data['reversibility'])}"),
                _text(f"Expira em {escape(data['expires_at'])} · status: {escape(data['status'])}"),
            ],
        },
    ]


def plan_blocks(record: PlanRecord, now: datetime) -> list[dict[str, Any]]:
    value = button_value(record)
    resource = escape(record.plan.params.get("resource_id", ""))
    return [
        *_details(record, now),
        {
            "type": "actions",
            "block_id": f"finops_plan_{record.plan.id}",
            "elements": [
                {
                    "type": "button",
                    "action_id": ACTION_APPROVE,
                    "style": "primary",
                    "text": {"type": "plain_text", "text": "Aprovar"},
                    "value": value,
                    "confirm": {
                        "title": {"type": "plain_text", "text": "Aprovar o plano?"},
                        "text": _text(f"Aprovar a ação sobre `{resource}`. Nada roda ainda."),
                        "confirm": {"type": "plain_text", "text": "Aprovar"},
                        "deny": {"type": "plain_text", "text": "Cancelar"},
                    },
                },
                {
                    "type": "button",
                    "action_id": ACTION_REJECT,
                    "style": "danger",
                    "text": {"type": "plain_text", "text": "Recusar"},
                    "value": value,
                },
            ],
        },
        {
            "type": "context",
            "elements": [
                _text(
                    "Os botões só respondem com o `secforge-finops slack-listen` rodando. "
                    f"Pelo terminal: `{approve_command(record.plan.id)}`."
                )
            ],
        },
    ]


def plan_payload(record: PlanRecord, now: datetime, channel: str) -> dict[str, Any]:
    resource = escape(record.plan.params.get("resource_id", ""))
    return {
        "channel": channel,
        "text": f"Plano de remediação pendente para {resource} ({record.plan.id})",
        "blocks": plan_blocks(record, now),
        "unfurl_links": False,
        "unfurl_media": False,
    }


def decided_reply(record: PlanRecord, now: datetime, message: str) -> Reply:
    """Mensagem sem botões, com o resultado da decisão."""
    blocks = [
        *_details(record, now),
        {"type": "section", "text": _text(escape(message))},
    ]
    return Reply(text=message, replace=True, blocks=blocks)
