"""Configuração (SPEC §8).

O arquivo YAML guarda só **nomes** de variáveis de ambiente para segredos
(`*_env`), nunca os valores. O caminho do arquivo vem, nesta ordem, do argumento,
de `SECFORGE_FINOPS_CONFIG` ou de `~/.secforge-finops/finops.yaml`.
"""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from secforge_finops.analysis.prices import DEFAULT_PRICES
from secforge_finops.models import PLAYBOOK_IDS, AccountId, CurrencyCode, Region

CONFIG_ENV = "SECFORGE_FINOPS_CONFIG"
HOME_ENV = "SECFORGE_FINOPS_HOME"
FX_RATE_ENV = "SECFORGE_FINOPS_FX_RATE"
STATE_DIR = Path.home() / ".secforge-finops"
DEFAULT_CONFIG_PATH = STATE_DIR / "finops.yaml"


def state_dir() -> Path:
    """Diretório de estado local (cache, planos, auditoria). `SECFORGE_FINOPS_HOME` sobrepõe."""
    from_env = os.environ.get(HOME_ENV)
    return Path(from_env) if from_env else STATE_DIR


MAX_CONFIG_BYTES = 256 * 1024

EnvVarName = Annotated[str, StringConstraints(pattern=r"^[A-Z_][A-Z0-9_]*$")]


class ConfigError(Exception):
    """Configuração ausente, malformada ou inválida. A mensagem é acionável."""


class _Section(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AwsConfig(_Section):
    profile: str | None = None
    reader_role_name: str = "secforge-finops-reader"
    executor_role_name: str = "secforge-finops-executor"
    executor_external_id_env: EnvVarName = "SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID"
    regions: tuple[Region, ...] = ("us-east-1",)
    accounts: tuple[AccountId, ...] | Literal["auto"] = ()
    ce_max_calls_per_run: int = Field(default=50, ge=1, le=1000)
    cloudwatch_max_metrics_per_run: int = Field(default=2000, ge=0, le=100_000)

    @field_validator("regions")
    @classmethod
    def _non_empty(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            msg = "informe pelo menos uma região"
            raise ValueError(msg)
        return value


class CurrencyConfig(_Section):
    display: CurrencyCode = "USD"
    rate_source: Literal["manual", "env"] = "manual"
    manual_rate: Decimal | None = Field(default=None, gt=0)

    @field_validator("manual_rate", mode="before")
    @classmethod
    def _rate_as_text(cls, value: Any) -> Any:
        # YAML transforma 5.4 em float; convertemos pelo texto para não herdar erro binário.
        if isinstance(value, float):
            return Decimal(str(value))
        return value


CostMetric = Literal[
    "UnblendedCost", "NetUnblendedCost", "AmortizedCost", "NetAmortizedCost", "BlendedCost"
]


class ReportConfig(_Section):
    top_n_services: int = Field(default=10, ge=1, le=100)
    cost_allocation_tags: tuple[str, ...] = ()
    cost_metric: CostMetric = "UnblendedCost"
    # RECORD_TYPE excluídos do relatório (SPEC §6). Tax fica: é custo real.
    exclude_record_types: tuple[str, ...] = ("Credit", "Refund")
    timezone: str = "America/Sao_Paulo"

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            msg = f"fuso horário desconhecido: {value!r}"
            raise ValueError(msg) from exc
        return value


class AnomaliesConfig(_Section):
    min_impact_usd: Decimal = Field(default=Decimal(20), ge=0)
    min_impact_pct: Decimal = Field(default=Decimal(15), ge=0)
    lookback_days: int = Field(default=30, ge=7, le=365)
    # Dias fechados mais recentes avaliados contra a baseline dos anteriores.
    detection_days: int = Field(default=3, ge=1, le=14)
    # Limite do z-score robusto (Iglewicz e Hoaglin sugerem 3,5).
    z_threshold: Decimal = Field(default=Decimal("3.5"), gt=0)
    # Anomalias explicadas pelo LLM por execução (cada uma custa chamadas e tokens).
    max_explained: int = Field(default=5, ge=0, le=20)
    cloudtrail_max_events: int = Field(default=50, ge=0, le=500)

    @field_validator("min_impact_usd", "min_impact_pct", "z_threshold", mode="before")
    @classmethod
    def _as_text(cls, value: Any) -> Any:
        return Decimal(str(value)) if isinstance(value, float) else value


class WasteConfig(_Section):
    snapshot_max_age_days: int = Field(default=90, ge=1)
    ebs_unattached_min_days: int = Field(default=7, ge=0)
    ec2_idle_cpu_pct: Decimal = Field(default=Decimal(3), ge=0, le=100)
    ec2_idle_days: int = Field(default=14, ge=1, le=90)
    min_savings_usd: Decimal = Field(default=Decimal(10), ge=0)
    # Sobrescreve preços de referência (analysis/prices.py, ADR-0009), em USD.
    prices: dict[str, Decimal] = Field(default_factory=dict)

    @field_validator("prices", mode="before")
    @classmethod
    def _prices_as_text(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return {k: Decimal(str(v)) if isinstance(v, float) else v for k, v in value.items()}
        return value

    @field_validator("prices")
    @classmethod
    def _known_prices(cls, value: dict[str, Decimal]) -> dict[str, Decimal]:
        unknown = sorted(set(value) - set(DEFAULT_PRICES))
        if unknown:
            msg = f"preços desconhecidos: {', '.join(unknown)}"
            raise ValueError(msg)
        if any(price < 0 for price in value.values()):
            msg = "preços não podem ser negativos"
            raise ValueError(msg)
        return value


class RemediationConfig(_Section):
    enabled: bool = False
    enabled_playbooks: tuple[str, ...] = ("ebs_snapshot_and_delete", "eip_release", "ec2_stop")
    # Caracteres que a AWS aceita em chave de tag; o prefixo aws: é reservado. A chave vai
    # para os templates IAM gerados pelo `init`, então nada de aspas nem quebra de linha.
    protected_tag_key: str = Field(
        default="finops:protected", pattern=r"^[A-Za-z0-9_.:/=+@ -]{1,128}$"
    )
    approval_ttl_hours: int = Field(default=24, ge=1, le=168)
    # Quanto o executor espera o snapshot prévio ficar `completed` antes de apagar o volume.
    snapshot_timeout_minutes: int = Field(default=30, ge=1, le=180)
    # Idade máxima do inventário salvo pelo `waste` para gerar planos a partir dele.
    findings_max_age_hours: int = Field(default=24, ge=1, le=168)
    # `run --weekly` gera planos pendentes dos achados com playbook ligado (e os envia
    # ao Slack com botões, se o canal estiver ligado).
    plan_on_weekly: bool = True
    # Com true, o `slack-listen` executa (com --execute) logo após uma aprovação válida
    # no Slack. Padrão: só aprova; a execução fica no terminal.
    execute_on_slack_approval: bool = False

    @field_validator("protected_tag_key")
    @classmethod
    def _not_reserved(cls, value: str) -> str:
        if value.lower().startswith("aws:"):
            msg = "o prefixo aws: é reservado pela AWS"
            raise ValueError(msg)
        return value

    @field_validator("enabled_playbooks")
    @classmethod
    def _known_playbooks(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = sorted(set(value) - PLAYBOOK_IDS)
        if unknown:
            msg = f"playbooks desconhecidos: {', '.join(unknown)}"
            raise ValueError(msg)
        return value


class ApproversConfig(_Section):
    slack_user_ids: tuple[Annotated[str, StringConstraints(pattern=r"^[UW][A-Z0-9]+$")], ...] = ()


# Endereço simples, sem nome de exibição: evita quebra de cabeçalho (CR/LF) e vírgulas.
EmailAddress = Annotated[
    str, StringConstraints(pattern=r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+$", max_length=254)
]
SlackChannel = Annotated[
    str, StringConstraints(pattern=r"^(#[a-z0-9_.-]{1,80}|[CG][A-Z0-9]{8,12})$")
]


class ConsoleConfig(_Section):
    enabled: bool = True
    """No `run`, o resumo da execução vai para a saída padrão antes dos relatórios."""


class SlackConfig(_Section):
    enabled: bool = False
    channel: SlackChannel = "#finops"
    # Nomes de variáveis de ambiente, não tokens.
    bot_token_env: EnvVarName = "SLACK_BOT_TOKEN"  # noqa: S105
    app_token_env: EnvVarName = "SLACK_APP_TOKEN"  # noqa: S105
    """Só o bot da F8 (Socket Mode) usa; a mensagem da F4 precisa apenas do bot token."""
    timeout_seconds: int = Field(default=15, ge=1, le=120)


class TeamsConfig(_Section):
    enabled: bool = False
    webhook_url_env: EnvVarName = "TEAMS_WEBHOOK_URL"
    """A URL do webhook do Workflows carrega uma assinatura: é segredo."""
    timeout_seconds: int = Field(default=15, ge=1, le=120)


class EmailConfig(_Section):
    enabled: bool = False
    mode: Literal["smtp"] = "smtp"
    """Amazon SES entra pela interface SMTP dele (ADR-0012)."""
    to: tuple[EmailAddress, ...] = ()
    from_: EmailAddress | Literal[""] = Field(default="", alias="from")
    smtp_host_env: EnvVarName = "SMTP_HOST"
    smtp_port: int = Field(default=587, ge=1, le=65535)
    security: Literal["starttls", "ssl"] = "starttls"
    """Sempre cifrado: STARTTLS obrigatório (587) ou TLS direto (465). Sem modo aberto."""
    smtp_username_env: EnvVarName = "SMTP_USERNAME"
    smtp_password_env: EnvVarName = "SMTP_PASSWORD"  # noqa: S105
    subject_prefix: str = Field(default="[FinOps]", max_length=40, pattern=r"^[^\r\n]*$")
    timeout_seconds: int = Field(default=30, ge=1, le=120)

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    @model_validator(mode="after")
    def _recipients_when_enabled(self) -> Self:
        if self.enabled and (not self.to or not self.from_):
            msg = "e-mail habilitado exige 'to' e 'from'"
            raise ValueError(msg)
        return self


class NotificationsConfig(_Section):
    console: ConsoleConfig = ConsoleConfig()
    slack: SlackConfig = SlackConfig()
    teams: TeamsConfig = TeamsConfig()
    email: EmailConfig = EmailConfig()
    max_items: int = Field(default=5, ge=1, le=20)
    """Itens por seção na mensagem; o restante vira "e mais N"."""


class LlmConfig(_Section):
    provider: Literal["anthropic"] = "anthropic"
    model: str = Field(default="claude-opus-5-5", min_length=1, max_length=128)
    """Sobreposto pela variável em `model_env`, se definida."""
    model_env: EnvVarName = "SECFORGE_FINOPS_LLM_MODEL"
    api_key_env: EnvVarName = "ANTHROPIC_API_KEY"
    effort: Literal["low", "medium", "high"] = "medium"
    max_input_tokens_per_run: int = Field(default=60_000, ge=1000)
    timeout_seconds: int = Field(default=120, ge=10, le=600)


class FinOpsConfig(_Section):
    aws: AwsConfig = AwsConfig()
    currency: CurrencyConfig = CurrencyConfig()
    report: ReportConfig = ReportConfig()
    anomalies: AnomaliesConfig = AnomaliesConfig()
    waste: WasteConfig = WasteConfig()
    remediation: RemediationConfig = RemediationConfig()
    approvers: ApproversConfig = ApproversConfig()
    notifications: NotificationsConfig = NotificationsConfig()
    llm: LlmConfig = LlmConfig()


def resolve_config_path(path: Path | None = None) -> Path:
    if path is not None:
        return path
    from_env = os.environ.get(CONFIG_ENV)
    return Path(from_env) if from_env else state_dir() / "finops.yaml"


def load_config(path: Path | None = None) -> FinOpsConfig:
    """Carrega e valida a configuração. Erros viram `ConfigError` legível."""
    resolved = resolve_config_path(path)
    try:
        if resolved.stat().st_size > MAX_CONFIG_BYTES:
            msg = f"{resolved}: arquivo de configuração maior que {MAX_CONFIG_BYTES} bytes"
            raise ConfigError(msg)
        raw = resolved.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        msg = (
            f"configuração não encontrada em {resolved}. "
            "Rode `secforge-finops init` (ou copie config/finops.example.yaml)."
        )
        raise ConfigError(msg) from exc
    except OSError as exc:
        msg = f"{resolved}: não foi possível ler ({exc.strerror})"
        raise ConfigError(msg) from exc

    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        msg = f"{resolved}: YAML inválido ({exc})"
        raise ConfigError(msg) from exc

    if data is None:
        data = {}
    if not isinstance(data, dict):
        msg = f"{resolved}: a raiz do arquivo precisa ser um mapa"
        raise ConfigError(msg)

    try:
        return FinOpsConfig.model_validate(data)
    except ValidationError as exc:
        lines = [f"{resolved}: configuração inválida"]
        for error in exc.errors():
            where = ".".join(str(part) for part in error["loc"]) or "(raiz)"
            lines.append(f"  - {where}: {error['msg']}")
        raise ConfigError("\n".join(lines)) from exc
