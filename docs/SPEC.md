# Especificação — SecForge FinOps

- **Versão:** 1.0
- **Data:** 2026-12-22
- **Estado:** fonte única de requisitos. Mudanças entram por PR, com ADR quando alterarem uma decisão.

Parte da família **SecForge** (ao lado de `secforge-ai` e `secforge-pipelines`). Agente de FinOps para AWS: relatório de custos, detecção e explicação de anomalias, caça a desperdício/rightsizing e remediação **com aprovação humana**. Um único núcleo, várias interfaces: CLI local, execução agendada, bot do Slack, notificações (Slack, Microsoft Teams, e-mail) e MCP server + skill para uso dentro do Claude.

- Repositório: [`Cosmess/secforge-fionops`](https://github.com/Cosmess/secforge-fionops) · Projeto e distribuição: `secforge-finops` · Pacote Python: `secforge_finops` · Comando: `secforge-finops` · Estado local: `~/.secforge-finops/`
- Licença: Apache-2.0 (mesma da família).

> Leia esta especificação inteira antes de escrever código. As seções "Regras invioláveis" e "Gotchas da AWS" têm prioridade sobre qualquer outra decisão.

> **Apoio de desenvolvimento (opcional):** se existir no marketplace do Claude Code um plugin oficial da AWS com a skill `aws-billing-and-cost-management` (referenciado como `aws-core@claude-plugins-official`; **confirme o nome antes de instalar**), use-o ao escrever ou alterar collectors (`src/secforge_finops/collectors/`). Se não existir ou não estiver instalado, avise o usuário e siga com a documentação oficial da AWS (boto3 e Cost Explorer API Reference). Não é bloqueante.

---

## 0. Como o produto opera

Não é um agente autônomo em loop. É um **pipeline determinístico com etapas de LLM**, exposto por várias portas. Todas as portas chamam o mesmo núcleo.

| Modo | Como roda | Para quê | Pode alterar a AWS? |
|---|---|---|---|
| **CLI** | `secforge-finops report`, `waste`, `anomalies`… no terminal | Uso interativo e investigação | Só via `approve` + `execute --execute` |
| **Agendado** | `secforge-finops run --daily/--weekly` via cron, systemd timer ou Agendador do Windows (ou container/CI agendado) | O "agente" que trabalha sozinho: coleta, analisa, explica com LLM, gera planos pendentes e notifica | Não. Só cria planos pendentes |
| **Bot do Slack** | `secforge-finops slack-listen` (processo contínuo, Socket Mode) | Botões Aprovar/Recusar nas mensagens | Executa só após aprovação válida de aprovador da allowlist |
| **MCP server** | `secforge-finops mcp` (stdio), iniciado pelo Claude Code/Desktop | Conversar com o Claude sobre custos usando dados reais | Não. Só leitura + `propose_remediation` |
| **Skill** | `skills/finops-aws/SKILL.md` no Claude | Ensina o Claude o fluxo de investigação e as regras | Não |
| **Modo Claude Code** | Agente `finops-analyst` + comandos `/custos`, `/anomalia`, `/desperdicio`, `/plano` + hook `finops-guard`, instalados em `~/.claude` por `install-claude.sh` (ver §13.1) | Investigação conversacional dentro do Claude Code, no mesmo formato do agente-bugbounty, podendo rodar na mesma VPS | Não. O `finops-guard` bloqueia AWS CLI/SDK mutável no Bash; a única porta de escrita continua sendo `approve` + `execute` |

O LLM é opcional: sem `ANTHROPIC_API_KEY`, tudo funciona sem as explicações e o resumo executivo.

Importante: o bot do Slack só responde aos botões enquanto o processo `slack-listen` estiver de pé. Rodando no notebook, os botões param quando a máquina dorme e os planos expiram pelo TTL. Para aprovação via Slack confiável, rodar o listener num host sempre ligado (VM pequena, container). A aprovação pela CLI sempre funciona.

---

## 1. Objetivo e escopo

**Fazer:**
1. **Relatório de custos** — custo por serviço, conta, região e tag; comparação MoM/WoW; previsão de fechamento do mês.
2. **Anomalias** — ler AWS Cost Anomaly Detection + detecção própria (desvio vs. baseline); explicar a causa correlacionando com recursos e eventos do CloudTrail.
3. **Desperdício e rightsizing** — EBS não anexado, snapshots antigos, EIP sem associação, instâncias ociosas, NAT Gateway parado, load balancer sem target, recomendações do Compute Optimizer e do Cost Optimization Hub, Savings Plans.
4. **Remediação com aprovação** — o agente propõe, o humano aprova, código determinístico executa.
5. **Entrega** — CLI local, Slack, Teams, e-mail.
6. **Integração Claude** — MCP server + skill.

**Ordem de lançamento:** primeiro uma versão **somente leitura** (relatório, desperdício, anomalias, notificações, MCP e skill), usada por algumas semanas para calibrar os scanners (falso positivo em desperdício é comum). A remediação entra depois (ver §14).

**Fora do escopo da v1:** dashboard web, compra automática de Savings Plans/RI, remediação totalmente autônoma, `terminate` de instâncias, Azure/GCP.

---

## 2. Stack

| Camada | Escolha |
|---|---|
| Linguagem | Python 3.12+ |
| Pacotes/ambiente | `uv` (lockfile commitado) |
| AWS | `boto3` + `botocore` (tipos via `boto3-stubs`) |
| Dados | `pydantic` v2 (todos os modelos); agregações em Python com `Decimal` ([ADR-0008](adr/0008-agregacoes-em-decimal-sem-polars.md); `polars` só se o volume justificar) |
| Cache/estado | SQLite (`sqlite3` stdlib ou `sqlmodel`) em `~/.secforge-finops/` |
| CLI | `typer` + `rich` |
| LLM | Anthropic Python SDK (tool use) atrás de uma interface `LLMProvider` para permitir troca |
| MCP server | SDK oficial `mcp` (FastMCP), transporte stdio |
| Slack | `slack_bolt` em **Socket Mode** (sem endpoint público) |
| Teams | Webhook do **Workflows (Power Automate)** com Adaptive Card — só notificação |
| E-mail | SMTP (`smtplib`) sempre cifrado (STARTTLS ou TLS direto); Amazon SES pela interface SMTP dele (ADR-0012) |
| Templates | `jinja2` para o e-mail (HTML com autoescape e texto puro); Block Kit e Adaptive Card montados como dicionário (ADR-0012) |
| Testes | `pytest`, `botocore.stub.Stubber` (Cost Explorer & cia.), `moto` (EC2/EBS/ELB), `syrupy` para snapshots de relatório |
| Qualidade/segurança | `ruff`, `mypy --strict`, `bandit`, `pip-audit`, `gitleaks`, `semgrep` |

Não usar framework de agentes pesado (CrewAI/LangChain) na v1. O orquestrador é código Python simples chamando o LLM com tools tipadas; isso mantém o fluxo auditável. Se depois precisar de multiagentes, a interface `Agent` já permite.

---

## 3. Arquitetura

```
                ┌───────────────────────────────────────────────┐
                │                 Interfaces                    │
                │  CLI (typer)   MCP server (stdio)   Scheduler │
                │  Slack listener (Socket Mode)                 │
                └───────┬───────────────┬──────────────┬────────┘
                        │               │              │
                ┌───────▼───────────────▼──────────────▼────────┐
                │              Core (secforge_finops)           │
                │                                               │
  AWS (read) ──►│ collectors ─► cache ─► analysis ─► findings   │
  role: reader  │   (boto3)    (sqlite)   (polars,   (pydantic) │
                │                          determin.)    │      │
                │                                        ▼      │
                │                         agents (LLM): explica,│
                │                         prioriza, redige,     │
                │                         PROPÕE ações          │
                │                                        │      │
                │                 remediation: plan ─► approval │
                │                 ─► executor (playbooks)       │
  AWS (write) ◄─┤                 role: executor (só aqui)      │
  role: executor│                                               │
                │ notifiers: slack | teams | email | console    │
                │ audit: JSONL append-only                      │
                └───────────────────────────────────────────────┘
```

Princípio central: **o LLM só vê números já calculados e só devolve dados estruturados validados**. Toda chamada à AWS, toda conta e toda execução são código determinístico.

---

## 4. Estrutura do repositório

```
secforge-finops/
├── CLAUDE.md
├── README.md
├── ROADMAP.md
├── CHANGELOG.md
├── SECURITY.md
├── LICENSE                        # Apache-2.0
├── pyproject.toml
├── uv.lock
├── docs/
│   ├── progress.md                # estado real + "Ponto de retomada"
│   ├── architecture.md
│   ├── threat-model.md
│   └── adr/
├── config/
│   └── finops.example.yaml        # nunca commitar finops.yaml real
├── src/secforge_finops/
│   ├── __init__.py
│   ├── iam/                       # templates no pacote; o `init` copia para ~/.secforge-finops/iam/
│   │   ├── reader-policy.json
│   │   ├── executor-policy.json
│   │   ├── reader-trust-policy.json
│   │   ├── executor-trust-policy.json
│   │   ├── member-account-roles.yaml   # CloudFormation (conta única ou StackSet multi-conta)
│   │   └── terraform/
│   ├── config.py                  # pydantic-settings, carrega YAML + env
│   ├── models.py                  # CostRecord, Anomaly, Finding, ActionPlan, Approval…
│   ├── aws/
│   │   ├── session.py             # perfis, assume-role reader/executor, regiões, contas
│   │   ├── budget.py              # contador/limite de chamadas pagas (CE + CloudWatch)
│   │   └── pagination.py
│   ├── collectors/
│   │   ├── cost_explorer.py       # GetCostAndUsage, GetCostForecast, GetDimensionValues
│   │   ├── anomalies.py           # GetAnomalies, GetAnomalyMonitors
│   │   ├── optimization_hub.py    # Cost Optimization Hub
│   │   ├── compute_optimizer.py
│   │   ├── savings_plans.py
│   │   ├── cloudtrail.py          # LookupEvents p/ correlação de anomalias
│   │   └── inventory/             # scanners de desperdício por recurso
│   │       ├── ebs.py  snapshots.py  eip.py  ec2_idle.py  nat.py  elb.py
│   ├── cache/
│   │   └── store.py               # SQLite, chave = hash(api, params, conta), TTL por API
│   ├── analysis/
│   │   ├── costs.py               # agregações, MoM/WoW, top N, previsão
│   │   ├── anomalies.py           # baseline própria (mediana + MAD / z-score robusto)
│   │   ├── waste.py               # consolida findings e estima US$/mês
│   │   ├── formatting.py          # formatação canônica de dinheiro/percentual (pt-BR)
│   │   └── money.py               # Decimal, arredondamento, conversão de moeda
│   ├── agents/
│   │   ├── llm.py                 # interface LLMProvider + impl Anthropic
│   │   ├── prompts/               # prompts versionados (.md)
│   │   ├── analyst.py             # explica anomalias
│   │   ├── optimizer.py           # prioriza findings e propõe ActionPlan
│   │   ├── reporter.py            # redige resumo executivo com placeholders
│   │   └── guards.py              # validação da saída do LLM contra o inventário
│   ├── remediation/
│   │   ├── playbooks/             # 1 arquivo por ação, allowlist
│   │   │   ├── base.py            # inclui preconditions() obrigatório
│   │   │   ├── ebs_snapshot_and_delete.py
│   │   │   ├── eip_release.py
│   │   │   ├── ec2_stop.py
│   │   │   └── snapshot_delete.py
│   │   ├── planner.py             # Finding -> ActionPlan (com dry-run)
│   │   ├── approvals.py           # estado, TTL, hash do plano, quem aprovou
│   │   └── executor.py            # assume role executor c/ session policy restrita
│   ├── notifiers/
│   │   ├── base.py  digest.py  channels.py  http.py
│   │   ├── console.py  slack.py  teams.py  email.py
│   │   └── templates/             # jinja2: email.html, email.txt
│   ├── audit/
│   │   └── log.py                 # JSONL append-only, hash encadeado
│   ├── mcp_server/
│   │   └── server.py
│   └── cli.py
├── skills/
│   └── finops-aws/
│       ├── SKILL.md
│       └── references/
│           ├── playbook-rules.md
│           └── report-format.md
├── claude/                        # modo Claude Code (§13.1)
│   ├── agents/finops-analyst.md
│   ├── commands/                  # custos.md, anomalia.md, desperdicio.md, plano.md
│   └── hooks/
│       ├── finops-guard           # script único, só stdlib, sem dependência do pacote
│       └── finops-guard-test      # suíte de casos do guard
├── install-claude.sh              # instala agente, skill, comandos, hook e MCP em ~/.claude
└── tests/
    ├── unit/  integration/  fixtures/  snapshots/
```

---

## 5. Regras invioláveis (segurança)

1. **Duas identidades IAM separadas.**
   - `secforge-finops-reader`: somente leitura (ver `src/secforge_finops/iam/reader-policy.json`). É a única usada por collectors, analysis, agents e MCP server.
   - `secforge-finops-executor`: assumida **somente** em `remediation/executor.py`, **somente** após aprovação válida, com **session policy** (`AssumeRole` `Policy=`) restringindo a ação e o ARN exatos do plano aprovado. Duração mínima da sessão (900 s).
2. **O LLM nunca recebe credenciais, nunca chama boto3 e nunca executa nada.** As tools expostas ao LLM são de leitura sobre dados já coletados/cacheados.
3. **Ações só via allowlist de playbooks.** O `ActionPlan` (pydantic) tem `playbook_id` + `resource_arn` + `params`. `agents/guards.py` rejeita qualquer plano cujo `playbook_id` não exista ou cujo `resource_arn` não esteja no inventário coletado. Nada de comando livre, shell ou chamada genérica de API. (F7: o plano é gerado pelo código a partir do último inventário do `waste`, com idade máxima configurável, e não pelo LLM; ver ADR-0016.)
4. **Conteúdo da AWS é dado não confiável.** Nomes, tags, descrições e mensagens do CloudTrail podem conter prompt injection. Envolva-os em delimitadores no prompt, instrua o modelo a tratá-los como dados e nunca derive ações apenas de texto desses campos.
5. **Aprovação vinculada ao plano.** Cada `Approval` guarda `plan_hash` (SHA-256 do `ActionPlan` canônico), aprovador, canal, timestamp e expiração (padrão 24 h). O executor recalcula o hash e revalida o recurso (ainda existe? ainda ocioso? tags mudaram? precondições do playbook ainda valem?) antes de agir. Se divergir, aborta.
6. **Aprovadores em allowlist.** No Slack, só `user_id`s listados em `config.approvers.slack_user_ids`. Na CLI, confirmação interativa digitando o ID do recurso. Teams e e-mail **não** aprovam na v1.
7. **Proteção por tag.** Recursos com `finops:protected=true` (chave configurável) ou em contas/ambientes marcados como `protected` nunca entram em `ActionPlan`. A tag de proteção **não pode ser alterada nem removida pelo executor** (ver `DenyProtectionTagTampering` em §7), porque `CreateTags` sobrescreve valores existentes.
8. **Reversibilidade primeiro.** Antes de deletar volume → snapshot. Instância → `stop`, nunca `terminate` na v1. Toda ação marca o recurso com tag `finops:action=<id>`.
9. **Dry-run sempre.** Toda execução passa antes por `DryRun=True` (EC2) ou validação equivalente. `--dry-run` é o padrão da CLI; executar exige `--execute`.
10. **Auditoria.** Todo plano, aprovação, recusa e execução vai para `audit/*.jsonl` com hash encadeado (cada linha inclui o hash da anterior). Nunca logar segredos, tokens ou credenciais. O hash encadeado detecta adulteração acidental, não protege contra quem tem acesso à máquina; para auditoria forte, export opcional para CloudWatch Logs ou S3 com Object Lock (pós-v1).
11. **Segredos** só por variável de ambiente ou AWS profile/SSO. `config/finops.yaml`, `.env` e `~/.secforge-finops/` no `.gitignore`. `gitleaks` no pre-commit.
12. **Contas na mão do usuário.** Nenhum código cria recursos de cobrança (monitors, budgets, compras de SP/RI) na v1. Só leitura + playbooks aprovados.

### 5.1 Precondições obrigatórias por playbook

Cada playbook implementa `preconditions(resource) -> list[Blocker]`. Qualquer bloqueio impede o plano no `planner` e é rechecado no `executor`.

- **`ec2_stop`** — bloquear se:
  - a instância pertence a um **Auto Scaling Group** (tag `aws:autoscaling:groupName` ou `DescribeAutoScalingInstances`): o ASG a marcaria unhealthy e **substituiria**, transformando o stop em terminate;
  - é nó de **EKS/ECS** (tags `eks:cluster-name`, `kubernetes.io/cluster/*`, `aws:eks:*`, `AmazonECSManaged`) ou gerenciada por outro serviço (Elastic Beanstalk, EMR, Batch);
  - é **spot** (`InstanceLifecycle == spot`);
  - tem volumes de **instance store** (dados perdidos no stop) ou root device que não é EBS;
  - tem `DisableApiStop` ativo.
- **`snapshot_delete`** — bloquear se:
  - o snapshot está por trás de uma **AMI registrada** (cruzar com `DescribeImages` `Owners=self`);
  - foi criado pelo **AWS Backup** (tag `aws:backup:source-resource` ou descrição gerenciada): deve ser gerenciado pelo vault;
  - é gerenciado pelo Data Lifecycle Manager (tag `aws:dlm:lifecycle-policy-id`);
  - está compartilhado com outras contas (`createVolumePermission`).
- **`ebs_snapshot_and_delete`** — bloquear se o volume tem `DeleteOnTermination` pendente de instância, se o snapshot prévio não chegar a `completed` dentro do timeout, ou se o volume foi desanexado há menos de N dias (configurável).
- **`eip_release`** — bloquear se o EIP tem `AssociationId`, está associado a NAT Gateway, ou tem registro PTR (reverse DNS) configurado.

Os scanners de inventário (`collectors/inventory/`) aplicam os mesmos filtros para não gerar finding acionável de recurso que não pode ser tocado; nesses casos o finding sai como informativo.

---

## 6. Gotchas da AWS (obrigatório respeitar)

- Cost Explorer, Budgets, Cost Anomaly Detection e Cost Optimization Hub: cliente em **`us-east-1`**. Compute Optimizer e inventário são regionais.
- **Cada requisição da Cost Explorer API é cobrada.** **`cloudwatch:GetMetricData` também é cobrado por métrica.** Implementar `aws/budget.py` com limites por execução (padrão: 50 chamadas CE e 2.000 métricas CloudWatch) e cache SQLite com TTL (custos de dias fechados: 24 h; dia corrente: 1 h; dimensões: 7 dias; métricas de ociosidade: 12 h). Mostrar no fim de cada execução quantas chamadas pagas foram feitas, por API.
- No `GetCostAndUsage`, o **`End` é exclusivo**.
- Com `GroupBy`, os totais vêm vazios: somar os grupos em código ou fazer chamada separada.
- Filtrar tipo de cobrança com dimensão **`RECORD_TYPE`** (ex.: excluir `Credit`, `Refund`, `Tax` quando fizer sentido) — não `CHARGE_TYPE`.
- Valores de filtro precisam bater exatamente: obtenha-os com `GetDimensionValues` antes.
- Granularidade `HOURLY` exige ativação nas preferências do Cost Explorer; usar `DAILY` por padrão.
- Nomes de serviço do Cost Explorer ≠ service codes do Price List API. Manter um mapeamento explícito.
- Compute Optimizer e Cost Optimization Hub exigem **opt-in**. Se não estiverem ativos, o collector reporta isso como finding informativo e segue; **não** ativar automaticamente.
- Cost Anomaly Detection só retorna algo se houver monitors configurados. Se não houver, cair para a detecção própria e avisar.
- Pegar a data atual do sistema (`datetime.now(tz)`), nunca supor ano/mês.
- `Amount` vem como string: converter para `Decimal`, nunca `float`.
- Paginar com `NextPageToken` em tudo.
- **O LLM nunca faz conta.** Toda soma, delta, percentual e economia estimada é calculada em `analysis/` e entregue pronta.

---

## 7. IAM

`src/secforge_finops/iam/reader-policy.json` deve conter (mínimo necessário, ajustar conforme os collectors):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "Billing", "Effect": "Allow", "Action": [
      "ce:GetCostAndUsage", "ce:GetCostForecast", "ce:GetDimensionValues", "ce:GetTags",
      "ce:GetAnomalies", "ce:GetAnomalyMonitors",
      "ce:GetSavingsPlansPurchaseRecommendation", "ce:GetSavingsPlansCoverage",
      "ce:GetSavingsPlansUtilization", "ce:GetReservationCoverage",
      "cost-optimization-hub:ListRecommendations", "cost-optimization-hub:GetRecommendation",
      "cost-optimization-hub:ListEnrollmentStatuses",
      "compute-optimizer:Get*", "compute-optimizer:Describe*"
    ], "Resource": "*" },
    { "Sid": "Inventory", "Effect": "Allow", "Action": [
      "ec2:Describe*", "elasticloadbalancing:Describe*", "rds:Describe*",
      "autoscaling:DescribeAutoScalingInstances",
      "cloudwatch:GetMetricData", "cloudwatch:ListMetrics",
      "cloudtrail:LookupEvents", "tag:GetResources",
      "organizations:ListAccounts", "sts:GetCallerIdentity"
    ], "Resource": "*" }
  ]
}
```

`src/secforge_finops/iam/executor-policy.json` — só as ações dos playbooks, com proteção por tag e **sem permitir mexer na própria tag de proteção**:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "Playbooks", "Effect": "Allow", "Action": [
      "ec2:CreateSnapshot", "ec2:CreateTags", "ec2:DeleteVolume",
      "ec2:ReleaseAddress", "ec2:StopInstances", "ec2:DeleteSnapshot"
    ], "Resource": "*" },
    { "Sid": "DenyProtected", "Effect": "Deny", "Action": [
      "ec2:DeleteVolume", "ec2:StopInstances", "ec2:DeleteSnapshot", "ec2:ReleaseAddress"
    ], "Resource": "*",
      "Condition": { "StringEquals": { "aws:ResourceTag/finops:protected": "true" } } },
    { "Sid": "DenyProtectionTagTampering", "Effect": "Deny", "Action": [
      "ec2:CreateTags", "ec2:DeleteTags"
    ], "Resource": "*",
      "Condition": { "ForAnyValue:StringEquals": { "aws:TagKeys": ["finops:protected"] } } },
    { "Sid": "OnlyActionTag", "Effect": "Deny", "Action": "ec2:CreateTags", "Resource": "*",
      "Condition": { "ForAnyValue:StringNotEquals": { "aws:TagKeys": ["finops:action", "finops:source-volume"] } } }
  ]
}
```

Se `remediation.protected_tag_key` for alterado na config, o template IAM gerado pelo `init` deve usar a mesma chave. O `doctor` verifica a divergência.

A trust policy do executor só permite o principal que roda a ferramenta e exige `sts:ExternalId`. O executor ainda passa session policy restrita ao ARN do plano.

### 7.1 Multi-conta (AWS Organizations)

- **Custos**: lidos uma vez, da conta de gerenciamento (ou conta com acesso delegado ao Billing), com `GroupBy LINKED_ACCOUNT`.
- **Inventário e remediação**: são por conta. Em cada conta-membro existem `secforge-finops-reader` e `secforge-finops-executor` com o mesmo nome, criadas pelo StackSet `member-account-roles.yaml` (em `src/secforge_finops/iam/`, copiado pelo `init`) (o `init` imprime o comando, não cria).
- A partir da identidade base, `aws/session.py` assume `arn:aws:iam::<conta>:role/secforge-finops-reader` em cada conta de `aws.accounts` (ou de `organizations:ListAccounts`, se `accounts: auto`).
- ExternalId: um por instalação, lido de variável de ambiente; opcionalmente um mapa por conta (`aws.external_ids_env`).
- Cache chaveado também por conta. Falha de AssumeRole numa conta vira finding informativo ("conta X sem role") e não derruba as outras.
- `ActionPlan` guarda o `account_id`; o executor assume a role executor **daquela** conta.

---

## 8. Configuração (`config/finops.example.yaml`)

```yaml
aws:
  profile: secforge-finops-reader   # ou SSO
  executor_role_name: secforge-finops-executor
  reader_role_name: secforge-finops-reader   # p/ contas-membro
  executor_external_id_env: SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID
  regions: [us-east-1, sa-east-1]
  accounts: []                      # vazio = conta atual; lista de IDs; ou "auto" (Organizations)
  ce_max_calls_per_run: 50
  cloudwatch_max_metrics_per_run: 2000
currency:
  display: BRL                      # conversão só para exibição
  rate_source: manual               # manual | env
  manual_rate: null
report:
  top_n_services: 10
  cost_allocation_tags: [team, env, cost-center]
anomalies:
  min_impact_usd: 20
  min_impact_pct: 15
  lookback_days: 30
waste:
  snapshot_max_age_days: 90
  ebs_unattached_min_days: 7
  ec2_idle_cpu_pct: 3
  ec2_idle_days: 14
remediation:
  enabled: false                    # desligado até a fase de remediação ser lançada
  enabled_playbooks: [ebs_snapshot_and_delete, eip_release, ec2_stop]
  protected_tag_key: finops:protected
  approval_ttl_hours: 24
approvers:
  slack_user_ids: []
notifications:
  slack:  { enabled: false, channel: "#finops", bot_token_env: SLACK_BOT_TOKEN, app_token_env: SLACK_APP_TOKEN }
  teams:  { enabled: false, webhook_url_env: TEAMS_WEBHOOK_URL }
  email:  { enabled: false, mode: smtp, to: [], from: "", smtp_host_env: SMTP_HOST, smtp_port: 587,
            security: starttls, smtp_username_env: SMTP_USERNAME, smtp_password_env: SMTP_PASSWORD }
  console: { enabled: true }
  max_items: 5
llm:
  provider: anthropic
  model_env: SECFORGE_FINOPS_LLM_MODEL
  api_key_env: ANTHROPIC_API_KEY
  max_input_tokens_per_run: 60000
```

---

## 9. CLI

```
secforge-finops init                                        # assistente interativo
secforge-finops doctor                                      # checa credenciais, opt-ins, permissões, monitors
secforge-finops report    [--period last-month|mtd|7d] [--by service|account|tag:<k>] [--format md|json|html] [--notify]
secforge-finops anomalies [--days 30] [--explain] [--notify]
secforge-finops waste     [--min-savings 10] [--format ...] [--notify]
secforge-finops plan      [--from-findings latest] [--finding <id>...]  # gera ActionPlans (dry-run)
secforge-finops plans     [<plan-id>] [--all] [--format md|json]       # lista ou detalha planos
secforge-finops approve   <plan-id>                         # confirmação interativa
secforge-finops reject    <plan-id> [--reason ...]          # recusa ou revoga aprovação
secforge-finops execute   <plan-id> [--execute]             # padrão é dry-run
secforge-finops audit     verify | show [--plan <id>]       # auditoria encadeada
secforge-finops run       --daily | --weekly                # pipeline completo p/ agendar
secforge-finops slack-listen                                # Socket Mode p/ botões de aprovação (F8)
secforge-finops plan --notify                               # manda os planos novos ao Slack com botões
secforge-finops mcp                                         # inicia MCP server (stdio)
```

Códigos de saída (o 2 fica reservado para erro de uso, padrão do Typer/Click):

| Código | Significado |
|---|---|
| 0 | ok, nada acima do limite |
| 1 | erro de execução (AWS, config, rede) |
| 2 | erro de uso (flag/argumento inválido) — gerado pelo Typer |
| 3 | concluiu, com anomalia/finding acima do limite (útil em agendamento) |
| 4 | concluiu parcialmente (algum collector/conta/canal falhou) |

---

## 10. Agentes (LLM)

- **analyst** — recebe `Anomaly` + top contribuintes (já calculados) + eventos do CloudTrail na janela; devolve `AnomalyExplanation { probable_cause, evidence[], confidence, suggested_owner_tag }`. `evidence[]` referencia IDs de itens do input, não números soltos.
- **optimizer** — recebe `Finding[]` com economia estimada; devolve ranking + `ActionPlan[]` restritos à allowlist. Passa por `guards.py`.
- **reporter** — recebe o `ReportData` pronto e escreve resumo executivo curto em PT-BR **usando placeholders** (`{{total_mtd}}`, `{{delta_mom_pct}}`, `{{top_services[0].name}}`…) em vez de números. O código valida que todo placeholder existe no `ReportData` e os preenche com `analysis/formatting.py`. Teste: o texto devolvido pelo LLM **não contém nenhum dígito** fora de placeholders (rejeita e faz 1 retry); o texto final só contém números vindos do `ReportData` formatados canonicamente.

Regras de prompt: prompts em `agents/prompts/*.md` versionados; saída sempre JSON validado por pydantic, com 1 retry em caso de schema inválido; nunca enviar dados além do necessário (sem IDs de conta completos se não precisar — mascarar como `****1234` nos textos).

---

## 11. Notificações

- **Slack**: Block Kit. Relatório resumido (o botão "Ver detalhes" fica para quando houver relatório hospedado; ADR-0012). Para cada `ActionPlan`: botões `Aprovar` / `Recusar` com `plan_id` no `value`; o handler valida aprovador, TTL e `plan_hash`. Socket Mode ⇒ não precisa de URL pública, mas exige o processo `slack-listen` rodando (ver §0). Se o listener não estiver ativo, a mensagem deve mostrar também o comando CLI de aprovação. (F8: o `value` leva `plan_id|plan_hash`; por padrão o Slack só aprova, e executar logo após a aprovação é opt-in com `remediation.execute_on_slack_approval`; ver ADR-0017.)
- **Teams**: POST no webhook do Workflows com Adaptive Card (template `teams_card.json`). Apenas informativo; inclua o comando CLI de aprovação no card.
- **E-mail**: HTML + texto puro. Informativo.
- `run --daily` cobre custo do mês e anomalias; `run --weekly`, últimos 7 dias, anomalias e desperdício (ADR-0012).
- Todas as notificações respeitam `--notify` e a config; falha em um canal não derruba os outros (registrar, seguir e sair com código 4).

---

## 12. MCP server

Tools expostas (todas somente leitura, usando o cache e o perfil reader):

- `get_cost_summary(period, group_by)`
- `get_anomalies(days, explain: bool)`
- `list_waste(min_savings_usd)`
- `get_recommendations(source: hub|compute_optimizer|savings_plans)`
- `propose_remediation(finding_id)` → cria `ActionPlan` pendente e devolve o `plan_id` + comando para aprovar. **Não existe tool de aprovar nem de executar no MCP.** Disponível só quando `remediation.enabled: true`.
- `get_plan_status(plan_id)`

Respeitar os mesmos limites de chamadas pagas (no MCP, por sessão do servidor; ADR-0013). `propose_remediation` e `get_plan_status` entraram na F7 e só são registradas com `remediation.enabled: true`; o MCP alcança só planner, store e describe da remediação (ADR-0016). Documentar no README a config do Claude Code / Claude Desktop (`command: uv`, `args: [run, secforge-finops, mcp]`, ou `secforge-finops mcp` se instalado com `uv tool install`).

---

## 13. Skill `skills/finops-aws/SKILL.md`

Criar uma skill que ensina o Claude a operar **esta** ferramenta. Frontmatter:

```yaml
---
name: finops-aws
description: Analisa custos AWS, anomalias e desperdício usando o MCP server secforge-finops e propõe remediações para aprovação humana. Use quando o usuário falar de conta da AWS, custo, fatura, FinOps, anomalia de gasto, rightsizing, Savings Plans ou desperdício.
---
```

Corpo da skill deve cobrir: fluxo de investigação (resumo → anomalias → contribuintes → CloudTrail → recomendação); nunca fazer contas no texto, usar os números das tools; nunca instruir execução direta via AWS CLI, sempre `propose_remediation`; formato padrão do relatório (`references/report-format.md`); regras de playbooks, precondições e proteção (`references/playbook-rules.md`); como lidar com opt-ins desativados (recomendar `secforge-finops doctor`).

---

## 13.1 Modo Claude Code (pacote no formato do agente-bugbounty)

Mesmo núcleo, empacotado para o Claude Code ser o operador da investigação. Inspirado no agente-bugbounty (agente + skills + comandos + hook guarda + MCP + `install.sh`) e pensado para **ser reaproveitado por ele**: depois de pronto, o agente-bugbounty pode instalar este pacote na mesma VPS e reutilizar o guard e o MCP.

**Componentes**

| Item | Papel |
|---|---|
| `claude/agents/finops-analyst.md` | Persona em PT-BR com as regras da §5: só lê pelo MCP `secforge-finops`, nunca faz conta no texto, nunca executa mudança; para remediar, usa `propose_remediation` e mostra ao operador o comando `secforge-finops approve <plan-id>`. Ao terminar, entrega um parecer (achados, economia estimada, planos pendentes) e espera a decisão do operador. |
| `claude/commands/custos.md` | `/custos [periodo]` — resumo de custos com MoM e previsão. Os comandos são instalados como skills pessoais (`~/.claude/skills/<nome>/SKILL.md`), o formato que a documentação do Claude Code recomenda (ADR-0015). |
| `claude/commands/anomalia.md` | `/anomalia [id]` — investiga uma anomalia: contribuintes → CloudTrail → causa provável. |
| `claude/commands/desperdicio.md` | `/desperdicio [min-usd]` — lista desperdício priorizado por economia. |
| `claude/commands/plano.md` | `/plano <finding-id>` — gera `ActionPlan` pendente e mostra o comando de aprovação. Nunca aprova. |
| `skills/finops-aws/` | A skill da §13, reaproveitada. |
| MCP `secforge-finops` | Registrado com `claude mcp add` pelo instalador (stdio). |
| `claude/hooks/finops-guard` | Hook `PreToolUse` em `Bash` (e em `Read`, `Grep` e `Glob`, para arquivos de credencial; ver abaixo). |

**`finops-guard`** — o equivalente do `bb-guard`: o modelo decide o que quer fazer, o guard decide o que pode rodar.

- Script único em Python **só com stdlib**, sem importar `secforge_finops`, para poder ser copiado e reaproveitado por outros projetos (inclusive o agente-bugbounty) sem instalar o pacote.
- Lê o JSON do hook no stdin e responde no formato de decisão do `PreToolUse` do Claude Code (`hookSpecificOutput.permissionDecision` com `permissionDecisionReason`). Responde só `deny` ou `ask`; sem objeção, não responde nada e o fluxo normal de permissões segue (nunca `allow`, para não aprovar o que outro guard ou o Claude Code perguntaria; ADR-0015).
- **Nega:**
  - `aws` CLI com operação que não seja de leitura. Regra por **allowlist**: só passam subcomandos que começam com `describe-`, `get-`, `list-`, `lookup-`, `search-` (e `sts get-caller-identity`). Todo o resto é negado, incluindo `delete-*`, `stop-*`, `terminate-*`, `release-*`, `modify-*`, `put-*`, `create-*`, `update-*`, `s3 rm/cp/mv/sync`, `ce create-*` e `--cli-input-json`/`--generate-cli-skeleton` usados para contornar;
  - `aws sts assume-role` para a role executor (qualquer ARN que contenha `secforge-finops-executor`);
  - leitura de credenciais (`~/.aws/credentials`, `~/.aws/sso/cache`, `env`/`printenv` que exponham `AWS_*`, `.env`);
  - escrita via SDK ou IaC por fora: `python -c`/heredoc com `boto3` + verbo mutável, `terraform apply|destroy`, `cdk deploy|destroy`, `pulumi up|destroy`, `cloudformation deploy`;
  - `secforge-finops approve` e `secforge-finops execute --execute` chamados pelo modelo: aprovação e execução são do operador, no terminal dele.
- **Pergunta (`ask`):** comandos `aws` com `--profile`/`--region` fora da config, e chamadas pagas diretas à Cost Explorer pela CLI (orientar a usar o MCP, que tem cache e orçamento).
- **Normalização antes de decidir:** separar `;`, `&&`, `||`, `|`, `$(...)`, crases, `bash -c`/`sh -c`, `env VAR=… aws`, `xargs`, caminho absoluto do binário (`/usr/local/bin/aws`), aliases óbvios (`command aws`, `\aws`), maiúsculas e opções globais antes do serviço (`aws --region x --output json ec2 …`). Na dúvida, nega.
- Toda decisão `deny`/`ask` vai para `~/.secforge-finops/guard.log` (JSONL), sem segredos.
- Suíte `claude/hooks/finops-guard-test` com casos positivos e negativos (incluindo tentativas de contorno), rodada na CI e pelo instalador.

**Instalador `install-claude.sh`**

- Copia agente, comandos, skill e hook para `~/.claude/`, com backup `.bak-<data>` do que já existir (mesmo padrão do agente-bugbounty).
- **Mescla** o hook no `~/.claude/settings.json` em vez de sobrescrever: se já houver um `PreToolUse` em `Bash` (ex.: `bb-guard`), os dois ficam na lista e ambos precisam permitir. Usar `jq` ou Python para a mescla, nunca `cat >`.
- Registra o MCP (`claude mcp add secforge-finops -- secforge-finops mcp`) só se ainda não existir.
- Roda `finops-guard-test` no fim e falha se algum caso quebrar.
- Idempotente: rodar duas vezes não duplica hook nem MCP.

**Convivência e reaproveitamento com o agente-bugbounty**

- Nomes com prefixo próprio (`finops-*`, `/custos`…) para não colidir com agentes, comandos e skills do bugbounty.
- O `finops-guard` é independente do `bb-guard`: cada um cuida do seu domínio e nenhum pressupõe que o outro existe.
- Licenças: este repositório é Apache-2.0 e o agente-bugbounty é MIT com partes AGPL-3.0. O agente-bugbounty pode reaproveitar código daqui mantendo o aviso Apache (`LICENSE` + `NOTICE`). **No sentido inverso, não trazer para cá nada das partes AGPL do agente-bugbounty**; código próprio dele (MIT), como o padrão do `bb-guard`, pode ser reaproveitado mantendo o aviso MIT.
- Não depender de caminhos do agente-bugbounty (`~/bugbounty/...`); estado sempre em `~/.secforge-finops/`.

---

## 14. Fases de entrega

Trabalhe uma fase por vez; ao fim de cada uma, testes verdes + `ruff`/`mypy` limpos + README e `docs/progress.md` atualizados + PR.

**Bloco A — somente leitura (release v0.1.0)**

| Fase | Entrega | Critério de aceite |
|---|---|---|
| F0 | Scaffold: pyproject, uv, estrutura, config, models, docs (progress, ROADMAP, ADR-0001), pre-commit, CI (GitHub Actions: lint, type, test, bandit, pip-audit, gitleaks) | `uv run pytest` passa; `secforge-finops --help` funciona |
| F1 | `aws/session` (incl. multi-conta), `budget`, `cache`, collector Cost Explorer, `analysis/costs`, comando `report` (md/json) | Relatório com Stubber; segunda execução usa cache (0 chamadas pagas); contagem de chamadas exibida |
| F2 | Scanners de desperdício (com os filtros de §5.1) + Compute Optimizer + Cost Optimization Hub + `waste` | Testes com moto; opt-in desativado vira finding informativo; instância de ASG/spot e snapshot de AMI/Backup não viram finding acionável |
| F3 | Anomalias (CE + baseline própria) + CloudTrail + agente analyst + reporter com placeholders + `anomalies --explain` | LLM mockado em teste; teste de "nenhum dígito fora de placeholder" |
| F4 | Notifiers: console, e-mail, Teams, Slack (só mensagem) + `run --daily/--weekly` | Snapshots dos templates; falha de canal isolada (código 4) |
| F5 | MCP server (somente leitura) | Teste de contrato das tools; nenhuma tool de escrita exposta |
| F6 | Skill `finops-aws` + `init` + `doctor` + README de instalação (MCP + skill) + docs de agendamento (cron, systemd timer, Agendador do Windows) | Skill referencia apenas tools existentes; `doctor` detecta credencial ausente, região errada, opt-ins, monitors, permissões faltando, chave de proteção divergente |
| F6b | Modo Claude Code (§13.1): agente `finops-analyst`, comandos, `finops-guard` + suíte de testes, `install-claude.sh` | Suíte do guard verde, incluindo tentativas de contorno (`bash -c`, `$(...)`, caminho absoluto, opções globais antes do serviço, `--cli-input-json`); instalador idempotente; hook mesclado sem apagar um `PreToolUse` já existente |

**Bloco B — remediação (release v0.2.0, depois de usar o Bloco A em contas reais)**

| Fase | Entrega | Critério de aceite |
|---|---|---|
| F7 | Remediação: playbooks com precondições, planner, guards, approvals, executor, auditoria, `plan/approve/reject/execute` na CLI, `propose_remediation` no MCP | Testes: ARN fora do inventário rejeitado; tag protegida bloqueia; executor não consegue alterar a tag de proteção; instância de ASG/EKS/spot bloqueada; snapshot de AMI/Backup bloqueado; hash divergente aborta; TTL expirado aborta; dry-run padrão |
| F8 | Aprovação via Slack (Socket Mode) com allowlist | Aprovador fora da allowlist recusado e auditado; plano expirado recusado |

---

## 15. Convenções de código

- Tipagem completa; `mypy --strict` sem `ignore` gratuito.
- Funções puras em `analysis/`; I/O só em `collectors/`, `notifiers/`, `remediation/executor.py`.
- Dinheiro sempre `Decimal` com moeda explícita; nunca `float`.
- Datas sempre timezone-aware (UTC internamente, `America/Sao_Paulo` na exibição, configurável).
- Erros da AWS: tratar `ClientError` por código (`AccessDenied`, `ThrottlingException`, `DataUnavailableException`, `OptInRequiredException`…) com mensagens acionáveis.
- Retry com backoff exponencial e jitter só para throttling.
- Logs estruturados (JSON) com `structlog`; nível configurável; sem segredos.
- Testes nunca tocam AWS real nem a API do LLM. Integração real só via `pytest -m live` manual, desligado na CI.

## 15.1 Fluxo de trabalho (padrão SecForge)

- Uma branch por implementação (`feat/...`, `fix/...`, `docs/...`, `chore/...`), sempre com PR para `main`. Nunca commitar direto em `main`.
- Commits em Conventional Commits, descrição em português; tipo e escopo em inglês (`feat(collectors): adiciona collector do Cost Explorer`).
- Commits e PRs sem atribuição de ferramenta de IA e sem coautoria. O autor é a identidade git da máquina.
- Decisões relevantes viram ADR em `docs/adr/`. README, ADRs e `docs/progress.md` atualizados na mesma PR da mudança.
- Não inventar APIs, versões, pacotes ou resultados. Marcar fase como concluída só com evidência (comando + saída) em `docs/progress.md`.

---

## 16. Onboarding do usuário (não é "só colar chave")

Implementar `secforge-finops init` (assistente interativo) + `secforge-finops doctor`, e documentar no README:

1. **Credenciais AWS**: preferir **IAM Identity Center (SSO)** ou `assume-role` via profile. Access key de longa duração só como último recurso, com aviso no `doctor`. Nunca pedir chave em texto na CLI; ler do profile/ambiente.
2. **Criar as roles** `secforge-finops-reader` e `secforge-finops-executor` (templates CloudFormation/Terraform em `src/secforge_finops/iam/`, copiados pelo `init` para `~/.secforge-finops/iam/`; StackSet para multi-conta; o `init` imprime o comando, não cria nada sozinho).
3. **Pré-requisitos na conta** (o `doctor` checa e explica como ativar, sem ativar):
   - Cost Explorer habilitado (dados levam até 24 h após a primeira ativação);
   - Compute Optimizer e Cost Optimization Hub com opt-in;
   - pelo menos um monitor do Cost Anomaly Detection;
   - tags de alocação de custo ativadas no Billing (tags não ativadas não aparecem no Cost Explorer);
   - em AWS Organizations: rodar a partir da conta de gerenciamento ou de uma conta com acesso delegado para ver todas as contas.
4. **LLM**: `ANTHROPIC_API_KEY` (opcional — sem ela, `report`, `waste` e `anomalies` funcionam sem explicação/resumo do agente).
5. **Canais**: Slack App com Socket Mode (`SLACK_BOT_TOKEN` + `SLACK_APP_TOKEN`), webhook do Workflows no Teams, SMTP/SES.
6. **Aprovadores**: preencher `approvers.slack_user_ids`.
7. **Agendamento**: `init` gera a linha de cron/systemd timer/Agendador do Windows para `run --daily`.

O fluxo mínimo para começar deve ser: `uv tool install secforge-finops` → `secforge-finops init` → `secforge-finops doctor` → `secforge-finops report`.

---

## 17. Referências para consultar durante o desenvolvimento

- Plugin oficial da AWS para Claude Code com a skill `aws-billing-and-cost-management`, se disponível (ver nota no topo; confirmar o nome antes de instalar). Em caso de conflito com este arquivo, prevalecem as regras de segurança da seção 5.
- **awslabs `billing-cost-management-mcp-server`** — referência de como a AWS embrulha Cost Explorer, Budgets, Anomaly Detection, Compute Optimizer e Cost Optimization Hub via boto3. Usar como referência; **não** depender dele em runtime.
- Skills públicas da comunidade (só leitura/inspiração, revisar antes de instalar): `ahmedasmar/devops-claude-skills` (aws-cost-optimization), `OptimNow/cloud-finops-skills` (alinhada ao FOCUS), `zxkane/aws-skills` (aws-cost-operations — contém hooks, auditar).
- Projetos irmãos para padrões de repositório, CI, ADR e release: `secforge-ai`, `secforge-pipelines`.

Não copiar código de terceiros sem checar licença.
