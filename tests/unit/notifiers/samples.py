"""Relatórios prontos para os testes de notificação, com nomes maliciosos vindos da "AWS"."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from secforge_finops.analysis.anomalies import AnomalyReport
from secforge_finops.analysis.costs import ReportData
from secforge_finops.analysis.run import PartFailure, RunReport
from secforge_finops.analysis.waste import WasteReport
from secforge_finops.models import Anomaly, AnomalyExplanation, FindingKind, Money, Period
from tests.conftest import NOW
from tests.unit.analysis.test_costs import CUR, PREV, rec, report
from tests.unit.analysis.test_waste import finding
from tests.unit.analysis.test_waste import run as consolidate

# Nome de recurso que tenta mencionar o canal, injetar link e quebrar HTML e Markdown.
EVIL = "<!channel> *urgente* [clique](https://evil.example) <script>alert(1)</script> & co"
S3 = "Amazon Simple Storage Service"
EC2 = "Amazon Elastic Compute Cloud - Compute"


def costs() -> ReportData:
    return report(
        [rec(EC2, "1200.50"), rec(S3, "300"), rec(EVIL, "12.34"), rec("AWS Lambda", "1")],
        [rec(EC2, "1000", PREV), rec(S3, "320", PREV)],
        top_n=3,
    )


def anomaly(**extra: Any) -> Anomaly:
    data: dict[str, Any] = {
        "id": "aws-1",
        "source": "aws",
        "period": Period(start=date(2026, 12, 19), end=date(2026, 12, 22)),
        "expected": Money(amount=Decimal(100)),
        "actual": Money(amount=Decimal(430)),
        "impact": Money(amount=Decimal(330)),
        "impact_pct": Decimal(330),
        "service": S3,
        "region": "us-east-1",
    }
    data.update(extra)
    return Anomaly.model_validate(data)


def anomalies(*, explained: bool = True, partial: bool = False) -> AnomalyReport:
    first = anomaly()
    second = anomaly(
        id="baseline-2",
        source="baseline",
        service=EVIL,
        period=Period(start=date(2026, 12, 21), end=date(2026, 12, 22)),
        impact=Money(amount=Decimal(40)),
        actual=Money(amount=Decimal(140)),
        impact_pct=Decimal(40),
    )
    explanations = (
        {
            "aws-1": AnomalyExplanation(
                anomaly_id="aws-1",
                text="O gasto de Amazon Simple Storage Service subiu US$ 330,00 após "
                "PutBucketReplication em 18/12/2026.",
                evidence=("e1",),
                confidence="media",
                model="modelo-falso",
            )
        }
        if explained
        else {}
    )
    return AnomalyReport(
        generated_at=NOW,
        timezone="America/Sao_Paulo",
        window=Period(start=date(2026, 11, 22), end=date(2026, 12, 22)),
        detection=Period(start=date(2026, 12, 19), end=date(2026, 12, 22)),
        baseline=Period(start=date(2026, 11, 19), end=date(2026, 12, 19)),
        sources=("aws", "baseline"),
        anomalies=(first, second),
        explanations=explanations,
        notes=("Cost Anomaly Detection indisponível: timeout",) if partial else (),
        partial=partial,
    )


def waste() -> WasteReport:
    report: WasteReport = consolidate(
        [
            finding(
                FindingKind.EBS_UNATTACHED,
                "80",
                resource_id="vol-1",
                title=f"Volume {EVIL}",
                account_id="111122223333",
                region="us-east-1",
            ),
            finding(FindingKind.EIP_UNASSOCIATED, "13.60", resource_id="eip-1", title="EIP 1"),
        ]
    )
    return report


def run_report(**extra: Any) -> RunReport:
    data: dict[str, Any] = {
        "kind": "weekly",
        "generated_at": NOW,
        "timezone": "America/Sao_Paulo",
        "costs": costs(),
        "anomalies": anomalies(),
        "waste": waste(),
    }
    data.update(extra)
    return RunReport(**data)


def failed_run() -> RunReport:
    return run_report(
        kind="daily",
        anomalies=None,
        waste=None,
        failures=(PartFailure(part="anomalies", message="Cost Explorer: ThrottlingException"),),
    )


__all__ = ["CUR", "EVIL"]
