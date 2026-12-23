"""Envio por canal com transportes falsos: nenhum teste abre conexão de rede."""

from __future__ import annotations

import io
import json
import smtplib
import ssl
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any
from urllib.error import URLError

import pytest

from secforge_finops.config import NotificationsConfig
from secforge_finops.notifiers import email as email_module
from secforge_finops.notifiers.base import Delivery, NotifyError, deliver
from secforge_finops.notifiers.channels import build_channels
from secforge_finops.notifiers.digest import Digest, run_digest
from secforge_finops.notifiers.email import EmailNotifier
from secforge_finops.notifiers.http import HttpResponse, _NoRedirect, https_post
from secforge_finops.notifiers.slack import API_URL, SlackNotifier
from secforge_finops.notifiers.teams import TeamsNotifier
from tests.unit.notifiers import samples

TEAMS_URL = "https://prod-01.westus.logic.azure.com/workflows/abc/triggers/manual?sig=SEGREDO"


def digest() -> Digest:
    return run_digest(samples.run_report(), max_items=5)


@dataclass
class FakeTransport:
    responses: list[HttpResponse] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __call__(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> HttpResponse:
        self.calls.append(
            {"url": url, "body": json.loads(body), "headers": dict(headers), "timeout": timeout}
        )
        return self.responses.pop(0)


def response(status: int, body: object = b"", **headers: str) -> HttpResponse:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return HttpResponse(status=status, body=raw, headers=headers)


def slack(transport: FakeTransport) -> SlackNotifier:
    return SlackNotifier(token="xoxb-SEGREDO", channel="#finops", timeout=5, transport=transport)


def test_slack_posts_with_bearer_token() -> None:
    transport = FakeTransport([response(200, {"ok": True})])
    slack(transport).send(digest())
    call = transport.calls[0]
    assert call["url"] == API_URL
    assert call["headers"]["Authorization"] == "Bearer xoxb-SEGREDO"
    assert call["body"]["channel"] == "#finops"
    assert call["body"]["unfurl_links"] is False
    assert call["timeout"] == 5


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (response(200, {"ok": False, "error": "not_in_channel"}), "not_in_channel (convide o bot"),
        (response(200, {"ok": False, "error": "<b>injeção</b>"}), "erro desconhecido"),
        (response(200, b"<html>"), "não é JSON"),
        (response(429, b"", **{"Retry-After": "30"}), "HTTP 429, tente após 30 s"),
        (response(500, b""), "HTTP 500"),
    ],
)
def test_slack_errors_are_readable_and_never_carry_the_token(
    reply: HttpResponse, expected: str
) -> None:
    with pytest.raises(NotifyError) as error:
        slack(FakeTransport([reply])).send(digest())
    assert expected in str(error.value)
    assert "SEGREDO" not in str(error.value)


def test_teams_accepts_202_and_rejects_errors_without_leaking_url() -> None:
    transport = FakeTransport([response(202), response(400)])
    notifier = TeamsNotifier(webhook_url=TEAMS_URL, timeout=5, transport=transport)
    notifier.send(digest())
    assert transport.calls[0]["body"]["type"] == "message"
    with pytest.raises(NotifyError) as error:
        notifier.send(digest())
    assert str(error.value) == "webhook do Teams respondeu HTTP 400"


def test_teams_refuses_plain_http() -> None:
    with pytest.raises(NotifyError, match="https://"):
        TeamsNotifier(webhook_url="http://example.com/hook", timeout=5)


def test_https_post_refuses_other_schemes_before_any_io() -> None:
    for url in ("http://slack.com/api", "file:///etc/passwd", "ftp://x/y", "https:///sem-host"):
        with pytest.raises(NotifyError, match="https://"):
            https_post(url, b"{}", {}, 1)


def test_https_post_network_error_hides_url(monkeypatch: pytest.MonkeyPatch) -> None:
    class Opener:
        def open(self, *_args: Any, **_kwargs: Any) -> Any:
            raise URLError(OSError(f"cannot reach {TEAMS_URL}"))

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_a: Opener())
    with pytest.raises(NotifyError) as error:
        https_post(TEAMS_URL, b"{}", {}, 1)
    assert str(error.value) == "falha de rede (OSError)"
    assert error.value.__cause__ is None
    assert error.value.__suppress_context__


def test_https_post_does_not_follow_redirects() -> None:
    handler = _NoRedirect()
    handler.redirect_request()  # não monta nova requisição
    assert isinstance(handler, urllib.request.HTTPRedirectHandler)


@dataclass
class FakeSmtp:
    sent: list[EmailMessage] = field(default_factory=list)
    logins: list[tuple[str, str]] = field(default_factory=list)
    closed: bool = False
    fail: Exception | None = None

    def login(self, user: str, password: str) -> None:
        self.logins.append((user, password))

    def send_message(self, msg: EmailMessage) -> None:
        if self.fail is not None:
            raise self.fail
        self.sent.append(msg)

    def quit(self) -> None:
        self.closed = True


def email_notifier(client: FakeSmtp, **extra: Any) -> tuple[EmailNotifier, list[tuple[Any, ...]]]:
    opened: list[tuple[Any, ...]] = []

    def factory(host: str, port: int, timeout: float, security: str) -> FakeSmtp:
        opened.append((host, port, timeout, security))
        return client

    args: dict[str, Any] = {
        "host": "smtp.example.com",
        "port": 587,
        "security": "starttls",
        "sender": "finops@example.com",
        "recipients": ("time@example.com",),
        "subject_prefix": "[FinOps]",
        "timeout": 10,
        "factory": factory,
    }
    args.update(extra)
    return EmailNotifier(**args), opened


def test_email_logs_in_and_sends_then_quits() -> None:
    client = FakeSmtp()
    notifier, opened = email_notifier(client, username="user", password="SEGREDO")
    notifier.send(digest())
    assert opened == [("smtp.example.com", 587, 10, "starttls")]
    assert client.logins == [("user", "SEGREDO")]
    assert client.sent[0]["To"] == "time@example.com"
    assert client.closed


def test_email_without_username_skips_login() -> None:
    client = FakeSmtp()
    notifier, _ = email_notifier(client)
    notifier.send(digest())
    assert client.logins == []


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (smtplib.SMTPAuthenticationError(535, b"bad SEGREDO"), "recusou o login (código 535)"),
        (smtplib.SMTPRecipientsRefused({}), "falha no envio por SMTP (SMTPRecipientsRefused)"),
        (smtplib.SMTPDataError(554, b"rejected"), "recusou o envio (código 554)"),
        (smtplib.SMTPNotSupportedError(), "não oferece STARTTLS"),
        (TimeoutError(), "falha no envio por SMTP (TimeoutError)"),
    ],
)
def test_email_errors_are_safe(failure: Exception, expected: str) -> None:
    client = FakeSmtp(fail=failure)
    notifier, _ = email_notifier(client, username="u", password="SEGREDO")
    with pytest.raises(NotifyError) as error:
        notifier.send(digest())
    assert expected in str(error.value)
    assert "SEGREDO" not in str(error.value)
    assert client.closed


def test_connect_requires_starttls(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []

    class Plain:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            events.append(f"connect {host}:{port}")

        def starttls(self, context: ssl.SSLContext) -> None:
            assert context.verify_mode == ssl.CERT_REQUIRED
            assert context.check_hostname
            raise smtplib.SMTPNotSupportedError

        def close(self) -> None:
            events.append("close")

    monkeypatch.setattr(smtplib, "SMTP", Plain)
    with pytest.raises(smtplib.SMTPNotSupportedError):
        email_module.connect("smtp.example.com", 587, 5, "starttls")
    assert events == ["connect smtp.example.com:587", "close"]


def test_connect_ssl_uses_verified_context(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class Secure:
        def __init__(self, host: str, port: int, *, timeout: float, context: ssl.SSLContext):
            seen.update(host=host, port=port, verify=context.verify_mode)

    monkeypatch.setattr(smtplib, "SMTP_SSL", Secure)
    email_module.connect("smtp.example.com", 465, 5, "ssl")
    assert seen == {"host": "smtp.example.com", "port": 465, "verify": ssl.CERT_REQUIRED}


class Broken:
    name = "teams"

    def send(self, digest: Digest) -> None:
        raise RuntimeError(f"falhou em {TEAMS_URL}")


class Ok:
    name = "slack"

    def __init__(self) -> None:
        self.sent = 0

    def send(self, digest: Digest) -> None:
        self.sent += 1


def test_one_failing_channel_does_not_stop_the_others() -> None:
    ok = Ok()
    results = deliver(digest(), [Broken(), ok])
    assert ok.sent == 1
    assert results == [
        Delivery("teams", ok=False, message="erro inesperado (RuntimeError)"),
        Delivery("slack", ok=True),
    ]


def config(**sections: Any) -> NotificationsConfig:
    return NotificationsConfig.model_validate(sections)


def test_enabled_channel_without_secret_is_unavailable_not_fatal() -> None:
    channels = build_channels(
        config(
            slack={"enabled": True},
            teams={"enabled": True},
            email={"enabled": True, "to": ["a@example.com"], "from": "f@example.com"},
        ),
        {"TEAMS_WEBHOOK_URL": TEAMS_URL},
    )
    assert [n.name for n in channels.notifiers] == ["teams"]
    assert channels.unavailable == [
        Delivery("slack", ok=False, message="variável de ambiente SLACK_BOT_TOKEN não definida"),
        Delivery("email", ok=False, message="variável de ambiente SMTP_HOST não definida"),
    ]
    assert channels.external == ["teams", "slack", "email"]


def test_email_with_username_requires_password() -> None:
    channels = build_channels(
        config(email={"enabled": True, "to": ["a@example.com"], "from": "f@example.com"}),
        {"SMTP_HOST": "smtp.example.com", "SMTP_USERNAME": "user"},
    )
    assert channels.unavailable[0].message == "variável de ambiente SMTP_PASSWORD não definida"


def test_console_only_with_stream_and_when_enabled() -> None:
    assert build_channels(config(), {}).notifiers == []
    assert [n.name for n in build_channels(config(), {}, console=io.StringIO()).notifiers] == [
        "console"
    ]
    disabled = config(console={"enabled": False})
    assert build_channels(disabled, {}, console=io.StringIO()).notifiers == []
