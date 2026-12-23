"""Roda os scanners de desperdício por conta e região, isolando falhas.

Uma conta sem role, um scanner sem permissão ou o orçamento de métricas
esgotado viram findings informativos; o resto da varredura continua (SPEC §7.1).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from secforge_finops.analysis.prices import PriceBook
from secforge_finops.aws.budget import BudgetExceededError, CallBudget
from secforge_finops.aws.session import AwsSessionError, AwsSessions
from secforge_finops.collectors.compute_optimizer import (
    COMPUTE_OPTIMIZER_HOW,
    compute_optimizer_enrolled,
    opt_in_missing,
    scan_compute_optimizer,
)
from secforge_finops.collectors.inventory.base import ScanContext, finding_id
from secforge_finops.collectors.inventory.ebs import scan_unattached_volumes
from secforge_finops.collectors.inventory.ec2_idle import scan_idle_instances
from secforge_finops.collectors.inventory.eip import scan_unassociated_eips
from secforge_finops.collectors.inventory.elb import scan_load_balancers_without_targets
from secforge_finops.collectors.inventory.nat import scan_idle_nat_gateways
from secforge_finops.collectors.inventory.snapshots import scan_old_snapshots
from secforge_finops.collectors.optimization_hub import (
    HUB_HOW,
    HUB_REGION,
    hub_enrolled,
    scan_optimization_hub,
)
from secforge_finops.config import FinOpsConfig
from secforge_finops.models import Finding, FindingKind

Scanner = Callable[[ScanContext], list[Finding]]

REGIONAL_SCANNERS: tuple[tuple[str, Scanner], ...] = (
    ("ebs", scan_unattached_volumes),
    ("snapshots", scan_old_snapshots),
    ("eip", scan_unassociated_eips),
    ("ec2_idle", scan_idle_instances),
    ("nat", scan_idle_nat_gateways),
    ("elb", scan_load_balancers_without_targets),
)


@dataclass
class ScanResult:
    findings: list[Finding] = field(default_factory=list)
    scanned: list[str] = field(default_factory=list)


def failure(kind: FindingKind, title: str, account: str, region: str | None, error: str) -> Finding:
    return Finding(
        id=finding_id(kind, account, region or "-", title),
        kind=kind,
        title=title[:300],
        actionable=False,
        account_id=account,
        region=region,
        source="system",
        details={"erro": error[:500]},
    )


def _error_text(exc: Exception) -> str:
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        return f"{error.get('Code', 'Unknown')}: {error.get('Message', '')}".strip()
    return f"{type(exc).__name__}: {exc}"


def resolve_accounts(config: FinOpsConfig, sessions: AwsSessions) -> list[str]:
    accounts = config.aws.accounts
    if accounts == "auto":
        org = sessions.base.client("organizations", region_name=HUB_REGION)
        found: list[str] = []
        for page in org.get_paginator("list_accounts").paginate():
            found.extend(
                str(item["Id"])
                for item in page.get("Accounts", [])
                if item.get("Status") == "ACTIVE"
            )
        return sorted(found)
    return list(accounts) if accounts else [sessions.caller_account()]


class _Runner:
    def __init__(
        self,
        config: FinOpsConfig,
        sessions: AwsSessions,
        budget: CallBudget,
        clock: Callable[[], datetime],
    ) -> None:
        self.config = config
        self.sessions = sessions
        self.budget = budget
        self.clock = clock
        self.prices = PriceBook(config.waste.prices)
        self.result = ScanResult()

    def context(self, account: str, region: str, session: boto3.session.Session) -> ScanContext:
        return ScanContext(
            account_id=account,
            region=region,
            session=session,
            budget=self.budget,
            clock=self.clock,
            waste=self.config.waste,
            protected_tag_key=self.config.remediation.protected_tag_key,
            prices=self.prices,
        )

    def guarded(
        self, name: str, account: str, region: str | None, run: Callable[[], list[Finding]]
    ) -> None:
        try:
            self.result.findings.extend(run())
        except (ClientError, BotoCoreError, BudgetExceededError) as exc:
            self.result.findings.append(
                failure(
                    FindingKind.SCAN_FAILED,
                    f"Falha no scanner {name} ({account}/{region or 'global'})",
                    account,
                    region,
                    _error_text(exc),
                )
            )

    def optimizer_enabled(self, ctx: ScanContext) -> bool:
        try:
            enabled = compute_optimizer_enrolled(ctx)
        except (ClientError, BotoCoreError) as exc:
            self.result.findings.append(
                failure(
                    FindingKind.SCAN_FAILED,
                    f"Falha ao ler o opt-in do Compute Optimizer ({ctx.account_id})",
                    ctx.account_id,
                    None,
                    _error_text(exc),
                )
            )
            return False
        if not enabled:
            self.result.findings.append(
                opt_in_missing(ctx.account_id, "Compute Optimizer", COMPUTE_OPTIMIZER_HOW)
            )
        return enabled

    def scan_account(
        self, account: str, scanners: Sequence[tuple[str, Scanner]], recommendations: bool
    ) -> None:
        """`recommendations` liga o Compute Optimizer nesta conta."""
        try:
            session = self.sessions.reader_session(account)
        except AwsSessionError as exc:
            self.result.findings.append(
                failure(
                    FindingKind.ACCOUNT_UNREACHABLE,
                    f"Conta {account} inacessível",
                    account,
                    None,
                    str(exc),
                )
            )
            return
        optimizer_on: bool | None = None
        for region in self.config.aws.regions:
            ctx = self.context(account, region, session)
            self.result.scanned.append(f"{account}/{region}")
            for name, scanner in scanners:
                self.guarded(name, account, region, partial(scanner, ctx))
            if not recommendations:
                continue
            if optimizer_on is None:
                optimizer_on = self.optimizer_enabled(ctx)
            if optimizer_on:
                self.guarded(
                    "compute_optimizer", account, region, partial(scan_compute_optimizer, ctx)
                )

    def scan_hub(self, accounts: Sequence[str]) -> None:
        caller = self.sessions.caller_account()
        ctx = self.context(caller, HUB_REGION, self.sessions.base)
        try:
            enrolled = hub_enrolled(ctx)
        except (ClientError, BotoCoreError) as exc:
            self.result.findings.append(
                failure(
                    FindingKind.SCAN_FAILED,
                    "Falha ao ler o opt-in do Cost Optimization Hub",
                    caller,
                    HUB_REGION,
                    _error_text(exc),
                )
            )
            return
        if not enrolled:
            self.result.findings.append(opt_in_missing(caller, "Cost Optimization Hub", HUB_HOW))
            return
        self.guarded(
            "cost_optimization_hub",
            caller,
            HUB_REGION,
            partial(scan_optimization_hub, ctx, accounts),
        )


def run_waste_scan(
    config: FinOpsConfig,
    sessions: AwsSessions,
    budget: CallBudget,
    *,
    clock: Callable[[], datetime],
    accounts: Sequence[str],
    scanners: Sequence[tuple[str, Scanner]] | None = None,
    include_recommendations: bool = True,
    compute_optimizer: bool | None = None,
    hub: bool | None = None,
) -> ScanResult:
    """`compute_optimizer` e `hub` escolhem fontes de recomendação; sem eles, valem
    as duas quando `include_recommendations` (a tool `get_recommendations` usa uma só)."""
    runner = _Runner(config, sessions, budget, clock)
    selected = REGIONAL_SCANNERS if scanners is None else scanners
    use_optimizer = include_recommendations if compute_optimizer is None else compute_optimizer
    use_hub = include_recommendations if hub is None else hub
    for account in accounts:
        runner.scan_account(account, selected, use_optimizer)
    if use_hub:
        runner.scan_hub(accounts)
    return runner.result
