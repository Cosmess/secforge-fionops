"""Provider Anthropic com transporte HTTP falso: confere o pedido sem tocar a rede."""

from __future__ import annotations

import json
from typing import Any

import anthropic
import httpx2
import pytest

from secforge_finops.agents.llm import (
    FALLBACK_BETA,
    AnthropicProvider,
    LlmError,
    provider_from_config,
)
from secforge_finops.config import LlmConfig

SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": False,
}


def message(stop_reason: str = "end_turn", text: str = '{"summary": "ok"}') -> dict[str, Any]:
    return {
        "id": "msg_teste",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 321, "output_tokens": 12},
    }


class Recorder:
    def __init__(self, status: int = 200, body: dict[str, Any] | None = None) -> None:
        self.status = status
        self.body = body if body is not None else message()
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(self.status, json=self.body)


def provider(recorder: Recorder) -> AnthropicProvider:
    client = anthropic.Anthropic(
        api_key="chave-de-teste",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(recorder)),
    )
    return AnthropicProvider(
        api_key="chave-de-teste",
        model="claude-opus-5-5",
        effort="medium",
        timeout_seconds=30,
        client=client,
    )


def test_request_uses_structured_output_and_fallback() -> None:
    recorder = Recorder()
    reply = provider(recorder).generate_json(
        system="sistema", prompt="pergunta", schema=SCHEMA, max_tokens=4000
    )
    assert reply.text == '{"summary": "ok"}'
    assert (reply.input_tokens, reply.output_tokens, reply.model) == (321, 12, "claude-opus-5-5")

    (request,) = recorder.requests
    assert request.url.path == "/v1/messages"
    assert FALLBACK_BETA in request.headers["anthropic-beta"]
    body = json.loads(request.content)
    assert body["model"] == "claude-opus-5-5"
    assert body["system"] == "sistema"
    assert body["messages"] == [{"role": "user", "content": "pergunta"}]
    assert body["output_config"] == {
        "effort": "medium",
        "format": {"type": "json_schema", "schema": SCHEMA},
    }
    assert body["fallbacks"] == "default"
    assert "tools" not in body
    assert "thinking" not in body
    assert "temperature" not in body


@pytest.mark.parametrize(
    ("stop_reason", "message_part"), [("refusal", "recusou"), ("max_tokens", "cortada")]
)
def test_refusal_and_truncation_are_errors(stop_reason: str, message_part: str) -> None:
    recorder = Recorder(body=message(stop_reason=stop_reason))
    with pytest.raises(LlmError, match=message_part):
        provider(recorder).generate_json(system="s", prompt="p", schema=SCHEMA, max_tokens=10)


@pytest.mark.parametrize(
    ("status", "message_part"),
    [
        (401, "chave do LLM recusada"),
        (404, "modelo do LLM não encontrado"),
        (429, "limite"),
        (500, "HTTP 500"),
    ],
)
def test_api_errors_become_actionable_messages(status: int, message_part: str) -> None:
    recorder = Recorder(
        status=status, body={"type": "error", "error": {"type": "x", "message": "detalhe"}}
    )
    with pytest.raises(LlmError, match=message_part) as info:
        provider(recorder).generate_json(system="s", prompt="p", schema=SCHEMA, max_tokens=10)
    assert "chave-de-teste" not in str(info.value)


def test_no_key_means_no_provider() -> None:
    assert provider_from_config(LlmConfig(), environ={}) is None
    assert provider_from_config(LlmConfig(), environ={"ANTHROPIC_API_KEY": "  "}) is None


def test_model_comes_from_env_or_config() -> None:
    config = LlmConfig()
    default = provider_from_config(config, environ={"ANTHROPIC_API_KEY": "k"})
    assert default is not None
    assert default.model == "claude-opus-5-5"
    chosen = provider_from_config(
        config, environ={"ANTHROPIC_API_KEY": "k", "SECFORGE_FINOPS_LLM_MODEL": "claude-sonnet-5-5"}
    )
    assert chosen is not None
    assert chosen.model == "claude-sonnet-5-5"
