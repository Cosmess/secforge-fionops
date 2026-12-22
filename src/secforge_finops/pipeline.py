"""Orquestração dos comandos: liga config, collectors e analysis.

Fica fora da CLI para ser reutilizada pela execução agendada (F4) e pelo MCP
server (F5) sem duplicar regras.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from secforge_finops.analysis.costs import GroupName, ReportData, build_report
from secforge_finops.analysis.periods import PeriodName, report_window
from secforge_finops.analysis.waste import WasteReport, consolidate
from secforge_finops.aws.budget import CallBudget
from secforge_finops.aws.session import AwsSessions
from secforge_finops.collectors.cost_explorer import (
    CostExplorerCollector,
    CostExplorerError,
    GroupBy,
)
from secforge_finops.collectors.waste_runner import resolve_accounts, run_waste_scan
from secforge_finops.config import FX_RATE_ENV, FinOpsConfig
from secforge_finops.models import Money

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
    return consolidate(
        scan.findings,
        min_savings=Money(amount=minimum),
        generated_at=clock(),
        timezone=config.report.timezone,
        scanned=scan.scanned,
        paid_calls=budget.as_dict(),
    )
