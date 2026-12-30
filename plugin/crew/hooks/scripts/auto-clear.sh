#!/usr/bin/env bash
# Sends "/clear" to the terminal that owns this session, once this session's
# handoff note is written and verified. Opt-in per machine; off by default.
# Everything it decides and does is crew_auto_clear.py (CLDDEV-335).
#
# ## Usage
#
#   bash auto-clear.sh --session ID            # apply the conditions, then send
#   bash auto-clear.sh --session ID --dry-run  # print the plan, send nothing
#   bash auto-clear.sh --force                 # skip the handoff conditions (testing)
#   bash auto-clear.sh --resume --session ID --source clear|compact [--dry-run]
#
# --force skips the handoff conditions AND the T-0017 wrap-up check. It is for
# testing by hand only: hooks.json and context-watch never pass it, and no
# repo or machine config key can turn it on.
#
# Called by the context watcher with this session's id and root. `--resume`
# (T-0013) is called from the context hook on SessionStart.
set -uo pipefail

DRY_RUN=0
FORCE=0
RESUME=0
SOURCE=""
SESSION=""
ROOT="${CLAUDE_PROJECT_DIR:-.}"
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --force)   FORCE=1 ;;
    --resume)  RESUME=1 ;;
    --source)  shift; SOURCE="${1:-}" ;;
    --session) shift; SESSION="${1:-}" ;;
    --root)    shift; ROOT="${1:-.}" ;;
    *) echo "auto-clear: unknown argument '$1'" >&2; exit 2 ;;
  esac
  shift
done

cd "$ROOT" 2>/dev/null || exit 0

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$DIR/_common.sh"
# Strict: the Windows Store stub prints nothing, which would read as "off".
# No python means nothing was checked, and nothing checked never clears.
PY=$(crew_py_strict)
[ -n "$PY" ] || exit 0

# Which repos this acts in is the module's question (the `.crew/` directory).
if ! crew_py_script "$DIR/crew_auto_clear.py" AC_SCRIPT; then
  echo "autoclear: refusing - crew_auto_clear.py is missing, so nothing was checked" >&2
  exit 0
fi
# bash's own path travels in the environment, for the detached sender.
CREW_AC_BASH="$BASH" "$PY" -I -X utf8 "$AC_SCRIPT" "$(crew_native_path "$PWD")" \
  "$SESSION" "$SOURCE" "$RESUME" "$DRY_RUN" "$FORCE"
exit 0
