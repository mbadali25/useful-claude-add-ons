#!/usr/bin/env bash
# localgpu bootstrap (POSIX side). Twin of bootstrap.ps1 - same six steps, same order,
# same flag names and meanings. Idempotent: every step detects before it acts and
# reports "already installed" rather than reinstalling.
#
# What it stands up:
#   * an Ollama server on http://127.0.0.1:11434
#   * a Python venv at $LOCALGPU_HOME/venv with numpy (plus mcp/requirements.txt)
#   * the embedding model nomic-embed-text and the chat model
#     qwen2.5-coder:7b-instruct-q4_K_M
#   * OLLAMA_MAX_LOADED_MODELS=1, persistently, so two models never share the VRAM
#
# The six steps, in this order:
#   1. NVIDIA driver present, and report the compute capability
#   2. Ollama installed
#   3. venv + numpy
#   4. both models pulled
#   5. VRAM discipline env var
#   6. VERIFY - a real embed request, then 'ollama ps' proving GPU and not CPU offload
#
# Step 6 is the point of the whole script. On a Blackwell card (sm_120: the RTX 50xx
# series) an Ollama built against a CUDA runtime older than 12.8 has no kernel for the
# architecture and silently runs the model on the CPU instead. Everything still
# "works" - it is just an order of magnitude slower - so this script fails loudly on
# that rather than printing a green tick.
#
# Usage: ./bootstrap.sh [options]
#   --yes                 assume yes to every prompt (unattended)
#   --dry-run             print what each step would do, change nothing
#   --skip-models         skip step 4 (and the chat-model half of step 6)
#   --verify-only         run steps 1 and 6 only - no installing, no writing
#   --install-root <dir>  override $LOCALGPU_HOME
#   --help                print this usage and exit
#
# Install root: $LOCALGPU_HOME. Defaults to ~/.local/share/localgpu on real POSIX, but
# to %LOCALAPPDATA%/localgpu (the SAME root bootstrap.ps1 uses) when this is Git Bash or
# MSYS on Windows - both are reachable there, and picking the POSIX one unconditionally
# is exactly what split an install in two (T-0002). Index artifacts live under
# $LOCALGPU_HOME/index, the venv under $LOCALGPU_HOME/venv.
#
# The steps themselves are in bootstrap.py, beside this file, for both launchers. This
# finds that file and a python, and says so when either is missing. --help prints the
# lines above down to its own option, so they stay lines 2 to 34.

set -uo pipefail

fail() {
  printf '\n\033[31mFAIL: %s\033[0m\n' "$1" >&2
  shift
  printf '      %s\n' "$@" >&2
  printf '\n' >&2
  exit 1
}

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
if [ -z "$SELF" ] || [ ! -f "$SELF" ]; then
  fail "bootstrap.sh has to be run as a file, not piped into bash." \
       "Run it from an installed copy of the localgpu plugin."
fi
case "$SELF" in */*) ;; *) SELF="./$SELF" ;; esac
# One link at a time: `readlink -f` is missing from older macOS.
while [ -L "$SELF" ]; do
  LINK=$(readlink "$SELF") || break
  case "$LINK" in /*) SELF="$LINK" ;; *) SELF="${SELF%/*}/$LINK" ;; esac
done
# `pwd -W` gives the C:/ form, which a native python opens. No other bash has -W.
HERE=$(CDPATH='' cd -- "${SELF%/*}/" 2>/dev/null && { pwd -W 2>/dev/null || pwd; })
if [ -z "$HERE" ] || [ ! -f "$HERE/bootstrap.py" ]; then
  fail "bootstrap.py is not beside this script (looked in '$HERE'), so nothing was done." \
       "Reinstall the localgpu plugin."
fi

# Started, not only found: on Windows `python3` can be a stub that offers the Store. The
# answer is where it really is, and that is run. -I on every run: without it python would
# import a module from the directory this is run in.
PY=""
for candidate in python3 python py; do
  while IFS= read -r FOUND; do
    # A relative or empty PATH entry finds a program in the current directory.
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
  fail "No usable Python found: tried python3, then python, then py." \
       "Nothing was done. The steps are written in Python, and step 3 needs 3.9 or newer." \
       "" \
       "Install Python 3.9+ (on Debian/Ubuntu: 'sudo apt install python3 python3-venv')" \
       "and re-run. Note that Git Bash on Windows ships without python3 - on Windows," \
       "install it from https://www.python.org/downloads/ first."
fi

# Whether there is somebody to ask. A Windows python cannot tell in Git Bash's own window.
TTY=()
[ -t 0 ] && TTY=(--tty)

# The bootstrap.py this launcher was released with, by its sha256 (scripts/bootstrap-digests.py
# writes it). Evaluated by another script, or under a BASH_SOURCE or $0 that is not this file,
# HERE can be anybody's folder, so nothing found there is run on the strength of its name.
# The python that was found does the check, so no sha256sum is needed, and it runs the very
# bytes it checked. They are compared with LF line endings, whatever the checkout has.
RELEASED="47c6f7cb091873444328f4c9c509f410dedc8c62243e78892dcba5b8536dd9ec"
RUN="import hashlib, sys; path, want = sys.argv[1:3]; data = open(path, 'rb').read().replace(b'\r\n', b'\n'); hashlib.sha256(data).hexdigest() == want or (sys.stderr.write('\nFAIL: ' + ascii(path) + ' is not the bootstrap.py this launcher was released with, so it was not run.\n      Reinstall the localgpu plugin. After a change in a clone, run scripts/bootstrap-digests.py.\n\n'), sys.exit(1)); sys.argv[:3] = [path]; __file__ = path; exec(compile(data, path, 'exec'))"

# The `+` forms are for bash before 4.4, where an empty array is unset.
"$PY" -I -c "$RUN" "$HERE/bootstrap.py" "$RELEASED" --shell bash ${TTY[@]+"${TTY[@]}"} -- ${1+"$@"}
