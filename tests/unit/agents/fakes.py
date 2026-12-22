"""LLM falso: devolve respostas enfileiradas e guarda o que recebeu. Nunca chama rede."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from secforge_finops.agents.llm import LlmReply


@dataclass
class FakeProvider:
    replies: list[Any] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    model: str = "modelo-falso"

    def queue(self, *payloads: Any) -> FakeProvider:
        self.replies.extend(payloads)
        return self

    def generate_json(
        self, *, system: str, prompt: str, schema: Mapping[str, Any], max_tokens: int
    ) -> LlmReply:
        self.calls.append(
            {"system": system, "prompt": prompt, "schema": dict(schema), "max_tokens": max_tokens}
        )
        payload = self.replies.pop(0)
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        return LlmReply(text=text, input_tokens=100, output_tokens=20, model=self.model)
