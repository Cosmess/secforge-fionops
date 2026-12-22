"""Renderização do relatório de custos em Markdown e JSON.

Só apresenta: todo número vem pronto do `ReportData` e passa por
`analysis/formatting.py`. IDs de conta aparecem mascarados no Markdown e
completos no JSON, que é para máquinas.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo

from secforge_finops.analysis.anomalies import AnomalyReport
from secforge_finops.analysis.costs import ReportData, ReportLine
from secforge_finops.analysis.formatting import (
    format_date,
    format_datetime,
    format_money,
    format_pct,
    mask_account,
)
from secforge_finops.analysis.money import convert
from secforge_finops.analysis.periods import LABELS
from secforge_finops.analysis.waste import WasteReport
from secforge_finops.models import Anomaly, Finding, FindingKind, Money, Period

GROUP_LABELS = {"service": "Serviço", "account": "Conta", "region": "Região"}
GROUP_TITLES = {"service": "serviço", "account": "conta", "region": "região"}


def _span(period: Period) -> str:
    # `end` é exclusivo; para pessoas, mostramos o último dia incluído.
    if period.days == 1:
        return format_date(period.start)
    last = period.end.toordinal() - 1
    return f"{format_date(period.start)} a {format_date(period.start.fromordinal(last))}"


def _money(report: ReportData, money: Money, *, signed: bool = False) -> str:
    text = format_money(money, signed=signed)
    if report.fx_rate is not None and report.display_currency != money.currency:
        converted = convert(money, report.fx_rate, report.display_currency)
        text += f" (≈ {format_money(converted, signed=signed)})"
    return text


def _key(report: ReportData, line: ReportLine) -> str:
    if report.group == "account" and line.key.isdigit():
        return mask_account(line.key)
    return line.key.replace("|", "\\|")


def render_markdown(report: ReportData) -> str:
    group_label = GROUP_LABELS.get(report.group, f"Tag {report.tag_key}")
    group_title = GROUP_TITLES.get(report.group, f"tag `{report.tag_key}`")
    generated = report.generated_at.astimezone(ZoneInfo(report.timezone))
    out: list[str] = [
        f"# Custos AWS — {LABELS[report.period_name]} ({_span(report.period)})",
        "",
        f"Gerado em {format_datetime(generated)} ({report.timezone}) · "
        f"agrupado por {group_title} · métrica `{report.metric}`",
        "",
        "| Resumo | Valor |",
        "|---|---|",
        f"| Total no período | {_money(report, report.total)} |",
        f"| Período anterior ({_span(report.previous_period)}) | "
        f"{_money(report, report.previous_total)} |",
        f"| Variação | {_money(report, report.delta, signed=True)} "
        f"({format_pct(report.delta_pct, signed=True)}) |",
    ]
    if report.month_end_estimate is not None:
        out.append(
            f"| Estimativa de fechamento do mês | {_money(report, report.month_end_estimate)} |"
        )
    out += [
        "",
        f"## Por {group_title}",
        "",
        f"| {group_label} | Valor | Anterior | Variação | % do total |",
        "|---|---:|---:|---:|---:|",
    ]
    for line in report.lines:
        out.append(
            f"| {_key(report, line)} | {_money(report, line.amount)} | "
            f"{_money(report, line.previous)} | "
            f"{_money(report, line.delta, signed=True)} "
            f"({format_pct(line.delta_pct, signed=True)}) | "
            f"{format_pct(line.share_pct)} |"
        )
    if not report.lines:
        out.append("| (sem custos no período) | — | — | — | — |")

    notes: list[str] = []
    if report.others_count:
        notes.append(f'"Outros" soma {report.others_count} itens fora do top.')
    if report.month_end_estimate is not None and report.forecast_period is not None:
        notes.append(
            "A estimativa de fechamento soma o total até ontem com a previsão da AWS "
            f"de {_span(report.forecast_period)}."
        )
    if report.estimated:
        notes.append("Parte dos valores é estimada pela AWS e ainda pode mudar.")
    if report.excluded_record_types:
        notes.append(
            "Tipos de cobrança excluídos: " + ", ".join(report.excluded_record_types) + "."
        )
    if report.fx_rate is not None:
        notes.append(
            f"Valores em {report.display_currency} convertidos com a taxa informada na "
            "configuração, só para exibição."
        )
    notes += list(report.warnings)
    if notes:
        out += ["", "**Notas**", "", *[f"- {note}" for note in notes]]
    return "\n".join(out) + "\n"


def render_json(report: ReportData) -> str:
    return report.model_dump_json(indent=2) + "\n"


KIND_LABELS: dict[FindingKind, str] = {
    FindingKind.EBS_UNATTACHED: "EBS sem anexo",
    FindingKind.SNAPSHOT_OLD: "Snapshot antigo",
    FindingKind.EIP_UNASSOCIATED: "Elastic IP sem uso",
    FindingKind.EC2_IDLE: "EC2 ociosa",
    FindingKind.NAT_IDLE: "NAT sem tráfego",
    FindingKind.ELB_NO_TARGETS: "Load balancer sem targets",
    FindingKind.RIGHTSIZING: "Rightsizing (Compute Optimizer)",
    FindingKind.HUB_RECOMMENDATION: "Cost Optimization Hub",
    FindingKind.SAVINGS_PLANS: "Savings Plans",
    FindingKind.OPT_IN_MISSING: "Opt-in ausente",
    FindingKind.ACCOUNT_UNREACHABLE: "Conta inacessível",
    FindingKind.SCAN_FAILED: "Falha de varredura",
}


def _cell(text: str) -> str:
    """Conteúdo da AWS é dado: sem quebra de linha nem pipe que quebre a tabela."""
    return " ".join(text.split()).replace("|", "\\|")[:200]


def _where(finding: Finding) -> str:
    account = mask_account(finding.account_id) if finding.account_id else "—"
    return f"{account} / {finding.region or 'global'}"


def _status(finding: Finding) -> str:
    if finding.actionable:
        return "elegível para plano"
    if finding.blockers:
        return "bloqueado: " + "; ".join(finding.blockers)
    return finding.details.get("acao_sugerida", "sem ação automática na v1")


def render_waste_markdown(report: WasteReport) -> str:
    generated = report.generated_at.astimezone(ZoneInfo(report.timezone))
    out = [
        "# Desperdício na AWS",
        "",
        f"Gerado em {format_datetime(generated)} ({report.timezone}) · "
        f"{len(report.scanned)} conta(s)/região(ões) varridas · "
        f"mínimo de {format_money(report.min_savings)}/mês por achado",
        "",
        "| Resumo | Valor |",
        "|---|---|",
        f"| Achados | {len(report.findings)} |",
        f"| Economia estimada | {format_money(report.total_savings)}/mês |",
        f"| Elegíveis para plano (Bloco B) | {report.actionable_count} "
        f"({format_money(report.actionable_savings)}/mês) |",
        "",
        "## Achados",
        "",
        "| Tipo | Recurso | Conta / região | Economia/mês | Situação |",
        "|---|---|---|---:|---|",
    ]
    for finding in report.findings:
        savings = finding.estimated_monthly_savings
        out.append(
            f"| {KIND_LABELS.get(finding.kind, finding.kind.value)} | {_cell(finding.title)} | "
            f"{_where(finding)} | {format_money(savings) if savings else '—'} | "
            f"{_cell(_status(finding))} |"
        )
    if not report.findings:
        out.append("| (nenhum achado acima do mínimo) | — | — | — | — |")

    if report.informative:
        out += ["", "## Avisos da varredura", ""]
        for finding in report.informative:
            extra = finding.details.get("como_ativar") or finding.details.get("erro", "")
            out.append(
                f"- **{KIND_LABELS.get(finding.kind, finding.kind.value)}** — "
                f"{_cell(finding.title)}" + (f": {_cell(extra)}" if extra else "")
            )

    notes = [
        "Economias são estimativas com preços de referência de us-east-1 (ajuste em "
        "waste.prices) ou valores do Compute Optimizer e do Cost Optimization Hub.",
        "Nada foi alterado na conta: esta varredura é somente leitura.",
    ]
    if report.below_minimum:
        notes.append(f"{report.below_minimum} achado(s) abaixo do mínimo ficaram fora da lista.")
    if report.duplicates_merged:
        notes.append(
            f"{report.duplicates_merged} recomendação(ões) da AWS sobre recursos já listados "
            "foram unificadas para não contar a economia duas vezes."
        )
    if report.partial:
        notes.append("A varredura foi parcial; veja os avisos acima.")
    out += ["", "**Notas**", "", *[f"- {note}" for note in notes]]
    return "\n".join(out) + "\n"


def render_waste_json(report: WasteReport) -> str:
    return report.model_dump_json(indent=2) + "\n"


_MARKDOWN = str.maketrans({char: f"\\{char}" for char in "\\`*_[]<>|#"})


def _prose(text: str) -> str:
    """Texto do LLM (com valores vindos da AWS): uma linha, sem marcação ativa."""
    return " ".join(text.split()).translate(_MARKDOWN)


CONFIDENCE_LABELS = {"baixa": "baixa", "media": "média", "alta": "alta"}
SOURCE_LABELS = {"aws": "AWS", "baseline": "baseline"}


def _evidence_lines(report: AnomalyReport, anomaly: Anomaly, ids: tuple[str, ...]) -> list[str]:
    contributors = {item.id: item for item in anomaly.contributors}
    events = {
        f"e{index}": event for index, event in enumerate(report.events.get(anomaly.id, ()), 1)
    }
    lines = []
    for item_id in ids:
        if item_id in contributors:
            item = contributors[item_id]
            impact = format_money(item.impact) if item.impact else "—"
            lines.append(
                f"  - {item_id}: {_cell(item.label)} ({impact}; {format_pct(item.share_pct)})"
            )
        elif item_id in events:
            event = events[item_id]
            who = f" por {_cell(event.username)}" if event.username else ""
            lines.append(
                f"  - {item_id}: {_cell(event.name)} em {_cell(event.source)}, "
                f"{format_datetime(event.time)} UTC{who}"
            )
    return lines


def render_anomalies_markdown(report: AnomalyReport) -> str:
    generated = report.generated_at.astimezone(ZoneInfo(report.timezone))
    sources = " + ".join(
        {"aws": "Cost Anomaly Detection", "baseline": "baseline própria"}[source]
        for source in report.sources
    )
    out = [
        "# Anomalias de custo",
        "",
        f"Gerado em {format_datetime(generated)} ({report.timezone}) · fontes: "
        f"{sources or 'nenhuma'} · AWS: {_span(report.window)} · baseline: dias "
        f"{_span(report.detection)} contra {_span(report.baseline)}",
        "",
        "| Resumo | Valor |",
        "|---|---|",
        f"| Anomalias | {len(report.anomalies)} |",
        f"| Impacto somado | {format_money(report.total_impact)} |",
    ]
    if report.summary:
        out += [
            "",
            "## Resumo",
            "",
            _prose(report.summary),
            "",
            "_Texto escrito por LLM com placeholders; os números foram preenchidos pelo código._",
        ]
    out += [
        "",
        "## Anomalias",
        "",
        "| Serviço | Período | Esperado | Real | Impacto | Fonte |",
        "|---|---|---:|---:|---:|---|",
    ]
    for anomaly in report.anomalies:
        out.append(
            f"| {_cell(anomaly.service or '(sem serviço)')} | {_span(anomaly.period)} | "
            f"{format_money(anomaly.expected)} | {format_money(anomaly.actual)} | "
            f"{format_money(anomaly.impact, signed=True)} ({format_pct(anomaly.impact_pct)}) | "
            f"{SOURCE_LABELS[anomaly.source]} |"
        )
    if not report.anomalies:
        out.append("| (nenhuma anomalia acima dos mínimos) | — | — | — | — | — |")

    explained = [item for item in report.anomalies if item.id in report.explanations]
    if explained:
        out += ["", "## Explicações", ""]
        for anomaly in explained:
            explanation = report.explanations[anomaly.id]
            out += [
                f"### {_cell(anomaly.service or '(sem serviço)')}, {_span(anomaly.period)}",
                "",
                _prose(explanation.text),
                "",
                f"- Confiança: {CONFIDENCE_LABELS[explanation.confidence]}",
            ]
            if explanation.suggested_owner_tag:
                out.append(
                    f"- Tag para achar o responsável: `{_cell(explanation.suggested_owner_tag)}`"
                )
            evidence = _evidence_lines(report, anomaly, explanation.evidence)
            if evidence:
                out += ["- Evidências:", *evidence]
            out.append("")
        out.append(
            "_Explicações geradas por LLM a partir dos números calculados e de eventos do "
            "CloudTrail; confira antes de agir._"
        )

    notes = [
        f"Mínimos: impacto de {format_money(Money(amount=report.min_impact_usd))} e "
        f"{format_pct(report.min_impact_pct)} sobre o esperado.",
        "Nada foi alterado na conta e nenhum monitor foi criado.",
    ]
    if report.below_minimum:
        notes.append(f"{report.below_minimum} anomalia(s) abaixo dos mínimos ficaram fora.")
    notes += list(report.notes)
    if report.partial:
        notes.append("O relatório é parcial; veja os avisos acima.")
    out += ["", "**Notas**", "", *[f"- {_prose(note)}" for note in notes]]
    return "\n".join(out) + "\n"


def render_anomalies_json(report: AnomalyReport) -> str:
    return report.model_dump_json(indent=2) + "\n"
