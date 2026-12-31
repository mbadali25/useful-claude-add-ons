#!/usr/bin/env bash
# vault-hook.sh <session-start|post-tool-use|session-end|pre-compact>
#
# The launcher behind all four vault hooks (CLDDEV-360). It finds a Python,
# runs vault_hook.py with it, and turns that file's private exit codes into the
# hook's: 90 (finished) is 0, and 91 (violation) is 2 for post-tool-use only.
# Any other status means the hook did not run to its end. It is reported and
# never blocks: a 0 can come from a Windows Store stub that did nothing, and a 2
# from a Python that could not open the file.
#
# Fails open on purpose. PostToolUse runs after the write, so blocking could only
# report a violation nobody checked for, and the other events cannot be blocked
# to any use. What did not run is always said, never silent.
#
# Not shared with crew: the two plugins are installed separately, so there is no
# path to source. Must run on bash 3.2 (macOS), which also cannot parse a `case`
# or an apostrophe in a comment inside `$( )`; _vault_hook_bounded is a function
# for that reason.

EVENT="${1:-}"
SEARCH=6
LIMIT=14
case "$EVENT" in
  # registered with 10 seconds; the others with 15
  session-start) MISSED="bridge status did not run this session"; SEARCH=8; LIMIT=9 ;;
  post-tool-use) MISSED="this write was NOT checked against the vault contract" ;;
  session-end|pre-compact) MISSED="this session was NOT captured" ;;
  *)
    echo "obsidian-vault vault-hook.sh: unknown event '$EVENT' - nothing ran." >&2
    exit 0 ;;
esac

# `pwd -W` is Git Bash's own option for the Windows form (C:/...). A native
# Python can open that as it is; the /c/... form only works while MSYS rewrites
# arguments, which MSYS_NO_PATHCONV=1 turns off. Other shells reject the option.
_src="${BASH_SOURCE[0]}"
case "$_src" in */*) _src="${_src%/*}" ;; *) _src=. ;; esac
DIR=$(CDPATH='' cd -- "$_src" && { pwd -W 2>/dev/null || pwd; })

# The hook input, kept on fd 4 so that no probe can read it.
{ exec 4<&0; } 2>/dev/null || exec 4</dev/null

# Run "$@" for at most $1 seconds and print the first line of its output. Its
# status is returned. Call it inside `$( )`.
#
# `set -m` gives the command its own process group, so a timeout ends its
# children too; under MSYS a native child is outside that group and `taskkill
# /T` takes the Windows tree. `timeout` is absent on Git Bash and macOS.
# The watchdog waits in the builtin `read -t` for the word `done`. Only that word
# stands it down: bash 3.2 answers a timed-out read with 1, as it does an end of
# input. Nothing is killed after a normal finish: a SIGKILL sent there, on every
# call, could end the hook's own bash on Windows (crew's L-1512, here L-1516).
# The output goes through a reader, so a child left behind holding it cannot keep
# the caller waiting; every hook answers with one line of JSON or nothing. That
# line must end in a newline: bash 3.2 drops an unfinished one on a timeout.
_vault_hook_bounded() {
  local limit="$1" pid status line winpid
  shift
  set -m
  # `<&0` is not a no-op: without it bash gives a background command /dev/null
  "$@" <&0 > >(
    line=
    IFS= read -r -t "$limit" line
    printf '%s\n' "$line"
  ) &
  pid=$!
  set +m
  exec 3> >(
    {
      line=
      read -r -t "$limit" line
      [ "$line" = "done" ] && exit 0
      if [ -r "/proc/$pid/winpid" ] && read -r winpid < "/proc/$pid/winpid"; then
        MSYS2_ARG_CONV_EXCL='*' taskkill /F /T /PID "$winpid"
      fi
      kill -9 -- "-$pid" || kill -9 "$pid"
    } >/dev/null 2>&1
  )
  wait "$pid" 2>/dev/null
  status=$?
  trap '' PIPE
  echo "done" >&3 2>/dev/null
  exec 3>&-
  return "$status"
}

VAULT_HOOK_PY=""
VAULT_HOOK_REJECTED=""

_vault_hook_reject() {
  VAULT_HOOK_REJECTED="${VAULT_HOOK_REJECTED}${VAULT_HOOK_REJECTED:+; }$1"
}

# The full search, at most $1 seconds: EVERY match on PATH of python3, python
# and py is executed before it is believed, and where it is installed never
# decides (a rule against WindowsApps once discarded working aliases). A
# candidate must answer with a token chosen here, Python 3.8 or later, CPython or
# PyPy, and an executable that exists.
_vault_hook_resolve_python() {
  local deadline=$((SECONDS + ${1:-8})) name candidate left probe answer major minor impl real
  VAULT_HOOK_PY=""
  VAULT_HOOK_REJECTED=""
  for name in python3 python py; do
    while IFS= read -r candidate; do
      [ -n "$candidate" ] || continue
      # What is left of the search bounds this candidate, not a flat 3 seconds.
      left=$((deadline - SECONDS))
      if [ "$left" -le 0 ]; then
        _vault_hook_reject "PATH walk stopped: the search time was used up before every candidate could be tried"
        break 2
      fi
      [ "$left" -le 3 ] || left=3
      probe=$(_vault_hook_bounded "$left" "$candidate" -I -c 'import sys; v = sys.version_info; sys.stdout.write("vault-hook-python:" + "%d:%d:%s:" % (v[0], v[1], sys.implementation.name) + sys.executable + "\n")' </dev/null 2>/dev/null) || {
        _vault_hook_reject "$candidate (ran, but exited nonzero or did not finish within ${left}s instead of answering the interpreter probe)"
        continue; }
      case "$probe" in
        vault-hook-python:*) answer="${probe#vault-hook-python:}" ;;
        *)
          _vault_hook_reject "$candidate (ran, but did not answer the interpreter probe)"
          continue ;;
      esac
      major="${answer%%:*}"; answer="${answer#*:}"
      minor="${answer%%:*}"; answer="${answer#*:}"
      impl="${answer%%:*}"; real="${answer#*:}"
      real=${real%$'\r'}
      case "$major:$minor" in
        *[!0-9:]*|:*|*:)
          _vault_hook_reject "$candidate (answered the probe without a version, implementation and executable)"
          continue ;;
      esac
      if [ "$major" -lt 3 ] || { [ "$major" -eq 3 ] && [ "$minor" -lt 8 ]; }; then
        _vault_hook_reject "$candidate (answered the probe as Python $major.$minor; 3.8 or later is required)"
        continue
      fi
      case "$impl" in
        cpython|pypy) ;;
        *)
          _vault_hook_reject "$candidate (answered the probe as implementation '$impl', not cpython or pypy)"
          continue ;;
      esac
      # Git Bash and Cygwin run C:/... as it is. Anywhere else that form would be
      # a path relative to the user's project, so it is refused.
      case "$real" in
        /*) ;;
        [A-Za-z]:[\\/]*)
          real="${real//\\//}"
          case "${OSTYPE:-}" in msys*|cygwin*) ;; *) real="" ;; esac ;;
        *) real="" ;;
      esac
      if [ -z "$real" ] || [ ! -x "$real" ]; then
        _vault_hook_reject "$candidate (answered the probe with a sys.executable that is empty or does not exist here: ${answer#*:})"
        continue
      fi
      # Not $candidate: it may be a shim, and the probe has paid for the answer.
      VAULT_HOOK_PY="$real"
      return 0
    done < <(type -aP "$name" 2>/dev/null)
  done
  return 1
}

# Run the hook with interpreter $2 for at most $1 seconds. Exits this script when
# the hook finished; returns its status when it did not. -I keeps the project
# folder off the import path and ignores PYTHON* variables, so UTF-8 mode is an
# option here.
_vault_hook_run() {
  local out status
  out=$(_vault_hook_bounded "$1" "$2" -I -X utf8 "$DIR/vault_hook.py" "$EVENT" <&4)
  status=$?
  if [ "$status" -eq 90 ]; then
    [ -z "$out" ] || printf '%s\n' "$out"
    exit 0
  fi
  if [ "$status" -eq 91 ] && [ "$EVENT" = post-tool-use ]; then
    exit 2
  fi
  return "$status"
}

# The fast route: the first python3 on PATH, unproven. 90 or 91 is the proof.
# Otherwise the search below runs once. The first try may have used up the
# input; the hook then says the write was not checked, never that it is clean.
# session-start runs once and may take seconds, so it always searches.
if [ "$EVENT" != session-start ]; then
  first=$(type -P python3) && [ -n "$first" ] && _vault_hook_run 4 "$first"
fi

if ! _vault_hook_resolve_python "$SEARCH"; then
  if [ -n "$VAULT_HOOK_REJECTED" ]; then
    why="python was found on PATH but no candidate is a usable interpreter"
    echo "obsidian-vault vault-hook.sh: $why [$VAULT_HOOK_REJECTED] - $MISSED." >&2
  else
    why="no python3/python/py interpreter found on PATH"
    echo "obsidian-vault vault-hook.sh: $why - $MISSED." >&2
  fi
  # Shown once a session. Fixed text: a candidate's path would need JSON escaping.
  if [ "$EVENT" = session-start ]; then
    printf '{"systemMessage":"obsidian-vault: %s. Install Python 3.8 or later. Until then vault writes are not checked and sessions are not captured."}\n' "$why"
  fi
  exit 0
fi

left=$((LIMIT - SECONDS))
[ "$left" -ge 1 ] || left=1
_vault_hook_run "$left" "$VAULT_HOOK_PY"
status=$?
echo "obsidian-vault vault-hook.sh: the interpreter ($VAULT_HOOK_PY) did not finish the hook (exit $status) - $MISSED." >&2
if [ "$EVENT" = post-tool-use ]; then
  printf '{"systemMessage":"obsidian-vault: Python did not finish the vault check (exit %s) - %s."}\n' "$status" "$MISSED"
fi
exit 0
