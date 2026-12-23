# Publicação no PyPI

O pacote `secforge-finops` é publicado pelo workflow [`.github/workflows/release.yml`](../.github/workflows/release.yml) com *Trusted Publishing* (OIDC): o PyPI confia no GitHub Actions deste repositório e nenhum token ou senha fica guardado.

## Fluxo

1. Uma PR `chore(release): prepara a vX.Y.Z` sobe a versão em `pyproject.toml` (e `uv.lock`) e fecha a seção do CHANGELOG.
2. Depois do merge, a tag `vX.Y.Z` no commit da `main` dispara o workflow (ou `gh workflow run release.yml -f tag=vX.Y.Z` para uma tag que já existe).
3. **Build e testes:** confere que a tag é igual à versão do `pyproject.toml`, roda a suíte, gera wheel e sdist e passa o `twine check --strict`.
4. **TestPyPI:** publica em test.pypi.org (ambiente `testpypi`).
5. **PyPI:** espera a aprovação manual do ambiente `pypi` no GitHub (Actions > a execução > *Review deployments*) e publica.

Uma versão publicada não pode ser substituída: um erro vira versão nova; a antiga pode ser marcada como *yanked* no PyPI.

## Configuração (uma vez, pelo dono das contas)

Em pypi.org e em test.pypi.org: *Your projects* > *Publishing* > *Add a new pending publisher*, com:

| Campo | Valor |
|---|---|
| PyPI Project Name | `secforge-finops` |
| Owner | `Cosmess` |
| Repository name | `secforge-fionops` |
| Workflow name | `release.yml` |
| Environment name | `pypi` (no TestPyPI: `testpypi`) |

No GitHub, os ambientes `testpypi` e `pypi` aceitam só a branch `main` e tags `v*`; o `pypi` exige revisão do dono do repositório.
