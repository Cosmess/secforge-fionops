"""Contrato dos playbooks (SPEC §5, regras 3, 7, 8 e 9, e §5.1). Puro: nada de AWS aqui.

Um playbook diz, para um tipo de recurso:

- `preconditions(state)`: o que impede a ação, olhando o estado lido pela reader;
- `steps(plan)`: as chamadas da EC2, em ordem, como dados (o executor as roda);
- `session_policy(plan)`: a policy de sessão que restringe a role executor às ações
  e ao ARN do plano;
- `fingerprint(state)`: um resumo do estado; se mudar entre o plano e a execução,
  o executor aborta.

Toda ação marca o recurso com `finops:action=<plan-id>`. Nenhum passo grava outra
chave de tag (a política do executor nega, e um teste confere).
"""

from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

from secforge_finops.analysis.blockers import protection_blockers
from secforge_finops.models import ActionPlan, FindingKind, ResourceKind, ResourceState

ACTION_TAG = "finops:action"
SOURCE_VOLUME_TAG = "finops:source-volume"
ALLOWED_TAG_KEYS = frozenset({ACTION_TAG, SOURCE_VOLUME_TAG})


@dataclass(frozen=True)
class Settings:
    protected_tag_key: str
    now: datetime
    ebs_unattached_min_days: int
    snapshot_max_age_days: int


@dataclass(frozen=True)
class Step:
    """Uma chamada do cliente EC2 (`operation` é o nome do método no boto3).

    Valores `"{nome}"` em `params` são trocados pelo que um passo anterior capturou
    em `capture` (nome → chave da resposta). `wait` roda um waiter com a role reader.
    """

    description: str
    operation: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    dry_run: bool = True
    capture: dict[str, str] = field(default_factory=dict)
    wait: str = ""


class Playbook(ABC):
    id: ClassVar[str]
    finding_kind: ClassVar[FindingKind]
    resource_kind: ClassVar[ResourceKind]
    title: ClassVar[str]
    reversibility: ClassVar[str]
    actions: ClassVar[tuple[str, ...]]
    fingerprint_attributes: ClassVar[tuple[str, ...]]

    def preconditions(self, state: ResourceState, settings: Settings) -> list[str]:
        if not state.exists:
            return ["o recurso não existe mais"]
        blockers = protection_blockers(state.tags, settings.protected_tag_key)
        return blockers + self.specific_preconditions(state, settings)

    @abstractmethod
    def specific_preconditions(self, state: ResourceState, settings: Settings) -> list[str]: ...

    @abstractmethod
    def steps(self, plan: ActionPlan) -> list[Step]: ...

    @abstractmethod
    def resource_arns(self, plan: ActionPlan) -> dict[str, list[str]]:
        """Ação IAM → ARNs que ela pode tocar nesta sessão."""

    def session_policy(self, plan: ActionPlan) -> dict[str, Any]:
        return {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": f"Plano{index}",
                    "Effect": "Allow",
                    "Action": [action],
                    "Resource": arns,
                }
                for index, (action, arns) in enumerate(sorted(self.resource_arns(plan).items()))
            ],
        }

    def fingerprint(self, state: ResourceState) -> str:
        data = {
            "tags": dict(sorted(state.tags.items())),
            "attributes": {
                key: state.attributes.get(key, "") for key in self.fingerprint_attributes
            },
        }
        raw = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def action_tag(plan: ActionPlan) -> list[dict[str, str]]:
    return [{"Key": ACTION_TAG, "Value": plan.id}]


def partition(arn: str) -> str:
    return arn.split(":", 2)[1]


def ec2_resource_arn(plan: ActionPlan, resource_type: str, resource_id: str) -> str:
    prefix = f"arn:{partition(plan.resource_arn)}:ec2:{plan.region}:{plan.account_id}"
    return f"{prefix}:{resource_type}/{resource_id}"


def snapshot_arn(plan: ActionPlan, snapshot_id: str = "*") -> str:
    """ARN de snapshot EBS não leva o ID da conta."""
    return f"arn:{partition(plan.resource_arn)}:ec2:{plan.region}::snapshot/{snapshot_id}"


def days_since(value: str, now: datetime) -> int | None:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return (now - moment).days
