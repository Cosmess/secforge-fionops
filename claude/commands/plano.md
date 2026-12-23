---
description: Prepara a remediação de um achado de desperdício para o operador decidir; nunca aprova nem executa.
argument-hint: "<id-do-achado>"
disable-model-invocation: true
allowed-tools: mcp__secforge-finops__list_waste
---

Prepare a remediação do achado `$ARGUMENTS` para o operador decidir.

1. Se nenhum id veio, peça o id de um achado de `/desperdicio` e pare.
2. Chame `list_waste` e encontre o achado pelo `id` em `data`. Se não existir, diga isso e liste os ids acionáveis.
3. Mostre: recurso, conta e região, ação recomendada, economia estimada, reversibilidade (por exemplo, snapshot antes de apagar um volume, `stop` e nunca `terminate`) e os bloqueios.
4. Se o achado for só informativo ou tiver bloqueio, explique por que não há remediação automática.

**Sobre o plano:** os planos de remediação com dry-run, aprovação e execução pela CLI chegam na `v0.2.0` (fase F7). Até lá, entregue a análise acima e diga que a decisão e a execução ficam com o operador. Quando existirem, aprovar será só no terminal do operador (`secforge-finops approve <plan-id>`); você nunca aprova nem executa, e o hook `finops-guard` bloqueia essas chamadas.

Não sugira comandos da AWS CLI, SDK ou IaC que alterem o recurso.
