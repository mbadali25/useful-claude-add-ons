#!/usr/bin/env bash
# Read-only section and placeholder report. Usage: bash claude-md-audit.sh [path/to/CLAUDE.md]
set -uo pipefail

SELF="$0"
case "${OSTYPE:-}" in msys*|cygwin*) SELF="${SELF//\\//}" ;; esac
case "$SELF" in */*) DIR="${SELF%/*}/" ;; *) DIR="./" ;; esac
HERE=$(CDPATH='' cd -- "$DIR" && pwd) || exit 1

PY=$(command -v python3 2>/dev/null || command -v python 2>/dev/null || command -v py 2>/dev/null) || PY=""
if [ -z "$PY" ]; then
  echo "claude-md-audit: no python found (tried python3, python, py) - cannot audit CLAUDE.md. Install Python or run from a shell that has it." >&2
  exit 1
fi
if [ ! -f "$HERE/claude_md_audit.py" ]; then
  echo "claude-md-audit: claude_md_audit.py is not beside this script (looked in '$HERE'). Reinstall the crew plugin." >&2
  exit 1
fi

# Keep the caller's spelling and pwd's /c/... form for the report. Native
# Python also needs paths it can open, even with MSYS conversion disabled.
TARGET="${1:-CLAUDE.md}"
IS_FILE=0
[ -f "$TARGET" ] && IS_FILE=1
FILE="$TARGET"
NATIVE="$HERE"
case "${OSTYPE:-}" in
  msys*|cygwin*)
    NATIVE=$(CDPATH='' cd -- "$HERE" && { pwd -W 2>/dev/null || pwd; }) || exit 1
    case "$TARGET" in
      /*)
        # pwd -W also resolves MSYS mounts such as /tmp. If the directory
        # does not exist, pass an empty path for the MISSING report.
        if PARENT=$(CDPATH='' cd -- "${TARGET%/*}/" 2>/dev/null && { pwd -W 2>/dev/null || pwd; }); then
          FILE="$PARENT/${TARGET##*/}"
        else
          FILE=""
        fi
        ;;
    esac
    export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'
    ;;
esac
# This bash's own wording for a bad number ("integer [expression ]expected"),
# which the report repeats when the file cannot be read.
NONE=""
NAN=$([ "$NONE" -gt 0 ] 2>&1) || :
NAN=${NAN##*"[: : "}

# Python startup can coerce LC_CTYPE and ignores SIGPIPE itself, so measure
# both here. Only grep knows whether it treats a stray byte as a bad character
# in the caller's locale: it then withholds the line. (bash's own idea of the
# locale differs from grep's on Git Bash.)
BYTE=$'\200'
UTF8=0
[ "$(printf '%s\n' "$BYTE" | grep '^' 2>/dev/null)" = "$BYTE" ] || UTF8=1
# grep before 3.5 prints its binary-file notice on stdout, later ones on
# stderr. Git for Windows has shipped both, so ask the grep that is here.
NOTICE=$(printf 'x\0\n' | grep x 2>/dev/null)
NOTICE_STDOUT=0
[ -n "$NOTICE" ] && NOTICE_STDOUT=1
PIPE_IGNORED=0
[ -n "$(trap -p PIPE)" ] && PIPE_IGNORED=1
exec "$PY" -I "$NATIVE/claude_md_audit.py" "$FILE" "$TARGET" \
  "$HERE/../repo-claude-template.md" "$0" "$NAN" "$UTF8" "$IS_FILE" "$PIPE_IGNORED" \
  "$NOTICE_STDOUT"
