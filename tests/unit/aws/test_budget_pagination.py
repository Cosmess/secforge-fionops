from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from secforge_finops.aws.budget import BudgetExceededError, CallBudget, PaidApi
from secforge_finops.aws.pagination import PaginationError, iterate_pages


class TestBudget:
    def test_charges_until_limit(self) -> None:
        budget = CallBudget(limits={PaidApi.COST_EXPLORER: 2})
        budget.charge(PaidApi.COST_EXPLORER)
        budget.charge(PaidApi.COST_EXPLORER)
        with pytest.raises(BudgetExceededError, match="limite de 2"):
            budget.charge(PaidApi.COST_EXPLORER)
        assert budget.used[PaidApi.COST_EXPLORER] == 2

    def test_api_without_limit_is_blocked(self) -> None:
        with pytest.raises(BudgetExceededError):
            CallBudget(limits={}).charge(PaidApi.CLOUDWATCH_METRICS)

    def test_metrics_are_charged_in_units(self) -> None:
        budget = CallBudget(limits={PaidApi.CLOUDWATCH_METRICS: 10})
        budget.charge(PaidApi.CLOUDWATCH_METRICS, 8)
        with pytest.raises(BudgetExceededError):
            budget.charge(PaidApi.CLOUDWATCH_METRICS, 3)

    def test_rejects_non_positive_units(self) -> None:
        with pytest.raises(ValueError, match="positivo"):
            CallBudget(limits={PaidApi.COST_EXPLORER: 1}).charge(PaidApi.COST_EXPLORER, 0)

    def test_summary_always_shows_cost_explorer(self) -> None:
        budget = CallBudget(limits={PaidApi.COST_EXPLORER: 5})
        budget.record_cache_hit(PaidApi.COST_EXPLORER)
        assert budget.summary() == "Chamadas pagas nesta execução: Cost Explorer 0 (cache: 1)"

    def test_as_dict(self) -> None:
        budget = CallBudget(limits={PaidApi.COST_EXPLORER: 5})
        budget.charge(PaidApi.COST_EXPLORER)
        assert budget.as_dict()["cost_explorer"] == {"paid": 1, "cache_hits": 0}


class FakeApi:
    def __init__(self, tokens: list[str | None]) -> None:
        self.tokens = tokens
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **params: Any) -> Mapping[str, Any]:
        self.calls.append(params)
        token = self.tokens[len(self.calls) - 1]
        return {"NextPageToken": token} if token else {}


class TestPagination:
    def test_follows_tokens_and_charges_each_page(self) -> None:
        api = FakeApi(["a", "b", None])
        charged: list[int] = []
        pages = list(iterate_pages(api, {"X": 1}, before_page=lambda: charged.append(1)))
        assert len(pages) == 3
        assert api.calls == [
            {"X": 1},
            {"X": 1, "NextPageToken": "a"},
            {"X": 1, "NextPageToken": "b"},
        ]
        assert len(charged) == 3

    def test_repeated_token_stops(self) -> None:
        with pytest.raises(PaginationError, match="repetiu"):
            list(iterate_pages(FakeApi(["a", "a", None]), {}))

    def test_budget_error_stops_before_the_call(self) -> None:
        api = FakeApi(["a", None])
        budget = CallBudget(limits={PaidApi.COST_EXPLORER: 1})
        with pytest.raises(BudgetExceededError):
            list(iterate_pages(api, {}, before_page=lambda: budget.charge(PaidApi.COST_EXPLORER)))
        assert len(api.calls) == 1
