#!/usr/bin/env bash
# Reports provider availability AND whether they actually work. Read-only.
#   --probe-kimi   also run kimi_probe.py, which SPENDS ONE Kimi request
#
# The report is written by providers_report.py, beside this file. This finds
# that file and a python, and says so and exits 1 when either is missing.
set -uo pipefail

fail() {
  echo "providers: $1 - nothing was checked. $2" >&2
  exit 1
}

# Absolute PATH entries only, here and in everything this starts: a relative or
# empty one finds a program in the current directory. With none left, PATH must
# not be empty, which means the current directory too.
REST="${PATH:-}:" CLEAN=""
while [ -n "$REST" ]; do
  case "$REST" in /*) CLEAN="$CLEAN${CLEAN:+:}${REST%%:*}" ;; esac
  REST="${REST#*:}"
done
export PATH="${CLEAN:-/dev/null}"
# A provider written in Python would load modules from these.
unset PYTHONPATH PYTHONHOME

SELF="$0"
# Piped into bash there is no file, and $0 is bash.
[ -n "${BASH_SOURCE[0]:-}" ] || SELF=""
# On Git Bash $0 can carry backslashes.
case "${OSTYPE:-}" in msys*|cygwin*) SELF="${SELF//\\//}" ;; esac
if [ -z "$SELF" ] || [ ! -f "$SELF" ]; then
  fail "providers.sh has to be run as a file" "Run it from the installed crew plugin."
fi
case "$SELF" in */*) ;; *) SELF="./$SELF" ;; esac
# One link at a time: `readlink -f` is missing from older macOS.
while [ -L "$SELF" ]; do
  LINK=$(readlink "$SELF") || break
  case "$LINK" in /*) SELF="$LINK" ;; *) SELF="${SELF%/*}/$LINK" ;; esac
done
# `pwd -W` gives the C:/ form, which a native python opens even with MSYS path
# conversion off. No other bash has -W.
HERE=$(CDPATH='' cd -- "${SELF%/*}/" 2>/dev/null && { pwd -W 2>/dev/null || pwd; })
if [ -z "$HERE" ] || [ ! -f "$HERE/providers_report.py" ]; then
  fail "providers_report.py is not beside this script (looked in '$HERE')" "Reinstall the crew plugin."
fi

# Started, not only found: on Windows `python3` can be a stub that offers the
# Store. Each says where it really is, and that is run. The last line only:
# `python3` can be a bash script (pyenv), and BASH_ENV may print. -I on every
# run: without it python would import modules from the current directory.
PY=""
for candidate in python3 python py; do
  while IFS= read -r FOUND; do
    case "$FOUND" in /*) ;; *) continue ;; esac
    if PROBE=$("$FOUND" -I -c 'import os, sys
if sys.version_info < (3, 6): sys.exit(1)
sys.stdout.buffer.write(os.fsencode("\n" + sys.executable))' 2>/dev/null < /dev/null); then
      PY="${PROBE##*$'\n'}"
      [ -n "$PY" ] && break 2
    fi
  done < <(type -aP "$candidate")
done
if [ -z "$PY" ]; then
  fail "no working python 3.6 or later found (tried python3, python, py)" \
       "Install one, or run this from a shell that has it."
fi

# The providers_report.py this launcher was released with, by its sha256.
# Evaluated by another script, or under a $0 that is not this file, HERE can be
# anybody's folder, so nothing found there is run on the strength of its name.
# Python checks it, so no sha256sum is needed, and runs the very bytes it
# checked. They are compared with LF line endings, whatever the checkout has.
RELEASED="8fa99def145f824a2ae782e91655538206822e7f9c5e31d6fdad8fa3bc5d0a57"
RUN="import hashlib, sys; path, want = sys.argv[1:3]; data = open(path, 'rb').read().replace(b'\r\n', b'\n'); hashlib.sha256(data).hexdigest() == want or (sys.stderr.write('providers: ' + ascii(path) + ' is not the providers_report.py this launcher was released with, so it was not run. Reinstall the crew plugin.\n'), sys.exit(1)); sys.argv[:3] = [path]; __file__ = path; exec(compile(data, path, 'exec'))"

"$PY" -I -c "$RUN" "$HERE/providers_report.py" "$RELEASED" ${1+"$@"}
