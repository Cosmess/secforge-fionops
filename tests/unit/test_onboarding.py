"""`init` (SPEC §16, F6): só grava arquivos locais, valida antes e não sobrescreve sem pedir."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from typer.testing import CliRunner

from secforge_finops import cli, onboarding
from secforge_finops.config import FinOpsConfig, load_config

runner = CliRunner()


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class TestConfigData:
    def test_minimal_answers_validate(self) -> None:
        data = onboarding.config_data(onboarding.Answers())
        config = FinOpsConfig.model_validate(data)
        assert config.remediation.enabled is False
        assert "profile" not in data["aws"]
        assert "accounts" not in data["aws"]

    def test_full_answers(self) -> None:
        data = onboarding.config_data(
            onboarding.Answers(
                profile="finops-sso",
                regions=("us-east-1", "sa-east-1"),
                accounts=("111122223333",),
                display_currency="BRL",
                cost_allocation_tags=("team",),
                protected_tag_key="acme:keep",
            )
        )
        config = FinOpsConfig.model_validate(data)
        assert config.aws.profile == "finops-sso"
        assert config.aws.accounts == ("111122223333",)
        assert data["currency"] == {"display": "BRL", "rate_source": "env"}
        assert config.remediation.protected_tag_key == "acme:keep"

    @pytest.mark.parametrize(
        "answers",
        [
            onboarding.Answers(accounts=("123",)),
            onboarding.Answers(protected_tag_key="aws:reserved"),
            onboarding.Answers(protected_tag_key=""),
        ],
    )
    def test_invalid_answers_never_reach_the_disk(self, answers: onboarding.Answers) -> None:
        with pytest.raises(ValidationError):
            onboarding.config_data(answers)


class TestWriteConfig:
    @pytest.mark.skipif(os.name != "posix", reason="permissões POSIX")
    def test_private_permissions(self, tmp_path: Path) -> None:
        target = tmp_path / "state" / "finops.yaml"
        onboarding.write_config(target, onboarding.config_data(onboarding.Answers()), force=False)
        assert mode(target) == 0o600
        assert mode(target.parent) == 0o700
        assert target.read_text(encoding="utf-8").startswith("# SecForge FinOps")
        assert load_config(target).aws.regions == ("us-east-1",)

    def test_refuses_to_overwrite(self, tmp_path: Path) -> None:
        target = tmp_path / "finops.yaml"
        target.write_text("original\n", encoding="utf-8")
        with pytest.raises(onboarding.OnboardingError, match="--force"):
            onboarding.write_config(target, {}, force=False)
        assert target.read_text(encoding="utf-8") == "original\n"
        onboarding.write_config(target, {"aws": {"regions": ["us-east-1"]}}, force=True)
        assert "original" not in target.read_text(encoding="utf-8")


def test_iam_templates_ship_with_the_package() -> None:
    names = {name for name, _ in onboarding.iam_templates()}
    assert names == {
        "executor-policy.json",
        "executor-trust-policy.json",
        "member-account-roles.yaml",
        "reader-policy.json",
        "reader-trust-policy.json",
        "terraform/main.tf",
        "terraform/outputs.tf",
        "terraform/variables.tf",
        "terraform/versions.tf",
    }


def test_deploy_commands_quote_paths(tmp_path: Path) -> None:
    commands = onboarding.deploy_commands(tmp_path / "com espaço" / "iam")
    single = commands["Uma conta (CloudFormation)"]
    assert "'" in single
    assert "--capabilities CAPABILITY_NAMED_IAM" in single
    assert (
        "create-stack-instances" in commands["Várias contas (StackSet, na conta de gerenciamento)"]
    )


def test_schedule_lines() -> None:
    plan = onboarding.schedule("/opt/bin/secforge-finops", Path("/home/a b/finops.yaml"), hour=7)
    assert plan.cron == (
        "0 7 * * * /opt/bin/secforge-finops run --daily --config '/home/a b/finops.yaml' "
        ">> '/home/a b/run.log' 2>&1"
    )
    assert "SuccessExitStatus=3 4" in plan.systemd_service
    assert "OnCalendar=*-*-* 07:00:00" in plan.systemd_timer
    assert plan.windows.endswith(
        '/ST 07:00 /TR "\\"/opt/bin/secforge-finops\\" run --daily '
        '--config \\"/home/a b/finops.yaml\\""'
    )


class TestInitCli:
    def test_non_interactive(self, tmp_path: Path) -> None:
        target = tmp_path / "cfg" / "finops.yaml"
        result = runner.invoke(
            cli.app,
            [
                "init",
                "--path",
                str(target),
                "--yes",
                "--region",
                "us-east-1",
                "--region",
                "sa-east-1",
                "--currency",
                "brl",
                "--protected-tag-key",
                "acme:keep",
            ],
        )
        assert result.exit_code == 0, result.output
        config = load_config(target)
        assert config.aws.regions == ("us-east-1", "sa-east-1")
        assert config.currency.display == "BRL"
        policy = (target.parent / "iam" / "executor-policy.json").read_text(encoding="utf-8")
        assert "acme:keep" in policy
        assert "finops:protected" not in policy
        assert "secforge-finops doctor" in result.output
        assert "SuccessExitStatus=3 4" in result.output

    def test_interactive_prompts(self, tmp_path: Path) -> None:
        target = tmp_path / "finops.yaml"
        result = runner.invoke(
            cli.app, ["init", "--path", str(target)], input="eu-west-1\nauto\nsso\neur\n"
        )
        assert result.exit_code == 0, result.output
        data = yaml.safe_load(target.read_text(encoding="utf-8"))
        assert data["aws"] == {"regions": ["eu-west-1"], "profile": "sso", "accounts": "auto"}
        assert data["currency"]["display"] == "EUR"

    def test_existing_file_is_kept(self, tmp_path: Path) -> None:
        target = tmp_path / "finops.yaml"
        target.write_text("aws: {}\n", encoding="utf-8")
        result = runner.invoke(cli.app, ["init", "--path", str(target), "--yes"])
        assert result.exit_code == 1
        assert "--force" in result.output
        assert target.read_text(encoding="utf-8") == "aws: {}\n"
        assert not (tmp_path / "iam").exists()

    def test_invalid_account_is_rejected_before_writing(self, tmp_path: Path) -> None:
        target = tmp_path / "finops.yaml"
        result = runner.invoke(
            cli.app, ["init", "--path", str(target), "--yes", "--accounts", "12"]
        )
        assert result.exit_code == 1
        assert not target.exists()
