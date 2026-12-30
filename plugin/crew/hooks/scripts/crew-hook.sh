#!/usr/bin/env bash
#
# crew-hook.sh <Event> [--harness codex]: the POSIX launcher behind every crew
# hook registration (L-0727). hooks.json registers this once per event; it runs
# crew_hook.py, which picks the event's hook scripts, runs them concurrently and
# merges their results (see crew_hook.py).
#
# This launcher SUPERVISES crew_hook.py, it does not `exec` it. It asks for a
# proof (CREW_HOOK_PROOF) and believes exit 60 (allow) and 62 (block); a plain
# 0 or 2 can come from a program that is not python, so it stands only once that
# program has proved to be one. Anything else (an import error, a syntax error, a signal, the
# deadline) means the dispatcher never reached a decision, and PreToolUse,
# UserPromptSubmit and Stop are events where a hook may block: in an ARMED repo
# that is exit 2 with a named reason, otherwise exit 0 (spec A7, B8). One
# deadline, taken here and exported as CREW_HOOK_DEADLINE (epoch ms), covers the
# python probe, the stdin read, the children and the cleanup; it is the
# registration timeout in hooks.json minus 5 s, so the launcher refuses itself
# before the outer timeout turns a fault into an allow.
#
# On Windows this is the single registration too (crew 1.3.60). hooks.json no longer registers
# crew-hook.ps1 for Claude Code: a `shell: powershell` hook costs about 0.4 s of PowerShell start-up plus
# its python probe before any hook runs, against about 0.12 s for Git Bash, and registering both ran every
# guard twice. Git Bash is the shell Claude Code itself needs on Windows, and the dispatcher already needs
# it for the `.sh` rows it does not run directly. crew-hook.ps1 stays for Codex's `commandWindows`. Nothing
# here stands the guards down by the OS, the environment or the shell's build triple (L-0850).
#
# PYTHON IS REQUIRED (CLDDEV-338, owner decision 2026-12-29). With no working python crew does not run:
# this launcher runs no hook, refuses nothing, and says that Python is required with the command that
# installs it (`_python_required`). That is only for a python that is not there or does not work, which
# `crew_py_answer` decides by exit status. A dispatcher that started and then failed, and a python that
# did not answer in time or could not be started, are faults (`_fail`).
_src="${BASH_SOURCE[0]}"
case "$_src" in
  */*) DIR="$(cd "${_src%/*}" && pwd)" ;;
  *) DIR="$(pwd)" ;;
esac

EVENT="${1:-}"
HARNESS=claude
if [ "${2:-}" = "--harness" ]; then
  HARNESS="${3:-claude}"
fi

# Registration timeout (s) per event, from hooks.json: the largest hook in the
# event plus 10. A test asserts this equals crew_hook.event_timeout.
case "$EVENT" in
  SessionStart|PreToolUse) TIMEOUT=30 ;;
  UserPromptSubmit) TIMEOUT=40 ;;
  PostToolUse) TIMEOUT=20 ;;
  SubagentStart|Notification) TIMEOUT=25 ;;
  PreCompact) TIMEOUT=40 ;;
  Stop) TIMEOUT=610 ;;
  *) exit 0 ;;
esac

# printf's %(...)T is a builtin (bash 4.2+); `date` is the fallback, a fork.
printf -v START_S '%(%s)T' -1 2>/dev/null || START_S=$(date +%s 2>/dev/null) || START_S=0
DEADLINE_MS=$(( (START_S + TIMEOUT - 5) * 1000 ))
# An inherited deadline may only bring the deadline forward (the fault tests).
case "${CREW_HOOK_DEADLINE:-}" in
  ''|*[!0-9]*) ;;
  *) [ "$CREW_HOOK_DEADLINE" -lt "$DEADLINE_MS" ] && DEADLINE_MS="$CREW_HOOK_DEADLINE" ;;
esac
export CREW_HOOK_DEADLINE="$DEADLINE_MS"

_blocking_event() {
  case "$EVENT" in PreToolUse|UserPromptSubmit|Stop) return 0 ;; esac
  return 1
}

# Exists, or cannot be told: a path that is absent while the nearest ancestor
# that does exist cannot be searched is "could not stat", which counts as there.
_present() {
  [ -e "$1" ] || [ -L "$1" ] && return 0
  local p
  p=$(dirname "$1")
  while [ ! -e "$p" ] && [ "$p" != "/" ] && [ "$p" != "." ]; do
    p=$(dirname "$p")
  done
  [ -d "$p" ] && [ -x "$p" ] && return 1
  return 0
}

# A superset of crew_hook.armed(): true when any crew config could govern this
# repo, or when that cannot be told. tests/test_crew_hook_faults.py asserts
# that every case armed() calls armed, this calls armed too.
CREW_CONFIG_NAMES="config.json crew.json"

_armed() {
  local root="${CLAUDE_PROJECT_DIR:-$PWD}"
  [ -n "$root" ] && [ -d "$root" ] || return 0
  # with no HOME the global config cannot be looked for: could not tell
  [ -n "${HOME:-}" ] || return 0
  local path crewdir="$root/.crew"
  # the config files are looked for by name under the .crew directory, not by a path spelled out here: no hook
  # script names its own config path (tests/test_worktree_config_shell.py); the resolver is the
  # dispatcher's (crew_common.repo_config_dir), and this is only its superset
  for path in "$crewdir/${CREW_CONFIG_NAMES%% *}" "$crewdir/${CREW_CONFIG_NAMES##* }" "$crewdir" "$root/.git" \
              "$HOME/.claude/crew/${CREW_CONFIG_NAMES%% *}"; do
    case "$path" in
      */.git)
        # a directory .git is an ordinary repo; a FILE is a linked worktree (it
        # may inherit the main checkout's config), and an unreadable one is
        # "could not tell"
        [ -f "$path" ] && return 0
        [ -d "$path" ] && continue
        _present "$path" && return 0
        ;;
      *) _present "$path" && return 0 ;;
    esac
  done
  return 1
}

# A Stop that is already a continuation is never refused again (verify-gate.sh's own rule), or a fault that
# stays would hold the session in a loop. Bounded, because stdin may never close; a payload the dispatcher
# has already read cannot be asked, and refuses as before.
_stop_continues() {
  [ "$EVENT" = Stop ] || return 1
  local payload=""
  IFS= read -r -t 1 -d '' payload <&3 || :
  [[ $payload =~ \"stop_hook_active\"[[:space:]]*:[[:space:]]*true ]]
}

_fail() {
  if _blocking_event && _armed; then
    if _stop_continues; then
      echo "crew-hook: $1; this Stop is already a continuation, so nothing is blocked." >&2
      exit 0
    fi
    echo "crew-hook: $1; failing closed (armed repo)." >&2
    exit 2
  fi
  echo "crew-hook: $1; the repo is not armed, or this event cannot block, so nothing is blocked." >&2
  exit 0
}

# --- no python: say so, and get out of the way -------------------------------
# The install command names the system's own package manager; never a download piped to a shell. The
# text holds no double quote and no backslash, so it needs no JSON escaping.
_install_python() {
  case "${OSTYPE:-}" in
    msys*|cygwin*) echo "winget install -e --id Python.Python.3.13" ;;
    darwin*) echo "brew install python3" ;;
    *)
      if type -P apt-get >/dev/null 2>&1; then echo "sudo apt-get install -y python3"
      elif type -P dnf >/dev/null 2>&1; then echo "sudo dnf install -y python3"
      elif type -P brew >/dev/null 2>&1; then echo "brew install python3"
      else echo ""
      fi ;;
  esac
}

_python_required() {
  local how text
  how=$(_install_python)
  if [ -n "$how" ]; then how="Install it now with: $how"; else how="Install it now with this system's package manager"; fi
  text="crew: Python 3.8 or later is required and no working one was found, so crew is not running and checked nothing. $how - then start a new session. This repeats until Python works."
  # let the harness finish writing the payload; bounded, because stdin may never close
  IFS= read -r -t 1 -d '' _ <&3 || :
  # systemMessage is shown to the user on every event; additionalContext reaches Claude on these three
  case "$EVENT" in
    SessionStart|UserPromptSubmit|SubagentStart)
      printf '{"systemMessage": "%s", "hookSpecificOutput": {"hookEventName": "%s", "additionalContext": "%s"}}\n' \
        "$text" "$EVENT" "$text" ;;
    *) printf '{"systemMessage": "%s"}\n' "$text" ;;
  esac
  exit 0
}

# Kill `$2...` after `$1` seconds unless the watchdog is stopped first. Sets WATCHDOG
# to the watchdog's pid; stop it with `_unwatch`. The TERM trap is set BEFORE the sleeper
# starts and ends it through the job table (`jobs -p`), which has it from the fork, so a
# stop that arrives at once cannot orphan it; the sleeper holds none of the launcher's pipes.
_watchdog() {
  local secs="$1"
  shift
  local victims="$*"
  (
    trap 'kill $(jobs -p) 2>/dev/null; exit 0' TERM
    sleep "$secs" >/dev/null 2>&1 &
    wait $!
    # shellcheck disable=SC2086
    kill -KILL $victims 2>/dev/null
  ) &
  WATCHDOG=$!
}

_unwatch() {
  kill "$WATCHDOG" 2>/dev/null
  wait "$WATCHDOG" 2>/dev/null
}

_remaining_s() {
  local now_s
  printf -v now_s '%(%s)T' -1 2>/dev/null || now_s=$(date +%s 2>/dev/null) || now_s=0
  echo $(( DEADLINE_MS / 1000 - now_s ))
}

# BEGIN CREW_PY_ANSWER
# Which PATH candidate runs Python 3.8+ code, decided by its exit status alone (71 yes, 72 an older
# python): what it prints and the path it sits under say nothing. crew_py_answer echoes the candidate
# and returns 0; it returns 1 when every candidate answered and none is such a python (or there is
# none), and 2 when that cannot be told: a candidate ran out of time, died by a signal or could not be
# started, or this shell can start no process.
_crew_py_ask() { # candidate, seconds, interpreter flags: 0 yes, 1 no, 2 could not tell, 3 out of time
  local candidate=$1 bound=$2 began=$SECONDS status line="" interp
  shift 2
  [ "$bound" -gt 0 ] || return 3
  (
    set -m
    "$candidate" "$@" -c 'import sys; sys.exit(71 if sys.version_info >= (3, 8) else 72)' </dev/null >/dev/null 2>&1 3>&- &
    pid=$!
    set +m
    exec 4> >(
      {
        read -r -t "$bound" line
        [ "$line" = "done" ] && exit 0
        if [ -r "/proc/$pid/winpid" ] && read -r winpid < "/proc/$pid/winpid"; then
          MSYS2_ARG_CONV_EXCL='*' taskkill /F /T /PID "$winpid"
        fi
        kill -9 -- "-$pid" || kill -9 "$pid"
      } >/dev/null 2>&1
    )
    wait "$pid"
    status=$?
    trap '' PIPE
    echo "done" >&4
    exit "$status"
  ) 2>/dev/null
  status=$?
  [ "$status" -eq 71 ] && return 0
  # a native Windows process killed at the bound answers 1, so the clock is asked before the status
  [ $(( SECONDS - began )) -lt "$bound" ] || return 3
  [ "$status" -lt 126 ] || [ "$status" -eq 127 ] && return 1
  [ "$status" -eq 126 ] || return 2
  # 126 is the shell's "could not start it": a locked or refused file says nothing about python, but a
  # script whose interpreter is gone is broken (an older bash answers 126 for it, a newer one 127)
  IFS= read -r line 2>/dev/null <"$candidate" || :
  case "$line" in
    '#!'*)
      read -r interp _ <<<"${line#??}"
      [ -n "$interp" ] && [ ! -e "$interp" ] && return 1 ;;
  esac
  return 2
}

crew_py_answer() {
  local candidate flag left status unknown="" late="" deadline=$(( SECONDS + 10 ))
  # -I first, as crew_py asks; then, when none answered yes, without it: for a python that needs its
  # environment to start, or one whose first start was cut short
  for flag in -I ""; do
    [ -z "$late" ] || break
    while IFS= read -r candidate; do
      [ -n "$candidate" ] || continue
      left=$(( deadline - SECONDS ))
      [ "$left" -le 6 ] || left=6
      _crew_py_ask "$candidate" "$left" ${flag:+"$flag"}
      status=$?
      case "$status" in
        0) printf '%s\n' "$candidate"; return 0 ;;
        1) ;;
        2) unknown=1 ;;
        *) late=1 ;;
      esac
    done < <(type -ap python3 python py 2>/dev/null)
  done
  [ -z "$unknown$late" ] && [ "$("${BASH:-bash}" -c 'echo up' 2>/dev/null)" = up ] && return 1
  return 2
}
# END CREW_PY_ANSWER

exec 3<&0

# Run the dispatcher under `$1` and set STATUS. The launcher SUPERVISES it: a
# watchdog kills it 2 s AFTER the deadline, so the dispatcher's own deadline
# handling (which names the cause) wins the race; the watchdog is for a
# dispatcher that cannot run its own handling at all, and stays inside the outer
# timeout by 3 s.
#
# CREW_HOOK_PROOF asks crew_hook.py to answer 60 for 0 and 62 for 2. A program that is not python can exit
# 0 or 2 as well, so only those two prove that the dispatcher ran and decided.
_dispatch() {
  local remaining
  remaining=$(_remaining_s)
  [ "$remaining" -gt 0 ] || _fail "the python probe used the whole deadline"
  [ -f "$DIR/crew_hook.py" ] || _fail "crew_hook.py is missing at $DIR"
  local args=("$EVENT")
  [ "$HARNESS" = codex ] && args+=(--harness codex)
  # CREW_PYTHON exports the interpreter this launcher resolved for the guards the dispatcher starts;
  # nothing reads it yet (PR B makes crew_py_strict consume it). CREW_HOOK_POSIX_TMP tells the dispatcher
  # where THIS bash's /tmp is: the MSYS runtime rewrites the value to the Windows directory on the way into
  # a native python (no fork), and python cannot derive it. Without it the Stop audit keeps its wrapper.
  CREW_PYTHON="$1" PYTHONUTF8=1 CREW_HOOK_PROOF=1 CREW_HOOK_RETRY="$RETRY" PYTHONIOENCODING=utf-8 CREW_HOOK_POSIX_TMP=/tmp "$1" "$DIR/crew_hook.py" "${args[@]}" <&3 &
  local pypid=$!
  _watchdog "$((remaining + 2))" "$pypid"
  wait "$pypid"
  STATUS=$?
  _unwatch
}

# Fast path: the first python3 on PATH, run as it is; proving a python first costs a start of its own.
# 60 and 62 are decisions. 120 (python could not flush its output as it ended), a signal and the deadline
# (128 and up) come after the dispatcher may have run hooks, so they are faults. 1, 49, 126 and 127 are a
# program that never got to the dispatcher (a shim, a syntax or import error, a locked file, or the
# Windows Store "python3" stub, which answers 9009, 49 to a shell, MEASURED on Windows 11, and is first on
# some PATHs while a real python sits further down): the walk below asks every candidate. Any other
# answer is asked about: from a python it is the dispatcher's own (a wrapper may have dropped
# CREW_HOOK_PROOF), so 0 and 2 stand and the rest is a fault; from anything else it means nothing.
STATUS=
RETRY=
FAST=$(type -P python3 2>/dev/null) || FAST=""
if [ -n "$FAST" ]; then
  _dispatch "$FAST"
  case "$STATUS" in
    60) exit 0 ;;
    62) exit 2 ;;
  esac
  if [ "$STATUS" -eq 120 ] || [ "$STATUS" -ge 128 ]; then _fail "crew_hook.py failed (exit $STATUS)"; fi
  case "$STATUS" in
    1|49|126|127) ;;
    *)
      if _crew_py_ask "$FAST" 6 -I || _crew_py_ask "$FAST" 6; then
        case "$STATUS" in 0|2) exit "$STATUS" ;; esac
        _fail "crew_hook.py failed (exit $STATUS)"
      fi ;;
  esac
  # the payload may have been read by what just ran, so the next dispatcher must not judge an empty one
  RETRY=1
fi

PY=$(crew_py_answer </dev/null)
case $? in
  0) ;;
  1) _python_required ;;
  *) _fail "could not tell whether python works (its check ran out of time, or it could not be started)" ;;
esac
_dispatch "$PY"
# this python was proven above, so a plain 0 or 2 is its answer too
case "$STATUS" in
  0|60) exit 0 ;;
  2|62) exit 2 ;;
esac
_fail "crew_hook.py failed (exit $STATUS)"
