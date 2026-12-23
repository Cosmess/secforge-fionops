"""Sondas do `doctor` (SPEC §16): só leitura, sem ativar nada (ADR-0014).

Cada sonda devolve um `Check` e nunca levanta erro da AWS: acesso negado vira
falha com a permissão que falta; opt-in ausente vira aviso com o caminho para
ativar. As chamadas pagas (três à Cost Explorer) passam pelo orçamento e pelo cache.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

from botocore.exceptions import BotoCoreError, ClientError

from secforge_finops.analysis.formatting import mask_account
from secforge_finops.analysis.prices import PriceBook
from secforge_finops.aws.budget import BudgetExceededError, CallBudget
from secforge_finops.aws.session import BOTO_CONFIG, AwsSessionError, AwsSessions
from secforge_finops.collectors.anomalies import AnomalyCollector
from secforge_finops.collectors.compute_optimizer import (
    COMPUTE_OPTIMIZER_HOW,
    compute_optimizer_enrolled,
)
from secforge_finops.collectors.cost_explorer import (
    CostExplorerCollector,
    CostExplorerError,
    GroupBy,
)
from secforge_finops.collectors.inventory.base import ScanContext
from secforge_finops.collectors.optimization_hub import HUB_HOW, HUB_REGION, hub_enrolled
from secforge_finops.collectors.waste_runner import resolve_accounts
from secforge_finops.config import FinOpsConfig
from secforge_finops.models import Period

Status = Literal["ok", "aviso", "falha", "pulado"]
DENIED = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "AuthFailure"}
LONG_LIVED = {"env", "shared-credentials-file", "config-file"}
EXECUTOR_POLICY = "secforge-finops-executor"


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    detail: str
    how: str = ""


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def credentials(sessions: AwsSessions) -> Check:
    try:
        account = sessions.caller_account()
    except AwsSessionError as exc:
        return Check("Credenciais AWS", "falha", str(exc), "aws configure sso && aws sso login")
    creds = sessions.base.get_credentials()
    method = getattr(creds, "method", "") or ""
    token = getattr(creds, "token", None)
    detail = f"conta {mask_account(account)}, credencial {method or 'desconhecida'}"
    if method in LONG_LIVED and not token:
        return Check(
            "Credenciais AWS",
            "aviso",
            f"{detail}: access key de longa duração",
            "Prefira IAM Identity Center (SSO) ou assume-role por profile; se usar chave, "
            "restrinja à reader-policy e faça rotação.",
        )
    return Check("Credenciais AWS", "ok", detail)


def regions(sessions: AwsSessions, wanted: tuple[str, ...]) -> Check:
    try:
        client = sessions.base.client("ec2", region_name="us-east-1", config=BOTO_CONFIG)
        found = {
            item["RegionName"]: item.get("OptInStatus", "")
            for item in client.describe_regions(AllRegions=True).get("Regions", [])
        }
    except (ClientError, BotoCoreError) as exc:
        return _failed("Regiões", exc, "ec2:DescribeRegions")
    unknown = [region for region in wanted if region not in found]
    disabled = [region for region in wanted if found.get(region) == "not-opted-in"]
    if unknown:
        return Check(
            "Regiões",
            "falha",
            f"região inexistente: {', '.join(unknown)}",
            "Corrija aws.regions (ex.: us-east-1, sa-east-1).",
        )
    if disabled:
        return Check(
            "Regiões",
            "falha",
            f"região não habilitada na conta: {', '.join(disabled)}",
            "Habilite em Account > AWS Regions ou tire de aws.regions.",
        )
    return Check("Regiões", "ok", ", ".join(wanted))


def _failed(name: str, exc: Exception, permission: str) -> Check:
    if isinstance(exc, ClientError) and _code(exc) in DENIED:
        return Check(name, "falha", f"acesso negado ({permission})", "Aplique a reader-policy.")
    if isinstance(exc, ClientError):
        return Check(name, "falha", f"{_code(exc)} ({permission})")
    return Check(name, "falha", f"{type(exc).__name__} ({permission})")


def cost_explorer(collector: CostExplorerCollector, today: date) -> Check:
    try:
        collector.cost_and_usage(
            Period(start=today - timedelta(days=1), end=today),
            granularity="DAILY",
            group_by=GroupBy.dimension("SERVICE"),
        )
    except (CostExplorerError, BudgetExceededError) as exc:
        how = ""
        if isinstance(exc, CostExplorerError) and exc.code == "DataUnavailableException":
            how = "Ative a Cost Explorer no Billing; os dados levam até 24 h."
        return Check("Cost Explorer", "falha", str(exc), how)
    return Check("Cost Explorer", "ok", "GetCostAndUsage respondeu")


def monitors(collector: CostExplorerCollector, today: date) -> Check:
    try:
        found = AnomalyCollector(collector, today=today).monitors()
    except (CostExplorerError, BudgetExceededError) as exc:
        return Check("Cost Anomaly Detection", "falha", str(exc))
    if not found:
        return Check(
            "Cost Anomaly Detection",
            "aviso",
            "nenhum monitor: só a baseline própria vai rodar",
            "Billing > Cost Anomaly Detection > Create monitor (a ferramenta não cria).",
        )
    return Check("Cost Anomaly Detection", "ok", f"{len(found)} monitor(es)")


def cost_tags(collector: CostExplorerCollector, today: date, wanted: tuple[str, ...]) -> Check:
    if not wanted:
        return Check("Tags de alocação de custo", "pulado", "report.cost_allocation_tags vazio")
    try:
        active = set(collector.tag_keys(Period(start=today - timedelta(days=30), end=today)))
    except (CostExplorerError, BudgetExceededError) as exc:
        return Check("Tags de alocação de custo", "falha", str(exc))
    missing = [tag for tag in wanted if tag not in active]
    if missing:
        return Check(
            "Tags de alocação de custo",
            "aviso",
            f"sem dados para: {', '.join(missing)}",
            "Billing > Cost allocation tags > Activate (leva até 24 h para aparecer).",
        )
    return Check("Tags de alocação de custo", "ok", ", ".join(wanted))


def context(
    config: FinOpsConfig, sessions: AwsSessions, budget: CallBudget, clock: Callable[[], datetime]
) -> ScanContext:
    return ScanContext(
        account_id=sessions.caller_account(),
        region=HUB_REGION,
        session=sessions.base,
        budget=budget,
        clock=clock,
        waste=config.waste,
        protected_tag_key=config.remediation.protected_tag_key,
        prices=PriceBook(config.waste.prices),
    )


def opt_ins(ctx: ScanContext) -> list[Check]:
    checks: list[Check] = []
    for name, probe, how, permission in (
        (
            "Compute Optimizer",
            compute_optimizer_enrolled,
            COMPUTE_OPTIMIZER_HOW,
            "compute-optimizer:GetEnrollmentStatus",
        ),
        (
            "Cost Optimization Hub",
            hub_enrolled,
            HUB_HOW,
            "cost-optimization-hub:ListEnrollmentStatuses",
        ),
    ):
        try:
            enrolled = probe(ctx)
        except (ClientError, BotoCoreError) as exc:
            checks.append(_failed(name, exc, permission))
            continue
        checks.append(
            Check(name, "ok", "opt-in ativo")
            if enrolled
            else Check(name, "aviso", "sem opt-in: as recomendações dele ficam de fora", how)
        )
    return checks


# (rótulo, serviço, operação, parâmetros): chamadas de leitura baratas, uma de cada API.
PROBES: tuple[tuple[str, str, str, Mapping[str, Any]], ...] = (
    ("ec2:DescribeVolumes", "ec2", "describe_volumes", {"MaxResults": 5}),
    ("ec2:DescribeInstances", "ec2", "describe_instances", {"MaxResults": 5}),
    (
        "elasticloadbalancing:DescribeLoadBalancers",
        "elbv2",
        "describe_load_balancers",
        {"PageSize": 1},
    ),
    (
        "autoscaling:DescribeAutoScalingInstances",
        "autoscaling",
        "describe_auto_scaling_instances",
        {"MaxRecords": 1},
    ),
    ("cloudwatch:ListMetrics", "cloudwatch", "list_metrics", {"Namespace": "AWS/EBS"}),
    ("cloudtrail:LookupEvents", "cloudtrail", "lookup_events", {"MaxResults": 1}),
)


def permissions(sessions: AwsSessions, region: str) -> Check:
    missing: list[str] = []
    errors: list[str] = []
    for label, service, operation, params in PROBES:
        client = sessions.base.client(service, region_name=region, config=BOTO_CONFIG)  # type: ignore[call-overload]
        try:
            getattr(client, operation)(**params)
        except ClientError as exc:
            (missing if _code(exc) in DENIED else errors).append(
                label if _code(exc) in DENIED else f"{label} ({_code(exc)})"
            )
        except BotoCoreError as exc:
            errors.append(f"{label} ({type(exc).__name__})")
    if missing:
        return Check(
            "Permissões de leitura",
            "falha",
            f"negadas em {region}: {', '.join(missing)}",
            "Aplique a reader-policy.json gerada pelo `secforge-finops init`.",
        )
    if errors:
        return Check("Permissões de leitura", "aviso", "erros: " + ", ".join(errors))
    return Check("Permissões de leitura", "ok", f"{len(PROBES)} APIs de inventário em {region}")


def accounts(config: FinOpsConfig, sessions: AwsSessions) -> Check:
    if not config.aws.accounts:
        return Check("Contas", "pulado", "só a conta atual (aws.accounts vazio)")
    try:
        found = resolve_accounts(config, sessions)
    except (ClientError, BotoCoreError) as exc:
        return _failed("Contas", exc, "organizations:ListAccounts")
    unreachable = []
    for account in found:
        try:
            sessions.reader_session(account)
        except AwsSessionError:
            unreachable.append(mask_account(account))
    if unreachable:
        return Check(
            "Contas",
            "falha",
            f"{len(unreachable)} de {len(found)} sem a role reader: {', '.join(unreachable)}",
            "Implante o StackSet member-account-roles.yaml nas contas (o init mostra o comando).",
        )
    return Check("Contas", "ok", f"role reader assumida em {len(found)} conta(s)")


def _tag_keys(statement: Mapping[str, Any]) -> set[str]:
    keys: set[str] = set()
    for operator in (statement.get("Condition") or {}).values():
        for key, value in (operator or {}).items():
            if key == "aws:TagKeys":
                keys.update([value] if isinstance(value, str) else value)
            elif key.startswith("aws:ResourceTag/"):
                keys.add(key.removeprefix("aws:ResourceTag/"))
    return keys


def protection_key(config: FinOpsConfig, sessions: AwsSessions) -> Check:
    """A chave de proteção da config precisa ser a mesma das negações da role executor."""
    name = "Chave de proteção"
    wanted = config.remediation.protected_tag_key
    iam = sessions.base.client("iam", config=BOTO_CONFIG)
    try:
        document = iam.get_role_policy(
            RoleName=config.aws.executor_role_name, PolicyName=EXECUTOR_POLICY
        )["PolicyDocument"]
    except ClientError as exc:
        if _code(exc) == "NoSuchEntity":
            if config.remediation.enabled:
                return Check(
                    name,
                    "falha",
                    f"role {config.aws.executor_role_name} ou política {EXECUTOR_POLICY} ausente",
                    "Implante o template com CreateExecutor=true.",
                )
            return Check(name, "pulado", "sem role executor (remediação desligada)")
        if _code(exc) in DENIED:
            return Check(
                name, "aviso", "sem permissão para ler a role executor (iam:GetRolePolicy)"
            )
        return Check(name, "falha", _code(exc))
    except BotoCoreError as exc:
        return Check(name, "falha", type(exc).__name__)
    if isinstance(document, str):  # o botocore já decodifica; isto é só defesa
        document = json.loads(document)
    statements = {item.get("Sid"): item for item in document.get("Statement", [])}
    tamper = _tag_keys(statements.get("DenyProtectionTagTampering", {}))
    protected = _tag_keys(statements.get("DenyProtected", {}))
    if wanted not in tamper or wanted not in protected:
        found = ", ".join(sorted(tamper | protected)) or "nenhuma"
        return Check(
            name,
            "falha",
            f"config usa {wanted!r}, a role executor protege {found}",
            "Rode `secforge-finops init --force` (ou ajuste a config) e reimplante o template.",
        )
    return Check(name, "ok", f"{wanted!r} na config e na role executor")
