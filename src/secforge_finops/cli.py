"""CLI `secforge-finops` (SPEC §9).

Códigos de saída estáveis (`secforge_finops.models.ExitCode`):

- 0: ok, nada acima do limite
- 1: erro de execução (AWS, configuração, rede)
- 2: erro de uso (gerado pelo Typer)
- 3: concluiu com anomalia ou finding acima do limite
- 4: concluiu parcialmente (algum collector, conta ou canal falhou)

Os comandos de cada fase entram aqui à medida que são entregues; ver ROADMAP.md.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from secforge_finops import __version__
from secforge_finops.config import ConfigError, load_config, resolve_config_path
from secforge_finops.models import ExitCode

app = typer.Typer(
    name="secforge-finops",
    help="Agente de FinOps para AWS: custos, anomalias, desperdício e remediação aprovada.",
    no_args_is_help=True,
    add_completion=False,
)
config_app = typer.Typer(help="Configuração (finops.yaml).", no_args_is_help=True)
app.add_typer(config_app, name="config")


@app.command()
def version() -> None:
    """Mostra a versão instalada."""
    typer.echo(f"secforge-finops {__version__}")


@config_app.command("validate")
def config_validate(
    path: Annotated[
        Path | None,
        typer.Option(
            "--path",
            "-p",
            help=(
                "Arquivo a validar. Padrão: $SECFORGE_FINOPS_CONFIG "
                "ou ~/.secforge-finops/finops.yaml."
            ),
            dir_okay=False,
        ),
    ] = None,
) -> None:
    """Valida o arquivo de configuração sem acessar a AWS."""
    resolved = resolve_config_path(path)
    try:
        config = load_config(resolved)
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(ExitCode.ERROR) from exc

    accounts = config.aws.accounts
    accounts_text = accounts if isinstance(accounts, str) else (len(accounts) or "conta atual")
    typer.echo(f"{resolved}: configuração válida")
    typer.echo(f"  regiões: {', '.join(config.aws.regions)}")
    typer.echo(f"  contas: {accounts_text}")
    typer.echo(f"  remediação: {'ligada' if config.remediation.enabled else 'desligada'}")


def main() -> None:
    app()
