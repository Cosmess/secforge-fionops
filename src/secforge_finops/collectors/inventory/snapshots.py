"""Snapshots EBS antigos, com os bloqueios da SPEC §5.1."""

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

BACKUP_DESCRIPTION = "This snapshot is created by the AWS Backup service"


def _snapshots_in_amis(ec2: object) -> set[str]:
    images = paginate(ec2, "describe_images", "Images", Owners=["self"])
    return {
        mapping["Ebs"]["SnapshotId"]
        for image in images
        for mapping in image.get("BlockDeviceMappings", [])
        if mapping.get("Ebs", {}).get("SnapshotId")
    }


def scan_old_snapshots(ctx: ScanContext) -> list[Finding]:
    ec2 = ctx.client("ec2")
    cutoff = ctx.clock() - timedelta(days=ctx.waste.snapshot_max_age_days)
    snapshots = [
        snapshot
        for snapshot in paginate(ec2, "describe_snapshots", "Snapshots", OwnerIds=["self"])
        if snapshot.get("StartTime") is not None and snapshot["StartTime"] < cutoff
    ]
    if not snapshots:
        return []
    in_amis = _snapshots_in_amis(ec2)

    findings: list[Finding] = []
    for snapshot in snapshots:
        snapshot_id = snapshot["SnapshotId"]
        tags = tags_of(snapshot.get("Tags"))
        blockers = protection_blockers(tags, ctx.protected_tag_key)
        if snapshot_id in in_amis:
            blockers.append("usado por uma AMI registrada")
        if "aws:backup:source-resource" in tags or str(snapshot.get("Description", "")).startswith(
            BACKUP_DESCRIPTION
        ):
            blockers.append("criado pelo AWS Backup (gerencie pelo vault)")
        if "aws:dlm:lifecycle-policy-id" in tags:
            blockers.append("gerenciado pelo Data Lifecycle Manager")
        # Uma chamada por snapshot: só vale a pena se ainda não houver bloqueio.
        if not blockers:
            permissions = ec2.describe_snapshot_attribute(
                SnapshotId=snapshot_id, Attribute="createVolumePermission"
            ).get("CreateVolumePermissions", [])
            if permissions:
                blockers.append("compartilhado com outras contas")

        size = int(snapshot.get("VolumeSize", 0))
        age_days = (ctx.clock() - snapshot["StartTime"]).days
        findings.append(
            make_finding(
                ctx,
                kind=FindingKind.SNAPSHOT_OLD,
                title=f"Snapshot {snapshot_id} com {age_days} dias",
                resource_id=snapshot_id,
                resource_arn=ec2_arn(ctx, "snapshot", snapshot_id),
                savings=ctx.prices.ebs_monthly("snapshot", size),
                blockers=blockers,
                details={
                    "idade_dias": str(age_days),
                    "tamanho_volume_gb": str(size),
                    "observacao": (
                        "snapshots são incrementais; a estimativa usa o tamanho do volume "
                        "e é um teto"
                    ),
                },
            )
        )
    return findings
