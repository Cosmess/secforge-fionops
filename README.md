# SecForge FinOps

**Entenda a fatura da AWS, encontre desperdício e corrija com aprovação humana.**

Agente de FinOps para AWS, open source (Apache-2.0) e local-first, da família SecForge. Ele gera relatórios de custo, detecta e explica anomalias, encontra recursos desperdiçados e propõe correções que só são executadas depois que uma pessoa aprova.

[![License: Apache-2.0](https://img.shields.io/badge/licen%C3%A7a-Apache--2.0-blue.svg)](LICENSE)

> **Status:** em construção. A especificação está pronta e a F0 (fundação: pacote, modelos, configuração, CLI mínima e CI) foi entregue; os comandos de custo, desperdício e anomalias ainda não existem. O estado real, com evidências, fica em [`docs/progress.md`](docs/progress.md). Nada abaixo funciona até constar lá como concluído.

## O que ele vai fazer

| Você quer | Como |
|---|---|
| Saber quanto gastou e para onde está indo | `secforge-finops report`: custo por serviço, conta, região e tag; comparação mês a mês e semana a semana; previsão de fechamento |
| Entender um pico de gasto | `secforge-finops anomalies --explain`: anomalias do Cost Anomaly Detection e de uma baseline própria, explicadas com os principais contribuintes e eventos do CloudTrail |
| Achar dinheiro parado | `secforge-finops waste`: volumes soltos, snapshots antigos, IPs sem uso, instâncias ociosas, NAT e load balancers parados, recomendações do Compute Optimizer e do Cost Optimization Hub |
| Receber isso sem pedir | `secforge-finops run --daily` agendado, com envio para Slack, Microsoft Teams e e-mail |
| Perguntar ao Claude sobre a fatura | MCP server, skill `finops-aws` ou modo Claude Code, com dados reais e sem poder de escrita |
| Corrigir o desperdício (`v0.2.0`) | Planos com dry-run, aprovação pela CLI ou pelo Slack e execução com uma identidade separada e restrita |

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

- **O LLM nunca faz conta.** Todo número sai de código com `Decimal`; o texto do modelo usa placeholders que o código preenche ([ADR-0004](docs/adr/0004-llm-nunca-faz-conta.md)). Sem chave do LLM, tudo funciona sem as explicações.
- **Leitura por padrão.** Duas identidades IAM: uma só de leitura para quase tudo e outra, restrita ao recurso do plano aprovado, só para executar ([ADR-0005](docs/adr/0005-duas-identidades-iam-e-session-policy.md)).
- **Humano no circuito.** O modelo propõe, uma pessoa aprova, código determinístico executa. Aprovação presa ao hash do plano, com prazo e aprovador em lista.
- **Reversível primeiro.** Snapshot antes de apagar volume, `stop` e nunca `terminate`, dry-run sempre.
- **Conteúdo da AWS é dado.** Nomes, tags e eventos podem conter injeção de prompt e são tratados como dados.
- **Sua conta, suas regras.** Nada cria monitors, budgets ou compras de Savings Plans, nem ativa opt-ins.
- **Custo da própria ferramenta sob controle.** Chamadas pagas da Cost Explorer e do CloudWatch têm limite por execução e cache.

## Começo rápido (quando a `v0.1.0` sair)

```bash
uv tool install secforge-finops
secforge-finops init      # assistente: profile, roles, canais, agendamento
secforge-finops doctor    # confere credenciais, opt-ins, permissões e monitors
secforge-finops report
```

## Roadmap

| Bloco | Fases | Versão |
|---|---|---|
| A — somente leitura | F0 fundação · F1 custos · F2 desperdício · F3 anomalias e agentes · F4 notificações · F5 MCP · F6 skill, `init` e `doctor` · F6b modo Claude Code | `v0.1.0` |
| B — remediação | F7 remediação pela CLI · F8 aprovação pelo Slack | `v0.2.0` |

Detalhes em [`ROADMAP.md`](ROADMAP.md).

## Documentação

- [Especificação](docs/SPEC.md) — requisitos, regras de segurança e gotchas da AWS
- [Arquitetura](docs/architecture.md) e [modelo de ameaças](docs/threat-model.md)
- [Decisões (ADRs)](docs/adr/README.md)
- [Progresso](docs/progress.md)
- [Como contribuir](CONTRIBUTING.md) · [Segurança](SECURITY.md) · [Código de conduta](CODE_OF_CONDUCT.md)

## Família SecForge

- [SecForge AI](https://github.com/Cosmess/secforge-ai) — avaliação de segurança de aplicações de IA
- [SecForge Pipelines](https://github.com/Cosmess/secforge-pipelines) — segurança como código para CI/CD
- **SecForge FinOps** — este repositório

## Licença

[Apache-2.0](LICENSE).
