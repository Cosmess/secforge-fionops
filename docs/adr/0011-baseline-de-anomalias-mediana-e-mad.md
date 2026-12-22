# ADR-0011: Baseline própria de anomalias com mediana e MAD

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

O Cost Anomaly Detection só responde se a conta tiver monitors, e a ferramenta não cria monitors (SPEC §5, regra 12). A SPEC §4 prevê uma baseline própria. Custo diário tem picos pontuais, finais de semana e serviços novos; média e desvio-padrão são puxados pelos próprios picos que se quer achar.

## Decisão

- Uma chamada `GetCostAndUsage` diária, agrupada por serviço, cobre `--days` dias de referência mais `anomalies.detection_days` dias recentes, só dias fechados.
- Por serviço: mediana e MAD dos dias de referência (dia sem linha conta zero). Um dia recente é anômalo quando o z-score robusto `0,6745 · (x - mediana) / MAD` passa de `anomalies.z_threshold` (padrão 3,5, de Iglewicz e Hoaglin) e o gasto subiu. Com MAD zero, qualquer alta conta.
- Dias anômalos seguidos do mesmo serviço viram uma anomalia; esperado é a mediana vezes os dias.
- Ficam só as anomalias que passam dos mínimos: `anomalies.min_impact_usd` e `anomalies.min_impact_pct` (sem gasto esperado, vale só o valor). Os mínimos valem também para as da AWS.
- Sem pelo menos sete dias com custo na referência, a baseline não roda e o relatório avisa.
- Quando a AWS e a baseline apontam o mesmo serviço em dias sobrepostos, fica a da AWS, com nota.
- Com `--explain`, uma chamada a mais por anomalia da baseline (agrupada por tipo de uso, filtrada pelo serviço) dá os contribuintes, até `anomalies.max_explained`.

## Alternativas consideradas

- Média e desvio-padrão: sensíveis aos picos e a dias zerados.
- Sazonalidade semanal ou modelos de série temporal: mais precisão, mais dados e mais chamadas pagas; fica para quando houver uso real que justifique.
- Granularidade por serviço e tipo de uso desde o início: muito mais grupos e páginas pagas em toda execução.

## Consequências

Detecção barata (uma ou poucas páginas por execução, em cache) e explicável. Quedas de gasto não viram anomalia. Serviços com uso semanal irregular podem gerar alertas de segunda-feira; o limite e os mínimos são configuráveis.
