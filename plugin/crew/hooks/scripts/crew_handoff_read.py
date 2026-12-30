"""The SessionStart half of the handoff hooks: reset THIS session's
once-per-session markers, and nobody else's (CLDDEV-335, ported from
handoff-read.sh). The handoff note itself is printed by crew_context.py.

On Windows the dispatcher runs this file directly. Elsewhere, and there when
this exits non-zero, handoff-read.sh runs it with the hook payload on stdin, and
does the same reset itself when no python can run it.

Always exit 0 when the reset ran. Standard library only; the shell starts it
with `-I -X utf8`, so it puts its own directory on sys.path.
"""

import json
import os
import stat
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import crew_autocycle  # noqa: E402  pylint: disable=wrong-import-position
import crew_common  # noqa: E402  pylint: disable=wrong-import-position

# Per-session markers that a cleared session leaves behind: its id is gone for good.
_AGED = (".handoff-requested-", ".autoclear-sent-", ".wrapup-escalated-")
# `find -mtime +7`: the age in whole days is more than 7.
_AGED_SECONDS = 8 * 24 * 60 * 60


def field(raw, name):
    """One top-level payload field as text, as `_common.sh`'s crew_json_field
    hands it to the shell: "" when the payload cannot be read."""
    try:
        value = json.loads(raw.decode("utf-8", "surrogateescape")).get(name, "")
    except (ValueError, AttributeError, RecursionError):
        return ""
    return str(value).replace("\0", "").rstrip("\n")


def _native(path):
    """`path` as this interpreter can open it. Git Bash's `cd` also takes
    `/c/x`; native Windows python does not."""
    if os.name != "nt" or os.path.isdir(path) or not path.startswith("/"):
        return path
    cygpath = crew_common.resolve_tool("cygpath")
    if cygpath is None:
        return path
    done = subprocess.run([cygpath, "-w", "--", path], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=5, check=False,
                          stdin=subprocess.DEVNULL)
    return done.stdout.strip() or path


def enter(raw):
    """Change to the payload's cwd, else the project directory. False when that
    fails, and then the hook does nothing."""
    target = field(raw, "cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or "."
    try:
        os.chdir(_native(target))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return True


def remove(path, say=True):
    """`rm -f`: a missing file is fine, a read-only one still goes, and a
    failure changes nothing else. `say` is off where the shell discarded rm's
    stderr."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except PermissionError as error:
        try:
            if stat.S_ISREG(os.lstat(path).st_mode):
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
                os.unlink(path)
                return
        except OSError:
            pass
        _cannot_remove(path, error, say)
    except OSError as error:
        _cannot_remove(path, error, say)


def _cannot_remove(path, error, say):
    if say:
        reason = "Is a directory" if os.path.isdir(path) else error.strerror
        print(f"rm: cannot remove '{path.replace(os.sep, '/')}': {reason}", file=sys.stderr)


def _age_out(now):
    # `find .crew` does not descend a `.crew` that is itself a symlink.
    if os.path.islink(".crew"):
        return
    try:
        names = os.listdir(".crew")
    except OSError:
        return
    for name in names:
        if not name.startswith(_AGED):
            continue
        path = os.path.join(".crew", name)
        try:
            age = now - os.lstat(path).st_mtime
        except OSError:
            continue
        if age >= _AGED_SECONDS:
            remove(path, say=False)  # `find ... 2>/dev/null`


def reset(session):
    """Re-arm this session's wrap-up gate and auto-clear claim, keyed exactly
    as context-watch.sh keys them."""
    key = crew_autocycle.session_key(session)
    for name in (f".handoff-requested-{key}", f".autoclear-sent-{key}"):
        remove(os.path.join(".crew", name))
    remove(os.path.join(".crew", f".wrapup-escalated-{key}"))  # T-0017: session_id survives /compact
    # The unkeyed names are the pre-fix layout.
    remove(os.path.join(".crew", ".handoff-requested"))
    remove(os.path.join(".crew", ".autoclear-sent"))
    _age_out(time.time())
    remove(os.path.join(".crew", ".deploy-in-flight"))  # a dead session's deploy cannot be recorded now


def main():
    raw = sys.stdin.buffer.read()
    if enter(raw):
        reset(field(raw, "session_id"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
