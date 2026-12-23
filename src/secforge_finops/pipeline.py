"""Orquestração dos comandos: liga config, collectors e analysis.

Fica fora da CLI para ser reutilizada pela execução agendada (F4) e pelo MCP
server (F5) sem duplicar regras.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from secforge_finops.agents.analyst import explain
from secforge_finops.agents.llm import LlmError, LLMProvider, TokenBudget, TokenBudgetExceededError
from secforge_finops.agents.reporter import summarize, summarize_run
from secforge_finops.analysis.anomalies import (
    MIN_HISTORY_DAYS,
    AnomalyReport,
    Thresholds,
    detect_baseline,
    has_history,
    merge,
    rank,
    report_values,
    trail_window,
    usage_contributors,
    window_for,
)
from secforge_finops.analysis.costs import GroupName, ReportData, build_report
from secforge_finops.analysis.formatting import mask_account
from secforge_finops.analysis.periods import PeriodError, PeriodName, report_window
from secforge_finops.analysis.run import PLANS, PartFailure, RunKind, RunReport, run_values
from secforge_finops.analysis.waste import WasteReport, consolidate
from secforge_finops.aws.budget import BudgetExceededError, CallBudget
from secforge_finops.aws.session import AwsSessionError, AwsSessions
from secforge_finops.cache.findings import save_inventory
from secforge_finops.collectors.anomalies import AnomalyCollector
from secforge_finops.collectors.cloudtrail import CloudTrailError, client_for, write_events
from secforge_finops.collectors.cost_explorer import (
    CostExplorerCollector,
    CostExplorerError,
    GroupBy,
)
from secforge_finops.collectors.waste_runner import resolve_accounts, run_waste_scan
from secforge_finops.config import FX_RATE_ENV, FinOpsConfig
from secforge_finops.models import (
    Anomaly,
    AnomalyExplanation,
    Finding,
    FindingKind,
    Money,
    Period,
    TrailEvent,
)

DIMENSIONS: dict[str, Literal["SERVICE", "LINKED_ACCOUNT", "REGION"]] = {
    "service": "SERVICE",
    "account": "LINKED_ACCOUNT",
    "region": "REGION",
}


# Sem histórico suficiente a AWS não prevê; o relatório segue sem a estimativa.
FORECAST_SOFT_ERRORS = frozenset({"DataUnavailableException", "ValidationException"})


class ReportError(Exception):
    """Pedido de relatório que não pode ser atendido. Mensagem acionável."""


def parse_group(value: str) -> tuple[GroupName, str | None]:
    """`service`, `account`, `region` ou `tag:<chave>`."""
    if value == "service":
        return "service", None
    if value == "account":
        return "account", None
    if value == "region":
        return "region", None
    if value.startswith("tag:") and len(value) > len("tag:"):
        return "tag", value[len("tag:") :]
    msg = f"agrupamento inválido: {value!r}. Use service, account, region ou tag:<chave>."
    raise ReportError(msg)


def resolve_fx_rate(config: FinOpsConfig) -> tuple[Decimal | None, tuple[str, ...]]:
    """Taxa para exibição. Sem taxa, o relatório fica só em USD, com aviso."""
    currency = config.currency
    if currency.display == "USD":
        return None, ()
    if currency.rate_source == "manual":
        rate = currency.manual_rate
    else:
        raw = os.environ.get(FX_RATE_ENV, "")
        try:
            rate = Decimal(raw) if raw else None
        except InvalidOperation:
            rate = None
        if rate is not None and (not rate.is_finite() or rate <= 0):
            rate = None
    if rate is None:
        source = "currency.manual_rate" if currency.rate_source == "manual" else FX_RATE_ENV
        return None, (
            f"Sem taxa de câmbio para {currency.display} ({source}); valores mostrados em USD.",
        )
    return rate, ()


def cost_report(
    config: FinOpsConfig,
    collector: CostExplorerCollector,
    budget: CallBudget,
    *,
    clock: Callable[[], datetime],
    period_name: PeriodName,
    group_by: str,
) -> ReportData:
    now = clock()
    window = report_window(period_name, now.date())
    group, tag_key = parse_group(group_by)

    if tag_key is not None and tag_key not in collector.tag_keys(window.current):
        msg = (
            f"a tag {tag_key!r} não aparece na Cost Explorer no período. Ative-a como tag de "
            "alocação de custo no Billing (tags não ativadas não aparecem; leva até 24 h)."
        )
        raise ReportError(msg)

    accounts = config.aws.accounts
    account_filter: tuple[str, ...] = accounts if isinstance(accounts, tuple) else ()
    report_cfg = config.report
    grouping = GroupBy.tag(tag_key) if tag_key is not None else GroupBy.dimension(DIMENSIONS[group])
    metric = report_cfg.cost_metric
    excluded = report_cfg.exclude_record_types
    current = collector.cost_and_usage(
        window.current,
        group_by=grouping,
        metric=metric,
        exclude_record_types=excluded,
        accounts=account_filter,
    )
    previous = collector.cost_and_usage(
        window.previous,
        group_by=grouping,
        metric=metric,
        exclude_record_types=excluded,
        accounts=account_filter,
    )

    warnings: list[str] = []
    forecast_remaining = None
    if window.forecast is not None:
        try:
            forecast = collector.forecast(
                window.forecast,
                metric=metric,
                exclude_record_types=excluded,
                accounts=account_filter,
            )
        except CostExplorerError as exc:
            if exc.code not in FORECAST_SOFT_ERRORS:
                raise
            warnings.append(f"Sem previsão de fechamento: {exc}")
        else:
            forecast_remaining = forecast.amount

    rate, fx_warnings = resolve_fx_rate(config)
    warnings.extend(fx_warnings)

    return build_report(
        generated_at=now,
        timezone=report_cfg.timezone,
        period_name=period_name,
        period=window.current,
        previous_period=window.previous,
        current_records=current,
        previous_records=previous,
        group=group,
        tag_key=tag_key,
        top_n=report_cfg.top_n_services,
        metric=report_cfg.cost_metric,
        excluded_record_types=report_cfg.exclude_record_types,
        accounts_filter=account_filter or "all",
        display_currency=config.currency.display,
        fx_rate=rate,
        forecast_period=window.forecast,
        forecast_remaining=forecast_remaining,
        warnings=tuple(warnings),
        paid_calls=budget.as_dict(),
    )


RecommendationSource = Literal["hub", "compute_optimizer", "savings_plans"]
# Avisos da varredura (opt-in ausente, conta inacessível, falha) acompanham qualquer fonte.
INFORMATIVE_KINDS = frozenset(
    {FindingKind.OPT_IN_MISSING, FindingKind.ACCOUNT_UNREACHABLE, FindingKind.SCAN_FAILED}
)


def _is_savings_plan(finding: Finding) -> bool:
    text = f"{finding.details.get('acao', '')} {finding.details.get('tipo_atual', '')}"
    return "SavingsPlans" in text


def _from_source(finding: Finding, source: RecommendationSource) -> bool:
    if finding.kind in INFORMATIVE_KINDS:
        return True
    if source == "compute_optimizer":
        return finding.kind is FindingKind.RIGHTSIZING
    if finding.kind is not FindingKind.HUB_RECOMMENDATION:
        return False
    return _is_savings_plan(finding) == (source == "savings_plans")


def recommendations_report(
    config: FinOpsConfig,
    sessions: AwsSessions,
    budget: CallBudget,
    *,
    clock: Callable[[], datetime],
    source: RecommendationSource,
) -> WasteReport:
    """Só as recomendações da AWS de uma fonte, sem os scanners de inventário.

    `hub` traz as do Cost Optimization Hub exceto compra de Savings Plans, que ficam
    em `savings_plans`; `compute_optimizer` traz o rightsizing do Compute Optimizer.
    """
    accounts = resolve_accounts(config, sessions)
    scan = run_waste_scan(
        config,
        sessions,
        budget,
        clock=clock,
        accounts=accounts,
        scanners=(),
        compute_optimizer=source == "compute_optimizer",
        hub=source != "compute_optimizer",
    )
    return consolidate(
        [finding for finding in scan.findings if _from_source(finding, source)],
        min_savings=Money.zero(),
        generated_at=clock(),
        timezone=config.report.timezone,
        scanned=scan.scanned or [f"{account}/recomendações" for account in accounts],
        paid_calls=budget.as_dict(),
    )


def waste_report(
    config: FinOpsConfig,
    sessions: AwsSessions,
    budget: CallBudget,
    *,
    clock: Callable[[], datetime],
    min_savings: Decimal | None = None,
) -> WasteReport:
    accounts = resolve_accounts(config, sessions)
    scan = run_waste_scan(config, sessions, budget, clock=clock, accounts=accounts)
    minimum = config.waste.min_savings_usd if min_savings is None else min_savings
    report = consolidate(
        scan.findings,
        min_savings=Money(amount=minimum),
        generated_at=clock(),
        timezone=config.report.timezone,
        scanned=scan.scanned,
        paid_calls=budget.as_dict(),
    )
    # Inventário para os planos (SPEC §5, regra 3). Falhar ao gravar não derruba o
    # relatório: o `plan` avisa que não há inventário.
    with contextlib.suppress(OSError):
        save_inventory(report, now=report.generated_at)
    return report


@dataclass
class _Explained:
    anomalies: list[Anomaly]
    explanations: dict[str, AnomalyExplanation]
    events: dict[str, tuple[TrailEvent, ...]]
    notes: list[str]
    partial: bool
    tokens: TokenBudget


def _trail_events(
    config: FinOpsConfig,
    sessions: AwsSessions,
    anomaly: Anomaly,
    *,
    now: datetime,
) -> tuple[list[TrailEvent], list[str]]:
    """Eventos de escrita na janela da anomalia, na conta e regiões dela."""
    limit = config.anomalies.cloudtrail_max_events
    if limit == 0:
        return [], []
    account = anomaly.account_id or sessions.caller_account()
    regions = (anomaly.region,) if anomaly.region else config.aws.regions
    start, end = trail_window(anomaly, now=now)
    events: list[TrailEvent] = []
    failures: list[str] = []
    try:
        session = sessions.reader_session(account)
    except AwsSessionError as exc:
        return [], [f"CloudTrail indisponível para a conta {mask_account(account)}: {exc}"]
    per_region = max(1, limit // len(regions))
    for region in regions:
        try:
            events.extend(
                write_events(
                    client_for(session, region),
                    start=start,
                    end=end,
                    region=region,
                    account_id=account,
                    service=anomaly.service,
                    max_events=per_region,
                )
            )
        except CloudTrailError as exc:
            failures.append(str(exc))
    events.sort(key=lambda event: event.time, reverse=True)
    return events[:limit], failures


def _explain_all(
    config: FinOpsConfig,
    sessions: AwsSessions,
    collector: CostExplorerCollector,
    provider: LLMProvider,
    anomalies: list[Anomaly],
    *,
    baseline: Period,
    now: datetime,
    account_filter: tuple[str, ...],
    tokens: TokenBudget,
) -> _Explained:
    explanations: dict[str, AnomalyExplanation] = {}
    trail: dict[str, tuple[TrailEvent, ...]] = {}
    notes: list[str] = []
    partial = False
    updated = list(anomalies)
    limit = config.anomalies.max_explained
    for index, anomaly in enumerate(anomalies[:limit]):
        label = anomaly.service or "anomalia sem serviço"
        if anomaly.source == "baseline" and anomaly.service:
            try:
                records = collector.cost_and_usage(
                    Period(start=baseline.start, end=anomaly.period.end),
                    granularity="DAILY",
                    metric=config.report.cost_metric,
                    group_by=GroupBy.dimension("USAGE_TYPE"),
                    exclude_record_types=config.report.exclude_record_types,
                    accounts=account_filter,
                    services=(anomaly.service,),
                )
            except (CostExplorerError, BudgetExceededError) as exc:
                partial = True
                notes.append(f"Sem detalhe por tipo de uso para {label}: {exc}")
            else:
                anomaly = anomaly.model_copy(  # noqa: PLW2901 - versão com contribuintes
                    update={
                        "contributors": usage_contributors(
                            records, anomaly=anomaly, baseline=baseline
                        )
                    }
                )
                updated[index] = anomaly
        events, failures = _trail_events(config, sessions, anomaly, now=now)
        if failures:
            partial = True
            notes.extend(failures)
        trail[anomaly.id] = tuple(events)
        try:
            explanations[anomaly.id] = explain(
                provider, tokens, anomaly, events, cost_tags=config.report.cost_allocation_tags
            )
        except TokenBudgetExceededError as exc:
            notes.append(f"Explicações interrompidas: {exc}.")
            break
        except LlmError as exc:
            notes.append(f"Sem explicação para {label}: {exc}.")
    if 0 < limit < len(anomalies):
        notes.append(f"Só as {limit} maiores anomalias foram explicadas (anomalies.max_explained).")
    return _Explained(updated, explanations, trail, notes, partial, tokens)


def anomaly_report(
    config: FinOpsConfig,
    sessions: AwsSessions,
    collector: CostExplorerCollector,
    budget: CallBudget,
    *,
    clock: Callable[[], datetime],
    days: int | None = None,
    explain_with: LLMProvider | None = None,
    explain_requested: bool = False,
    tokens: TokenBudget | None = None,
    with_summary: bool = True,
) -> AnomalyReport:
    """`tokens` permite ao `run` dividir o orçamento do LLM; `with_summary=False` pula o
    resumo só de anomalias, porque o `run` faz um resumo da execução inteira."""
    now = clock()
    today = now.date()
    cfg = config.anomalies
    lookback = days or cfg.lookback_days
    window, detection, baseline = window_for(
        today, days=lookback, detection_days=cfg.detection_days
    )
    thresholds = Thresholds(
        min_impact=Money(amount=cfg.min_impact_usd),
        min_impact_pct=cfg.min_impact_pct,
        z_threshold=cfg.z_threshold,
    )
    accounts = config.aws.accounts
    account_filter: tuple[str, ...] = accounts if isinstance(accounts, tuple) else ()
    notes: list[str] = []
    sources: list[str] = []
    partial = False

    aws: list[Anomaly] = []
    detector = AnomalyCollector(collector, today=today)
    try:
        if detector.monitors():
            aws = detector.anomalies(window)
            sources.append("aws")
        else:
            notes.append(
                "Nenhum monitor do Cost Anomaly Detection na conta: só a baseline própria foi "
                "usada. Crie um monitor no console do Billing; a ferramenta não cria."
            )
    except CostExplorerError as exc:
        partial = True
        notes.append(f"Cost Anomaly Detection indisponível: {exc}")

    daily = collector.cost_and_usage(
        Period(start=baseline.start, end=detection.end),
        granularity="DAILY",
        metric=config.report.cost_metric,
        group_by=GroupBy.dimension("SERVICE"),
        exclude_record_types=config.report.exclude_record_types,
        accounts=account_filter,
    )
    found: list[Anomaly] = []
    if has_history(daily, baseline):
        found = detect_baseline(
            daily, baseline=baseline, detection=detection, thresholds=thresholds
        )
        sources.append("baseline")
    else:
        notes.append(
            f"Histórico insuficiente para a baseline própria (menos de {MIN_HISTORY_DAYS} dias "
            "com custo na referência)."
        )

    ranked, below = rank(merge(aws, found), thresholds)
    explanations: dict[str, AnomalyExplanation] = {}
    trail: dict[str, tuple[TrailEvent, ...]] = {}
    summary: str | None = None
    llm_usage: dict[str, object] | None = None
    if explain_requested and explain_with is None:
        notes.append(
            f"Sem chave do LLM ({config.llm.api_key_env}): o relatório saiu sem explicações."
        )
    elif explain_requested and explain_with is not None and ranked:
        result = _explain_all(
            config,
            sessions,
            collector,
            explain_with,
            ranked,
            baseline=baseline,
            now=now,
            account_filter=account_filter,
            tokens=tokens or TokenBudget(limit=config.llm.max_input_tokens_per_run),
        )
        ranked, explanations, trail = result.anomalies, result.explanations, result.events
        notes.extend(result.notes)
        partial = partial or result.partial
        total = Money.zero()
        for anomaly in ranked:
            total = total + anomaly.impact
        if with_summary:
            try:
                summary = summarize(
                    explain_with,
                    result.tokens,
                    values=report_values(ranked, window, total),
                    anomalies=ranked,
                    explanations=explanations,
                )
            except LlmError as exc:
                notes.append(f"Sem resumo executivo: {exc}.")
        llm_usage = result.tokens.as_dict()

    return AnomalyReport(
        generated_at=now,
        timezone=config.report.timezone,
        window=window,
        detection=detection,
        baseline=baseline,
        sources=tuple(sources),
        anomalies=tuple(ranked),
        below_minimum=below,
        min_impact_usd=cfg.min_impact_usd,
        min_impact_pct=cfg.min_impact_pct,
        explanations=explanations,
        events=trail,
        summary=summary,
        notes=tuple(notes),
        partial=partial,
        llm=llm_usage,
        paid_calls=budget.as_dict(),
    )


def run_pipeline(
    config: FinOpsConfig,
    sessions: AwsSessions,
    collector: CostExplorerCollector,
    budget: CallBudget,
    *,
    clock: Callable[[], datetime],
    kind: RunKind,
    explain_with: LLMProvider | None = None,
    explain_requested: bool = True,
) -> RunReport:
    """`run --daily | --weekly`: cada parte isolada; falha de uma não impede as outras."""
    plan = PLANS[kind]
    failures: list[PartFailure] = []
    notes: list[str] = []
    tokens = TokenBudget(limit=config.llm.max_input_tokens_per_run)

    costs: ReportData | None = None
    try:
        costs = cost_report(
            config, collector, budget, clock=clock, period_name=plan.period, group_by="service"
        )
    except (
        AwsSessionError,
        BudgetExceededError,
        CostExplorerError,
        PeriodError,
        ReportError,
    ) as exc:
        failures.append(PartFailure(part="costs", message=str(exc)))

    anomalies: AnomalyReport | None = None
    try:
        anomalies = anomaly_report(
            config,
            sessions,
            collector,
            budget,
            clock=clock,
            explain_with=explain_with,
            explain_requested=explain_requested,
            tokens=tokens,
            with_summary=False,
        )
    except (AwsSessionError, BudgetExceededError, CostExplorerError) as exc:
        failures.append(PartFailure(part="anomalies", message=str(exc)))

    waste: WasteReport | None = None
    if plan.waste:
        try:
            waste = waste_report(config, sessions, budget, clock=clock)
        except (AwsSessionError, BudgetExceededError) as exc:
            failures.append(PartFailure(part="waste", message=str(exc)))

    summary: str | None = None
    if explain_with is not None and (costs or anomalies or waste):
        explained = (
            [
                anomalies.explanations[item.id].text
                for item in anomalies.anomalies
                if item.id in anomalies.explanations
            ]
            if anomalies is not None
            else []
        )
        try:
            summary = summarize_run(
                explain_with,
                tokens,
                values=run_values(costs, anomalies, waste),
                explanations=explained,
            )
        except LlmError as exc:
            notes.append(f"Sem resumo executivo: {exc}.")

    return RunReport(
        kind=kind,
        generated_at=clock(),
        timezone=config.report.timezone,
        costs=costs,
        anomalies=anomalies,
        waste=waste,
        failures=tuple(failures),
        summary=summary,
        notes=tuple(notes),
        llm=tokens.as_dict() if tokens.calls else None,
        paid_calls=budget.as_dict(),
    )
