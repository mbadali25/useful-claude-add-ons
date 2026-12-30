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
# bash's own path travels in the environment, for the detached sender. The
# module always exits 0, so anything else means it did not run through.
crew_py_script "$DIR/crew_auto_clear.py" AC_SCRIPT &&
  CREW_AC_BASH="$BASH" "$PY" -I -X utf8 "$AC_SCRIPT" "$(crew_native_path "$PWD")" \
    "$SESSION" "$SOURCE" "$RESUME" "$DRY_RUN" "$FORCE" && exit 0

# Could not tell: said, never silent, and only where `.crew/` already is.
[ -d .crew ] || exit 0
if [ "$RESUME" -eq 1 ]; then
  WHY="auto-resume: could not read the resume plan from crew_autocycle.py"
  echo "autoresume: refused - ${WHY#auto-resume: }"
else
  WHY="could not read the plan from crew_autocycle.py"
fi
printf '%s\trefusing - %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$WHY" >> .crew/.autoclear.log 2>/dev/null
echo "autoclear: refusing - $WHY" >&2
exit 0
