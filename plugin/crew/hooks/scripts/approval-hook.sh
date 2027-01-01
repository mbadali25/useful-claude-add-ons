#!/usr/bin/env bash
#
# UserPromptSubmit: record a plan approval when the user types
# `/crew:approve <id>` (or a group: several ids, a range, or the plain-text
# `approve T-1 through T-3`, then `/crew:approve --confirm`). Thin wrapper:
# the decision lives in approval_hook.py.
#
# Every prompt the user submits passes through here, so the common case must
# be cheap: a prompt that does not have the word `approve` (any case) at its
# start (after blank space and an optional `please`) and names none of the
# commands below exits 0 before any python is looked for (CLDDEV-136). With no usable python, only a
# prompt containing `crew:approve` or `crew:confirm-config` (crew 1.3.33: the
# word `approve` is not in the latter, so it is matched by name) is BLOCKED with the reason -- the user
# asked for an approval, and saying nothing would let them believe one was
# recorded. A plain-text "approve T-1" passes through unrecorded instead:
# blocking it would block every prompt that uses the word. Python that runs
# and does not reach a decision blocks, as before.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && { pwd -W 2>/dev/null || pwd; })"
. "$DIR/_common.sh"

INPUT=$(cat)
# crew 1.3.161: `crew:allow-run` (the owner's one-run receipt) has no `approve` in it either, so
# it is matched by name, ahead of the fast path below, and blocked the same way with no python.
# CLDDEV-136: the bare word `approve` is anchored to the START of the prompt, where approval_hook.py reads it
# (blank space and `please` may precede it); only the command names are matched anywhere. Matched anywhere, a
# harness task-notification whose summary said "approved" started python, and under load a process start outlasts
# the dispatch deadline. A `\u` escape right at the start could spell any letter, so it is wanted too. This stays
# a superset of crew_hook._approval_wanted (tests/test_ups_notification_failopen.py). `=~` is a builtin: no fork.
# The gap after `please` takes whatever the lead-in takes (any non-ASCII-alphanumeric, a `\x` escape, a `\uXXXX`),
# because Python's `\s` also spaces raw UTF-8 such as NBSP, which `[[:space:]]` misses. The class is spelled out as
# ASCII ranges, not `[:alnum:]`: Git Bash's regex works on bytes and counts 0xC2 (the first byte of NBSP) as a letter.
_crew_ws='([^A-Za-z0-9"\\]|\\[^u]|\\u[0-9A-Fa-f]{4})'
_crew_word='[Aa][Pp][Pp][Rr][Oo][Vv][Ee]'
_crew_start='"prompt"[[:space:]]*:[[:space:]]*"([^A-Za-z0-9"\\]|\\[^u])*('"$_crew_word"'|\\u|[Pp][Ll][Ee][Aa][Ss][Ee]'"$_crew_ws+$_crew_word"')'
case "$INPUT" in *crew:allow-run*) ;; *)
case "$INPUT" in *crew:approve*|*crew:confirm-config*) ;; *)
  [[ $INPUT =~ $_crew_start ]] || exit 0 ;; esac
;; esac
case "$INPUT" in *crew:allow-run*)
  crew_py_strict >/dev/null 2>&1 || {
    echo "crew: /crew:allow-run gave NO receipt -- no usable python to record it." >&2
    exit 2
  } ;;
esac

PY=$(crew_py_strict) || {
  case "$INPUT" in
    *crew:approve*) ;;
    *crew:confirm-config*)
      echo "crew: /crew:confirm-config was NOT recorded -- no usable python to record the confirmation." >&2
      exit 2 ;;
    *) exit 0 ;;
  esac
  echo "crew: /crew:approve was NOT recorded -- no usable python to validate the plan." >&2
  exit 2
}

printf '%s' "$INPUT" | PYTHONUTF8=1 PYTHONIOENCODING=utf-8 "$PY" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "$DIR/approval_hook.py"
status=$?

if [ "$status" -ne 0 ] && [ "$status" -ne 2 ]; then
  echo "crew: /crew:approve was NOT recorded -- approval_hook.py did not run to a decision (exit $status)." >&2
  exit 2
fi
exit "$status"
