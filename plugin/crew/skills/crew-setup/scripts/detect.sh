#!/usr/bin/env bash
# Reports what a repo already has. Read-only. The report itself is detect.py,
# beside this file. This finds that file and a python, says so when either is
# missing, and answers what only bash can: which tools it would run.

# Found before the cd below, because $0 may be relative.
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

cd "${CLAUDE_PROJECT_DIR:-.}" || exit 1

if [ ! -f "$HERE/detect.py" ]; then
  echo "detect: detect.py is not beside this script (looked in '$HERE') - nothing was detected. Reinstall the crew plugin." >&2
  exit 1
fi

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
    PY="${PROBE#* }"
    PY="${PY:-$candidate}"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "detect: no working python 3.6 or later found (tried python3, python, py) - nothing was detected. Install one, or run this from a shell that has it." >&2
  exit 1
fi

BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo 'not a git repo')"
TOOLS=()
for tool in codex ruff tflint terraform-docs phpstan pwsh mmdc aws az uvx; do
  command -v "$tool" >/dev/null && TOOLS+=("$tool")
done
[ -d "$HOME/.claude/skills/find-skills" ] && TOOLS+=(find-skills)

# A signal that ends this script must end the python too. Elsewhere python takes
# over this pid. A native Windows python cannot, so there this bash stays in
# `wait`, which a signal ends at once, and python stops when the Windows pid it is
# given is gone. The `+` form is for bash before 4.4, where an empty array is unset.
case "$PROBE" in
  nt*)
    WINPID=""
    [ -r "/proc/$$/winpid" ] && read -r WINPID < "/proc/$$/winpid"
    "$PY" -I "$HERE/detect.py" < <(printf '%s\0' "$WINPID" "$BRANCH" ${TOOLS[@]+"${TOOLS[@]}"}) &
    wait "$!"
    exit $?
    ;;
esac
exec "$PY" -I "$HERE/detect.py" < <(printf '%s\0' "" "$BRANCH" ${TOOLS[@]+"${TOOLS[@]}"})
