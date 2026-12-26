#!/usr/bin/env bash
# Runs the crew plugin's `claude plugin eval` suite under plugin/crew/evals/.
# Matched pair of scripts/run-plugin-evals.ps1. The runner itself, and what it
# promises, is run_plugin_evals.py beside this file. This finds that file and a
# python, says so when either is missing, and answers what only bash can: which
# `claude` it would run, and how Git Bash's paths read outside it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLUGIN_DIR="${EVAL_PLUGIN_DIR:-$REPO_ROOT/plugin/crew}"
OUT_DIR="${EVAL_OUTPUT_DIR:-$REPO_ROOT/.work/plugin-evals}"
RUNNER="$REPO_ROOT/scripts/run_plugin_evals.py"

if [ ! -f "$RUNNER" ]; then
  echo "run-plugin-evals: $RUNNER is missing - no case was run" >&2
  exit 1
fi

# Asked a question, not only found: on Windows `python3` can be a stub that
# offers the Store, and it can sit in front of a python that works.
PY=""
while IFS= read -r candidate; do
  kind="$("$candidate" -I -c 'import os, sys; sys.version_info < (3, 6) and sys.exit(1); os.write(1, ("<%s>" % os.name).encode())' 2>/dev/null </dev/null)" || kind=""
  case "$kind" in *"<nt>"*|*"<posix>"*) PY="$candidate"; break ;; esac
done < <(type -aP python3 python py || true)
if [ -z "$PY" ]; then
  echo "run-plugin-evals: no working python 3.6 or later found (tried python3, python, py) - no case was run" >&2
  exit 1
fi

CLAUDE_BIN="$(command -v claude || true)"

# A variable goes as "=value", or empty when unset: python's own copy may differ.
case "$kind" in
  *"<nt>"*)
    # A native python needs C:/ paths. MSYS would rewrite the arguments itself,
    # but then the messages could not name a path the way this shell shows it.
    native() { case "$1" in /*) cygpath -m "$1" ;; *) printf '%s\n' "$1" ;; esac; }
    winpid=0
    if [ -r "/proc/$$/winpid" ]; then read -r winpid <"/proc/$$/winpid"; fi
    arg_conv="${MSYS2_ARG_CONV_EXCL+=$MSYS2_ARG_CONV_EXCL}"
    code=0
    MSYS2_ARG_CONV_EXCL='*' "$PY" -I "$(native "$RUNNER")" sh "--parent=$winpid" \
      "--arg-conv=$arg_conv" "--claude=$(native "$CLAUDE_BIN")" \
      "--shown-claude=$CLAUDE_BIN" "--env=$(native /usr/bin/env.exe)" \
      "--plugin-dir=$(native "$PLUGIN_DIR")" "--shown-plugin-dir=$PLUGIN_DIR" \
      "--out-dir=$(native "$OUT_DIR")" || code=$?
    exit "$code"
    ;;
esac
exec "$PY" -I "$RUNNER" sh "--lc-ctype=${LC_CTYPE+=$LC_CTYPE}" \
  "--claude=$CLAUDE_BIN" "--shown-claude=$CLAUDE_BIN" \
  "--plugin-dir=$PLUGIN_DIR" "--shown-plugin-dir=$PLUGIN_DIR" "--out-dir=$OUT_DIR"
