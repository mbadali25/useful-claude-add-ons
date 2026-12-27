#!/usr/bin/env bash
# Render every .mmd under a directory to PNG + SVG. Skips unchanged sources.
# Usage: render.sh [dir] [--force] [--png-only|--svg-only]
# The work is render_diagrams.py, beside this file. This finds that file and a
# python, says so when either is missing, and answers what only bash can: which
# mmdc it would run, and where a Git Bash path such as /tmp/x really is.
set -uo pipefail

SELF="$0"
case "${OSTYPE:-}" in msys*|cygwin*) SELF="${SELF//\\//}" ;; esac
case "$SELF" in */*) ;; *) SELF="./$SELF" ;; esac
# One link at a time: `readlink -f` is missing from older macOS.
while [ -L "$SELF" ]; do
  LINK=$(readlink "$SELF") || break
  case "$LINK" in /*) SELF="$LINK" ;; *) SELF="${SELF%/*}/$LINK" ;; esac
done

# A directory as a native python opens it. Only Git Bash's pwd has -W (C:/ form).
native_dir() { CDPATH='' cd -- "$1" >/dev/null 2>&1 && { pwd -W 2>/dev/null || pwd; }; }

HERE=$(native_dir "${SELF%/*}/")
if [ ! -f "$HERE/render_diagrams.py" ]; then
  echo "render.sh: render_diagrams.py is not beside this script (looked in '$HERE') - nothing was rendered. Reinstall the crew plugin." >&2
  exit 1
fi

# Started, not only found: on Windows `python3` can be a stub that offers the
# Store. -I: PYTHONPATH must not load modules out of the repo being rendered.
PY=""
for candidate in python3 python py; do
  if "$candidate" -I -c 'import sys; sys.exit(sys.version_info < (3, 6))' >/dev/null 2>&1 </dev/null; then
    PY="$candidate"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "render.sh: no working python 3.6 or later found (tried python3, python, py) - nothing was rendered. Install one, or run this from a shell that has it." >&2
  exit 1
fi

unset CREW_RENDER_BASH CREW_RENDER_DIR CREW_RENDER_NO_PATHCONV CREW_RENDER_ARG_CONV_EXCL
CREW_RENDER_MMDC=$(type -P mmdc) || CREW_RENDER_MMDC=""
export CREW_RENDER_MMDC

case "${OSTYPE:-}" in
  msys*|cygwin*)
    CREW_RENDER_BASH="$(native_dir "${BASH%/*}/")/${BASH##*/}"
    export CREW_RENDER_BASH
    # Only the directory can start with a slash. Empty means there is none.
    for arg in "$@"; do
      case "$arg" in
        /*) CREW_RENDER_DIR=$(native_dir "$arg"); export CREW_RENDER_DIR; break ;;
      esac
    done
    # Python gets the arguments as typed, and gives mmdc the caller's settings.
    [ -n "${MSYS_NO_PATHCONV+set}" ] && export CREW_RENDER_NO_PATHCONV="$MSYS_NO_PATHCONV"
    [ -n "${MSYS2_ARG_CONV_EXCL+set}" ] && export CREW_RENDER_ARG_CONV_EXCL="$MSYS2_ARG_CONV_EXCL"
    export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'
    ;;
esac
exec "$PY" -I "$HERE/render_diagrams.py" "$@"
