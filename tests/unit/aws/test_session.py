from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber

from secforge_finops.aws.session import BILLING_REGION, AwsSessionError, AwsSessions
from secforge_finops.config import AwsConfig
from tests.conftest import ACCOUNT

MEMBER = "444455556666"


class StubbedSession(boto3.session.Session):
    """Sessão falsa cujo cliente STS fica sob Stubber; os demais são clientes reais."""

    def __init__(self) -> None:
        super().__init__(
            aws_access_key_id="testing", aws_secret_access_key="testing", region_name="us-east-1"
        )
        self.sts = super().client("sts", region_name=BILLING_REGION)

    def client(self, service_name: str, *args: Any, **kwargs: Any) -> Any:
        if service_name == "sts":
            return self.sts
        return super().client(service_name, *args, **kwargs)  # type: ignore[call-overload]


class RecordingFactory:
    """Devolve sempre a mesma sessão falsa e registra os argumentos recebidos."""

    def __init__(self) -> None:
        self.session = StubbedSession()
        self.stubber = Stubber(self.session.sts)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> boto3.session.Session:
        self.calls.append(kwargs)
        return self.session


def identity() -> dict[str, str]:
    return {"UserId": "AID", "Account": ACCOUNT, "Arn": f"arn:aws:iam::{ACCOUNT}:user/x"}


def test_profile_is_passed_to_session() -> None:
    factory = RecordingFactory()
    AwsSessions(AwsConfig(profile="finops"), session_factory=factory)
    assert factory.calls == [{"profile_name": "finops"}]


def test_cost_explorer_client_is_always_us_east_1() -> None:
    sessions = AwsSessions(AwsConfig(regions=("sa-east-1",)), session_factory=RecordingFactory())
    # O botocore registra a região como "aws-global"; o que importa é o endpoint.
    assert sessions.cost_explorer().meta.endpoint_url == "https://ce.us-east-1.amazonaws.com"


def test_caller_account_is_cached() -> None:
    factory = RecordingFactory()
    factory.stubber.add_response("get_caller_identity", identity())
    with factory.stubber:
        sessions = AwsSessions(AwsConfig(), session_factory=factory)
        assert sessions.caller_account() == ACCOUNT
        assert sessions.caller_account() == ACCOUNT


def test_current_account_uses_base_session_without_assume_role() -> None:
    factory = RecordingFactory()
    factory.stubber.add_response("get_caller_identity", identity())
    with factory.stubber:
        sessions = AwsSessions(AwsConfig(), session_factory=factory)
        assert sessions.reader_session(ACCOUNT) is sessions.base


def test_member_account_assumes_reader_role() -> None:
    factory = RecordingFactory()
    factory.stubber.add_response("get_caller_identity", identity())
    factory.stubber.add_response(
        "assume_role",
        {
            "Credentials": {
                "AccessKeyId": "ASIAFAKEFAKEFAKE0000",
                "SecretAccessKey": "segredo-falso",
                "SessionToken": "token-falso",
                "Expiration": datetime(2026, 12, 22, 13, 0, tzinfo=UTC),
            }
        },
        {
            "RoleArn": f"arn:aws:iam::{MEMBER}:role/secforge-finops-reader",
            "RoleSessionName": "secforge-finops-reader",
            "DurationSeconds": 3600,
        },
    )
    with factory.stubber:
        sessions = AwsSessions(AwsConfig(), session_factory=factory)
        sessions.reader_session(MEMBER)
        sessions.reader_session(MEMBER)  # segunda vez vem do cache, sem novo AssumeRole
    assert factory.calls[-1] == {
        "aws_access_key_id": "ASIAFAKEFAKEFAKE0000",
        "aws_secret_access_key": "segredo-falso",
        "aws_session_token": "token-falso",
    }


def test_never_assumes_the_executor_role() -> None:
    factory = RecordingFactory()
    sessions = AwsSessions(AwsConfig(), session_factory=factory)
    assert "executor" not in sessions.reader_role_arn(MEMBER)


def test_assume_role_failure_is_actionable() -> None:
    factory = RecordingFactory()
    factory.stubber.add_response("get_caller_identity", identity())
    factory.stubber.add_client_error("assume_role", service_error_code="AccessDenied")
    with factory.stubber:
        sessions = AwsSessions(AwsConfig(), session_factory=factory)
        with pytest.raises(AwsSessionError, match="secforge-finops init"):
            sessions.reader_session(MEMBER)


def test_missing_credentials_is_actionable() -> None:
    sessions = AwsSessions(AwsConfig())  # ambiente isolado pelo conftest: sem credenciais
    with pytest.raises(AwsSessionError, match="nenhuma credencial"):
        sessions.caller_account()
