"""Volume EBS solto: snapshot antes, depois apaga (SPEC §5, regra 8, e §5.1)."""

from __future__ import annotations

from secforge_finops.models import ActionPlan, FindingKind, ResourceState
from secforge_finops.remediation.playbooks.base import (
    ACTION_TAG,
    SOURCE_VOLUME_TAG,
    Playbook,
    Settings,
    Step,
    action_tag,
    days_since,
    ec2_resource_arn,
    snapshot_arn,
)


class EbsSnapshotAndDelete(Playbook):
    id = "ebs_snapshot_and_delete"
    finding_kind = FindingKind.EBS_UNATTACHED
    resource_kind = "volume"
    title = "Snapshot do volume e exclusão"
    reversibility = (
        "Reversível pelo snapshot: um volume novo pode ser criado a partir dele "
        "(o ID do volume muda). O snapshot fica com a tag finops:source-volume."
    )
    actions = ("ec2:CreateSnapshot", "ec2:CreateTags", "ec2:DeleteVolume")
    fingerprint_attributes = ("state", "size_gb", "volume_type", "attachments", "multi_attach")

    def specific_preconditions(self, state: ResourceState, settings: Settings) -> list[str]:
        blockers: list[str] = []
        attributes = state.attributes
        if attributes.get("state") != "available" or attributes.get("attachments", "0") != "0":
            blockers.append("o volume está anexado ou em uso")
        age = days_since(attributes.get("created", ""), settings.now)
        if age is None or age < settings.ebs_unattached_min_days:
            blockers.append(
                f"criado há menos de {settings.ebs_unattached_min_days} dias "
                "(pode ser um restore ou troca em andamento)"
            )
        return blockers

    def steps(self, plan: ActionPlan) -> list[Step]:
        volume_id = plan.params["resource_id"]
        return [
            Step(
                description=f"marcar {volume_id} com {ACTION_TAG}={plan.id}",
                operation="create_tags",
                params={"Resources": [volume_id], "Tags": action_tag(plan)},
            ),
            Step(
                description=f"criar snapshot de {volume_id}",
                operation="create_snapshot",
                params={
                    "VolumeId": volume_id,
                    "Description": f"secforge-finops: antes de apagar {volume_id} ({plan.id})",
                    "TagSpecifications": [
                        {
                            "ResourceType": "snapshot",
                            "Tags": [
                                *action_tag(plan),
                                {"Key": SOURCE_VOLUME_TAG, "Value": volume_id},
                            ],
                        }
                    ],
                },
                capture={"snapshot_id": "SnapshotId"},
            ),
            Step(
                description="esperar o snapshot ficar completo",
                wait="snapshot_completed",
                params={"SnapshotIds": ["{snapshot_id}"]},
                dry_run=False,
            ),
            Step(
                description=f"apagar o volume {volume_id}",
                operation="delete_volume",
                params={"VolumeId": volume_id},
            ),
        ]

    def resource_arns(self, plan: ActionPlan) -> dict[str, list[str]]:
        volume = ec2_resource_arn(plan, "volume", plan.params["resource_id"])
        snapshots = snapshot_arn(plan)
        return {
            "ec2:CreateTags": [volume, snapshots],
            "ec2:CreateSnapshot": [volume, snapshots],
            "ec2:DeleteVolume": [volume],
        }
