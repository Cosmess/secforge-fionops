"""E-mail: HTML e texto puro por SMTP sempre cifrado (SPEC §11, ADR-0012).

- `starttls` (porta 587) exige o STARTTLS: servidor sem ele é erro, nunca envio
  aberto. `ssl` (porta 465) abre TLS direto. Os dois verificam o certificado.
- Amazon SES entra pela interface SMTP dele (credenciais SMTP próprias), sem dar
  ao perfil de leitura nenhuma permissão de envio.
- O HTML sai de template `jinja2` com autoescape: nome de recurso vira texto.
- O assunto é uma linha só (o digest já remove quebras de linha).
"""

from __future__ import annotations

import smtplib
import ssl
from collections.abc import Callable, Sequence
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Literal, Protocol

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from secforge_finops.notifiers.base import NotifyError
from secforge_finops.notifiers.digest import SUMMARY_NOTE, Digest

Security = Literal["starttls", "ssl"]

_ENV = Environment(
    loader=PackageLoader("secforge_finops.notifiers", "templates"),
    autoescape=select_autoescape(enabled_extensions=("html",), default=False),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
)


def render_text(digest: Digest) -> str:
    return _ENV.get_template("email.txt").render(digest=digest, summary_note=SUMMARY_NOTE)


def render_html(digest: Digest) -> str:
    return _ENV.get_template("email.html").render(digest=digest, summary_note=SUMMARY_NOTE)


def build_message(
    digest: Digest, *, sender: str, recipients: Sequence[str], subject_prefix: str
) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = f"{subject_prefix} {digest.headline}".strip()
    message["From"] = sender
    message["To"] = ", ".join(recipients)
    message["Date"] = formatdate(digest.generated_at.timestamp(), usegmt=True)
    message["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1])
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(render_text(digest))
    message.add_alternative(render_html(digest), subtype="html")
    return message


class SmtpClient(Protocol):
    def login(self, user: str, password: str) -> object: ...
    def send_message(self, msg: EmailMessage) -> object: ...
    def quit(self) -> object: ...


SmtpFactory = Callable[[str, int, float, Security], SmtpClient]


def connect(host: str, port: int, timeout: float, security: Security) -> SmtpClient:
    context = ssl.create_default_context()
    if security == "ssl":
        return smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
    client = smtplib.SMTP(host, port, timeout=timeout)
    try:
        client.starttls(context=context)
    except BaseException:
        client.close()
        raise
    return client


class EmailNotifier:
    name = "email"

    def __init__(
        self,
        *,
        host: str,
        port: int,
        security: Security,
        sender: str,
        recipients: Sequence[str],
        subject_prefix: str,
        timeout: float,
        username: str | None = None,
        password: str | None = None,
        factory: SmtpFactory = connect,
    ) -> None:
        self._host = host
        self._port = port
        self._security = security
        self._sender = sender
        self._recipients = tuple(recipients)
        self._prefix = subject_prefix
        self._timeout = timeout
        self._username = username
        self._password = password
        self._factory = factory

    def send(self, digest: Digest) -> None:
        message = build_message(
            digest, sender=self._sender, recipients=self._recipients, subject_prefix=self._prefix
        )
        try:
            client = self._factory(self._host, self._port, self._timeout, self._security)
            try:
                if self._username:
                    client.login(self._username, self._password or "")
                client.send_message(message)
            finally:
                client.quit()
        except smtplib.SMTPNotSupportedError:
            msg = "o servidor SMTP não oferece STARTTLS; use security: ssl ou outro servidor"
            raise NotifyError(msg) from None
        except smtplib.SMTPAuthenticationError as exc:
            msg = f"SMTP recusou o login (código {exc.smtp_code})"
            raise NotifyError(msg) from None
        except smtplib.SMTPResponseException as exc:
            msg = f"SMTP recusou o envio (código {exc.smtp_code})"
            raise NotifyError(msg) from None
        except (smtplib.SMTPException, ssl.SSLError, OSError) as exc:
            msg = f"falha no envio por SMTP ({type(exc).__name__})"
            raise NotifyError(msg) from None
