"""Playbooks puros (SPEC §5, regras 3, 7 e 8, e §5.1): precondições, passos e policy."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from typing import Any

import pytest

from secforge_finops.agents.guards import check_plan
from secforge_finops.models import (
    PLAYBOOK_FOR_KIND,
    ActionPlan,
    FindingKind,
    ResourceKind,
    ResourceState,
)
from secforge_finops.remediation.playbooks import PLAYBOOKS, Settings
from secforge_finops.remediation.playbooks.base import ALLOWED_TAG_KEYS
from tests.unit.remediation.helpers import make_finding

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
OLD = (NOW - timedelta(days=400)).isoformat()
SETTINGS = Settings(
    protected_tag_key="finops:protected",
    now=NOW,
    ebs_unattached_min_days=7,
    snapshot_max_age_days=90,
)
RESOURCE = {
    "ebs_snapshot_and_delete": ("vol-0abc", FindingKind.EBS_UNATTACHED),
    "eip_release": ("eipalloc-0abc", FindingKind.EIP_UNASSOCIATED),
    "ec2_stop": ("i-0abc", FindingKind.EC2_IDLE),
    "snapshot_delete": ("snap-0abc", FindingKind.SNAPSHOT_OLD),
}
GOOD: dict[ResourceKind, dict[str, str]] = {
    "volume": {"state": "available", "attachments": "0", "created": OLD},
    "address": {"association_id": "", "network_interface_id": "", "ptr": ""},
    "instance": {
        "state": "running",
        "lifecycle": "",
        "root_device_type": "ebs",
        "instance_store": "false",
        "disable_api_stop": "false",
        "autoscaling_group": "",
    },
    "snapshot": {
        "state": "completed",
        "started": OLD,
        "backup": "false",
        "in_ami": "false",
        "shared": "false",
    },
}


def plan_for(playbook_id: str) -> ActionPlan:
    resource_id, kind = RESOURCE[playbook_id]
    finding = make_finding(kind, resource_id)
    assert finding.resource_arn is not None
    return ActionPlan(
        id="plan-0123456789ab",
        playbook_id=playbook_id,
        finding_id=finding.id,
        account_id="123456789012",
        region="us-east-1",
        resource_arn=finding.resource_arn,
        params={"resource_id": resource_id, "fingerprint": "x"},
        created_at=NOW,
    )


def state(kind: ResourceKind, tags: dict[str, str] | None = None, /, **attrs: str) -> ResourceState:
    return ResourceState(
        kind=kind,
        resource_id="r",
        exists=True,
        tags=tags or {},
        attributes={**GOOD[kind], **attrs},
    )


def written_tag_keys(value: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        if set(value) == {"Key", "Value"}:
            keys.add(value["Key"])
        for item in value.values():
            keys |= written_tag_keys(item)
    elif isinstance(value, list):
        for item in value:
            keys |= written_tag_keys(item)
    return keys


@pytest.mark.parametrize("playbook_id", sorted(PLAYBOOKS))
def test_clean_resource_has_no_blockers(playbook_id: str) -> None:
    playbook = PLAYBOOKS[playbook_id]
    assert playbook.preconditions(state(playbook.resource_kind), SETTINGS) == []


@pytest.mark.parametrize("playbook_id", sorted(PLAYBOOKS))
def test_protection_tag_blocks_every_playbook(playbook_id: str) -> None:
    playbook = PLAYBOOKS[playbook_id]
    blocked = state(playbook.resource_kind, {"finops:protected": "true"})
    assert any("proteg" in reason for reason in playbook.preconditions(blocked, SETTINGS))


@pytest.mark.parametrize("playbook_id", sorted(PLAYBOOKS))
def test_missing_resource_blocks(playbook_id: str) -> None:
    playbook = PLAYBOOKS[playbook_id]
    gone = ResourceState(kind=playbook.resource_kind, resource_id="r", exists=False)
    assert playbook.preconditions(gone, SETTINGS) == ["o recurso não existe mais"]


@pytest.mark.parametrize("playbook_id", sorted(PLAYBOOKS))
def test_steps_only_write_allowed_tags_and_mark_the_plan(playbook_id: str) -> None:
    plan = plan_for(playbook_id)
    steps = PLAYBOOKS[playbook_id].steps(plan)
    keys = set().union(*(written_tag_keys(step.params) for step in steps))
    assert keys <= ALLOWED_TAG_KEYS
    assert "finops:protected" not in keys
    assert steps[0].operation == "create_tags"
    assert steps[0].params["Tags"] == [{"Key": "finops:action", "Value": plan.id}]
    assert all(step.dry_run for step in steps if step.operation)


@pytest.mark.parametrize("playbook_id", sorted(PLAYBOOKS))
def test_session_policy_is_scoped_to_the_plan(playbook_id: str) -> None:
    plan = plan_for(playbook_id)
    playbook = PLAYBOOKS[playbook_id]
    policy = playbook.session_policy(plan)
    executor = json.loads(
        files("secforge_finops.iam").joinpath("executor-policy.json").read_text(encoding="utf-8")
    )
    allowed_actions = set(executor["Statement"][0]["Action"])
    resource_id = plan.params["resource_id"]
    for statement in policy["Statement"]:
        assert statement["Effect"] == "Allow"
        assert set(statement["Action"]) <= allowed_actions
        assert "*" not in statement["Resource"]
        for arn in statement["Resource"]:
            assert arn.endswith((f"/{resource_id}", "snapshot/*")), arn
            assert arn.startswith("arn:aws:ec2:us-east-1:")
    actions = {action for s in policy["Statement"] for action in s["Action"]}
    assert actions == set(playbook.actions)


def test_ec2_stop_never_terminates() -> None:
    operations = {step.operation for step in PLAYBOOKS["ec2_stop"].steps(plan_for("ec2_stop"))}
    assert operations == {"create_tags", "stop_instances"}


def test_ebs_snapshots_before_deleting() -> None:
    steps = PLAYBOOKS["ebs_snapshot_and_delete"].steps(plan_for("ebs_snapshot_and_delete"))
    order = [step.operation or step.wait for step in steps]
    assert order == ["create_tags", "create_snapshot", "snapshot_completed", "delete_volume"]


@pytest.mark.parametrize(
    ("tags", "attrs", "expected"),
    [
        ({"aws:autoscaling:groupName": "web"}, {}, "Auto Scaling"),
        ({}, {"autoscaling_group": "web"}, "Auto Scaling"),
        ({"eks:cluster-name": "prod"}, {}, "EKS"),
        ({"kubernetes.io/cluster/prod": "owned"}, {}, "Kubernetes"),
        ({}, {"lifecycle": "spot"}, "spot"),
        ({}, {"root_device_type": "instance-store"}, "raiz"),
        ({}, {"instance_store": "true"}, "instance store"),
        ({}, {"disable_api_stop": "true"}, "DisableApiStop"),
        ({}, {"state": "stopped"}, "execução"),
    ],
)
def test_ec2_stop_blockers(tags: dict[str, str], attrs: dict[str, str], expected: str) -> None:
    reasons = PLAYBOOKS["ec2_stop"].preconditions(state("instance", tags, **attrs), SETTINGS)
    assert any(expected in reason for reason in reasons), reasons


@pytest.mark.parametrize(
    ("tags", "attrs", "expected"),
    [
        ({}, {"in_ami": "true"}, "AMI"),
        ({}, {"backup": "true"}, "Backup"),
        ({"aws:backup:source-resource": "x"}, {}, "Backup"),
        ({"aws:dlm:lifecycle-policy-id": "p"}, {}, "Lifecycle"),
        ({}, {"shared": "true"}, "compartilhado"),
        ({}, {"state": "pending"}, "completo"),
        ({}, {"started": (NOW - timedelta(days=3)).isoformat()}, "dias"),
    ],
)
def test_snapshot_delete_blockers(
    tags: dict[str, str], attrs: dict[str, str], expected: str
) -> None:
    reasons = PLAYBOOKS["snapshot_delete"].preconditions(state("snapshot", tags, **attrs), SETTINGS)
    assert any(expected in reason for reason in reasons), reasons


@pytest.mark.parametrize(
    ("attrs", "expected"),
    [
        ({"association_id": "eipassoc-1"}, "associado"),
        ({"network_interface_id": "eni-1"}, "interface"),
        ({"ptr": "mail.example.com"}, "PTR"),
    ],
)
def test_eip_blockers(attrs: dict[str, str], expected: str) -> None:
    reasons = PLAYBOOKS["eip_release"].preconditions(state("address", **attrs), SETTINGS)
    assert any(expected in reason for reason in reasons), reasons


@pytest.mark.parametrize(
    ("attrs", "expected"),
    [
        ({"state": "in-use", "attachments": "1"}, "anexado"),
        ({"created": (NOW - timedelta(days=1)).isoformat()}, "menos de 7 dias"),
    ],
)
def test_ebs_blockers(attrs: dict[str, str], expected: str) -> None:
    reasons = PLAYBOOKS["ebs_snapshot_and_delete"].preconditions(state("volume", **attrs), SETTINGS)
    assert any(expected in reason for reason in reasons), reasons


def test_fingerprint_tracks_tags_and_attributes() -> None:
    playbook = PLAYBOOKS["ec2_stop"]
    base = playbook.fingerprint(state("instance"))
    assert playbook.fingerprint(state("instance")) == base
    assert playbook.fingerprint(state("instance", {"Owner": "x"})) != base
    assert playbook.fingerprint(state("instance", instance_type="m5.large")) != base


def test_every_mapped_kind_has_a_playbook() -> None:
    for kind, playbook_id in PLAYBOOK_FOR_KIND.items():
        assert PLAYBOOKS[playbook_id].finding_kind is kind


class TestGuard:
    def test_plan_outside_inventory_is_rejected(self) -> None:
        plan = plan_for("ec2_stop")
        assert check_plan(plan, None, enabled_playbooks={"ec2_stop"}) == [
            f"o achado {plan.finding_id} não está no inventário coletado"
        ]

    def test_coherent_plan_passes(self) -> None:
        plan = plan_for("ec2_stop")
        finding = make_finding(FindingKind.EC2_IDLE, "i-0abc")
        assert check_plan(plan, finding, enabled_playbooks={"ec2_stop"}) == []

    def test_divergences_are_reported(self) -> None:
        plan = plan_for("ec2_stop")
        other = make_finding(FindingKind.EBS_UNATTACHED, "vol-0zzz")
        problems = check_plan(plan, other, enabled_playbooks=set())
        text = " | ".join(problems)
        assert "outro achado" in text
        assert "não trata" in text
        assert "enabled_playbooks" in text
        assert "ARN" in text
        assert "recurso do plano" in text

    def test_non_actionable_finding_is_rejected(self) -> None:
        plan = plan_for("ec2_stop")
        finding = make_finding(FindingKind.EC2_IDLE, "i-0abc").model_copy(
            update={"actionable": False}
        )
        assert "o achado não é acionável" in check_plan(
            plan, finding, enabled_playbooks={"ec2_stop"}
        )
