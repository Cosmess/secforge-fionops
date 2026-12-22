# ADR-0010: Provider de LLM com saída estruturada, sem tools e com validação no código

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

A F3 traz os primeiros agentes (`analyst` e `reporter`). A SPEC §10 exige saída JSON validada com uma nova tentativa, e a ADR-0004 proíbe o modelo de escrever números. O texto que o modelo lê inclui conteúdo da AWS (nomes, usuários e recursos do CloudTrail), que pode trazer injeção de prompt (T1 do modelo de ameaças).

## Decisão

- Interface `LLMProvider` em `agents/llm.py`, com um método `generate_json(system, prompt, schema, max_tokens)`. A implementação usa o SDK oficial `anthropic` 2.x (Apache-2.0) e é o único módulo que o importa (teste de arquitetura).
- Saída por saída estruturada (`output_config.format` com JSON Schema), validada de novo com pydantic e pelas regras de cada agente. Uma resposta inválida volta ao modelo com o motivo; a segunda falha deixa o relatório sem aquele texto.
- Sem tools: o modelo não chama nada, não vê credenciais e só recebe dados já calculados e mascarados (IDs de conta como `****1234`).
- O `analyst` também escreve com placeholders (`{{impact}}`, `{{c1.label}}`, `{{e1.name}}`), não só o `reporter`. Nomes como "S3" e "t3.large" têm dígitos; com placeholders, a regra "nenhum dígito fora de placeholder" vale para os dois agentes sem exceção.
- Além dos dígitos, o texto do modelo não pode ter link, marcação, crase, colchetes ou chaves fora de placeholders, nem caracteres de controle. A evidência só pode citar IDs que existem no input, e a tag sugerida precisa vir da configuração ou dos dados.
- Conteúdo da AWS vai entre delimitadores (`<dados_aws>`), como JSON com `<` e `>` escapados, para que nenhum texto injetado feche o bloco. O prompt manda tratar esse conteúdo como dado.
- Modelo padrão `claude-opus-5-5` com `effort: medium`, configuráveis em `llm.model` (ou a variável de `llm.model_env`) e `llm.effort`. O pedido inclui o fallback do servidor (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`) para recusas por política; em modelo sem suporte, a requisição roda só no modelo pedido.
- A chave vem só da variável em `llm.api_key_env`. Sem ela, não há provider e os comandos seguem sem explicações. O orçamento `llm.max_input_tokens_per_run` é conferido antes de cada chamada, por estimativa, e atualizado com o uso real.
- Prompts versionados em `agents/prompts/*.md`; a versão vai junto com cada explicação.

## Alternativas consideradas

- Tool use para obter JSON: a saída estruturada resolve sem dar ao modelo a ideia de que pode agir.
- Conferir números do texto contra o input: frágil (ADR-0004).
- Framework de agentes: descartado na ADR-0003.

## Consequências

Testes nunca chamam a API: os agentes usam um provider falso, e o provider real é testado com um transporte HTTP falso que confere o corpo enviado (formato estruturado, fallback, sem tools). A validação dupla (servidor e pydantic) custa uma nova chamada quando o modelo erra a regra dos placeholders. Trocar de fornecedor exige só outra implementação de `LLMProvider`.
