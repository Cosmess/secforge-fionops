"""Elastic IP sem associação: libera (SPEC §5.1)."""

from __future__ import annotations

from secforge_finops.models import ActionPlan, FindingKind, ResourceState
from secforge_finops.remediation.playbooks.base import (
    ACTION_TAG,
    Playbook,
    Settings,
    Step,
    action_tag,
    ec2_resource_arn,
)


class EipRelease(Playbook):
    id = "eip_release"
    finding_kind = FindingKind.EIP_UNASSOCIATED
    resource_kind = "address"
    title = "Liberar o Elastic IP"
    reversibility = (
        "Não reversível: o endereço volta ao pool da AWS e em geral não pode ser recuperado. "
        "Confira se ele não está em DNS, allowlist de firewall ou contrato com terceiros."
    )
    actions = ("ec2:CreateTags", "ec2:ReleaseAddress")
    fingerprint_attributes = ("public_ip", "association_id", "network_interface_id", "ptr")

    def specific_preconditions(self, state: ResourceState, settings: Settings) -> list[str]:
        blockers: list[str] = []
        attributes = state.attributes
        if attributes.get("association_id") or attributes.get("instance_id"):
            blockers.append("o IP está associado")
        if attributes.get("network_interface_id"):
            blockers.append("o IP está numa interface de rede (por exemplo, de um NAT Gateway)")
        if attributes.get("ptr"):
            blockers.append("tem DNS reverso (PTR) configurado")
        return blockers

    def steps(self, plan: ActionPlan) -> list[Step]:
        allocation_id = plan.params["resource_id"]
        return [
            Step(
                description=f"marcar {allocation_id} com {ACTION_TAG}={plan.id}",
                operation="create_tags",
                params={"Resources": [allocation_id], "Tags": action_tag(plan)},
            ),
            Step(
                description=f"liberar o Elastic IP {allocation_id}",
                operation="release_address",
                params={"AllocationId": allocation_id},
            ),
        ]

    def resource_arns(self, plan: ActionPlan) -> dict[str, list[str]]:
        address = ec2_resource_arn(plan, "elastic-ip", plan.params["resource_id"])
        return {"ec2:CreateTags": [address], "ec2:ReleaseAddress": [address]}
