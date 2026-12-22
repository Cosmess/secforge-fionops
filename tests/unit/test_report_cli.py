"""`secforge-finops report` de ponta a ponta, com a Cost Explorer sob Stubber."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from botocore.stub import Stubber
from syrupy.assertion import SnapshotAssertion
from typer.testing import CliRunner

from secforge_finops import cli
from secforge_finops.aws.session import AwsSessions
from tests.conftest import ACCOUNT, FakeClock, ce_result

if TYPE_CHECKING:
    from mypy_boto3_ce import CostExplorerClient

runner = CliRunner()

FILTER = {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}}
GROUP = [{"Type": "DIMENSION", "Key": "SERVICE"}]


class FakeSessions:
    def __init__(self, client: CostExplorerClient) -> None:
        self.client = client

    def cost_explorer(self) -> CostExplorerClient:
        return self.client

    def caller_account(self) -> str:
        return ACCOUNT


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    path = tmp_path / "finops.yaml"
    path.write_text(
        "aws:\n  regions: [us-east-1]\n"
        "currency:\n  display: BRL\n  manual_rate: '5.40'\n"
        "report:\n  top_n_services: 2\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def wired(
    ce: tuple[CostExplorerClient, Stubber],
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> Stubber:
    client, stubber = ce
    monkeypatch.setattr(cli, "clock", clock)

    def factory(_config: Any) -> AwsSessions:
        return FakeSessions(client)  # type: ignore[return-value]

    monkeypatch.setattr(cli, "sessions_factory", factory)
    return stubber


def queue_mtd(stubber: Stubber) -> None:
    stubber.add_response(
        "get_cost_and_usage",
        {
            "ResultsByTime": [
                ce_result(
                    "2026-12-01",
                    "2026-12-22",
                    groups={
                        "Amazon Elastic Compute Cloud - Compute": "812.4471",
                        "Amazon Simple Storage Service": "120.50",
                        "AWS Lambda": "3.0001",
                        "Amazon CloudWatch": "15.25",
                    },
                    estimated=True,
                )
            ]
        },
        {
            "TimePeriod": {"Start": "2026-12-01", "End": "2026-12-22"},
            "Granularity": "MONTHLY",
            "Metrics": ["UnblendedCost"],
            "GroupBy": GROUP,
            "Filter": FILTER,
        },
    )
    stubber.add_response(
        "get_cost_and_usage",
        {
            "ResultsByTime": [
                ce_result(
                    "2026-11-01",
                    "2026-11-22",
                    groups={
                        "Amazon Elastic Compute Cloud - Compute": "640.00",
                        "Amazon Simple Storage Service": "130.00",
                        "Amazon CloudWatch": "10.00",
                    },
                )
            ]
        },
        {
            "TimePeriod": {"Start": "2026-11-01", "End": "2026-11-22"},
            "Granularity": "MONTHLY",
            "Metrics": ["UnblendedCost"],
            "GroupBy": GROUP,
            "Filter": FILTER,
        },
    )
    stubber.add_response(
        "get_cost_forecast",
        {"Total": {"Amount": "420.10", "Unit": "USD"}, "ForecastResultsByTime": []},
        {
            "TimePeriod": {"Start": "2026-12-22", "End": "2027-01-01"},
            "Metric": "UNBLENDED_COST",
            "Granularity": "MONTHLY",
            "Filter": FILTER,
        },
    )


def run(config_file: Path, *args: str) -> Any:
    return runner.invoke(cli.app, ["report", "--config", str(config_file), *args])


def test_markdown_report(wired: Stubber, config_file: Path, snapshot: SnapshotAssertion) -> None:
    queue_mtd(wired)
    result = run(config_file)
    assert result.exit_code == 0, result.output
    assert result.stdout == snapshot
    assert "Chamadas pagas nesta execução: Cost Explorer 3 (cache: 0)" in result.stderr


def test_second_run_uses_cache_and_makes_no_paid_call(wired: Stubber, config_file: Path) -> None:
    queue_mtd(wired)
    first = run(config_file)
    second = run(config_file)  # nada enfileirado: qualquer chamada faria o Stubber falhar
    assert first.exit_code == second.exit_code == 0
    assert first.stdout == second.stdout
    assert "Cost Explorer 0 (cache: 3)" in second.stderr


def test_json_report_keeps_full_precision(wired: Stubber, config_file: Path) -> None:
    queue_mtd(wired)
    result = run(config_file, "--format", "json")
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["total"] == {"amount": "951.1972", "currency": "USD"}
    assert data["month_end_estimate"]["amount"] == "1371.2972"
    assert data["paid_calls"]["cost_explorer"] == {"paid": 3, "cache_hits": 0}


def test_untagged_key_is_rejected_before_costs(wired: Stubber, config_file: Path) -> None:
    wired.add_response(
        "get_tags",
        {"Tags": ["env"], "ReturnSize": 1, "TotalSize": 1},
        {"TimePeriod": {"Start": "2026-12-01", "End": "2026-12-22"}},
    )
    result = run(config_file, "--by", "tag:team")
    assert result.exit_code == 1
    assert "tag de alocação de custo" in result.stderr


def test_invalid_group_is_an_error(wired: Stubber, config_file: Path) -> None:
    result = run(config_file, "--by", "cor")
    assert result.exit_code == 1
    assert "agrupamento inválido" in result.stderr


def test_invalid_period_is_usage_error(wired: Stubber, config_file: Path) -> None:
    assert run(config_file, "--period", "ano").exit_code == 2


def test_access_denied_exits_1_with_hint(wired: Stubber, config_file: Path) -> None:
    wired.add_client_error("get_cost_and_usage", service_error_code="AccessDeniedException")
    result = run(config_file)
    assert result.exit_code == 1
    assert "reader-policy" in result.stderr
    assert "Cost Explorer 1" in result.stderr


def test_budget_limit(wired: Stubber, tmp_path: Path) -> None:
    config = tmp_path / "pequeno.yaml"
    config.write_text("aws:\n  ce_max_calls_per_run: 1\n", encoding="utf-8")
    wired.add_response(
        "get_cost_and_usage",
        {"ResultsByTime": [ce_result("2026-12-01", "2026-12-22", groups={"EC2": "1"})]},
    )
    result = run(config)
    assert result.exit_code == 1
    assert "limite de 1 chamadas pagas" in result.stderr


def test_forecast_unavailable_is_a_warning(wired: Stubber, config_file: Path) -> None:
    for start, end in (("2026-12-01", "2026-12-22"), ("2026-11-01", "2026-11-22")):
        wired.add_response(
            "get_cost_and_usage",
            {"ResultsByTime": [ce_result(start, end, groups={"EC2": "10"})]},
        )
    wired.add_client_error("get_cost_forecast", service_error_code="DataUnavailableException")
    result = run(config_file)
    assert result.exit_code == 0, result.output
    assert "Sem previsão de fechamento" in result.stdout
    assert "Estimativa de fechamento" not in result.stdout
