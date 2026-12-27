#!/usr/bin/env bash
#
# bootstrap.sh - install Nuclei plus the eight other gizmoduck scanners on
# Linux / WSL Ubuntu 24.04.
#
# Each tool installs independently: a failure in one does not stop the rest
# (ACME multi-scanner routine work, 2026-09-10 plan Task 20). The ONE
# exception is the Nuclei template download, which still aborts the script -
# see update_nuclei_templates() in bootstrap.py for why.
#
# Usage:  ./bootstrap.sh [--user] [--dry-run] [-h|--help]
#
#   (no option)  system install into /usr/local/bin and /opt: as root with no
#                sudo, else through sudo (sudo -n when stdin is not a
#                terminal, so a password prompt cannot hang a pipeline).
#                Not root and no sudo: exit 2, pointing at --user.
#   --user       no elevation anywhere: every tool that needs no package
#                manager goes into the gizmoduck tool home (the same rule as
#                scripts/scanners/base.py tool_home()); tools that need a
#                package (nmap, wkhtmltopdf, a Java runtime, perl) are
#                reported as present (nmap and wkhtmltopdf only when
#                `--version` runs), SKIPPED, or failed, never installed.
#   --dry-run    print one `plan:` line per tool and change nothing.
#
# Exit: 0 nothing failed (the last line starts GIZMODUCK_BOOTSTRAP_SKIPPED:
# when tools were skipped); 1 a tool or the template download failed;
# 2 usage or precondition error.
#
set -uo pipefail
# The steps are in bootstrap.py, beside this file; this finds it and a python and starts it.
# --help prints the lines above.

# Sourced: install nothing. `return` outside a function works only in a sourced file.
if (return 0 2>/dev/null); then
  return 0
fi

# Absolute PATH entries only, here and in everything this starts: a relative or empty one finds
# a program in the current directory. With none left, PATH must not be empty, which means the
# current directory too.
REST="${PATH:-}:" CLEAN=""
while [ -n "$REST" ]; do
  case "$REST" in /*) CLEAN="$CLEAN${CLEAN:+:}${REST%%:*}" ;; esac
  REST="${REST#*:}"
done
export PATH="${CLEAN:-/dev/null}"
# A python without -I, such as one in a package's own script, would load modules from these.
unset PYTHONPATH PYTHONHOME

# The directory of this file. Piped into bash there is no file, and $0 is bash. Where the answer
# is wrong, the digest below keeps a bootstrap.py that is somebody else's from being run.
SELF="$0"
[ -n "${BASH_SOURCE[0]:-}" ] || SELF=""
# On Git Bash the path can carry backslashes.
case "${OSTYPE:-}" in msys*|cygwin*) SELF="${SELF//\\//}" ;; esac
if [[ -z "$SELF" || ! -f "$SELF" ]]; then
  echo "!! bootstrap.sh has to be run as a file, from an installed copy of the gizmoduck plugin." >&2
  exit 2
fi
[[ "$SELF" == */* ]] || SELF="./$SELF"
# One link at a time: `readlink -f` is missing from older macOS.
while [[ -L "$SELF" ]]; do
  LINK=$(readlink "$SELF") || break
  case "$LINK" in /*) SELF="$LINK" ;; *) SELF="${SELF%/*}/$LINK" ;; esac
done
# `pwd -W` gives the C:/ form, which a native python opens. No other bash has -W.
HERE=$(CDPATH='' cd -- "${SELF%/*}/" 2>/dev/null && { pwd -W 2>/dev/null || pwd; })
if [[ -z "$HERE" || ! -f "$HERE/bootstrap.py" ]]; then
  echo "!! bootstrap.py is not beside this script (looked in '$HERE'), so nothing was installed." >&2
  echo "!! Reinstall the gizmoduck plugin." >&2
  exit 2
fi

# Sets PY to a python that starts. The answer is where it really is, and that is run. -I on
# every run: without it python would import a module from the directory this is run in.
PY=""
find_python() {
  local candidate found probe
  for candidate in python3 python py; do
    while IFS= read -r found; do
      # A relative or empty PATH entry finds a program in the current directory.
      [[ "$found" == /* ]] || continue
      if probe=$("$found" -I -c 'import os, sys
if sys.version_info < (3, 6): sys.exit(1)
sys.stdout.buffer.write(os.fsencode("\n" + sys.executable))' 2>/dev/null < /dev/null); then
        PY="${probe##*$'\n'}"
        [[ -n "$PY" ]] && return 0
      fi
    done < <(type -aP "$candidate")
  done
  return 1
}

# A bare image has no python. The system install is what puts it there, so a run with no
# option installs that one package first, with the options bootstrap.py's apt_get explains.
# Every other run says what is missing and changes nothing.
install_python() {
  local priv=()
  if [[ "$(id -u 2>/dev/null)" != 0 ]]; then
    command -v sudo >/dev/null 2>&1 || return 1
    if [[ -t 0 ]]; then priv=(sudo); else priv=(sudo -n); fi
  fi
  command -v apt-get >/dev/null 2>&1 || return 1
  echo ">> installing python3, which the rest of this script runs on..."
  priv+=(env DEBIAN_FRONTEND=noninteractive apt-get -o APT::Sandbox::User=root
         -o DPkg::Lock::Timeout=600)
  "${priv[@]}" update -y
  "${priv[@]}" install -y python3
}

if ! find_python; then
  for arg in "$@"; do
    [[ "$arg" == --user ]] || continue
    missing=()
    for c in curl unzip git python3; do
      command -v "$c" >/dev/null 2>&1 || missing+=("$c")
    done
    [[ ${#missing[@]} -gt 0 ]] || missing=("a python3 of 3.6 or later")
    echo "!! --user needs these on PATH first (it cannot install packages): ${missing[*]}" >&2
    exit 2
  done
  if [[ $# -gt 0 ]] || ! install_python || ! find_python; then
    echo "!! no working python 3.6 or later found (tried python3, python, py), so no tool was" >&2
    echo "!! installed. Install python3 and re-run." >&2
    exit 2
  fi
fi

# The bootstrap.py this launcher was released with, by its sha256 (scripts/bootstrap-digests.py
# writes it). Evaluated by another script, or under a BASH_SOURCE or $0 that is not this file,
# HERE can be anybody's folder, so nothing found there is run on the strength of its name.
# The python that was found does the check, so no sha256sum is needed, and it runs the very
# bytes it checked. They are compared with LF line endings, whatever the checkout has.
RELEASED="e7cd6f6f91d1b9363a5823d1b3dc2a69dae47af3f7d2c2f339198d691b200829"
RUN="import hashlib, sys; path, want = sys.argv[1:3]; data = open(path, 'rb').read().replace(b'\r\n', b'\n'); hashlib.sha256(data).hexdigest() == want or (sys.stderr.write('!! ' + ascii(path) + ' is not the bootstrap.py this launcher was released with, so it was not run.\n!! Reinstall the gizmoduck plugin. After a change in a clone, run scripts/bootstrap-digests.py.\n'), sys.exit(2)); sys.argv[:3] = [path]; __file__ = path; exec(compile(data, path, 'exec'))"

# The `+` form is for bash before 4.4, where an empty "$@" is unset.
"$PY" -I -c "$RUN" "$HERE/bootstrap.py" "$RELEASED" --shell bash -- ${1+"$@"}
