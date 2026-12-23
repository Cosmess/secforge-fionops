"""Estado atual de um recurso, lido com a role reader (SPEC §5, regra 5, e §5.1).

O planner lê antes de criar o plano e o executor lê de novo antes de agir: o
recurso ainda existe? ainda está solto, ocioso ou antigo? as tags mudaram? Os
playbooks decidem com base neste estado, sem chamar a AWS.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from secforge_finops.analysis.blockers import tags_of
from secforge_finops.aws.session import BOTO_CONFIG, AwsSessionError, AwsSessions
from secforge_finops.models import Finding, ResourceKind, ResourceState

NOT_FOUND = {
    "InvalidVolume.NotFound",
    "InvalidAllocationID.NotFound",
    "InvalidAddress.NotFound",
    "InvalidInstanceID.NotFound",
    "InvalidInstanceID.Malformed",
    "InvalidSnapshot.NotFound",
    "InvalidVolumeID.Malformed",
    "InvalidSnapshotID.Malformed",
    "InvalidAllocationID.Malformed",
}
BACKUP_DESCRIPTION = "This snapshot is created by the AWS Backup service"


class ResourceStateError(Exception):
    """Falha ao ler o recurso (que não seja "não existe")."""


def _iso(value: Any) -> str:
    return value.isoformat() if isinstance(value, datetime) else str(value or "")


def _missing(kind: ResourceKind, resource_id: str) -> ResourceState:
    return ResourceState(kind=kind, resource_id=resource_id, exists=False)


def _volume(ec2: Any, volume_id: str) -> ResourceState:
    volumes = ec2.describe_volumes(VolumeIds=[volume_id]).get("Volumes", [])
    if not volumes:
        return _missing("volume", volume_id)
    volume = volumes[0]
    return ResourceState(
        kind="volume",
        resource_id=volume_id,
        exists=True,
        tags=tags_of(volume.get("Tags")),
        attributes={
            "state": str(volume.get("State", "")),
            "size_gb": str(volume.get("Size", "")),
            "volume_type": str(volume.get("VolumeType", "")),
            "created": _iso(volume.get("CreateTime")),
            "attachments": str(len(volume.get("Attachments", []))),
            "multi_attach": str(bool(volume.get("MultiAttachEnabled"))).lower(),
        },
    )


def _address(ec2: Any, allocation_id: str) -> ResourceState:
    addresses = ec2.describe_addresses(AllocationIds=[allocation_id]).get("Addresses", [])
    if not addresses:
        return _missing("address", allocation_id)
    address = addresses[0]
    ptr = ""
    attributes = ec2.describe_addresses_attribute(
        AllocationIds=[allocation_id], Attribute="domain-name"
    ).get("Addresses", [])
    if attributes:
        ptr = str(attributes[0].get("PtrRecord", ""))
    return ResourceState(
        kind="address",
        resource_id=allocation_id,
        exists=True,
        tags=tags_of(address.get("Tags")),
        attributes={
            "public_ip": str(address.get("PublicIp", "")),
            "association_id": str(address.get("AssociationId", "")),
            "network_interface_id": str(address.get("NetworkInterfaceId", "")),
            "instance_id": str(address.get("InstanceId", "")),
            "ptr": ptr,
        },
    )


def _instance(session: boto3.session.Session, region: str, instance_id: str) -> ResourceState:
    ec2: Any = session.client("ec2", region_name=region, config=BOTO_CONFIG)
    reservations = ec2.describe_instances(InstanceIds=[instance_id]).get("Reservations", [])
    instances = [item for reservation in reservations for item in reservation.get("Instances", [])]
    if not instances:
        return _missing("instance", instance_id)
    instance = instances[0]
    instance_type = str(instance.get("InstanceType", ""))
    stop_protection = ec2.describe_instance_attribute(
        InstanceId=instance_id, Attribute="disableApiStop"
    ).get("DisableApiStop", {})
    types = ec2.describe_instance_types(InstanceTypes=[instance_type]).get("InstanceTypes", [])
    autoscaling: Any = session.client("autoscaling", region_name=region, config=BOTO_CONFIG)
    groups = autoscaling.describe_auto_scaling_instances(InstanceIds=[instance_id]).get(
        "AutoScalingInstances", []
    )
    return ResourceState(
        kind="instance",
        resource_id=instance_id,
        exists=True,
        tags=tags_of(instance.get("Tags")),
        attributes={
            "state": str(instance.get("State", {}).get("Name", "")),
            "instance_type": instance_type,
            "lifecycle": str(instance.get("InstanceLifecycle", "")),
            "root_device_type": str(instance.get("RootDeviceType", "")),
            "instance_store": str(bool(types and types[0].get("InstanceStorageSupported"))).lower(),
            "disable_api_stop": str(bool(stop_protection.get("Value"))).lower(),
            "autoscaling_group": str(groups[0].get("AutoScalingGroupName", "")) if groups else "",
        },
    )


def _snapshot(ec2: Any, snapshot_id: str) -> ResourceState:
    snapshots = ec2.describe_snapshots(SnapshotIds=[snapshot_id]).get("Snapshots", [])
    if not snapshots:
        return _missing("snapshot", snapshot_id)
    snapshot = snapshots[0]
    images = ec2.describe_images(
        Owners=["self"],
        Filters=[{"Name": "block-device-mapping.snapshot-id", "Values": [snapshot_id]}],
    ).get("Images", [])
    shared = ec2.describe_snapshot_attribute(
        SnapshotId=snapshot_id, Attribute="createVolumePermission"
    ).get("CreateVolumePermissions", [])
    return ResourceState(
        kind="snapshot",
        resource_id=snapshot_id,
        exists=True,
        tags=tags_of(snapshot.get("Tags")),
        attributes={
            "state": str(snapshot.get("State", "")),
            "started": _iso(snapshot.get("StartTime")),
            "volume_size_gb": str(snapshot.get("VolumeSize", "")),
            "backup": str(
                str(snapshot.get("Description", "")).startswith(BACKUP_DESCRIPTION)
            ).lower(),
            "in_ami": str(bool(images)).lower(),
            "shared": str(bool(shared)).lower(),
        },
    )


def fetch_state(
    session: boto3.session.Session, region: str, kind: ResourceKind, resource_id: str
) -> ResourceState:
    """Lê o recurso; "não existe" vira `exists=False`, outros erros viram `ResourceStateError`."""
    ec2 = session.client("ec2", region_name=region, config=BOTO_CONFIG)
    try:
        if kind == "volume":
            return _volume(ec2, resource_id)
        if kind == "address":
            return _address(ec2, resource_id)
        if kind == "instance":
            return _instance(session, region, resource_id)
        return _snapshot(ec2, resource_id)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in NOT_FOUND:
            return _missing(kind, resource_id)
        msg = f"não foi possível ler {resource_id} ({code})"
        raise ResourceStateError(msg) from exc
    except BotoCoreError as exc:
        msg = f"não foi possível ler {resource_id} ({type(exc).__name__})"
        raise ResourceStateError(msg) from exc


def finding_state_reader(
    sessions: AwsSessions,
) -> Callable[[Finding, ResourceKind], ResourceState]:
    """Leitor para o planner: sessão reader na conta do achado, região do achado."""

    def read(finding: Finding, kind: ResourceKind) -> ResourceState:
        if finding.account_id is None or finding.region is None or not finding.resource_id:
            msg = f"o achado {finding.id} não tem conta, região ou recurso"
            raise ResourceStateError(msg)
        try:
            session = sessions.reader_session(finding.account_id)
        except AwsSessionError as exc:
            raise ResourceStateError(str(exc)) from exc
        return fetch_state(session, finding.region, kind, finding.resource_id)

    return read
