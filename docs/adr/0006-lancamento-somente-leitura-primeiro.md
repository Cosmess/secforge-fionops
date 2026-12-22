# ADR-0006: Lançar somente leitura primeiro

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

Scanners de desperdício têm falso positivo: um volume solto pode ser de um restore em andamento, uma instância "ociosa" pode ser um servidor de plantão, um snapshot antigo pode ser o único backup de algo. A remediação é a parte de maior risco do produto e depende de os scanners estarem calibrados em contas reais.

## Decisão

Dividir a entrega em dois blocos:

- **Bloco A (`v0.1.0`)**: relatório, desperdício, anomalias, notificações, MCP server, skill, `init`, `doctor` e modo Claude Code. Nada altera a AWS.
- **Bloco B (`v0.2.0`)**: playbooks, planner, aprovações, executor, auditoria e aprovação pelo Slack.

`remediation.enabled` vem como `false` na config de exemplo, e `propose_remediation` só aparece no MCP quando a remediação está ligada.

## Alternativas consideradas

- Entregar tudo de uma vez: atrasa o valor imediato (relatório e desperdício) e põe escrita em produção antes de os scanners terem sido usados.
- Nunca ter remediação: perde a metade do valor do FinOps, que é fechar o ciclo; com aprovação humana e as salvaguardas da SPEC §5, o risco é aceitável.

## Consequências

O Bloco B só começa depois de algumas semanas de uso do Bloco A, e os ajustes de scanner desse período entram antes dele.
