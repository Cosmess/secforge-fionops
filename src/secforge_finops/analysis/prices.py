"""Preços de referência para estimar economia mensal (ADR-0009).

São preços públicos sob demanda de `us-east-1`, em USD, usados só para
**estimar** quanto um recurso parado custa por mês. Não são a fatura: variam por
região e mudam com o tempo. O operador pode sobrescrever qualquer valor em
`waste.prices` na configuração. Fonte: tabelas públicas de preços da AWS (EBS,
NAT Gateway, IPv4 público, Elastic Load Balancing) na versão conhecida pelo
projeto em 2026-12, **não** conferida contra a Price List API. Confira os
valores da sua região e ajuste `waste.prices`; revisar a cada release.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

HOURS_PER_MONTH = Decimal(730)

DEFAULT_PRICES: dict[str, Decimal] = {
    # EBS, por GB-mês
    "ebs.gp3.gb_month": Decimal("0.08"),
    "ebs.gp2.gb_month": Decimal("0.10"),
    "ebs.io1.gb_month": Decimal("0.125"),
    "ebs.io2.gb_month": Decimal("0.125"),
    "ebs.st1.gb_month": Decimal("0.045"),
    "ebs.sc1.gb_month": Decimal("0.015"),
    "ebs.standard.gb_month": Decimal("0.05"),
    # Snapshot EBS (camada standard), por GB-mês
    "ebs.snapshot.gb_month": Decimal("0.05"),
    # IPv4 público (inclui Elastic IP sem uso), por hora
    "ipv4.public.hour": Decimal("0.005"),
    # NAT Gateway, por hora (sem o custo por GB processado)
    "nat.hour": Decimal("0.045"),
    # Load balancers, por hora (sem LCU/NLCU)
    "elb.application.hour": Decimal("0.0225"),
    "elb.network.hour": Decimal("0.0225"),
    "elb.gateway.hour": Decimal("0.0125"),
    "elb.classic.hour": Decimal("0.025"),
}


class PriceBook:
    def __init__(self, overrides: Mapping[str, Decimal] | None = None) -> None:
        self._prices = {**DEFAULT_PRICES, **(overrides or {})}

    def get(self, key: str) -> Decimal | None:
        return self._prices.get(key)

    def monthly_from_hourly(self, key: str) -> Decimal | None:
        hourly = self.get(key)
        return None if hourly is None else hourly * HOURS_PER_MONTH

    def ebs_monthly(self, volume_type: str, size_gb: int) -> Decimal | None:
        price = self.get(f"ebs.{volume_type}.gb_month")
        return None if price is None else price * size_gb
