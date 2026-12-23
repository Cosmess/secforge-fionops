"""Listener do Slack em Socket Mode (SPEC §11, F8). Único módulo que importa o Bolt.

Socket Mode abre uma conexão de saída com o token de app (`xapp-`, escopo
`connections:write`): não há URL pública. Cada clique vira uma chamada ao
`ActionHandler` (sem rede, em `remediation/slack_approval.py`); a resposta substitui
a mensagem (decisão tomada) ou vai só para quem clicou (recusa).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_bolt.error import BoltError
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from secforge_finops.notifiers.base import NotifyError
from secforge_finops.notifiers.slack_plans import ACTION_APPROVE, ACTION_REJECT, Reply

ActionHandler = Callable[[str, str, str], Reply]


def _on_click(handler: ActionHandler) -> Callable[..., None]:
    def listener(ack: Callable[[], None], body: dict[str, Any], respond: Any) -> None:
        ack()  # o Slack espera o ack em até 3 s
        actions = body.get("actions") or [{}]
        action = actions[0]
        user_id = str((body.get("user") or {}).get("id", ""))
        reply = handler(str(action.get("action_id", "")), str(action.get("value", "")), user_id)
        if reply.replace:
            respond(replace_original=True, text=reply.text, blocks=reply.blocks)
        else:
            respond(response_type="ephemeral", replace_original=False, text=reply.text)

    return listener


def build_app(
    *,
    bot_token: str,
    handler: ActionHandler,
    client: WebClient | None = None,
    token_verification_enabled: bool = True,
    process_before_response: bool = False,
) -> App:
    """App com os dois botões. `process_before_response` roda o clique na mesma thread
    (usado nos testes; em produção o Bolt responde o ack e trata o clique numa thread)."""
    try:
        app = App(
            token=bot_token,
            client=client,
            token_verification_enabled=token_verification_enabled,
            process_before_response=process_before_response,
            logger=logging.getLogger("secforge_finops.slack"),
        )
    except (BoltError, SlackApiError) as exc:
        # Sem a mensagem original: pode repetir parte da resposta da API.
        msg = f"o Slack recusou o bot token ({type(exc).__name__}); confira o xoxb- do app"
        raise NotifyError(msg) from None
    listener = _on_click(handler)
    app.action(ACTION_APPROVE)(listener)
    app.action(ACTION_REJECT)(listener)
    return app


def run(app: App, app_token: str) -> None:
    """Bloqueia até Ctrl+C. Reconecta sozinho se a conexão cair."""
    SocketModeHandler(app, app_token).start()  # type: ignore[no-untyped-call]
