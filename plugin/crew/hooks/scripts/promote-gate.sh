#!/usr/bin/env bash
#
# PreToolUse gate on deploys. Turns the parts of /crew:promote that ARE
# checkable from a hook into something that cannot be argued with.
#
# It fires only when the command being run matches a `deploy` command declared
# in .crew/verify.json -> environments. Everything else passes untouched.
#
# What it enforces, before the deploy runs:
#   1. `requires` - the upstream environment has a PASS row in
#      .work/PROMOTIONS.md for THIS sha. Not "a pass row" - this sha, written
#      out in full: a 7-character (or any short) row never counts (L-0703).
#   2. `rollback` - required for every gated environment. Either a runbook path
#      that exists and whose `last verified` is inside 90 days, or the literal
#      "none" plus a `rollbackReason`. An absent key blocks the deploy.
#   3. `requireHuman` - refuses unless an explicit approval marker for this sha
#      was written this session.
#   4. A clean tree - you cannot deploy a sha that is not what is committed.
#   5. Review evidence (L-0703) - an accepted review receipt whose reviewed
#      head has this commit's tree, unless the environment sets
#      `requireReview: false` plus a `reviewReason`. See _promote_review.py
#      for what that proves and what it does not.
#
# WHICH tree (T-0505). The sha and the clean-tree check are read from the tree
# the deploy RUNS FROM, not from CLAUDE_PROJECT_DIR: the payload `cwd` (else
# the project dir), moved by a leading `cd <dir> &&` chain, and named by any
# `git -C <dir>` in the command. It must be a worktree of the SAME repository
# as the project dir, and every literal sha in the command must be its HEAD.
# Judging the project dir blocked a clean worktree for the main checkout's
# dirt, named a sha that was not being deployed, and let a clean main checkout
# wave a dirty or wrong-sha worktree through.
#
# POLICY is the map committed in the sha being deployed (L-0768): requires,
# rollback, requireHuman and requireReview come from `git -C <tree> ls-tree
# <sha> -- .crew/verify.json`'s blob, which is what a checkout of that sha
# reads, so a worktree can do nothing a checkout of the same sha could not.
# Only a sha carrying no map falls back to the project dir's map. WHICH
# command deploys, and to which environment, is still matched against the
# project dir's map (working and committed): that runs before the tree is
# known, and matching more only blocks more.
#
# State stays in the project dir, deliberately: .work/PROMOTIONS.md,
# .crew/.approved-<env>-<sha>, the rollback runbook file, the incident files
# and .crew/.deploy-in-flight. `.work/` and `.crew/*` are
# per-checkout, gitignored state: a fresh worktree has none of it (reading it
# there would refuse every worktree deploy for a missing PASS row) and a
# throwaway worktree can hold a forged copy (reading it there would launder a
# sha). verify-gate.sh reads the in-flight marker and PROMOTIONS.md from the
# project dir too, so the Stop-time check keeps matching.
#
# What it cannot enforce, and does not pretend to: that smoke, regression and
# verify actually ran AFTER the deploy. verify-gate.sh picks that up at Stop by
# refusing to end a turn that deployed and recorded nothing.
#
# HOW IT RUNS (crew 1.3.41). The whole decision above is _promote_gate.py, ONE
# python process: the containment match (_promote_match.py), the dispatch, tree
# and github readers, the verdict (_promote_verdict.py) and the review search
# (_promote_review.py) are modules it calls in-process. This script keeps only
# what needs a shell: the PowerShell hand-off, the no-map opt-out and the python
# lookup. On Git Bash every process start is an MSYS fork (0.3-0.5 s on a quiet
# host, seconds under load);
# a deploy-shaped command used to cost about forty-five of them against a 20 s
# hook timeout, which timed out, and a timeout is not a block. The deadline the
# python gate keeps is `promote.deadlineSeconds` (config), else the row's hook
# timeout less four seconds.
#
# PYTHON IS REQUIRED (CLDDEV-338, owner decision 2026-12-29). With no usable
# python crew does not run: this script says so and exits 0. A gate that starts
# and then fails, a missing _promote_gate.py, and a python that could not be
# judged in time are not "no python", and each still blocks.
set -uo pipefail

# When this shell began, as a Unix time, backdated by SECONDS (the time it has
# already run): the python gate measures its own deadline from it, so python's
# start-up and every check before it count (L-0703 review r1). The clock is
# printf's builtin `%(%s)T` (bash 4.2+), not `$(date +%s)`: on Git Bash every
# fork is an MSYS process start. An older bash, which has no `%(...)T`, or a
# strftime without `%s`, gives no number and still asks date(1).
printf -v GATE_NOW '%(%s)T' -1 2>/dev/null || GATE_NOW=""
case "$GATE_NOW" in '' | *[!0-9]*) GATE_NOW=$(date +%s) ;; esac
GATE_START=$(( GATE_NOW - SECONDS ))

# The script's directory without a subshell when the path is absolute, as the
# dispatcher starts every guard; a relative one falls back to dirname.
case "${BASH_SOURCE[0]}" in
  /*|[A-Za-z]:/*) DIR=${BASH_SOURCE[0]%/*} ;;
  *) DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" ;;
esac
. "$DIR/_common.sh"

# Sets PY, or ends the script. A launcher's CREW_PYTHON is taken as every guard takes it; otherwise
# crew_py_answer asks each candidate, and only "every one answered and none is python" is missing.
PY=""
require_python() {
  [ -n "$PY" ] && return 0
  [ -n "${CREW_PYTHON:-}" ] && PY=$(crew_py_strict) && [ -n "$PY" ] && return 0
  PY=$(crew_py_answer)
  case $? in
    0) return 0 ;;
    1) ;;
    *)
      echo "PROMOTION BLOCKED: crew could not tell whether python works here (its check ran out of time, or it could not be started), so it cannot judge this command. This is not a pass. Try again." >&2
      exit 2 ;;
  esac
  echo "crew: Python 3.8 or later is required and no working one was found, so crew did not run and the promotion check was not made. Install Python now with this system's package manager (winget, apt, dnf or brew)." >&2
  exit 0
}

# No deployment map in the project dir, in the working copy or at HEAD: the opt-out below, asked before
# the hand-off so a repo with none is never refused, or told its check was skipped, over python.
no_map() (
  cd "${CLAUDE_PROJECT_DIR:-.}" 2>/dev/null || exit 0
  [ ! -e .crew/verify.json ] && [ -z "$(git rev-parse -q --verify "HEAD:./.crew/verify.json" 2>/dev/null)" ]
)

# The payload is read with the `read` builtin: `$(cat)` was one fork, on the
# path of every Bash call. A payload with no trailing newline is what `-d ''`
# copes with (it returns non-zero at end of input, hence `|| :`).
IFS= read -r -d '' INPUT || :
# A PowerShell call goes to promote-gate.ps1 only where that script judges it: it
# answers 0 unless OS is Windows_NT (any case, as its `-ne` compares), which is no
# decision (CLDDEV-334). Any other PowerShell call is judged below, read as
# PowerShell. AS_BASH: the call is read as Bash as well, because this script did so
# (no .ps1 beside it, or no PowerShell to run it), or because the text only names
# PowerShell somewhere and another tool sent it. What that reading refuses stays refused.
PS_CALL=""
AS_BASH=1
case "$INPUT" in
  *'"tool_name"'*'"PowerShell"'*)
    PS_CALL=1
    case "${OS:-}" in
      [Ww][Ii][Nn][Dd][Oo][Ww][Ss]_[Nn][Tt])
        no_map || require_python
        crew_tool_dispatch promote-gate.ps1 "$INPUT" ;;
      *)
        if [[ $INPUT =~ \"tool_name\"[[:space:]]*:[[:space:]]*\"PowerShell\" ]] && [ -f "$DIR/promote-gate.ps1" ] \
           && { command -v powershell.exe || command -v pwsh.exe || command -v powershell || command -v pwsh; } >/dev/null 2>&1; then
          AS_BASH=""
        fi ;;
    esac ;;
esac

cd "${CLAUDE_PROJECT_DIR:-.}" 2>/dev/null || exit 0
# NO map at all is an opt-out: a repo that never wrote one is not gated, and
# that is the only state this line may pass. `-e`, not `-f`, on purpose -- a
# DIRECTORY named .crew/verify.json is not an opt-out, it is a map that cannot
# be read, and `-f` answered false for it and exited 0 here. Everything that
# exists goes on to the read below, which decides readable from unreadable.
#
# T-0505: "no map at all" means none in the working copy AND none committed.
# The map is read from this checkout while its dirt no longer blocks a deploy
# from a linked worktree, so an uncommitted change to it - an edit, a deletion,
# an untracked file - must not become policy. The working bytes are compared
# with HEAD's blob by `git hash-object` rather than trusted to `git status`,
# which skip-worktree and assume-unchanged silence (Codex r1). MAP_DIRTY is
# acted on once the command is known to be a deploy, matched against the
# working map AND the committed one, so an edit that renames the deploy
# command cannot make it match nothing.
# L-0703 review r2: a map that exists but is neither a regular file nor a
# directory (a FIFO, a socket, a device) would hold `git hash-object` below,
# and every later read, past the hook timeout - which is not a block. Refuse it
# here, before anything opens it. (A directory is read below and refused as
# unreadable, as before.)
if [ -e .crew/verify.json ] && [ ! -f .crew/verify.json ] && [ ! -d .crew/verify.json ]; then
  echo "PROMOTION BLOCKED: .crew/verify.json is not a regular file (a FIFO, socket or device), so crew cannot read the deployment map without hanging. This is not a pass. Replace it with the map file." >&2
  exit 2
fi
HEAD_MAP=""
MAP_DIRTY=""
if [ ! -e .crew/verify.json ]; then
  HEAD_MAP=$(git rev-parse -q --verify "HEAD:./.crew/verify.json" 2>/dev/null)
  [ -z "$HEAD_MAP" ] && exit 0
  MAP_DIRTY="deleted, and committed at HEAD"
fi

require_python

# The python gate (crew 1.3.41). It decides everything below in one process and
# exits 0 (allow) or 2 (block). Any other status - a crash, a kill, an interpreter
# that would not start - is a block too: an error is not permission.
if ! crew_py_script "$DIR/_promote_gate.py" GATE_PY; then
  echo "PROMOTION BLOCKED: _promote_gate.py is missing or its path could not be resolved, so crew cannot judge this command. This is not a pass. Reinstall crew." >&2
  exit 2
fi
# The PowerShell reading comes last, so an allow by the first may already have written
# the in-flight marker: a block here puts back what was there before the call.
MARKER=.crew/.deploy-in-flight
MARKER_WAS=""
[ -n "$PS_CALL" ] && [ -f "$MARKER" ] && MARKER_WAS=$(<"$MARKER")
judge_powershell() {
  CREW_GATE_START="$GATE_START" PYTHONIOENCODING=utf-8 "$PY" "$GATE_PY" --language powershell <<<"$INPUT"
  local status=$?
  [ "$status" -eq 0 ] && exit 0
  if [ -n "$MARKER_WAS" ]; then printf '%s\n' "$MARKER_WAS" >"$MARKER"; else rm -f "$MARKER"; fi
  if [ "$status" -ne 2 ]; then
    echo "PROMOTION BLOCKED: the promote gate (_promote_gate.py --language powershell) failed to run (exit $status), so crew cannot tell whether this command deploys. This is not a pass. Any reason it gave is above." >&2
  fi
  exit 2
}
[ -n "$AS_BASH" ] || judge_powershell
CREW_GATE_START="$GATE_START" CREW_HEAD_MAP="$HEAD_MAP" CREW_MAP_DIRTY="$MAP_DIRTY" PYTHONIOENCODING=utf-8 "$PY" "$GATE_PY" <<<"$INPUT"
GATE_STATUS=$?
[ "$GATE_STATUS" -eq 0 ] && [ -n "$PS_CALL" ] && judge_powershell
case "$GATE_STATUS" in
  0 | 2) exit "$GATE_STATUS" ;;
esac
# Two failures carry their own status (the protocol is in _promote_gate.py's
# docstring): 10 + N, the containment match could not read the map; 20 + N, the
# pre-deploy check could not be evaluated. The reason is already on stderr.
ENV_STATUS=0
VERDICT_STATUS=0
if [ "$GATE_STATUS" -ge 10 ] && [ "$GATE_STATUS" -lt 20 ]; then
  ENV_STATUS=$(( GATE_STATUS - 10 ))
elif [ "$GATE_STATUS" -ge 20 ] && [ "$GATE_STATUS" -lt 30 ]; then
  VERDICT_STATUS=$(( GATE_STATUS - 20 ))
fi
# An error is not permission: the check itself failing blocks.
if [ "$ENV_STATUS" -ne 0 ]; then
  echo "PROMOTION BLOCKED: .crew/verify.json could not be read as a deployment map (exit $ENV_STATUS)." >&2
  echo "  The reason is printed above this line, on stderr, by the check itself" >&2
  echo "  - or, if nothing is there, the check crashed and the traceback is." >&2
  echo "  This is NOT a pass. Crew cannot tell whether this command deploys," >&2
  echo "  so it cannot tell whether a pre-deploy gate applies to it. Fix the" >&2
  echo "  JSON, or delete .crew/verify.json if this repo should not be gated." >&2
  exit 2
fi
if [ "$VERDICT_STATUS" -ne 0 ]; then
  echo "    This is not a pass. Something in .crew/verify.json or a rollback" >&2
  echo "    runbook could not be read - a malformed 'last verified' date does" >&2
  echo "    exactly this. Fix the input and re-run; the traceback is above." >&2
  exit 2
fi
echo "PROMOTION BLOCKED: the promote gate (_promote_gate.py) failed to run (exit $GATE_STATUS), so crew cannot tell whether this command deploys. This is not a pass. Its reason is above." >&2
exit 2
