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

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from secforge_finops import __version__
from secforge_finops.agents.llm import LLMProvider, provider_from_config
from secforge_finops.analysis.periods import PeriodError
from secforge_finops.aws.budget import BudgetExceededError, CallBudget, PaidApi
from secforge_finops.aws.session import AwsSessionError, AwsSessions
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
from secforge_finops.pipeline import ReportError, anomaly_report, cost_report, waste_report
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


def _budget(config: FinOpsConfig) -> CallBudget:
    return CallBudget(
        limits={
            PaidApi.COST_EXPLORER: config.aws.ce_max_calls_per_run,
            PaidApi.CLOUDWATCH_METRICS: config.aws.cloudwatch_max_metrics_per_run,
        }
    )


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
    config_path: ConfigOption = None,
) -> None:
    """Relatório de custos: total, comparação com o período anterior e previsão."""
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
    config_path: ConfigOption = None,
) -> None:
    """Desperdício: recursos parados e recomendações da AWS, sem alterar nada.

    Sai com 3 se houver achados acima do mínimo e com 4 se a varredura for parcial.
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
    if data.partial:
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
    config_path: ConfigOption = None,
) -> None:
    """Anomalias de custo: Cost Anomaly Detection e baseline própria, sem alterar nada.

    Sai com 3 se houver anomalia acima dos mínimos e com 4 se o relatório for parcial.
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
    if data.llm:
        typer.echo(
            f"LLM nesta execução: {data.llm['calls']} chamada(s), "
            f"{data.llm['input_tokens']} tokens de entrada e "
            f"{data.llm['output_tokens']} de saída",
            err=True,
        )
    if data.partial:
        raise typer.Exit(ExitCode.PARTIAL)
    if data.anomalies:
        raise typer.Exit(ExitCode.THRESHOLD_EXCEEDED)


def main() -> None:
    app()
