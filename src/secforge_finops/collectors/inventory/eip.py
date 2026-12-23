"""Elastic IPs sem associação."""

from __future__ import annotations

from secforge_finops.analysis.blockers import protection_blockers, tags_of
from secforge_finops.collectors.inventory.base import (
    ScanContext,
    ec2_arn,
    make_finding,
)
from secforge_finops.models import Finding, FindingKind


def scan_unassociated_eips(ctx: ScanContext) -> list[Finding]:
    ec2 = ctx.client("ec2")
    addresses = [
        address
        for address in ec2.describe_addresses().get("Addresses", [])
        if not address.get("AssociationId") and not address.get("NetworkInterfaceId")
    ]
    if not addresses:
        return []
    allocation_ids = [
        address["AllocationId"] for address in addresses if address.get("AllocationId")
    ]
    ptr = (
        {
            item["AllocationId"]
            for item in ec2.describe_addresses_attribute(
                AllocationIds=allocation_ids, Attribute="domain-name"
            ).get("Addresses", [])
            if item.get("PtrRecord")
        }
        if allocation_ids
        else set()
    )

    monthly = ctx.prices.monthly_from_hourly("ipv4.public.hour")
    findings: list[Finding] = []
    for address in addresses:
        allocation_id = address.get("AllocationId") or address["PublicIp"]
        tags = tags_of(address.get("Tags"))
        blockers = protection_blockers(tags, ctx.protected_tag_key)
        if allocation_id in ptr:
            blockers.append("tem DNS reverso (PTR) configurado")
        findings.append(
            make_finding(
                ctx,
                kind=FindingKind.EIP_UNASSOCIATED,
                title=f"Elastic IP {address['PublicIp']} sem associação",
                resource_id=allocation_id,
                resource_arn=ec2_arn(ctx, "elastic-ip", allocation_id),
                savings=monthly,
                blockers=blockers,
                details={"ip": str(address["PublicIp"])},
            )
        )
    return findings
