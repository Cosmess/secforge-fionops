from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from secforge_finops import __version__
from secforge_finops.cli import app

runner = CliRunner()
EXAMPLE = Path(__file__).parents[2] / "config" / "finops.example.yaml"


def test_help_lists_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "version" in result.output
    assert "config" in result.output


def test_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"secforge-finops {__version__}"


def test_config_validate_example() -> None:
    result = runner.invoke(app, ["config", "validate", "--path", str(EXAMPLE)])
    assert result.exit_code == 0, result.output
    assert "configuração válida" in result.output
    assert "remediação: desligada" in result.output


def test_config_validate_invalid_exits_1(tmp_path: Path) -> None:
    bad = tmp_path / "finops.yaml"
    bad.write_text("aws:\n  regions: []\n", encoding="utf-8")
    result = runner.invoke(app, ["config", "validate", "--path", str(bad)])
    assert result.exit_code == 1
    assert "aws.regions" in result.output


def test_unknown_command_is_usage_error() -> None:
    result = runner.invoke(app, ["nao-existe"])
    assert result.exit_code == 2
