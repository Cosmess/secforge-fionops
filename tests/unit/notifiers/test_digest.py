from __future__ import annotations

from secforge_finops.analysis.run import run_values
from secforge_finops.notifiers.digest import (
    anomaly_digest,
    clean,
    cost_digest,
    run_digest,
    waste_digest,
)
from tests.unit.notifiers import samples


def test_clean_flattens_and_strips_control_and_bidi_characters() -> None:
    assert clean("a\nb\r\tc\x00d\u202ee") == "a b c d e"
    assert clean("x" * 10, limit=5) == "xxxx…"


def test_cost_digest_has_totals_and_limited_items() -> None:
    digest = cost_digest(samples.costs(), max_items=2)
    section = digest.sections[0]
    assert section.key == "costs"
    assert section.title.startswith("Custos — mês até ontem")
    assert [fact.label for fact in section.facts][:3] == [
        "Total",
        "Anterior (01/11/2026 a 21/11/2026)",
        "Variação",
    ]
    assert section.facts[0].value == "US$ 1.513,84"
    assert len(section.items) == 2
    assert section.more == 2  # top 3 + "Outros"
    assert not digest.alert
    assert not digest.partial


def test_anomaly_digest_marks_alert_and_carries_explanation() -> None:
    digest = anomaly_digest(samples.anomalies(partial=True), max_items=5)
    assert digest.alert
    assert digest.partial
    first = digest.sections[0].items[0]
    assert first.text.startswith(
        "Amazon Simple Storage Service, 19/12/2026 a 21/12/2026: +US$ 330,00"
    )
    assert first.detail is not None
    assert "PutBucketReplication" in first.detail
    assert digest.notes == ("Cost Anomaly Detection indisponível: timeout",)
    assert digest.headline == "FinOps AWS — anomalias (atenção, parcial)"


def test_waste_digest_masks_account() -> None:
    digest = waste_digest(samples.waste(), max_items=5)
    item = digest.sections[0].items[0]
    assert item.detail == "****3333 / us-east-1"
    assert "111122223333" not in digest.model_dump_json()


def test_run_digest_lists_failures_and_is_partial() -> None:
    digest = run_digest(samples.failed_run(), max_items=5)
    assert [section.key for section in digest.sections] == ["costs", "failures"]
    assert digest.partial
    assert not digest.alert
    assert digest.sections[1].items[0].text == "Anomalias: Cost Explorer: ThrottlingException"
    assert digest.title == "FinOps AWS — resumo diário"


def test_run_values_only_for_parts_that_ran() -> None:
    values = run_values(samples.costs(), None, samples.waste())
    assert values["cost_total"] == "US$ 1.513,84"
    assert values["svc[0].name"] == samples.EC2
    assert values["waste_count"] == "2"
    assert not any(key.startswith("anomaly") for key in values)
