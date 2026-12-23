---
description: Resumo de custos da AWS (mês até ontem, mês passado ou 7 dias), com variação e previsão de fechamento, pelo MCP secforge-finops.
argument-hint: "[mtd|last-month|7d] [service|account|region|tag:<chave>]"
disable-model-invocation: true
allowed-tools: mcp__secforge-finops__get_cost_summary
---

Resuma os custos da AWS com a tool `get_cost_summary` do MCP `secforge-finops`.

Argumentos: `$ARGUMENTS`

- O primeiro argumento é o período: `mtd` (padrão), `last-month` ou `7d`.
- O segundo é o agrupamento: `service` (padrão), `account`, `region` ou `tag:<chave>`.
- Se o argumento não for um desses valores, use o padrão e avise.

Responda em português:

1. Total do período, variação contra o período anterior e estimativa de fechamento, exatamente como a tool devolveu.
2. Os maiores itens e os que mais subiram, citando a tabela do `markdown`.
3. Uma linha com o próximo passo sugerido (por exemplo, `/anomalia` se houver alta forte, ou outro agrupamento).

Não faça contas: use só os números do resultado. Não sugira comandos que alterem a conta.
