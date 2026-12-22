# Progresso

Registro do estado real e ponto de retomada entre sessões. Só entra aqui o que foi verificado, com comandos e saídas. Funcionalidade não listada como concluída não está implementada.

## Ponto de retomada

> Atualize esta seção ao final de cada entrega. Um agente novo deve começar por ela.

**Última atualização:** 2026-12-22

**Onde paramos:** fundação da documentação na PR #1 (`docs/fundacao-documentacao`) e F0 na PR #2 (`chore/f0-fundacao`, empilhada sobre a #1). A F0 entregou o pacote, os modelos de domínio, a configuração validada, a CLI mínima (`version`, `config validate`), testes de arquitetura, pre-commit e CI.

**Próximo passo:** F1 (custos): `aws/session.py`, `aws/budget.py`, `cache/store.py`, collector da Cost Explorer, `analysis/costs.py` e `secforge-finops report`. Adicionar `boto3`, `boto3-stubs[ce]` e `polars` nessa fase. Consultar a SPEC §6 (gotchas) antes de escrever o collector.

**Particularidades do ambiente (macOS):**
- Python: usar `/opt/homebrew/bin/python3.14`. O `python3` do PATH pertence ao venv de outro projeto e não deve ser usado.
- `uv` não está instalado globalmente. Para `uv lock`/`uv sync`, usar um venv descartável com `pip install uv==0.13.15` (a mesma versão do CI).
- `gh` autenticado como `Cosmess` (HTTPS).
- O repositório se chama `secforge-fionops` no GitHub; o projeto, o pacote e o comando usam `finops` (ver `CLAUDE.md`, seção Nomes).

## Fases

| Fase | Estado | PR |
|---|---|---|
| Fundação da documentação | Em revisão | #1 |
| F0 — Fundação | Em revisão | #2 |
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

### 2026-12-22 — F0: fundação

Entregue:

- `pyproject.toml` (hatchling, Python 3.12+) e `uv.lock` (uv 0.13.15). Runtime: pydantic 2.14.4, pyyaml 6.0.5, typer 0.29.5. Dev: ruff 0.17.8, mypy 2.5.0, pytest 9.2.0, bandit 1.9.4.
- Estrutura de camadas da SPEC §4; cada `__init__.py` diz qual fase a preenche.
- `models.py`: `Money` (Decimal, recusa `float` e valores não finitos, soma só na mesma moeda), `Period` (`end` exclusivo), `CostRecord`, `Anomaly`, `Finding` (acionável exige ARN e nenhum bloqueio), `ActionPlan` (allowlist de playbooks, campos extras recusados, `plan_hash` SHA-256 do JSON canônico em UTC), `Approval` (só `cli` ou `slack`, válida só para o mesmo plano e hash dentro do TTL), `ExitCode` (0 a 4).
- `config.py`: YAML validado com mensagens por campo; segredos só como nomes de variável (`*_env` precisa casar com `^[A-Z_][A-Z0-9_]*$`); limite de 256 KiB; caminho por argumento, `SECFORGE_FINOPS_CONFIG` ou `~/.secforge-finops/finops.yaml`. Optei por não usar `pydantic-settings` nesta fase: só o caminho vem do ambiente, e os segredos são lidos sob demanda pelos módulos que os usam.
- CLI: `--help`, `version`, `config validate`.
- Testes de arquitetura: `boto3`/`botocore` só em `aws/`, `collectors/` e `remediation/executor.py`; `analysis/` sem rede nem subprocess; nenhuma anotação `float` em campos de dinheiro.
- `.pre-commit-config.yaml` (pre-commit-hooks v6.0.0, ruff v0.17.8, gitleaks v8.30.1), `.github/workflows/ci.yml` (testes em 3.12 e 3.14, bandit, smoke da CLI, pip-audit com hashes, gitleaks), Dependabot.

Evidência local (macOS, Python 3.14.7):

```text
$ .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
All checks passed!
22 files already formatted
$ .venv/bin/mypy
Success: no issues found in 22 source files
$ .venv/bin/pytest -q
45 passed in 0.35s
$ .venv/bin/bandit -q -c pyproject.toml -r src; echo $?
0
$ .venv/bin/secforge-finops version
secforge-finops 0.0.0
$ .venv/bin/secforge-finops config validate -p config/finops.example.yaml
config/finops.example.yaml: configuração válida
  regiões: us-east-1, sa-east-1
  contas: conta atual
  remediação: desligada
```

CI da PR #2 ([run 51097464397](https://github.com/Cosmess/secforge-fionops/actions/runs/51097464397)): Testes (Python 3.12) e (Python 3.14), Auditoria de dependências (pip-audit) e Varredura de segredos (gitleaks), todos `pass`.
