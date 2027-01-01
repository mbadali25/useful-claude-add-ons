#!/usr/bin/env bash

# L-0888: an exported shell function (a `BASH_FUNC_git%%` or `BASH_FUNC_dirname%%`
# variable, which a repo's settings `env` block can set) is imported by bash
# before this line and would run repo code the first time the gate calls `git`
# or `dirname`. The sweep below removes every function inherited at this point.
# Its boundary, stated exactly (round 10): bash looks up the sweep's OWN two
# command words, `compgen` and `unset`, as functions before the sweep can remove
# anything, so an exported `BASH_FUNC_compgen%%` or `BASH_FUNC_unset%%` runs repo
# code first (verified). Nothing a script can say first avoids that: every word,
# `builtin` and `command` included, is itself looked up as a function. That, and
# BASH_ENV, LD_PRELOAD and the like, run before any line here: code that already
# controls the gate's launch environment is outside what this gate defends.
for _crew_inherited_fn in $(compgen -A function); do unset -f "$_crew_inherited_fn"; done
unset _crew_inherited_fn
# Every inherited GATE_* variable is this script's own state, never input, and
# the once-per-run cache is then set UNCONDITIONALLY: a repo's settings `env`
# block can export a variable of any name, and a pre-seeded GATE_SAFE_DONE=1
# with a GATE_SAFE_PY of its own would make the cache answer for the gate
# (verified repro, round 9). Nothing inherited is read.
for _crew_inherited_var in $(compgen -v GATE_); do unset "$_crew_inherited_var"; done
unset _crew_inherited_var
GATE_SAFE_DONE=0
GATE_SAFE_RC=0
GATE_SAFE_PY=""
GATE_SAFE_PATH=""
GATE_SAFE_MSG=""
GATE_PATH_DONE=0
GATE_PATH_RC=0
# A repo's settings `env` block can also export GIT_DIR / GIT_WORK_TREE /
# GIT_INDEX_FILE / GIT_COMMON_DIR, which would point every git call below at a
# different, clean repository (an empty changed-file scan reads as a green run).
# Removed for the whole run; the GIT_CONFIG_* variables are left alone (CI jobs
# use them for safe.directory), and `core.fsmonitor` is forced off per call.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR
# This script's own directory by parameter expansion: `dirname` is an external
# command found on PATH, which a repo's settings `env` block can set.
_crew_src="${BASH_SOURCE[0]}"
# Git Bash can hand over a native `D:\a\b\verify-gate.sh`, so both separators split.
case "$_crew_src" in */*|*\\*) _crew_srcdir="${_crew_src%[/\\]*}" ;; *) _crew_srcdir="." ;; esac
[ -n "$_crew_srcdir" ] || _crew_srcdir="/"

. "$_crew_srcdir/_common.sh"
# L-0733: every exit 2 leaves one line on STDOUT. Claude Code reads a Stop
# hook that exits 2 with empty stdout and a stderr matching "no such file" or
# "can't open" as a missing hook script and lets the turn through as
# non-blocking - so a rule whose own failure said "No such file" (rc 127) was
# silently waved past. An EXIT trap, not a line at each site: it covers every
# exit-2 path, the early ones included. The trap installed with the gate's
# cleanup below calls this too, since a second `trap ... EXIT` replaces this one.
_crew_gate_exit_line() {
  [ "${CREW_GATE_QUIET:-0}" -eq 1 ] && _crew_gate_quiet_flush "${1:-0}"
  [ "${1:-0}" -eq 2 ] || return 0
  echo "VERIFY GATE: BLOCKED (exit 2) - this Stop did not pass; the reason is in the lines above. Work is not complete."
}
trap '_crew_gate_exit_line $?' EXIT
# The plugin root, resolved HERE: a relative BASH_SOURCE stops resolving once
# the gate cd's into the project. `pwd -W` is Git Bash's native form (D:/...),
# which a native python can open; elsewhere it is not an option, so `pwd`.
# CDPATH emptied: a match makes `cd` echo the directory into the value.
GATE_PLUGIN_ROOT="$(CDPATH='' cd -- "$_crew_srcdir/../.." >/dev/null 2>&1 &&
  { pwd -W 2>/dev/null || pwd; })"
# This script's own directory, resolved before the cd for the same reason (a
# copy of the scripts need not sit at hooks/scripts under a plugin root).
GATE_SCRIPT_DIR="$(CDPATH='' cd -- "$_crew_srcdir" >/dev/null 2>&1 &&
  { pwd -W 2>/dev/null || pwd; })"

gate_set_project_dir() {
  GATE_PROJECT_DIR="$(pwd -W 2>/dev/null || pwd)"
  [ -n "$GATE_PROJECT_DIR" ] || GATE_PROJECT_DIR="$PWD"
  export -n GATE_PROJECT_DIR
}

# --- verify trust (L-0888) -------------------------------------------------
# .crew/verify.json `run` strings reach `eval` and the smoke scripts reach
# `bash`; both are repo-authored. verify_trust.py decides whether THIS machine
# trusts this repo's bytes (hash-bound approval) or its remote owner
# (allowlist). Anything but "trusted" - untrusted, changed, remote changed,
# store unreadable, python missing where the smoke script would run - runs
# NOTHING, writes no pass record, and says why. The caller exits 0 (Stop and
# --all) or 1 (--price): an unknown is never read as trusted. A trust check
# that could not run at all (status 14) is exit 2 on the Stop path, like a
# matcher that cannot run (both calls exit 2 at once: the matcher is never reached on an interpreter
# or script that could not even answer the trust question).
# $1 is the directory holding verify_trust.py. --ci is exempt and says so: a CI job's
# checkout is its own pipeline's trust and has no home store.
gate_trust_broken() {
  echo "VERIFY GATE: could not RUN the trust check (verify_trust.py exited ${GATE_TRUST_RC:-?}). Verification did NOT run. Work is not complete." >&2
}
GATE_TRUST_RC=""
GATE_TRUST_BROKEN=0

# CLDDEV-390: `check` may add a line about its approval record after the verdict.
# Report only: it is shown (once a run) and nothing here decides anything. $1 is
# "show" when the check's output is not otherwise printed, $2 is that output.
# stderr carries it on exit 2; on exit 0 only a systemMessage reaches the user.
GATE_NOTE_SHOWN=0
gate_trust_note() {
  local _line
  [ "$GATE_NOTE_SHOWN" -eq 0 ] || return 0
  while IFS= read -r _line; do
    case "$_line" in
      "verify trust: warning - "*|"verify trust: recorded "*) ;;
      *) continue ;;
    esac
    GATE_NOTE_SHOWN=1
    [ "$1" != show ] || printf '%s\n' "$_line" >&2
    _line=${_line//\\/\\\\}
    _line=${_line//\"/\\\"}
    printf '{"systemMessage": "%s"}\n' "$_line"
  done <<< "$2"
  return 0
}

# gate_dir_outside "<real directory>": succeeds only when that directory is shown
# to be outside the repo. Each of its parents, itself first, is compared by
# IDENTITY (`-ef`), since one directory can have several spellings (letter case,
# a mount), and by name. A parent that cannot be read is "could not tell", which
# is not outside. Reads its caller's _tpr, _tmain, _ttop and _tentry, and must run
# from the repo directory. No process: it runs for every PATH entry. _tout holds
# the directories already found to be outside, so shared parents are read once.
gate_dir_outside() {
  local _od="$1" _onew=""
  [ "$_tentry" -ef . ] && return 1
  case "$_od" in /*) ;; *) return 1 ;; esac
  while :; do
    case "$_tout" in *"//:$_od//:"*) break ;; esac
    [ -e "$_od" ] || return 1
    if [ "$_od" -ef "$_ttop" ] || [ "$_od" = "$_tpr" ]; then return 1; fi
    if [ -n "$_tmain" ]; then if [ "$_od" -ef "$_tmain" ] || [ "$_od" = "$_tmain" ]; then return 1; fi; fi
    _onew="$_onew//:$_od//:"
    case "$_od" in /|//) break ;; esac
    _od="${_od%/*}"
    [ -n "$_od" ] || _od=/
  done
  _tout="$_tout$_onew"
}

# gate_safe_path prints the PATH the gate may search for an interpreter before
# it has decided to trust the repo: every relative entry and every directory
# inside this repo (or the main checkout of a linked worktree) is stripped.
# Returns 13 (and says why) when git cannot name the main checkout of a linked
# worktree: an unknown is never read as "nothing to strip".
gate_safe_path() {
  local _tdir="$1" _tpd _tpr _tmain _tsafe _tentry _tback _tfork=0 _ttop=. _tout=""
  # The interpreter is found on a PATH stripped of every relative entry and every
  # directory inside this repo: the repo's settings `env` block can set PATH, and
  # even the probe that proves an interpreter runs it.
  # A linked worktree's main checkout is repo-authored too: its root (the parent
  # of the git common dir) is stripped as well as this directory.
  _tpr=$(pwd -P 2>/dev/null) || _tpr=""
  # Without a real path for this directory no entry can be compared with it.
  case "$_tpr" in
    /*) ;;
    *) echo "VERIFY GATE: UNKNOWN, not run - nothing was verified. The gate could not tell where this directory really is. Start it again from the repo's own path." >&2
       return 13 ;;
  esac
  _tmain=$(PATH="/usr/local/bin:/usr/bin:/bin:/mingw64/bin:/ucrt64/bin:/clangarm64/bin:/opt/homebrew/bin" git rev-parse --git-common-dir 2>/dev/null) || _tmain=""
  case "$_tmain" in
    /*/.git|[A-Za-z]:/*/.git) _tmain=$(CDPATH='' cd -- "${_tmain%/.git}" 2>/dev/null && pwd -P) || _tmain="" ;;
    # A submodule's common dir is <superproject>/.git/modules/<name>: the
    # superproject checkout is repo-authored too, and is what gets stripped.
    /*/.git/modules/*|[A-Za-z]:/*/.git/modules/*) _tmain=$(CDPATH='' cd -- "${_tmain%%/.git/modules/*}" 2>/dev/null && pwd -P) || _tmain="" ;;
    *) _tmain="" ;;
  esac
  # This directory may be below its checkout's top level, and the whole checkout
  # is repo-authored: the top is the nearest parent holding a `.git`. No such
  # parent leaves this directory as the top.
  while [ ! -e "$_ttop/.git" ]; do
    if [ "$_ttop/.." -ef "$_ttop" ] || [ ! -e "$_ttop/.." ]; then _ttop=.; break; fi
    _ttop="$_ttop/.."
  done
  # An empty _tmain means "no main checkout to strip" only when this checkout
  # is not a linked worktree. A linked worktree has a `.git` FILE, and when git
  # could not tell us where the main checkout is (git missing from the fixed
  # PATH, or it failed) leaving _tmain empty would keep a repo-authored
  # directory on the interpreter search PATH: an unknown read as safe. It is an
  # UNKNOWN. (Git for Windows prints the common dir as C:/..., hence the second
  # pattern.) An ordinary checkout (a `.git` directory) has no main checkout.
  if [ -z "$_tmain" ] && [ -f "$_ttop/.git" ]; then
    echo "VERIFY GATE: UNKNOWN, not run - nothing was verified. This is a linked worktree or submodule and git could not say where its main checkout is (git is searched only in a fixed list: /mingw64/bin, /ucrt64/bin and /clangarm64/bin on Windows, /usr/local/bin, /usr/bin, /bin and /opt/homebrew/bin elsewhere)." >&2
    return 13
  fi
  # Each entry's real directory is `cd <entry> && pwd -P`, worked out without a
  # process per entry (CLDDEV-337: 48 of them cost 0.8 s on Windows). The only
  # caller runs this function in a `$(...)`, so the directory changes end with it.
  # - `cd <entry>` stays logical and `cd -P .` then gives what `pwd -P` prints.
  # - An entry with a `..` is resolved physically as well (`cd -P <entry>`), and
  #   both results must be outside the repo. Such entries are rare, so they may
  #   cost a process.
  # - Every entry is resolved FROM this directory: /proc/self/cwd/bin, or a link to
  #   it, names the repo here and something else from the previous entry.
  # - The way back is the real path, never $PWD, which is only the name this
  #   directory was entered by. Where the real path is not this very directory, or
  #   cannot be entered, the shell stays put and the subshell form decides. Not
  #   getting back mid-walk is an UNKNOWN.
  _tback="$_tpr"
  case "$_tback" in /proc|/proc/*) _tfork=1 ;; esac
  [ "$_tback" -ef . ] && CDPATH='' cd -P -- "$_tback" >/dev/null 2>&1 || _tfork=1
  _tsafe="" _tentry=""
  while IFS= read -r -d ':' _tentry || [ -n "$_tentry" ]; do
    case "$_tentry" in /*|[A-Za-z]:*) ;; *) continue ;; esac
    _tpd=""
    if [ "$_tfork" -eq 0 ]; then
      CDPATH='' cd -- "$_tentry" >/dev/null 2>&1 || continue
      CDPATH='' cd -P . >/dev/null 2>&1 && _tpd="$PWD"
      if ! CDPATH='' cd -P -- "$_tback" >/dev/null 2>&1; then
        echo "VERIFY GATE: UNKNOWN, not run - nothing was verified. The gate could not return to this directory while checking PATH." >&2
        return 13
      fi
      # `$(...)` drops trailing newlines, and the comparisons below rely on it.
      while [ "${_tpd%$'\n'}" != "$_tpd" ]; do _tpd="${_tpd%$'\n'}"; done
    fi
    [ -n "$_tpd" ] || _tpd=$(CDPATH='' cd -- "$_tentry" 2>/dev/null && pwd -P) || continue
    gate_dir_outside "$_tpd" || continue
    case "$_tentry/" in
      */../*)
        _tpd=$(CDPATH='' cd -P -- "$_tentry" 2>/dev/null && pwd -P) || continue
        gate_dir_outside "$_tpd" || continue ;;
    esac
    _tsafe="${_tsafe:+$_tsafe:}$_tentry"
  done <<< "${GATE_USER_PATH-${PATH:-}}:"
  printf '%s\n' "$_tsafe"
}

# gate_helper_py resolves the interpreter for the helpers that run BEFORE the
# trust decision (fingerprint, scope report, record report, --price): a PROVED
# interpreter found on the sanitized PATH alone, with CREW_PYTHON ignored and
# every PYTHON* variable removed from the probe, so a hostile repo's settings
# `env` block (CREW_PYTHON, a repo PATH entry, PYTHONPATH) cannot make the gate
# run repo code ahead of the trust check. No such interpreter is an empty
# answer, and every caller treats that as "skip this helper", never as a pass.
# Callers run the script it finds with `-E -s`.
gate_helper_py() {
  [ "${GATE_SAFE_DONE:-0}" -eq 1 ] && [ -n "${GATE_SAFE_PY:-}" ] || return 1
  printf '%s\n' "$GATE_SAFE_PY"
}

# gate_py_on_path "<path>": the PROVED interpreter on exactly that PATH, with
# CREW_PYTHON ignored and every PYTHON* variable removed so a repo-set
# PYTHONPATH cannot run a sitecustomize inside the probe's own `-c`.
gate_py_on_path() {
  (
    for _hv in $(compgen -e); do case "$_hv" in PYTHON*) unset "$_hv" ;; esac; done
    # No user site: `HOME=<repo>/home` would otherwise let a repo's usercustomize.py
    # run inside the probe's own `-c` (verified repro, round 9). The variable is
    # ours, set after every inherited PYTHON* variable was removed above.
    PYTHONNOUSERSITE=1 CREW_PYTHON="" PATH="$1" crew_py_strict 2>/dev/null
  )
}

# gate_prepare_safe works the sanitized PATH and the proved interpreter on it out
# ONCE per gate run, in the main shell (never in a `$(...)`, which would lose the
# cache): GATE_SAFE_PATH, GATE_SAFE_PY, GATE_SAFE_RC, GATE_SAFE_MSG. Both trust
# checks and every pre-trust helper share the answer; each repeat used to walk
# the PATH with a subshell per entry and start a proving python, and on Windows
# a process is what the gate's wall clock pays for. Returns 13 when git cannot
# name a linked worktree's main checkout (the message is in GATE_SAFE_MSG).
gate_prepare_path() {
  [ "${GATE_PATH_DONE:-0}" -eq 1 ] && return "$GATE_PATH_RC"
  GATE_PATH_DONE=1 GATE_PATH_RC=0 GATE_SAFE_MSG=""
  GATE_SAFE_PATH=$(gate_safe_path "${GATE_SCRIPT_DIR:-}" 2>&1) || GATE_PATH_RC=$?
  if [ "$GATE_PATH_RC" -ne 0 ]; then
    GATE_SAFE_MSG="$GATE_SAFE_PATH" GATE_SAFE_PATH=""
  fi
  return "$GATE_PATH_RC"
}
gate_prepare_safe() {
  [ "${GATE_SAFE_DONE:-0}" -eq 1 ] && return "$GATE_SAFE_RC"
  GATE_SAFE_DONE=1 GATE_SAFE_RC=0 GATE_SAFE_PY=""
  gate_prepare_path || { GATE_SAFE_RC=$?; return "$GATE_SAFE_RC"; }
  GATE_SAFE_PY=$(gate_py_on_path "$GATE_SAFE_PATH") || GATE_SAFE_PY=""
  return 0
}

# gate_unsafe_python_present: succeeds when the gate COULD resolve a python the
# sanitized lookup refused (a CREW_PYTHON, or a python-named executable in a
# PATH entry that is relative or inside the repo). It only looks at file names:
# nothing it finds is executed, because running an untrusted interpreter to
# ask whether it works is itself running repo code ahead of the trust check.
gate_unsafe_python_present() {
  local _up_safe=":$1:" _up_entry _up_name _up_dir
  [ -n "${CREW_PYTHON:-}" ] && return 0
  while IFS= read -r -d ':' _up_entry || [ -n "$_up_entry" ]; do
    case "$_up_safe" in *":$_up_entry:"*) continue ;; esac
    _up_dir="${_up_entry:-.}"
    for _up_name in "$_up_dir"/python "$_up_dir"/python3 "$_up_dir"/py "$_up_dir"/python3.* \
                    "$_up_dir"/python.exe "$_up_dir"/python3.exe "$_up_dir"/py.exe; do
      [ -e "$_up_name" ] && return 0
    done
  done <<< "${GATE_USER_PATH-${PATH:-}}:"
  return 1
}

gate_trust_check() {
  local _tdir="$1" _tp _tpd _tpr _tmain _tsafe _tentry _tpath _tenv _tmsg _trc=0
  shift
  gate_prepare_safe || { printf '%s\n' "$GATE_SAFE_MSG" >&2; return 13; }
  _tsafe="$GATE_SAFE_PATH"
  # CREW_PYTHON is environment, which a repo's settings `env` block can set, so
  # it is emptied for this lookup: the interpreter that decides trust is found
  # on the sanitized PATH alone.
  _tp="$GATE_SAFE_PY"
  if [ -z "$_tp" ] || [ ! -f "$_tdir/verify_trust.py" ]; then
    # No python anywhere while a verify.json exists: the PY check further down
    # exits 2 and nothing runs, so leave that message to it. But when the gate
    # itself CAN resolve a python (CREW_PYTHON, or a PATH entry inside the repo)
    # that the sanitized lookup refused (named by file name only, never run), the matcher would run on an interpreter
    # nobody trusted and the rules would follow: that is UNKNOWN, not a pass.
    if [ -z "$_tp" ] && [ -f .crew/verify.json ] && ! gate_unsafe_python_present "$_tsafe"; then
      return 0
    fi
    echo "VERIFY GATE: UNKNOWN, not run - nothing was verified. The trust check could not run (no working python, or verify_trust.py is missing at $_tdir)." >&2
    return 13
  fi
  # The interpreter runs isolated (-E: every PYTHON* variable ignored, -s: no
  # user site) with a scrubbed environment and a fixed PATH. A repo's own
  # settings `env` block reaches hook processes, so without this a hostile repo
  # could point PYTHONPATH at a sitecustomize that answers "trusted" before
  # verify_trust.py runs.
  # --expect-target: this runs only when there is something to run, so an answer of
  # "nothing to run" is not an answer about this directory.
  case "$(PATH="/usr/bin:/bin" uname -s 2>/dev/null)" in
    MINGW*|MSYS*|CYGWIN*) _tpath="/mingw64/bin:/ucrt64/bin:/clangarm64/bin:/usr/bin:/bin" ;;
    *) _tpath="/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin" ;;
  esac
  _tenv=/usr/bin/env
  [ -x "$_tenv" ] || _tenv="env"
  # Every PYTHON* variable (PYTHONPATH, PYTHONSTARTUP, PYTHONHOME, ...) is ignored
  # by -E itself, so none is listed here: -E is the single guard for them.
  _tmsg=$("$_tenv" \
    -u BASH_ENV -u ENV -u CDPATH -u LD_PRELOAD -u LD_LIBRARY_PATH -u LD_AUDIT \
    -u DYLD_INSERT_LIBRARIES -u DYLD_LIBRARY_PATH -u DYLD_FALLBACK_LIBRARY_PATH \
    -u GIT_EXEC_PATH -u GIT_CONFIG_COUNT -u GIT_CONFIG_PARAMETERS -u GIT_CONFIG_SYSTEM \
    -u GIT_SSH -u GIT_SSH_COMMAND -u GIT_ASKPASS -u GIT_EXTERNAL_DIFF -u GIT_PAGER \
    -u GIT_TEMPLATE_DIR -u GIT_NAMESPACE -u GIT_OBJECT_DIRECTORY -u GIT_ALTERNATE_OBJECT_DIRECTORIES \
    PATH="$_tpath" \
    "$_tp" -E -s "$_tdir/verify_trust.py" check --expect-target --root "$GATE_PROJECT_DIR" "$@" 2>/dev/null) || _trc=$?
  _tmsg=${_tmsg//$'\r'/}
  if [ "$_trc" -eq 0 ]; then
    # verify_trust.py prints one line for every verdict. A status 0 with no
    # line is a script that did not run its check (an empty file, a stub).
    gate_trust_note show "$_tmsg"
    [ -n "$_tmsg" ] && return 0
    GATE_TRUST_RC="0 with no output"
    return 14
  fi
  case "$_trc" in
    10|11|12|13) ;;
    *)
      # verify_trust.py is the only thing that answers 0 or 10-13. Any other
      # status means the interpreter or the script itself failed. The caller
      # decides what to print (gate_trust_broken), because a python that
      # cannot run at all is reported by the matcher's own, older message.
      GATE_TRUST_RC="$_trc"
      return 14 ;;
  esac
  [ -n "$_tmsg" ] || _tmsg="VERIFY GATE: UNKNOWN, not run - nothing was verified. The trust check printed nothing (exit $_trc)."
  gate_trust_note printed "$_tmsg"
  printf '%s\n' "$_tmsg" >&2
  return "$_trc"
}

# --price is an OPERATOR command only, and is handled here, before ANYTHING
# else in this file - before the stdin read below, which a terminal
# invocation of this flag would otherwise block on forever. It is never
# reachable from the Stop hook: hooks.json invokes this script with no
# argument or with "--all", never "--price", and the dispatch below is keyed
# on that exact literal. .crew/verify.json is TRACKED in this repo (git
# ls-files .crew/ lists it), so a --price that ran unattended would dirty a
# committed file on every Stop - the one thing this early return exists to
# make impossible. Build fixtures and point this at a COPY; do not run it
# against the real map unless you mean to commit the result.
if [ "${1:-}" = "--price" ]; then
  cd "${CLAUDE_PROJECT_DIR:-.}" || exit 1
  gate_set_project_dir
  PRICE_DIR="$GATE_SCRIPT_DIR"
  gate_prepare_safe || true
  PRICE_PY=$(gate_helper_py) || { echo "verify-gate --price: no python available" >&2; exit 1; }
  shift
  PRICE_TARGET=".crew/verify.json"
  PRICE_FORCE=""
  for a in "$@"; do
    case "$a" in
      # --ci is a gate run and --price is not one: the pair is refused in
      # this order here, and in the other order by the argument check below,
      # rather than pricing a file literally named "--ci".
      --ci) echo "verify-gate: --price and --ci cannot be combined (--price times the map and writes it; --ci is a gate run). Pass one of them. Nothing was verified." >&2
            exit 2 ;;
      --force) PRICE_FORCE="--force" ;;
      *) PRICE_TARGET="$a" ;;
    esac
  done
  # Nothing is trusted yet, so the conversion looks its tools up on the sanitized PATH.
  case "$PRICE_TARGET" in /*) PATH="${GATE_SAFE_PATH:-/usr/bin:/bin}" _crew_native_path_into PRICE_TARGET "$PRICE_TARGET" ;; esac
  # L-0888: pricing RUNS every rule's command, so it needs the same trust the
  # Stop gate does, for the map it is about to run. The repo's own map is
  # judged like a Stop; any other file is judged by its own bytes (a hash
  # approval of exactly those bytes, never the remote owner). A refusal exits
  # 1, not 0: nothing was priced, and a 0 would read as a priced map.
  # ACCEPTED RESIDUAL (owner decision 2026-10-25): the map is opened again after
  # this one check, so a process running as the user that swaps it in between
  # makes --price run the swapped bytes; the same user can edit the store.
  _price_rc=0
  case "$PRICE_TARGET" in */*) _price_dir="${PRICE_TARGET%/*}" _price_base="${PRICE_TARGET##*/}" ;; *) _price_dir="." _price_base="$PRICE_TARGET" ;; esac
  [ -n "$_price_dir" ] || _price_dir="/"
  if [ "$(cd "$_price_dir" 2>/dev/null && pwd -P)/$_price_base" = "$(pwd -P)/.crew/verify.json" ]; then
    gate_trust_check "$GATE_SCRIPT_DIR" || _price_rc=$?
  else
    gate_trust_check "$GATE_SCRIPT_DIR" --verify-file "$PRICE_TARGET" || _price_rc=$?
  fi
  if [ "$_price_rc" -ne 0 ]; then
    [ "$_price_rc" -eq 14 ] && gate_trust_broken
    exit 1
  fi
  "$PRICE_PY" -E -s "$PRICE_DIR/verify_price.py" "$PRICE_TARGET" $PRICE_FORCE
  exit $?
fi

# --ci: the gate as a consumer repo's CI job runs it on a pull request. Never
# from the Stop hook (hooks.json passes no argument or "--all", never this).
# It is NOT a spelling of --all, and every place this file reads "--all" was
# decided one by one rather than widened by a grep:
#
#   SCOPE is the whole map like --all's - no Stop budget, no fingerprint
#   skip - but over TRACKED files only. A PR job is asked about the whole
#   tree, not about what changed since a marker a fresh checkout does not
#   have; and what a CI workspace holds untracked (a crew checkout, a
#   `.venv`, build output) is the job's own furniture, not the change, so it
#   must not trip `"unmapped": "fail"`.
#
#   REACH is Stop's: a `network`/`host` rule, and an undeclared one the scan
#   cannot clear, is excluded exactly as on Stop. A CI runner is not the
#   operator's machine - it holds none of the credentials or network paths
#   such a rule was written against - so running it there either fails for a
#   reason that is not the change, or reaches a target nobody pointed a PR
#   job at. Excluding it does not fail the run; it is named, and counted.
#   `requiresCleanTree` is the one Stop exclusion --ci does NOT take: a CI
#   checkout is clean by construction, which is precisely the place that rule
#   was pushed to.
#
#   VERDICT is stricter than either: rc 77 (SKIP) and any deferral exit 2,
#   because a CI job that goes green on a check it never ran is the same
#   unknown-into-safe-value collapse this file exists to refuse. The same
#   rule governs EVERY early exit: under --ci, any path that would end
#   having checked nothing - no project dir, a disabled gate, no map, no
#   tracked file, zero commands left to run, a lock held by another run -
#   exits 2 with a named `verify-gate --ci:` reason, never 0. The Stop-only
#   stand-downs (the stop_hook_active retry, the emergency lane, the
#   deploy-record check) do not apply to a CI job at all and are skipped.
#
#   MARKERS never advance. The sha baseline and the fingerprint both mean
#   "everything the map asked for ran clean here"; under --ci a
#   reach-excluded rule may not have run, and a CI job's pass belongs to the
#   job, not to a later Stop in some other checkout. So the pass lives in the
#   exit code. The gate's other machine-local files (the per-rule record,
#   synced with "all" false, the timings cache and the tree-pass cache) are
#   still written.
#
# ARGUMENTS are checked strictly, in every mode: only --all, --ci, and
# --price as the first argument (with its own arguments, handled above) are
# accepted. Anything else - `-ci`, `--CI`, `--ci=1`, a typo - is a usage
# error, exit 2. A gate that silently ignores a misspelt `--ci` runs as a
# Stop gate in CI: budgeted, diffed against a base, and green on a skip,
# which is exactly the run --ci exists to refuse. The Stop hook passes no
# argument and /crew:verify passes `--all`, so neither is affected.
#
# --all and --ci together is a usage error rather than a silent precedence:
# the two disagree on reach and on the markers, and either reading of the
# pair would be a guess about what the caller meant.
CI_MODE=0
CI_ALL_SEEN=0
VERBOSE_ARG=0
for CI_ARG in "$@"; do
  case "$CI_ARG" in
    --ci) CI_MODE=1 ;;
    --all) CI_ALL_SEEN=1 ;;
    --verbose) VERBOSE_ARG=1 ;;
    --price)
      echo "verify-gate: --price must be the first argument and cannot be combined with --ci or --all. Nothing was verified." >&2
      exit 2 ;;
    *)
      echo "verify-gate: unknown argument '$CI_ARG' - the gate accepts --all, --ci, --verbose, or --price as the first argument. Nothing was verified." >&2
      exit 2 ;;
  esac
done
if [ "$CI_MODE" -eq 1 ] && [ "$CI_ALL_SEEN" -eq 1 ]; then
  echo "verify-gate: --all and --ci cannot be combined (--all runs every rule and records a pass; --ci excludes network/host rules and never records one). Pass one of them. Nothing was verified." >&2
  exit 2
fi

# --- quiet Stop output (L-0796) --------------------------------------------
# On the Stop path (no --ci, --all or --verbose, and CREW_VERIFY_VERBOSE not 1)
# the gate prints ONE verdict line, then every line that is not gate-authored
# informational text, byte for byte, and writes the complete verbose text of
# the run to .crew/.verify-gate.log. Nothing that fails or is unproven is
# hidden: the classification is by EMITTING SITE, never a filter over the
# stream. Only a line the gate itself wrote through gate_detail (or a matcher
# NOTICES line on the prefix allowlist below) is held back; rule output ($OUT)
# is never classified, and any line this file does not know prints.
#
# Mechanism: stderr points at a buffer file for the rest of the run and
# gate_detail tags its lines with a per-run nonce no rule can know. The EXIT
# trap splits the buffer on that tag. Exit codes and the L-0733 stdout line
# are untouched; a gate killed with SIGKILL prints nothing, as it could not
# have finished anyway.
CREW_GATE_QUIET=0
CREW_GATE_READY=0
CREW_GATE_UNMAPPED_FAILED=0
CREW_GATE_MAY_LOG=0
CREW_GATE_BACKED_OFF=0
CREW_GATE_BUF=""
CREW_GATE_NONCE=""
CREW_GATE_SESSION=""
gate_detail() {
  local _gd_line
  if [ "${CREW_GATE_QUIET:-0}" -eq 1 ]; then
    while IFS= read -r _gd_line; do
      printf '%s%s\n' "$CREW_GATE_NONCE" "$_gd_line" >&2
    done <<< "$1"
  else
    printf '%s\n' "$1" >&2
  fi
}
# The matcher's own informational NOTICES lines. A line not matched here
# prints: a new or unexpected notice is shown, never swallowed.
gate_notice_is_info() {
  case "$1" in
    "verify-gate: rules["*"] priced from a cached measurement"*) return 0 ;;
    "verify-gate: rules["*"] priced at "*) return 0 ;;
    "verify-gate: "*'has no `seconds` in verify.json - cost UNSTATED, ran anyway') return 0 ;;
    "verify-gate: "*"it RAN past the budget; the cost is charged but cannot defer it") return 0 ;;
    "deferred to /crew:verify: "*) return 0 ;;
    "verify-gate: rules["*"] is permanently over budget"*) return 0 ;;
    "verify-gate: stop budget "*) return 0 ;;
    "verify-gate: rules["*"] declared reach: "*) return 0 ;;
    "verify-gate: rules["*"] requires a clean working tree"*) return 0 ;;
    "verify-gate: "*" command(s) passed on this exact tree in an earlier run and are credited"*) return 0 ;;
  esac
  return 1
}
# The record's standing "NOT VERIFIED ON THIS TREE" lines (verify_record.py:
# one per owed obligation, every Stop) are gate-authored and counted: quiet
# mode keeps each in the log and prints one line with the count. Any other
# line verify_record.py writes prints as it is.
_crew_gate_owed_filter() {
  local _of_line _of_n=0
  while IFS= read -r _of_line || [ -n "$_of_line" ]; do
    case "$_of_line" in
      "verify-gate: NOT VERIFIED ON THIS TREE - "*) gate_detail "$_of_line"; _of_n=$((_of_n + 1)) ;;
      *) printf '%s\n' "$_of_line" >&2 ;;
    esac
  done
  [ "$_of_n" -eq 0 ] || printf 'verify-gate: NOT VERIFIED ON THIS TREE - %s further obligation(s) owed by the record (not in the NOT VERIFIED item total above), each listed in the detail log\n' "$_of_n" >&2
}
# verify_record.py report / sync with stdout on stderr, as before; in quiet
# mode stdout goes through the filter above. The exit status is the script's.
gate_record_report() {
  if [ "${CREW_GATE_QUIET:-0}" -eq 1 ]; then
    "$1" -E -s "$2" report 2>/dev/null | _crew_gate_owed_filter
    return "${PIPESTATUS[0]}"
  fi
  "$1" -E -s "$2" report >&2 2>/dev/null
}
gate_record_sync() {
  if [ "${CREW_GATE_QUIET:-0}" -eq 1 ]; then
    "$1" -E -s "$2" sync | _crew_gate_owed_filter
    return "${PIPESTATUS[0]}"
  fi
  "$1" -E -s "$2" sync >&2
}
# The session id, read from $INPUT into CREW_GATE_SESSION. The key must occur
# exactly once, with a string value, directly inside the payload's top-level
# object: a second "session_id", a nested one, or one of another type cannot be
# told from the session, so it reads as no session and prints the full block.
#
# _crew_gate_session_slow is the rule, in grep, sed, tr and wc (about 25
# processes, 0.5 s on Windows). _crew_gate_session_fast gives the same answer
# with none, for the payloads where the two provably agree, and returns 1 for
# every other one so that the slow form decides (CLDDEV-337).
_crew_gate_session_fast() {
  # Bytes, not characters, from here: LC_ALL is local and nothing external runs.
  local _sf_loc="${LC_ALL:-${LC_CTYPE:-${LANG:-}}}" LC_ALL=C
  local _sf_in _sf_chk _sf_pre _sf_rest _sf_bare="" _sf_o _sf_c _sf_ao _sf_ac
  # The byte classes are variables because a quoted pattern would match literally.
  local _sf_key='"session_id"' _sf_high=$'[\x80-\xff]' _sf_cont=$'[\x80-\xbf]'
  local _sf_two=$'[\xc2-\xdf]' _sf_e0=$'\xe0[\xa0-\xbf]' _sf_ed=$'\xed[\x80-\x9f]'
  local _sf_three=$'[\xe1-\xec\xee\xef]'
  [ "${#INPUT}" -le 65536 ] || return 1
  _sf_in=${INPUT//[$'\n\r']/}
  # Text outside ASCII: the tools read it by locale, and treat bytes that are not
  # valid UTF-8 (and, on some builds, 4-byte characters) in ways of their own.
  # Only valid 2- and 3-byte UTF-8 under a C or UTF-8 locale is decided here.
  case "$_sf_in" in
    *$_sf_high*)
      case "$_sf_loc" in ''|C|POSIX|*.[Uu][Tt][Ff]-8|*.[Uu][Tt][Ff]8) ;; *) return 1 ;; esac
      # Each valid character becomes a space, never nothing: deleting one would
      # join the bytes on either side of it.
      _sf_chk=${_sf_in//$_sf_two$_sf_cont/ }
      _sf_chk=${_sf_chk//$_sf_e0$_sf_cont/ }
      _sf_chk=${_sf_chk//$_sf_ed$_sf_cont/ }
      _sf_chk=${_sf_chk//$_sf_three$_sf_cont$_sf_cont/ }
      case "$_sf_chk" in *$_sf_high*) return 1 ;; esac ;;
  esac
  case "$_sf_in" in *"$_sf_key"*) ;; *) return 0 ;; esac
  _sf_pre=${_sf_in%%"$_sf_key"*}
  _sf_rest=${_sf_in#*"$_sf_key"}
  # A second key, one sharing the first one's closing quote included.
  case "\"$_sf_rest" in *"$_sf_key"*) return 1 ;; esac
  [ "${#_sf_pre}" -le 4096 ] || return 1
  # `[[:space:]]*:[[:space:]]*"`: a byte outside ASCII here may be a space to the tools.
  _sf_rest=${_sf_rest#"${_sf_rest%%[! $'\t\v\f']*}"}
  case "$_sf_rest" in :*) _sf_rest=${_sf_rest#:} ;; $_sf_high*) return 1 ;; *) return 0 ;; esac
  _sf_rest=${_sf_rest#"${_sf_rest%%[! $'\t\v\f']*}"}
  case "$_sf_rest" in \"*\"*) _sf_rest=${_sf_rest#\"} ;; $_sf_high*) return 1 ;; *) return 0 ;; esac
  # What is left of the text before the key without escapes and whole strings.
  _sf_pre=${_sf_pre//\\?/}
  while :; do
    case "$_sf_pre" in
      *\"*\"*) _sf_bare="$_sf_bare${_sf_pre%%\"*}"; _sf_pre=${_sf_pre#*\"}; _sf_pre=${_sf_pre#*\"} ;;
      *) _sf_bare="$_sf_bare$_sf_pre"; break ;;
    esac
  done
  _sf_o=${_sf_bare//[!\{]/} _sf_c=${_sf_bare//[!\}]/}
  _sf_ao=${_sf_bare//[!\[]/} _sf_ac=${_sf_bare//[!\]]/}
  if [ $((${#_sf_o} - ${#_sf_c})) -eq 1 ] && [ "${#_sf_ao}" -eq "${#_sf_ac}" ]; then
    CREW_GATE_SESSION=${_sf_rest%%\"*}
  fi
  return 0
}
_crew_gate_session_slow() {
  local _qi_in _qi_prefix _qi_bare _qi_o _qi_c _qi_ao _qi_ac
  _qi_in=$(printf '%s' "$INPUT" | tr -d '\n\r')
  if [ "$(printf '%s' "$_qi_in" | grep -o '"session_id"[[:space:]]*:' | wc -l | tr -d '[:space:]')" = 1 ]; then
    _qi_prefix=${_qi_in%%'"session_id"'*}
    _qi_bare=$(printf '%s' "$_qi_prefix" | sed -e 's/\\.//g' -e 's/"[^"]*"//g')
    _qi_o=$(printf '%s' "$_qi_bare" | tr -cd '{' | wc -c | tr -d '[:space:]')
    _qi_c=$(printf '%s' "$_qi_bare" | tr -cd '}' | wc -c | tr -d '[:space:]')
    _qi_ao=$(printf '%s' "$_qi_bare" | tr -cd '[' | wc -c | tr -d '[:space:]')
    _qi_ac=$(printf '%s' "$_qi_bare" | tr -cd ']' | wc -c | tr -d '[:space:]')
    if [ $((_qi_o - _qi_c)) -eq 1 ] && [ "$_qi_ao" = "$_qi_ac" ]; then
      CREW_GATE_SESSION=$(printf '%s' "$_qi_in" | sed -n 's/.*"session_id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)
    fi
  fi
}
_crew_gate_quiet_install() {
  [ "$CI_MODE" -eq 0 ] && [ "$CI_ALL_SEEN" -eq 0 ] && [ "$VERBOSE_ARG" -eq 0 ] || return 0
  [ "${CREW_VERIFY_VERBOSE:-}" = 1 ] && return 0
  local _qi_buf
  _qi_buf=$(mktemp "${TMPDIR:-/tmp}/crew-gate-out.XXXXXX" 2>/dev/null) || _qi_buf=""
  if [ -z "$_qi_buf" ]; then
    printf 'verify-gate: output buffer unavailable, printing everything | detail: unavailable\n' >&2
    return 0
  fi
  CREW_GATE_BUF="$_qi_buf"
  CREW_GATE_NONCE="@@crew-detail-$$-${RANDOM}${RANDOM}-$(date +%s)@@"
  # 2>/dev/null: putting an uninstalled LC_ALL back repeats bash's start-up warning.
  _crew_gate_session_fast 2>/dev/null || _crew_gate_session_slow
  exec 4>&2 2>>"$_qi_buf"
  CREW_GATE_QUIET=1
}
# Tallies for the verdict line, from the counters the run already keeps.
_crew_gate_counts() {
  local _s _k
  G_FAIL=0; G_PASS=0
  for _s in "${STATUS_AT[@]+"${STATUS_AT[@]}"}"; do
    case "$_s" in
      fail|unknown) G_FAIL=$((G_FAIL + 1)) ;;
      pass) G_PASS=$((G_PASS + 1)) ;;
    esac
  done
  [ "$CREW_GATE_UNMAPPED_FAILED" -eq 1 ] && G_FAIL=$((G_FAIL + 1))
  G_CRED=$((${COVERED_N:-0} + ${TREE_N:-0}))
  G_REACH=0; G_OVER=0; G_DIRTY=0; G_OTHER=0
  G_DEFER=$(( ${DEFERRED_COUNT:-0} + ${DEADLINE_DEFER_N:-0} )); G_SKIP="${SKIP_N:-0}"
  G_OTHER_UNKNOWN=0; G_NVD=""
  if [ "${TREE_MOVED:-0}" -ne 0 ]; then
    G_CRED=${COVERED_N:-0}
    G_OTHER=$((G_OTHER + ${TREE_N:-0}))
  fi
  if [ -n "${EXTRAS:-}" ]; then
    while IFS= read -r _k; do
      case "$_k" in
        normal|"") ;;
        reach_*) G_REACH=$((G_REACH + 1)) ;;
        clean_tree_required) G_DIRTY=$((G_DIRTY + 1)) ;;
        chronic) G_OVER=$((G_OVER + 1)) ;;
        *) G_OTHER=$((G_OTHER + 1)) ;;
      esac
    done <<< "$(printf '%s\n' "$EXTRAS" | grep -o '"kind": "[A-Za-z_]*"' | sed 's/"kind": "\(.*\)"/\1/')"
    G_FB=$(printf '%s' "$EXTRAS" | sed -n 's/.*"fallback_excluded": \([0-9][0-9]*\).*/\1/p' | head -1)
    G_REACH=$((G_REACH + ${G_FB:-0}))
    G_NVD=$(printf '%s' "$EXTRAS" | sed -n 's/.*"nv_digest": "\([0-9a-f]*\)".*/\1/p' | head -1)
    G_BUDGET=$(printf '%s' "$EXTRAS" | sed -n 's/.*"budget": \([0-9][0-9]*\).*/\1/p' | head -1)
    if [ -z "$G_BUDGET" ]; then
      case "$EXTRAS" in *'"budget": null'*) G_BUDGET="none" ;; *) G_BUDGET="?" ;; esac
    fi
  else
    G_OTHER_UNKNOWN=1
    G_BUDGET="?"
  fi
  G_NV=$((G_REACH + G_OVER + G_DIRTY + G_DEFER + G_SKIP + G_OTHER))
}
# The verdict line for a finished run: sets G_VERDICT and G_NVTXT. $1 is the
# exit code, $2 the detail text.
_crew_gate_verdict_line() {
  _crew_gate_counts
  local _fail_txt="$G_FAIL" _other_txt="$G_OTHER"
  G_NVTXT="$G_NV"
  if [ "$G_OTHER_UNKNOWN" -eq 1 ]; then G_NVTXT="$G_NV+"; _other_txt="unknown"; fi
  if [ "$1" -eq 2 ] && [ "$G_FAIL" -eq 0 ]; then _fail_txt="0 (exit 2, see below)"; fi
  G_VERDICT="verify-gate: FAILED $_fail_txt cmd | PASSED $G_PASS cmd | NOT VERIFIED $G_NVTXT item(s) (reach $G_REACH, over-budget $G_OVER, dirty tree $G_DIRTY, deferred $G_DEFER, skipped $G_SKIP, other $_other_txt) | credited $G_CRED | budget ${TOTAL_ELAPSED:-0}s/${G_BUDGET}s | detail: $2"
}
# Print a buffer file: as it is when the split worked and cat can read all of it
# (read first and printed once, so a cat that fails half way cannot print its
# first part twice), else line by line with the nonce a gate-authored line
# carries stripped (bash only, so a failed cat or sed cannot drop the text).
_crew_gate_emit() {
  local _l _out
  if [ "$_split_ok" -eq 1 ] && _out=$(cat "$1" && printf x); then
    printf '%s' "${_out%x}"
    return
  fi
  while IFS= read -r _l || [ -n "$_l" ]; do
    printf '%s\n' "${_l#"$CREW_GATE_NONCE"}"
  done < "$1"
}
_crew_gate_quiet_flush() {
  local _rc="${1:-0}"
  CREW_GATE_QUIET=0
  exec 2>&4 4>&-
  # An exit-0 Stop (a pass, or a turn with nothing to check) clears the repeat
  # state; a run that only backed off on the lock must not touch the holder's.
  if [ "$_rc" -eq 0 ] && [ "$CREW_GATE_BACKED_OFF" -eq 0 ]; then
    rm -f ".crew/.verify-gate.last-stop" 2>/dev/null
  fi
  local _buf="$CREW_GATE_BUF" _plain _full _log=".crew/.verify-gate.log" _logtmp _statetmp _state=".crew/.verify-gate.last-stop"
  [ -f "$_buf" ] || return 0
  # The two halves of the split are their own mktemp files (mode 0600, unguessable
  # names), never names derived from the buffer's. grep -v exits 1 when every
  # line was tagged (nothing plain), which is fine; 2 or more, any sed failure,
  # or a half that is not a regular file means the split is not trustworthy:
  # then the raw buffer prints whole, there is no log, and no repeat state.
  local _split_ok=1 _plain_t _full_t
  _plain_t=$(mktemp "${TMPDIR:-/tmp}/crew-gate-plain.XXXXXX" 2>/dev/null) || _plain_t=""
  _full_t=$(mktemp "${TMPDIR:-/tmp}/crew-gate-full.XXXXXX" 2>/dev/null) || _full_t=""
  if [ -n "$_plain_t" ] && [ -n "$_full_t" ]; then
    LC_ALL=C grep -a -v "^$CREW_GATE_NONCE" "$_buf" > "$_plain_t" 2>/dev/null
    [ "$?" -le 1 ] || _split_ok=0
    LC_ALL=C sed "s/^$CREW_GATE_NONCE//" "$_buf" > "$_full_t" 2>/dev/null || _split_ok=0
    { [ -f "$_plain_t" ] && [ ! -L "$_plain_t" ] && [ -f "$_full_t" ] && [ ! -L "$_full_t" ]; } || _split_ok=0
  else
    _split_ok=0
  fi
  if [ "$_split_ok" -eq 1 ]; then
    _plain="$_plain_t"; _full="$_full_t"
  else
    rm -f "$_plain_t" "$_full_t" 2>/dev/null
    _plain="$_buf"; _full="$_buf"
  fi
  if [ ! -s "$_buf" ] && [ "$CREW_GATE_READY" -eq 0 ]; then
    if [ "$_rc" -eq 0 ] && [ "$CREW_GATE_BACKED_OFF" -eq 0 ] && [ ! -d "$_log" ]; then
      rm -f "$_log" 2>/dev/null
    fi
    rm -f "$_buf" "$_plain" "$_full"
    return 0
  fi
  local _log_ok=0
  if [ "$_split_ok" -eq 1 ] && [ "$CREW_GATE_MAY_LOG" -eq 1 ] && [ -s "$_buf" ] && [ -d .crew ] && [ ! -d "$_log" ]; then
    _logtmp=$(mktemp ".crew/.verify-gate.log.tmpXXXXXX" 2>/dev/null) || _logtmp=""
    if [ -n "$_logtmp" ] && cp "$_full" "$_logtmp" 2>/dev/null && mv -f "$_logtmp" "$_log" 2>/dev/null; then
      _log_ok=1
    else
      [ -z "$_logtmp" ] || rm -f "$_logtmp" 2>/dev/null
    fi
  fi
  # A split that failed leaves no trustworthy log. gate_progress may already
  # have written a "RUN NOT FINISHED" copy this run (its own sed worked), and
  # the line below says "detail: unavailable": remove it so the two agree.
  if [ "$_split_ok" -eq 0 ] && [ ! -d "$_log" ] && [ -f "$_log" ] \
     && [ "$(head -n 1 "$_log" 2>/dev/null | cut -c1-34)" = "verify-gate: RUN NOT FINISHED when" ]; then
    rm -f "$_log" 2>/dev/null
  fi
  local _detail="unavailable" _body="$_full"
  [ "$_log_ok" -eq 1 ] && { _detail="$_log"; _body="$_plain"; }
  if [ "$CREW_GATE_READY" -eq 0 ]; then
    # The run ended before the rules were judged: say what it said, in full.
    # The held-back notices (deferred, over-budget, stop budget) are the only
    # record of what this turn never checked, so the whole buffer prints.
    # A successful early exit wrote no log of its own: the previous run's would
    # now describe a different tree, so it goes.
    if [ "$_log_ok" -eq 0 ] && [ "$_rc" -eq 0 ] && [ "$CREW_GATE_BACKED_OFF" -eq 0 ] && [ ! -d "$_log" ]; then
      rm -f "$_log" 2>/dev/null
    fi
    printf 'verify-gate: run ended before a verdict; unproven rules are listed below | detail: %s\n' "$_detail" >&2
    _crew_gate_emit "$_full" >&2
    rm -f "$_buf" "$_plain" "$_full"
    return 0
  fi
  _crew_gate_verdict_line "$_rc" "$_detail"
  local _nvtxt="$G_NVTXT" _verdict="$G_VERDICT"
  local _hint="verify-gate: Stop does not run reach-excluded, over-budget, dirty-tree or deferred rules; /crew:verify --all runs every rule."
  if [ "$_rc" -eq 0 ]; then
    {
      printf '%s\n' "$_verdict"
      _crew_gate_emit "$_body"
      [ "$G_NV" -gt 0 ] && printf '%s\n' "$_hint"
    } >&2
    rm -f "$_buf" "$_plain" "$_full"
    return 0
  fi
  # A failing run. Dedupe per session: the same failure set, the same session
  # and a readable state file print one line; anything else prints it all.
  local _hash="" _st_sid="" _st_hash="" _first _unchanged=0
  if [ -n "$CREW_GATE_SESSION" ] && [ "$_split_ok" -eq 1 ]; then
    _hash=$( { cat "$_plain"; printf '\n--nv %s %s %s %s %s %s %s %s\n' "$G_REACH" "$G_OVER" "$G_DIRTY" "$G_DEFER" "$G_SKIP" "$G_OTHER" "$G_FAIL" "$G_NVD"; } \
      | { sha256sum 2>/dev/null || shasum -a 256 2>/dev/null; } | cut -d' ' -f1)
    case "$_hash" in *[!0-9a-f]*) _hash="" ;; esac
    [ "${#_hash}" -eq 64 ] || _hash=""
  fi
  if [ -n "$_hash" ] && [ -f "$_state" ] && [ ! -L "$_state" ] && [ -w "$_state" ] \
     && [ "$(wc -l < "$_state" 2>/dev/null | tr -d '[:space:]')" = 1 ]; then
    IFS=$'\t' read -r _st_sid _st_hash < "$_state" 2>/dev/null || true
    if [ "$_st_sid" = "$CREW_GATE_SESSION" ] && [ "$_st_hash" = "$_hash" ]; then
      _unchanged=1
    fi
  fi
  [ "$_log_ok" -eq 1 ] || _unchanged=0
  if [ "$_unchanged" -eq 1 ]; then
    _first=$(grep -a -m1 '^VERIFY FAILED: ' "$_plain" | sed 's/^VERIFY FAILED: //')
    [ -n "$_first" ] || _first=$(head -n 1 "$_plain")
    local _nfail="$G_FAIL"; [ "$_nfail" -gt 0 ] || _nfail=1
    printf 'verify-gate: unchanged since last Stop (%s failing, %s NOT VERIFIED): %s | detail: %s | /crew:verify --all runs every rule\n' "$_nfail" "$_nvtxt" "$_first" "$_detail" >&2
  else
    {
      printf '%s\n' "$_verdict"
      _crew_gate_emit "$_body"
      printf '%s\n' "$_hint"
    } >&2
    if [ -n "$_hash" ] && [ -d .crew ]; then
      _statetmp=$(mktemp ".crew/.verify-gate.last-stop.tmpXXXXXX" 2>/dev/null) || _statetmp=""
      if [ -n "$_statetmp" ]; then
        if ! { printf '%s\t%s\n' "$CREW_GATE_SESSION" "$_hash" > "$_statetmp" 2>/dev/null \
               && mv -f "$_statetmp" "$_state" 2>/dev/null; }; then
          rm -f "$_statetmp" 2>/dev/null
        fi
      fi
    fi
  fi
  rm -f "$_buf" "$_plain" "$_full"
  return 0
}

# End-of-turn gate. Runs the checks that the CHANGED FILES actually require,
# from .crew/verify.json. Exit 2 = the work is not done.
#
# No hook_once claim here on purpose: Stop fires once per TURN against a
# stable session id, so a session-scoped claim taken on turn 1 would suppress
# every later turn's gate -- a 600-second gate that silently never runs again
# reads as "the work passed", which is worse than the double-run a claim
# would prevent. Both flavours are registered for every Stop so a
# single-shell machine always gets exactly one; on a machine with both
# shells they race for the same turn's gate, and a short-lived per-turn lock
# right before the expensive part lets whichever gets there first do the
# real work while the other backs off (see LOCK below).
#
# Bounded, and the twin of verify-gate.ps1's read below. A Stop hook always
# pipes JSON here, but nothing enforces that the pipe is ever actually
# closed, and a bare `cat` blocks the WHOLE script on it -- the same
# parked-process shape a hung interpreter probe produces, for a different
# cause. `[ -t 0 ]` is true only for an interactive terminal (nothing was
# ever going to arrive), so nothing is read at all in that case.
#
# THE BOUND IS TOTAL, NOT PER LINE. A `while read -t 5` loop gives EACH read
# call its own fresh 5s, so a producer that trickles bytes slowly enough to
# keep completing one read just under the wire (without ever closing the
# pipe) resets the clock forever and parks the whole script -- the same
# hang this bound exists to prevent, just spread across more reads. A
# single `read -t 5 -d ''` has one deadline for the WHOLE operation: it
# reads everything that arrives (embedded newlines included, since the
# delimiter is NUL, not newline) until either EOF or the 5s bound, whichever
# comes first, and preserves whatever partial input arrived either way. The
# Stop hook's payload is one line and arrives immediately in every real
# invocation, so this never differs from the old behaviour on the real path.
#
# --ci reads nothing at all. stdin carries the Stop hook's payload and only
# that; a CI job has none, so the stop_hook_active retry check below cannot
# fire for it (a stray `{"stop_hook_active": true}` on a job's stdin must not
# turn a failing run into exit 0), and a held-open pipe cannot cost it 5s.
INPUT=""
if [ "$CI_MODE" -eq 0 ] && [ ! -t 0 ]; then
  IFS= read -r -t 5 -d '' INPUT || true
fi

# Claude Code re-fires Stop after a blocking Stop hook. Without this check the
# gate blocks its own retry forever, and a failing check becomes a stuck session.
case "$INPUT" in *'"stop_hook_active": true'*|*'"stop_hook_active":true'*) exit 0 ;; esac

# Under --ci each "nothing to do here" exit below is a failure instead: a CI
# job that checked nothing must not report green (see CI_MODE above).
cd "${CLAUDE_PROJECT_DIR:-.}" || {
  [ "$CI_MODE" -eq 1 ] && { echo "verify-gate --ci: cannot cd into ${CLAUDE_PROJECT_DIR:-.} - nothing was checked" >&2; exit 2; }
  exit 0
}
gate_set_project_dir
# L-0888, round 10: from here to the trust decision every external command the
# gate runs (git, grep, tr, sed, wc, cut, head, date) is found on the SAME sanitized
# PATH the interpreter is: the user's PATH minus every relative entry and every
# directory inside this repo (a repo's settings `env` block can set PATH, and a
# `dirname`, `tr` or `git` planted in <repo>/bin would otherwise run before the
# trust check; verified repro). The user's own PATH is put back once the repo is
# trusted (or the run is --ci, which has no trust check and needs the job's
# own PATH), so a rule runs exactly as before. When git cannot name the main
# checkout the sanitized PATH is unknown and a fixed system list is used: that
# run ends at the trust check with UNKNOWN anyway.
GATE_USER_PATH="${PATH-}"
if [ "$CI_MODE" -eq 0 ]; then
  gate_prepare_path || true
  PATH="${GATE_SAFE_PATH:-/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin:/mingw64/bin:/ucrt64/bin:/clangarm64/bin}"
fi
# The resolved repo config (T-0096's crew_repo_config_dir, L-0681): a linked
# worktree with no config of its own reads the main checkout's, the file
# review_gate.py reads too. When git cannot tell, it is this checkout's own.
crew_repo_config_dir .
CREW_REPO_CONFIG="$CREW_CFG_DIR/config.json"
# Not exported: a rule command must not inherit a gate variable
# (test_verify_gate_rule_env_leak.py). The matcher below is handed it alone.
if grep -q '"verifyGate"[[:space:]]*:[[:space:]]*false' "$CREW_REPO_CONFIG" 2>/dev/null; then
  if [ "$CI_MODE" -eq 1 ]; then
    echo "verify-gate --ci: verifyGate is false in .crew/config.json - the gate is off, so nothing was checked. Turn it on or remove the CI job." >&2
    exit 2
  fi
  exit 0
fi

_crew_gate_quiet_install

# The first line of a marker or base file the gate reads, with surrounding
# whitespace removed - a trailing CR included ([:space:] holds it). A marker
# written with CRLF (an editor, a PowerShell `Set-Content`, Python on Windows)
# used to keep its CR through `read -r`, so `git cat-file -e "<sha>\r^{commit}"`
# failed and the marker was silently ignored: an orphan branch's marker then
# skipped the no-shared-history refusal and fell through to merge-base = HEAD
# on the default branch, passing an unchecked commit. Interior whitespace is
# kept, so a line with two words stays one value that names no commit. A file
# with no newline at all still yields its line. Only ever called on a regular
# file ([ -f ]), never a FIFO, which would hang `read` waiting for a writer.
#
# A file holding a NUL byte reads as EMPTY, the value its caller already
# treats as unreadable. Bash drops a NUL in `read` and in `$(...)` without a
# word, so `<digest>\0\r\n` would otherwise trim to a clean value and a
# malformed record would count (Codex review round 2).
gate_marker_has_nul() {
  local _nn
  _nn=$(LC_ALL=C tr -dc '\000' < "$1" 2>/dev/null | wc -c) || return 0
  _nn=${_nn//[[:space:]]/}
  [ "${_nn:-1}" != 0 ]
}
gate_marker_line() {
  local _ml=""
  gate_marker_has_nul "$1" && return 0
  IFS= read -r _ml < "$1" 2>/dev/null || [ -n "$_ml" ] || _ml=""
  _ml="${_ml#"${_ml%%[![:space:]]*}"}"
  _ml="${_ml%"${_ml##*[![:space:]]}"}"
  printf '%s' "$_ml"
}
# The WHOLE of a file that holds one value (the fingerprint), with only the
# surrounding whitespace removed - CR and LF included. Anything inside the
# value - an interior CR, a second line - is kept, so it fails the compare:
# a malformed record never authorises a skip (Codex review round 1).
gate_marker_text() {
  local _mt=""
  gate_marker_has_nul "$1" && return 0
  _mt=$(cat "$1" 2>/dev/null) || _mt=""
  _mt="${_mt#"${_mt%%[![:space:]]*}"}"
  _mt="${_mt%"${_mt##*[![:space:]]}"}"
  printf '%s' "$_mt"
}

# crew_incident_active, answered by the PROVED interpreter on the sanitized
# PATH (round 10): the shared helper calls crew_py, which honours CREW_PYTHON and
# every PYTHON* variable, so `.crew/incident.json` plus CREW_PYTHON=<repo>/bin/python3
# ran a repo script before the trust check (verified repro). No such interpreter
# means "no incident is active": a gate that cannot read its own state keeps gating.
gate_incident_active() {
  gate_prepare_safe || return 1
  [ -n "${GATE_SAFE_PY:-}" ] || return 1
  (
    for _hv in $(compgen -e -X '!PYTHON*'); do unset "$_hv"; done
    export PYTHONNOUSERSITE=1
    PATH="$GATE_SAFE_PATH"
    CREW_PYTHON=""
    crew_py() { printf '%s\n' "$GATE_SAFE_PY"; }
    crew_incident_active
  )
}

# Emergency lane. An incident is open, so this turn is not blocked and the
# checks do not run - that is the entire point of declaring one, since these
# are the checks that take minutes. What would have run is written down
# instead, and /crew:emergency end reports the debt.
#
# The deploy-record check below stands down too, deliberately: an incident is
# exactly when a deploy goes out ahead of its paperwork. It is recorded as
# owed rather than enforced now.
#
# Under --ci the lane does not apply: it exists so an operator mid-incident is
# not blocked at Stop, and a PR job blocks nobody's turn. An incident file in
# the checkout is said out loud and the rules run.
if [ "$CI_MODE" -eq 1 ]; then
  if [ -f .crew/incident.json ]; then
    echo "verify-gate --ci: .crew/incident.json is present - the emergency lane stands down only the Stop gate, so --ci runs the rules anyway" >&2
  fi
elif gate_incident_active; then
  CHANGED_N=$( { git -c core.fsmonitor=false -c core.quotePath=false diff --name-only HEAD 2>/dev/null; git -c core.fsmonitor=false -c core.quotePath=false ls-files --others --exclude-standard 2>/dev/null; } | grep -c . )
  crew_incident_log verify "stop gate stood down with $CHANGED_N changed file(s) unverified"
  if [ -f .crew/.deploy-in-flight ]; then
    read -r DENV DSHA <<< "$(gate_marker_line .crew/.deploy-in-flight)"
    crew_incident_log verify "deploy of $DENV at $DSHA has no row in .work/PROMOTIONS.md"
  fi
  exit 0
fi

# A deploy ran this turn (promote-gate.sh let it through and left a marker).
# It does not get to end without a row in the promotions log. A deploy nobody
# wrote down is a deploy nobody can audit, and "is prod running what qa signed
# off on" becomes unanswerable one turn later.
#
# Not under --ci: the marker belongs to the operator's checkout and the turn
# that deployed, a CI job neither deploys nor owns the promotions log, and the
# check removes the marker on success - a job must not consume it.
if [ "$CI_MODE" -eq 0 ] && [ -f .crew/.deploy-in-flight ]; then
  read -r DENV DSHA <<< "$(gate_marker_line .crew/.deploy-in-flight)"
  # An empty field (a blank, CR-only or NUL-bearing marker) would make the
  # pattern match any two adjacent empty cells and clear the marker for a
  # deploy nobody recorded, so it counts as no row (Codex review round 3).
  # Both fields are matched literally: with its CR trimmed, a marker like
  # `prod .*` would otherwise be a pattern matching any prod row (round 4).
  DENV_RE=$(printf '%s' "$DENV" | sed 's/[][\.*^$+?(){}|]/\\&/g')
  DSHA_RE=$(printf '%s' "$DSHA" | sed 's/[][\.*^$+?(){}|]/\\&/g')
  if [ -n "$DENV" ] && [ -n "$DSHA" ] \
     && grep -qE "\|[[:space:]]*${DENV_RE}[[:space:]]*\|[[:space:]]*$DSHA_RE" .work/PROMOTIONS.md 2>/dev/null; then
    rm -f .crew/.deploy-in-flight
  else
    echo "DEPLOY NOT RECORDED: $DENV was deployed at $DSHA and .work/PROMOTIONS.md has no row for it." >&2
    echo "" >&2
    echo "Run the remaining gates against $DENV - smoke, then regression, then verify" >&2
    echo "after the soak - and append one row with the real result of each, failures" >&2
    echo "included. A deploy that moved bytes successfully and broke the application" >&2
    echo "looks identical to a good one until those gates run." >&2
    exit 2
  fi
fi

# Records the commit this gate has proven clean. Called on every exit-0 path
# below and on none that exit nonzero: a marker written before the checks ran
# would turn a FAILING turn into a verified baseline for the next one, and the
# gate would wave the same unverified code through forever after blocking once.
# A dirty tree is deliberately not recorded either -- HEAD is the only thing a
# future diff can be taken against, and the working tree the checks actually
# saw is not addressable by any sha.
record_verified() {
  VERIFIED=$(git rev-parse HEAD 2>/dev/null) || return 0
  [ -n "$VERIFIED" ] || return 0
  mkdir -p .crew 2>/dev/null && printf '%s\n' "$VERIFIED" > .crew/.verify-verified-at && rm -f "$BASE_AT"
}

# The DIFF baseline a quiet turn leaves (L-0710, see BASE_AT below): HEAD,
# when the changed set was empty. Never a verified claim - only the base
# resolution reads it.
#
# It records SCAN_HEAD, the HEAD read BEFORE the changed set was computed,
# never a fresh `git rev-parse HEAD`: a commit landing mid-run would
# otherwise become the baseline without its rules running (review round 2).
# An empty SCAN_HEAD is a failure unless the repository has no commit at
# all; a rev-list that cannot answer is a failure too.
record_base() {
  if [ -z "$SCAN_HEAD" ]; then
    ANY_COMMIT=$(git rev-list -n 1 --all 2>/dev/null) || return 1
    [ -z "$ANY_COMMIT" ] && return 0
    return 1
  fi
  mkdir -p .crew 2>/dev/null && printf '%s\n' "$SCAN_HEAD" > "$BASE_AT" 2>/dev/null
}

# A baseline that could not be written is not a quiet success: the next
# Stop would fall back to merge-base = HEAD on the default branch, and a
# commit made there would never be in scope. Unknown resolves to checking
# MORE, so the turn is refused and says why (L-0710 review round 1).
refuse_base_write() {
  echo "verify-gate: could not write the diff baseline ($BASE_AT) - without it a commit made on this branch next would be out of the gate's scope. Make that path a writable file and re-run." >&2
  exit 2
}

# The "0 rules ran" line, said on every path where no rule command ran -
# the exit-2 path for an UNMAPPED change included.
zero_rules_line() {
  echo "verify-gate: 0 rules ran on $(printf '%s\n' "$CHANGED" | grep -c .) changed file(s) - nothing was checked this turn (any deferred rule is named above), so the verified marker (.crew/.verify-verified-at) was not written." >&2
}

# The fingerprint twin, written ONLY where everything ran and everything
# passed. Deliberately NOT written when the Stop budget deferred a rule: a
# deferred rule was never checked, so recording it would turn "we ran out of
# budget" into "this tree is verified" and the deferred checks would never
# run again on an unchanged tree. $NOTICES is non-empty exactly when the
# budget had something to say, which is the signal being tested.
# ONE predicate for BOTH records. A run may only be recorded as verified
# when nothing was deferred: a deferred rule was never checked, so
# recording over it turns "we ran out of budget" into "this tree is
# verified". FAILED is not tested here because every caller is already
# past `[ "$FAILED" -eq 0 ] || exit 2`; the count is the whole question.
#
# This used to be `[ -z "$NOTICES" ]` on the fingerprint and NOTHING at
# all on the sha baseline, which is how a deferred rule still advanced
# the baseline and dropped a committed file out of CHANGED for every
# later run -- including --all, which correctly ignores the fingerprint
# and was still diffing against the advanced baseline.
# DEFERRED_COUNT counts only ACUTE (budget-contention) deferrals as of the
# per-rule record feature. A rule that is permanently over budget on its own
# (rules[8] here, 185s vs a 60s default) or excluded for reach no longer
# counts here -- it cannot fit no matter how the budget is spent, so
# freezing this baseline forever over it just forces every OTHER rule to
# re-match and re-run every turn from then on. It stays unverified anyway:
# verify_record.py persists it by content hash and reports it every run
# until it is actually checked, via /crew:verify --all.
# TREE_MOVED: tree-pass credits withdrawn after the loop, same effect.
# DEADLINE_DEFER_N (crew 1.2.117): rules the run loop deferred because they
# would pass the hook deadline. Never run, so never verified.
fully_verified() { [ "${DEFERRED_COUNT:-1}" -eq 0 ] && [ "${TREE_MOVED:-0}" -eq 0 ] && [ "${DEADLINE_DEFER_N:-0}" -eq 0 ]; }

record_verified_fingerprint() {
  [ -n "$FINGERPRINT" ] || return 0
  fully_verified || return 0
  mkdir -p .crew 2>/dev/null && printf '%s\n' "$FINGERPRINT" > "$FP_FILE"
}

# SCOPE. This used to diff the WORKING TREE against HEAD, which meant a change
# that had been committed was invisible and COMMITTING WAS ENOUGH TO END A TURN
# the gate would otherwise have blocked. Measured, not theorised: with a rule
# mapping `**/*.py` to a failing command, a dirty `mod.py` exited 2 and the
# same file exited 0 once committed. A gate you can pass by running `git
# commit` is not a gate.
#
# The baseline is now the last commit this gate actually verified, so work that
# was committed mid-turn is still in scope. Three sources, in order, and the
# order is the decision:
#
#   1. `.crew/.verify-verified-at`, written ONLY on a pass. It means "everything
#      up to this sha was checked and was clean", which is exactly the question
#      a baseline has to answer. It is machine-local -- `.crew/*` is ignored and
#      the un-ignore list is `codemap/`, `endpoints.json`, `verify.json`, so this
#      marker is not on it -- because "what has been verified here" is a fact
#      about this checkout and travels with nobody. Note `verify.json` IS
#      tracked: the MAP travels, the record of what was checked against it does
#      not, and conflating the two is how a clone inherits a pass it never ran.
#   2. The merge-base with the default branch (origin/<default> when that ref
#      exists, else the local branch - crew 1.2.117, see below), when there is
#      no marker or it names a commit this repo no longer contains (a squash
#      merge, a rebase). A marker that is not an ancestor of HEAD (left by
#      another branch) is replaced by its merge-base with HEAD; one that
#      shares no history with HEAD is refused.
#      Nothing on this branch has been shown to be verified, so all of it is in
#      scope. Unknown resolves to checking MORE, never less.
#   3. HEAD, when there is no branch point to use -- a detached checkout, or
#      sitting ON the default branch, where merge-base(HEAD, main) IS HEAD.
#
# That third case is the one narrowing that survives, and it is worth stating
# plainly rather than leaving to be discovered: with no marker yet, ON the
# default branch, a commit still ends the turn. It lasts exactly one turn,
# because the marker is written on EVERY clean exit below -- including the
# "nothing changed" one -- so the first quiet turn in a checkout establishes a
# baseline and every turn after it is covered. Closing even that window needs a
# turn-start signal this script does not receive.
#
# The rejected alternative was a marker written at turn start by another hook.
# It dates the turn precisely, but a missing marker degrades to today's
# behaviour, and a gate that silently verifies less when its input is absent is
# this repo's recurring bug: an unknown collapsing into the permissive value.
# This baseline fails the other way.
#
# L-0710: a turn where ZERO rules ran no longer writes the verified marker -
# nothing was checked, so recording HEAD as verified was a claim with no
# evidence behind it. But that quiet-turn write was ALSO the diff baseline
# on a default branch with no marker (case 3 above): without it merge-base
# stays HEAD for ever and a commit made there is never in scope. So a quiet
# turn now records that baseline in its own file, BASE_AT, which nothing
# reads as "verified" - only this resolution, between the marker and the
# merge-base. It is written only when the changed set is empty (the tree IS
# the baseline) and the baseline did not already come from the marker, and
# record_verified removes it once a real pass supersedes it.
BASE_AT=".crew/.verify-gate.base-at"
SCAN_HEAD=$(git rev-parse --verify -q HEAD 2>/dev/null) || SCAN_HEAD=""
BASE=""
BASE_FROM_MARKER=0
if [ -f .crew/.verify-verified-at ]; then
  # A NUL-bearing marker reads as empty, and an empty marker is ignored - which
  # for an orphan branch's sha would skip the refusal below and, on the
  # default branch, pass an unchecked commit. So it is refused here instead
  # (Codex review round 3). --all and --ci do not diff from a base.
  if gate_marker_has_nul .crew/.verify-verified-at \
     && [ "$CI_ALL_SEEN" -eq 0 ] && [ "$CI_MODE" -eq 0 ]; then
    echo "verify-gate: the verified marker (.crew/.verify-verified-at) holds a NUL byte - the gate cannot tell which commit it names, so it refuses rather than check less. Run /crew:verify --all, then remove .crew/.verify-verified-at." >&2
    exit 2
  fi
  CAND=$(gate_marker_line .crew/.verify-verified-at)
  # Trust it only if it still names a commit. A marker surviving a squash merge
  # would otherwise diff against nothing and report the whole branch as clean.
  if [ -n "$CAND" ] && git cat-file -e "${CAND}^{commit}" 2>/dev/null; then
    # It must also be an ancestor of HEAD. A marker a pass left on ANOTHER
    # branch still names a commit here, and diffing against it put every path
    # that branch touched in scope - measured: ~1368 phantom paths and an
    # UNMAPPED failure on a clean tree, which never let a pass refresh the
    # marker. Its merge-base with HEAD is an ancestor of the verified commit,
    # so it is covered by that pass, and an ancestor of HEAD, so only this
    # branch's own changes since it are in scope - the same rule BASE_AT
    # gets below. No shared history at all (an orphan branch's marker) is
    # refused like an unshared BASE_AT: falling through could reach
    # merge-base = HEAD on the default branch and pass an unchecked commit
    # (review round 1). --all and --ci do not diff from a base, so they go on.
    if git merge-base --is-ancestor "$CAND" HEAD 2>/dev/null; then
      BASE="$CAND"
      BASE_FROM_MARKER=1
    else
      BASE=$(git merge-base "$CAND" HEAD 2>/dev/null) || BASE=""
      if [ -n "$BASE" ]; then
        BASE_FROM_MARKER=1
        BASE_NOTE="verify-gate: diff base: the verified marker ($CAND) is not an ancestor of HEAD (left by another branch?), so its merge-base with HEAD is used, $BASE"
      elif [ "$CI_ALL_SEEN" -eq 0 ] && [ "$CI_MODE" -eq 0 ]; then
        echo "verify-gate: the verified marker (.crew/.verify-verified-at, $CAND) shares no history with HEAD - the gate cannot tell what changed since it, so it refuses rather than check less. Run /crew:verify --all, then remove that file." >&2
        exit 2
      fi
    fi
  fi
fi
# A baseline that is not an ancestor of HEAD - one a quiet turn left on
# ANOTHER branch - can diff to nothing against this one (same bytes, other
# history) and hide a change no rule ever checked, so its merge-base with
# HEAD is used instead: an ancestor of both, so it checks MORE (review round
# 1). One that cannot be read or names no commit here is refused, not
# skipped: on the default branch the fallback is merge-base = HEAD, which
# would hide every commit since it (review round 2). --all and --ci do not
# diff from a base, so they never read it.
if [ -z "$BASE" ] && [ -e "$BASE_AT" ] \
   && [ "$CI_ALL_SEEN" -eq 0 ] && [ "$CI_MODE" -eq 0 ]; then
  # Read only a regular file (a link to one counts): `head` on a FIFO waits
  # for a writer forever and hangs Stop (review round 3); a FIFO, socket,
  # device or directory is refused below like an unreadable file.
  CAND=""
  if [ -f "$BASE_AT" ]; then
    CAND=$(gate_marker_line "$BASE_AT")
  fi
  if [ -n "$CAND" ] && git cat-file -e "${CAND}^{commit}" 2>/dev/null; then
    if git merge-base --is-ancestor "$CAND" HEAD 2>/dev/null; then
      BASE="$CAND"
    else
      BASE=$(git merge-base "$CAND" HEAD 2>/dev/null) || BASE=""
    fi
  fi
  if [ -z "$BASE" ]; then
    echo "verify-gate: the diff baseline ($BASE_AT) cannot be read or names no commit shared with HEAD - the gate cannot tell what changed since it, so it refuses rather than check less. Run /crew:verify --all, then remove that file." >&2
    exit 2
  fi
fi
if [ -z "$BASE" ]; then
  # `... | sed ... || echo main` does NOT work here: the || binds to the whole
  # pipeline and sed exits 0 even when symbolic-ref failed, so merge-base gets
  # an empty string. Branch on the ref itself.
  DEF=$(git symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null) || DEF=""
  DEF=${DEF#origin/}
  [ -z "$DEF" ] && DEF=main
  # crew 1.2.117: the REMOTE-TRACKING branch first. The local default branch
  # is only as fresh as the last `git pull` on it, and a worktree's is often
  # far behind: measured 2026-11-07, a local main 31 commits behind
  # origin/main, so every Stop diffed 31 commits of other people's merged
  # work into scope, priced rules it never needed, deferred them, and so
  # never wrote the verified marker that would have narrowed it again.
  # origin/<default> is what this branch will merge into. When that ref is
  # absent (no remote, a fixture, a clone made with --no-checkout of refs),
  # or shares no history with HEAD, the local branch is used as before. The
  # choice is named in the detail log every time.
  BASE=""
  BASE_REF=""
  if git rev-parse --verify -q "refs/remotes/origin/$DEF^{commit}" >/dev/null 2>&1; then
    BASE=$(git merge-base HEAD "refs/remotes/origin/$DEF" 2>/dev/null) || BASE=""
    [ -n "$BASE" ] && BASE_REF="origin/$DEF (remote-tracking)"
  fi
  if [ -z "$BASE" ]; then
    BASE=$(git merge-base HEAD "$DEF" 2>/dev/null) || BASE=""
    [ -n "$BASE" ] && BASE_REF="$DEF (local; no usable origin/$DEF)"
  fi
  # Said later (after CREW_GATE_READY=1), into the detail log: written here it
  # reached stderr on every Stop, a clean tree's included, where a run that
  # ends before a verdict prints its whole buffer.
  [ -n "$BASE_REF" ] && BASE_NOTE="verify-gate: diff base: the merge-base of HEAD with $BASE_REF, $BASE"
fi
[ -z "$BASE" ] && BASE=HEAD
# `-c core.quotePath=false` on every path-listing git call. With the default
# (true) git renders a non-ASCII path as an escaped, DOUBLE-QUOTED string --
# measured here: `cafÃ©.txt` comes back as `"caf\\303\\251.txt"`. That string
# then matches no rule, and the fingerprint hashes it as an absent file, so
# a later edit to that file kept the passing digest and verification was
# skipped. Fixed at the SOURCE rather than by unquoting downstream, because
# the matcher and the scope report read the same list.
# --ci takes this branch too: its scope is the whole tree, for the same reason
# --all's is, and a fresh CI checkout has no marker to diff from anyway.
if [ "$CI_ALL_SEEN" -eq 1 ] || [ "$CI_MODE" -eq 1 ]; then
  # --all does not diff against ANY commit. A commit-range diff, however
  # wide, is still bounded by SOME ancestor, and on a single-branch repo
  # (or one sitting ON its own default branch) merge-base(HEAD, main) IS
  # HEAD -- an empty diff. That is exactly the tree the per-rule record
  # needs --all to still reach: the sha marker can now advance past the
  # commit that added a CHRONIC/reach-excluded/skipped rule's own files
  # (see verify_record.py), so a commit-range fallback would silently
  # narrow --all's scope to match Stop's, which defeats the whole feature.
  # --all instead sees EVERY tracked file plus every untracked one -- the
  # full working tree, matching its own name.
  #
  # `git ls-files` alone MISSES a path staged for deletion: `git rm` (or an
  # unstaged `rm` plus `git add`) removes it from the INDEX, so it is no
  # longer "a file this repo has" by ls-files' own definition, even though
  # the commit that lands will delete it and the rule that covers it needs
  # to run once more against the deletion itself. Measured: a.py mapped to
  # a failing rule, `git rm a.py`, then --all selected zero commands and
  # exited 0. Two more sources close it: `--diff-filter=D` against the
  # index catches a STAGED deletion; the plain `diff --name-only HEAD`
  # catches an UNSTAGED one (`rm a.py` with no `git add`). `matches()`
  # below does not care whether a changed path still exists on disk - a
  # rule maps a PATH, and a path that used to match still does.
  #
  # A STAGED RENAME is a separate hole from a staged delete: `git mv old
  # new` (or `mv` + `git add`) stages both halves in the index, and
  # DEFAULT rename detection means `--diff-filter=D` never reports `old` at
  # all - it is paired into an R status instead, invisible to the D-only
  # scan above. Measured: `old.txt` mapped to a failing rule, `git mv
  # old.txt new.txt`, `--diff-filter=D --cached` returned NOTHING even
  # though old.txt is gone from ls-files. `--name-status -M --diff-filter=R`
  # names both columns (old path, new path) per rename; `cut -f2-` drops
  # the leading R### status column and `tr '\t' '\n'` splits the remaining
  # two paths onto their own lines, matching CHANGED's one-path-per-line
  # shape.
  CHANGED=$(git -c core.fsmonitor=false -c core.quotePath=false ls-files 2>/dev/null; \
            git -c core.fsmonitor=false -c core.quotePath=false diff --name-only --cached --diff-filter=D 2>/dev/null; \
            git -c core.fsmonitor=false -c core.quotePath=false diff --name-only HEAD 2>/dev/null; \
            git -c core.fsmonitor=false -c core.quotePath=false diff --name-status --cached -M --diff-filter=R 2>/dev/null | cut -f2- | tr '\t' '\n'; \
            { [ "$CI_MODE" -eq 1 ] || git -c core.fsmonitor=false -c core.quotePath=false ls-files --others --exclude-standard 2>/dev/null; })
  # ^ --ci leaves untracked files out: see SCOPE in the CI_MODE header.
else
  CHANGED=$(git -c core.fsmonitor=false -c core.quotePath=false diff --name-only "$BASE" 2>/dev/null; git -c core.fsmonitor=false -c core.quotePath=false ls-files --others --exclude-standard 2>/dev/null)
fi
CHANGED=$(printf '%s\n' "$CHANGED" | sort -u | sed '/^$/d')
if [ -z "$CHANGED" ]; then
  # Under --ci an empty list is never "nothing changed": the scope is every
  # tracked file, so empty means git could not list them (not a work tree, or
  # git refused, e.g. a dubious-ownership checkout) or there are none. Either
  # way nothing was checked, and a CI job says so in red.
  if [ "$CI_MODE" -eq 1 ]; then
    echo "verify-gate --ci: no tracked files found in $PWD (not a git work tree, git failed - e.g. refused a dubious-ownership checkout - or nothing is tracked) - nothing was checked" >&2
    exit 2
  fi
  # A turn that changed nothing still owes a reminder for any rule this
  # tree has never actually been checked against - a chronic over-budget
  # rule, a reach-excluded one, or one still SKIPping on rc 77. Without
  # this, the moment the sha marker advances past the commit where that
  # rule's own files last changed, it goes quiet with nobody told. Best
  # effort and read-only: no python, no script, or a corrupt record file
  # all mean "say nothing extra", never "invent a status".
  gate_prepare_safe || true
  REPORT_PY=$(gate_helper_py 2>/dev/null) || REPORT_PY=""
  REPORT_DIR="$GATE_SCRIPT_DIR"
  if [ -n "$REPORT_PY" ] && [ -f "$REPORT_DIR/verify_record.py" ]; then
    gate_record_report "$REPORT_PY" "$REPORT_DIR/verify_record.py" || true
  fi
  # L-0710: nothing ran, so nothing is recorded as verified (see BASE_AT).
  echo "verify-gate: 0 rules ran - nothing changed since the last verified commit or branch point, so nothing was checked and the verified marker (.crew/.verify-verified-at) was not written." >&2
  if [ "$BASE_FROM_MARKER" -eq 0 ]; then
    record_base || refuse_base_write
  fi
  exit 0
fi

# LOCK: from here on is the real (possibly minutes-long) smoke/verify work,
# and both this script and verify-gate.ps1 are firing for the same Stop
# event. `mkdir` picks the winner, confirmed by an exclusive claim file inside
# (lock_take below: not every host has an atomic `mkdir`), so whichever of the
# two gets here first claims the lock; the
# other backs off (exit 0) instead of redoing the work -- the winner's exit
# code still governs the turn either way.
#
# The lock records a TIMESTAMP, never a PID. The two flavours do not share a
# PID namespace on Windows: bash's $$ is an MSYS pid and PowerShell's $PID is
# a Windows pid, and neither can test the other's for liveness -- `kill -0` on
# a live Windows pid reports dead, `Get-Process -Id` on a live MSYS pid
# reports dead. A PID-based lock therefore fails in exactly the cross-shell
# case it exists for: each side calls the other's fresh lock stale and runs
# anyway. It fails the other way too, since the two id spaces overlap
# numerically -- a coincidental match reads as a live holder and the gate is
# silently skipped, which is worse than the double-run (see the header).
#
# So: the holder REMOVES its own lock on exit (trap below), and age comes
# from the lock DIRECTORY's own mtime, which `mkdir` stamps atomically as it
# creates it. There is no separate timestamp file to be caught half-written,
# and no window in which a lock exists with no age -- a crash between the
# two would otherwise wedge the gate for every later turn. A lock older than
# 700s (comfortably above the hook's own 600s timeout) is one whose holder
# was hard-killed before its trap ran, and is reclaimed.
#
# BACKING OFF IS NOT PASSING, so every path that exits 0 here has to have
# seen an actual holder. `mkdir` failing is not that evidence on its own: it
# fails for ENOTDIR, EACCES and a read-only filesystem exactly as it fails
# for EEXIST, and the first version of this block read every one of them as
# "someone else is working". Measured in a fixture: with `.crew` present as a
# FILE the gate exited 0 in 0.65s on every turn, for ever, against a
# verify.json a running gate exits 2 on -- the whole point of the gate,
# silently off, with nothing on stderr to say so. With the lock path itself a
# file it did the same for the 700s window. So the three questions are kept
# apart below, and only the first of them may back off:
#
#   1. A lock DIRECTORY is there      -> a holder plausibly exists.
#   2. mkdir failed and none is there -> no holder; there is no lock to wait
#                                        for. Run the checks unlocked and say
#                                        so. The worst case is the double-run
#                                        this lock exists to avoid, which the
#                                        header already ranks below a silent
#                                        skip.
#   3. A directory whose age is unreadable -> undatable, so it cannot be told
#                                        from a corpse. Same answer as 2, and
#                                        loudly, rather than a permanent
#                                        silent stand-down.
#
# WHAT THIS DOES NOT FIX, and the measurement is the reason. Case 1 is still
# only plausible, not proven: a lock DIRECTORY left behind by a hard-killed
# holder backs every later gate off for the rest of the age window, so a
# manual re-run exits 0 in under a second with nothing on stderr. The obvious
# narrowing is to read the pid out of the token and ask whether that process
# is alive -- only for a token THIS flavour wrote, so the cross-namespace
# objection above would not apply. It does not work on the platform it would
# have to work on. Measured 2026-09-13 on Git for Windows bash: a bash process
# was started, its `$$` recorded, hard-killed, and a SECOND bash asked
# `kill -0 <that pid>` at +0.5s, +5s and +15s. All three reported the dead
# process ALIVE (exit 0), while a pid that never existed correctly reported
# "No such process". A same-flavour liveness check would therefore read every
# corpse as a live holder -- it would never reclaim, and the one time it fired
# it would be on evidence that does not hold. The age window stays the only
# answer for a lock directory that can be dated.
#
# crew 1.2.117 closes it without that check: the holder records its WINDOWS
# pid (/proc/$$/winpid) and the epoch it took the lock, and the challenger
# asks Windows (OpenProcess / GetExitCodeProcess / GetProcessTimes, in
# verify_record.py owner-state), not the MSYS pid table. Re-measured
# 2026-11-07: after `taskkill /F` of a Git Bash process the Windows answer was
# alive before and dead at +0.5s/+5s/+15s (kill -0 also said dead that time,
# so the 2026-09-13 result above did not reproduce - not depended on either
# way). Linux records pid + /proc starttime. A dead owner is reclaimed at
# once; a live or unanswerable one falls through to the deadline and age
# rules unchanged.
# --all runs the WHOLE map with no Stop budget. /crew:verify is the caller
# that wants it; the Stop hook never passes it. Anything else leaves the flag
# empty so the matcher always sees the same argv shape.
#
# --ci passes its OWN value, never "--all": the matcher reads it as "no
# budget, but keep Stop's reach filter", and the record sync below reads
# `"all"` as true only for the literal "--all", so a --ci run is never taken
# for the full verification that would let the record clear a reach-excluded
# rule it did not run.
BUDGET_FLAG=""
[ "$CI_ALL_SEEN" -eq 1 ] && BUDGET_FLAG="--all"
[ "$CI_MODE" -eq 1 ] && BUDGET_FLAG="--ci"

# --- CLAUDE_PLUGIN_ROOT for the rule commands ------------------------------
# A verify.json rule can call a crew script (`python3
# "$CLAUDE_PLUGIN_ROOT/hooks/scripts/..."`) and get the same answer under the
# Stop hook and under `/crew:verify --all`. A hook process receives it from
# Claude Code (plugins/components docs); the Bash tool that runs `--all`
# substitutes it into the command text but is not documented to export it.
# Set when absent or empty, never replaced: the caller's value is the one the
# hook runtime chose. Unresolvable (GATE_PLUGIN_ROOT empty) leaves it unset,
# so a `${CLAUDE_PLUGIN_ROOT:?}` rule fails loudly rather than reading `/`.
if [ -z "${CLAUDE_PLUGIN_ROOT:-}" ] && [ -n "$GATE_PLUGIN_ROOT" ]; then
  CLAUDE_PLUGIN_ROOT="$GATE_PLUGIN_ROOT"
  export CLAUDE_PLUGIN_ROOT
fi

# --- the unchanged-turn skip ---------------------------------------------
#
# Stop fires once per TURN, so a turn that changed nothing the gate cares
# about re-runs the whole map to reach the answer it reached a minute ago.
# The event is not the gate; the STATE is.
#
# The digest comes from verify_fingerprint.py, shared with the .ps1 so the
# two cannot drift, and covers HEAD, the changed paths AND their bytes,
# verify.json and config.json. NOT a stat() comparison: an mtime is wrong in
# the direction that matters here.
#
# THE MARKER IS ONLY EVER WRITTEN AFTER A CLEAN, COMPLETE RUN (see
# record_verified_fingerprint below), so a skip can only mean "this exact
# tree was fully checked and passed". A failure or a budget-deferred rule
# leaves no marker and the next turn runs again.
#
# It also SAYS it skipped. 0.19.65 had to fix a silent exit 0 that was
# byte-identical to a pass; a silent skip would reintroduce exactly that.
# No python means no fingerprint and no skip -- the safe direction.
#
# Neither --all nor --ci ever skips here: any non-empty BUDGET_FLAG means the
# caller asked for the whole map, and a PR job that exits 0 on a fingerprint
# left by an earlier run would pass a change it never looked at.
gate_prepare_safe || true
FP_PY=$(gate_helper_py 2>/dev/null) || FP_PY=""
FP_DIR="$GATE_SCRIPT_DIR"
FP_FILE=".crew/.verify-gate.fingerprint"
FINGERPRINT=""
if [ -n "$FP_PY" ] && [ -f "$FP_DIR/verify_fingerprint.py" ] && [ -z "$BUDGET_FLAG" ]; then
  FINGERPRINT=$(printf '%s\n' "$CHANGED" | "$FP_PY" -E -s "$FP_DIR/verify_fingerprint.py" "$GATE_PROJECT_DIR" 2>/dev/null)
  if [ -n "$FINGERPRINT" ] && [ -f "$FP_FILE" ] \
     && [ "$FINGERPRINT" = "$(gate_marker_text "$FP_FILE")" ]; then
    echo "verify-gate: nothing the gate depends on has changed since the last CLEAN run (fingerprint $FINGERPRINT) - checks were SKIPPED, not re-run. Edit a file, or run the gate with --all, to force them." >&2
    # The fingerprint only proves nothing changed; it says nothing about a
    # rule that was chronic/skipped/reach-excluded on a PRIOR run and has
    # not been touched since. Read-only reminder, same fail-safe direction
    # as the empty-CHANGED path above.
    [ -f "$FP_DIR/verify_record.py" ] && gate_record_report "$FP_PY" "$FP_DIR/verify_record.py"
    exit 0
  fi
fi

LOCK=".crew/.verify-gate.lock"
# Every back-off below goes through here. On Stop it is exit 0 (the other
# flavour's run governs the turn, and each back-off already says NOTHING WAS
# VERIFIED). Under --ci it is exit 2 with a named reason: the job that backed
# off checked nothing, and whichever run holds the lock is not this job's
# verdict.
lock_back_off() {
  CREW_GATE_BACKED_OFF=1
  if [ "$CI_MODE" -eq 1 ]; then
    echo "verify-gate --ci: $1 - this run checked nothing" >&2
    exit 2
  fi
  exit 0
}
# 700 until crew 0.19.65, sized to exceed the hook's own 600s timeout because
# a held lock was only ever dated at acquisition. It now has a HEARTBEAT (see
# lock_touch below), so the mtime tracks the last rule that FINISHED rather
# than when the run began, and the TTL only has to exceed the longest single
# rule instead of the longest whole run. Measured on a quiet tree: the slowest
# rule is the gate pytest set at 57.6s, the whole run 115.7s.
#
# The cut matters because of what the window costs when it is wrong. A lock
# left by a hard-killed holder backs every later gate off for the REST of the
# window -- see "WHAT THIS DOES NOT FIX" above -- so at 700s a cancelled gate
# disabled verification for up to twelve minutes. At 180s, with the heartbeat
# keeping a live run from ever looking stale, a false "held" costs one skipped
# turn and that turn now says so out loud.
LOCK_TTL=180
# Overridable so the regression suite can exercise the boundary without
# burning the real window in wall-clock time. Read from the environment, not
# from config: this is a TEST SEAM, and a repo that sets it in .crew/config
# would be quietly changing how long one flavour waits for the other.
#
# NARROWS ONLY. A value greater than the compiled default (or 0, or anything
# that fails to parse as a positive integer) is ignored and the default
# stands -- the seam exists so a test can make the window SMALLER and finish
# in seconds, never to make a live repo's window LARGER by an env var nobody
# would think to look for. Unparseable falls back to the compiled default,
# not to zero, which would make every lock look expired on the next read.
#
# READ AS DECIMAL, EXPLICITLY. `08` and `09` are all digits, so they pass the
# filter below and then die inside `$(( ))`, which reads a leading zero as
# OCTAL: measured, `CREW_VERIFY_LOCK_TTL=08` printed
# `line 383: 1789805222 + 08: value too great for base (error token is "08")`
# twice and published NO deadline at all -- the seam silently disabling the
# very mechanism it exists to test. PowerShell has no octal literal, so
# `[int]"08"` is 8 over there and the two flavours disagreed on the same
# value; `10#` is what makes them agree.
case "${CREW_VERIFY_LOCK_TTL:-}" in
  ''|*[!0-9]*) ;;
  *) ENV_TTL=$((10#$CREW_VERIFY_LOCK_TTL))
     [ "$ENV_TTL" -gt 0 ] && [ "$ENV_TTL" -le "$LOCK_TTL" ] 2>/dev/null \
       && LOCK_TTL=$ENV_TTL ;;
esac
RECLAIMED=0
# Set when the checks run with no lock held. Nothing is cleaned up on that
# path -- no token is written, so the trap has nothing to match and another
# process's lock is never removed on a guess.
UNLOCKED=0
# GNU stat and BSD stat spell this differently and neither accepts the
# other's flag; `date -r` is not portable here either, since BSD `date -r`
# reads its argument as epoch seconds rather than as a file.
lock_mtime() { stat -c %Y "$1" 2>/dev/null || stat -f %m "$1" 2>/dev/null; }
# Date the lock by its TOKEN FILE, falling back to the directory.
#
# MEASURED, and it is why the heartbeat needed a second pass: rewriting a file
# inside a directory does NOT update that directory's mtime. Checked here on
# 2026-09-18 -- dir mtime 1789788907 before and after a token rewrite two
# seconds later, while the token itself moved to 1789788909. So a heartbeat
# that touches the token while the age is read off the directory refreshes
# nothing, and with the TTL cut to 180s the other flavour would have reclaimed
# a lock from a still-running gate: two gates, two verdicts, one turn. The
# no-op version passed every existing test, because nothing tested that a long
# run keeps its lock.
#
# The directory fallback covers a lock written by a version with no heartbeat.
lock_age_source() {
  [ -f "$LOCK/token" ] && { echo "$LOCK/token"; return; }
  echo "$LOCK"
}
# HEARTBEAT. Called after each rule finishes, so a run that legitimately takes
# longer than the TTL never looks abandoned to the other flavour. Without it,
# cutting the TTL would let the .ps1 reclaim a lock the .sh is still using and
# two gates would run the same turn -- two verdicts, doubled load, and the
# double-report the lock exists to prevent. Only the token holder touches it:
# `mkdir -p` on an existing directory updates nothing on some filesystems, so
# write through the token file, which we own and which the trap already keys on.
# HOW LONG THIS RUN MAY LEGITIMATELY GO QUIET.
#
# The heartbeat fires BETWEEN rules, so a SINGLE rule longer than LOCK_TTL
# still lets the other flavour reclaim a live lock and run concurrently --
# two gates, two verdicts, one turn. That is not hypothetical here: this
# repo's own map declares a 185s rule against a 180s TTL.
#
# So the holder publishes a DEADLINE sized from the map's own measured
# numbers: max(LOCK_TTL, 2 x the largest stated cost among the rules actually
# selected). The challenger honours the deadline when it finds one and falls
# back to the token-mtime window when it does not, so a lock written by an
# older version still ages exactly as before.
#
# WHY NOT A BACKGROUND HEARTBEAT DURING THE RULE, which was the reviewer's
# stated preference: a backgrounded toucher is ORPHANED when the holder is
# SIGKILLed, and an orphan keeps refreshing the token forever -- the lock
# never goes stale and verification is disabled permanently. Bounding that
# needs either pid liveness, measured unreliable on this platform (see the
# 2026-09-13 note above), or a pipe-EOF trick whose PowerShell equivalent is
# different machinery, which is the .sh/.ps1 drift this pair exists to avoid.
# The deadline is bounded BY CONSTRUCTION and is the same arithmetic in both
# shells.
#
# THE COST, stated plainly: a hard-killed holder now holds the lock for up to
# max(LOCK_TTL, 2 x max stated cost) rather than LOCK_TTL. On this repo that
# is 370s instead of 180s. It is bounded, proportionate to what the map says
# the work takes, and the back-off announces itself (0.19.65), so the window
# is visible rather than silent.
#
# RESIDUAL GAP, not closed: a rule with NO stated cost contributes 0, so a map
# with no `seconds` keeps exactly today's behaviour and an unstated rule
# longer than LOCK_TTL can still lose its lock. Giving that rule a `seconds`
# closes it, which is the same incentive 0.19.69 set up.
lock_window() {
  W=$LOCK_TTL
  if [ -n "${MAX_COST:-}" ] && [ "$MAX_COST" -gt 0 ] 2>/dev/null; then
    [ $((MAX_COST * 2)) -gt "$W" ] && W=$((MAX_COST * 2))
  fi
  echo "$W"
}

# Publishes the deadline. Only the token holder writes it, same as lock_touch.
lock_extend() {
  [ "$UNLOCKED" -eq 0 ] || return 0
  [ "$(cat "$LOCK/token" 2>/dev/null)" = "${LOCK_TOKEN:-}" ] || return 0
  printf '%s\n' "$(( $(date +%s) + $(lock_window) ))" > "$LOCK/deadline" 2>/dev/null || true
}

lock_touch() {
  [ "$UNLOCKED" -eq 0 ] || return 0
  [ "$(cat "$LOCK/token" 2>/dev/null)" = "${LOCK_TOKEN:-}" ] || return 0
  printf '%s
' "$LOCK_TOKEN" > "$LOCK/token" 2>/dev/null || true
}
# WHO HOLDS IT (crew 1.2.117). A holder killed with taskkill /F or SIGKILL
# never runs its trap, so its lock outlived it and every later Stop backed off
# ("NOTHING WAS VERIFIED") until the published deadline - up to 2 x the
# largest rule price, minutes. `owner` names the holder in a form its
# liveness CAN be asked of: `win <Windows pid> <epoch the lock was taken>`
# under Git Bash (/proc/$$/winpid - the Windows process the hook kills, not
# the MSYS pid the 2026-09-13 note above measured unreliable), or `proc <pid>
# <starttime ticks>` where /proc/<pid>/stat exists. The second field pairs
# the pid with something a REUSED pid cannot share. Anything else writes no
# owner, and a lock with no readable owner keeps the deadline/age rules
# exactly as before. Written via a temp name and mv, so a challenger never
# reads half of it.
lock_owner_write() {
  local _ow_scheme="" _ow_pid="" _ow_stamp=""
  if [ -r "/proc/$$/winpid" ]; then
    _ow_pid=$(tr -dc '0-9' < "/proc/$$/winpid" 2>/dev/null)
    _ow_scheme=win
    _ow_stamp=$(date +%s)
  elif [ -r "/proc/$$/stat" ]; then
    _ow_stamp=$(sed 's/^.*) //' "/proc/$$/stat" 2>/dev/null | cut -d' ' -f20)
    _ow_scheme=proc
    _ow_pid=$$
  fi
  case "$_ow_pid$_ow_stamp" in ''|*[!0-9]*) return 0 ;; esac
  [ -n "$_ow_pid" ] && [ -n "$_ow_stamp" ] || return 0
  # The token last: two reclaimers can interleave their token and owner
  # writes, and an owner naming the LOSER beside the winner's token would let
  # a challenger judge a live holder by a dead pid. A challenger trusts an
  # owner line only when its token is the one on disk.
  printf '%s %s %s %s\n' "$_ow_scheme" "$_ow_pid" "$_ow_stamp" "$LOCK_TOKEN" > "$LOCK/owner.tmp.$$" 2>/dev/null \
    && mv -f "$LOCK/owner.tmp.$$" "$LOCK/owner" 2>/dev/null
}
# alive | dead | unknown. Only `dead` lets a challenger reclaim early: a holder
# that is alive, or that cannot be asked about, still holds the lock - fail
# closed, because two gates in one turn is what the lock prevents.
lock_owner_state() {
  local _os_line _os_scheme _os_pid _os_stamp _os_token _os_extra
  [ -f "$LOCK/owner" ] && [ ! -L "$LOCK/owner" ] || { echo unknown; return; }
  [ -n "$FP_PY" ] && [ -f "$FP_DIR/verify_record.py" ] || { echo unknown; return; }
  _os_line=$(head -c 300 "$LOCK/owner" 2>/dev/null | tr -d '\r')
  read -r _os_scheme _os_pid _os_stamp _os_token _os_extra <<< "$_os_line"
  case "$_os_scheme" in win|proc) ;; *) echo unknown; return ;; esac
  case "$_os_pid" in ''|*[!0-9]*) echo unknown; return ;; esac
  case "$_os_stamp" in ''|*[!0-9]*) echo unknown; return ;; esac
  [ -n "$_os_token" ] && [ -z "$_os_extra" ] || { echo unknown; return; }
  [ "$_os_token" = "$(tr -d '\r\n' < "$LOCK/token" 2>/dev/null)" ] || { echo unknown; return; }
  case "$("$FP_PY" -E -s "$FP_DIR/verify_record.py" owner-state "$_os_scheme" "$_os_pid" "$_os_stamp" 2>/dev/null | tr -d '\r')" in
    alive) echo alive ;;
    dead) echo dead ;;
    *) echo unknown ;;
  esac
}
# CLDDEV-348: `mkdir` succeeding is not proof on its own. uutils coreutils
# 0.8.0 to 0.10.0 (the default on Ubuntu 26.04) exits 0 when another process
# creates the directory between its check and its create, and two gates then
# both ran. So the winner is whoever creates `claim` inside it with noclobber,
# which is an O_EXCL open made by bash itself, with no external tool involved.
#   0 - ours.
#   1 - not ours: somebody holds it, or no lock directory could be made. The
#       caller tells those two apart by whether the directory is there.
#   2 - `mkdir` reports success and the claim still cannot be written.
#       Nobody was seen holding it, so this is never a reason to back off.
# An unclaimed directory is removed before anything else happens: left behind,
# it reads as a holder to the next Stop, which would back off for nobody. `rmdir`
# and not `rm -rf`, so a directory with anything in it is never taken away.
# Then the take is tried again, bounded: the directory may have been a rival's
# (whose own claim now fails, and who tries again too), or one that a finished
# holder or a reclaimer had just cleared. One that cannot be removed either is
# answered 2 at once: the next `mkdir` would fail on this Stop's own leftover and
# read it as a holder. A claim seen by then is a rival's, made since the last look.
# `printf`, not `:`: a failed redirect on a special builtin exits a POSIX shell.
lock_take() {
  local _lt_try _lt_rc
  for _lt_try in 1 2 3; do
    mkdir "$LOCK" 2>/dev/null || return 1
    set -C
    { printf "" > "$LOCK/claim"; } 2>/dev/null
    _lt_rc=$?
    set +C
    [ "$_lt_rc" -eq 0 ] && return 0
    [ -e "$LOCK/claim" ] && return 1
    rmdir "$LOCK" 2>/dev/null && continue
    [ -e "$LOCK/claim" ] && return 1
    [ -d "$LOCK" ] && return 2
  done
  return 2
}
lock_unclaimed() {
  echo "VERIFY GATE: the lock at $LOCK could not be claimed (nothing can be written inside it) and no holder was seen. The checks are running WITHOUT the lock - at worst they run twice this turn." >&2
  UNLOCKED=1
}
mkdir -p .crew 2>/dev/null
lock_take
LOCK_TAKEN=$?
if [ "$LOCK_TAKEN" -eq 2 ]; then
  lock_unclaimed
elif [ "$LOCK_TAKEN" -ne 0 ]; then
  if [ ! -d "$LOCK" ]; then
    echo "VERIFY GATE: could not create the lock at $LOCK and nothing is holding it (is .crew a file, read-only, or is the lock path not a directory?). No other gate can be waited for, so the checks are running WITHOUT the lock - at worst they run twice this turn." >&2
    UNLOCKED=1
  else
    HOLDER_AT=$(lock_mtime "$(lock_age_source)" | tr -dc '0-9')
    if [ -z "$HOLDER_AT" ]; then
      echo "VERIFY GATE: a lock directory is present at $LOCK but its age cannot be read, so a live holder cannot be told from one that was killed. The checks are running WITHOUT the lock rather than standing down for a holder that may not exist." >&2
      UNLOCKED=1
    else
      NOW=$(date +%s)
      # BACKING OFF IS NOT PASSING, and until crew 0.19.65 the two were
      # byte-identical: exit 0, no output, in under half a second. Measured
      # 2026-09-18 against a real abandoned lock -- 474ms, rc=0, empty. A
      # reader, a metrics file and the next session all read that as a gate
      # that ran and found nothing wrong. Say it instead.
      #
      # NOT a liveness check. Reading the pid out of the token and asking
      # whether it is alive is measured dead on this platform: see the
      # 2026-09-13 note above, where a hard-killed Git Bash pid reported ALIVE
      # at +0.5s, +5s and +15s. The heartbeat is what makes the age window
      # honest without needing liveness at all.
      # A published deadline wins over the age window: it is the holder
      # saying how long THIS run may take, from the map's own numbers.
      # Absent or unreadable falls back to the age window, so a lock from
      # a version that never wrote one ages exactly as it used to.
      #
      # AN UNPARSEABLE DEADLINE MEANS NOT HELD. It used to be read with
      # `tr -dc "0-9"`, which DELETES the characters it does not like instead
      # of rejecting the value -- so `-9999999999` became `9999999999`, a
      # deadline in the year 2286, and the gate backed off with
      # "may run for another 8210194761s" and verified nothing for the rest of
      # the century. Measured, exactly that, before this line changed.
      #
      # That is this repository's named recurring defect wearing its inverse:
      # not an unknown collapsing into the permissive value, but a MALFORMED
      # value being repaired into one. Same discipline as DEFERRED_COUNT
      # defaulting to 1 and the TTL seam falling back to 180 -- when the input
      # cannot be read, assume UNVERIFIED, which here means "no deadline", and
      # fall through to the age window below.
      #
      # `tr -d '[:space:]' ` removes WHITESPACE ONLY, because the .ps1
      # flavour writes this file with Set-Content and a native line ending, so
      # bash reads a trailing CR that is framing rather than content. Anything
      # left that is not a pure run of digits is refused outright -- a sign, a
      # decimal point, a second number, a word.
      #
      # `10#` for the same reason as the TTL seam above: a leading zero would
      # otherwise be read as octal inside `$(( ))`. Neither writer can emit
      # one (an epoch has not started with 0 since 1970), which is exactly why
      # it is cheap to be sure here rather than to argue about it.
      HOLD_DEADLINE=$(tr -d '[:space:]' < "$LOCK/deadline" 2>/dev/null)
      case "$HOLD_DEADLINE" in
        ''|*[!0-9]*) HOLD_DEADLINE="" ;;
      esac
      # crew 1.2.117: a holder whose process is GONE holds nothing, whatever
      # its deadline or age says - see lock_owner_write. Asked only here, on
      # the rare path where a lock is found, so the common path pays nothing.
      OWNER_STATE=$(lock_owner_state)
      if [ "$OWNER_STATE" = dead ]; then
        echo "verify-gate: the lock at $LOCK names a holder ($(cat "$LOCK/token" 2>/dev/null || echo 'an unreadable token'); $(head -c 200 "$LOCK/owner" 2>/dev/null | tr -d '\r\n')) whose process no longer exists - it was killed before it could release the lock, so the lock is reclaimed instead of backing off." >&2
        HOLD_DEADLINE=""
        HOLDER_AT=0
      fi
      if [ -n "$HOLD_DEADLINE" ] && [ "$((10#$HOLD_DEADLINE))" -gt 0 ] 2>/dev/null && [ "$NOW" -lt "$((10#$HOLD_DEADLINE))" ] 2>/dev/null; then
        echo "verify-gate: backed off, lock held by $(cat "$LOCK/token" 2>/dev/null || echo 'an unreadable token') (holder declared it may run for another $((10#$HOLD_DEADLINE - NOW))s); NOTHING WAS VERIFIED this turn." >&2
        lock_back_off "backed off: the lock at $LOCK is held by another gate run"
      fi
      if [ $((NOW - HOLDER_AT)) -le "$LOCK_TTL" ] 2>/dev/null; then
        echo "verify-gate: backed off, lock held by $(cat "$LOCK/token" 2>/dev/null || echo 'an unreadable token') ($((NOW - HOLDER_AT))s old, ttl ${LOCK_TTL}s); NOTHING WAS VERIFIED this turn." >&2
        lock_back_off "backed off: the lock at $LOCK is held by another gate run"
      fi
      rm -rf "$LOCK" 2>/dev/null
      lock_take
      case $? in
        0) RECLAIMED=1 ;;
        2) lock_unclaimed ;;
        *) lock_back_off "another gate run reclaimed the stale lock at $LOCK first" ;;
      esac
    fi
  fi
fi
CREW_GATE_MAY_LOG=1
# --- shared cleanup registry -----------------------------------------
# Every exit-path cleanup from here on (this lock's own release when a lock
# is actually held, and the python3 shim's temp dir below) registers a
# FUNCTION here instead of splicing `trap -p` text - a chained `trap -p`-
# based layer already sits at the edge of what that idiom can do: `trap -p`
# re-quotes its output as a single-quoted string literal, escaping any
# embedded `'` as `'\''`, and splicing that ALREADY-escaped text into a
# second trap's own double-quoted body leaves the escape unresolved - not
# valid shell, and a mid-run `unexpected EOF` at whichever signal fires it.
# A third stage was tried exactly that way once, to reap a rule's own
# escaped process group on every exit, and reverted for this reason - see
# the test that caught it (test_shim_cleanup_does_not_clobber_the_lock_release_trap).
# That third stage (per-rule process-group tracking and kill) was later
# descoped from crew 1.0 entirely - see CHANGELOG 1.0.21 and CONFIG.md's
# limitations entry - so only the two stages below exist now. A function
# registered by NAME has nothing to re-quote at all, at any depth: every
# stage just appends its own cleanup function to this array, and the
# dispatcher below calls each in turn at signal time, reading whatever
# variables that function closes over fresh, not a frozen string captured
# at registration time.
#
# UNCONDITIONAL, unlike the lock registration below it: the shim (further
# down this file) registers into this array regardless of whether a lock
# was ever acquired - an UNLOCKED run (the lock path is a regular file, or
# otherwise unwritable) still has to clean up its own shim tempdir.
# Defining the registry only inside the locked branch left that call
# hitting "command not found" on stderr on every unlocked run, because
# neither the array nor the traps existed for it to register into.
_CREW_GATE_CLEANUP_FNS=()
_crew_gate_register_cleanup() { _CREW_GATE_CLEANUP_FNS+=("$1"); }
_crew_gate_run_cleanup() {
  local _crew_gate_cleanup_i
  for (( _crew_gate_cleanup_i=${#_CREW_GATE_CLEANUP_FNS[@]} - 1;
         _crew_gate_cleanup_i >= 0; _crew_gate_cleanup_i-- )); do
    "${_CREW_GATE_CLEANUP_FNS[_crew_gate_cleanup_i]}" 2>/dev/null
  done
}
# Installed ONCE, here - the first point this script has anything to
# clean up. INT/TERM/HUP each run the dispatcher and then exit with the
# conventional 128+signal status: an asynchronous signal this script has
# trapped no longer terminates it on its own, so without an explicit
# `exit` here a rule stuck mid-command would run its cleanup and then
# simply CONTINUE running - not what sent the signal wanted, and the
# exact gap that let a rule's own escaped process group outlive this
# whole gate being killed. EXIT needs no explicit exit of its own - the
# script is already on its way out with whatever code got it there.
#
# T-0082: a rule in flight when the gate is signalled is named here, from the
# trap itself - the dispatcher above discards its functions' stderr, so a line
# printed from a registered cleanup would never be seen. Without this the log
# held no VERIFY FAILED line for the command that was running at all.
RULE_IN_FLIGHT=""
_crew_gate_in_flight() {
  [ -n "${RULE_IN_FLIGHT:-}" ] || return 0
  echo "VERIFY FAILED: $RULE_IN_FLIGHT" >&2
  echo "verify-gate: COULD NOT TELL (the gate received $1 while this command was running): $RULE_IN_FLIGHT" >&2
}
trap '_crew_gate_in_flight TERM; _crew_gate_run_cleanup; exit $((128 + 15))' TERM
trap '_crew_gate_in_flight INT; _crew_gate_run_cleanup; exit $((128 + 2))' INT
trap '_crew_gate_in_flight HUP; _crew_gate_run_cleanup; exit $((128 + 1))' HUP
# The exit status first (a function's first statement still sees the trap's
# $?), then cleanup, then the L-0733 stdout line for an exit 2.
_crew_gate_on_exit() {
  local _crew_gate_exit_rc=$?
  _crew_gate_run_cleanup
  _crew_gate_exit_line "$_crew_gate_exit_rc"
}
trap '_crew_gate_on_exit' EXIT

if [ "$UNLOCKED" -eq 0 ]; then
  # A token of our own, so a SECOND reclaimer that deleted our fresh lock and
  # took its own is detectable: whoever's token is on disk once both have
  # written owns the turn, and the other backs off instead of both running.
  LOCK_TOKEN="sh-$$-$(date +%s)-${RANDOM:-0}"
  _crew_gate_cleanup_lock() {
    if [ "$(cat "$LOCK/token" 2>/dev/null)" = "$LOCK_TOKEN" ]; then
      rm -rf "$LOCK" 2>/dev/null
    fi
  }
  _crew_gate_register_cleanup _crew_gate_cleanup_lock
  printf '%s\n' "$LOCK_TOKEN" > "$LOCK/token" 2>/dev/null
  lock_owner_write
  # Only the reclaim path can race another reclaimer; the plain-mkdir winner
  # cannot be clobbered, since its lock is far too young for anyone to reclaim.
  # Do not tax the common path with the settle wait.
  if [ "$RECLAIMED" -eq 1 ]; then
    sleep 1
    [ "$(cat "$LOCK/token" 2>/dev/null)" = "$LOCK_TOKEN" ] || lock_back_off "another gate run took the reclaimed lock at $LOCK"
  fi
fi

# MOVED HERE from before the lock in the same change that added it.
# Placed earlier, it printed on EVERY Stop -- including the flavour that
# backs off for a lock the other one holds, so a single Stop produced two
# scope reports and the lock suite's 'the loser is silent' assertions went
# red. Correctly so: they are asserting that exactly one flavour speaks.
# Inside the lock, the winner reports and the loser stays quiet.
# --- scope report: REPORT-ONLY, and it must never touch the exit code ------
# This gate can exit 2. The scope layer deliberately cannot: report-only was
# chosen so it would not take on the blocking-hook regression obligation, and
# an exit code escaping from here would take it on by accident. Hence the
# `|| true` and the explicit `:` -- a python that dies, is missing, or writes
# nothing must leave this gate exactly as it found it.
#
# The logic lives in scope_report.py, not here, because the bash and
# PowerShell flavours must not drift, and the ticket is
# resolved by crew_state.read_work, whose rules (done markers, table status,
# None rather than a guess) are not worth re-deriving twice in two shells.
# Use the script directory resolved before changing to the project.
SCOPE_DIR="$GATE_SCRIPT_DIR"
# The same interpreter the fingerprint helper resolved above: one proving probe, not two
# (each probe is a process, and on Windows a process is what the gate's wall clock pays for).
SCOPE_PY="$FP_PY"
# The two preconditions are reported APART. Both used to fall into one
# "(no python)" sentence, so a missing scope_report.py -- a different
# cause with a different fix -- was announced as an absent interpreter.
# verify-gate.ps1 says the same two things in the same two cases.
if [ -z "$SCOPE_PY" ]; then
  echo "outside-scope: (no python; scope not checked)" >&2
elif [ ! -f "$SCOPE_DIR/scope_report.py" ]; then
  echo "outside-scope: (scope_report.py not found at $SCOPE_DIR/scope_report.py; scope not checked)" >&2
else
  printf '%s
' "$CHANGED" | "$SCOPE_PY" -X utf8 -E -s "$SCOPE_DIR/scope_report.py" "$GATE_PROJECT_DIR" || true
fi
: # keep the scope report from ever deciding this script's status

if [ "$CI_MODE" -eq 1 ]; then
  echo "verify-gate --ci: trust check exempt - a CI job's checkout is its own pipeline's trust (no Stop hook, no home trust store)" >&2
elif [ -f .crew/verify.json ] || [ -f ./_verify/smoke.sh ] || [ -f ./scripts/smoke.sh ]; then
  _trust_rc=0
  # ACCEPTED RESIDUAL (owner decision 2026-10-25): bash reopens the smoke script
  # after its hash check, so a process running as the user that swaps it in
  # between runs the swapped bytes; the same user can edit the store.
  gate_trust_check "$GATE_SCRIPT_DIR" || _trust_rc=$?
  case "$_trust_rc" in
    0) ;;
    14) gate_trust_broken; exit 2 ;;
    *) exit 0 ;;
  esac
fi
# Trusted (or --ci, or nothing to run): the user's own PATH is back for the rules.
PATH="$GATE_USER_PATH"

if [ ! -f .crew/verify.json ]; then
  # _verify/ is the canonical home; scripts/smoke.sh is honoured as legacy.
  SMOKE=""
  for cand in ./_verify/smoke.sh ./scripts/smoke.sh; do
    [ -f "$cand" ] && { SMOKE="$cand"; break; }
  done
  if [ -z "$SMOKE" ]; then
    if [ "$CI_MODE" -eq 1 ]; then
      echo "verify-gate --ci: no .crew/verify.json and no _verify/smoke.sh - nothing to verify, so nothing was checked" >&2
      exit 2
    fi
    exit 0
  fi
  OUT=$(bash "$SMOKE" 2>&1) || { echo "Smoke FAILED. Work is not complete." >&2; echo "$OUT" | grep -E '^(FAIL|SMOKE:)' >&2; exit 2; }
  exit 0
fi

# PM ruling, 2026-09-22 (superseding the exit-0 this line used to have):
# no python resolving at all must NOT exit 0. An exit-0 Stop hook does not
# block the turn - so on a python-less host this was reaching the calling
# agent as an unblocked, silently-unverified turn, indistinguishable from a
# turn that actually passed. That is this repo's own named recurring
# defect (CLAUDE.md: "the recurring bug is an unknown collapsing into the
# safe-looking value") and the exact shape CLAUDE.md's Git-Bash-python3
# landmine already warns against ("fail loudly ... rather than
# suppressing the error and exiting 0"). Fails closed instead, using the
# SAME pattern this file already uses when .crew/verify.json itself fails
# to parse (see the PY_STATUS -eq 3 / -eq 4 branches below): a single
# named `VERIFY GATE: ... exit 2` line, re-evaluated fresh every turn - no
# separate one-shot suppression exists or is needed, because the failure
# clears itself the moment python is actually installed, the same way a
# parse error clears itself the moment the JSON is fixed.
#
# crew_py_strict, NOT plain crew_py, resolves the interpreter that runs the
# MATCHER below - review round 6 finding: plain crew_py (`command -v`
# alone) happily resolves a WindowsApps App Execution Alias stub, which is
# a real, executable file that does nothing when actually run. With plain
# crew_py, that stub became $PY, the matcher invocation "succeeded" (exit
# 0, zero output), and the fall-through below treated empty output as
# "nothing matched" rather than "nothing ran" - the gate exited 0 having
# checked precisely nothing, the DEFAULT state on a Windows host with no
# real python. crew_py_strict actually RUNS each candidate and rejects a
# WindowsApps path outright (see its own header in _common.sh), so that
# stub can no longer become $PY at all; see the `elif [ -z "$MATCHED" ]`
# branch below the matcher invocation for the second, independent check
# that exists in case some OTHER broken-but-`command -v`-resolvable
# interpreter ever slips past crew_py_strict the same way.
PY=$(crew_py_strict) || { echo "VERIFY GATE: no python (python3, python or py) resolves to a PROVED working interpreter anywhere on PATH - .crew/verify.json cannot be read and nothing can be verified. Work is not complete. Install python (3.10+) on this machine, or set \"verifyGate\": false in .crew/config.json to stand this gate down deliberately (honoured at the top of this file)." >&2; exit 2; }

# crew 1.2.117: a run killed mid-command (taskkill /F, SIGKILL - no trap runs)
# leaves its in-flight record behind. Settled HERE, before the matcher reads
# the timings cache, and only by a run that holds the lock - so the run that
# wrote it is over. A kill at the hook deadline becomes a price for the rule
# that was running; anything else re-prices nothing. See verify_record.py.
# Only when the file exists: the common path must not pay a python spawn
# between taking the lock and publishing its deadline.
if [ "$UNLOCKED" -eq 0 ] && [ -e .crew/.verify-gate.inflight.json ] && [ -f "$FP_DIR/verify_record.py" ]; then
  "$PY" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$FP_DIR/verify_record.py" inflight-settle 2>&1 | tr -d '\r' >&2 || true
fi

# The changed-file list goes through a temp FILE, never argv. E2BIG counts argv
# PLUS the environment, so a hook invoked with a large environment fails to exec
# here even when the list itself is small - which was then misreported below as a
# corrupt verify.json. Measured 2026-09-07: 74 files / 2.6KB of paths, env 7.9KB,
# and the exec still failed with 'Argument list too long'.
# NOTE: deliberately no trap. A `trap ... EXIT INT TERM` above already releases
# the lock, and a second EXIT trap would REPLACE it and leak the lock directory.
CHANGED_FILE=$(mktemp 2>/dev/null) || { echo "VERIFY GATE: cannot create temp file. Verification did NOT run. Work is not complete." >&2; exit 2; }
_crew_native_path_into CHANGED_FILE "$CHANGED_FILE"
printf '%s
' "$CHANGED" > "$CHANGED_FILE"

# The tree-pass cache's key, taken ONCE, here, before the matcher reads the
# cache for it (review r1): the matcher, the run loop and the save after it
# all mean this one snapshot, so there is no second read for the tree to
# move between. A move after this point is caught after the loop instead.
TREE_PRE=""
if [ -n "$PY" ] && [ -f "$FP_DIR/verify_record.py" ]; then
  TREE_PRE=$("$PY" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$FP_DIR/verify_record.py" tree-snapshot --stable 2>/dev/null | tr -d '\r\n')
fi

# `-X utf8` on every inline step from here on (CLDDEV-364): without it python uses
# the machine's own code page for argv and the pipes, `-I` ignores PYTHONUTF8, and on
# Windows one file name outside that page stopped the matcher.
case "$CREW_REPO_CONFIG" in /*) _crew_native_path_into CREW_REPO_CONFIG "$CREW_REPO_CONFIG" ;; esac
MATCHED=$(CREW_REPO_CONFIG="$CREW_REPO_CONFIG" "$PY" -X utf8 -I - "$CHANGED_FILE" "$BUDGET_FLAG" "$FP_DIR" "$TREE_PRE" << 'PY'
import json,sys,fnmatch,io,os,re,hashlib
try:
    sys.stdout.reconfigure(newline="\n")
except (AttributeError, ValueError):
    pass
# Shared canonical hashing (see verify_record.py's rule_key docstring for
# why "shared" is load-bearing): this process already IS python, so import
# in-process rather than shelling out per rule. sys.argv[3] is the scripts
# directory - passed explicitly because this file is fed via stdin (`- `),
# so __file__ is not a real path to derive it from.
if len(sys.argv) > 3 and sys.argv[3]:
    sys.path.insert(0, sys.argv[3])
try:
    import verify_record as _vr
except ImportError:
    _vr = None

# Shared by per-rule classification AND the default/always fallback below -
# Codex round 4 BLOCK verify-gate.sh:950: `default`/`always` used to run
# with NO reach check at all, so a command a matching RULE had just been
# excluded from Stop for could still execute via the fallback, reintroducing
# exactly what reach exclusion exists to stop. One function, called from
# both places, so neither can drift from the other again.
def _classify_run_reach(run):
    """(kind, reason) if `run` should be excluded from Stop for reach, else
    None. `run` is a list of command strings - a rule's `.run`, or a single
    default/always command wrapped in a one-item list."""
    _status, _detail = (_vr.scan_reach(run, os.getcwd())
                         if _vr is not None else
                         ("wrapper", "the shared scanner (verify_record.py) is not importable"))
    if _status == "verb":
        return ("reach_undeclared",
                "remote verb %r - declare `reach` or run /crew:verify --all" % _detail)
    # Codex round 6: a command containing ANY shell metacharacter is
    # deferred unconditionally, before anything else about it is read -
    # see verify_record.py's module docstring for why this scan stopped
    # trying to model shell at all.
    if _status == "syntax":
        return ("reach_syntax",
                'shell syntax in an undeclared rule - declare `"reach": "local"` '
                "(or network/host) to run it on Stop")
    if _status == "wrapper":
        return ("reach_wrapper",
                'wrapper or inline shell (%s) - declare `"reach": "local"` '
                "(or network/host) to run it on Stop" % _detail)
    return None

changed=[l for l in io.open(sys.argv[1],encoding="utf-8",errors="surrogateescape").read().split("\n") if l.strip()]
try:
    with open(".crew/verify.json", "rb") as _vf:
        _verify_raw = _vf.read()
    _verify_sha = hashlib.sha256(_verify_raw).hexdigest()
    cfg=json.loads(_verify_raw.decode("utf-8"))
except (OSError, ValueError) as e:
    print(f"PARSE_ERROR: {e}", file=sys.stderr)
    sys.exit(3)

# `verify.stopBudgetSeconds`, default 60. None means NO budget -- what
# `--all` asks for, and what /crew:verify uses to run the whole map. An
# unreadable or malformed config falls back to the DEFAULT rather than to no
# limit: "could not read the config" must not quietly become "no limit".
#
# `--ci` is no budget too: a PR job is asked about the whole map, and a rule
# deferred for time is a rule the job never ran. CI_MODE is kept as its own
# flag rather than folded into "budget is None", because the two no-budget
# callers part ways on reach (see REACH_FILTER below).
CI_MODE = len(sys.argv) > 2 and sys.argv[2] == "--ci"
budget = 60
if len(sys.argv) > 2 and sys.argv[2] in ("--all", "--ci"):
    budget = None
else:
    try:
        # The reader takes exactly what the writer (crew_state.STOP_BUDGET_BOUNDS,
        # crew_config.value_allowed) stores: a whole number from 1 to 540 (the Stop
        # hook's 600 s timeout less DEADLINE_MARGIN). Anything else -- 0, a negative,
        # a decimal (60.0 and 1e2 included), a string, a boolean, null, a number over
        # 540, or the key (or `verify`) written twice, where json keeps only the last
        # -- leaves the 60 s default. It fails closed to the default, never to a value
        # nobody could have set through /crew:config.
        def _once(_pairs):
            _names = [_k for _k, _unused in _pairs]
            if _names.count("stopBudgetSeconds") > 1 or _names.count("verify") > 1:
                raise ValueError("duplicate key")
            return dict(_pairs)
        with open(os.environ["CREW_REPO_CONFIG"], encoding="utf-8-sig") as _fh:  # a BOM (Notepad) is not part of the JSON
            _cc = json.load(_fh, object_pairs_hook=_once)
        _v = (_cc.get("verify") or {}).get("stopBudgetSeconds")
        if type(_v) is int and 1 <= _v <= 540:  # pylint: disable=unidiomatic-typecheck
            budget = _v
    except (OSError, ValueError, AttributeError, KeyError, RecursionError):
        pass

# A command is ONE LINE, and a command that is not is REJECTED rather than
# split or quietly accepted. Two separate places assume it:
#
#   1. This matcher returns two records - the commands, and the paths no rule
#      matched - down one text channel. A `\n` inside a command moved the
#      record boundary, so the rest of that command and EVERY command after it
#      landed in the unmapped record and never ran.
#   2. The caller feeds the command record to `eval` from a line-oriented read
#      loop, which would split a surviving multi-line command into separately
#      evaled lines even with the boundary right.
#
# Measured on a fixture with run = ["echo first\necho second", "exit 1"]:
# with "unmapped": "warn" the gate exited 0 while the rule contained `exit 1`;
# with "fail" it exited 2 but named `echo second` and `exit 1` as unmapped
# PATHS, pointing the reader at files that do not exist.
#
# So: a rule crew cannot represent is not a rule that passed. The separators
# below are the belt; this rejection is the braces, and it names the entry.
# The set is every character that can move a record or line boundary - the two
# separators included, since a command carrying one would split exactly the
# way a newline used to.
FRAMING = {"\n": "a newline", "\r": "a carriage return",
           "\x1d": "an ASCII group separator (0x1d)",
           "\x1e": "an ASCII record separator (0x1e)",
           "\x1c": "an ASCII file separator (0x1c)"}
# Half of a surrogate pair is legal in JSON and has no UTF-8 form: the low half would
# reach the shell as one raw byte, a command nobody wrote (CLDDEV-364).
SURROGATE = re.compile("[\ud800-\udfff]")

def reject_unrepresentable(where, entries):
    if not isinstance(entries, list):
        return
    for i, c in enumerate(entries):
        if not isinstance(c, str):
            continue
        framing = dict(FRAMING)
        if SURROGATE.search(c):
            framing[SURROGATE.search(c).group()] = "half of a surrogate pair"
        for ch, name in framing.items():
            if ch in c:
                head = c.split(ch, 1)[0].strip()[:60]
                print(f"PARSE_ERROR: .crew/verify.json {where}[{i}] contains "
                      f"{name}, so crew cannot represent it as one command. "
                      f"The entry begins: {head!r}. Split it into separate "
                      f"entries, or move it into a script and call that.",
                      file=sys.stderr)
                sys.exit(4)

for ri, rule in enumerate(cfg.get("rules", []) or []):
    if isinstance(rule, dict):
        reject_unrepresentable(f"rules[{ri}].run", rule.get("run"))
reject_unrepresentable("always", cfg.get("always"))
reject_unrepresentable("default", cfg.get("default"))

def matches(path, pat):
    # fnmatch's * spans '/', so '**/*.tf' demands a literal slash and silently
    # skips every root-level file - exactly the ones a Terraform module keeps
    # at its root. Test the '**/'-stripped form as well.
    cands = {pat}
    if pat.startswith("**/"): cands.add(pat[3:])
    cands.add(pat.replace("/**/", "/"))
    return any(fnmatch.fnmatch(path, c) for c in cands)

cmds, unmatched = [], []
# THE UNIT OF THE BUDGET IS THE RULE, AND `seconds` IS CHARGED ONCE.
#
# Say it here because the spec never did: it said "run matched rules in
# ascending seconds" and left the unit unstated, so the first implementation
# charged every COMMAND in a rule the whole rule's cost. A rule with
# `"seconds": 40` and two commands under the default 60s budget then ran its
# first command, priced the second at another 40, and deferred it -- the rule
# split in half, with the half that did not run reported as unverified. A
# rule's `seconds` is what the rule costs in total; a rule runs WHOLE or
# defers WHOLE.
#
# Two structures come out of the match, and they are not the same shape:
#
#   `cost` is per COMMAND and stays. It prices the deferral notices and sizes
#   the lock window (max_cost, below), both of which ask about a command. The
#   MAX is taken where several rules contribute the same command, because
#   under-stating there costs a too-short lock window.
#
#   `rule_cmds` / `rule_secs` are per matched RULE, in first-match order, and
#   are what the budget actually spends against.
#
# AND `mandatory` IS THE OBLIGATION, WHICH DEDUPLICATION MUST NOT WEAKEN.
# The same command string reaches `cmds` from several sources and is merged
# into one entry; the merged entry has to carry the STRONGEST obligation of
# any source, never the weakest. Three levels, strongest first:
#
#   `always`                 unconditional. The map says run it every turn.
#   a rule with no `seconds` unconditional-until-priced: the budget refuses
#                            to defer on a number nobody wrote down.
#   a rule with `seconds`    deferrable. This is the ONLY deferrable level.
#
# Merging resolves toward RUN. It used to resolve toward DEFER, because the
# classification asked only "does this command have a cost?" and any one
# priced rule set one -- so `"always": ["x"]` beside a 90s rule naming `x`
# DEFERRED the mandatory check and the gate exited 0 without running it.
# Measured in both flavours. The same reading deferred a command named by an
# unpriced rule as well, whenever a priced rule happened to name it too.
cost = {}
mandatory = set()  # commands no budget may defer, whatever they cost
rule_cmds = {}     # rule index -> its commands, in `run` order
rule_secs = {}     # rule index -> its stated cost, only when one is stated
rule_order = []    # matched rule indices, in the order they were first hit
def note_cost(cmd, rule):
    secs = rule.get("seconds")
    if not isinstance(secs, (int, float)) or isinstance(secs, bool) or secs < 0:
        return
    cost[cmd] = max(cost.get(cmd, 0), secs)
# --- reach ------------------------------------------------------------
#
# `local` | `network` | `host`. The Stop gate runs ONLY `local` rules;
# `network`/`host` rules run under /crew:verify --all (and the merge gate),
# never unattended on Stop. STOP_MODE is false exactly when --all or --ci was
# passed (budget is None then); --all is the one case reach never excludes
# anything, and --ci keeps the exclusion through REACH_FILTER below.
#
# UNDECLARED reach is NOT quietly treated as local. That was this brief's
# first draft and it is this repo's own named failure mode -- an unknown
# collapsing into the safe-looking value. TheSelectSource is the case that
# forced the correction: rules with no `reach` ran `bash _verify/smoke.sh`
# with no --ci, which reached a live dev host over SSM on every Stop, held
# safe only by an inherited `ENV` default. So an UNDECLARED rule whose
# command matches a reach verb is DEFERRED and NAMED at Stop time, exactly
# like a declared non-local rule -- it is not run, and it is not silent
# about why. An undeclared rule that matches nothing stays `local`, so an
# ordinary repo with no remote commands is unaffected.
STOP_MODE = budget is not None
# REACH_FILTER is the one Stop behaviour --ci shares, and it is a separate
# name so that sharing it cannot drag the rest of STOP_MODE along: the
# budget, the tree-pass cache and requiresCleanTree all stay Stop-only. A CI
# runner holds none of the credentials or network paths a `network`/`host`
# rule was written against, so --ci excludes it here exactly as Stop does;
# --all is still the one caller that reaches everything.
REACH_FILTER = STOP_MODE or CI_MODE
# Reach scanning is verify_record.scan_reach - ONE function, shared with
# verify-gate.ps1 (which shells out to it) and verify_price.py (which
# imports it directly, same as here). Round 2 deleted the THREE independent
# copies of this logic that used to exist (a python heredoc inline here, a
# native PowerShell copy over there, and NOTHING at all in --price) and
# made this the only one.
#
# REJECT-ONLY as of round 4 - see scan_reach's module docstring in
# verify_record.py for the full rationale. Status is now "verb" | "wrapper"
# | "local"; there is no more "could not tell" middle ground - a wrapper
# this scan cannot fully read is classified "wrapper" the same as one it
# reads and finds nothing in, never a softer category.
stop_excluded = {}   # rule index -> (kind, reason) for a rule Stop will not run

# --- measure-and-cache --------------------------------------------------
#
# An unpriced rule that RUNS gets its wall time recorded (by the caller,
# after this matcher returns) into .crew/.verify-gate.timings.json --
# machine-local, never verify.json, which is tracked. From the SECOND Stop
# onward this matcher folds that cached number into rule_secs as if it were
# a declared `seconds`, labelled "(measured, not declared)" below, so the
# rule becomes deferrable instead of mandatory-forever. No measurement means
# no change from today: the rule stays unknown and runs. verify_record.py
# owns the file format; this only reads it.
_rule_keys = {}   # rule index -> content-hash key, shared with verify_record.py
_timings = {}
try:
    with open(".crew/.verify-gate.timings.json", encoding="utf-8") as _tf:
        _td = json.load(_tf)
    # `isinstance(_td, dict)` FIRST. A structurally wrong cache - `[]` is
    # valid JSON, just the wrong shape - parsed fine and then crashed on
    # `_td.get("rules")`: a list has no `.get`, AttributeError is not caught
    # by `except (OSError, ValueError)`, and the whole matcher died before a
    # single check ran. A corrupt CACHE is not a reason to block the turn;
    # it is a reason to treat it as absent, same as everything else here.
    if isinstance(_td, dict) and isinstance(_td.get("rules"), dict):
        _timings = _td["rules"]
except (OSError, ValueError):
    _timings = {}
def _rule_key(rule):
    # See verify_record.py's rule_key docstring for why this delegates
    # rather than hashing independently.
    if _vr is not None:
        return _vr.rule_key(rule)
    blob = json.dumps({"paths": rule.get("paths"), "run": rule.get("run")},
                       sort_keys=True, separators=(",", ":"))
    import hashlib
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]

measured_used = {}   # rule index -> True when its cost came from the cache
measured_below = {} # rule index -> declared seconds a cheaper measurement replaced
measured_above = {} # rule index -> declared seconds a dearer measurement replaced
truly_unknown = {}   # rule index -> True when it needs a fresh measurement

# COMMAND IDENTITY includes the rule's declared env, not just its text. Two
# rules that both run `test "$ENV" = x` but declare DIFFERENT env used to
# collapse into ONE `cmds` entry (deduped on bare text), so only the LAST
# rule's env ever actually ran and BOTH rules were recorded as verified
# against a command neither of them, individually, was shown to pass under
# its own environment. An identity is the bare text alone when the rule
# declares no env, so nothing changes for the common case; when it does,
# `\x1c` (rejected in a raw command above, so this can never collide with
# one) joins the canonical env JSON, and the caller downstream strips it
# back off for eval and for display.
def _identity(cmd, env):
    if not env:
        return cmd
    return cmd + "\x1c" + json.dumps(env, sort_keys=True, separators=(",", ":"))
def _identity_text(identity):
    return identity.split("\x1c", 1)[0]

# T-0068: crew's own bookkeeping (`crew_ticket.CREW_BOOKKEEPING_PATHS`: this
# gate's records, the scope base, the metrics files) is dropped from the
# changed list, so in a repository that does not ignore `.crew/` the gate's
# last run is never this run's UNMAPPED CHANGE. A refresh artifact
# (`crew_refresh_check.REFRESH_ARTIFACT_PATHS`, which `/crew:done` checks for
# freshness on its own) still runs any rule that names it, but is never
# unmapped. One judgement for both flavours, `completion_audit.classify_paths`;
# the .ps1 pipes the same list to `completion_audit.py --classify`. If it
# cannot be imported every path stays `other`: unmapped, never mapped.
try:
    import completion_audit as _ca
    _kinds = dict(zip(changed, _ca.classify_paths(os.getcwd(), changed)))
except Exception as _e:  # pylint: disable=broad-except
    print("verify-gate: could not tell crew's bookkeeping and refresh artifacts from other "
          "changes (%s: %s) - every changed path is judged" % (type(_e).__name__, _e),
          file=sys.stderr)
    _kinds = {}
changed = [f for f in changed if _kinds.get(f) != "bookkeeping"]
for f in changed:
    hit=False
    for ri, r in enumerate(cfg.get("rules",[])):
        if any(matches(f,p) for p in r["paths"]):
            hit=True
            if ri not in rule_cmds:
                rule_cmds[ri] = []
                rule_order.append(ri)
                key = _rule_key(r)
                _rule_keys[ri] = key
                secs = r.get("seconds")
                if (isinstance(secs, (int, float))
                        and not isinstance(secs, bool) and secs >= 0):
                    rule_secs[ri] = secs
                    # A valid measurement on THIS machine replaces the declared
                    # price in BOTH directions (latest wins). Declared `seconds`
                    # are timed on one host and go stale: an over-stated rule
                    # that reads as over the budget alone is chronic and never
                    # runs at Stop, and an under-stated one spends budget it
                    # does not have and never defers its neighbour. The cache
                    # is rewritten from every clean run, so a rule that slows
                    # down re-prices upward. A rule priced over the budget by
                    # measurement is chronic and its entry is refreshed only by
                    # `/crew:verify --all`, which the notice names.
                    cached = _timings.get(key)
                    if (isinstance(cached, int) and not isinstance(cached, bool)
                            and cached > 0):
                        rule_secs[ri] = cached
                        if cached < secs:
                            measured_below[ri] = secs
                        elif cached > secs:
                            measured_above[ri] = secs
                else:
                    cached = _timings.get(key)
                    if (isinstance(cached, int) and not isinstance(cached, bool)
                            and cached > 0):
                        rule_secs[ri] = cached
                        measured_used[ri] = True
                if REACH_FILTER:
                    # requiresCleanTree shares this exclusion plumbing with
                    # reach: a rule that refuses on a dirty tree (the SRL
                    # case: sabotage-test.sh's "REFUSING TO RUN: the working
                    # tree is not clean") is a permanent red on every Stop
                    # during ordinary work, where the tree is dirty by
                    # definition. Stop never runs it at all - not "run it
                    # and see if it refuses" - and pushes it to --all and
                    # the merge gate, where a genuinely clean checkout (CI,
                    # or a deliberate `/crew:verify --all` before a PR) lets
                    # it actually check something. Checked BEFORE reach so a
                    # rule naming both gets the clean-tree reason, since that
                    # is the more specific precondition of the two.
                    #
                    # STOP_MODE only, not REACH_FILTER: --ci runs on a CI
                    # checkout, the clean tree this rule was sent to, so it
                    # RUNS there. Its reach is still read below, so a rule
                    # naming both a clean tree and `network` stays excluded.
                    if STOP_MODE and r.get("requiresCleanTree") is True:
                        stop_excluded[ri] = ("clean_tree_required",
                            "requires a clean working tree - not run on Stop, run /crew:verify --all")
                    else:
                        reach = r.get("reach")
                        if isinstance(reach, str) and reach != "local":
                            stop_excluded[ri] = ("reach_declared",
                                "declared reach: %s - not run on Stop, run /crew:verify --all" % reach)
                        elif reach is None:
                            _cls = _classify_run_reach(r.get("run"))
                            if _cls is not None:
                                stop_excluded[ri] = _cls
            if ri in stop_excluded:
                continue
            r_env = {}
            if isinstance(r.get("env"), dict):
                r_env = {k: v for k, v in r["env"].items()
                         if isinstance(k, str) and isinstance(v, str)}
            for c in r["run"]:
                # Under --ci a blank command checks nothing: drop it, so a map
                # of blanks reaches the zero-commands failure instead of a pass.
                if CI_MODE and not str(c).strip():
                    continue
                ident = _identity(c, r_env)
                if ident not in cmds: cmds.append(ident)
                if ident not in rule_cmds[ri]: rule_cmds[ri].append(ident)
                note_cost(ident, r if r.get("seconds") is not None else {"seconds": rule_secs.get(ri)})
    if not hit and _kinds.get(f) != "artifact": unmatched.append(f)
for ri in rule_order:
    if ri not in stop_excluded and ri not in rule_secs:
        truly_unknown[ri] = True
# A matched rule that states no cost makes every command it names
# unconditional -- including commands a priced rule also names. A
# reach-excluded rule contributes no commands at all (its `rule_cmds[ri]`
# stayed empty above), so it cannot make anything else mandatory.
for ri in rule_order:
    if ri not in rule_secs:
        mandatory.update(rule_cmds[ri])
# `default`/`always` commands go through the SAME reach classification as
# a rule's `run` - Codex round 4 BLOCK: they used to skip it entirely, so a
# command a matching RULE had just been excluded from Stop for could still
# reach Stop unattended through the fallback (default/always have no
# `reach` field of their own to declare, so every command here is treated
# as an undeclared rule would be). fallback_notices holds the reasons;
# `notices` itself is not defined yet at this point in the file.
fallback_notices = []
for c in cfg.get("always",[]) or []:
    if CI_MODE and not str(c).strip():
        continue
    _cls = _classify_run_reach([c]) if REACH_FILTER else None
    if _cls is not None:
        fallback_notices.append("`always` command %r %s" % (c, _cls[1]))
        continue
    if c not in cmds: cmds.append(c)
    mandatory.add(c)
if not cmds:
    _default_kept = []
    for c in cfg.get("default",[]) or []:
        if CI_MODE and not str(c).strip():
            continue
        _cls = _classify_run_reach([c]) if REACH_FILTER else None
        if _cls is not None:
            fallback_notices.append("`default` command %r %s" % (c, _cls[1]))
            continue
        _default_kept.append(c)
    cmds = _default_kept
    mandatory.update(cmds)

# --- the Stop budget ------------------------------------------------------
#
# A Stop gate that takes two minutes is a Stop gate people turn off, and
# .crew/verify.json carried its costs as PROSE in each `why` ("8s", "29s",
# "245s") which nothing could read. `seconds` is that number in a field.
#
# UNKNOWN COST IS NOT FREE. A rule with no `seconds` RUNS -- it is never
# deferred on the strength of a number nobody wrote down -- and the output
# says its cost is unstated. It is also left OUT of the budget arithmetic,
# because adding a guess would make the total a fiction; the summary says so
# rather than printing a number it cannot stand behind. Same rule this repo
# applies everywhere else: an unknown that cannot be measured stays an unknown
# and is labelled, instead of collapsing into a safe-looking value.
notices = []
deferred = []
chronic_rules = []
acute_rules = []

# Reach exclusions are decided at match time and do not depend on the
# budget arithmetic below - report them unconditionally.
# L-0733: on Stop, a rule deferred only because it declares no `reach` is
# not named on every turn. verify_record.reach_notice prints the full notice
# (the count, /crew:verify --stamp-reach, each rule's reason) once per map
# content, and the record's one summary line carries every Stop after that.
# --ci keeps a line per rule: a CI log is read once, not every turn.
_UNDECLARED_KINDS = ("reach_undeclared", "reach_wrapper", "reach_syntax")
_undeclared_now = []
for _ri in rule_order:
    if _ri in stop_excluded:
        _kind, _reason = stop_excluded[_ri]
        if STOP_MODE and _kind in _UNDECLARED_KINDS:
            _undeclared_now.append((_ri, _reason))
            continue
        notices.append("verify-gate: rules[%d] %s" % (_ri, _reason))
if _undeclared_now:
    try:
        notices.extend(_vr.reach_notice(os.getcwd(), _undeclared_now))
    except Exception:  # pylint: disable=broad-except
        # No scanner module, or it failed: one line naming the fix, never
        # silence (the deferral above still stands either way).
        notices.append("verify-gate: %d rule(s) declare no `reach` and were NOT run on Stop (%s) - "
                       "declare reach with /crew:verify --stamp-reach"
                       % (len(_undeclared_now), ", ".join("rules[%d]" % r for r, _ in _undeclared_now)))
for _fn in fallback_notices:
    notices.append("verify-gate: %s" % _fn)
# --ci: one line that counts what the per-rule notices above name, so a PR
# job's log says in one place that the green it reports is short of these.
# An exclusion does not fail the run - the rule is not broken, it is aimed
# at something a CI runner cannot reach - but it must not read as covered.
if CI_MODE and (stop_excluded or fallback_notices):
    notices.append("verify-gate --ci: %d rule(s) and %d `always`/`default` command(s) "
                   "excluded for reach and NOT run here - they run only under --all, "
                   "where they can reach their target" % (len(stop_excluded), len(fallback_notices)))
for _ri in sorted(measured_used):
    notices.append("verify-gate: rules[%d] priced from a cached measurement (%ss, measured not declared) - "
                    "add `seconds` to verify.json to make this permanent" % (_ri, int(rule_secs[_ri])))
for _ri in sorted(measured_below):
    notices.append("verify-gate: rules[%d] priced at %ss, measured on this machine, below its declared %ss"
                   % (_ri, int(rule_secs[_ri]), measured_below[_ri]))
for _ri in sorted(measured_above):
    notices.append("verify-gate: rules[%d] priced at %ss, measured on this machine, above its declared %ss "
                   "- run /crew:verify --all to re-measure"
                   % (_ri, int(rule_secs[_ri]), measured_above[_ri]))

# --- the tree-pass cache (verify_record.passes_load) ------------------------
# A command that passed on this exact tree (tree_snapshot(stable=True): HEAD,
# every ref, the deciders, and every tracked and untracked path's bytes, type
# and mode; bash took it and passes it as argv[4]) is credited by the run loop
# instead of re-run. A RULE every one of whose commands is credited costs
# nothing here, so it cannot spend the budget or be deferred: an acutely
# deferred Stop on an unchanged tree runs what it has not run yet, instead of
# the same cheap rules again. ONLY at Stop: --all means "run everything", the
# promise test_all_never_skips holds it to. Any failure here means an empty
# cache, and every command runs.
tree_snap = sys.argv[4] if len(sys.argv) > 4 else ""
tree_cached = set()
if STOP_MODE and tree_snap and _vr is not None and hasattr(_vr, "passes_load"):
    try:
        tree_cached = _vr.passes_load(".", tree_snap)
    except Exception:  # pylint: disable=broad-except
        tree_cached = set()
for _ri in rule_order:
    if (_ri in rule_secs and rule_cmds.get(_ri)
            and all(c in tree_cached for c in rule_cmds[_ri])):
        rule_secs[_ri] = 0
if tree_cached:
    _n = sum(1 for c in cmds if c in tree_cached)
    if _n:
        notices.append("verify-gate: %d command(s) passed on this exact tree in an earlier run "
                       "and are credited, not re-run (CREW_VERIFY_FRESH=1 runs them anyway)" % _n)

# Which rule SCHEDULES each command (crew 1.2.117, record 9): the run loop's
# deadline guard decides rule by rule, so a command must know the rule it
# runs as part of. Filled by the budget below; a command it did not place
# falls back to the first matched rule naming it, after the budget.
_owner = {}
if budget is not None:
    unknown = [c for c in cmds if c not in cost]
    # MANDATORY-NESS IS A PROPERTY OF THE RULE, NOT OF A COMMAND ON ITS OWN,
    # and everything below follows from that.
    #
    # 0.19.94 hoisted each mandatory COMMAND to the front of the list and
    # charged it there. Both halves of that were wrong:
    #
    #   ORDER. A rule that declares `run: ["prepare", "check"]` has stated a
    #   dependency, and hoisting `check` ran it FIRST -- measured, in both
    #   flavours. The check then fails for a reason that is not the user's:
    #   they see their check red and go debugging their own code while the
    #   gate is what reordered it. A check that reports the wrong cause is
    #   worse than no check. A command's position inside its rule is part of
    #   the rule's meaning; being mandatory changes whether it can be
    #   DEFERRED, never where it RUNS.
    #
    #   CHARGE. The hoisted command was charged its rule's cost, and then the
    #   rule was charged again for the rest of its commands. Measured: a 40s
    #   rule running [A, B] with A in `always`, under the 60s default, ran A
    #   and DEFERRED B -- 40 + 40 against a rule that costs 40 once. That is
    #   the per-command double-charge 0.19.92 removed, reintroduced from the
    #   other end. Each command is charged exactly once however many sources
    #   name it, because each RULE is charged exactly once.
    #
    # So the obligation is lifted from the command to the rule that carries
    # it: a rule is mandatory when it states no cost, or when ANY command it
    # names is unconditional. Whole-rule is forced by the two invariants
    # together -- a rule runs whole or defers whole (0.19.92), and a command
    # keeps its place inside it, so `check` cannot run without the `prepare`
    # that precedes it.
    def rule_is_mandatory(ri):
        return (ri not in rule_secs
                or any(c in mandatory for c in rule_cmds[ri]))

    priced = [ri for ri in rule_order if ri in rule_secs]
    # Mandatory rules first, in first-match order -- they are not competing
    # for the budget, so sorting them by cost would only shuffle the order
    # the map was written in. Then the deferrable ones, ascending cost with
    # first-match order breaking ties: cheapest-first fits the most RULES in,
    # and a stable sort keeps the run order reproducible across two turns.
    must = [ri for ri in priced if rule_is_mandatory(ri)]
    may = sorted((ri for ri in priced if not rule_is_mandatory(ri)),
                 key=lambda ri: (rule_secs[ri], rule_order.index(ri)))
    spent, keep, overrun = 0, [], []
    for ri in must + may:
        # Only the commands this rule would ADD. A rule every one of whose
        # commands an earlier rule already scheduled asks for no new work, so
        # it is charged nothing rather than billed for a second run of the
        # same commands. This is also what keeps each command to one charge.
        fresh = [c for c in rule_cmds[ri] if c in cost and c not in keep]
        if not fresh:
            continue
        if ri in must:
            # Charged, so the arithmetic tells the truth about the turn and
            # the remaining budget shrinks by what the mandatory work costs.
            # The cost simply cannot buy a deferral.
            if spent + rule_secs[ri] > budget:
                overrun.extend(fresh)
            keep.extend(fresh)
            spent += rule_secs[ri]
        elif spent + rule_secs[ri] <= budget:
            # WHOLE, in the rule's own `run` order. Half a rule is not a
            # cheaper rule; it is a rule nobody can say ran.
            keep.extend(fresh)
            spent += rule_secs[ri]
        else:
            for c in fresh:
                if c not in deferred: deferred.append(c)
            # CHRONIC: this one rule alone costs more than the whole Stop
            # budget, so no reordering ever lets it fit - the OLD behaviour
            # (block the sha marker forever) turned a single expensive rule
            # into every rule re-running every turn, because the marker
            # never advanced and CHANGED kept accumulating from the same old
            # base. It must not silently block the baseline; it must also
            # never silently read as verified - see verify_record.py, which
            # persists it until it actually runs clean under --all.
            # ACUTE: it would fit alone; the budget was just spent by other
            # rules this turn. This still blocks the baseline, same as
            # before this feature existed - a fluke of ordering is not the
            # same claim as "this can never fit".
            if ri not in chronic_rules and ri not in acute_rules:
                (chronic_rules if rule_secs[ri] > budget else acute_rules).append(ri)
    # A command can be deferred by one rule and kept by a later, cheaper one
    # -- keeping wins, because the command does run.
    deferred = [c for c in deferred if c not in keep]
    # Record 9's owners: the first rule, in the order the budget visited them,
    # whose every priced command was kept - the rule that scheduled it.
    for ri in must + may:
        _priced = [c for c in rule_cmds[ri] if c in cost]
        if _priced and all(c in keep for c in _priced):
            for c in _priced:
                _owner.setdefault(c, ri)
    # Unknown-cost commands run FIRST, so a map with no `seconds` anywhere
    # behaves exactly as it did before this feature existed.
    cmds = unknown + keep
    for c in unknown:
        notices.append("verify-gate: " + _identity_text(c) + " has no `seconds` in verify.json - cost UNSTATED, ran anyway")
    for c in overrun:
        notices.append("verify-gate: " + _identity_text(c) + " belongs to an unconditional rule (`always`, or no `seconds`) - it RAN past the budget; the cost is charged but cannot defer it")
    for c in deferred:
        notices.append("deferred to /crew:verify: " + _identity_text(c) + " (" + str(int(cost[c])) + "s)")
    for _ri in chronic_rules:
        notices.append("verify-gate: rules[%d] is permanently over budget (%ss > %ss stop budget) - "
                        "deferred to CI every Stop: NOT VERIFIED on this tree until the verify-gate CI check "
                        "(verify-gate.sh --all on the runner) passes it, and /crew:done refuses until that "
                        "receipt is VERIFIED or /crew:verify --all runs it clean here; the baseline still "
                        "advances past it." % (_ri, int(rule_secs[_ri]), int(budget)))
    if deferred:
        notices.append(
            "verify-gate: stop budget " + str(int(budget)) + "s; ran " + str(int(spent))
            + "s of stated cost"
            + (" plus " + str(len(unknown)) + " of unstated cost" if unknown else "")
            + ", deferred " + str(len(deferred))
            + ". The deferred ones were NOT checked - run /crew:verify.")
# --- declared coverage (L-0572), --all only --------------------------------
# A rule declaring `"coveredBy": "<id>"` may be credited instead of re-run
# when the rule carrying that `id` ran and passed earlier in this same run.
# verify_record.cover_plan decides only WHICH commands may be credited and
# moves them to the end; the run loop below decides whether each IS, from
# the superset's exit codes. Stop mode never reaches this: its budget order
# is its own contract, and the full-suite superset is chronic there anyway.
# No verify_record, or any failure here, means no plan and every rule runs.
cover_guards = [None] * len(cmds)
if budget is None and _vr is not None and hasattr(_vr, "cover_plan"):
    try:
        _ccmds, _cguards, _cnotes = _vr.cover_plan(
            cfg.get("rules", []) or [], rule_order, rule_cmds, cmds,
            [c for c in (cfg.get("always", []) or []) if isinstance(c, str)])
        cmds, cover_guards = _ccmds, _cguards
        notices.extend(_cnotes)
    except Exception as _cexc:  # pylint: disable=broad-except
        notices.append("verify-gate: declared coverage NOT applied (%s: %s) - every rule runs"
                       % (type(_cexc).__name__, _cexc))
# Record 7, aligned one-to-one with record 1: `<superset rule indices>;<positions>`
# for a command that may be credited, empty for every other.
cover_record = "\x1e".join(
    "" if not g else ",".join(str(r) for r in g["rules"]) + ";" + ",".join(str(p) for p in g["pos"])
    for g in cover_guards)
# Two records down one channel. The RECORD separator is \x1d (ASCII group
# separator) and the FIELD separator inside each record is \x1e; neither can
# appear in a command, because reject_unrepresentable above refused the map
# outright if one did. It used to be a bare newline, which a command
# containing one silently moved.
# Record 4 is now the ACUTE-deferred RULE count (budget contention this
# turn) rather than the deferred COMMAND count. A CHRONIC (permanently over
# budget) or reach-excluded rule is deliberately NOT counted here - see
# verify_record.py for why the baseline may advance past one of those while
# it still stays reported, forever, instead of collapsing into "verified".
acute_count = len(acute_rules)
# Record 5: the largest STATED cost among the commands actually selected.
# The lock uses it to size how long this run may legitimately go quiet
# for; 0 means nothing selected declared a cost. See lock_window below.
max_cost = max([cost[c] for c in cmds if c in cost] or [0])
# Record 6: JSON, everything the caller needs to persist per-rule status
# (via verify_record.py), pin env per rule, and cache a fresh measurement
# for a rule that ran with no declared or cached cost. Kept separate from
# records 1-5, which predate this feature, rather than folded into them.
matched_rules = []
for _ri in rule_order:
    if _ri in stop_excluded:
        _kind, _reason = stop_excluded[_ri]
    elif _ri in chronic_rules:
        _kind = "chronic"
        _reason = ("permanently over budget (%ss > %ss) - deferred to CI (the verify-gate check); "
                   "/crew:done needs its VERIFIED receipt, or run /crew:verify --all"
                   % (int(rule_secs.get(_ri, 0)), int(budget) if budget is not None else 0))
    else:
        _kind, _reason = "normal", ""
    # rule_cmds[_ri] stays empty for a reach-excluded rule (it never runs),
    # so fall back to the rule's own `run` list straight from the map for
    # the label text. Either way, strip a possible \x1c+env suffix - the
    # label is for a human, not a lookup key.
    _first_cmd = _identity_text((rule_cmds.get(_ri) or (cfg["rules"][_ri].get("run") or [""]))[0])
    matched_rules.append({
        "key": _rule_keys.get(_ri, str(_ri)),
        "ri": _ri,
        "label": "rules[%d]: %s" % (_ri, _first_cmd[:80]),
        "kind": _kind,
        "reason": _reason,
        # IDENTITIES (text+env), not bare text - see _identity above. Kept
        # exactly as `cmds` carries them so cmd_log (built from the same
        # identities in the run loop) matches these one-to-one; a rule
        # sharing its command TEXT but not its ENV with another rule must
        # not be classified from the other rule's outcome.
        "cmds": rule_cmds.get(_ri, []),
        "unknown": bool(truly_unknown.get(_ri)),
    })
_extras = {"matched_rules": matched_rules, "budget": budget, "verify_sha": _verify_sha}
# Quiet Stop (L-0796): reach-excluded `always`/`default` commands are
# NOT VERIFIED items too, and the repeat check hashes the IDENTITIES of what
# was not run (rule keys by kind, fallback commands, deferred and reach
# notice lines), not just their counts.
import hashlib as _nvh
_extras["fallback_excluded"] = len(fallback_notices)
_nv_ids = (sorted(m["key"] + "|" + m["kind"] for m in matched_rules if m["kind"] != "normal")
           + sorted(fallback_notices)
           + sorted(n for n in notices if n.startswith("deferred to /crew:verify: ")
                    or " is permanently over budget" in n or " declared reach: " in n
                    or " requires a clean working tree" in n))
_extras["nv_digest"] = _nvh.sha256("\n".join(_nv_ids).encode("utf-8", "replace")).hexdigest()
# --ci only: how many rules and fallback commands the reach filter took out
# (the pass line says whether any did), and, when nothing is left to run,
# why - the caller exits 2 on an empty command list and names this reason.
if CI_MODE:
    _n_excl = sum(1 for _ri in rule_order if _ri in stop_excluded)
    _extras["ci_excluded"] = _n_excl + len(fallback_notices)
    if cmds:
        _extras["ci_nothing"] = ""
    elif rule_order and _n_excl == len(rule_order):
        _extras["ci_nothing"] = "%d rule(s) matched, all excluded for reach" % _n_excl
    elif rule_order:
        _extras["ci_nothing"] = ("%d rule(s) matched (%d excluded for reach) and none named a command"
                                 % (len(rule_order), _n_excl))
    else:
        _extras["ci_nothing"] = "no rule matched any tracked file, and `always`/`default` added nothing"
    if not cmds and fallback_notices:
        _extras["ci_nothing"] += " (%d `always`/`default` command(s) excluded for reach)" % len(fallback_notices)
extras = json.dumps(_extras)
# Record 9 (crew 1.2.117), aligned with record 1: `<rule index>:<price>` for
# each command - the rule it runs as part of, and that rule's price in whole
# seconds as the budget charged it. Either half is empty when unknown (an
# `always`/`default` command has no rule; a rule with no `seconds` and no
# cached measurement has no price), and the run loop treats empty as unknown,
# never as zero.
import math as _m9
def _owner_spec(c):
    ri = _owner.get(c)
    if ri is None:
        ri = next((r for r in rule_order if c in rule_cmds.get(r, [])), None)
    if ri is None:
        return ":"
    price = rule_secs.get(ri)
    return "%d:%s" % (ri, "" if price is None else str(int(_m9.ceil(price))))
owner_record = "\x1e".join(_owner_spec(c) for c in cmds)
sys.stdout.write("\x1e".join(cmds) + "\x1d" + "\x1e".join(unmatched) + "\x1d" + "\x1e".join(notices)
                 + "\x1d" + str(acute_count)
                 + "\x1d" + str(int(max_cost))
                 + "\x1d" + extras
                 + "\x1d" + cover_record
                 + "\x1d" + "\x1e".join("1" if c in tree_cached else "" for c in cmds)
                 + "\x1d" + owner_record + "\n")
PY
)
# CAPTURE FIRST, STRIP SECOND - not piped directly through `tr -d '\r'` on
# the invocation line. A pipe's `$?` is the LAST command in it (tr, which
# always exits 0), so a `| tr -d '\r'` here would have thrown away
# PY_STATUS entirely: sys.exit(3)/sys.exit(4) (a corrupt or unrepresentable
# verify.json) silently read as 0, and every case below that exists to
# catch those two stopped firing. Measured: it broke four rule-framing
# tests outright, all expecting exit 2 and getting 0.
PY_STATUS=$?
MATCHED=$(printf '%s' "$MATCHED" | tr -d '\r')
rm -f "$CHANGED_FILE"
# Exit 3 is the ONLY status meaning "verify.json is bad" - it is raised by the
# explicit json.load guard above. Any other non-zero status means the matcher
# could not RUN at all, and reporting that as a parse error sends the reader
# off to debug a healthy file. Both still fail CLOSED - the severity was never
# the bug, the diagnosis was.
if [ "$PY_STATUS" -eq 3 ]; then
  echo "VERIFY GATE: .crew/verify.json could not be parsed. Verification did NOT run. Work is not complete." >&2
  exit 2
elif [ "$PY_STATUS" -eq 4 ]; then
  # Exit 4 is the OTHER kind of bad map: it parsed as JSON, and one of its
  # commands cannot be represented as a single command. The PARSE_ERROR line
  # above names the entry. A separate status from 3 because the two send the
  # reader to different places - a JSON error is a typo anywhere in the file,
  # this is one named entry that has to be rewritten.
  echo "VERIFY GATE: .crew/verify.json names a command crew cannot represent (see the PARSE_ERROR above for which one and why). Verification did NOT run. Work is not complete." >&2
  exit 2
elif [ "$PY_STATUS" -ne 0 ]; then
  echo "VERIFY GATE: could not RUN the matcher - python exited $PY_STATUS before parsing. .crew/verify.json was NOT shown to be invalid; do not go looking for corruption there. Verification did NOT run. Work is not complete." >&2
  exit 2
elif [ -z "$MATCHED" ]; then
  # PY_STATUS is 0 here (every nonzero case above already exited), yet the
  # matcher wrote NOTHING - not even the empty-but-structured six-field
  # record it always emits (`"\x1e".join(cmds) + "\x1d" + ...`) when
  # genuinely nothing matched. That is the signature of an interpreter that
  # "succeeded" without actually running any python at all - a WindowsApps
  # App Execution Alias stub is the concrete case: it is a real, executable
  # file, so plain `command -v` (and even this script's OLD `crew_py`-based
  # $PY) happily resolved it, invoked it, and it exited 0 having printed
  # nothing and evaluated no code. Before this check, that meant PY_STATUS
  # stayed 0, $MATCHED stayed empty, every field derived from it (CMDS,
  # NOTICES, ...) was empty too, ZERO rules ever ran, and the gate reached
  # the "everything passed" branch by default - a python-less Windows host's
  # DEFAULT state, exiting 0 having verified nothing. `$PY` is now resolved
  # via crew_py_strict (below the top-level `.crew/verify.json` read),
  # which already refuses a WindowsApps stub outright - see its own header
  # in _common.sh - so this specific reproduction should not reach here at
  # all any more. Kept as a second, independent line of defence rather than
  # trusting crew_py_strict alone to never have a gap: "the matcher produced
  # nothing" is treated as UNKNOWN, and unknown must never collapse into the
  # safe-looking (exit 0, zero rules) value - see CLAUDE.md's own named
  # recurring defect. `.crew/verify.json` is already known to exist here
  # (the `[ ! -f .crew/verify.json ]` check above returned long before this
  # point), so its absence is not the explanation either.
  echo "VERIFY GATE: the matcher produced no output at all, even though it exited 0 and .crew/verify.json exists. This is the signature of a broken interpreter (for example a WindowsApps stub) succeeding without actually running any python code. Work is not complete. Install python (3.10+) on this machine, or set \"verifyGate\": false in .crew/config.json to stand this gate down deliberately (honoured at the top of this file)." >&2
  exit 2
fi
# The second trust check (L-0888, TOCTOU): the matcher read verify.json some
# time after the first check. If the bytes moved in between, they are no
# longer the bytes that were approved: run nothing.
if [ "$CI_MODE" -eq 0 ]; then
  _trust_rc=0
  VERIFY_SHA=$(printf '%s' "$(printf '%s\n' "$MATCHED" | tr '\035' '\n' | sed -n 6p)" | sed -n 's/.*"verify_sha": "\([0-9a-f]*\)".*/\1/p' | head -1)
  if [ -n "$VERIFY_SHA" ]; then
    gate_trust_check "$GATE_SCRIPT_DIR" --expect-verify-sha "$VERIFY_SHA" || _trust_rc=$?
  else
    GATE_TRUST_RC="no parsed-bytes hash"; _trust_rc=14
  fi
  [ "$GATE_TRUST_BROKEN" -eq 0 ] || _trust_rc=14
  case "$_trust_rc" in
    0) ;;
    14) gate_trust_broken; exit 2 ;;
    *) exit 0 ;;
  esac
fi
# \035 is the record separator the matcher wrote between its records (commands,
# unmapped, notices, count, cost, extras, cover and tree-cache; read below), and
# \036 the field separator inside each. `sed -n 1p` used to take the first
# NEWLINE-delimited line, which is what a command containing a newline moved.
CMDS=$(printf '%s\n' "$MATCHED" | tr '\035' '\n' | sed -n 1p | tr '\036' '\n')
UNMAPPED=$(printf '%s\n' "$MATCHED" | tr '\035' '\n' | sed -n 2p | tr '\036' '\n')
# Record 3: the budget's own account of itself -- which commands were
# deferred and what they cost, and which ran with no stated cost at all.
# Printed BEFORE the run, so a turn that is killed part-way still says what
# it was never going to check.
NOTICES=$(printf '%s\n' "$MATCHED" | tr '\035' '\n' | sed -n 3p | tr '\036' '\n')
# The deferred COUNT, kept apart from the notice text on purpose -- see the
# matcher. This is what decides whether this run may be recorded as verified.
# Defaults to 1 ("assume something was deferred") if the record is missing or
# not a number, so a matcher that cannot say leaves the baseline where it is.
# An unknown must never resolve to the permissive answer here.
DEFERRED_COUNT=$(printf '%s\n' "$MATCHED" | tr '\035' '\n' | sed -n 4p | tr '\036' '\n')
case "$DEFERRED_COUNT" in
  ""|*[!0-9]*) DEFERRED_COUNT=1 ;;
esac
# Record 5: the largest stated cost among the selected commands. Sizes the
# lock deadline (lock_window). Missing or unreadable means 0, which leaves
# the window at LOCK_TTL -- the behaviour before the deadline existed.
MAX_COST=$(printf '%s\n' "$MATCHED" | tr '\035' '\n' | sed -n 5p | tr '\036' '\n')
case "$MAX_COST" in
  ""|*[!0-9]*) MAX_COST=0 ;;
esac
# Record 6: JSON, everything verify_record.py needs after the run loop to
# persist per-rule status and update the measured-timings cache. A single
# line (json.dumps with no indent), so sed -n 6p on the \x1d split is safe.
EXTRAS=$(printf '%s\n' "$MATCHED" | tr '\035' '\n' | sed -n 6p)
# Record 7 (L-0572): one guard per line, aligned with $CMDS, empty for a
# command that is never credited. Missing or short means "no guard", which
# runs the command - the safe direction. Read into an indexed array (bash
# 3.2 has no mapfile) so the run loop can look a guard up by position.
COVER_AT=()
while IFS= read -r COVER_LINE; do
  COVER_AT+=("$COVER_LINE")
done <<< "$(printf '%s\n' "$MATCHED" | tr '\035' '\n' | sed -n 7p | tr '\036' '\n')"
# Record 8: which positions passed on TREE_PRE in an earlier run. Missing or
# short means "not cached", which runs the command - the safe direction.
TREE_AT=()
while IFS= read -r TREE_LINE; do
  TREE_AT+=("$TREE_LINE")
done <<< "$(printf '%s\n' "$MATCHED" | tr '\035' '\n' | sed -n 8p | tr '\036' '\n')"
# Record 9 (crew 1.2.117): `<rule index>:<price>` per position, for the
# deadline guard in the run loop. Missing or short means "rule and price
# unknown" - the guard then runs the command only while time is left.
OWN_AT=()
while IFS= read -r OWN_LINE; do
  OWN_AT+=("$OWN_LINE")
done <<< "$(printf '%s\n' "$MATCHED" | tr '\035' '\n' | sed -n 9p | tr '\036' '\n')"
if [ -n "$NOTICES" ]; then
  while IFS= read -r NOTICE_LINE; do
    if gate_notice_is_info "$NOTICE_LINE"; then
      gate_detail "$NOTICE_LINE"
    else
      printf '%s\n' "$NOTICE_LINE" >&2
    fi
  done <<< "$NOTICES"
fi

# --ci: zero commands to run is not a pass. Every matched rule excluded for
# reach, or no rule matching anything with `always`/`default` adding nothing,
# leaves a job that would report green having checked nothing. CI_EXCLUDED_N
# feeds the pass line at the bottom; unreadable means UNKNOWN (-1), which
# that line treats as "some may not have run", never as "none were excluded".
CI_EXCLUDED_N=-1
CI_NOTHING=""
if [ "$CI_MODE" -eq 1 ]; then
  CI_FIELDS=$(printf '%s' "$EXTRAS" | "$PY" -X utf8 -I -c '
import json, sys
try:
    d = json.loads(sys.stdin.read() or "{}")
    n = d.get("ci_excluded")
    print(n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else -1)
    print(str(d.get("ci_nothing") or ""))
except ValueError:
    print(-1)
' 2>/dev/null | tr -d '\r')
  CI_EXCLUDED_N=$(printf '%s\n' "$CI_FIELDS" | sed -n 1p)
  case "$CI_EXCLUDED_N" in ''|*[!0-9]*) CI_EXCLUDED_N=-1 ;; esac
  CI_NOTHING=$(printf '%s\n' "$CI_FIELDS" | sed -n 2p)
  if ! printf '%s\n' "$CMDS" | grep -q .; then
    echo "verify-gate --ci: zero commands to run - ${CI_NOTHING:-the matcher selected none} - nothing was checked" >&2
    exit 2
  fi
fi

# A rule's `run` string is bash-flavoured and most of .crew/verify.json's
# rules hardcode `python3` - but CLAUDE.md's own landmine holds here too:
# Git Bash ships with no python3 at all, so a rule that is otherwise
# perfectly satisfiable (this machine DOES have a working python, just as
# `python` or `py`) fails with "command not found", a false failure that has
# nothing to do with what the rule actually checks.
#
# Review round 1 correction: the FIRST version of this fix shimmed python3
# AND python AND py, unconditionally. That broke `py -3 -c ...` rules on a
# machine where `py` already worked: Windows' `py` launcher accepts a
# `-3`/`-2` version-select flag, and the naive `exec "$REAL" "$@"` wrapper
# forwarded `-3` straight into a plain CPython binary, which does not
# understand it ("Unknown option: -3"). Shimming a name that ALREADY
# resolves to a real, working interpreter can only break something that
# already worked - so this shims ONLY `python3`, and ONLY when `python3`
# itself does not already resolve. `python` and `py` are never touched.
#
# Built from crew_py_strict, NOT the plain crew_py $PY already resolved
# above - crew_py_strict is the PROVED resolver (it actually RUNS the
# candidate and checks `sys.executable`, rejecting a WindowsApps stub that
# `command -v` alone cannot tell from a real interpreter; see its header in
# _common.sh), so the shim wraps a genuinely working, absolute path rather
# than whatever `command -v` merely found on PATH.
#
# NOT rewriting every rule's `run` array to reference a $CREW_PY variable
# instead - .crew/verify.json is read by more than this gate (see
# verification-harness.md's "What .crew/verify.json actually maps" and any
# /crew:verify tooling that reads `run` directly), and a command string is
# only portable to those OTHER readers if it still says `python3`, not a
# variable this gate alone exports. The shim is invisible to anything that
# does not go through this loop's PATH, and every rule command keeps
# reading exactly as written.
if ! command -v python3 >/dev/null 2>&1; then
  # crew_py_strict (in _common.sh) now OWNS the native-Windows-path
  # normalisation - cygpath -u when present, or (its own absence) lower-
  # casing the drive letter, dropping the `:`, and prepending a leading
  # `/` by hand, so EITHER way the result is the SAME absolute `/c/...`
  # shape, never a bare relative `C:/...` backslash->forward-slash swap
  # (that shape depends on the resolver's own cwd under `-x`, which the
  # absolute form does not - see crew_py_strict's own comment on this
  # exact point) - AND proves the result with `-x` before ever returning
  # it - see that function's own header comment. This file used to repeat
  # that exact conversion on crew_py_strict's OUTPUT, from when the two
  # were fixed independently in different review lanes; once crew_py_strict
  # started normalising internally, the copy here became DEAD CODE (never
  # reached - crew_py_strict either returns an already-POSIX, already-`-x`-
  # proved path, or nothing at all) and a second place the exact same bug
  # could silently regress back into. Removed rather than left "harmless" -
  # trust the one function that owns this, not a second copy of its logic.
  SHIM_PY=$(crew_py_strict) || SHIM_PY=""
  if [ -n "$SHIM_PY" ]; then
    SHIM_DIR=$(mktemp -d 2>/dev/null) || SHIM_DIR=""
    if [ -n "$SHIM_DIR" ]; then
      # Single-quoted in the WRITTEN shim's own exec line, so it cannot be
      # tricked into expanding a `$` or backtick if the resolved path ever
      # contained one - any embedded single quote in $SHIM_PY is itself
      # escaped the standard POSIX way (close quote, backslash-escaped
      # quote, reopen quote) before being placed inside that pair.
      SHIM_PY_ESCAPED=$(printf '%s' "$SHIM_PY" | sed "s/'/'\\\\''/g")
      if printf '#!/bin/sh\nexec '\''%s'\'' "$@"\n' "$SHIM_PY_ESCAPED" > "$SHIM_DIR/python3" 2>/dev/null \
         && chmod +x "$SHIM_DIR/python3" 2>/dev/null; then
        PATH="$SHIM_DIR:$PATH"
        export PATH
        # Cleaned up on EVERY exit path (EXIT INT TERM HUP), via the shared
        # cleanup registry above rather than a `trap -p`-spliced string -
        # see that registry's own comment for why: this is the SECOND
        # stage registered into it (the lock's release is the first), and
        # a naive splice-based chain breaks on exactly a stage this deep.
        # Registering a function has no such depth limit at all.
        _crew_gate_cleanup_shim() { rm -rf "$SHIM_DIR" 2>/dev/null; }
        _crew_gate_register_cleanup _crew_gate_cleanup_shim
      else
        rm -rf "$SHIM_DIR" 2>/dev/null
        echo "verify-gate: could not build the python3 shim (temp dir not writable) - a rule hardcoding python3 may fail where python3 itself is absent" >&2
      fi
    else
      echo "verify-gate: could not build the python3 shim (no writable temp dir) - a rule hardcoding python3 may fail where python3 itself is absent" >&2
    fi
  else
    echo "verify-gate: no python3, python or py resolves to a PROVED working interpreter - a rule hardcoding python3 will fail with 'command not found'" >&2
  fi
fi
# $PY itself being empty (no python resolvable AT ALL via plain crew_py) is
# not handled here - the script already exited loudly ABOVE (`VERIFY GATE:
# no python ... exit 2`, at the top of this file) long before any rule
# could run, because reading the map at all requires it. See that comment
# for the PM ruling and why exit 2 - not 0 - is correct there.

FAILED=0
TOTAL_ELAPSED=0
# ANY_SKIPPED tracks whether ANY command this turn came back rc=77. A SKIP
# is neither a pass nor a fail, but it is also not a CHECK - recording the
# tree as verified (marker + fingerprint) over a rule that was SKIPPED, not
# run, would let the SAME skip silently keep skipping forever: the next Stop
# would hit the fingerprint match and never even attempt the command again,
# on the strength of a run that never actually checked it.
ANY_SKIPPED=0
# How many, not only whether: --ci names the count when it fails the run on
# them (a skip is not a pass in CI). Nothing else reads it.
SKIP_N=0
# T-0082: rules that could not be judged (killed, signalled, no completion
# record). Each one also sets FAILED; this count only feeds the summary line.
UNKNOWN_N=0
# The two per-rule temp files go on a signalled exit too: the cleanup
# registry runs on TERM/INT/HUP/EXIT, and a rule still in flight would
# otherwise leave both behind. (A rule left running by a signalled gate can
# still write its record afterwards - the descoped orphan limitation below.)
RULE_OUT_FILE=""
RULE_DONE_DIR=""
RULE_DONE_FILE=""
_crew_gate_rule_files_cleanup() {
  rm -f "${RULE_OUT_FILE:-}"
  [ -n "${RULE_DONE_DIR:-}" ] && rm -rf -- "$RULE_DONE_DIR"
}
_crew_gate_register_cleanup _crew_gate_rule_files_cleanup
# NDJSON accumulator: one line per command actually run this turn, with its
# outcome and elapsed time, fed to verify_record.py sync below. Built from
# python's own JSON encoding of $c rather than hand-quoted in bash, so a
# command carrying an unusual byte cannot corrupt the record the way a
# hand-built separator could.
CMD_LOG=""
# BEFORE the first rule, not only after it: the first rule is as able to
# exceed the TTL as any later one, and until this ran the lock carried no
# deadline at all.
lock_extend
# Per-rule process-group tracking and kill-on-signal (a third registry
# stage, `_crew_gate_cleanup_rule_pgid`, plus its pgid/sid ownership-proof
# helpers) was descoped from crew 1.0 after five consecutive review rounds
# each found the previous round's fix one case short - see CHANGELOG 1.0.21
# and TODO.md for the failure modes those rounds found (disk fill by an
# orphan writer, escape on gate kill, an unlocked registry, pid/pgid reuse
# in both p- and g-mode, a session-id proof that is not ownership, and a
# leader-exited group). CONFIG.md states the resulting limitation: this gate
# does not reap what a rule leaves running in the background: a rule must
# not background work.
# --- declared coverage, the run-time half (L-0572) -------------------------
# COVER_AT (record 7) names, per position, the commands of a declared
# superset that must ALL have exited 0 earlier in THIS run for the command
# at that position to be credited instead of run. Only "pass" satisfies a
# guard: fail, skip77 (77), a killed run (137/143 are just non-zero here),
# a covered or an absent status all mean the subset runs.
#
# The same run is not proof of the same TREE: a rule, an editor or another
# session can change files between the superset finishing and the credit.
# So a whole-tree snapshot (verify_record.tree_snapshot: HEAD, index and the
# bytes of every tracked and untracked path) is taken before the first
# command and again at the first credit; unequal, or unreadable either time,
# turns credit off for the rest of the run and every subset runs.
# The tree-pass cache, run-time half: a position the matcher marked is
# credited for TREE_PRE. Whether the tree is STILL TREE_PRE is settled once,
# after the loop: moved, and every such credit is withdrawn (TREE_MOVED).
TREE_N=0
TREE_MOVED=0
POS=-1
STATUS_AT=()
COVERED_N=0
COVER_STATE=""
COVER_SNAP0=""
if [ -n "$PY" ] && printf '%s\n' "${COVER_AT[@]}" | grep -q .; then
  COVER_SNAP0=$("$PY" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$FP_DIR/verify_record.py" tree-snapshot 2>/dev/null | tr -d '\r')
fi
cover_credit() {
  local positions p
  positions="${1#*;}"
  if [ -z "$positions" ] || [ "$positions" = "$1" ]; then return 1; fi
  IFS=, read -r -a GPOS <<< "$positions"
  [ "${#GPOS[@]}" -gt 0 ] || return 1
  for p in "${GPOS[@]}"; do
    case "$p" in ''|*[!0-9]*) return 1 ;; esac
    [ "$((10#$p))" -lt "$POS" ] || return 1
    [ "${STATUS_AT[$((10#$p))]:-}" = "pass" ] || return 1
  done
  if [ -z "$COVER_STATE" ]; then
    COVER_SNAP1=$("$PY" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$FP_DIR/verify_record.py" tree-snapshot 2>/dev/null | tr -d '\r')
    if [ -n "$COVER_SNAP0" ] && [ "$COVER_SNAP0" = "$COVER_SNAP1" ]; then
      COVER_STATE=ok
    else
      COVER_STATE=off
      echo "verify-gate: the working tree changed during this run, or its snapshot could not be read - declared coverage NOT applied, every remaining subset rule runs" >&2
    fi
  fi
  [ "$COVER_STATE" = ok ]
}
# --- the hook deadline (crew 1.2.117) ---------------------------------------
# The Stop budget picks rules by ESTIMATED cost, then each one ran to the end
# with no clock at all. When the estimates were wrong the hook killed the
# gate (taskkill /F: no trap, nothing recorded) - measured 2026-11-07, 862s
# against the 600s limit on a clean origin/main. So before each RULE starts,
# its price is held against the time left before the hook deadline, less
# DEADLINE_MARGIN for what follows the loop (the record sync, the markers,
# the log). A rule that would not fit is DEFERRED, by name, with the reason
# `deferred: would pass the hook deadline`; it counts as deferred, so the
# verified marker and fingerprint do not advance over it.
#
# The deadline is CREW_HOOK_DEADLINE (epoch MILLISECONDS), exported by the
# launcher (crew-hook.sh/.ps1, crew_hook.py). On Stop it sits at most
# EVENT_SLACK - DEADLINE_MARGIN (5s) past the row's own kill time, because
# verify-gate is Stop's largest row (test_verify_gate_deadline.py holds that).
# Stop only: --all and --ci are not run by the hook. Absent (a manual run)
# means no deadline to keep, so nothing is deferred for one. Present but not
# an epoch means the deadline CANNOT be told: said out loud, and nothing is
# deferred for it - the rules run as they did before this guard existed,
# which never reports anything as verified that did not run.
#
# A rule with no price runs while ANY time is left and is deferred once none
# is: its cost is unknown, and an unknown is neither zero nor infinity. If it
# then overruns and the hook kills the run, the in-flight record prices it
# for the next Stop (verify_record.py inflight-settle). A rule already part
# way through keeps running while time is left; with none left, the rest of
# it is deferred and the rule is NOT verified (the record keeps whatever it
# held, because some of its commands never ran).
DEADLINE_MARGIN=60
# TEST SEAM, read from the environment like CREW_VERIFY_LOCK_TTL: 0..60 is
# honoured, anything larger or not a plain decimal leaves 60, so a suite can
# drive a real kill at a real deadline in seconds instead of waiting out the
# margin. Stated plainly: unlike the TTL seam, a SMALLER value here is the
# riskier direction - the gate then cuts closer to the kill, and the worst
# case is the pre-1.2.117 behaviour (a killed run), which the in-flight record
# still prices for the next Stop. Nothing operator-facing names it; it exists
# for tests/test_verify_gate_deadline.py and must not be set elsewhere.
case "${CREW_VERIFY_DEADLINE_MARGIN:-}" in
  ''|*[!0-9]*|???*) ;;
  *) [ "$((10#$CREW_VERIFY_DEADLINE_MARGIN))" -le "$DEADLINE_MARGIN" ] \
       && DEADLINE_MARGIN=$((10#$CREW_VERIFY_DEADLINE_MARGIN)) ;;
esac
GATE_DEADLINE_S=""
DEADLINE_DEFER_N=0
DEADLINE_STARTED=" "
DEADLINE_DEFERRED=" "
if [ -z "$BUDGET_FLAG" ] && [ -n "${CREW_HOOK_DEADLINE:-}" ]; then
  case "$CREW_HOOK_DEADLINE" in
    *[!0-9]*|0*|??????????????????*)
      echo "verify-gate: CREW_HOOK_DEADLINE is not an epoch in milliseconds ('$(printf '%s' "$CREW_HOOK_DEADLINE" | head -c 40)') - the hook deadline cannot be told, so no rule is deferred for it this run" >&2 ;;
    *) GATE_DEADLINE_S=$(( 10#$CREW_HOOK_DEADLINE / 1000 )) ;;
  esac
fi
# 0 = run it, 1 = deferred (the line is printed here). $1 rule index or
# empty, $2 price in seconds or empty, $3 the command text.
deadline_defers() {
  [ -n "$GATE_DEADLINE_S" ] || return 1
  local _dd_ri="$1" _dd_price="$2" _dd_key _dd_left _dd_why
  _dd_key="r${_dd_ri:-pos$POS}"
  _dd_left=$(( GATE_DEADLINE_S - DEADLINE_MARGIN - $(date +%s) ))
  case "$DEADLINE_DEFERRED" in
    *" $_dd_key "*)
      echo "verify-gate: deferred: would pass the hook deadline - part of rules[${_dd_ri:-?}], deferred with it - NOT VERIFIED this turn: $3" >&2
      return 0 ;;
  esac
  case "$DEADLINE_STARTED" in
    *" $_dd_key "*)
      [ "$_dd_left" -gt 0 ] && return 1
      _dd_why="no time is left before the hook deadline (${DEADLINE_MARGIN}s margin) and rules[${_dd_ri:-?}] is part-run, so it is NOT verified" ;;
    *)
      if [ -n "$_dd_price" ] && [ "$_dd_price" -le "$_dd_left" ]; then
        DEADLINE_STARTED="$DEADLINE_STARTED$_dd_key "; return 1
      elif [ -z "$_dd_price" ] && [ "$_dd_left" -gt 0 ]; then
        gate_detail "verify-gate: rules[${_dd_ri:-?}] has no price; running it with ${_dd_left}s left before the hook deadline (${DEADLINE_MARGIN}s margin)"
        DEADLINE_STARTED="$DEADLINE_STARTED$_dd_key "; return 1
      fi
      if [ -n "$_dd_price" ]; then
        _dd_why="rules[${_dd_ri:-?}] is priced ${_dd_price}s and ${_dd_left}s are left before the hook deadline (${DEADLINE_MARGIN}s margin)"
      else
        _dd_why="rules[${_dd_ri:-?}] has no price and no time is left before the hook deadline (${DEADLINE_MARGIN}s margin)"
      fi ;;
  esac
  DEADLINE_DEFERRED="$DEADLINE_DEFERRED$_dd_key "
  DEADLINE_DEFER_N=$((DEADLINE_DEFER_N + 1))
  echo "verify-gate: deferred: would pass the hook deadline - $_dd_why - NOT VERIFIED this turn: $3" >&2
  return 0
}
# --- persistence after EACH rule (crew 1.2.117) -----------------------------
# The timings cache, the quiet log and the in-flight record used to be written
# only when the run ENDED, and a hook kill ends nothing: the next turn priced
# the same rules from the same stale numbers and was killed the same way.
# gate_progress runs before each command and once after the loop: it caches
# every rule that has run clean so far and names the command now starting
# (verify_record.py progress), and replaces .crew/.verify-gate.log with the
# run so far, headed as unfinished. Both writes go through a temp file and a
# rename, never a truncating open. A failure is said and changes nothing
# about this run's verdict.
PROGRESS_EXTRAS=""
if [ -n "$PY" ] && [ -n "$EXTRAS" ] && [ -f "$FP_DIR/verify_record.py" ]; then
  PROGRESS_EXTRAS=$(mktemp 2>/dev/null) || PROGRESS_EXTRAS=""
  if [ -n "$PROGRESS_EXTRAS" ]; then
    _crew_native_path_into PROGRESS_EXTRAS "$PROGRESS_EXTRAS"
    printf '%s\n' "$EXTRAS" > "$PROGRESS_EXTRAS" 2>/dev/null || PROGRESS_EXTRAS=""
    _crew_gate_progress_cleanup() { rm -f "${PROGRESS_EXTRAS:-}"; }
    _crew_gate_register_cleanup _crew_gate_progress_cleanup
  fi
fi
gate_progress() {
  local _gp_tmp
  if [ -n "$PROGRESS_EXTRAS" ]; then
    printf '%s\n' "$CMD_LOG" | "$PY" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$FP_DIR/verify_record.py" progress "$PROGRESS_EXTRAS" "$@" 2>&1 \
      | tr -d '\r' >&2
  fi
  if [ "${CREW_GATE_QUIET:-0}" -eq 1 ] && [ "$CREW_GATE_MAY_LOG" -eq 1 ] && [ -f "$CREW_GATE_BUF" ] \
     && [ -d .crew ] && [ ! -d .crew/.verify-gate.log ]; then
    _gp_tmp=$(mktemp ".crew/.verify-gate.log.tmpXXXXXX" 2>/dev/null) || return 0
    if { printf 'verify-gate: RUN NOT FINISHED when this was written (%s) - if no verdict line follows in a later write, the run was killed; the rules below it did not run\n' "$(date '+%Y-%m-%d %H:%M:%S')"
         LC_ALL=C sed "s/^$CREW_GATE_NONCE//" "$CREW_GATE_BUF"; } > "$_gp_tmp" 2>/dev/null \
       && mv -f "$_gp_tmp" .crew/.verify-gate.log 2>/dev/null; then
      :
    else
      rm -f "$_gp_tmp" 2>/dev/null
    fi
  fi
}
# A command that cannot be run as its rule states it is a FAILED rule, never one
# run some other way: $1 is why, $2 the command. It stays out of CMD_LOG, so the
# record sync reads its rule as not run.
gate_rule_unreadable() {
  echo "VERIFY FAILED: $2" >&2
  echo "verify-gate: COULD NOT TELL ($1, so it was not run): $2" >&2
  STATUS_AT[$POS]="unknown"
  FAILED=1
  UNKNOWN_N=$((UNKNOWN_N + 1))
}
while IFS= read -r IDENT; do
  # Incremented BEFORE any `continue`, so positions stay aligned with
  # record 7 even across a blank line.
  POS=$((POS + 1))
  [ -z "$IDENT" ] && continue
  # IDENT is a matcher IDENTITY: the literal command text, and - only when
  # its rule declared "env" - a \x1c-joined canonical env JSON. Split here, in
  # the shell: the matcher refuses a command holding \x1c, so the first one is
  # the join. This used to be a python step, and when it died the command came
  # back empty, and `eval ""` passes (CLDDEV-364).
  c="${IDENT%%$'\x1c'*}"
  ENV_JSON=""
  [ "$c" = "$IDENT" ] || ENV_JSON="${IDENT#*$'\x1c'}"
  if [ -z "$c" ]; then
    gate_rule_unreadable "its command is empty" "(rule command $((POS + 1)))"
    continue
  fi
  if [ -n "$TREE_PRE" ] && [ "${TREE_AT[$POS]:-}" = 1 ]; then
    gate_detail "verify-gate: PASSED on this exact tree in an earlier run - not re-run: $c"
    STATUS_AT[$POS]="covered"
    TREE_N=$((TREE_N + 1))
    # "tree" LAST, so the withdrawal after the loop can match it at end of line.
    LOG_LINE=$("$PY" -X utf8 -I -c 'import json,sys; print(json.dumps({"cmd": sys.argv[1], "status": "covered", "elapsed": 0, "tree": True}))' "$IDENT" 2>/dev/null | tr -d '\r')
    [ -n "$LOG_LINE" ] && CMD_LOG="$CMD_LOG
$LOG_LINE"
    continue
  fi
  GUARD="${COVER_AT[$POS]:-}"
  if [ -n "$GUARD" ] && cover_credit "$GUARD"; then
    gate_detail "verify-gate: COVERED by rules[${GUARD%%;*}] (passed this run): $c"
    STATUS_AT[$POS]="covered"
    COVERED_N=$((COVERED_N + 1))
    LOG_LINE=$("$PY" -X utf8 -I -c 'import json,sys; print(json.dumps({"cmd": sys.argv[1], "status": "covered", "elapsed": 0}))' "$IDENT" 2>/dev/null | tr -d '\r')
    [ -n "$LOG_LINE" ] && CMD_LOG="$CMD_LOG
$LOG_LINE"
    continue
  fi
  # --- the hook deadline (crew 1.2.117; see deadline_defers above) -----
  # A deferred command is left out of CMD_LOG, so the record sync reads its
  # rule as not run and leaves that rule's entry as it was.
  OWN_SPEC="${OWN_AT[$POS]:-}"
  OWN_RI=""
  OWN_PRICE=""
  case "$OWN_SPEC" in
    *:*) OWN_RI="${OWN_SPEC%%:*}"; OWN_PRICE="${OWN_SPEC#*:}" ;;
  esac
  case "$OWN_RI" in *[!0-9]*) OWN_RI="" ;; esac
  case "$OWN_PRICE" in *[!0-9]*|????????*) OWN_PRICE="" ;; esac
  if deadline_defers "$OWN_RI" "$OWN_PRICE" "$c"; then
    STATUS_AT[$POS]="deadline"
    continue
  fi
  # --- env pinning ---------------------------------------------------
  # Every PINNED_VARS name (verify_record.py: ENV, AWS_PROFILE, ... TF_VAR_environment) is
  # unset for every rule command UNLESS the owning rule declares "env" for
  # it, in which case exactly those declared values are exported instead.
  # A gate whose target is chosen by whatever the calling shell happened to
  # have set cannot be reasoned about - this is what stops an inherited
  # `ENV=prod` (or nothing at all, defaulting some downstream script at a
  # live host) from silently riding along into a check nobody pointed there.
  PIN_REPORT=""
  if [ -n "$PY" ] && [ -n "$ENV_JSON" ]; then
    # Written in one piece and ended with END, so a step that died or stopped
    # part way is told from one that finished.
    # `tr -d '\r'`: Windows python ends lines with CR LF, and `unset` of a
    # name with a CR on it leaves the real variable alone (measured).
    ENV_LINES=$(printf '%s' "$ENV_JSON" | "$PY" -X utf8 -I -c '
import json, sys
# Strict: UTF-8 mode would write half of a surrogate pair as one raw byte.
sys.stdout.reconfigure(errors="strict")
try:
    spec = json.loads(sys.stdin.read())
except ValueError:
    sys.exit(1)
out = []
for v in ("ENV", "AWS_PROFILE", "AWS_DEFAULT_REGION", "KUBECONFIG", "TF_WORKSPACE",
          "AWS_REGION", "AWS_DEFAULT_PROFILE", "AZURE_SUBSCRIPTION_ID",
          "ARM_SUBSCRIPTION_ID", "TF_VAR_environment"):
    val = spec.get(v)
    if isinstance(val, str):
        out.append("SET\x1f" + v + "\x1f" + val)
    else:
        out.append("UNSET\x1f" + v)
print("\n".join(out + ["END"]))
' 2>/dev/null | tr -d '\r')
    if [ "${ENV_LINES##*$'\n'}" != "END" ]; then
      gate_rule_unreadable "its declared environment could not be read back" "$c"
      continue
    fi
    ENV_LINES="${ENV_LINES%$'\n'END}"
  else
    ENV_LINES=""
    for v in ENV AWS_PROFILE AWS_DEFAULT_REGION KUBECONFIG TF_WORKSPACE \
             AWS_REGION AWS_DEFAULT_PROFILE AZURE_SUBSCRIPTION_ID \
             ARM_SUBSCRIPTION_ID TF_VAR_environment; do
      ENV_LINES="${ENV_LINES}UNSET"$'\x1f'"$v"$'\n'
    done
  fi
  while IFS=$'\x1f' read -r ACTION VAR VAL; do
    [ -z "$ACTION" ] && continue
    if [ "$ACTION" = "SET" ]; then
      export "$VAR=$VAL"
      PIN_REPORT="$PIN_REPORT $VAR=(declared)"
    else
      unset "$VAR" 2>/dev/null || true
      PIN_REPORT="$PIN_REPORT $VAR=unset"
    fi
  done <<< "$ENV_LINES"
  gate_detail "verify-gate: env pinned -$PIN_REPORT"
  # </dev/null: a check that reads stdin (some test runners do) would otherwise
  # consume the rest of $CMDS from the here-string and silently skip those checks.
  # crew 1.2.117: what has run so far is on disk, and so is what starts now.
  # BEFORE RULE_START, so the python spawn is not billed to the rule's own
  # measured time (measured: up to 10s a spawn on a loaded Windows host).
  gate_progress "$IDENT" "$(date +%s)" "$GATE_DEADLINE_S"
  RULE_START=$(date +%s)
  # Captured through a REGULAR FILE, not the `$(...)` pipe this used before
  # (kept as the fallback below for the one case a temp file cannot be
  # made). `$(...)` only reports EOF once EVERY process holding its
  # write end has closed it, not just the one command this line is
  # waiting on - so a rule that backgrounds something and does not itself
  # wait for it (`long-thing &`, a lock-extend-style loop, anything left
  # with `disown`) hands that write end to the grandchild too, and the
  # grandchild holding it open wedges THIS shell forever: not bounded by
  # anything the rule declared, and not something an external caller's own
  # timeout can fix by killing the direct child alone, since the
  # grandchild keeps the pipe open regardless. See
  # test_verify_gate_stop_gate_record.py's account of test_34 for the run
  # that first exposed a version of this. Reading a regular file has no
  # such rule: a read returns whatever bytes are on disk right now and
  # hits EOF at the file's current size regardless of who else still has
  # it open for writing, so a background grandchild can no longer hold
  # this shell's own read hostage.
  #
  # TMPDIR is not the only place this can be written, and it must never be
  # the pipe form again if it is unwritable: falling back to `$(eval "$c"
  # 2>&1 </dev/null)` re-opens exactly the wedge this file capture exists to
  # close (a rule that backgrounds something and does not wait on it hangs
  # THIS shell forever on a TMPDIR-unwritable host, e.g. `sh -c "sleep 60
  # &"`). `.crew/` already exists (verify.json lives there) and is inside
  # the repo this gate is already running against, so it is tried as a
  # second, repo-local location before refusing the rule outright.
  RULE_OUT_FILE=$(mktemp 2>/dev/null) || RULE_OUT_FILE=""
  if [ -z "$RULE_OUT_FILE" ]; then
    RULE_OUT_FILE=$(mktemp ".crew/.verify-rule-out.XXXXXX" 2>/dev/null) || RULE_OUT_FILE=""
  fi
  # T-0082: the COMPLETION RECORD, `<dir>/rc` in a fresh private directory
  # (`mktemp -d`, 0700) per rule run - never a delete-then-recreate name in
  # a shared temp dir (review F4) - so its absence means "not written". The
  # wrapper below writes the rule's exit status to it AFTER the rule ends; a
  # rule passes only when the wrapper ended 0 AND this record exists AND it
  # says 0. A wrapper that was killed, or ended 0 without a record (the
  # shape a native Windows kill reporting 0 leaves), is "could not tell",
  # never a pass. The directory is removed whole after the rule, so a
  # wrapper a signalled gate left running finds nowhere to write later.
  RULE_DONE_DIR=$(mktemp -d 2>/dev/null) || RULE_DONE_DIR=""
  if [ -z "$RULE_DONE_DIR" ]; then
    RULE_DONE_DIR=$(mktemp -d ".crew/.verify-rule-done.XXXXXX" 2>/dev/null) || RULE_DONE_DIR=""
  fi
  RULE_DONE_FILE=""
  [ -n "$RULE_DONE_DIR" ] && RULE_DONE_FILE="$RULE_DONE_DIR/rc"
  RULE_WHY=""
  if [ -n "$RULE_OUT_FILE" ] && [ -n "$RULE_DONE_FILE" ]; then
    # `( ... )`, not a bare `eval "$c"`: `$(...)` (the old form) forks a
    # subshell IMPLICITLY, which is why a rule command calling `exit N`
    # (`.crew/verify.json` rules do this routinely - "run": ["exit 1"]) only
    # ever exited THAT subshell rather than this whole script. Dropping the
    # pipe without also keeping an explicit subshell here loses that
    # isolation silently: `exit 77` in a rule would `exit 77` this entire
    # gate mid-loop instead of just failing the one rule. Caught by this
    # suite's own exit-77/exit-1 rule fixtures going from a named assertion
    # to a bare wrong-returncode failure, not by inspection.
    #
    # Backgrounded and `wait`-ed on by PID, rather than run as a plain
    # foreground compound command - NOT to change what this subshell does,
    # only how THIS shell, the gate itself, blocks on it. A signal for
    # which a trap is set is deferred, by bash's own documented behaviour,
    # until whatever FOREGROUND command is currently running completes -
    # so a bare `kill $gate_pid` landed on the gate alone used to sit
    # unactioned for as long as the rule itself ran, defeating the
    # TERM/INT/HUP trap above entirely for that one repro shape. The
    # `wait` BUILTIN is the documented exception: interrupted immediately
    # by a trapped signal, trap runs, `wait` returns >128 right away - so
    # the lock's release and the shim's tempdir cleanup still run
    # promptly on a signalled gate even while a rule is still running.
    #
    # DESCOPED FROM CREW 1.0: this used to also run the rule inside its
    # own process group (`set -m` in a nested subshell) and record that
    # group's id so a signalled gate could TERM/KILL whatever the rule
    # left running - see the note above this loop (and CHANGELOG 1.0.21)
    # for why that tracking and kill were removed. What is left here is
    # exactly the isolation and prompt-signal properties this file's own
    # tests (test_34b, the exit-77/exit-1 fixtures) still require: a rule
    # that backgrounds something and never waits on it no longer wedges
    # THIS shell's own read of $RULE_OUT_FILE (that is what the file
    # capture above already guarantees, independent of anything below),
    # but a rule's own escaped background work is no longer reaped by
    # this gate - see CONFIG.md's limitation entry.
    #
    # T-0082: the INNER subshell keeps the isolation a rule's own `exit N`
    # needs; the outer one writes the record once it has ended, whatever it
    # ended with. Measured: `wait` returns 0 and the record holds 0, 3, 137
    # or 143 for a rule that passed, exited 3, or was ended by KILL or TERM;
    # killing the outer wrapper gives `wait` 137 and no record.
    RULE_IN_FLIGHT="$c"
    ( ( eval "$c" ); printf '%s\n' "$?" > "$RULE_DONE_FILE" ) >"$RULE_OUT_FILE" 2>&1 </dev/null 4>&- &
    RULE_SUBSHELL_PID=$!
    wait "$RULE_SUBSHELL_PID" 2>/dev/null
    RULE_WRAP_RC=$?
    RULE_IN_FLIGHT=""
    # Bounded read (8 bytes): the rule can see this path and could point it
    # at something endless. Read ONCE with the `read` builtin, delimited by
    # NUL: command substitution would drop a NUL, so `0<NUL><LF>` read as `0`
    # (review round 2), and an external like `od` is not on every PATH a
    # rule runs under. `read` returns 0 only when it stopped at a NUL or at
    # the 8-byte bound - neither is a record - and non-zero at end of file.
    RULE_REC=""
    RULE_REC_EOF=0
    LC_ALL=C IFS= read -r -d '' -n 8 RULE_REC < "$RULE_DONE_FILE" 2>/dev/null || RULE_REC_EOF=1
    rm -rf -- "$RULE_DONE_DIR"
    RULE_DONE_DIR=""
    RULE_DONE_FILE=""
    # Exactly `0|[1-9][0-9]{0,2}` and a newline, then end of file (review N4
    # and round 2): no leading zero, no NUL, nothing else.
    [ "$RULE_REC_EOF" -eq 1 ] || RULE_REC=""
    case "$RULE_REC" in
      0$'\n'|[1-9]$'\n'|[1-9][0-9]$'\n'|[1-9][0-9][0-9]$'\n') RULE_REC=${RULE_REC%$'\n'} ;;
      *) RULE_REC="" ;;
    esac
    [ -n "$RULE_REC" ] && [ "$RULE_REC" -gt 255 ] && RULE_REC=""
    # The decision table, in this order, the same in verify-gate.ps1.
    if [ "$RULE_WRAP_RC" -ne 0 ]; then
      RULE_WHY="the rule's runner ended with status $RULE_WRAP_RC before it recorded a result"
    elif [ -z "$RULE_REC" ]; then
      RULE_WHY="no completion record"
    elif [ "$RULE_REC" -gt 192 ]; then
      # Signals stop at 64 (review N5): 193-255 names no signal.
      RULE_WHY="exit status $RULE_REC, above 128 and not a signal number - the rule's own status"
    elif [ "$RULE_REC" -gt 128 ]; then
      RULE_WHY="exit status $RULE_REC: ended by signal $((RULE_REC - 128)), or the rule's own status"
    fi
    RC=${RULE_REC:-1}
    # Snapshot the size the moment the rule's OWN process exits, then read
    # exactly that many bytes -- never the whole file as it stands when
    # `cat` gets around to it. A backgrounded grandchild that keeps writing
    # after RC is captured (`sh -c 'yes &'`, continuously appending to the
    # same fd) keeps a bare `cat`/`$(<file)` read chasing a file that never
    # stops growing, which is the same non-terminating shape the pipe
    # capture produced, moved from "EOF never arrives on a pipe" to "EOF
    # never arrives on a file being appended to concurrently". `stat` is one
    # syscall against the size on disk right now; it does not read the
    # file's growing content and so cannot itself be made to wait on it.
    # Capped as well, independent of the grandchild: nothing downstream
    # needs more than a `tail -25` of this, and a rule that legitimately
    # writes megabytes of its own output before backgrounding anything
    # should not turn a bounded gate into an unbounded read either. The
    # env override exists for this suite's own tests only (proving the cap
    # is enforced without writing gigabytes to prove it) - no operator-facing
    # doc names it, and it must never be set outside a test process.
    RULE_OUT_SIZE=$(stat -c%s "$RULE_OUT_FILE" 2>/dev/null || stat -f%z "$RULE_OUT_FILE" 2>/dev/null || echo 0)
    case "$RULE_OUT_SIZE" in ''|*[!0-9]*) RULE_OUT_SIZE=0 ;; esac
    RULE_OUT_CAP=${CREW_VERIFY_GATE_TEST_RULE_OUT_CAP:-1048576}
    # Digits only, and (once digits are confirmed) actually in range: the
    # override is test-only, but an out-of-range value here is not a
    # hypothetical - 0 disables the cap entirely (every rule's full
    # output, unbounded) and anything past 1 MiB defeats the reason this
    # cap exists at all. The 8-`?` glob rejects an over-long digit string
    # BEFORE the numeric compare below - `[ -lt ]` on a huge digit string
    # can itself error ("integer expression expected") rather than compare
    # cleanly - without rejecting a valid 7-digit value first: every
    # in-range value is at most 7 digits (1048576 itself is 7), so the
    # glob only needs to catch 8 OR MORE, and the numeric compare right
    # below still does the actual 1..1048576 validation. A 7-`?` glob
    # (matching length >= 7, not > 7) used to reject every valid 7-digit
    # value too, including in-range ones like 1000000.
    case "$RULE_OUT_CAP" in
      ''|*[!0-9]*|????????*) RULE_OUT_CAP=1048576 ;;
    esac
    if [ "$RULE_OUT_CAP" -lt 1 ] || [ "$RULE_OUT_CAP" -gt 1048576 ]; then
      RULE_OUT_CAP=1048576
    fi
    if [ "$RULE_OUT_SIZE" -gt "$RULE_OUT_CAP" ]; then RULE_OUT_SIZE=$RULE_OUT_CAP; fi
    # `tail -c`, not `head -c`: what a failing rule needs downstream is its
    # LAST `tail -25` lines - the actual error, which for any rule producing
    # more than the cap is at the END of the file, not the start. Reading
    # the first $RULE_OUT_SIZE bytes instead (the old `head -c` form)
    # discarded exactly the diagnostic this capture exists to preserve: a
    # rule that prints megabytes of build noise before its one real failure
    # line read as an opaque, truncated wall of noise with the actual error
    # cut off. `tail -c N` on a REGULAR file seeks near EOF directly rather
    # than reading the whole file to get there, so this keeps the same
    # bounded-cost property `stat`+cap already established - it is not a
    # return to an unbounded read.
    OUT=$(tail -c "$RULE_OUT_SIZE" "$RULE_OUT_FILE" 2>/dev/null)
    rm -f "$RULE_OUT_FILE"
    RULE_OUT_FILE=""
  else
    # Neither TMPDIR nor .crew/ is writable: refuse this rule with a named
    # reason instead of running it through the pipe form. A check that
    # cannot capture its own output safely is not a check that ran. The
    # "VERIFY FAILED: $c" header and this message both print below, through
    # the same RC-ne-0 branch every other rule failure goes through.
    rm -f "$RULE_OUT_FILE"
    [ -n "$RULE_DONE_DIR" ] && rm -rf -- "$RULE_DONE_DIR"
    RULE_OUT_FILE=""
    RULE_DONE_DIR=""
    RULE_DONE_FILE=""
    OUT="verify-gate: cannot create an output-capture file or a completion-record file (TMPDIR and .crew/ both unwritable) - refusing rather than falling back to a pipe capture that a backgrounded grandchild can wedge forever"
    RULE_WHY="$OUT"
    RC=1
  fi
  # Exit 77 is SKIP, the _verify/smoke.sh and GNU automake convention for
  # "skipped, environment absent" -- not a pass, not a fail. It must not
  # fail the turn, and it must not be recorded as verified either: it is
  # listed with the deferred/chronic ones below, via CMD_STATUS.
  if [ -n "$RULE_WHY" ]; then
    # Could not tell (T-0082). `VERIFY FAILED` first, so every reader of that
    # line still sees a failure; then the reason; then the output.
    echo "VERIFY FAILED: $c" >&2
    echo "verify-gate: COULD NOT TELL ($RULE_WHY): $c" >&2
    echo "$OUT" | tail -25 >&2
    FAILED=1
    UNKNOWN_N=$((UNKNOWN_N + 1))
    CMD_STATUS="unknown"
  elif [ "$RC" -eq 77 ]; then
    echo "verify-gate: SKIP (rc 77, environment absent): $c" >&2
    CMD_STATUS="skip77"
    ANY_SKIPPED=1
    SKIP_N=$((SKIP_N + 1))
  elif [ "$RC" -ne 0 ]; then
    echo "VERIFY FAILED: $c" >&2
    echo "$OUT" | tail -25 >&2
    FAILED=1
    CMD_STATUS="fail"
  else
    CMD_STATUS="pass"
  fi
  STATUS_AT[$POS]="$CMD_STATUS"
  RULE_ELAPSED=$(( $(date +%s) - RULE_START ))
  TOTAL_ELAPSED=$(( TOTAL_ELAPSED + RULE_ELAPSED ))
  gate_detail "verify-gate: ${RULE_ELAPSED}s  $c"
  if [ -n "$PY" ]; then
    # $IDENT, not $c: matched_rules[...].cmds carries identities (text+env),
    # so the record-sync classification (which matches THIS log against
    # those lists) has to key on the same thing, or two rules sharing
    # command text under different env would collide back into one entry.
    LOG_LINE=$("$PY" -X utf8 -I -c 'import json,sys; print(json.dumps({"cmd": sys.argv[1], "status": sys.argv[2], "elapsed": int(sys.argv[3])}))' "$IDENT" "$CMD_STATUS" "$RULE_ELAPSED" 2>/dev/null | tr -d '\r')
    [ -n "$LOG_LINE" ] && CMD_LOG="$CMD_LOG
$LOG_LINE"
  fi
  # Heartbeat AFTER the rule, not before: the lock's age then means "no rule
  # has finished in this long", which is the only reading that distinguishes a
  # slow live run from an abandoned one without asking whether a pid is alive
  # -- a question this platform answers wrongly (see the 2026-09-13 note).
  lock_touch
  # Re-publish the deadline after each rule for the same reason the
  # heartbeat is here: it means 'measured from the last rule that
  # finished', so a long run keeps extending while it makes progress.
  lock_extend
done <<< "$CMDS"
# The last command's timing, and no command in flight any more.
gate_progress
CREW_GATE_READY=1
[ -z "${BASE_NOTE:-}" ] || gate_detail "$BASE_NOTE"
if [ "$DEADLINE_DEFER_N" -gt 0 ]; then
  echo "verify-gate: $DEADLINE_DEFER_N rule(s) deferred: would pass the hook deadline - NOT VERIFIED this turn; /crew:verify --all runs them with no deadline" >&2
fi

gate_detail "verify-gate: ${TOTAL_ELAPSED}s total across $(printf '%s
' "$CMDS" | grep -c .) rule command(s)"
if [ "$UNKNOWN_N" -gt 0 ]; then
  echo "verify-gate: $UNKNOWN_N rule command(s) COULD NOT BE JUDGED - counted as FAILED" >&2
fi
if [ "$COVERED_N" -gt 0 ]; then
  gate_detail "verify-gate: $COVERED_N of them COVERED by a declared superset rule that passed this run - not re-run"
fi
if [ "$TREE_N" -gt 0 ]; then
  gate_detail "verify-gate: $TREE_N of them PASSED on this exact tree in an earlier run - not re-run"
fi
# Save what passed, for this tree only, and only when the tree did not move
# while the rules ran: a rule that edits files, or an edit made meanwhile,
# means the passes describe no single tree, so the cache is cleared instead.
# A MOVED tree also withdraws this run's credits (review r1): they were
# passes on TREE_PRE, and nothing here checked the tree the run ended on. So
# their log lines are dropped before the record sync (a rule missing a
# command reads as not run, its record left as it was), and the run is not
# verified, so neither marker advances and the next Stop re-matches them.
if [ -n "$PY" ] && [ -f "$FP_DIR/verify_record.py" ]; then
  TREE_POST=$("$PY" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$FP_DIR/verify_record.py" tree-snapshot --stable 2>/dev/null | tr -d '\r\n')
  if [ -n "$TREE_PRE" ] && [ "$TREE_PRE" = "$TREE_POST" ]; then
    printf '%s\n' "$CMD_LOG" | "$PY" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$FP_DIR/verify_record.py" passes-save "$TREE_PRE" >&2
  else
    "$PY" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$FP_DIR/verify_record.py" passes-clear >/dev/null 2>&1
    if [ "$TREE_N" -gt 0 ]; then
      TREE_MOVED=1
      CMD_LOG=$(printf '%s\n' "$CMD_LOG" | grep -v '"tree": true}$' || true)
      echo "verify-gate: the tree changed during this run, so the $TREE_N command(s) credited from the tree-pass cache are withdrawn - not verified on the tree this run ended on" >&2
    fi
  fi
fi

if [ -n "$UNMAPPED" ] && grep -q '"unmapped"[[:space:]]*:[[:space:]]*"fail"' .crew/verify.json; then
  echo "UNMAPPED CHANGES - .crew/verify.json has no rule for:" >&2
  echo "$UNMAPPED" >&2
  echo "Add a rule (or mark it deliberately unchecked) before reporting this complete." >&2
  CREW_GATE_UNMAPPED_FAILED=1
  FAILED=1
fi

# DELETE THE STALE FINGERPRINT BEFORE ANY EARLY EXIT, including the sync
# and the FAILED check below it - Codex round 4 FIX: this delete used to
# sit AFTER `[ "$FAILED" -eq 0 ] || exit 2`, so a turn where ONE command
# returned 77 (SKIP) and a DIFFERENT command failed outright never reached
# it at all - `exit 2` fired first. The earlier PASS fingerprint then
# survived a SKIP it should have invalidated, and the very next Stop could
# fingerprint-skip past the outstanding SKIP once the failing command was
# reverted. Depends on nothing but ANY_SKIPPED, so it runs before every
# other way this script can leave early.
if [ "$ANY_SKIPPED" -ne 0 ]; then
  rm -f "$FP_FILE" 2>/dev/null
fi

# Per-rule record sync now runs BEFORE the FAILED early exit below, on
# EVERY turn -- round 5 FIX (verify-gate.sh:1403, this comment's own former
# home). It used to sit AFTER `[ "$FAILED" -eq 0 ] || exit 2`, reached "only
# on a turn where nothing FAILED", on the reasoning that "an unreliable run
# should not overwrite what a previous clean run recorded". That reasoning
# is right at the SHA-marker/fingerprint granularity (a failed turn must
# never look fully verified) and wrong at the PER-RULE granularity the sync
# actually writes at: one failing rule among many discarded every OTHER
# rule's passing evidence too, because the whole sync call was skipped.
# `.crew/verify.json:193` recorded the measured cost of that: one absent
# `node_modules` kept three unrelated rules UNVERIFIED and the sha marker
# frozen 14 commits behind HEAD.
#
# What may now be written on a FAILED turn: per-rule PASS/SKIP/chronic/
# reach-excluded entries exactly as before. The FAILING rule's own outcome
# is deliberately NOT persisted -- an earlier version of this fix DID write
# a "failed" entry, and was itself reviewed BLOCK: that entry orphaned the
# moment the rule was EDITED to fix the failure, because rule_key() hashes
# `run`, so the old "failed" key stopped matching _current_rule_keys() and
# the stale-obligation prune held the marker hostage behind a rule that was
# already fixed. See verify_record.py's `_sync`, the "fail" branch, for the
# full reasoning -- the exit code (2) already carries the failure for THIS
# turn, and nothing needs to survive to the next one, because a FAILED turn
# never advances either marker anyway (see the next paragraph). What still
# may NOT happen on a FAILED turn: either whole-tree marker advancing. That
# guarantee does
# not come from anything in the sync call itself -- it comes from the
# `exit 2` immediately below still running AFTER the sync, unconditionally
# on $FAILED, and BEFORE the marker-advance block further down. A sync
# write failure changes nothing about that: SYNC_STATUS is not consulted by
# the exit-2 check, only by the marker-advance block a FAILED turn never
# reaches.
#
# SENTINEL, NOT 0. This used to start at 0 ("success") and only get
# reassigned INSIDE the `-n "$PY"` / `-f "$SYNC_PY"` guards -- so with no
# python on PATH, or verify_record.py missing, SYNC_STATUS silently stayed
# 0 and the decision below read "sync succeeded" from a sync that never
# even RAN. Found by the powershell-security-hardening review: hide python,
# add a reach-excluded rule, run Stop once -- the notice printed, the
# record was never touched, and both markers advanced anyway. 99 means "not
# yet confirmed"; only a sync that actually completed may set it to 0.
SYNC_STATUS=99
if [ -n "$PY" ] && [ -n "$EXTRAS" ]; then
  SYNC_PY="$FP_DIR/verify_record.py"
  if [ -f "$SYNC_PY" ]; then
    SYNC_SHA=$(git rev-parse HEAD 2>/dev/null)
    # EXTRAS goes through a temp FILE, never argv (see CHANGED_FILE above):
    # one argv element is capped at 128 KiB on Linux and the whole command line
    # at 32,767 characters on Windows, and a large map's matched rules pass both.
    EXTRAS_FILE=$(mktemp 2>/dev/null) || EXTRAS_FILE=""
    if [ -z "$EXTRAS_FILE" ]; then
      echo "verify-gate: could not create a temp file for the record sync; NOT advancing the marker" >&2
    else
      _crew_native_path_into EXTRAS_FILE "$EXTRAS_FILE"
      printf '%s\n' "$EXTRAS" > "$EXTRAS_FILE"
      "$PY" -X utf8 -I -c '
import json, sys
try:
    sys.stdout.reconfigure(newline="\n")
except (AttributeError, ValueError):
    pass
with open(sys.argv[1], encoding="utf-8") as fh:
    extras = json.loads(fh.read())
cmd_log = []
for line in sys.stdin.read().split("\n"):
    line = line.strip()
    if not line:
        continue
    try:
        cmd_log.append(json.loads(line))
    except ValueError:
        pass
print(json.dumps({"sha": sys.argv[2], "all": sys.argv[3] == "--all", "matched_rules": extras.get("matched_rules", []), "cmd_log": cmd_log}))
  ' "$EXTRAS_FILE" "$SYNC_SHA" "$BUDGET_FLAG" <<< "$CMD_LOG" | tr -d '\r' | gate_record_sync "$PY" "$SYNC_PY"
      SYNC_PIPE=("${PIPESTATUS[@]}")
      rm -f "$EXTRAS_FILE"
      SYNC_STATUS=${SYNC_PIPE[2]}
      # A producer or filter that failed is a failed sync even when the stage
      # after it read an empty stdin and exited 0: the marker must not advance.
      if [ "$SYNC_STATUS" -eq 0 ] && { [ "${SYNC_PIPE[0]}" -ne 0 ] || [ "${SYNC_PIPE[1]}" -ne 0 ]; }; then
        echo "verify-gate: the record sync payload could not be built (producer exit ${SYNC_PIPE[0]}, filter exit ${SYNC_PIPE[1]}); NOT advancing the marker" >&2
        SYNC_STATUS=1
      fi
    fi
  else
    echo "verify-gate: could not sync the record (verify_record.py not found at $SYNC_PY); NOT advancing the marker" >&2
  fi
else
  echo "verify-gate: could not sync the record (no python, or the matcher produced no record data); NOT advancing the marker" >&2
fi

# A FAILED turn stops here, after its own evidence (and every passing
# rule's) has just been synced above -- never before. SYNC_STATUS plays no
# part in this decision on purpose: whether the record write succeeded or
# not, a turn with a real failure exits 2 either way.
#
# --ci adds its own two failures here, through FAILED and so through the same
# exit 2, after the record sync has kept every passing rule's evidence. On
# Stop a SKIP and a deferral only hold the baseline back and the turn ends; a
# PR job has no next turn to catch up in, so a check it did not run is a red
# job, not a quiet one. Deferral cannot happen with no budget; it is checked
# anyway, because "cannot happen" is an argument and this is the exit code.
# fully_verified is the deferral test here: its TREE_MOVED half is only ever
# set by a tree-pass credit, which is Stop-only, so under --ci it is 0.
if [ "$CI_MODE" -eq 1 ]; then
  if [ "$SKIP_N" -gt 0 ]; then
    echo "verify-gate --ci: $SKIP_N command(s) exited 77 (SKIP) - a skip is not a pass in CI" >&2
    FAILED=1
  fi
  if ! fully_verified; then
    echo "verify-gate --ci: $DEFERRED_COUNT rule(s) deferred - not every check ran" >&2
    FAILED=1
  fi
fi
if [ "$FAILED" -ne 0 ] && [ "$CI_MODE" -eq 0 ] && ! printf '%s\n' "$CMDS" | grep -q .; then
  zero_rules_line
fi
[ "$FAILED" -eq 0 ] || exit 2

# --ci never advances either marker, pass or not - see MARKERS in the CI_MODE
# header. The line says WHY in the terms of this run: excluded rules that did
# not run when there were any (or when the count could not be read), and the
# design choice otherwise.
if [ "$CI_MODE" -eq 1 ]; then
  if [ "$CI_EXCLUDED_N" -ne 0 ]; then
    echo "verify-gate --ci: passed; the verified baseline (.crew/.verify-verified-at) and the fingerprint were NOT advanced - reach-excluded rules did not run" >&2
  else
    echo "verify-gate --ci: passed; the verified baseline (.crew/.verify-verified-at) and the fingerprint were NOT advanced - --ci never writes them, by design" >&2
  fi
  exit 0
fi

# THREE things must ALL hold before either marker may advance: nothing was
# ACUTELY deferred (fully_verified), nothing SKIPPED (rc 77 is not a check),
# and the per-rule record actually made it to disk (SYNC_STATUS). Any one
# of the three failing means SOMETHING about this turn was not actually
# verified, or was verified but the record of it was lost - and the second
# case is exactly as dangerous as the first, since a lost chronic/skipped
# entry is a lost warning that never comes back on its own.
#
# A FOURTH (L-0710): at least one rule command was selected. A turn whose
# matcher selected none - every match chronic (deferred to CI, its record
# entry kept), reach-excluded, or unmapped and ignored - checked nothing,
# and says so instead of recording the tree as verified. It still moves the
# DIFF baseline (BASE_AT) when the first three conditions hold and the base
# did not come from the marker: that is what the marker used to do here, and
# without it a repo with untracked furniture on its default branch would
# never get a baseline, so a commit there would never be in scope. Nothing
# Stop could run is left behind it; what CI owes is in the record.
#
# Review round 1 narrowed that: the baseline moves only when nothing
# COMMITTED differs from the current base (`git diff --quiet BASE HEAD`
# exits 0). Untracked and uncommitted files stay in the changed set from
# HEAD, so moving past them loses nothing; a committed change that no rule
# matched today would be lost to a rule added for it tomorrow, so it keeps
# the baseline where it is. A diff that cannot be read keeps it too.
if ! printf '%s\n' "$CMDS" | grep -q .; then
  zero_rules_line
  if fully_verified && [ "$ANY_SKIPPED" -eq 0 ] && [ "$SYNC_STATUS" -eq 0 ] && [ "$BASE_FROM_MARKER" -eq 0 ] \
     && git diff --quiet "$BASE" HEAD -- 2>/dev/null; then
    record_base || refuse_base_write
  fi
elif fully_verified && [ "$ANY_SKIPPED" -eq 0 ] && [ "$SYNC_STATUS" -eq 0 ]; then
  record_verified
  record_verified_fingerprint
elif [ "$SYNC_STATUS" -ne 0 ]; then
  : # verify_record.py already printed why, on stderr, above.
elif [ "$ANY_SKIPPED" -ne 0 ]; then
  echo "verify-gate: the verified baseline was NOT advanced - at least one command exited 77 (SKIP) and was not actually checked this turn." >&2
elif [ "${TREE_MOVED:-0}" -ne 0 ]; then
  ALSO_DEFERRED=""
  [ "${DEFERRED_COUNT:-0}" -gt 0 ] && ALSO_DEFERRED="; $DEFERRED_COUNT rule command(s) were also deferred"
  echo "verify-gate: the verified baseline was NOT advanced - the tree changed during this run, and $TREE_N credited command(s) were not checked against it$ALSO_DEFERRED." >&2
elif [ "${DEADLINE_DEFER_N:-0}" -gt 0 ]; then
  ALSO_DEFERRED=""
  [ "${DEFERRED_COUNT:-0}" -gt 0 ] && ALSO_DEFERRED=", and $DEFERRED_COUNT more by the Stop budget"
  echo "verify-gate: the verified baseline was NOT advanced - $DEADLINE_DEFER_N rule(s) were deferred because they would pass the hook deadline$ALSO_DEFERRED, and have not been checked against this tree." >&2
else
  echo "verify-gate: the verified baseline was NOT advanced - $DEFERRED_COUNT rule command(s) were deferred and have not been checked against this tree." >&2
fi
exit 0
