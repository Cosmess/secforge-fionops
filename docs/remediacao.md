# Remediação

Como corrigir o desperdício que o `waste` encontra, com aprovação humana. A decisão é sempre sua: a ferramenta propõe, você aprova no terminal, e só então uma identidade separada e restrita age na conta. Regras completas na [SPEC §5](SPEC.md#5-regras-invioláveis-segurança); decisões no [ADR-0016](adr/0016-remediacao-deterministica-presa-ao-plano.md).

## Playbooks

| Playbook | Achado | O que faz | Reversível? | Ligado por padrão |
|---|---|---|---|---|
| `ebs_snapshot_and_delete` | Volume EBS solto | Snapshot (com as tags `finops:action` e `finops:source-volume`), espera ficar completo e apaga o volume | Sim, pelo snapshot (o ID do volume muda) | Sim |
| `eip_release` | Elastic IP sem associação | Libera o endereço | Não: o mesmo IP pode não voltar | Sim |
| `ec2_stop` | Instância ociosa | `stop`, nunca `terminate` | Sim, basta iniciar; os volumes EBS seguem cobrados | Sim |
| `snapshot_delete` | Snapshot antigo | Apaga o snapshot | Não, salvo regra da Lixeira (Recycle Bin) | Não |

Toda ação primeiro marca o recurso com `finops:action=<plan-id>`. Nada fora dessa lista vira plano: NAT, load balancer, rightsizing e Savings Plans são só recomendação.

## Antes de ligar

1. Crie a role executor nas contas onde vai remediar. No template `member-account-roles.yaml` (gerado pelo `init` em `~/.secforge-finops/iam/`), use `CreateExecutor=true` e um `ExecutorExternalId` longo e aleatório. No Terraform, `create_executor = true`.
2. Exporte o mesmo valor no ambiente de quem roda a CLI:

   ```bash
   export SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID='o-mesmo-valor-do-template'
   ```

   O nome da variável vem de `aws.executor_external_id_env`. Nunca coloque o valor no `finops.yaml`.
3. Ligue na configuração:

   ```yaml
   remediation:
     enabled: true
     enabled_playbooks: [ebs_snapshot_and_delete, eip_release, ec2_stop]
     protected_tag_key: finops:protected   # igual à chave da role executor
     approval_ttl_hours: 24
     snapshot_timeout_minutes: 30
     findings_max_age_hours: 24
   ```

4. Rode `secforge-finops doctor`: ele confere se a chave de proteção da config é a mesma da política da role executor.

Para proteger um recurso para sempre, marque-o com `finops:protected=true` (ou a chave configurada). Ele nunca vira plano, e a role executor não consegue tirar nem trocar essa tag.

## Fluxo

```bash
secforge-finops waste                       # varre e salva o inventário (só leitura)
secforge-finops plan                        # planos pendentes para os achados com playbook
secforge-finops plan --finding <id>         # ou só os achados escolhidos
secforge-finops plans                       # lista pendentes e aprovados; `plans <plan-id>` detalha
secforge-finops execute <plan-id>           # sem aprovação: relê o recurso e mostra os passos
secforge-finops approve <plan-id>           # interativo: digite o ID do recurso
secforge-finops execute <plan-id>           # aprovado: DryRun de cada chamada na AWS, nada muda
secforge-finops execute <plan-id> --execute # agora sim
secforge-finops reject <plan-id> --reason "..."   # recusa, ou revoga uma aprovação
secforge-finops audit verify                # confere a corrente de hashes da auditoria
```

- **`plan`** só aceita achados acionáveis do último `waste` com até `findings_max_age_hours`. Relê cada recurso com a role reader; tag de proteção, recurso gerenciado (ASG, EKS, ECS…), spot, instance store, AMI, Backup, PTR e as outras precondições impedem o plano e aparecem na saída. Se já existe plano aberto para o achado e o recurso não mudou, ele é reaproveitado; se mudou (tags ou atributos), o plano antigo, mesmo aprovado, vira `substituído` (evento `plan_superseded` na auditoria) e sai um plano novo para aprovar. Sai com 1 se nenhum plano saiu e com 4 se só parte saiu.
- **`approve`** exige um terminal de verdade: não funciona por pipe, agendador ou agente. A aprovação fica presa ao `plan_hash` (o plano inteiro, inclusive a impressão digital do recurso) e expira em `approval_ttl_hours`.
- **`execute`** confere de novo, antes de assumir a role executor: remediação e playbook ligados, plano coerente com o achado, aprovação válida e recurso igual ao do plano (existe, sem bloqueio e com as mesmas tags e atributos). Qualquer divergência aborta e vai para a auditoria. Aprovado, assume a role executor por 900 s com uma session policy que só libera as ações do playbook no ARN do plano, e cada chamada passa por `DryRun=True`. Com `--execute`, roda os passos em ordem. Um plano executado ou com falha não roda de novo.
- No `ebs_snapshot_and_delete`, se o snapshot não completar em `snapshot_timeout_minutes`, o volume não é apagado e o plano fica `falhou`. O snapshot criado continua lá, marcado.

## Pelo Slack

Aprovação pelos botões Aprovar/Recusar, em Socket Mode: sem URL pública, mas com o processo `secforge-finops slack-listen` rodando ([ADR-0017](adr/0017-aprovacao-pelo-slack-em-socket-mode.md)).

1. Crie o app pelo manifest [`docs/slack/app-manifest.yaml`](slack/app-manifest.yaml) (escopo `chat:write`, interatividade e Socket Mode ligados). Instale no workspace e gere o token de app com o escopo `connections:write`.
2. Exporte os tokens e convide o bot para o canal:

   ```bash
   export SLACK_BOT_TOKEN='xoxb-...'   # notifications.slack.bot_token_env
   export SLACK_APP_TOKEN='xapp-...'   # notifications.slack.app_token_env
   ```

3. Na config: `notifications.slack.enabled: true`, o canal e os IDs de quem aprova em `approvers.slack_user_ids` (no Slack: perfil > ⋮ > Copiar ID do membro, `U…`).
4. Suba o listener num host que fica ligado (VM pequena, container, systemd):

   ```bash
   secforge-finops slack-listen
   ```

5. Mande os planos: `secforge-finops plan --notify`, ou deixe o `run --weekly` gerar e enviar os novos (`remediation.plan_on_weekly`).

Cada clique é conferido: quem clicou precisa estar na allowlist (também para recusar); o botão leva o `plan_hash` da mensagem e é recusado se o plano mudou; plano expirado ou já decidido é recusado. Toda recusa vai para a auditoria e aparece só para quem clicou. A aprovação vale como a da CLI.

Por padrão o Slack **só aprova**; a execução continua no terminal (`execute <plan-id>` e `--execute`). Com `remediation.execute_on_slack_approval: true`, o listener executa logo após a aprovação, com todas as revalidações; o processo então precisa das credenciais e do `SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID`.

Se o listener estiver parado, os botões não respondem e o plano expira pelo prazo; a mensagem sempre traz o comando da CLI.

## Pelo Claude

Com `remediation.enabled`, o MCP ganha `propose_remediation(finding_id)` e `get_plan_status(plan_id)`. O `/plano <id>` do modo Claude Code usa as duas: cria o plano pendente e mostra o comando `secforge-finops approve <plan-id>` para você rodar no seu terminal. Não há tool de aprovar nem de executar, e o `finops-guard` nega `approve` e `execute --execute` no terminal do Claude (pergunta antes de `execute` em dry-run e de `reject`).

## Estado e auditoria

- Planos: `~/.secforge-finops/plans/<plan-id>.json` (0600). Editar um plano aprovado muda o `plan_hash` e o executor aborta.
- Inventário: `~/.secforge-finops/findings/latest.json`.
- Auditoria: `~/.secforge-finops/audit/audit.jsonl`, uma linha por evento (`plan_created`, `plan_blocked`, `approval_denied`, `rejection_denied`, `plan_approved`, `plan_rejected`, `execution_dry_run`, `execution_abortado`, `execution_executado`, `execution_falhou`), cada uma com o hash da anterior. `secforge-finops audit show --plan <id>` filtra. O hash encadeado detecta adulteração acidental, não protege contra quem controla a máquina.

## Problemas comuns

| Mensagem | O que fazer |
|---|---|
| `remediação desligada` | `remediation.enabled: true` na config |
| `nenhum inventário salvo` / `mais de 24 h` | Rode `secforge-finops waste` |
| `defina SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID` | Exporte o ExternalId usado no template |
| `não foi possível assumir …secforge-finops-executor (AccessDenied)` | A role não existe na conta, a trust policy não inclui a sua identidade ou o ExternalId difere |
| `dry-run de … recusado (UnauthorizedOperation)` | A política da role executor não libera a ação, ou o recurso tem a tag de proteção |
| `o recurso mudou desde o plano` | Tags ou estado mudaram: rode `waste` e `plan` de novo; o plano antigo vira `substituído` e o novo precisa de aprovação |
| `a aprovação expirou` | Gere outro plano e aprove de novo |
| `approvers.slack_user_ids está vazio` | Preencha com os IDs `U…` de quem aprova |
| `precisa começar com xoxb-` / `xapp-` | Bot token em `SLACK_BOT_TOKEN`, token de app em `SLACK_APP_TOKEN` (não troque) |
| Botão responde "você não está em approvers.slack_user_ids" | Peça para incluir o seu ID na config e reinicie o `slack-listen` |
| Botão sem resposta no Slack | O `slack-listen` não está rodando; aprove pela CLI |
