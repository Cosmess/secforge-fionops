# ADR-0001: Registrar decisões de arquitetura

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

O projeto será construído por etapas, por pessoas e agentes diferentes, em sessões separadas. Sem registro, as razões das escolhas se perdem e são reabertas sem necessidade.

## Decisão

Registrar cada decisão relevante em `docs/adr/` no formato do [modelo](0000-modelo.md), na mesma PR da mudança. Decisões aceitas não são editadas; são substituídas por um novo ADR.

## Alternativas consideradas

- Registrar só em commits e PRs: difícil de encontrar e sem estrutura.
- Wiki externa: sai do repositório e do controle de versão.

## Consequências

Mais um arquivo por decisão e disciplina de manter o índice em `docs/adr/README.md`. Em troca, o histórico de decisões fica versionado junto com o código.
