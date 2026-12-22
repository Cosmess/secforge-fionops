# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/). O projeto segue [versionamento semântico](https://semver.org/lang/pt-BR/); antes da 1.0.0, versões menores podem mudar contratos.

## [Não lançado]

### Adicionado

- Especificação 1.0, roadmap, arquitetura, modelo de ameaças e ADRs 0001 a 0007.
- F0: pacote `secforge_finops` com `uv.lock`, modelos de domínio (`Money` em `Decimal`, `ActionPlan` com allowlist de playbooks e `plan_hash`, `Approval` com TTL), configuração validada com `config/finops.example.yaml`, CLI com `version` e `config validate`, testes de arquitetura, pre-commit e CI (lint, tipos, testes, bandit, pip-audit, gitleaks).
- F1: `secforge-finops report` (Markdown e JSON) com períodos `mtd`, `last-month` e `7d`, agrupamento por serviço, conta, região ou tag, comparação com o período anterior, top N + "Outros" e estimativa de fechamento do mês. Sessões AWS de leitura (Cost Explorer em `us-east-1`, assume-role da role reader nas contas-membro), orçamento de chamadas pagas com contagem no fim da execução, cache SQLite com TTL, conversão de moeda só para exibição e `config/iam/reader-policy.json`. ADR-0008: agregações em `Decimal`, sem polars.
- F2: `secforge-finops waste` (Markdown e JSON) com scanners de EBS solto, snapshots antigos, EIP sem associação, EC2 ocioso, NAT sem tráfego e load balancer sem target, filtros de precondição da SPEC §5.1 (tag de proteção, ASG/EKS/ECS e outros gerenciados, spot, instance store, `DisableApiStop`, snapshots de AMI/Backup/DLM ou compartilhados, EIP com PTR), recomendações do Compute Optimizer e do Cost Optimization Hub (opt-in ausente vira aviso informativo), unificação por ARN, mínimo de economia por achado e varredura parcial com código de saída 4. ADR-0009: preços de referência para estimar a economia.
- F3: `secforge-finops anomalies [--days N] [--explain]` (Markdown e JSON) com anomalias do Cost Anomaly Detection (sem monitor, aviso e só a baseline) e baseline própria por mediana e MAD do custo diário por serviço, unificação, mínimos de impacto e contribuintes por tipo de uso. Com `--explain`, eventos de escrita do CloudTrail na janela, agente `analyst` (causa provável, evidência por ID, confiança) e `reporter` (resumo executivo), ambos com placeholders preenchidos pelo código e texto recusado se tiver dígito, link ou marcação. `LLMProvider` com o SDK `anthropic` 2.x, saída estruturada, fallback do servidor e orçamento de tokens; sem chave, tudo funciona sem explicações. ADR-0010 e ADR-0011.
