# ADR-0007: Núcleo único com várias portas, incluindo o modo Claude Code

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

Há dois jeitos de usar o produto. O primeiro é recorrente e sem ninguém olhando: relatório diário no Slack, alerta de anomalia, lista de desperdício. O segundo é conversacional: alguém quer entender por que a fatura subiu e investiga com o Claude. O agente-bugbounty, projeto irmão, usa o Claude Code como cérebro (agente, skills, comandos, hook guarda e MCPs) e deve poder reaproveitar o que for construído aqui.

## Decisão

Um núcleo determinístico com estas portas, todas chamando o mesmo código:

| Porta | Precisa de sessão do Claude? | Escreve na AWS? |
|---|---|---|
| CLI | Não | Só `approve` + `execute --execute` (Bloco B) |
| Execução agendada (`run --daily/--weekly`) | Não | Não; só cria planos pendentes |
| Bot do Slack (`slack-listen`) | Não | Após aprovação válida (Bloco B) |
| MCP server (stdio) | Sim | Não |
| Skill `finops-aws` | Sim | Não |
| Modo Claude Code (agente, comandos, `finops-guard`) | Sim | Não |

No modo Claude Code, o hook `PreToolUse` `finops-guard` bloqueia no Bash a AWS CLI que não seja de leitura (regra por allowlist), o `assume-role` da role executor, a leitura de credenciais, escrita por SDK ou IaC e as chamadas de `approve`/`execute --execute` feitas pelo modelo. Ele é um script único, só com stdlib, para ser copiado por outros projetos. O instalador mescla o hook no `settings.json` sem apagar outro `PreToolUse` (como o `bb-guard`).

## Alternativas consideradas

- Só o modo Claude Code, como o agente-bugbounty: o relatório diário dependeria de uma sessão aberta, e as contas ficariam a cargo do modelo.
- Só a CLI: perde a investigação conversacional e a integração com o agente-bugbounty.
- Confiar só no MCP, sem hook: dentro do Claude Code nada impediria o modelo de chamar a AWS CLI por fora do MCP.

## Consequências

Mais superfícies para testar, mas todas finas sobre o núcleo. O `finops-guard` precisa de uma suíte própria de casos de contorno. Licenças: o agente-bugbounty pode reaproveitar código daqui mantendo o aviso Apache-2.0; partes AGPL-3.0 dele não entram neste repositório.
