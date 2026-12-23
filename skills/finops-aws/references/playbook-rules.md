# Remediação: playbooks, precondições e proteção

A remediação só existe por playbooks de uma lista fechada, sempre com aprovação humana. Você explica; quem decide e aprova é o operador, no terminal dele.

## Playbooks da v1

| Playbook | Ação | Reversível? |
|---|---|---|
| `ebs_snapshot_and_delete` | Snapshot do volume solto e depois exclusão | Sim, pelo snapshot |
| `eip_release` | Libera Elastic IP sem associação | Não garante o mesmo IP de volta |
| `ec2_stop` | Para (nunca termina) instância ociosa | Sim, basta iniciar |

Não existe playbook para comprar Savings Plans ou Reserved Instances, redimensionar, terminar instância nem apagar snapshot avulso fora dessas regras. Recomendações desse tipo são só informativas.

## Quando um achado não pode virar plano

Os achados chegam com "bloqueado: …" quando:

- o recurso tem a tag de proteção (`finops:protected=true`, ou a chave configurada);
- a instância é de Auto Scaling Group, EKS, ECS, Elastic Beanstalk, EMR ou Batch, é spot, tem instance store ou `DisableApiStop`;
- o snapshot está por trás de uma AMI, é do AWS Backup ou do Data Lifecycle Manager, ou está compartilhado;
- o Elastic IP está associado, é de NAT Gateway ou tem PTR (DNS reverso).

Não sugira contornar um bloqueio (por exemplo, tirar a tag de proteção).

## Como a aprovação funciona

1. Um plano pendente é gerado a partir do achado (Bloco B da ferramenta).
2. Uma pessoa aprova pela CLI, digitando o ID do recurso, ou pelo Slack, se estiver na lista de aprovadores.
3. A execução refaz as checagens, roda primeiro em dry-run e marca o recurso com `finops:action`.

Você não aprova, não executa e não mostra comandos que mudem a conta.
