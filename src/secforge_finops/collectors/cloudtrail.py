"""Eventos de escrita do CloudTrail para correlacionar com anomalias (SPEC §10).

- `LookupEvents` é regional, cobre só eventos de gerenciamento dos últimos 90 dias e
  tem limite baixo de taxa (o retry do botocore cobre o throttling).
- Só eventos com `ReadOnly = false`: criar, alterar e apagar é o que muda custo.
- Não é cobrado, mas o número de eventos por consulta tem teto (`max_events`).
- Nome, usuário e recurso são dados não confiáveis (SPEC §5, regra 4): saem
  limpos de quebras de linha e com tamanho limitado; o prompt os trata como dados.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from secforge_finops.aws.pagination import PaginationError, iterate_pages
from secforge_finops.aws.session import BOTO_CONFIG
from secforge_finops.models import TrailEvent

if TYPE_CHECKING:
    from mypy_boto3_cloudtrail import CloudTrailClient

PAGE_SIZE = 50
PAGINATION_FIELD = "NextToken"

# Serviço da Cost Explorer -> eventSource do CloudTrail. Mapeamento explícito (SPEC §6);
# serviço fora da tabela usa todos os eventos de escrita da janela.
EVENT_SOURCES: dict[str, tuple[str, ...]] = {
    "Amazon Elastic Compute Cloud - Compute": ("ec2.amazonaws.com",),
    "EC2 - Other": ("ec2.amazonaws.com",),
    "Amazon Virtual Private Cloud": ("ec2.amazonaws.com",),
    "Amazon Elastic Block Store": ("ec2.amazonaws.com", "ebs.amazonaws.com"),
    "Amazon Relational Database Service": ("rds.amazonaws.com",),
    "Amazon Simple Storage Service": ("s3.amazonaws.com",),
    "AWS Lambda": ("lambda.amazonaws.com",),
    "Amazon Elastic Container Service": ("ecs.amazonaws.com",),
    "Amazon Elastic Container Service for Kubernetes": ("eks.amazonaws.com",),
    "Amazon Elastic Kubernetes Service": ("eks.amazonaws.com",),
    "Amazon EC2 Container Registry (ECR)": ("ecr.amazonaws.com",),
    "Amazon DynamoDB": ("dynamodb.amazonaws.com",),
    "AmazonCloudWatch": ("monitoring.amazonaws.com", "logs.amazonaws.com"),
    "Elastic Load Balancing": ("elasticloadbalancing.amazonaws.com",),
    "Amazon ElastiCache": ("elasticache.amazonaws.com",),
    "Amazon OpenSearch Service": ("es.amazonaws.com",),
    "Amazon Redshift": ("redshift.amazonaws.com",),
    "Amazon SageMaker": ("sagemaker.amazonaws.com",),
    "Amazon Elastic File System": ("elasticfilesystem.amazonaws.com",),
    "Amazon Kinesis": ("kinesis.amazonaws.com",),
    "AWS Glue": ("glue.amazonaws.com",),
    "Amazon Athena": ("athena.amazonaws.com",),
    "Amazon Route 53": ("route53.amazonaws.com",),
    "Amazon CloudFront": ("cloudfront.amazonaws.com",),
    "AWS Key Management Service": ("kms.amazonaws.com",),
    "Amazon Simple Queue Service": ("sqs.amazonaws.com",),
    "Amazon Simple Notification Service": ("sns.amazonaws.com",),
    "AWS Backup": ("backup.amazonaws.com",),
    "Amazon Bedrock": ("bedrock.amazonaws.com",),
}

_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


class CloudTrailError(Exception):
    def __init__(self, region: str, detail: str) -> None:
        self.region = region
        super().__init__(f"CloudTrail em {region}: {detail}")


def clean(text: Any, limit: int) -> str:
    """Tira caracteres de controle e corta no limite: texto da AWS não confiável."""
    return _CONTROL.sub(" ", str(text)).strip()[:limit]


def _event(raw: Mapping[str, Any], *, account_id: str | None, region: str) -> TrailEvent | None:
    event_id = clean(raw.get("EventId", ""), 128)
    name = clean(raw.get("EventName", ""), 128)
    moment = raw.get("EventTime")
    if not event_id or not name or not isinstance(moment, datetime):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    resources = tuple(
        clean(item.get("ResourceName", ""), 256)
        for item in raw.get("Resources") or []
        if item.get("ResourceName")
    )[:5]
    username = raw.get("Username")
    return TrailEvent(
        id=event_id if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", event_id) else "evento",
        name=name,
        source=clean(raw.get("EventSource", ""), 128),
        time=moment,
        account_id=account_id,
        region=region,
        username=clean(username, 256) if username else None,
        resources=resources,
    )


def write_events(
    client: CloudTrailClient,
    *,
    start: datetime,
    end: datetime,
    region: str,
    account_id: str | None,
    service: str | None,
    max_events: int,
) -> list[TrailEvent]:
    """Eventos de escrita na janela, filtrados pela origem do serviço quando conhecida."""
    if max_events <= 0:
        return []
    sources = EVENT_SOURCES.get(service or "", ())
    request: dict[str, Any] = {
        "LookupAttributes": [{"AttributeKey": "ReadOnly", "AttributeValue": "false"}],
        "StartTime": start,
        "EndTime": end,
        "MaxResults": PAGE_SIZE,
    }
    events: list[TrailEvent] = []
    pages_left = max(1, -(-max_events // PAGE_SIZE)) * 4  # filtro por origem descarta parte
    try:
        for page in iterate_pages(client.lookup_events, request, token_key=PAGINATION_FIELD):
            for raw in page.get("Events", []):
                event = _event(raw, account_id=account_id, region=region)
                if event is None or (sources and event.source not in sources):
                    continue
                events.append(event)
                if len(events) >= max_events:
                    return events
            pages_left -= 1
            if pages_left <= 0:
                break
    except ClientError as exc:
        error = exc.response.get("Error", {})
        raise CloudTrailError(region, f"{error.get('Code', 'Unknown')}") from exc
    except (BotoCoreError, PaginationError) as exc:
        raise CloudTrailError(region, type(exc).__name__) from exc
    return events


def client_for(session: boto3.session.Session, region: str) -> CloudTrailClient:
    return session.client("cloudtrail", region_name=region, config=BOTO_CONFIG)
