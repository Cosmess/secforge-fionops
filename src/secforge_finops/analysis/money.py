"""Operações de dinheiro: arredondamento e conversão só para exibição."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_HALF_EVEN, Decimal

from secforge_finops.models import Money

CENT = Decimal("0.01")


def round_money(money: Money) -> Money:
    return Money(
        amount=money.amount.quantize(CENT, rounding=ROUND_HALF_EVEN), currency=money.currency
    )


def total(values: Iterable[Money], currency: str = "USD") -> Money:
    result = Money.zero(currency)
    for value in values:
        result = result + value
    return result


def convert(money: Money, rate: Decimal, to: str) -> Money:
    """Converte com uma taxa informada pelo operador. Não busca câmbio na rede."""
    if rate <= 0:
        msg = "a taxa de câmbio precisa ser positiva"
        raise ValueError(msg)
    if money.currency == to:
        return money
    return Money(amount=money.amount * rate, currency=to)


def percent(part: Decimal, whole: Decimal) -> Decimal | None:
    """`part / whole * 100`, ou `None` quando `whole` é zero."""
    if whole == 0:
        return None
    return part / whole * 100
