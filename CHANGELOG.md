# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/). O projeto segue [versionamento semântico](https://semver.org/lang/pt-BR/); antes da 1.0.0, versões menores podem mudar contratos.

## [Não lançado]

## [0.3.0] - 2026-12-23

Primeira versão publicada pelo workflow a partir da tag e a primeira com o modo Claude Code dentro do pacote.

### Adicionado

- `secforge-finops install-claude [--claude-dir DIR] [--no-mcp] [--uninstall]`: instala o modo Claude Code direto do pacote do PyPI, sem clone. O wheel leva `install-claude.sh`, `claude/` e a skill `finops-aws` em `secforge_finops/_claude/`; o script continua sendo a única implementação do instalador. O workflow de publicação confere que esses arquivos estão no wheel.
- Publicação no PyPI pelo workflow `release.yml` com Trusted Publishing (OIDC, sem token): build, testes e `twine check`, TestPyPI e PyPI com aprovação manual ([docs/publicacao.md](docs/publicacao.md)). URLs de documentação e changelog nos metadados do pacote.

### Corrigido

- README: links absolutos para o GitHub, para funcionarem na página do PyPI (os relativos, como `docs/...`, quebravam lá); um teste garante que não voltem.

## [0.2.1] - 2026-12-23

Corrige os problemas conhecidos da 0.2.0, encontrados no teste do operador.

### Corrigido

- Formatação: valor diferente de zero abaixo de 1 centavo aparece como `< US$ 0,01` (antes `US$ 0,00` ao lado de uma variação percentual); prazos de plano e de aprovação aparecem como `24/12/2026 16:07 UTC` na CLI, no Markdown e no Slack (o JSON e o MCP seguem em ISO 8601).
- MCP: a máscara de ID de conta não pega mais o sufixo de um ID de plano sorteado só com dígitos (`plan-` + 12 hex), nem trechos de IDs hexadecimais de recurso; causava falha intermitente no CI e um ID de plano inválido na resposta de `propose_remediation`.
- Slack: a mensagem do plano mascara o ID da conta (`****1234`), como os relatórios; a saída local do `plan` e do `plans` continua com o ID completo, para o operador conferir.
- Auditoria: teste garante que um `execute --execute` repetido num plano já executado fica registrado como `execution_abortado` (o achado do teste do operador não se reproduziu: o código já gravava o evento).
- `plan`: com um plano aberto (inclusive aprovado) cujo recurso mudou, o plano antigo vira `substituído` (status novo, evento `plan_superseded` na auditoria) e sai um plano novo; antes, o `plan` devolvia o plano antigo e o executor abortava sem saída. O MCP devolve `superseded` em `propose_remediation`.
- `finops-guard`: passa a interceptar também as tools de MCP e de plugin (`mcp__*`). Campos de comando recebem a análise do Bash; campos de código, as regras de credencial, segredo e SDK e a detecção de chamadas da AWS CLI em lista de argumentos. O instalador atualiza o matcher de quem já tinha instalado.

### Documentado

- `finops-guard`: gravar pelo Bash um arquivo que só cita comandos de escrita ou o caminho das credenciais continua negado de propósito (o guard não distingue com segurança texto gravado de texto executado); registrado no ADR-0015.

## [0.2.0] - 2026-12-23

Primeira versão marcada. Inclui todo o escopo planejado para a `v0.1.0` (Bloco A, somente leitura), que não teve tag própria, e o Bloco B (remediação e aprovação pelo Slack).

### Problemas conhecidos

Encontrados no teste do operador numa conta real (23/12/2026); correção prevista na 0.2.1.

- O `finops-guard` só intercepta `Bash`, `Read`, `Grep` e `Glob`: uma tool de MCP ou de plugin que execute shell passa por fora dele.
- Com um plano aprovado aberto, o `plan` devolve esse plano mesmo depois de o recurso mudar; o executor aborta e pede outro plano. Contorno: `secforge-finops reject <plan-id>` e `plan` de novo.
- Um `execute --execute` repetido num plano já executado é recusado, mas não fica na auditoria.
- A saída do `plan` mostra o ID da conta sem máscara.
- Custo abaixo de US$ 0,01 aparece como "US$ 0,00" com variação percentual.
- O "Expira" dos planos sai em ISO com microssegundos, não na data local.
- O guard também bloqueia gravar um arquivo que só cita comandos de escrita ou o caminho das credenciais.

### Adicionado

- Especificação 1.0, roadmap, arquitetura, modelo de ameaças e ADRs 0001 a 0007.
- F0: pacote `secforge_finops` com `uv.lock`, modelos de domínio (`Money` em `Decimal`, `ActionPlan` com allowlist de playbooks e `plan_hash`, `Approval` com TTL), configuração validada com `config/finops.example.yaml`, CLI com `version` e `config validate`, testes de arquitetura, pre-commit e CI (lint, tipos, testes, bandit, pip-audit, gitleaks).
- F1: `secforge-finops report` (Markdown e JSON) com períodos `mtd`, `last-month` e `7d`, agrupamento por serviço, conta, região ou tag, comparação com o período anterior, top N + "Outros" e estimativa de fechamento do mês. Sessões AWS de leitura (Cost Explorer em `us-east-1`, assume-role da role reader nas contas-membro), orçamento de chamadas pagas com contagem no fim da execução, cache SQLite com TTL, conversão de moeda só para exibição e `config/iam/reader-policy.json`. ADR-0008: agregações em `Decimal`, sem polars.
- F2: `secforge-finops waste` (Markdown e JSON) com scanners de EBS solto, snapshots antigos, EIP sem associação, EC2 ocioso, NAT sem tráfego e load balancer sem target, filtros de precondição da SPEC §5.1 (tag de proteção, ASG/EKS/ECS e outros gerenciados, spot, instance store, `DisableApiStop`, snapshots de AMI/Backup/DLM ou compartilhados, EIP com PTR), recomendações do Compute Optimizer e do Cost Optimization Hub (opt-in ausente vira aviso informativo), unificação por ARN, mínimo de economia por achado e varredura parcial com código de saída 4. ADR-0009: preços de referência para estimar a economia.
- F3: `secforge-finops anomalies [--days N] [--explain]` (Markdown e JSON) com anomalias do Cost Anomaly Detection (sem monitor, aviso e só a baseline) e baseline própria por mediana e MAD do custo diário por serviço, unificação, mínimos de impacto e contribuintes por tipo de uso. Com `--explain`, eventos de escrita do CloudTrail na janela, agente `analyst` (causa provável, evidência por ID, confiança) e `reporter` (resumo executivo), ambos com placeholders preenchidos pelo código e texto recusado se tiver dígito, link ou marcação. `LLMProvider` com o SDK `anthropic` 2.x, saída estruturada, fallback do servidor e orçamento de tokens; sem chave, tudo funciona sem explicações. ADR-0010 e ADR-0011.
- F4: `secforge-finops run --daily | --weekly` (custos, anomalias e, no semanal, desperdício; cada parte isolada; resumo da execução pelo `reporter` com placeholders) e `--notify` em `report`, `anomalies` e `waste`. Canais console, Slack (Block Kit por `chat.postMessage`), Microsoft Teams (Adaptive Card no webhook do Workflows) e e-mail (HTML e texto por SMTP sempre cifrado; SES pela interface SMTP). Resumo neutro com escape por canal, transporte só HTTPS sem redirecionamento, erros sem segredos e falha isolada por canal com saída 4. Dependência nova: `jinja2` 3.1.6 (BSD-3-Clause). ADR-0012.
- F5: `secforge-finops mcp` (stdio) com as tools somente leitura `get_cost_summary`, `get_anomalies`, `list_waste` e `get_recommendations` (Hub, Compute Optimizer ou Savings Plans), orçamento de chamadas pagas por sessão, argumentos validados por esquema, IDs de conta mascarados e instruções que tratam nomes da AWS como dado. Dependência nova: `mcp` 1.30.0 (MIT). ADR-0013.
- F6: `secforge-finops init` (assistente com `--yes`; grava `finops.yaml` com permissão 0600, os templates IAM com a chave de proteção escolhida, os comandos de deploy e as linhas de cron, systemd timer e Agendador do Windows, sem criar nada na AWS) e `secforge-finops doctor` (credenciais, regiões, Cost Explorer, monitors, tags de custo, opt-ins, permissões de inventário, contas, chave de proteção da role executor, canais e LLM; só lê, sai com 1 se houver falha). Templates IAM movidos para o pacote (`secforge_finops/iam/`): políticas reader e executor, trust policies, CloudFormation/StackSet `member-account-roles.yaml` e módulo Terraform. Skill `finops-aws` em `skills/`. `docs/agendamento.md`. ADR-0014.
- F6b: modo Claude Code. Agente `finops-analyst` (só as tools de leitura do MCP), comandos `/custos`, `/anomalia`, `/desperdicio` e `/plano` (instalados como skills pessoais), hook `finops-guard` (só stdlib; nega escrita pela AWS CLI, SDK e IaC, `assume-role`, leitura de credenciais e `approve`/`execute --execute`, com normalização contra contorno; pergunta antes de Cost Explorer pela CLI e de profile ou região fora da config; nunca responde `allow`) com suíte de 162 casos, `install-claude.sh` idempotente com mescla do hook, registro do MCP e `--uninstall`, e `secforge-finops config guard`. ADR-0015, `NOTICE`.
- F7: remediação pela CLI. Playbooks `ebs_snapshot_and_delete`, `eip_release`, `ec2_stop` e `snapshot_delete` (desligado por padrão) com precondições da SPEC §5.1 sobre o estado lido pela role reader, passos declarativos e session policy restrita aos ARNs do plano; inventário do `waste` salvo para os planos; `plan`, `plans`, `approve` (TTY e ID do recurso digitado), `reject` (também revoga), `execute` (dry-run por padrão; sem aprovação só revalida localmente; aprovado, assume a role executor com `ExternalId`, 900 s e `DryRun=True` em toda chamada; `--execute` roda e o plano é de uso único) e `audit verify|show` (JSONL com hash encadeado). Revalidação antes de agir: `plan_hash`, TTL, aprovador, guard e impressão digital do recurso. MCP: `propose_remediation` e `get_plan_status` só com `remediation.enabled`. `/plano` cria o plano pendente; `finops-guard` pergunta antes de `execute` e `reject` (168 casos). `docs/remediacao.md`, ADR-0016.
- F8: aprovação pelo Slack. `secforge-finops slack-listen` (Socket Mode, `slack_bolt` 1.31.2 e `slack_sdk` 3.53.0, MIT) atende os botões Aprovar/Recusar só de `approvers.slack_user_ids`, com `plan_hash` no botão, recusa auditada e efêmera e plano expirado recusado; execução logo após a aprovação só com `remediation.execute_on_slack_approval`. `plan --notify` e `run --weekly` (`remediation.plan_on_weekly`) mandam os planos novos com botões e o comando da CLI. Manifest do app em `docs/slack/`. Testes sem rede: o `conftest` bloqueia `socket.connect` e o IMDS do botocore. ADR-0017.
- README em inglês, chinês e russo (`README.en.md`, `README.zh-CN.md`, `README.ru.md`), com seletor de idioma; roteiro de teste do operador (`docs/checklist-teste.md`).

[Não lançado]: https://github.com/Cosmess/secforge-fionops/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/Cosmess/secforge-fionops/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/Cosmess/secforge-fionops/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/Cosmess/secforge-fionops/releases/tag/v0.2.0
