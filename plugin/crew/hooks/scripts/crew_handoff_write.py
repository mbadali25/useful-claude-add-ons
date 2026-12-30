"""The PreCompact half of the handoff hooks: record how the compaction started,
snapshot the transcript, and make sure a handoff exists before detail is
discarded (CLDDEV-335, ported from handoff-write.sh).

On Windows the dispatcher runs this file directly. Elsewhere, and there when
this exits non-zero, handoff-write.sh runs it with the hook payload on stdin. The
script keeps its own route for a host where no python can run this: the old
record is removed, the transcript copied and a skeleton written.

Exit 0 once the PreCompact record step is past, whatever the writes after it
did; anything else makes the shell take its own route. Prints nothing on stdout; a directory it cannot make, a
copy it cannot prune and a handoff it cannot write are said on stderr.
Standard library only; the shell starts it with `-I -X utf8`, so it puts its
own directory on sys.path.
"""

import glob
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import crew_common  # noqa: E402  pylint: disable=wrong-import-position
import crew_handoff_read  # noqa: E402  pylint: disable=wrong-import-position

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
KEEP = 5  # crew_state.CONTEXT_KEEP_TRANSCRIPTS
HANDOFF = os.path.join(".work", "HANDOFF.md")  # crew_state.CONTEXT_HANDOFF_PATH
_SESSION = re.compile(rb'.*"session_id"[ \t\r\f\v]*:[ \t\r\f\v]*"([^"]*)"')
_GOAL = re.compile(r"resume: /crew:autopilot --goal [a-z0-9][a-z0-9-]{0,63}\Z")
# The floor `_common.sh`'s crew_py_strict holds the claim and the record to.
_STRICT = sys.version_info >= (3, 8)


def config_file():
    """The repo config this compaction is judged by, or None when the repo has
    none. `.crew/crew.json` alone is enough for the PreCompact record
    (/crew:migrate may retire config.json). L-0680: a linked worktree with no
    config of its own reads the main checkout's; `unknown` reads only its own."""
    directory, source, _detail = crew_common.repo_config_dir(".")
    if source == crew_common.SOURCE_MAIN:
        found = any(os.path.isfile(os.path.join(directory, name)) for name in crew_common.CONFIG_NAMES)
    else:
        found = os.path.isfile(".crew/config.json") or os.path.isfile(".crew/crew.json")
    return os.path.join(directory, "config.json") if found else None


def claim(raw):
    """(emit, token): event_claim.py lets one writer have this PreCompact. A
    claim that cannot be decided writes."""
    if not _STRICT:
        return True, ""
    try:
        import event_claim  # pylint: disable=import-outside-toplevel
        return event_claim.decide(os.path.abspath("."), "handoff-write", raw, "sh")
    except Exception:  # pylint: disable=broad-except
        return True, ""


def claim_sent(token):
    if not token:
        return
    try:
        import event_claim  # pylint: disable=import-outside-toplevel
        event_claim.mark_sent(token)
    except Exception:  # pylint: disable=broad-except
        pass


def drop_previous_record(raw):
    """T-0006: this session's earlier PreCompact record goes first, so a compact
    whose own record never lands cannot inherit an earlier `manual`. A payload
    whose session id cannot be read removes every record. T-0042: a record that
    cannot be removed is marked stuck, so `decide` refuses it."""
    session = ""
    for line in raw.split(b"\n"):
        found = _SESSION.match(line)
        if found:
            session = found.group(1).decode("utf-8", "replace")
            break
    common = crew_common.git_out(".", "rev-parse", "--git-common-dir")
    directory = f"{common}/crew" if common else ".work/crew"
    if not session:
        for path in glob.glob(os.path.join(glob.escape(directory), "precompact-*.json")):
            crew_handoff_read.remove(path, say=False)
        return
    key = re.sub(r"[^A-Za-z0-9_-]", "_", session)[:100]
    record = f"{directory}/precompact-{key}.json"
    crew_handoff_read.remove(record, say=False)
    if os.path.lexists(record):
        try:
            with open(f"{directory}/precompact-{key}.stuck", "wb"):
                pass
        except OSError:
            pass


def record(raw):
    """T-0006: note how this compaction started, keyed on the session. Best
    effort: no record means the compact waits, which is the safe side."""
    if not _STRICT:
        return
    try:
        try:
            payload = json.loads(raw.decode("utf-8-sig", "replace")) if raw.strip() else {}
        except ValueError:
            payload = {}
        import crew_context  # pylint: disable=import-outside-toplevel
        import crew_resume  # pylint: disable=import-outside-toplevel
        crew_resume.write_precompact_record(crew_context.find_root("."), payload)
    except Exception:  # pylint: disable=broad-except
        pass


def _mtime(path):
    try:
        return os.lstat(path).st_mtime_ns
    except OSError:
        return 0


def copy_transcript(transcript, trigger):
    """Copy the transcript and keep the newest KEEP copies. False when the copy
    did not land."""
    if not os.path.isfile(transcript):
        return True
    dest = f".crew/transcripts/{time.strftime('%Y%m%d-%H%M%S')}-{trigger or 'auto'}.jsonl"
    try:
        with open(transcript, "rb") as source:
            mode = stat.S_IMODE(os.fstat(source.fileno()).st_mode)
            handle = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), mode)
            with os.fdopen(handle, "wb") as out:
                shutil.copyfileobj(source, out)
    except (OSError, ValueError):
        pass
    landed = os.path.isfile(dest)
    copies = [p for p in glob.glob(os.path.join(".crew", "transcripts", "*.jsonl")) if not os.path.isdir(p)]
    copies.sort(key=lambda p: (-_mtime(p), p))  # `ls -1t`: newest first, ties by name
    for old in copies[KEEP:]:
        crew_handoff_read.remove(old)
    return landed


def _git(*args):
    """git's stdout bytes whatever its exit status, b"" when it cannot run."""
    try:
        done = subprocess.run([crew_common.require_tool("git"), *args], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return b""
    return done.stdout


def _head(data, count):
    return b"".join(line + b"\n" for line in data.split(b"\n")[:-1][:count])


def goal_line():
    """T-0056: while exactly one autopilot goal runs here, the skeleton names
    it. Only crew_autopilot's exact goal line is taken; anything else is ""."""
    try:
        done = subprocess.run([sys.executable, "-B", os.path.join(SCRIPTS, "crew_autopilot.py"),
                               "handoff-resume", "--root", "."],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    line = done.stdout.split(b"\n")[0].replace(b"\r", b"").decode("utf-8", "replace")
    return line if _GOAL.match(line) else ""


def _open_rows():
    """Up to five open rows of .work/INDEX.md, or `(none recorded)`."""
    try:
        with open(".work/INDEX.md", "rb") as handle:
            lines = handle.read().split(b"\n")
    except OSError:
        lines = []
    rows = [line for line in lines if b"| open |" in line][:5]
    if os.name == "nt":  # Git Bash's grep reads text: the CR of a CRLF index goes
        rows = [row.rstrip(b"\r") for row in rows]
    return b"".join(row + b"\n" for row in rows) or b"(none recorded)\n"


def skeleton(trigger, goal):
    """The factual handoff, written from the repo and not from memory."""
    parts = [
        b"# Handoff\n",
        f"written: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} "
        f"(auto, at {trigger or 'auto'} compact)\n".encode("utf-8", "surrogateescape"),
        b"branch: " + _git("rev-parse", "--abbrev-ref", "HEAD").rstrip(b"\n") + b"\n",
        b"head: " + _git("rev-parse", "--short", "HEAD").rstrip(b"\n") + b"\n",
        f"{goal}\n".encode("utf-8") if goal else b"",
        b"\n## Changed files\n",
        _head(_git("diff", "--name-only", "HEAD"), 30),
        _head(_git("ls-files", "--others", "--exclude-standard"), 10),
        b"\n## Open tickets\n",
        _open_rows(),
        b"\n## Next action\n",
        b"UNKNOWN - this skeleton was written automatically at compaction.\n",
        b"Verify against the diff before continuing.\n",
    ]
    return b"".join(parts)


def write_skeleton(trigger):
    """Write the skeleton only when no handoff exists. False when it did not land.

    The file is created before git is asked for untracked files, as the shell's
    redirect did: where `.work/` is not ignored the skeleton lists itself."""
    if os.path.isfile(HANDOFF):
        return True
    goal = goal_line()
    try:
        with open(HANDOFF, "wb") as handle:
            handle.write(skeleton(trigger, goal))
    except OSError as error:
        # The shell's redirect said why on stderr; so does this route.
        reason = "Is a directory" if os.path.isdir(HANDOFF) else error.strerror
        print(f".work/HANDOFF.md: {reason}", file=sys.stderr)
    return os.path.isfile(HANDOFF)


def save(config, raw, token):
    """The transcript copy and the skeleton, then the claim. A crew.json-only
    repo gets neither: the record is all this hook does there. A write that did
    not land leaves the claim unmarked, so a later run can take over."""
    landed = True
    if os.path.isfile(config):
        for directory in (".crew/transcripts", ".work"):
            try:
                os.makedirs(directory, exist_ok=True)
            except OSError as error:
                reason = "File exists" if os.path.exists(directory) else error.strerror
                print(f"mkdir: cannot create directory '{directory}': {reason}", file=sys.stderr)
        trigger = crew_handoff_read.field(raw, "trigger")
        copied = copy_transcript(crew_handoff_read.field(raw, "transcript_path"), trigger)
        landed = write_skeleton(trigger) and copied
    if landed:
        claim_sent(token)


def main():
    raw = sys.stdin.buffer.read()
    if not crew_handoff_read.enter(raw):
        return 0
    config = config_file()
    if config is None:
        return 0
    emit, token = claim(raw)
    if not emit:
        return 0
    drop_previous_record(raw)
    record(raw)
    try:
        save(config, raw, token)
    except Exception:  # pylint: disable=broad-except
        pass  # the shell's route would drop the record just written
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
