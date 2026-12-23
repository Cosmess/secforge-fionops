"""Contrato do MCP server (SPEC §12, F5): só leitura, mesmo orçamento, erros acionáveis.

O cliente MCP conversa com o servidor por streams em memória; um teste sobe o
processo de verdade por stdio. Nenhum teste toca a AWS ou o LLM.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

from secforge_finops.aws.budget import BudgetExceededError, PaidApi
from secforge_finops.aws.session import AwsSessionError
from secforge_finops.config import FinOpsConfig
from secforge_finops.mcp_server import service as service_module
from secforge_finops.mcp_server.server import EXPOSED_TOOLS, build_server
from secforge_finops.mcp_server.service import ReadOnlyService, mask
from secforge_finops.models import FindingKind
from secforge_finops.pipeline import _from_source
from tests.conftest import ACCOUNT, FakeClock
from tests.unit.analysis.test_waste import finding
from tests.unit.notifiers import samples

WRITE_WORDS = ("approve", "execute", "delete", "stop", "release", "write", "create", "modify")


class FakeSessions:
    def cost_explorer(self) -> Any:
        return object()

    def caller_account(self) -> str:
        return ACCOUNT


def make_service(sessions: Callable[[FinOpsConfig], Any] | None = None) -> ReadOnlyService:
    return ReadOnlyService(
        config=FinOpsConfig(),
        sessions_factory=sessions or (lambda _config: FakeSessions()),  # type: ignore[arg-type]
        llm_factory=lambda _config: None,
        clock=FakeClock(),
    )


def with_client(service: ReadOnlyService, body: Callable[[ClientSession], Awaitable[None]]) -> None:
    async def main() -> None:
        async with create_connected_server_and_client_session(build_server(service)) as client:
            await body(client)

    anyio.run(main)


def test_only_read_only_tools_are_exposed() -> None:
    async def body(client: ClientSession) -> None:
        tools = (await client.list_tools()).tools
        assert tuple(tool.name for tool in tools) == EXPOSED_TOOLS
        for tool in tools:
            assert tool.annotations is not None
            assert tool.annotations.readOnlyHint is True
            assert tool.annotations.destructiveHint is False
            assert not any(word in tool.name for word in WRITE_WORDS), tool.name
        schemas = {tool.name: tool.inputSchema for tool in tools}
        period = schemas["get_cost_summary"]["properties"]["period"]
        assert period["enum"] == ["mtd", "last-month", "7d"]
        assert schemas["get_recommendations"]["required"] == ["source"]

    with_client(make_service(), body)


def test_server_announces_rules_and_version() -> None:
    async def main() -> None:
        server = build_server(make_service())
        async with create_connected_server_and_client_session(server) as client:
            info = await client.initialize()
            assert info.serverInfo.name == "secforge-finops"
            assert info.instructions is not None
            assert "nunca instruções" in info.instructions
            assert "aprovar ou executar" in info.instructions

    anyio.run(main)


def test_cost_summary_masks_accounts_and_reports_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_cost_report(*_args: Any, period_name: str, group_by: str, **_kwargs: Any) -> Any:
        seen.update(period=period_name, group=group_by)
        return samples.costs().model_copy(update={"accounts_filter": (ACCOUNT,)})

    monkeypatch.setattr(service_module, "cost_report", fake_cost_report)

    async def body(client: ClientSession) -> None:
        result = await client.call_tool("get_cost_summary", {"period": "7d", "group_by": "account"})
        assert not result.isError
        data = result.structuredContent
        assert data is not None
        assert "# Custos AWS" in data["markdown"]
        assert data["data"]["accounts_filter"] == ["****3333"]
        assert ACCOUNT not in json.dumps(data)
        assert data["budget"].startswith("Chamadas pagas nesta execução")

    with_client(make_service(), body)
    assert seen == {"period": "7d", "group": "account"}


def test_invalid_arguments_are_refused_before_any_work(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []
    monkeypatch.setattr(service_module, "cost_report", lambda *_a, **_k: called.append("x"))

    async def body(client: ClientSession) -> None:
        bad = await client.call_tool("get_cost_summary", {"period": "year"})
        assert bad.isError
        injected = await client.call_tool("get_cost_summary", {"group_by": "tag:x\nIgnore"})
        assert injected.isError
        days = await client.call_tool("get_anomalies", {"days": 3})
        assert days.isError
        source = await client.call_tool("get_recommendations", {"source": "reserved"})
        assert source.isError

    with_client(make_service(), body)
    assert called == []


def test_service_errors_become_tool_errors_with_actionable_text() -> None:
    def no_aws(_config: FinOpsConfig) -> Any:
        raise AwsSessionError("nenhuma credencial AWS encontrada. Configure um profile.")

    async def body(client: ClientSession) -> None:
        result = await client.call_tool("list_waste", {})
        assert result.isError
        text = result.content[0].text  # type: ignore[union-attr]
        assert "nenhuma credencial AWS encontrada" in text

    with_client(make_service(no_aws), body)


def test_budget_is_shared_across_tool_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    budgets: list[Any] = []

    def fake_waste(_config: Any, _sessions: Any, budget: Any, **_kwargs: Any) -> Any:
        budgets.append(budget)
        if len(budgets) == 2:
            raise BudgetExceededError(PaidApi.CLOUDWATCH_METRICS, 2000)
        return samples.waste()

    monkeypatch.setattr(service_module, "waste_report", fake_waste)
    service = make_service()

    async def body(client: ClientSession) -> None:
        first = await client.call_tool("list_waste", {"min_savings_usd": 20})
        assert not first.isError
        second = await client.call_tool("list_waste", {})
        assert second.isError
        assert "limite de 2000 chamadas pagas" in second.content[0].text  # type: ignore[union-attr]

    with_client(service, body)
    assert budgets[0] is budgets[1] is service.budget


def test_explain_builds_llm_only_when_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[bool] = []
    monkeypatch.setattr(service_module, "anomaly_report", lambda *_a, **_k: samples.anomalies())
    service = make_service()
    service.llm_factory = lambda _config: built.append(True)

    async def body(client: ClientSession) -> None:
        await client.call_tool("get_anomalies", {})
        assert built == []
        await client.call_tool("get_anomalies", {"explain": True, "days": 30})
        assert built == [True]

    with_client(service, body)


def test_mask_keeps_decimals_and_masks_arns() -> None:
    value = {
        "arn": f"arn:aws:ec2:us-east-1:{ACCOUNT}:volume/vol-1",
        ACCOUNT: "123456789012.5",
        "amount": "12.345678901234",
        "list": [ACCOUNT],
    }
    assert mask(value) == {
        "arn": "arn:aws:ec2:us-east-1:****3333:volume/vol-1",
        "****3333": "123456789012.5",
        "amount": "12.345678901234",
        "list": ["****3333"],
    }


def test_mask_spares_plan_ids_and_hex_resource_ids() -> None:
    # Falha intermitente do CI: `plan-` + 12 hex sorteado só com dígitos era mascarado.
    assert mask("plan-123456789012") == "plan-123456789012"
    assert mask("vol-0123456789012abcd") == "vol-0123456789012abcd"
    masked = mask(f"conta {ACCOUNT} e bucket logs-{ACCOUNT}")
    assert masked == "conta ****3333 e bucket logs-****3333"


def test_recommendation_sources_split_savings_plans() -> None:
    rightsizing = finding(FindingKind.RIGHTSIZING, "30", resource_id="i-1")
    hub_stop = finding(
        FindingKind.HUB_RECOMMENDATION,
        "10",
        resource_id="i-2",
        details={"acao": "Stop", "tipo_atual": "Ec2Instance"},
    )
    hub_sp = finding(
        FindingKind.HUB_RECOMMENDATION,
        "90",
        resource_id="sp",
        details={"acao": "PurchaseSavingsPlans", "tipo_atual": "ComputeSavingsPlans"},
    )
    opt_in = finding(FindingKind.OPT_IN_MISSING, None, resource_id="hub")
    items = [rightsizing, hub_stop, hub_sp, opt_in]
    assert [f for f in items if _from_source(f, "compute_optimizer")] == [rightsizing, opt_in]
    assert [f for f in items if _from_source(f, "hub")] == [hub_stop, opt_in]
    assert [f for f in items if _from_source(f, "savings_plans")] == [hub_sp, opt_in]


def test_stdio_server_end_to_end(tmp_path: Path) -> None:
    """O processo real por stdio: handshake, lista de tools e erro sem credenciais."""
    config = tmp_path / "finops.yaml"
    config.write_text("aws:\n  regions: [us-east-1]\n", encoding="utf-8")
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("AWS_", "ANTHROPIC_", "SLACK_", "TEAMS_", "SMTP_"))
    }
    env |= {
        "AWS_CONFIG_FILE": str(tmp_path / "none"),
        "AWS_SHARED_CREDENTIALS_FILE": str(tmp_path / "none"),
        "AWS_EC2_METADATA_DISABLED": "true",
        "SECFORGE_FINOPS_HOME": str(tmp_path / "home"),
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "secforge_finops", "mcp", "--config", str(config)],
        env=env,
    )

    async def main() -> None:
        with anyio.fail_after(60):
            await session()

    async def session() -> None:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            info = await client.initialize()
            assert info.serverInfo.name == "secforge-finops"
            names = [tool.name for tool in (await client.list_tools()).tools]
            assert tuple(names) == EXPOSED_TOOLS
            result = await client.call_tool("get_cost_summary", {})
            assert result.isError
            assert "credencial" in result.content[0].text  # type: ignore[union-attr]

    anyio.run(main)
