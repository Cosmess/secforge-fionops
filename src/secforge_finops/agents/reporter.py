"""Agente reporter: resumo executivo com placeholders (SPEC §10, ADR-0004).

O texto devolvido não pode ter dígito fora de placeholder; se tiver, uma nova
tentativa; se falhar de novo, o relatório sai sem resumo.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from secforge_finops.agents import placeholders
from secforge_finops.agents.analyst import data_block
from secforge_finops.agents.llm import LLMProvider, TokenBudget
from secforge_finops.agents.structured import ask_json, load_prompt
from secforge_finops.models import Anomaly, AnomalyExplanation

MAX_TEXT = 1200

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": False,
}


class _Output(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(max_length=MAX_TEXT)


def summarize(
    provider: LLMProvider,
    budget: TokenBudget,
    *,
    values: Mapping[str, str],
    anomalies: Sequence[Anomaly],
    explanations: Mapping[str, AnomalyExplanation],
) -> str:
    system, _ = load_prompt("reporter")
    payload = {
        "valores": dict(values),
        "anomalias": [
            {
                "posicao": f"top[{index}]",
                "explicacao": explanations[anomaly.id].text
                if anomaly.id in explanations
                else "sem explicação",
            }
            for index, anomaly in enumerate(anomalies[:5])
        ],
    }
    prompt = (
        f"{data_block('dados', payload)}\n\nPlaceholders disponíveis (use exatamente estes):\n"
        f"{placeholders.describe(values)}"
    )

    def parse(raw: Any) -> _Output:
        output = _Output.model_validate(raw)
        placeholders.check(output.summary, values, max_length=MAX_TEXT)
        return output

    output, _ = ask_json(provider, budget, system=system, prompt=prompt, schema=SCHEMA, parse=parse)
    return placeholders.fill(output.summary, values)


def summarize_run(
    provider: LLMProvider,
    budget: TokenBudget,
    *,
    values: Mapping[str, str],
    explanations: Sequence[str] = (),
) -> str:
    """Resumo de `run --daily | --weekly`: custos, anomalias e desperdício juntos."""
    system, _ = load_prompt("reporter_run")
    payload = {
        "valores": dict(values),
        "explicacoes_de_anomalias": [text[:600] for text in explanations[:3]],
    }
    prompt = (
        f"{data_block('dados', payload)}\n\nPlaceholders disponíveis (use exatamente estes):\n"
        f"{placeholders.describe(values)}"
    )

    def parse(raw: Any) -> _Output:
        output = _Output.model_validate(raw)
        placeholders.check(output.summary, values, max_length=MAX_TEXT)
        return output

    output, _ = ask_json(provider, budget, system=system, prompt=prompt, schema=SCHEMA, parse=parse)
    return placeholders.fill(output.summary, values)
