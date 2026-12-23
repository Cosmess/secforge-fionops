# Modelo de ameaças

O que pode dar errado, o que impede e o que sobra. Revisar a cada fase que mexa em AWS, LLM, aprovação ou execução.

## Ativos

- Contas AWS do operador: recursos, dados e a própria fatura.
- Credenciais: profiles e SSO da AWS, `ExternalId` do executor, chave do LLM, tokens do Slack, webhook do Teams, SMTP.
- Dados de custo e inventário: nomes, tags, IDs de conta e valores (sensíveis para a empresa).
- Integridade das aprovações e da auditoria.

## Atores e fontes não confiáveis

- **Conteúdo da AWS**: nomes, tags, descrições e eventos do CloudTrail podem ser escritos por qualquer pessoa com acesso à conta, inclusive com texto feito para manipular o modelo.
- **O próprio LLM**: pode errar, alucinar ou seguir uma injeção.
- **Usuários do Slack** fora da lista de aprovadores.
- **Dependências e o próprio repositório**: cadeia de suprimentos.
- **Quem tem acesso à máquina** onde a ferramenta roda.

## Ameaças e controles

| # | Ameaça | Controles | Risco residual |
|---|---|---|---|
| T1 | Prompt injection por tag ou nome de recurso leva o modelo a propor apagar algo | Conteúdo da AWS entre delimitadores e tratado como dado; o modelo só devolve `ActionPlan` validado; `guards.py` exige playbook na allowlist e ARN no inventário; precondições; tag de proteção; aprovação humana | O humano aprovar um plano ruim; mitigado pelo texto do plano mostrar recurso, tags e economia calculada pelo código |
| T2 | O modelo inventa números no relatório | `analysis/` calcula tudo; reporter com placeholders; texto com dígito fora de placeholder é rejeitado (ADR-0004) | Interpretação errada em palavras, sem números |
| T3 | Escrita na AWS por caminho que não o executor | Role reader sem escrita; executor só em `remediation/executor.py`; MCP sem tools de escrita; `finops-guard` no modo Claude Code | Código novo que importe o executor fora do lugar; mitigado por testes de arquitetura (boto3 só nas camadas de I/O; MCP nunca alcança `approvals` nem `executor`, nem indiretamente) |
| T4 | Executor remove a tag de proteção e apaga o recurso | Política nega `CreateTags`/`DeleteTags` na chave de proteção e só permite gravar `finops:action`/`finops:source-volume` | Chave de proteção diferente entre config e IAM; `doctor` confere |
| T5 | Plano alterado depois da aprovação, ou recurso mudou | `plan_hash` SHA-256 do plano canônico; TTL; revalidação do recurso e das precondições antes de agir; aborta em divergência | Corrida entre revalidação e ação (segundos) |
| T6 | "Parar instância" vira terminate ou perda de dados | Precondições: sem ASG, EKS/ECS, spot, instance store, `DisableApiStop` | Gerenciadores não listados; a lista cresce com o uso |
| T7 | Apagar snapshot necessário | Bloqueio para AMI registrada, AWS Backup, DLM e snapshots compartilhados; idade mínima | Snapshot usado por processo externo não rastreável |
| T8 | Aprovação por quem não pode | Slack: `user_id` em allowlist também para recusar, recusa auditada e mostrada só a quem clicou, `plan_hash` no botão (plano trocado é recusado), plano expirado recusado, executor reconfere o aprovador, execução pelo Slack só com opt-in (ADR-0017); CLI: TTY e digitar o ID do recurso; Teams e e-mail não aprovam | Conta de Slack de aprovador comprometida aprova (e, com `execute_on_slack_approval`, executa) um plano pendente; os tokens do bot ficam no ambiente do listener |
| T9 | Custo descontrolado com Cost Explorer e CloudWatch | `aws/budget.py` com limites por execução; cache com TTL; contagem exibida | Agendamentos muito frequentes configurados pelo operador |
| T10 | Vazamento de segredos ou dados de conta | Segredos só por ambiente ou profile; nunca em logs; IDs de conta mascarados nos textos e em tudo que vai ao LLM (qualquer sequência de 12 dígitos); mensagens de erro do LLM sem chave nem prompt; `gitleaks` no pre-commit e no CI | Dados de custo, nomes de recurso e usuários do CloudTrail enviados ao LLM quando o operador liga `--explain` (mínimo necessário, mascarado) |
| T11 | Modelo no Claude Code contorna o MCP pela AWS CLI | `finops-guard` com allowlist de leitura, normalização de shell e "na dúvida, nega"; suíte de contorno | Técnicas de ofuscação não previstas; o IAM reader continua sendo a barreira final |
| T12 | Adulteração da auditoria | Hash encadeado detecta alteração acidental | Quem tem acesso à máquina recalcula a cadeia; export externo pós-v0.2.0 |
| T14 | Texto injetado nos dados da AWS faz o modelo escrever link, marcação ou instrução no relatório | Dados entre `<dados_aws>` como JSON com `<` e `>` escapados; texto do modelo recusado se tiver link, marcação, crase, colchetes, chaves, caracteres de controle ou dígitos fora de placeholders; evidência só por ID existente; tag sugerida só da configuração ou dos dados; Markdown escapado na renderização (ADR-0010) | Frase enganosa em palavras, sem link nem número; o relatório avisa que o texto é do LLM e deve ser conferido |
| T15 | Nome da AWS injeta menção, link ou HTML numa notificação, ou o envio vaza um segredo do canal | Resumo neutro com escape por canal: Slack escapa `&`, `<` e `>`; Teams neutraliza negrito, itálico, código e links Markdown; HTML do e-mail com autoescape; cards montados como dicionário e `json.dumps`; transporte só `https://`, sem redirecionamento, com erros sem URL nem token; SMTP sempre cifrado; falha isolada por canal (ADR-0012) | URL solta num nome pode virar link pelo próprio Slack ou Teams, visível como texto; quem lê o canal vê os nomes de recurso e serviço da conta |
| T16 | Cliente MCP (um LLM) chama tools em laço, recebe IDs de conta ou é induzido por nome da AWS a agir | Tools de leitura com `readOnlyHint`; com `remediation.enabled`, só `propose_remediation` (plano pendente) e `get_plan_status`, e `mcp_server/` nunca alcança `approvals` nem `executor` (ADR-0016); argumentos por esquema (enum, faixas, padrão sem quebra de linha); orçamento de chamadas pagas por sessão; IDs de conta mascarados no resultado; instruções do servidor dizem que nomes da AWS são dados (ADR-0013) | Nomes de recurso e serviço vão para o provedor do modelo do cliente; o cliente pode ignorar as instruções, mas não tem como escrever |
| T17 | Onboarding enfraquece a conta: assistente pede chave, cria role ou ativa opt-in; config legível por outros usuários; chave de proteção diferente entre a config e a role executor | `init` não pede segredo nem chama a AWS (teste de arquitetura) e só imprime os comandos de deploy; `finops.yaml` em diretório 0700 com permissão 0600 e sem sobrescrever sem `--force`; chave de proteção validada (sem prefixo `aws:`) e aplicada a todos os templates; `doctor` só lê, aponta access key de longa duração e compara a chave com a política da role executor; teste de consistência entre CloudFormation e JSON (ADR-0014) | Quem aplica o template ainda escolhe o `TrustedPrincipalArn`; um principal largo demais é decisão da pessoa. O Terraform não é testado na CI |
| T18 | No modo Claude Code, o modelo (ou texto da AWS que o induz) usa o terminal para alterar recursos, assumir a executor, ler credenciais ou aprovar um plano | `finops-guard` em `PreToolUse` (`Bash`, `Read`, `Grep`, `Glob` e tools `mcp__*` com comando ou código): allowlist de leitura na AWS CLI, negação de leituras que devolvem segredo, `assume-role`, SDK com verbo de escrita, IaC, arquivos de credencial, listagem do ambiente e `approve`/`execute --execute`; normalização de `bash -c`, `$(...)`, `eval`, `xargs`, envoltórios, caminho absoluto e opções globais; o que não dá para analisar é negado; nunca responde `allow`; suíte de 162 casos na CI e no instalador; agente só com tools de leitura do MCP (ADR-0015) | Script em arquivo que usa o SDK não é visível ao guard; a sessão deve rodar com a role reader. Em `~/.claude`, as regras valem para todos os projetos da máquina |
| T19 | Plano adulterado, reaproveitado ou executado por quem não decidiu: edição do JSON do plano, aprovação vencida, replay de um plano já executado, recurso trocado depois do plano, dry-run assumindo a executor sem aprovação, aprovação pedida por agente ou pipe | Plano só de achado do inventário recente com playbook ligado; `plan_hash` cobre `resource_id` e a impressão digital do recurso; o executor confere hash, TTL, aprovador, guard e estado atual antes de assumir a role; sem aprovação, o dry-run é só local; `approve` exige TTY e o ID do recurso digitado; plano de uso único; DryRun obrigatório com `DryRunOperation`; session policy só com as ações e os ARNs do plano; `ExternalId` fora do config; auditoria encadeada; `finops-guard` nega `approve` e `execute --execute` e pergunta antes de `execute` e `reject`; o MCP só cria plano pendente (ADR-0016) | Quem controla a máquina aprova pelo terminal; a janela de segundos entre revalidação e ação (T5); o snapshot criado antes de uma falha fica na conta |
| T13 | Dependência maliciosa ou vulnerável | Lockfile, versões fixas, `pip-audit`, Dependabot, actions fixadas por SHA | Comprometimento antes da divulgação |

## Fora do escopo

- Proteger contra um administrador da própria conta AWS.
- Proteger contra quem já controla a máquina que roda a ferramenta.
- Garantir que a fatura esteja correta: a fonte de verdade é a AWS.
