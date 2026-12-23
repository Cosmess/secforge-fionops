# Arquitetura

Visão de como as peças se encaixam. Os requisitos detalhados estão na [especificação](SPEC.md); as razões das escolhas, nos [ADRs](adr/README.md).

## Princípio central

**O LLM só vê números já calculados e só devolve dados estruturados validados.** Toda chamada à AWS, toda conta e toda execução são código determinístico. O modelo explica, prioriza, redige e propõe; nunca decide sozinho o que muda na conta.

## Camadas

```mermaid
flowchart TB
    subgraph Portas
        CLI[CLI · typer]
        SCH[Agendado · run --daily]
        SLK[Bot Slack · Socket Mode]
        MCP[MCP server · stdio]
        CC[Modo Claude Code<br/>agente + finops-guard]
    end

    subgraph Núcleo["Núcleo (secforge_finops)"]
        COL[collectors<br/>boto3, só leitura]
        BUD[aws/budget<br/>chamadas pagas]
        CACHE[(cache<br/>SQLite + TTL)]
        ANA[analysis<br/>Decimal, funções puras]
        FIN[findings<br/>Pydantic]
        AG[agents · LLM<br/>explica, prioriza, redige]
        GRD[guards<br/>valida saída do LLM]
        REM[remediation<br/>plan → approval → executor]
        NOT[notifiers<br/>console, Slack, Teams, e-mail]
        AUD[(audit<br/>JSONL encadeado)]
    end

    AWSR[(AWS · role reader)]
    AWSW[(AWS · role executor)]

    CLI & SCH & SLK & MCP --> COL
    CC --> MCP
    COL --> BUD --> AWSR
    COL --> CACHE --> ANA --> FIN --> AG --> GRD --> REM
    REM -- só após aprovação --> AWSW
    FIN --> NOT
    REM --> AUD
```

| Camada | Responsabilidade | Faz I/O? |
|---|---|---|
| `aws/` | Sessões, assume-role por conta, regiões, orçamento de chamadas pagas, paginação | Sim |
| `collectors/` | Chamadas de leitura à AWS (Cost Explorer, Anomaly Detection, Compute Optimizer, Cost Optimization Hub, CloudTrail, inventário) | Sim |
| `cache/` | SQLite em `~/.secforge-finops/`, chave por API, parâmetros e conta, TTL por API | Sim (disco local) |
| `analysis/` | Agregações, MoM/WoW, previsão, baseline de anomalias, estimativa de economia, formatação canônica | Não |
| `agents/` | `analyst`, `optimizer`, `reporter` sobre a interface `LLMProvider`; prompts versionados | Só a API do LLM |
| `agents/guards.py` | Rejeita plano com playbook fora da allowlist ou recurso fora do inventário desta execução | Não |
| `remediation/` | Playbooks com precondições, planner, aprovações, executor | Só o executor |
| `notifiers/` | Console, Slack, Teams, e-mail; falha de um canal não derruba os outros | Sim |
| `audit/` | Planos, aprovações, recusas e execuções em JSONL com hash encadeado | Sim (disco local) |
| `mcp_server/` | Tools somente leitura sobre o núcleo | stdio |
| `onboarding.py` | `init`: config, templates IAM do pacote (`iam/`) e linhas de agendamento | Só disco local |
| `doctor.py` + `collectors/diagnostics.py` | Checagens locais e sondas de leitura na AWS, cada uma um `Check` acionável | Sim (só leitura) |

## Fluxo de um relatório diário

1. O agendador roda `secforge-finops run --daily`.
2. `aws/session` assume a role reader em cada conta configurada.
3. Os collectors consultam o cache; só o que expirou vai à AWS, sempre contando no `aws/budget`.
4. `analysis` calcula totais, deltas, previsão, anomalias e desperdício.
5. Se houver chave do LLM, `analyst` explica anomalias e `reporter` escreve o resumo com placeholders, que o código preenche (ADR-0004).
6. `notifiers/digest.py` monta um resumo neutro (texto simples, números já formatados) e cada canal o escapa para a própria marcação; a falha de um canal não impede os outros (ADR-0012).
7. No fim, a CLI mostra quantas chamadas pagas foram feitas e sai com 0, 3 ou 4 (1 se nenhuma parte rodou).

`run --daily` faz custo do mês e anomalias; `run --weekly`, últimos 7 dias, anomalias e desperdício. Cada parte roda isolada em `pipeline.run_pipeline`, e o orçamento de tokens do LLM é um só para a execução.

## MCP server

`secforge-finops mcp` sobe o `FastMCP` por stdio. As quatro tools de leitura (`mcp_server/server.py`) delegam a `mcp_server/service.py`, que chama `pipeline.py` com um `CallBudget` único da sessão, uma tool por vez, e mascara IDs de conta no resultado (Markdown + JSON). O SDK `mcp` só é importado nesse comando (ADR-0013).

## Onboarding e diagnóstico

`secforge-finops init` valida as respostas com `FinOpsConfig`, grava `finops.yaml` (0600) e copia os templates de `secforge_finops/iam/` para `~/.secforge-finops/iam/`, trocando a chave da tag de proteção. Os comandos de deploy (CloudFormation, StackSet, Terraform) e as linhas de agendamento são só impressos. `secforge-finops doctor` junta as checagens locais (LLM, segredos dos canais) às sondas de `collectors/diagnostics.py`: credencial, regiões, Cost Explorer, monitors, tags de custo, opt-ins, inventário, contas e a política da role executor, com até três chamadas pagas pelo orçamento comum (ADR-0014).

## Modo Claude Code

`install-claude.sh` (também empacotado no wheel e chamado por `secforge-finops install-claude`, que é o único módulo com subprocesso, `claude_mode.py`) copia `claude/agents/finops-analyst.md`, os comandos de `claude/commands/` (como skills pessoais), a skill `finops-aws` e o hook `claude/hooks/finops-guard` para `~/.claude` (ou outro diretório com `--claude-dir`), mescla o hook em `settings.json` e registra o MCP. O agente só tem as tools de leitura do MCP; o terminal do Claude Code passa pelo `finops-guard`, um script só com stdlib que nunca importa o pacote: ele lê `tool_name`/`tool_input`, normaliza o comando do shell e responde `deny` ou `ask`, ou nada. Ele lê só `~/.secforge-finops/guard.json` (profiles e regiões, gerado por `secforge-finops config guard`) e grava `guard.log` (ADR-0015).

## Fluxo de `anomalies --explain`

1. `collectors/anomalies.py` lista os monitors do Cost Anomaly Detection; sem monitor, avisa e segue só com a baseline. Com monitor, busca as anomalias da janela.
2. `collectors/cost_explorer.py` traz o custo diário por serviço e `analysis/anomalies.py` aplica a baseline própria (mediana + MAD, ADR-0011), unifica com as da AWS e filtra pelos mínimos.
3. Para as maiores (`anomalies.max_explained`): contribuintes por tipo de uso (só nas da baseline; as da AWS já trazem causas), eventos de escrita do CloudTrail na janela e chamada ao `analyst`.
4. O `reporter` escreve o resumo. Nos dois agentes, o código confere placeholders, IDs de evidência e a ausência de dígitos, links e marcação, e preenche os valores (ADR-0004, ADR-0010).
5. Falha do LLM tira só o texto; falha de collector deixa o relatório parcial (saída 4).

## Fluxo de uma remediação (Bloco B)

```mermaid
sequenceDiagram
    participant W as waste
    participant P as planner + guards
    participant R as AWS (role reader)
    participant H as Humano (terminal)
    participant E as executor
    participant X as AWS (role executor)

    W->>W: salva o inventário (findings/latest.json)
    P->>P: achado no inventário? acionável? playbook ligado?
    P->>R: relê o recurso
    P->>P: precondições + tag de proteção + impressão digital
    P->>H: plano pendente (plan_hash, TTL) e comando de aprovação
    H->>H: approve: TTY + ID do recurso digitado
    H->>E: execute (dry-run) ou execute --execute
    E->>E: guard, plan_hash, TTL, aprovador
    E->>R: relê o recurso: existe? bloqueio? mesma impressão digital?
    E->>X: AssumeRole com ExternalId, 900 s, session policy do ARN
    E->>X: cada chamada com DryRun=True (espera DryRunOperation)
    E->>X: com --execute: passos do playbook (tag finops:action primeiro)
    E->>E: auditoria encadeada; plano executado ou falhou (uso único)
```

O planner é determinístico: o tipo do achado define o playbook, sem LLM (ADR-0016). Os playbooks (`remediation/playbooks/`) são puros: precondições sobre o estado lido em `collectors/resource_state.py`, passos como dados e a session policy. Só `remediation/executor.py` chama APIs de escrita. O MCP alcança `planner`, `store` e `describe`, nunca `approvals` nem `executor` (teste de arquitetura transitivo).

No Slack (F8), `plan --notify` e o `run --weekly` mandam o plano com botões pelo `notifiers/http.py`; o `slack-listen` (`notifiers/slack_listener.py`, único módulo com o Bolt) recebe o clique em Socket Mode e repassa para `remediation/slack_approval.py`, que confere allowlist, `plan_hash` do botão e prazo, e aprova pelo mesmo `approvals.approve` da CLI. Executar logo depois só acontece com `remediation.execute_on_slack_approval`, com o executor injetado pela CLI (ADR-0017).

## Estado local

Tudo em `~/.secforge-finops/`: `finops.yaml` e `iam/` gerados pelo `init`, cache SQLite, `findings/latest.json` (último inventário do `waste`), `plans/<plan-id>.json` (plano, achado, aprovação e execuções, 0600), `audit/audit.jsonl` e `guard.log` do modo Claude Code. Nada disso vai para o repositório.

## Limites conhecidos

- O hash encadeado da auditoria detecta adulteração acidental, mas não protege contra quem tem acesso à máquina. Export para CloudWatch Logs ou S3 com Object Lock fica para depois da v0.2.0.
- O bot do Slack só aprova enquanto `slack-listen` estiver rodando; a aprovação pela CLI sempre funciona.
