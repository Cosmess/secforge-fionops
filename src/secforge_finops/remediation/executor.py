"""Executor (SPEC §5, regras 1, 5, 6, 8 e 9). O único módulo que escreve na AWS.

Antes de assumir a role executor, revalida tudo e aborta na primeira divergência:

- `remediation.enabled` e o playbook em `remediation.enabled_playbooks`;
- o guard do plano contra o achado de origem (allowlist, ARN, conta, região);
- aprovação válida: mesmo `plan_hash` (o plano não mudou), dentro do TTL, e
  aprovador da allowlist do canal;
- estado atual do recurso (role reader): existe, sem bloqueio de precondição e com
  a mesma impressão digital do momento do plano.

Só então assume `secforge-finops-executor` na conta do plano, com `ExternalId`,
900 s e uma session policy que libera apenas as ações do playbook no ARN do plano.
Toda chamada passa antes por `DryRun=True`. Sem `--execute`, para aí. Com
`--execute`, roda os passos em ordem; o plano é de uso único (executado ou falhou).

Sem aprovação, o dry-run é só local: relê o estado com a reader e mostra os passos,
sem tocar na role executor.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError, WaiterError

from secforge_finops.agents.guards import check_plan
from secforge_finops.audit.log import AuditLog
from secforge_finops.aws.session import BILLING_REGION, BOTO_CONFIG
from secforge_finops.collectors.resource_state import ResourceStateError, fetch_state
from secforge_finops.config import FinOpsConfig
from secforge_finops.models import Execution, PlanRecord, PlanStatus, StepResult
from secforge_finops.remediation.approvals import approver_allowed
from secforge_finops.remediation.planner import settings_for
from secforge_finops.remediation.playbooks import PLAYBOOKS, Playbook, Step
from secforge_finops.remediation.store import PlanStore

EXECUTOR_SESSION_SECONDS = 900
DRY_RUN_OK = "DryRunOperation"


class _AbortError(Exception):
    def __init__(self, message: str, steps: list[StepResult] | None = None) -> None:
        super().__init__(message)
        self.steps = steps or []


@dataclass(frozen=True)
class Outcome:
    record: PlanRecord
    execution: Execution

    @property
    def ok(self) -> bool:
        return self.execution.status in {"executado", "dry-run"}


def _fill(value: Any, outputs: Mapping[str, str]) -> Any:
    if isinstance(value, str) and value.startswith("{") and value.endswith("}"):
        name = value[1:-1]
        if name not in outputs:
            msg = f"saída {name!r} de um passo anterior não disponível"
            raise KeyError(msg)
        return outputs[name]
    if isinstance(value, list):
        return [_fill(item, outputs) for item in value]
    if isinstance(value, dict):
        return {key: _fill(item, outputs) for key, item in value.items()}
    return value


def _needs_outputs(value: Any) -> bool:
    if isinstance(value, str):
        return value.startswith("{") and value.endswith("}")
    if isinstance(value, list):
        return any(_needs_outputs(item) for item in value)
    if isinstance(value, dict):
        return any(_needs_outputs(item) for item in value.values())
    return False


def _error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


class Executor:
    def __init__(
        self,
        config: FinOpsConfig,
        *,
        base_session: boto3.session.Session,
        reader_session: boto3.session.Session,
        environ: Mapping[str, str],
        store: PlanStore,
        audit: AuditLog,
        waiter_delay: int = 15,
    ) -> None:
        self._config = config
        self._base = base_session
        self._reader = reader_session
        self._environ = environ
        self._store = store
        self._audit = audit
        self._waiter_delay = waiter_delay

    # -- revalidação -------------------------------------------------------------------

    def _revalidate(self, record: PlanRecord, playbook: Playbook, now: datetime) -> None:
        remediation = self._config.remediation
        if not remediation.enabled:
            raise _AbortError("remediação desligada (remediation.enabled)")
        problems = check_plan(
            record.plan, record.finding, enabled_playbooks=remediation.enabled_playbooks
        )
        if problems:
            raise _AbortError("; ".join(problems))
        plan = record.plan
        try:
            state = fetch_state(
                self._reader, plan.region, playbook.resource_kind, plan.params["resource_id"]
            )
        except ResourceStateError as exc:
            raise _AbortError(str(exc)) from exc
        blockers = playbook.preconditions(state, settings_for(self._config, now))
        if blockers:
            raise _AbortError("precondição não vale mais: " + "; ".join(blockers))
        if playbook.fingerprint(state) != plan.params.get("fingerprint"):
            raise _AbortError("o recurso mudou desde o plano (tags ou atributos); gere outro plano")

    def _check_approval(self, record: PlanRecord, now: datetime) -> None:
        approval = record.approval
        if record.status is not PlanStatus.APPROVED or approval is None:
            raise _AbortError(f"o plano está {record.status.value}, não aprovado")
        if approval.plan_id != record.plan.id or approval.plan_hash != record.plan.plan_hash():
            raise _AbortError("o plano mudou depois da aprovação (plan_hash diverge)")
        if not approval.is_valid_for(record.plan, now=now):
            raise _AbortError("a aprovação expirou (remediation.approval_ttl_hours)")
        if not approver_allowed(self._config, approval.approver, approval.channel):
            raise _AbortError(f"aprovador {approval.approver} fora da allowlist")

    # -- AWS ---------------------------------------------------------------------------

    def _executor_ec2(self, record: PlanRecord, playbook: Playbook) -> Any:
        aws = self._config.aws
        external_id = self._environ.get(aws.executor_external_id_env, "")
        if not external_id:
            msg = (
                f"defina {aws.executor_external_id_env} com o ExternalId da role executor "
                "(o mesmo do template de `secforge-finops init`)"
            )
            raise _AbortError(msg)
        plan = record.plan
        partition = plan.resource_arn.split(":", 2)[1]
        role_arn = f"arn:{partition}:iam::{plan.account_id}:role/{aws.executor_role_name}"
        sts: Any = self._base.client("sts", region_name=BILLING_REGION, config=BOTO_CONFIG)
        try:
            response = sts.assume_role(
                RoleArn=role_arn,
                RoleSessionName=f"secforge-finops-{plan.id}",
                DurationSeconds=EXECUTOR_SESSION_SECONDS,
                ExternalId=external_id,
                Policy=json.dumps(playbook.session_policy(plan), separators=(",", ":")),
            )
        except ClientError as exc:
            msg = f"não foi possível assumir {role_arn} ({_error_code(exc)})"
            raise _AbortError(msg) from exc
        except BotoCoreError as exc:
            msg = f"não foi possível assumir {role_arn} ({type(exc).__name__})"
            raise _AbortError(msg) from exc
        creds = response["Credentials"]
        session = boto3.session.Session(
            aws_access_key_id=creds["AccessKeyId"],
            aws_secret_access_key=creds["SecretAccessKey"],
            aws_session_token=creds["SessionToken"],
            region_name=plan.region,
        )
        return session.client("ec2", region_name=plan.region, config=BOTO_CONFIG)

    def _dry_run(self, ec2: Any, steps: list[Step]) -> list[StepResult]:
        results: list[StepResult] = []
        for step in steps:
            if not step.operation or not step.dry_run:
                results.append(
                    StepResult(
                        operation=step.wait or step.operation,
                        status="pulado",
                        detail=step.description,
                    )
                )
                continue
            if _needs_outputs(step.params):
                results.append(
                    StepResult(operation=step.operation, status="pulado", detail=step.description)
                )
                continue
            try:
                getattr(ec2, step.operation)(**step.params, DryRun=True)
            except ClientError as exc:
                if _error_code(exc) == DRY_RUN_OK:
                    results.append(
                        StepResult(
                            operation=step.operation, status="dry-run-ok", detail=step.description
                        )
                    )
                    continue
                results.append(
                    StepResult(operation=step.operation, status="falhou", detail=_error_code(exc))
                )
                raise _AbortError(
                    f"dry-run de {step.operation} recusado ({_error_code(exc)})", results
                ) from exc
            except BotoCoreError as exc:
                results.append(
                    StepResult(operation=step.operation, status="falhou", detail=type(exc).__name__)
                )
                raise _AbortError(f"dry-run de {step.operation} falhou", results) from exc
            # Sem DryRunOperation, a chamada teria efeito: nunca seguimos assim.
            results.append(
                StepResult(operation=step.operation, status="falhou", detail="sem DryRunOperation")
            )
            raise _AbortError(f"{step.operation} não respondeu ao DryRun como esperado", results)
        return results

    def _run_steps(self, ec2: Any, steps: list[Step], plan_region: str) -> list[StepResult]:
        results: list[StepResult] = []
        outputs: dict[str, str] = {}
        reader_ec2: Any = self._reader.client("ec2", region_name=plan_region, config=BOTO_CONFIG)
        timeout = self._config.remediation.snapshot_timeout_minutes
        for step in steps:
            name = step.operation or step.wait
            try:
                params = _fill(step.params, outputs)
                if step.wait:
                    attempts = max(1, timeout * 60 // self._waiter_delay)
                    reader_ec2.get_waiter(step.wait).wait(
                        **params,
                        WaiterConfig={"Delay": self._waiter_delay, "MaxAttempts": attempts},
                    )
                    results.append(StepResult(operation=name, status="ok", detail=step.description))
                    continue
                response = getattr(ec2, step.operation)(**params)
            except WaiterError as exc:
                results.append(StepResult(operation=name, status="falhou", detail=str(exc)[:300]))
                msg = (
                    f"{step.description}: não concluiu em {timeout} min; "
                    "os passos seguintes não rodaram"
                )
                raise _AbortError(msg, results) from exc
            except ClientError as exc:
                results.append(StepResult(operation=name, status="falhou", detail=_error_code(exc)))
                raise _AbortError(f"{name} falhou ({_error_code(exc)})", results) from exc
            except (BotoCoreError, KeyError) as exc:
                results.append(
                    StepResult(operation=name, status="falhou", detail=type(exc).__name__)
                )
                raise _AbortError(f"{name} falhou ({type(exc).__name__})", results) from exc
            captured = {key: str(response[field]) for key, field in step.capture.items()}
            outputs.update(captured)
            results.append(
                StepResult(operation=name, status="ok", detail=step.description, outputs=captured)
            )
        return results

    # -- fluxo -------------------------------------------------------------------------

    def _finish(
        self,
        record: PlanRecord,
        execution: Execution,
        *,
        status: PlanStatus | None,
        now: datetime,
    ) -> Outcome:
        update: dict[str, Any] = {"executions": (*record.executions, execution)}
        if status is not None:
            update["status"] = status
        updated = record.model_copy(update=update)
        self._store.save(updated)
        self._audit.append(
            f"execution_{execution.status.replace('-', '_')}",
            plan_id=record.plan.id,
            now=now,
            data={
                "message": execution.message,
                "steps": [f"{step.operation}:{step.status}" for step in execution.steps],
                "plan_status": updated.status.value,
            },
        )
        return Outcome(record=updated, execution=execution)

    def run(self, record: PlanRecord, *, now: datetime, execute: bool) -> Outcome:
        record = self._store.refresh(record, now)
        playbook = PLAYBOOKS[record.plan.playbook_id]
        steps = playbook.steps(record.plan)
        approved = record.status is PlanStatus.APPROVED
        try:
            if execute or approved:
                self._check_approval(record, now)
            self._revalidate(record, playbook, now)
            if not approved:
                local = [
                    StepResult(
                        operation=step.operation or step.wait,
                        status="pulado",
                        detail=step.description,
                    )
                    for step in steps
                ]
                message = (
                    "plano sem aprovação: só revalidação local com a role reader. Aprove com "
                    f"`secforge-finops approve {record.plan.id}` para o dry-run na AWS."
                )
                execution = Execution(status="dry-run", at=now, message=message, steps=tuple(local))
                return self._finish(record, execution, status=None, now=now)
            ec2 = self._executor_ec2(record, playbook)
            checked = self._dry_run(ec2, steps)
        except _AbortError as abort:
            execution = Execution(
                status="abortado", at=now, message=str(abort), steps=tuple(abort.steps)
            )
            return self._finish(record, execution, status=None, now=now)

        if not execute:
            execution = Execution(
                status="dry-run",
                at=now,
                message="dry-run na AWS concluído; nada foi alterado. Rode com --execute.",
                steps=tuple(checked),
            )
            return self._finish(record, execution, status=None, now=now)

        try:
            results = self._run_steps(ec2, steps, record.plan.region)
        except _AbortError as abort:
            execution = Execution(
                status="falhou", at=now, message=str(abort), steps=tuple(abort.steps)
            )
            return self._finish(record, execution, status=PlanStatus.FAILED, now=now)
        execution = Execution(
            status="executado",
            at=now,
            message=f"{playbook.title}: concluído. {playbook.reversibility}",
            steps=tuple(results),
        )
        return self._finish(record, execution, status=PlanStatus.EXECUTED, now=now)
