"""Regras de arquitetura verificadas no código (SPEC §5 e §15)."""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).parents[2] / "src" / "secforge_finops"

# Só estas camadas falam com a AWS (SPEC §15: I/O só em collectors, aws e executor).
AWS_ALLOWED = ("aws", "collectors", "remediation/executor.py")
AWS_MODULES = {"boto3", "botocore"}


def imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    return roots


def test_aws_sdk_only_in_allowed_layers() -> None:
    offenders = []
    for path in PACKAGE.rglob("*.py"):
        relative = path.relative_to(PACKAGE).as_posix()
        if relative.startswith(AWS_ALLOWED):
            continue
        if imported_roots(path) & AWS_MODULES:
            offenders.append(relative)
    assert offenders == [], f"boto3/botocore fora das camadas permitidas: {offenders}"


def test_llm_sdk_only_in_provider() -> None:
    """Só `agents/llm.py` fala com o LLM; o resto usa a interface `LLMProvider`."""
    offenders = [
        path.relative_to(PACKAGE).as_posix()
        for path in PACKAGE.rglob("*.py")
        if path.relative_to(PACKAGE).as_posix() != "agents/llm.py"
        and imported_roots(path) & {"anthropic", "httpx", "httpx2"}
    ]
    assert offenders == []


def test_agents_never_touch_aws_or_shell() -> None:
    forbidden = AWS_MODULES | {"subprocess", "socket", "os.system"}
    offenders = [
        path.relative_to(PACKAGE).as_posix()
        for path in (PACKAGE / "agents").rglob("*.py")
        if imported_roots(path) & forbidden
    ]
    assert offenders == []


def test_analysis_is_pure() -> None:
    forbidden = AWS_MODULES | {"socket", "urllib", "http", "requests", "httpx", "subprocess"}
    offenders = [
        path.relative_to(PACKAGE).as_posix()
        for path in (PACKAGE / "analysis").rglob("*.py")
        if imported_roots(path) & forbidden
    ]
    assert offenders == []


def test_no_float_in_money_annotations() -> None:
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                name = node.target.id
                if any(word in name for word in ("amount", "savings", "cost", "price")):
                    assert "float" not in ast.unparse(node.annotation), f"{path}: {name}"


def test_network_only_in_notifier_transports() -> None:
    """Slack e Teams passam por `notifiers/http.py`; e-mail por `notifiers/email.py`."""
    allowed = {"notifiers/http.py", "notifiers/email.py"}
    forbidden = {"urllib", "smtplib", "socket", "http", "requests"}
    offenders = [
        relative
        for path in PACKAGE.rglob("*.py")
        if (relative := path.relative_to(PACKAGE).as_posix()) not in allowed
        and imported_roots(path) & forbidden
    ]
    assert offenders == []


def test_mcp_sdk_only_in_mcp_server() -> None:
    offenders = [
        relative
        for path in PACKAGE.rglob("*.py")
        if not (relative := path.relative_to(PACKAGE).as_posix()).startswith("mcp_server/")
        and "mcp" in imported_roots(path)
    ]
    assert offenders == []


MCP_REMEDIATION_ALLOWED = {
    "secforge_finops.remediation.planner",
    "secforge_finops.remediation.store",
    "secforge_finops.remediation.describe",
}
DECISION_MODULES = {
    "secforge_finops.remediation.approvals",
    "secforge_finops.remediation.executor",
}


def _module_path(module: str) -> Path | None:
    relative = module.removeprefix("secforge_finops").lstrip(".").replace(".", "/")
    for candidate in (PACKAGE / f"{relative}.py", PACKAGE / relative / "__init__.py"):
        if relative and candidate.exists():
            return candidate
    return None


def _reachable(start: Path) -> set[str]:
    """Módulos do pacote alcançados a partir de `start`, por import absoluto."""
    seen: set[str] = set()
    pending = [start]
    while pending:
        path = pending.pop()
        for module in imported_modules(path):
            if not module.startswith("secforge_finops") or module in seen:
                continue
            seen.add(module)
            if (found := _module_path(module)) is not None:
                pending.append(found)
    return seen


def test_mcp_server_never_reaches_approval_or_executor() -> None:
    """Aprovar e executar nunca passam pelo MCP (SPEC §5; ADR-0016).

    O MCP importa só planner, store e describe da remediação, e nada do que ele alcança,
    nem indiretamente, chega a approvals ou executor.
    """
    for path in (PACKAGE / "mcp_server").rglob("*.py"):
        direct = {m for m in imported_modules(path) if "remediation" in m}
        assert direct <= MCP_REMEDIATION_ALLOWED, (path, direct - MCP_REMEDIATION_ALLOWED)
        assert not _reachable(path) & DECISION_MODULES, path


def test_executor_role_only_in_executor() -> None:
    """Só o executor menciona a role executor e assume role com session policy."""
    offenders = [
        path.relative_to(PACKAGE).as_posix()
        for path in PACKAGE.rglob("*.py")
        if path.relative_to(PACKAGE).as_posix() != "remediation/executor.py"
        and "executor_role_name" in path.read_text(encoding="utf-8")
        and path.name not in {"config.py", "onboarding.py", "diagnostics.py"}
    ]
    assert offenders == []


def test_planner_and_playbooks_never_write() -> None:
    """Planner, guards e playbooks não alcançam o executor."""
    for name in ("planner.py", "approvals.py", "store.py", "describe.py"):
        assert "secforge_finops.remediation.executor" not in _reachable(
            PACKAGE / "remediation" / name
        ), name
    for path in (PACKAGE / "remediation" / "playbooks").glob("*.py"):
        assert not imported_roots(path) & AWS_MODULES, path


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def test_init_only_writes_local_files() -> None:
    """O `init` não fala com a AWS nem com a remediação (ADR-0014)."""
    modules = imported_modules(PACKAGE / "onboarding.py")
    assert not any(
        name.startswith(
            ("secforge_finops.aws", "secforge_finops.collectors", "secforge_finops.remediation")
        )
        for name in modules
    ), modules


def test_doctor_never_reaches_remediation() -> None:
    for path in (PACKAGE / "doctor.py", PACKAGE / "collectors" / "diagnostics.py"):
        assert not any("remediation" in name for name in imported_modules(path)), path


def test_slack_sdk_only_in_listener() -> None:
    """O Bolt e o slack_sdk ficam no listener; o resto do Slack usa `notifiers/http.py`."""
    offenders = [
        path.relative_to(PACKAGE).as_posix()
        for path in PACKAGE.rglob("*.py")
        if path.relative_to(PACKAGE).as_posix() != "notifiers/slack_listener.py"
        and imported_roots(path) & {"slack_bolt", "slack_sdk"}
    ]
    assert offenders == []


def test_slack_decision_never_reaches_executor() -> None:
    """O clique no Slack só aprova ou recusa; executar vem injetado pelo `slack-listen`."""
    reachable = _reachable(PACKAGE / "remediation" / "slack_approval.py")
    assert "secforge_finops.remediation.executor" not in reachable
    assert not imported_roots(PACKAGE / "remediation" / "slack_approval.py") & AWS_MODULES


def test_subprocess_only_in_claude_mode() -> None:
    """Só o `install-claude` abre subprocesso, e só para o instalador empacotado."""
    offenders = [
        path.relative_to(PACKAGE).as_posix()
        for path in PACKAGE.rglob("*.py")
        if path.relative_to(PACKAGE).as_posix() != "claude_mode.py"
        and imported_roots(path) & {"subprocess"}
    ]
    assert offenders == []
