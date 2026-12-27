#!/usr/bin/env bash
# Reconciles .crew/verify.json against the checks that actually exist on disk.
# Reports both directions of drift. Read-only. The audit itself is map_audit.py;
# this finds the repo and a python, and says so when there is no python.

# Found before the cd below, because $0 may be relative. Builtins only. On Git
# Bash $0 can carry backslashes, and `pwd -W` gives the C:/ form, which a native
# python opens even with MSYS path conversion off. No other bash has -W.
SELF="$0"
case "${OSTYPE:-}" in msys*|cygwin*) SELF="${SELF//\\//}" ;; esac
case "$SELF" in */*) HERE="${SELF%/*}/" ;; *) HERE="./" ;; esac
HERE=$(CDPATH='' cd -- "$HERE" 2>/dev/null && { pwd -W 2>/dev/null || pwd; }) || HERE=""

cd "${CLAUDE_PROJECT_DIR:-.}" || exit 1
[ -f .crew/verify.json ] || { echo "no .crew/verify.json - run /crew:verify"; exit 0; }

# Resolve the python FAMILY, the same way resolve-tools.sh:20 does over the
# same map. A bare `python3` is not portable to Git Bash, which ships without
# it: on a machine that has `python` but not `python3` this audit died at 127
# for no reason, and 127 from a shell is not a sentence anyone can act on.
PY=$(command -v python3 2>/dev/null || command -v python 2>/dev/null || command -v py 2>/dev/null) || PY=""
if [ -z "$PY" ]; then
  echo "map-audit: no python found (tried python3, python, py) - cannot audit .crew/verify.json. Install one, or run the audit from a shell that has it." >&2
  exit 1
fi

# Checked here because python exits 2 on a file it cannot open, and 2 from this
# script means the map was refused.
if [ ! -f "$HERE/map_audit.py" ]; then
  echo "map-audit: map_audit.py is not beside this script (looked in '$HERE') - cannot audit .crew/verify.json. Reinstall the crew plugin." >&2
  exit 1
fi

"$PY" "$HERE/map_audit.py"
STATUS=$?
# Exit 4 is the ONLY status meaning "the map names a command crew cannot
# represent"; the PARSE_ERROR above says which entry. Translated to 2 so this
# script agrees with verify-gate.sh and resolve-tools.sh on the exit code as
# well as on the message. Still read-only: nothing was written either way.
if [ "$STATUS" -eq 4 ]; then
  echo "map-audit: refusing to audit .crew/verify.json - it names a command crew cannot represent (see the PARSE_ERROR above). Fix that entry first; verify-gate.sh refuses the same map." >&2
  exit 2
fi
exit "$STATUS"
