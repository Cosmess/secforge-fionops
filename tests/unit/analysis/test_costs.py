from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from secforge_finops.analysis.costs import ReportData, build_report, group_key, summarize
from secforge_finops.models import CostRecord, Money, Period
from tests.conftest import NOW

CUR = Period(start=date(2026, 12, 1), end=date(2026, 12, 22))
PREV = Period(start=date(2026, 11, 1), end=date(2026, 11, 22))


def rec(service: str | None, amount: str, period: Period = CUR, **extra: object) -> CostRecord:
    return CostRecord.model_validate(
        {"period": period, "amount": {"amount": amount}, "service": service, **extra}
    )


def report(
    current: list[CostRecord], previous: list[CostRecord], top_n: int = 10, **kw: Any
) -> ReportData:
    args: dict[str, Any] = {
        "generated_at": NOW,
        "timezone": "America/Sao_Paulo",
        "period_name": "mtd",
        "period": CUR,
        "previous_period": PREV,
        "current_records": current,
        "previous_records": previous,
        "group": "service",
        "tag_key": None,
        "top_n": top_n,
        "metric": "UnblendedCost",
        "excluded_record_types": ("Credit", "Refund"),
        "accounts_filter": "all",
        "display_currency": "USD",
        "fx_rate": None,
    }
    args.update(kw)
    return build_report(**args)


def test_group_keys_with_missing_values() -> None:
    assert group_key(rec(None, "1"), "service") == "(sem serviço)"
    assert group_key(rec("x", "1"), "region") == "(global)"
    assert group_key(rec("x", "1", tags={"team": "a"}), "tag", "team") == "a"
    assert group_key(rec("x", "1"), "tag", "team") == "(sem tag)"
    with pytest.raises(ValueError, match="tag_key"):
        group_key(rec("x", "1"), "tag")


def test_summarize_sums_daily_rows_exactly() -> None:
    rows = [rec("EC2", "0.1"), rec("EC2", "0.2"), rec("S3", "1")]
    assert summarize(rows, "service") == {
        "EC2": Money(amount=Decimal("0.3")),
        "S3": Money(amount=Decimal(1)),
    }


def test_totals_deltas_and_shares() -> None:
    data = report(
        [rec("EC2", "75"), rec("S3", "25")],
        [rec("EC2", "50", PREV), rec("S3", "30", PREV)],
    )
    assert data.total.amount == Decimal(100)
    assert data.previous_total.amount == Decimal(80)
    assert data.delta.amount == Decimal(20)
    assert data.delta_pct == Decimal(25)
    ec2 = data.lines[0]
    assert (ec2.key, ec2.delta.amount, ec2.delta_pct, ec2.share_pct) == (
        "EC2",
        Decimal(25),
        Decimal(50),
        Decimal(75),
    )


def test_top_n_and_others() -> None:
    current = [rec(f"svc{i}", str(10 - i)) for i in range(5)]
    data = report(current, [], top_n=2)
    assert [line.key for line in data.lines] == ["svc0", "svc1", "Outros"]
    assert data.lines[-1].amount.amount == Decimal(8 + 7 + 6)
    assert data.others_count == 3
    assert sum(line.amount.amount for line in data.lines) == data.total.amount


def test_service_only_in_previous_period_shows_drop() -> None:
    data = report([rec("EC2", "10")], [rec("EC2", "10", PREV), rec("Redshift", "40", PREV)])
    redshift = next(line for line in data.lines if line.key == "Redshift")
    assert redshift.amount.amount == 0
    assert redshift.delta.amount == Decimal(-40)
    assert redshift.delta_pct == Decimal(-100)


def test_new_service_has_no_percentage() -> None:
    data = report([rec("Bedrock", "5")], [])
    assert data.lines[0].delta_pct is None
    assert data.delta_pct is None


def test_month_end_estimate_adds_forecast() -> None:
    data = report([rec("EC2", "100")], [], forecast_remaining=Money(amount=Decimal("45.5")))
    assert data.month_end_estimate == Money(amount=Decimal("145.5"))


def test_estimated_flag_and_empty_period() -> None:
    assert report([rec("EC2", "1", estimated=True)], []).estimated is True
    empty = report([], [])
    assert empty.total.amount == 0
    assert empty.lines == ()


def test_mixed_currencies_are_rejected() -> None:
    brl = CostRecord.model_validate(
        {"period": CUR, "amount": {"amount": "1", "currency": "BRL"}, "service": "x"}
    )
    with pytest.raises(ValueError, match="moedas diferentes"):
        report([rec("EC2", "1"), brl], [])
