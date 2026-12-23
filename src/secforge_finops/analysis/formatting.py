"""Formatação canônica em pt-BR (ADR-0004: o único lugar que escreve números)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal

from secforge_finops.models import Money, Period

SYMBOLS = {"USD": "US$", "BRL": "R$", "EUR": "€"}
_PCT = Decimal("0.1")
_CENT = Decimal("0.01")


def _group(amount: Decimal, places: Decimal) -> str:
    quantized = abs(amount).quantize(places, rounding=ROUND_HALF_EVEN)
    text = f"{quantized:,f}"  # 1,234.56
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def format_money(money: Money, *, signed: bool = False) -> str:
    symbol = SYMBOLS.get(money.currency, money.currency)
    rounded = money.amount.quantize(_CENT, rounding=ROUND_HALF_EVEN)
    if rounded == 0 and money.amount != 0:
        # Fração de centavo: "US$ 0,00" ao lado de uma variação percentual confunde.
        sign = "-" if money.amount < 0 else ("+" if signed else "")
        return f"{sign}< {symbol} 0,01"
    sign = ""
    if rounded < 0:
        sign = "-"
    elif signed and rounded > 0:
        sign = "+"
    return f"{sign}{symbol} {_group(money.amount, _CENT)}"


def format_pct(value: Decimal | None, *, signed: bool = False) -> str:
    if value is None:
        return "—"
    rounded = value.quantize(_PCT, rounding=ROUND_HALF_EVEN)
    sign = ""
    if rounded < 0:
        sign = "-"
    elif signed and rounded > 0:
        sign = "+"
    return f"{sign}{_group(value, _PCT)}%"


def format_date(day: date) -> str:
    return day.strftime("%d/%m/%Y")


def format_datetime(moment: datetime) -> str:
    return moment.strftime("%d/%m/%Y %H:%M")


def format_utc(moment: datetime) -> str:
    """Instante para pessoas, sempre em UTC e explícito (prazos de planos e aprovações)."""
    return moment.astimezone(UTC).strftime("%d/%m/%Y %H:%M") + " UTC"


def mask_account(account_id: str) -> str:
    """Mostra só os 4 últimos dígitos (SPEC §10)."""
    if len(account_id) <= 4:
        return account_id
    return "****" + account_id[-4:]


def format_span(period: Period) -> str:
    """Período para pessoas: `end` é exclusivo, então mostra o último dia incluído."""
    if period.days == 1:
        return format_date(period.start)
    last = date.fromordinal(period.end.toordinal() - 1)
    return f"{format_date(period.start)} a {format_date(last)}"
