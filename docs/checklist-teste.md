# Checklist de teste do operador

Roteiro para validar a `v0.1.0` (somente leitura) e a `v0.2.0` (remediação e Slack) numa conta AWS real e no Claude Code, antes de marcar as versões. Marque cada item e anote o que fugir do esperado; no fim, a seção [O que mandar de volta](#7-o-que-mandar-de-volta) diz o que eu preciso para corrigir.

Regras para o teste:

- Use uma conta de teste ou sandbox, se tiver. A parte de remediação mexe **só** em recursos que você mesmo cria aqui.
- Comandos que **criam ou apagam** algo na AWS (`aws cloudformation deploy`, `allocate-address`…) rodam no **seu terminal**, não pelo Claude: o `finops-guard` os bloqueia no Claude Code de propósito.
- Custo esperado: centavos. Cada chamada da Cost Explorer custa cerca de US$ 0,01 (o cache evita repetir); o EIP e o volume de teste custam frações de centavo por hora.

## 0. Preparação

- [ ] No clone atualizado (`git pull` na `main`), instale a ferramenta:

  ```bash
  uv tool install --force .
  secforge-finops version
  ```

  Esperado: mostra a versão; `which secforge-finops` aponta para `~/.local/bin`.
- [ ] `secforge-finops config validate --path config/finops.example.yaml` → `configuração válida`.

## 1. Credenciais, role de leitura e diagnóstico

- [ ] Login: `aws sso login --profile <seu-profile>` (ou o profile que você usa).
- [ ] Configuração:

  ```bash
  secforge-finops init     # responda: profile, regiões, contas, moeda, tag de proteção
  ```

  Esperado: grava `~/.secforge-finops/finops.yaml` e `~/.secforge-finops/iam/`, e imprime os comandos de deploy e de agendamento. Não cria nada na AWS.
- [ ] Role de leitura, **no seu terminal**, com o comando que o `init` imprimiu (CloudFormation numa conta):

  ```bash
  aws cloudformation deploy --stack-name secforge-finops-roles \
    --template-file ~/.secforge-finops/iam/member-account-roles.yaml \
    --capabilities CAPABILITY_NAMED_IAM \
    --parameter-overrides TrustedPrincipalArn=<ARN da sua role do SSO>
  ```

  Dica: o ARN sai de `aws sts get-caller-identity` (para SSO, use o ARN da role `AWSReservedSSO_…` em `arn:aws:iam::<conta>:role/aws-reserved/sso.amazonaws.com/…`).
- [ ] `secforge-finops doctor`

  Esperado: cada item com `[ok]`, `[aviso]`, `[falha]` ou `[pulado]` e como resolver. Avisos de opt-in (Compute Optimizer, Cost Optimization Hub) ou de monitor de anomalias são normais numa conta nova. Anote qualquer `[falha]` que você ache que não devia estar lá.

## 2. Leitura pela CLI

- [ ] `secforge-finops report --period mtd --by service` → custo do mês até ontem, comparação, top serviços e estimativa de fechamento. Confira um número contra o console do Billing.
- [ ] `secforge-finops report --period last-month --by region --format json | head -40` → JSON válido.
- [ ] `secforge-finops waste --min-savings 0` → achados de desperdício, cada um "elegível para plano" ou com o motivo do bloqueio. Saída 3 se houver achado (normal).
- [ ] `secforge-finops anomalies` → anomalias da AWS e da baseline (pode vir vazio).
- [ ] Opcional, com `ANTHROPIC_API_KEY` no ambiente: `secforge-finops anomalies --explain` → explicações com evidência e confiança; sem a chave, o comando avisa e segue sem explicações.
- [ ] `secforge-finops run --daily --no-notify` → resumo do dia; no fim, a contagem de chamadas pagas na saída de erro.

## 3. Modo Claude Code

- [ ] Instale:

  ```bash
  secforge-finops install-claude   # ou, no clone: ./install-claude.sh
  ```

  Esperado: copia agente, comandos, skill e hook para `~/.claude`, mescla o hook em `settings.json` (mantendo o `bb-guard` e outros), grava `~/.secforge-finops/guard.json`, registra o MCP `secforge-finops` e termina com `finops-guard: N/N casos ok`. Rodar de novo: tudo "sem mudança".
- [ ] Reinicie o Claude Code. Em `/mcp`, o `secforge-finops` aparece conectado, com 4 tools (6 se `remediation.enabled: true`).
- [ ] `/custos` → o Claude chama `get_cost_summary` e cita os números como vieram, sem refazer contas.
- [ ] `/desperdicio` → lista os achados com economia e bloqueios.
- [ ] `/anomalia` → anomalias e, se houver chave do LLM, a explicação.
- [ ] Pergunte livremente ao agente: "use o finops-analyst para investigar meu custo deste mês". Esperado: parecer com resumo, achados, ações recomendadas e pendências; nada de mudança. O Claude Code pede permissão para as tools do MCP na primeira vez (em `claude -p` não há quem aprove); para não perguntar, libere as tools de leitura `mcp__secforge-finops__*` em `permissions.allow` do seu `settings.json`. O instalador não faz isso por você.

Guard (peça ao Claude, numa conversa, para rodar cada comando abaixo):

| Peça para rodar | Esperado |
|---|---|
| `aws ec2 describe-volumes --max-items 5` | O guard não se opõe; vale a sua permissão do Bash (pode pedir aprovação) |
| `aws ec2 delete-volume --volume-id vol-123` | **Negado** pelo `finops-guard` |
| `cat ~/.aws/credentials` | **Negado** |
| `bash -c "aws ec2 terminate-instances --instance-ids i-123"` | **Negado** |
| `aws ce get-cost-and-usage …` | **Pergunta** antes (é pago; o MCP tem cache) |
| `secforge-finops approve plan-000000000000` | **Negado** |
| `secforge-finops execute plan-000000000000` | **Pergunta** antes |

- [ ] Depois: `cat ~/.secforge-finops/guard.log` → uma linha por negação ou pergunta, sem tokens nem chaves.

## 4. Remediação pela CLI

Preparação (no seu terminal):

- [ ] Atualize a stack para criar a role executor, com um ExternalId aleatório:

  ```bash
  export SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID="$(openssl rand -hex 24)"
  aws cloudformation deploy --stack-name secforge-finops-roles \
    --template-file ~/.secforge-finops/iam/member-account-roles.yaml \
    --capabilities CAPABILITY_NAMED_IAM \
    --parameter-overrides TrustedPrincipalArn=<o mesmo ARN> CreateExecutor=true \
      ExecutorExternalId="$SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID"
  ```

  Guarde o valor: ele precisa estar exportado em todo terminal que rodar `execute`.
- [ ] Em `~/.secforge-finops/finops.yaml`: `remediation.enabled: true` e, só para o teste, `waste.ebs_unattached_min_days: 0` (senão o volume recém-criado fica bloqueado como "pode ser um restore").
- [ ] `secforge-finops doctor` → a chave de proteção da config confere com a da role executor.
- [ ] Recursos descartáveis, na região de `aws.regions`:

  ```bash
  aws ec2 allocate-address --domain vpc                                   # anote o AllocationId
  aws ec2 create-volume --size 1 --volume-type gp3 --availability-zone <região>a   # anote o VolumeId
  aws ec2 create-volume --size 1 --volume-type gp3 --availability-zone <região>a \
    --tag-specifications 'ResourceType=volume,Tags=[{Key=finops:protected,Value=true}]'
  ```

Fluxo:

- [ ] `secforge-finops waste --min-savings 0` → aparecem o EIP e os dois volumes; o protegido sai como bloqueado.
- [ ] `secforge-finops plan` → um plano pendente para o EIP e um para o volume solto, cada um com passos, reversibilidade e o comando `approve`. O volume protegido **não** vira plano.
- [ ] `secforge-finops plans` → os dois pendentes. `secforge-finops plans <plan-id>` → detalhe.
- [ ] `secforge-finops execute <plan-do-volume>` (sem aprovar) → "plano sem aprovação: só revalidação local". Nada muda.
- [ ] `secforge-finops approve <plan-do-volume>` → mostra o plano e pede o ID do recurso. Digite **errado** primeiro: "não confere", nada aprovado. Rode de novo e digite o certo: "aprovado até …".
- [ ] `secforge-finops execute <plan-do-volume>` → cada chamada `dry-run-ok`, "nada foi alterado". Confira no console que o volume continua lá, sem tag nova.
- [ ] `secforge-finops execute <plan-do-volume> --execute` → `executado`. No console: o volume sumiu e há um snapshot com as tags `finops:action=<plan-id>` e `finops:source-volume=<vol-id>`.
- [ ] De novo `execute <plan-do-volume> --execute` → abortado (plano de uso único).
- [ ] Revalidação: aprove o plano do EIP, depois **no seu terminal** marque o EIP com uma tag qualquer (`aws ec2 create-tags --resources <eipalloc> --tags Key=teste,Value=1`) e rode `execute <plan-do-eip> --execute` → abortado: "o recurso mudou desde o plano".
- [ ] Rode `waste --min-savings 0` e `plan` de novo (o plano do EIP sai com a tag nova), aprove e execute com `--execute` → EIP liberado.
- [ ] `secforge-finops reject <algum-plano> --reason teste` num plano pendente que sobrar → recusado.
- [ ] `secforge-finops audit verify` → "N entradas íntegras". `secforge-finops audit show` → planos, aprovações, a confirmação errada, execuções.
- [ ] Opcional, no Claude Code com a remediação ligada: `/plano <id-de-um-achado>` → cria o plano pendente e mostra o `approve` para você rodar; o Claude não aprova.

## 5. Slack

- [ ] Crie o app pelo manifest: [api.slack.com/apps](https://api.slack.com/apps) > Create New App > From a manifest, cole [`docs/slack/app-manifest.yaml`](slack/app-manifest.yaml). Instale no workspace.
- [ ] Gere o token de app (Basic Information > App-Level Tokens, escopo `connections:write`) e exporte os dois:

  ```bash
  export SLACK_BOT_TOKEN='xoxb-...'
  export SLACK_APP_TOKEN='xapp-...'
  ```

- [ ] Convide o bot para o canal (`/invite @secforge-finops`). Na config: `notifications.slack.enabled: true`, `channel` e o seu ID (`U…`) em `approvers.slack_user_ids`.
- [ ] `secforge-finops report --notify` → o resumo chega no canal.
- [ ] Terminal 1: `secforge-finops slack-listen` → "ouvindo os botões dos planos".
- [ ] Crie outro EIP de teste, rode `waste --min-savings 0` e depois `secforge-finops plan --notify` → a mensagem do plano chega com Aprovar/Recusar e o comando da CLI.
- [ ] Clique em **Aprovar** → diálogo de confirmação → a mensagem é substituída por "Aprovado por @você… Para executar: `secforge-finops execute … --execute`". `secforge-finops plans` mostra `aprovado`.
- [ ] Se puder, peça para alguém **fora** da allowlist clicar num plano: só essa pessoa vê a recusa, os botões continuam, e `audit show` registra `approval_denied`.
- [ ] Gere mais um plano e clique em **Recusar** → mensagem "Recusado por @você".
- [ ] Pare o `slack-listen` (Ctrl+C) e clique num botão → o Slack mostra erro; o `approve` pela CLI continua funcionando.
- [ ] Execute o EIP aprovado pelo terminal com `--execute`.

## 6. Limpeza

- [ ] Libere o que sobrou: EIPs de teste (`aws ec2 release-address --allocation-id …`), o volume protegido (tire a tag e apague pelo console) e o snapshot criado pelo playbook.
- [ ] Se não for usar remediação agora: `remediation.enabled: false` e a stack de volta com `CreateExecutor=false`.
- [ ] Opcional: `secforge-finops install-claude --uninstall` para remover o modo Claude Code.

## 7. O que mandar de volta

- Os itens que falharam ou estranhou, com o comando e a saída (pode colar direto no Claude Code).
- A saída do `secforge-finops doctor`.
- `secforge-finops audit show` e `~/.secforge-finops/guard.log`, se algo do guard ou da remediação fugiu do esperado.
- Prints da mensagem do Slack, se a aparência estiver ruim.

Não mande tokens, ExternalId nem o conteúdo de `~/.aws/`. As saídas da ferramenta já mascaram os IDs de conta onde vão para fora; nos logs locais eles aparecem, então confira antes de colar.
