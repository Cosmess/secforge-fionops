"""Anomalias: baseline própria, unificação com a AWS e valores para placeholders.

Baseline (SPEC §4): para cada serviço, a mediana e o MAD (desvio absoluto
mediano) do custo diário nos dias de referência. Um dia recente é anômalo quando
o z-score robusto `0,6745 · (x - mediana) / MAD` passa do limite e o gasto subiu.
Dias anômalos seguidos viram uma anomalia só. Com MAD zero (gasto constante ou
serviço novo), qualquer alta conta, e quem decide são os mínimos de impacto.

Só altas de gasto viram anomalia; quedas não são desperdício.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from statistics import median
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict

from secforge_finops.analysis.formatting import (
    format_date,
    format_datetime,
    format_money,
    format_pct,
    mask_account,
)
from secforge_finops.analysis.money import percent
from secforge_finops.models import (
    Anomaly,
    AnomalyExplanation,
    Contributor,
    CostRecord,
    Money,
    Period,
    TrailEvent,
)

Z_FACTOR = Decimal("0.6745")
MIN_HISTORY_DAYS = 7
MAX_CONTRIBUTORS = 5
UNKNOWN_SERVICE = "(sem serviço)"


class Thresholds(BaseModel):
    model_config = ConfigDict(frozen=True)

    min_impact: Money
    min_impact_pct: Decimal
    z_threshold: Decimal


class AnomalyReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    generated_at: AwareDatetime
    timezone: str
    window: Period
    """Janela em que as anomalias da AWS foram buscadas."""
    detection: Period
    """Dias avaliados pela baseline própria."""
    baseline: Period
    sources: tuple[str, ...]
    anomalies: tuple[Anomaly, ...]
    below_minimum: int = 0
    min_impact_usd: Decimal = Decimal(0)
    min_impact_pct: Decimal = Decimal(0)
    explanations: dict[str, AnomalyExplanation] = {}
    events: dict[str, tuple[TrailEvent, ...]] = {}
    summary: str | None = None
    notes: tuple[str, ...] = ()
    partial: bool = False
    llm: dict[str, Any] | None = None
    paid_calls: dict[str, dict[str, int]] = {}

    @property
    def total_impact(self) -> Money:
        total = Money.zero()
        for anomaly in self.anomalies:
            total = total + anomaly.impact
        return total


def _days(period: Period) -> list[date]:
    return [period.start + timedelta(days=offset) for offset in range(period.days)]


def daily_series(
    records: Iterable[CostRecord], key: str = "service"
) -> dict[str, dict[date, Decimal]]:
    """Custo por dia, por serviço (ou tipo de uso). Dia sem linha conta como zero."""
    series: dict[str, dict[date, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for record in records:
        label = getattr(record, key) or UNKNOWN_SERVICE
        series[label][record.period.start] += record.amount.amount
    return series


def robust_stats(values: Sequence[Decimal]) -> tuple[Decimal, Decimal]:
    """Mediana e MAD."""
    center = Decimal(median(values))
    mad = Decimal(median([abs(value - center) for value in values]))
    return center, mad


def robust_z(value: Decimal, center: Decimal, mad: Decimal) -> Decimal | None:
    """z-score robusto; `None` quando o MAD é zero e o valor está acima da mediana."""
    if mad == 0:
        return None if value > center else Decimal(0)
    return Z_FACTOR * (value - center) / mad


def has_history(records: Iterable[CostRecord], baseline: Period) -> bool:
    days_with_cost = {
        record.period.start
        for record in records
        if baseline.start <= record.period.start < baseline.end and record.amount.amount != 0
    }
    return len(days_with_cost) >= MIN_HISTORY_DAYS


def _baseline_id(service: str, start: date) -> str:
    digest = hashlib.sha256(f"{service}|{start.isoformat()}".encode()).hexdigest()[:16]
    return f"baseline-{digest}"


def _runs(days: Sequence[date]) -> list[list[date]]:
    runs: list[list[date]] = []
    for day in days:
        if runs and runs[-1][-1] + timedelta(days=1) == day:
            runs[-1].append(day)
        else:
            runs.append([day])
    return runs


def detect_baseline(
    records: Sequence[CostRecord],
    *,
    baseline: Period,
    detection: Period,
    thresholds: Thresholds,
    currency: str = "USD",
) -> list[Anomaly]:
    series = daily_series(records)
    reference_days = _days(baseline)
    recent_days = _days(detection)
    found: list[Anomaly] = []
    for service, by_day in sorted(series.items()):
        reference = [by_day.get(day, Decimal(0)) for day in reference_days]
        center, mad = robust_stats(reference)
        flagged = []
        for day in recent_days:
            value = by_day.get(day, Decimal(0))
            z = robust_z(value, center, mad)
            if value > center and (z is None or z > thresholds.z_threshold):
                flagged.append(day)
        for run in _runs(flagged):
            actual = sum((by_day.get(day, Decimal(0)) for day in run), Decimal(0))
            expected = center * len(run)
            impact = actual - expected
            found.append(
                Anomaly(
                    id=_baseline_id(service, run[0]),
                    source="baseline",
                    period=Period(start=run[0], end=run[-1] + timedelta(days=1)),
                    expected=Money(amount=expected, currency=currency),
                    actual=Money(amount=actual, currency=currency),
                    impact=Money(amount=impact, currency=currency),
                    impact_pct=percent(impact, expected),
                    service=None if service == UNKNOWN_SERVICE else service,
                )
            )
    return found


def meets_thresholds(anomaly: Anomaly, thresholds: Thresholds) -> bool:
    if anomaly.impact < thresholds.min_impact:
        return False
    # Sem gasto esperado (serviço novo) o percentual não existe: vale só o valor.
    return anomaly.impact_pct is None or anomaly.impact_pct >= thresholds.min_impact_pct


def _overlap(first: Period, second: Period) -> bool:
    return first.start < second.end and second.start < first.end


def merge(aws: Sequence[Anomaly], baseline: Sequence[Anomaly]) -> list[Anomaly]:
    """A da AWS prevalece; a da baseline sobre o mesmo serviço e dias vira nota."""
    merged = list(aws)
    for candidate in baseline:
        match = next(
            (
                index
                for index, existing in enumerate(merged)
                if existing.source == "aws"
                and existing.service == candidate.service
                and _overlap(existing.period, candidate.period)
            ),
            None,
        )
        if match is None:
            merged.append(candidate)
            continue
        existing = merged[match]
        note = "também detectada pela baseline própria"
        if note not in existing.notes:
            merged[match] = existing.model_copy(update={"notes": (*existing.notes, note)})
    return merged


def rank(anomalies: Iterable[Anomaly], thresholds: Thresholds) -> tuple[list[Anomaly], int]:
    """Filtra pelos mínimos e ordena por impacto. Devolve também quantas ficaram fora."""
    kept: list[Anomaly] = []
    dropped = 0
    for anomaly in anomalies:
        if meets_thresholds(anomaly, thresholds):
            kept.append(anomaly)
        else:
            dropped += 1
    kept.sort(key=lambda item: (-item.impact.amount, item.period.start, item.id))
    return kept, dropped


def usage_contributors(
    records: Sequence[CostRecord], *, anomaly: Anomaly, baseline: Period
) -> tuple[Contributor, ...]:
    """Tipos de uso que mais subiram no período da anomalia, contra a própria mediana."""
    series = daily_series(records, key="usage_type")
    reference_days = _days(baseline)
    anomaly_days = _days(anomaly.period)
    deltas: list[tuple[Decimal, str]] = []
    for usage_type, by_day in series.items():
        center, _ = robust_stats([by_day.get(day, Decimal(0)) for day in reference_days])
        actual = sum((by_day.get(day, Decimal(0)) for day in anomaly_days), Decimal(0))
        delta = actual - center * len(anomaly_days)
        if delta > 0:
            deltas.append((delta, usage_type))
    deltas.sort(key=lambda item: (-item[0], item[1]))
    currency = anomaly.impact.currency
    return tuple(
        Contributor(
            id=f"c{index}",
            label=usage_type[:300],
            dimension="usage_type",
            impact=Money(amount=delta, currency=currency),
            share_pct=percent(delta, anomaly.impact.amount),
        )
        for index, (delta, usage_type) in enumerate(deltas[:MAX_CONTRIBUTORS], start=1)
    )


def _span(period: Period) -> tuple[str, str]:
    return format_date(period.start), format_date(period.end - timedelta(days=1))


def anomaly_values(anomaly: Anomaly, events: Sequence[TrailEvent]) -> dict[str, str]:
    """Valores já formatados que o analyst pode citar por placeholder (ADR-0004)."""
    start, end = _span(anomaly.period)
    values = {
        "service": anomaly.service or UNKNOWN_SERVICE,
        "start": start,
        "end": end,
        "expected": format_money(anomaly.expected),
        "actual": format_money(anomaly.actual),
        "impact": format_money(anomaly.impact),
        "impact_pct": format_pct(anomaly.impact_pct),
        "region": anomaly.region or "várias regiões",
        "account": mask_account(anomaly.account_id) if anomaly.account_id else "várias contas",
        "source": "AWS Cost Anomaly Detection" if anomaly.source == "aws" else "baseline própria",
    }
    for contributor in anomaly.contributors:
        values[f"{contributor.id}.label"] = contributor.label
        values[f"{contributor.id}.impact"] = (
            format_money(contributor.impact) if contributor.impact else "—"
        )
        values[f"{contributor.id}.share"] = format_pct(contributor.share_pct)
    for index, event in enumerate(events, start=1):
        key = f"e{index}"
        values[f"{key}.name"] = event.name
        values[f"{key}.source"] = event.source
        values[f"{key}.time"] = format_datetime(event.time)
        values[f"{key}.user"] = event.username or "desconhecido"
        values[f"{key}.resource"] = event.resources[0] if event.resources else "—"
    return values


def report_values(
    anomalies: Sequence[Anomaly], window: Period, total_impact: Money
) -> dict[str, str]:
    """Valores para o resumo do reporter (ADR-0004)."""
    start, end = _span(window)
    values = {
        "count": str(len(anomalies)),
        "total_impact": format_money(total_impact),
        "window_start": start,
        "window_end": end,
    }
    for index, anomaly in enumerate(anomalies[:MAX_CONTRIBUTORS]):
        first, last = _span(anomaly.period)
        prefix = f"top[{index}]"
        values[f"{prefix}.service"] = anomaly.service or UNKNOWN_SERVICE
        values[f"{prefix}.impact"] = format_money(anomaly.impact)
        values[f"{prefix}.impact_pct"] = format_pct(anomaly.impact_pct)
        values[f"{prefix}.start"] = first
        values[f"{prefix}.end"] = last
    return values


def window_for(today: date, *, days: int, detection_days: int) -> tuple[Period, Period, Period]:
    """(janela da AWS, dias avaliados pela baseline, dias de referência)."""
    detection = Period(start=today - timedelta(days=detection_days), end=today)
    baseline = Period(start=detection.start - timedelta(days=days), end=detection.start)
    window = Period(start=today - timedelta(days=days), end=today)
    return window, detection, baseline


def trail_window(anomaly: Anomaly, *, now: datetime) -> tuple[datetime, datetime]:
    """Do dia anterior ao início da anomalia até o fim dela (mudanças costumam vir antes)."""
    tz = now.tzinfo
    start = datetime.combine(anomaly.period.start - timedelta(days=1), datetime.min.time(), tz)
    end = datetime.combine(anomaly.period.end, datetime.min.time(), tz)
    return start, min(end, now)
