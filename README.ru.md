# SecForge FinOps

[Português](README.md) · [English](README.en.md) · [中文](README.zh-CN.md) · **Русский**

**Разберитесь в счёте AWS, найдите лишние расходы и устраните их с одобрения человека.**

FinOps-агент для AWS с открытым исходным кодом (Apache-2.0), работающий локально (local-first), из семейства SecForge. Он формирует отчёты о затратах, обнаруживает и объясняет аномалии, находит неиспользуемые ресурсы и предлагает исправления, которые выполняются только после одобрения человеком.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE) [![PyPI](https://img.shields.io/pypi/v/secforge-finops.svg)](https://pypi.org/project/secforge-finops/)

> **Статус:** `v0.2.1`: функции только для чтения (затраты, лишние расходы, аномалии, уведомления, MCP, skill, `init`, `doctor` и режим Claude Code), а также исправление через CLI с одобрением через Slack. Протестирован на реальном аккаунте AWS по [чек-листу оператора](docs/checklist-teste.md), найденные проблемы исправлены в этой версии; одобрение через Slack покрыто только автоматическими тестами. Изменения — в [CHANGELOG](CHANGELOG.md); состояние с доказательствами — в [`docs/progress.md`](docs/progress.md).

## Что он делает

| Вам нужно | Как |
|---|---|
| Узнать, сколько потрачено и куда уходят деньги | `secforge-finops report`: затраты по сервисам, аккаунтам, регионам и тегам; сравнение месяц к месяцу и неделя к неделе; прогноз на конец месяца |
| Понять причину всплеска расходов | `secforge-finops anomalies --explain`: аномалии из Cost Anomaly Detection и собственной базовой линии, с объяснением через основные источники затрат и события CloudTrail |
| Найти деньги, которые простаивают | `secforge-finops waste`: неподключённые тома, старые снапшоты, неиспользуемые IP, простаивающие инстансы, неактивные NAT и балансировщики нагрузки, рекомендации Compute Optimizer и Cost Optimization Hub |
| Получать всё это, не запрашивая | `secforge-finops run --daily` по расписанию, с отправкой в Slack, Microsoft Teams и по электронной почте |
| Спросить Claude о счёте | MCP server, skill `finops-aws` или режим Claude Code, с реальными данными и без права на запись |
| Устранить лишние расходы | Планы с dry-run, одобрение через CLI или Slack и выполнение под отдельной, ограниченной учётной записью |

## Как это устроено

Детерминированное ядро с несколькими точками входа. Ежедневный отчёт не зависит от открытой сессии чата.

| Точка входа | Для чего | Может изменять AWS? |
|---|---|---|
| CLI | Интерактивная работа и расследование | Только `approve` + `execute --execute` |
| Запуск по расписанию | Отчёты и оповещения без участия человека | Нет |
| Бот Slack | Кнопки «Одобрить» и «Отклонить» | Только после действительного одобрения |
| MCP server | Разговор с Claude о затратах | Нет |
| Режим Claude Code | Расследование в диалоге, с хуком `finops-guard` | Нет |

## Принципы

- **LLM никогда не считает.** Каждое число вычисляется кодом с `Decimal`; текст модели содержит плейсхолдеры, которые заполняет код ([ADR-0004](docs/adr/0004-llm-nunca-faz-conta.md)). Без ключа LLM всё работает, только без объяснений.
- **По умолчанию только чтение.** Две IAM-идентичности: одна только для чтения — почти для всего, и другая, ограниченная ресурсом одобренного плана, — только для выполнения ([ADR-0005](docs/adr/0005-duas-identidades-iam-e-session-policy.md)).
- **Человек в контуре.** Модель предлагает, человек одобряет, детерминированный код выполняет. Одобрение привязано к хешу плана, имеет срок действия и допускается только от утверждающих из списка.
- **Сначала обратимость.** Снапшот перед удалением тома, `stop` и никогда `terminate`, всегда dry-run.
- **Содержимое из AWS — это данные.** Имена, теги и события могут содержать prompt injection и обрабатываются как данные.
- **Ваш аккаунт — ваши правила.** Ничего не создаёт monitors, budgets или покупки Savings Plans и не включает opt-in.
- **Затраты самого инструмента под контролем.** Платные вызовы Cost Explorer и CloudWatch ограничены на один запуск и кешируются.

## Установка и диагностика

```bash
uv tool install secforge-finops   # или, в клоне: uv tool install .
secforge-finops init      # мастер: profile, регионы, аккаунты, валюта, тег защиты
secforge-finops doctor    # проверяет учётные данные, регионы, opt-in, monitors, разрешения и каналы
secforge-finops report
```

- **`init`** записывает `~/.secforge-finops/finops.yaml` (права 0600; без `--force` отказывается перезаписывать) и IAM-шаблоны в `~/.secforge-finops/iam/` с выбранным ключом тега защиты. Затем выводит команды для создания роли чтения (CloudFormation для одного аккаунта, StackSet для нескольких или Terraform) и строки для расписания. Не запрашивает ни ключей, ни секретов и ничего не создаёт в AWS: команды запускаете вы. Без вопросов: `secforge-finops init --yes --region us-east-1 --region sa-east-1 --currency BRL`.
- **Учётные данные:** предпочтительно IAM Identity Center (`aws configure sso`) или assume-role через profile. Долгоживущий access key работает, но `doctor` выдаст предупреждение.
- **Роли:** `secforge-finops-reader` (только чтение, используется всем) и `secforge-finops-executor` (только для исправления, создаётся с `CreateExecutor=true` и `ExternalId`; см. [docs/remediacao.md](docs/remediacao.md)). Шаблон `member-account-roles.yaml` подходит для одного аккаунта и как StackSet; модуль в `iam/terraform/` читает те же JSON.
- **`doctor`** только читает. Для каждого пункта показывает `[ok]` (в порядке), `[aviso]` (предупреждение), `[falha]` (сбой) или `[pulado]` (пропущено) и способ решения: включён ли Cost Explorer, monitor Cost Anomaly Detection, opt-in Compute Optimizer и Cost Optimization Hub, теги распределения затрат, разрешения на инвентаризацию, роль reader в каждом аккаунте из `aws.accounts`, совпадение ключа защиты в конфигурации и в роли executor, а также переменные каналов и LLM. Не включает opt-in и не создаёт monitor ([ADR-0014](docs/adr/0014-onboarding-local-e-doctor-so-leitura.md)). Делает не более трёх платных вызовов Cost Explorer, с кешем. Завершается с кодом 1 при наличии сбоя; `--format json` — для автоматизации.
- **Organizations:** запускайте из management-аккаунта или из аккаунта с делегированным доступом к Billing, чтобы видеть все аккаунты.

## Отчёт о затратах

```bash
git clone https://github.com/Cosmess/secforge-fionops.git && cd secforge-fionops
uv sync --locked
uv run secforge-finops init                         # или скопируйте config/finops.example.yaml
uv run secforge-finops config validate
uv run secforge-finops report                       # месяц по вчерашний день, по сервисам, в Markdown
uv run secforge-finops report --period last-month --by account
uv run secforge-finops report --period 7d --by tag:team --format json
```

- **Учётные данные:** используйте profile (предпочтительно SSO) в `aws.profile`. Идентичности нужны действия `ce:*` из `reader-policy.json`, который `init` записывает в `~/.secforge-finops/iam/` (в репозитории: [`src/secforge_finops/iam/`](src/secforge_finops/iam/)); в AWS Organizations запускайте из management-аккаунта или из аккаунта с делегированным доступом к Billing.
- **Затраты самого инструмента:** каждый вызов Cost Explorer тарифицируется AWS. Отчёт `mtd` делает 3 вызова (текущий период, предыдущий и прогноз); последующие берутся из кеша (24 ч для закрытых дней). Счётчик выводится в конце каждого запуска, в поток ошибок, а лимит задаётся в `aws.ce_max_calls_per_run`.
- **Периоды:** только закрытые дни (по вчерашний день, UTC). `mtd` сравнивается с теми же днями предыдущего месяца и добавляет прогноз AWS, чтобы оценить итог месяца.
- **Валюта:** AWS выставляет счета в USD. С `currency.display: BRL` и курсом в `currency.manual_rate` (или `SECFORGE_FINOPS_FX_RATE` с `rate_source: env`) отчёт также показывает пересчитанную сумму.
- **Вывод:** Markdown маскирует ID аккаунтов (`****1234`); JSON содержит значения с полной точностью, в виде строк.
- **Коды выхода:** 0 — успех, 1 — ошибка (учётные данные, разрешения, лимит вызовов), 2 — неверное использование.

## Лишние расходы

```bash
uv run secforge-finops waste                        # все аккаунты и регионы из конфигурации
uv run secforge-finops waste --min-savings 50       # только находки от 50 долл. США в месяц
uv run secforge-finops waste --format json          # для автоматизации
```

Только чтение: сканирование ничего не меняет в аккаунте. Для каждой находки указано, является ли она **применимой** (кандидат для playbook [исправления](#исправление)) или почему нет. `waste` сохраняет инвентарь в `~/.secforge-finops/findings/latest.json`, из которого строятся планы.

| Находка | Критерий | Неприменима, когда |
|---|---|---|
| Неподключённый том EBS | `available` дольше `waste.ebs_unattached_min_days` дней | Тег защиты; создан недавно |
| Старый снапшот | Ваш, старше `waste.snapshot_max_age_days` дней | Используется AMI, создан AWS Backup или DLM, предоставлен другому аккаунту |
| Неиспользуемый Elastic IP | Без привязки и без сетевого интерфейса | Есть обратная запись (PTR) |
| Простаивающий EC2 | Максимальная суточная загрузка CPU ниже `waste.ec2_idle_cpu_pct` в течение `waste.ec2_idle_days` дней | Управляется ASG, EKS, ECS, Beanstalk, EMR или Batch; spot; instance store; `DisableApiStop` |
| Неактивный NAT Gateway | Ноль исходящих байт за период | Всегда (в v1 нет playbook) |
| Балансировщик без target | Нет зарегистрированных target (ALB, NLB, GWLB и Classic) | Всегда (в v1 нет playbook) |
| Рекомендации AWS | Compute Optimizer (инстансы с избыточными ресурсами) и Cost Optimization Hub | Всегда: это подсказки для проверки |

- **Рекомендации AWS:** требуют opt-in в аккаунте. Без него инструмент предупреждает и продолжает работу; сам ничего не включает. Рекомендация по ресурсу, который уже нашёл сканер, объединяется с ним в одну находку.
- **Оценки:** для томов, снапшотов, IP, NAT и балансировщиков используются справочные цены `us-east-1` ([ADR-0009](docs/adr/0009-precos-de-referencia-para-desperdicio.md)), которые можно скорректировать в `waste.prices`. Для простаивающего EC2 оценка не приводится. Находки ниже `waste.min_savings_usd` (по умолчанию 10 долл. США) не попадают в список, а отчёт сообщает, сколько их.
- **Затраты самого инструмента:** `GetMetricData` тарифицируется за метрику; счётчик выводится в конце, а лимит задаётся в `aws.cloudwatch_max_metrics_per_run`.
- **Разрешения:** действия инвентаризации из `reader-policy.json`, который `init` записывает в `~/.secforge-finops/iam/` (в репозитории: [`src/secforge_finops/iam/`](src/secforge_finops/iam/)). С `aws.accounts` каждый member-аккаунт читается через роль reader; недоступный аккаунт даёт предупреждение, а не ошибку.
- **Коды выхода:** 0 — находок нет, 3 — есть находки выше минимума, 4 — частичное сканирование (недоступный аккаунт или сбой сканера), 1 — ошибка.

## Аномалии

```bash
uv run secforge-finops anomalies                    # последние 30 дней, без LLM
uv run secforge-finops anomalies --days 60 --format json
export ANTHROPIC_API_KEY=...                        # необязательно
uv run secforge-finops anomalies --explain          # с вероятной причиной и кратким резюме для руководства
```

- **Два источника:** аномалии из Cost Anomaly Detection (требуют monitor в аккаунте; инструмент его не создаёт) и собственная базовая линия: медиана и MAD суточных затрат каждого сервиса, где три последних закрытых дня сравниваются с предыдущими ([ADR-0011](docs/adr/0011-baseline-de-anomalias-mediana-e-mad.md)). Если оба источника указывают на один и тот же сервис и дни, остаётся аномалия от AWS.
- **Минимумы:** `anomalies.min_impact_usd` (по умолчанию 20 долл. США) и `anomalies.min_impact_pct` (15%). Учитывается только рост расходов.
- **`--explain`:** для крупнейших аномалий (`anomalies.max_explained`, по умолчанию 5) собирает источники затрат (причины от AWS или типы использования) и события записи CloudTrail в этом окне и запрашивает у LLM вероятную причину; затем — краткое резюме для руководства. Модель пишет с плейсхолдерами, а числа подставляет код; текст с цифрами, ссылками или разметкой вне правил отклоняется ([ADR-0004](docs/adr/0004-llm-nunca-faz-conta.md), [ADR-0010](docs/adr/0010-provider-de-llm-com-saida-estruturada.md)).
- **LLM необязательна:** без `ANTHROPIC_API_KEY` (или переменной из `llm.api_key_env`) отчёт формируется полностью, только без объяснений. Модель по умолчанию — `claude-opus-5-5` (`llm.model` или `SECFORGE_FINOPS_LLM_MODEL`); в конце запуска показываются выполненные вызовы и использованные токены, лимит — в `llm.max_input_tokens_per_run`.
- **Что передаётся в LLM:** уже отформатированные числа, названия сервисов и типов использования, а также имя, пользователь и ресурс событий CloudTrail. ID аккаунтов передаются в замаскированном виде. Никаких учётных данных; у модели нет tools, и она ничего не выполняет.
- **Затраты самого инструмента:** без `--explain` — два или три платных вызова Cost Explorer (monitors, аномалии и суточные затраты; больше, если ответ разбит на страницы), с кешем. С `--explain` — ещё по одному на каждую объясняемую аномалию базовой линии.
- **Разрешения:** `ce:GetAnomalies`, `ce:GetAnomalyMonitors`, `ce:GetCostAndUsage` и `cloudtrail:LookupEvents` из `reader-policy.json`, который `init` записывает в `~/.secforge-finops/iam/` (в репозитории: [`src/secforge_finops/iam/`](src/secforge_finops/iam/)).
- **Коды выхода:** 0 — аномалий нет, 3 — есть аномалия выше минимумов, 4 — частично (Anomaly Detection или CloudTrail недоступны), 1 — ошибка.

## Запуск по расписанию и уведомления

```bash
uv run secforge-finops run --daily                  # затраты за месяц по вчерашний день + аномалии
uv run secforge-finops run --weekly                 # последние 7 дней + аномалии + лишние расходы
uv run secforge-finops run --daily --no-notify --format json
uv run secforge-finops anomalies --notify           # report, waste и anomalies тоже принимают --notify
```

- **Каждая часть изолирована:** если затраты, аномалии или лишние расходы завершатся сбоем, остальные продолжат работу, а в сообщении будет указано, что не удалось. С ключом LLM аномалии объясняются, а `reporter` пишет резюме всего запуска с плейсхолдерами ([ADR-0004](docs/adr/0004-llm-nunca-faz-conta.md)); `--no-explain` отключает это.
- **Вывод:** в консоли резюме идёт перед полными отчётами; с `--format json` — только JSON запуска.
- **Каналы** (в `notifications`, секреты — только через переменные окружения):

| Канал | Как | Требуется |
|---|---|---|
| Slack | `chat.postMessage` с Block Kit | Бот со scope `chat:write`, приглашённый в канал; `SLACK_BOT_TOKEN` |
| Microsoft Teams | Adaptive Card в webhook Workflows ("Post to a channel when a webhook request is received") | `TEAMS_WEBHOOK_URL` (URL содержит подпись: это секрет) |
| Электронная почта | HTML + простой текст по SMTP, всегда с шифрованием (`starttls` на 587 или `ssl` на 465); Amazon SES через интерфейс SMTP | `SMTP_HOST` и, при входе с логином, `SMTP_USERNAME` и `SMTP_PASSWORD` |
| Консоль | Текстовое резюме в `run` | Ничего (`notifications.console.enabled`) |

- **Безопасность:** имена из AWS экранируются в каждом канале (не превращаются в упоминания, ссылки или HTML), отправка идёт только по `https://` без следования перенаправлениям, а сообщения об ошибках никогда не показывают токен, URL webhook или пароль ([ADR-0012](docs/adr/0012-notificacoes-por-resumo-neutro.md)). Уведомления носят информационный характер; для планов исправления есть отдельное сообщение с кнопками (см. [Исправление](#исправление)).
- **Коды выхода `run`:** 0 — оповещений нет, 3 — есть аномалия или находка выше минимумов, 4 — если сбой дала какая-либо часть или канал, 1 — если не выполнилась ни одна часть (например, нет учётных данных AWS; уведомление о сбое всё равно отправляется).
- **Расписание:** `init` выводит строки для cron, systemd timer и Планировщика заданий Windows; подробности (учётные данные без истечения срока, секреты в окружении планировщика, коды 3 и 4 как успех) — в [`docs/agendamento.md`](docs/agendamento.md).

## Исправление

Устраняет лишние расходы с одобрения человека. По умолчанию отключено: требуется `remediation.enabled: true`, роль executor, созданная с `ExternalId`, и то же значение в `SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID`. Полное руководство — в [docs/remediacao.md](docs/remediacao.md).

```bash
secforge-finops waste                        # инвентарь (только чтение)
secforge-finops plan                         # ожидающие планы; заново читает каждый ресурс
secforge-finops approve plan-3f9c2a1b4d5e    # интерактивно: введите ID ресурса
secforge-finops execute plan-3f9c2a1b4d5e    # DryRun каждого вызова; ничего не меняется
secforge-finops execute plan-3f9c2a1b4d5e --execute
secforge-finops audit verify
```

| Playbook | Действие | Обратимо? |
|---|---|---|
| `ebs_snapshot_and_delete` | Снапшот неподключённого тома, ожидание завершения, удаление | Да, из снапшота |
| `eip_release` | Освобождает Elastic IP | Тот же IP не гарантируется |
| `ec2_stop` | `stop`, никогда `terminate` | Да |
| `snapshot_delete` (по умолчанию отключён) | Удаляет старый снапшот | Нет, кроме случая с Recycle Bin |

- **План привязан к ресурсу:** только для применимой находки из последнего `waste` (не старше 24 ч), с текущим состоянием, заново прочитанным через роль reader; тег защиты и предусловия SPEC §5.1 блокируют создание плана.
- **Одобрение:** только в терминале (TTY), вводом ID ресурса; привязано к `plan_hash` и имеет срок действия (`approval_ttl_hours`). `reject` отклоняет или отзывает.
- **Выполнение:** перед принятием роли executor проверяются хеш, срок, утверждающий и то, не изменился ли ресурс; сессия длится 900 с и разрешает только действия playbook над ARN из плана; каждый вызов проходит через `DryRun=True`; `--execute` обязателен для любых изменений; план выполняется только один раз.
- **Slack:** `plan --notify` (и `run --weekly`) отправляет каждый новый план с кнопками «Одобрить»/«Отклонить»; `secforge-finops slack-listen` (Socket Mode, без публичного URL) обрабатывает нажатия только от `approvers.slack_user_ids`, с хешем плана в кнопке. По умолчанию Slack только одобряет; выполнение остаётся в терминале ([ADR-0017](docs/adr/0017-aprovacao-pelo-slack-em-socket-mode.md); приложение — по [manifest](docs/slack/app-manifest.yaml)).
- **Аудит:** каждый план, одобрение, отклонение и выполнение — отдельной строкой в `~/.secforge-finops/audit/audit.jsonl` с цепочкой хешей ([ADR-0016](docs/adr/0016-remediacao-deterministica-presa-ao-plano.md)).

## MCP server для Claude

Разговор о затратах в Claude Code или Claude Desktop с реальными данными аккаунта, только чтение.

```bash
# Claude Code, из клона репозитория
claude mcp add --scope user secforge-finops -- uv run --directory "$PWD" secforge-finops mcp
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "secforge-finops": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/secforge-fionops", "secforge-finops", "mcp"],
      "env": { "AWS_PROFILE": "secforge-finops-reader" }
    }
  }
}
```

При установке через `uv tool install` достаточно `"command": "secforge-finops", "args": ["mcp"]`.

| Tool | Что возвращает |
|---|---|
| `get_cost_summary(period, group_by)` | Отчёт о затратах из `report` (`mtd`, `last-month`, `7d`; `service`, `account`, `region` или `tag:<chave>`) |
| `get_anomalies(days, explain)` | Отчёт `anomalies`; с `explain` — объяснения LLM, если в окружении сервера есть ключ |
| `list_waste(min_savings_usd)` | Отчёт `waste` |
| `get_recommendations(source)` | Только один источник: `hub`, `compute_optimizer` или `savings_plans` |
| `propose_remediation(finding_id)` | Только с `remediation.enabled`: создаёт **ожидающий** план и возвращает команду для одобрения |
| `get_plan_status(plan_id)` | Только с `remediation.enabled`: статус плана |

- **В аккаунте ничего не меняется:** ни один tool не изменяет ресурсы, не одобряет и не выполняет; `propose_remediation` лишь записывает локальный ожидающий план, а одобрение и выполнение по-прежнему возможны только через CLI ([ADR-0013](docs/adr/0013-mcp-server-somente-leitura.md), [ADR-0016](docs/adr/0016-remediacao-deterministica-presa-ao-plano.md)).
- **Затраты:** лимиты `aws.ce_max_calls_per_run` и `cloudwatch_max_metrics_per_run` действуют на всю сессию сервера, с кешем. Если лимит исчерпан, перезапустите сервер.
- **Данные:** каждый результат содержит Markdown (те же числа, что и в CLI) и JSON с замаскированными ID аккаунтов. Имена ресурсов и сервисов попадают в модель клиента.

### Skill `finops-aws`

Учит Claude пользоваться перечисленными tools: какой вызывать для каждого вопроса, как представлять числа, не пересчитывая их, и правилам playbook.

```bash
mkdir -p ~/.claude/skills && cp -R skills/finops-aws ~/.claude/skills/
```

Skill использует только tools MCP server; если он не настроен, брать данные неоткуда. Тест гарантирует, что skill не ссылается на несуществующие tools.

## Режим Claude Code

Claude Code становится оператором расследования: агент `finops-analyst`, команды `/custos`, `/anomalia`, `/desperdicio` и `/plano`, skill `finops-aws`, MCP server и хук `finops-guard`.

```bash
uv tool install secforge-finops   # MCP нужна команда в PATH
secforge-finops init && secforge-finops doctor
git clone https://github.com/Cosmess/secforge-fionops.git && cd secforge-fionops
./install-claude.sh                              # в ~/.claude: действует для всех проектов
./install-claude.sh --claude-dir ~/finops/.claude  # или только в одном рабочем каталоге
AWS_PROFILE=secforge-finops-reader claude        # откройте Claude Code с ролью чтения
```

| Команда | Что делает |
|---|---|
| `/custos [mtd\|last-month\|7d] [agrupamento]` | Сводка затрат с изменением и прогнозом |
| `/anomalia [id] [dias]` | Источники затрат, события CloudTrail и вероятная причина |
| `/desperdicio [mínimo-usd]` | Лишние расходы, упорядоченные по экономии |
| `/plano <id-do-achado>` | Создаёт ожидающий план (с `remediation.enabled`) и показывает `secforge-finops approve <plan-id>`, чтобы вы его запустили; никогда не одобряет и не выполняет |

- **`finops-guard`** (хук `PreToolUse` для `Bash`, `Read`, `Grep`, `Glob` и инструментов MCP и плагинов (`mcp__*`), к которым применяются те же правила, если они передают команду или код; только стандартная библиотека Python 3.9+): модель решает, что хочет сделать, guard решает, что можно запустить. В AWS CLI пропускаются только чтения (`describe-`, `get-`, `list-`, `lookup-`, `search-`); запись, `assume-role`, чтения, возвращающие секреты, `--cli-input-json` и подобное запрещаются, в том числе спрятанные в `bash -c`, `$(...)`, `xargs`, `env`, абсолютном пути или глобальных опциях перед сервисом. Также запрещаются `boto3` с глаголом записи, `terraform apply`, `cdk deploy`, `pulumi up`, чтение `~/.aws/credentials`, кешей SSO и `.env`, вывод переменных окружения и `secforge-finops approve` / `execute --execute`. Запрашивает подтверждение перед вызовом Cost Explorer через CLI (он платный; у MCP есть кеш) и перед `--profile`/`--region` вне конфигурации. Никогда ничего не одобряет: если возражений нет, молчит, и действуют ваши собственные разрешения ([ADR-0015](docs/adr/0015-modo-claude-code-com-guard-que-so-restringe.md)).
- **Область действия:** в `~/.claude` guard действует для всех проектов Claude Code на машине (например, блокирует `terraform apply` и `cat .env` в любом репозитории). Чтобы ограничить его, установите с `--claude-dir <diretório>/.claude` и открывайте Claude Code в этом каталоге.
- **Совместная работа:** если уже есть `PreToolUse` (например, `bb-guard` из agente-bugbounty), установщик добавляет собственную группу и не трогает чужую; при наличии обоих действует более строгое решение.
- **Установщик:** идемпотентен; делает резервную копию `.bak-<data>` только того, что меняется, никогда не перезаписывает невалидный `settings.json`, регистрирует MCP, только если его нет, записывает `~/.secforge-finops/guard.json` (разрешённые profiles и регионы) и в конце запускает набор тестов guard. `./install-claude.sh --uninstall` отменяет установку.
- **Журнал:** каждое `deny` и `ask` записывается в `~/.secforge-finops/guard.log`, без секретов.
- **Ограничение:** guard — лишь дополнительный уровень защиты. Скрипт в файле, который изменяет ресурсы через SDK, для него невидим; настоящая защита — открывать Claude Code с ролью чтения.

## Дорожная карта

| Блок | Фазы | Версия |
|---|---|---|
| A — только чтение | F0 основа · F1 затраты · F2 лишние расходы · F3 аномалии и агенты · F4 уведомления · F5 MCP · F6 skill, `init` и `doctor` · F6b режим Claude Code | `v0.1.0` |
| B — исправление | F7 исправление через CLI · F8 одобрение через Slack | `v0.2.0` |

Подробности — в [`ROADMAP.md`](ROADMAP.md).

## Документация

Подробная документация доступна на португальском языке.

- [Спецификация](docs/SPEC.md) — требования, правила безопасности и подводные камни AWS
- [Архитектура](docs/architecture.md) и [модель угроз](docs/threat-model.md)
- [Решения (ADR)](docs/adr/README.md)
- [Расписание](docs/agendamento.md) — cron, systemd timer и Планировщик заданий Windows
- [Исправление](docs/remediacao.md) — playbooks, роль executor, одобрение и аудит
- [Чек-лист проверки оператором](docs/checklist-teste.md) — сценарий проверки на реальном аккаунте перед выпуском версий
- [Прогресс](docs/progress.md)
- [Как внести вклад](CONTRIBUTING.md) · [Безопасность](SECURITY.md) · [Кодекс поведения](CODE_OF_CONDUCT.md)

## Семейство SecForge

- [SecForge AI](https://github.com/Cosmess/secforge-ai) — оценка безопасности ИИ-приложений
- [SecForge Pipelines](https://github.com/Cosmess/secforge-pipelines) — безопасность как код для CI/CD
- **SecForge FinOps** — этот репозиторий

## Лицензия

[Apache-2.0](LICENSE).
