#!/usr/bin/env bash
#
# crew-hook.sh <Event> [--harness codex]: the bash launcher behind every crew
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
# With no usable python it answers by itself and starts no hook script: an armed repo is refused, an unarmed one
# where a guard would refuse or the call cannot be judged, and the one command that installs Python passes
# (CLDDEV-338). A python3 that hangs is not "no python": the watchdog ends it and _fail answers, as for any fault. tests/test_crew_hook_no_python.py is the table of answers.
#
# In POSIX mode bash 3.2 cannot parse >( and a failed exec redirection on 5.2
# ends the launcher with exit 1, which allows the call.
# Errexit inherited through SHELLOPTS or BASH_ENV would end the launcher
# at its own wait before it can answer.
set +e +o posix

# Give native Python a Windows path even when Git Bash skips conversion.
_src="${BASH_SOURCE[0]}"
case "$_src" in
  */*) DIR="$(cd "${_src%/*}" && { pwd -W 2>/dev/null || pwd; })" ;;
  *) DIR="$(pwd -W 2>/dev/null || pwd)" ;;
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

# _unwatch writes done on fd 4 to stop the timer. Bash 3.2 gives read status 1
# for both timeout and EOF. If the launcher dies, sleep the time left so the
# dispatcher can still end its children at the deadline.
# If the pipe cannot open (no /dev/fd), a polling watchdog enforces the
# same limit and answers stay the same. It needs no stop signal and exits
# within a second of the victim.
# If bash cannot fork at all, its exit status still allows the call.
_watchdog() {
  local secs="$1"
  shift
  local victims="$*"
  exec 4>&-
  # shellcheck disable=SC2086
  exec 4> >(
    {
      exec 3<&-
      from=$SECONDS
      line=
      IFS= read -r -t "$secs" line || :
      [ "$line" = done ] && exit 0
      [ -e /dev/fd/0 ] || exit 0
      left=$((secs - (SECONDS - from)))
      [ "$left" -le 0 ] || sleep "$left"
      kill -KILL $victims
    } >/dev/null 2>&1
  ) || {
    (
      exec 3<&-
      from=$SECONDS
      while kill -0 $victims; do
        if [ "$((SECONDS - from))" -ge "$secs" ]; then
          kill -KILL $victims
          exit 0
        fi
        sleep 1
      done
    ) >/dev/null 2>&1 &
  }
}

_unwatch() {
  # On macOS bash 3.2, EPIPE can leave done buffered on stdout. Flush it to /dev/null.
  trap '' PIPE
  echo done 2>/dev/null >&4
  echo >/dev/null 2>&1
  exec 4>&-
  trap - PIPE
}

_remaining_s() {
  local now_s
  printf -v now_s '%(%s)T' -1 2>/dev/null || now_s=$(date +%s 2>/dev/null) || now_s=0
  echo $(( DEADLINE_MS / 1000 - now_s ))
}

# --- no python: the answer is given here -------------------------------------
# Without a Python crew cannot judge anything, so no guard script is started. What cannot be told is a refusal
# on PreToolUse, never "none" or "allowed". The command that installs Python is looked for before anything else
# and with bash builtins only, so a missing tool, a hanging git or a full disk cannot lock the user out of it.
PAYLOAD_LIMIT=8388608
# role_write_guard.py's deny list and pm; tests/test_crew_hook_no_python.py holds the two together.
RESTRICTED_ROLES='explorer|researcher|reviewer|security|session-relay|pm'
payload="" START="" TMP="" FAULT=""

# The start of stdin into `payload`, waiting at most $1 s: one character over what crew_py_install_call takes, so
# a long payload costs no more than a short one. START is read's status: 1 = stdin ended, 0 = there is more, or
# a NUL byte (which no JSON holds) when `payload` is shorter than that, above 128 = it did not close in time.
# bash 3.2 (macOS) says 1 for that too, and leaves `payload` empty: so nothing read in the whole time is that.
_read_start() {
  local from=$SECONDS
  IFS= read -r -t "$1" -d '' -n 16385 payload <&3
  START=$?
  if [ "$START" = 1 ] && [ -z "$payload" ] && [ "$((SECONDS - from))" -ge "$1" ]; then
    START=142
  fi
}

# Every way out after _read_rest removes its folder explicitly.
# A child killed just after fork can run an inherited EXIT trap and
# remove the folder while the launcher still needs it.
_clean() {
  [ -z "$TMP" ] || rm -rf "$TMP"
  TMP=""
}

# The whole payload into $TMP/in. FAULT says why that could not be done.
_read_rest() {
  local out=/dev/null left pid rc size
  if TMP=$(mktemp -d 2>/dev/null) && [ -n "$TMP" ]; then
    out="$TMP/in"
    printf '%s' "$payload" >"$out" || FAULT="the payload could not be stored"
  else
    TMP=""
    FAULT="no temporary directory for the no-python path"
  fi
  if [ "$START" -gt 128 ]; then
    FAULT="stdin did not close before the deadline"
  elif [ "$START" = 0 ]; then
    [ "${#payload}" -ge 16385 ] || printf '\0' >>"$out"
    left=$(_remaining_s)
    [ "$left" -gt 0 ] || left=0
    # at most 8 MiB, like crew_hook.py: head stops reading there
    head -c "$((PAYLOAD_LIMIT + 1))" <&3 >>"$out" 2>/dev/null &
    pid=$!
    _watchdog "$((left + 2))" "$pid"
    wait "$pid" 2>/dev/null
    rc=$?
    _unwatch
    case "$rc" in
      0) ;;
      137) FAULT="stdin did not close before the deadline" ;;
      *) FAULT="stdin could not be read" ;;
    esac
    if [ -z "$FAULT" ]; then
      size=$(wc -c <"$out") && [ -n "$size" ] || FAULT="the size of stdin could not be told"
      [ "$((size))" -le "$PAYLOAD_LIMIT" ] || FAULT="stdin is larger than $PAYLOAD_LIMIT bytes"
    fi
  fi
}

_refuse() {
  _clean
  echo "crew-hook: $1; refused, because without Python crew cannot judge it." >&2
  _say_install_python
  exit 2
}

_pass() {
  _clean
  [ -z "${1:-}" ] || echo "crew-hook: $1." >&2
  _say_install_python
  exit 0
}

# Run the judgement named $1 in a process group of its own, under what is left of the deadline, so a
# git or grep that hangs is ended with it. Its status is the verdict: 0 pass, 2 refuse; anything else, a kill
# included, is "could not tell". What it prints is left in $TMP/why.
_bounded() {
  local out=/dev/null left pid rc
  [ -z "$TMP" ] || out="$TMP/why"
  left=$(_remaining_s)
  [ "$left" -gt 0 ] || left=0
  # Bash 3.2 can print child setpgid before the child's redirections take effect.
  {
    set -m
    (
      set +m
      set -o pipefail
      export LC_ALL=C
      case "$1" in
        call) _judge_call ;;
        prompt) _judge_prompt ;;
        stop) _judge_stop ;;
        compact) _judge_compact ;;
        object) _ends_like_an_object ;;
        *) false ;;
      esac
    ) </dev/null >"$out" 2>/dev/null &
    pid=$!
    set +m
  } 2>/dev/null
  _watchdog "$((left + 2))" -- "-$pid"
  wait "$pid" 2>/dev/null
  rc=$?
  _unwatch
  return "$rc"
}

_ends_like_an_object() {
  [ "$(tr -d ' \t\r\n' <"$TMP/in" | tail -c 1)" = "}" ]
}

# Can the payload be read without a JSON parser? Read whole, no NUL byte, every brace outside a text closed (it is
# not cut off), and no key spelled with an escaped letter (it could repeat one that is looked for). Line breaks are
# folded into $TMP/flat first, because a key and its colon may stand on two lines. The content of a Write has its
# quotes escaped, so JSON in it does not look like a key.
_plain() {
  local size
  [ -z "$FAULT" ] || return 1
  size=$(wc -c <"$TMP/in") || return 1
  [ "$(tr -d '\000' <"$TMP/in" | wc -c)" -eq "$size" ] || return 1
  _ends_like_an_object || return 1
  tr '\r\n' '  ' <"$TMP/in" >"$TMP/flat" || return 1
  sed -e 's/\\.//g' -e 's/"[^"]*"//g' "$TMP/flat" >"$TMP/bare" || return 1
  size=$(tr -cd '{' <"$TMP/bare" | wc -c) || return 1
  [ "$(tr -cd '}' <"$TMP/bare" | wc -c)" -eq "$size" ] || return 1
  grep -a -q '"[^"\]*\\u00[4-7][0-9A-Fa-f][^"]*"[[:space:]]*:' "$TMP/flat"
  [ $? = 1 ]
}

# How often the pattern is in the payload, as COUNT. Counted by match, not by line.
_count() {
  grep -a -o -E "$1" "$TMP/flat" >"$TMP/hits"
  [ $? -le 1 ] || return 1
  COUNT=$(wc -l <"$TMP/hits") || return 1
  COUNT=$((COUNT))
}

# The text value of key $1 as VALUE. 1 = no such key, 2 = there, but not once with a text that needs no decoding.
_value() {
  local key="\"$1\"[[:space:]]*:" text="${2:-[^\"\\]*}" hit
  _count "$key" || return 2
  [ "$COUNT" != 0 ] || return 1
  [ "$COUNT" = 1 ] || return 2
  hit=$(grep -a -o -E "${key}[[:space:]]*\"$text\"[[:space:]]*[,}]" "$TMP/flat") || return 2
  hit=${hit#*:}
  hit=${hit#*\"}
  VALUE=${hit%\"*}
}

_trim() {
  VALUE=${VALUE#"${VALUE%%[! ]*}"}
  VALUE=${VALUE%"${VALUE##*[! ]}"}
}

_judge_role() {
  _value agent_type
  case $? in
    0) ;;
    1) return 0 ;;
    *) echo "the role this call runs under cannot be read"; return 2 ;;
  esac
  case "$VALUE" in *[!\ -~]*) echo "the role this call runs under cannot be read"; return 2 ;; esac
  shopt -s nocasematch
  _trim
  case "$VALUE" in crew:*) VALUE=${VALUE:5} ;; esac
  _trim
  case "|$RESTRICTED_ROLES|" in
    *"|$VALUE|"*) echo "the role $VALUE does not write files"; return 2 ;;
  esac
  return 0
}

# Is a deployment map committed here? A map in the checkout means there is a .crew folder, and that is armed. The
# questions to git are _promote_gate.map_absent_from_head's.
_judge_map() {
  local dir ref map
  echo "whether a deployment map is committed here cannot be told"
  cd -P "${CLAUDE_PROJECT_DIR:-$PWD}" || return 2
  if [ -z "${GIT_DIR:-}" ]; then
    dir=$PWD
    until [ -e "$dir/.git" ] || [ -L "$dir/.git" ]; do
      [ -x "$dir" ] || return 2
      [ "$dir" != / ] || return 0
      dir=${dir%/*}
      dir=${dir:-/}
    done
  fi
  if map=$(git ls-tree HEAD -- .crew/verify.json); then
    [ -n "$map" ] || return 0
    echo "a deployment map is committed here"
    return 2
  fi
  ref=$(git symbolic-ref -q HEAD) && [ -n "$ref" ] || return 2
  git show-ref --verify -q "$ref"
  [ $? = 1 ] || return 2
}

_judge_call() {
  if ! _plain || ! _value tool_name; then
    echo "the call cannot be read"
    return 2
  fi
  case "$VALUE" in
    Write|Edit|MultiEdit|NotebookEdit) _judge_role ;;
    Bash|PowerShell) _judge_map ;;
    ''|*[!A-Za-z0-9_.:-]*) echo "the tool's name cannot be read"; return 2 ;;
  esac
}

# 2 = the prompt names a command whose approval approval-hook.sh would have recorded.
_judge_prompt() {
  grep -a -q -F -e crew:allow-run -e crew:approve -e crew:confirm-config "$TMP/in"
  case $? in
    0) return 2 ;;
    1) return 0 ;;
  esac
  return 3
}

# 0 = this Stop continues one that was refused. Refusing it again would never end.
_judge_stop() {
  _plain && _count '"stop_hook_active"[[:space:]]*:' && [ "$COUNT" = 1 ] \
    && _count '"stop_hook_active"[[:space:]]*:[[:space:]]*true[[:space:]]*[,}]' && [ "$COUNT" = 1 ]
}

# Remove the pre-compact record of session $1, or of every session when that is empty, from the checkout in the
# current folder. One that stays is marked, as handoff-write.sh does, so no resume trusts it.
_clear_records() {
  local common dir record dirs=()
  if common=$(git rev-parse --git-common-dir) && [ -n "$common" ]; then
    dirs=("$common/crew")
  else
    dirs=(.work/crew)
    [ ! -d .git ] || dirs+=(.git/crew)
    echo "crew-hook: git could not name the folder of the pre-compact record; only ${dirs[*]} was checked."
  fi
  for dir in "${dirs[@]}"; do
    for record in "$dir"/precompact-${1:-*}.json; do
      [ -e "$record" ] || [ -L "$record" ] || continue
      rm -f "$record"
      if [ -e "$record" ] || [ -L "$record" ]; then
        : >"${record%.json}.stuck"
      fi
    done
  done
}

# Without Python no record of this compaction is written, so an older one must not stand for it.
_judge_compact() {
  local session="" root other="" plain=0
  _plain && plain=1
  if [ "$plain" = 1 ] && _value session_id; then
    case "$VALUE" in
      *[!\ -~]*) ;;
      *) session=${VALUE//[!A-Za-z0-9_-]/_}; session=${session:0:100} ;;
    esac
  fi
  root=$(cd -P "${CLAUDE_PROJECT_DIR:-$PWD}" && pwd) || root=""
  if [ "$plain" = 1 ]; then
    _value cwd '([^"\]|\\\\)*'
    case $? in
      0) other=$(cd -P "${VALUE//\\\\/\\}" && pwd) || plain=0 ;;
      1) ;;
      *) plain=0 ;;
    esac
  fi
  [ "$plain" = 1 ] || echo "crew-hook: the payload could not be read whole, so the folder it names was not checked."
  [ -z "$root" ] || (cd "$root" && _clear_records "$session")
  [ -z "$other" ] || [ "$other" = "$root" ] || (cd "$other" && _clear_records "$session")
  return 0
}

# One answer per event, from what _read_rest left.
_answer() {
  local why="" rc
  if [ "$HARNESS" = codex ]; then
    # crew registers no guard for Codex, so there is nothing to refuse
    _clean
    [ -z "$FAULT" ] || _fail "$FAULT"
    _pass
  fi
  case "$EVENT" in
    PreToolUse)
      _armed && _refuse "${FAULT:-crew guards this repo}"
      [ -z "$FAULT" ] || _refuse "$FAULT"
      _bounded call && _pass
      while IFS= read -r rc; do why=$rc; done <"$TMP/why"
      _refuse "${why:-the call could not be judged before the deadline}"
      ;;
    UserPromptSubmit)
      if [ -z "$FAULT" ]; then
        _bounded prompt
        case $? in
          0) _pass ;;
          2) _refuse "nothing was recorded for the crew command in this prompt" ;;
          *) FAULT="the prompt could not be read" ;;
        esac
      fi
      _armed && _refuse "$FAULT"
      _pass "$FAULT"
      ;;
    Stop)
      _armed || _pass
      [ -z "$FAULT" ] || _refuse "$FAULT"
      _bounded stop && _pass "nothing was verified"
      _refuse "nothing was verified"
      ;;
    PreCompact)
      _bounded compact || echo "crew-hook: the pre-compact record may not have been removed." >&2
      [ -z "$TMP" ] || while IFS= read -r why; do printf '%s\n' "$why" >&2; done <"$TMP/why"
      _pass "$FAULT"
      ;;
    *) _pass ;;
  esac
}

_answer_without_python() {
  local left
  left=$(_remaining_s)
  # the install command is let through even when the search for a python used all the time there was
  _read_start "$((left > 0 ? left : 2))"
  [ "$EVENT" = PreToolUse ] && [ "$START" = 1 ] && crew_py_install_call "$payload" && exit 0
  if [ "$left" -le 0 ]; then
    _say_install_python
    _fail "the python probe used the whole deadline"
  fi
  _read_rest
  _answer
}

# A python that exits 103 (a venv whose base is gone), 2 or another status without judging anything also leaves
# crew with no python. The payload is then still unread and whole, which is how that is told from a dispatcher
# that judged the call: its status stands. A 2 on PreToolUse stays a refusal either way.
_when_no_python_runs() {
  [ "$STATUS" -lt 128 ] || return 0
  _read_start 2
  [ "$START" != 0 ] || [ "${#payload}" -ge 16385 ] || return 0
  [ -n "$payload" ] && [ "$(_remaining_s)" -ge 10 ] || return 0
  # shellcheck source=_common.sh
  . "$DIR/_common.sh" 2>/dev/null || return 0
  [ -z "$(crew_py_strict </dev/null)" ] || return 0
  [ "$EVENT" = PreToolUse ] && crew_py_install_call "$payload" && exit 0
  if [[ $payload =~ ^[[:space:]]*\{ ]]; then
    _read_rest
    if [ -z "$FAULT" ] && _bounded object; then
      [ "$EVENT" = PreToolUse ] && [ "$STATUS" = 2 ] && _refuse "python3 exited 2 without judging this call"
      _answer
    fi
  fi
  _clean
  _say_install_python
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
  # The flags every crew Python file is started with: OWN_FLAGS in crew_hook.py says why (CLDDEV-417).
  CREW_PYTHON="$1" PYTHONUTF8=1 PYTHONIOENCODING=utf-8 CREW_HOOK_POSIX_TMP=/tmp "$1" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$DIR/crew_hook.py" "${args[@]}" <&3 &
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
  _answer_without_python
fi
_dispatch "$PY"
case "$STATUS" in
  0|2) exit "$STATUS" ;;
esac
_fail "crew_hook.py failed (exit $STATUS)"
