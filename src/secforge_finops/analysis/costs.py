"""Agregações do relatório de custos. Funções puras, sem I/O.

Decisão (ADR-0008): agregações em Python com `Decimal`, sem polars por ora. O
volume de um relatório (dezenas a centenas de grupos) não justifica a
dependência, e manter `Decimal` ponta a ponta evita qualquer passagem por float.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict

from secforge_finops.analysis.formatting import format_money
from secforge_finops.analysis.money import convert, percent, total
from secforge_finops.analysis.periods import PeriodName
from secforge_finops.models import CostRecord, Money, Period

GroupName = Literal["service", "account", "region", "tag"]
OTHERS = "Outros"
NO_VALUE = {"service": "(sem serviço)", "account": "(sem conta)", "region": "(global)"}


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ReportLine(_Model):
    key: str
    amount: Money
    previous: Money
    delta: Money
    delta_pct: Decimal | None
    share_pct: Decimal | None


class ReportData(_Model):
    """Tudo o que o relatório mostra, já calculado (ADR-0004)."""

    generated_at: AwareDatetime
    timezone: str
    period_name: PeriodName
    period: Period
    previous_period: Period
    group: GroupName
    tag_key: str | None = None
    metric: str
    currency: str
    total: Money
    previous_total: Money
    delta: Money
    delta_pct: Decimal | None
    lines: tuple[ReportLine, ...]
    others_count: int
    forecast_period: Period | None = None
    forecast_remaining: Money | None = None
    month_end_estimate: Money | None = None
    estimated: bool
    excluded_record_types: tuple[str, ...]
    accounts_filter: tuple[str, ...] | Literal["all"]
    display_currency: str
    fx_rate: Decimal | None = None
    warnings: tuple[str, ...] = ()
    paid_calls: dict[str, dict[str, int]] = {}


def group_key(record: CostRecord, group: GroupName, tag_key: str | None = None) -> str:
    if group == "tag":
        if tag_key is None:
            msg = "agrupamento por tag exige tag_key"
            raise ValueError(msg)
        return record.tags.get(tag_key) or "(sem tag)"
    value = {"service": record.service, "account": record.account_id, "region": record.region}[
        group
    ]
    return value or NO_VALUE[group]


def summarize(
    records: Iterable[CostRecord],
    group: GroupName,
    tag_key: str | None = None,
    currency: str = "USD",
) -> dict[str, Money]:
    sums: dict[str, Money] = defaultdict(lambda: Money.zero(currency))
    for record in records:
        key = group_key(record, group, tag_key)
        sums[key] = sums[key] + record.amount
    return dict(sums)


def build_lines(
    current: Mapping[str, Money],
    previous: Mapping[str, Money],
    *,
    grand_total: Money,
    top_n: int,
) -> tuple[tuple[ReportLine, ...], int]:
    """Top N por valor (desempate pelo nome) e o resto somado em "Outros"."""
    currency = grand_total.currency
    keys = sorted(set(current) | set(previous), key=lambda k: (-_amount(current, k, currency), k))
    shown, rest = keys[:top_n], keys[top_n:]

    def line(key: str, amount: Money, prev: Money) -> ReportLine:
        delta = amount - prev
        return ReportLine(
            key=key,
            amount=amount,
            previous=prev,
            delta=delta,
            delta_pct=percent(delta.amount, prev.amount),
            share_pct=percent(amount.amount, grand_total.amount),
        )

    lines = [
        line(
            key,
            current.get(key, Money.zero(currency)),
            previous.get(key, Money.zero(currency)),
        )
        for key in shown
    ]
    if rest:
        lines.append(
            line(
                OTHERS,
                total((current[k] for k in rest if k in current), currency),
                total((previous[k] for k in rest if k in previous), currency),
            )
        )
    return tuple(lines), len(rest)


def _amount(values: Mapping[str, Money], key: str, currency: str) -> Decimal:
    return values.get(key, Money.zero(currency)).amount


def build_report(
    *,
    generated_at: datetime,
    timezone: str,
    period_name: PeriodName,
    period: Period,
    previous_period: Period,
    current_records: Iterable[CostRecord],
    previous_records: Iterable[CostRecord],
    group: GroupName,
    tag_key: str | None,
    top_n: int,
    metric: str,
    excluded_record_types: tuple[str, ...],
    accounts_filter: tuple[str, ...] | Literal["all"],
    display_currency: str,
    fx_rate: Decimal | None,
    forecast_period: Period | None = None,
    forecast_remaining: Money | None = None,
    warnings: tuple[str, ...] = (),
    paid_calls: dict[str, dict[str, int]] | None = None,
) -> ReportData:
    current_list = list(current_records)
    previous_list = list(previous_records)
    currency = _currency(current_list + previous_list)

    current = summarize(current_list, group, tag_key, currency)
    previous = summarize(previous_list, group, tag_key, currency)
    grand_total = total(current.values(), currency)
    previous_total = total(previous.values(), currency)
    delta = grand_total - previous_total
    lines, others = build_lines(current, previous, grand_total=grand_total, top_n=top_n)

    month_end = grand_total + forecast_remaining if forecast_remaining is not None else None
    return ReportData(
        generated_at=generated_at,
        timezone=timezone,
        period_name=period_name,
        period=period,
        previous_period=previous_period,
        group=group,
        tag_key=tag_key,
        metric=metric,
        currency=currency,
        total=grand_total,
        previous_total=previous_total,
        delta=delta,
        delta_pct=percent(delta.amount, previous_total.amount),
        lines=lines,
        others_count=others,
        forecast_period=forecast_period,
        forecast_remaining=forecast_remaining,
        month_end_estimate=month_end,
        estimated=any(record.estimated for record in current_list),
        excluded_record_types=excluded_record_types,
        accounts_filter=accounts_filter,
        display_currency=display_currency,
        fx_rate=fx_rate,
        warnings=warnings,
        paid_calls=paid_calls or {},
    )


def _currency(records: list[CostRecord]) -> str:
    currencies = {record.amount.currency for record in records}
    if len(currencies) > 1:
        msg = f"moedas diferentes nos custos: {', '.join(sorted(currencies))}"
        raise ValueError(msg)
    return currencies.pop() if currencies else "USD"


def display_money(report: ReportData, money: Money, *, signed: bool = False) -> str:
    """Valor em USD e, com taxa configurada, o equivalente na moeda de exibição."""
    text = format_money(money, signed=signed)
    if report.fx_rate is not None and report.display_currency != money.currency:
        converted = convert(money, report.fx_rate, report.display_currency)
        text += f" (≈ {format_money(converted, signed=signed)})"
    return text
