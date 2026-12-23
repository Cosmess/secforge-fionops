"""Snapshot antigo: apaga (SPEC §5.1). Fora de `enabled_playbooks` por padrão."""

from __future__ import annotations

from secforge_finops.models import ActionPlan, FindingKind, ResourceState
from secforge_finops.remediation.playbooks.base import (
    ACTION_TAG,
    Playbook,
    Settings,
    Step,
    action_tag,
    days_since,
    snapshot_arn,
)


class SnapshotDelete(Playbook):
    id = "snapshot_delete"
    finding_kind = FindingKind.SNAPSHOT_OLD
    resource_kind = "snapshot"
    title = "Apagar o snapshot"
    reversibility = (
        "Não reversível, a menos que a conta tenha uma regra da Lixeira (Recycle Bin) para "
        "snapshots EBS."
    )
    actions = ("ec2:CreateTags", "ec2:DeleteSnapshot")
    fingerprint_attributes = ("state", "started", "volume_size_gb", "backup", "in_ami", "shared")

    def specific_preconditions(self, state: ResourceState, settings: Settings) -> list[str]:
        blockers: list[str] = []
        attributes = state.attributes
        tags = state.tags
        if attributes.get("in_ami") == "true":
            blockers.append("usado por uma AMI registrada")
        if attributes.get("backup") == "true" or "aws:backup:source-resource" in tags:
            blockers.append("criado pelo AWS Backup (gerencie pelo vault)")
        if "aws:dlm:lifecycle-policy-id" in tags:
            blockers.append("gerenciado pelo Data Lifecycle Manager")
        if attributes.get("shared") == "true":
            blockers.append("compartilhado com outras contas")
        if attributes.get("state") != "completed":
            blockers.append(f"o snapshot não está completo ({attributes.get('state') or '?'})")
        age = days_since(attributes.get("started", ""), settings.now)
        if age is None or age < settings.snapshot_max_age_days:
            blockers.append(f"tem menos de {settings.snapshot_max_age_days} dias")
        return blockers

    def steps(self, plan: ActionPlan) -> list[Step]:
        snapshot_id = plan.params["resource_id"]
        return [
            Step(
                description=f"marcar {snapshot_id} com {ACTION_TAG}={plan.id}",
                operation="create_tags",
                params={"Resources": [snapshot_id], "Tags": action_tag(plan)},
            ),
            Step(
                description=f"apagar o snapshot {snapshot_id}",
                operation="delete_snapshot",
                params={"SnapshotId": snapshot_id},
            ),
        ]

    def resource_arns(self, plan: ActionPlan) -> dict[str, list[str]]:
        snapshot = snapshot_arn(plan, plan.params["resource_id"])
        return {"ec2:CreateTags": [snapshot], "ec2:DeleteSnapshot": [snapshot]}
