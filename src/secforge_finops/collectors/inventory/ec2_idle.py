"""Instâncias EC2 ociosas pela CPU média diária (SPEC §5.1 para os bloqueios)."""

from __future__ import annotations

from decimal import Decimal

from secforge_finops.analysis.blockers import managed_blockers, protection_blockers, tags_of
from secforge_finops.collectors.inventory.base import (
    ScanContext,
    ec2_arn,
    make_finding,
    paginate,
)
from secforge_finops.collectors.inventory.metrics import MetricQuery, daily_values
from secforge_finops.models import Finding, FindingKind

MIN_DATAPOINTS_RATIO = Decimal("0.8")


def _instance_store_types(ec2: object, instance_types: set[str]) -> set[str]:
    if not instance_types:
        return set()
    found: set[str] = set()
    for item in paginate(
        ec2, "describe_instance_types", "InstanceTypes", InstanceTypes=sorted(instance_types)
    ):
        if item.get("InstanceStorageSupported"):
            found.add(item["InstanceType"])
    return found


def scan_idle_instances(ctx: ScanContext) -> list[Finding]:
    ec2 = ctx.client("ec2")
    reservations = paginate(
        ec2,
        "describe_instances",
        "Reservations",
        Filters=[{"Name": "instance-state-name", "Values": ["running"]}],
    )
    instances = [instance for r in reservations for instance in r.get("Instances", [])]
    if not instances:
        return []

    days = ctx.waste.ec2_idle_days
    cpu = daily_values(
        ctx,
        [
            MetricQuery(
                key=instance["InstanceId"],
                namespace="AWS/EC2",
                metric="CPUUtilization",
                dimensions=(("InstanceId", instance["InstanceId"]),),
                stat="Average",
            )
            for instance in instances
        ],
        days=days,
    )
    threshold = ctx.waste.ec2_idle_cpu_pct
    idle = [
        instance
        for instance in instances
        if len(cpu[instance["InstanceId"]]) >= days * MIN_DATAPOINTS_RATIO
        and max(cpu[instance["InstanceId"]]) < threshold
    ]
    if not idle:
        return []
    with_store = _instance_store_types(ec2, {i["InstanceType"] for i in idle})

    findings: list[Finding] = []
    for instance in idle:
        instance_id = instance["InstanceId"]
        tags = tags_of(instance.get("Tags"))
        blockers = protection_blockers(tags, ctx.protected_tag_key) + managed_blockers(tags)
        if instance.get("InstanceLifecycle") == "spot":
            blockers.append("instância spot")
        if instance.get("RootDeviceType") == "instance-store":
            blockers.append("raiz em instance store (dados perdidos no stop)")
        if instance["InstanceType"] in with_store:
            blockers.append("tipo com instance store local (dados perdidos no stop)")
        stop_protected = ec2.describe_instance_attribute(
            InstanceId=instance_id, Attribute="disableApiStop"
        ).get("DisableApiStop", {})
        if stop_protected.get("Value"):
            blockers.append("proteção contra stop (DisableApiStop) ativa")

        peak = max(cpu[instance_id])
        findings.append(
            make_finding(
                ctx,
                kind=FindingKind.EC2_IDLE,
                title=(
                    f"Instância {instance_id} ({instance['InstanceType']}) com CPU abaixo de "
                    f"{threshold}% por {days} dias"
                ),
                resource_id=instance_id,
                resource_arn=ec2_arn(ctx, "instance", instance_id),
                savings=None,
                blockers=blockers,
                details={
                    "tipo": str(instance["InstanceType"]),
                    "cpu_maxima_diaria_pct": str(peak.quantize(Decimal("0.01"))),
                    "observacao": (
                        "economia depende do preço da instância; veja a recomendação do "
                        "Compute Optimizer ou do Cost Optimization Hub"
                    ),
                    **({"nome": tags["Name"]} if "Name" in tags else {}),
                },
            )
        )
    return findings
