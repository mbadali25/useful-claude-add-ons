#!/usr/bin/env bash
# Bisection script to find which test creates unwanted files/state
# Usage: ./find-polluter.sh <file_or_dir_to_check> <test_pattern>
# Example: ./find-polluter.sh '.git' 'src/**/*.test.ts'
#
# The bisection itself is find_polluter.py, beside this file, which also lists
# what crew changed from the upstream superpowers 6.3.0 script. This finds that
# file and a python, and says so when either is missing.

# Every name set here starts with _fp_: setting one the caller exported would
# change what `npm test` sees.
_fp_self="$0"
_fp_bash="$BASH"
# On Git Bash $0 can carry backslashes.
case "${OSTYPE:-}" in msys*|cygwin*) _fp_self="${_fp_self//\\//}"; _fp_bash="${BASH%.exe}.exe" ;; esac
case "$_fp_self" in */*) ;; *) _fp_self="./$_fp_self" ;; esac
# One link at a time: `readlink -f` is missing from older macOS.
while [ -L "$_fp_self" ]; do
  _fp_link=$(readlink "$_fp_self") || break
  case "$_fp_link" in /*) _fp_self="$_fp_link" ;; *) _fp_self="${_fp_self%/*}/$_fp_link" ;; esac
done
# `pwd -W` gives the C:/ form, which a native python opens even with MSYS path
# conversion off. No other bash has -W.
native_dir() {
  CDPATH='' cd -P -- "${1%/*}/" 2>/dev/null && { pwd -W 2>/dev/null || pwd; }
}
_fp_here=$(native_dir "$_fp_self")
_fp_bash="$(native_dir "$_fp_bash")/${_fp_bash##*/}"

if [ ! -f "$_fp_here/find_polluter.py" ]; then
  echo "find-polluter: find_polluter.py is not beside this script (looked in '$_fp_here') - no test was run. Reinstall the crew plugin." >&2
  exit 1
fi

# Asked a question, not only found: on Windows `python3` can be a stub that offers
# the Store, and one that did nothing and exited 0 would pass for a clean run.
# Every one on PATH is asked: a stub can sit in front of a python that works.
_fp_py=""
while IFS= read -r _fp_candidate; do
  _fp_kind=$("$_fp_candidate" -I -c 'import os, sys; sys.version_info < (3, 6) and sys.exit(1); os.write(1, ("<%s>" % os.name).encode())' 2>/dev/null < /dev/null) || _fp_kind=""  # the caller may have errexit on
  case "$_fp_kind" in *"<nt>"*|*"<posix>"*) _fp_py="$_fp_candidate"; break ;; esac
done < <(type -aP python3 python py)
if [ -z "$_fp_py" ]; then
  echo "find-polluter: no working python 3.6 or later found (tried python3, python, py) - no test was run. Install one, or run this from a shell that has it." >&2
  exit 1
fi

# A signal that ends this script must end the bisection too, not leave python to
# run the remaining tests. Elsewhere python takes over this pid. A native Windows
# python cannot: MSYS keeps a stub under the pid and Ctrl-C ends only the stub.
# There this bash stays, and python stops when the Windows pid it is given is gone.
# It stays in `wait`, which a signal ends at once; a foreground child would not.
# The values go on stdin: MSYS would rewrite an argument like /tmp/x on the way.
# LC_CTYPE goes too, as "=value" or empty when unset: python may change its own.
case "$_fp_kind" in
  *"<nt>"*)
    _fp_winpid=""
    [ -r "/proc/$$/winpid" ] && read -r _fp_winpid < "/proc/$$/winpid"
    "$_fp_py" "$_fp_here/find_polluter.py" < <(printf '%s\0' "$_fp_winpid" "${LC_CTYPE+=$LC_CTYPE}" "$_fp_bash" "$0" "$@") &
    wait "$!"
    exit $?
    ;;
esac
exec "$_fp_py" "$_fp_here/find_polluter.py" < <(printf '%s\0' "" "${LC_CTYPE+=$LC_CTYPE}" "$_fp_bash" "$0" "$@")
