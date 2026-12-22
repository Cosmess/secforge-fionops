from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from secforge_finops.config import (
    CONFIG_ENV,
    HOME_ENV,
    ConfigError,
    load_config,
    resolve_config_path,
)

EXAMPLE = Path(__file__).parents[2] / "config" / "finops.example.yaml"


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "finops.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_example_config_is_valid() -> None:
    config = load_config(EXAMPLE)
    assert config.aws.regions == ("us-east-1", "sa-east-1")
    assert config.remediation.enabled is False
    assert config.notifications.email.from_ == ""


def test_empty_file_uses_safe_defaults(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, ""))
    assert config.remediation.enabled is False
    assert config.aws.ce_max_calls_per_run == 50
    assert config.remediation.protected_tag_key == "finops:protected"


def test_missing_file_has_actionable_message(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"finops\.example\.yaml"):
        load_config(tmp_path / "nao-existe.yaml")


def test_invalid_yaml(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="YAML inválido"):
        load_config(write(tmp_path, "aws: [\n"))


def test_root_must_be_mapping(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="mapa"):
        load_config(write(tmp_path, "- a\n- b\n"))


def test_unknown_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"aws\.secret_access_key"):
        load_config(write(tmp_path, "aws:\n  secret_access_key: x\n"))


def test_unknown_playbook_is_rejected(tmp_path: Path) -> None:
    text = "remediation:\n  enabled_playbooks: [ec2_terminate]\n"
    with pytest.raises(ConfigError, match="ec2_terminate"):
        load_config(write(tmp_path, text))


def test_account_ids_and_auto(tmp_path: Path) -> None:
    assert load_config(write(tmp_path, "aws:\n  accounts: auto\n")).aws.accounts == "auto"
    ok = load_config(write(tmp_path, "aws:\n  accounts: ['111122223333']\n"))
    assert ok.aws.accounts == ("111122223333",)
    with pytest.raises(ConfigError, match=r"aws\.accounts"):
        load_config(write(tmp_path, "aws:\n  accounts: ['1234']\n"))


def test_env_var_names_only(tmp_path: Path) -> None:
    text = "llm:\n  api_key_env: sk-ant-valor-colado-por-engano\n"
    with pytest.raises(ConfigError, match=r"llm\.api_key_env"):
        load_config(write(tmp_path, text))


def test_manual_rate_float_becomes_exact_decimal(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "currency:\n  display: BRL\n  manual_rate: 5.4\n"))
    assert config.currency.manual_rate == Decimal("5.4")


def test_email_enabled_requires_recipients(tmp_path: Path) -> None:
    text = "notifications:\n  email:\n    enabled: true\n"
    with pytest.raises(ConfigError, match="'to' e 'from'"):
        load_config(write(tmp_path, text))


def test_oversized_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="maior que"):
        load_config(write(tmp_path, "#" * (256 * 1024 + 1)))


def test_resolve_path_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    explicit = tmp_path / "a.yaml"
    from_env = tmp_path / "b.yaml"
    monkeypatch.setenv(CONFIG_ENV, str(from_env))
    assert resolve_config_path(explicit) == explicit
    assert resolve_config_path() == from_env
    monkeypatch.delenv(CONFIG_ENV)
    monkeypatch.setenv(HOME_ENV, str(tmp_path / "estado"))
    assert resolve_config_path() == tmp_path / "estado" / "finops.yaml"
    monkeypatch.delenv(HOME_ENV)
    assert resolve_config_path().parent.name == ".secforge-finops"
