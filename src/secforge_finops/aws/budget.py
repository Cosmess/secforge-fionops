"""Orçamento de chamadas pagas por execução (SPEC §6).

Cada requisição da Cost Explorer é cobrada, e o `GetMetricData` do CloudWatch é
cobrado por métrica. Todo collector pede permissão ao orçamento **antes** de
chamar a AWS; acertos de cache são contados à parte e não consomem orçamento.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum


class PaidApi(StrEnum):
    COST_EXPLORER = "cost_explorer"
    CLOUDWATCH_METRICS = "cloudwatch_metrics"


LABELS: dict[PaidApi, str] = {
    PaidApi.COST_EXPLORER: "Cost Explorer",
    PaidApi.CLOUDWATCH_METRICS: "CloudWatch GetMetricData (métricas)",
}


class BudgetExceededError(Exception):
    """O limite de chamadas pagas desta execução acabou."""

    def __init__(self, api: PaidApi, limit: int) -> None:
        self.api = api
        self.limit = limit
        super().__init__(
            f"limite de {limit} chamadas pagas de {LABELS[api]} por execução atingido. "
            "Aumente aws.ce_max_calls_per_run (ou cloudwatch_max_metrics_per_run) "
            "na configuração, ou rode de novo mais tarde para aproveitar o cache."
        )


@dataclass
class CallBudget:
    limits: dict[PaidApi, int]
    used: Counter[PaidApi] = field(default_factory=Counter)
    cache_hits: Counter[PaidApi] = field(default_factory=Counter)

    def charge(self, api: PaidApi, units: int = 1) -> None:
        """Reserva `units` antes da chamada; falha sem chamar se passar do limite."""
        if units < 1:
            msg = "units precisa ser positivo"
            raise ValueError(msg)
        limit = self.limits.get(api, 0)
        if self.used[api] + units > limit:
            raise BudgetExceededError(api, limit)
        self.used[api] += units

    def record_cache_hit(self, api: PaidApi) -> None:
        self.cache_hits[api] += 1

    def summary(self) -> str:
        """Linha para o fim da execução, sempre com a Cost Explorer."""
        apis = [PaidApi.COST_EXPLORER] + [
            api for api in PaidApi if api is not PaidApi.COST_EXPLORER and self.used[api]
        ]
        parts = [f"{LABELS[api]} {self.used[api]} (cache: {self.cache_hits[api]})" for api in apis]
        return "Chamadas pagas nesta execução: " + "; ".join(parts)

    def as_dict(self) -> dict[str, dict[str, int]]:
        return {
            api.value: {"paid": self.used[api], "cache_hits": self.cache_hits[api]}
            for api in PaidApi
        }
