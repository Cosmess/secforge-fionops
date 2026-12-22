from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from secforge_finops.models import (
    PLAYBOOK_IDS,
    ActionPlan,
    Approval,
    ExitCode,
    Finding,
    FindingKind,
    Money,
    Period,
)

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
ARN = "arn:aws:ec2:us-east-1:111122223333:volume/vol-0abc"


def make_plan(**overrides: object) -> ActionPlan:
    data: dict[str, object] = {
        "id": "plan-1",
        "playbook_id": "ebs_snapshot_and_delete",
        "finding_id": "finding-1",
        "account_id": "111122223333",
        "region": "us-east-1",
        "resource_arn": ARN,
        "params": {"snapshot_description": "antes de apagar"},
        "created_at": NOW,
    }
    data.update(overrides)
    return ActionPlan.model_validate(data)


class TestMoney:
    def test_accepts_string_and_keeps_precision(self) -> None:
        money = Money.model_validate({"amount": "0.1000000001", "currency": "USD"})
        assert money.amount == Decimal("0.1000000001")

    def test_rejects_float(self) -> None:
        with pytest.raises(ValidationError, match="float"):
            Money.model_validate({"amount": 0.1})

    def test_rejects_non_finite(self) -> None:
        with pytest.raises(ValidationError, match="finite"):
            Money(amount=Decimal("NaN"))

    def test_sum_same_currency(self) -> None:
        total = Money(amount=Decimal("1.10")) + Money(amount=Decimal("2.20"))
        assert total == Money(amount=Decimal("3.30"))

    def test_mixing_currencies_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="moedas diferentes"):
            _ = Money(amount=Decimal(1)) + Money(amount=Decimal(1), currency="BRL")

    def test_invalid_currency_code(self) -> None:
        with pytest.raises(ValidationError):
            Money(amount=Decimal(1), currency="usd")


class TestPeriod:
    def test_end_is_exclusive(self) -> None:
        assert Period(start=date(2026, 12, 1), end=date(2026, 12, 2)).days == 1

    def test_end_must_be_after_start(self) -> None:
        with pytest.raises(ValidationError, match="exclusivo"):
            Period(start=date(2026, 12, 1), end=date(2026, 12, 1))


class TestFinding:
    def test_informative_finding_without_resource(self) -> None:
        finding = Finding(
            id="optin-co",
            kind=FindingKind.OPT_IN_MISSING,
            title="Compute Optimizer sem opt-in",
            actionable=False,
        )
        assert finding.resource_arn is None

    def test_actionable_requires_resource(self) -> None:
        with pytest.raises(ValidationError, match="resource_arn"):
            Finding(id="f1", kind=FindingKind.EBS_UNATTACHED, title="x", actionable=True)

    def test_actionable_cannot_have_blockers(self) -> None:
        with pytest.raises(ValidationError, match="blockers"):
            Finding(
                id="f1",
                kind=FindingKind.EC2_IDLE,
                title="x",
                actionable=True,
                resource_arn=ARN,
                blockers=("instância de Auto Scaling Group",),
            )


class TestActionPlan:
    def test_rejects_playbook_outside_allowlist(self) -> None:
        with pytest.raises(ValidationError, match="allowlist"):
            make_plan(playbook_id="ec2_terminate")

    def test_rejects_naive_datetime(self) -> None:
        with pytest.raises(ValidationError):
            make_plan(created_at=datetime(2026, 12, 22, 12, 0))

    def test_rejects_unknown_fields(self) -> None:
        with pytest.raises(ValidationError):
            make_plan(command="rm -rf /")

    def test_hash_is_stable_across_timezones(self) -> None:
        same_instant = NOW.astimezone(timezone(timedelta(hours=-3)))
        assert make_plan().plan_hash() == make_plan(created_at=same_instant).plan_hash()

    def test_hash_changes_with_any_field(self) -> None:
        base = make_plan().plan_hash()
        assert make_plan(resource_arn=ARN + "x").plan_hash() != base
        assert make_plan(params={"snapshot_description": "outro"}).plan_hash() != base

    def test_allowlist_matches_spec(self) -> None:
        assert {
            "ebs_snapshot_and_delete",
            "eip_release",
            "ec2_stop",
            "snapshot_delete",
        } == PLAYBOOK_IDS


class TestApproval:
    def approve(self, plan: ActionPlan) -> Approval:
        return Approval.for_plan(
            plan, approver="U123", channel="slack", approved_at=NOW, ttl=timedelta(hours=24)
        )

    def test_valid_within_ttl(self) -> None:
        plan = make_plan()
        assert self.approve(plan).is_valid_for(plan, now=NOW + timedelta(hours=1))

    def test_expired(self) -> None:
        plan = make_plan()
        assert not self.approve(plan).is_valid_for(plan, now=NOW + timedelta(hours=24))

    def test_plan_changed_after_approval(self) -> None:
        approval = self.approve(make_plan())
        tampered = make_plan(resource_arn="arn:aws:ec2:us-east-1:111122223333:volume/vol-other")
        assert not approval.is_valid_for(tampered, now=NOW)

    def test_other_plan_with_same_content(self) -> None:
        approval = self.approve(make_plan())
        assert not approval.is_valid_for(make_plan(id="plan-2"), now=NOW)

    def test_requires_aware_now(self) -> None:
        plan = make_plan()
        with pytest.raises(ValueError, match="timezone"):
            self.approve(plan).is_valid_for(plan, now=datetime(2026, 12, 22))

    def test_teams_and_email_cannot_approve(self) -> None:
        with pytest.raises(ValidationError):
            Approval.model_validate(
                {
                    "plan_id": "plan-1",
                    "plan_hash": "0" * 64,
                    "approver": "alguem",
                    "channel": "teams",
                    "approved_at": NOW,
                    "expires_at": NOW + timedelta(hours=1),
                }
            )


def test_exit_codes_match_spec() -> None:
    assert [int(code) for code in ExitCode] == [0, 1, 2, 3, 4]
