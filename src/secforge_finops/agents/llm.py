"""Interface `LLMProvider` e implementação Anthropic (SPEC §2 e §10, ADR-0010).

Regras:

- o modelo só recebe texto já preparado pelo código e só devolve JSON, com o
  formato imposto por saída estruturada (`output_config.format`) e validado de
  novo com pydantic por quem chama;
- nenhuma credencial AWS, nenhuma tool: o modelo não chama nada;
- a chave vem só da variável de ambiente nomeada em `llm.api_key_env`; sem ela,
  não há provider e os comandos seguem sem explicações;
- o orçamento de tokens de entrada (`llm.max_input_tokens_per_run`) é conferido
  antes de cada chamada, por estimativa, e atualizado com o uso real.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import anthropic

from secforge_finops.config import LlmConfig

# Recusa por política reexecuta no modelo substituto definido pelo servidor; em
# modelo sem suporte, a requisição roda só no modelo pedido.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Estimativa conservadora de tokens por caractere, para o orçamento antes da chamada.
CHARS_PER_TOKEN = 3

Effort = Literal["low", "medium", "high"]


class LlmError(Exception):
    """Falha ao obter resposta do LLM. A mensagem não contém a chave nem o prompt."""


class TokenBudgetExceededError(LlmError):
    pass


@dataclass(frozen=True)
class LlmReply:
    text: str
    input_tokens: int
    output_tokens: int
    model: str


class LLMProvider(Protocol):
    @property
    def model(self) -> str: ...

    def generate_json(
        self, *, system: str, prompt: str, schema: Mapping[str, Any], max_tokens: int
    ) -> LlmReply: ...


@dataclass
class TokenBudget:
    limit: int
    used_input: int = 0
    used_output: int = 0
    calls: int = 0
    models: set[str] = field(default_factory=set)

    def reserve(self, *texts: str) -> None:
        estimate = sum(len(text) for text in texts) // CHARS_PER_TOKEN + 1
        if self.used_input + estimate > self.limit:
            msg = (
                f"orçamento de tokens do LLM esgotado ({self.used_input} de {self.limit}; "
                "ajuste llm.max_input_tokens_per_run)"
            )
            raise TokenBudgetExceededError(msg)

    def record(self, reply: LlmReply) -> None:
        self.used_input += reply.input_tokens
        self.used_output += reply.output_tokens
        self.calls += 1
        self.models.add(reply.model)

    def as_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "input_tokens": self.used_input,
            "output_tokens": self.used_output,
            "limit_input_tokens": self.limit,
            "models": sorted(self.models),
        }


class AnthropicProvider:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        effort: Effort,
        timeout_seconds: float,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self._model = model
        self._effort: Effort = effort
        self._client = client or anthropic.Anthropic(
            api_key=api_key, timeout=timeout_seconds, max_retries=2
        )

    @property
    def model(self) -> str:
        return self._model

    def generate_json(
        self, *, system: str, prompt: str, schema: Mapping[str, Any], max_tokens: int
    ) -> LlmReply:
        try:
            message = self._client.beta.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={
                    "effort": self._effort,
                    "format": {"type": "json_schema", "schema": dict(schema)},
                },
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as exc:
            msg = "chave do LLM recusada (confira a variável de llm.api_key_env)"
            raise LlmError(msg) from exc
        except anthropic.PermissionDeniedError as exc:
            msg = "a chave do LLM não tem permissão para este modelo"
            raise LlmError(msg) from exc
        except anthropic.NotFoundError as exc:
            msg = f"modelo do LLM não encontrado: {self._model!r} (llm.model ou llm.model_env)"
            raise LlmError(msg) from exc
        except anthropic.RateLimitError as exc:
            msg = "limite de taxa do LLM atingido mesmo após novas tentativas"
            raise LlmError(msg) from exc
        except anthropic.APIStatusError as exc:
            msg = f"erro da API do LLM (HTTP {exc.status_code})"
            raise LlmError(msg) from exc
        except anthropic.APIConnectionError as exc:
            msg = "sem conexão com a API do LLM"
            raise LlmError(msg) from exc

        if message.stop_reason == "refusal":
            msg = "o LLM recusou a solicitação"
            raise LlmError(msg)
        if message.stop_reason == "max_tokens":
            msg = "a resposta do LLM foi cortada pelo limite de tokens"
            raise LlmError(msg)
        text = "".join(block.text for block in message.content if block.type == "text")
        return LlmReply(
            text=text,
            input_tokens=message.usage.input_tokens,
            output_tokens=message.usage.output_tokens,
            model=str(message.model),
        )


def provider_from_config(
    config: LlmConfig, environ: Mapping[str, str] | None = None
) -> LLMProvider | None:
    """Provider configurado, ou `None` quando a chave não está no ambiente."""
    env = os.environ if environ is None else environ
    api_key = env.get(config.api_key_env, "").strip()
    if not api_key:
        return None
    model = env.get(config.model_env, "").strip() or config.model
    return AnthropicProvider(
        api_key=api_key,
        model=model,
        effort=config.effort,
        timeout_seconds=config.timeout_seconds,
    )
