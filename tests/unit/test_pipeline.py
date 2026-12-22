from __future__ import annotations

from decimal import Decimal

import pytest

from secforge_finops.config import FinOpsConfig
from secforge_finops.pipeline import ReportError, parse_group, resolve_fx_rate


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("service", ("service", None)),
        ("account", ("account", None)),
        ("region", ("region", None)),
        ("tag:cost-center", ("tag", "cost-center")),
    ],
)
def test_parse_group(value: str, expected: tuple[str, str | None]) -> None:
    assert parse_group(value) == expected


@pytest.mark.parametrize("value", ["tag:", "SERVICE", "usage_type", ""])
def test_parse_group_rejects(value: str) -> None:
    with pytest.raises(ReportError):
        parse_group(value)


def cfg(currency: dict[str, object]) -> FinOpsConfig:
    return FinOpsConfig.model_validate({"currency": currency})


def test_fx_usd_needs_no_rate() -> None:
    assert resolve_fx_rate(cfg({"display": "USD"})) == (None, ())


def test_fx_manual() -> None:
    assert resolve_fx_rate(cfg({"display": "BRL", "manual_rate": "5.4"})) == (Decimal("5.4"), ())


def test_fx_missing_rate_warns() -> None:
    rate, warnings = resolve_fx_rate(cfg({"display": "BRL"}))
    assert rate is None
    assert "currency.manual_rate" in warnings[0]


def test_fx_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECFORGE_FINOPS_FX_RATE", "5.55")
    assert resolve_fx_rate(cfg({"display": "BRL", "rate_source": "env"}))[0] == Decimal("5.55")


@pytest.mark.parametrize("raw", ["abc", "-1", "0", "NaN", "Infinity"])
def test_fx_bad_env_is_ignored_with_warning(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("SECFORGE_FINOPS_FX_RATE", raw)
    rate, warnings = resolve_fx_rate(cfg({"display": "BRL", "rate_source": "env"}))
    assert rate is None
    assert warnings
