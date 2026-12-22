"""Recomendações de rightsizing do Compute Optimizer (SPEC §6: opt-in nunca é ativado aqui)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from botocore.exceptions import ClientError

from secforge_finops.collectors.inventory.base import ScanContext, finding_id, make_finding
from secforge_finops.models import Finding, FindingKind

OPT_IN_CODES = {"OptInRequiredException"}


def opt_in_missing(account_id: str, service: str, how: str) -> Finding:
    return Finding(
        id=finding_id(FindingKind.OPT_IN_MISSING, account_id, service),
        kind=FindingKind.OPT_IN_MISSING,
        title=f"{service} sem opt-in na conta",
        actionable=False,
        account_id=account_id,
        source="system",
        details={"como_ativar": how, "observacao": "o secforge-finops nunca ativa opt-ins"},
    )


COMPUTE_OPTIMIZER_HOW = (
    "Console do Compute Optimizer > Get started > Opt in (ou "
    "`aws compute-optimizer update-enrollment-status --status Active`). "
    "As recomendações levam até 12 h para aparecer."
)


def compute_optimizer_enrolled(ctx: ScanContext) -> bool:
    client = ctx.client("compute-optimizer")
    try:
        status = client.get_enrollment_status().get("status")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in OPT_IN_CODES:
            return False
        raise
    return bool(status == "Active")


def _best_option(recommendation: dict[str, Any]) -> dict[str, Any] | None:
    options = sorted(
        recommendation.get("recommendationOptions", []), key=lambda o: o.get("rank", 99)
    )
    return options[0] if options else None


def scan_compute_optimizer(ctx: ScanContext) -> list[Finding]:
    client = ctx.client("compute-optimizer")
    findings: list[Finding] = []
    token: str | None = None
    while True:
        params: dict[str, Any] = {"accountIds": [ctx.account_id]}
        if token:
            params["nextToken"] = token
        try:
            page = client.get_ec2_instance_recommendations(**params)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in OPT_IN_CODES:
                return []
            raise
        for item in page.get("instanceRecommendations", []):
            if item.get("finding") != "Overprovisioned":
                continue
            option = _best_option(item)
            if option is None:
                continue
            saving = option.get("savingsOpportunity", {}).get("estimatedMonthlySavings", {})
            value = saving.get("value")
            # A API devolve número; passamos por str para não herdar erro binário.
            amount = Decimal(str(value)) if value is not None else None
            if saving.get("currency", "USD") != "USD":
                amount = None
            arn = str(item["instanceArn"])
            resource_id = arn.rsplit("/", 1)[-1]
            findings.append(
                make_finding(
                    ctx,
                    kind=FindingKind.RIGHTSIZING,
                    title=(
                        f"Instância {resource_id}: trocar {item.get('currentInstanceType')} por "
                        f"{option.get('instanceType')}"
                    ),
                    resource_id=resource_id,
                    resource_arn=arn,
                    savings=amount,
                    playbook=False,
                    source="compute_optimizer",
                    details={
                        "tipo_atual": str(item.get("currentInstanceType", "")),
                        "tipo_recomendado": str(option.get("instanceType", "")),
                        "acao_sugerida": "redimensionar manualmente (exige parar a instância)",
                    },
                )
            )
        token = page.get("nextToken")
        if not token:
            return findings
