# ADR-0009: Preços de referência para estimar o desperdício

- **Estado:** Aceito
- **Data:** 2026-12-22

## Contexto

Os scanners da F2 encontram recursos parados (volume solto, snapshot antigo, IP sem associação, NAT e load balancer sem tráfego) e precisam dizer quanto cada um custa por mês, para ordenar a lista e aplicar `waste.min_savings_usd`. A Cost Explorer não dá custo por recurso sem habilitar dados de recurso (opt-in pago, que a SPEC §5 proíbe ativar). A AWS Price List API resolveria, mas é volumosa, exige filtros por produto e região e acrescenta chamadas e cache só para isso.

## Decisão

A estimativa usa uma tabela de preços de referência em `analysis/prices.py` (USD, `us-east-1`): GB-mês por tipo de volume EBS e de snapshot, hora de IPv4 público, hora de NAT Gateway e hora de cada tipo de load balancer, com 730 horas por mês. A tabela **não foi conferida contra a Price List API** e pode divergir por região, por mudança de preço ou por contrato. Por isso:

- Todo valor pode ser sobrescrito em `waste.prices` (chaves validadas contra a tabela, valores não negativos, em `Decimal`).
- O relatório fala em economia **estimada**, e os detalhes do achado registram a origem do preço.
- Quando a AWS dá a própria estimativa (Compute Optimizer, Cost Optimization Hub), ela prevalece para o achado que só existe ali; para um recurso que o scanner também achou, fica a estimativa do scanner, e a da AWS só é emprestada se o scanner não tiver uma.
- EC2 ocioso não recebe estimativa: o preço depende do tipo, da plataforma e do modelo de compra, e um valor errado seria pior que nenhum.

## Alternativas consideradas

- Price List API (`pricing:GetProducts`): precisão por região, ao custo de mais chamadas, cache e permissões. Fica como evolução se a divergência incomodar, com um ADR que substitua este.
- Cost Explorer com granularidade por recurso: exige opt-in pago da conta; descartada pela SPEC §5.
- Sem estimativa: a lista perde a ordem por impacto e o filtro de mínimo deixa de existir.

## Consequências

A varredura não gasta nenhuma chamada a mais para estimar. Em regiões mais caras que `us-east-1` a economia aparece subestimada, e o operador pode corrigir em `waste.prices`. A tabela precisa ser revista quando a AWS mudar preços; a docstring de `analysis/prices.py` diz isso.
