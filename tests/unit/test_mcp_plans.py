"""Tools de plano do MCP (F7, ADR-0016): só criam plano pendente e leem status."""

from __future__ import annotations

from typing import Any

import pytest
from mcp import ClientSession

from secforge_finops.aws.session import AwsSessions
from secforge_finops.mcp_server.server import EXPOSED_TOOLS, PLAN_TOOLS
from secforge_finops.mcp_server.service import ReadOnlyService, ServiceError
from secforge_finops.models import FindingKind, PlanStatus
from secforge_finops.remediation.store import PlanStore
from tests.conftest import FakeClock
from tests.unit.remediation.helpers import Env, env, inventory_of, make_config, make_finding
from tests.unit.test_mcp import WRITE_WORDS, with_client

__all__ = ["env"]  # fixture compartilhada


def service_for(env: Env, *, enabled: bool = True) -> ReadOnlyService:
    return ReadOnlyService(
        config=make_config(enabled=enabled),
        sessions_factory=lambda config: AwsSessions(
            config.aws, session_factory=lambda **_kw: env.session
        ),
        llm_factory=lambda _config: None,
        clock=FakeClock(env.now),
    )


def test_plan_tools_only_with_remediation_enabled(env: Env) -> None:
    async def disabled(client: ClientSession) -> None:
        names = tuple(tool.name for tool in (await client.list_tools()).tools)
        assert names == EXPOSED_TOOLS

    async def enabled(client: ClientSession) -> None:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert tuple(tools) == EXPOSED_TOOLS + PLAN_TOOLS
        for name, tool in tools.items():
            assert not any(word in name for word in WRITE_WORDS), name
            assert tool.annotations is not None
            assert tool.annotations.destructiveHint is False
        propose = tools["propose_remediation"].annotations
        assert propose is not None
        assert propose.readOnlyHint is False
        assert propose.idempotentHint is True
        status = tools["get_plan_status"].annotations
        assert status is not None
        assert status.readOnlyHint is True

    with_client(service_for(env, enabled=False), disabled)
    with_client(service_for(env), enabled)


def test_propose_creates_pending_plan_and_returns_the_command(env: Env) -> None:
    volume = env.volume()
    finding = make_finding(FindingKind.EBS_UNATTACHED, volume)
    inventory_of([finding], env.now)
    service = service_for(env)
    result = service.propose_remediation(finding.id)
    assert result["created"] is True
    plan_id = result["plan"]["plan_id"]
    assert result["approve_command"] == f"secforge-finops approve {plan_id}"
    assert "não aprova nem executa" in result["note"]
    assert "123456789012" not in str(result)  # conta mascarada
    assert PlanStore().load(plan_id).status is PlanStatus.PENDING

    again = service.propose_remediation(finding.id)
    assert again["reused"] is True
    assert again["plan"]["plan_id"] == plan_id

    status = service.plan_status(plan_id)
    assert status["plan"]["status"] == "pendente"
    assert "next_step" in status["plan"]


def test_propose_reports_blockers_and_errors(env: Env) -> None:
    service = service_for(env)
    with pytest.raises(ServiceError, match="waste"):
        service.propose_remediation("ebs_unattached:vol-1")
    volume = env.volume()
    env.tag(volume, "finops:protected", "true")
    finding = make_finding(FindingKind.EBS_UNATTACHED, volume)
    inventory_of([finding], env.now)
    blocked: dict[str, Any] = service.propose_remediation(finding.id)
    assert blocked["created"] is False
    assert any("proteg" in problem for problem in blocked["problems"])
    with pytest.raises(ServiceError, match="não encontrado"):
        service.plan_status("plan-0123456789ab")
