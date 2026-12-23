# ADR-0014: `init` que só grava arquivos e `doctor` que só lê

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

A F6 cuida da primeira hora de uso (SPEC §16): credenciais, roles IAM nas contas, opt-ins, monitors, tags de custo, canais e agendamento. Cada passo tem um jeito "prático" que fere uma regra: o assistente pedir a access key, criar a role por conta própria, ativar o Compute Optimizer, criar um monitor de anomalias. A chave da tag de proteção também precisa ser a mesma na configuração e na política da role executor; se divergirem, a proteção some sem aviso (T6).

## Decisão

- **Templates IAM no pacote** (`secforge_finops/iam/`): `reader-policy.json`, `executor-policy.json`, as trust policies, `member-account-roles.yaml` (CloudFormation, serve também como StackSet) e um módulo Terraform que lê os mesmos JSON. Assim `uv tool install` traz os templates, e um teste confere que o CloudFormation tem exatamente as políticas dos JSON. A role executor só nasce com `CreateExecutor=true` e exige `ExternalId`.
- **`init` grava só arquivos locais:** `finops.yaml` (diretório 0700, arquivo 0600, recusa sobrescrever sem `--force`, validado antes de gravar), os templates com a chave de proteção escolhida e as linhas de agendamento (cron, systemd timer com `SuccessExitStatus=3 4`, Agendador do Windows). Imprime os comandos de deploy e não os executa. Nunca pergunta chave nem segredo: credencial vem do profile (SSO de preferência) ou do ambiente. `onboarding.py` não importa nada de `aws/`, `collectors/` ou `remediation/` (teste de arquitetura).
- **`doctor` só lê:** sondas em `collectors/diagnostics.py`, cada uma vira um `Check` (`ok`, `aviso`, `falha`, `pulado`) com o caminho para resolver. Sem credencial, para na primeira sonda. Acesso negado mostra a permissão que falta; opt-in e monitor ausentes viram aviso com o caminho no console, sem ativar nem criar nada. A chave de proteção é lida da política inline da role executor (`iam:GetRolePolicy`, a única permissão nova da reader, restrita a essa role) e comparada com a config.
- **Custo do `doctor`:** até três chamadas pagas à Cost Explorer (`GetCostAndUsage` de um dia, `GetAnomalyMonitors`, `GetTags`), pelo mesmo orçamento e cache da CLI. As sondas de inventário pedem uma página pequena de cada API.
- **Skill `finops-aws`** em `skills/`, para copiar em `~/.claude/skills/`: usa só as tools do MCP server, explica formato de relatório e regras de playbook, e um teste garante que ela não cita tool inexistente.

## Alternativas consideradas

- `init` que roda `aws cloudformation deploy`: um passo a menos, mas a ferramenta passaria a criar IAM com a credencial da pessoa, e a SPEC proíbe.
- Templates só no repositório (`config/iam/`): quem instala pelo `uv tool` ficaria sem eles.
- `doctor` com `iam:SimulatePrincipalPolicy`: diz o que a política permite, não o que a conta faz de fato (SCP, permission boundary); a sonda real é mais honesta e quase sempre gratuita.

## Consequências

A instalação mínima fica em `uv tool install` → `init` → `doctor` → `report`, sem nenhuma ação automática na conta. A reader ganha leitura da política da executor, uma informação pouco sensível e útil para detectar divergência da tag. O Terraform não é testado pela CI (sem binário no ambiente); o CloudFormation passa pelo `cfn-lint` e por testes de consistência.
