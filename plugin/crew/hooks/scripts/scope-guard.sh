#!/usr/bin/env bash
#
# PreToolUse plan-approval + scope guard on Write|Edit|MultiEdit|NotebookEdit,
# and the approval-forgery check on Bash|PowerShell. Thin wrapper: the whole
# decision lives in scope_guard.py, so bash and PowerShell cannot drift --
# same shape as role-write-guard.sh.
#
# Exit 0 allows, exit 2 refuses (stderr is the reason). scope_guard.py itself
# only ever exits 0 or 2. Any other status, or no python at all, means nothing
# was judged; that fails CLOSED unless .crew/config.json PROVABLY sets
# `scope.mode` to off (from bash: only an absent file is) -- python resolves a
# corrupt config or an unknown mode to block, so a wrapper that recognised only
# literal block/auto would be the one place those shapes failed open.
# The script's directory without a subshell or `dirname` when the path is
# absolute (the dispatcher starts every guard by its full `D:/...` path): on Git
# Bash each fork is an MSYS process start, and the guards' budget is shared by
# every lane that runs at once. A relative path falls back to the old `cd`.
case "${BASH_SOURCE[0]}" in
  /*|[A-Za-z]:/*) DIR=${BASH_SOURCE[0]%/*} ;;
  *) DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" ;;
esac
. "$DIR/_common.sh"

# The payload is not read here: scope_guard.py reads it from this script's own
# stdin, which it inherits. `INPUT=$(cat)` and `printf | python` cost two MSYS
# process starts on Git Bash, and nothing else in this wrapper reads it.

# BYTE-FOR-BYTE the copy in completion-audit.sh (asserted by the tests).
# True only when `.crew/config.json` PROVABLY leaves the scope hooks off, and
# without python the only proof bash has is that the file is ABSENT. bash has
# no JSON parser: a crude reader here once passed `{"scope":{"mode":"off"},}`,
# which python reads as corrupt and therefore block. So a config that exists
# is never provably off from bash, whatever it says -- with no usable python,
# a present config blocks writes and the Stop until python is available.
_scope_provably_off() {
  # L-0681: the resolved file (T-0096's crew_repo_config_dir), the one
  # scope_guard.py reads; `unknown` (git could not tell) is never proof.
  crew_repo_config_dir "${CLAUDE_PROJECT_DIR:-$PWD}"
  [ "$CREW_CFG_SOURCE" = unknown ] && return 1
  local cfg="$CREW_CFG_DIR/config.json"
  [ -e "$cfg" ] || [ -L "$cfg" ] || return 0
  return 1
}

PY=$(crew_py_strict) || {
  if _scope_provably_off; then
    echo "scope-guard: no usable python - not judged (scope.mode is off)." >&2
    exit 0
  fi
  echo "SCOPE GUARD: no usable python - cannot judge this call; failing closed because .crew/config.json does not provably set scope.mode off." >&2
  exit 2
}

if crew_py_script "$DIR/scope_guard.py" GUARD_PY; then
  PYTHONUTF8=1 PYTHONIOENCODING=utf-8 "$PY" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$GUARD_PY"
  status=$?
else
  status=1
fi

if [ "$status" -ne 0 ] && [ "$status" -ne 2 ]; then
  if _scope_provably_off; then
    echo "scope-guard: scope_guard.py did not run to a decision (exit $status); not judged (scope.mode is off)." >&2
    exit 0
  fi
  echo "SCOPE GUARD: scope_guard.py did not run to a decision (exit $status); failing closed because .crew/config.json does not provably set scope.mode off." >&2
  exit 2
fi
exit "$status"
