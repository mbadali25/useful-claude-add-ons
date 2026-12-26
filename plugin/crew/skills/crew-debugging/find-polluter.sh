#!/usr/bin/env bash
# Bisection script to find which test creates unwanted files/state
# Usage: ./find-polluter.sh <file_or_dir_to_check> <test_pattern>
# Example: ./find-polluter.sh '.git' 'src/**/*.test.ts'
#
# The bisection itself is find_polluter.py, beside this file, which also lists
# what crew changed from the upstream superpowers 6.3.0 script. This finds that
# file and a python, and says so when either is missing.

# On Git Bash $0 can carry backslashes, and `pwd -W` gives the C:/ form, which a
# native python opens even with MSYS path conversion off. No other bash has -W.
SELF="$0"
RUN_BASH="$BASH"
case "${OSTYPE:-}" in msys*|cygwin*) SELF="${SELF//\\//}"; RUN_BASH="${BASH%.exe}.exe" ;; esac
[ -L "$SELF" ] && SELF=$(readlink -f -- "$SELF")
native_dir() {
  case "$1" in */*) set -- "${1%/*}/" ;; *) set -- "./" ;; esac
  CDPATH='' cd -- "$1" 2>/dev/null && { pwd -W 2>/dev/null || pwd; }
}
HERE=$(native_dir "$SELF")
RUN_BASH="$(native_dir "$RUN_BASH")/${RUN_BASH##*/}"

if [ ! -f "$HERE/find_polluter.py" ]; then
  echo "find-polluter: find_polluter.py is not beside this script (looked in '$HERE') - no test was run. Reinstall the crew plugin." >&2
  exit 1
fi

# Started, not only found: on Windows `python3` can be a stub that offers the Store.
PY=""
for candidate in python3 python py; do
  if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 6))' > /dev/null 2>&1 < /dev/null; then
    PY="$candidate"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "find-polluter: no working python found (tried python3, python, py) - no test was run. Install one, or run this from a shell that has it." >&2
  exit 1
fi

# On stdin, not as arguments: MSYS would rewrite a path like /tmp/x on the way.
printf '%s\0' "$RUN_BASH" "$0" "$@" | "$PY" "$HERE/find_polluter.py"
exit $?
