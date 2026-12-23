"""Resumo neutro de uma execução, comum a todos os canais (SPEC §11, ADR-0012).

Os montadores daqui são puros: recebem os relatórios já calculados e devolvem
texto simples, de uma linha, com números formatados por `analysis/formatting.py`.
Nenhum escape é feito aqui: cada canal escapa para a própria marcação (Slack
mrkdwn, Adaptive Card, HTML), porque o texto mistura o que é nosso com nomes
vindos da AWS, que são dado não confiável.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict

from secforge_finops.analysis.anomalies import AnomalyReport
from secforge_finops.analysis.costs import ReportData, ReportLine
from secforge_finops.analysis.formatting import (
    format_datetime,
    format_money,
    format_pct,
    mask_account,
)
from secforge_finops.analysis.periods import LABELS
from secforge_finops.analysis.run import Part, RunKind, RunReport
from secforge_finops.analysis.waste import WasteReport
from secforge_finops.render import KIND_LABELS, SOURCE_LABELS, report_money, span_text

MAX_LINE = 300
MAX_SUMMARY = 1500
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")

RUN_TITLES: dict[RunKind, str] = {
    "daily": "FinOps AWS — resumo diário",
    "weekly": "FinOps AWS — resumo semanal",
}


def clean(text: str, *, limit: int = MAX_LINE) -> str:
    """Uma linha, sem caracteres de controle nem de direção, com limite de tamanho."""
    flat = " ".join(_CONTROL.sub(" ", text).split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Fact(_Model):
    label: str
    value: str


class Item(_Model):
    text: str
    detail: str | None = None


class Section(_Model):
    key: Literal["costs", "anomalies", "waste", "failures"]
    title: str
    facts: tuple[Fact, ...] = ()
    items: tuple[Item, ...] = ()
    more: int = 0
    """Itens que ficaram fora da mensagem por `notifications.max_items`."""
    empty: str | None = None
    """Frase mostrada quando não há itens."""


class Digest(_Model):
    title: str
    subtitle: str
    generated_at: AwareDatetime
    alert: bool
    """Há anomalia ou achado acima dos mínimos (o código de saída seria 3)."""
    partial: bool
    """Alguma parte falhou ou saiu parcial (o código de saída seria 4)."""
    summary: str | None = None
    """Resumo do reporter, já preenchido pelo código; vem com aviso de origem."""
    sections: tuple[Section, ...]
    notes: tuple[str, ...] = ()
    footer: tuple[str, ...] = ()

    @property
    def headline(self) -> str:
        """Primeira linha das notificações e assunto do e-mail."""
        state = "atenção" if self.alert else "sem alertas"
        if self.partial:
            state += ", parcial"
        return f"{self.title} ({state})"


def _subtitle(generated_at: datetime, timezone: str) -> str:
    local = generated_at.astimezone(ZoneInfo(timezone))
    return f"Gerado em {format_datetime(local)} ({timezone})"


def _limited(items: Sequence[Item], max_items: int) -> tuple[tuple[Item, ...], int]:
    return tuple(items[:max_items]), max(0, len(items) - max_items)


def _line_name(report: ReportData, line: ReportLine) -> str:
    if report.group == "account" and line.key.isdigit():
        return mask_account(line.key)
    return clean(line.key, limit=80)


def cost_section(report: ReportData, *, max_items: int) -> Section:
    facts = [
        Fact(label="Total", value=report_money(report, report.total)),
        Fact(
            label=f"Anterior ({span_text(report.previous_period)})",
            value=report_money(report, report.previous_total),
        ),
        Fact(
            label="Variação",
            value=f"{report_money(report, report.delta, signed=True)} "
            f"({format_pct(report.delta_pct, signed=True)})",
        ),
    ]
    if report.month_end_estimate is not None:
        facts.append(
            Fact(
                label="Estimativa de fechamento do mês",
                value=report_money(report, report.month_end_estimate),
            )
        )
    lines = [
        Item(
            text=f"{_line_name(report, line)}: {report_money(report, line.amount)} "
            + (
                f"({format_pct(line.delta_pct, signed=True)} sobre o anterior)"
                if line.delta_pct is not None
                else "(sem gasto no período anterior)"
            )
        )
        for line in report.lines
    ]
    items, more = _limited(lines, max_items)
    return Section(
        key="costs",
        title=f"Custos — {LABELS[report.period_name]} ({span_text(report.period)})",
        facts=tuple(facts),
        items=items,
        more=more,
        empty="Sem custos no período.",
    )


def anomaly_section(report: AnomalyReport, *, max_items: int) -> Section:
    entries = []
    for anomaly in report.anomalies:
        explanation = report.explanations.get(anomaly.id)
        entries.append(
            Item(
                text=f"{clean(anomaly.service or '(sem serviço)', limit=80)}, "
                f"{span_text(anomaly.period)}: {format_money(anomaly.impact, signed=True)} "
                f"({format_pct(anomaly.impact_pct)} acima do esperado) · "
                f"{SOURCE_LABELS[anomaly.source]}",
                detail=clean(explanation.text) if explanation else None,
            )
        )
    items, more = _limited(entries, max_items)
    return Section(
        key="anomalies",
        title=f"Anomalias — {span_text(report.window)}",
        facts=(
            Fact(label="Anomalias", value=str(len(report.anomalies))),
            Fact(label="Impacto somado", value=format_money(report.total_impact)),
        ),
        items=items,
        more=more,
        empty="Nenhuma anomalia acima dos mínimos.",
    )


def waste_section(report: WasteReport, *, max_items: int) -> Section:
    entries = []
    for finding in report.findings:
        savings = finding.estimated_monthly_savings
        where = mask_account(finding.account_id) if finding.account_id else "—"
        entries.append(
            Item(
                text=f"{KIND_LABELS.get(finding.kind, finding.kind.value)}: "
                f"{clean(finding.title, limit=120)}"
                + (f" — {format_money(savings)}/mês" if savings else ""),
                detail=f"{where} / {finding.region or 'global'}",
            )
        )
    items, more = _limited(entries, max_items)
    return Section(
        key="waste",
        title="Desperdício",
        facts=(
            Fact(label="Achados", value=str(len(report.findings))),
            Fact(label="Economia estimada", value=f"{format_money(report.total_savings)}/mês"),
        ),
        items=items,
        more=more,
        empty="Nenhum achado acima do mínimo.",
    )


SUMMARY_NOTE = "Resumo escrito por LLM com placeholders; os números foram preenchidos pelo código."
FOOTER = (
    "Somente leitura: nada foi alterado na conta.",
    "Relatório completo: rode o mesmo comando com --format md ou json.",
)


def build_digest(
    *,
    title: str,
    generated_at: datetime,
    timezone: str,
    sections: Iterable[Section],
    alert: bool,
    partial: bool,
    notes: Iterable[str] = (),
    summary: str | None = None,
) -> Digest:
    return Digest(
        title=title,
        subtitle=_subtitle(generated_at, timezone),
        generated_at=generated_at,
        alert=alert,
        partial=partial,
        summary=clean(summary, limit=MAX_SUMMARY) if summary else None,
        sections=tuple(sections),
        notes=tuple(clean(note) for note in notes),
        footer=FOOTER,
    )


def cost_digest(report: ReportData, *, max_items: int) -> Digest:
    return build_digest(
        title="FinOps AWS — custos",
        generated_at=report.generated_at,
        timezone=report.timezone,
        sections=[cost_section(report, max_items=max_items)],
        alert=False,
        partial=False,
        notes=report.warnings,
    )


def anomaly_digest(report: AnomalyReport, *, max_items: int) -> Digest:
    return build_digest(
        title="FinOps AWS — anomalias",
        generated_at=report.generated_at,
        timezone=report.timezone,
        sections=[anomaly_section(report, max_items=max_items)],
        alert=bool(report.anomalies),
        partial=report.partial,
        notes=report.notes,
        summary=report.summary,
    )


def waste_digest(report: WasteReport, *, max_items: int) -> Digest:
    notes = [f.title for f in report.informative] if report.partial else []
    return build_digest(
        title="FinOps AWS — desperdício",
        generated_at=report.generated_at,
        timezone=report.timezone,
        sections=[waste_section(report, max_items=max_items)],
        alert=bool(report.findings),
        partial=report.partial,
        notes=notes,
    )


PART_LABELS: dict[Part, str] = {
    "aws": "Acesso à AWS",
    "costs": "Custos",
    "anomalies": "Anomalias",
    "waste": "Desperdício",
}


def run_digest(report: RunReport, *, max_items: int) -> Digest:
    sections: list[Section] = []
    if report.costs is not None:
        sections.append(cost_section(report.costs, max_items=max_items))
    if report.anomalies is not None:
        sections.append(anomaly_section(report.anomalies, max_items=max_items))
    if report.waste is not None:
        sections.append(waste_section(report.waste, max_items=max_items))
    if report.failures:
        sections.append(
            Section(
                key="failures",
                title="Partes que falharam",
                items=tuple(
                    Item(text=f"{PART_LABELS[failure.part]}: {clean(failure.message)}")
                    for failure in report.failures
                ),
            )
        )
    notes = list(report.notes)
    if report.anomalies is not None:
        notes += report.anomalies.notes
    if report.costs is not None:
        notes += report.costs.warnings
    return build_digest(
        title=RUN_TITLES[report.kind],
        generated_at=report.generated_at,
        timezone=report.timezone,
        sections=sections,
        alert=report.alert,
        partial=report.partial,
        notes=dict.fromkeys(notes),
        summary=report.summary or (report.anomalies.summary if report.anomalies else None),
    )
