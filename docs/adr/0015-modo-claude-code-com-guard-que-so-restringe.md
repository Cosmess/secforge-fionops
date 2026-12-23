# ADR-0015: Modo Claude Code com um guard que só restringe

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

A F6b empacota o núcleo para o Claude Code ser o operador da investigação (SPEC §13.1), no formato do agente-bugbounty: agente, comandos, skill, MCP e um hook `PreToolUse`. No Claude Code o modelo tem um terminal. Mesmo sem nenhuma tool de escrita no MCP, ele pode rodar `aws ec2 terminate-instances`, um script com `boto3`, `terraform apply`, ler `~/.aws/credentials` ou chamar `secforge-finops approve`. O hook precisa barrar isso sem depender do pacote, para ser copiado para outros projetos, e sem atrapalhar outro guard já instalado (o `bb-guard`).

Formato conferido na documentação de hooks do Claude Code (code.claude.com/docs/en/hooks) em 2026-12-22: o hook recebe `tool_name` e `tool_input` no stdin e responde `hookSpecificOutput.permissionDecision` (`allow`, `deny`, `ask`, `defer`) com código 0. Sem saída, o fluxo normal de permissões segue. Com vários hooks no mesmo evento, eles rodam em paralelo e vale o mais restritivo (`deny` > `defer` > `ask` > `allow`).

## Decisão

- **O guard só restringe:** responde `deny` ou `ask`, nunca `allow`. Quando não tem objeção, fica em silêncio e o Claude Code segue com as permissões que a pessoa já configurou. Assim ele não aprova nada que outro guard ou o próprio Claude Code fosse perguntar, e convive com o `bb-guard`.
- **Allowlist para a AWS CLI:** passam só operações `describe-`, `get-`, `list-`, `lookup-`, `search-`, `wait`, `s3 ls` e `sts get-caller-identity`. O resto é negado. Leituras que devolvem credencial ou segredo (`sts get-session-token`, `secretsmanager get-secret-value`, `ecr get-login-password`, `ssm` com `--with-decryption`…) e qualquer `assume-role` também são negadas. `--cli-input-json/yaml` e `--generate-cli-skeleton` são negados sempre, porque escondem a operação.
- **Normalização antes de decidir:** tokens do shell com `shlex` (operadores separam comandos, quebra de linha também), conteúdo de `$(...)`, crases, `<(...)`, here-strings, `bash -c`, `eval`, `env -S`, `xargs`, `find -exec`, envoltórios (`sudo`, `timeout`, `nohup`, `command`, `exec`…) e executores (`uv run`, `uvx`, `pipx run`, `npx`, `python -m awscli`, `docker run amazon/aws-cli`), caminho absoluto, barra invertida, maiúsculas e opções globais em qualquer posição. Opção desconhecida antes da operação, `aws <x>` sem operação (possível alias), script montado pela saída de outro comando e comando que não dá para analisar viram `deny`.
- **Além da AWS CLI:** SDK com verbo que altera (`boto3`… `delete_*(`), IaC (`terraform apply|destroy`, `cdk deploy`, `pulumi up`, `sam deploy`…), `secforge-finops approve` e `execute --execute`, import direto da remediação, arquivos de credencial (`~/.aws/credentials`, caches de SSO e da CLI, `.env`) e listagem do ambiente (`env`, `printenv`, `export -p`, `$AWS_SECRET_ACCESS_KEY`…). O matcher cobre `Bash|Read|Grep|Glob`, para a leitura de credenciais não passar pelas outras tools.
- **`ask`:** Cost Explorer e `GetMetricData` pela CLI (são pagos; o MCP tem cache e orçamento), `--endpoint-url`, e `--profile`/`--region` fora de `~/.secforge-finops/guard.json`, que o instalador gera com `secforge-finops config guard`. Sem esse arquivo, todo `--profile`/`--region` explícito pergunta.
- **Log:** `deny` e `ask` vão para `~/.secforge-finops/guard.log` (JSONL, 0600), com o comando cortado e chaves, tokens e senhas redigidos. Falha do próprio guard vira `deny`.
- **Comandos como skills pessoais:** `/custos`, `/anomalia`, `/desperdicio` e `/plano` ficam em `claude/commands/` e o instalador grava cada um em `~/.claude/skills/<nome>/SKILL.md` com `disable-model-invocation: true`. A documentação diz que os comandos foram incorporados às skills; esse é o formato documentado para o escopo pessoal. O agente `finops-analyst` só tem as quatro tools do MCP.
- **Instalador idempotente** (`install-claude.sh`): backup `.bak-<data>` só do que muda, mescla em `settings.json` por Python (grupo próprio em `PreToolUse`, sem tocar nos outros; arquivo inválido não é sobrescrito), registra o MCP só se `claude mcp get secforge-finops` falhar (código 1 observado no Claude Code 2.1.326 para servidor ausente; a documentação não fixa o código), roda a suíte no fim e tem `--uninstall`. `--claude-dir <projeto>/.claude` limita tudo a um diretório.

## Alternativas consideradas

- Responder `allow` para leituras da AWS: menos perguntas, mas o guard passaria a aprovar comandos que o Claude Code ou outro guard perguntariam.
- Denylist de verbos (`delete-`, `stop-`…): curta e fácil de contornar com uma operação nova ou rara; a allowlist falha fechada.
- Analisar com o parser do Bash de verdade (`bashlex` ou similar): mais preciso, mas traz dependência ao hook que deveria ser só stdlib e copiável.

## Consequências

Instalado em `~/.claude`, o guard vale para todos os projetos do Claude Code na máquina: `terraform apply`, `cdk deploy`, `cat .env` ou uma escrita pela AWS CLI ficam bloqueados em qualquer repositório. O instalador avisa, e `--claude-dir` restringe a um diretório. O guard é uma camada a mais, não a fronteira: um script em arquivo que importa `boto3` e altera recursos não é visível para ele. A fronteira continua sendo a IAM: o terminal do Claude Code usa a credencial de quem o abriu, então a sessão deve rodar com o profile da role reader (`AWS_PROFILE`), que não escreve; a executor só vem com plano aprovado.

## Atualização (0.2.1)

O teste do operador mostrou que tools de MCP e de plugin que executam shell (por exemplo, um plugin com uma tool `execute`) ficavam fora do matcher `Bash|Read|Grep|Glob`. O matcher passa a ser `Bash|Read|Grep|Glob|mcp__.*`. Numa tool `mcp__*`, todo campo com cara de comando (`command`, `commands`, `cmd`, `script`, `shell`, `bash`) recebe a mesma análise do Bash; campos de código (`code`, `source`, `program`, `snippet`) em linguagem que não é shell passam pelas regras do texto bruto (credenciais, segredos, SDK com verbo que altera) e pela detecção de chamadas da AWS CLI montadas como lista de argumentos (`['aws', 'ec2', 'delete-volume']`). Um nome de campo que o guard não conhece continua invisível: o guard segue sendo uma camada a mais, não a fronteira.

Gravar um arquivo pelo Bash (heredoc, `echo >`) com texto que cita comandos de escrita ou o caminho das credenciais continua negado de propósito: o guard não distingue com segurança texto gravado de texto executado, e na dúvida nega.

