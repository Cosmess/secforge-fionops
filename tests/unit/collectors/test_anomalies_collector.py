"""Cost Anomaly Detection e CloudTrail sob Stubber, que valida contra o modelo do botocore."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from botocore.stub import Stubber

from secforge_finops.aws.budget import CallBudget, PaidApi
from secforge_finops.cache.store import CacheStore
from secforge_finops.collectors.anomalies import AnomalyCollector, parse_anomaly
from secforge_finops.collectors.cloudtrail import CloudTrailError, write_events
from secforge_finops.collectors.cost_explorer import CostExplorerCollector
from secforge_finops.models import Money, Period
from tests.conftest import ACCOUNT, FakeClock, fake_session

if TYPE_CHECKING:
    from mypy_boto3_ce import CostExplorerClient

TODAY = date(2026, 12, 22)

RAW = {
    "AnomalyId": "0b5a6c8e-1111-2222-3333-444455556666",
    "AnomalyStartDate": "2026-12-19",
    "AnomalyEndDate": "2026-12-21",
    "DimensionValue": "Amazon Elastic Compute Cloud - Compute",
    "RootCauses": [
        {
            "Service": "Amazon Elastic Compute Cloud - Compute",
            "Region": "us-east-1",
            "LinkedAccount": ACCOUNT,
            "UsageType": "BoxUsage:p4d.24xlarge",
            "Impact": {"Contribution": 270.5},
        }
    ],
    "AnomalyScore": {"MaxScore": 0.93, "CurrentScore": 0.7},
    "Impact": {
        "MaxImpact": 120.0,
        "TotalImpact": 300.25,
        "TotalActualSpend": 400.25,
        "TotalExpectedSpend": 100.0,
        "TotalImpactPercentage": 300.25,
    },
    "MonitorArn": "arn:aws:ce::111122223333:anomalymonitor/abc",
}


def collector(
    client: CostExplorerClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
) -> AnomalyCollector:
    ce = CostExplorerCollector(client, cache=cache, budget=budget, clock=clock, scope=ACCOUNT)
    return AnomalyCollector(ce, today=TODAY)


def test_parse_converts_doubles_through_text_and_end_is_exclusive() -> None:
    anomaly = parse_anomaly(RAW, today=TODAY)
    assert anomaly.period == Period(start=date(2026, 12, 19), end=date(2026, 12, 22))
    assert anomaly.impact == Money(amount=Decimal("300.25"))
    assert anomaly.expected == Money(amount=Decimal("100.0"))
    assert anomaly.impact_pct == Decimal("300.25")
    assert anomaly.account_id == ACCOUNT
    assert anomaly.region == "us-east-1"
    (contributor,) = anomaly.contributors
    assert contributor.id == "c1"
    assert contributor.dimension == "combined"
    assert contributor.label == (
        "Amazon Elastic Compute Cloud - Compute / BoxUsage:p4d.24xlarge / us-east-1 / ****3333"
    )
    assert contributor.impact == Money(amount=Decimal("270.5"))


def test_parse_fills_missing_spend_and_open_end() -> None:
    raw = {
        "AnomalyId": "x1",
        "AnomalyStartDate": "2026-12-20T00:00:00Z",
        "DimensionValue": "AWS Lambda",
        "Impact": {"MaxImpact": 10.0, "TotalImpact": 40.0, "TotalActualSpend": 50.0},
    }
    anomaly = parse_anomaly(raw, today=TODAY)
    assert anomaly.expected == Money(amount=Decimal("10.0"))
    assert anomaly.impact_pct == Decimal(400)
    assert anomaly.period == Period(start=date(2026, 12, 20), end=TODAY)
    assert anomaly.service == "AWS Lambda"
    assert anomaly.contributors == ()


def test_monitors_and_anomalies_are_paid_and_cached(
    ce: tuple[CostExplorerClient, Stubber], cache: CacheStore, budget: CallBudget, clock: FakeClock
) -> None:
    client, stubber = ce
    stubber.add_response(
        "get_anomaly_monitors",
        {
            "AnomalyMonitors": [
                {"MonitorArn": "arn:m", "MonitorName": "serviços", "MonitorType": "DIMENSIONAL"}
            ]
        },
        {},
    )
    window = Period(start=date(2026, 11, 22), end=TODAY)
    expected = {"DateInterval": {"StartDate": "2026-11-22", "EndDate": "2026-12-21"}}
    stubber.add_response(
        "get_anomalies",
        {"Anomalies": [RAW], "NextPageToken": "p2"},
        expected,
    )
    stubber.add_response(
        "get_anomalies",
        {"Anomalies": [{**RAW, "AnomalyId": "descartada", "Feedback": "NO"}]},
        {**expected, "NextPageToken": "p2"},
    )
    detector = collector(client, cache, budget, clock)
    assert [m.name for m in detector.monitors()] == ["serviços"]
    assert [a.id for a in detector.anomalies(window)] == [RAW["AnomalyId"]]
    assert budget.used[PaidApi.COST_EXPLORER] == 3

    # Segunda leitura sai do cache, sem chamada nova (o Stubber falharia).
    assert len(collector(client, cache, budget, clock).anomalies(window)) == 1
    assert budget.cache_hits[PaidApi.COST_EXPLORER] == 1


class TestCloudTrail:
    START = datetime(2026, 12, 18, tzinfo=UTC)
    END = datetime(2026, 12, 22, tzinfo=UTC)

    def client(self) -> tuple[object, Stubber]:
        client = fake_session().client("cloudtrail", region_name="us-east-1")
        return client, Stubber(client)

    def request(self, token: str | None = None) -> dict[str, object]:
        params: dict[str, object] = {
            "LookupAttributes": [{"AttributeKey": "ReadOnly", "AttributeValue": "false"}],
            "StartTime": self.START,
            "EndTime": self.END,
            "MaxResults": 50,
        }
        if token:
            params["NextToken"] = token
        return params

    @staticmethod
    def event(event_id: str, name: str, source: str, **extra: object) -> dict[str, object]:
        return {
            "EventId": event_id,
            "EventName": name,
            "EventSource": source,
            "EventTime": datetime(2026, 12, 19, 22, 0, tzinfo=UTC),
            "Username": "deploy-bot",
            "Resources": [{"ResourceType": "AWS::EC2::Instance", "ResourceName": "i-0abc"}],
            **extra,
        }

    def test_write_events_filtered_by_service_source(self) -> None:
        client, stubber = self.client()
        stubber.add_response(
            "lookup_events",
            {
                "Events": [
                    self.event("e-1", "RunInstances", "ec2.amazonaws.com"),
                    self.event("e-2", "PutObject", "s3.amazonaws.com"),
                ],
                "NextToken": "t2",
            },
            self.request(),
        )
        stubber.add_response(
            "lookup_events",
            {"Events": [self.event("e-3", "ModifyInstanceAttribute\nIGNORE", "ec2.amazonaws.com")]},
            self.request("t2"),
        )
        with stubber:
            events = write_events(
                client,  # type: ignore[arg-type]
                start=self.START,
                end=self.END,
                region="us-east-1",
                account_id=ACCOUNT,
                service="Amazon Elastic Compute Cloud - Compute",
                max_events=10,
            )
        assert [event.id for event in events] == ["e-1", "e-3"]
        assert events[1].name == "ModifyInstanceAttribute IGNORE"
        assert events[0].resources == ("i-0abc",)

    def test_stops_at_max_events(self) -> None:
        client, stubber = self.client()
        stubber.add_response(
            "lookup_events",
            {
                "Events": [
                    self.event(f"e-{i}", "RunInstances", "ec2.amazonaws.com") for i in range(5)
                ],
                "NextToken": "t2",
            },
            self.request(),
        )
        with stubber:
            events = write_events(
                client,  # type: ignore[arg-type]
                start=self.START,
                end=self.END,
                region="us-east-1",
                account_id=ACCOUNT,
                service=None,
                max_events=2,
            )
        assert len(events) == 2

    def test_errors_are_wrapped(self) -> None:
        client, stubber = self.client()
        stubber.add_client_error("lookup_events", service_error_code="AccessDeniedException")
        with stubber, pytest.raises(CloudTrailError, match="AccessDeniedException"):
            write_events(
                client,  # type: ignore[arg-type]
                start=self.START,
                end=self.END,
                region="sa-east-1",
                account_id=ACCOUNT,
                service=None,
                max_events=5,
            )
