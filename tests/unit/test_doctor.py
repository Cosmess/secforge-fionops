"""`doctor` (SPEC §16, F6): só leitura, cada problema vira um `Check` acionável.

As sondas falam com clientes boto3 sob Stubber; nenhuma chamada sai da máquina.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from botocore.stub import Stubber
from typer.testing import CliRunner

from secforge_finops import cli
from secforge_finops import doctor as diagnosis
from secforge_finops.aws.budget import CallBudget
from secforge_finops.aws.session import AwsSessionError
from secforge_finops.cache.store import CacheStore
from secforge_finops.collectors import diagnostics
from secforge_finops.collectors.cost_explorer import CostExplorerCollector
from secforge_finops.collectors.diagnostics import PROBES, Check
from secforge_finops.config import FinOpsConfig
from tests.conftest import ACCOUNT, FakeClock, fake_session

runner = CliRunner()


class Creds:
    def __init__(self, method: str, token: str | None) -> None:
        self.method = method
        self.token = token


class FakeBase:
    """Sessão boto3 falsa: um cliente real com Stubber por serviço."""

    def __init__(self, creds: Creds | None = None) -> None:
        self._session = fake_session()
        self.clients: dict[str, Any] = {}
        self.stubbers: dict[str, Stubber] = {}
        self.creds = creds or Creds("sso", "token")

    def stub(self, service: str) -> Stubber:
        if service not in self.stubbers:
            client = self._session.client(service, region_name="us-east-1")  # type: ignore[call-overload]
            self.clients[service] = client
            self.stubbers[service] = Stubber(client)
            self.stubbers[service].activate()
        return self.stubbers[service]

    def client(self, service: str, **_kwargs: Any) -> Any:
        self.stub(service)
        return self.clients[service]

    def get_credentials(self) -> Creds:
        return self.creds

    def verify(self) -> None:
        for stubber in self.stubbers.values():
            stubber.assert_no_pending_responses()


class FakeSessions:
    def __init__(self, base: FakeBase, *, unreachable: tuple[str, ...] = ()) -> None:
        self.base = base
        self.unreachable = unreachable

    def caller_account(self) -> str:
        return ACCOUNT

    def reader_session(self, account: str) -> Any:
        if account in self.unreachable:
            raise AwsSessionError("sem role")
        return object()


@pytest.fixture
def base() -> Iterator[FakeBase]:
    fake = FakeBase()
    yield fake
    fake.verify()


def sessions(base: FakeBase, **kwargs: Any) -> Any:
    return FakeSessions(base, **kwargs)


def denied(stubber: Stubber, operation: str, code: str = "AccessDeniedException") -> None:
    stubber.add_client_error(operation, service_error_code=code, http_status_code=400)


class TestCredentials:
    def test_sso_is_ok_and_account_is_masked(self, base: FakeBase) -> None:
        check = diagnostics.credentials(sessions(base))
        assert check.status == "ok"
        assert ACCOUNT not in check.detail

    def test_long_lived_key_warns(self) -> None:
        check = diagnostics.credentials(sessions(FakeBase(Creds("env", None))))
        assert check.status == "aviso"
        assert "SSO" in check.how

    def test_missing_credentials_fail(self, base: FakeBase) -> None:
        class NoCreds(FakeSessions):
            def caller_account(self) -> str:
                raise AwsSessionError("nenhuma credencial AWS encontrada")

        check = diagnostics.credentials(NoCreds(base))  # type: ignore[arg-type]
        assert check.status == "falha"
        assert "sso" in check.how


class TestRegions:
    def response(self) -> dict[str, Any]:
        return {
            "Regions": [
                {"RegionName": "us-east-1", "OptInStatus": "opt-in-not-required"},
                {"RegionName": "af-south-1", "OptInStatus": "not-opted-in"},
            ]
        }

    def test_ok(self, base: FakeBase) -> None:
        base.stub("ec2").add_response("describe_regions", self.response(), {"AllRegions": True})
        assert diagnostics.regions(sessions(base), ("us-east-1",)).status == "ok"

    def test_typo_and_disabled_region_fail(self, base: FakeBase) -> None:
        base.stub("ec2").add_response("describe_regions", self.response())
        base.stub("ec2").add_response("describe_regions", self.response())
        typo = diagnostics.regions(sessions(base), ("us-east-1", "us-est-1"))
        assert typo.status == "falha"
        assert "us-est-1" in typo.detail
        disabled = diagnostics.regions(sessions(base), ("af-south-1",))
        assert disabled.status == "falha"
        assert "não habilitada" in disabled.detail


class TestCostExplorerProbes:
    @pytest.fixture
    def collector(
        self, base: FakeBase, cache: CacheStore, budget: CallBudget, clock: FakeClock
    ) -> CostExplorerCollector:
        return CostExplorerCollector(
            base.client("ce"), cache=cache, budget=budget, clock=clock, scope=ACCOUNT
        )

    def test_cost_explorer_ok_and_denied(
        self, base: FakeBase, collector: CostExplorerCollector, clock: FakeClock
    ) -> None:
        today = clock().date()
        base.stub("ce").add_response("get_cost_and_usage", {"ResultsByTime": []})
        assert diagnostics.cost_explorer(collector, today).status == "ok"

    def test_cost_explorer_denied_is_actionable(
        self, base: FakeBase, collector: CostExplorerCollector, clock: FakeClock
    ) -> None:
        denied(base.stub("ce"), "get_cost_and_usage")
        check = diagnostics.cost_explorer(collector, clock().date())
        assert check.status == "falha"
        assert "init" in check.detail

    def test_no_monitor_warns_without_creating(
        self, base: FakeBase, collector: CostExplorerCollector, clock: FakeClock
    ) -> None:
        base.stub("ce").add_response("get_anomaly_monitors", {"AnomalyMonitors": []})
        check = diagnostics.monitors(collector, clock().date())
        assert check.status == "aviso"
        assert "não cria" in check.how

    def test_missing_cost_tag_warns(
        self, base: FakeBase, collector: CostExplorerCollector, clock: FakeClock
    ) -> None:
        base.stub("ce").add_response(
            "get_tags", {"Tags": ["team"], "ReturnSize": 1, "TotalSize": 1}
        )
        check = diagnostics.cost_tags(collector, clock().date(), ("team", "env"))
        assert check.status == "aviso"
        assert check.detail.endswith("env")

    def test_no_cost_tags_configured_is_skipped(
        self, collector: CostExplorerCollector, clock: FakeClock
    ) -> None:
        assert diagnostics.cost_tags(collector, clock().date(), ()).status == "pulado"


def test_opt_ins_warn_with_the_way_to_enable(
    base: FakeBase, budget: CallBudget, clock: FakeClock
) -> None:
    base.stub("compute-optimizer").add_response("get_enrollment_status", {"status": "Inactive"})
    denied(base.stub("cost-optimization-hub"), "list_enrollment_statuses")
    ctx = diagnostics.context(FinOpsConfig(), sessions(base), budget, clock)
    compute, hub = diagnostics.opt_ins(ctx)
    assert compute.status == "aviso"
    assert compute.how
    assert hub.status == "falha"
    assert "cost-optimization-hub:ListEnrollmentStatuses" in hub.detail


class TestPermissions:
    def stub_all(self, base: FakeBase, deny: set[str]) -> None:
        responses: dict[str, dict[str, Any]] = {
            "describe_volumes": {"Volumes": []},
            "describe_instances": {"Reservations": []},
            "describe_load_balancers": {"LoadBalancers": []},
            "describe_auto_scaling_instances": {"AutoScalingInstances": []},
            "list_metrics": {"Metrics": []},
            "lookup_events": {"Events": []},
        }
        for label, service, operation, params in PROBES:
            stubber = base.stub(service)
            if label in deny:
                denied(stubber, operation, "UnauthorizedOperation")
            else:
                stubber.add_response(operation, responses[operation], dict(params))

    def test_all_allowed(self, base: FakeBase) -> None:
        self.stub_all(base, set())
        assert diagnostics.permissions(sessions(base), "us-east-1").status == "ok"

    def test_denied_are_listed(self, base: FakeBase) -> None:
        self.stub_all(base, {"ec2:DescribeVolumes", "cloudtrail:LookupEvents"})
        check = diagnostics.permissions(sessions(base), "us-east-1")
        assert check.status == "falha"
        assert check.detail == (
            "negadas em us-east-1: ec2:DescribeVolumes, cloudtrail:LookupEvents"
        )


class TestAccounts:
    def test_current_only_is_skipped(self, base: FakeBase) -> None:
        assert diagnostics.accounts(FinOpsConfig(), sessions(base)).status == "pulado"

    def test_unreachable_account_is_masked(self, base: FakeBase) -> None:
        config = FinOpsConfig.model_validate(
            {"aws": {"accounts": ["111122223333", "444455556666"]}}
        )
        check = diagnostics.accounts(config, sessions(base, unreachable=("444455556666",)))
        assert check.status == "falha"
        assert "444455556666" not in check.detail
        assert "1 de 2" in check.detail


def executor_policy(key: str) -> dict[str, Any]:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "DenyProtected",
                "Effect": "Deny",
                "Action": "*",
                "Resource": "*",
                "Condition": {"StringEquals": {f"aws:ResourceTag/{key}": "true"}},
            },
            {
                "Sid": "DenyProtectionTagTampering",
                "Effect": "Deny",
                "Action": ["ec2:CreateTags", "ec2:DeleteTags"],
                "Resource": "*",
                "Condition": {"ForAnyValue:StringEquals": {"aws:TagKeys": [key]}},
            },
        ],
    }


class TestProtectionKey:
    def add(self, base: FakeBase, document: Any) -> None:
        base.stub("iam").add_response(
            "get_role_policy",
            {
                "RoleName": "secforge-finops-executor",
                "PolicyName": "secforge-finops-executor",
                "PolicyDocument": document,
            },
            {"RoleName": "secforge-finops-executor", "PolicyName": "secforge-finops-executor"},
        )

    def test_same_key_is_ok_and_botocore_decodes_the_document(self, base: FakeBase) -> None:
        from urllib.parse import quote  # noqa: PLC0415

        self.add(base, quote(json.dumps(executor_policy("finops:protected"))))
        assert diagnostics.protection_key(FinOpsConfig(), sessions(base)).status == "ok"

    def test_divergent_key_fails(self, base: FakeBase) -> None:
        self.add(base, json.dumps(executor_policy("finops:protected")))
        config = FinOpsConfig.model_validate({"remediation": {"protected_tag_key": "acme:keep"}})
        check = diagnostics.protection_key(config, sessions(base))
        assert check.status == "falha"
        assert "'acme:keep'" in check.detail
        assert "finops:protected" in check.detail

    def test_missing_executor_is_skipped_while_remediation_is_off(self, base: FakeBase) -> None:
        denied(base.stub("iam"), "get_role_policy", "NoSuchEntity")
        assert diagnostics.protection_key(FinOpsConfig(), sessions(base)).status == "pulado"


class TestLocalChecks:
    def test_llm_is_optional(self) -> None:
        checks = diagnosis.local_checks(FinOpsConfig(), {})
        assert [(c.name, c.status) for c in checks] == [("LLM", "pulado"), ("Canais", "pulado")]

    def test_enabled_channel_without_secret_fails(self) -> None:
        config = FinOpsConfig.model_validate(
            {
                "notifications": {
                    "slack": {"enabled": True, "channel": "#finops"},
                    "teams": {"enabled": True},
                }
            }
        )
        checks = diagnosis.local_checks(
            config, {"ANTHROPIC_API_KEY": "x", "TEAMS_WEBHOOK_URL": "y"}
        )
        status = {c.name: c.status for c in checks}
        assert status["LLM"] == "ok"
        assert status["Canal Slack"] == "falha"
        assert status["Canal Teams"] == "ok"


def test_render_explains_how_and_says_nothing_changed() -> None:
    text = diagnosis.render(
        [Check("A", "ok", "bem"), Check("B", "aviso", "meio", "faça X"), Check("C", "falha", "mal")]
    )
    assert "[aviso]  B: meio\n           como resolver: faça X" in text
    assert text.endswith("1 falha(s), 1 aviso(s). Nada foi alterado na conta.\n")
    assert json.loads(diagnosis.render_json([Check("A", "ok", "bem")]))[0]["status"] == "ok"


class TestDoctorCli:
    def test_missing_config_points_to_init(self, tmp_path: Any) -> None:
        result = runner.invoke(cli.app, ["doctor", "--config", str(tmp_path / "nada.yaml")])
        assert result.exit_code == 1
        assert "[falha]  Configuração" in result.output
        assert "secforge-finops init" in result.output

    def test_without_credentials_exits_1(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = tmp_path / "finops.yaml"
        config.write_text("aws:\n  regions: [us-east-1]\n", encoding="utf-8")

        def no_session(_config: FinOpsConfig) -> Any:
            raise AwsSessionError("não foi possível abrir o profile")

        monkeypatch.setattr(cli, "sessions_factory", no_session)
        monkeypatch.setattr(cli, "environ_factory", dict)
        result = runner.invoke(cli.app, ["doctor", "--config", str(config), "--format", "json"])
        assert result.exit_code == 1
        names = [item["name"] for item in json.loads(result.stdout)]
        assert names == ["Configuração", "LLM", "Canais", "Credenciais AWS"]
