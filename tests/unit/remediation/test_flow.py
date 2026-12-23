"""Planner → aprovação → executor contra uma AWS simulada (moto). Nada sai da máquina.

Cobre os critérios da F7 (SPEC §14): ARN fora do inventário rejeitado, tag protegida
bloqueia, hash divergente aborta, TTL expirado aborta, dry-run é o padrão e só um
plano aprovado chega à role executor.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber

from secforge_finops.config import FinOpsConfig
from secforge_finops.models import Finding, FindingKind, PlanRecord, PlanStatus
from secforge_finops.remediation.approvals import ApprovalError, approve, reject
from secforge_finops.remediation.executor import Executor, _AbortError
from secforge_finops.remediation.planner import PlannerError, Proposal, propose
from secforge_finops.remediation.playbooks import PLAYBOOKS
from tests.unit.remediation.helpers import (
    ENVIRON,
    REGION,
    Env,
    inventory_of,
    make_config,
    make_finding,
)


class NoExecutorSession:
    """Sessão base que falha se alguém tentar assumir a role executor."""

    def client(self, *_args: Any, **_kwargs: Any) -> Any:
        msg = "a role executor não podia ser assumida aqui"
        raise AssertionError(msg)


def plan_one(
    env: Env, finding: Finding, config: FinOpsConfig | None = None, now: datetime | None = None
) -> Proposal:
    moment = now or env.now
    (proposal,) = propose(
        config or make_config(),
        inventory=inventory_of([finding], moment),
        store=env.store,
        audit=env.audit,
        state_reader=env.reader,
        now=moment,
        finding_ids=[finding.id],
    )
    return proposal


def approved(env: Env, record: PlanRecord, config: FinOpsConfig | None = None) -> PlanRecord:
    return approve(
        record,
        config=config or make_config(),
        approver="cli:ana",
        channel="cli",
        confirmation=record.plan.params["resource_id"],
        store=env.store,
        audit=env.audit,
        now=env.now,
    )


def executor(env: Env, config: FinOpsConfig | None = None, **kwargs: Any) -> Executor:
    options: dict[str, Any] = {
        "base_session": env.session,
        "reader_session": env.session,
        "environ": ENVIRON,
        "store": env.store,
        "audit": env.audit,
        "waiter_delay": 1,
    }
    options.update(kwargs)
    return Executor(config or make_config(), **options)


def snapshots_of(env: Env, volume: str) -> list[dict[str, Any]]:
    response = env.ec2.describe_snapshots(Filters=[{"Name": "volume-id", "Values": [volume]}])
    return list(response["Snapshots"])


def events(env: Env) -> list[str]:
    return [entry["event"] for entry in env.audit.entries()]


class TestPlanner:
    def test_creates_pending_plan_with_fingerprint(self, env: Env) -> None:
        volume = env.volume()
        proposal = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, volume))
        assert proposal.ok, proposal.problems
        record = proposal.record
        assert record is not None
        assert record.status is PlanStatus.PENDING
        assert record.plan.params["resource_id"] == volume
        assert len(record.plan.params["fingerprint"]) == 64
        assert env.store.load(record.plan.id) == record
        assert events(env) == ["plan_created"]
        assert env.audit.entries()[0]["data"]["plan_hash"] == record.plan.plan_hash()

    def test_reuses_open_plan(self, env: Env) -> None:
        finding = make_finding(FindingKind.EBS_UNATTACHED, env.volume())
        first = plan_one(env, finding)
        second = plan_one(env, finding)
        assert second.reused
        assert second.record == first.record
        assert second.superseded is None

    def test_changed_resource_supersedes_approved_plan(self, env: Env) -> None:
        # Achado do teste do operador: o plano aprovado ficava preso a um recurso que mudou.
        volume = env.volume()
        finding = make_finding(FindingKind.EBS_UNATTACHED, volume)
        first = plan_one(env, finding)
        assert first.record is not None
        old = approved(env, first.record)
        env.ec2.create_tags(Resources=[volume], Tags=[{"Key": "team", "Value": "x"}])

        second = plan_one(env, finding)
        assert second.ok, second.problems
        assert second.record is not None
        assert not second.reused
        assert second.superseded == old.plan.id
        assert second.record.plan.id != old.plan.id
        assert second.record.status is PlanStatus.PENDING
        assert env.store.load(old.plan.id).status is PlanStatus.SUPERSEDED
        assert events(env)[-2:] == ["plan_superseded", "plan_created"]
        assert env.audit.verify().ok

    def test_finding_outside_inventory_is_rejected(self, env: Env) -> None:
        inventory = inventory_of([make_finding(FindingKind.EBS_UNATTACHED, env.volume())], env.now)
        (proposal,) = propose(
            make_config(),
            inventory=inventory,
            store=env.store,
            audit=env.audit,
            state_reader=env.reader,
            now=env.now,
            finding_ids=["ebs_unattached:vol-forjado"],
        )
        assert not proposal.ok
        assert "não está no último inventário" in proposal.problems[0]

    def test_protected_resource_never_becomes_a_plan(self, env: Env) -> None:
        # O scanner já marcaria como informativo; aqui a tag chega depois do inventário.
        volume = env.volume()
        finding = make_finding(FindingKind.EBS_UNATTACHED, volume)
        env.tag(volume, "finops:protected", "true")
        proposal = plan_one(env, finding)
        assert not proposal.ok
        assert any("proteg" in problem for problem in proposal.problems)
        assert env.store.list() == []
        assert events(env) == ["plan_blocked"]

    def test_disabled_playbook_and_remediation(self, env: Env) -> None:
        finding = make_finding(FindingKind.SNAPSHOT_OLD, "snap-0abc")
        proposal = plan_one(env, finding)
        assert "desligado" in proposal.problems[0]
        with pytest.raises(PlannerError, match=r"remediation\.enabled"):
            plan_one(env, finding, config=make_config(enabled=False))

    def test_kind_without_playbook(self, env: Env) -> None:
        nat = make_finding(FindingKind.EBS_UNATTACHED, "nat-0abc").model_copy(
            update={"kind": FindingKind.NAT_IDLE, "id": "nat:1"}
        )
        assert "não têm playbook" in plan_one(env, nat).problems[0]

    def test_all_plannable_findings_by_default(self, env: Env) -> None:
        big = make_finding(FindingKind.EBS_UNATTACHED, env.volume(), savings="50.00")
        small = make_finding(FindingKind.EIP_UNASSOCIATED, env.address(), savings="3.60")
        proposals = propose(
            make_config(),
            inventory=inventory_of([small, big], env.now),
            store=env.store,
            audit=env.audit,
            state_reader=env.reader,
            now=env.now,
        )
        assert [p.finding_id for p in proposals] == [big.id, small.id]
        assert all(p.ok for p in proposals)


class TestApproval:
    def test_wrong_confirmation_is_refused_and_audited(self, env: Env) -> None:
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, env.volume())).record
        assert record is not None
        with pytest.raises(ApprovalError, match="confirmação"):
            approve(
                record,
                config=make_config(),
                approver="cli:ana",
                channel="cli",
                confirmation="vol-outro",
                store=env.store,
                audit=env.audit,
                now=env.now,
            )
        assert env.store.load(record.plan.id).status is PlanStatus.PENDING
        assert events(env)[-1] == "approval_denied"

    def test_slack_approver_outside_allowlist(self, env: Env) -> None:
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, env.volume())).record
        assert record is not None
        with pytest.raises(ApprovalError, match="não está autorizado"):
            approve(
                record,
                config=make_config(),
                approver="slack:U999",
                channel="slack",
                confirmation=record.plan.params["resource_id"],
                store=env.store,
                audit=env.audit,
                now=env.now,
            )

    def test_approval_is_bound_to_hash_and_ttl(self, env: Env) -> None:
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, env.volume())).record
        assert record is not None
        updated = approved(env, record)
        assert updated.status is PlanStatus.APPROVED
        assert updated.approval is not None
        assert updated.approval.plan_hash == record.plan.plan_hash()
        assert updated.approval.expires_at == env.now + timedelta(hours=24)
        with pytest.raises(ApprovalError, match="aprovado"):
            approved(env, updated)

    def test_expired_plan_cannot_be_approved(self, env: Env) -> None:
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, env.volume())).record
        assert record is not None
        with pytest.raises(ApprovalError, match="expirou"):
            approve(
                record,
                config=make_config(),
                approver="cli:ana",
                channel="cli",
                confirmation=record.plan.params["resource_id"],
                store=env.store,
                audit=env.audit,
                now=env.now + timedelta(hours=25),
            )
        assert env.store.load(record.plan.id).status is PlanStatus.EXPIRED

    def test_reject_pending_and_revoke_approved(self, env: Env) -> None:
        first = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, env.volume())).record
        second = plan_one(env, make_finding(FindingKind.EIP_UNASSOCIATED, env.address())).record
        assert first is not None
        assert second is not None
        rejected = reject(
            first,
            by="cli:ana",
            channel="cli",
            reason="ainda em uso",
            store=env.store,
            audit=env.audit,
            now=env.now,
        )
        assert rejected.status is PlanStatus.REJECTED
        revoked = reject(
            approved(env, second),
            by="cli:ana",
            channel="cli",
            reason="",
            store=env.store,
            audit=env.audit,
            now=env.now,
        )
        assert revoked.status is PlanStatus.REJECTED
        outcome = executor(env).run(revoked, now=env.now, execute=True)
        assert outcome.execution.status == "abortado"


class TestExecutor:
    def test_unapproved_dry_run_is_local_only(self, env: Env) -> None:
        volume = env.volume()
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, volume)).record
        assert record is not None
        outcome = executor(env, base_session=NoExecutorSession()).run(
            record, now=env.now, execute=False
        )
        assert outcome.execution.status == "dry-run"
        assert "sem aprovação" in outcome.execution.message
        assert {step.status for step in outcome.execution.steps} == {"pulado"}
        assert outcome.record.status is PlanStatus.PENDING
        assert env.ec2.describe_volumes(VolumeIds=[volume])["Volumes"]

    def test_execute_without_approval_aborts_before_the_executor(self, env: Env) -> None:
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, env.volume())).record
        assert record is not None
        outcome = executor(env, base_session=NoExecutorSession()).run(
            record, now=env.now, execute=True
        )
        assert outcome.execution.status == "abortado"
        assert "não aprovado" in outcome.execution.message

    def test_approved_dry_run_changes_nothing(self, env: Env) -> None:
        volume = env.volume()
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, volume)).record
        assert record is not None
        outcome = executor(env).run(approved(env, record), now=env.now, execute=False)
        assert outcome.execution.status == "dry-run", outcome.execution.message
        statuses = {step.operation: step.status for step in outcome.execution.steps}
        assert statuses == {
            "create_tags": "dry-run-ok",
            "create_snapshot": "dry-run-ok",
            "snapshot_completed": "pulado",
            "delete_volume": "dry-run-ok",
        }
        assert outcome.record.status is PlanStatus.APPROVED
        described = env.ec2.describe_volumes(VolumeIds=[volume])["Volumes"][0]
        assert "Tags" not in described or described["Tags"] == []
        assert snapshots_of(env, volume) == []

    def test_full_ebs_execution_snapshots_then_deletes(self, env: Env) -> None:
        volume = env.volume()
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, volume)).record
        assert record is not None
        outcome = executor(env).run(approved(env, record), now=env.now, execute=True)
        assert outcome.execution.status == "executado", outcome.execution.message
        assert outcome.record.status is PlanStatus.EXECUTED
        assert (
            env.ec2.describe_volumes(Filters=[{"Name": "volume-id", "Values": [volume]}])["Volumes"]
            == []
        )
        (snapshot,) = snapshots_of(env, volume)
        tags = {tag["Key"]: tag["Value"] for tag in snapshot["Tags"]}
        assert tags == {"finops:action": record.plan.id, "finops:source-volume": volume}
        captured = outcome.execution.steps[1].outputs
        assert captured == {"snapshot_id": snapshot["SnapshotId"]}
        assert events(env)[-1] == "execution_executado"
        assert env.audit.verify().ok
        # Uso único: rodar de novo não faz nada.
        again = executor(env).run(outcome.record, now=env.now, execute=True)
        assert again.execution.status == "abortado"
        assert "executado, não aprovado" in again.execution.message
        assert events(env)[-1] == "execution_abortado"  # a tentativa também fica na auditoria
        assert env.audit.verify().ok

    def test_eip_and_ec2_playbooks(self, env: Env) -> None:
        allocation = env.address()
        instance = env.instance()
        for finding in (
            make_finding(FindingKind.EIP_UNASSOCIATED, allocation),
            make_finding(FindingKind.EC2_IDLE, instance),
        ):
            record = plan_one(env, finding).record
            assert record is not None, finding
            outcome = executor(env).run(approved(env, record), now=env.now, execute=True)
            assert outcome.execution.status == "executado", outcome.execution.message
        assert env.ec2.describe_addresses()["Addresses"] == []
        (reservation,) = env.ec2.describe_instances(InstanceIds=[instance])["Reservations"]
        state = reservation["Instances"][0]["State"]["Name"]
        assert state in {"stopping", "stopped"}

    def test_snapshot_delete_when_enabled(self, env: Env) -> None:
        volume = env.volume()
        snapshot = env.ec2.create_snapshot(VolumeId=volume)["SnapshotId"]
        config = make_config(enabled_playbooks=["snapshot_delete"])
        later = env.now + timedelta(days=40)
        record = plan_one(
            env, make_finding(FindingKind.SNAPSHOT_OLD, snapshot), config=config, now=later
        ).record
        assert record is not None
        record = approve(
            record,
            config=config,
            approver="cli:ana",
            channel="cli",
            confirmation=snapshot,
            store=env.store,
            audit=env.audit,
            now=later,
        )
        outcome = executor(env, config).run(record, now=later, execute=True)
        assert outcome.execution.status == "executado", outcome.execution.message
        assert snapshots_of(env, volume) == []

    def test_tampered_plan_aborts(self, env: Env) -> None:
        volume = env.volume()
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, volume)).record
        assert record is not None
        approved(env, record)
        path = env.store.root / f"{record.plan.id}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["plan"]["params"]["fingerprint"] = "0" * 64
        path.write_text(json.dumps(data), encoding="utf-8")
        outcome = executor(env).run(env.store.load(record.plan.id), now=env.now, execute=True)
        assert outcome.execution.status == "abortado"
        assert "plan_hash diverge" in outcome.execution.message
        assert env.ec2.describe_volumes(VolumeIds=[volume])["Volumes"]

    def test_expired_approval_aborts(self, env: Env) -> None:
        volume = env.volume()
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, volume)).record
        assert record is not None
        outcome = executor(env).run(
            approved(env, record), now=env.now + timedelta(hours=25), execute=True
        )
        assert outcome.execution.status == "abortado"
        assert outcome.record.status is PlanStatus.EXPIRED
        assert env.ec2.describe_volumes(VolumeIds=[volume])["Volumes"]

    def test_changed_resource_aborts(self, env: Env) -> None:
        volume = env.volume()
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, volume)).record
        assert record is not None
        record = approved(env, record)
        env.tag(volume, "Owner", "time-b")
        outcome = executor(env).run(record, now=env.now, execute=True)
        assert outcome.execution.status == "abortado"
        assert "mudou desde o plano" in outcome.execution.message

    def test_protection_added_after_approval_aborts(self, env: Env) -> None:
        volume = env.volume()
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, volume)).record
        assert record is not None
        record = approved(env, record)
        env.tag(volume, "finops:protected", "true")
        outcome = executor(env).run(record, now=env.now, execute=True)
        assert outcome.execution.status == "abortado"
        assert "proteg" in outcome.execution.message

    def test_resource_gone_aborts(self, env: Env) -> None:
        volume = env.volume()
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, volume)).record
        assert record is not None
        record = approved(env, record)
        env.ec2.delete_volume(VolumeId=volume)
        outcome = executor(env).run(record, now=env.now, execute=True)
        assert "não existe mais" in outcome.execution.message

    def test_missing_external_id_and_disabled_remediation(self, env: Env) -> None:
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, env.volume())).record
        assert record is not None
        record = approved(env, record)
        outcome = executor(env, environ={}).run(record, now=env.now, execute=True)
        assert "SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID" in outcome.execution.message
        off = executor(env, make_config(enabled=False)).run(record, now=env.now, execute=True)
        assert "remediação desligada" in off.execution.message
        disabled = executor(env, make_config(enabled_playbooks=["eip_release"])).run(
            record, now=env.now, execute=True
        )
        assert "enabled_playbooks" in disabled.execution.message

    def test_snapshot_timeout_keeps_the_volume(self, env: Env) -> None:
        volume = env.volume()
        record = plan_one(env, make_finding(FindingKind.EBS_UNATTACHED, volume)).record
        assert record is not None
        record = approved(env, record)
        reader = PendingSnapshots(env.session)
        config = make_config(snapshot_timeout_minutes=1)
        outcome = executor(env, config, reader_session=reader, waiter_delay=60).run(
            record, now=env.now, execute=True
        )
        assert outcome.execution.status == "falhou"
        assert outcome.record.status is PlanStatus.FAILED
        assert "não concluiu em 1 min" in outcome.execution.message
        assert outcome.execution.steps[-1].operation == "snapshot_completed"
        assert env.ec2.describe_volumes(VolumeIds=[volume])["Volumes"]


class PendingSnapshots:
    """Reader cujo cliente EC2 do waiter vê o snapshot sempre `pending`."""

    def __init__(self, session: boto3.session.Session) -> None:
        self._session: Any = session
        self._ec2_calls = 0

    def client(self, name: str, **kwargs: Any) -> Any:
        if name != "ec2":
            return self._session.client(name, **kwargs)
        self._ec2_calls += 1
        if self._ec2_calls == 1:  # leitura de estado da revalidação
            return self._session.client(name, **kwargs)
        client = self._session.client(name, **kwargs)
        stubber = Stubber(client)
        stubber.add_response(
            "describe_snapshots",
            {"Snapshots": [{"SnapshotId": "snap-1", "State": "pending"}]},
        )
        stubber.activate()
        return client


class TestDryRunGate:
    """Sem `DryRunOperation`, nada segue: erro de permissão ou resposta inesperada abortam."""

    def _ec2(self) -> tuple[Any, Stubber]:
        client = boto3.session.Session(
            aws_access_key_id="t", aws_secret_access_key="t", region_name=REGION
        ).client("ec2")
        return client, Stubber(client)

    def test_unauthorized_dry_run_aborts(self, env: Env) -> None:
        client, stubber = self._ec2()
        stubber.add_client_error("create_tags", service_error_code="UnauthorizedOperation")
        steps = PLAYBOOKS["eip_release"].steps(self._plan())
        with stubber, pytest.raises(_AbortError, match="UnauthorizedOperation"):
            executor(env)._dry_run(client, steps)

    def test_success_without_dry_run_error_aborts(self, env: Env) -> None:
        client, stubber = self._ec2()
        stubber.add_response("create_tags", {})
        steps = PLAYBOOKS["eip_release"].steps(self._plan())
        with stubber, pytest.raises(_AbortError, match="DryRun"):
            executor(env)._dry_run(client, steps)

    def _plan(self) -> Any:
        from tests.unit.remediation.test_playbooks import plan_for  # noqa: PLC0415

        return plan_for("eip_release")
