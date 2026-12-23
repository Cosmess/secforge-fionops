# ADR-0017: Aprovação pelo Slack em Socket Mode, presa ao hash do botão

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

A F8 completa o Bloco B: aprovar planos pelos botões do Slack (SPEC §0, §5 regra 6 e §11). Os botões só funcionam com um processo ouvindo; sem URL pública, o caminho é o Socket Mode. Faltava decidir qual biblioteca usar, o que um clique pode fazer, como recusar sem atrapalhar os outros aprovadores e se o Slack também executa.

## Decisão

- **`slack_bolt` 1.31.2 e `slack_sdk` 3.53.0 (MIT)**, com o cliente de Socket Mode embutido do `slack_sdk` (só biblioteca padrão). Versões e licenças conferidas no PyPI em 2026-12-22. Os dois só podem ser importados em `notifiers/slack_listener.py` (teste de arquitetura). O envio das mensagens continua pelo `notifiers/http.py` (`chat.postMessage`), como na F4.
- **Mensagem do plano**: recurso, conta e região, ação, passos, reversibilidade, prazo, botão Aprovar (com diálogo de confirmação) e Recusar, e sempre o comando `secforge-finops approve <plan-id>`, porque os botões param quando o listener cai. Todo texto da AWS passa pelo escape do Slack. Sai com `plan --notify` e no `run --weekly`, que agora gera planos pendentes (`remediation.plan_on_weekly`) e manda só os novos.
- **O botão leva `<plan-id>|<plan_hash>`.** O clique é recusado se o plano em disco tiver outro hash: a pessoa aprova exatamente o que viu.
- **Regras do clique** (`remediation/slack_approval.py`, sem rede): `user_id` em `approvers.slack_user_ids`, também para recusar; valor do botão no formato exato; plano existente, pendente e no prazo. Toda recusa vai para a auditoria (`approval_denied` ou `rejection_denied`, com o usuário e o motivo), inclusive plano expirado. A aprovação é a mesma da CLI (`slack:<user_id>`, canal `slack`, presa ao hash e com TTL), e o executor confere de novo o aprovador contra a allowlist.
- **Recusa só para quem clicou.** Clique negado responde em mensagem efêmera e mantém os botões para os aprovadores; decisão tomada substitui a mensagem, sem botões.
- **Executar pelo Slack é opt-in.** A SPEC fala em "executa só após aprovação válida". O padrão (`remediation.execute_on_slack_approval: false`) só aprova, e a execução fica no terminal (`execute --execute`). Com `true`, o `slack-listen` roda o executor logo depois da aprovação, com todas as revalidações da F7 (e o processo precisa de credenciais e do `ExternalId`). O módulo de decisão não alcança o executor: ele chega injetado pela CLI (teste de arquitetura).
- **`slack-listen` falha cedo**: remediação desligada, allowlist vazia, token ausente ou com prefixo errado (`xoxb-`, `xapp-`) e bot token recusado pelo `auth.test` viram mensagem acionável e saída 1, sem repetir a resposta da API.
- **Testes sem rede.** O `conftest` passou a bloquear `socket.connect` (fora socket Unix) em todos os testes, e desliga o IMDS do botocore. O Bolt é testado com um `WebClient` falso e `Respond` substituído.

## Alternativas consideradas

- Endpoint HTTP com assinatura do Slack: exige URL pública e TLS; o Socket Mode não.
- Implementar o Socket Mode à mão: protocolo de WebSocket, reconexão e ack em 3 s; a biblioteca oficial cobre isso sem dependência extra.
- Pedir no Slack que se digite o ID do recurso, como na CLI: possível com modal, mas a SPEC pede botões e o diálogo de confirmação com o recurso já mostra o que está sendo aprovado; o hash no botão impede aprovar outra coisa.
- Executar sempre depois da aprovação no Slack: tira o terminal do caminho, mas transforma uma conta do Slack comprometida em escrita na AWS. Ficou opt-in.

## Consequências

- Duas dependências novas no runtime, auditadas pelo `pip-audit` da CI.
- Quem tem o bot token e o app token consegue subir um listener; eles ficam só no ambiente.
- Com o listener desligado, os botões não respondem (o Slack mostra erro) e o plano expira pelo TTL; a CLI continua funcionando.
- `run --weekly` passa a ler o estado dos recursos acionáveis (role reader) para gerar os planos.
