"""Contrato dos canais e entrega isolada (SPEC §11).

A falha de um canal não derruba os outros: vira um `Delivery` com `ok=False`, e a
CLI sai com 4. Mensagens de erro nunca carregam token, URL de webhook nem senha.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from secforge_finops.notifiers.digest import Digest


class NotifyError(Exception):
    """Falha de envio com mensagem segura para log (sem segredos)."""


class Notifier(Protocol):
    name: str

    def send(self, digest: Digest) -> None: ...


@dataclass(frozen=True)
class Delivery:
    channel: str
    ok: bool
    message: str = ""


def deliver(digest: Digest, notifiers: Iterable[Notifier]) -> list[Delivery]:
    """Envia para cada canal; um erro inesperado também fica restrito ao canal."""
    results: list[Delivery] = []
    for notifier in notifiers:
        try:
            notifier.send(digest)
        except NotifyError as exc:
            results.append(Delivery(notifier.name, ok=False, message=str(exc)))
        except Exception as exc:  # isolamento exigido pela SPEC §11
            # Só o tipo: a mensagem de uma exceção desconhecida pode conter URL ou token.
            results.append(
                Delivery(notifier.name, ok=False, message=f"erro inesperado ({type(exc).__name__})")
            )
        else:
            results.append(Delivery(notifier.name, ok=True))
    return results
