#!/usr/bin/env bash
# Instala o modo Claude Code do SecForge FinOps (SPEC §13.1, ADR-0015).
#
# Copia agente, comandos, skill e o hook finops-guard para ~/.claude, mescla o
# hook em settings.json sem apagar outros PreToolUse, registra o MCP se faltar
# e roda a suíte do guard. Idempotente: rodar de novo não duplica nada.
#
# Uso: ./install-claude.sh [--claude-dir DIR] [--no-mcp] [--uninstall]
#   (instalado pelo PyPI: secforge-finops install-claude, com as mesmas opções)
#   --claude-dir DIR  padrão ~/.claude (vale para todos os projetos); use
#                     <projeto>/.claude para limitar o guard a um diretório.
#   --uninstall       remove os arquivos e o hook instalados (com backup).
set -euo pipefail

usage() {
  sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
}

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
STATE_DIR="${SECFORGE_FINOPS_HOME:-$HOME/.secforge-finops}"
WITH_MCP=1
UNINSTALL=0
STAMP="$(date +%Y%m%d-%H%M%S)"

while [ $# -gt 0 ]; do
  case "$1" in
    --claude-dir) CLAUDE_DIR="${2:?--claude-dir precisa de um caminho}"; shift 2 ;;
    --no-mcp) WITH_MCP=0; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "opção desconhecida: $1" >&2; usage >&2; exit 2 ;;
  esac
done

PYTHON="$(command -v python3 || true)"
if [ -z "$PYTHON" ] || ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
  echo "erro: o finops-guard precisa de python3 >= 3.9 no PATH." >&2
  exit 1
fi

say() { printf '%s\n' "$*"; }

# Copia um arquivo; se o destino existe e é diferente, guarda um .bak-<data>.
install_file() {
  local src="$1" dst="$2" mode="${3:-644}"
  mkdir -p "$(dirname "$dst")"
  if [ -f "$dst" ] && cmp -s "$src" "$dst"; then
    say "  sem mudança  $dst"
    return
  fi
  if [ -e "$dst" ]; then
    cp -pR "$dst" "$dst.bak-$STAMP"
    say "  backup       $dst.bak-$STAMP"
  fi
  cp "$src" "$dst"
  chmod "$mode" "$dst"
  say "  instalado    $dst"
}

# Mesmo padrão para diretórios (a skill).
install_dir() {
  local src="$1" dst="$2"
  if [ -d "$dst" ] && diff -rq "$src" "$dst" >/dev/null 2>&1; then
    say "  sem mudança  $dst/"
    return
  fi
  if [ -e "$dst" ]; then
    mv "$dst" "$dst.bak-$STAMP"
    say "  backup       $dst.bak-$STAMP/"
  fi
  mkdir -p "$(dirname "$dst")"
  cp -R "$src" "$dst"
  say "  instalado    $dst/"
}

# Mescla (install) ou tira (uninstall) o finops-guard de settings.json, sem
# tocar nos outros hooks. Nunca sobrescreve um arquivo inválido.
merge_settings() {
  "$PYTHON" - "$CLAUDE_DIR/settings.json" "$GUARD" "$STAMP" "$1" <<'PY'
"""Mescla o finops-guard em settings.json sem apagar nenhum hook existente."""
import json
import os
import shlex
import shutil
import sys
import tempfile

path, guard, stamp, mode = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
matcher = "Bash|Read|Grep|Glob|mcp__.*"
entry = {"type": "command", "command": shlex.quote(guard), "timeout": 10}

if mode == "uninstall" and not os.path.exists(path):
    print(f"  sem mudança  {path}")
    sys.exit(0)
if os.path.exists(path):
    try:
        with open(path, encoding="utf-8") as handle:
            settings = json.load(handle)
    except ValueError as exc:
        sys.exit(f"erro: {path} não é JSON válido ({exc}); nada foi alterado.")
else:
    settings = {}
if not isinstance(settings, dict):
    sys.exit(f"erro: {path} não é um objeto JSON; nada foi alterado.")

hooks = settings.setdefault("hooks", {})
if not isinstance(hooks, dict):
    sys.exit(f"erro: 'hooks' em {path} não é um objeto; nada foi alterado.")
groups = hooks.setdefault("PreToolUse", [])
if not isinstance(groups, list):
    sys.exit(f"erro: 'hooks.PreToolUse' em {path} não é uma lista; nada foi alterado.")

before = json.dumps(settings, sort_keys=True)
ours = [
    (group, hook)
    for group in groups
    if isinstance(group, dict)
    for hook in group.get("hooks", [])
    if isinstance(hook, dict) and "finops-guard" in str(hook.get("command", ""))
    and "finops-guard-test" not in str(hook.get("command", ""))
]
if mode == "uninstall":
    for group, hook in ours:
        group["hooks"].remove(hook)
    groups[:] = [g for g in groups if not (isinstance(g, dict) and g.get("hooks") == [])]
    if not groups:
        del hooks["PreToolUse"]
    if not hooks:
        del settings["hooks"]
elif ours:
    group, hook = ours[0]
    group["matcher"] = matcher
    hook.update(entry)
else:
    groups.append({"matcher": matcher, "hooks": [entry]})

if json.dumps(settings, sort_keys=True) == before:
    print(f"  sem mudança  {path}")
    sys.exit(0)

if os.path.exists(path):
    shutil.copy2(path, f"{path}.bak-{stamp}")
    print(f"  backup       {path}.bak-{stamp}")
directory = os.path.dirname(os.path.abspath(path))
fd, tmp = tempfile.mkstemp(dir=directory, prefix=".settings.", suffix=".json")
with os.fdopen(fd, "w", encoding="utf-8") as handle:
    json.dump(settings, handle, indent=2, ensure_ascii=False)
    handle.write("\n")
os.replace(tmp, path)
others = sum(
    1
    for group in groups
    if isinstance(group, dict)
    for hook in group.get("hooks", [])
    if isinstance(hook, dict) and "finops-guard" not in str(hook.get("command", ""))
)
verb = "hook removido de" if mode == "uninstall" else "hook mesclado em"
print(f"  {verb} {path} (outros hooks PreToolUse mantidos: {others})")
PY
}

GUARD="$CLAUDE_DIR/hooks/finops-guard"
COMMANDS="custos anomalia desperdicio plano"

if [ "$UNINSTALL" -eq 1 ]; then
  say "SecForge FinOps: removendo o modo Claude Code de $CLAUDE_DIR"
  merge_settings uninstall
  for target in "$CLAUDE_DIR/agents/finops-analyst.md" "$CLAUDE_DIR/skills/finops-aws" \
    "$GUARD" "$CLAUDE_DIR/hooks/finops-guard-test"; do
    if [ -e "$target" ]; then
      mv "$target" "$target.bak-$STAMP"
      say "  removido     $target (backup em $target.bak-$STAMP)"
    fi
  done
  for command in $COMMANDS; do
    if [ -e "$CLAUDE_DIR/skills/$command" ]; then
      mv "$CLAUDE_DIR/skills/$command" "$CLAUDE_DIR/skills/$command.bak-$STAMP"
      say "  removido     $CLAUDE_DIR/skills/$command"
    fi
  done
  say "O MCP continua registrado; para tirar: claude mcp remove secforge-finops"
  exit 0
fi

say "SecForge FinOps: modo Claude Code em $CLAUDE_DIR"
mkdir -p "$CLAUDE_DIR"

say "Agente, comandos e skill:"
install_file "$REPO/claude/agents/finops-analyst.md" "$CLAUDE_DIR/agents/finops-analyst.md"
for command in $COMMANDS; do
  install_file "$REPO/claude/commands/$command.md" "$CLAUDE_DIR/skills/$command/SKILL.md"
done
install_dir "$REPO/skills/finops-aws" "$CLAUDE_DIR/skills/finops-aws"

say "Hook finops-guard:"
install_file "$REPO/claude/hooks/finops-guard" "$GUARD" 755
install_file "$REPO/claude/hooks/finops-guard-test" "$CLAUDE_DIR/hooks/finops-guard-test" 755

say "settings.json:"
merge_settings install

say "guard.json (profiles e regiões permitidos):"
GUARD_TMP="$(mktemp)"
if command -v secforge-finops >/dev/null 2>&1 && secforge-finops config guard >"$GUARD_TMP" 2>/dev/null; then
  mkdir -p "$STATE_DIR" && chmod 700 "$STATE_DIR"
  if [ -f "$STATE_DIR/guard.json" ] && cmp -s "$GUARD_TMP" "$STATE_DIR/guard.json"; then
    rm -f "$GUARD_TMP"
    say "  sem mudança  $STATE_DIR/guard.json"
  else
    mv "$GUARD_TMP" "$STATE_DIR/guard.json"
    chmod 600 "$STATE_DIR/guard.json"
    say "  gravado      $STATE_DIR/guard.json"
  fi
else
  rm -f "$GUARD_TMP"
  say "  pulado: sem secforge-finops ou sem configuração válida; todo --profile/--region vira pergunta."
  say "  Depois de \`secforge-finops init\`, rode este instalador de novo."
fi

say "MCP secforge-finops:"
if [ "$WITH_MCP" -eq 0 ]; then
  say "  pulado (--no-mcp)"
elif ! command -v claude >/dev/null 2>&1; then
  say "  pulado: comando \`claude\` não encontrado. Registre depois com:"
  say "    claude mcp add --scope user secforge-finops -- secforge-finops mcp"
elif claude mcp get secforge-finops >/dev/null 2>&1; then
  say "  já registrado"
elif command -v secforge-finops >/dev/null 2>&1; then
  claude mcp add --scope user secforge-finops -- secforge-finops mcp >/dev/null
  say "  registrado (escopo user): secforge-finops mcp"
else
  say "  pulado: \`secforge-finops\` não está no PATH. Instale com"
  say "    uv tool install secforge-finops"
  say "  e rode este instalador de novo."
fi

say "Suíte do finops-guard:"
if ! "$PYTHON" "$CLAUDE_DIR/hooks/finops-guard-test" "$GUARD"; then
  echo "erro: a suíte do finops-guard falhou; o hook instalado não é confiável." >&2
  exit 1
fi

say ""
say "Pronto. No Claude Code: /custos, /anomalia, /desperdicio, /plano e o agente finops-analyst."
say "Decisões do guard (deny/ask) ficam em $STATE_DIR/guard.log."
if [ "$CLAUDE_DIR" = "${CLAUDE_CONFIG_DIR:-$HOME/.claude}" ]; then
  say "Atenção: em $CLAUDE_DIR o guard vale para todos os projetos do Claude Code nesta máquina."
fi
