"""Modelos de domínio (SPEC §4, §5 e §10).

Regras que valem para todos:

- dinheiro é `Decimal` com moeda explícita; `float` é recusado na entrada;
- datas e horas são timezone-aware;
- modelos são imutáveis e recusam campos desconhecidos.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import IntEnum, StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
AccountId = Annotated[str, StringConstraints(pattern=r"^\d{12}$")]
Region = Annotated[str, StringConstraints(pattern=r"^[a-z]{2}(-[a-z]+)+-\d$")]
Arn = Annotated[str, StringConstraints(pattern=r"^arn:aws[a-zA-Z-]*:[a-z0-9-]+:", max_length=2048)]
Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")]

PLAYBOOK_IDS: frozenset[str] = frozenset(
    {"ebs_snapshot_and_delete", "eip_release", "ec2_stop", "snapshot_delete"}
)
"""Allowlist de playbooks (SPEC §5, regra 3). Nada fora daqui vira `ActionPlan`."""


class ExitCode(IntEnum):
    """Códigos de saída da CLI (SPEC §9). O 2 é o erro de uso do Typer/Click."""

    OK = 0
    ERROR = 1
    USAGE = 2
    THRESHOLD_EXCEEDED = 3
    PARTIAL = 4


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _reject_float(value: Any) -> Any:
    if isinstance(value, float):
        msg = "valores monetários não aceitam float; use str ou Decimal"
        raise ValueError(msg)
    return value


class Money(_Model):
    """Valor monetário. Somar ou comparar moedas diferentes é erro."""

    amount: Decimal
    currency: CurrencyCode = "USD"

    @field_validator("amount", mode="before")
    @classmethod
    def _no_float(cls, value: Any) -> Any:
        return _reject_float(value)

    @classmethod
    def zero(cls, currency: str = "USD") -> Money:
        return cls(amount=Decimal(0), currency=currency)

    def _same_currency(self, other: Money) -> None:
        if self.currency != other.currency:
            msg = f"moedas diferentes: {self.currency} e {other.currency}"
            raise ValueError(msg)

    def __add__(self, other: Money) -> Money:
        self._same_currency(other)
        return Money(amount=self.amount + other.amount, currency=self.currency)

    def __sub__(self, other: Money) -> Money:
        self._same_currency(other)
        return Money(amount=self.amount - other.amount, currency=self.currency)

    def __lt__(self, other: Money) -> bool:
        self._same_currency(other)
        return self.amount < other.amount


class Period(_Model):
    """Intervalo de datas com `end` exclusivo, como no `GetCostAndUsage`."""

    start: date
    end: date

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end <= self.start:
            msg = "end é exclusivo e precisa ser posterior a start"
            raise ValueError(msg)
        return self

    @property
    def days(self) -> int:
        return (self.end - self.start).days


class CostRecord(_Model):
    """Uma linha de custo já normalizada, vinda da Cost Explorer."""

    period: Period
    amount: Money
    service: str | None = None
    account_id: AccountId | None = None
    region: str | None = None
    tags: dict[str, str] = Field(default_factory=dict)
    record_type: str | None = None
    usage_type: str | None = None
    estimated: bool = False
    """A AWS marca valores do período corrente como estimados; podem mudar."""


class Contributor(_Model):
    """Parte de uma anomalia já calculada: serviço, tipo de uso, região ou conta."""

    id: Identifier
    label: str = Field(min_length=1, max_length=300)
    dimension: Literal["service", "usage_type", "region", "account", "combined"]
    impact: Money | None = None
    share_pct: Decimal | None = None

    @field_validator("share_pct", mode="before")
    @classmethod
    def _no_float(cls, value: Any) -> Any:
        return _reject_float(value)


class Anomaly(_Model):
    """Desvio de gasto, da AWS ou da baseline própria."""

    id: Identifier
    source: Literal["aws", "baseline"]
    period: Period
    expected: Money
    actual: Money
    impact: Money
    impact_pct: Decimal | None
    service: str | None = None
    account_id: AccountId | None = None
    region: str | None = None
    contributors: tuple[Contributor, ...] = ()
    notes: tuple[str, ...] = ()

    @field_validator("impact_pct", mode="before")
    @classmethod
    def _no_float(cls, value: Any) -> Any:
        return _reject_float(value)


class TrailEvent(_Model):
    """Evento de escrita do CloudTrail. Todo texto aqui é dado não confiável (SPEC §5.4)."""

    id: Identifier
    name: str = Field(min_length=1, max_length=128)
    source: str = Field(max_length=128)
    time: AwareDatetime
    account_id: AccountId | None = None
    region: str | None = None
    username: str | None = Field(default=None, max_length=256)
    resources: tuple[str, ...] = ()


Confidence = Literal["baixa", "media", "alta"]


class AnomalyExplanation(_Model):
    """Explicação do agente analyst, já validada e com os placeholders preenchidos."""

    anomaly_id: Identifier
    text: str = Field(min_length=1, max_length=2000)
    evidence: tuple[Identifier, ...]
    confidence: Confidence
    suggested_owner_tag: str | None = Field(default=None, max_length=256)
    model: str


class FindingKind(StrEnum):
    EBS_UNATTACHED = "ebs_unattached"
    SNAPSHOT_OLD = "snapshot_old"
    EIP_UNASSOCIATED = "eip_unassociated"
    EC2_IDLE = "ec2_idle"
    NAT_IDLE = "nat_idle"
    ELB_NO_TARGETS = "elb_no_targets"
    RIGHTSIZING = "rightsizing"
    SAVINGS_PLANS = "savings_plans"
    HUB_RECOMMENDATION = "hub_recommendation"
    OPT_IN_MISSING = "opt_in_missing"
    ACCOUNT_UNREACHABLE = "account_unreachable"
    SCAN_FAILED = "scan_failed"


FindingSource = Literal["scanner", "compute_optimizer", "cost_optimization_hub", "system"]


class Finding(_Model):
    """Achado de desperdício ou recomendação.

    `actionable=False` cobre achados informativos (opt-in ausente, conta sem role)
    e recursos bloqueados por precondição (SPEC §5.1), listados em `blockers`.
    """

    id: Identifier
    kind: FindingKind
    title: str = Field(min_length=1, max_length=300)
    actionable: bool
    account_id: AccountId | None = None
    region: str | None = None
    resource_arn: Arn | None = None
    resource_id: str | None = None
    source: FindingSource = "scanner"
    estimated_monthly_savings: Money | None = None
    blockers: tuple[str, ...] = ()
    details: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _actionable_needs_resource(self) -> Self:
        if self.actionable and (self.resource_arn is None or self.blockers):
            msg = "finding acionável precisa de resource_arn e não pode ter blockers"
            raise ValueError(msg)
        return self


class ActionPlan(_Model):
    """Proposta de ação sobre um único recurso, pendente de aprovação."""

    id: Identifier
    playbook_id: str
    finding_id: Identifier
    account_id: AccountId
    region: Region
    resource_arn: Arn
    params: dict[str, str] = Field(default_factory=dict)
    created_at: AwareDatetime

    @field_validator("playbook_id")
    @classmethod
    def _allowlisted(cls, value: str) -> str:
        if value not in PLAYBOOK_IDS:
            msg = f"playbook fora da allowlist: {value!r}"
            raise ValueError(msg)
        return value

    def canonical_json(self) -> str:
        """JSON canônico (chaves ordenadas, sem espaços, UTC) usado no hash."""
        data = self.model_dump(mode="json")
        data["created_at"] = self.created_at.astimezone(UTC).isoformat()
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    def plan_hash(self) -> str:
        """SHA-256 do JSON canônico (SPEC §5, regra 5)."""
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


class Approval(_Model):
    """Aprovação de um plano, presa ao hash dele e com prazo."""

    plan_id: Identifier
    plan_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    approver: str = Field(min_length=1, max_length=200)
    channel: Literal["cli", "slack"]
    approved_at: AwareDatetime
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def _expiry_after_approval(self) -> Self:
        if self.expires_at <= self.approved_at:
            msg = "expires_at precisa ser posterior a approved_at"
            raise ValueError(msg)
        return self

    @classmethod
    def for_plan(
        cls,
        plan: ActionPlan,
        *,
        approver: str,
        channel: Literal["cli", "slack"],
        approved_at: datetime,
        ttl: timedelta,
    ) -> Approval:
        return cls(
            plan_id=plan.id,
            plan_hash=plan.plan_hash(),
            approver=approver,
            channel=channel,
            approved_at=approved_at,
            expires_at=approved_at + ttl,
        )

    def is_valid_for(self, plan: ActionPlan, *, now: datetime) -> bool:
        """Vale só para o mesmo plano, com o mesmo hash, dentro do prazo."""
        if now.tzinfo is None:
            msg = "now precisa ser timezone-aware"
            raise ValueError(msg)
        return (
            self.plan_id == plan.id
            and self.plan_hash == plan.plan_hash()
            and self.approved_at <= now < self.expires_at
        )


PLAYBOOK_FOR_KIND: dict[FindingKind, str] = {
    FindingKind.EBS_UNATTACHED: "ebs_snapshot_and_delete",
    FindingKind.EIP_UNASSOCIATED: "eip_release",
    FindingKind.EC2_IDLE: "ec2_stop",
    FindingKind.SNAPSHOT_OLD: "snapshot_delete",
}
"""Que playbook trata cada tipo de achado. Tipos fora daqui nunca viram plano."""


class PlanStatus(StrEnum):
    PENDING = "pendente"
    APPROVED = "aprovado"
    REJECTED = "recusado"
    EXECUTED = "executado"
    FAILED = "falhou"
    EXPIRED = "expirado"
    SUPERSEDED = "substituído"


OPEN_STATUSES = frozenset({PlanStatus.PENDING, PlanStatus.APPROVED})


class Rejection(_Model):
    by: str = Field(min_length=1, max_length=200)
    channel: Literal["cli", "slack"]
    reason: str = Field(default="", max_length=500)
    at: AwareDatetime


class StepResult(_Model):
    operation: str
    status: Literal["ok", "dry-run-ok", "falhou", "pulado"]
    detail: str = ""
    outputs: dict[str, str] = Field(default_factory=dict)


class Execution(_Model):
    status: Literal["executado", "falhou", "abortado", "dry-run"]
    at: AwareDatetime
    message: str = ""
    steps: tuple[StepResult, ...] = ()


class PlanRecord(_Model):
    """Plano persistido com o achado de origem e o que aconteceu com ele."""

    plan: ActionPlan
    finding: Finding
    status: PlanStatus
    expires_at: AwareDatetime
    approval: Approval | None = None
    rejection: Rejection | None = None
    executions: tuple[Execution, ...] = ()


ResourceKind = Literal["volume", "address", "instance", "snapshot"]


class ResourceState(_Model):
    """Estado atual de um recurso, lido pela role reader. Tags e atributos são dados da AWS."""

    kind: ResourceKind
    resource_id: str
    exists: bool
    tags: dict[str, str] = Field(default_factory=dict)
    attributes: dict[str, str] = Field(default_factory=dict)
