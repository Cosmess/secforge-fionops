"""Modo Claude Code (SPEC §13.1, F6b): guard, suíte, instalador idempotente e conteúdo.

O instalador roda de verdade num diretório temporário, com um `claude` falso no
PATH que só registra as chamadas. Nada toca o ~/.claude real nem a AWS.
"""

from __future__ import annotations

import ast
import json
import os
import re
import stat
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from secforge_finops.mcp_server.server import EXPOSED_TOOLS, PLAN_TOOLS

ROOT = Path(__file__).parents[2]
HOOKS = ROOT / "claude" / "hooks"
GUARD = HOOKS / "finops-guard"
SUITE = HOOKS / "finops-guard-test"
INSTALLER = ROOT / "install-claude.sh"
BB_GUARD = {"type": "command", "command": "/home/u/.claude/hooks/bb-guard"}
MCP_PREFIX = "mcp__secforge-finops__"


def load_guard() -> ModuleType:
    loader = SourceFileLoader("finops_guard", str(GUARD))
    module = ModuleType(loader.name)
    module.__file__ = str(GUARD)
    loader.exec_module(module)
    return module


guard = load_guard()


def decide(command: str, **kwargs: Any) -> str | None:
    verdict = guard.Guard(**kwargs).check(command)
    decision: str | None = verdict.decision
    return decision


class TestGuard:
    def test_only_stdlib_and_no_package_import(self) -> None:
        tree = ast.parse(GUARD.read_text(encoding="utf-8"))
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])
        assert roots <= set(sys.stdlib_module_names) | {"__future__"}, roots
        assert "secforge_finops" not in roots

    def test_suite_passes(self) -> None:
        result = subprocess.run(  # noqa: S603
            [sys.executable, str(SUITE), str(GUARD)],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert re.search(r"finops-guard: (\d+)/\1 casos ok", result.stdout)

    def test_never_answers_allow(self) -> None:
        assert decide("aws ec2 describe-volumes") is None
        assert '"allow"' not in GUARD.read_text(encoding="utf-8")

    def test_region_and_profile_from_guard_json(self) -> None:
        allowed = {"allowed_profiles": ["finops"], "allowed_regions": ["sa-east-1"]}
        assert (
            decide("aws --profile finops --region sa-east-1 ec2 describe-volumes", **allowed)
            is None
        )
        assert decide("aws --region us-west-2 ec2 describe-volumes", **allowed) == "ask"
        assert decide("aws --region sa-east-1 ec2 describe-volumes") == "ask"  # sem guard.json

    def test_output_follows_the_hook_protocol(self) -> None:
        output = guard.main(
            json.dumps({"tool_name": "Bash", "tool_input": {"command": "aws ec2 delete-volume"}})
        )
        decision = json.loads(output)["hookSpecificOutput"]
        assert decision["hookEventName"] == "PreToolUse"
        assert decision["permissionDecision"] == "deny"
        assert decision["permissionDecisionReason"].startswith("finops-guard: ")
        assert guard.main(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})) == ""

    def test_log_is_private_and_redacted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SECFORGE_FINOPS_HOME", str(tmp_path))
        command = "SLACK_BOT_TOKEN=xoxb-123-abc aws ec2 stop-instances --instance-ids i-1"
        guard.main(json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}))
        log = tmp_path / "guard.log"
        text = log.read_text(encoding="utf-8")
        assert "xoxb-123-abc" not in text
        assert json.loads(text)["decision"] == "deny"
        if os.name == "posix":
            assert stat.S_IMODE(log.stat().st_mode) == 0o600


def frontmatter(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    assert match, f"{path} sem frontmatter"
    data: dict[str, Any] = yaml.safe_load(match.group(1))
    return data, match.group(2)


def tools_in(value: str | list[str]) -> set[str]:
    items = value if isinstance(value, list) else re.split(r"[,\s]+", value)
    return {item.strip() for item in items if item.strip()}


class TestContent:
    def test_agent_only_has_read_only_mcp_tools(self) -> None:
        meta, body = frontmatter(ROOT / "claude" / "agents" / "finops-analyst.md")
        assert meta["name"] == "finops-analyst"
        assert meta["description"]
        tools = tools_in(meta["tools"])
        assert tools == {MCP_PREFIX + name for name in (*EXPOSED_TOOLS, *PLAN_TOOLS)}
        assert "Nunca faça conta" in body

    @pytest.mark.parametrize("name", ["custos", "anomalia", "desperdicio", "plano"])
    def test_commands(self, name: str) -> None:
        meta, body = frontmatter(ROOT / "claude" / "commands" / f"{name}.md")
        assert meta["description"]
        assert meta["disable-model-invocation"] is True
        allowed = {MCP_PREFIX + tool for tool in (*EXPOSED_TOOLS, *PLAN_TOOLS)}
        assert tools_in(meta["allowed-tools"]) <= allowed
        assert "$ARGUMENTS" in body

    def test_only_existing_tools_are_mentioned(self) -> None:
        for path in (ROOT / "claude").rglob("*.md"):
            text = path.read_text(encoding="utf-8")
            mentioned = set(re.findall(r"\b(?:get|list|propose|approve|execute)_[a-z_]+\b", text))
            # `approve_command` é um campo do resultado de propose_remediation, não uma tool.
            mentioned -= {"approve_command"}
            assert mentioned <= {*EXPOSED_TOOLS, *PLAN_TOOLS}, (path, mentioned)

    def test_plan_command_never_approves(self) -> None:
        _, body = frontmatter(ROOT / "claude" / "commands" / "plano.md")
        assert "nunca aprova nem executa" in body


# --- instalador ---------------------------------------------------------------


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    """PATH com um `claude` falso que registra as chamadas, e estado temporário."""
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    calls = tmp_path / "claude-calls.log"
    registered = tmp_path / "mcp-registered"
    (fakebin / "claude").write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{calls}"\n'
        'if [ "$1 $2" = "mcp get" ]; then\n'
        f'  [ -f "{registered}" ] && exit 0 || exit 1\n'
        "fi\n"
        'if [ "$1 $2" = "mcp add" ]; then\n'
        f'  touch "{registered}"\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    (fakebin / "claude").chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    (state / "finops.yaml").write_text(
        "aws:\n  profile: finops\n  regions: [sa-east-1]\n", encoding="utf-8"
    )
    venv_bin = Path(sys.executable).parent  # tem o secforge-finops do ambiente de teste
    return {
        "PATH": os.pathsep.join([str(fakebin), str(venv_bin), "/usr/bin", "/bin"]),
        "HOME": str(tmp_path / "home"),
        "SECFORGE_FINOPS_HOME": str(state),
        "CALLS": str(calls),
    }


def install(env: dict[str, str], claude_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["bash", str(INSTALLER), "--claude-dir", str(claude_dir), *args],  # noqa: S607
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=180,
    )


def settings_with_bb_guard(claude_dir: Path) -> Path:
    claude_dir.mkdir(parents=True)
    path = claude_dir / "settings.json"
    path.write_text(
        json.dumps(
            {"model": "opus", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [BB_GUARD]}]}}
        ),
        encoding="utf-8",
    )
    return path


def pre_tool_use(path: Path) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))["hooks"][
        "PreToolUse"
    ]
    return groups


def test_installer_merges_and_is_idempotent(env: dict[str, str], tmp_path: Path) -> None:
    claude_dir = tmp_path / "claude"
    settings = settings_with_bb_guard(claude_dir)

    first = install(env, claude_dir)
    assert first.returncode == 0, first.stdout + first.stderr
    groups = pre_tool_use(settings)
    assert groups[0] == {"matcher": "Bash", "hooks": [BB_GUARD]}  # o existente fica intacto
    assert groups[1]["matcher"] == "Bash|Read|Grep|Glob|mcp__.*"
    assert groups[1]["hooks"] == [
        {"type": "command", "command": str(claude_dir / "hooks" / "finops-guard"), "timeout": 10}
    ]
    assert json.loads(settings.read_text(encoding="utf-8"))["model"] == "opus"
    for relative in (
        "agents/finops-analyst.md",
        "skills/custos/SKILL.md",
        "skills/plano/SKILL.md",
        "skills/finops-aws/SKILL.md",
        "hooks/finops-guard",
        "hooks/finops-guard-test",
    ):
        assert (claude_dir / relative).is_file(), relative
    assert os.access(claude_dir / "hooks" / "finops-guard", os.X_OK)
    guard_json = json.loads((Path(env["SECFORGE_FINOPS_HOME"]) / "guard.json").read_text())
    assert guard_json == {"profiles": ["finops"], "regions": ["sa-east-1", "us-east-1"]}
    assert "casos ok" in first.stdout
    backups = sorted(p.name for p in claude_dir.glob("*.bak-*"))
    assert len(backups) == 1  # só o settings.json, que mudou

    second = install(env, claude_dir)
    assert second.returncode == 0, second.stdout + second.stderr
    assert pre_tool_use(settings) == groups  # nada duplicado
    assert "backup" not in second.stdout
    assert "instalado" not in second.stdout
    assert sorted(p.name for p in claude_dir.glob("*.bak-*")) == backups

    calls = Path(env["CALLS"]).read_text(encoding="utf-8").splitlines()
    adds = [call for call in calls if call.startswith("mcp add")]
    assert adds == ["mcp add --scope user secforge-finops -- secforge-finops mcp"]


def test_changed_file_gets_a_backup(env: dict[str, str], tmp_path: Path) -> None:
    claude_dir = tmp_path / "claude"
    assert install(env, claude_dir, "--no-mcp").returncode == 0
    agent = claude_dir / "agents" / "finops-analyst.md"
    agent.write_text("editado à mão\n", encoding="utf-8")
    result = install(env, claude_dir, "--no-mcp")
    assert result.returncode == 0
    backups = list(agent.parent.glob("finops-analyst.md.bak-*"))
    assert [b.read_text(encoding="utf-8") for b in backups] == ["editado à mão\n"]
    assert agent.read_text(encoding="utf-8") != "editado à mão\n"


def test_invalid_settings_are_never_overwritten(env: dict[str, str], tmp_path: Path) -> None:
    claude_dir = tmp_path / "claude"
    claude_dir.mkdir()
    settings = claude_dir / "settings.json"
    settings.write_text("{ isto não é json", encoding="utf-8")
    result = install(env, claude_dir, "--no-mcp")
    assert result.returncode != 0
    assert "nada foi alterado" in result.stdout + result.stderr
    assert settings.read_text(encoding="utf-8") == "{ isto não é json"


def test_uninstall_keeps_other_hooks(env: dict[str, str], tmp_path: Path) -> None:
    claude_dir = tmp_path / "claude"
    settings = settings_with_bb_guard(claude_dir)
    assert install(env, claude_dir, "--no-mcp").returncode == 0
    result = install(env, claude_dir, "--uninstall")
    assert result.returncode == 0, result.stdout + result.stderr
    assert pre_tool_use(settings) == [{"matcher": "Bash", "hooks": [BB_GUARD]}]
    assert not (claude_dir / "hooks" / "finops-guard").exists()
    assert not (claude_dir / "skills" / "custos").exists()
