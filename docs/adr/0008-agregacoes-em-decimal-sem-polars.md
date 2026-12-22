# ADR-0008: Agregações em Python com Decimal, sem polars por ora

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

A SPEC §2 previa `polars` para as agregações. Na F1, as agregações do relatório de custos são somas e diferenças sobre dezenas a centenas de grupos (serviços, contas, regiões ou valores de tag) por período. A regra mais importante para dinheiro é nunca passar por `float` (SPEC §6 e §15).

## Decisão

As agregações de `analysis/` são feitas em Python puro com `Decimal`, a partir de `Money`. O `polars` não entra como dependência agora. Ele volta a ser considerado se algum caso exigir volume que justifique (por exemplo, granularidade diária de muitas contas por meses para a baseline de anomalias da F3), com um ADR que substitua este.

## Alternativas consideradas

- `polars` com o tipo `Decimal`: funciona, mas exige cuidado na conversão de entrada e saída e acrescenta uma dependência binária grande para somar poucas linhas.
- `polars` com `Float64`: descartado; viola a regra de dinheiro sem `float`.

## Consequências

Menos dependências e precisão exata ponta a ponta, verificada por testes (`0.1 + 0.2 == 0.3`). O custo é escrever à mão agregações simples, que ficam em funções puras e testadas.
