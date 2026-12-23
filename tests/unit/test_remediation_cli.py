"""`plan`, `plans`, `approve`, `reject`, `execute` e `audit` de ponta a ponta no moto."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from secforge_finops import cli
from secforge_finops.aws.session import AwsSessions
from secforge_finops.models import FindingKind, PlanStatus
from secforge_finops.remediation.store import PlanStore
from tests.conftest import FakeClock
from tests.unit.remediation.helpers import ENVIRON, Env, env, inventory_of, make_finding

__all__ = ["env"]  # fixture compartilhada

runner = CliRunner()


def write_config(tmp_path: Path, *, enabled: bool = True) -> Path:
    path = tmp_path / "finops.yaml"
    path.write_text(
        "aws:\n  regions: [us-east-1]\n"
        "waste:\n  ebs_unattached_min_days: 0\n"
        f"remediation:\n  enabled: {str(enabled).lower()}\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def wired(env: Env, monkeypatch: pytest.MonkeyPatch) -> Env:
    monkeypatch.setattr(
        cli,
        "sessions_factory",
        lambda config: AwsSessions(config.aws, session_factory=lambda **_kw: env.session),
    )
    monkeypatch.setattr(cli, "clock", FakeClock(env.now))
    monkeypatch.setattr(cli, "environ_factory", lambda: ENVIRON)
    monkeypatch.setattr(cli, "stdin_is_tty", lambda: True)
    monkeypatch.setattr(cli, "waiter_delay", 1)
    return env


def invoke(*args: str, **kwargs: Any) -> Any:
    return runner.invoke(cli.app, list(args), **kwargs)


def only_plan_id() -> str:
    (record,) = PlanStore().list()
    return record.plan.id


def test_full_flow_from_plan_to_execution(wired: Env, tmp_path: Path) -> None:
    config = str(write_config(tmp_path))
    volume = wired.volume()
    finding = make_finding(FindingKind.EBS_UNATTACHED, volume)
    inventory_of([finding], wired.now)

    planned = invoke("plan", "--config", config)
    assert planned.exit_code == 0, planned.output
    assert "secforge-finops approve plan-" in planned.output
    plan_id = only_plan_id()

    listed = invoke("plans", "--format", "json")
    assert json.loads(listed.output)[0]["status"] == "pendente"

    dry = invoke("execute", plan_id, "--config", config)
    assert dry.exit_code == 0, dry.output
    assert "sem aprovação" in dry.output

    wired_input: list[str] = []

    def answer(prompt: str) -> str:
        wired_input.append(prompt)
        return volume

    cli.prompt_input = answer
    try:
        approved = invoke("approve", plan_id, "--config", config)
    finally:
        cli.prompt_input = input
    assert approved.exit_code == 0, approved.output
    assert volume in wired_input[0]

    aws_dry = invoke("execute", plan_id, "--config", config)
    assert aws_dry.exit_code == 0, aws_dry.output
    assert "dry-run-ok" in aws_dry.output
    assert wired.ec2.describe_volumes(VolumeIds=[volume])["Volumes"]

    done = invoke("execute", plan_id, "--execute", "--config", config)
    assert done.exit_code == 0, done.output
    assert "executado" in done.output
    assert PlanStore().load(plan_id).status is PlanStatus.EXECUTED

    shown = invoke("plans", plan_id)
    assert "executado" in shown.output
    assert invoke("plans").output.strip() == "Nenhum plano aberto."
    assert plan_id in invoke("plans", "--all").output

    verified = invoke("audit", "verify")
    assert verified.exit_code == 0
    assert "íntegras" in verified.output
    shown_audit = invoke("audit", "show", "--plan", plan_id).output.splitlines()
    audit = [json.loads(line) for line in shown_audit if line]
    assert [entry["event"] for entry in audit] == [
        "plan_created",
        "execution_dry_run",
        "plan_approved",
        "execution_dry_run",
        "execution_executado",
    ]


def test_approve_requires_a_terminal_and_the_resource_id(wired: Env, tmp_path: Path) -> None:
    config = str(write_config(tmp_path))
    volume = wired.volume()
    inventory_of([make_finding(FindingKind.EBS_UNATTACHED, volume)], wired.now)
    assert invoke("plan", "--config", config).exit_code == 0
    plan_id = only_plan_id()

    cli.stdin_is_tty = lambda: False
    try:
        no_tty = invoke("approve", plan_id, "--config", config)
    finally:
        cli.stdin_is_tty = lambda: True
    assert no_tty.exit_code == 1
    assert "interativa" in no_tty.output

    wrong = invoke("approve", plan_id, "--config", config, input="vol-errado\n")
    assert wrong.exit_code == 1
    assert "não confere" in wrong.output
    assert PlanStore().load(plan_id).status is PlanStatus.PENDING

    blocked = invoke("execute", plan_id, "--execute", "--config", config)
    assert blocked.exit_code == 1
    assert "não aprovado" in blocked.output

    rejected = invoke("reject", plan_id, "--reason", "time pediu para manter")
    assert rejected.exit_code == 0
    assert PlanStore().load(plan_id).status is PlanStatus.REJECTED


def test_plan_errors_are_actionable(wired: Env, tmp_path: Path) -> None:
    disabled = invoke("plan", "--config", str(write_config(tmp_path, enabled=False)))
    assert disabled.exit_code == 1
    assert "remediation.enabled" in disabled.output

    config = str(write_config(tmp_path))
    missing = invoke("plan", "--config", config)
    assert missing.exit_code == 1
    assert "rode `secforge-finops waste`" in missing.output

    volume = wired.volume()
    wired.tag(volume, "finops:protected", "true")
    inventory_of([make_finding(FindingKind.EBS_UNATTACHED, volume)], wired.now)
    protected = invoke("plan", "--config", config)
    assert protected.exit_code == 1
    assert "proteg" in protected.output

    assert invoke("plan", "--from-findings", "outro", "--config", config).exit_code == 2
    assert invoke("plans", "plan-naoexiste").exit_code == 1
    assert invoke("execute", "../../etc/passwd", "--config", config).exit_code == 1
