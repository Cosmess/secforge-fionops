# Política de segurança

## Reportando uma vulnerabilidade

**Não abra issue pública** para vulnerabilidades. Use o relato privado do GitHub: aba **Security** do repositório, **Report a vulnerability**. Inclua versão ou commit, passos de reprodução com dados sintéticos (nunca de uma conta real), impacto esperado e, se possível, uma sugestão de correção.

O projeto é mantido por uma pessoa, então os prazos são de melhor esforço: a intenção é confirmar o recebimento em poucos dias e combinar a divulgação coordenada depois da correção. Não há programa de recompensas.

## Versões suportadas

Ainda não há releases. Enquanto o projeto estiver na fase inicial, apenas o branch `main` recebe correções.

## O que é relevante

- Qualquer caminho de escrita na AWS fora do executor, ou sem aprovação válida.
- Contorno da tag de proteção, das precondições dos playbooks, do `plan_hash` ou do TTL da aprovação.
- Aprovação por quem não está na lista de aprovadores.
- Prompt injection que faça o agente propor ou executar algo derivado de texto da AWS.
- Contorno do `finops-guard` no modo Claude Code.
- Vazamento de credenciais, tokens, IDs de conta ou dados de custo em logs, relatórios, notificações ou envios ao LLM.
- Números inventados pelo modelo que cheguem ao relatório final.
- Falhas na cadeia de suprimentos do repositório (workflows, dependências).

O [modelo de ameaças](docs/threat-model.md) lista os controles pretendidos e os riscos residuais conhecidos.

## Uso

Use apenas em contas AWS que você administra ou para as quais tem autorização. Ao testar a ferramenta, use dados sintéticos, stubs e contas de laboratório.
