# Remediação: playbooks, precondições e proteção

A remediação só existe por playbooks de uma lista fechada, sempre com aprovação humana. Você explica; quem decide e aprova é o operador, no terminal dele.

## Playbooks da v1

| Playbook | Ação | Reversível? |
|---|---|---|
| `ebs_snapshot_and_delete` | Snapshot do volume solto e depois exclusão | Sim, pelo snapshot |
| `eip_release` | Libera Elastic IP sem associação | Não garante o mesmo IP de volta |
| `ec2_stop` | Para (nunca termina) instância ociosa | Sim, basta iniciar |
| `snapshot_delete` | Apaga snapshot antigo (desligado por padrão) | Não, salvo regra da Lixeira |

Não existe playbook para comprar Savings Plans ou Reserved Instances, redimensionar ou terminar instância. Recomendações desse tipo são só informativas.

## Quando um achado não pode virar plano

Os achados chegam com "bloqueado: …" quando:

- o recurso tem a tag de proteção (`finops:protected=true`, ou a chave configurada);
- a instância é de Auto Scaling Group, EKS, ECS, Elastic Beanstalk, EMR ou Batch, é spot, tem instance store ou `DisableApiStop`;
- o snapshot está por trás de uma AMI, é do AWS Backup ou do Data Lifecycle Manager, ou está compartilhado;
- o Elastic IP está associado, é de NAT Gateway ou tem PTR (DNS reverso).

Não sugira contornar um bloqueio (por exemplo, tirar a tag de proteção).

## Como a aprovação funciona

1. Um plano pendente é gerado a partir do achado: `secforge-finops plan` no terminal ou, com a remediação ligada, a tool `propose_remediation`. O plano relê o recurso e recusa o que tiver bloqueio.
2. Uma pessoa aprova no terminal dela com `secforge-finops approve <plan-id>`, digitando o ID do recurso. A aprovação fica presa ao plano e expira.
3. `secforge-finops execute <plan-id>` refaz as checagens e roda em dry-run; só com `--execute` a mudança acontece, e o recurso fica marcado com `finops:action`.

Você pode propor o plano quando o operador pedir e mostrar o comando de aprovação. Não aprova, não executa e não mostra comandos que mudem a conta.
