"""Núcleo somente leitura exposto pelo MCP server (SPEC §12, ADR-0013).

Não importa o SDK `mcp`: as tools em `server.py` só traduzem chamadas para cá.

- Um `CallBudget` para a vida do processo: os limites de chamadas pagas da
  configuração valem para a sessão inteira do cliente, não para cada tool.
  O cache (SQLite) torna repetições gratuitas.
- Uma tool por vez (lock): o orçamento e o cache não são compartilhados entre
  chamadas simultâneas.
- A sessão AWS abre só na primeira tool, com o perfil reader; o servidor sobe
  sem credenciais e cada tool devolve o erro acionável.
- O resultado leva o relatório em Markdown e os dados em JSON, com qualquer
  sequência de 12 dígitos mascarada (IDs de conta, inclusive dentro de ARNs):
  o cliente é um LLM, e o mínimo necessário vale também aqui (SPEC §10).
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from secforge_finops.agents.llm import LLMProvider
from secforge_finops.analysis.periods import PeriodError, PeriodName
from secforge_finops.audit.log import AuditLog
from secforge_finops.aws.budget import BudgetExceededError, CallBudget, PaidApi
from secforge_finops.aws.session import AwsSessionError, AwsSessions
from secforge_finops.cache.findings import InventoryError, load_inventory
from secforge_finops.cache.store import CacheStore
from secforge_finops.collectors.cost_explorer import CostExplorerCollector, CostExplorerError
from secforge_finops.collectors.resource_state import finding_state_reader
from secforge_finops.config import FinOpsConfig, state_dir
from secforge_finops.pipeline import (
    RecommendationSource,
    ReportError,
    anomaly_report,
    cost_report,
    recommendations_report,
    waste_report,
)
from secforge_finops.remediation.describe import approve_command, describe, summary
from secforge_finops.remediation.planner import PlannerError, propose
from secforge_finops.remediation.store import PlanStore, PlanStoreError
from secforge_finops.render import (
    render_anomalies_markdown,
    render_markdown,
    render_waste_markdown,
)

MAX_RESULT_CHARS = 200_000
# 12 dígitos isolados: ID de conta solto ou dentro de ARN. Ficam de fora dígitos colados
# a ponto ou letra (valores como "12.345678901234", IDs hexadecimais de recurso) e o
# sufixo de um ID de plano: `plan-` + 12 hex pode sair só com dígitos.
_ACCOUNT_ID = re.compile(r"(?<![\w.])(?<!plan-)\d{12}(?![\w.])")


def mask(value: Any) -> Any:
    if isinstance(value, str):
        return _ACCOUNT_ID.sub(lambda match: "****" + match.group(0)[-4:], value)
    if isinstance(value, list):
        return [mask(item) for item in value]
    if isinstance(value, dict):
        return {mask(key): mask(item) for key, item in value.items()}
    return value


class ServiceError(Exception):
    """Erro de tool com mensagem acionável e sem segredos."""


def session_budget(config: FinOpsConfig) -> CallBudget:
    return CallBudget(
        limits={
            PaidApi.COST_EXPLORER: config.aws.ce_max_calls_per_run,
            PaidApi.CLOUDWATCH_METRICS: config.aws.cloudwatch_max_metrics_per_run,
        }
    )


def _masked(payload: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = mask(payload)
    return result


def _result(markdown: str, data: BaseModel, budget: CallBudget, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = mask(
        {
            "markdown": markdown,
            "data": json.loads(data.model_dump_json()),
            "paid_calls_this_session": budget.as_dict(),
            "budget": budget.summary(),
            **extra,
        }
    )
    if len(json.dumps(payload, ensure_ascii=False)) > MAX_RESULT_CHARS:
        # Grande demais para o contexto do cliente: fica só o Markdown.
        payload.pop("data")
        payload["truncated"] = "dados completos omitidos; use a CLI com --format json"
    return payload


@dataclass
class ReadOnlyService:
    config: FinOpsConfig
    sessions_factory: Callable[[FinOpsConfig], AwsSessions]
    llm_factory: Callable[[FinOpsConfig], LLMProvider | None]
    clock: Callable[[], datetime]
    budget: CallBudget = field(init=False)
    _sessions: AwsSessions | None = field(default=None, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def __post_init__(self) -> None:
        self.budget = session_budget(self.config)

    def _aws(self) -> AwsSessions:
        if self._sessions is None:
            self._sessions = self.sessions_factory(self.config)
        return self._sessions

    def _run[T](self, work: Callable[[AwsSessions, CacheStore], T]) -> T:
        with self._lock:
            cache = CacheStore(state_dir() / "cache.db", clock=self.clock)
            try:
                return work(self._aws(), cache)
            except (
                AwsSessionError,
                BudgetExceededError,
                CostExplorerError,
                PeriodError,
                ReportError,
            ) as exc:
                raise ServiceError(str(exc)) from None
            finally:
                cache.close()

    def _collector(self, sessions: AwsSessions, cache: CacheStore) -> CostExplorerCollector:
        return CostExplorerCollector(
            sessions.cost_explorer(),
            cache=cache,
            budget=self.budget,
            clock=self.clock,
            scope=sessions.caller_account(),
        )

    def cost_summary(self, period: PeriodName, group_by: str) -> dict[str, Any]:
        def work(sessions: AwsSessions, cache: CacheStore) -> dict[str, Any]:
            data = cost_report(
                self.config,
                self._collector(sessions, cache),
                self.budget,
                clock=self.clock,
                period_name=period,
                group_by=group_by,
            )
            return _result(render_markdown(data), data, self.budget)

        return self._run(work)

    def anomalies(self, days: int | None, explain: bool) -> dict[str, Any]:
        provider = self.llm_factory(self.config) if explain else None

        def work(sessions: AwsSessions, cache: CacheStore) -> dict[str, Any]:
            data = anomaly_report(
                self.config,
                sessions,
                self._collector(sessions, cache),
                self.budget,
                clock=self.clock,
                days=days,
                explain_with=provider,
                explain_requested=explain,
            )
            return _result(render_anomalies_markdown(data), data, self.budget, llm=data.llm)

        return self._run(work)

    def waste(self, min_savings_usd: Decimal | None) -> dict[str, Any]:
        def work(sessions: AwsSessions, _cache: CacheStore) -> dict[str, Any]:
            data = waste_report(
                self.config, sessions, self.budget, clock=self.clock, min_savings=min_savings_usd
            )
            return _result(render_waste_markdown(data), data, self.budget)

        return self._run(work)

    def recommendations(self, source: RecommendationSource) -> dict[str, Any]:
        def work(sessions: AwsSessions, _cache: CacheStore) -> dict[str, Any]:
            data = recommendations_report(
                self.config, sessions, self.budget, clock=self.clock, source=source
            )
            return _result(render_waste_markdown(data), data, self.budget, source=source)

        return self._run(work)

    # -- planos (F7) -------------------------------------------------------------------
    # Só criam plano pendente em disco e leem o status. Aprovar e executar não existem
    # aqui: são da CLI, no terminal do operador (SPEC §5, regra 6, e ADR-0016).

    def propose_remediation(self, finding_id: str) -> dict[str, Any]:
        def work(sessions: AwsSessions, _cache: CacheStore) -> dict[str, Any]:
            now = self.clock()
            remediation = self.config.remediation
            try:
                inventory = load_inventory(
                    now=now, max_age=timedelta(hours=remediation.findings_max_age_hours)
                )
                (proposal,) = propose(
                    self.config,
                    inventory=inventory,
                    store=PlanStore(),
                    audit=AuditLog(),
                    state_reader=finding_state_reader(sessions),
                    now=now,
                    finding_ids=[finding_id],
                )
            except (InventoryError, PlannerError) as exc:
                raise ServiceError(str(exc)) from None
            if proposal.record is None:
                return _masked(
                    {"created": False, "finding_id": finding_id, "problems": proposal.problems}
                )
            record = proposal.record
            return _masked(
                {
                    "created": not proposal.reused,
                    "reused": proposal.reused,
                    "superseded": proposal.superseded,
                    "plan": summary(record, now),
                    "markdown": describe(record, now),
                    "approve_command": approve_command(record.plan.id),
                    "note": (
                        "Plano pendente. Só o operador aprova, no terminal dele, com o "
                        "comando acima; esta sessão não aprova nem executa."
                    ),
                }
            )

        return self._run(work)

    def plan_status(self, plan_id: str) -> dict[str, Any]:
        with self._lock:
            try:
                record = PlanStore().load(plan_id)
            except PlanStoreError as exc:
                raise ServiceError(str(exc)) from None
            now = self.clock()
            return _masked({"plan": summary(record, now), "markdown": describe(record, now)})
