"""Resultado de `secforge-finops run --daily | --weekly`. Funções puras, sem I/O.

Cada parte (custos, anomalias, desperdício) é independente: a falha de uma vira
`PartFailure` e as outras seguem (SPEC §11). Os valores de placeholder do resumo
executivo saem daqui, já formatados (ADR-0004).
"""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict

from secforge_finops.analysis.anomalies import AnomalyReport
from secforge_finops.analysis.costs import ReportData, display_money
from secforge_finops.analysis.formatting import format_money, format_pct, format_span, mask_account
from secforge_finops.analysis.periods import PeriodName
from secforge_finops.analysis.waste import WasteReport

RunKind = Literal["daily", "weekly"]
Part = Literal["aws", "costs", "anomalies", "waste"]

MAX_TOP = 3


class RunPlan(BaseModel):
    """O que cada tipo de execução cobre."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    period: PeriodName
    waste: bool


# Diário: custo do mês e anomalias. Semanal: últimos 7 dias, anomalias e a varredura
# de desperdício, que gasta métricas pagas do CloudWatch e muda pouco de um dia para outro.
PLANS: dict[RunKind, RunPlan] = {
    "daily": RunPlan(period="mtd", waste=False),
    "weekly": RunPlan(period="7d", waste=True),
}


class PartFailure(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    part: Part
    message: str


class RunReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: RunKind
    generated_at: AwareDatetime
    timezone: str
    costs: ReportData | None = None
    anomalies: AnomalyReport | None = None
    waste: WasteReport | None = None
    failures: tuple[PartFailure, ...] = ()
    summary: str | None = None
    notes: tuple[str, ...] = ()
    llm: dict[str, object] | None = None
    paid_calls: dict[str, dict[str, int]] = {}

    @property
    def partial(self) -> bool:
        return bool(
            self.failures
            or (self.anomalies is not None and self.anomalies.partial)
            or (self.waste is not None and self.waste.partial)
        )

    @property
    def alert(self) -> bool:
        return bool(
            (self.anomalies is not None and self.anomalies.anomalies)
            or (self.waste is not None and self.waste.findings)
        )


def run_values(
    costs: ReportData | None, anomalies: AnomalyReport | None, waste: WasteReport | None
) -> dict[str, str]:
    """Placeholders do resumo da execução; só existem os das partes que rodaram."""
    values: dict[str, str] = {}
    if costs is not None:
        values |= {
            "cost_period": format_span(costs.period),
            "cost_total": display_money(costs, costs.total),
            "cost_previous": display_money(costs, costs.previous_total),
            "cost_delta": display_money(costs, costs.delta, signed=True),
            "cost_delta_pct": format_pct(costs.delta_pct, signed=True),
        }
        if costs.month_end_estimate is not None:
            values["cost_estimate"] = display_money(costs, costs.month_end_estimate)
        for index, line in enumerate(costs.lines[:MAX_TOP]):
            name = mask_account(line.key) if costs.group == "account" else line.key
            values[f"svc[{index}].name"] = name
            values[f"svc[{index}].amount"] = display_money(costs, line.amount)
            values[f"svc[{index}].delta_pct"] = format_pct(line.delta_pct, signed=True)
    if anomalies is not None:
        values["anomaly_count"] = str(len(anomalies.anomalies))
        values["anomaly_impact"] = format_money(anomalies.total_impact)
        for index, anomaly in enumerate(anomalies.anomalies[:MAX_TOP]):
            values[f"anomaly[{index}].service"] = anomaly.service or "(sem serviço)"
            values[f"anomaly[{index}].impact"] = format_money(anomaly.impact)
            values[f"anomaly[{index}].impact_pct"] = format_pct(anomaly.impact_pct)
            values[f"anomaly[{index}].period"] = format_span(anomaly.period)
    if waste is not None:
        values["waste_count"] = str(len(waste.findings))
        values["waste_savings"] = format_money(waste.total_savings)
        for index, finding in enumerate(waste.findings[:MAX_TOP]):
            values[f"waste[{index}].title"] = finding.title
            savings = finding.estimated_monthly_savings
            values[f"waste[{index}].savings"] = format_money(savings) if savings else "—"
    return values
