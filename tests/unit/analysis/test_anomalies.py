"""Baseline própria, unificação com a AWS e valores dos placeholders."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from secforge_finops.analysis.anomalies import (
    Thresholds,
    anomaly_values,
    detect_baseline,
    has_history,
    merge,
    rank,
    report_values,
    robust_stats,
    robust_z,
    usage_contributors,
    window_for,
)
from secforge_finops.models import Anomaly, CostRecord, Money, Period

TODAY = date(2026, 12, 22)
WINDOW, DETECTION, BASELINE = window_for(TODAY, days=30, detection_days=3)
THRESHOLDS = Thresholds(
    min_impact=Money(amount=Decimal(20)), min_impact_pct=Decimal(15), z_threshold=Decimal("3.5")
)
EC2 = "Amazon Elastic Compute Cloud - Compute"
S3 = "Amazon Simple Storage Service"


def day_record(
    day: date, amount: str, *, service: str | None = None, usage: str | None = None
) -> CostRecord:
    return CostRecord(
        period=Period(start=day, end=day + timedelta(days=1)),
        amount=Money(amount=Decimal(amount)),
        service=service,
        usage_type=usage,
    )


def history(service: str, values: dict[date, str], default: str = "100") -> list[CostRecord]:
    records = []
    day = BASELINE.start
    while day < DETECTION.end:
        records.append(day_record(day, values.get(day, default), service=service))
        day += timedelta(days=1)
    return records


def test_windows_use_only_closed_days() -> None:
    assert Period(start=date(2026, 12, 19), end=TODAY) == DETECTION
    assert Period(start=date(2026, 11, 19), end=date(2026, 12, 19)) == BASELINE
    assert Period(start=date(2026, 11, 22), end=TODAY) == WINDOW


def test_robust_stats_and_z() -> None:
    center, mad = robust_stats([Decimal(v) for v in ("10", "11", "9", "10", "50")])
    assert (center, mad) == (Decimal(10), Decimal(1))
    assert robust_z(Decimal(50), center, mad) == Decimal("0.6745") * 40
    assert robust_z(Decimal(5), Decimal(5), Decimal(0)) == 0
    assert robust_z(Decimal(6), Decimal(5), Decimal(0)) is None


def test_spike_becomes_one_anomaly_per_run_of_days() -> None:
    spike = {date(2026, 12, 20): "400", date(2026, 12, 21): "380"}
    records = history(EC2, spike) + history(S3, {})
    found = detect_baseline(records, baseline=BASELINE, detection=DETECTION, thresholds=THRESHOLDS)
    assert len(found) == 1
    anomaly = found[0]
    assert anomaly.service == EC2
    assert anomaly.period == Period(start=date(2026, 12, 20), end=TODAY)
    assert anomaly.expected.amount == Decimal(200)
    assert anomaly.actual.amount == Decimal(780)
    assert anomaly.impact.amount == Decimal(580)
    assert anomaly.impact_pct == Decimal(290)
    assert anomaly.source == "baseline"


def test_noise_within_mad_is_not_flagged() -> None:
    noisy = {BASELINE.start + timedelta(days=i): str(90 + (i % 5) * 5) for i in range(30)}
    noisy[date(2026, 12, 21)] = "112"
    records = history(EC2, noisy)
    assert (
        detect_baseline(records, baseline=BASELINE, detection=DETECTION, thresholds=THRESHOLDS)
        == []
    )


def test_new_service_is_flagged_and_passes_without_percentage() -> None:
    records = [*history(EC2, {}), day_record(date(2026, 12, 21), "75", service="Amazon Bedrock")]
    found = detect_baseline(records, baseline=BASELINE, detection=DETECTION, thresholds=THRESHOLDS)
    assert [item.service for item in found] == ["Amazon Bedrock"]
    assert found[0].impact_pct is None
    kept, dropped = rank(found, THRESHOLDS)
    assert (len(kept), dropped) == (1, 0)


def test_thresholds_drop_small_anomalies() -> None:
    small = {date(2026, 12, 21): "110"}  # +10: abaixo de US$ 20
    found = detect_baseline(
        history(EC2, small, default="100"),
        baseline=BASELINE,
        detection=DETECTION,
        thresholds=THRESHOLDS,
    )
    kept, dropped = rank(found, THRESHOLDS)
    assert kept == []
    assert dropped == 1


def test_history_requirement() -> None:
    assert has_history(history(EC2, {}), BASELINE)
    assert not has_history([day_record(BASELINE.start, "5", service=EC2)], BASELINE)


def aws_anomaly(service: str, start: date, end: date, impact: str = "300") -> Anomaly:
    return Anomaly(
        id="aws-1",
        source="aws",
        period=Period(start=start, end=end),
        expected=Money(amount=Decimal(100)),
        actual=Money(amount=Decimal(100) + Decimal(impact)),
        impact=Money(amount=Decimal(impact)),
        impact_pct=Decimal(300),
        service=service,
    )


def test_merge_prefers_aws_and_notes_baseline() -> None:
    records = history(EC2, {date(2026, 12, 21): "500"})
    baseline_found = detect_baseline(
        records, baseline=BASELINE, detection=DETECTION, thresholds=THRESHOLDS
    )
    aws = [aws_anomaly(EC2, date(2026, 12, 20), TODAY)]
    merged = merge(aws, baseline_found)
    assert len(merged) == 1
    assert merged[0].source == "aws"
    assert merged[0].notes == ("também detectada pela baseline própria",)


def test_merge_keeps_baseline_for_other_service_or_days() -> None:
    records = history(EC2, {date(2026, 12, 21): "500"})
    baseline_found = detect_baseline(
        records, baseline=BASELINE, detection=DETECTION, thresholds=THRESHOLDS
    )
    aws = [
        aws_anomaly(S3, date(2026, 12, 20), TODAY),
        aws_anomaly(EC2, date(2026, 12, 1), date(2026, 12, 3)),
    ]
    assert len(merge(aws, baseline_found)) == 3


def test_rank_orders_by_impact() -> None:
    first = aws_anomaly(EC2, date(2026, 12, 20), TODAY, impact="50")
    second = aws_anomaly(S3, date(2026, 12, 20), TODAY, impact="500").model_copy(
        update={"id": "aws-2"}
    )
    kept, _ = rank([first, second], THRESHOLDS)
    assert [item.id for item in kept] == ["aws-2", "aws-1"]


def test_usage_contributors_rank_by_increase() -> None:
    anomaly = aws_anomaly(EC2, date(2026, 12, 21), TODAY, impact="200")
    records = []
    day = BASELINE.start
    while day < TODAY:
        records.append(day_record(day, "50", usage="BoxUsage:t3.large"))
        nat = "160" if day == date(2026, 12, 21) else "10"
        records.append(day_record(day, nat, usage="NatGateway-Bytes"))
        day += timedelta(days=1)
    contributors = usage_contributors(records, anomaly=anomaly, baseline=BASELINE)
    assert [item.label for item in contributors] == ["NatGateway-Bytes"]
    assert contributors[0].impact == Money(amount=Decimal(150))
    assert contributors[0].share_pct == Decimal(75)


@pytest.mark.parametrize("key", ["impact", "expected", "c1.label", "c1.share"])
def test_anomaly_values_are_formatted(key: str) -> None:
    anomaly = aws_anomaly(EC2, date(2026, 12, 21), TODAY).model_copy(
        update={
            "contributors": usage_contributors(
                [day_record(date(2026, 12, 21), "150", usage="NatGateway-Bytes")],
                anomaly=aws_anomaly(EC2, date(2026, 12, 21), TODAY),
                baseline=BASELINE,
            )
        }
    )
    values = anomaly_values(anomaly, [])
    assert key in values
    assert values["impact"] == "US$ 300,00"
    assert values["start"] == values["end"] == "21/12/2026"


def test_report_values() -> None:
    anomaly = aws_anomaly(EC2, date(2026, 12, 21), TODAY)
    values = report_values([anomaly], WINDOW, anomaly.impact)
    assert values["count"] == "1"
    assert values["top[0].service"] == EC2
    assert values["total_impact"] == "US$ 300,00"
    assert values["window_end"] == "21/12/2026"
