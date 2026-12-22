"""Janelas de relatório. Funções puras; `today` sempre vem de quem chama.

Todos os períodos têm `end` exclusivo e usam só dias **fechados** (até ontem,
em UTC), exceto a previsão, que começa hoje. Assim o total do mês até agora não
mistura o dia parcial, e o cache de dias fechados vale 24 h.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from secforge_finops.models import Period

PeriodName = Literal["mtd", "last-month", "7d"]

LABELS: dict[PeriodName, str] = {
    "mtd": "mês até ontem",
    "last-month": "mês passado",
    "7d": "últimos 7 dias",
}


class PeriodError(ValueError):
    """A janela pedida não tem dias fechados."""


@dataclass(frozen=True)
class ReportWindow:
    name: PeriodName
    current: Period
    previous: Period
    forecast: Period | None
    """Do dia de hoje até o fim do mês, quando a janela é o mês corrente."""


def first_of_month(day: date) -> date:
    return day.replace(day=1)


def add_months(day: date, months: int) -> date:
    """Primeiro dia do mês `months` meses depois de `day`."""
    index = day.year * 12 + (day.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def report_window(name: PeriodName, today: date) -> ReportWindow:
    if name == "mtd":
        start = first_of_month(today)
        if today == start:
            msg = "o mês começou hoje e ainda não tem dias fechados; use --period last-month"
            raise PeriodError(msg)
        elapsed = (today - start).days
        previous_start = add_months(start, -1)
        previous_end = min(previous_start + timedelta(days=elapsed), start)
        return ReportWindow(
            name=name,
            current=Period(start=start, end=today),
            previous=Period(start=previous_start, end=previous_end),
            forecast=Period(start=today, end=add_months(start, 1)),
        )
    if name == "last-month":
        start = add_months(today, -1)
        return ReportWindow(
            name=name,
            current=Period(start=start, end=first_of_month(today)),
            previous=Period(start=add_months(today, -2), end=start),
            forecast=None,
        )
    week = timedelta(days=7)
    return ReportWindow(
        name=name,
        current=Period(start=today - week, end=today),
        previous=Period(start=today - 2 * week, end=today - week),
        forecast=None,
    )
