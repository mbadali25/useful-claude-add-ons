#!/usr/bin/env bash
# Bisection script to find which test creates unwanted files/state
# Usage: ./find-polluter.sh <file_or_dir_to_check> <test_pattern>
# Example: ./find-polluter.sh '.git' 'src/**/*.test.ts'
#
# The bisection itself is find_polluter.py, beside this file, which also lists
# what crew changed from the upstream superpowers 6.3.0 script. This finds that
# file and a python, and says so when either is missing.

SELF="$0"
RUN_BASH="$BASH"
# On Git Bash $0 can carry backslashes.
case "${OSTYPE:-}" in msys*|cygwin*) SELF="${SELF//\\//}"; RUN_BASH="${BASH%.exe}.exe" ;; esac
case "$SELF" in */*) ;; *) SELF="./$SELF" ;; esac
# One link at a time: `readlink -f` is missing from older macOS.
while [ -L "$SELF" ]; do
  LINK=$(readlink "$SELF") || break
  case "$LINK" in /*) SELF="$LINK" ;; *) SELF="${SELF%/*}/$LINK" ;; esac
done
# `pwd -W` gives the C:/ form, which a native python opens even with MSYS path
# conversion off. No other bash has -W.
native_dir() {
  CDPATH='' cd -- "${1%/*}/" 2>/dev/null && { pwd -W 2>/dev/null || pwd; }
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
  if KIND=$("$candidate" -c 'import os, sys; print(os.name); sys.exit(sys.version_info < (3, 6))' 2>/dev/null < /dev/null); then
    PY="$candidate"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "find-polluter: no working python 3.6 or later found (tried python3, python, py) - no test was run. Install one, or run this from a shell that has it." >&2
  exit 1
fi

# A signal that ends this script must end the bisection too, not leave python to
# run the remaining tests. Elsewhere python takes over this pid. A native Windows
# python cannot: MSYS keeps a stub under the pid and Ctrl-C ends only the stub.
# There this bash stays, and python stops when the Windows pid it is given is gone.
# It stays in `wait`, which a signal ends at once; a foreground child would not.
# The values go on stdin: MSYS would rewrite an argument like /tmp/x on the way.
case "$KIND" in
  nt*)
    WINPID=""
    [ -r "/proc/$$/winpid" ] && read -r WINPID < "/proc/$$/winpid"
    "$PY" "$HERE/find_polluter.py" < <(printf '%s\0' "$WINPID" "$RUN_BASH" "$0" "$@") &
    wait "$!"
    exit $?
    ;;
esac
exec "$PY" "$HERE/find_polluter.py" < <(printf '%s\0' "" "$RUN_BASH" "$0" "$@")
