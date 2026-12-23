# Agendamento

O relatório diário roda sem ninguém olhando: `secforge-finops run --daily` (custo do mês até ontem e anomalias) e, se quiser, `run --weekly` (últimos 7 dias, anomalias e desperdício). O `secforge-finops init` imprime as linhas abaixo já com o caminho do executável e da configuração; aqui fica o porquê de cada detalhe.

## Antes de agendar

1. Rode `secforge-finops doctor` e resolva as falhas.
2. Rode `secforge-finops run --daily` uma vez à mão e confira os canais.
3. A credencial precisa funcionar sem você: um profile SSO expira (em geral em 8 a 12 horas) e exige `aws sso login` no navegador. Numa máquina que roda sozinha, prefira uma role da instância (EC2, ECS) ou um profile com `credential_process`/`role_arn` que não dependa de login interativo.
4. Segredos (`SLACK_BOT_TOKEN`, `TEAMS_WEBHOOK_URL`, `SMTP_*`, `ANTHROPIC_API_KEY`) precisam estar no ambiente do agendador, que não lê o seu `~/.zshrc`. Use um arquivo de ambiente com permissão 0600.

## Códigos de saída

| Código | Significa | Tratar como |
|---|---|---|
| 0 | Sem alertas | Sucesso |
| 3 | Anomalia ou achado acima dos mínimos | Sucesso (a notificação já saiu) |
| 4 | Alguma parte ou canal falhou | Sucesso parcial: veja o log |
| 1 | Nenhuma parte rodou (ex.: sem credenciais) | Falha |
| 2 | Uso incorreto | Falha |

## cron (Linux e macOS)

```cron
0 9 * * * /home/voce/.local/bin/secforge-finops run --daily --config /home/voce/.secforge-finops/finops.yaml >> /home/voce/.secforge-finops/run.log 2>&1
```

O cron roda com `PATH` mínimo: use o caminho absoluto do executável (`which secforge-finops`). Para os segredos, carregue um arquivo antes: `set -a; . ~/.secforge-finops/env; set +a; secforge-finops run --daily ...`.

## systemd timer (Linux)

`~/.config/systemd/user/secforge-finops.service`:

```ini
[Unit]
Description=SecForge FinOps - execução diária
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
EnvironmentFile=%h/.secforge-finops/env
ExecStart=%h/.local/bin/secforge-finops run --daily --config %h/.secforge-finops/finops.yaml
# Códigos 3 (alerta) e 4 (parcial) não são falha do serviço.
SuccessExitStatus=3 4
```

`~/.config/systemd/user/secforge-finops.timer`:

```ini
[Unit]
Description=SecForge FinOps - agenda diária

[Timer]
OnCalendar=*-*-* 09:00:00
Persistent=true
RandomizedDelaySec=10m

[Install]
WantedBy=timers.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now secforge-finops.timer
systemctl --user list-timers secforge-finops.timer
journalctl --user -u secforge-finops.service      # logs
loginctl enable-linger "$USER"                    # roda mesmo sem sessão aberta
```

`Persistent=true` executa no boot se a máquina estava desligada no horário. `SuccessExitStatus=3 4` evita que um dia com alerta apareça como serviço falho. O `init` gera o service sem `EnvironmentFile`; acrescente se usar canais ou LLM.

## Agendador de Tarefas (Windows)

```powershell
schtasks /Create /TN "SecForge FinOps diario" /SC DAILY /ST 09:00 /TR "\"C:\Users\voce\.local\bin\secforge-finops.exe\" run --daily --config \"C:\Users\voce\.secforge-finops\finops.yaml\""
```

As variáveis de ambiente vêm do usuário (`setx SLACK_BOT_TOKEN ...` ou Configurações > Variáveis de ambiente). O Agendador mostra o código de saída em "Último resultado": 3 e 4 não são falha.

## Fuso e horário

O horário da agenda é o local da máquina. O relatório usa `report.timezone` só para exibir datas; os períodos são sempre dias fechados em UTC (até ontem, UTC). Às 9h em `America/Sao_Paulo` (12h UTC), o dia anterior já está fechado.

## Custo

Cada `run --daily` faz poucas chamadas pagas à Cost Explorer (a contagem sai no log) e respeita `aws.ce_max_calls_per_run`. O cache evita repetir chamadas de dias fechados. Não agende de hora em hora: a AWS atualiza os dados da Cost Explorer pelo menos uma vez a cada 24 horas.
