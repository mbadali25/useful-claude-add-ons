#!/usr/bin/env bash
. "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
# Outbound-only notifier. Never reads from chat, never accepts instructions.
# A thin entry: it finds the project and a python, and crew_notify.py `entry`
# does the rest - the one-sender claim (event_claim.py), config layering, the
# event filter, dedupe, Telegram/Teams, the message line.
# Usage: notify.sh hook                      (the Notification hook; payload on stdin)
#        notify.sh <event> <reason> [--outcome pass|fail]   (a direct call)
#   events: deploy | question | blocker. The pre-1.0 names (gate, waiting,
#   phase, review, done) are handled by crew_notify.py.
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
[ -n "${1:-}" ] || exit 0
CREW_PY=$(crew_py) || exit 0
[ -n "$CREW_PY" ] || exit 0
"$CREW_PY" "$(crew_native_path "$(dirname "${BASH_SOURCE[0]}")/crew_notify.py")" entry "$@"
# Not exec: a python that cannot start must not fail the hook.
exit 0
