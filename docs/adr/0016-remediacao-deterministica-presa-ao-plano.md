# ADR-0016: Remediação determinística, presa ao plano e revalidada no executor

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

A F7 abre o Bloco B: a primeira escrita na AWS. A SPEC §5 fixa as regras (duas identidades, allowlist de playbooks, precondições, aprovação presa ao `plan_hash`, dry-run sempre, auditoria encadeada) e a §12 pede `propose_remediation` e `get_plan_status` no MCP, que até aqui não podia importar nada de `remediation/` (ADR-0013). Faltava decidir de onde vem o plano, o que o executor confere, como a aprovação acontece na CLI e o que muda na regra do MCP.

## Decisão

- **Plano determinístico, sem LLM.** O planner gera o `ActionPlan` a partir de um achado do inventário salvo pelo `waste` (também `run --weekly` e a tool `list_waste`) em `~/.secforge-finops/findings/latest.json`, com idade máxima `remediation.findings_max_age_hours` (24 h). O tipo do achado define o playbook (`PLAYBOOK_FOR_KIND`); a ordem é pela economia estimada. O agente `optimizer` da SPEC §11 fica para depois: ele só reordenaria e explicaria, e não pode escolher recurso nem ação.
- **Playbooks puros e declarativos.** Cada um tem precondições sobre o estado lido pela role reader (`collectors/resource_state.py`), passos como dados (operação do cliente EC2 e parâmetros), as ações IAM e os ARNs que a session policy libera, e uma impressão digital (SHA-256 das tags e de atributos escolhidos). O plano guarda `resource_id` e a impressão digital em `params`, então ambos entram no `plan_hash`. `snapshot_delete` existe, mas fica fora de `enabled_playbooks` por padrão.
- **Aprovação na CLI.** `approve` exige terminal (`stdin` TTY) e o ID do recurso digitado; o aprovador é `cli:<usuário do sistema>`. A aprovação vale por `approval_ttl_hours` e fica presa ao `plan_hash`. `reject` recusa um plano pendente ou revoga um aprovado. Planos ficam em `~/.secforge-finops/plans/<id>.json` (0600), com ID `plan-<12 hex>` validado antes de virar caminho.
- **Executor revalida tudo e falha fechado.** Antes da role executor: `remediation.enabled`, playbook ligado, guard do plano contra o achado de origem, aprovação válida (mesmo hash, dentro do TTL, aprovador da allowlist do canal), recurso existente, sem bloqueio e com a mesma impressão digital. Depois assume `secforge-finops-executor` na conta do plano com `ExternalId` (variável `aws.executor_external_id_env`), 900 s e session policy só com as ações do playbook nos ARNs do plano. Toda chamada passa por `DryRun=True` e precisa responder `DryRunOperation`; qualquer outra resposta aborta. Sem `--execute`, para aí. Com `--execute`, roda os passos em ordem; o plano termina `executado` ou `falhou` e não roda de novo.
- **Dry-run sem aprovação é local.** `execute <id>` de um plano pendente só relê o recurso com a reader e mostra os passos. Assumir a role executor, mesmo para `DryRun`, exige aprovação.
- **Snapshot antes de apagar.** O `ebs_snapshot_and_delete` cria o snapshot com as tags `finops:action` e `finops:source-volume` na própria criação e espera `snapshot_completed` com a role reader até `snapshot_timeout_minutes`. Se não completar, o volume não é apagado e o plano fica `falhou`.
- **Auditoria.** `~/.secforge-finops/audit/audit.jsonl`, uma linha por evento (plano criado ou bloqueado, aprovação negada, aprovado, recusado, cada execução), com `seq`, `prev` e `hash` (SHA-256 do JSON canônico da linha), escrita com `flock` em POSIX. `audit verify` refaz a corrente.
- **MCP com exceção estreita (muda o ADR-0013).** Com `remediation.enabled`, o servidor registra `propose_remediation` (grava um plano pendente em disco; `readOnlyHint=false`, `destructiveHint=false`, `idempotentHint=true`) e `get_plan_status`. `mcp_server/` pode importar só `remediation.planner`, `remediation.store` e `remediation.describe`, e um teste confere que nada que ele alcança, nem indiretamente, chega a `approvals` ou `executor`. Aprovar e executar continuam fora do MCP.
- **Guard do modo Claude Code.** `approve` e `execute --execute` seguem negados; `execute` sem `--execute` e `reject` passam a perguntar, porque o dry-run de um plano aprovado assume a role executor e recusar é decisão do operador.

## Alternativas consideradas

- Plano escrito pelo LLM (o `optimizer` da SPEC): o código teria de conferir tudo de qualquer forma, e o planner determinístico já cobre os quatro playbooks.
- Aprovação com senha ou segundo fator na CLI: mais forte, mas pede segredo novo para guardar; o TTY com o ID digitado atende a SPEC §5, regra 6, e o executor ainda exige a role com `ExternalId`.
- Waiter do snapshot com a role executor: obrigaria `ec2:DescribeSnapshots` na session policy; a reader já tem essa leitura.
- Revalidar só o `plan_hash`: o recurso pode mudar sem mudar o plano (tag nova, volume anexado); a impressão digital e as precondições pegam isso.

## Consequências

- O `plan` depende de um `waste` recente; a mensagem de erro diz o que rodar.
- Entre a revalidação e a chamada sobra uma janela de segundos (T5). A tag de proteção também é negada pela política IAM da role executor (`DenyProtected`).
- O JSON do plano pode ser editado por quem tem acesso à máquina; qualquer edição muda o `plan_hash` e o executor aborta.
- `run --weekly` ainda não gera planos pendentes sozinho; entra com os botões do Slack na F8.
- Contas ou ambientes marcados como `protected` (SPEC §5, regra 7) ainda não têm campo na configuração; hoje a proteção é pela tag.
