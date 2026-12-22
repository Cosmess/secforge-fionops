"""Renderização do relatório de custos em Markdown e JSON.

Só apresenta: todo número vem pronto do `ReportData` e passa por
`analysis/formatting.py`. IDs de conta aparecem mascarados no Markdown e
completos no JSON, que é para máquinas.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo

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
from secforge_finops.models import Money, Period

GROUP_LABELS = {"service": "Serviço", "account": "Conta", "region": "Região"}
GROUP_TITLES = {"service": "serviço", "account": "conta", "region": "região"}


def _span(period: Period) -> str:
    # `end` é exclusivo; para pessoas, mostramos o último dia incluído.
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
