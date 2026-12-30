#!/usr/bin/env bash
# Shared helpers for crew hook scripts. Sourced, never run directly.
#
# Two problems this solves:
#   1. Every hook is registered TWICE in hooks.json - once as bash, once as
#      its .ps1 twin with `shell: powershell` - because hooks.json cannot know
#      which shell a given machine has. So a .sh script here is only ever
#      reached through bash, and `crew_tool_dispatch` below is the OTHER shape
#      for the same problem: a single bash-registered script handing off to its
#      twin when the command being judged came from the PowerShell tool. The
#      branch is which TOOL was used, not which OS is running. `guard.sh` and
#      `promote-gate.sh` call it, and it is harmless alongside the dual
#      registration - the dual-matcher entries mean a PowerShell tool call
#      reaches guard.ps1 directly and the dispatch never fires.
#   2. python3 is not a given. Git Bash ships without it, and every script
#      here parses hook JSON from stdin.

# Hand control to the PowerShell twin when the command being judged is
# PowerShell. The branch is WHICH TOOL Claude used, not which OS you are on:
# a Bash-tool command is bash syntax even on Windows, and judging it with
# PowerShell rules blocks the correct capture form and misses the wrong one.
#
# $1 = twin filename, $2 = the raw hook JSON (already read from stdin).
crew_tool_dispatch() {
  case "$2" in
    *'"tool_name"'*'"PowerShell"'*) ;;
    *) return 0 ;;
  esac
  local twin
  twin="$(cd "$(dirname "${BASH_SOURCE[1]}")" && pwd)/$1"
  [ -f "$twin" ] || return 0
  local ps
  ps=$(command -v powershell.exe 2>/dev/null || command -v pwsh.exe 2>/dev/null \
       || command -v powershell 2>/dev/null || command -v pwsh 2>/dev/null) || return 0
  printf '%s' "$2" | "$ps" -NoProfile -ExecutionPolicy Bypass -File "$twin"
  exit $?   # NOT exec: on the right of a pipe it replaces the subshell only
}

# Strip carriage returns. jq and some Windows tools emit CRLF, and a trailing
# CR breaks every regex anchored with $. A parameter expansion, not `tr`: on
# Git Bash every process start is an MSYS fork, and the pipe into `tr` cost two
# of them per call. The CR is held in a variable because `$'\r'` inside a
# double-quoted expansion is not portable to bash 3.2.
crew_strip_cr() { local cr=$'\r'; printf '%s' "${1//$cr/}"; }

# Resolve a usable Python. Echoes nothing when there is none.
#
# Prefers the first PATH match of python3/python/py -- EVERY match, not the
# first per name -- that actually RUNS (`-c pass`, exit 0, bounded at 3s with
# its process tree killed, exactly as `crew_py_strict` bounds its probe). The
# Windows burn-in (FAIL 3) had a failing WindowsApps python3 ahead of a real
# one: the first-match version handed hooks the stub, so handoff-write.sh
# read no payload fields, while the PowerShell twin found the real python.
#
# When NOTHING runs it still returns the first match, as it always did,
# rather than nothing. That is the fail-closed half of its contract: callers
# like promote-gate.sh and verify-gate.sh invoke what this returns, check the
# status and refuse with a named message, and "no python at all" means
# something else to them (promote-gate.sh stands down). Returning nothing
# for a broken stub would turn a refusal into a stand-down. Callers that
# `exec` the interpreter and have nothing left to check use `crew_py_strict`.
crew_py() {
  # NOT memoized. An earlier version of this function cached its result in
  # process-global variables, but every call site invokes it as
  # `PY=$(crew_py)` -- a `$(...)` command substitution runs the function in
  # a SUBSHELL, so any variable it set was discarded the moment that
  # subshell exited and the next call started from nothing regardless. The
  # cache never once survived a caller; reported 2026-09-24 and removed
  # rather than repaired, because making it real would mean rewriting every
  # `$(crew_py...)` call site across this directory to avoid a subshell --
  # a change to the whole hook layer to speed up a function nothing here
  # calls more than once or twice per process anyway.
  # BEGIN CREW_PYTHON (identical in crew_py, crew_py_strict and role-write-guard.sh)
  # The dispatcher's launcher already resolved and ran an interpreter, and
  # exports it as CREW_PYTHON for the guards it starts, so a guard need not
  # walk PATH and probe again (on Windows each probe is a process tree, and
  # under load the walk is what timed the guards out). Trusted only after it
  # is checked: an absolute path (Windows `C:\..` or POSIX), a regular
  # executable file, named like an interpreter (py / python / python3.x, with
  # or without .exe, any case). Anything else is ignored and the walk below
  # runs as before. The variable is only ever consulted here, never executed
  # unchecked. crew-hook.ps1 exports a Windows path, converted first by hand,
  # `C:\x\py.exe` -> `/c/x/py.exe` (what cygpath -u answers under Git Bash's
  # default `/` drive prefix), and with `cygpath -u` only when that names no
  # executable file (Cygwin, whose drives live under /cygdrive, or a custom
  # prefix). On Git Bash each fork is an MSYS process start, and this block
  # used to cost five per guard; `$OSTYPE` cannot tell the two apart (Git
  # Bash's bash 5.3 reports `cygwin`), so the file itself decides.
  if [ -n "${CREW_PYTHON:-}" ]; then
    local _crew_env_py _crew_env_cr=$'\r' _crew_env_d _crew_env_h
    _crew_env_py=${CREW_PYTHON//$_crew_env_cr/}
    case "$_crew_env_py" in
      [A-Za-z]:\\*|[A-Za-z]:/*)
        _crew_env_d=${_crew_env_py:0:1}
        _crew_env_h=ABCDEFGHIJKLMNOPQRSTUVWXYZ
        _crew_env_h=${_crew_env_h%%"$_crew_env_d"*}
        if [ "${#_crew_env_h}" -lt 26 ]; then
          _crew_env_d=abcdefghijklmnopqrstuvwxyz
          _crew_env_d=${_crew_env_d:${#_crew_env_h}:1}
        fi
        _crew_env_h=${_crew_env_py:2}
        _crew_env_h=${_crew_env_h//\\//}
        _crew_env_h="/$_crew_env_d$_crew_env_h"
        if { [ ! -f "$_crew_env_h" ] || [ ! -x "$_crew_env_h" ]; } \
           && command -v cygpath >/dev/null 2>&1; then
          _crew_env_py=$(cygpath -u -- "$_crew_env_py" 2>/dev/null) || _crew_env_py=""
        else
          _crew_env_py=$_crew_env_h
        fi
        ;;
    esac
    case "$_crew_env_py" in
      /*)
        case "${_crew_env_py##*/}" in
          [Pp][Yy]|[Pp][Yy].[Ee][Xx][Ee]|[Pp][Yy][Tt][Hh][Oo][Nn]|[Pp][Yy][Tt][Hh][Oo][Nn].[Ee][Xx][Ee]|[Pp][Yy][Tt][Hh][Oo][Nn][0-9]*)
            if [ -f "$_crew_env_py" ] && [ -x "$_crew_env_py" ]; then
              printf '%s\n' "$_crew_env_py"
              return 0
            fi
            ;;
        esac
        ;;
    esac
  fi
  # END CREW_PYTHON
  local candidate first=""
  # An OVERALL deadline on top of each candidate's own 3s probe bound: a
  # PATH with several hung candidates would otherwise cost 3s EACH, adding
  # up past the shortest hook timeout that calls this (bridge-status.ps1's
  # twin, 10s) even though every individual probe is bounded. Kept well
  # inside that: the walk gives up on the probing (falling back to the
  # first PATH match, as it always did when nothing runs) once this much of
  # the budget is spent.
  local deadline=$((SECONDS + 8))
  while IFS= read -r candidate; do
    [ -n "$candidate" ] || continue
    [ -n "$first" ] || first=$candidate
    # The remaining budget, not a flat 3s, bounds THIS candidate's probe: a
    # fixed 3s watchdog checked only before launch can still overrun the
    # deadline by up to 3s once it is entered, which on a run of several
    # near-8s-but-under candidates followed by one hung one can overrun both
    # this deadline and the 10s hook timeout it exists to stay inside.
    local remaining=$((deadline - SECONDS))
    [ "$remaining" -gt 0 ] || break
    local probe_timeout=$remaining
    [ "$probe_timeout" -le 3 ] || probe_timeout=3
    (
      set -m
      "$candidate" -I -c pass </dev/null >/dev/null 2>&1 &
      pid=$!
      set +m
      exec 3> >(
        {
          line=
          read -r -t "$probe_timeout" line
          [ "$line" = done ] && exit 0
          if [ -r "/proc/$pid/winpid" ] && read -r winpid < "/proc/$pid/winpid"; then
            MSYS2_ARG_CONV_EXCL='*' taskkill /F /T /PID "$winpid"
          fi
          kill -9 -- "-$pid" || kill -9 "$pid"
        } >/dev/null 2>&1
      )
      wait "$pid"
      status=$?
      trap '' PIPE
      echo done >&3 2>/dev/null
      exit "$status"
    ) || continue
    printf '%s\n' "$candidate"
    return 0
  done < <(type -ap python3 python py 2>/dev/null)
  if [ -n "$first" ]; then
    printf '%s\n' "$first"
    return 0
  fi
  return 1
}

# Resolve a python that has been PROVED to be an interpreter. Echoes nothing
# when there is none.
#
# `crew_py` above asks `command -v` and stops there. On Windows that is not
# enough: the Store App Execution Alias at
# %LOCALAPPDATA%\Microsoft\WindowsApps\python3.exe IS a real, executable
# file, so `command -v python3` resolves it, the non-empty test passes, and
# the stub gets run -- producing no output and a nonzero status that a caller
# which already `exec`ed has no way left to report. Reported 2026-09-19
# against role-write-guard.sh and again 2026-09-22 against the since-deleted
# PM pulse hook, where it cost blocking findings in total silence.
#
# The probe, not the path, is what decides: a candidate is only accepted once
# it has run `print(sys.executable)` and handed back a path. `sys.executable`
# rather than the PATH hit because the name found may be a shim that re-execs
# elsewhere, and the probe already paid for asking.
#
# BYTE-FOR-BYTE the body of `_resolve_role_write_python` in
# role-write-guard.sh, which keeps its own copy for the reason its header
# records (that hook is the one that can BLOCK a tool call, and its test
# suite patches that file textually). `tests/test_context_watch_python_resolver.py`
# asserts the two copies still agree -- a hand-copy with no guard is this
# repository's most repeated defect.
crew_py_strict() {
  # NOT memoized. An earlier version of this function cached its result in
  # process-global variables, but every call site invokes it as
  # `PY=$(crew_py_strict)` -- a `$(...)` command substitution runs the
  # function in a SUBSHELL, so any variable it set was discarded the moment
  # that subshell exited and verify-gate.sh's second call (PY, then
  # SHIM_PY) started from nothing regardless of the cache. Reported
  # 2026-09-24 and removed rather than repaired: making it real would mean
  # rewriting every `$(crew_py_strict)` call site in this directory to avoid
  # a subshell, for a saving that never actually happened.
  # EVERY PATH match of every name, in order -- `type -ap` lists them all,
  # where `command -v` stops at the first. Windows burn-in 2026-09-23 (FAIL
  # 3): a broken WindowsApps python3 ahead of a real python3 made this
  # function give up while role-write-guard.ps1's Resolve-CrewPython, which
  # tries every match, found the real one -- so the two flavours disagreed
  # about whether python existed, and notify.sh failed open and sent a ping
  # its PowerShell twin then sent again.
  #
  # An OVERALL deadline on top of each candidate's own 3s probe bound: a
  # PATH with several hung candidates would otherwise cost 3s EACH, adding
  # up past the shortest hook timeout that calls this (bridge-status.ps1's
  # twin, 10s) even though every individual probe is bounded. Kept well
  # inside that: the walk gives up and reports "no python" rather than keep
  # trying once this much of the budget is spent.
  # BEGIN CREW_PYTHON (identical in crew_py, crew_py_strict and role-write-guard.sh)
  # The dispatcher's launcher already resolved and ran an interpreter, and
  # exports it as CREW_PYTHON for the guards it starts, so a guard need not
  # walk PATH and probe again (on Windows each probe is a process tree, and
  # under load the walk is what timed the guards out). Trusted only after it
  # is checked: an absolute path (Windows `C:\..` or POSIX), a regular
  # executable file, named like an interpreter (py / python / python3.x, with
  # or without .exe, any case). Anything else is ignored and the walk below
  # runs as before. The variable is only ever consulted here, never executed
  # unchecked. crew-hook.ps1 exports a Windows path, converted first by hand,
  # `C:\x\py.exe` -> `/c/x/py.exe` (what cygpath -u answers under Git Bash's
  # default `/` drive prefix), and with `cygpath -u` only when that names no
  # executable file (Cygwin, whose drives live under /cygdrive, or a custom
  # prefix). On Git Bash each fork is an MSYS process start, and this block
  # used to cost five per guard; `$OSTYPE` cannot tell the two apart (Git
  # Bash's bash 5.3 reports `cygwin`), so the file itself decides.
  if [ -n "${CREW_PYTHON:-}" ]; then
    local _crew_env_py _crew_env_cr=$'\r' _crew_env_d _crew_env_h
    _crew_env_py=${CREW_PYTHON//$_crew_env_cr/}
    case "$_crew_env_py" in
      [A-Za-z]:\\*|[A-Za-z]:/*)
        _crew_env_d=${_crew_env_py:0:1}
        _crew_env_h=ABCDEFGHIJKLMNOPQRSTUVWXYZ
        _crew_env_h=${_crew_env_h%%"$_crew_env_d"*}
        if [ "${#_crew_env_h}" -lt 26 ]; then
          _crew_env_d=abcdefghijklmnopqrstuvwxyz
          _crew_env_d=${_crew_env_d:${#_crew_env_h}:1}
        fi
        _crew_env_h=${_crew_env_py:2}
        _crew_env_h=${_crew_env_h//\\//}
        _crew_env_h="/$_crew_env_d$_crew_env_h"
        if { [ ! -f "$_crew_env_h" ] || [ ! -x "$_crew_env_h" ]; } \
           && command -v cygpath >/dev/null 2>&1; then
          _crew_env_py=$(cygpath -u -- "$_crew_env_py" 2>/dev/null) || _crew_env_py=""
        else
          _crew_env_py=$_crew_env_h
        fi
        ;;
    esac
    case "$_crew_env_py" in
      /*)
        case "${_crew_env_py##*/}" in
          [Pp][Yy]|[Pp][Yy].[Ee][Xx][Ee]|[Pp][Yy][Tt][Hh][Oo][Nn]|[Pp][Yy][Tt][Hh][Oo][Nn].[Ee][Xx][Ee]|[Pp][Yy][Tt][Hh][Oo][Nn][0-9]*)
            if [ -f "$_crew_env_py" ] && [ -x "$_crew_env_py" ]; then
              printf '%s\n' "$_crew_env_py"
              return 0
            fi
            ;;
        esac
        ;;
    esac
  fi
  # END CREW_PYTHON
  local _crew_py_strict_deadline=$((SECONDS + 8))
  while IFS= read -r candidate; do
    [ -n "$candidate" ] || continue
    # The remaining budget, not a flat 3s, bounds THIS candidate's probe: a
    # fixed 3s watchdog checked only before launch can still overrun the
    # deadline by up to 3s once it is entered, which on a run of several
    # near-8s-but-under candidates followed by one hung one can overrun both
    # this deadline and the 10s hook timeout it exists to stay inside.
    local _crew_py_strict_remaining=$((_crew_py_strict_deadline - SECONDS))
    [ "$_crew_py_strict_remaining" -gt 0 ] || break
    local _crew_py_strict_probe_timeout=$_crew_py_strict_remaining
    [ "$_crew_py_strict_probe_timeout" -le 3 ] || _crew_py_strict_probe_timeout=3
    # BOUNDED, and the whole process tree dies with it. A candidate that
    # never exits would otherwise hang the hook forever, and one that spawns
    # a child holding stdout (a py.exe-style launcher) would hang this `$()`
    # even after the candidate itself was killed. `timeout` is absent on Git
    # Bash, so a watchdog kills at 3s instead; `wait` returns the moment the
    # candidate exits, so a working interpreter costs no added latency.
    # `set -m` puts the candidate in its own process group, which the kill
    # takes whole on a timeout. Under MSYS a native child is outside that
    # group, so `taskkill /T` takes the Windows tree when /proc exposes its
    # winpid (MODELLED, not observed on a Windows host).
    # The watchdog is the builtin `read -t` in a process substitution, on a
    # pipe whose only writer is fd 3 of this subshell, which writes `done`
    # once the candidate has exited. That line alone stands the watchdog
    # down; a timeout, EOF without it, or an error kills -- bash 3.2 answers
    # a timed-out `read -t` with 1, as EOF does, so the status cannot decide.
    # No kill runs after a clean exit, not even at the reaped candidate's
    # group: a child it left behind is not killed (under MSYS a native one
    # never was), and one holding stdout is bounded by the hook's own
    # timeout, not by this probe. The candidate's stdout is a process
    # substitution that reads ONE line, bounded by the same `read -t`, and
    # prints it to this `$()`: a child the candidate leaves holding its
    # stdout holds that pipe, not this `$()`'s, so it cannot keep the probe
    # waiting for EOF past the hook's timeout (review round 2). Not a temp
    # file: that made every hook's python depend on `mktemp`, whose failure
    # the hooks handle on purpose. The reader is in the candidate's group,
    # so a timeout's kill takes it too.
    # `trap '' PIPE`: a watchdog that already timed out is gone, and
    # writing to it must not signal this subshell. A same-user process can
    # write `done` through /proc/<probe>/fd/3 and stand the watchdog down
    # early; that is the user's own processes, outside what this bounds.
    # L-1512: the previous `sleep`
    # watchdog was SIGKILLed, group and all, on EVERY call, while still
    # alive; on Windows CI a SIGKILL sent there ended the hook's own bash.exe
    # (exit 2304, `9 << 8`, empty stderr), which PreToolUse reads as
    # non-blocking -- a guard that never judged, letting the command through.
    # stdin is /dev/null: the candidate must not read the hook payload or
    # this loop's own input.
    real=$(
      set -m
      "$candidate" -I -c 'import sys; sys.version_info>=(3,8) and print(sys.executable)' </dev/null 2>/dev/null > >(
        line=
        IFS= read -r -t "$_crew_py_strict_probe_timeout" line
        printf '%s\n' "$line"
      ) &
      pid=$!
      set +m
      exec 3> >(
        {
          line=
          read -r -t "$_crew_py_strict_probe_timeout" line
          [ "$line" = done ] && exit 0
          if [ -r "/proc/$pid/winpid" ] && read -r winpid < "/proc/$pid/winpid"; then
            MSYS2_ARG_CONV_EXCL='*' taskkill /F /T /PID "$winpid"
          fi
          kill -9 -- "-$pid" || kill -9 "$pid"
        } >/dev/null 2>&1
      )
      wait "$pid"
      status=$?
      trap '' PIPE
      echo done >&3 2>/dev/null
      exit "$status"
    ) || continue
    # A trailing CR must not survive into the `-x` test below: a real native
    # Windows interpreter run under Git Bash can leave one on its stdout, and
    # `-x "$real"` on a path with a stray \r appended never matches an actual
    # file, rejecting every real interpreter on that combination.
    real=$(printf '%s' "$real" | tr -d '\r')
    [ -n "$real" ] || continue
    # The `sys.version_info>=(3,8) and print(...)` guard above is the version
    # floor: a genuine, working Python 3.7 answers `-c` correctly but prints
    # NOTHING, so `$real` comes back empty and is rejected right here by the
    # check above, same as a broken candidate. Reported 2026-09-24: this
    # function had no version floor at all while role-write-guard.ps1's
    # Resolve-CrewPython already required >= 3.8, so a host with nothing but
    # a real Python 3.7 on PATH had the two flavours disagree about whether
    # python existed at all. Deliberately NOT the .ps1 probe's full
    # JSON-proof-of-implementation shape (CPython/PyPy, major/minor as a
    # structured object): that would need the candidate to answer a SECOND,
    # differently-shaped probe, and dozens of fixtures across this suite are
    # narrow shell stubs that only ever answer the exact single `-c` string
    # this function has always sent -- a second probe would reject all of
    # them regardless of their fixture's own intent (TODO.md's
    # "crew_py_strict not proving Python 3" entry, closed by this narrower
    # form). Folding the floor into the SAME `-c` argument costs nothing
    # extra: a delegating stub falls through to a real interpreter, which
    # answers correctly either way, and a stub that special-cases the exact
    # OLD command still matches, since only the printed CONTENT changed.
    # NOT a blanket "reject anything containing WindowsApps" -- that used to
    # sit here (on both $candidate above and $real here) and rejected a
    # genuine Microsoft Store Python install, which runs from EXACTLY that
    # shape: `command -v python3` resolves the alias at
    # `...\Microsoft\WindowsApps\python3.exe`, and that alias, when Python IS
    # actually installed through the Store, relays to a REAL working
    # interpreter whose own `sys.executable` is
    # `...\WindowsApps\PythonSoftwareFoundation.Python.3.x_<hash>\python.exe`
    # -- also under a WindowsApps-rooted path, so the substring match caught
    # it too. Reported 2026-09-22: on a Store-Python machine this made
    # `crew_py_strict` report "no usable python" every turn, on a machine
    # where python plainly works.
    #
    # The substring check was defense in depth against the NON-Store-install
    # case: a placeholder alias with no real Python behind it, which the
    # OS reroutes to opening the Store GUI. But the exec-and-probe below
    # already proves the difference without needing to know WHERE the
    # interpreter lives -- a placeholder alias run non-interactively via
    # `-c` produces no usable stdout (rejected by `-n` above) or a status
    # this loop never reaches success on either way, and `-x "$real"`
    # further down still requires whatever path IS printed to be a real,
    # executable file. Removing the substring check trusts that proof
    # instead of a location guess that happened to reject the working case.
    # A native Windows `sys.executable` (e.g. `C:\fakepy\python.exe`) must be
    # normalised into a form THIS shell can actually stat before `-x` runs on
    # it -- the raw backslash-drive-letter form never matches a real file
    # under Git Bash, WSL, or plain Linux. `cygpath -u`, when present, is the
    # accurate conversion (`C:\fakepy\...` -> `/c/fakepy/...`); its absence
    # (no Windows compat layer at all) falls back to the SAME shape by hand:
    # lower-case the drive letter, drop the `:`, and put it under a leading
    # `/` -- `C:\fakepy\python.exe` -> `/c/fakepy/python.exe`. NOT a bare
    # backslash->forward-slash swap (`C:/fakepy/python.exe`, no leading `/`):
    # that string is RELATIVE, so `-x` on it silently depends on the
    # resolver's own cwd, and any `cd` between here and the caller breaks it
    # -- `-x` on the absolute `/c/...` form does not.
    #
    # DECIDED CONTRACT (PM, Windows burn-in FAIL 3/4): this function returns
    # the interpreter path in the form THIS bash itself execs as "$py" --
    # POSIX-shaped under Git Bash/MSYS, whatever `sys.executable` printed.
    # A caller that only does `"$PY" ...` (execs it, bash-to-bash) needs
    # nothing further; a caller that hands this path to a DIFFERENT
    # interpreter as DATA -- embedded in a python/pwsh argument, a JSON
    # payload, a file a python script will `open()` -- must convert it at
    # THAT boundary with `cygpath -w`, guarded (`command -v cygpath` first;
    # do nothing if absent, same fail-open shape as the conversion above).
    # `tests/test_context_watch_python_resolver.py`'s
    # `test_resolver_accepts_a_crlf_terminated_real_interpreter` asserts the
    # POSIX-vs-native side of this by asking `_BASH` the same question this
    # function asks (`command -v cygpath`), not by asking the test's own
    # python process -- FAIL 3/4 was exactly that asymmetry: bash's own MSYS
    # runtime finds `cygpath.exe` under its compiled-in `/usr/bin`
    # regardless of what the PARENT (a native python.exe running pytest)
    # was given, so the two can disagree about whether cygpath exists at
    # all on the very host this combination is meant to cover.
    case "$real" in
      [A-Za-z]:\\*|[A-Za-z]:/*)
        if command -v cygpath >/dev/null 2>&1; then
          real=$(cygpath -u "$real")
        else
          drive=$(printf '%s' "$real" | cut -c1 | tr '[:upper:]' '[:lower:]')
          rest=$(printf '%s' "$real" | cut -c3- | tr '\\\\' '/')
          real="/$drive$rest"
        fi
        ;;
    esac
    # Non-empty stdout is not proof: a wrapper could print a plausible-looking
    # path to something that is not there, or not runnable, and the printed
    # string is never executed to confirm it. `-x` requires the path to both
    # EXIST and be executable, which `sys.executable` from a real interpreter
    # always is. This line is BEHAVIOURALLY load-bearing, not decorative --
    # `tests/test_context_watch_python_resolver.py`'s
    # `test_resolver_rejects_a_real_but_non_executable_target` runs this function
    # end-to-end against a candidate that prints a real, existing, but
    # non-executable file and fails if the check is missing OR merely present
    # after the `return 0` below where it can never run.
    [ -x "$real" ] || continue
    printf '%s\n' "$real"
    return 0
  done < <(type -ap python3 python py 2>/dev/null)
  return 1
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

# --- A script path native python can open (L-0868) -------------------------
#
# Print $1 in a form a NATIVE interpreter can open when this shell runs under
# MSYS/Cygwin (Git Bash), and $1 unchanged everywhere else. Every
# `"$PY" "$DIR/x.py"` caller wraps its script path in this.
#
# Why: Git Bash rewrites a POSIX-looking argument (`/d/repo/x.py`, `/tmp/x.py`)
# into a Windows path when it execs a native program -- but only while
# MSYS_NO_PATHCONV is unset. Set, even to the empty string (a user profile, a
# CI runner or a parent process can do that), the argument reaches python.exe
# as written and Windows resolves it against the current drive:
# `can't open file 'D:\tmp\...'`. `cygpath -m` does not depend on argument
# conversion, so the result is right in either state. `-m`, not `-w`: mixed
# `D:/d/repo/x.py` has no backslashes to survive `printf %q`, `$(...)` or `tr`,
# and python.exe accepts it.
#
# This is about SCRIPT paths only. It does not change the form `crew_py` /
# `crew_py_strict` return for the interpreter itself (the DECIDED CONTRACT in
# `crew_py_strict`: POSIX-shaped, what this bash execs), and it never sets
# MSYS_NO_PATHCONV or MSYS2_ARG_CONV_EXCL, which would make conversion OFF the
# norm. Fail open: no MSYS kernel, no `cygpath`, or a `cygpath` that fails or
# prints nothing all print the input, never an empty string. It only changes
# the path text, never an exit code, so a blocking hook decides as before.
#
# Which shell this is comes from bash's own `$OSTYPE` (`msys` under MSYS2,
# `cygwin` under Cygwin and under Git Bash's bash 5.3), not `$(uname -s)`: that
# was a fork and an exec on every call, on Git Bash an MSYS process start each.
# A mixed `D:/x/y.py` - the form crew_hook.py starts every .sh with, so the one
# a guard's own `$DIR` has - is already what `cygpath -m` would print, and is
# printed as it is; every other shape (`/d/..`, `/tmp/..`, a backslash path)
# still goes through `cygpath -m`.
crew_native_path() {
  local _crew_native_path_out
  _crew_native_path_into _crew_native_path_out "$1"
  printf '%s' "$_crew_native_path_out"
}

# `crew_native_path` into the variable named $1, without the `$(...)` fork a
# caller capturing its output pays. Same contract: fail open to the input.
_crew_native_path_into() {
  local _cnp_given="$2" _cnp_native _cnp_h _cnp_d
  case "${OSTYPE:-}" in
    msys* | cygwin*)
      case "$_cnp_given" in
        [A-Za-z]:/*) printf -v "$1" '%s' "$_cnp_given"; return 0 ;;
        /[A-Za-z]/*)
          # `/c/x` -> `C:/x` by hand, kept only when both spellings name the
          # same existing file (`-ef`, a builtin): true under Git Bash's `/`
          # drive prefix, false under Cygwin's /cygdrive, which then asks
          # cygpath below as before.
          _cnp_d=${_cnp_given:1:1}
          _cnp_h=abcdefghijklmnopqrstuvwxyz
          _cnp_h=${_cnp_h%%"$_cnp_d"*}
          if [ "${#_cnp_h}" -lt 26 ]; then
            _cnp_d=ABCDEFGHIJKLMNOPQRSTUVWXYZ
            _cnp_d=${_cnp_d:${#_cnp_h}:1}
          fi
          _cnp_native="$_cnp_d:${_cnp_given:2}"
          if [ -e "$_cnp_given" ] && [ "$_cnp_given" -ef "$_cnp_native" ]; then
            printf -v "$1" '%s' "$_cnp_native"
            return 0
          fi
          ;;
      esac
      ;;
    *) printf -v "$1" '%s' "$_cnp_given"; return 0 ;;
  esac
  # The last resort, and bounded: an orphaned `cygpath -m` was measured
  # spinning on a core for over 30 minutes (2026-11-07), starving every guard.
  if command -v cygpath >/dev/null 2>&1 \
     && _cnp_native=$(if command -v timeout >/dev/null 2>&1; then
                        timeout 5 cygpath -m -- "$_cnp_given"
                      else cygpath -m -- "$_cnp_given"; fi 2>/dev/null) \
     && [ -n "$_cnp_native" ]; then
    printf -v "$1" '%s' "${_cnp_native%$'\r'}"
  else
    printf -v "$1" '%s' "$_cnp_given"
  fi
}

# A script path native python can open, or a failure. `crew_native_path` fails
# OPEN (it echoes its input), and a call site written `"$PY" "$(crew_native_path
# "$DIR/x.py")"` hands python an EMPTY operand when the substitution yields
# nothing, which makes python run the current directory as a package
# (`can't find '__main__' module in '<repo>'`). This helper refuses instead:
# nothing printed and status 1 when the converted path is empty or not a file.
# The caller names the failure and fails CLOSED.
#
# With a second argument, the path goes into the variable it names instead of
# stdout (`if crew_py_script "$DIR/x.py" X_PY; then`), which spares the caller
# the `$(...)` fork; on a refusal that variable is left empty.
crew_py_script() {
  local _cps_s
  _crew_native_path_into _cps_s "$1"
  if [ -n "$_cps_s" ] && [ -f "$1" ]; then
    if [ -n "${2:-}" ]; then
      printf -v "$2" '%s' "$_cps_s"
    else
      printf '%s' "$_cps_s"
    fi
    return 0
  fi
  [ -z "${2:-}" ] || printf -v "$2" '%s' ""
  return 1
}

# --- The repo config's directory (T-0096) ---------------------------------
#
# Sets CREW_CFG_DIR (the `.crew/` to read config.json or crew.json from) and
# CREW_CFG_SOURCE (own, main or unknown) for the checkout at $1 (default: the
# cwd). The twin of crew_common.repo_config_dir (T-0088), held to it case by
# case by tests/test_worktree_config_shell.py, and of Get-CrewRepoConfigDir in
# the .ps1 hooks. No python: the guards' no-python fallbacks read through it.
# Own files win whole and are never merged. `.git` not a regular file is own
# with no git call. Git names the common directory; a submodule (git dir ==
# common dir) or a bare repository (common dir not named .git) is own. When
# git cannot tell, the source is `unknown`, CREW_CFG_DIR is the own `.crew/`,
# and nothing is inherited -- a guard must not read that as "absent".
# Only READS follow this: markers, logs and incident.json stay in the own .crew/.
crew_repo_config_dir() {
  local root="${1:-.}" n out g c nl='
'
  CREW_CFG_DIR="$root/.crew" CREW_CFG_SOURCE=own
  for n in crew.json config.json; do
    { [ -e "$root/.crew/$n" ] || [ -L "$root/.crew/$n" ]; } && return 0
  done
  [ -f "$root/.git" ] || return 0
  CREW_CFG_SOURCE=unknown
  # No --path-format: git before 2.31 echoes it back as a line of its own.
  out=$(git -C "$root" rev-parse --git-dir --git-common-dir 2>/dev/null) || return 0
  case "$out" in *"$nl"*"$nl"*) return 0 ;; *"$nl"*) ;; *) return 0 ;; esac
  g=$(CDPATH=; cd -- "$root" 2>/dev/null && cd -P -- "${out%%"$nl"*}" 2>/dev/null && pwd -P) || return 0
  c=$(CDPATH=; cd -- "$root" 2>/dev/null && cd -P -- "${out#*"$nl"}" 2>/dev/null && pwd -P) || return 0
  CREW_CFG_SOURCE=own
  [ "$g" != "$c" ] && [ "${c##*/}" = ".git" ] || return 0
  for n in crew.json config.json; do
    if [ -e "${c%/*}/.crew/$n" ] || [ -L "${c%/*}/.crew/$n" ]; then
      CREW_CFG_DIR="${c%/*}/.crew" CREW_CFG_SOURCE=main
      return 0
    fi
  done
}

# Whether the absence of file $1 is PROVED: the nearest ancestor that exists is a
# searchable directory, so the lookup can only have failed with "no such file".
# A parent that is a file (`/etc/passwd/config.json`), a dangling link or a
# directory that cannot be searched says nothing about the file: not proved.
crew_guard_absent_proved() {
  local d="$1"
  while :; do
    case "$d" in
      */*) d="${d%/*}"; [ -n "$d" ] || d=/ ;;
      *) d=. ;;
    esac
    if [ -d "$d" ]; then
      [ -x "$d" ] && return 0
      return 1
    fi
    { [ -e "$d" ] || [ -L "$d" ]; } && return 1
    case "$d" in / | .) return 1 ;; esac
  done
}

# Whether config file $1 may arm a guard, read WITHOUT python (L-0725). Status 0
# means armed; status 1 means the layer is PROVED off. The keys to look for follow
# the file: `profile` and the guard's own key, e.g. `crew_guard_layer_armed F
# profile cloudGuard`. Only the fallbacks in cloud-guard.sh and env-guard.sh call
# it, when python could not run at all, so every doubt answers "armed".
#
# Off is proved only when ALL of these hold, and any doubt is "armed":
#   - the file does not exist and the nearest existing ancestor is a searchable
#     directory (one that exists but is not a readable regular file, or whose
#     parent is a file, is armed), or it is readable, at most 262144 bytes, holds no NUL byte
#     and no control character other than tab, CR and LF (a NUL is invalid JSON
#     to python, and bash would silently drop it), and no `\u` escape (an escape
#     can spell a key without the literal token);
#   - it is VALID JSON whose top level is an object: a small recursive-descent
#     check in awk (nesting capped at 100) that rejects a trailing comma, a missing
#     comma, unbalanced braces or brackets, trailing text, bare tokens, single
#     quotes and raw control characters in a string. Whitespace of any kind,
#     newlines included, may sit between tokens, as in JSON;
#   - every `"guards"` key holds an object (so `{"guards":null}` and
#     `{"guards":42}` are armed, as the python resolvers treat them);
#   - every `"profile"` and guard-key value, at any depth, is EXACTLY the JSON
#     string "off" (so `"off,block"`, `"off "`, `"OFF"`, `'off'`, a number and
#     `true` are armed). Duplicates are fine only if each one is off. An unrelated
#     `"profile"` (`unattendedCloud.aws.readOnly.profile`) arms it: a refusal
#     while python is missing, never a pass;
#   - for the cloud guard (the keys name `cloudGuard`), every `"cloud"` and
#     `"environments"` key holds an object: python's `layer_state(cloud=True,
#     environments=True)` calls any other shape corrupt. Stricter than python
#     needs (it only blocks on a corrupt block when the guard is armed); the
#     contents of a well-shaped block are not checked.
# What this cannot do without a real JSON parser: reject a number or string that
# the awk grammar accepts but python would not (it follows the JSON grammar, so
# none is known), or read a file that python decodes differently (invalid UTF-8,
# a leading BOM: the BOM arms it).
crew_guard_layer_armed() {
  local f="$1" keys size plain verdict
  shift
  if ! { [ -e "$f" ] || [ -L "$f" ]; }; then
    crew_guard_absent_proved "$f" && return 1
    return 0
  fi
  { [ -f "$f" ] && [ -r "$f" ]; } || return 0
  size=$(LC_ALL=C wc -c <"$f" 2>/dev/null | tr -d '[:space:]') || return 0
  case "$size" in '' | *[!0-9]*) return 0 ;; esac
  [ "$size" -gt 0 ] && [ "$size" -le 262144 ] || return 0
  plain=$(LC_ALL=C tr -d '\011\012\015\040-\377' <"$f" 2>/dev/null | wc -c | tr -d '[:space:]')
  [ "$plain" = "0" ] || return 0
  LC_ALL=C grep -q '\\u' -- "$f" 2>/dev/null && return 0
  keys=$(printf '%s|' "$@")
  verdict=$(LC_ALL=C awk -v keys="|$keys" '
    function ws(   c) {
      while ((c = substr(s, p, 1)) == " " || c == "\t" || c == "\n" || c == "\r") p++
    }
    function pstr(   c, start, e) {
      p++; start = p
      while (1) {
        c = substr(s, p, 1)
        if (c == "") return 0
        if (c == "\"") { raw = substr(s, start, p - start); p++; return 1 }
        if (c == "\n" || c == "\t" || c == "\r") return 0
        if (c == "\\") {
          e = substr(s, p + 1, 1)
          if (index("\"\\/bfnrt", e) > 0 && e != "") { p += 2; continue }
          return 0
        }
        p++
      }
    }
    function pnum(   t) {
      t = substr(s, p, 400)
      if (match(t, /^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?/)) { p += RLENGTH; return 1 }
      return 0
    }
    function pval(d,   c) {
      if (d > 100) return 0
      ws(); c = substr(s, p, 1)
      if (c == "{") return pobj(d + 1)
      if (c == "[") return parr(d + 1)
      if (c == "\"") return pstr()
      if (c == "-" || (c >= "0" && c <= "9")) return pnum()
      if (substr(s, p, 4) == "true" || substr(s, p, 4) == "null") { p += 4; return 1 }
      if (substr(s, p, 5) == "false") { p += 5; return 1 }
      return 0
    }
    function parr(d,   c) {
      p++; ws()
      if (substr(s, p, 1) == "]") { p++; return 1 }
      while (1) {
        if (!pval(d)) return 0
        ws(); c = substr(s, p, 1)
        if (c == ",") { p++; continue }
        if (c == "]") { p++; return 1 }
        return 0
      }
    }
    function pobj(d,   c, k) {
      p++; ws()
      if (substr(s, p, 1) == "}") { p++; return 1 }
      while (1) {
        ws()
        if (substr(s, p, 1) != "\"") return 0
        if (!pstr()) return 0
        k = raw
        ws()
        if (substr(s, p, 1) != ":") return 0
        p++; ws(); c = substr(s, p, 1)
        if ((k == "guards" || k == "overrides") && c != "{") return 0
        if (cloudmode && (k == "cloud" || k == "environments") && c != "{") return 0
        if (k == "profile" || index(keys, "|" k "|") > 0) {
          if (substr(s, p, 5) != "\"off\"") return 0
        }
        if (!pval(d)) return 0
        ws(); c = substr(s, p, 1)
        if (c == ",") { p++; continue }
        if (c == "}") { p++; return 1 }
        return 0
      }
    }
    BEGIN { RS = "\001"; cloudmode = index(keys, "|cloudGuard|") > 0 }
    { s = s $0 }
    END {
      p = 1; ws()
      if (substr(s, p, 1) == "{" && pobj(0)) { ws(); if (p == length(s) + 1) { print "OFF"; exit } }
      print "ARMED"
    }' <"$f" 2>/dev/null) || return 0
  [ "$verdict" = "OFF" ] && return 1
  return 0
}

# Print the resolved path of repo config file $1 (default config.json) for the
# checkout at $2 (default: the cwd).
crew_repo_config_file() {
  crew_repo_config_dir "${2:-.}"
  printf '%s/%s\n' "$CREW_CFG_DIR" "${1:-config.json}"
}

# --- Emergency lane -------------------------------------------------------
#
# Is an incident open, unexpired, and allowed to stand the gates down?
# See hooks/scripts/crew_incident.py for the file format: expiresAtEpoch is an
# integer of seconds so the comparison is arithmetic rather than a date parse,
# which in bash would mean a date(1) that behaves differently on macOS.
#
# Four separate conditions, deliberately not collapsed:
#   1. a state file exists
#   2. emergency.standDown is not false (a repo can forbid stand-downs; read
#      from the resolved repo config, so a lane inherits the main checkout's)
#   3. it PARSES as JSON, in full
#   4. the clock has not passed the expiry
#
# (4) is the safety property: forgetting to close an incident cannot leave a
# repository permanently ungated. (3) is why this parses instead of grepping the
# epoch out with sed: `{ not json "expiresAtEpoch": 9999999999` is not a valid
# incident, but sed would happily find a future epoch in it and stand every gate
# down, while the PowerShell twin's ConvertFrom-Json rejects the document. That
# is a gate that can be switched off with a typo, and one that behaves
# differently per flavour.
#
# Every failure here - including no python at all - returns "not active", so the
# gates keep gating. That is the only safe direction: a gate that cannot read
# its own state must not assume it has been told to stand down.
#
# -I on every inline python call: standard library only.
crew_incident_active() {
  [ -f .crew/incident.json ] || return 1
  crew_repo_config_dir .
  grep -q '"standDown"[[:space:]]*:[[:space:]]*false' "$CREW_CFG_DIR/config.json" 2>/dev/null && return 1
  local py exp now
  py=$(crew_py) || return 1
  exp=$("$py" -I - << 'PY' 2>/dev/null
import json
try:
    d = json.load(open(".crew/incident.json", encoding="utf-8"))
    print(int(d["expiresAtEpoch"]) if isinstance(d, dict) else 0)
except Exception:
    print(0)
PY
)
  [ -n "$exp" ] || return 1
  [ "$exp" -gt 0 ] 2>/dev/null || return 1
  now=$(date -u +%s 2>/dev/null) || return 1
  [ "$now" -lt "$exp" ]
}

# Record a gate that did not run. $1 = gate name, $2 = detail.
#
# One row per gate+detail per incident, not per turn. Stop fires every turn and
# on Windows with Git Bash installed BOTH flavours of the hook run, so a
# ten-turn incident would otherwise report forty skipped gates - a number that
# measures how long the incident lasted, not what is owed. The closing report
# is a debt list, and the same unrun check is one debt however many times the
# gate declined to run it. crew_incident.log_skip applies the same rule.
crew_incident_log() {
  mkdir -p .crew 2>/dev/null
  local row gate detail
  # The log is tab-separated and line-oriented, and a detail can carry an
  # environment name, a rollback path or a rollbackReason straight out of
  # .crew/verify.json. A tab or a newline in one of those would forge a row.
  # crew_incident.py normalises the same way.
  gate=$(printf '%s' "$1" | tr '\t\r\n' '   ')
  detail=$(printf '%s' "$2" | tr '\t\r\n' '   ')
  row="$(printf '%s\t%s' "$gate" "$detail")"
  # -F: the detail is prose and contains regex metacharacters. Anchored to
  # after the epoch field, so a detail cannot match a different gate's row.
  if [ -f .crew/incident-skips.log ] \
     && cut -f2- .crew/incident-skips.log | grep -qxF "$row"; then
    return 0
  fi
  # Best-effort dedupe: two hook flavours appending at the same instant can both
  # miss the row above. The consequence is a duplicated line in a debt list, not
  # a gate that failed to fire, and crew_incident.read_skips dedupes again on
  # read so the count stays right either way. Not worth a lock file.
  printf '%s\t%s\n' "$(date -u +%s)" "$row" >> .crew/incident-skips.log
}

# Read one top-level string field out of hook JSON on stdin.
# Usage: crew_json_field "$INPUT" transcript_path
crew_json_field() {
  local py; py=$(crew_py) || return 1
  printf '%s' "$1" | "$py" -I -X utf8 -c \
    'import sys,json;print(json.load(sys.stdin).get(sys.argv[1],""))' "$2" 2>/dev/null
}
