---
description: Gera um plano de remediação pendente para um achado de desperdício e mostra o comando de aprovação; nunca aprova nem executa.
argument-hint: "<id-do-achado>"
disable-model-invocation: true
allowed-tools: mcp__secforge-finops__list_waste, mcp__secforge-finops__propose_remediation, mcp__secforge-finops__get_plan_status
---

Prepare a remediação do achado `$ARGUMENTS` para o operador decidir.

1. Se nenhum id veio, peça o id de um achado de `/desperdicio` e pare.
2. Chame `list_waste` e encontre o achado pelo `id` em `data`. Se não existir, diga isso e liste os ids acionáveis. (`list_waste` também atualiza o inventário de onde os planos saem.)
3. Mostre: recurso, conta e região, ação recomendada, economia estimada e os bloqueios. Se o achado for só informativo ou tiver bloqueio, explique por que não há remediação automática e pare.
4. Chame `propose_remediation` com o id. Ela relê o recurso e cria um plano **pendente**, sem alterar a conta. Se a tool não existir, a remediação está desligada (`remediation.enabled`): diga isso e pare.
5. Mostre o plano como veio (`markdown`): ação, passos, reversibilidade (snapshot antes de apagar um volume, `stop` e nunca `terminate`), prazo e `plan_id`. Se vier `problems`, mostre os motivos.
6. Termine com o comando que **o operador** roda no terminal dele: `approve_command` (por exemplo, `secforge-finops approve plan-…`). Depois disso, ele mesmo roda `secforge-finops execute <plan-id>` (dry-run) e, se estiver ok, com `--execute`.

Você nunca aprova nem executa: não rode esses comandos, e o hook `finops-guard` os bloqueia. Use `get_plan_status` só para informar o status quando o operador perguntar.

Não sugira comandos da AWS CLI, SDK ou IaC que alterem o recurso.
