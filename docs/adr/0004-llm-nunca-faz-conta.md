# ADR-0004: O LLM nunca faz conta; números entram por placeholders

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

Um relatório de custos com um número errado perde a confiança de quem o lê. Modelos de linguagem erram somas, percentuais e arredondamentos, e às vezes inventam valores plausíveis. Uma verificação do tipo "todo número do texto existe no input" é frágil: formatação em reais, arredondamento e abreviações ("R$ 1,2 mil") geram falsos positivos e falsos negativos.

## Decisão

- Toda soma, delta, percentual, previsão e economia estimada é calculada em `analysis/` com `Decimal`.
- O agente `reporter` escreve o texto com **placeholders** (`{{total_mtd}}`, `{{delta_mom_pct}}`, `{{top_services[0].name}}`) e não com números.
- O código valida que cada placeholder existe no `ReportData` e os preenche com a formatação canônica de `analysis/formatting.py`.
- O texto devolvido pelo modelo não pode conter dígitos fora de placeholders; se contiver, há uma nova tentativa e, se falhar de novo, o relatório sai sem resumo executivo.
- O `analyst` referencia evidências pelo ID dos itens do input, não por valores.

## Alternativas consideradas

- Deixar o modelo escrever números e conferir depois: frágil, como descrito acima.
- Não usar LLM no relatório: possível, e o produto funciona assim sem `ANTHROPIC_API_KEY`. O resumo em linguagem natural é útil o bastante para manter como opção.

## Consequências

O texto final só contém números vindos do `ReportData`. O prompt do `reporter` precisa listar os placeholders disponíveis, o que aumenta um pouco o input. Frases como "o dobro" ou "três serviços" também são vetadas pela regra dos dígitos quando escritas com algarismos; por extenso, ficam a critério do teste de snapshot.
