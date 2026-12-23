"""Ambiente de remediação simulado: moto para EC2/STS, inventário e config de teste."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import boto3
import pytest
from moto import mock_aws

from secforge_finops.analysis.waste import consolidate
from secforge_finops.audit.log import AuditLog
from secforge_finops.cache.findings import InventorySnapshot, save_inventory
from secforge_finops.collectors.resource_state import fetch_state
from secforge_finops.config import FinOpsConfig
from secforge_finops.models import Finding, FindingKind, Money, ResourceKind, ResourceState
from secforge_finops.remediation.store import PlanStore

MOTO_ACCOUNT = "123456789012"
REGION = "us-east-1"
AMI = "ami-12c6146b"
EXTERNAL_ID = "ext-id-de-teste"
ENVIRON = {"SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID": EXTERNAL_ID}

ARN_TYPE = {
    FindingKind.EBS_UNATTACHED: "volume",
    FindingKind.EIP_UNASSOCIATED: "elastic-ip",
    FindingKind.EC2_IDLE: "instance",
    FindingKind.SNAPSHOT_OLD: "snapshot",
}


def make_config(**remediation: Any) -> FinOpsConfig:
    settings: dict[str, Any] = {
        "enabled": True,
        "enabled_playbooks": ["ebs_snapshot_and_delete", "eip_release", "ec2_stop"],
    }
    settings.update(remediation)
    return FinOpsConfig.model_validate(
        {
            "aws": {"regions": [REGION]},
            "waste": {"ebs_unattached_min_days": 0, "snapshot_max_age_days": 30},
            "remediation": settings,
        }
    )


def make_finding(kind: FindingKind, resource_id: str, *, savings: str = "8.00") -> Finding:
    if kind is FindingKind.SNAPSHOT_OLD:
        arn = f"arn:aws:ec2:{REGION}::snapshot/{resource_id}"
    else:
        arn = f"arn:aws:ec2:{REGION}:{MOTO_ACCOUNT}:{ARN_TYPE[kind]}/{resource_id}"
    return Finding(
        id=f"{kind.value}:{resource_id}",
        kind=kind,
        title=f"{kind.value} {resource_id}",
        actionable=True,
        account_id=MOTO_ACCOUNT,
        region=REGION,
        resource_arn=arn,
        resource_id=resource_id,
        estimated_monthly_savings=Money(amount=Decimal(savings)),
    )


def inventory_of(findings: list[Finding], now: datetime) -> InventorySnapshot:
    report = consolidate(
        findings,
        min_savings=Money(amount=Decimal(0)),
        generated_at=now,
        timezone="UTC",
        scanned=(f"{MOTO_ACCOUNT}/{REGION}",),
    )
    save_inventory(report, now=now)
    return InventorySnapshot(saved_at=now, report=report)


@dataclass
class Env:
    session: boto3.session.Session
    now: datetime
    store: PlanStore = field(default_factory=PlanStore)
    audit: AuditLog = field(default_factory=AuditLog)

    @property
    def ec2(self) -> Any:
        return self.session.client("ec2", region_name=REGION)

    def reader(self, finding: Finding, kind: ResourceKind) -> ResourceState:
        return fetch_state(self.session, REGION, kind, finding.resource_id or "")

    def volume(self, **tags: str) -> str:
        kwargs: dict[str, Any] = {"Size": 10, "AvailabilityZone": f"{REGION}a"}
        if tags:
            kwargs["TagSpecifications"] = [
                {
                    "ResourceType": "volume",
                    "Tags": [{"Key": k, "Value": v} for k, v in tags.items()],
                }
            ]
        return str(self.ec2.create_volume(**kwargs)["VolumeId"])

    def address(self) -> str:
        return str(self.ec2.allocate_address(Domain="vpc")["AllocationId"])

    def instance(self) -> str:
        reservation = self.ec2.run_instances(
            ImageId=AMI, MinCount=1, MaxCount=1, InstanceType="t3.micro"
        )
        return str(reservation["Instances"][0]["InstanceId"])

    def tag(self, resource_id: str, key: str, value: str) -> None:
        self.ec2.create_tags(Resources=[resource_id], Tags=[{"Key": key, "Value": value}])


@pytest.fixture
def env() -> Iterator[Env]:
    with mock_aws():
        session = boto3.session.Session(
            aws_access_key_id="testing", aws_secret_access_key="testing", region_name=REGION
        )
        # O moto grava horários reais; o relógio de teste anda junto.
        yield Env(session=session, now=datetime.now(UTC) + timedelta(minutes=1))
