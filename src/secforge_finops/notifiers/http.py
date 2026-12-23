"""POST HTTPS mínimo para Slack e Teams, só com a biblioteca padrão (ADR-0012).

- Só `https://`, com verificação de certificado padrão do sistema.
- Sem seguir redirecionamento: um 3xx vira erro, e o corpo nunca é reenviado
  para outro destino.
- Resposta lida até `MAX_BODY` bytes.
- Erros sem a URL: a do webhook do Teams carrega uma assinatura e é segredo.
"""

from __future__ import annotations

import ssl
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from secforge_finops.notifiers.base import NotifyError

MAX_BODY = 64 * 1024


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str]


Transport = Callable[[str, bytes, Mapping[str, str], float], HttpResponse]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def check_https(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        msg = "o endereço do canal precisa começar com https://"
        raise NotifyError(msg)


def https_post(url: str, body: bytes, headers: Mapping[str, str], timeout: float) -> HttpResponse:
    check_https(url)
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    # Esquema conferido acima (só https) e redirecionamentos desligados.
    request = urllib.request.Request(  # noqa: S310  # nosec B310
        url, data=body, headers=dict(headers), method="POST"
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            return HttpResponse(
                status=response.status,
                body=response.read(MAX_BODY),
                headers=dict(response.headers.items()),
            )
    except HTTPError as exc:
        with exc:
            return HttpResponse(
                status=exc.code, body=exc.read(MAX_BODY), headers=dict(exc.headers.items())
            )
    except (URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        msg = f"falha de rede ({type(reason).__name__})"
        raise NotifyError(msg) from None
