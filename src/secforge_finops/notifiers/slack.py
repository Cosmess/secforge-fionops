"""Slack: mensagem em Block Kit por `chat.postMessage` (SPEC §11, só mensagem na F4).

As mensagens de plano com botões ficam em `slack_plans.py`, e o listener em
Socket Mode em `slack_listener.py` (F8). Aqui basta o bot token (`chat:write`).
Todo texto passa por `escape`: no mrkdwn do Slack, só `&`, `<` e `>` precisam de
escape, e são eles que formam menções (`<!channel>`), links (`<url|texto>`) e
referências a usuário. Um nome de recurso malicioso vira texto literal.
"""

from __future__ import annotations

import json
import re
from typing import Any

from secforge_finops.notifiers.base import NotifyError
from secforge_finops.notifiers.digest import SUMMARY_NOTE, Digest, Section
from secforge_finops.notifiers.http import Transport, https_post

API_URL = "https://slack.com/api/chat.postMessage"
MAX_TEXT = 2900  # limite do Block Kit para texto de seção é 3000
MAX_HEADER = 150
MAX_FIELDS = 10
MAX_BLOCKS = 50
_ERROR_CODE = re.compile(r"^[a-z_]{1,60}$")


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _mrkdwn(text: str) -> dict[str, str]:
    return {"type": "mrkdwn", "text": _cut(text, MAX_TEXT)}


def _section_blocks(section: Section) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = [
        {"type": "section", "text": _mrkdwn(f"*{escape(section.title)}*")}
    ]
    if section.facts:
        blocks.append(
            {
                "type": "section",
                "fields": [
                    _mrkdwn(f"*{escape(fact.label)}*\n{escape(fact.value)}")
                    for fact in section.facts[:MAX_FIELDS]
                ],
            }
        )
    lines = []
    for item in section.items:
        lines.append(f"• {escape(item.text)}")
        if item.detail:
            lines.append(f"    _{escape(item.detail)}_")
    if section.more:
        lines.append(f"_e mais {section.more}_")
    if not section.items and section.empty:
        lines.append(f"_{escape(section.empty)}_")
    if lines:
        blocks.append({"type": "section", "text": _mrkdwn("\n".join(lines))})
    return blocks


def payload(digest: Digest, channel: str) -> dict[str, Any]:
    status = ":warning: atenção" if digest.alert else ":white_check_mark: sem alertas"
    if digest.partial:
        status += " · :hourglass: parcial"
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": _cut(digest.title, MAX_HEADER)},
        },
        {
            "type": "context",
            "elements": [_mrkdwn(f"{escape(digest.subtitle)} · {status}")],
        },
    ]
    if digest.summary:
        blocks += [
            {"type": "section", "text": _mrkdwn(escape(digest.summary))},
            {"type": "context", "elements": [_mrkdwn(f"_{escape(SUMMARY_NOTE)}_")]},
        ]
    for section in digest.sections:
        blocks.append({"type": "divider"})
        blocks += _section_blocks(section)
    if digest.notes:
        notes = "\n".join(f"• {escape(note)}" for note in digest.notes)
        blocks += [{"type": "divider"}, {"type": "section", "text": _mrkdwn(f"*Notas*\n{notes}")}]
    blocks.append(
        {
            "type": "context",
            "elements": [_mrkdwn(escape(" ".join(digest.footer)))],
        }
    )
    if len(blocks) > MAX_BLOCKS:
        blocks = [*blocks[: MAX_BLOCKS - 1], blocks[-1]]
    return {
        "channel": channel,
        "text": _cut(escape(digest.headline), MAX_TEXT),
        "blocks": blocks,
        "unfurl_links": False,
        "unfurl_media": False,
    }


class SlackNotifier:
    name = "slack"

    def __init__(
        self,
        *,
        token: str,
        channel: str,
        timeout: float,
        transport: Transport = https_post,
    ) -> None:
        self._token = token
        self._channel = channel
        self._timeout = timeout
        self._transport = transport

    @property
    def channel(self) -> str:
        return self._channel

    def send(self, digest: Digest) -> None:
        self.post(payload(digest, self._channel))

    def post(self, message: dict[str, Any]) -> None:
        """Envia uma mensagem já montada (Block Kit) por `chat.postMessage`."""
        body = json.dumps(message, ensure_ascii=False).encode("utf-8")
        response = self._transport(
            API_URL,
            body,
            {
                "Content-Type": "application/json; charset=utf-8",
                "Authorization": f"Bearer {self._token}",
            },
            self._timeout,
        )
        if response.status == 429:
            retry = response.headers.get("Retry-After", "?")
            msg = f"Slack limitou a taxa de envio (HTTP 429, tente após {retry[:6]} s)"
            raise NotifyError(msg)
        if response.status != 200:
            msg = f"Slack respondeu HTTP {response.status}"
            raise NotifyError(msg)
        try:
            data = json.loads(response.body)
        except ValueError:
            msg = "Slack devolveu uma resposta que não é JSON"
            raise NotifyError(msg) from None
        if not isinstance(data, dict) or data.get("ok") is not True:
            error = str(data.get("error", "")) if isinstance(data, dict) else ""
            code = error if _ERROR_CODE.match(error) else "erro desconhecido"
            hint = {
                "not_in_channel": " (convide o bot para o canal)",
                "channel_not_found": " (confira notifications.slack.channel)",
                "invalid_auth": " (confira o bot token)",
                "missing_scope": " (o bot precisa do escopo chat:write)",
            }.get(code, "")
            msg = f"Slack recusou a mensagem: {code}{hint}"
            raise NotifyError(msg)
