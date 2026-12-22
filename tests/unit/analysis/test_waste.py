from __future__ import annotations

from decimal import Decimal
from typing import Any

from secforge_finops.analysis.waste import consolidate
from secforge_finops.models import Finding, FindingKind, Money
from tests.conftest import NOW

ARN = "arn:aws:ec2:us-east-1:111122223333:volume/vol-1"


def finding(kind: FindingKind, savings: str | None, **extra: Any) -> Finding:
    data: dict[str, Any] = {
        "id": f"{kind.value}-{extra.get('resource_id', 'x')}-{extra.get('source', 'scanner')}",
        "kind": kind,
        "title": extra.pop("title", kind.value),
        "actionable": extra.pop("actionable", False),
        "estimated_monthly_savings": None if savings is None else {"amount": savings},
        **extra,
    }
    return Finding.model_validate(data)


def run(findings: list[Finding], minimum: str = "10") -> Any:
    return consolidate(
        findings,
        min_savings=Money(amount=Decimal(minimum)),
        generated_at=NOW,
        timezone="America/Sao_Paulo",
        scanned=["111122223333/us-east-1"],
    )


def test_sorted_by_savings_and_without_estimate_last() -> None:
    report = run(
        [
            finding(FindingKind.EC2_IDLE, None, resource_id="i-1"),
            finding(FindingKind.NAT_IDLE, "32.85", resource_id="nat-1"),
            finding(FindingKind.EBS_UNATTACHED, "80", resource_id="vol-9"),
        ]
    )
    assert [f.kind for f in report.findings] == [
        FindingKind.EBS_UNATTACHED,
        FindingKind.NAT_IDLE,
        FindingKind.EC2_IDLE,
    ]
    assert report.total_savings.amount == Decimal("112.85")


def test_below_minimum_is_dropped_and_counted() -> None:
    report = run([finding(FindingKind.EIP_UNASSOCIATED, "3.65", resource_id="eip-1")])
    assert report.findings == ()
    assert report.below_minimum == 1


def test_same_resource_is_counted_once_preferring_scanner() -> None:
    own = finding(
        FindingKind.EBS_UNATTACHED,
        "8",
        resource_id="vol-1",
        resource_arn=ARN,
        actionable=True,
    )
    hub = finding(
        FindingKind.HUB_RECOMMENDATION,
        "8.50",
        resource_id="vol-1",
        resource_arn=ARN,
        source="cost_optimization_hub",
    )
    report = run([hub, own], minimum="0")
    assert len(report.findings) == 1
    merged = report.findings[0]
    assert merged.source == "scanner"
    assert merged.details["tambem_recomendado_por"] == "cost_optimization_hub"
    assert report.total_savings.amount == Decimal(8)
    assert report.duplicates_merged == 1


def test_scanner_without_estimate_borrows_aws_estimate() -> None:
    arn = "arn:aws:ec2:us-east-1:111122223333:instance/i-1"
    own = finding(FindingKind.EC2_IDLE, None, resource_id="i-1", resource_arn=arn, actionable=True)
    optimizer = finding(
        FindingKind.RIGHTSIZING,
        "50",
        resource_id="i-1",
        resource_arn=arn,
        source="compute_optimizer",
    )
    merged = run([own, optimizer]).findings[0]
    assert merged.kind is FindingKind.EC2_IDLE
    assert merged.estimated_monthly_savings == Money(amount=Decimal(50))


def test_informative_findings_are_separate_and_mark_partial() -> None:
    report = run(
        [
            finding(FindingKind.OPT_IN_MISSING, None, resource_id="co"),
            finding(FindingKind.SCAN_FAILED, None, resource_id="ebs"),
        ]
    )
    assert report.findings == ()
    assert len(report.informative) == 2
    assert report.partial is True


def test_opt_in_alone_is_not_partial() -> None:
    assert run([finding(FindingKind.OPT_IN_MISSING, None)]).partial is False


def test_actionable_totals() -> None:
    report = run(
        [
            finding(
                FindingKind.EBS_UNATTACHED,
                "20",
                resource_id="vol-a",
                resource_arn=ARN,
                actionable=True,
            ),
            finding(FindingKind.NAT_IDLE, "32.85", resource_id="nat-1"),
        ]
    )
    assert report.actionable_count == 1
    assert report.actionable_savings.amount == Decimal(20)
    assert report.counts_by_kind == {"nat_idle": 1, "ebs_unattached": 1}
