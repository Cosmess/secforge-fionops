"""`secforge-finops anomalies` de ponta a ponta: Stubber na AWS e LLM falso (SPEC §14, F3)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from botocore.stub import Stubber
from syrupy.assertion import SnapshotAssertion
from typer.testing import CliRunner

from secforge_finops import cli
from secforge_finops.agents.llm import LLMProvider
from secforge_finops.notifiers.http import HttpResponse
from tests.conftest import ACCOUNT, FakeClock, ce_result, fake_session
from tests.unit.agents.fakes import FakeProvider
from tests.unit.collectors.test_anomalies_collector import RAW

if TYPE_CHECKING:
    from mypy_boto3_ce import CostExplorerClient

runner = CliRunner()

S3 = "Amazon Simple Storage Service"
EC2 = "Amazon Elastic Compute Cloud - Compute"
RECORD_TYPES = {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}}
BASELINE_START = date(2026, 11, 19)
TODAY = date(2026, 12, 22)


class FakeReader:
    def __init__(self, trail: Any) -> None:
        self.trail = trail

    def client(self, *_args: Any, **_kwargs: Any) -> Any:
        return self.trail


class FakeSessions:
    def __init__(self, ce: CostExplorerClient, trail: Any) -> None:
        self.ce = ce
        self.reader = FakeReader(trail)

    def cost_explorer(self) -> CostExplorerClient:
        return self.ce

    def caller_account(self) -> str:
        return ACCOUNT

    def reader_session(self, _account: str) -> FakeReader:
        return self.reader


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    path = tmp_path / "finops.yaml"
    path.write_text(
        "aws:\n  regions: [us-east-1]\nreport:\n  cost_allocation_tags: [team]\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def trail() -> Any:
    client = fake_session().client("cloudtrail", region_name="us-east-1")
    with Stubber(client) as stubber:
        client.stubber = stubber  # type: ignore[attr-defined]
        yield client
        stubber.assert_no_pending_responses()


@pytest.fixture
def wire(
    ce: tuple[CostExplorerClient, Stubber],
    trail: Any,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Stubber, Stubber, FakeProvider]:
    client, stubber = ce
    provider = FakeProvider()
    monkeypatch.setattr(cli, "clock", clock)
    monkeypatch.setattr(cli, "sessions_factory", lambda _config: FakeSessions(client, trail))
    monkeypatch.setattr(cli, "llm_factory", lambda _config: provider)
    return stubber, trail.stubber, provider


def daily(spike: dict[date, str] | None = None) -> list[dict[str, object]]:
    results = []
    day = BASELINE_START
    while day < TODAY:
        s3 = (spike or {}).get(day, "100")
        results.append(
            ce_result(
                day.isoformat(), (day + timedelta(days=1)).isoformat(), groups={EC2: "100", S3: s3}
            )
        )
        day += timedelta(days=1)
    return results


def queue_detection(stubber: Stubber, *, monitors: bool, spike: dict[date, str] | None) -> None:
    stubber.add_response(
        "get_anomaly_monitors",
        {
            "AnomalyMonitors": [
                {"MonitorArn": "arn:m", "MonitorName": "serviços", "MonitorType": "DIMENSIONAL"}
            ]
            if monitors
            else []
        },
        {},
    )
    if monitors:
        stubber.add_response(
            "get_anomalies",
            {"Anomalies": [RAW]},
            {"DateInterval": {"StartDate": "2026-11-22", "EndDate": "2026-12-21"}},
        )
    stubber.add_response(
        "get_cost_and_usage",
        {"ResultsByTime": daily(spike)},
        {
            "TimePeriod": {"Start": "2026-11-19", "End": "2026-12-22"},
            "Granularity": "DAILY",
            "Metrics": ["UnblendedCost"],
            "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
            "Filter": RECORD_TYPES,
        },
    )


def queue_usage_types(stubber: Stubber) -> None:
    results = []
    day = BASELINE_START
    while day < TODAY:
        bytes_out = "580" if day == date(2026, 12, 21) else "80"
        results.append(
            ce_result(
                day.isoformat(),
                (day + timedelta(days=1)).isoformat(),
                groups={"TimedStorage-ByteHrs": "20", "DataTransfer-Out-Bytes": bytes_out},
            )
        )
        day += timedelta(days=1)
    stubber.add_response(
        "get_cost_and_usage",
        {"ResultsByTime": results},
        {
            "TimePeriod": {"Start": "2026-11-19", "End": "2026-12-22"},
            "Granularity": "DAILY",
            "Metrics": ["UnblendedCost"],
            "GroupBy": [{"Type": "DIMENSION", "Key": "USAGE_TYPE"}],
            "Filter": {"And": [RECORD_TYPES, {"Dimensions": {"Key": "SERVICE", "Values": [S3]}}]},
        },
    )


def queue_trail(stubber: Stubber, start: datetime, events: list[dict[str, object]]) -> None:
    stubber.add_response(
        "lookup_events",
        {"Events": events},
        {
            "LookupAttributes": [{"AttributeKey": "ReadOnly", "AttributeValue": "false"}],
            "StartTime": start,
            "EndTime": datetime(2026, 12, 22, tzinfo=UTC),
            "MaxResults": 50,
        },
    )


PUT_POLICY = {
    "EventId": "evt-s3-1",
    "EventName": "PutBucketPolicy",
    "EventSource": "s3.amazonaws.com",
    "EventTime": datetime(2026, 12, 20, 9, 30, tzinfo=UTC),
    "Username": "ana.souza",
    "Resources": [{"ResourceType": "AWS::S3::Bucket", "ResourceName": "dados-publicos"}],
}


def run(config_file: Path, *args: str) -> Any:
    return runner.invoke(cli.app, ["anomalies", "--config", str(config_file), *args])


def test_explained_report_markdown(
    wire: tuple[Stubber, Stubber, FakeProvider], config_file: Path, snapshot: SnapshotAssertion
) -> None:
    ce, trail, provider = wire
    queue_detection(ce, monitors=True, spike={date(2026, 12, 21): "600"})
    queue_usage_types(ce)
    queue_trail(trail, datetime(2026, 12, 20, tzinfo=UTC), [PUT_POLICY])
    queue_trail(trail, datetime(2026, 12, 18, tzinfo=UTC), [])
    provider.queue(
        {
            "probable_cause": (
                "A alta de {{impact}} em {{service}} vem quase toda de {{c1.label}}. "
                "Um dia antes, {{e1.user}} fez {{e1.name}} no bucket {{e1.resource}}, "
                "o que pode ter aberto o acesso público."
            ),
            "evidence": ["c1", "e1"],
            "confidence": "media",
            "suggested_owner_tag": "team",
        },
        {
            "probable_cause": (
                "O aumento de {{impact}} vem de {{c1.label}}; não há evento de escrita."
            ),
            "evidence": ["c1"],
            "confidence": "baixa",
            "suggested_owner_tag": "",
        },
        {
            "summary": (
                "Foram {{count}} anomalias somando {{total_impact}}. A maior, em "
                "{{top[0].service}}, coincide com uma mudança de política de bucket."
            )
        },
    )
    result = run(config_file, "--explain")
    assert result.exit_code == 3, result.output
    assert result.stdout == snapshot
    assert "Chamadas pagas nesta execução: Cost Explorer 4 (cache: 0)" in result.stderr
    assert "LLM nesta execução: 3 chamada(s)" in result.stderr
    # Nenhum texto do LLM chegou com dígito: os números do relatório são do código.
    assert len(provider.calls) == 3


def test_without_key_report_has_no_explanations(
    wire: tuple[Stubber, Stubber, FakeProvider],
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ce, _trail, _provider = wire
    monkeypatch.setattr(cli, "llm_factory", cli._default_llm)  # chave ausente no ambiente
    queue_detection(ce, monitors=False, spike={date(2026, 12, 21): "600"})
    result = run(config_file, "--explain", "--format", "json")
    assert result.exit_code == 3, result.output
    data = json.loads(result.stdout)
    assert data["sources"] == ["baseline"]
    assert [item["service"] for item in data["anomalies"]] == [S3]
    assert data["explanations"] == {}
    assert data["summary"] is None
    assert any("Nenhum monitor" in note for note in data["notes"])
    assert any("Sem chave do LLM (ANTHROPIC_API_KEY)" in note for note in data["notes"])


def test_quiet_month_exits_zero(
    wire: tuple[Stubber, Stubber, FakeProvider], config_file: Path
) -> None:
    ce, _trail, provider = wire
    queue_detection(ce, monitors=False, spike=None)
    result = run(config_file)
    assert result.exit_code == 0, result.output
    assert "(nenhuma anomalia acima dos mínimos)" in result.stdout
    assert provider.calls == []


def test_cloudtrail_failure_makes_report_partial(
    wire: tuple[Stubber, Stubber, FakeProvider], config_file: Path
) -> None:
    ce, trail, provider = wire
    queue_detection(ce, monitors=False, spike={date(2026, 12, 21): "600"})
    queue_usage_types(ce)
    trail.add_client_error("lookup_events", service_error_code="AccessDeniedException")
    provider.queue(
        {
            "probable_cause": "A alta vem de {{c1.label}}.",
            "evidence": ["c1"],
            "confidence": "baixa",
            "suggested_owner_tag": "",
        },
        {"summary": "Houve {{count}} anomalia de {{total_impact}}."},
    )
    result = run(config_file, "--explain")
    assert result.exit_code == 4, result.output
    assert "CloudTrail em us-east-1: AccessDeniedException" in result.stdout


def test_llm_failure_keeps_report(
    wire: tuple[Stubber, Stubber, FakeProvider], config_file: Path
) -> None:
    ce, trail, provider = wire
    queue_detection(ce, monitors=False, spike={date(2026, 12, 21): "600"})
    queue_usage_types(ce)
    queue_trail(trail, datetime(2026, 12, 20, tzinfo=UTC), [])
    provider.queue(
        {
            "probable_cause": "Subiu 500 dólares.",
            "evidence": [],
            "confidence": "alta",
            "suggested_owner_tag": "",
        },
        {
            "probable_cause": "Subiu 500 dólares.",
            "evidence": [],
            "confidence": "alta",
            "suggested_owner_tag": "",
        },
        {"summary": "Houve {{count}} anomalia de {{total_impact}}."},
    )
    result = run(config_file, "--explain")
    assert result.exit_code == 3, result.output
    assert "Sem explicação para Amazon Simple Storage Service" in result.stdout
    assert "## Explicações" not in result.stdout
    assert "Houve 1 anomalia de US$ 500,00." in result.stdout


def test_typed_factory_signature() -> None:
    provider: LLMProvider = FakeProvider()
    assert provider.model == "modelo-falso"


def test_usage_breakdown_failure_is_isolated(
    wire: tuple[Stubber, Stubber, FakeProvider], config_file: Path
) -> None:
    ce, trail, provider = wire
    queue_detection(ce, monitors=False, spike={date(2026, 12, 21): "600"})
    ce.add_client_error("get_cost_and_usage", service_error_code="LimitExceededException")
    queue_trail(trail, datetime(2026, 12, 20, tzinfo=UTC), [])
    provider.queue(
        {
            "probable_cause": "Sem evidência clara para a alta de {{impact}} em {{service}}.",
            "evidence": [],
            "confidence": "baixa",
            "suggested_owner_tag": "",
        },
        {"summary": "Houve {{count}} anomalia de {{total_impact}}."},
    )
    result = run(config_file, "--explain")
    assert result.exit_code == 4, result.output
    assert "Sem detalhe por tipo de uso para Amazon Simple Storage Service" in result.stdout
    assert "Sem evidência clara para a alta de US$ 500,00" in result.stdout


def test_notify_sends_digest_and_failed_channel_exits_4(
    wire: tuple[Stubber, Stubber, FakeProvider], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ce, _, _ = wire
    queue_detection(ce, monitors=False, spike={date(2026, 12, 21): "600"})
    sent: list[dict[str, Any]] = []

    def transport(url: str, body: bytes, headers: Any, timeout: float) -> HttpResponse:
        sent.append(json.loads(body))
        return HttpResponse(status=200, body=b'{"ok": true}', headers={})

    monkeypatch.setattr(cli, "notify_transport", transport)
    monkeypatch.setattr(cli, "environ_factory", lambda: {"SLACK_BOT_TOKEN": "xoxb-1"})
    path = tmp_path / "notify.yaml"
    path.write_text(
        "aws:\n  regions: [us-east-1]\nnotifications:\n  slack: { enabled: true }\n"
        "  teams: { enabled: true }\n",
        encoding="utf-8",
    )
    result = run(path, "--notify")
    assert result.exit_code == 4
    assert sent[0]["channel"] == "#finops"
    assert "anomalias" in sent[0]["text"]
    assert "notificação slack: enviado" in result.stderr
    assert "notificação teams: falhou: variável de ambiente TEAMS_WEBHOOK_URL" in result.stderr
