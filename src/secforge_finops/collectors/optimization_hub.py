"""Recomendações do Cost Optimization Hub (cliente em us-east-1, visão da organização)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from botocore.exceptions import ClientError

from secforge_finops.collectors.compute_optimizer import OPT_IN_CODES, opt_in_missing
from secforge_finops.collectors.inventory.base import ScanContext, make_finding
from secforge_finops.models import Finding, FindingKind

HUB_REGION = "us-east-1"
HUB_HOW = (
    "Console do Billing and Cost Management > Cost Optimization Hub > Enable (na conta de "
    "gerenciamento para incluir as contas-membro). Exige o Compute Optimizer com opt-in."
)


def hub_enrolled(ctx: ScanContext) -> bool:
    client = ctx.client("cost-optimization-hub")
    try:
        items = client.list_enrollment_statuses().get("items", [])
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in OPT_IN_CODES:
            return False
        raise
    return any(item.get("status") == "Active" for item in items)


def scan_optimization_hub(ctx: ScanContext, accounts: Sequence[str] = ()) -> list[Finding]:
    """`ctx.region` deve ser `us-east-1`; cada recomendação traz a própria conta e região."""
    client = ctx.client("cost-optimization-hub")
    findings: list[Finding] = []
    token: str | None = None
    while True:
        params: dict[str, Any] = {"maxResults": 1000}
        if accounts:
            params["filter"] = {"accountIds": list(accounts)}
        if token:
            params["nextToken"] = token
        page = client.list_recommendations(**params)
        for item in page.get("items", []):
            value = item.get("estimatedMonthlySavings")
            amount = Decimal(str(value)) if value is not None else None
            if item.get("currencyCode", "USD") != "USD":
                amount = None
            arn = item.get("resourceArn")
            resource_id = str(item.get("resourceId") or item.get("recommendationId"))
            item_ctx = ScanContext(
                account_id=str(item.get("accountId", ctx.account_id)),
                region=str(item.get("region") or ctx.region),
                session=ctx.session,
                budget=ctx.budget,
                clock=ctx.clock,
                waste=ctx.waste,
                protected_tag_key=ctx.protected_tag_key,
                prices=ctx.prices,
            )
            findings.append(
                make_finding(
                    item_ctx,
                    kind=FindingKind.HUB_RECOMMENDATION,
                    title=(
                        f"{item.get('actionType', 'Recomendação')}: "
                        f"{item.get('currentResourceType', '')} {resource_id}"
                    ).strip(),
                    resource_id=resource_id,
                    resource_arn=str(arn) if arn and str(arn).startswith("arn:") else None,
                    savings=amount,
                    playbook=False,
                    source="cost_optimization_hub",
                    details={
                        "acao": str(item.get("actionType", "")),
                        "tipo_atual": str(item.get("currentResourceType", "")),
                        "esforco": str(item.get("implementationEffort", "")),
                        "reinicio_necessario": str(item.get("restartNeeded", "")),
                    },
                )
            )
        token = page.get("nextToken")
        if not token:
            return findings


__all__ = ["HUB_HOW", "HUB_REGION", "hub_enrolled", "opt_in_missing", "scan_optimization_hub"]
