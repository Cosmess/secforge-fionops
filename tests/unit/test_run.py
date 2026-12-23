"""`run --daily | --weekly`: partes isoladas, resumo com placeholders e notificação (F4)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from secforge_finops import cli, pipeline
from secforge_finops.agents.llm import TokenBudget
from secforge_finops.agents.reporter import summarize_run
from secforge_finops.analysis.run import RunReport, run_values
from secforge_finops.aws.budget import BudgetExceededError, CallBudget, PaidApi
from secforge_finops.aws.session import AwsSessionError
from secforge_finops.collectors.cost_explorer import CostExplorerError
from secforge_finops.config import FinOpsConfig
from secforge_finops.notifiers.http import HttpResponse
from tests.conftest import ACCOUNT, FakeClock
from tests.unit.agents.fakes import FakeProvider
from tests.unit.notifiers import samples

runner = CliRunner()


class Calls:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.anomaly_kwargs: dict[str, Any] = {}


@pytest.fixture
def parts(monkeypatch: pytest.MonkeyPatch) -> Calls:
    calls = Calls()

    def fake_costs(*_args: Any, period_name: str, **_kwargs: Any) -> Any:
        calls.parts.append(f"costs:{period_name}")
        return samples.costs()

    def fake_anomalies(*_args: Any, **kwargs: Any) -> Any:
        calls.parts.append("anomalies")
        calls.anomaly_kwargs = kwargs
        return samples.anomalies()

    def fake_waste(*_args: Any, **_kwargs: Any) -> Any:
        calls.parts.append("waste")
        return samples.waste()

    monkeypatch.setattr(pipeline, "cost_report", fake_costs)
    monkeypatch.setattr(pipeline, "anomaly_report", fake_anomalies)
    monkeypatch.setattr(pipeline, "waste_report", fake_waste)
    return calls


def budget() -> CallBudget:
    return CallBudget(limits={PaidApi.COST_EXPLORER: 10, PaidApi.CLOUDWATCH_METRICS: 10})


def run(kind: str, provider: FakeProvider | None = None) -> RunReport:
    return pipeline.run_pipeline(
        FinOpsConfig(),
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        budget(),
        clock=FakeClock(),
        kind=kind,  # type: ignore[arg-type]
        explain_with=provider,
    )


def test_daily_skips_waste_and_weekly_includes_it(parts: Calls) -> None:
    daily = run("daily")
    assert parts.parts == ["costs:mtd", "anomalies"]
    assert daily.waste is None
    parts.parts.clear()
    weekly = run("weekly")
    assert parts.parts == ["costs:7d", "anomalies", "waste"]
    assert weekly.waste is not None
    # O run faz um resumo só, da execução inteira.
    assert parts.anomaly_kwargs["with_summary"] is False
    assert isinstance(parts.anomaly_kwargs["tokens"], TokenBudget)


def test_failure_of_one_part_keeps_the_others(
    parts: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise CostExplorerError("GetCostAndUsage", "ThrottlingException", "limite de taxa")

    def exhausted(*_args: Any, **_kwargs: Any) -> Any:
        raise BudgetExceededError(PaidApi.CLOUDWATCH_METRICS, 10)

    monkeypatch.setattr(pipeline, "anomaly_report", broken)
    monkeypatch.setattr(pipeline, "waste_report", exhausted)
    report = run("weekly")
    assert report.costs is not None
    assert [failure.part for failure in report.failures] == ["anomalies", "waste"]
    assert report.partial
    assert not report.alert


def test_run_summary_uses_placeholders_and_shared_budget(parts: Calls) -> None:
    provider = FakeProvider().queue(
        {"summary": "O gasto do mês chegou a {{cost_total}}, puxado por {{svc[0].name}}."}
    )
    report = run("daily", provider)
    assert report.summary == (
        "O gasto do mês chegou a US$ 1.513,84, puxado por Amazon Elastic Compute Cloud - Compute."
    )
    assert report.llm is not None
    assert report.llm["calls"] == 1
    prompt = provider.calls[0]["prompt"]
    assert "{{cost_total}}" in prompt
    assert "<dados>" in prompt


def test_run_summary_with_digits_is_retried_then_dropped(parts: Calls) -> None:
    provider = FakeProvider().queue({"summary": "Gastou 1500 dólares."}, {"summary": "Foram 3."})
    report = run("daily", provider)
    assert report.summary is None
    assert any("Sem resumo executivo" in note for note in report.notes)
    assert len(provider.calls) == 2


def test_summarize_run_rejects_unknown_placeholder() -> None:
    values = run_values(samples.costs(), None, None)
    provider = FakeProvider().queue(
        {"summary": "Desperdício de {{waste_savings}}."}, {"summary": "Total de {{cost_total}}."}
    )
    text = summarize_run(provider, TokenBudget(limit=10_000), values=values)
    assert text == "Total de US$ 1.513,84."
    assert "waste_savings" in provider.calls[1]["prompt"]


# --- CLI ---------------------------------------------------------------------


class FakeSessions:
    def cost_explorer(self) -> Any:
        return object()

    def caller_account(self) -> str:
        return ACCOUNT


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    state: dict[str, Any] = {"report": samples.run_report(), "http": [], "status": 200, "env": {}}

    def fake_run(*_args: Any, kind: str, explain_with: Any, **_kwargs: Any) -> RunReport:
        state["kind"] = kind
        state["explain_with"] = explain_with
        report: RunReport = state["report"]
        return report.model_copy(update={"kind": kind})

    def transport(url: str, body: bytes, headers: Mapping[str, str], timeout: float) -> Any:
        state["http"].append((url, json.loads(body)))
        return HttpResponse(status=state["status"], body=b'{"ok": true}', headers={})

    monkeypatch.setattr(cli, "clock", FakeClock())
    monkeypatch.setattr(cli, "sessions_factory", lambda _config: FakeSessions())
    monkeypatch.setattr(cli, "run_pipeline", fake_run)
    monkeypatch.setattr(cli, "notify_transport", transport)
    monkeypatch.setattr(cli, "environ_factory", lambda: state["env"])
    monkeypatch.setattr(cli, "llm_factory", lambda _config: None)
    path = tmp_path / "finops.yaml"
    path.write_text(
        "notifications:\n  slack: { enabled: true }\n  teams: { enabled: true }\n",
        encoding="utf-8",
    )
    state["config"] = str(path)
    return state


def test_run_requires_exactly_one_kind(wire: dict[str, Any]) -> None:
    for args in ([], ["--daily", "--weekly"]):
        result = runner.invoke(cli.app, ["run", *args, "--config", wire["config"]])
        assert result.exit_code == 2
        assert "--daily ou --weekly" in result.stderr


def test_run_prints_digest_then_reports_and_notifies(wire: dict[str, Any]) -> None:
    wire["env"] = {"SLACK_BOT_TOKEN": "xoxb-1", "TEAMS_WEBHOOK_URL": "https://example.com/h"}
    result = runner.invoke(cli.app, ["run", "--weekly", "--config", wire["config"]])
    assert result.exit_code == 3, result.output
    assert wire["kind"] == "weekly"
    out = result.stdout
    assert out.index("# FinOps AWS — resumo semanal") < out.index("# Custos AWS")
    assert "# Anomalias de custo" in out
    assert "# Desperdício na AWS" in out
    assert [url for url, _ in wire["http"]] == [
        "https://slack.com/api/chat.postMessage",
        "https://example.com/h",
    ]
    assert "notificação slack: enviado" in result.stderr
    assert "notificação teams: enviado" in result.stderr


def test_run_channel_failure_exits_4_and_still_sends_the_rest(wire: dict[str, Any]) -> None:
    wire["env"] = {"TEAMS_WEBHOOK_URL": "https://example.com/h"}
    result = runner.invoke(cli.app, ["run", "--daily", "--config", wire["config"]])
    assert result.exit_code == 4
    assert "notificação slack: falhou: variável de ambiente SLACK_BOT_TOKEN" in result.stderr
    assert "notificação teams: enviado" in result.stderr
    assert len(wire["http"]) == 1


def test_run_no_notify_and_json(wire: dict[str, Any]) -> None:
    wire["report"] = samples.run_report(anomalies=samples.anomalies(explained=False), waste=None)
    wire["report"] = wire["report"].model_copy(update={"anomalies": None})
    result = runner.invoke(
        cli.app, ["run", "--daily", "--no-notify", "--format", "json", "--config", wire["config"]]
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["kind"] == "daily"
    assert wire["http"] == []


def test_run_without_aws_notifies_failure_and_exits_1(
    wire: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_aws(_config: Any) -> Any:
        raise AwsSessionError("sem credenciais da AWS")

    monkeypatch.setattr(cli, "sessions_factory", no_aws)
    wire["env"] = {"SLACK_BOT_TOKEN": "xoxb-1", "TEAMS_WEBHOOK_URL": "https://example.com/h"}
    result = runner.invoke(cli.app, ["run", "--daily", "--config", wire["config"]])
    assert result.exit_code == 1
    assert "Partes que falharam" in result.stdout
    blocks = json.dumps(wire["http"][0][1], ensure_ascii=False)
    assert "sem credenciais da AWS" in blocks


def test_run_no_explain_does_not_build_llm(
    wire: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[bool] = []
    monkeypatch.setattr(cli, "llm_factory", lambda _c: built.append(True))
    runner.invoke(
        cli.app, ["run", "--daily", "--no-explain", "--no-notify", "--config", wire["config"]]
    )
    assert built == []
    assert wire["explain_with"] is None
