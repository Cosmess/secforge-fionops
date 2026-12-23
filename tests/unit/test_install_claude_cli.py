"""`secforge-finops install-claude`: localiza o instalador e repassa as opções."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from secforge_finops import claude_mode, cli

runner = CliRunner()
ROOT = Path(__file__).resolve().parents[2]


def test_assets_come_from_the_clone_when_running_from_source() -> None:
    assets = claude_mode.assets_dir()
    assert (assets / "install-claude.sh").is_file()
    assert (assets / "claude" / "hooks" / "finops-guard").is_file()
    assert (assets / "skills" / "finops-aws" / "SKILL.md").is_file()


def test_wheel_ships_the_installer_in_the_repository_layout() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    mapping = config["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert mapping == {
        "install-claude.sh": "secforge_finops/_claude/install-claude.sh",
        "claude": "secforge_finops/_claude/claude",
        "skills/finops-aws": "secforge_finops/_claude/skills/finops-aws",
    }
    for source in mapping:
        assert (ROOT / source).exists()


def test_cli_passes_options_and_exit_code(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def fake(args: list[str]) -> int:
        calls.append(args)
        return 0 if len(calls) == 1 else 1

    monkeypatch.setattr(cli, "claude_installer", fake)
    result = runner.invoke(cli.app, ["install-claude", "--claude-dir", str(tmp_path), "--no-mcp"])
    assert result.exit_code == 0, result.output
    assert calls[0] == ["--claude-dir", str(tmp_path), "--no-mcp"]

    result = runner.invoke(cli.app, ["install-claude", "--uninstall"])
    assert result.exit_code == 1
    assert calls[1] == ["--uninstall"]


def test_missing_assets_is_actionable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(claude_mode, "_PACKAGED", tmp_path / "nada")
    monkeypatch.setattr(claude_mode, "_SOURCE", tmp_path / "nada")
    monkeypatch.setattr(cli, "claude_installer", claude_mode.run_installer)
    result = runner.invoke(cli.app, ["install-claude", "--no-mcp"])
    assert result.exit_code == 1
    assert "uv tool install --force secforge-finops" in result.output


def test_runs_the_real_script(tmp_path: Path) -> None:
    code = claude_mode.run_installer(["--help"])
    assert code == 0
