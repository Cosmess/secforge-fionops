"""Instância ociosa: `stop`, nunca `terminate` (SPEC §5, regra 8, e §5.1)."""

from __future__ import annotations

from secforge_finops.analysis.blockers import managed_blockers
from secforge_finops.models import ActionPlan, FindingKind, ResourceState
from secforge_finops.remediation.playbooks.base import (
    ACTION_TAG,
    Playbook,
    Settings,
    Step,
    action_tag,
    ec2_resource_arn,
)


class Ec2Stop(Playbook):
    id = "ec2_stop"
    finding_kind = FindingKind.EC2_IDLE
    resource_kind = "instance"
    title = "Parar a instância (stop)"
    reversibility = (
        "Reversível: a instância pode ser iniciada de novo (start). Os volumes EBS continuam "
        "cobrados; o IP público automático muda, um Elastic IP associado fica."
    )
    actions = ("ec2:CreateTags", "ec2:StopInstances")
    fingerprint_attributes = (
        "state",
        "instance_type",
        "lifecycle",
        "root_device_type",
        "instance_store",
        "disable_api_stop",
        "autoscaling_group",
    )

    def specific_preconditions(self, state: ResourceState, settings: Settings) -> list[str]:
        attributes = state.attributes
        blockers = managed_blockers(state.tags)
        if attributes.get("autoscaling_group") and not any(
            "Auto Scaling" in reason for reason in blockers
        ):
            blockers.append("instância de Auto Scaling Group (o stop vira substituição)")
        if attributes.get("state") != "running":
            blockers.append(f"a instância não está em execução ({attributes.get('state') or '?'})")
        if attributes.get("lifecycle") == "spot":
            blockers.append("instância spot")
        if attributes.get("root_device_type") != "ebs":
            blockers.append("raiz não é EBS (dados perdidos no stop)")
        if attributes.get("instance_store") == "true":
            blockers.append("tipo com instance store local (dados perdidos no stop)")
        if attributes.get("disable_api_stop") == "true":
            blockers.append("proteção contra stop (DisableApiStop) ativa")
        return blockers

    def steps(self, plan: ActionPlan) -> list[Step]:
        instance_id = plan.params["resource_id"]
        return [
            Step(
                description=f"marcar {instance_id} com {ACTION_TAG}={plan.id}",
                operation="create_tags",
                params={"Resources": [instance_id], "Tags": action_tag(plan)},
            ),
            Step(
                description=f"parar a instância {instance_id}",
                operation="stop_instances",
                params={"InstanceIds": [instance_id]},
            ),
        ]

    def resource_arns(self, plan: ActionPlan) -> dict[str, list[str]]:
        instance = ec2_resource_arn(plan, "instance", plan.params["resource_id"])
        return {"ec2:CreateTags": [instance], "ec2:StopInstances": [instance]}
