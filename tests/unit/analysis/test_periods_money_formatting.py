from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from secforge_finops.analysis.formatting import (
    format_date,
    format_money,
    format_pct,
    format_utc,
    mask_account,
)
from secforge_finops.analysis.money import convert, percent, round_money, total
from secforge_finops.analysis.periods import PeriodError, add_months, report_window
from secforge_finops.models import Money, Period


def p(start: str, end: str) -> Period:
    return Period(start=date.fromisoformat(start), end=date.fromisoformat(end))


class TestPeriods:
    def test_mtd_uses_closed_days_and_forecasts_from_today(self) -> None:
        window = report_window("mtd", date(2026, 12, 22))
        assert window.current == p("2026-12-01", "2026-12-22")
        assert window.previous == p("2026-11-01", "2026-11-22")
        assert window.forecast == p("2026-12-22", "2027-01-01")

    def test_mtd_previous_is_capped_by_shorter_month(self) -> None:
        window = report_window("mtd", date(2026, 3, 31))
        assert window.previous == p("2026-02-01", "2026-03-01")

    def test_mtd_on_first_day_has_no_closed_days(self) -> None:
        with pytest.raises(PeriodError, match="last-month"):
            report_window("mtd", date(2026, 12, 1))

    def test_last_month_across_year(self) -> None:
        window = report_window("last-month", date(2027, 1, 15))
        assert window.current == p("2026-12-01", "2027-01-01")
        assert window.previous == p("2026-11-01", "2026-12-01")
        assert window.forecast is None

    def test_seven_days(self) -> None:
        window = report_window("7d", date(2026, 12, 22))
        assert window.current == p("2026-12-15", "2026-12-22")
        assert window.previous == p("2026-12-08", "2026-12-15")

    def test_add_months(self) -> None:
        assert add_months(date(2026, 1, 31), -1) == date(2025, 12, 1)
        assert add_months(date(2026, 12, 5), 1) == date(2027, 1, 1)


class TestMoney:
    def test_round_half_even(self) -> None:
        assert round_money(Money(amount=Decimal("0.125"))).amount == Decimal("0.12")
        assert round_money(Money(amount=Decimal("0.135"))).amount == Decimal("0.14")

    def test_total_is_exact(self) -> None:
        values = [Money(amount=Decimal("0.1"))] * 3
        assert total(values).amount == Decimal("0.3")

    def test_convert(self) -> None:
        assert convert(Money(amount=Decimal(10)), Decimal("5.4"), "BRL") == Money(
            amount=Decimal("54.0"), currency="BRL"
        )
        with pytest.raises(ValueError, match="positiva"):
            convert(Money(amount=Decimal(1)), Decimal(0), "BRL")

    def test_percent(self) -> None:
        assert percent(Decimal(1), Decimal(4)) == Decimal(25)
        assert percent(Decimal(1), Decimal(0)) is None


class TestFormatting:
    @pytest.mark.parametrize(
        ("amount", "currency", "expected"),
        [
            ("1234.5", "USD", "US$ 1.234,50"),
            ("0.004", "USD", "< US$ 0,01"),
            ("0", "USD", "US$ 0,00"),
            ("-0.004", "USD", "-< US$ 0,01"),
            ("-12.345", "BRL", "-R$ 12,34"),
            ("1000000", "EUR", "€ 1.000.000,00"),
            ("7", "JPY", "JPY 7,00"),
        ],
    )
    def test_money(self, amount: str, currency: str, expected: str) -> None:
        assert format_money(Money(amount=Decimal(amount), currency=currency)) == expected

    def test_signed_money(self) -> None:
        assert format_money(Money(amount=Decimal("3.2")), signed=True) == "+US$ 3,20"
        # Achado do teste do operador: fração de centavo não vira "US$ 0,00" ao lado de um %.
        assert format_money(Money(amount=Decimal("0.001")), signed=True) == "+< US$ 0,01"
        assert format_money(Money(amount=Decimal("0")), signed=True) == "US$ 0,00"

    def test_utc(self) -> None:
        moment = datetime(2026, 12, 24, 13, 7, 41, 284028, tzinfo=timezone(timedelta(hours=-3)))
        assert format_utc(moment) == "24/12/2026 16:07 UTC"

    def test_pct(self) -> None:
        assert format_pct(Decimal("23.456"), signed=True) == "+23,5%"
        assert format_pct(Decimal("-0.04"), signed=True) == "0,0%"
        assert format_pct(None) == "—"

    def test_date_and_mask(self) -> None:
        assert format_date(date(2026, 12, 1)) == "01/12/2026"
        assert mask_account("111122223333") == "****3333"
