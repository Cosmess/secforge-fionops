from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from botocore.stub import Stubber

from secforge_finops.aws.budget import BudgetExceededError, CallBudget, PaidApi
from secforge_finops.cache.store import CacheStore
from secforge_finops.collectors.cost_explorer import (
    CostExplorerCollector,
    CostExplorerError,
    GroupBy,
    build_filter,
)
from secforge_finops.models import Money, Period
from tests.conftest import ACCOUNT, FakeClock, ce_result

if TYPE_CHECKING:
    from mypy_boto3_ce import CostExplorerClient

DECEMBER = Period(start=date(2026, 12, 1), end=date(2026, 12, 22))
NOVEMBER = Period(start=date(2026, 11, 1), end=date(2026, 12, 1))
CEClient = tuple["CostExplorerClient", Stubber]


def make(
    ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
) -> CostExplorerCollector:
    return CostExplorerCollector(ce[0], cache=cache, budget=budget, clock=clock, scope=ACCOUNT)


class TestFilter:
    def test_none_when_empty(self) -> None:
        assert build_filter() is None

    def test_single_expression_is_not_wrapped_in_and(self) -> None:
        assert build_filter(exclude_record_types=["Refund", "Credit"]) == {
            "Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}
        }

    def test_record_type_never_charge_type(self) -> None:
        assert "CHARGE_TYPE" not in str(build_filter(exclude_record_types=["Credit"]))

    def test_two_expressions_use_and(self) -> None:
        expression = build_filter(exclude_record_types=["Credit"], accounts=[ACCOUNT])
        assert expression is not None
        assert [next(iter(e)) for e in expression["And"]] == ["Not", "Dimensions"]


class TestCostAndUsage:
    def test_grouped_request_and_parsing(
        self, ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> None:
        _, stubber = ce
        stubber.add_response(
            "get_cost_and_usage",
            {
                "ResultsByTime": [
                    ce_result(
                        "2026-12-01",
                        "2026-12-22",
                        groups={"Amazon EC2": "100.1000000001", "Amazon S3": "0.10"},
                        estimated=True,
                    )
                ]
            },
            {
                "TimePeriod": {"Start": "2026-12-01", "End": "2026-12-22"},
                "Granularity": "MONTHLY",
                "Metrics": ["UnblendedCost"],
                "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
                "Filter": {
                    "Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}
                },
            },
        )
        records = make(ce, cache, budget, clock).cost_and_usage(
            DECEMBER,
            group_by=GroupBy.dimension("SERVICE"),
            exclude_record_types=("Credit", "Refund"),
        )
        assert [(r.service, r.amount.amount) for r in records] == [
            ("Amazon EC2", Decimal("100.1000000001")),
            ("Amazon S3", Decimal("0.10")),
        ]
        assert all(r.estimated for r in records)
        assert budget.used[PaidApi.COST_EXPLORER] == 1

    def test_ungrouped_uses_total(
        self, ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> None:
        ce[1].add_response(
            "get_cost_and_usage",
            {"ResultsByTime": [ce_result("2026-11-01", "2026-12-01", total="42.00")]},
        )
        records = make(ce, cache, budget, clock).cost_and_usage(NOVEMBER)
        assert [r.amount for r in records] == [Money(amount=Decimal("42.00"))]

    def test_pages_are_followed_and_each_one_is_charged(
        self, ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> None:
        _, stubber = ce
        base = {
            "TimePeriod": {"Start": "2026-12-01", "End": "2026-12-22"},
            "Granularity": "MONTHLY",
            "Metrics": ["UnblendedCost"],
            "GroupBy": [{"Type": "DIMENSION", "Key": "LINKED_ACCOUNT"}],
        }
        stubber.add_response(
            "get_cost_and_usage",
            {
                "ResultsByTime": [
                    ce_result("2026-12-01", "2026-12-22", groups={"111122223333": "1"})
                ],
                "NextPageToken": "p2",
            },
            base,
        )
        stubber.add_response(
            "get_cost_and_usage",
            {
                "ResultsByTime": [
                    ce_result("2026-12-01", "2026-12-22", groups={"444455556666": "2"})
                ]
            },
            {**base, "NextPageToken": "p2"},
        )
        records = make(ce, cache, budget, clock).cost_and_usage(
            DECEMBER, group_by=GroupBy.dimension("LINKED_ACCOUNT")
        )
        assert [r.account_id for r in records] == ["111122223333", "444455556666"]
        assert budget.used[PaidApi.COST_EXPLORER] == 2

    def test_tag_keys_are_parsed(
        self, ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> None:
        ce[1].add_response(
            "get_cost_and_usage",
            {
                "ResultsByTime": [
                    ce_result(
                        "2026-12-01", "2026-12-22", groups={"team$plataforma": "5", "team$": "1"}
                    )
                ]
            },
        )
        records = make(ce, cache, budget, clock).cost_and_usage(
            DECEMBER, group_by=GroupBy.tag("team")
        )
        assert [r.tags for r in records] == [{"team": "plataforma"}, {"team": "(sem tag)"}]

    def test_second_call_comes_from_cache(
        self, ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> None:
        ce[1].add_response(
            "get_cost_and_usage",
            {"ResultsByTime": [ce_result("2026-11-01", "2026-12-01", total="1")]},
        )
        collector = make(ce, cache, budget, clock)
        first = collector.cost_and_usage(NOVEMBER)
        second = collector.cost_and_usage(NOVEMBER)  # o Stubber falharia se houvesse chamada
        assert first == second
        assert budget.used[PaidApi.COST_EXPLORER] == 1
        assert budget.cache_hits[PaidApi.COST_EXPLORER] == 1

    def test_budget_exhausted_does_not_call_aws(
        self, ce: CEClient, cache: CacheStore, clock: FakeClock
    ) -> None:
        empty = CallBudget(limits={PaidApi.COST_EXPLORER: 0})
        with pytest.raises(BudgetExceededError):
            make(ce, cache, empty, clock).cost_and_usage(NOVEMBER)

    def test_access_denied_is_actionable(
        self, ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> None:
        ce[1].add_client_error("get_cost_and_usage", service_error_code="AccessDeniedException")
        with pytest.raises(CostExplorerError, match="reader-policy") as info:
            make(ce, cache, budget, clock).cost_and_usage(NOVEMBER)
        assert info.value.code == "AccessDeniedException"

    def test_errors_are_not_cached(
        self, ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> None:
        _, stubber = ce
        stubber.add_client_error(
            "get_cost_and_usage", service_error_code="DataUnavailableException"
        )
        stubber.add_response(
            "get_cost_and_usage",
            {"ResultsByTime": [ce_result("2026-11-01", "2026-12-01", total="3")]},
        )
        collector = make(ce, cache, budget, clock)
        with pytest.raises(CostExplorerError, match="24 h"):
            collector.cost_and_usage(NOVEMBER)
        assert collector.cost_and_usage(NOVEMBER)[0].amount.amount == Decimal(3)


class TestOtherOperations:
    def test_forecast_uses_forecast_metric_name(
        self, ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> None:
        ce[1].add_response(
            "get_cost_forecast",
            {"Total": {"Amount": "321.987", "Unit": "USD"}, "ForecastResultsByTime": []},
            {
                "TimePeriod": {"Start": "2026-12-22", "End": "2027-01-01"},
                "Metric": "UNBLENDED_COST",
                "Granularity": "MONTHLY",
            },
        )
        forecast = make(ce, cache, budget, clock).forecast(
            Period(start=date(2026, 12, 22), end=date(2027, 1, 1))
        )
        assert forecast.amount == Money(amount=Decimal("321.987"))

    def test_dimension_values(
        self, ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> None:
        ce[1].add_response(
            "get_dimension_values",
            {
                "DimensionValues": [{"Value": "Amazon S3"}, {"Value": "Amazon EC2"}],
                "ReturnSize": 2,
                "TotalSize": 2,
            },
            {
                "TimePeriod": {"Start": "2026-11-01", "End": "2026-12-01"},
                "Dimension": "SERVICE",
            },
        )
        values = make(ce, cache, budget, clock).dimension_values("SERVICE", NOVEMBER)
        assert values == ["Amazon EC2", "Amazon S3"]

    def test_tag_keys(
        self, ce: CEClient, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> None:
        ce[1].add_response(
            "get_tags",
            {"Tags": ["team", "env"], "ReturnSize": 2, "TotalSize": 2},
            {"TimePeriod": {"Start": "2026-11-01", "End": "2026-12-01"}},
        )
        assert make(ce, cache, budget, clock).tag_keys(NOVEMBER) == ["env", "team"]
