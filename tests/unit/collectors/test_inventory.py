"""Scanners de desperdício contra uma AWS simulada (moto). Nada sai da máquina."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import boto3
import pytest
from moto import mock_aws

from secforge_finops.analysis.prices import PriceBook
from secforge_finops.aws.budget import BudgetExceededError, CallBudget, PaidApi
from secforge_finops.collectors.inventory.base import ScanContext
from secforge_finops.collectors.inventory.ebs import scan_unattached_volumes
from secforge_finops.collectors.inventory.ec2_idle import scan_idle_instances
from secforge_finops.collectors.inventory.eip import scan_unassociated_eips
from secforge_finops.collectors.inventory.elb import scan_load_balancers_without_targets
from secforge_finops.collectors.inventory.nat import scan_idle_nat_gateways
from secforge_finops.collectors.inventory.snapshots import scan_old_snapshots
from secforge_finops.config import WasteConfig
from secforge_finops.models import Finding, FindingKind
from tests.conftest import FakeClock

MOTO_ACCOUNT = "123456789012"
REGION = "us-east-1"
AMI = "ami-12c6146b"  # AMI pública que o moto já conhece

MakeCtx = Callable[..., ScanContext]


@pytest.fixture
def session() -> Iterator[boto3.session.Session]:
    with mock_aws():
        yield boto3.session.Session(
            aws_access_key_id="testing", aws_secret_access_key="testing", region_name=REGION
        )


@pytest.fixture
def make_ctx(session: boto3.session.Session) -> MakeCtx:
    def factory(*, days_ahead: int = 0, metrics_budget: int = 100, **waste: Any) -> ScanContext:
        # O moto grava horários reais; o relógio avança para "envelhecer" os recursos.
        clock = FakeClock(datetime.now(UTC) + timedelta(days=days_ahead))
        return ScanContext(
            account_id=MOTO_ACCOUNT,
            region=REGION,
            session=session,
            budget=CallBudget(
                limits={PaidApi.COST_EXPLORER: 0, PaidApi.CLOUDWATCH_METRICS: metrics_budget}
            ),
            clock=clock,
            waste=WasteConfig(**waste),
            protected_tag_key="finops:protected",
            prices=PriceBook(),
        )

    return factory


def ec2(session: boto3.session.Session) -> Any:
    return session.client("ec2", region_name=REGION)


def by_id(findings: list[Finding], resource_id: str) -> Finding:
    return next(f for f in findings if f.resource_id == resource_id)


def tag(key: str, value: str, resource: str = "volume") -> list[dict[str, Any]]:
    return [{"ResourceType": resource, "Tags": [{"Key": key, "Value": value}]}]


class TestEbs:
    def test_unattached_volume_with_savings(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        volume = ec2(session).create_volume(
            Size=100, AvailabilityZone="us-east-1a", VolumeType="gp3"
        )
        findings = scan_unattached_volumes(make_ctx(days_ahead=30))
        assert len(findings) == 1
        finding = findings[0]
        assert finding.kind is FindingKind.EBS_UNATTACHED
        assert finding.actionable
        assert finding.resource_arn == (
            f"arn:aws:ec2:{REGION}:{MOTO_ACCOUNT}:volume/{volume['VolumeId']}"
        )
        assert finding.estimated_monthly_savings is not None
        assert finding.estimated_monthly_savings.amount == Decimal("8.00")

    def test_attached_volume_is_ignored(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        client = ec2(session)
        instance = client.run_instances(ImageId=AMI, MinCount=1, MaxCount=1)["Instances"][0]
        volume = client.create_volume(
            Size=10, AvailabilityZone=instance["Placement"]["AvailabilityZone"]
        )
        client.attach_volume(
            VolumeId=volume["VolumeId"], InstanceId=instance["InstanceId"], Device="/dev/sdf"
        )
        assert scan_unattached_volumes(make_ctx(days_ahead=30)) == []

    def test_recent_volume_is_blocked(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        ec2(session).create_volume(Size=10, AvailabilityZone="us-east-1a")
        finding = scan_unattached_volumes(make_ctx(days_ahead=1))[0]
        assert not finding.actionable
        assert "menos de 7 dias" in finding.blockers[0]

    def test_protected_volume_is_blocked(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        ec2(session).create_volume(
            Size=10,
            AvailabilityZone="us-east-1a",
            TagSpecifications=tag("finops:protected", "true"),
        )
        finding = scan_unattached_volumes(make_ctx(days_ahead=30))[0]
        assert not finding.actionable
        assert finding.blockers == ("protegido pela tag finops:protected=true",)


class TestSnapshots:
    def snapshot(self, session: boto3.session.Session, **kwargs: Any) -> str:
        client = ec2(session)
        volume = client.create_volume(Size=50, AvailabilityZone="us-east-1a")
        return str(client.create_snapshot(VolumeId=volume["VolumeId"], **kwargs)["SnapshotId"])

    def test_old_snapshot(self, session: boto3.session.Session, make_ctx: MakeCtx) -> None:
        snapshot_id = self.snapshot(session)
        finding = by_id(scan_old_snapshots(make_ctx(days_ahead=120)), snapshot_id)
        assert finding.actionable
        assert finding.estimated_monthly_savings is not None
        assert finding.estimated_monthly_savings.amount == Decimal("2.50")

    def test_recent_snapshot_is_ignored(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        snapshot_id = self.snapshot(session)
        found = {f.resource_id for f in scan_old_snapshots(make_ctx(days_ahead=10))}
        assert snapshot_id not in found

    def test_snapshot_behind_ami_is_blocked(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        client = ec2(session)
        image_id = client.register_image(Name="imagem-propria", RootDeviceName="/dev/xvda")[
            "ImageId"
        ]
        # O moto cria o snapshot da AMI por conta própria; é esse que deve ser bloqueado.
        image = client.describe_images(ImageIds=[image_id])["Images"][0]
        snapshot_id = image["BlockDeviceMappings"][0]["Ebs"]["SnapshotId"]
        finding = by_id(scan_old_snapshots(make_ctx(days_ahead=120)), snapshot_id)
        assert "usado por uma AMI registrada" in finding.blockers
        assert not finding.actionable

    def test_backup_and_dlm_snapshots_are_blocked(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        self.snapshot(
            session,
            TagSpecifications=tag("aws:backup:source-resource", "vol-1", "snapshot"),
        )
        self.snapshot(
            session,
            TagSpecifications=tag("aws:dlm:lifecycle-policy-id", "policy-1", "snapshot"),
        )
        blockers = {b for f in scan_old_snapshots(make_ctx(days_ahead=120)) for b in f.blockers}
        assert "criado pelo AWS Backup (gerencie pelo vault)" in blockers
        assert "gerenciado pelo Data Lifecycle Manager" in blockers

    def test_shared_snapshot_is_blocked(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        snapshot_id = self.snapshot(session)
        ec2(session).modify_snapshot_attribute(
            SnapshotId=snapshot_id,
            Attribute="createVolumePermission",
            OperationType="add",
            UserIds=["444455556666"],
        )
        finding = by_id(scan_old_snapshots(make_ctx(days_ahead=120)), snapshot_id)
        assert "compartilhado com outras contas" in finding.blockers


class TestEip:
    def test_free_eip(self, session: boto3.session.Session, make_ctx: MakeCtx) -> None:
        ec2(session).allocate_address(Domain="vpc")
        finding = scan_unassociated_eips(make_ctx())[0]
        assert finding.actionable
        assert finding.estimated_monthly_savings is not None
        assert finding.estimated_monthly_savings.amount == Decimal("3.650")

    def test_associated_eip_and_nat_eip_are_ignored(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        client = ec2(session)
        instance = client.run_instances(ImageId=AMI, MinCount=1, MaxCount=1)["Instances"][0]
        allocation = client.allocate_address(Domain="vpc")["AllocationId"]
        client.associate_address(AllocationId=allocation, InstanceId=instance["InstanceId"])
        vpc = client.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
        subnet = client.create_subnet(VpcId=vpc, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
        client.create_nat_gateway(
            SubnetId=subnet, AllocationId=client.allocate_address(Domain="vpc")["AllocationId"]
        )
        assert scan_unassociated_eips(make_ctx()) == []


def put_cpu(
    session: boto3.session.Session, instance_id: str, value: float, days: int, now: datetime
) -> None:
    cloudwatch = session.client("cloudwatch", region_name=REGION)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for day in range(1, days + 1):
        cloudwatch.put_metric_data(
            Namespace="AWS/EC2",
            MetricData=[
                {
                    "MetricName": "CPUUtilization",
                    "Dimensions": [{"Name": "InstanceId", "Value": instance_id}],
                    "Timestamp": midnight - timedelta(days=day) + timedelta(hours=3),
                    "Value": value,
                }
            ],
        )


class TestEc2Idle:
    def run(self, session: boto3.session.Session, **kwargs: Any) -> str:
        instance = ec2(session).run_instances(
            ImageId=AMI, MinCount=1, MaxCount=1, InstanceType="t3.micro", **kwargs
        )["Instances"][0]
        return str(instance["InstanceId"])

    def test_idle_instance_is_actionable_and_charges_metrics(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        ctx = make_ctx()
        idle = self.run(session)
        busy = self.run(session)
        put_cpu(session, idle, 1.0, 14, ctx.clock())
        put_cpu(session, busy, 40.0, 14, ctx.clock())
        findings = scan_idle_instances(ctx)
        assert [f.resource_id for f in findings] == [idle]
        assert findings[0].actionable
        assert findings[0].estimated_monthly_savings is None
        assert ctx.budget.used[PaidApi.CLOUDWATCH_METRICS] == 2

    def test_instance_without_enough_data_is_not_idle(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        ctx = make_ctx()
        put_cpu(session, self.run(session), 1.0, 5, ctx.clock())
        assert scan_idle_instances(ctx) == []

    @pytest.mark.parametrize(
        ("kwargs", "reason"),
        [
            (
                {"TagSpecifications": tag("aws:autoscaling:groupName", "web", "instance")},
                "Auto Scaling Group",
            ),
            ({"TagSpecifications": tag("eks:cluster-name", "prod", "instance")}, "EKS"),
            ({"InstanceMarketOptions": {"MarketType": "spot"}}, "spot"),
            ({"TagSpecifications": tag("finops:protected", "true", "instance")}, "protegido"),
        ],
    )
    def test_blocked_instances(
        self,
        session: boto3.session.Session,
        make_ctx: MakeCtx,
        kwargs: dict[str, Any],
        reason: str,
    ) -> None:
        ctx = make_ctx()
        put_cpu(session, self.run(session, **kwargs), 0.5, 14, ctx.clock())
        finding = scan_idle_instances(ctx)[0]
        assert not finding.actionable
        assert any(reason in blocker for blocker in finding.blockers)

    def test_instance_store_type_is_blocked(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        ctx = make_ctx()
        instance = ec2(session).run_instances(
            ImageId=AMI, MinCount=1, MaxCount=1, InstanceType="m5d.large"
        )["Instances"][0]
        put_cpu(session, instance["InstanceId"], 0.5, 14, ctx.clock())
        finding = scan_idle_instances(ctx)[0]
        assert any("instance store" in blocker for blocker in finding.blockers)

    def test_stop_protection_is_blocked(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        ctx = make_ctx()
        instance_id = self.run(session)
        ec2(session).modify_instance_attribute(
            InstanceId=instance_id, DisableApiStop={"Value": True}
        )
        put_cpu(session, instance_id, 0.5, 14, ctx.clock())
        finding = scan_idle_instances(ctx)[0]
        assert any("DisableApiStop" in blocker for blocker in finding.blockers)

    def test_metrics_budget_is_enforced_before_the_call(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        self.run(session)
        self.run(session)
        with pytest.raises(BudgetExceededError):
            scan_idle_instances(make_ctx(metrics_budget=1))


class TestNatAndElb:
    def nat(self, session: boto3.session.Session) -> str:
        client = ec2(session)
        vpc = client.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
        subnet = client.create_subnet(VpcId=vpc, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
        allocation = client.allocate_address(Domain="vpc")["AllocationId"]
        return str(
            client.create_nat_gateway(SubnetId=subnet, AllocationId=allocation)["NatGateway"][
                "NatGatewayId"
            ]
        )

    def test_idle_nat_is_waste_without_playbook(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        nat_id = self.nat(session)
        finding = scan_idle_nat_gateways(make_ctx())[0]
        assert finding.resource_id == nat_id
        assert not finding.actionable
        assert finding.blockers == ()
        assert finding.estimated_monthly_savings is not None
        assert finding.estimated_monthly_savings.amount == Decimal("32.850")

    def test_nat_with_traffic_is_ignored(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        ctx = make_ctx()
        nat_id = self.nat(session)
        session.client("cloudwatch", region_name=REGION).put_metric_data(
            Namespace="AWS/NATGateway",
            MetricData=[
                {
                    "MetricName": "BytesOutToDestination",
                    "Dimensions": [{"Name": "NatGatewayId", "Value": nat_id}],
                    "Timestamp": ctx.clock() - timedelta(days=2),
                    "Value": 1024.0,
                }
            ],
        )
        assert scan_idle_nat_gateways(ctx) == []

    def test_alb_without_targets(self, session: boto3.session.Session, make_ctx: MakeCtx) -> None:
        client = ec2(session)
        vpc = client.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
        subnets = [
            client.create_subnet(VpcId=vpc, CidrBlock=cidr, AvailabilityZone=zone)["Subnet"][
                "SubnetId"
            ]
            for cidr, zone in (("10.0.1.0/24", "us-east-1a"), ("10.0.2.0/24", "us-east-1b"))
        ]
        elbv2 = session.client("elbv2", region_name=REGION)
        empty = elbv2.create_load_balancer(Name="vazio", Subnets=subnets)["LoadBalancers"][0]
        used = elbv2.create_load_balancer(Name="usado", Subnets=subnets)["LoadBalancers"][0]
        group = elbv2.create_target_group(Name="tg", Protocol="HTTP", Port=80, VpcId=vpc)[
            "TargetGroups"
        ][0]
        elbv2.create_listener(
            LoadBalancerArn=used["LoadBalancerArn"],
            Protocol="HTTP",
            Port=80,
            DefaultActions=[{"Type": "forward", "TargetGroupArn": group["TargetGroupArn"]}],
        )
        instance = client.run_instances(ImageId=AMI, MinCount=1, MaxCount=1)["Instances"][0]
        elbv2.register_targets(
            TargetGroupArn=group["TargetGroupArn"], Targets=[{"Id": instance["InstanceId"]}]
        )
        findings = scan_load_balancers_without_targets(make_ctx())
        assert [f.resource_id for f in findings] == ["vazio"]
        assert findings[0].resource_arn == empty["LoadBalancerArn"]
        assert not findings[0].actionable

    def test_classic_without_instances(
        self, session: boto3.session.Session, make_ctx: MakeCtx
    ) -> None:
        session.client("elb", region_name=REGION).create_load_balancer(
            LoadBalancerName="antigo",
            Listeners=[{"Protocol": "HTTP", "LoadBalancerPort": 80, "InstancePort": 80}],
            AvailabilityZones=["us-east-1a"],
        )
        finding = scan_load_balancers_without_targets(make_ctx())[0]
        assert finding.resource_id == "antigo"
        assert finding.estimated_monthly_savings is not None
        assert finding.estimated_monthly_savings.amount == Decimal("18.250")


def test_scanner_estimate_records_price_origin(
    session: boto3.session.Session, make_ctx: MakeCtx
) -> None:
    ec2(session).create_volume(Size=10, AvailabilityZone="us-east-1a", VolumeType="gp3")
    (finding,) = scan_unattached_volumes(make_ctx(days_ahead=30))
    assert "ADR-0009" in finding.details["origem_da_estimativa"]
