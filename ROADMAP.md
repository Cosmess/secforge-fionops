# Roadmap

Backlog por fase. Os critérios de aceite estão em [`docs/SPEC.md` §14](docs/SPEC.md); o estado real e as evidências ficam em [`docs/progress.md`](docs/progress.md). Uma caixa só é marcada com evidência registrada.

O projeto sai em dois blocos. O **Bloco A** é somente leitura e vira a `v0.1.0`. O **Bloco B** traz a remediação e só começa depois de o Bloco A ser usado em contas reais por algumas semanas, para calibrar os scanners. Não há prazos prometidos.

## Bloco A — somente leitura (`v0.1.0`)

### F0 — Fundação

- [x] Pacote `secforge_finops` com `pyproject.toml`, `uv.lock`, Ruff, mypy estrito e pytest
- [x] Estrutura de diretórios da SPEC §4 (camadas vazias, documentadas com a fase que as preenche)
- [x] `config.py`: carrega `finops.yaml` (argumento, `SECFORGE_FINOPS_CONFIG` ou `~/.secforge-finops/`), com validação
- [x] `models.py`: `Money`, `Period`, `CostRecord`, `Anomaly`, `Finding`, `ActionPlan`, `Approval`, `ExitCode`
- [x] `config/finops.example.yaml`
- [x] CLI com `--help`, `version` e `config validate`
- [x] Testes de arquitetura: boto3 só em `aws/`, `collectors/` e no executor; `analysis/` sem I/O; nada de `float` para dinheiro
- [x] pre-commit (Ruff, gitleaks) e CI no GitHub Actions (lint, tipos, testes, bandit, pip-audit, gitleaks), actions fixadas por SHA

### F1 — Custos

- [x] `aws/session.py` com reader, Cost Explorer em `us-east-1` e assume-role nas contas-membro (SPEC §7.1)
- [x] `aws/budget.py`: limite de chamadas pagas por execução e contagem por API
- [x] `cache/store.py`: SQLite com TTL por API (24 h dias fechados, 1 h dia corrente, 7 dias dimensões), arquivo 600
- [x] Collector da Cost Explorer (`GetCostAndUsage`, `GetCostForecast`, `GetDimensionValues`, `GetTags`)
- [x] `analysis/costs.py`: agregações em `Decimal`, comparação com o período anterior, top N + "Outros", estimativa de fechamento (ADR-0008)
- [x] `secforge-finops report` em Markdown e JSON, com `--period mtd|last-month|7d` e `--by service|account|region|tag:<chave>`
- [x] `config/iam/reader-policy.json`

### F2 — Desperdício

- [x] Scanners: EBS solto, snapshots antigos, EIP sem associação, EC2 ocioso, NAT parado, ELB sem target
- [x] Filtros de precondição da SPEC §5.1 nos scanners
- [x] Compute Optimizer e Cost Optimization Hub, com opt-in desativado virando finding informativo
- [x] `secforge-finops waste`

### F3 — Anomalias e agentes

- [x] Anomalias do Cost Anomaly Detection e baseline própria (mediana + MAD)
- [x] Correlação com CloudTrail
- [x] `LLMProvider` + agentes `analyst` e `reporter` (com placeholders)
- [x] `secforge-finops anomalies --explain`

### F4 — Notificações

- [x] Notifiers: console, e-mail, Teams e Slack (só mensagem)
- [x] `secforge-finops run --daily | --weekly`

### F5 — MCP server

- [x] Tools somente leitura da SPEC §12, com o mesmo orçamento de chamadas (`propose_remediation` e `get_plan_status` ficam na F7)

### F6 — Skill, onboarding e diagnóstico

- [x] Skill `finops-aws`
- [x] `secforge-finops init` e `secforge-finops doctor`
- [x] Templates IAM (JSON, CloudFormation, Terraform, StackSet)
- [x] README de instalação (MCP + skill) e docs de agendamento

### F6b — Modo Claude Code

- [x] Agente `finops-analyst` e comandos `/custos`, `/anomalia`, `/desperdicio`, `/plano`
- [x] Hook `finops-guard` (só stdlib) com suíte de testes, incluindo tentativas de contorno
- [x] `install-claude.sh` idempotente, que mescla o hook sem apagar um `PreToolUse` existente

## Bloco B — remediação (`v0.2.0`)

### F7 — Remediação pela CLI

- [x] Playbooks com precondições, planner, guards, approvals, executor e auditoria encadeada
- [x] `plan`, `approve`, `reject`, `execute` (dry-run por padrão), `plans` e `audit verify|show`
- [x] `propose_remediation` e `get_plan_status` no MCP

### F8 — Aprovação pelo Slack

- [x] Socket Mode com aprovadores em allowlist; recusas auditadas
- [x] `run --weekly` gera planos pendentes e os envia com botões

## Depois da v0.2.0 (sem compromisso)

- Export da auditoria para CloudWatch Logs ou S3 com Object Lock
- Granularidade horária e FOCUS
- Outros provedores de nuvem
