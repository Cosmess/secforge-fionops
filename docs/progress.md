# Progresso

Registro do estado real e ponto de retomada entre sessões. Só entra aqui o que foi verificado, com comandos e saídas. Funcionalidade não listada como concluída não está implementada.

## Ponto de retomada

> Atualize esta seção ao final de cada entrega. Um agente novo deve começar por ela.

**Última atualização:** 2026-12-22

**Onde paramos:** fundação da documentação (especificação 1.0, roadmap, arquitetura, modelo de ameaças, ADRs 0001 a 0007, README e arquivos de comunidade) na branch `docs/fundacao-documentacao`. Nenhuma fase de código concluída.

**Próximo passo:** F0 (scaffold do pacote, config, models, CLI mínima, pre-commit e CI), na branch `chore/f0-fundacao`.

**Particularidades do ambiente (macOS):**
- Python: usar `/opt/homebrew/bin/python3.14`. O `python3` do PATH pertence ao venv de outro projeto e não deve ser usado.
- `uv` não está instalado globalmente. Para `uv lock`/`uv sync`, usar um venv descartável com `pip install uv==0.13.15` (a mesma versão do CI).
- `gh` autenticado como `Cosmess` (HTTPS).
- O repositório se chama `secforge-fionops` no GitHub; o projeto, o pacote e o comando usam `finops` (ver `CLAUDE.md`, seção Nomes).

## Fases

| Fase | Estado | PR |
|---|---|---|
| Fundação da documentação | Em revisão | #1 |
| F0 — Fundação | Não iniciada | — |
| F1 — Custos | Não iniciada | — |
| F2 — Desperdício | Não iniciada | — |
| F3 — Anomalias e agentes | Não iniciada | — |
| F4 — Notificações | Não iniciada | — |
| F5 — MCP server | Não iniciada | — |
| F6 — Skill, onboarding e diagnóstico | Não iniciada | — |
| F6b — Modo Claude Code | Não iniciada | — |
| F7 — Remediação pela CLI | Não iniciada | — |
| F8 — Aprovação pelo Slack | Não iniciada | — |

## Registro

### 2026-12-22 — Fundação da documentação

- `docs/SPEC.md` 1.0, revisada a partir da proposta original: tag de proteção que o executor não altera, precondições por playbook (ASG, EKS/ECS, spot, instance store, snapshots de AMI/Backup/DLM, EIP com NAT ou PTR), códigos de saída 3 e 4, reporter com placeholders, `GetMetricData` no orçamento, multi-conta, lançamento em dois blocos e modo Claude Code com `finops-guard`.
- `ROADMAP.md`, `docs/architecture.md`, `docs/threat-model.md`, ADRs 0001 a 0007, README e arquivos de comunidade.
- Sem código: nada a executar nesta entrega.
