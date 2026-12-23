# SecForge FinOps

[Português](README.md) · [English](README.en.md) · **中文** · [Русский](README.ru.md)

**读懂 AWS 账单，找出浪费，并在人工审批后修复。**

面向 AWS 的 FinOps 智能体，开源（Apache-2.0）、本地优先，属于 SecForge 家族。它生成成本报告，检测并解释异常，找出被浪费的资源，并提出修复方案——这些方案只有在有人批准后才会执行。

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE) [![PyPI](https://img.shields.io/pypi/v/secforge-finops.svg)](https://pypi.org/project/secforge-finops/)

> **状态：** `v0.2.1`：只读功能（成本、浪费、异常、通知、MCP、skill、`init`、`doctor` 和 Claude Code 模式），以及通过 CLI 的修复和通过 Slack 的审批。已按[操作员测试流程](docs/checklist-teste.md)在真实 AWS 账户中测试，发现的问题已在本版本修复；Slack 审批仅有自动化测试。变更见 [CHANGELOG](CHANGELOG.md)；带证据的状态见 [`docs/progress.md`](docs/progress.md)。

## 功能

| 你想要 | 方式 |
|---|---|
| 知道花了多少钱、钱花在哪里 | `secforge-finops report`：按服务、账户、区域和标签统计成本；环比上月、上周；预测月末总额 |
| 理解一次支出激增 | `secforge-finops anomalies --explain`：来自 Cost Anomaly Detection 和自有基线的异常，结合主要贡献项和 CloudTrail 事件加以解释 |
| 找出闲置的钱 | `secforge-finops waste`：未挂载的卷、旧快照、未使用的 IP、空闲实例、闲置的 NAT 和负载均衡器，以及 Compute Optimizer 和 Cost Optimization Hub 的建议 |
| 无需主动询问即可收到这些信息 | 定时运行 `secforge-finops run --daily`，发送到 Slack、Microsoft Teams 和电子邮件 |
| 向 Claude 询问账单 | MCP server、skill `finops-aws` 或 Claude Code 模式，使用真实数据且没有写权限 |
| 修复浪费 | 带 dry-run 的计划，通过 CLI 或 Slack 审批，并由一个独立且受限的身份执行 |

## 运行方式

一个确定性核心，多个入口。每日报告不依赖任何打开的聊天会话。

| 入口 | 用途 | 能否修改 AWS？ |
|---|---|---|
| CLI | 交互式使用和调查 | 仅 `approve` + `execute --execute` |
| 定时执行 | 无人值守的报告和告警 | 否 |
| Slack 机器人 | 批准和拒绝按钮 | 仅在有效审批之后 |
| MCP server | 与 Claude 讨论成本 | 否 |
| Claude Code 模式 | 对话式调查，配合 `finops-guard` hook | 否 |

## 原则

- **LLM 从不做计算。** 所有数字都由使用 `Decimal` 的代码得出；模型的文本使用占位符，由代码填充（[ADR-0004](docs/adr/0004-llm-nunca-faz-conta.md)）。没有 LLM 密钥时，一切照常运行，只是没有解释。
- **默认只读。** 两个 IAM 身份：一个只读身份用于几乎所有操作；另一个仅用于执行，且被限制在已批准计划的资源上（[ADR-0005](docs/adr/0005-duas-identidades-iam-e-session-policy.md)）。
- **人在回路中。** 模型提出，人来批准，确定性代码执行。审批绑定计划的哈希，有期限，审批人须在名单中。
- **可逆优先。** 删除卷之前先做快照，使用 `stop` 而从不 `terminate`，始终 dry-run。
- **来自 AWS 的内容是数据。** 名称、标签和事件可能包含提示注入，一律作为数据处理。
- **你的账户，你的规则。** 不创建 monitor、budget，不购买 Savings Plans，也不启用任何 opt-in。
- **工具自身的成本可控。** Cost Explorer 和 CloudWatch 的付费调用有每次执行的上限和缓存。

## 安装与诊断

```bash
uv tool install secforge-finops   # 或者在克隆的仓库中：uv tool install .
secforge-finops init      # 向导：profile、区域、账户、货币、保护标签
secforge-finops doctor    # 检查凭证、区域、opt-in、monitor、权限和通知渠道
secforge-finops report
```

- **`init`** 写入 `~/.secforge-finops/finops.yaml`（权限 0600；没有 `--force` 时拒绝覆盖），并将 IAM 模板写入 `~/.secforge-finops/iam/`，其中带有你选择的保护标签键。随后打印创建只读 role 的命令（单个账户用 CloudFormation，多个账户用 StackSet，或用 Terraform）以及定时任务配置行。它不索要任何密钥或机密，也不在 AWS 中创建任何东西：命令由你来运行。无交互模式：`secforge-finops init --yes --region us-east-1 --region sa-east-1 --currency BRL`。
- **凭证：** 优先使用 IAM Identity Center（`aws configure sso`）或通过 profile 进行 assume-role。长期 access key 也能用，但 `doctor` 会发出警告。
- **Role：** `secforge-finops-reader`（只读，所有功能都使用）和 `secforge-finops-executor`（仅用于修复，通过 `CreateExecutor=true` 和 `ExternalId` 创建；见 [docs/remediacao.md](docs/remediacao.md)）。模板 `member-account-roles.yaml` 既可用于单个账户，也可作为 StackSet；`iam/terraform/` 中的模块读取相同的 JSON。
- **`doctor`** 只读。每一项都会显示 `[ok]`（正常）、`[aviso]`（警告）、`[falha]`（失败）或 `[pulado]`（跳过）以及解决方法：Cost Explorer 是否启用、Cost Anomaly Detection 的 monitor、Compute Optimizer 和 Cost Optimization Hub 的 opt-in、成本分配标签、清单权限、`aws.accounts` 中每个账户的 reader role、配置与 executor role 中的保护标签键是否一致，以及通知渠道和 LLM 的环境变量。它不会启用 opt-in，也不会创建 monitor（[ADR-0014](docs/adr/0014-onboarding-local-e-doctor-so-leitura.md)）。最多对 Cost Explorer 进行三次付费调用，并做缓存。存在失败时退出码为 1；`--format json` 用于自动化。
- **Organizations：** 从管理账户或拥有 Billing 委派访问权限的账户运行，才能看到所有账户。

## 成本报告

```bash
git clone https://github.com/Cosmess/secforge-fionops.git && cd secforge-fionops
uv sync --locked
uv run secforge-finops init                         # 或者复制 config/finops.example.yaml
uv run secforge-finops config validate
uv run secforge-finops report                       # 本月截至昨天，按服务，Markdown 格式
uv run secforge-finops report --period last-month --by account
uv run secforge-finops report --period 7d --by tag:team --format json
```

- **凭证：** 在 `aws.profile` 中使用一个 profile（优先 SSO）。该身份需要 `init` 写入 `~/.secforge-finops/iam/` 的 `reader-policy.json` 中的 `ce:*` 操作（仓库中位于：[`src/secforge_finops/iam/`](src/secforge_finops/iam/)）；在 AWS Organizations 中，请从管理账户或拥有 Billing 委派访问权限的账户运行。
- **工具自身的成本：** 每次调用 Cost Explorer 都会被 AWS 计费。一次 `mtd` 报告会进行 3 次调用（当前周期、上一周期和预测）；之后的调用来自缓存（已结束的日期缓存 24 小时）。调用次数在每次执行结束时输出到标准错误，上限为 `aws.ce_max_calls_per_run`。
- **周期：** 只统计已结束的日期（截至昨天，UTC）。`mtd` 与上月相同天数进行对比，并加上 AWS 的预测来估算月末总额。
- **货币：** AWS 以 USD 计费。设置 `currency.display: BRL` 并在 `currency.manual_rate` 中提供汇率（或在 `rate_source: env` 时使用 `SECFORGE_FINOPS_FX_RATE`）后，报告还会显示换算后的金额。
- **输出：** Markdown 会对账户 ID 做掩码（`****1234`）；JSON 以文本形式给出全精度数值。
- **退出码：** 0 正常，1 错误（凭证、权限、调用上限），2 用法错误。

## 浪费

```bash
uv run secforge-finops waste                        # 配置中的所有账户和区域
uv run secforge-finops waste --min-savings 50       # 只显示每月 50 美元及以上的发现
uv run secforge-finops waste --format json          # 用于自动化
```

只读：扫描不会更改账户中的任何内容。每项发现都会说明它是否 **可操作**（[修复](#修复) playbook 的候选对象），或者为什么不可操作。`waste` 将清单保存到 `~/.secforge-finops/findings/latest.json`，计划由此生成。

| 发现 | 判定标准 | 不可操作的情况 |
|---|---|---|
| 未挂载的 EBS 卷 | 处于 `available` 状态超过 `waste.ebs_unattached_min_days` 天 | 有保护标签；刚创建不久 |
| 旧快照 | 属于你，且超过 `waste.snapshot_max_age_days` 天 | 被 AMI 使用、由 AWS Backup 或 DLM 创建、与其他账户共享 |
| 未使用的 Elastic IP | 无关联且无网络接口 | 有反向解析记录（PTR） |
| 空闲 EC2 | 每日最高 CPU 在 `waste.ec2_idle_days` 天内低于 `waste.ec2_idle_cpu_pct` | 由 ASG、EKS、ECS、Beanstalk、EMR 或 Batch 管理；spot；instance store；`DisableApiStop` |
| 闲置的 NAT Gateway | 周期内出站流量为零字节 | 始终（v1 中无 playbook） |
| 没有 target 的负载均衡器 | 没有已注册的 target（ALB、NLB、GWLB 和 Classic） | 始终（v1 中无 playbook） |
| AWS 建议 | Compute Optimizer（配置过高的实例）和 Cost Optimization Hub | 始终：仅作为待审查的建议 |

- **AWS 建议：** 依赖账户中的 opt-in。没有 opt-in 时，工具会提示并继续运行；不会自行启用任何东西。若某条建议针对的资源已被扫描器发现，则合并为一项发现。
- **估算：** 卷、快照、IP、NAT 和负载均衡器使用 `us-east-1` 的参考价格（[ADR-0009](docs/adr/0009-precos-de-referencia-para-desperdicio.md)），你可以在 `waste.prices` 中修正。空闲 EC2 不提供估算。低于 `waste.min_savings_usd`（默认 10 美元）的发现不会列出，报告会说明有多少项被省略。
- **工具自身的成本：** `GetMetricData` 按指标计费；调用次数在结束时显示，上限为 `aws.cloudwatch_max_metrics_per_run`。
- **权限：** `init` 写入 `~/.secforge-finops/iam/` 的 `reader-policy.json` 中的清单操作（仓库中位于：[`src/secforge_finops/iam/`](src/secforge_finops/iam/)）。配置 `aws.accounts` 后，每个成员账户都通过 reader role 读取；无法访问的账户会产生警告，而不是错误。
- **退出码：** 0 无发现，3 有超过最低值的发现，4 部分扫描（账户无法访问或扫描器失败），1 错误。

## 异常

```bash
uv run secforge-finops anomalies                    # 最近 30 天，不使用 LLM
uv run secforge-finops anomalies --days 60 --format json
export ANTHROPIC_API_KEY=...                        # 可选
uv run secforge-finops anomalies --explain          # 附带可能原因和执行摘要
```

- **两个来源：** Cost Anomaly Detection 的异常（需要账户中有 monitor；工具不会创建）和自有基线：每个服务每日成本的中位数和 MAD，用最近三个已结束的日期与之前的日期进行比较（[ADR-0011](docs/adr/0011-baseline-de-anomalias-mediana-e-mad.md)）。当两者指向相同的服务和日期时，保留 AWS 的那条。
- **最低值：** `anomalies.min_impact_usd`（默认 20 美元）和 `anomalies.min_impact_pct`（15%）。只统计支出上升。
- **`--explain`：** 对最大的几项异常（`anomalies.max_explained`，默认 5），汇总贡献项（AWS 给出的原因或使用类型）以及时间窗口内 CloudTrail 的写入事件，请 LLM 给出可能原因；然后生成一份执行摘要。模型使用占位符书写，由代码填入数字；含有数字、链接或不合规则标记的文本会被拒绝（[ADR-0004](docs/adr/0004-llm-nunca-faz-conta.md)、[ADR-0010](docs/adr/0010-provider-de-llm-com-saida-estruturada.md)）。
- **LLM 可选：** 没有 `ANTHROPIC_API_KEY`（或 `llm.api_key_env` 指定的变量）时，报告依然完整，只是没有解释。默认模型为 `claude-opus-5-5`（`llm.model` 或 `SECFORGE_FINOPS_LLM_MODEL`）；执行结束时显示调用次数和使用的 token 数，上限为 `llm.max_input_tokens_per_run`。
- **发送给 LLM 的内容：** 已格式化的数字、服务名称和使用类型，以及 CloudTrail 事件的名称、用户和资源。账户 ID 会被掩码。不包含任何凭证；模型没有 tools，也不执行任何操作。
- **工具自身的成本：** 不使用 `--explain` 时，对 Cost Explorer 进行两到三次付费调用（monitor、异常和每日成本；如有响应分页则更多），并做缓存。使用 `--explain` 时，每解释一项基线异常再多一次调用。
- **权限：** `init` 写入 `~/.secforge-finops/iam/` 的 `reader-policy.json` 中的 `ce:GetAnomalies`、`ce:GetAnomalyMonitors`、`ce:GetCostAndUsage` 和 `cloudtrail:LookupEvents`（仓库中位于：[`src/secforge_finops/iam/`](src/secforge_finops/iam/)）。
- **退出码：** 0 无异常，3 有超过最低值的异常，4 部分完成（Anomaly Detection 或 CloudTrail 不可用），1 错误。

## 定时执行与通知

```bash
uv run secforge-finops run --daily                  # 本月截至昨天的成本 + 异常
uv run secforge-finops run --weekly                 # 最近 7 天 + 异常 + 浪费
uv run secforge-finops run --daily --no-notify --format json
uv run secforge-finops anomalies --notify           # report、waste 和 anomalies 也支持 --notify
```

- **各部分相互隔离：** 如果成本、异常或浪费中有一部分失败，其他部分继续运行，消息中会列出失败的部分。有 LLM 密钥时，会对异常进行解释，`reporter` 会用占位符为整次执行写一份摘要（[ADR-0004](docs/adr/0004-llm-nunca-faz-conta.md)）；`--no-explain` 可关闭。
- **输出：** 在控制台中，摘要显示在完整报告之前；使用 `--format json` 时，只输出本次执行的 JSON。
- **通知渠道**（位于 `notifications`，机密只通过环境变量提供）：

| 渠道 | 方式 | 需要 |
|---|---|---|
| Slack | 使用 Block Kit 的 `chat.postMessage` | 具有 `chat:write` 权限范围并已被邀请进频道的机器人；`SLACK_BOT_TOKEN` |
| Microsoft Teams | 发送到 Workflows webhook 的 Adaptive Card（"Post to a channel when a webhook request is received"） | `TEAMS_WEBHOOK_URL`（该 URL 含签名：属于机密） |
| 电子邮件 | 通过始终加密的 SMTP 发送 HTML + 纯文本（587 端口 `starttls` 或 465 端口 `ssl`）；Amazon SES 通过其 SMTP 接口 | `SMTP_HOST`，需要登录时还需 `SMTP_USERNAME` 和 `SMTP_PASSWORD` |
| 控制台 | `run` 中的文本摘要 | 无（`notifications.console.enabled`） |

- **安全：** 来自 AWS 的名称在每个渠道中都会被转义（不会变成提及、链接或 HTML），发送只通过 `https://` 且不跟随重定向，错误消息从不显示 token、webhook URL 或密码（[ADR-0012](docs/adr/0012-notificacoes-por-resumo-neutro.md)）。通知仅供参考；修复计划有自己带按钮的消息（见 [修复](#修复)）。
- **`run` 的退出码：** 0 无告警，3 有超过最低值的异常或发现，4 某个部分或渠道失败，1 没有任何部分运行（例如没有 AWS 凭证；失败仍会被通知）。
- **定时：** `init` 会打印 cron、systemd timer 和 Windows 任务计划程序的配置行；详情（不会过期的凭证、调度器环境中的机密、将退出码 3 和 4 视为成功）见 [`docs/agendamento.md`](docs/agendamento.md)。

## 修复

在人工审批后修复浪费。默认关闭：需要 `remediation.enabled: true`、以 `ExternalId` 创建的 executor role，以及在 `SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID` 中设置相同的值。完整指南见 [docs/remediacao.md](docs/remediacao.md)。

```bash
secforge-finops waste                        # 清单（只读）
secforge-finops plan                         # 待处理的计划；重新读取每个资源
secforge-finops approve plan-3f9c2a1b4d5e    # 交互式：输入资源 ID
secforge-finops execute plan-3f9c2a1b4d5e    # 对每个调用执行 DryRun；不做任何更改
secforge-finops execute plan-3f9c2a1b4d5e --execute
secforge-finops audit verify
```

| Playbook | 操作 | 可逆？ |
|---|---|---|
| `ebs_snapshot_and_delete` | 为未挂载的卷做快照，等待完成，然后删除 | 是，通过快照 |
| `eip_release` | 释放 Elastic IP | 不保证拿回同一个 IP |
| `ec2_stop` | `stop`，从不 `terminate` | 是 |
| `snapshot_delete`（默认关闭） | 删除旧快照 | 否，除非有回收站 |

- **计划绑定资源：** 只能基于最近一次 `waste`（24 小时内）中的可操作发现，并由 reader role 重新读取当前状态；保护标签和 SPEC §5.1 中的前置条件会阻止生成计划。
- **审批：** 只能在终端（TTY）中输入资源 ID 进行；绑定 `plan_hash` 并有期限（`approval_ttl_hours`）。`reject` 用于拒绝或撤销。
- **执行：** 在 assume executor role 之前，检查哈希、期限、审批人以及资源是否发生变化；会话持续 900 秒，只允许在计划的 ARN 上执行该 playbook 的操作；每个调用都先经过 `DryRun=True`；要做出任何更改都必须使用 `--execute`；一个计划只能运行一次。
- **Slack：** `plan --notify`（以及 `run --weekly`）会把每个新计划连同批准/拒绝按钮一起发送；`secforge-finops slack-listen`（Socket Mode，无需公网 URL）只处理来自 `approvers.slack_user_ids` 的点击，按钮中带有计划哈希。默认情况下 Slack 只能审批；执行留在终端中进行（[ADR-0017](docs/adr/0017-aprovacao-pelo-slack-em-socket-mode.md)；应用通过 [manifest](docs/slack/app-manifest.yaml) 创建）。
- **审计：** 每个计划、审批、拒绝和执行都记录为 `~/.secforge-finops/audit/audit.jsonl` 中的一行，并带有链式哈希（[ADR-0016](docs/adr/0016-remediacao-deterministica-presa-ao-plano.md)）。

## 面向 Claude 的 MCP server

在 Claude Code 或 Claude Desktop 中使用账户的真实数据讨论成本，只读。

```bash
# Claude Code，从仓库的克隆目录运行
claude mcp add --scope user secforge-finops -- uv run --directory "$PWD" secforge-finops mcp
```

Claude Desktop（`claude_desktop_config.json`）：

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

如果通过 `uv tool install` 安装，只需 `"command": "secforge-finops", "args": ["mcp"]`。

| Tool | 返回内容 |
|---|---|
| `get_cost_summary(period, group_by)` | `report` 的成本报告（`mtd`、`last-month`、`7d`；`service`、`account`、`region` 或 `tag:<chave>`） |
| `get_anomalies(days, explain)` | `anomalies` 的报告；使用 `explain` 时，若服务器环境中有密钥则附带 LLM 的解释 |
| `list_waste(min_savings_usd)` | `waste` 的报告 |
| `get_recommendations(source)` | 仅一个来源：`hub`、`compute_optimizer` 或 `savings_plans` |
| `propose_remediation(finding_id)` | 仅在 `remediation.enabled` 时：创建一个 **待处理** 的计划并返回审批命令 |
| `get_plan_status(plan_id)` | 仅在 `remediation.enabled` 时：计划的状态 |

- **账户中不会有任何更改：** 没有任何 tool 会修改资源、审批或执行；`propose_remediation` 只在本地写入一个待处理的计划，审批和执行仍然只能通过 CLI 进行（[ADR-0013](docs/adr/0013-mcp-server-somente-leitura.md)、[ADR-0016](docs/adr/0016-remediacao-deterministica-presa-ao-plano.md)）。
- **成本：** `aws.ce_max_calls_per_run` 和 `cloudwatch_max_metrics_per_run` 的上限对整个服务器会话生效，并做缓存。达到上限后，请重启服务器。
- **数据：** 每个结果都包含 Markdown（与 CLI 相同的数字）和 JSON，账户 ID 已掩码。资源和服务名称会传给客户端的模型。

### Skill `finops-aws`

教 Claude 使用上面的 tools：每个问题该调用哪个、如何在不重新计算的情况下呈现数字，以及 playbook 的规则。

```bash
mkdir -p ~/.claude/skills && cp -R skills/finops-aws ~/.claude/skills/
```

它只使用 MCP server 的 tools；若未配置 MCP server，它就没有数据来源。有一个测试确保 skill 不会引用不存在的 tool。

## Claude Code 模式

Claude Code 成为调查的操作者：智能体 `finops-analyst`，命令 `/custos`、`/anomalia`、`/desperdicio` 和 `/plano`，skill `finops-aws`，MCP server 以及 hook `finops-guard`。

```bash
uv tool install secforge-finops   # MCP 需要 PATH 中有该命令
secforge-finops init && secforge-finops doctor
git clone https://github.com/Cosmess/secforge-fionops.git && cd secforge-fionops
./install-claude.sh                              # 安装到 ~/.claude：对所有项目生效
./install-claude.sh --claude-dir ~/finops/.claude  # 或者只对一个工作目录生效
AWS_PROFILE=secforge-finops-reader claude        # 使用只读 role 打开 Claude Code
```

| 命令 | 作用 |
|---|---|
| `/custos [mtd\|last-month\|7d] [agrupamento]` | 带变化和预测的成本摘要 |
| `/anomalia [id] [dias]` | 贡献项、CloudTrail 事件和可能原因 |
| `/desperdicio [mínimo-usd]` | 按节省金额排序的浪费 |
| `/plano <id-do-achado>` | 创建一个待处理的计划（需 `remediation.enabled`）并显示 `secforge-finops approve <plan-id>` 供你运行；从不审批或执行 |

- **`finops-guard`**（作用于 `Bash`、`Read`、`Grep`、`Glob` 以及 MCP 和插件工具（`mcp__*`，带有命令或代码时适用相同规则）的 `PreToolUse` hook；仅使用 Python 3.9+ 标准库）：模型决定想做什么，guard 决定可以运行什么。在 AWS CLI 中只放行读取操作（`describe-`、`get-`、`list-`、`lookup-`、`search-`）；写入、`assume-role`、会返回机密的读取、`--cli-input-json` 等一律拒绝，即使藏在 `bash -c`、`$(...)`、`xargs`、`env`、绝对路径或服务名之前的全局选项中也不例外。它还会拒绝带写操作动词的 `boto3`、`terraform apply`、`cdk deploy`、`pulumi up`、读取 `~/.aws/credentials`、SSO 缓存和 `.env`、列出环境变量，以及 `secforge-finops approve` / `execute --execute`。通过 CLI 调用 Cost Explorer（付费；MCP 有缓存）以及使用配置之外的 `--profile`/`--region` 之前会先询问。它从不批准任何操作：没有异议时保持沉默，由你自己的权限设置决定（[ADR-0015](docs/adr/0015-modo-claude-code-com-guard-que-so-restringe.md)）。
- **作用范围：** 安装在 `~/.claude` 时，guard 对本机所有 Claude Code 项目生效（例如在任何仓库中都会阻止 `terraform apply` 和 `cat .env`）。如需限制范围，请使用 `--claude-dir <diretório>/.claude` 安装，并在该目录中打开 Claude Code。
- **共存：** 如果已有 `PreToolUse`（例如 agente-bugbounty 的 `bb-guard`），安装程序会追加一个独立的组，不改动另一个；两者同时存在时，以更严格的决定为准。
- **安装程序：** 幂等；只对发生变化的文件做 `.bak-<data>` 备份，从不覆盖无效的 `settings.json`，仅在缺失时注册 MCP，写入 `~/.secforge-finops/guard.json`（允许的 profile 和区域），并在最后运行 guard 的测试套件。`./install-claude.sh --uninstall` 可撤销安装。
- **日志：** 每次 `deny` 和 `ask` 都会记录到 `~/.secforge-finops/guard.log`，不含机密。
- **局限：** guard 只是额外的一层防护。它看不到通过 SDK 修改资源的脚本文件；真正的保护是使用只读 role 打开 Claude Code。

## 路线图

| 阶段块 | 阶段 | 版本 |
|---|---|---|
| A — 只读 | F0 基础 · F1 成本 · F2 浪费 · F3 异常与智能体 · F4 通知 · F5 MCP · F6 skill、`init` 和 `doctor` · F6b Claude Code 模式 | `v0.1.0` |
| B — 修复 | F7 通过 CLI 修复 · F8 通过 Slack 审批 | `v0.2.0` |

详情见 [`ROADMAP.md`](ROADMAP.md)。

## 文档

详细文档目前以葡萄牙语编写。

- [规格说明](docs/SPEC.md) — 需求、安全规则和 AWS 的注意事项
- [架构](docs/architecture.md) 与 [威胁模型](docs/threat-model.md)
- [决策（ADR）](docs/adr/README.md)
- [定时任务](docs/agendamento.md) — cron、systemd timer 和 Windows 任务计划程序
- [修复](docs/remediacao.md) — playbook、executor role、审批和审计
- [操作员测试清单](docs/checklist-teste.md) — 在打版本之前于真实账户中验证的流程
- [进度](docs/progress.md)
- [贡献指南](CONTRIBUTING.md) · [安全](SECURITY.md) · [行为准则](CODE_OF_CONDUCT.md)

## SecForge 家族

- [SecForge AI](https://github.com/Cosmess/secforge-ai) — AI 应用的安全评估
- [SecForge Pipelines](https://github.com/Cosmess/secforge-pipelines) — 面向 CI/CD 的安全即代码
- **SecForge FinOps** — 本仓库

## 许可证

[Apache-2.0](LICENSE)。
