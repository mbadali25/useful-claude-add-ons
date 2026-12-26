#!/usr/bin/env bash
# Detects OS, WSL variant, and available toolchain. Read-only. Emits JSON. The
# report itself is platform_facts.py, beside this file. This finds that file and
# a python, says so when either is missing, and answers what only bash can: which
# tools it would run.

SELF="$0"
# On Git Bash $0 can carry backslashes.
case "${OSTYPE:-}" in msys*|cygwin*) SELF="${SELF//\\//}" ;; esac
case "$SELF" in */*) ;; *) SELF="./$SELF" ;; esac
# One link at a time: `readlink -f` is missing from older macOS.
while [ -L "$SELF" ]; do
  LINK=$(readlink "$SELF") || break
  case "$LINK" in /*) SELF="$LINK" ;; *) SELF="${SELF%/*}/$LINK" ;; esac
done
# `pwd -W` gives the C:/ form, which a native python opens even with MSYS path
# conversion off. No other bash has -W.
HERE=$(CDPATH='' cd -- "${SELF%/*}/" 2>/dev/null && { pwd -W 2>/dev/null || pwd; })

if [ ! -f "$HERE/platform_facts.py" ]; then
  echo "platform: platform_facts.py is not beside this script (looked in '$HERE') - nothing was detected. Reinstall the crew plugin." >&2
  exit 1
fi

UNAME=$(uname -s 2>/dev/null) || true

# Started, not only found: on Windows `python3` can be a stub that offers the
# Store. Each says where it really is, and that is run: `python3` can be a bash
# script (pyenv), and what BASH_ENV prints would then land in the report. Hence
# also the last line only. -I on both runs: with an empty or relative entry in
# PYTHONPATH, python would load modules out of the repo being looked at.
PY=""
for candidate in python3 python py; do
  if PROBE=$("$candidate" -I -c 'import os, sys
if sys.version_info < (3, 6): sys.exit(1)
sys.stdout.buffer.write(os.fsencode("\n" + os.name + " " + sys.executable))' 2>/dev/null < /dev/null); then
    PROBE="${PROBE##*$'\n'}"
    # A Windows python reached from WSL cannot see /proc, and would report "wsl": "no".
    case "$UNAME $PROBE" in Linux*" nt "*) continue ;; esac
    PY="${PROBE#* }"
    PY="${PY:-$candidate}"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "platform: no working python 3.6 or later found (tried python3, python, py) - nothing was detected. Install one, or run this from a shell that has it." >&2
  exit 1
fi

# Only what is looked for here is reported, in this order.
TOOLS=()
for tool in git docker jq python3 node npx dotnet php composer terraform aws az psql codex pwsh; do
  if command -v "$tool" >/dev/null 2>&1; then TOOLS+=("$tool=true"); else TOOLS+=("$tool=false"); fi
done

exec "$PY" -I "$HERE/platform_facts.py" bash "$UNAME" "${TOOLS[@]}"
