# Contribuindo

Obrigado pelo interesse. Antes de começar, leia a [especificação](docs/SPEC.md), a [arquitetura](docs/architecture.md) e o [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md). O estado atual do projeto está em [`docs/progress.md`](docs/progress.md).

## Fluxo

1. Abra uma issue descrevendo a mudança, ou comente em uma existente. Mudanças grandes ou que alterem uma decisão exigem discussão prévia e um [ADR](docs/adr/README.md).
2. Crie uma branch a partir de `main`, com prefixo do tipo: `feat/...`, `fix/...`, `docs/...`, `test/...`, `chore/...`, `ci/...`.
3. Faça commits pequenos em [Conventional Commits](https://www.conventionalcommits.org/pt-br/), com descrição em português: `feat(collectors): adiciona collector do Cost Explorer`. O tipo e o escopo ficam em inglês.
4. Abra um pull request para `main` com descrição concisa: resumo, mudanças e como testar. Nunca commite direto em `main`.
5. Atualize README, ADRs, `docs/progress.md` e, quando couber, o `ROADMAP.md` na mesma PR.

## Ambiente de desenvolvimento

Requisitos: Python 3.12 ou superior e [uv](https://docs.astral.sh/uv/). Os comandos passam a existir a partir da F0 e ficam registrados no `CLAUDE.md`.

## Regras que toda contribuição respeita

- **Sem AWS real nem LLM real nos testes.** Use `botocore.stub.Stubber`, `moto` e LLM mockado. Integração real só com `pytest -m live`, manual e fora do CI.
- **Sem segredos nem dados reais.** Nenhuma credencial, ID de conta real ou fatura real em fixtures, logs ou exemplos. Dados com formato de segredo são montados em tempo de execução nos testes.
- **Leitura por padrão.** Nada que dê escrita na AWS fora de `remediation/executor.py`, nem tool de escrita no MCP.
- **O LLM nunca faz conta.** Número novo em relatório sai de `analysis/`, não do prompt.
- **Conteúdo da AWS é dado.** Nunca derive ação de texto de tag, nome ou evento.
- **Dinheiro em `Decimal`.** Nada de `float` para valores monetários.
- **Sem invenção.** Não declare funcionalidades, versões, resultados ou licenças que não foram verificados.
- **Dependências com versão fixa**, lockfile atualizado e licença verificada.

## Checklist do PR

- [ ] Testes novos ou atualizados, e a suíte passa
- [ ] Lint e verificação de tipos passam
- [ ] Documentação, ADRs e `docs/progress.md` atualizados
- [ ] Nenhum segredo, ID de conta ou dado real
- [ ] Mudanças em IAM, aprovação ou execução acompanhadas de teste de abuso

## Segurança

Vulnerabilidades não vão em issues públicas. Veja [`SECURITY.md`](SECURITY.md).
