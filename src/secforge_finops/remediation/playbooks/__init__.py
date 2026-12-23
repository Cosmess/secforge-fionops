"""Allowlist de playbooks (SPEC §5, regra 3): um módulo por ação, nada fora daqui.

Puros: decidem com o estado lido pela reader e descrevem as chamadas; quem chama a
AWS é só `remediation/executor.py`.
"""

from __future__ import annotations

from secforge_finops.models import PLAYBOOK_FOR_KIND, PLAYBOOK_IDS
from secforge_finops.remediation.playbooks.base import Playbook, Settings, Step
from secforge_finops.remediation.playbooks.ebs_snapshot_and_delete import EbsSnapshotAndDelete
from secforge_finops.remediation.playbooks.ec2_stop import Ec2Stop
from secforge_finops.remediation.playbooks.eip_release import EipRelease
from secforge_finops.remediation.playbooks.snapshot_delete import SnapshotDelete

PLAYBOOKS: dict[str, Playbook] = {
    playbook.id: playbook
    for playbook in (EbsSnapshotAndDelete(), EipRelease(), Ec2Stop(), SnapshotDelete())
}

if set(PLAYBOOKS) != PLAYBOOK_IDS or any(
    PLAYBOOKS[playbook_id].finding_kind != kind for kind, playbook_id in PLAYBOOK_FOR_KIND.items()
):  # pragma: no cover - erro de programação, pego no import
    msg = "PLAYBOOKS, PLAYBOOK_IDS e PLAYBOOK_FOR_KIND divergem"
    raise RuntimeError(msg)

__all__ = ["PLAYBOOKS", "Playbook", "Settings", "Step"]
