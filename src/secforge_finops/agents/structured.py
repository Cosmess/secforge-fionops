"""Chamada ao LLM com saída JSON validada e uma nova tentativa (SPEC §10)."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from importlib import resources
from typing import Any

from pydantic import ValidationError

from secforge_finops.agents.llm import LlmError, LLMProvider, LlmReply, TokenBudget
from secforge_finops.agents.placeholders import PlaceholderError

MAX_ATTEMPTS = 2


class AgentOutputError(LlmError):
    """O modelo devolveu duas respostas fora das regras; segue-se sem o texto."""


def load_prompt(name: str) -> tuple[str, str]:
    """Conteúdo e versão de `agents/prompts/<name>.md` (primeira linha: `versão: N`)."""
    text = (
        resources.files("secforge_finops.agents.prompts")
        .joinpath(f"{name}.md")
        .read_text(encoding="utf-8")
    )
    first, _, body = text.partition("\n")
    version = first.removeprefix("versão:").strip() if first.startswith("versão:") else "?"
    return body.strip(), version


def ask_json[T](
    provider: LLMProvider,
    budget: TokenBudget,
    *,
    system: str,
    prompt: str,
    schema: Mapping[str, Any],
    parse: Callable[[Any], T],
    max_tokens: int = 4000,
) -> tuple[T, LlmReply]:
    """Pede JSON; se não validar, conta o motivo ao modelo e tenta mais uma vez."""
    request = prompt
    last_error = ""
    for _ in range(MAX_ATTEMPTS):
        budget.reserve(system, request)
        reply = provider.generate_json(
            system=system, prompt=request, schema=schema, max_tokens=max_tokens
        )
        budget.record(reply)
        try:
            return parse(json.loads(reply.text)), reply
        except (json.JSONDecodeError, ValidationError, PlaceholderError, ValueError) as exc:
            last_error = str(exc)[:500]
        request = (
            f"{prompt}\n\nSua resposta anterior foi recusada pela validação: {last_error}\n"
            "Responda de novo, só com o JSON, seguindo todas as regras."
        )
    msg = f"resposta do LLM fora das regras após {MAX_ATTEMPTS} tentativas: {last_error}"
    raise AgentOutputError(msg)
