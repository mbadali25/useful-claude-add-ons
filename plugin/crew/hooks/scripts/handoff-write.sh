#!/usr/bin/env bash
. "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
# PreCompact hook. Snapshots the transcript and makes sure a handoff exists
# before compaction discards detail.
# The work is in crew_handoff_write.py (CLDDEV-335): the one-writer claim, the
# T-0006 record, the transcript copy and the skeleton. Everything below that
# call is the route for a host where no python can run it: it writes no record
# and claims nothing. crew_py_strict first, because the claim and the record
# need a proved python 3.8; crew_py's answer still copies and writes.
INPUT=$(cat)
if { HANDOFF_PY=$(crew_py_strict) || HANDOFF_PY=$(crew_py); } && [ -n "$HANDOFF_PY" ]; then
  printf '%s' "$INPUT" | "$HANDOFF_PY" -I -X utf8 "$(crew_native_path "$(dirname "${BASH_SOURCE[0]}")/crew_handoff_write.py")" && exit 0
fi
read_json() { crew_json_field "$INPUT" "$1"; }
TRANSCRIPT=$(read_json transcript_path); TRIGGER=$(read_json trigger); CWD=$(read_json cwd)
cd "${CWD:-${CLAUDE_PROJECT_DIR:-.}}" 2>/dev/null || exit 0
# .crew/crew.json alone is enough for the T-0006 PreCompact record below
# (/crew:migrate may retire .crew/config.json); the transcript copy and the
# skeleton handoff further down still need .crew/config.json, as before.
# L-0680: the repo config is the resolved one (_common.sh's crew_repo_config_dir,
# T-0096): a linked worktree with none of its own reads the main checkout's; own
# files win whole; `unknown` reads only the own .crew/. The transcripts, the
# record and the handoff skeleton are still written here, in this checkout.
crew_repo_config_dir .
CREW_CFG="$CREW_CFG_DIR/config.json"
# Own or unknown, the resolved directory IS this checkout's .crew/, so that
# branch keeps the literal gate (tests/sabotage_resume.py anchors on its text).
if [ "$CREW_CFG_SOURCE" = main ]; then
  [ -f "$CREW_CFG" ] || [ -f "$CREW_CFG_DIR/crew.json" ] || exit 0
else
  [ -f .crew/config.json ] || [ -f .crew/crew.json ] || exit 0
fi

# T-0006: the previous record for this session is removed FIRST, in plain
# shell, so a compact whose own record never lands (no python here) cannot
# inherit an earlier `manual`: a SessionStart `compact` auto-resumes only after
# a typed /compact. The session id is read with sed because python is what is
# missing; an unreadable one removes every record.
PRECOMPACT_SID=$(printf '%s' "$INPUT" | sed -n 's/.*"session_id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)
PRECOMPACT_KEY="${PRECOMPACT_SID//[^A-Za-z0-9_-]/_}"
PRECOMPACT_KEY="${PRECOMPACT_KEY:0:100}"
PRECOMPACT_COMMON=$(git rev-parse --git-common-dir 2>/dev/null)
PRECOMPACT_DIR="${PRECOMPACT_COMMON:+$PRECOMPACT_COMMON/crew}"
PRECOMPACT_DIR="${PRECOMPACT_DIR:-.work/crew}"
if [ -n "$PRECOMPACT_KEY" ]; then
  rm -f "$PRECOMPACT_DIR/precompact-$PRECOMPACT_KEY.json" 2>/dev/null
  # T-0042: a record rm could not remove says nothing about THIS compact.
  # Mark it, so decide refuses it even when python never runs to try again.
  if [ -e "$PRECOMPACT_DIR/precompact-$PRECOMPACT_KEY.json" ] || [ -L "$PRECOMPACT_DIR/precompact-$PRECOMPACT_KEY.json" ]; then
    { : > "$PRECOMPACT_DIR/precompact-$PRECOMPACT_KEY.stuck"; } 2>/dev/null
  fi
else
  rm -f "$PRECOMPACT_DIR"/precompact-*.json 2>/dev/null
fi
# A crew.json-only repo: removing the old record is all this route does there.
[ -f "$CREW_CFG" ] || exit 0

mkdir -p .crew/transcripts .work || for d in .crew/transcripts .work; do
  [ -d "$d" ] || echo "mkdir: cannot create directory '$d'" >&2
done
if [ -f "$TRANSCRIPT" ]; then
  DEST=".crew/transcripts/$(date +%Y%m%d-%H%M%S)-${TRIGGER:-auto}.jsonl"
  cp "$TRANSCRIPT" "$DEST" 2>/dev/null
  KEEP=5    # crew_state.CONTEXT_KEEP_TRANSCRIPTS
  ls -1t .crew/transcripts/*.jsonl 2>/dev/null | tail -n +$((KEEP+1)) | xargs -r rm -f
fi

HANDOFF=".work/HANDOFF.md"    # crew_state.CONTEXT_HANDOFF_PATH

# If no handoff exists, write a factual skeleton from the repo, not from memory.
if [ ! -f "$HANDOFF" ]; then
  {
    echo "# Handoff"
    echo "written: $(date -u +%Y-%m-%dT%H:%M:%SZ) (auto, at ${TRIGGER:-auto} compact)"
    echo "branch: $(git rev-parse --abbrev-ref HEAD 2>/dev/null)"
    echo "head: $(git rev-parse --short HEAD 2>/dev/null)"
    echo
    echo "## Changed files"
    git diff --name-only HEAD 2>/dev/null | head -30
    git ls-files --others --exclude-standard 2>/dev/null | head -10
    echo
    echo "## Open tickets"
    grep -m5 '| open |' .work/INDEX.md 2>/dev/null || echo "(none recorded)"
    echo
    echo "## Next action"
    echo "UNKNOWN - this skeleton was written automatically at compaction."
    echo "Verify against the diff before continuing."
  } > "$HANDOFF" 2>/dev/null
fi
exit 0
