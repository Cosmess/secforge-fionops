"""Aprovação pelo Slack (F8): allowlist, hash do botão, TTL, auditoria e o listener.

Nenhum teste abre conexão: o Bolt recebe um `WebClient` falso e um `respond` falso,
e o envio das mensagens usa o transporte HTTP falso dos notifiers.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from slack_bolt.request import BoltRequest
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from slack_sdk.web import SlackResponse
from typer.testing import CliRunner

from secforge_finops import cli
from secforge_finops.audit.log import AuditLog
from secforge_finops.aws.session import AwsSessions
from secforge_finops.config import FinOpsConfig
from secforge_finops.models import Execution, FindingKind, PlanRecord, PlanStatus
from secforge_finops.notifiers.base import NotifyError
from secforge_finops.notifiers.slack_listener import build_app
from secforge_finops.notifiers.slack_plans import (
    ACTION_APPROVE,
    ACTION_REJECT,
    Reply,
    button_value,
    check_tokens,
    plan_payload,
)
from secforge_finops.remediation.slack_approval import make_handler
from secforge_finops.remediation.store import PlanStore
from tests.conftest import FakeClock
from tests.unit.notifiers.test_delivery import FakeTransport, response
from tests.unit.remediation.helpers import Env, env, inventory_of, make_finding
from tests.unit.remediation.test_store_audit import NOW
from tests.unit.remediation.test_store_audit import record as make_record

__all__ = ["env"]  # fixture compartilhada

APPROVER = "U0APROVA"
OUTSIDER = "U0ESTRANHO"
runner = CliRunner()


def config(**remediation: Any) -> FinOpsConfig:
    return FinOpsConfig.model_validate(
        {
            "remediation": {"enabled": True, **remediation},
            "approvers": {"slack_user_ids": [APPROVER]},
            "notifications": {"slack": {"enabled": True, "channel": "#finops"}},
        }
    )


class Setup:
    def __init__(self, tmp_path: Path, **remediation: Any) -> None:
        self.store = PlanStore(tmp_path / "plans")
        self.audit = AuditLog(tmp_path / "audit.jsonl")
        self.clock = FakeClock(NOW)
        self.record = make_record()
        self.store.save(self.record)
        self.executed: list[str] = []
        self.handler = make_handler(
            config(**remediation),
            store=self.store,
            audit=self.audit,
            clock=self.clock,
            execute_approved=self._execute,
        )

    def _execute(self, record: PlanRecord) -> tuple[PlanRecord, Execution]:
        self.executed.append(record.plan.id)
        done = record.model_copy(update={"status": PlanStatus.EXECUTED})
        return done, Execution(status="executado", at=NOW, message="feito")

    def click(self, action: str = ACTION_APPROVE, user: str = APPROVER, value: str = "") -> Reply:
        return self.handler(action, value or button_value(self.record), user)

    def status(self) -> PlanStatus:
        return self.store.load(self.record.plan.id).status

    def events(self) -> list[tuple[str, str]]:
        return [(e["event"], e["data"].get("reason", "")) for e in self.audit.entries()]


class TestDecision:
    def test_allowlisted_user_approves_without_executing(self, tmp_path: Path) -> None:
        setup = Setup(tmp_path)
        reply = setup.click()
        assert reply.replace
        assert setup.status() is PlanStatus.APPROVED
        approval = setup.store.load(setup.record.plan.id).approval
        assert approval is not None
        assert approval.approver == f"slack:{APPROVER}"
        assert approval.channel == "slack"
        assert approval.plan_hash == setup.record.plan.plan_hash()
        assert "execute plan-" in reply.text
        assert not any(block["type"] == "actions" for block in reply.blocks)
        assert setup.executed == []
        assert setup.events()[-1][0] == "plan_approved"

    def test_outsider_is_refused_and_audited(self, tmp_path: Path) -> None:
        setup = Setup(tmp_path)
        for action, event in (
            (ACTION_APPROVE, "approval_denied"),
            (ACTION_REJECT, "rejection_denied"),
        ):
            reply = setup.click(action, user=OUTSIDER)
            assert not reply.replace  # só quem clicou vê; os botões continuam para os outros
            assert "approvers.slack_user_ids" in reply.text
            assert setup.events()[-1][0] == event
        assert setup.status() is PlanStatus.PENDING
        entry = setup.audit.entries()[-1]
        assert entry["data"]["approver"] == f"slack:{OUTSIDER}"

    def test_expired_plan_is_refused_and_audited(self, tmp_path: Path) -> None:
        setup = Setup(tmp_path)
        setup.clock.now = NOW + timedelta(hours=2)
        reply = setup.click()
        assert not reply.replace
        assert "expirou" in reply.text
        assert setup.status() is PlanStatus.EXPIRED
        assert setup.events()[-1] == ("approval_denied", reply.text.removeprefix(":no_entry: "))

    def test_button_from_an_older_plan_is_refused(self, tmp_path: Path) -> None:
        setup = Setup(tmp_path)
        reply = setup.click(value=f"{setup.record.plan.id}|{'0' * 64}")
        assert "mudou" in reply.text
        assert setup.status() is PlanStatus.PENDING
        assert setup.events()[-1][0] == "approval_denied"

    @pytest.mark.parametrize("value", ["", "plan-1|x", "../../etc|" + "0" * 64, "a" * 300])
    def test_tampered_value_is_refused(self, tmp_path: Path, value: str) -> None:
        setup = Setup(tmp_path)
        reply = setup.handler(ACTION_APPROVE, value, APPROVER)
        assert "adulterado" in reply.text
        assert setup.status() is PlanStatus.PENDING

    def test_unknown_action_and_missing_plan(self, tmp_path: Path) -> None:
        setup = Setup(tmp_path)
        assert "adulterado" in setup.click("finops_delete").text
        missing = setup.handler(ACTION_APPROVE, f"plan-ffffffffffff|{'0' * 64}", APPROVER)
        assert "não encontrado" in missing.text

    def test_reject_and_double_click(self, tmp_path: Path) -> None:
        setup = Setup(tmp_path)
        reply = setup.click(ACTION_REJECT)
        assert reply.replace
        assert "Recusado" in reply.text
        assert setup.status() is PlanStatus.REJECTED
        again = setup.click()
        assert not again.replace
        assert "recusado" in again.text
        late_reject = setup.click(ACTION_REJECT)
        assert not late_reject.replace
        assert setup.events()[-1][0] == "rejection_denied"

    def test_execution_only_when_enabled(self, tmp_path: Path) -> None:
        setup = Setup(tmp_path / "on", execute_on_slack_approval=True)
        reply = setup.click()
        assert setup.executed == [setup.record.plan.id]
        assert "Execução: executado" in reply.text


class TestMessage:
    def test_plan_message_has_buttons_cli_fallback_and_escaping(self) -> None:
        record = make_record()
        evil = record.finding.model_copy(
            update={"title": "<!channel> <https://evil.example|clique>"}
        )
        record = record.model_copy(update={"finding": evil})
        message = plan_payload(record, NOW, "#finops")
        raw = json.dumps(message, ensure_ascii=False)
        assert "<!channel>" not in raw
        assert "&lt;!channel&gt;" in raw
        # O ID da conta sai mascarado no Slack, como nos relatórios (SPEC §10).
        account = record.plan.account_id
        assert account not in raw
        assert "****" + account[-4:] in raw
        (actions,) = [b for b in message["blocks"] if b["type"] == "actions"]
        approve, reject = actions["elements"]
        assert approve["action_id"] == ACTION_APPROVE
        assert reject["action_id"] == ACTION_REJECT
        assert approve["value"] == button_value(record) == reject["value"]
        assert "confirm" in approve
        assert f"secforge-finops approve {record.plan.id}" in raw
        assert "slack-listen" in raw
        assert len(message["blocks"]) <= 50
        assert message["unfurl_links"] is False

    def test_token_prefixes(self) -> None:
        check_tokens("xoxb-1", "xapp-1")
        with pytest.raises(NotifyError, match="xoxb-"):
            check_tokens("xapp-1", "xapp-1")
        with pytest.raises(NotifyError, match="xapp-"):
            check_tokens("xoxb-1", "xoxb-1")


class FakeWebClient(WebClient):
    """Responde `auth.test` sem rede; qualquer outra chamada falha o teste."""

    def api_call(self, api_method: str, **kwargs: Any) -> SlackResponse:
        assert api_method == "auth.test", api_method
        return SlackResponse(
            client=self,
            http_verb="POST",
            api_url=api_method,
            req_args={},
            data={"ok": True, "user_id": "UBOT", "bot_id": "BBOT", "team_id": "T1"},
            headers={},
            status_code=200,
        )


class FakeRespond:
    """Fica no lugar do `Respond` do Bolt, que postaria no `response_url`."""

    calls: ClassVar[list[dict[str, Any]]] = []

    def __init__(self, **_kwargs: Any) -> None:
        pass

    def __call__(self, **kwargs: Any) -> None:
        FakeRespond.calls.append(kwargs)


def click_body(action_id: str, value: str, user: str) -> dict[str, Any]:
    return {
        "type": "block_actions",
        "user": {"id": user},
        "team": {"id": "T1"},
        "api_app_id": "A1",
        "response_url": "https://hooks.slack.com/actions/T1/1/x",
        "actions": [{"action_id": action_id, "value": value, "type": "button", "block_id": "b"}],
    }


class TestListener:
    @pytest.fixture(autouse=True)
    def _fake_respond(self, monkeypatch: pytest.MonkeyPatch) -> None:
        FakeRespond.calls = []
        monkeypatch.setattr("slack_bolt.context.context.Respond", FakeRespond)

    def _dispatch(self, setup: Setup, action: str, user: str) -> list[dict[str, Any]]:
        app = build_app(
            bot_token="xoxb-teste",
            handler=setup.handler,
            # Com a verificação ligada, o Bolt faz o auth.test uma vez, no cliente falso,
            # e não chama de novo a cada clique.
            client=FakeWebClient(token="xoxb-teste"),
            process_before_response=True,
        )
        request = BoltRequest(
            body=click_body(action, button_value(setup.record), user), mode="socket_mode"
        )
        result = app.dispatch(request)
        assert result.status == 200
        return FakeRespond.calls

    def test_click_reaches_the_handler_and_replaces_the_message(self, tmp_path: Path) -> None:
        setup = Setup(tmp_path)
        (call,) = self._dispatch(setup, ACTION_APPROVE, APPROVER)
        assert call["replace_original"] is True
        assert call["blocks"]
        assert setup.status() is PlanStatus.APPROVED

    def test_refusal_is_ephemeral(self, tmp_path: Path) -> None:
        setup = Setup(tmp_path)
        (call,) = self._dispatch(setup, ACTION_APPROVE, OUTSIDER)
        assert call["response_type"] == "ephemeral"
        assert call["replace_original"] is False
        assert setup.status() is PlanStatus.PENDING

    def test_invalid_bot_token_is_actionable(self) -> None:
        class Refusing(WebClient):
            def api_call(self, api_method: str, **kwargs: Any) -> SlackResponse:
                raise SlackApiError("invalid_auth", response={"ok": False})  # type: ignore[no-untyped-call]

        with pytest.raises(NotifyError, match="xoxb-"):
            build_app(bot_token="xoxb-x", handler=lambda *_a: Reply("", False), client=Refusing())


def write_config(tmp_path: Path, **extra: Any) -> str:
    data: dict[str, dict[str, Any]] = {
        "aws": {"regions": ["us-east-1"]},
        "waste": {"ebs_unattached_min_days": 0},
        "remediation": {"enabled": True},
        "approvers": {"slack_user_ids": [APPROVER]},
        "notifications": {"slack": {"enabled": True, "channel": "#finops"}},
    }
    for section, values in extra.items():
        data[section] = {**data.get(section, {}), **values}
    path = tmp_path / "finops.yaml"
    path.write_text(json.dumps(data), encoding="utf-8")  # JSON é YAML válido
    return str(path)


TOKENS = {"SLACK_BOT_TOKEN": "xoxb-teste", "SLACK_APP_TOKEN": "xapp-teste"}


class TestCli:
    def test_slack_listen_wires_the_handler(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        def fake_runner(bot: str, app_token: str, handler: Any) -> None:
            captured.update(bot=bot, app=app_token, handler=handler)

        monkeypatch.setattr(cli, "slack_runner", fake_runner)
        monkeypatch.setattr(cli, "environ_factory", lambda: TOKENS)
        result = runner.invoke(cli.app, ["slack-listen", "--config", write_config(tmp_path)])
        assert result.exit_code == 0, result.output
        assert captured["bot"] == "xoxb-teste"
        assert captured["app"] == "xapp-teste"
        record = make_record()
        PlanStore().save(record)
        reply = captured["handler"](ACTION_APPROVE, button_value(record), OUTSIDER)
        assert "approvers.slack_user_ids" in reply.text

    @pytest.mark.parametrize(
        ("extra", "environ", "expected"),
        [
            ({"approvers": {"slack_user_ids": []}}, TOKENS, "ninguém poderia aprovar"),
            ({"remediation": {"enabled": False}}, TOKENS, "remediation.enabled"),
            ({}, {"SLACK_BOT_TOKEN": "xoxb-1"}, "SLACK_APP_TOKEN não definida"),
            ({}, {"SLACK_BOT_TOKEN": "xoxb-1", "SLACK_APP_TOKEN": "xoxb-2"}, "xapp-"),
        ],
    )
    def test_slack_listen_refuses_bad_setup(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        extra: dict[str, Any],
        environ: dict[str, str],
        expected: str,
    ) -> None:
        monkeypatch.setattr(cli, "slack_runner", lambda *_args: pytest.fail("não devia subir"))
        monkeypatch.setattr(cli, "environ_factory", lambda: environ)
        result = runner.invoke(
            cli.app, ["slack-listen", "--config", write_config(tmp_path, **extra)]
        )
        assert result.exit_code == 1
        assert expected in result.output

    def _wire(self, env: Env, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport) -> None:
        monkeypatch.setattr(
            cli,
            "sessions_factory",
            lambda cfg: AwsSessions(cfg.aws, session_factory=lambda **_kw: env.session),
        )
        monkeypatch.setattr(cli, "clock", FakeClock(env.now))
        monkeypatch.setattr(cli, "environ_factory", lambda: TOKENS)
        monkeypatch.setattr(cli, "notify_transport", transport)

    def test_plan_notify_posts_buttons(
        self, env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        transport = FakeTransport([response(200, {"ok": True})])
        self._wire(env, monkeypatch, transport)
        volume = env.volume()
        inventory_of([make_finding(FindingKind.EBS_UNATTACHED, volume)], env.now)
        result = runner.invoke(cli.app, ["plan", "--notify", "--config", write_config(tmp_path)])
        assert result.exit_code == 0, result.output
        (call,) = transport.calls
        assert call["url"] == "https://slack.com/api/chat.postMessage"
        assert call["headers"]["Authorization"] == "Bearer xoxb-teste"
        assert any(block["type"] == "actions" for block in call["body"]["blocks"])
        # Repetir reaproveita o plano aberto e não manda de novo.
        again = runner.invoke(cli.app, ["plan", "--notify", "--config", write_config(tmp_path)])
        assert again.exit_code == 0
        assert len(transport.calls) == 1

    def test_plan_notify_failure_is_partial(
        self, env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        transport = FakeTransport([response(200, {"ok": False, "error": "not_in_channel"})])
        self._wire(env, monkeypatch, transport)
        inventory_of([make_finding(FindingKind.EBS_UNATTACHED, env.volume())], env.now)
        result = runner.invoke(cli.app, ["plan", "--notify", "--config", write_config(tmp_path)])
        assert result.exit_code == 4
        assert "convide o bot" in result.output

    def test_weekly_plans_are_created_and_sent(
        self, env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        transport = FakeTransport([response(200, {"ok": True}), response(200, {"ok": True})])
        self._wire(env, monkeypatch, transport)
        findings = [
            make_finding(FindingKind.EBS_UNATTACHED, env.volume()),
            make_finding(FindingKind.EIP_UNASSOCIATED, env.address()),
        ]
        inventory_of(findings, env.now)
        cfg = FinOpsConfig.model_validate(json.loads(Path(write_config(tmp_path)).read_text()))
        sessions = AwsSessions(cfg.aws, session_factory=lambda **_kw: env.session)
        assert cli._weekly_plans(cfg, sessions, notify=True)
        assert len(PlanStore().list()) == 2
        assert len(transport.calls) == 2
        # Na semana seguinte, os mesmos planos abertos não geram mensagens novas.
        assert cli._weekly_plans(cfg, sessions, notify=True)
        assert len(transport.calls) == 2


def test_app_manifest_is_minimal() -> None:
    """Só o escopo que o bot usa, interatividade e Socket Mode (sem Request URL)."""
    import yaml  # noqa: PLC0415

    path = Path(__file__).parents[2] / "docs" / "slack" / "app-manifest.yaml"
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert manifest["oauth_config"]["scopes"]["bot"] == ["chat:write"]
    assert manifest["settings"]["socket_mode_enabled"] is True
    assert manifest["settings"]["interactivity"] == {"is_enabled": True}
    assert len(manifest["display_information"]["name"]) <= 35
