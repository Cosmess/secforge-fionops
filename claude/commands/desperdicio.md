---
description: Lista desperdício na AWS (volumes soltos, snapshots antigos, IPs sem uso, instâncias ociosas, NAT e load balancers parados) priorizado por economia, pelo MCP secforge-finops.
argument-hint: "[economia-mínima-em-USD]"
disable-model-invocation: true
allowed-tools: mcp__secforge-finops__list_waste
---

Liste o desperdício da conta com a tool `list_waste` do MCP `secforge-finops`.

Argumentos: `$ARGUMENTS`

- Um número é a economia mínima por achado em USD por mês (`min_savings_usd`); sem ele, use o padrão da configuração.

Responda em português:

1. O total estimado e quantos achados ficaram abaixo do mínimo, como vieram.
2. Os achados em ordem de economia: tipo, recurso, conta e região, economia estimada e se é acionável ou só informativo, com os bloqueios (tag de proteção, recurso gerenciado por ASG/EKS/ECS, spot, snapshot de AMI ou Backup).
3. Avisos de opt-in ausente (Compute Optimizer, Cost Optimization Hub): diga o que ficou de fora e recomende `secforge-finops doctor`.

Não faça contas e não sugira comandos que apaguem, parem ou liberem recursos. Para remediar, use `/plano <id-do-achado>`.
