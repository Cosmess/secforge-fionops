"""Agente analyst: explica uma anomalia a partir de números já calculados (SPEC §10).

Entrada: a anomalia, os contribuintes e os eventos do CloudTrail, todos com ID e
com valores formatados pelo código. Saída: `AnomalyExplanation`, com o texto em
placeholders preenchidos e a evidência referenciada por ID (ADR-0004).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from secforge_finops.agents import placeholders
from secforge_finops.agents.llm import LLMProvider, TokenBudget
from secforge_finops.agents.structured import ask_json, load_prompt
from secforge_finops.analysis.anomalies import anomaly_values
from secforge_finops.models import Anomaly, AnomalyExplanation, TrailEvent

MAX_TEXT = 1500
_ACCOUNT = re.compile(r"(?<!\d)\d{12}(?!\d)")
_OWNER_TAG = re.compile(r"^[^\s<>`|{}\[\]]{1,128}$")

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "probable_cause": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "string", "enum": ["baixa", "media", "alta"]},
        "suggested_owner_tag": {"type": "string"},
    },
    "required": ["probable_cause", "evidence", "confidence", "suggested_owner_tag"],
    "additionalProperties": False,
}


class _Output(BaseModel):
    model_config = ConfigDict(extra="forbid")

    probable_cause: str = Field(max_length=MAX_TEXT)
    evidence: list[str] = Field(max_length=20)
    confidence: Literal["baixa", "media", "alta"]
    suggested_owner_tag: str = Field(max_length=128)


def mask_accounts(value: Any) -> Any:
    """Mascara IDs de conta em qualquer texto enviado ao LLM (SPEC §10)."""
    if isinstance(value, str):
        return _ACCOUNT.sub(lambda match: "****" + match.group(0)[-4:], value)
    if isinstance(value, list | tuple):
        return [mask_accounts(item) for item in value]
    if isinstance(value, dict):
        return {key: mask_accounts(item) for key, item in value.items()}
    return value


def data_block(tag: str, payload: Mapping[str, Any]) -> str:
    """JSON entre delimitadores; `<` e `>` escapados para o texto da AWS não fechar o bloco."""
    text = json.dumps(mask_accounts(dict(payload)), ensure_ascii=False, indent=2)
    text = text.replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<{tag}>\n{text}\n</{tag}>"


def build_payload(
    anomaly: Anomaly, events: Sequence[TrailEvent], cost_tags: Sequence[str]
) -> dict[str, Any]:
    values = anomaly_values(anomaly, events)
    return {
        "anomalia": {
            key: values[key]
            for key in (
                "service",
                "start",
                "end",
                "expected",
                "actual",
                "impact",
                "impact_pct",
                "region",
                "account",
                "source",
            )
        }
        | {"notas": list(anomaly.notes)},
        "contribuintes": [
            {
                "id": contributor.id,
                "rotulo": values[f"{contributor.id}.label"],
                "dimensao": contributor.dimension,
                "impacto": values[f"{contributor.id}.impact"],
                "participacao": values[f"{contributor.id}.share"],
            }
            for contributor in anomaly.contributors
        ],
        "eventos": [
            {
                "id": f"e{index}",
                "nome": event.name,
                "origem": event.source,
                "quando": values[f"e{index}.time"],
                "usuario": event.username or "desconhecido",
                "recursos": list(event.resources),
            }
            for index, event in enumerate(events, start=1)
        ],
        "tags_de_custo": list(cost_tags),
    }


def explain(
    provider: LLMProvider,
    budget: TokenBudget,
    anomaly: Anomaly,
    events: Sequence[TrailEvent],
    *,
    cost_tags: Sequence[str] = (),
) -> AnomalyExplanation:
    system, version = load_prompt("analyst")
    values = anomaly_values(anomaly, events)
    payload = build_payload(anomaly, events, cost_tags)
    block = data_block("dados_aws", payload)
    evidence_ids = {item["id"] for item in payload["contribuintes"] + payload["eventos"]}
    prompt = (
        f"{block}\n\nPlaceholders disponíveis (use exatamente estes):\n"
        f"{placeholders.describe(values)}\n\n"
        f"IDs de evidência válidos: {', '.join(sorted(evidence_ids)) or 'nenhum'}."
    )

    def parse(raw: Any) -> _Output:
        output = _Output.model_validate(raw)
        placeholders.check(output.probable_cause, values, max_length=MAX_TEXT)
        unknown = sorted(set(output.evidence) - evidence_ids)
        if unknown:
            msg = f"IDs de evidência inexistentes: {', '.join(unknown)}"
            raise ValueError(msg)
        tag = output.suggested_owner_tag.strip()
        if tag and (not _OWNER_TAG.match(tag) or (tag not in block and tag not in cost_tags)):
            msg = "suggested_owner_tag precisa vir da lista tags_de_custo ou dos dados"
            raise ValueError(msg)
        return output

    output, reply = ask_json(
        provider, budget, system=system, prompt=prompt, schema=SCHEMA, parse=parse
    )
    return AnomalyExplanation(
        anomaly_id=anomaly.id,
        text=placeholders.fill(output.probable_cause, values)[:2000],
        evidence=tuple(dict.fromkeys(output.evidence)),
        confidence=output.confidence,
        suggested_owner_tag=output.suggested_owner_tag.strip() or None,
        model=f"{reply.model} (prompt analyst v{version})",
    )
