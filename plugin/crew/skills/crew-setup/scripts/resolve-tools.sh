#!/usr/bin/env bash
#
# Resolve how to invoke each tool this repo's checks depend on, on THIS machine.
#
# platform.sh reports what you are running on. This answers the question that
# actually blocks work: the map says `terraform validate`, but is terraform on
# this shell's PATH, is it only inside WSL, or is it nowhere?
#
# Resolve once, at setup, and write the resolved command into .crew/verify.json.
# Do NOT branch at runtime: a check that means something different depending on
# which shell launched it is a check nobody can reason about.
#
# The map is read and the table is written by resolve_tools.py, beside this
# file. This finds that file and a python, says so when either is missing, and
# answers what only bash can: whether a tool is on its PATH, here or in WSL.
#
# Usage:
#   bash resolve-tools.sh                 # tools named in .crew/verify.json
#   bash resolve-tools.sh terraform tflint ruff
set -uo pipefail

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

cd "${CLAUDE_PROJECT_DIR:-.}" 2>/dev/null || exit 1

if [ ! -f "$HERE/resolve_tools.py" ]; then
  echo "resolve-tools: resolve_tools.py is not beside this script (looked in '$HERE') - no tool was looked up. Reinstall the crew plugin." >&2
  exit 1
fi

# Started, not only found: on Windows `python3` can be a stub that offers the
# Store. Each says where it really is, and that is run: `python3` can be a bash
# script (pyenv), and what BASH_ENV prints would then land in the table. Hence
# also the last line only. -I on every run: with an empty or relative entry in
# PYTHONPATH, python would load modules out of the repo being looked at.
PY=""
for candidate in python3 python py; do
  if PROBE=$("$candidate" -I -c 'import os, sys
if sys.version_info < (3, 6): sys.exit(1)
sys.stdout.buffer.write(os.fsencode("\n" + sys.executable))' 2>/dev/null < /dev/null); then
    PY="${PROBE##*$'\n'}"
    PY="${PY:-$candidate}"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "resolve-tools: no working python 3.6 or later found (tried python3, python, py) - no tool was looked up. Install one, or run this from a shell that has it." >&2
  exit 1
fi

TOOLS="$*"
if [ -z "$TOOLS" ]; then
  if [ -f .crew/verify.json ]; then
    # First bare word of every command in every `run` / environment list.
    #
    # stderr is NOT redirected to /dev/null here any more. It used to be, and
    # that is what turned an unreadable map into "nothing to resolve": the
    # named refusal below would have gone to the same place as a traceback.
    #
    # -I: standard library only, never a file of the repo being inspected.
    # -X utf8: a tool name may hold any character, whatever the code page.
    TOOLS=$("$PY" -I -X utf8 "$HERE/resolve_tools.py" names)
    PY_STATUS=$?
    # Exit 4 is the ONLY status meaning "the map names a command crew cannot
    # represent"; the PARSE_ERROR above says which entry. Fail closed rather
    # than print a tool table derived from junk tokens - the table is what a
    # user pastes back into verify.json, so a wrong row here becomes a wrong
    # rule there. Any other non-zero status means the scan itself failed,
    # which is not "nothing to resolve" either.
    if [ "$PY_STATUS" -eq 4 ]; then
      echo "resolve-tools: refusing to resolve tools from .crew/verify.json - it names a command crew cannot represent (see the PARSE_ERROR above). Fix that entry first; verify-gate.sh refuses the same map." >&2
      exit 2
    elif [ "$PY_STATUS" -ne 0 ]; then
      echo "resolve-tools: could not read the commands in .crew/verify.json (python exited $PY_STATUS, see above), so no tool was looked up" >&2
      exit 2
    fi
  fi
fi
[ -z "$TOOLS" ] && { echo "resolve-tools: nothing to resolve (no args and no .crew/verify.json)" >&2; exit 0; }

# Is WSL reachable from here, and which distro answers?
WSL_OK=0
WSL_DISTRO=""
case "$(uname -s 2>/dev/null)" in
  MINGW*|MSYS*|CYGWIN*)
    if command -v wsl.exe >/dev/null 2>&1 && wsl.exe -e true >/dev/null 2>&1; then
      WSL_OK=1
      WSL_DISTRO=$(wsl.exe -e sh -c 'echo "$WSL_DISTRO_NAME"' 2>/dev/null | tr -d '\r')
      [ -z "$WSL_DISTRO" ] && WSL_DISTRO="default"
    fi
    ;;
esac

# A plain tool name, or a path to one. Spelled out rather than as
# ranges, so no locale can widen it.
is_plain_name() {
  case "$1" in
    ""|-*|*[!ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._+/-]*) return 1 ;;
  esac
}

# The name is an argument to a fixed script, never part of the script's text.
# MSYS_NO_PATHCONV: Git Bash would turn a name like /usr/bin/x into C:/...
in_wsl() {
  # shellcheck disable=SC2016  # expanded by the WSL shell, on purpose
  MSYS_NO_PATHCONV=1 wsl.exe -e sh -lc 'command -v "$1"' sh "$1" >/dev/null 2>&1
}

# A state and a name for each tool, NUL-ended, so no name is split or rewritten
# on the way to python.
RECORDS=()
for t in $TOOLS; do
  if command -v "$t" >/dev/null 2>&1; then
    RECORDS+=(native "$t")
  elif [ "$WSL_OK" -eq 1 ] && ! is_plain_name "$t"; then
    RECORDS+=(unknown "$t")
  elif [ "$WSL_OK" -eq 1 ] && in_wsl "$t"; then
    RECORDS+=(wsl "$t")
  else
    RECORDS+=(missing "$t")
  fi
done

# The `+` form is for bash before 4.4, where an empty array is unset.
"$PY" -I "$HERE/resolve_tools.py" report < <(printf '%s\0' "$WSL_OK" "$WSL_DISTRO" ${RECORDS[@]+"${RECORDS[@]}"})
