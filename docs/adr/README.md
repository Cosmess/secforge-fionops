# Registros de decisão de arquitetura (ADR)

Cada decisão relevante fica registrada aqui, no formato do [modelo](0000-modelo.md), na mesma PR da mudança. Decisões aceitas não são editadas: são substituídas por um novo ADR.

| ADR | Título | Estado |
|---|---|---|
| [0001](0001-registrar-decisoes-de-arquitetura.md) | Registrar decisões de arquitetura | Aceito |
| [0002](0002-pacote-python-unico-com-uv.md) | Pacote Python único, gerenciado com uv | Aceito |
| [0003](0003-orquestrador-simples-sem-framework-de-agentes.md) | Orquestrador em Python simples, sem framework de agentes | Aceito |
| [0004](0004-llm-nunca-faz-conta.md) | O LLM nunca faz conta; números entram por placeholders | Aceito |
| [0005](0005-duas-identidades-iam-e-session-policy.md) | Duas identidades IAM e session policy por plano aprovado | Aceito |
| [0006](0006-lancamento-somente-leitura-primeiro.md) | Lançar somente leitura primeiro | Aceito |
| [0007](0007-nucleo-unico-com-varias-portas.md) | Núcleo único com várias portas, incluindo o modo Claude Code | Aceito |
| [0008](0008-agregacoes-em-decimal-sem-polars.md) | Agregações em Python com Decimal, sem polars por ora | Aceito |
| [0009](0009-precos-de-referencia-para-desperdicio.md) | Preços de referência para estimar o desperdício | Aceito |
| [0010](0010-provider-de-llm-com-saida-estruturada.md) | Provider de LLM com saída estruturada, sem tools e com validação no código | Aceito |
| [0011](0011-baseline-de-anomalias-mediana-e-mad.md) | Baseline própria de anomalias com mediana e MAD | Aceito |
| [0012](0012-notificacoes-por-resumo-neutro.md) | Notificações a partir de um resumo neutro, com escape por canal | Aceito |
| [0013](0013-mcp-server-somente-leitura.md) | MCP server somente leitura com orçamento por sessão | Aceito |
| [0014](0014-onboarding-local-e-doctor-so-leitura.md) | `init` que só grava arquivos e `doctor` que só lê | Aceito |
| [0015](0015-modo-claude-code-com-guard-que-so-restringe.md) | Modo Claude Code com um guard que só restringe | Aceito |
| [0016](0016-remediacao-deterministica-presa-ao-plano.md) | Remediação determinística, presa ao plano e revalidada no executor | Aceito |
| [0017](0017-aprovacao-pelo-slack-em-socket-mode.md) | Aprovação pelo Slack em Socket Mode, presa ao hash do botão | Aceito |
