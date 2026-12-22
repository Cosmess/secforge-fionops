"""Compute Optimizer e Cost Optimization Hub com Stubber (o moto não os simula)."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from botocore.stub import Stubber

from secforge_finops.analysis.prices import PriceBook
from secforge_finops.aws.budget import CallBudget, PaidApi
from secforge_finops.collectors.compute_optimizer import (
    compute_optimizer_enrolled,
    scan_compute_optimizer,
)
from secforge_finops.collectors.inventory.base import ScanContext
from secforge_finops.collectors.optimization_hub import hub_enrolled, scan_optimization_hub
from secforge_finops.config import WasteConfig
from secforge_finops.models import FindingKind
from tests.conftest import ACCOUNT, FakeClock, fake_session


class Session:
    """Sessão falsa que devolve sempre o mesmo cliente sob Stubber."""

    def __init__(self, service: str, region: str = "us-east-1") -> None:
        self.real = fake_session().client(service, region_name=region)  # type: ignore[call-overload]
        self.stubber = Stubber(self.real)

    def client(self, *_args: Any, **_kwargs: Any) -> Any:
        return self.real


def ctx_for(session: Session, region: str = "us-east-1") -> ScanContext:
    return ScanContext(
        account_id=ACCOUNT,
        region=region,
        session=session,  # type: ignore[arg-type]
        budget=CallBudget(limits={PaidApi.COST_EXPLORER: 0}),
        clock=FakeClock(),
        waste=WasteConfig(),
        protected_tag_key="finops:protected",
        prices=PriceBook(),
    )


@pytest.fixture
def optimizer() -> Iterator[Session]:
    session = Session("compute-optimizer")
    with session.stubber:
        yield session
        session.stubber.assert_no_pending_responses()


@pytest.fixture
def hub() -> Iterator[Session]:
    session = Session("cost-optimization-hub")
    with session.stubber:
        yield session
        session.stubber.assert_no_pending_responses()


def instance(arn_id: str, finding: str, savings: float) -> dict[str, Any]:
    return {
        "instanceArn": f"arn:aws:ec2:us-east-1:{ACCOUNT}:instance/{arn_id}",
        "accountId": ACCOUNT,
        "currentInstanceType": "m5.2xlarge",
        "finding": finding,
        "recommendationOptions": [
            {
                "instanceType": "m5.large",
                "rank": 1,
                "savingsOpportunity": {
                    "savingsOpportunityPercentage": 70.0,
                    "estimatedMonthlySavings": {"currency": "USD", "value": savings},
                },
            }
        ],
    }


class TestComputeOptimizer:
    @pytest.mark.parametrize(("status", "expected"), [("Active", True), ("Inactive", False)])
    def test_enrollment(self, optimizer: Session, status: str, expected: bool) -> None:
        optimizer.stubber.add_response("get_enrollment_status", {"status": status})
        assert compute_optimizer_enrolled(ctx_for(optimizer)) is expected

    def test_opt_in_required_is_not_enrolled(self, optimizer: Session) -> None:
        optimizer.stubber.add_client_error(
            "get_enrollment_status", service_error_code="OptInRequiredException"
        )
        assert compute_optimizer_enrolled(ctx_for(optimizer)) is False

    def test_only_overprovisioned_with_exact_savings(self, optimizer: Session) -> None:
        optimizer.stubber.add_response(
            "get_ec2_instance_recommendations",
            {
                "instanceRecommendations": [
                    instance("i-grande", "Overprovisioned", 123.45),
                    instance("i-certa", "Optimized", 0.0),
                ],
                "nextToken": "n2",
            },
            {"accountIds": [ACCOUNT]},
        )
        optimizer.stubber.add_response(
            "get_ec2_instance_recommendations",
            {"instanceRecommendations": [instance("i-outra", "Overprovisioned", 0.1)]},
            {"accountIds": [ACCOUNT], "nextToken": "n2"},
        )
        findings = scan_compute_optimizer(ctx_for(optimizer))
        assert [f.resource_id for f in findings] == ["i-grande", "i-outra"]
        first = findings[0]
        assert first.kind is FindingKind.RIGHTSIZING
        assert first.source == "compute_optimizer"
        assert not first.actionable
        assert first.estimated_monthly_savings is not None
        assert first.estimated_monthly_savings.amount == Decimal("123.45")
        assert findings[1].estimated_monthly_savings is not None
        assert findings[1].estimated_monthly_savings.amount == Decimal("0.1")


class TestOptimizationHub:
    def test_enrollment(self, hub: Session) -> None:
        hub.stubber.add_response(
            "list_enrollment_statuses", {"items": [{"accountId": ACCOUNT, "status": "Inactive"}]}
        )
        assert hub_enrolled(ctx_for(hub)) is False

    def test_recommendations_keep_their_own_account_and_region(self, hub: Session) -> None:
        hub.stubber.add_response(
            "list_recommendations",
            {
                "items": [
                    {
                        "recommendationId": "rec-1",
                        "accountId": "444455556666",
                        "region": "sa-east-1",
                        "resourceId": "vol-1",
                        "resourceArn": "arn:aws:ec2:sa-east-1:444455556666:volume/vol-1",
                        "currentResourceType": "EbsVolume",
                        "actionType": "Delete",
                        "estimatedMonthlySavings": 9.99,
                        "currencyCode": "USD",
                    }
                ]
            },
            {"maxResults": 1000, "filter": {"accountIds": ["444455556666"]}},
        )
        finding = scan_optimization_hub(ctx_for(hub), ["444455556666"])[0]
        assert (finding.account_id, finding.region) == ("444455556666", "sa-east-1")
        assert finding.source == "cost_optimization_hub"
        assert finding.estimated_monthly_savings is not None
        assert finding.estimated_monthly_savings.amount == Decimal("9.99")
