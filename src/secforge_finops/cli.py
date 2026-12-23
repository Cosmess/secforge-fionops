"""CLI `secforge-finops` (SPEC §9).

Códigos de saída estáveis (`secforge_finops.models.ExitCode`):

- 0: ok, nada acima do limite
- 1: erro de execução (AWS, configuração, rede)
- 2: erro de uso (gerado pelo Typer)
- 3: concluiu com anomalia ou finding acima do limite
- 4: concluiu parcialmente (algum collector, conta ou canal falhou)

Os comandos de cada fase entram aqui à medida que são entregues; ver ROADMAP.md.
"""

from __future__ import annotations

import getpass
import json
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from secforge_finops import __version__
from secforge_finops.agents.llm import LLMProvider, provider_from_config
from secforge_finops.analysis.formatting import format_utc
from secforge_finops.analysis.periods import PeriodError
from secforge_finops.analysis.run import PartFailure, RunKind, RunReport
from secforge_finops.audit.log import AuditLog
from secforge_finops.aws.budget import BudgetExceededError, CallBudget, PaidApi
from secforge_finops.aws.session import BILLING_REGION, AwsSessionError, AwsSessions
from secforge_finops.cache.findings import InventoryError, load_inventory
from secforge_finops.cache.store import CacheStore
from secforge_finops.claude_mode import ClaudeModeError, run_installer
from secforge_finops.collectors.cost_explorer import CostExplorerCollector, CostExplorerError
from secforge_finops.collectors.resource_state import finding_state_reader
from secforge_finops.config import (
    ConfigError,
    FinOpsConfig,
    load_config,
    resolve_config_path,
    state_dir,
)
from secforge_finops.models import Execution, ExitCode, PlanRecord
from secforge_finops.notifiers.base import NotifyError, deliver
from secforge_finops.notifiers.channels import build_channels
from secforge_finops.notifiers.digest import (
    Digest,
    anomaly_digest,
    cost_digest,
    run_digest,
    waste_digest,
)
from secforge_finops.notifiers.email import SmtpFactory, connect
from secforge_finops.notifiers.http import Transport, https_post
from secforge_finops.notifiers.slack import SlackNotifier
from secforge_finops.notifiers.slack_plans import check_tokens, plan_payload
from secforge_finops.pipeline import (
    ReportError,
    anomaly_report,
    cost_report,
    run_pipeline,
    waste_report,
)
from secforge_finops.remediation.approvals import ApprovalError
from secforge_finops.remediation.approvals import approve as approve_plan
from secforge_finops.remediation.approvals import reject as reject_plan
from secforge_finops.remediation.describe import describe
from secforge_finops.remediation.describe import summary as plan_summary
from secforge_finops.remediation.executor import Executor, Outcome
from secforge_finops.remediation.planner import PlannerError, Proposal, propose
from secforge_finops.remediation.slack_approval import ActionHandler, make_handler
from secforge_finops.remediation.store import PlanStore, PlanStoreError
from secforge_finops.render import (
    render_anomalies_json,
    render_anomalies_markdown,
    render_json,
    render_markdown,
    render_waste_json,
    render_waste_markdown,
)

ConfigOption = Annotated[
    Path | None,
    typer.Option(
        "--config",
        "-c",
        help=(
            "Arquivo de configuração. Padrão: $SECFORGE_FINOPS_CONFIG "
            "ou ~/.secforge-finops/finops.yaml."
        ),
        dir_okay=False,
    ),
]


class ReportPeriod(StrEnum):
    MTD = "mtd"
    LAST_MONTH = "last-month"
    LAST_7D = "7d"


class OutputFormat(StrEnum):
    MD = "md"
    JSON = "json"


def _utcnow() -> datetime:
    return datetime.now(UTC)


# Pontos de injeção para testes (sem AWS real).
clock: Callable[[], datetime] = _utcnow


def _default_sessions(config: FinOpsConfig) -> AwsSessions:
    return AwsSessions(config.aws)


sessions_factory: Callable[[FinOpsConfig], AwsSessions] = _default_sessions


def _default_llm(config: FinOpsConfig) -> LLMProvider | None:
    return provider_from_config(config.llm)


llm_factory: Callable[[FinOpsConfig], LLMProvider | None] = _default_llm
notify_transport: Transport = https_post
smtp_factory: SmtpFactory = connect


def _environ() -> Mapping[str, str]:
    return os.environ


environ_factory: Callable[[], Mapping[str, str]] = _environ


def _stdin_is_tty() -> bool:
    return sys.stdin.isatty()


stdin_is_tty: Callable[[], bool] = _stdin_is_tty


def _default_slack_runner(bot_token: str, app_token: str, handler: ActionHandler) -> None:
    from secforge_finops.notifiers.slack_listener import build_app  # noqa: PLC0415 - Bolt só aqui
    from secforge_finops.notifiers.slack_listener import run as run_listener  # noqa: PLC0415

    run_listener(build_app(bot_token=bot_token, handler=handler), app_token)


slack_runner: Callable[[str, str, ActionHandler], None] = _default_slack_runner
prompt_input: Callable[[str], str] = input
waiter_delay = 15
# Ponto de injeção do `install-claude` (os testes trocam por um falso).
claude_installer: Callable[[list[str]], int] = run_installer

NotifyOption = Annotated[
    bool,
    typer.Option(
        "--notify",
        help="Envia o resumo aos canais habilitados em notifications (Slack, Teams, e-mail).",
    ),
]

app = typer.Typer(
    name="secforge-finops",
    help="Agente de FinOps para AWS: custos, anomalias, desperdício e remediação aprovada.",
    no_args_is_help=True,
    add_completion=False,
)
config_app = typer.Typer(help="Configuração (finops.yaml).", no_args_is_help=True)
app.add_typer(config_app, name="config")
audit_app = typer.Typer(help="Auditoria das remediações (JSONL encadeado).", no_args_is_help=True)
app.add_typer(audit_app, name="audit")


@app.command()
def version() -> None:
    """Mostra a versão instalada."""
    typer.echo(f"secforge-finops {__version__}")


@config_app.command("validate")
def config_validate(
    path: Annotated[
        Path | None,
        typer.Option(
            "--path",
            "-p",
            help=(
                "Arquivo a validar. Padrão: $SECFORGE_FINOPS_CONFIG "
                "ou ~/.secforge-finops/finops.yaml."
            ),
            dir_okay=False,
        ),
    ] = None,
) -> None:
    """Valida o arquivo de configuração sem acessar a AWS."""
    resolved = resolve_config_path(path)
    try:
        config = load_config(resolved)
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(ExitCode.ERROR) from exc

    accounts = config.aws.accounts
    accounts_text = accounts if isinstance(accounts, str) else (len(accounts) or "conta atual")
    typer.echo(f"{resolved}: configuração válida")
    typer.echo(f"  regiões: {', '.join(config.aws.regions)}")
    typer.echo(f"  contas: {accounts_text}")
    typer.echo(f"  remediação: {'ligada' if config.remediation.enabled else 'desligada'}")


@config_app.command("guard")
def config_guard(
    path: Annotated[
        Path | None,
        typer.Option("--path", "-p", help="Arquivo de configuração.", dir_okay=False),
    ] = None,
) -> None:
    """Imprime o guard.json do finops-guard: profiles e regiões da configuração.

    O hook do modo Claude Code não importa o pacote; o instalador grava esta saída
    em ~/.secforge-finops/guard.json. Comando `aws` fora disso vira pergunta.
    """
    resolved = resolve_config_path(path)
    try:
        config = load_config(resolved)
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(ExitCode.ERROR) from exc
    regions = sorted({*config.aws.regions, BILLING_REGION})
    profiles = [config.aws.profile] if config.aws.profile else []
    typer.echo(json.dumps({"profiles": profiles, "regions": regions}, indent=2))


@app.command("install-claude")
def install_claude(
    claude_dir: Annotated[
        Path | None,
        typer.Option(
            "--claude-dir",
            help="Padrão ~/.claude (vale para todos os projetos); <projeto>/.claude limita.",
            file_okay=False,
        ),
    ] = None,
    no_mcp: Annotated[bool, typer.Option("--no-mcp", help="Não registra o MCP.")] = False,
    uninstall: Annotated[
        bool, typer.Option("--uninstall", help="Remove o modo Claude Code (com backup).")
    ] = False,
) -> None:
    """Instala o modo Claude Code: agente, comandos, skill, hook finops-guard e MCP.

    Mesmo instalador do `./install-claude.sh` do repositório, que vem dentro do
    pacote: não precisa de clone. Idempotente; faz backup do que muda.
    """
    args: list[str] = []
    if claude_dir is not None:
        args += ["--claude-dir", str(claude_dir.expanduser())]
    if no_mcp:
        args.append("--no-mcp")
    if uninstall:
        args.append("--uninstall")
    try:
        code = claude_installer(args)
    except ClaudeModeError as exc:
        typer.echo(f"erro: {exc}", err=True)
        raise typer.Exit(ExitCode.ERROR) from exc
    if code != 0:
        raise typer.Exit(code)


def _budget(config: FinOpsConfig) -> CallBudget:
    return CallBudget(
        limits={
            PaidApi.COST_EXPLORER: config.aws.ce_max_calls_per_run,
            PaidApi.CLOUDWATCH_METRICS: config.aws.cloudwatch_max_metrics_per_run,
        }
    )


def _notify(config: FinOpsConfig, digest: Digest, *, console: bool = False) -> bool:
    """Entrega o resumo; devolve False se algum canal falhou (saída 4)."""
    channels = build_channels(
        config.notifications,
        environ_factory(),
        console=sys.stdout if console else None,
        transport=notify_transport,
        smtp_factory=smtp_factory,
    )
    if not channels.external:
        typer.echo(
            "aviso: nenhum canal habilitado em notifications (slack, teams, email)", err=True
        )
    results = [*channels.unavailable, *deliver(digest, channels.notifiers)]
    for result in results:
        if result.channel == "console" and result.ok:
            continue
        state = "enviado" if result.ok else f"falhou: {result.message}"
        typer.echo(f"notificação {result.channel}: {state}", err=True)
    return all(result.ok for result in results)


def _load(path: Path | None) -> FinOpsConfig:
    try:
        return load_config(path)
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(ExitCode.ERROR) from exc


@app.command()
def report(
    period: Annotated[
        ReportPeriod, typer.Option("--period", help="Janela do relatório.")
    ] = ReportPeriod.MTD,
    by: Annotated[
        str, typer.Option("--by", help="service, account, region ou tag:<chave>.")
    ] = "service",
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="Formato de saída.")
    ] = OutputFormat.MD,
    notify: NotifyOption = False,
    config_path: ConfigOption = None,
) -> None:
    """Relatório de custos: total, comparação com o período anterior e previsão.

    Com --notify, sai com 4 se algum canal falhar.
    """
    config = _load(config_path)
    budget = _budget(config)
    cache = CacheStore(state_dir() / "cache.db", clock=clock)
    try:
        sessions = sessions_factory(config)
        collector = CostExplorerCollector(
            sessions.cost_explorer(),
            cache=cache,
            budget=budget,
            clock=clock,
            scope=sessions.caller_account(),
        )
        data = cost_report(
            config, collector, budget, clock=clock, period_name=period.value, group_by=by
        )
    except (
        AwsSessionError,
        BudgetExceededError,
        CostExplorerError,
        PeriodError,
        ReportError,
    ) as exc:
        typer.echo(f"erro: {exc}", err=True)
        typer.echo(budget.summary(), err=True)
        raise typer.Exit(ExitCode.ERROR) from exc
    finally:
        cache.close()

    rendered = render_json(data) if output_format is OutputFormat.JSON else render_markdown(data)
    typer.echo(rendered, nl=False)
    typer.echo(budget.summary(), err=True)
    if notify and not _notify(config, cost_digest(data, max_items=config.notifications.max_items)):
        raise typer.Exit(ExitCode.PARTIAL)


@app.command()
def waste(
    min_savings: Annotated[
        Decimal | None,
        typer.Option(
            "--min-savings",
            help="Economia mínima por achado, em USD/mês. Padrão: waste.min_savings_usd.",
            min=0,
        ),
    ] = None,
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="Formato de saída.")
    ] = OutputFormat.MD,
    notify: NotifyOption = False,
    config_path: ConfigOption = None,
) -> None:
    """Desperdício: recursos parados e recomendações da AWS, sem alterar nada.

    Sai com 3 se houver achados acima do mínimo e com 4 se a varredura for parcial ou
    um canal de --notify falhar.
    """
    config = _load(config_path)
    budget = _budget(config)
    try:
        sessions = sessions_factory(config)
        data = waste_report(config, sessions, budget, clock=clock, min_savings=min_savings)
    except (AwsSessionError, BudgetExceededError) as exc:
        typer.echo(f"erro: {exc}", err=True)
        typer.echo(budget.summary(), err=True)
        raise typer.Exit(ExitCode.ERROR) from exc

    rendered = (
        render_waste_json(data)
        if output_format is OutputFormat.JSON
        else render_waste_markdown(data)
    )
    typer.echo(rendered, nl=False)
    typer.echo(budget.summary(), err=True)
    delivered = not notify or _notify(
        config, waste_digest(data, max_items=config.notifications.max_items)
    )
    if data.partial or not delivered:
        raise typer.Exit(ExitCode.PARTIAL)
    if data.findings:
        raise typer.Exit(ExitCode.THRESHOLD_EXCEEDED)


@app.command()
def anomalies(
    days: Annotated[
        int | None,
        typer.Option(
            "--days",
            help="Dias de histórico (AWS e referência da baseline). Padrão: lookback_days.",
            min=7,
            max=365,
        ),
    ] = None,
    explain_flag: Annotated[
        bool,
        typer.Option(
            "--explain",
            help="Explica as maiores anomalias com o LLM (exige a chave em llm.api_key_env).",
        ),
    ] = False,
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="Formato de saída.")
    ] = OutputFormat.MD,
    notify: NotifyOption = False,
    config_path: ConfigOption = None,
) -> None:
    """Anomalias de custo: Cost Anomaly Detection e baseline própria, sem alterar nada.

    Sai com 3 se houver anomalia acima dos mínimos e com 4 se o relatório for parcial
    ou um canal de --notify falhar.
    """
    config = _load(config_path)
    budget = _budget(config)
    cache = CacheStore(state_dir() / "cache.db", clock=clock)
    try:
        sessions = sessions_factory(config)
        collector = CostExplorerCollector(
            sessions.cost_explorer(),
            cache=cache,
            budget=budget,
            clock=clock,
            scope=sessions.caller_account(),
        )
        data = anomaly_report(
            config,
            sessions,
            collector,
            budget,
            clock=clock,
            days=days,
            explain_with=llm_factory(config) if explain_flag else None,
            explain_requested=explain_flag,
        )
    except (AwsSessionError, BudgetExceededError, CostExplorerError) as exc:
        typer.echo(f"erro: {exc}", err=True)
        typer.echo(budget.summary(), err=True)
        raise typer.Exit(ExitCode.ERROR) from exc
    finally:
        cache.close()

    rendered = (
        render_anomalies_json(data)
        if output_format is OutputFormat.JSON
        else render_anomalies_markdown(data)
    )
    typer.echo(rendered, nl=False)
    typer.echo(budget.summary(), err=True)
    _llm_summary(data.llm)
    delivered = not notify or _notify(
        config, anomaly_digest(data, max_items=config.notifications.max_items)
    )
    if data.partial or not delivered:
        raise typer.Exit(ExitCode.PARTIAL)
    if data.anomalies:
        raise typer.Exit(ExitCode.THRESHOLD_EXCEEDED)


def _llm_summary(usage: Mapping[str, object] | None) -> None:
    if usage:
        typer.echo(
            f"LLM nesta execução: {usage['calls']} chamada(s), "
            f"{usage['input_tokens']} tokens de entrada e "
            f"{usage['output_tokens']} de saída",
            err=True,
        )


def _run_markdown(data: RunReport) -> str:
    parts = []
    if data.costs is not None:
        parts.append(render_markdown(data.costs))
    if data.anomalies is not None:
        parts.append(render_anomalies_markdown(data.anomalies))
    if data.waste is not None:
        parts.append(render_waste_markdown(data.waste))
    return "\n---\n\n".join(parts)


@app.command()
def run(
    daily: Annotated[
        bool, typer.Option("--daily", help="Custo do mês até ontem e anomalias.")
    ] = False,
    weekly: Annotated[
        bool,
        typer.Option("--weekly", help="Últimos 7 dias, anomalias e varredura de desperdício."),
    ] = False,
    explain_flag: Annotated[
        bool,
        typer.Option(
            "--explain/--no-explain",
            help="Explica anomalias e escreve o resumo com o LLM, se houver chave.",
        ),
    ] = True,
    notify: Annotated[
        bool,
        typer.Option("--notify/--no-notify", help="Envia o resumo aos canais habilitados."),
    ] = True,
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="Formato da saída padrão.")
    ] = OutputFormat.MD,
    config_path: ConfigOption = None,
) -> None:
    """Execução para agendar: reúne custos, anomalias e desperdício e notifica.

    Cada parte é independente: a falha de uma não impede as outras. Sai com 1 se
    nenhuma parte rodou, 4 se alguma falhou ou um canal falhou, 3 se há anomalia
    ou achado acima dos mínimos e 0 caso contrário. Nada é alterado na conta.
    """
    if daily == weekly:
        typer.echo("erro: use exatamente uma opção: --daily ou --weekly", err=True)
        raise typer.Exit(ExitCode.USAGE)
    kind: RunKind = "daily" if daily else "weekly"
    config = _load(config_path)
    budget = _budget(config)
    cache = CacheStore(state_dir() / "cache.db", clock=clock)
    sessions: AwsSessions | None = None
    try:
        try:
            sessions = sessions_factory(config)
            collector = CostExplorerCollector(
                sessions.cost_explorer(),
                cache=cache,
                budget=budget,
                clock=clock,
                scope=sessions.caller_account(),
            )
        except AwsSessionError as exc:
            data = RunReport(
                kind=kind,
                generated_at=clock(),
                timezone=config.report.timezone,
                failures=(PartFailure(part="aws", message=str(exc)),),
                notes=("Nenhuma parte rodou.",),
            )
        else:
            data = run_pipeline(
                config,
                sessions,
                collector,
                budget,
                clock=clock,
                kind=kind,
                explain_with=llm_factory(config) if explain_flag else None,
                explain_requested=explain_flag,
            )
    finally:
        cache.close()

    digest = run_digest(data, max_items=config.notifications.max_items)
    if output_format is OutputFormat.JSON:
        typer.echo(data.model_dump_json(indent=2))
    else:
        if config.notifications.console.enabled:
            # O console é o primeiro canal: resumo antes dos relatórios completos.
            deliver(digest, build_channels(config.notifications, {}, console=sys.stdout).notifiers)
        body = _run_markdown(data)
        if body:
            typer.echo("\n---\n")
            typer.echo(body, nl=False)
    typer.echo(budget.summary(), err=True)
    _llm_summary(data.llm)
    delivered = not notify or _notify(config, digest)
    remediation = config.remediation
    if (
        kind == "weekly"
        and data.waste is not None
        and sessions is not None
        and remediation.enabled
        and remediation.plan_on_weekly
    ):
        delivered = _weekly_plans(config, sessions, notify=notify) and delivered

    if data.costs is None and data.anomalies is None and data.waste is None:
        raise typer.Exit(ExitCode.ERROR)
    if data.partial or not delivered:
        raise typer.Exit(ExitCode.PARTIAL)
    if data.alert:
        raise typer.Exit(ExitCode.THRESHOLD_EXCEEDED)


@app.command()
def init(
    path: Annotated[
        Path | None,
        typer.Option(
            "--path",
            "-p",
            help="Onde gravar. Padrão: $SECFORGE_FINOPS_CONFIG ou ~/.secforge-finops/finops.yaml.",
            dir_okay=False,
        ),
    ] = None,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Profile AWS (de preferência SSO).")
    ] = None,
    regions: Annotated[
        list[str] | None, typer.Option("--region", help="Região a varrer; repita para várias.")
    ] = None,
    accounts: Annotated[
        str | None,
        typer.Option(
            "--accounts", help="current, auto (Organizations) ou IDs separados por vírgula."
        ),
    ] = None,
    currency: Annotated[
        str | None, typer.Option("--currency", help="Moeda de exibição: USD, BRL, EUR…")
    ] = None,
    protected_tag_key: Annotated[
        str | None, typer.Option("--protected-tag-key", help="Chave da tag de proteção.")
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Sem perguntas: usa as opções e os padrões.")
    ] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Sobrescreve o arquivo existente.")
    ] = False,
) -> None:
    """Assistente de configuração: grava finops.yaml, templates IAM e agendamento.

    Não pede chave nem segredo e não cria nada na AWS: só grava arquivos locais e
    imprime os comandos para você rodar.
    """
    from secforge_finops import onboarding  # noqa: PLC0415

    target = resolve_config_path(path)
    if target.exists() and not force:
        typer.echo(f"erro: {target} já existe; use --force para sobrescrever.", err=True)
        raise typer.Exit(ExitCode.ERROR)

    def ask(question: str, default: str) -> str:
        return default if yes else str(typer.prompt(question, default=default))

    chosen_regions = regions or ask("Regiões (separadas por vírgula)", "us-east-1").split(",")
    account_text = accounts or ask("Contas: current, auto ou IDs separados por vírgula", "current")
    account_value: tuple[str, ...] | str
    if account_text.strip() in {"", "current"}:
        account_value = ()
    elif account_text.strip() == "auto":
        account_value = "auto"
    else:
        account_value = tuple(item.strip() for item in account_text.split(",") if item.strip())
    answers = onboarding.Answers(
        profile=profile
        if profile is not None
        else (ask("Profile AWS (vazio: padrão)", "") or None),
        regions=tuple(item.strip() for item in chosen_regions if item.strip()),
        accounts=account_value,
        display_currency=(currency or ask("Moeda de exibição", "USD")).upper(),
        protected_tag_key=protected_tag_key or onboarding.DEFAULT_PROTECTED_KEY,
    )
    try:
        data = onboarding.config_data(answers)
        onboarding.write_config(target, data, force=force)
    except (onboarding.OnboardingError, ValueError) as exc:
        typer.echo(f"erro: {exc}", err=True)
        raise typer.Exit(ExitCode.ERROR) from exc

    iam_dir = target.parent / "iam"
    onboarding.render_iam(iam_dir, answers.protected_tag_key)
    executable = shutil.which("secforge-finops") or "secforge-finops"
    plan = onboarding.schedule(executable, target)
    out = [
        f"Configuração gravada em {target}",
        f"Templates IAM em {iam_dir} (chave de proteção {answers.protected_tag_key!r})",
        "",
        "1. Crie a role de leitura (a ferramenta não cria nada; escolha um):",
    ]
    for label, command in onboarding.deploy_commands(iam_dir).items():
        out += [f"   {label}:", *[f"     {line}" for line in command.splitlines()]]
    out += [
        "",
        "2. Confira a instalação: secforge-finops doctor",
        "3. Primeiro relatório:  secforge-finops report",
        "",
        "Agendamento de `run --daily` (escolha um):",
        f"   cron:    {plan.cron}",
        "   systemd: ~/.config/systemd/user/secforge-finops.service",
        *[f"     {line}" for line in plan.systemd_service.splitlines()],
        "            ~/.config/systemd/user/secforge-finops.timer",
        *[f"     {line}" for line in plan.systemd_timer.splitlines()],
        "            systemctl --user enable --now secforge-finops.timer",
        f"   Windows: {plan.windows}",
    ]
    typer.echo("\n".join(out))


@app.command()
def doctor(
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="Formato de saída.")
    ] = OutputFormat.MD,
    config_path: ConfigOption = None,
) -> None:
    """Diagnóstico: credenciais, regiões, opt-ins, monitors, permissões e canais.

    Só lê. Faz até três chamadas pagas à Cost Explorer (em cache). Sai com 1 se
    houver falha.
    """
    from secforge_finops import doctor as diagnosis  # noqa: PLC0415
    from secforge_finops.collectors.diagnostics import Check  # noqa: PLC0415

    resolved = resolve_config_path(config_path)
    try:
        config = load_config(resolved)
    except ConfigError as exc:
        checks = [Check("Configuração", "falha", str(exc), "secforge-finops init")]
    else:
        checks = [Check("Configuração", "ok", str(resolved))]
        checks += diagnosis.local_checks(config, environ_factory())
        budget = _budget(config)
        cache = CacheStore(state_dir() / "cache.db", clock=clock)
        try:
            sessions = sessions_factory(config)
        except AwsSessionError as exc:
            checks.append(Check("Credenciais AWS", "falha", str(exc), "aws configure sso"))
        else:

            def collector() -> CostExplorerCollector:
                return CostExplorerCollector(
                    sessions.cost_explorer(),
                    cache=cache,
                    budget=budget,
                    clock=clock,
                    scope=sessions.caller_account(),
                )

            checks += diagnosis.aws_checks(config, sessions, collector, budget, clock=clock)
        finally:
            cache.close()
        typer.echo(budget.summary(), err=True)

    rendered = (
        diagnosis.render_json(checks)
        if output_format is OutputFormat.JSON
        else diagnosis.render(checks)
    )
    typer.echo(rendered, nl=False)
    if any(check.status == "falha" for check in checks):
        raise typer.Exit(ExitCode.ERROR)


def _remediation_ready(config: FinOpsConfig) -> None:
    if not config.remediation.enabled:
        typer.echo(
            "erro: remediação desligada. Ligue remediation.enabled na configuração e crie a "
            "role executor (ver docs/remediacao.md).",
            err=True,
        )
        raise typer.Exit(ExitCode.ERROR)


def _load_plan(store: PlanStore, plan_id: str) -> PlanRecord:
    try:
        return store.load(plan_id)
    except PlanStoreError as exc:
        typer.echo(f"erro: {exc}", err=True)
        raise typer.Exit(ExitCode.ERROR) from exc


def _approver() -> str:
    try:
        user = getpass.getuser()
    except (OSError, KeyError):  # pragma: no cover - sem usuário no ambiente
        user = "desconhecido"
    return f"cli:{user}"


def _slack_secret(name: str) -> str:
    value = environ_factory().get(name, "").strip()
    if not value:
        msg = f"variável de ambiente {name} não definida"
        raise NotifyError(msg)
    return value


def _post_plans(config: FinOpsConfig, records: list[PlanRecord], now: datetime) -> bool:
    """Manda cada plano ao Slack com botões. Devolve False se algum envio falhou."""
    slack = config.notifications.slack
    if not records:
        return True
    if not slack.enabled:
        typer.echo("aviso: notifications.slack desligado; planos não enviados ao Slack", err=True)
        return False
    try:
        notifier = SlackNotifier(
            token=_slack_secret(slack.bot_token_env),
            channel=slack.channel,
            timeout=slack.timeout_seconds,
            transport=notify_transport,
        )
    except NotifyError as exc:
        typer.echo(f"notificação slack: falhou: {exc}", err=True)
        return False
    ok = True
    for record in records:
        try:
            notifier.post(plan_payload(record, now, slack.channel))
        except NotifyError as exc:
            typer.echo(f"notificação slack ({record.plan.id}): falhou: {exc}", err=True)
            ok = False
        else:
            typer.echo(f"notificação slack ({record.plan.id}): enviado", err=True)
    return ok


def _new_records(proposals: list[Proposal]) -> list[PlanRecord]:
    return [p.record for p in proposals if p.record is not None and not p.reused]


def _executor_for(config: FinOpsConfig, sessions: AwsSessions, record: PlanRecord) -> Executor:
    return Executor(
        config,
        base_session=sessions.base,
        reader_session=sessions.reader_session(record.plan.account_id),
        environ=environ_factory(),
        store=PlanStore(),
        audit=AuditLog(),
        waiter_delay=waiter_delay,
    )


def _weekly_plans(config: FinOpsConfig, sessions: AwsSessions, *, notify: bool) -> bool:
    """Planos pendentes do `run --weekly` (SPEC §0). Devolve False se algo falhou."""
    now = clock()
    try:
        inventory = load_inventory(
            now=now, max_age=timedelta(hours=config.remediation.findings_max_age_hours)
        )
        proposals = propose(
            config,
            inventory=inventory,
            store=PlanStore(),
            audit=AuditLog(),
            state_reader=finding_state_reader(sessions),
            now=now,
        )
    except (InventoryError, PlannerError) as exc:
        typer.echo(f"planos: {exc}", err=True)
        return False
    new = _new_records(proposals)
    reused = sum(1 for p in proposals if p.reused)
    blocked = sum(1 for p in proposals if not p.ok)
    typer.echo(
        f"planos: {len(new)} novo(s), {reused} já aberto(s), {blocked} sem plano "
        "(`secforge-finops plans` lista)",
        err=True,
    )
    return not notify or not config.notifications.slack.enabled or _post_plans(config, new, now)


@app.command()
def plan(
    finding: Annotated[
        list[str] | None,
        typer.Option(
            "--finding", "-f", help="ID do achado (repita para vários). Padrão: todos com playbook."
        ),
    ] = None,
    from_findings: Annotated[
        str,
        typer.Option("--from-findings", help="Inventário de origem; só `latest` (último waste)."),
    ] = "latest",
    notify: Annotated[
        bool,
        typer.Option(
            "--notify", help="Envia cada plano novo ao Slack com os botões Aprovar/Recusar."
        ),
    ] = False,
    config_path: ConfigOption = None,
) -> None:
    """Gera planos de remediação pendentes a partir do último `waste`. Não altera nada.

    Lê o estado atual de cada recurso com a role reader e recusa o que tiver bloqueio
    de precondição ou tag de proteção. Sai com 1 se nenhum plano saiu e com 4 se só
    parte saiu ou o envio ao Slack falhou.
    """
    if from_findings != "latest":
        typer.echo("erro: --from-findings só aceita `latest`", err=True)
        raise typer.Exit(ExitCode.USAGE)
    config = _load(config_path)
    _remediation_ready(config)
    now = clock()
    try:
        inventory = load_inventory(
            now=now, max_age=timedelta(hours=config.remediation.findings_max_age_hours)
        )
        sessions = sessions_factory(config)
        proposals = propose(
            config,
            inventory=inventory,
            store=PlanStore(),
            audit=AuditLog(),
            state_reader=finding_state_reader(sessions),
            now=now,
            finding_ids=finding,
        )
    except (InventoryError, AwsSessionError, PlannerError) as exc:
        typer.echo(f"erro: {exc}", err=True)
        raise typer.Exit(ExitCode.ERROR) from exc

    if not proposals:
        typer.echo("Nenhum achado acionável com playbook ligado no último inventário.")
        return
    for proposal in proposals:
        if proposal.record is not None:
            if proposal.reused:
                typer.echo(f"(plano aberto reaproveitado para {proposal.finding_id})")
            if proposal.superseded:
                typer.echo(
                    f"(o recurso mudou: {proposal.superseded} foi substituído por "
                    f"{proposal.record.plan.id}; aprove o novo)"
                )
            typer.echo(describe(proposal.record, now))
        else:
            typer.echo(f"## {proposal.finding_id}: sem plano\n")
            for problem in proposal.problems:
                typer.echo(f"- {problem}")
            typer.echo("")
    created = [proposal for proposal in proposals if proposal.ok]
    delivered = not notify or _post_plans(config, _new_records(proposals), now)
    if not created:
        raise typer.Exit(ExitCode.ERROR)
    if len(created) < len(proposals) or not delivered:
        raise typer.Exit(ExitCode.PARTIAL)


@app.command()
def plans(
    plan_id: Annotated[str | None, typer.Argument(help="Mostra um plano em detalhe.")] = None,
    show_all: Annotated[
        bool, typer.Option("--all", help="Inclui executados, recusados, expirados e com falha.")
    ] = False,
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="Formato de saída.")
    ] = OutputFormat.MD,
) -> None:
    """Lista os planos (por padrão, só pendentes e aprovados) ou mostra um deles."""
    store = PlanStore()
    now = clock()
    if plan_id is not None:
        record = _load_plan(store, plan_id)
        if output_format is OutputFormat.JSON:
            typer.echo(json.dumps(plan_summary(record, now), indent=2, ensure_ascii=False))
        else:
            typer.echo(describe(record, now), nl=False)
        return
    summaries = [plan_summary(record, now) for record in store.list()]
    if not show_all:
        summaries = [item for item in summaries if item["status"] in {"pendente", "aprovado"}]
    if output_format is OutputFormat.JSON:
        typer.echo(json.dumps(summaries, indent=2, ensure_ascii=False))
        return
    if not summaries:
        typer.echo("Nenhum plano aberto." if not show_all else "Nenhum plano.")
        return
    typer.echo("| Plano | Status | Ação | Recurso | Economia/mês | Expira |")
    typer.echo("|---|---|---|---|---|---|")
    for item in summaries:
        typer.echo(
            f"| {item['plan_id']} | {item['status']} | {item['playbook_id']} | "
            f"`{item['resource_id']}` | {item['estimated_monthly_savings'] or '-'} | "
            f"{item['expires']} |"
        )


@app.command()
def approve(
    plan_id: Annotated[str, typer.Argument(help="ID do plano (plan-...).")],
    config_path: ConfigOption = None,
) -> None:
    """Aprova um plano pendente. Interativo: exige terminal e o ID do recurso digitado.

    A aprovação fica presa ao plan_hash e vale por remediation.approval_ttl_hours. Não
    executa nada: depois, `execute <plan-id>` (dry-run) e `execute <plan-id> --execute`.
    """
    config = _load(config_path)
    _remediation_ready(config)
    if not stdin_is_tty():
        typer.echo(
            "erro: a aprovação é interativa e precisa de um terminal (sem pipe, agendador "
            "ou agente).",
            err=True,
        )
        raise typer.Exit(ExitCode.ERROR)
    store = PlanStore()
    record = _load_plan(store, plan_id)
    now = clock()
    typer.echo(describe(record, now))
    resource_id = record.plan.params.get("resource_id", "")
    answer = prompt_input(f"Para aprovar, digite o ID do recurso ({resource_id}): ")
    try:
        updated = approve_plan(
            record,
            config=config,
            approver=_approver(),
            channel="cli",
            confirmation=answer,
            store=store,
            audit=AuditLog(),
            now=clock(),
        )
    except ApprovalError as exc:
        typer.echo(f"erro: {exc}", err=True)
        raise typer.Exit(ExitCode.ERROR) from exc
    approval = updated.approval
    expires = format_utc(approval.expires_at) if approval else "?"
    typer.echo(
        f"Plano {plan_id} aprovado até {expires}. Próximo passo: "
        f"`secforge-finops execute {plan_id}` (dry-run) e, se estiver ok, com --execute."
    )


@app.command()
def reject(
    plan_id: Annotated[str, typer.Argument(help="ID do plano (plan-...).")],
    reason: Annotated[str, typer.Option("--reason", help="Motivo, vai para a auditoria.")] = "",
) -> None:
    """Recusa um plano pendente ou revoga um aprovado que ainda não foi executado."""
    store = PlanStore()
    record = _load_plan(store, plan_id)
    try:
        reject_plan(
            record,
            by=_approver(),
            channel="cli",
            reason=reason,
            store=store,
            audit=AuditLog(),
            now=clock(),
        )
    except ApprovalError as exc:
        typer.echo(f"erro: {exc}", err=True)
        raise typer.Exit(ExitCode.ERROR) from exc
    typer.echo(f"Plano {plan_id} recusado.")


@app.command()
def execute(
    plan_id: Annotated[str, typer.Argument(help="ID do plano (plan-...).")],
    really: Annotated[
        bool,
        typer.Option(
            "--execute",
            help="Executa de verdade. Sem esta opção é dry-run (padrão).",
        ),
    ] = False,
    config_path: ConfigOption = None,
) -> None:
    """Revalida o plano e roda o playbook. Padrão: dry-run, nada é alterado.

    Sem aprovação, só relê o recurso com a role reader. Aprovado, assume a role
    executor (ExternalId, 900 s, session policy do plano) e roda cada chamada com
    DryRun=True; com --execute, roda de verdade. Sai com 1 se abortar ou falhar.
    """
    config = _load(config_path)
    _remediation_ready(config)
    store = PlanStore()
    record = _load_plan(store, plan_id)
    try:
        executor = _executor_for(config, sessions_factory(config), record)
    except AwsSessionError as exc:
        typer.echo(f"erro: {exc}", err=True)
        raise typer.Exit(ExitCode.ERROR) from exc
    outcome = executor.run(record, now=clock(), execute=really)
    execution = outcome.execution
    typer.echo(f"## Plano {plan_id}: {execution.status}\n")
    for step in execution.steps:
        detail = f" ({step.detail})" if step.detail else ""
        typer.echo(f"- {step.operation or '-'}: {step.status}{detail}")
    typer.echo(f"\n{execution.message}")
    if not outcome.ok:
        raise typer.Exit(ExitCode.ERROR)


@audit_app.command("verify")
def audit_verify() -> None:
    """Confere a corrente de hashes da auditoria. Sai com 1 se achar adulteração."""
    result = AuditLog().verify()
    typer.echo(result.message)
    if not result.ok:
        raise typer.Exit(ExitCode.ERROR)


@audit_app.command("show")
def audit_show(
    plan_id: Annotated[str | None, typer.Option("--plan", help="Só um plano.")] = None,
) -> None:
    """Mostra as entradas da auditoria (JSONL)."""
    for entry in AuditLog().entries(plan_id):
        typer.echo(json.dumps(entry, ensure_ascii=False, sort_keys=True))


@app.command("slack-listen")
def slack_listen(config_path: ConfigOption = None) -> None:
    """Bot do Slack (Socket Mode) para os botões Aprovar/Recusar dos planos.

    Fica rodando até Ctrl+C. Só aprova quem está em approvers.slack_user_ids; a
    aprovação fica presa ao plan_hash mostrado na mensagem. Executa logo depois só com
    remediation.execute_on_slack_approval; senão, a execução fica no terminal.
    """
    config = _load(config_path)
    _remediation_ready(config)
    if not config.approvers.slack_user_ids:
        typer.echo(
            "erro: approvers.slack_user_ids está vazio; ninguém poderia aprovar pelo Slack.",
            err=True,
        )
        raise typer.Exit(ExitCode.ERROR)
    slack = config.notifications.slack
    try:
        bot_token = _slack_secret(slack.bot_token_env)
        app_token = _slack_secret(slack.app_token_env)
        check_tokens(bot_token, app_token)
    except NotifyError as exc:
        typer.echo(f"erro: {exc}", err=True)
        raise typer.Exit(ExitCode.ERROR) from exc

    execute_approved = None
    if config.remediation.execute_on_slack_approval:
        try:
            sessions = sessions_factory(config)
        except AwsSessionError as exc:
            typer.echo(f"erro: {exc}", err=True)
            raise typer.Exit(ExitCode.ERROR) from exc

        def execute_approved(record: PlanRecord) -> tuple[PlanRecord, Execution]:
            try:
                outcome: Outcome = _executor_for(config, sessions, record).run(
                    record, now=clock(), execute=True
                )
            except AwsSessionError as exc:
                failed = Execution(status="abortado", at=clock(), message=str(exc))
                return record, failed
            return outcome.record, outcome.execution

    handler = make_handler(
        config,
        store=PlanStore(),
        audit=AuditLog(),
        clock=clock,
        execute_approved=execute_approved,
    )
    typer.echo(
        f"slack-listen: ouvindo os botões dos planos ({len(config.approvers.slack_user_ids)} "
        "aprovador(es)). Ctrl+C para sair.",
        err=True,
    )
    try:
        slack_runner(bot_token, app_token, handler)
    except NotifyError as exc:
        typer.echo(f"erro: {exc}", err=True)
        raise typer.Exit(ExitCode.ERROR) from exc
    except KeyboardInterrupt:
        typer.echo("slack-listen: encerrado.", err=True)


@app.command("mcp")
def mcp_command(config_path: ConfigOption = None) -> None:
    """MCP server (stdio) para o Claude Code ou Claude Desktop; nunca aprova nem executa.

    Não escreve nada na saída padrão além do protocolo; avisos vão para stderr. Os
    limites de chamadas pagas valem para a sessão inteira do servidor.
    """
    from secforge_finops.mcp_server.server import build_server  # noqa: PLC0415 - SDK só aqui
    from secforge_finops.mcp_server.service import ReadOnlyService  # noqa: PLC0415

    config = _load(config_path)
    service = ReadOnlyService(
        config=config, sessions_factory=sessions_factory, llm_factory=llm_factory, clock=clock
    )
    try:
        build_server(service).run("stdio")
    finally:
        typer.echo(service.budget.summary(), err=True)


def main() -> None:
    app()
