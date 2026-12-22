# ADR-0005: Duas identidades IAM e session policy por plano aprovado

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

Quase tudo o que o produto faz é leitura. A remediação precisa de poucas ações de escrita (snapshot, apagar volume, liberar EIP, parar instância, apagar snapshot), e um erro nelas causa dano real. Uma única identidade com leitura e escrita deixaria o MCP server, o LLM e os collectors a um bug de distância de uma mudança na conta.

## Decisão

- `secforge-finops-reader`: somente leitura. Usada por collectors, analysis, agentes, MCP server e modo Claude Code.
- `secforge-finops-executor`: assumida só em `remediation/executor.py`, só depois de uma aprovação válida, com `ExternalId`, duração mínima (900 s) e **session policy** que limita a sessão à ação e ao ARN exatos do plano aprovado.
- A política do executor nega as ações destrutivas em recursos com a tag de proteção e nega `CreateTags`/`DeleteTags` sobre a própria tag de proteção, porque `CreateTags` sobrescreve valores existentes. A única tag que o executor grava é `finops:action` (e `finops:source-volume` no snapshot prévio).
- Em multi-conta, cada conta-membro tem as duas roles com o mesmo nome, criadas por StackSet pelo operador.

## Alternativas consideradas

- Uma role com tudo e controle só no código: o código é a única barreira; um bug ou injeção vira escrita.
- Só session policy, sem role separada: reduz a sessão, mas a identidade base ainda teria escrita disponível para qualquer módulo.

## Consequências

O operador cria duas roles (o `init` gera os templates e imprime os comandos; nada é criado sozinho). A chave da tag de proteção precisa ser a mesma na config e na política IAM; o `doctor` confere a divergência.
