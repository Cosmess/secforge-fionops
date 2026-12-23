"""Microsoft Teams: Adaptive Card no webhook do Workflows (SPEC §11, só informativo).

O fluxo "Post to a channel when a webhook request is received" recebe uma
mensagem com o card em `attachments`. O card é montado como dicionário e
serializado com `json.dumps`, nunca por template de texto, para que nenhum nome
vindo da AWS consiga fechar uma string e injetar campos no JSON.

O `TextBlock` interpreta um subconjunto de Markdown (negrito, itálico, listas e
links). `escape` põe barra invertida só nos marcadores que formam negrito,
itálico, código e `[texto](url)`; um nome de recurso não vira link nem formatação.
URL solta pode ser transformada em link pelo próprio Teams (risco residual no
modelo de ameaças).
"""

from __future__ import annotations

import json
from typing import Any

from secforge_finops.notifiers.base import NotifyError
from secforge_finops.notifiers.digest import SUMMARY_NOTE, Digest, Section
from secforge_finops.notifiers.http import Transport, check_https, https_post

CARD_VERSION = "1.4"
_MARKDOWN = str.maketrans({char: f"\\{char}" for char in "\\*_~`[]"})


def escape(text: str) -> str:
    return text.translate(_MARKDOWN)


def _text(text: str, **extra: Any) -> dict[str, Any]:
    return {"type": "TextBlock", "text": text, "wrap": True, **extra}


def _section(section: Section) -> list[dict[str, Any]]:
    body: list[dict[str, Any]] = [
        _text(
            escape(section.title), weight="Bolder", size="Medium", separator=True, spacing="Medium"
        )
    ]
    if section.facts:
        body.append(
            {
                "type": "FactSet",
                "facts": [
                    {"title": escape(fact.label), "value": escape(fact.value)}
                    for fact in section.facts
                ],
            }
        )
    for item in section.items:
        body.append(_text(f"• {escape(item.text)}", spacing="Small"))
        if item.detail:
            body.append(_text(escape(item.detail), isSubtle=True, spacing="None", size="Small"))
    if section.more:
        body.append(_text(f"e mais {section.more}", isSubtle=True, spacing="Small"))
    if not section.items and section.empty:
        body.append(_text(escape(section.empty), isSubtle=True))
    return body


def card(digest: Digest) -> dict[str, Any]:
    status = "Atenção" if digest.alert else "Sem alertas"
    if digest.partial:
        status += " · parcial"
    body: list[dict[str, Any]] = [
        _text(escape(digest.title), weight="Bolder", size="Large"),
        _text(
            f"{escape(digest.subtitle)} · {status}",
            isSubtle=True,
            spacing="None",
            color="Attention" if digest.alert else "Default",
        ),
    ]
    if digest.summary:
        body += [
            _text(escape(digest.summary), spacing="Medium"),
            _text(escape(SUMMARY_NOTE), isSubtle=True, size="Small", spacing="None"),
        ]
    for section in digest.sections:
        body += _section(section)
    if digest.notes:
        body.append(_text("Notas", weight="Bolder", separator=True, spacing="Medium"))
        body += [_text(f"• {escape(note)}", size="Small", spacing="None") for note in digest.notes]
    body.append(_text(escape(" ".join(digest.footer)), isSubtle=True, size="Small", separator=True))
    return {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": CARD_VERSION,
        "msteams": {"width": "Full"},
        "body": body,
    }


def payload(digest: Digest) -> dict[str, Any]:
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": card(digest),
            }
        ],
    }


class TeamsNotifier:
    name = "teams"

    def __init__(
        self, *, webhook_url: str, timeout: float, transport: Transport = https_post
    ) -> None:
        check_https(webhook_url)
        self._url = webhook_url
        self._timeout = timeout
        self._transport = transport

    def send(self, digest: Digest) -> None:
        body = json.dumps(payload(digest), ensure_ascii=False).encode("utf-8")
        response = self._transport(
            self._url, body, {"Content-Type": "application/json; charset=utf-8"}, self._timeout
        )
        if response.status == 429:
            msg = "Teams limitou a taxa de envio (HTTP 429)"
            raise NotifyError(msg)
        if not 200 <= response.status < 300:
            msg = f"webhook do Teams respondeu HTTP {response.status}"
            raise NotifyError(msg)
