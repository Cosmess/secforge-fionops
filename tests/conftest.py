"""Fixtures compartilhadas. Nenhuma toca a AWS real: clientes boto3 com credenciais
falsas e `botocore.stub.Stubber`, que falha se uma chamada não foi prevista."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import boto3
import pytest
from botocore.stub import Stubber

from secforge_finops.aws.budget import CallBudget, PaidApi
from secforge_finops.cache.store import CacheStore

if TYPE_CHECKING:
    from mypy_boto3_ce import CostExplorerClient

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
ACCOUNT = "111122223333"


class FakeClock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def fake_session() -> boto3.session.Session:
    return boto3.session.Session(
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        region_name="us-east-1",
    )


@pytest.fixture(autouse=True)
def _isolated_aws_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Garante que nenhum teste use profile, credencial, chave de LLM ou estado real."""
    for var in ("AWS_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "aws-config-inexistente"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "aws-creds-inexistente"))
    monkeypatch.setenv("SECFORGE_FINOPS_HOME", str(tmp_path / "home"))
    # Sem isso, a cadeia de credenciais do botocore tenta o IMDS (169.254.169.254).
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.delenv("SECFORGE_FINOPS_CONFIG", raising=False)
    monkeypatch.delenv("SECFORGE_FINOPS_FX_RATE", raising=False)
    # Nenhum teste chama a API do LLM (SPEC §15).
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("SECFORGE_FINOPS_LLM_MODEL", raising=False)


class NetworkBlockedError(AssertionError):
    """Um teste tentou abrir conexão de rede."""


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nenhum teste abre conexão de rede (SPEC §15). Socket Unix (local) continua livre."""
    real_connect = socket.socket.connect

    def guarded(self: socket.socket, address: object) -> None:
        if self.family == getattr(socket, "AF_UNIX", None):
            real_connect(self, address)  # type: ignore[arg-type]
            return
        msg = f"teste tentou conectar em {address!r}"
        raise NetworkBlockedError(msg)

    monkeypatch.setattr(socket.socket, "connect", guarded)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def budget() -> CallBudget:
    return CallBudget(limits={PaidApi.COST_EXPLORER: 50, PaidApi.CLOUDWATCH_METRICS: 100})


@pytest.fixture
def cache(tmp_path: Path, clock: FakeClock) -> Iterator[CacheStore]:
    store = CacheStore(tmp_path / "cache.db", clock=clock)
    yield store
    store.close()


@pytest.fixture
def ce() -> Iterator[tuple[CostExplorerClient, Stubber]]:
    client = fake_session().client("ce", region_name="us-east-1")
    with Stubber(client) as stubber:
        yield client, stubber
        stubber.assert_no_pending_responses()


def ce_result(
    start: str,
    end: str,
    *,
    total: str | None = None,
    groups: dict[str, str] | None = None,
    estimated: bool = False,
    metric: str = "UnblendedCost",
) -> dict[str, object]:
    """Monta um item de `ResultsByTime` como a Cost Explorer devolve."""
    result: dict[str, object] = {
        "TimePeriod": {"Start": start, "End": end},
        "Total": {},
        "Groups": [],
        "Estimated": estimated,
    }
    if total is not None:
        result["Total"] = {metric: {"Amount": total, "Unit": "USD"}}
    if groups is not None:
        result["Groups"] = [
            {"Keys": [key], "Metrics": {metric: {"Amount": amount, "Unit": "USD"}}}
            for key, amount in groups.items()
        ]
    return result
