"""Instalador do modo Claude Code a partir do pacote instalado (SPEC §13.1, ADR-0015).

O wheel leva `install-claude.sh`, `claude/` e `skills/finops-aws/` em
`secforge_finops/_claude/`, no mesmo layout do repositório; rodando do código-fonte,
os arquivos vêm da raiz do clone. O script continua sendo a única implementação do
instalador: este módulo só o localiza e o executa, repassando as opções.

Único módulo do pacote que abre subprocesso (teste de arquitetura).
"""

from __future__ import annotations

import shutil

# Só o instalador empacotado, com lista de argumentos e sem shell.
import subprocess  # nosec B404
from collections.abc import Sequence
from pathlib import Path

SCRIPT = "install-claude.sh"
_PACKAGED = Path(__file__).resolve().parent / "_claude"
_SOURCE = Path(__file__).resolve().parents[2]


class ClaudeModeError(Exception):
    """Instalador ausente ou sem `bash`; mensagem acionável."""


def assets_dir() -> Path:
    """Diretório com `install-claude.sh`, `claude/` e `skills/` (pacote ou clone)."""
    for candidate in (_PACKAGED, _SOURCE):
        if (candidate / SCRIPT).is_file() and (candidate / "claude" / "hooks").is_dir():
            return candidate
    msg = (
        "os arquivos do modo Claude Code não vieram com esta instalação; reinstale com "
        "`uv tool install --force secforge-finops` ou rode `./install-claude.sh` no clone"
    )
    raise ClaudeModeError(msg)


def run_installer(args: Sequence[str]) -> int:
    """Roda o instalador empacotado com `args`; devolve o código de saída dele."""
    bash = shutil.which("bash")
    if bash is None:
        raise ClaudeModeError("o instalador precisa do `bash` no PATH (macOS ou Linux)")
    script = assets_dir() / SCRIPT
    completed = subprocess.run([bash, str(script), *args], check=False)  # noqa: S603 # nosec B603
    return completed.returncode
