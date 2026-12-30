#!/usr/bin/env bash
#
# crew-hook.sh <Event> [--harness codex]: the POSIX launcher behind every crew
# hook registration (L-0727). hooks.json registers this once per event; it runs
# crew_hook.py, which picks the event's hook scripts, runs them concurrently and
# merges their results (see crew_hook.py).
#
# This launcher SUPERVISES crew_hook.py, it does not `exec` it. Exit 0 and 2
# pass through. Anything else (an import error, a syntax error, a signal, the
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
# With no usable python it runs the event's `.sh` scripts directly from the
# static list in `_rows_for` below, in parallel, and combines them by exit code
# (any 2 -> 2) and stdout order. Each script's own no-python fallback then
# decides, exactly as it did when it was registered alone. The list is asserted
# equal to crew_hook.TABLE by tests/test_hooks_json_shape.py.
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

_fail() {
  if _blocking_event && _armed; then
    echo "crew-hook: $1; failing closed (armed repo)." >&2
    exit 2
  fi
  echo "crew-hook: $1; the repo is not armed, or this event cannot block, so nothing is blocked." >&2
  exit 0
}

# BEGIN CREW_PY_INSTALL
# When crew cannot run a Python its guards refuse what they cannot judge, which would also refuse the
# command that installs one. So exactly these commands are let through (CLDDEV-338, owner decision
# 2026-12-30), each compared whole: nothing before, after or inside it may differ.
crew_py_install_listed() {
  case "$1" in
    "winget install -e --id Python.Python.3.13" | "brew install python3" | \
    "sudo apt-get install -y python3" | "apt-get install -y python3" | \
    "sudo dnf install -y python3" | "dnf install -y python3") return 0 ;;
  esac
  return 1
}

# The listed command for this system, or nothing when it has none of these package managers.
crew_py_install_command() {
  local _crew_pi_sudo="sudo "
  [ "${EUID:-1}" = 0 ] && _crew_pi_sudo=""
  case "${OSTYPE:-}" in
    msys*|cygwin*) echo "winget install -e --id Python.Python.3.13" ;;
    darwin*) echo "brew install python3" ;;
    *)
      if type -P apt-get >/dev/null 2>&1; then echo "${_crew_pi_sudo}apt-get install -y python3"
      elif type -P dnf >/dev/null 2>&1; then echo "${_crew_pi_sudo}dnf install -y python3"
      elif type -P brew >/dev/null 2>&1; then echo "brew install python3"
      fi ;;
  esac
}

# What the user and Claude are told. It holds no double quote and no backslash, so it needs no JSON escaping.
crew_py_install_text() {
  local _crew_pi_cmd
  _crew_pi_cmd=$(crew_py_install_command)
  if [ -n "$_crew_pi_cmd" ]; then
    echo "crew: Python 3.8 or later is required and none works here. Install it now with exactly this command, which crew lets through: $_crew_pi_cmd - then start a new session."
  else
    echo "crew: Python 3.8 or later is required and none works here. Install it now with this system's package manager, in a terminal, then start a new session."
  fi
}

# Is the hook payload $1 a Bash or PowerShell call whose whole command is one of the listed ones? Read
# without python, so strictly: each key once and unescaped, the value unescaped, the payload complete.
# Anything else is not recognised, and is refused as it was. The size comes first, so the answer takes the
# same time for a payload of any length.
crew_py_install_call() {
  local _crew_pi_key _crew_pi_val
  [ "${#1}" -le 16384 ] || return 1
  case "$1" in *Python.Python.*|*"install -y python3"*|*"install python3"*) ;; *) return 1 ;; esac
  _crew_pi_val='\}[[:space:]]*$'
  [[ $1 =~ $_crew_pi_val ]] || return 1
  # a key written with an escape could repeat one of the keys below
  _crew_pi_val='"[^"\]*\\[^"]*"[[:space:]]*:'
  [[ $1 =~ $_crew_pi_val ]] && return 1
  for _crew_pi_key in '"tool_input"' '"tool_name"' '"command"'; do
    # not ${1#*key}: its time grows with the square of the distance to the key
    case "$1" in
      *"$_crew_pi_key"*"$_crew_pi_key"*) return 1 ;;
      *"$_crew_pi_key"*) ;;
      *) return 1 ;;
    esac
    [ "$_crew_pi_key" = '"tool_input"' ] && continue
    _crew_pi_val=$_crew_pi_key'[[:space:]]*:[[:space:]]*"([^"\]*)"[[:space:]]*[,}]'
    [[ $1 =~ $_crew_pi_val ]] || return 1
    if [ "$_crew_pi_key" = '"tool_name"' ]; then
      case "${BASH_REMATCH[1]}" in Bash|PowerShell) ;; *) return 1 ;; esac
    else
      crew_py_install_listed "${BASH_REMATCH[1]}" || return 1
    fi
  done
  return 0
}
# END CREW_PY_INSTALL

# SessionStart is answered on stdout, where the user and Claude both see it; stderr elsewhere.
_say_install_python() {
  local text
  text=$(crew_py_install_text)
  if [ "$EVENT" = SessionStart ]; then
    printf '{"systemMessage": "%s", "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "%s"}}\n' "$text" "$text"
  else
    printf '%s\n' "$text" >&2
  fi
}

# Read the payload into the caller's `payload`, at most one character over what crew_py_install_call takes, so
# a long one costs no more than a short one. `$@` is passed to read. Fails on a NUL byte, which no JSON holds.
_read_payload() {
  IFS= read -r "$@" -d '' -n 16385 payload && [ "${#payload}" -lt 16385 ] && return 1
  return 0
}

# A python that exits 103 (a venv whose base is gone), 2 or another status without judging anything also
# leaves crew with no python. The payload is then still unread, which is how that is told from a dispatcher
# that judged the call: an install command is let through, and anything else keeps its answer below.
_when_no_python_runs() {
  local payload=""
  [ "$STATUS" -lt 128 ] || return 0
  _read_payload -t 2 <&3 || return 0
  [ -n "$payload" ] && [ "$(_remaining_s)" -ge 10 ] || return 0
  # shellcheck source=_common.sh
  . "$DIR/_common.sh" 2>/dev/null || return 0
  [ -z "$(crew_py_strict </dev/null)" ] || return 0
  [ "$EVENT" = PreToolUse ] && crew_py_install_call "$payload" && exit 0
  _say_install_python
}

# --- no python: the event's scripts, straight from a static list -------------
# script;extra args;matcher ("" = every payload, "@vault" = the obsidian/vault
# MCP tools, otherwise a |-separated tool list). One line per crew_hook.TABLE row.
_rows_for() {
  if [ "$HARNESS" = codex ]; then
    case "$EVENT" in
      SessionStart|UserPromptSubmit|SubagentStart) printf '%s\n' 'crew-context.sh;--harness codex;' ;;
      PostToolUse) printf '%s\n' 'crew-context.sh;--harness codex;apply_patch|Edit|Write' \
                                 'crew-context.sh;--harness codex;@vault' ;;
    esac
    return 0
  fi
  case "$EVENT" in
    SessionStart) printf '%s\n' 'handoff-read.sh;;' 'platform-sync.sh;;' 'crew-context.sh;;' ;;
    UserPromptSubmit) printf '%s\n' 'crew-context.sh;;' 'approval-hook.sh;;' ;;
    PreToolUse) printf '%s\n' 'promote-gate.sh;;Bash|PowerShell' 'role-write-guard.sh;;Write|Edit' \
                              'cloud-guard.sh;;Bash|PowerShell' 'env-guard.sh;;Bash|PowerShell' \
                              'scope-guard.sh;;Write|Edit|MultiEdit|NotebookEdit|Bash|PowerShell' ;;
    PostToolUse) printf '%s\n' 'crew-context.sh;;Read|Edit|Write|MultiEdit' 'crew-context.sh;;@vault' ;;
    SubagentStart) printf '%s\n' 'crew-context.sh;;' ;;
    PreCompact) printf '%s\n' 'handoff-write.sh;;' ;;
    Notification) printf '%s\n' 'notify.sh;hook;' ;;
    Stop) printf '%s\n' 'verify-gate.sh;;' 'context-watch.sh;;' 'completion-audit.sh;;' ;;
  esac
}

_tool_matches() {
  # $1 matcher, $2 tool ("" = could not tell: run the row)
  local matcher="$1" tool="$2" name
  [ -z "$matcher" ] && return 0
  [ -z "$tool" ] && return 0
  if [ "$matcher" = "@vault" ]; then
    case "$tool" in
      mcp__*obsidian*|mcp__*vault*|mcp__*basic-memory*|mcp__*basic_memory*) return 0 ;;
    esac
    return 1
  fi
  # A matcher that is not a plain |-list (a regex) cannot be judged here: run the row and
  # let the script decide (tests/test_hooks_json_shape.py pins what TABLE may hold).
  case "$matcher" in
    *[!A-Za-z0-9_\|]*) return 0 ;;
  esac
  local IFS='|'
  for name in $matcher; do
    [ "$name" = "$tool" ] && return 0
  done
  return 1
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

# No python: the event's scripts run directly, each reading the payload from a file,
# under the same deadline as the dispatcher. A script that exits 2 blocks; one that
# exits anything else (a crash, a signal, the deadline) never decided, which is a
# fault on the events where a hook may block.
_run_without_python() {
  local payload="" tool tmp n=0 script extra matcher rc i left size pids="" fault="" pid
  local names=()
  tmp=$(mktemp -d 2>/dev/null) || _fail "no temporary directory for the no-python path"
  left=$(_remaining_s)
  [ "$left" -gt 0 ] || { rm -rf "$tmp"; _fail "the python probe used the whole deadline"; }
  # at most 8 MiB, like crew_hook.py: head stops reading there
  head -c 8388609 <&3 >"$tmp/in" &
  local readpid=$!
  _watchdog "$((left + 2))" "$readpid"
  wait "$readpid"
  rc=$?
  _unwatch
  if [ "$rc" != 0 ]; then
    rm -rf "$tmp"
    _fail "stdin did not close before the deadline"
  fi
  size=$(wc -c <"$tmp/in" | tr -d ' ')
  if [ "$size" -gt 8388608 ]; then
    rm -rf "$tmp"
    _fail "stdin is larger than 8388608 bytes"
  fi
  if [ "$EVENT" = PreToolUse ] && _read_payload <"$tmp/in" && crew_py_install_call "$payload"; then
    rm -rf "$tmp"
    exit 0
  fi
  tool=""
  # The tool name is read only from a payload that at least ends like a JSON
  # object and names it once; anything else runs every row of the event, as
  # crew_hook.py does for a payload that does not parse.
  if [ "$(grep -o '"tool_name"' "$tmp/in" | wc -l | tr -d ' ')" = 1 ] \
     && [ "$(tr -d '\r\n\t ' <"$tmp/in" | tail -c 1)" = "}" ]; then
    tool=$(tr -d '\r\n' <"$tmp/in" \
           | sed -n 's/.*"tool_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)
  fi
  while IFS=';' read -r script extra matcher; do
    [ -n "$script" ] || continue
    _tool_matches "$matcher" "$tool" || continue
    if [ ! -f "$DIR/$script" ]; then
      rm -rf "$tmp"
      _fail "$script is missing at $DIR/$script"
    fi
    n=$((n + 1))
    # shellcheck disable=SC2086
    CREW_HOOK_FLAVOUR=bash bash "$DIR/$script" $extra <"$tmp/in" >"$tmp/$n.out" 2>"$tmp/$n.err" &
    pids="$pids $!"
    names+=("$script")
  done < <(_rows_for)
  left=$(_remaining_s)
  _watchdog "$((left + 2))" $pids
  i=0
  for pid in $pids; do
    i=$((i + 1))
    wait "$pid"
    echo $? >"$tmp/$i.rc"
  done
  _unwatch
  local blocked=0
  for i in $(seq 1 "$n"); do
    rc=$(cat "$tmp/$i.rc" 2>/dev/null || echo 255)
    case "$rc" in
      0) ;;
      2) blocked=1; cat "$tmp/$i.err" >&2 ;;
      *) script="${names[$((i - 1))]}"; fault="$fault $script exited $rc without a decision;" ;;
    esac
  done
  if [ "$blocked" = 1 ]; then
    rm -rf "$tmp"
    _say_install_python
    exit 2
  fi
  if [ -n "$fault" ]; then
    for i in $(seq 1 "$n"); do cat "$tmp/$i.err" >&2; done
    rm -rf "$tmp"
    _say_install_python
    _fail "${fault# }"
  fi
  for i in $(seq 1 "$n"); do
    cat "$tmp/$i.out"
    cat "$tmp/$i.err" >&2
  done
  # without python no script answers a session start on stdout, so this is the event's one answer
  [ "$EVENT" = SessionStart ] && [ -z "$(cat "$tmp"/*.out)" ] && _say_install_python
  rm -rf "$tmp"
  exit 0
}

exec 3<&0

# Run the dispatcher under `$1` and set STATUS. The launcher SUPERVISES it: a
# watchdog kills it 2 s AFTER the deadline, so the dispatcher's own deadline
# handling (which names the cause) wins the race; the watchdog is for a
# dispatcher that cannot run its own handling at all, and stays inside the outer
# timeout by 3 s.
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
  CREW_PYTHON="$1" PYTHONUTF8=1 PYTHONIOENCODING=utf-8 CREW_HOOK_POSIX_TMP=/tmp "$1" "$DIR/crew_hook.py" "${args[@]}" <&3 &
  local pypid=$!
  _watchdog "$((remaining + 2))" "$pypid"
  wait "$pypid"
  STATUS=$?
  _unwatch
}

# Fast path: the first python3 on PATH, run as it is. Resolving a python the
# slow, proven way (`crew_py_strict` runs a probe of its own, about 17 ms) is
# kept for when this one cannot run the dispatcher. Exit 0 and 2 are decisions.
# Exit 1, 126 and 127 mean the interpreter itself failed (a shim, a stub, a
# syntax or import error), and so does 49: the Windows Store "python3" stub
# answers 9009, which a shell reports modulo 256 (MEASURED on Windows 11). It is
# the first python3 on some Windows PATHs while a real one sits further down, and
# without it here the stub would fail every armed call closed. All of these come
# before the dispatcher ran any hook -- crew_hook.main
# returns only 0 or 2 once it has started, tests/test_crew_hook_faults.py holds
# it to that -- so nothing has been run twice, and stdin not yet read, if the
# slow resolution below tries again.
STATUS=
FAST=$(type -P python3 2>/dev/null) || FAST=""
if [ -n "$FAST" ]; then
  _dispatch "$FAST"
  case "$STATUS" in 0|1|126|127|49) ;; *) _when_no_python_runs ;; esac
  case "$STATUS" in
    0|2) exit "$STATUS" ;;
    1|126|127|49) ;;
    *) _fail "crew_hook.py failed (exit $STATUS)" ;;
  esac
fi

# shellcheck source=_common.sh
. "$DIR/_common.sh" 2>/dev/null || _fail "_common.sh could not be loaded from $DIR"

PY=$(crew_py_strict </dev/null) || PY=""
if [ -z "$PY" ]; then
  _run_without_python
fi
_dispatch "$PY"
case "$STATUS" in
  0|2) exit "$STATUS" ;;
esac
_fail "crew_hook.py failed (exit $STATUS)"
