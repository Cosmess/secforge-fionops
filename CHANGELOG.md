# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/). O projeto segue [versionamento semântico](https://semver.org/lang/pt-BR/); antes da 1.0.0, versões menores podem mudar contratos.

## [Não lançado]

### Adicionado

- Especificação 1.0, roadmap, arquitetura, modelo de ameaças e ADRs 0001 a 0007.
- F0: pacote `secforge_finops` com `uv.lock`, modelos de domínio (`Money` em `Decimal`, `ActionPlan` com allowlist de playbooks e `plan_hash`, `Approval` com TTL), configuração validada com `config/finops.example.yaml`, CLI com `version` e `config validate`, testes de arquitetura, pre-commit e CI (lint, tipos, testes, bandit, pip-audit, gitleaks).
