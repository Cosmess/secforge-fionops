"""Regras de bloqueio por tag (SPEC §5, regra 7, e §5.1), puras.

Usadas pelos scanners, para marcar o achado como não acionável, e pelos
playbooks, que as rechecam no planner e no executor.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

# Tags que indicam recurso gerenciado por outro serviço (SPEC §5.1).
MANAGED_TAG_PREFIXES: tuple[tuple[str, str], ...] = (
    ("aws:autoscaling:groupName", "instância de Auto Scaling Group (o stop vira substituição)"),
    ("eks:cluster-name", "nó de cluster EKS"),
    ("aws:eks:cluster-name", "nó de cluster EKS"),
    ("kubernetes.io/cluster/", "nó de cluster Kubernetes"),
    ("AmazonECSManaged", "instância gerenciada pelo ECS"),
    ("elasticbeanstalk:environment-name", "instância do Elastic Beanstalk"),
    ("aws:elasticmapreduce:job-flow-id", "nó de cluster EMR"),
    ("aws:batch:compute-environment", "instância do AWS Batch"),
)


def tags_of(items: Iterable[Mapping[str, Any]] | None) -> dict[str, str]:
    """Converte `[{"Key": k, "Value": v}]` em dict; conteúdo da AWS é dado não confiável."""
    return {str(item.get("Key", "")): str(item.get("Value", "")) for item in items or []}


def protection_blockers(tags: Mapping[str, str], protected_tag_key: str) -> list[str]:
    if tags.get(protected_tag_key, "").strip().lower() == "true":
        return [f"protegido pela tag {protected_tag_key}=true"]
    return []


def managed_blockers(tags: Mapping[str, str]) -> list[str]:
    reasons: list[str] = []
    for key in tags:
        for prefix, reason in MANAGED_TAG_PREFIXES:
            if key.startswith(prefix) and reason not in reasons:
                reasons.append(reason)
    return reasons
