# SecForge FinOps

**Português** · [English](https://github.com/Cosmess/secforge-fionops/blob/main/README.en.md) · [中文](https://github.com/Cosmess/secforge-fionops/blob/main/README.zh-CN.md) · [Русский](https://github.com/Cosmess/secforge-fionops/blob/main/README.ru.md)

**Entenda a fatura da AWS, encontre desperdício e corrija com aprovação humana.**

Agente de FinOps para AWS, open source (Apache-2.0) e local-first, da família SecForge. Ele gera relatórios de custo, detecta e explica anomalias, encontra recursos desperdiçados e propõe correções que só são executadas depois que uma pessoa aprova.

[![License: Apache-2.0](https://img.shields.io/badge/licen%C3%A7a-Apache--2.0-blue.svg)](https://github.com/Cosmess/secforge-fionops/blob/main/LICENSE) [![PyPI](https://img.shields.io/pypi/v/secforge-finops.svg)](https://pypi.org/project/secforge-finops/)

> **Status:** `v0.3.0`: leitura (custos, desperdício, anomalias, notificações, MCP, skill, `init`, `doctor` e modo Claude Code) e remediação pela CLI com aprovação pelo Slack. Testada numa conta AWS real pelo [roteiro do operador](https://github.com/Cosmess/secforge-fionops/blob/main/docs/checklist-teste.md), com os achados corrigidos nesta versão; a aprovação pelo Slack tem só testes automatizados. Mudanças no [CHANGELOG](https://github.com/Cosmess/secforge-fionops/blob/main/CHANGELOG.md); o estado com evidências fica em [`docs/progress.md`](https://github.com/Cosmess/secforge-fionops/blob/main/docs/progress.md).

## O que ele faz

| Você quer | Como |
|---|---|
| Saber quanto gastou e para onde está indo | `secforge-finops report`: custo por serviço, conta, região e tag; comparação mês a mês e semana a semana; previsão de fechamento |
| Entender um pico de gasto | `secforge-finops anomalies --explain`: anomalias do Cost Anomaly Detection e de uma baseline própria, explicadas com os principais contribuintes e eventos do CloudTrail |
| Achar dinheiro parado | `secforge-finops waste`: volumes soltos, snapshots antigos, IPs sem uso, instâncias ociosas, NAT e load balancers parados, recomendações do Compute Optimizer e do Cost Optimization Hub |
| Receber isso sem pedir | `secforge-finops run --daily` agendado, com envio para Slack, Microsoft Teams e e-mail |
| Perguntar ao Claude sobre a fatura | MCP server, skill `finops-aws` ou modo Claude Code, com dados reais e sem poder de escrita |
| Corrigir o desperdício | Planos com dry-run, aprovação pela CLI ou pelo Slack e execução com uma identidade separada e restrita |

## Como opera

Um núcleo determinístico com várias portas. O relatório diário não depende de nenhuma sessão de chat aberta.

| Porta | Para quê | Pode alterar a AWS? |
|---|---|---|
| CLI | Uso interativo e investigação | Só `approve` + `execute --execute` |
| Execução agendada | Relatórios e alertas sem ninguém olhando | Não |
| Bot do Slack | Botões Aprovar e Recusar | Só após aprovação válida |
| MCP server | Conversar com o Claude sobre custos | Não |
| Modo Claude Code | Investigação conversacional, com o hook `finops-guard` | Não |

## Princípios

- **O LLM nunca faz conta.** Todo número sai de código com `Decimal`; o texto do modelo usa placeholders que o código preenche ([ADR-0004](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0004-llm-nunca-faz-conta.md)). Sem chave do LLM, tudo funciona sem as explicações.
- **Leitura por padrão.** Duas identidades IAM: uma só de leitura para quase tudo e outra, restrita ao recurso do plano aprovado, só para executar ([ADR-0005](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0005-duas-identidades-iam-e-session-policy.md)).
- **Humano no circuito.** O modelo propõe, uma pessoa aprova, código determinístico executa. Aprovação presa ao hash do plano, com prazo e aprovador em lista.
- **Reversível primeiro.** Snapshot antes de apagar volume, `stop` e nunca `terminate`, dry-run sempre.
- **Conteúdo da AWS é dado.** Nomes, tags e eventos podem conter injeção de prompt e são tratados como dados.
- **Sua conta, suas regras.** Nada cria monitors, budgets ou compras de Savings Plans, nem ativa opt-ins.
- **Custo da própria ferramenta sob controle.** Chamadas pagas da Cost Explorer e do CloudWatch têm limite por execução e cache.

## Instalação e diagnóstico

```bash
uv tool install secforge-finops   # ou, no clone: uv tool install .
secforge-finops init      # assistente: profile, regiões, contas, moeda, tag de proteção
secforge-finops doctor    # confere credenciais, regiões, opt-ins, monitors, permissões e canais
secforge-finops report
```

- **`init`** grava `~/.secforge-finops/finops.yaml` (permissão 0600; recusa sobrescrever sem `--force`) e os templates IAM em `~/.secforge-finops/iam/`, com a chave da tag de proteção escolhida. Depois imprime os comandos para criar a role de leitura (CloudFormation numa conta, StackSet em várias, ou Terraform) e as linhas de agendamento. Não pede chave nem segredo e não cria nada na AWS: você roda os comandos. Sem perguntas: `secforge-finops init --yes --region us-east-1 --region sa-east-1 --currency BRL`.
- **Credenciais:** de preferência IAM Identity Center (`aws configure sso`) ou assume-role por profile. Access key de longa duração funciona, mas o `doctor` avisa.
- **Roles:** `secforge-finops-reader` (só leitura, tudo usa) e `secforge-finops-executor` (só para remediação, criada com `CreateExecutor=true` e `ExternalId`; ver [docs/remediacao.md](https://github.com/Cosmess/secforge-fionops/blob/main/docs/remediacao.md)). O template `member-account-roles.yaml` serve para uma conta e como StackSet; o módulo em `iam/terraform/` lê os mesmos JSON.
- **`doctor`** só lê. Para cada item mostra `[ok]`, `[aviso]`, `[falha]` ou `[pulado]` e como resolver: Cost Explorer ativo, monitor do Cost Anomaly Detection, opt-in do Compute Optimizer e do Cost Optimization Hub, tags de alocação de custo, as permissões de inventário, a role reader em cada conta de `aws.accounts`, a chave de proteção igual na config e na role executor, e as variáveis dos canais e do LLM. Não ativa opt-in nem cria monitor ([ADR-0014](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0014-onboarding-local-e-doctor-so-leitura.md)). Faz até três chamadas pagas à Cost Explorer, em cache. Sai com 1 se houver falha; `--format json` para automação.
- **Organizations:** rode pela conta de gerenciamento ou por uma com acesso delegado ao Billing para ver todas as contas.

## Relatório de custos

```bash
git clone https://github.com/Cosmess/secforge-fionops.git && cd secforge-fionops
uv sync --locked
uv run secforge-finops init                         # ou copie config/finops.example.yaml
uv run secforge-finops config validate
uv run secforge-finops report                       # mês até ontem, por serviço, em Markdown
uv run secforge-finops report --period last-month --by account
uv run secforge-finops report --period 7d --by tag:team --format json
```

- **Credenciais:** use um profile (de preferência SSO) em `aws.profile`. A identidade precisa das ações `ce:*` do `reader-policy.json` que o `init` grava em `~/.secforge-finops/iam/` (no repositório: [`src/secforge_finops/iam/`](https://github.com/Cosmess/secforge-fionops/tree/main/src/secforge_finops/iam)); em AWS Organizations, rode pela conta de gerenciamento ou por uma conta com acesso delegado ao Billing.
- **Custo da própria ferramenta:** cada chamada à Cost Explorer é cobrada pela AWS. Um relatório `mtd` faz 3 chamadas (período atual, anterior e previsão); as seguintes saem do cache (24 h para dias fechados). A contagem aparece no fim de cada execução, na saída de erro, e o limite é `aws.ce_max_calls_per_run`.
- **Períodos:** só dias fechados (até ontem, UTC). `mtd` compara com os mesmos dias do mês anterior e soma a previsão da AWS para estimar o fechamento.
- **Moeda:** a AWS fatura em USD. Com `currency.display: BRL` e uma taxa em `currency.manual_rate` (ou `SECFORGE_FINOPS_FX_RATE` com `rate_source: env`), o relatório mostra também o valor convertido.
- **Saída:** o Markdown mascara IDs de conta (`****1234`); o JSON traz valores com precisão total, como texto.
- **Códigos de saída:** 0 ok, 1 erro (credencial, permissão, limite de chamadas), 2 uso incorreto.

## Desperdício

```bash
uv run secforge-finops waste                        # todas as contas e regiões da configuração
uv run secforge-finops waste --min-savings 50       # só achados de US$ 50/mês para cima
uv run secforge-finops waste --format json          # para automação
```

Somente leitura: a varredura não altera nada na conta. Cada achado diz se é **acionável** (candidato a um playbook de [remediação](https://github.com/Cosmess/secforge-fionops#remediação)) ou por que não é. O `waste` salva o inventário em `~/.secforge-finops/findings/latest.json`, de onde saem os planos.

| Achado | Critério | Não acionável quando |
|---|---|---|
| Volume EBS solto | `available` há mais de `waste.ebs_unattached_min_days` dias | Tag de proteção; criado há pouco |
| Snapshot antigo | Seu, com mais de `waste.snapshot_max_age_days` dias | Usado por AMI, criado pelo AWS Backup ou DLM, compartilhado com outra conta |
| Elastic IP sem uso | Sem associação e sem interface de rede | Tem registro reverso (PTR) |
| EC2 ocioso | CPU máxima diária abaixo de `waste.ec2_idle_cpu_pct` por `waste.ec2_idle_days` dias | Gerenciado por ASG, EKS, ECS, Beanstalk, EMR ou Batch; spot; instance store; `DisableApiStop` |
| NAT Gateway parado | Zero bytes de saída no período | Sempre (sem playbook na v1) |
| Load balancer sem target | Sem target registrado (ALB, NLB, GWLB e Classic) | Sempre (sem playbook na v1) |
| Recomendações da AWS | Compute Optimizer (instâncias superdimensionadas) e Cost Optimization Hub | Sempre: são indicações para revisar |

- **Recomendações da AWS:** dependem de opt-in na conta. Sem ele, a ferramenta avisa e segue; não ativa nada sozinha. Uma recomendação sobre um recurso que um scanner já achou vira um único achado.
- **Estimativas:** volumes, snapshots, IPs, NAT e load balancers usam preços de referência de `us-east-1` ([ADR-0009](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0009-precos-de-referencia-para-desperdicio.md)), que você pode corrigir em `waste.prices`. EC2 ocioso sai sem estimativa. Achados abaixo de `waste.min_savings_usd` (padrão US$ 10) ficam fora da lista, e o relatório diz quantos.
- **Custo da própria ferramenta:** `GetMetricData` é cobrado por métrica; a contagem aparece no fim e o limite é `aws.cloudwatch_max_metrics_per_run`.
- **Permissões:** as ações de inventário do `reader-policy.json` que o `init` grava em `~/.secforge-finops/iam/` (no repositório: [`src/secforge_finops/iam/`](https://github.com/Cosmess/secforge-fionops/tree/main/src/secforge_finops/iam)). Com `aws.accounts`, cada conta-membro é lida pela role reader; uma conta inacessível vira aviso, não erro.
- **Códigos de saída:** 0 sem achados, 3 com achados acima do mínimo, 4 varredura parcial (conta inacessível ou scanner que falhou), 1 erro.

## Anomalias

```bash
uv run secforge-finops anomalies                    # últimos 30 dias, sem LLM
uv run secforge-finops anomalies --days 60 --format json
export ANTHROPIC_API_KEY=...                        # opcional
uv run secforge-finops anomalies --explain          # com causa provável e resumo executivo
```

- **Duas fontes:** as anomalias do Cost Anomaly Detection (exigem um monitor na conta; a ferramenta não cria) e uma baseline própria: mediana e MAD do custo diário de cada serviço, com os três últimos dias fechados comparados aos anteriores ([ADR-0011](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0011-baseline-de-anomalias-mediana-e-mad.md)). Quando as duas apontam o mesmo serviço e dias, fica a da AWS.
- **Mínimos:** `anomalies.min_impact_usd` (padrão US$ 20) e `anomalies.min_impact_pct` (15%). Só altas de gasto contam.
- **`--explain`:** para as maiores anomalias (`anomalies.max_explained`, padrão 5), junta os contribuintes (causas da AWS ou tipos de uso), os eventos de escrita do CloudTrail na janela e pede ao LLM a causa provável; depois, um resumo executivo. O modelo escreve com placeholders e o código preenche os números; texto com dígito, link ou marcação fora das regras é recusado ([ADR-0004](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0004-llm-nunca-faz-conta.md), [ADR-0010](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0010-provider-de-llm-com-saida-estruturada.md)).
- **LLM opcional:** sem `ANTHROPIC_API_KEY` (ou a variável de `llm.api_key_env`), o relatório sai completo, só sem as explicações. Modelo padrão `claude-opus-5-5` (`llm.model` ou `SECFORGE_FINOPS_LLM_MODEL`); o fim da execução mostra chamadas e tokens usados, com limite em `llm.max_input_tokens_per_run`.
- **O que vai para o LLM:** números já formatados, nomes de serviço e tipo de uso, e nome, usuário e recurso dos eventos do CloudTrail. IDs de conta vão mascarados. Nada de credenciais; o modelo não tem tools e não executa nada.
- **Custo da própria ferramenta:** sem `--explain`, duas ou três chamadas pagas à Cost Explorer (monitors, anomalias e custo diário; mais se alguma resposta vier paginada), em cache. Com `--explain`, mais uma por anomalia da baseline explicada.
- **Permissões:** `ce:GetAnomalies`, `ce:GetAnomalyMonitors`, `ce:GetCostAndUsage` e `cloudtrail:LookupEvents` do `reader-policy.json` que o `init` grava em `~/.secforge-finops/iam/` (no repositório: [`src/secforge_finops/iam/`](https://github.com/Cosmess/secforge-fionops/tree/main/src/secforge_finops/iam)).
- **Códigos de saída:** 0 sem anomalias, 3 com anomalia acima dos mínimos, 4 parcial (Anomaly Detection ou CloudTrail indisponível), 1 erro.

## Execução agendada e notificações

```bash
uv run secforge-finops run --daily                  # custo do mês até ontem + anomalias
uv run secforge-finops run --weekly                 # últimos 7 dias + anomalias + desperdício
uv run secforge-finops run --daily --no-notify --format json
uv run secforge-finops anomalies --notify           # report, waste e anomalies também aceitam --notify
```

- **Cada parte é isolada:** se custos, anomalias ou desperdício falharem, as outras seguem e a mensagem lista o que falhou. Com chave do LLM, as anomalias são explicadas e o `reporter` escreve um resumo da execução inteira com placeholders ([ADR-0004](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0004-llm-nunca-faz-conta.md)); `--no-explain` desliga.
- **Saída:** no console, o resumo vem antes dos relatórios completos; com `--format json`, só o JSON da execução.
- **Canais** (em `notifications`, segredos só por variável de ambiente):

| Canal | Como | Precisa de |
|---|---|---|
| Slack | `chat.postMessage` com Block Kit | Bot com escopo `chat:write` convidado para o canal; `SLACK_BOT_TOKEN` |
| Microsoft Teams | Adaptive Card no webhook do Workflows ("Post to a channel when a webhook request is received") | `TEAMS_WEBHOOK_URL` (a URL tem assinatura: é segredo) |
| E-mail | HTML + texto puro por SMTP sempre cifrado (`starttls` na 587 ou `ssl` na 465); Amazon SES pela interface SMTP | `SMTP_HOST` e, com login, `SMTP_USERNAME` e `SMTP_PASSWORD` |
| Console | Resumo em texto no `run` | Nada (`notifications.console.enabled`) |

- **Segurança:** nomes vindos da AWS são escapados em cada canal (não viram menção, link nem HTML), o envio é só por `https://` sem seguir redirecionamento e as mensagens de erro nunca mostram token, URL de webhook ou senha ([ADR-0012](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0012-notificacoes-por-resumo-neutro.md)). As notificações são informativas; os planos de remediação têm mensagem própria com botões (ver [Remediação](https://github.com/Cosmess/secforge-fionops#remediação)).
- **Códigos de saída do `run`:** 0 sem alertas, 3 com anomalia ou achado acima dos mínimos, 4 se alguma parte ou canal falhou, 1 se nenhuma parte rodou (por exemplo, sem credenciais AWS; a falha ainda é notificada).
- **Agendar:** o `init` imprime as linhas de cron, systemd timer e Agendador do Windows; detalhes (credencial que não expira, segredos no ambiente do agendador, códigos 3 e 4 como sucesso) em [`docs/agendamento.md`](https://github.com/Cosmess/secforge-fionops/blob/main/docs/agendamento.md).

## Remediação

Corrige o desperdício com aprovação humana. Desligada por padrão: exige `remediation.enabled: true`, a role executor criada com `ExternalId` e o mesmo valor em `SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID`. Guia completo em [docs/remediacao.md](https://github.com/Cosmess/secforge-fionops/blob/main/docs/remediacao.md).

```bash
secforge-finops waste                        # inventário (só leitura)
secforge-finops plan                         # planos pendentes; relê cada recurso
secforge-finops approve plan-3f9c2a1b4d5e    # interativo: digite o ID do recurso
secforge-finops execute plan-3f9c2a1b4d5e    # DryRun de cada chamada; nada muda
secforge-finops execute plan-3f9c2a1b4d5e --execute
secforge-finops audit verify
```

| Playbook | Ação | Reversível? |
|---|---|---|
| `ebs_snapshot_and_delete` | Snapshot do volume solto, espera completar, apaga | Sim, pelo snapshot |
| `eip_release` | Libera o Elastic IP | Não garante o mesmo IP |
| `ec2_stop` | `stop`, nunca `terminate` | Sim |
| `snapshot_delete` (desligado por padrão) | Apaga snapshot antigo | Não, salvo Lixeira |

- **Plano preso ao recurso:** só de achado acionável do último `waste` (até 24 h), com o estado atual relido pela role reader; tag de proteção e as precondições da SPEC §5.1 impedem o plano.
- **Aprovação:** só no terminal (TTY), digitando o ID do recurso; presa ao `plan_hash` e com prazo (`approval_ttl_hours`). `reject` recusa ou revoga.
- **Execução:** antes de assumir a role executor, confere hash, prazo, aprovador e se o recurso mudou; a sessão dura 900 s e só libera as ações do playbook no ARN do plano; cada chamada passa por `DryRun=True`; `--execute` é obrigatório para mudar algo; um plano só roda uma vez.
- **Slack:** `plan --notify` (e o `run --weekly`) manda cada plano novo com botões Aprovar/Recusar; `secforge-finops slack-listen` (Socket Mode, sem URL pública) atende os cliques só de `approvers.slack_user_ids`, com o hash do plano no botão. Por padrão o Slack só aprova; a execução fica no terminal ([ADR-0017](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0017-aprovacao-pelo-slack-em-socket-mode.md); app pelo [manifest](https://github.com/Cosmess/secforge-fionops/blob/main/docs/slack/app-manifest.yaml)).
- **Auditoria:** cada plano, aprovação, recusa e execução numa linha de `~/.secforge-finops/audit/audit.jsonl` com hash encadeado ([ADR-0016](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0016-remediacao-deterministica-presa-ao-plano.md)).

## MCP server para o Claude

Conversa sobre custos no Claude Code ou no Claude Desktop com os dados reais da conta, só leitura.

```bash
# Claude Code, a partir do clone do repositório
claude mcp add --scope user secforge-finops -- uv run --directory "$PWD" secforge-finops mcp
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "secforge-finops": {
      "command": "uv",
      "args": ["run", "--directory", "/caminho/para/secforge-fionops", "secforge-finops", "mcp"],
      "env": { "AWS_PROFILE": "secforge-finops-reader" }
    }
  }
}
```

Instalado com `uv tool install`, basta `"command": "secforge-finops", "args": ["mcp"]`.

| Tool | O que devolve |
|---|---|
| `get_cost_summary(period, group_by)` | O relatório de custos do `report` (`mtd`, `last-month`, `7d`; `service`, `account`, `region` ou `tag:<chave>`) |
| `get_anomalies(days, explain)` | O relatório do `anomalies`; com `explain`, explicações do LLM se houver chave no ambiente do servidor |
| `list_waste(min_savings_usd)` | O relatório do `waste` |
| `get_recommendations(source)` | Só uma fonte: `hub`, `compute_optimizer` ou `savings_plans` |
| `propose_remediation(finding_id)` | Só com `remediation.enabled`: cria um plano **pendente** e devolve o comando de aprovação |
| `get_plan_status(plan_id)` | Só com `remediation.enabled`: status do plano |

- **Nada muda na conta:** nenhuma tool altera recursos, aprova ou executa; `propose_remediation` só grava um plano pendente local, e aprovar e executar continuam só na CLI ([ADR-0013](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0013-mcp-server-somente-leitura.md), [ADR-0016](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0016-remediacao-deterministica-presa-ao-plano.md)).
- **Custo:** os limites de `aws.ce_max_calls_per_run` e `cloudwatch_max_metrics_per_run` valem para a sessão inteira do servidor, com cache. Esgotado o limite, reinicie o servidor.
- **Dados:** cada resultado traz o Markdown (os mesmos números da CLI) e o JSON, com IDs de conta mascarados. Nomes de recurso e serviço chegam ao modelo do cliente.

### Skill `finops-aws`

Ensina o Claude a usar as tools acima: qual chamar para cada pergunta, como apresentar os números sem refazer contas e as regras dos playbooks.

```bash
mkdir -p ~/.claude/skills && cp -R skills/finops-aws ~/.claude/skills/
```

Ela só usa as tools do MCP server; sem ele configurado, não tem de onde tirar dados. Um teste garante que a skill não cita tool que não existe.

## Modo Claude Code

O Claude Code vira o operador da investigação: agente `finops-analyst`, comandos `/custos`, `/anomalia`, `/desperdicio` e `/plano`, a skill `finops-aws`, o MCP server e o hook `finops-guard`.

```bash
uv tool install secforge-finops   # o MCP precisa do comando no PATH
secforge-finops init && secforge-finops doctor
secforge-finops install-claude                   # em ~/.claude: vale para todos os projetos
secforge-finops install-claude --claude-dir ~/finops/.claude  # ou só num diretório de trabalho
AWS_PROFILE=secforge-finops-reader claude        # abra o Claude Code com a role de leitura
```

| Comando | O que faz |
|---|---|
| `/custos [mtd\|last-month\|7d] [agrupamento]` | Resumo de custos com variação e previsão |
| `/anomalia [id] [dias]` | Contribuintes, eventos do CloudTrail e causa provável |
| `/desperdicio [mínimo-usd]` | Desperdício priorizado por economia |
| `/plano <id-do-achado>` | Cria um plano pendente (com `remediation.enabled`) e mostra o `secforge-finops approve <plan-id>` para você rodar; nunca aprova nem executa |

- **`finops-guard`** (hook `PreToolUse` em `Bash`, `Read`, `Grep`, `Glob` e nas tools de MCP e de plugin (`mcp__*`), que recebem as mesmas regras quando trazem comando ou código; só biblioteca padrão do Python 3.9+): o modelo decide o que quer fazer, o guard decide o que pode rodar. Na AWS CLI passam só leituras (`describe-`, `get-`, `list-`, `lookup-`, `search-`); escrita, `assume-role`, leituras que devolvem segredo, `--cli-input-json` e afins são negados, inclusive escondidos em `bash -c`, `$(...)`, `xargs`, `env`, caminho absoluto ou opções globais antes do serviço. Também nega `boto3` com verbo de escrita, `terraform apply`, `cdk deploy`, `pulumi up`, leitura de `~/.aws/credentials`, caches de SSO e `.env`, listagem do ambiente e `secforge-finops approve` / `execute --execute`. Pergunta antes de Cost Explorer pela CLI (é pago; o MCP tem cache) e de `--profile`/`--region` fora da configuração. Nunca aprova nada: sem objeção, fica em silêncio e valem as suas permissões ([ADR-0015](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/0015-modo-claude-code-com-guard-que-so-restringe.md)).
- **Escopo:** em `~/.claude`, o guard vale para todos os projetos do Claude Code na máquina (por exemplo, bloqueia `terraform apply` e `cat .env` em qualquer repositório). Para limitar, instale com `--claude-dir <diretório>/.claude` e abra o Claude Code nesse diretório.
- **Convivência:** se já existir um `PreToolUse` (como o `bb-guard` do agente-bugbounty), o instalador acrescenta um grupo próprio e não mexe no outro; com os dois, vale a decisão mais restritiva.
- **Instalador:** idempotente; faz backup `.bak-<data>` só do que muda, nunca sobrescreve um `settings.json` inválido, registra o MCP só se faltar, grava `~/.secforge-finops/guard.json` (profiles e regiões permitidos) e roda a suíte do guard no fim. `secforge-finops install-claude --uninstall` desfaz.
- **Registro:** cada `deny` e `ask` vai para `~/.secforge-finops/guard.log`, sem segredos.
- **Limite:** o guard é uma camada a mais. Um script em arquivo que altera recursos com o SDK não é visível para ele; a proteção de verdade é abrir o Claude Code com a role de leitura.

## Roadmap

| Bloco | Fases | Versão |
|---|---|---|
| A — somente leitura | F0 fundação · F1 custos · F2 desperdício · F3 anomalias e agentes · F4 notificações · F5 MCP · F6 skill, `init` e `doctor` · F6b modo Claude Code | `v0.1.0` |
| B — remediação | F7 remediação pela CLI · F8 aprovação pelo Slack | `v0.2.0` |

Detalhes em [`ROADMAP.md`](https://github.com/Cosmess/secforge-fionops/blob/main/ROADMAP.md).

## Documentação

- [Especificação](https://github.com/Cosmess/secforge-fionops/blob/main/docs/SPEC.md) — requisitos, regras de segurança e gotchas da AWS
- [Arquitetura](https://github.com/Cosmess/secforge-fionops/blob/main/docs/architecture.md) e [modelo de ameaças](https://github.com/Cosmess/secforge-fionops/blob/main/docs/threat-model.md)
- [Decisões (ADRs)](https://github.com/Cosmess/secforge-fionops/blob/main/docs/adr/README.md)
- [Agendamento](https://github.com/Cosmess/secforge-fionops/blob/main/docs/agendamento.md) — cron, systemd timer e Agendador do Windows
- [Remediação](https://github.com/Cosmess/secforge-fionops/blob/main/docs/remediacao.md) — playbooks, role executor, aprovação e auditoria
- [Publicação no PyPI](https://github.com/Cosmess/secforge-fionops/blob/main/docs/publicacao.md) — workflow com Trusted Publishing e aprovação manual
- [Checklist de teste do operador](https://github.com/Cosmess/secforge-fionops/blob/main/docs/checklist-teste.md) — roteiro para validar numa conta real antes das versões
- [Progresso](https://github.com/Cosmess/secforge-fionops/blob/main/docs/progress.md)
- [Como contribuir](https://github.com/Cosmess/secforge-fionops/blob/main/CONTRIBUTING.md) · [Segurança](https://github.com/Cosmess/secforge-fionops/blob/main/SECURITY.md) · [Código de conduta](https://github.com/Cosmess/secforge-fionops/blob/main/CODE_OF_CONDUCT.md)

## Família SecForge

- [SecForge AI](https://github.com/Cosmess/secforge-ai) — avaliação de segurança de aplicações de IA
- [SecForge Pipelines](https://github.com/Cosmess/secforge-pipelines) — segurança como código para CI/CD
- **SecForge FinOps** — este repositório

## Licença

[Apache-2.0](https://github.com/Cosmess/secforge-fionops/blob/main/LICENSE).
