"""Cost Anomaly Detection (SPEC §6).

- Cliente em `us-east-1`, o mesmo da Cost Explorer; cada página é cobrada como
  chamada da Cost Explorer e passa pelo orçamento e pelo cache.
- Sem monitors configurados a AWS não devolve nada: quem chama cai para a
  baseline própria e avisa. Nenhum monitor é criado aqui (SPEC §5, regra 12).
- `Impact` e `RootCauses` vêm como `double`; viram `Decimal` pelo texto.
- Anomalias marcadas pelo usuário como "não é anomalia" (`Feedback = NO`) ficam fora.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from secforge_finops.analysis.formatting import mask_account
from secforge_finops.analysis.money import percent
from secforge_finops.cache.store import TTL_CURRENT_DAY
from secforge_finops.collectors.cost_explorer import CostExplorerCollector
from secforge_finops.models import Anomaly, Contributor, Money, Period

MAX_ROOT_CAUSES = 10


@dataclass(frozen=True)
class Monitor:
    arn: str
    name: str
    monitor_type: str


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def _money(amount: Decimal | None, currency: str) -> Money | None:
    return None if amount is None else Money(amount=amount, currency=currency)


def _day(text: str) -> date:
    # A AWS usa "AAAA-MM-DD"; aceitamos também carimbo ISO com hora.
    return date.fromisoformat(text[:10])


def _root_cause_label(cause: Mapping[str, Any]) -> str:
    parts = [
        cause.get("Service"),
        cause.get("UsageType"),
        cause.get("Region"),
        mask_account(str(cause["LinkedAccount"])) if cause.get("LinkedAccount") else None,
    ]
    return " / ".join(str(part) for part in parts if part)[:300] or "(sem detalhe)"


Dimension = Literal["service", "usage_type", "region", "account", "combined"]
_DIMENSIONS: dict[str, Dimension] = {
    "Service": "service",
    "UsageType": "usage_type",
    "Region": "region",
    "LinkedAccount": "account",
}


def _dimension(cause: Mapping[str, Any]) -> Dimension:
    present = [key for key in _DIMENSIONS if cause.get(key)]
    if len(present) != 1:
        return "combined" if present else "service"
    return _DIMENSIONS[present[0]]


def _shared(causes: list[Mapping[str, Any]], key: str) -> str | None:
    values = {str(cause[key]) for cause in causes if cause.get(key)}
    return values.pop() if len(values) == 1 else None


def parse_anomaly(raw: Mapping[str, Any], *, today: date, currency: str = "USD") -> Anomaly:
    impact = raw.get("Impact", {})
    total_impact = _decimal(impact.get("TotalImpact")) or Decimal(0)
    actual = _decimal(impact.get("TotalActualSpend"))
    expected = _decimal(impact.get("TotalExpectedSpend"))
    if actual is None and expected is not None:
        actual = expected + total_impact
    if expected is None and actual is not None:
        expected = actual - total_impact
    actual = actual if actual is not None else total_impact
    expected = expected if expected is not None else Decimal(0)
    pct = _decimal(impact.get("TotalImpactPercentage"))
    if pct is None:
        pct = percent(total_impact, expected)

    start = _day(str(raw["AnomalyStartDate"]))
    end_text = raw.get("AnomalyEndDate")
    last = _day(str(end_text)) if end_text else max(start, today - timedelta(days=1))
    causes: list[Mapping[str, Any]] = list(raw.get("RootCauses") or [])[:MAX_ROOT_CAUSES]
    contributors = []
    for index, cause in enumerate(causes, start=1):
        contribution = _decimal((cause.get("Impact") or {}).get("Contribution"))
        contributors.append(
            Contributor(
                id=f"c{index}",
                label=_root_cause_label(cause),
                dimension=_dimension(cause),
                impact=_money(contribution, currency),
                share_pct=None if contribution is None else percent(contribution, total_impact),
            )
        )
    account = _shared(causes, "LinkedAccount")
    return Anomaly(
        id=str(raw["AnomalyId"])[:128],
        source="aws",
        period=Period(start=start, end=max(last, start) + timedelta(days=1)),
        expected=Money(amount=expected, currency=currency),
        actual=Money(amount=actual, currency=currency),
        impact=Money(amount=total_impact, currency=currency),
        impact_pct=pct,
        service=_shared(causes, "Service") or raw.get("DimensionValue") or None,
        account_id=account if account and account.isdigit() and len(account) == 12 else None,
        region=_shared(causes, "Region"),
        contributors=tuple(contributors),
    )


class AnomalyCollector:
    def __init__(self, cost_explorer: CostExplorerCollector, *, today: date) -> None:
        self._ce = cost_explorer
        self._today = today

    def monitors(self) -> list[Monitor]:
        pages = self._ce.paged(
            "GetAnomalyMonitors",
            self._ce.client.get_anomaly_monitors,
            {},
            TTL_CURRENT_DAY,
        )
        return [
            Monitor(
                arn=str(item["MonitorArn"]),
                name=str(item.get("MonitorName", "")),
                monitor_type=str(item.get("MonitorType", "")),
            )
            for page in pages
            for item in page.get("AnomalyMonitors", [])
            if item.get("MonitorArn")
        ]

    def anomalies(self, period: Period) -> list[Anomaly]:
        """Anomalias que começam no período (`end` exclusivo, como em `Period`)."""
        request = {
            "DateInterval": {
                "StartDate": period.start.isoformat(),
                "EndDate": (period.end - timedelta(days=1)).isoformat(),
            }
        }
        pages = self._ce.paged(
            "GetAnomalies", self._ce.client.get_anomalies, request, TTL_CURRENT_DAY
        )
        return [
            parse_anomaly(item, today=self._today)
            for page in pages
            for item in page.get("Anomalies", [])
            if item.get("Feedback") != "NO"
        ]
