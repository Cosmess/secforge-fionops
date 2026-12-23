"""Canais habilitados na configuração, com os segredos lidos do ambiente na hora.

Um canal habilitado sem a variável de ambiente que ele precisa não impede os
outros: vira uma entrega com falha, e a CLI sai com 4 (SPEC §11).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TextIO

from secforge_finops.config import NotificationsConfig
from secforge_finops.notifiers.base import Delivery, Notifier, NotifyError
from secforge_finops.notifiers.console import ConsoleNotifier
from secforge_finops.notifiers.email import EmailNotifier, SmtpFactory, connect
from secforge_finops.notifiers.http import Transport, https_post
from secforge_finops.notifiers.slack import SlackNotifier
from secforge_finops.notifiers.teams import TeamsNotifier


@dataclass
class Channels:
    notifiers: list[Notifier] = field(default_factory=list)
    unavailable: list[Delivery] = field(default_factory=list)

    @property
    def external(self) -> list[str]:
        names = [n.name for n in self.notifiers] + [d.channel for d in self.unavailable]
        return [name for name in names if name != "console"]


def _secret(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "").strip()
    if not value:
        msg = f"variável de ambiente {name} não definida"
        raise NotifyError(msg)
    return value


def build_channels(
    config: NotificationsConfig,
    environ: Mapping[str, str],
    *,
    console: TextIO | None = None,
    transport: Transport = https_post,
    smtp_factory: SmtpFactory = connect,
) -> Channels:
    """Monta os canais habilitados. `console` só entra se um stream for passado."""
    channels = Channels()
    if console is not None and config.console.enabled:
        channels.notifiers.append(ConsoleNotifier(console))

    if config.slack.enabled:
        try:
            channels.notifiers.append(
                SlackNotifier(
                    token=_secret(environ, config.slack.bot_token_env),
                    channel=config.slack.channel,
                    timeout=config.slack.timeout_seconds,
                    transport=transport,
                )
            )
        except NotifyError as exc:
            channels.unavailable.append(Delivery("slack", ok=False, message=str(exc)))

    if config.teams.enabled:
        try:
            channels.notifiers.append(
                TeamsNotifier(
                    webhook_url=_secret(environ, config.teams.webhook_url_env),
                    timeout=config.teams.timeout_seconds,
                    transport=transport,
                )
            )
        except NotifyError as exc:
            channels.unavailable.append(Delivery("teams", ok=False, message=str(exc)))

    email = config.email
    if email.enabled:
        try:
            username = environ.get(email.smtp_username_env, "").strip() or None
            channels.notifiers.append(
                EmailNotifier(
                    host=_secret(environ, email.smtp_host_env),
                    port=email.smtp_port,
                    security=email.security,
                    sender=email.from_,
                    recipients=email.to,
                    subject_prefix=email.subject_prefix,
                    timeout=email.timeout_seconds,
                    username=username,
                    password=_secret(environ, email.smtp_password_env) if username else None,
                    factory=smtp_factory,
                )
            )
        except NotifyError as exc:
            channels.unavailable.append(Delivery("email", ok=False, message=str(exc)))
    return channels
