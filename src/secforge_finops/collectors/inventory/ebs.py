"""Volumes EBS não anexados (`status=available`)."""

from __future__ import annotations

from datetime import timedelta

from secforge_finops.analysis.blockers import protection_blockers, tags_of
from secforge_finops.collectors.inventory.base import (
    ScanContext,
    ec2_arn,
    make_finding,
    paginate,
)
from secforge_finops.models import Finding, FindingKind


def scan_unattached_volumes(ctx: ScanContext) -> list[Finding]:
    ec2 = ctx.client("ec2")
    volumes = paginate(
        ec2,
        "describe_volumes",
        "Volumes",
        Filters=[{"Name": "status", "Values": ["available"]}],
    )
    now = ctx.clock()
    min_age = timedelta(days=ctx.waste.ebs_unattached_min_days)
    findings: list[Finding] = []
    for volume in volumes:
        volume_id = volume["VolumeId"]
        tags = tags_of(volume.get("Tags"))
        size = int(volume.get("Size", 0))
        volume_type = str(volume.get("VolumeType", "gp2"))
        blockers = protection_blockers(tags, ctx.protected_tag_key)
        created = volume.get("CreateTime")
        # A API não informa quando o volume foi desanexado; a criação é o limite inferior.
        if created is not None and now - created < min_age:
            blockers.append(
                f"criado há menos de {ctx.waste.ebs_unattached_min_days} dias "
                "(pode ser um restore ou troca em andamento)"
            )
        savings = ctx.prices.ebs_monthly(volume_type, size)
        details = {"tipo": volume_type, "tamanho_gb": str(size)}
        if volume_type in {"io1", "io2"}:
            details["observacao"] = "a estimativa não inclui o custo de IOPS provisionado"
        if "Name" in tags:
            details["nome"] = tags["Name"]
        findings.append(
            make_finding(
                ctx,
                kind=FindingKind.EBS_UNATTACHED,
                title=f"Volume EBS {volume_id} ({size} GB {volume_type}) sem anexo",
                resource_id=volume_id,
                resource_arn=ec2_arn(ctx, "volume", volume_id),
                savings=savings,
                blockers=blockers,
                details=details,
            )
        )
    return findings
