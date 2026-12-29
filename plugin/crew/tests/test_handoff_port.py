"""CLDDEV-335: the handoff hooks' two routes. crew_handoff_read.py and
crew_handoff_write.py do the work; the .sh keeps its own for a host where no
python can run. The same event through both leaves the same files."""
import json
import os
import re
import subprocess
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures

SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access
BASH = crew_fixtures.resolve_bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="bash not installed - the handoff hooks were NOT run")
ROUTES = ("python", "shell")


def _git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _project(base):
    root = base / "repo"
    (root / ".crew").mkdir(parents=True)
    (root / ".work").mkdir()
    _git(root, "init", "-q")
    (root / "tracked.txt").write_text("one\n", encoding="utf-8")
    _git(root, "add", "tracked.txt")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-qm", "c")
    (root / "tracked.txt").write_text("two\n", encoding="utf-8")
    (root / "untracked.txt").write_text("new\n", encoding="utf-8")
    (root / ".crew" / "config.json").write_text("{}", encoding="utf-8")
    return root


def _hook(route, name, root, payload):
    home = root.parent / "home"
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), CLAUDE_PROJECT_DIR=str(root))
    env.pop("CREW_PYTHON", None)
    if route == "shell":
        env.update(crew_fixtures.no_working_python(root.parent / "nopy"))
    done = subprocess.run([BASH, os.path.join(SCRIPTS, f"{name}.sh").replace("\\", "/")], cwd=str(root), env=env,
                          input=json.dumps(payload).encode("utf-8"), capture_output=True, check=False, timeout=120)
    assert (done.returncode, done.stdout) == (0, b""), done.stderr
    return done


def _age(path, days):
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))


def _skeleton(route, tmp_path, index):
    root = _project(tmp_path / route)
    if index is not None:
        (root / ".work" / "INDEX.md").write_bytes(index)
    # No trigger and no transcript: all the shell route can see of a payload.
    _hook(route, "handoff-write", root, {"hook_event_name": "PreCompact", "session_id": "s1"})
    body = (root / ".work" / "HANDOFF.md").read_bytes()
    # Each route has its own fixture repo, so its own commit sha.
    body = re.sub(rb"head: [0-9a-f]+\n", b"head: X\n", body)
    return re.sub(rb"written: \S+ ", b"written: X ", body)


@pytest.mark.parametrize("index", [
    None, b"# nothing open\n", b"".join(b"T-%d | open | x\n" % n for n in range(7)) + b"T-9 | open | last",
    b"| T | status |\r\nT-1 | open | x\r\nT-2 | open | y\r\n",
], ids=["no-index", "none-open", "more-than-five", "crlf-index"])
def test_both_routes_write_the_same_skeleton(tmp_path, index):
    python, shell = (_skeleton(route, tmp_path, index) for route in ROUTES)

    assert python == shell
    assert b"untracked.txt\n" in python
    if os.name == "nt" or b"\r" not in (index or b""):
        assert b"\r" not in python


@pytest.mark.parametrize("route", ROUTES)
def test_a_handoff_that_cannot_be_written_is_reported(tmp_path, route):
    root = _project(tmp_path)
    (root / ".work" / "HANDOFF.md").mkdir()

    done = _hook(route, "handoff-write", root, {"hook_event_name": "PreCompact", "session_id": "s1"})

    assert b".work/HANDOFF.md: Is a directory" in done.stderr


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("taken", [".crew/transcripts", ".work"])
def test_a_directory_that_cannot_be_made_is_reported(tmp_path, route, taken):
    root = _project(tmp_path)
    if taken == ".work":
        (root / ".work").rmdir()
    (root / taken).write_text("a file", encoding="utf-8")

    done = _hook(route, "handoff-write", root, {"hook_event_name": "PreCompact", "session_id": "s1"})

    assert b"mkdir: " in done.stderr and taken.encode() in done.stderr, done.stderr


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("marker", [".handoff-requested-nosession", ".deploy-in-flight"])
def test_a_marker_that_cannot_be_removed_is_reported(tmp_path, route, marker):
    root = _project(tmp_path)
    (root / ".crew" / marker).mkdir()

    done = _hook(route, "handoff-read", root, {"hook_event_name": "SessionStart", "source": "startup"})

    assert b"rm: cannot remove" in done.stderr and marker.encode() in done.stderr, done.stderr


def test_the_python_route_copies_the_transcript_and_keeps_five(tmp_path):
    root = _project(tmp_path)
    copies = root / ".crew" / "transcripts"
    copies.mkdir()
    for number in range(6):
        (copies / f"old-{number}.jsonl").write_text("x", encoding="utf-8")
        _age(copies / f"old-{number}.jsonl", 10 - number)
    transcript = root.parent / "t.jsonl"
    transcript.write_bytes(b'{"a":"\xc3\xa9"}\r\n')

    _hook("python", "handoff-write", root, {"hook_event_name": "PreCompact", "session_id": "s1",
                                            "trigger": "manual", "transcript_path": str(transcript),
                                            "cwd": str(root)})

    names = sorted(os.listdir(copies))
    (new,) = [n for n in names if re.fullmatch(r"\d{8}-\d{6}-manual\.jsonl", n)]
    assert names == sorted([new] + [f"old-{n}.jsonl" for n in (2, 3, 4, 5)])
    assert (copies / new).read_bytes() == transcript.read_bytes()


def test_the_python_route_drops_every_record_when_the_session_is_unreadable(tmp_path):
    root = _project(tmp_path)
    records = root / ".git" / "crew"
    records.mkdir()
    (records / "precompact-a.json").write_text("{}", encoding="utf-8")
    (records / "precompact-b.json").write_text("{}", encoding="utf-8")

    _hook("python", "handoff-write", root, {"hook_event_name": "PreCompact"})

    assert not list(records.glob("precompact-*.json"))


def test_the_python_route_marks_a_record_it_cannot_remove(tmp_path):
    root = _project(tmp_path)
    records = root / ".git" / "crew"
    (records / "precompact-s1.json" / "keep").mkdir(parents=True)

    _hook("python", "handoff-write", root, {"hook_event_name": "PreCompact", "session_id": "s1"})

    assert (records / "precompact-s1.stuck").is_file()


def _markers(route, tmp_path):
    root = _project(tmp_path / route)
    crew = root / ".crew"
    for name, days in ((".handoff-requested", 0), (".autoclear-sent", 0), (".deploy-in-flight", 0),
                       (".handoff-requested-nosession", 0), (".wrapup-escalated-nosession", 0),
                       (".autoclear-sent-old", 9), (".wrapup-escalated-old", 9),
                       (".handoff-requested-recent", 7), (".unrelated-old", 30)):
        (crew / name).write_text("", encoding="utf-8")
        _age(crew / name, days)
    # A payload with no session id keys as `nosession` on both routes.
    _hook(route, "handoff-read", root, {"hook_event_name": "SessionStart", "source": "startup"})
    return sorted(os.listdir(crew))


def test_both_routes_reset_the_same_markers(tmp_path):
    python, shell = (_markers(route, tmp_path) for route in ROUTES)

    assert python == shell == [".handoff-requested-recent", ".unrelated-old", "config.json"]


def test_the_python_route_resets_the_payloads_session_and_no_other(tmp_path):
    root = _project(tmp_path)
    crew = root / ".crew"
    for key in ("a_b", "other"):
        for prefix in (".handoff-requested-", ".autoclear-sent-", ".wrapup-escalated-"):
            (crew / (prefix + key)).write_text("", encoding="utf-8")

    _hook("python", "handoff-read", root, {"hook_event_name": "SessionStart", "session_id": "a b",
                                           "cwd": str(root)})

    assert sorted(os.listdir(crew)) == [".autoclear-sent-other", ".handoff-requested-other",
                                        ".wrapup-escalated-other", "config.json"]
