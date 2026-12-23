"""NAT Gateways sem tráfego no período."""

from __future__ import annotations

from secforge_finops.analysis.blockers import tags_of
from secforge_finops.collectors.inventory.base import (
    ScanContext,
    ec2_arn,
    make_finding,
    paginate,
)
from secforge_finops.collectors.inventory.metrics import MetricQuery, daily_values
from secforge_finops.models import Finding, FindingKind


def scan_idle_nat_gateways(ctx: ScanContext) -> list[Finding]:
    ec2 = ctx.client("ec2")
    gateways = paginate(
        ec2,
        "describe_nat_gateways",
        "NatGateways",
        Filters=[{"Name": "state", "Values": ["available"]}],
    )
    if not gateways:
        return []
    days = ctx.waste.ec2_idle_days
    traffic = daily_values(
        ctx,
        [
            MetricQuery(
                key=gateway["NatGatewayId"],
                namespace="AWS/NATGateway",
                metric="BytesOutToDestination",
                dimensions=(("NatGatewayId", gateway["NatGatewayId"]),),
                stat="Sum",
            )
            for gateway in gateways
        ],
        days=days,
    )
    monthly = ctx.prices.monthly_from_hourly("nat.hour")
    findings: list[Finding] = []
    for gateway in gateways:
        gateway_id = gateway["NatGatewayId"]
        if any(value > 0 for value in traffic[gateway_id]):
            continue
        tags = tags_of(gateway.get("Tags"))
        findings.append(
            make_finding(
                ctx,
                kind=FindingKind.NAT_IDLE,
                title=f"NAT Gateway {gateway_id} sem tráfego por {days} dias",
                resource_id=gateway_id,
                resource_arn=ec2_arn(ctx, "natgateway", gateway_id),
                savings=monthly,
                playbook=False,
                details={
                    "vpc": str(gateway.get("VpcId", "")),
                    "acao_sugerida": "remover manualmente depois de confirmar as rotas da VPC",
                    **({"nome": tags["Name"]} if "Name" in tags else {}),
                },
            )
        )
    return findings
