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

import json
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from secforge_finops import __version__
from secforge_finops.agents.llm import LLMProvider, provider_from_config
from secforge_finops.analysis.periods import PeriodError
from secforge_finops.analysis.run import PartFailure, RunKind, RunReport
from secforge_finops.aws.budget import BudgetExceededError, CallBudget, PaidApi
from secforge_finops.aws.session import BILLING_REGION, AwsSessionError, AwsSessions
from secforge_finops.cache.store import CacheStore
from secforge_finops.collectors.cost_explorer import CostExplorerCollector, CostExplorerError
from secforge_finops.config import (
    ConfigError,
    FinOpsConfig,
    load_config,
    resolve_config_path,
    state_dir,
)
from secforge_finops.models import ExitCode
from secforge_finops.notifiers.base import deliver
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
from secforge_finops.pipeline import (
    ReportError,
    anomaly_report,
    cost_report,
    run_pipeline,
    waste_report,
)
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


@app.command("mcp")
def mcp_command(config_path: ConfigOption = None) -> None:
    """MCP server (stdio) para o Claude Code ou Claude Desktop, só com tools de leitura.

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
