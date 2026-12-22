# Progresso

Registro do estado real e ponto de retomada entre sessões. Só entra aqui o que foi verificado, com comandos e saídas. Funcionalidade não listada como concluída não está implementada.

## Ponto de retomada

> Atualize esta seção ao final de cada entrega. Um agente novo deve começar por ela.

**Última atualização:** 2026-12-22

**Onde paramos:** fundação da documentação (PR #1), F0 (PR #2) e F1 (PR #3) mergeadas. F2 (desperdício) entregue na PR #4: seis scanners de inventário com os filtros de precondição da SPEC §5.1, Compute Optimizer e Cost Optimization Hub, consolidação em `analysis/waste.py` e `secforge-finops waste` em Markdown e JSON.

**Próximo passo:** F3 (anomalias e agentes): `GetAnomalies` do Cost Anomaly Detection (sem criar monitors) e baseline própria (mediana + MAD) em `analysis/`, correlação com CloudTrail (`LookupEvents`, conteúdo não confiável), `LLMProvider` com os agentes `analyst` e `reporter` usando placeholders (ADR-0004) e `secforge-finops anomalies --explain`. Sem chave do LLM, o comando funciona sem explicações. Testes com Stubber e um provider falso; nenhum teste chama a API do LLM.

**Particularidades do ambiente (macOS):**
- Python: usar `/opt/homebrew/bin/python3.14`. O `python3` do PATH pertence ao venv de outro projeto e não deve ser usado.
- Mergear PRs empilhadas: com `gh pr merge --delete-branch` na PR de baixo, o GitHub **fecha** a de cima em vez de mudar a base. Mude a base da de cima para `main` antes (`gh pr edit N --base main`), ou recrie a branch, reabra e mude a base.
- `uv` não está instalado globalmente. Para `uv lock`/`uv sync`, usar um venv descartável com `pip install uv==0.13.15` (a mesma versão do CI).
- `gh` autenticado como `Cosmess` (HTTPS).
- O repositório se chama `secforge-fionops` no GitHub; o projeto, o pacote e o comando usam `finops` (ver `CLAUDE.md`, seção Nomes).

## Fases

| Fase | Estado | PR |
|---|---|---|
| Fundação da documentação | Concluída | #1 |
| F0 — Fundação | Concluída | #2 |
| F1 — Custos | Concluída | #3 |
| F2 — Desperdício | Concluída | #4 |
| F3 — Anomalias e agentes | Não iniciada | — |
| F4 — Notificações | Não iniciada | — |
| F5 — MCP server | Não iniciada | — |
| F6 — Skill, onboarding e diagnóstico | Não iniciada | — |
| F6b — Modo Claude Code | Não iniciada | — |
| F7 — Remediação pela CLI | Não iniciada | — |
| F8 — Aprovação pelo Slack | Não iniciada | — |

## Registro

### 2026-12-22 — Fundação da documentação

- `docs/SPEC.md` 1.0, revisada a partir da proposta original: tag de proteção que o executor não altera, precondições por playbook (ASG, EKS/ECS, spot, instance store, snapshots de AMI/Backup/DLM, EIP com NAT ou PTR), códigos de saída 3 e 4, reporter com placeholders, `GetMetricData` no orçamento, multi-conta, lançamento em dois blocos e modo Claude Code com `finops-guard`.
- `ROADMAP.md`, `docs/architecture.md`, `docs/threat-model.md`, ADRs 0001 a 0007, README e arquivos de comunidade.
- Sem código: nada a executar nesta entrega.

### 2026-12-22 — F0: fundação

Entregue:

- `pyproject.toml` (hatchling, Python 3.12+) e `uv.lock` (uv 0.13.15). Runtime: pydantic 2.14.4, pyyaml 6.0.5, typer 0.29.5. Dev: ruff 0.17.8, mypy 2.5.0, pytest 9.2.0, bandit 1.9.4.
- Estrutura de camadas da SPEC §4; cada `__init__.py` diz qual fase a preenche.
- `models.py`: `Money` (Decimal, recusa `float` e valores não finitos, soma só na mesma moeda), `Period` (`end` exclusivo), `CostRecord`, `Anomaly`, `Finding` (acionável exige ARN e nenhum bloqueio), `ActionPlan` (allowlist de playbooks, campos extras recusados, `plan_hash` SHA-256 do JSON canônico em UTC), `Approval` (só `cli` ou `slack`, válida só para o mesmo plano e hash dentro do TTL), `ExitCode` (0 a 4).
- `config.py`: YAML validado com mensagens por campo; segredos só como nomes de variável (`*_env` precisa casar com `^[A-Z_][A-Z0-9_]*$`); limite de 256 KiB; caminho por argumento, `SECFORGE_FINOPS_CONFIG` ou `~/.secforge-finops/finops.yaml`. Optei por não usar `pydantic-settings` nesta fase: só o caminho vem do ambiente, e os segredos são lidos sob demanda pelos módulos que os usam.
- CLI: `--help`, `version`, `config validate`.
- Testes de arquitetura: `boto3`/`botocore` só em `aws/`, `collectors/` e `remediation/executor.py`; `analysis/` sem rede nem subprocess; nenhuma anotação `float` em campos de dinheiro.
- `.pre-commit-config.yaml` (pre-commit-hooks v6.0.0, ruff v0.17.8, gitleaks v8.30.1), `.github/workflows/ci.yml` (testes em 3.12 e 3.14, bandit, smoke da CLI, pip-audit com hashes, gitleaks), Dependabot.

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
All checks passed!
22 files already formatted
$ .venv/bin/mypy
Success: no issues found in 22 source files
$ .venv/bin/pytest -q
45 passed in 0.35s
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ .venv/bin/secforge-finops version
secforge-finops 0.0.0
$ .venv/bin/secforge-finops config validate -p config/finops.example.yaml
config/finops.example.yaml: configuração válida
  regiões: us-east-1, sa-east-1
  contas: conta atual
  remediação: desligada
```

CI da PR #2 ([run 51097464397](https://github.com/Cosmess/secforge-fionops/actions/runs/51097464397)): Testes (Python 3.12) e (Python 3.14), Auditoria de dependências (pip-audit) e Varredura de segredos (gitleaks), todos `pass`.

### 2026-12-22 — F1: relatório de custos

Entregue:

- Dependências: boto3 1.45.6 (runtime); boto3-stubs[ce,sts] 1.45.6 e syrupy 5.5.3 (dev); tzdata só no Windows.
- `aws/session.py`: identidade base por profile, cliente da Cost Explorer sempre no endpoint `ce.us-east-1.amazonaws.com`, `sts:GetCallerIdentity` em cache, `AssumeRole` da role reader nas contas-membro (a conta atual usa a identidade base). Retry no modo standard do botocore (backoff com jitter; inclui o `LimitExceededException` da Cost Explorer). Nenhum caminho para a role executor.
- `aws/budget.py`: `CallBudget` cobra antes de cada página, recusa sem chamar quando passa do limite e conta acertos de cache à parte. `aws/pagination.py`: `NextPageToken` com limite de páginas e detecção de token repetido.
- `cache/store.py`: SQLite em `~/.secforge-finops/cache.db` (600, diretório 700), chave SHA-256 de API + parâmetros + conta, TTL de 24 h para dias fechados, 1 h para o dia corrente e 7 dias para dimensões e tags. Erros não são cacheados.
- `collectors/cost_explorer.py`: `GetCostAndUsage` (com `GroupBy`, linhas saem dos grupos), `GetCostForecast` (grafia própria da métrica), `GetDimensionValues`, `GetTags`; filtro por `RECORD_TYPE` (padrão exclui `Credit` e `Refund`) e por `LINKED_ACCOUNT` quando `aws.accounts` lista contas; erros traduzidos em mensagens acionáveis.
- `analysis/`: janelas `mtd` (só dias fechados, comparação com os mesmos dias do mês anterior, previsão de hoje até o fim do mês), `last-month` e `7d`; agregações em `Decimal`, top N + "Outros", variação e participação; conversão de moeda só para exibição; formatação pt-BR. ADR-0008: sem polars por ora.
- `render.py` (Markdown com IDs de conta mascarados, JSON com precisão total) e `pipeline.py` (orquestração reutilizável pela F4 e F5).
- CLI: `secforge-finops report [--period mtd|last-month|7d] [--by service|account|region|tag:<chave>] [--format md|json] [--config]`. A linha de chamadas pagas sai na saída de erro.
- Config: `report.cost_metric`, `report.exclude_record_types`, `report.timezone`; `SECFORGE_FINOPS_HOME` e `SECFORGE_FINOPS_FX_RATE`.
- `config/iam/reader-policy.json` (SPEC §7, com `autoscaling:DescribeAutoScalingInstances`).

Critérios de aceite da SPEC §14:

- Relatório com Stubber: `tests/unit/test_report_cli.py::test_markdown_report` (snapshot em `tests/unit/__snapshots__/`).
- Segunda execução usa cache, com zero chamadas pagas: `test_second_run_uses_cache_and_makes_no_paid_call` (o Stubber não tem respostas na segunda execução e a saída mostra `Cost Explorer 0 (cache: 3)`).
- Contagem de chamadas exibida: `Chamadas pagas nesta execução: Cost Explorer 3 (cache: 0)` na primeira execução.

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
All checks passed!
45 files already formatted
$ .venv/bin/mypy
Success: no issues found in 45 source files
$ .venv/bin/pytest -q
135 passed in 4.10s
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ secforge-finops report -c config/finops.example.yaml   # sem profile configurado
erro: não foi possível abrir o profile 'secforge-finops-reader': The config profile (secforge-finops-reader) could not be found. Crie-o com `aws configure sso` (ou ajuste aws.profile na configuração).
Chamadas pagas nesta execução: Cost Explorer 0 (cache: 0)
```

CI da PR #3 ([run 51106243755](https://github.com/Cosmess/secforge-fionops/actions/runs/51106243755)): Testes (Python 3.12) e (Python 3.14), Auditoria de dependências e Varredura de segredos, todos `pass`.

Não verificado: execução contra uma conta AWS real (não há credencial neste ambiente). Fica para o operador; um teste `pytest -m live` entra quando houver conta de laboratório.

### 2026-12-22 — F2: desperdício

Entregue:

- Dependências: boto3-stubs com `autoscaling`, `cloudwatch`, `compute-optimizer`, `cost-optimization-hub`, `ec2`, `elb`, `elbv2` e `organizations`; `moto[ec2,elb,elbv2,cloudwatch,autoscaling,organizations]` 5.2.7 (dev).
- `models.py`: `Finding` ganhou `resource_id` e `source` (`scanner`, `compute_optimizer`, `cost_optimization_hub`, `system`); novos tipos `hub_recommendation` e `scan_failed`.
- `collectors/inventory/`: `ebs` (volume `available` há mais de N dias), `snapshots` (próprios e antigos; bloqueados se usados por AMI, criados pelo Backup ou DLM, ou compartilhados), `eip` (sem associação nem interface; bloqueado com PTR), `ec2_idle` (CPU máxima diária abaixo do limite com 80% dos dias com dado; bloqueado por tag de proteção, ASG/EKS/ECS/Beanstalk/EMR/Batch, spot, instance store, `DisableApiStop`), `nat` (zero `BytesOutToDestination`) e `elb` (v2 e Classic sem target). NAT e ELB não têm playbook na v1 e nunca são acionáveis.
- `collectors/inventory/metrics.py`: `GetMetricData` em lotes de até 500 métricas, cobradas no `CallBudget` antes de cada lote.
- `collectors/compute_optimizer.py` e `collectors/optimization_hub.py`: sem opt-in, um achado informativo `opt_in_missing`; com opt-in, recomendações com a estimativa da AWS (só USD).
- `collectors/waste_runner.py`: contas de `aws.accounts` (lista, `auto` via Organizations, ou a conta atual) × regiões; conta inacessível vira `account_unreachable` e scanner com erro vira `scan_failed`, sem derrubar a varredura.
- `analysis/prices.py` (ADR-0009) e `analysis/waste.py`: unificação por ARN (o achado do scanner prevalece e herda a estimativa da AWS se não tiver uma), mínimo de economia, ordem por economia, totais e `partial`.
- CLI: `secforge-finops waste [--min-savings N] [--format md|json] [--config]`, com saída 3 se houver achados e 4 se a varredura for parcial. `waste --help` entrou no smoke da CI.
- Config: `waste.min_savings_usd` e `waste.prices`.

Critérios de aceite da SPEC §14:

- Testes com moto: `tests/unit/collectors/test_inventory.py` (25 testes, um ou mais por scanner e por bloqueio).
- Opt-in desativado vira finding informativo: `test_recommendations.py::TestComputeOptimizer::test_opt_in_required_is_not_enrolled`, `test_waste_cli.py::test_unreachable_account_makes_scan_partial` (tipos `account_unreachable` e `opt_in_missing` no JSON) e `test_waste.py::test_opt_in_alone_is_not_partial`.
- EC2 em ASG ou spot nunca acionável: `TestEc2Idle::test_blocked_instances[...Auto Scaling Group]` e `[...spot]`.
- Snapshot de AMI ou do Backup nunca acionável: `TestSnapshots::test_snapshot_behind_ami_is_blocked` e `test_backup_and_dlm_snapshots_are_blocked`.

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
All checks passed!
62 files already formatted
$ .venv/bin/mypy
Success: no issues found in 62 source files
$ .venv/bin/pytest -q
177 passed in 20.69s
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ secforge-finops waste -c config/finops.example.yaml   # sem profile configurado
erro: não foi possível abrir o profile 'secforge-finops-reader': The config profile (secforge-finops-reader) could not be found. Crie-o com `aws configure sso` (ou ajuste aws.profile na configuração).
Chamadas pagas nesta execução: Cost Explorer 0 (cache: 0)
```

CI da PR #4 ([run 51117769196](https://github.com/Cosmess/secforge-fionops/actions/runs/51117769196)): Testes (Python 3.12) e (Python 3.14), Auditoria de dependências e Varredura de segredos, todos `pass`.

Particularidades do moto 5.2.7 encontradas nos testes: `describe_target_groups(LoadBalancerArn=...)` responde `TargetGroupNotFound` (o scanner lista todos os target groups uma vez, o que também economiza chamadas); `register_image` ignora o mapeamento de blocos informado e cria um snapshot próprio; a conta já vem com muitos snapshots próprios, então os testes filtram por ID.

Não verificado: execução contra uma conta AWS real e a forma exata das respostas do Compute Optimizer e do Cost Optimization Hub, que o moto não cobre; os testes usam Stubber, que valida parâmetros e respostas contra o modelo de serviço do botocore, mas não o conteúdo real. Os preços de referência não foram conferidos contra a Price List API (ADR-0009).
