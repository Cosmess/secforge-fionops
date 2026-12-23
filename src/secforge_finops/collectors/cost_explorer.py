"""Collector da Cost Explorer (SPEC §6).

Respeita os gotchas da AWS:

- cliente em `us-east-1` (criado em `aws/session.py`);
- `End` é exclusivo (`Period` já modela assim);
- com `GroupBy`, `Total` vem vazio: as linhas saem dos grupos e a soma é feita
  em `analysis/`;
- tipo de cobrança filtrado por `RECORD_TYPE`, nunca `CHARGE_TYPE`;
- `Amount` é texto e vira `Decimal`;
- paginação por `NextPageToken`;
- cada página é uma chamada paga: passa pelo orçamento e pelo cache.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Literal

from botocore.exceptions import BotoCoreError, ClientError

from secforge_finops.aws.budget import CallBudget, PaidApi
from secforge_finops.aws.pagination import PaginationError, iterate_pages
from secforge_finops.cache.store import (
    TTL_CLOSED_DAYS,
    TTL_CURRENT_DAY,
    TTL_DIMENSIONS,
    CacheStore,
    cache_key,
)
from secforge_finops.config import CostMetric
from secforge_finops.models import CostRecord, Money, Period

if TYPE_CHECKING:
    from mypy_boto3_ce import CostExplorerClient

Granularity = Literal["DAILY", "MONTHLY"]
GroupDimension = Literal["SERVICE", "LINKED_ACCOUNT", "REGION", "USAGE_TYPE"]

# A GetCostForecast usa outra grafia para as mesmas métricas.
FORECAST_METRIC: dict[str, str] = {
    "UnblendedCost": "UNBLENDED_COST",
    "NetUnblendedCost": "NET_UNBLENDED_COST",
    "AmortizedCost": "AMORTIZED_COST",
    "NetAmortizedCost": "NET_AMORTIZED_COST",
    "BlendedCost": "BLENDED_COST",
}

UNTAGGED = "(sem tag)"

_ACTIONABLE: dict[str, str] = {
    "AccessDeniedException": (
        "acesso negado à Cost Explorer. A identidade precisa das ações ce:* da "
        "reader-policy.json (gerada por `secforge-finops init` em ~/.secforge-finops/iam/), "
        "e em AWS Organizations deve ser a conta de gerenciamento ou ter acesso delegado "
        "ao Billing."
    ),
    "DataUnavailableException": (
        "a Cost Explorer ainda não tem dados para o período. Se ela acabou de ser "
        "ativada, os dados levam até 24 h para aparecer."
    ),
    "LimitExceededException": (
        "a Cost Explorer limitou a taxa de chamadas mesmo após novas tentativas. "
        "Tente de novo em alguns minutos; o cache evita repetir o que já foi lido."
    ),
    "BillExpirationException": "o período pedido é antigo demais para a Cost Explorer.",
    "RequestChangedException": "os parâmetros mudaram entre páginas; rode de novo.",
}


class CostExplorerError(Exception):
    """Erro da Cost Explorer traduzido para uma mensagem acionável."""

    def __init__(self, operation: str, code: str, detail: str) -> None:
        self.operation = operation
        self.code = code
        hint = _ACTIONABLE.get(code, detail)
        super().__init__(f"{operation}: {hint} [{code}]")


@dataclass(frozen=True)
class GroupBy:
    """Agrupamento: uma dimensão da Cost Explorer ou uma tag de alocação."""

    kind: Literal["DIMENSION", "TAG"]
    key: str

    @classmethod
    def dimension(cls, key: GroupDimension) -> GroupBy:
        return cls("DIMENSION", key)

    @classmethod
    def tag(cls, key: str) -> GroupBy:
        return cls("TAG", key)

    def as_request(self) -> dict[str, str]:
        return {"Type": self.kind, "Key": self.key}


@dataclass(frozen=True)
class Forecast:
    period: Period
    amount: Money


def build_filter(
    *,
    exclude_record_types: Sequence[str] = (),
    accounts: Sequence[str] = (),
    services: Sequence[str] = (),
) -> dict[str, Any] | None:
    """Monta o `Filter`. A Cost Explorer exige `And` só com duas ou mais expressões."""
    expressions: list[dict[str, Any]] = []
    if exclude_record_types:
        expressions.append(
            {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": sorted(exclude_record_types)}}}
        )
    if accounts:
        expressions.append({"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": sorted(accounts)}})
    if services:
        expressions.append({"Dimensions": {"Key": "SERVICE", "Values": sorted(services)}})
    if not expressions:
        return None
    if len(expressions) == 1:
        return expressions[0]
    return {"And": expressions}


def _amount(raw: Mapping[str, Any], metric: str) -> Money:
    value = raw.get(metric) or {}
    text = value.get("Amount", "0")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        msg = f"valor inválido da Cost Explorer: {text!r}"
        raise ValueError(msg) from exc
    return Money(amount=amount, currency=value.get("Unit") or "USD")


def _record_for_group(
    period: Period,
    amount: Money,
    group_by: GroupBy,
    key: str,
    *,
    estimated: bool,
) -> CostRecord:
    if group_by.kind == "TAG":
        # A AWS devolve "chave$valor"; sem valor, "chave$".
        _, _, value = key.partition("$")
        return CostRecord(
            period=period,
            amount=amount,
            tags={group_by.key: value or UNTAGGED},
            estimated=estimated,
        )
    if group_by.key == "SERVICE":
        return CostRecord(period=period, amount=amount, service=key, estimated=estimated)
    if group_by.key == "LINKED_ACCOUNT":
        return CostRecord(period=period, amount=amount, account_id=key, estimated=estimated)
    if group_by.key == "USAGE_TYPE":
        return CostRecord(period=period, amount=amount, usage_type=key, estimated=estimated)
    return CostRecord(period=period, amount=amount, region=key or None, estimated=estimated)


class CostExplorerCollector:
    def __init__(
        self,
        client: CostExplorerClient,
        *,
        cache: CacheStore,
        budget: CallBudget,
        clock: Callable[[], datetime],
        scope: str,
    ) -> None:
        self._client = client
        self._cache = cache
        self._budget = budget
        self._clock = clock
        self._scope = scope

    def _today(self) -> date:
        return self._clock().date()

    def _cost_ttl(self, period: Period) -> timedelta:
        return TTL_CLOSED_DAYS if period.end <= self._today() else TTL_CURRENT_DAY

    @property
    def client(self) -> CostExplorerClient:
        return self._client

    def paged(
        self,
        operation: str,
        call: Callable[..., Mapping[str, Any]],
        request: Mapping[str, Any],
        ttl: timedelta,
    ) -> list[dict[str, Any]]:
        """Todas as páginas de uma operação paga, pelo cache e pelo orçamento."""
        key = cache_key(operation, request, self._scope)
        cached = self._cache.get(key)
        if cached is not None:
            self._budget.record_cache_hit(PaidApi.COST_EXPLORER)
            return list(cached)
        pages: list[dict[str, Any]] = []
        try:
            for page in iterate_pages(
                call, request, before_page=lambda: self._budget.charge(PaidApi.COST_EXPLORER)
            ):
                pages.append({k: v for k, v in page.items() if k != "ResponseMetadata"})
        except ClientError as exc:
            error = exc.response.get("Error", {})
            raise CostExplorerError(
                operation, error.get("Code", "Unknown"), error.get("Message", str(exc))
            ) from exc
        except (BotoCoreError, PaginationError) as exc:
            raise CostExplorerError(operation, type(exc).__name__, str(exc)) from exc
        self._cache.put(key, operation, pages, ttl)
        return pages

    def cost_and_usage(
        self,
        period: Period,
        *,
        granularity: Granularity = "MONTHLY",
        metric: CostMetric = "UnblendedCost",
        group_by: GroupBy | None = None,
        exclude_record_types: Sequence[str] = (),
        accounts: Sequence[str] = (),
        services: Sequence[str] = (),
    ) -> list[CostRecord]:
        request: dict[str, Any] = {
            "TimePeriod": {"Start": period.start.isoformat(), "End": period.end.isoformat()},
            "Granularity": granularity,
            "Metrics": [metric],
        }
        if group_by is not None:
            request["GroupBy"] = [group_by.as_request()]
        expression = build_filter(
            exclude_record_types=exclude_record_types, accounts=accounts, services=services
        )
        if expression is not None:
            request["Filter"] = expression

        pages = self.paged(
            "GetCostAndUsage", self._client.get_cost_and_usage, request, self._cost_ttl(period)
        )
        return list(self._parse_results(pages, metric, group_by))

    def _parse_results(
        self, pages: Iterable[Mapping[str, Any]], metric: str, group_by: GroupBy | None
    ) -> Iterable[CostRecord]:
        for page in pages:
            for result in page.get("ResultsByTime", []):
                span = result["TimePeriod"]
                period = Period(
                    start=date.fromisoformat(span["Start"]), end=date.fromisoformat(span["End"])
                )
                estimated = bool(result.get("Estimated", False))
                if group_by is None:
                    yield CostRecord(
                        period=period,
                        amount=_amount(result.get("Total", {}), metric),
                        estimated=estimated,
                    )
                    continue
                for group in result.get("Groups", []):
                    keys = group.get("Keys") or [""]
                    yield _record_for_group(
                        period,
                        _amount(group.get("Metrics", {}), metric),
                        group_by,
                        keys[0],
                        estimated=estimated,
                    )

    def forecast(
        self,
        period: Period,
        *,
        metric: CostMetric = "UnblendedCost",
        exclude_record_types: Sequence[str] = (),
        accounts: Sequence[str] = (),
    ) -> Forecast:
        """Previsão para o período (o início não pode ser anterior a hoje)."""
        request: dict[str, Any] = {
            "TimePeriod": {"Start": period.start.isoformat(), "End": period.end.isoformat()},
            "Metric": FORECAST_METRIC[metric],
            "Granularity": "MONTHLY",
        }
        expression = build_filter(exclude_record_types=exclude_record_types, accounts=accounts)
        if expression is not None:
            request["Filter"] = expression
        pages = self.paged(
            "GetCostForecast", self._client.get_cost_forecast, request, TTL_CURRENT_DAY
        )
        total = pages[0].get("Total", {}) if pages else {}
        amount = Money(
            amount=Decimal(total.get("Amount", "0")), currency=total.get("Unit") or "USD"
        )
        return Forecast(period=period, amount=amount)

    def dimension_values(self, dimension: str, period: Period) -> list[str]:
        """Valores válidos de uma dimensão, para filtros que precisam bater exatamente."""
        request = {
            "TimePeriod": {"Start": period.start.isoformat(), "End": period.end.isoformat()},
            "Dimension": dimension,
        }
        pages = self.paged(
            "GetDimensionValues", self._client.get_dimension_values, request, TTL_DIMENSIONS
        )
        return sorted({item["Value"] for page in pages for item in page.get("DimensionValues", [])})

    def tag_keys(self, period: Period) -> list[str]:
        """Chaves de tag ativadas para alocação de custo no período."""
        request = {"TimePeriod": {"Start": period.start.isoformat(), "End": period.end.isoformat()}}
        pages = self.paged("GetTags", self._client.get_tags, request, TTL_DIMENSIONS)
        return sorted({tag for page in pages for tag in page.get("Tags", [])})
