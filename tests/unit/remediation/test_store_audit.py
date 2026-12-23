"""Planos em disco e auditoria com hash encadeado (SPEC §5, regra 10)."""

from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from secforge_finops.audit.log import GENESIS, AuditLog
from secforge_finops.models import ActionPlan, FindingKind, PlanRecord, PlanStatus
from secforge_finops.remediation.store import PlanStore, PlanStoreError, is_expired, new_plan_id
from tests.unit.remediation.helpers import make_finding

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def record(plan_id: str | None = None) -> PlanRecord:
    finding = make_finding(FindingKind.EBS_UNATTACHED, "vol-0abc")
    assert finding.resource_arn is not None
    plan = ActionPlan(
        id=plan_id or new_plan_id(),
        playbook_id="ebs_snapshot_and_delete",
        finding_id=finding.id,
        account_id="123456789012",
        region="us-east-1",
        resource_arn=finding.resource_arn,
        params={"resource_id": "vol-0abc"},
        created_at=NOW,
    )
    return PlanRecord(
        plan=plan, finding=finding, status=PlanStatus.PENDING, expires_at=NOW + timedelta(hours=1)
    )


class TestStore:
    def test_round_trip_with_private_permissions(self, tmp_path: Path) -> None:
        store = PlanStore(tmp_path / "plans")
        saved = record()
        path = store.save(saved)
        assert store.load(saved.plan.id) == saved
        assert store.list() == [saved]
        if os.name == "posix":
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700

    @pytest.mark.parametrize("bad", ["../../etc/passwd", "plan-123", "plan-0123456789AB", ""])
    def test_invalid_ids_never_touch_the_filesystem(self, tmp_path: Path, bad: str) -> None:
        with pytest.raises(PlanStoreError, match="inválido"):
            PlanStore(tmp_path).load(bad)

    def test_missing_and_corrupt_plans(self, tmp_path: Path) -> None:
        store = PlanStore(tmp_path)
        with pytest.raises(PlanStoreError, match="não encontrado"):
            store.load("plan-0123456789ab")
        (tmp_path / "plan-0123456789ab.json").write_text("{", encoding="utf-8")
        with pytest.raises(PlanStoreError, match="ilegível"):
            store.load("plan-0123456789ab")
        assert store.list() == []

    def test_expiry_and_open_plan_reuse(self, tmp_path: Path) -> None:
        store = PlanStore(tmp_path)
        saved = record()
        store.save(saved)
        assert store.open_plan_for(saved.plan.finding_id, NOW) == saved
        later = NOW + timedelta(hours=2)
        assert is_expired(saved, later)
        assert store.open_plan_for(saved.plan.finding_id, later) is None
        assert store.refresh(saved, later).status is PlanStatus.EXPIRED
        assert store.load(saved.plan.id).status is PlanStatus.EXPIRED


class TestAudit:
    def test_chain_links_entries(self, tmp_path: Path) -> None:
        log = AuditLog(tmp_path / "audit.jsonl")
        first = log.append("plan_created", plan_id="plan-0123456789ab", now=NOW, data={"a": 1})
        second = log.append("plan_approved", plan_id="plan-0123456789ab", now=NOW)
        assert first["prev"] == GENESIS
        assert second["prev"] == first["hash"]
        assert [e["seq"] for e in log.entries()] == [1, 2]
        assert log.verify().ok
        assert log.verify().entries == 2
        if os.name == "posix":
            assert stat.S_IMODE(log.path.stat().st_mode) == 0o600

    def test_empty_log_verifies(self, tmp_path: Path) -> None:
        assert AuditLog(tmp_path / "nada.jsonl").verify().ok

    @pytest.mark.parametrize("tamper", ["edit", "delete", "swap", "garbage"])
    def test_tampering_is_detected(self, tmp_path: Path, tamper: str) -> None:
        log = AuditLog(tmp_path / "audit.jsonl")
        for event in ("plan_created", "plan_approved", "execution_executado"):
            log.append(event, plan_id="plan-0123456789ab", now=NOW, data={"by": "cli:ana"})
        lines = log.path.read_text(encoding="utf-8").splitlines()
        if tamper == "edit":
            entry = json.loads(lines[1])
            entry["data"]["by"] = "cli:mallory"
            lines[1] = json.dumps(entry, sort_keys=True)
        elif tamper == "delete":
            del lines[1]
        elif tamper == "swap":
            lines[0], lines[1] = lines[1], lines[0]
        else:
            lines[2] = "não é json"
        log.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = log.verify()
        assert not result.ok
        assert "linha" in result.message

    def test_entries_filter_by_plan(self, tmp_path: Path) -> None:
        log = AuditLog(tmp_path / "audit.jsonl")
        log.append("plan_created", plan_id="plan-aaaaaaaaaaaa", now=NOW)
        log.append("plan_created", plan_id="plan-bbbbbbbbbbbb", now=NOW)
        assert [e["plan_id"] for e in log.entries("plan-bbbbbbbbbbbb")] == ["plan-bbbbbbbbbbbb"]
