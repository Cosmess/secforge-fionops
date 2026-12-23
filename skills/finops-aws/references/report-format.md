# Formato do parecer

Use esta estrutura ao fechar uma investigação. Todos os números vêm das tools, copiados como estão.

## 1. Resumo (duas a quatro frases)

O que exige atenção primeiro. Se nada exige, diga isso.

## 2. Custos

- Total do período e período comparado.
- Variação (valor e percentual, como a tool mostrou).
- Estimativa de fechamento do mês, se houver.
- Os maiores itens (serviço, conta, região ou tag).

## 3. Anomalias

Para cada anomalia relevante: serviço, período, impacto, fonte (AWS ou baseline) e, se explicada, a causa provável com as evidências citadas (`c1`, `e1`…) e a confiança. Deixe claro que a explicação foi escrita por LLM e deve ser conferida.

## 4. Desperdício e recomendações

Tabela com tipo, recurso, conta/região (mascarada como veio), economia estimada por mês e situação (elegível para plano ou bloqueado, com o motivo).

## 5. Próximos passos

- O que a pessoa pode decidir agora.
- Para remediar: a ação passa por um plano aprovado por uma pessoa, no terminal dela (`secforge-finops approve <plan-id>`); nada foi alterado.
- Pré-requisitos faltando: `secforge-finops doctor`.

## Avisos fixos

- "Nada foi alterado na conta."
- Economias são estimativas.
