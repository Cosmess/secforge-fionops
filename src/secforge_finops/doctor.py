"""`secforge-finops doctor`: diagnóstico da instalação, sem alterar nada (SPEC §16).

Junta as checagens locais (configuração, chave do LLM, segredos dos canais) com
as sondas de `collectors/diagnostics.py`. Explica como ativar o que falta; nunca
ativa opt-in, nunca cria monitor nem role.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import datetime

from secforge_finops.aws.budget import CallBudget
from secforge_finops.aws.session import AwsSessions
from secforge_finops.collectors import diagnostics
from secforge_finops.collectors.cost_explorer import CostExplorerCollector
from secforge_finops.collectors.diagnostics import Check
from secforge_finops.config import FinOpsConfig

MARKS = {"ok": "[ok]    ", "aviso": "[aviso] ", "falha": "[falha] ", "pulado": "[pulado]"}


def local_checks(config: FinOpsConfig, environ: Mapping[str, str]) -> list[Check]:
    checks = []
    key_env = config.llm.api_key_env
    checks.append(
        Check("LLM", "ok", f"{key_env} definida")
        if environ.get(key_env)
        else Check(
            "LLM",
            "pulado",
            f"{key_env} não definida: tudo funciona, só sem explicações e resumos",
            f"Opcional: exporte {key_env} (o código lê só essa variável).",
        )
    )
    notifications = config.notifications
    wanted: list[tuple[str, list[str]]] = []
    if notifications.slack.enabled:
        wanted.append(("Slack", [notifications.slack.bot_token_env]))
    if notifications.teams.enabled:
        wanted.append(("Teams", [notifications.teams.webhook_url_env]))
    email = notifications.email
    if email.enabled:
        names = [email.smtp_host_env]
        if environ.get(email.smtp_username_env):
            names.append(email.smtp_password_env)
        wanted.append(("E-mail", names))
    if not wanted:
        checks.append(Check("Canais", "pulado", "nenhum canal externo habilitado"))
    for channel, names in wanted:
        missing = [name for name in names if not environ.get(name)]
        checks.append(
            Check(f"Canal {channel}", "falha", f"variável ausente: {', '.join(missing)}")
            if missing
            else Check(f"Canal {channel}", "ok", "variáveis definidas")
        )
    return checks


def aws_checks(
    config: FinOpsConfig,
    sessions: AwsSessions,
    collector_factory: Callable[[], CostExplorerCollector],
    budget: CallBudget,
    *,
    clock: Callable[[], datetime],
) -> list[Check]:
    first = diagnostics.credentials(sessions)
    if first.status == "falha":
        return [first]
    today = clock().date()
    collector = collector_factory()
    checks = [
        first,
        diagnostics.regions(sessions, config.aws.regions),
        diagnostics.cost_explorer(collector, today),
        diagnostics.monitors(collector, today),
        diagnostics.cost_tags(collector, today, config.report.cost_allocation_tags),
        *diagnostics.opt_ins(diagnostics.context(config, sessions, budget, clock)),
        diagnostics.permissions(sessions, config.aws.regions[0]),
        diagnostics.accounts(config, sessions),
        diagnostics.protection_key(config, sessions),
    ]
    return checks


def render(checks: list[Check]) -> str:
    lines = []
    for check in checks:
        lines.append(f"{MARKS[check.status]} {check.name}: {check.detail}")
        if check.how and check.status in {"aviso", "falha", "pulado"}:
            lines.append(f"           como resolver: {check.how}")
    failures = sum(check.status == "falha" for check in checks)
    warnings = sum(check.status == "aviso" for check in checks)
    lines += ["", f"{failures} falha(s), {warnings} aviso(s). Nada foi alterado na conta."]
    return "\n".join(lines) + "\n"


def render_json(checks: list[Check]) -> str:
    return json.dumps([asdict(check) for check in checks], ensure_ascii=False, indent=2) + "\n"
