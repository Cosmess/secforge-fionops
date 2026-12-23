# ADR-0012: Notificações a partir de um resumo neutro, com escape por canal

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

A F4 entrega console, e-mail, Microsoft Teams e Slack (só mensagem), e o `run --daily | --weekly` para agendar (SPEC §11). As mensagens misturam texto nosso com nomes vindos da AWS (serviços, recursos, tags), que são dado não confiável (T1, T14), e cada canal tem a própria marcação: mrkdwn no Slack, Markdown parcial nas Adaptive Cards, HTML no e-mail. Os segredos de cada canal (bot token, URL assinada do webhook, senha SMTP) não podem vazar em log nem em mensagem de erro (T10). A falha de um canal não pode derrubar os outros.

## Decisão

- **Resumo neutro.** `notifiers/digest.py` monta um `Digest` (títulos, fatos, itens, notas) em texto simples, de uma linha, sem caracteres de controle nem de direção, com números já formatados por `analysis/formatting.py`. Os montadores são puros.
- **Escape na borda.** Cada canal escapa o texto para a própria marcação: Slack escapa `&`, `<` e `>` (impede menções como `<!channel>` e links `<url|texto>`); Teams põe barra invertida nos marcadores de negrito, itálico, código e `[texto](url)`; o HTML do e-mail sai de template `jinja2` com autoescape; o texto puro do e-mail e o console não têm marcação.
- **Estruturas como dicionário.** Block Kit e Adaptive Card são montados em Python e serializados com `json.dumps`. Templates de texto ficam só para o e-mail, onde o autoescape cuida do HTML. Isso difere da SPEC §4, que previa um `teams_card.json` em template: um template de JSON abriria caminho para um nome da AWS fechar uma string e injetar campos.
- **Transporte pela biblioteca padrão.** Slack (`chat.postMessage`) e Teams (webhook do Workflows) usam `urllib.request` em `notifiers/http.py`: só `https://`, certificado verificado, sem seguir redirecionamento, resposta limitada a 64 KiB e erros sem a URL. Não entram `slack_sdk` nem `httpx` para um POST por execução; o `slack_bolt` chega na F8 com o Socket Mode.
- **E-mail só por SMTP cifrado.** `starttls` exige o STARTTLS (servidor sem ele é erro, nunca envio aberto) e `ssl` abre TLS direto; os dois verificam o certificado. Amazon SES entra pela interface SMTP dele, com credenciais SMTP próprias. O modo `ses` pela API foi retirado da configuração: exigiria boto3 nos notifiers e `ses:SendEmail` no perfil de leitura, que deve continuar sem escrita (ADR-0005).
- **Isolamento.** `deliver` envia canal por canal; `NotifyError` vira mensagem segura e qualquer outra exceção vira só o nome do tipo. Canal habilitado sem a variável de ambiente fica indisponível sem impedir os outros. Qualquer falha de canal deixa a saída em 4.
- **Execução agendada.** `run --daily` cobre o custo do mês até ontem e as anomalias; `run --weekly`, os últimos 7 dias, as anomalias e a varredura de desperdício, que gasta métricas pagas do CloudWatch. Cada parte é isolada; com a chave do LLM, as anomalias são explicadas e o `reporter` escreve um resumo da execução inteira com placeholders (ADR-0004), dividindo um único orçamento de tokens.
- Regra de arquitetura: `urllib` e `smtplib` só em `notifiers/http.py` e `notifiers/email.py`.

## Alternativas consideradas

- Templates `jinja2` para todos os canais: um só mecanismo, mas JSON e mrkdwn não têm autoescape seguro.
- `slack_sdk` e `httpx`: retry e limite de taxa prontos, mais dependências; o volume é de uma mensagem por execução. `httpx` também ficaria fora da regra que o restringe ao provider do LLM.
- SES pela API: sem credencial SMTP à parte, mas com permissão de envio no perfil de leitura.

## Consequências

Um nome de recurso malicioso aparece como texto literal em todos os canais (testado com snapshot). Sem retry automático: uma falha de canal aparece no log e na saída 4, e o próximo agendamento tenta de novo. URL solta num nome da AWS ainda pode virar link pelo próprio Slack ou Teams; o texto é visível, nunca um link escondido atrás de outra palavra. O botão "Ver detalhes" da SPEC §11 fica para quando houver relatório hospedado; a mensagem diz como gerar o relatório completo.
