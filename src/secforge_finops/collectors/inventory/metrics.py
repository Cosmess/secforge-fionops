"""Leitura de métricas do CloudWatch com orçamento (SPEC §6).

`GetMetricData` é cobrado por métrica pedida. Cada consulta é cobrada no
`CallBudget` antes da chamada, em lotes de até 500 (limite da API).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from secforge_finops.aws.budget import PaidApi
from secforge_finops.collectors.inventory.base import ScanContext

MAX_QUERIES_PER_CALL = 500
DAY = 86400


@dataclass(frozen=True)
class MetricQuery:
    key: str
    namespace: str
    metric: str
    dimensions: tuple[tuple[str, str], ...]
    stat: str


def daily_values(
    ctx: ScanContext, queries: Sequence[MetricQuery], *, days: int
) -> dict[str, list[Decimal]]:
    """Valores diários por consulta nos últimos `days` dias fechados."""
    if not queries:
        return {}
    end = ctx.clock().replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=days)
    cloudwatch = ctx.client("cloudwatch")
    results: dict[str, list[Decimal]] = {query.key: [] for query in queries}

    for offset in range(0, len(queries), MAX_QUERIES_PER_CALL):
        batch = list(queries[offset : offset + MAX_QUERIES_PER_CALL])
        ctx.budget.charge(PaidApi.CLOUDWATCH_METRICS, len(batch))
        ids = {f"q{index}": query.key for index, query in enumerate(batch)}
        request = [
            {
                "Id": qid,
                "MetricStat": {
                    "Metric": {
                        "Namespace": query.namespace,
                        "MetricName": query.metric,
                        "Dimensions": [{"Name": n, "Value": v} for n, v in query.dimensions],
                    },
                    "Period": DAY,
                    "Stat": query.stat,
                },
                "ReturnData": True,
            }
            for qid, query in zip(ids, batch, strict=True)
        ]
        token: str | None = None
        while True:
            params: dict[str, object] = {
                "MetricDataQueries": request,
                "StartTime": start,
                "EndTime": end,
            }
            if token:
                params["NextToken"] = token
            page = cloudwatch.get_metric_data(**params)
            for item in page.get("MetricDataResults", []):
                key = ids.get(item["Id"])
                if key is not None:
                    results[key].extend(Decimal(str(value)) for value in item.get("Values", []))
            token = page.get("NextToken")
            if not token:
                break
    return results
