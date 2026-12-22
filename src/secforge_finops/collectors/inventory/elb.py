"""Load balancers sem targets registrados (ALB, NLB, GWLB e Classic)."""

from __future__ import annotations

from secforge_finops.collectors.inventory.base import ScanContext, make_finding, paginate
from secforge_finops.models import Finding, FindingKind

PRICE_KEY = {
    "application": "elb.application.hour",
    "network": "elb.network.hour",
    "gateway": "elb.gateway.hour",
}


def _v2_without_targets(ctx: ScanContext) -> list[Finding]:
    elbv2 = ctx.client("elbv2")
    findings: list[Finding] = []
    load_balancers = paginate(elbv2, "describe_load_balancers", "LoadBalancers")
    if not load_balancers:
        return []
    groups_by_lb: dict[str, list[dict[str, str]]] = {}
    for group in paginate(elbv2, "describe_target_groups", "TargetGroups"):
        for lb_arn in group.get("LoadBalancerArns", []):
            groups_by_lb.setdefault(lb_arn, []).append(group)
    for lb in load_balancers:
        arn = lb["LoadBalancerArn"]
        groups = groups_by_lb.get(arn, [])
        registered = sum(
            len(
                elbv2.describe_target_health(TargetGroupArn=group["TargetGroupArn"]).get(
                    "TargetHealthDescriptions", []
                )
            )
            for group in groups
        )
        if registered:
            continue
        lb_type = str(lb.get("Type", "application"))
        findings.append(
            make_finding(
                ctx,
                kind=FindingKind.ELB_NO_TARGETS,
                title=f"Load balancer {lb['LoadBalancerName']} ({lb_type}) sem targets",
                resource_id=str(lb["LoadBalancerName"]),
                resource_arn=arn,
                savings=ctx.prices.monthly_from_hourly(
                    PRICE_KEY.get(lb_type, "elb.application.hour")
                ),
                playbook=False,
                details={
                    "tipo": lb_type,
                    "target_groups": str(len(groups)),
                    "acao_sugerida": "remover manualmente depois de confirmar DNS e listeners",
                },
            )
        )
    return findings


def _classic_without_instances(ctx: ScanContext) -> list[Finding]:
    elb = ctx.client("elb")
    findings: list[Finding] = []
    for lb in paginate(elb, "describe_load_balancers", "LoadBalancerDescriptions"):
        if lb.get("Instances"):
            continue
        name = str(lb["LoadBalancerName"])
        findings.append(
            make_finding(
                ctx,
                kind=FindingKind.ELB_NO_TARGETS,
                title=f"Classic Load Balancer {name} sem instâncias",
                resource_id=name,
                resource_arn=(
                    f"arn:aws:elasticloadbalancing:{ctx.region}:{ctx.account_id}:"
                    f"loadbalancer/{name}"
                ),
                savings=ctx.prices.monthly_from_hourly("elb.classic.hour"),
                playbook=False,
                details={
                    "tipo": "classic",
                    "acao_sugerida": "remover manualmente depois de confirmar o DNS",
                },
            )
        )
    return findings


def scan_load_balancers_without_targets(ctx: ScanContext) -> list[Finding]:
    return _v2_without_targets(ctx) + _classic_without_instances(ctx)
