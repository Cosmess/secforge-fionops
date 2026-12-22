"""Placeholders no texto do LLM (ADR-0004).

O modelo escreve `{{impact}}` ou `{{top[0].service}}` no lugar de números e nomes;
o código confere e preenche com valores já formatados por `analysis/formatting.py`.

Regras do texto devolvido, fora dos placeholders:

- nenhum dígito (inclui algarismos de outros sistemas: `str.isdigit`);
- nenhum placeholder desconhecido nem chave solta;
- nada que vire link ou marcação: `://`, `www.`, `<`, `>`, crase, colchetes, barra
  vertical. Texto da AWS pode tentar injetar isso pelo prompt (SPEC §5, regra 4).
"""

from __future__ import annotations

import re
from collections.abc import Mapping

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*(?:\[\d{1,2}\])?(?:\.[A-Za-z_]+)?)\s*\}\}")
FORBIDDEN_CHARS = frozenset("<>`[]{}|")
FORBIDDEN_SEQUENCES = ("://", "www.")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class PlaceholderError(ValueError):
    """Texto do LLM fora das regras; a mensagem volta ao modelo na nova tentativa."""


def problems(text: str, allowed: Mapping[str, str], *, max_length: int) -> list[str]:
    found: list[str] = []
    if not text.strip():
        found.append("texto vazio")
    if len(text) > max_length:
        found.append(f"texto maior que {max_length} caracteres")
    unknown = sorted({key for key in PLACEHOLDER.findall(text) if key not in allowed})
    if unknown:
        found.append("placeholders desconhecidos: " + ", ".join(unknown))
    rest = PLACEHOLDER.sub("", text)
    if any(char.isdigit() for char in rest):
        found.append("há dígitos fora de placeholders; use só os placeholders da lista")
    lowered = rest.lower()
    if any(char in FORBIDDEN_CHARS for char in rest) or any(
        sequence in lowered for sequence in FORBIDDEN_SEQUENCES
    ):
        found.append("há marcação, link ou chave fora de placeholders")
    if _CONTROL.search(text):
        found.append("há caracteres de controle")
    return found


def check(text: str, allowed: Mapping[str, str], *, max_length: int) -> None:
    issues = problems(text, allowed, max_length=max_length)
    if issues:
        raise PlaceholderError("; ".join(issues))


def fill(text: str, values: Mapping[str, str]) -> str:
    """Troca cada placeholder pelo valor. Só chame depois de `check`."""
    return PLACEHOLDER.sub(lambda match: values[match.group(1)], text).strip()


def describe(values: Mapping[str, str]) -> str:
    """Lista de placeholders disponíveis, para o prompt."""
    return "\n".join(f"- {{{{{key}}}}}" for key in sorted(values))
