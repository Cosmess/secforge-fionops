# ADR-0003: Orquestrador em Python simples, sem framework de agentes

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

O fluxo de FinOps é repetitivo e cheio de contas: coletar, agregar, comparar e notificar todo dia, com números que precisam bater com a fatura. O LLM agrega valor em três pontos estreitos: explicar anomalias, priorizar findings e redigir o resumo. Cada passo precisa ser auditável, e a remediação precisa de um caminho de execução que o modelo não controla.

## Decisão

O orquestrador é código Python comum que chama o LLM por uma interface `LLMProvider` (implementação inicial com o SDK da Anthropic), com tools tipadas e somente leitura sobre dados já coletados. Cada agente (`analyst`, `optimizer`, `reporter`) recebe um input pronto e devolve JSON validado por Pydantic, com uma nova tentativa se o schema falhar. Não usamos CrewAI, LangChain nem frameworks equivalentes na v1.

## Alternativas consideradas

- CrewAI ou LangChain: dão loops autônomos e memória prontos, mas escondem o fluxo, ampliam a superfície de dependências e dificultam provar que o modelo não chega a boto3.
- Agente autônomo em loop (estilo agente-bugbounty, com o Claude Code como cérebro): faz sentido para trabalho exploratório; aqui ele é oferecido como porta opcional (ADR-0007), não como núcleo.

## Consequências

O fluxo fica legível e testável com o LLM mockado. Se no futuro houver multiagentes, a interface `Agent` permite trocar a implementação sem mudar collectors e analysis.
