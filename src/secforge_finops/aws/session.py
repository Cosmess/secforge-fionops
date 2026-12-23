"""Sessões AWS de leitura (SPEC §5, regra 1, e §7.1).

Este módulo só cria sessões da identidade **reader**. A role executor é
assumida exclusivamente em `remediation/executor.py`, após aprovação válida.

- Custos: lidos uma vez pela identidade base (conta de gerenciamento ou com
  acesso delegado ao Billing), com o cliente da Cost Explorer em `us-east-1`.
- Inventário (F2): por conta, assumindo `reader_role_name` em cada conta-membro.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from secforge_finops import __version__
from secforge_finops.config import AwsConfig

if TYPE_CHECKING:
    from mypy_boto3_ce import CostExplorerClient
    from mypy_boto3_sts import STSClient

BILLING_REGION = "us-east-1"
READER_SESSION_NAME = "secforge-finops-reader"
READER_SESSION_SECONDS = 3600

# Modo standard: backoff exponencial com jitter. Reenvia throttling (inclusive o
# LimitExceededException da Cost Explorer) e erros transitórios de rede/5xx.
BOTO_CONFIG = Config(
    retries={"mode": "standard", "max_attempts": 4},
    user_agent_extra=f"secforge-finops/{__version__}",
    connect_timeout=10,
    read_timeout=60,
)

SessionFactory = Callable[..., boto3.session.Session]


class AwsSessionError(Exception):
    """Falha ao obter credenciais ou assumir a role reader. Mensagem acionável."""


class AwsSessions:
    def __init__(
        self,
        config: AwsConfig,
        *,
        session_factory: SessionFactory = boto3.session.Session,
    ) -> None:
        self._config = config
        self._factory = session_factory
        kwargs: dict[str, Any] = {}
        if config.profile:
            kwargs["profile_name"] = config.profile
        try:
            self._base = session_factory(**kwargs)
        except BotoCoreError as exc:
            msg = (
                f"não foi possível abrir o profile {config.profile!r}: {exc}. Crie-o com "
                "`aws configure sso` (ou ajuste aws.profile na configuração)."
            )
            raise AwsSessionError(msg) from exc
        self._caller_account: str | None = None
        self._readers: dict[str, boto3.session.Session] = {}

    @property
    def base(self) -> boto3.session.Session:
        return self._base

    def cost_explorer(self) -> CostExplorerClient:
        return self._base.client("ce", region_name=BILLING_REGION, config=BOTO_CONFIG)

    def _sts(self, session: boto3.session.Session | None = None) -> STSClient:
        return (session or self._base).client("sts", region_name=BILLING_REGION, config=BOTO_CONFIG)

    def caller_account(self) -> str:
        if self._caller_account is None:
            try:
                identity = self._sts().get_caller_identity()
            except NoCredentialsError as exc:
                msg = (
                    "nenhuma credencial AWS encontrada. Configure um profile (de preferência "
                    "SSO) e informe-o em aws.profile, ou exporte AWS_PROFILE."
                )
                raise AwsSessionError(msg) from exc
            except (ClientError, BotoCoreError) as exc:
                msg = f"falha ao identificar a conta (sts:GetCallerIdentity): {exc}"
                raise AwsSessionError(msg) from exc
            self._caller_account = identity["Account"]
        return self._caller_account

    def reader_role_arn(self, account_id: str) -> str:
        return f"arn:aws:iam::{account_id}:role/{self._config.reader_role_name}"

    def reader_session(self, account_id: str) -> boto3.session.Session:
        """Sessão de leitura na conta pedida; a conta atual usa a identidade base."""
        if account_id == self.caller_account():
            return self._base
        if account_id not in self._readers:
            role_arn = self.reader_role_arn(account_id)
            try:
                response = self._sts().assume_role(
                    RoleArn=role_arn,
                    RoleSessionName=READER_SESSION_NAME,
                    DurationSeconds=READER_SESSION_SECONDS,
                )
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "")
                msg = (
                    f"não foi possível assumir {role_arn} ({code}). Confira se a role existe "
                    "na conta (template de `secforge-finops init`) e se a trust policy permite a "
                    "identidade atual."
                )
                raise AwsSessionError(msg) from exc
            creds = response["Credentials"]
            self._readers[account_id] = self._factory(
                aws_access_key_id=creds["AccessKeyId"],
                aws_secret_access_key=creds["SecretAccessKey"],
                aws_session_token=creds["SessionToken"],
            )
        return self._readers[account_id]
