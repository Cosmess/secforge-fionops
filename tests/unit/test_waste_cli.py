"""`secforge-finops waste` de ponta a ponta: inventário no moto, recomendações sob Stubber."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber
from moto import mock_aws
from typer.testing import CliRunner

from secforge_finops import cli
from secforge_finops.aws.session import AwsSessionError
from secforge_finops.cache.findings import InventorySnapshot, inventory_path
from tests.conftest import FakeClock

runner = CliRunner()
MOTO_ACCOUNT = "123456789012"
UNREACHABLE = "999999999999"


class MixedSession(boto3.session.Session):
    """Clientes do moto, exceto Compute Optimizer e Cost Optimization Hub (Stubber)."""

    def __init__(self) -> None:
        super().__init__(
            aws_access_key_id="testing", aws_secret_access_key="testing", region_name="us-east-1"
        )
        self.stubbed: dict[str, Any] = {
            name: super().client(name, region_name="us-east-1")
            for name in ("compute-optimizer", "cost-optimization-hub")
        }
        self.stubbers = {name: Stubber(client) for name, client in self.stubbed.items()}

    def client(self, service_name: str, *args: Any, **kwargs: Any) -> Any:
        if service_name in self.stubbed:
            return self.stubbed[service_name]
        return super().client(service_name, *args, **kwargs)  # type: ignore[call-overload]


class FakeSessions:
    def __init__(self, session: MixedSession) -> None:
        self.base = session

    def caller_account(self) -> str:
        return MOTO_ACCOUNT

    def reader_session(self, account_id: str) -> boto3.session.Session:
        if account_id == UNREACHABLE:
            msg = f"não foi possível assumir a role reader em {account_id} (AccessDenied)"
            raise AwsSessionError(msg)
        return self.base


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> Iterator[MixedSession]:
    with mock_aws():
        mixed = MixedSession()
        monkeypatch.setattr(cli, "sessions_factory", lambda _config: FakeSessions(mixed))
        # O moto grava horários reais; o relógio avança 30 dias para os recursos "envelhecerem".
        monkeypatch.setattr(cli, "clock", FakeClock(datetime.now(UTC) + timedelta(days=30)))
        for stubber in mixed.stubbers.values():
            stubber.activate()
        yield mixed
        for stubber in mixed.stubbers.values():
            stubber.assert_no_pending_responses()
            stubber.deactivate()


def write_config(tmp_path: Path, accounts: list[str]) -> Path:
    path = tmp_path / "finops.yaml"
    path.write_text(
        f"aws:\n  regions: [us-east-1]\n  accounts: {json.dumps(accounts)}\n",
        encoding="utf-8",
    )
    return path


def queue_recommendations(session: MixedSession, volume_arn: str) -> None:
    session.stubbers["compute-optimizer"].add_response(
        "get_enrollment_status", {"status": "Inactive"}
    )
    hub = session.stubbers["cost-optimization-hub"]
    hub.add_response(
        "list_enrollment_statuses", {"items": [{"accountId": MOTO_ACCOUNT, "status": "Active"}]}
    )
    hub.add_response(
        "list_recommendations",
        {
            "items": [
                {
                    "recommendationId": "rec-vol",
                    "accountId": MOTO_ACCOUNT,
                    "region": "us-east-1",
                    "resourceId": volume_arn.rsplit("/", 1)[-1],
                    "resourceArn": volume_arn,
                    "currentResourceType": "EbsVolume",
                    "actionType": "Delete",
                    "estimatedMonthlySavings": 16.0,
                    "currencyCode": "USD",
                }
            ]
        },
    )


def make_waste(session: MixedSession) -> str:
    ec2 = session.client("ec2", region_name="us-east-1")
    volume = ec2.create_volume(Size=200, AvailabilityZone="us-east-1a", VolumeType="gp3")
    ec2.allocate_address(Domain="vpc")  # 3,65/mês: abaixo do mínimo padrão de 10
    return f"arn:aws:ec2:us-east-1:{MOTO_ACCOUNT}:volume/{volume['VolumeId']}"


def test_waste_markdown_exits_3_when_there_are_findings(
    session: MixedSession, tmp_path: Path
) -> None:
    volume_arn = make_waste(session)
    queue_recommendations(session, volume_arn)
    result = runner.invoke(
        cli.app, ["waste", "--config", str(write_config(tmp_path, [MOTO_ACCOUNT]))]
    )
    assert result.exit_code == 3, result.output
    out = result.stdout
    assert "Volume EBS" in out
    assert "200 GB gp3" in out
    assert "US$ 16,00/mês" in out  # um achado só: scanner + Hub unificados
    assert "elegível para plano" in out
    assert "Compute Optimizer sem opt-in" in out
    assert "1 achado(s) abaixo do mínimo" in out
    assert "1 recomendação(ões) da AWS" in out
    assert "Nada foi alterado na conta" in out
    assert "CloudWatch" not in result.stderr  # sem instâncias, nenhuma métrica paga
    # O inventário fica salvo para o `plan` (SPEC §5, regra 3).
    saved = InventorySnapshot.model_validate_json(inventory_path().read_text(encoding="utf-8"))
    assert any(f.resource_arn == volume_arn for f in saved.report.findings)


def test_unreachable_account_makes_scan_partial(session: MixedSession, tmp_path: Path) -> None:
    volume_arn = make_waste(session)
    queue_recommendations(session, volume_arn)
    config = write_config(tmp_path, [MOTO_ACCOUNT, UNREACHABLE])
    result = runner.invoke(cli.app, ["waste", "--config", str(config), "--format", "json"])
    assert result.exit_code == 4, result.output
    data = json.loads(result.stdout)
    assert data["partial"] is True
    kinds = {item["kind"] for item in data["informative"]}
    assert kinds == {"account_unreachable", "opt_in_missing"}
    assert data["scanned"] == [f"{MOTO_ACCOUNT}/us-east-1"]


def test_min_savings_zero_lists_everything(session: MixedSession, tmp_path: Path) -> None:
    volume_arn = make_waste(session)
    queue_recommendations(session, volume_arn)
    config = write_config(tmp_path, [MOTO_ACCOUNT])
    result = runner.invoke(
        cli.app, ["waste", "--config", str(config), "--min-savings", "0", "--format", "json"]
    )
    data = json.loads(result.stdout)
    assert {item["kind"] for item in data["findings"]} == {"ebs_unattached", "eip_unassociated"}
    assert data["total_savings"]["amount"] == "19.650"


def test_scanner_failure_is_isolated(
    session: MixedSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from botocore.exceptions import ClientError  # noqa: PLC0415

    from secforge_finops.collectors import waste_runner  # noqa: PLC0415

    def denied(_ctx: Any) -> list[Any]:
        raise ClientError({"Error": {"Code": "UnauthorizedOperation", "Message": "x"}}, "Describe")

    scanners = (("ebs", denied), *waste_runner.REGIONAL_SCANNERS[1:])
    monkeypatch.setattr(waste_runner, "REGIONAL_SCANNERS", scanners)
    volume_arn = make_waste(session)
    queue_recommendations(session, volume_arn)
    result = runner.invoke(
        cli.app,
        ["waste", "--config", str(write_config(tmp_path, [MOTO_ACCOUNT])), "--format", "json"],
    )
    assert result.exit_code == 4
    data = json.loads(result.stdout)
    failed = [item for item in data["informative"] if item["kind"] == "scan_failed"]
    assert failed[0]["details"]["erro"].startswith("UnauthorizedOperation")
    # O Hub continua: o volume ainda aparece, agora só pela recomendação da AWS.
    assert [item["source"] for item in data["findings"]] == ["cost_optimization_hub"]
