# Progresso

Registro do estado real e ponto de retomada entre sessões. Só entra aqui o que foi verificado, com comandos e saídas. Funcionalidade não listada como concluída não está implementada.

## Ponto de retomada

> Atualize esta seção ao final de cada entrega. Um agente novo deve começar por ela.

**Última atualização:** 2026-12-23

**Onde paramos:** F0 a F8 mergeadas, `v0.2.0` (primeira tag, inclui o escopo da `v0.1.0`) e `v0.2.1` com os achados do teste do operador corrigidos (PRs #15 a #19): guard cobrindo tools `mcp__*`, plano substituído quando o recurso muda, conta mascarada no Slack, máscara do MCP sem pegar ID de plano, fração de centavo e prazos legíveis. O Slack segue só com testes automatizados, por decisão do operador.

**PyPI:** `secforge-finops` 0.2.1 publicado em 23/12/2026 pelo `release.yml` (Trusted Publishing; TestPyPI e PyPI com os mesmos SHA-256 dos artefatos do workflow; aprovação manual do ambiente `pypi` pelo operador). `uv tool install secforge-finops` e `uvx secforge-finops@0.2.1 version` conferidos numa venv limpa.

**0.3.0:** `secforge-finops install-claude` (modo Claude Code direto do pacote, sem clone) e README com links absolutos para a página do PyPI (PR #23).

**Situação:** projeto **concluído** em 23/12/2026 na `v0.3.0` (PyPI e GitHub Releases), com todo o escopo do ROADMAP (F0 a F8) entregue, testado numa conta real e sem PR, issue ou branch aberta. Trabalho futuro, sem compromisso: calibrar os scanners com uso real e os itens de "Depois da v0.2.0" do ROADMAP. Para retomar, comece por aqui e pelo CHANGELOG. Particularidade aprendida: não encadear `gh pr merge` depois de `gh pr checks --watch` sem conferir o resultado (a PR #17 entrou com um job vermelho, intermitente).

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
| F3 — Anomalias e agentes | Concluída | #5 |
| F4 — Notificações | Concluída | #6 |
| F5 — MCP server | Concluída | #7 |
| F6 — Skill, onboarding e diagnóstico | Concluída | #8 |
| F6b — Modo Claude Code | Concluída | #9 |
| F7 — Remediação pela CLI | Concluída | #10 |
| F8 — Aprovação pelo Slack | Concluída | #11 |

## Registro

### Teste do operador numa conta real (2026-12-23)

Conta de teste (****7566, `us-east-1`), usuário IAM temporário com policy mínima, `secforge-finops` instalado por `uv tool install`. Recursos de teste marcados com `secforge-finops-teste=true` e apagados no fim.

| Parte | Resultado |
|---|---|
| `init`, `doctor` | ok: 0 falhas, 3 avisos esperados (access key de longa duração, opt-ins do Compute Optimizer e do Cost Optimization Hub) |
| `report` (mtd e JSON), `anomalies`, `run --daily` | ok; 3 chamadas pagas no `report`, cache nas seguintes |
| CloudFormation (`CreateExecutor=true`) | `CREATE_COMPLETE`; `doctor` confere a chave de proteção na role executor |
| `waste` | EIP e volume solto elegíveis; volume com `finops:protected=true` bloqueado |
| `plan`, `execute` sem aprovação, `approve` sem TTY | dois planos; revalidação só local; `approve` recusado sem terminal |
| `approve` com ID errado e certo, `execute`, `--execute` | `approval_denied`; DryRun `dry-run-ok` na AWS; volume apagado e snapshot `completed` com `finops:action` |
| Revalidação do EIP (tag nova depois da aprovação) | abortado: "o recurso mudou desde o plano"; após `reject` e plano novo, EIP liberado |
| `audit verify` | 13 entradas íntegras |
| Modo Claude Code (`install-claude.sh`, sessões novas `claude -p`) | MCP conectado; `/custos` e `/desperdicio` corretos; guard negou `delete-volume`, `bash -c terminate-instances` e `approve`, perguntou em `execute` e Cost Explorer; `guard.log` sem segredos. O `finops-analyst` em `-p` parou na permissão das tools do MCP (comportamento do Claude Code, documentado no checklist) |

Achados: listados em "Problemas conhecidos" da 0.2.0 no CHANGELOG.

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

### 2026-12-22 — F3: anomalias e agentes

Entregue:

- Dependências: `anthropic` 2.25.0 (runtime, Apache-2.0; traz `httpx2`); `boto3-stubs[cloudtrail]` (dev).
- `collectors/anomalies.py`: `GetAnomalyMonitors` e `GetAnomalies` (cobrados como Cost Explorer, em cache de 1 h), `double` convertido pelo texto, `End` inclusivo da AWS virando `Period` exclusivo, causas raiz como contribuintes e anomalias com `Feedback = NO` descartadas. Sem monitor, aviso e só a baseline.
- `collectors/cloudtrail.py`: `LookupEvents` só de escrita (`ReadOnly = false`), filtrado pela origem do serviço (mapeamento explícito), teto de eventos e texto limpo de caracteres de controle.
- `collectors/cost_explorer.py`: agrupamento por `USAGE_TYPE` e filtro por `SERVICE`.
- `analysis/anomalies.py` (ADR-0011): baseline por mediana e MAD com z-score robusto, dias seguidos unidos, mínimos de impacto, unificação com a AWS, contribuintes por tipo de uso e valores formatados para os placeholders.
- `agents/` (ADR-0010): `LLMProvider` e `AnthropicProvider` (saída estruturada, `effort`, fallback `server-side-fallback-2026-07-01`, erros traduzidos sem a chave), `TokenBudget`, `ask_json` com uma nova tentativa, `placeholders` (nenhum dígito, link ou marcação fora de placeholder), `analyst` e `reporter`, prompts versionados em `agents/prompts/`.
- `pipeline.anomaly_report` e CLI `secforge-finops anomalies [--days N] [--explain] [--format md|json] [--config]`, com saída 3 se houver anomalia e 4 se parcial; tokens do LLM mostrados no fim. `anomalies --help` no smoke da CI.
- Config: `anomalies.detection_days`, `z_threshold`, `max_explained`, `cloudtrail_max_events`; `llm.model`, `llm.effort`, `llm.timeout_seconds`.
- Testes de arquitetura: só `agents/llm.py` importa `anthropic`/`httpx2`; `agents/` não importa boto3, subprocess nem socket. O conftest apaga `ANTHROPIC_API_KEY` em todo teste.
- Modelo de ameaças: T14 (texto injetado vira link ou instrução no relatório) e T10 atualizada.

Critérios de aceite da SPEC §14:

- LLM mockado em teste: `tests/unit/agents/fakes.py` (provider falso) em `test_analyst.py` e `test_anomalies_cli.py`; o provider real em `test_llm.py` com transporte `httpx2` falso, que confere o corpo enviado (`output_config` com JSON Schema, `fallbacks: "default"`, sem tools nem `temperature`).
- Nenhum dígito fora de placeholder: `test_placeholders.py::test_rejected_texts` e `test_digits_in_other_numeral_systems_are_rejected`; `test_analyst.py::test_digit_in_text_triggers_one_retry_with_the_reason`, `TestReporter::test_digits_are_rejected_then_retried` e `test_gives_up_after_second_failure`; de ponta a ponta, `test_anomalies_cli.py::test_llm_failure_keeps_report`.
- `anomalies --explain` de ponta a ponta: `test_anomalies_cli.py::test_explained_report_markdown` (snapshot em `tests/unit/__snapshots__/test_anomalies_cli.ambr`), sem chave (`test_without_key_report_has_no_explanations`) e parcial com CloudTrail ou Cost Explorer falhando.

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
All checks passed!
81 files already formatted
$ .venv/bin/mypy
Success: no issues found in 79 source files
$ .venv/bin/pytest -q
249 passed in 23.71s
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ secforge-finops anomalies --explain -c config/finops.example.yaml   # sem profile configurado
erro: não foi possível abrir o profile 'secforge-finops-reader': The config profile (secforge-finops-reader) could not be found. Crie-o com `aws configure sso` (ou ajuste aws.profile na configuração).
Chamadas pagas nesta execução: Cost Explorer 0 (cache: 0)
```

CI da PR #5 ([run 51176305841](https://github.com/Cosmess/secforge-fionops/actions/runs/51176305841)): Testes (Python 3.12) e (Python 3.14), Auditoria de dependências (pip-audit, já com o `anthropic` e as dependências dele) e Varredura de segredos, todos `pass`.

Não verificado: execução contra uma conta AWS real e contra a API real do LLM (sem credenciais neste ambiente; os testes nunca chamam nenhuma das duas). As respostas da AWS foram testadas com Stubber, que valida a forma contra o modelo do botocore; o pedido ao LLM foi conferido contra os tipos do SDK 2.25.0 (mypy) e o corpo HTTP gerado por ele, não contra uma resposta real do servidor.

### 2026-12-22 — F4: notificações e execução agendada

Entregue:

- Dependência: `jinja2` 3.1.6 (runtime, BSD-3-Clause), só para o e-mail.
- `notifiers/digest.py` (ADR-0012): `Digest` neutro em texto simples de uma linha, sem caracteres de controle nem de direção, montado a partir de `ReportData`, `AnomalyReport`, `WasteReport` e `RunReport`; contas mascaradas; `notifications.max_items` com "e mais N".
- Canais: `console`; `slack` (`chat.postMessage`, Block Kit, escape de `&`, `<` e `>`, `unfurl` desligado, dicas para `not_in_channel`, `invalid_auth` e outros); `teams` (Adaptive Card 1.4 no webhook do Workflows, marcadores Markdown neutralizados, 2xx aceito); `email` (multipart texto + HTML com autoescape, `Auto-Submitted`, STARTTLS obrigatório ou TLS direto, login opcional).
- `notifiers/http.py`: POST só `https://` pela biblioteca padrão, certificado verificado, sem redirecionamento, resposta limitada a 64 KiB e erros sem URL (exceção original suprimida). `notifiers/channels.py`: segredos lidos do ambiente na hora; canal sem variável fica indisponível sem impedir os outros. `deliver` isola cada canal.
- `analysis/run.py` e `pipeline.run_pipeline`: diário (custo do mês até ontem e anomalias) e semanal (últimos 7 dias, anomalias e desperdício); falha de uma parte vira `PartFailure`; orçamento de tokens único; `agents/reporter.summarize_run` com o prompt `reporter_run.md` (versão 1) e placeholders `cost_*`, `svc[i].*`, `anomaly[i].*`, `waste[i].*`.
- CLI: `run --daily | --weekly [--explain/--no-explain] [--notify/--no-notify] [--format md|json]` e `--notify` em `report`, `anomalies` e `waste`. Saída 1 se nenhuma parte rodou (a falha ainda é notificada), 4 se uma parte ou canal falhou, 3 com alerta. `run --help` no smoke da CI.
- Config: `notifications.console`, `max_items`, `timeout_seconds` por canal, canal do Slack validado, e-mail com `smtp_port`, `security`, `smtp_username_env`, `smtp_password_env`, `subject_prefix` e endereços validados; `email.mode` aceita só `smtp` (SES pela interface SMTP).
- Teste de arquitetura: `urllib`, `smtplib`, `socket` e `http` só em `notifiers/http.py` e `notifiers/email.py`.
- Modelo de ameaças: T15. SPEC §3, §4, §8 e §11 alinhadas com a ADR-0012.

Critérios de aceite da SPEC §14:

- Snapshots dos templates: `tests/unit/notifiers/test_payloads.py` (Slack, Teams, e-mail em texto e HTML, console), com um nome malicioso (`<!channel>`, link Markdown, `<script>`) que sai escapado em cada canal (`test_slack_escapes_mentions_and_links`, `test_teams_breaks_markdown_links`, `test_email_html_is_autoescaped`).
- Falha de canal isolada com código 4: `test_delivery.py::test_one_failing_channel_does_not_stop_the_others` e `test_enabled_channel_without_secret_is_unavailable_not_fatal`; de ponta a ponta, `test_run.py::test_run_channel_failure_exits_4_and_still_sends_the_rest` e `test_anomalies_cli.py::test_notify_sends_digest_and_failed_channel_exits_4`.
- Segredos fora das mensagens de erro: `test_slack_errors_are_readable_and_never_carry_the_token`, `test_teams_accepts_202_and_rejects_errors_without_leaking_url`, `test_https_post_network_error_hides_url`, `test_email_errors_are_safe`.

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
All checks passed!
97 files already formatted
$ .venv/bin/mypy
Success: no issues found in 94 source files
$ .venv/bin/pytest -q
301 passed in 25.03s
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ uv build --wheel   # templates e prompts no pacote
secforge_finops/notifiers/templates/email.html
secforge_finops/notifiers/templates/email.txt
secforge_finops/agents/prompts/reporter_run.md
$ secforge-finops run --daily -c finops.yaml   # Slack e Teams habilitados, sem credenciais AWS nem tokens
# FinOps AWS — resumo diário
Gerado em 22/12/2026 21:04 (America/Sao_Paulo) · sem alertas, parcial
## Partes que falharam
- Acesso à AWS: nenhuma credencial AWS encontrada. ...
notificação slack: falhou: variável de ambiente SLACK_BOT_TOKEN não definida
notificação teams: falhou: variável de ambiente TEAMS_WEBHOOK_URL não definida
exit=1
$ secforge-finops run -c finops.yaml
erro: use exatamente uma opção: --daily ou --weekly
exit=2
```

CI da PR #6 ([run 51204482482](https://github.com/Cosmess/secforge-fionops/actions/runs/51204482482)): Testes (Python 3.12) e (Python 3.14), Auditoria de dependências (pip-audit, já com o `jinja2`) e Varredura de segredos, todos `pass`.

Não verificado: envio real para um workspace do Slack, um canal do Teams e um servidor SMTP (sem tokens neste ambiente; os testes usam transportes falsos), e execução contra uma conta AWS real. O formato do Block Kit e da mensagem do Workflows segue a documentação pública das plataformas, não uma resposta real; o escape do Markdown no Teams depende do renderizador dele aceitar barra invertida.

### 2026-12-22 — F5: MCP server

Entregue:

- Dependência: `mcp` 1.30.0 (runtime, MIT). Traz `starlette`, `uvicorn`, `httpx`, `pydantic-settings`, `jsonschema` e outras, todas MIT, BSD-3-Clause ou Apache-2.0 (conferido nos metadados instalados).
- `mcp_server/server.py` (ADR-0013): `FastMCP` por stdio com `get_cost_summary(period, group_by)`, `get_anomalies(days, explain)`, `list_waste(min_savings_usd)` e `get_recommendations(source)`; todas com `readOnlyHint`, sem `destructiveHint`; argumentos validados por esquema; trabalho numa thread; erros como erro de tool; instruções do servidor.
- `mcp_server/service.py`: núcleo sem o SDK; `CallBudget` único da sessão; uma tool por vez; sessão AWS aberta na primeira tool; resultado com Markdown e JSON, IDs de conta mascarados (inclusive em ARNs, sem tocar em valores decimais) e corte acima de 200 mil caracteres.
- `pipeline.recommendations_report` e `run_waste_scan(compute_optimizer=, hub=)`: só a fonte pedida, sem os scanners de inventário; Savings Plans separados do Hub pelo `actionType`.
- CLI `secforge-finops mcp [--config]`, com o SDK carregado só nesse comando; `mcp --help` no smoke da CI.
- Testes de arquitetura: o SDK `mcp` só em `mcp_server/`; `mcp_server/` não importa `remediation/`.
- Modelo de ameaças: T16. README com a configuração do Claude Code e do Claude Desktop.
- Fora desta fase, como a SPEC prevê: `propose_remediation` e `get_plan_status` (F7, com os planos).

Critérios de aceite da SPEC §14:

- Teste de contrato das tools: `tests/unit/test_mcp.py::test_only_read_only_tools_are_exposed` (nomes exatos, anotações e esquemas), `test_invalid_arguments_are_refused_before_any_work`, `test_service_errors_become_tool_errors_with_actionable_text`, `test_budget_is_shared_across_tool_calls`; de ponta a ponta pelo processo real, `test_stdio_server_end_to_end` (handshake, lista de tools e erro sem credenciais).
- Nenhuma tool de escrita: o mesmo teste de contrato recusa nomes com `approve`, `execute`, `delete`, `stop`, `release`, `write`, `create` ou `modify`, e `test_mcp_server_never_reaches_remediation` impede o import do executor.

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
All checks passed!
100 files already formatted
$ .venv/bin/mypy
Success: no issues found in 97 source files
$ .venv/bin/pytest -q
313 passed in 25.33s
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ secforge-finops mcp --config /nao/existe.yaml; echo $?
configuração não encontrada em /nao/existe.yaml. Copie config/finops.example.yaml ou rode `secforge-finops init` (F6).
1
```

CI da PR #7 ([run 51207433286](https://github.com/Cosmess/secforge-fionops/actions/runs/51207433286)): Testes (Python 3.12) e (Python 3.14), Auditoria de dependências (pip-audit, já com o `mcp` e as dependências dele) e Varredura de segredos, todos `pass`.

Não verificado: uso dentro do Claude Code e do Claude Desktop de verdade (o teste por stdio usa o cliente do próprio SDK) e respostas de uma conta AWS real.

### 2026-12-22 — F6: skill, onboarding e diagnóstico

Entregue:

- Templates IAM movidos de `config/iam/` para o pacote (`src/secforge_finops/iam/`, ADR-0014), para virem com `uv tool install`: `reader-policy.json` (com `DoctorExecutorCheck`: `iam:GetRole`, `iam:ListRolePolicies` e `iam:GetRolePolicy` só na role executor), `executor-policy.json` (SPEC §7), trust policies de reader e executor (esta com `ExternalId`), `member-account-roles.yaml` (CloudFormation para uma conta ou StackSet; executor só com `CreateExecutor=true`, `ExternalId` obrigatório por `Rule`) e módulo Terraform que lê os mesmos JSON e troca a chave de proteção por `var.protected_tag_key`.
- `onboarding.py` + `secforge-finops init`: perguntas (ou `--yes` com `--region`, `--accounts`, `--profile`, `--currency`, `--protected-tag-key`), validação com `FinOpsConfig` antes de gravar, diretório 0700 e arquivo 0600, recusa sobrescrever sem `--force`, templates copiados para `<config>/iam/` com a chave escolhida, comandos de deploy (CloudFormation, StackSet, Terraform) e linhas de cron, systemd service/timer (`SuccessExitStatus=3 4`) e `schtasks`. Nada é executado na AWS.
- `collectors/diagnostics.py` + `doctor.py` + `secforge-finops doctor [--format json]`: configuração, LLM, segredos dos canais, credencial (aviso para access key de longa duração), regiões (inexistente ou não habilitada), Cost Explorer, monitors, tags de custo, opt-in do Compute Optimizer e do Hub, seis APIs de inventário, role reader nas contas de `aws.accounts` e chave de proteção igual na config e na política inline da executor. Sai com 1 se houver falha; até três chamadas pagas à Cost Explorer.
- `remediation.protected_tag_key` validada (caracteres de tag, sem prefixo `aws:`).
- Skill `skills/finops-aws/` (`SKILL.md`, `references/report-format.md`, `references/playbook-rules.md`), só com as quatro tools do MCP server.
- Mensagens de acesso negado e de assume-role apontam para os arquivos do `init`.
- Docs: `docs/agendamento.md`, README (instalação, `init`, `doctor`, skill), SPEC §4/§7/§16 com o novo caminho, arquitetura, T17 no modelo de ameaças, ADR-0014. CI: `init --help` e `doctor --help` no smoke.

Critérios de aceite da SPEC §14 / ROADMAP F6:

- `init` sem AWS: `tests/unit/test_onboarding.py` (permissões 0600/0700, recusa sobrescrever, respostas inválidas não chegam ao disco, modo interativo e `--yes`); `test_init_only_writes_local_files` impede import de `aws/`, `collectors/` e `remediation/`.
- `doctor` explica sem ativar: `tests/unit/test_doctor.py` (23 testes com Stubber por serviço: credencial ausente e de longa duração, região com erro de digitação e não habilitada, Cost Explorer negado, sem monitor, tag sem dados, opt-in ausente, permissões negadas listadas, conta sem role mascarada, chave de proteção divergente, executor ausente, canal sem segredo, CLI sem config e sem credencial).
- Templates coerentes: `tests/unit/test_iam_and_skill.py` (reader só com `Get/List/Describe/Lookup`, toda sonda do `doctor` coberta pela reader, CloudFormation idêntico aos JSON, Terraform lendo os mesmos arquivos, chave trocada em todos os templates) e skill que só cita tools existentes e nenhum comando de escrita da AWS CLI.

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
All checks passed!
107 files already formatted
$ .venv/bin/mypy
Success: no issues found in 104 source files
$ .venv/bin/pytest -q
367 passed in 28.01s
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ cfn-lint src/secforge_finops/iam/member-account-roles.yaml; echo $?   # cfn-lint 1.64.0, venv descartável
0
$ uv build --wheel && unzip -l dist/*.whl | grep iam/
secforge_finops/iam/executor-policy.json … terraform/versions.tf   (10 arquivos)
$ uv tool install .   # diretórios de ferramenta descartáveis
$ secforge-finops init --yes --region us-east-1; echo $?
Configuração gravada em …/finops.yaml
Templates IAM em …/iam (chave de proteção 'finops:protected')
0
$ ls -la …   # finops.yaml -rw-------, diretório drwx------
$ secforge-finops doctor; echo $?   # sem credenciais AWS
[ok]     Configuração: …/finops.yaml
[pulado] LLM: ANTHROPIC_API_KEY não definida: tudo funciona, só sem explicações e resumos
[pulado] Canais: nenhum canal externo habilitado
[falha]  Credenciais AWS: … Crie-o com `aws configure sso` …
1 falha(s), 0 aviso(s). Nada foi alterado na conta.
1
```

CI da PR #8 ([run 51211480754](https://github.com/Cosmess/secforge-fionops/actions/runs/51211480754)): Testes (Python 3.12) e (Python 3.14), com `init --help` e `doctor --help` no smoke, Auditoria de dependências e Varredura de segredos, todos `pass`.

Não verificado: o módulo Terraform (sem `terraform` neste ambiente; só os testes de texto), deploy real do CloudFormation/StackSet, o `doctor` contra uma conta AWS real e a skill carregada no Claude Code de verdade.

### 2026-12-22 — F6b: modo Claude Code

Entregue:

- `claude/hooks/finops-guard` (ADR-0015): hook `PreToolUse` só com stdlib (Python 3.9+), sem importar o pacote. Responde `deny` ou `ask` em `hookSpecificOutput` (formato conferido na documentação de hooks do Claude Code em 2026-12-22) e, sem objeção, nada; nunca `allow`. Allowlist de leitura para a AWS CLI; nega `assume-role`, leituras que devolvem segredo, `--cli-input-json/yaml`, `--generate-cli-skeleton`, SDK com verbo de escrita, IaC (`terraform/tofu apply|destroy`, `cdk deploy`, `pulumi up`, `sam deploy`…), `secforge-finops approve`/`execute --execute`, import da remediação, arquivos de credencial (`~/.aws/credentials`, caches de SSO e CLI, `.env`) e listagem do ambiente. Pergunta antes de Cost Explorer e `GetMetricData` pela CLI, `--endpoint-url` e profile ou região fora de `guard.json`. Normaliza `;`, `&&`, `||`, `|`, `&`, quebra de linha, `$(...)`, crases, `<(...)`, `<<<`, heredoc, `bash -c`, `eval`, `env`/`env -S`, `xargs`, `find -exec`, `sudo`/`timeout`/`nohup`/`command`/`exec`…, `uv run`/`uvx`/`pipx run`/`npx`, `python -m awscli`, `docker run amazon/aws-cli`, caminho absoluto, `\aws`, maiúsculas e opções globais em qualquer posição. O que não dá para analisar é negado. `deny`/`ask` vão para `guard.log` (0600, segredos redigidos).
- `claude/hooks/finops-guard-test`: 162 casos pelo hook real (stdin → stdout), inclusive as tentativas de contorno da SPEC §14, entrada inválida e o log.
- `claude/agents/finops-analyst.md` (só as quatro tools do MCP) e `claude/commands/{custos,anomalia,desperdicio,plano}.md`, instalados como skills pessoais com `disable-model-invocation: true`. `/plano` explica que os planos chegam na `v0.2.0` e nunca aprova.
- `install-claude.sh`: copia tudo para `~/.claude` (ou `--claude-dir`), backup `.bak-<data>` só do que muda, mescla o hook em `settings.json` num grupo próprio (matcher `Bash|Read|Grep|Glob`) sem tocar nos outros `PreToolUse` e sem sobrescrever arquivo inválido, grava `guard.json` com `secforge-finops config guard`, registra o MCP só se `claude mcp get` falhar, roda a suíte no fim e tem `--uninstall`.
- `secforge-finops config guard`: profiles e regiões da config (mais `us-east-1`) em JSON.
- `NOTICE` (Apache-2.0) para quem reaproveitar o guard. Ruff e mypy cobrem os scripts sem extensão; CI com a suíte do guard e `shellcheck`.

Critérios de aceite da SPEC §14 (F6b):

- Suíte do guard verde com as tentativas de contorno: `bash -c`, `$(...)`, caminho absoluto, opções globais antes do serviço, `--cli-input-json` e mais (`finops-guard-test`, 162/162; `tests/unit/test_claude_mode.py::TestGuard::test_suite_passes`).
- Instalador idempotente: `test_installer_merges_and_is_idempotent` (segunda execução sem backup, sem cópia, sem hook duplicado e sem novo `mcp add`).
- Hook mesclado sem apagar um `PreToolUse` existente: o mesmo teste mantém o `bb-guard` intacto; `test_uninstall_keeps_other_hooks`; `test_invalid_settings_are_never_overwritten`.

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests claude && .venv/bin/ruff format --check src tests claude
All checks passed!
115 files already formatted
$ .venv/bin/mypy && .venv/bin/mypy --strict claude/hooks/finops-guard-test
Success: no issues found in 106 source files
Success: no issues found in 1 source file
$ .venv/bin/pytest -q
384 passed in 76.83s (0:01:16)
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ python3 claude/hooks/finops-guard-test          # também com o /usr/bin/python3 3.9.6 do macOS
finops-guard: 162/162 casos ok
$ shellcheck install-claude.sh; echo $?             # ShellCheck 0.12.0, venv descartável
0
$ ./install-claude.sh --claude-dir …/claude --no-mcp   # settings.json com um bb-guard
  backup       …/settings.json.bak-20261222-215839
  hook mesclado …/settings.json (outros hooks PreToolUse mantidos: 1)
  gravado      …/state/guard.json
finops-guard: 162/162 casos ok
$ ./install-claude.sh --claude-dir …/claude --no-mcp   # de novo: tudo "sem mudança"
$ claude mcp get nao-existe-xyz; echo $?            # Claude Code 2.1.326
1
```

CI da PR #9 ([run 51214829703](https://github.com/Cosmess/secforge-fionops/actions/runs/51214829703)): Testes (Python 3.12) e (Python 3.14), com a suíte do guard, `shellcheck` do instalador e ruff/mypy nos scripts, Auditoria de dependências e Varredura de segredos, todos `pass`.

Não verificado: o hook dentro de uma sessão real do Claude Code (o formato segue a documentação; os testes chamam o script como o Claude Code chama, por stdin), o registro real do MCP pelo instalador (os testes usam um `claude` falso) e o código de saída de `claude mcp get` para um servidor existente (só o de ausente foi observado).

### 2026-12-22 — F7: remediação pela CLI

Entregue:

- `remediation/playbooks/`: `ebs_snapshot_and_delete`, `eip_release`, `ec2_stop` e `snapshot_delete` (fora de `enabled_playbooks` por padrão). Puros: precondições da SPEC §5.1 sobre o estado lido pela reader, passos declarativos (a tag `finops:action` primeiro), ações IAM e ARNs da session policy, impressão digital do estado. Registro com checagem de consistência contra `PLAYBOOK_IDS` e `PLAYBOOK_FOR_KIND` no import.
- `collectors/resource_state.py`: estado atual de volume, EIP (com PTR), instância (instance store pelo tipo, `DisableApiStop`, ASG) e snapshot (AMI, Backup, compartilhamento), só com a role reader. As regras de bloqueio comuns foram para `analysis/blockers.py` (puro), usadas pelos scanners e pelos playbooks.
- `cache/findings.py`: o `waste` (e `run --weekly` e `list_waste`, pelo `pipeline.waste_report`) salva o inventário; o planner só aceita achados dele, com idade máxima `remediation.findings_max_age_hours`.
- `agents/guards.py`, `remediation/planner.py`, `store.py`, `approvals.py`, `describe.py`, `executor.py` e `audit/log.py`, como no ADR-0016.
- CLI: `plan`, `plans`, `approve`, `reject`, `execute`, `audit verify|show`. Config nova: `remediation.snapshot_timeout_minutes` e `findings_max_age_hours`.
- MCP: `propose_remediation` e `get_plan_status`, só com `remediation.enabled`; `/plano`, o agente `finops-analyst` e a skill usam as duas. `finops-guard`: `execute` sem `--execute` e `reject` perguntam; `--execute=…` é negado (168 casos).
- `docs/remediacao.md`, ADR-0016 (com nota no ADR-0013), T19 no modelo de ameaças, notas na SPEC §5, §9 e §12, README, arquitetura, CHANGELOG, ROADMAP e CI (smoke dos comandos novos).

Decisões que não estavam na SPEC (ADR-0016): plano determinístico sem o agente `optimizer`; dry-run sem aprovação só local; waiter do snapshot pela reader; `reject` também revoga aprovação; guard pergunta antes do dry-run, porque ele assume a role executor.

Critérios de aceite da SPEC §14 (F7), com os testes que os cobrem:

- ARN fora do inventário rejeitado: `test_playbooks.py::TestGuard::test_plan_outside_inventory_is_rejected`, `test_flow.py::TestPlanner::test_finding_outside_inventory_is_rejected`.
- Tag protegida bloqueia: `test_protection_tag_blocks_every_playbook`, `test_protected_resource_never_becomes_a_plan`, `test_protection_added_after_approval_aborts`.
- Executor não consegue alterar a tag de proteção: os passos só gravam `finops:action` e `finops:source-volume` (`test_steps_only_write_allowed_tags_and_mark_the_plan`); a session policy só libera ações da política da executor, que nega `CreateTags`/`DeleteTags` na chave (`test_session_policy_is_scoped_to_the_plan`; a política IAM já tinha teste na F6).
- ASG/EKS/spot bloqueados e snapshot de AMI/Backup bloqueado: `test_ec2_stop_blockers`, `test_snapshot_delete_blockers`.
- Hash divergente aborta: `test_tampered_plan_aborts` (plano editado no disco depois da aprovação).
- TTL expirado aborta: `test_expired_approval_aborts`, `test_expired_plan_cannot_be_approved`.
- Dry-run padrão: `test_approved_dry_run_changes_nothing` (nenhuma tag, snapshot ou exclusão) e `test_unapproved_dry_run_is_local_only` (a sessão base explode se usada).
- Além disso: fluxo completo com snapshot marcado e volume apagado, EIP liberado e instância parada, snapshot antigo apagado, recurso alterado ou apagado aborta, sem `ExternalId` aborta, timeout do snapshot mantém o volume, DryRun recusado ou sem `DryRunOperation` aborta, auditoria detecta edição, exclusão, troca de ordem e linha inválida, ID de plano com `../` recusado, MCP nunca alcança `approvals`/`executor` (teste de arquitetura transitivo).

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests claude && .venv/bin/ruff format --check src tests claude
All checks passed!
138 files already formatted
$ .venv/bin/mypy && .venv/bin/mypy --strict claude/hooks/finops-guard-test
Success: no issues found in 129 source files
Success: no issues found in 1 source file
$ .venv/bin/pytest -q
482 passed in 80.69s (0:01:20)
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ python3 claude/hooks/finops-guard-test claude/hooks/finops-guard
finops-guard: 168/168 casos ok
$ shellcheck install-claude.sh; echo $?
0
$ SECFORGE_FINOPS_HOME=<descartável> secforge-finops plan -c config/finops.example.yaml; echo $?
erro: remediação desligada. Ligue remediation.enabled na configuração e crie a role executor (ver docs/remediacao.md).
1
$ secforge-finops plans ../x; echo $?
erro: ID de plano inválido: '../x' (formato plan-<12 hex>)
1
```

Sondagem do moto 5.x antes dos testes: `create_tags`, `create_snapshot`, `delete_volume`, `release_address`, `stop_instances` e `delete_snapshot` com `DryRun=True` respondem `DryRunOperation`; `sts:AssumeRole` com `Policy` e `ExternalId` devolve credenciais temporárias; o waiter `snapshot_completed` passa na primeira consulta.

CI da PR #10 ([run 51221106405](https://github.com/Cosmess/secforge-fionops/actions/runs/51221106405)): Testes (Python 3.12) e (Python 3.14), com a suíte do guard, `shellcheck` e o smoke dos comandos novos, Auditoria de dependências e Varredura de segredos, todos `pass`.

Não verificado: execução numa conta AWS real (a avaliação da session policy e da `DenyProtectionTagTampering` pelo IAM de verdade, que o moto não aplica), o fluxo `approve` num terminal real (os testes injetam o TTY e a resposta) e as tools de plano num cliente MCP real.

### 2026-12-22 — F8: aprovação pelo Slack

Entregue:

- Dependências novas: `slack-bolt` 1.31.2 e `slack-sdk` 3.53.0, ambas MIT; o Bolt só depende do `slack_sdk`, que não tem dependência obrigatória (conferido no PyPI). O Socket Mode usa o cliente embutido do `slack_sdk`, só com a biblioteca padrão.
- `notifiers/slack_plans.py`: mensagem do plano em Block Kit (detalhes escapados, botão Aprovar com diálogo de confirmação, Recusar, comando da CLI sempre presente), valor do botão `plan-id|plan_hash`, checagem dos prefixos `xoxb-`/`xapp-`. `SlackNotifier.post` reaproveita o envio da F4.
- `remediation/slack_approval.py`: decisão sem rede (allowlist também para recusar, hash do botão, plano pendente e no prazo), tudo auditado; execução opcional injetada.
- `notifiers/slack_listener.py`: único módulo com o Bolt; ack imediato, decisão substitui a mensagem, recusa é efêmera; bot token recusado vira erro acionável sem ecoar a resposta.
- CLI: `slack-listen`; `plan --notify`; `run --weekly` gera planos pendentes (`remediation.plan_on_weekly`, padrão true) e manda só os novos. Config nova: `remediation.plan_on_weekly` e `execute_on_slack_approval` (padrão false). `approve` passou a auditar também recusa por estado (expirado, já decidido).
- Testes sem rede: `tests/conftest.py` bloqueia `socket.connect` (fora socket Unix) e desliga o IMDS do botocore. Ao ligar o bloqueio, `tests/unit/aws/test_session.py::test_missing_credentials_is_actionable` falhou: a cadeia de credenciais tentava o IMDS (169.254.169.254) de verdade desde a F1. E o primeiro teste do Bolt chegou a chamar `auth.test` no slack.com (resposta `invalid_auth`) antes do bloqueio existir; os dois estão corrigidos.
- `docs/slack/app-manifest.yaml` (campos e escopo `connections:write` do token de app conferidos em docs.slack.dev em 2026-12-22), seção Slack em `docs/remediacao.md`, ADR-0017, T8 atualizado, notas na SPEC §9 e §11, README, arquitetura, CHANGELOG, ROADMAP, CLAUDE.md e CI.

Critérios de aceite da SPEC §14 (F8):

- Aprovador fora da allowlist recusado e auditado: `test_slack_approval.py::TestDecision::test_outsider_is_refused_and_audited` (aprovar e recusar) e `TestListener::test_refusal_is_ephemeral` (pelo Bolt).
- Plano expirado recusado: `TestDecision::test_expired_plan_is_refused_and_audited`.
- Além disso: botão de plano alterado ou adulterado recusado, clique duplo, recusa, execução só com o opt-in, escape de nome malicioso na mensagem, `slack-listen` recusa configuração ruim, `plan --notify` manda uma vez só e falha vira saída 4, `run --weekly` gera e manda só os planos novos, manifest mínimo, e testes de arquitetura (Bolt só no listener; a decisão do Slack nunca alcança o executor).

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests claude && .venv/bin/ruff format --check src tests claude
All checks passed!
$ .venv/bin/mypy && .venv/bin/mypy --strict claude/hooks/finops-guard-test
Success: no issues found in 133 source files
Success: no issues found in 1 source file
$ .venv/bin/pytest -q
509 passed
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ python3 claude/hooks/finops-guard-test claude/hooks/finops-guard
finops-guard: 169/169 casos ok
```

CI da PR #11 ([run 51226472433](https://github.com/Cosmess/secforge-fionops/actions/runs/51226472433)): Testes (Python 3.12) e (Python 3.14), Auditoria de dependências (`pip-audit` com `slack-bolt` e `slack-sdk`) e Varredura de segredos, todos `pass`.

Não verificado: o listener conectado a um workspace real (Socket Mode, ack em 3 s, `respond` substituindo a mensagem), a aparência da mensagem no Slack e o manifest importado de verdade.
