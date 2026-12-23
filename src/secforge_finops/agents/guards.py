"""Guard de planos (SPEC §5, regra 3): plano só de achado do inventário, pela allowlist.

Puro. Roda no planner, ao gerar o plano, e no executor, antes de assumir a role
executor. Cada divergência vira uma mensagem; lista vazia quer dizer plano coerente.
"""

from __future__ import annotations

from collections.abc import Collection

from secforge_finops.models import PLAYBOOK_FOR_KIND, PLAYBOOK_IDS, ActionPlan, Finding


def check_plan(
    plan: ActionPlan, finding: Finding | None, *, enabled_playbooks: Collection[str]
) -> list[str]:
    if finding is None:
        return [f"o achado {plan.finding_id} não está no inventário coletado"]
    problems: list[str] = []
    if plan.finding_id != finding.id:
        problems.append("o plano aponta para outro achado")
    if not finding.actionable:
        problems.append("o achado não é acionável")
    if plan.playbook_id not in PLAYBOOK_IDS:
        problems.append(f"playbook fora da allowlist: {plan.playbook_id}")
    if PLAYBOOK_FOR_KIND.get(finding.kind) != plan.playbook_id:
        problems.append(f"o playbook {plan.playbook_id} não trata achados {finding.kind.value}")
    if plan.playbook_id not in enabled_playbooks:
        problems.append(f"o playbook {plan.playbook_id} não está em remediation.enabled_playbooks")
    if plan.resource_arn != finding.resource_arn:
        problems.append("o ARN do plano não é o do achado no inventário")
    if plan.account_id != finding.account_id or plan.region != finding.region:
        problems.append("conta ou região do plano diferem das do achado")
    if not finding.resource_id or plan.params.get("resource_id") != finding.resource_id:
        problems.append("o recurso do plano não é o do achado")
    return problems
