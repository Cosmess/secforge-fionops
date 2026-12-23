"""`secforge-finops init`: configuração, templates IAM e agendamento (SPEC §16, ADR-0014).

Nada aqui fala com a AWS nem cria recurso: o `init` grava arquivos locais e
imprime os comandos que a pessoa roda, se quiser. Nunca pede chave ou segredo;
credenciais vêm do profile (de preferência SSO) ou do ambiente.
"""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

import yaml

from secforge_finops.config import FinOpsConfig

DEFAULT_PROTECTED_KEY = "finops:protected"
IAM_PACKAGE = "secforge_finops.iam"


class OnboardingError(Exception):
    """Pedido do `init` que não pode ser atendido. Mensagem acionável."""


@dataclass
class Answers:
    profile: str | None = None
    regions: tuple[str, ...] = ("us-east-1",)
    accounts: tuple[str, ...] | str = ()
    display_currency: str = "USD"
    timezone: str = "America/Sao_Paulo"
    cost_allocation_tags: tuple[str, ...] = ()
    protected_tag_key: str = DEFAULT_PROTECTED_KEY
    extra: dict[str, Any] = field(default_factory=dict)


def config_data(answers: Answers) -> dict[str, Any]:
    """Só o que difere dos padrões; o resto fica no exemplo comentado do repositório."""
    data: dict[str, Any] = {
        "aws": {"regions": list(answers.regions)},
        "currency": {"display": answers.display_currency},
        "report": {"timezone": answers.timezone},
        "remediation": {"enabled": False, "protected_tag_key": answers.protected_tag_key},
    }
    if answers.profile:
        data["aws"]["profile"] = answers.profile
    if answers.accounts:
        accounts = answers.accounts
        data["aws"]["accounts"] = accounts if isinstance(accounts, str) else list(accounts)
    if answers.cost_allocation_tags:
        data["report"]["cost_allocation_tags"] = list(answers.cost_allocation_tags)
    if answers.display_currency != "USD":
        data["currency"]["rate_source"] = "env"
    for section, values in answers.extra.items():
        data.setdefault(section, {}).update(values)
    FinOpsConfig.model_validate(data)  # falha aqui, antes de gravar
    return data


HEADER = """\
# SecForge FinOps, gerado por `secforge-finops init`.
# Todas as opções, com comentários: config/finops.example.yaml no repositório.
# Segredos não ficam aqui: os campos *_env guardam só o NOME da variável de ambiente.
"""


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        path.chmod(0o700)


def write_config(path: Path, data: dict[str, Any], *, force: bool) -> None:
    if path.exists() and not force:
        msg = f"{path} já existe; use --force para sobrescrever (o arquivo atual é perdido)."
        raise OnboardingError(msg)
    _private_dir(path.parent)
    text = HEADER + "\n" + yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    path.write_text(text, encoding="utf-8")
    if os.name == "posix":
        path.chmod(0o600)


def _files(root: Traversable, prefix: str = "") -> list[tuple[str, Traversable]]:
    found: list[tuple[str, Traversable]] = []
    for item in sorted(root.iterdir(), key=lambda entry: entry.name):
        name = f"{prefix}{item.name}"
        if item.is_dir():
            if item.name != "__pycache__":
                found.extend(_files(item, f"{name}/"))
        elif not item.name.endswith((".py", ".pyc")):
            found.append((name, item))
    return found


def iam_templates() -> list[tuple[str, str]]:
    """(caminho relativo, conteúdo) dos templates IAM que vêm no pacote."""
    root = resources.files(IAM_PACKAGE)
    return [(name, item.read_text(encoding="utf-8")) for name, item in _files(root)]


def render_iam(destination: Path, protected_tag_key: str) -> list[Path]:
    """Copia os templates com a chave de proteção da config (SPEC §7)."""
    written: list[Path] = []
    for name, text in iam_templates():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text.replace(DEFAULT_PROTECTED_KEY, protected_tag_key), encoding="utf-8")
        written.append(target)
    return written


def _quote(value: str | Path) -> str:
    return shlex.quote(str(value))


def deploy_commands(iam_dir: Path) -> dict[str, str]:
    template = iam_dir / "member-account-roles.yaml"
    return {
        "Uma conta (CloudFormation)": (
            "aws cloudformation deploy --stack-name secforge-finops-roles "
            f"--template-file {_quote(template)} --capabilities CAPABILITY_NAMED_IAM "
            "--parameter-overrides TrustedPrincipalArn=<ARN da identidade que roda a ferramenta>"
        ),
        "Várias contas (StackSet, na conta de gerenciamento)": (
            "aws cloudformation create-stack-set --stack-set-name secforge-finops-roles "
            f"--template-body file://{template} --capabilities CAPABILITY_NAMED_IAM "
            "--permission-model SERVICE_MANAGED "
            "--auto-deployment Enabled=true,RetainStacksOnAccountRemoval=false "
            "--parameters ParameterKey=TrustedPrincipalArn,ParameterValue=<ARN>\n"
            "aws cloudformation create-stack-instances --stack-set-name secforge-finops-roles "
            "--deployment-targets OrganizationalUnitIds=<ou-xxxx> --regions us-east-1"
        ),
        "Terraform": (
            f"cd {_quote(iam_dir / 'terraform')} && terraform init && "
            "terraform apply -var trusted_principal_arn=<ARN>"
        ),
    }


@dataclass(frozen=True)
class Schedule:
    cron: str
    systemd_service: str
    systemd_timer: str
    windows: str


def schedule(executable: str, config_path: Path, *, hour: int = 9) -> Schedule:
    """Linhas para `run --daily` às `hour` horas (horário local da máquina)."""
    command = f"{_quote(executable)} run --daily --config {_quote(config_path)}"
    log = config_path.parent / "run.log"
    # schtasks /TR recebe o comando entre aspas; as aspas internas vão com barra invertida.
    windows_command = f'\\"{executable}\\" run --daily --config \\"{config_path}\\"'
    return Schedule(
        cron=f"0 {hour} * * * {command} >> {_quote(log)} 2>&1",
        systemd_service=(
            "[Unit]\nDescription=SecForge FinOps - execução diária\n"
            "After=network-online.target\nWants=network-online.target\n\n"
            "[Service]\nType=oneshot\n"
            f"ExecStart={command}\n"
            "# Códigos 3 (alerta) e 4 (parcial) não são falha do serviço.\n"
            "SuccessExitStatus=3 4\n"
        ),
        systemd_timer=(
            "[Unit]\nDescription=SecForge FinOps - agenda diária\n\n"
            f"[Timer]\nOnCalendar=*-*-* {hour:02d}:00:00\nPersistent=true\n"
            "RandomizedDelaySec=10m\n\n[Install]\nWantedBy=timers.target\n"
        ),
        windows=(
            'schtasks /Create /TN "SecForge FinOps diario" /SC DAILY '
            f'/ST {hour:02d}:00 /TR "{windows_command}"'
        ),
    )
