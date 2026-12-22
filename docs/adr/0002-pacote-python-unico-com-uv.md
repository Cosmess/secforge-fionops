# ADR-0002: Pacote Python único, gerenciado com uv

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

O produto tem várias portas (CLI, execução agendada, bot do Slack, MCP server, modo Claude Code), mas todas usam o mesmo núcleo: coleta, cache, análise, agentes, remediação e auditoria. Ele precisa ser instalável com um comando (`uv tool install secforge-finops`) e reproduzível no CI.

## Decisão

Um único pacote Python, `secforge_finops`, em layout `src/`, distribuído como `secforge-finops`, com Python 3.12 ou superior. Dependências declaradas no `pyproject.toml` com faixas de versão e travadas no `uv.lock`, que é commitado. O CI instala com `uv sync --locked`. Dependências pesadas ou opcionais (Slack, MCP, SDK do LLM) ficam em extras, para que `report` e `waste` funcionem com a instalação mínima.

A exceção é o `finops-guard` do modo Claude Code: um script único, só com a biblioteca padrão, que não importa o pacote (ver ADR-0007).

## Alternativas consideradas

- Vários pacotes (núcleo, MCP, bot): mais versionamento e publicação para coordenar, sem ganho enquanto o projeto tem um mantenedor.
- Poetry ou pip-tools: funcionam, mas `uv` já é o padrão da família SecForge e é mais rápido no CI.

## Consequências

Uma única versão e um único changelog. Os extras exigem cuidado nos imports: módulos de Slack, MCP e LLM só podem ser importados quando o extra está instalado, com mensagem clara quando não está.
