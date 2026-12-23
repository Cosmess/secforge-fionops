"""Base dos scanners de desperdício (SPEC §1.3 e §5.1).

Cada scanner recebe um `ScanContext` (uma conta, uma região, sessão reader) e
devolve `Finding`s. Recursos que não podem ser tocados por um playbook saem
como finding **não acionável**, com o motivo em `blockers`, em vez de sumirem:
o operador ainda vê o desperdício e entende por que não há ação automática.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import boto3
from botocore.config import Config

from secforge_finops.analysis.prices import PriceBook
from secforge_finops.aws.budget import CallBudget
from secforge_finops.aws.session import BOTO_CONFIG
from secforge_finops.config import WasteConfig
from secforge_finops.models import Finding, FindingKind, FindingSource, Money


@dataclass(frozen=True)
class ScanContext:
    account_id: str
    region: str
    session: boto3.session.Session
    budget: CallBudget
    clock: Callable[[], datetime]
    waste: WasteConfig
    protected_tag_key: str
    prices: PriceBook

    def client(self, service: str, *, config: Config = BOTO_CONFIG) -> Any:
        return self.session.client(service, region_name=self.region, config=config)  # type: ignore[call-overload]


def finding_id(kind: FindingKind, *parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"{kind.value}-{digest}"


PRICE_ORIGIN = "preço de referência us-east-1 ou waste.prices (ADR-0009)"


def usd(amount: Decimal | None) -> Money | None:
    return None if amount is None else Money(amount=amount, currency="USD")


def make_finding(
    ctx: ScanContext,
    *,
    kind: FindingKind,
    title: str,
    resource_id: str,
    resource_arn: str | None,
    savings: Decimal | None,
    blockers: Iterable[str] = (),
    details: Mapping[str, str] | None = None,
    playbook: bool = True,
    source: FindingSource = "scanner",
) -> Finding:
    """`playbook=False` marca desperdício sem ação automática na v1 (NAT, ELB, rightsizing)."""
    blocker_list = tuple(dict.fromkeys(blockers))
    detail_map = dict(details or {})
    if source == "scanner" and savings is not None:
        detail_map.setdefault("origem_da_estimativa", PRICE_ORIGIN)
    return Finding(
        id=finding_id(kind, ctx.account_id, ctx.region, resource_id),
        kind=kind,
        title=title[:300],
        actionable=playbook and not blocker_list and resource_arn is not None,
        account_id=ctx.account_id,
        region=ctx.region,
        resource_arn=resource_arn,
        resource_id=resource_id,
        source=source,
        estimated_monthly_savings=usd(savings),
        blockers=blocker_list,
        details=detail_map,
    )


def ec2_arn(ctx: ScanContext, resource_type: str, resource_id: str) -> str:
    return f"arn:aws:ec2:{ctx.region}:{ctx.account_id}:{resource_type}/{resource_id}"


def paginate(client: Any, operation: str, result_key: str, **params: Any) -> list[Any]:
    items: list[Any] = []
    for page in client.get_paginator(operation).paginate(**params):
        items.extend(page.get(result_key, []))
    return items
