"""Paginação por `NextPageToken` (SPEC §6: paginar em tudo)."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

MAX_PAGES = 1000


class PaginationError(Exception):
    """A API devolveu tokens demais ou repetidos."""


def iterate_pages(
    call: Callable[..., Mapping[str, Any]],
    request: Mapping[str, Any],
    *,
    token_key: str = "NextPageToken",  # noqa: S107 - nome do campo de paginação
    before_page: Callable[[], None] | None = None,
) -> Iterator[Mapping[str, Any]]:
    """Chama `call` até não haver token, com limite de páginas e sem repetição.

    `before_page` roda antes de cada página (usado para cobrar o orçamento).
    """
    token: str | None = None
    seen: set[str] = set()
    for _ in range(MAX_PAGES):
        if before_page is not None:
            before_page()
        params = dict(request)
        if token:
            params[token_key] = token
        page = call(**params)
        yield page
        token = page.get(token_key) or None
        if token is None:
            return
        if token in seen:
            msg = f"a API repetiu o {token_key}; paginação interrompida"
            raise PaginationError(msg)
        seen.add(token)
    msg = f"mais de {MAX_PAGES} páginas; paginação interrompida"
    raise PaginationError(msg)
