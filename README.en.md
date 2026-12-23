# SecForge FinOps

[Português](README.md) · **English** · [中文](README.zh-CN.md) · [Русский](README.ru.md)

**Understand your AWS bill, find waste and fix it with human approval.**

A FinOps agent for AWS, open source (Apache-2.0) and local-first, from the SecForge family. It generates cost reports, detects and explains anomalies, finds wasted resources and proposes fixes that only run after a person approves them.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE) [![PyPI](https://img.shields.io/pypi/v/secforge-finops.svg)](https://pypi.org/project/secforge-finops/)

> **Status:** `v0.2.1`: read-only features (costs, waste, anomalies, notifications, MCP, skill, `init`, `doctor` and Claude Code mode) plus CLI remediation with Slack approval. Tested on a real AWS account with the [operator checklist](docs/checklist-teste.md), with its findings fixed in this release; Slack approval is covered by automated tests only. Changes are in the [CHANGELOG](CHANGELOG.md); the state with evidence lives in [`docs/progress.md`](docs/progress.md).

## What it does

| You want to | How |
|---|---|
| Know how much you spent and where it is going | `secforge-finops report`: cost by service, account, region and tag; month-over-month and week-over-week comparison; end-of-month forecast |
| Understand a spending spike | `secforge-finops anomalies --explain`: anomalies from Cost Anomaly Detection and from its own baseline, explained with the top contributors and CloudTrail events |
| Find idle money | `secforge-finops waste`: unattached volumes, old snapshots, unused IPs, idle instances, idle NAT gateways and load balancers, recommendations from Compute Optimizer and Cost Optimization Hub |
| Get all this without asking | Scheduled `secforge-finops run --daily`, delivered to Slack, Microsoft Teams and email |
| Ask Claude about the bill | MCP server, `finops-aws` skill or Claude Code mode, with real data and no write access |
| Fix the waste | Plans with dry-run, approval via the CLI or Slack, and execution with a separate, restricted identity |

## How it operates

A deterministic core with several entry points. The daily report does not depend on any open chat session.

| Entry point | What for | Can it change AWS? |
|---|---|---|
| CLI | Interactive use and investigation | Only `approve` + `execute --execute` |
| Scheduled run | Reports and alerts with nobody watching | No |
| Slack bot | Approve and Reject buttons | Only after a valid approval |
| MCP server | Talking to Claude about costs | No |
| Claude Code mode | Conversational investigation, with the `finops-guard` hook | No |

## Principles

- **The LLM never does math.** Every number comes from code using `Decimal`; the model's text uses placeholders that the code fills in ([ADR-0004](docs/adr/0004-llm-nunca-faz-conta.md)). Without an LLM key, everything works, just without the explanations.
- **Read-only by default.** Two IAM identities: a read-only one for almost everything, and another, restricted to the resource of the approved plan, only for execution ([ADR-0005](docs/adr/0005-duas-identidades-iam-e-session-policy.md)).
- **Human in the loop.** The model proposes, a person approves, deterministic code executes. Approval is bound to the plan hash, with an expiry and an allowlisted approver.
- **Reversible first.** Snapshot before deleting a volume, `stop` and never `terminate`, dry-run always.
- **AWS content is data.** Names, tags and events may contain prompt injection and are treated as data.
- **Your account, your rules.** Nothing creates monitors, budgets or Savings Plans purchases, or enables opt-ins.
- **The tool's own cost under control.** Paid Cost Explorer and CloudWatch calls have a per-run limit and a cache.

## Installation and diagnostics

```bash
uv tool install secforge-finops   # or, from a clone: uv tool install .
secforge-finops init      # wizard: profile, regions, accounts, currency, protection tag
secforge-finops doctor    # checks credentials, regions, opt-ins, monitors, permissions and channels
secforge-finops report
```

- **`init`** writes `~/.secforge-finops/finops.yaml` (mode 0600; refuses to overwrite without `--force`) and the IAM templates in `~/.secforge-finops/iam/`, with the protection tag key you chose. It then prints the commands to create the read role (CloudFormation for one account, StackSet for several, or Terraform) and the scheduling lines. It asks for no key or secret and creates nothing in AWS: you run the commands. Non-interactive: `secforge-finops init --yes --region us-east-1 --region sa-east-1 --currency BRL`.
- **Credentials:** preferably IAM Identity Center (`aws configure sso`) or assume-role via a profile. A long-lived access key works, but `doctor` warns about it.
- **Roles:** `secforge-finops-reader` (read-only, used by everything) and `secforge-finops-executor` (remediation only, created with `CreateExecutor=true` and `ExternalId`; see [docs/remediacao.md](docs/remediacao.md)). The `member-account-roles.yaml` template works for a single account and as a StackSet; the module in `iam/terraform/` reads the same JSON files.
- **`doctor`** only reads. For each item it shows `[ok]`, `[aviso]` (warning), `[falha]` (failure) or `[pulado]` (skipped) and how to fix it: Cost Explorer enabled, Cost Anomaly Detection monitor, Compute Optimizer and Cost Optimization Hub opt-in, cost allocation tags, the inventory permissions, the reader role in each account of `aws.accounts`, the same protection key in the config and in the executor role, and the channel and LLM variables. It does not enable opt-ins or create monitors ([ADR-0014](docs/adr/0014-onboarding-local-e-doctor-so-leitura.md)). It makes up to three paid Cost Explorer calls, cached. Exits with 1 if anything fails; `--format json` for automation.
- **Organizations:** run it from the management account or from one with delegated Billing access to see all accounts.

## Cost report

```bash
git clone https://github.com/Cosmess/secforge-fionops.git && cd secforge-fionops
uv sync --locked
uv run secforge-finops init                         # or copy config/finops.example.yaml
uv run secforge-finops config validate
uv run secforge-finops report                       # month to yesterday, by service, in Markdown
uv run secforge-finops report --period last-month --by account
uv run secforge-finops report --period 7d --by tag:team --format json
```

- **Credentials:** use a profile (preferably SSO) in `aws.profile`. The identity needs the `ce:*` actions from the `reader-policy.json` that `init` writes to `~/.secforge-finops/iam/` (in the repository: [`src/secforge_finops/iam/`](src/secforge_finops/iam/)); in AWS Organizations, run it from the management account or from an account with delegated Billing access.
- **The tool's own cost:** AWS charges for each Cost Explorer call. An `mtd` report makes 3 calls (current period, previous period and forecast); subsequent ones come from the cache (24 h for closed days). The count appears at the end of each run, on stderr, and the limit is `aws.ce_max_calls_per_run`.
- **Periods:** closed days only (up to yesterday, UTC). `mtd` compares against the same days of the previous month and adds the AWS forecast to estimate the month-end total.
- **Currency:** AWS bills in USD. With `currency.display: BRL` and a rate in `currency.manual_rate` (or `SECFORGE_FINOPS_FX_RATE` with `rate_source: env`), the report also shows the converted amount.
- **Output:** Markdown masks account IDs (`****1234`); JSON carries full-precision values, as strings.
- **Exit codes:** 0 ok, 1 error (credentials, permissions, call limit), 2 incorrect usage.

## Waste

```bash
uv run secforge-finops waste                        # all accounts and regions in the configuration
uv run secforge-finops waste --min-savings 50       # only findings of $50/month and up
uv run secforge-finops waste --format json          # for automation
```

Read-only: the scan changes nothing in the account. Each finding says whether it is **actionable** (a candidate for a [remediation](#remediation) playbook) or why it is not. `waste` saves the inventory to `~/.secforge-finops/findings/latest.json`, which plans are built from.

| Finding | Criterion | Not actionable when |
|---|---|---|
| Unattached EBS volume | `available` for more than `waste.ebs_unattached_min_days` days | Protection tag; recently created |
| Old snapshot | Owned by you, older than `waste.snapshot_max_age_days` days | Used by an AMI, created by AWS Backup or DLM, shared with another account |
| Unused Elastic IP | No association and no network interface | Has a reverse DNS record (PTR) |
| Idle EC2 | Daily max CPU below `waste.ec2_idle_cpu_pct` for `waste.ec2_idle_days` days | Managed by ASG, EKS, ECS, Beanstalk, EMR or Batch; spot; instance store; `DisableApiStop` |
| Idle NAT Gateway | Zero outbound bytes in the period | Always (no playbook in v1) |
| Load balancer without targets | No registered target (ALB, NLB, GWLB and Classic) | Always (no playbook in v1) |
| AWS recommendations | Compute Optimizer (oversized instances) and Cost Optimization Hub | Always: they are pointers for review |

- **AWS recommendations:** require opt-in on the account. Without it, the tool warns and moves on; it enables nothing on its own. A recommendation about a resource a scanner already found becomes a single finding.
- **Estimates:** volumes, snapshots, IPs, NAT and load balancers use `us-east-1` reference prices ([ADR-0009](docs/adr/0009-precos-de-referencia-para-desperdicio.md)), which you can correct in `waste.prices`. Idle EC2 comes without an estimate. Findings below `waste.min_savings_usd` (default $10) are left out of the list, and the report says how many.
- **The tool's own cost:** `GetMetricData` is charged per metric; the count appears at the end and the limit is `aws.cloudwatch_max_metrics_per_run`.
- **Permissions:** the inventory actions from the `reader-policy.json` that `init` writes to `~/.secforge-finops/iam/` (in the repository: [`src/secforge_finops/iam/`](src/secforge_finops/iam/)). With `aws.accounts`, each member account is read through the reader role; an inaccessible account becomes a warning, not an error.
- **Exit codes:** 0 no findings, 3 findings above the minimum, 4 partial scan (inaccessible account or failed scanner), 1 error.

## Anomalies

```bash
uv run secforge-finops anomalies                    # last 30 days, no LLM
uv run secforge-finops anomalies --days 60 --format json
export ANTHROPIC_API_KEY=...                        # optional
uv run secforge-finops anomalies --explain          # with probable cause and executive summary
```

- **Two sources:** Cost Anomaly Detection anomalies (they require a monitor in the account; the tool does not create one) and its own baseline: median and MAD of each service's daily cost, with the last three closed days compared against the previous ones ([ADR-0011](docs/adr/0011-baseline-de-anomalias-mediana-e-mad.md)). When both point to the same service and days, the AWS one is kept.
- **Minimums:** `anomalies.min_impact_usd` (default $20) and `anomalies.min_impact_pct` (15%). Only spending increases count.
- **`--explain`:** for the largest anomalies (`anomalies.max_explained`, default 5), it gathers the contributors (AWS root causes or usage types) and the CloudTrail write events in the window, and asks the LLM for the probable cause; then, an executive summary. The model writes with placeholders and the code fills in the numbers; text with a digit, link or markup outside the rules is rejected ([ADR-0004](docs/adr/0004-llm-nunca-faz-conta.md), [ADR-0010](docs/adr/0010-provider-de-llm-com-saida-estruturada.md)).
- **Optional LLM:** without `ANTHROPIC_API_KEY` (or the variable named in `llm.api_key_env`), the report is complete, just without the explanations. Default model `claude-opus-5-5` (`llm.model` or `SECFORGE_FINOPS_LLM_MODEL`); the end of the run shows the calls and tokens used, with a limit in `llm.max_input_tokens_per_run`.
- **What goes to the LLM:** already formatted numbers, service and usage type names, and the name, user and resource of CloudTrail events. Account IDs are masked. No credentials; the model has no tools and executes nothing.
- **The tool's own cost:** without `--explain`, two or three paid Cost Explorer calls (monitors, anomalies and daily cost; more if a response is paginated), cached. With `--explain`, one more per explained baseline anomaly.
- **Permissions:** `ce:GetAnomalies`, `ce:GetAnomalyMonitors`, `ce:GetCostAndUsage` and `cloudtrail:LookupEvents` from the `reader-policy.json` that `init` writes to `~/.secforge-finops/iam/` (in the repository: [`src/secforge_finops/iam/`](src/secforge_finops/iam/)).
- **Exit codes:** 0 no anomalies, 3 an anomaly above the minimums, 4 partial (Anomaly Detection or CloudTrail unavailable), 1 error.

## Scheduled runs and notifications

```bash
uv run secforge-finops run --daily                  # month-to-yesterday cost + anomalies
uv run secforge-finops run --weekly                 # last 7 days + anomalies + waste
uv run secforge-finops run --daily --no-notify --format json
uv run secforge-finops anomalies --notify           # report, waste and anomalies also accept --notify
```

- **Each part is isolated:** if costs, anomalies or waste fail, the others continue and the message lists what failed. With an LLM key, anomalies are explained and the `reporter` writes a summary of the whole run with placeholders ([ADR-0004](docs/adr/0004-llm-nunca-faz-conta.md)); `--no-explain` turns this off.
- **Output:** on the console, the summary comes before the full reports; with `--format json`, only the run's JSON.
- **Channels** (under `notifications`, secrets only via environment variables):

| Channel | How | Requires |
|---|---|---|
| Slack | `chat.postMessage` with Block Kit | Bot with the `chat:write` scope invited to the channel; `SLACK_BOT_TOKEN` |
| Microsoft Teams | Adaptive Card on the Workflows webhook ("Post to a channel when a webhook request is received") | `TEAMS_WEBHOOK_URL` (the URL is signed: it is a secret) |
| Email | HTML + plain text over always-encrypted SMTP (`starttls` on 587 or `ssl` on 465); Amazon SES via its SMTP interface | `SMTP_HOST` and, with login, `SMTP_USERNAME` and `SMTP_PASSWORD` |
| Console | Text summary in `run` | Nothing (`notifications.console.enabled`) |

- **Security:** names coming from AWS are escaped in every channel (they do not become mentions, links or HTML), delivery is `https://` only without following redirects, and error messages never show a token, webhook URL or password ([ADR-0012](docs/adr/0012-notificacoes-por-resumo-neutro.md)). Notifications are informational; remediation plans have their own message with buttons (see [Remediation](#remediation)).
- **`run` exit codes:** 0 no alerts, 3 an anomaly or finding above the minimums, 4 if any part or channel failed, 1 if no part ran (for example, no AWS credentials; the failure is still notified).
- **Scheduling:** `init` prints the lines for cron, systemd timer and Windows Task Scheduler; details (non-expiring credentials, secrets in the scheduler's environment, exit codes 3 and 4 as success) in [`docs/agendamento.md`](docs/agendamento.md).

## Remediation

Fixes waste with human approval. Off by default: it requires `remediation.enabled: true`, the executor role created with `ExternalId`, and the same value in `SECFORGE_FINOPS_EXECUTOR_EXTERNAL_ID`. Full guide in [docs/remediacao.md](docs/remediacao.md).

```bash
secforge-finops waste                        # inventory (read-only)
secforge-finops plan                         # pending plans; re-reads each resource
secforge-finops approve plan-3f9c2a1b4d5e    # interactive: type the resource ID
secforge-finops execute plan-3f9c2a1b4d5e    # DryRun of each call; nothing changes
secforge-finops execute plan-3f9c2a1b4d5e --execute
secforge-finops audit verify
```

| Playbook | Action | Reversible? |
|---|---|---|
| `ebs_snapshot_and_delete` | Snapshots the unattached volume, waits for completion, deletes it | Yes, from the snapshot |
| `eip_release` | Releases the Elastic IP | Same IP not guaranteed |
| `ec2_stop` | `stop`, never `terminate` | Yes |
| `snapshot_delete` (off by default) | Deletes an old snapshot | No, unless Recycle Bin |

- **Plan bound to the resource:** only from an actionable finding of the latest `waste` (up to 24 h old), with the current state re-read by the reader role; the protection tag and the preconditions in SPEC §5.1 block the plan.
- **Approval:** only in a terminal (TTY), by typing the resource ID; bound to the `plan_hash` and with an expiry (`approval_ttl_hours`). `reject` rejects or revokes.
- **Execution:** before assuming the executor role, it checks the hash, expiry, approver and whether the resource changed; the session lasts 900 s and only allows the playbook's actions on the plan's ARN; every call goes through `DryRun=True`; `--execute` is required to change anything; a plan runs only once.
- **Slack:** `plan --notify` (and `run --weekly`) sends each new plan with Approve/Reject buttons; `secforge-finops slack-listen` (Socket Mode, no public URL) handles clicks only from `approvers.slack_user_ids`, with the plan hash in the button. By default Slack only approves; execution stays in the terminal ([ADR-0017](docs/adr/0017-aprovacao-pelo-slack-em-socket-mode.md); app from the [manifest](docs/slack/app-manifest.yaml)).
- **Audit:** every plan, approval, rejection and execution as a line in `~/.secforge-finops/audit/audit.jsonl` with a hash chain ([ADR-0016](docs/adr/0016-remediacao-deterministica-presa-ao-plano.md)).

## MCP server for Claude

Talk about costs in Claude Code or Claude Desktop with the account's real data, read-only.

```bash
# Claude Code, from the repository clone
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

If installed with `uv tool install`, just use `"command": "secforge-finops", "args": ["mcp"]`.

| Tool | What it returns |
|---|---|
| `get_cost_summary(period, group_by)` | The `report` cost report (`mtd`, `last-month`, `7d`; `service`, `account`, `region` or `tag:<chave>`) |
| `get_anomalies(days, explain)` | The `anomalies` report; with `explain`, LLM explanations if a key is set in the server's environment |
| `list_waste(min_savings_usd)` | The `waste` report |
| `get_recommendations(source)` | A single source only: `hub`, `compute_optimizer` or `savings_plans` |
| `propose_remediation(finding_id)` | Only with `remediation.enabled`: creates a **pending** plan and returns the approval command |
| `get_plan_status(plan_id)` | Only with `remediation.enabled`: plan status |

- **Nothing changes in the account:** no tool modifies resources, approves or executes; `propose_remediation` only writes a local pending plan, and approving and executing remain CLI-only ([ADR-0013](docs/adr/0013-mcp-server-somente-leitura.md), [ADR-0016](docs/adr/0016-remediacao-deterministica-presa-ao-plano.md)).
- **Cost:** the `aws.ce_max_calls_per_run` and `cloudwatch_max_metrics_per_run` limits apply to the whole server session, with a cache. Once the limit is exhausted, restart the server.
- **Data:** each result carries the Markdown (the same numbers as the CLI) and the JSON, with masked account IDs. Resource and service names reach the client's model.

### `finops-aws` skill

Teaches Claude to use the tools above: which one to call for each question, how to present the numbers without redoing the math, and the playbook rules.

```bash
mkdir -p ~/.claude/skills && cp -R skills/finops-aws ~/.claude/skills/
```

It only uses the MCP server's tools; without the server configured, it has nowhere to get data from. A test ensures the skill does not reference a tool that does not exist.

## Claude Code mode

Claude Code becomes the investigation operator: the `finops-analyst` agent, the `/custos`, `/anomalia`, `/desperdicio` and `/plano` commands, the `finops-aws` skill, the MCP server and the `finops-guard` hook.

```bash
uv tool install secforge-finops   # the MCP needs the command on PATH
secforge-finops init && secforge-finops doctor
git clone https://github.com/Cosmess/secforge-fionops.git && cd secforge-fionops
./install-claude.sh                              # in ~/.claude: applies to all projects
./install-claude.sh --claude-dir ~/finops/.claude  # or only in a working directory
AWS_PROFILE=secforge-finops-reader claude        # open Claude Code with the read role
```

| Command | What it does |
|---|---|
| `/custos [mtd\|last-month\|7d] [agrupamento]` | Cost summary with variation and forecast |
| `/anomalia [id] [dias]` | Contributors, CloudTrail events and probable cause |
| `/desperdicio [mínimo-usd]` | Waste prioritized by savings |
| `/plano <id-do-achado>` | Creates a pending plan (with `remediation.enabled`) and shows the `secforge-finops approve <plan-id>` for you to run; never approves or executes |

- **`finops-guard`** (a `PreToolUse` hook on `Bash`, `Read`, `Grep`, `Glob` and MCP/plugin tools (`mcp__*`), which get the same rules when they carry a command or code; Python 3.9+ standard library only): the model decides what it wants to do, the guard decides what may run. In the AWS CLI only reads pass (`describe-`, `get-`, `list-`, `lookup-`, `search-`); writes, `assume-role`, reads that return secrets, `--cli-input-json` and the like are denied, even when hidden in `bash -c`, `$(...)`, `xargs`, `env`, an absolute path or global options before the service. It also denies `boto3` with a write verb, `terraform apply`, `cdk deploy`, `pulumi up`, reading `~/.aws/credentials`, SSO caches and `.env`, listing the environment, and `secforge-finops approve` / `execute --execute`. It asks before Cost Explorer via the CLI (it is paid; the MCP has a cache) and before `--profile`/`--region` outside the configuration. It never approves anything: with no objection, it stays silent and your own permissions apply ([ADR-0015](docs/adr/0015-modo-claude-code-com-guard-que-so-restringe.md)).
- **Scope:** in `~/.claude`, the guard applies to all Claude Code projects on the machine (for example, it blocks `terraform apply` and `cat .env` in any repository). To limit it, install with `--claude-dir <diretório>/.claude` and open Claude Code in that directory.
- **Coexistence:** if a `PreToolUse` already exists (such as `bb-guard` from agente-bugbounty), the installer adds its own group and leaves the other untouched; with both, the most restrictive decision wins.
- **Installer:** idempotent; makes a `.bak-<data>` backup only of what changes, never overwrites an invalid `settings.json`, registers the MCP only if missing, writes `~/.secforge-finops/guard.json` (allowed profiles and regions) and runs the guard's test suite at the end. `./install-claude.sh --uninstall` undoes it.
- **Logging:** every `deny` and `ask` goes to `~/.secforge-finops/guard.log`, without secrets.
- **Limitation:** the guard is an extra layer. A script in a file that changes resources with the SDK is not visible to it; the real protection is opening Claude Code with the read role.

## Roadmap

| Block | Phases | Version |
|---|---|---|
| A — read-only | F0 foundation · F1 costs · F2 waste · F3 anomalies and agents · F4 notifications · F5 MCP · F6 skill, `init` and `doctor` · F6b Claude Code mode | `v0.1.0` |
| B — remediation | F7 remediation via the CLI · F8 approval via Slack | `v0.2.0` |

Details in [`ROADMAP.md`](ROADMAP.md).

## Documentation

The detailed documentation is in Portuguese.

- [Specification](docs/SPEC.md) — requirements, security rules and AWS gotchas
- [Architecture](docs/architecture.md) and [threat model](docs/threat-model.md)
- [Decisions (ADRs)](docs/adr/README.md)
- [Scheduling](docs/agendamento.md) — cron, systemd timer and Windows Task Scheduler
- [Remediation](docs/remediacao.md) — playbooks, executor role, approval and audit
- [Operator test checklist](docs/checklist-teste.md) — a walkthrough to validate on a real account before the releases
- [Progress](docs/progress.md)
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Code of conduct](CODE_OF_CONDUCT.md)

## SecForge family

- [SecForge AI](https://github.com/Cosmess/secforge-ai) — security assessment for AI applications
- [SecForge Pipelines](https://github.com/Cosmess/secforge-pipelines) — security as code for CI/CD
- **SecForge FinOps** — this repository

## License

[Apache-2.0](LICENSE).
