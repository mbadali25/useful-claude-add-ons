"""CLDDEV-335: `crew_context_watch.py entry`, the context watcher with no Git Bash
wrapper, as the hook dispatcher runs it. These hold that it leaves the same
exit status, output and files as context-watch.sh for one payload, and that
whatever it cannot reproduce ends in a status other than 0 or 2, so a
dispatcher can run the wrapper instead. The repo path holds a space, an
apostrophe and a non-ASCII letter."""
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_context_watch
import crew_fixtures
import crew_shell
from review_fixtures import init_repo

_SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access
_BASH = crew_fixtures.resolve_bash()
needs_bash = pytest.mark.skipif(_BASH is None, reason="bash not installed - the two routes were NOT compared")

ODD = "a b o'neil caf\u00e9"
MARKER = ".handoff-requested-s1"
_SENDER = """import json, os, sys
with open(".crew/asked", "w", encoding="utf-8") as out:
    json.dump([os.path.normcase(os.path.realpath(sys.argv[1])), sys.argv[2:]], out)
print(json.dumps({"systemMessage": "note"}))
"""


def _scripts(tmp_path, sender=_SENDER):
    scripts = tmp_path / "scripts"
    scripts.mkdir(parents=True)
    for name in os.listdir(_SCRIPTS):
        if name.endswith((".py", ".sh")):
            (scripts / name).write_bytes(pathlib.Path(_SCRIPTS, name).read_bytes())
    if sender is not None:
        (scripts / "crew_auto_clear.py").write_text(sender, encoding="utf-8", newline="\n")
    return scripts


def _repo(tmp_path, config='{"context": {"warnAt": 0.8}}', used=190_000):
    root = tmp_path / ODD / "repo"
    (root / ".crew").mkdir(parents=True)
    if config is not None:
        (root / ".crew" / "config.json").write_text(config, encoding="utf-8")
    record = {"type": "assistant", "message": {"model": "claude-opus-4", "usage": {
        "input_tokens": used, "cache_read_input_tokens": 0}}}
    (root.parent / "trans cript's.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    return root


def _payload(root, active=False, **extra):
    body = {"session_id": "s1", "cwd": str(root), "stop_hook_active": active,
            "transcript_path": str(root.parent / "trans cript's.jsonl")}
    body.update(extra)
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def _env(tmp_path, root):
    env = crew_fixtures.isolated_home_env(tmp_path / "home")
    env.update(CLAUDE_PROJECT_DIR=str(root), CREW_AUTOCLEAR_INHIBIT="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("CREW_PYTHON", None)
    return env


def _entry(tmp_path, root, scripts, raw, env=None):
    command = [sys.executable, "-I", "-X", "utf8", str(scripts / "crew_context_watch.py"), "entry"]
    return subprocess.run(command, cwd=str(tmp_path), env=env or _env(tmp_path, root), input=raw,
                          capture_output=True, check=False, timeout=120)


def _shell(tmp_path, root, scripts, raw, env=None):
    env = dict(env or _env(tmp_path, root))
    env["CW_HOOK"] = str(scripts / "context-watch.sh").replace("\\", "/")
    return subprocess.run([_BASH, "-c", 'exec "$BASH" "$CW_HOOK"'], cwd=str(tmp_path), env=env, input=raw,
                          capture_output=True, check=False, timeout=120)


def _state(root):
    """Every file under .crew/, times blanked."""
    found = {}
    for path in sorted((root / ".crew").glob("*")):
        data = path.read_bytes().replace(b"\r\n", b"\n")
        data = re.sub(rb"\d{4}-\d\d-\d\dT[\d:]+Z", b"TIME", data)
        found[path.name] = re.sub(rb'"requested_at": [\d.]+', b'"requested_at": T', data)
    return found


def _arrange(files):
    def make(root):
        for name in files:
            (root / ".crew" / name).write_text("{}", encoding="utf-8")
    return make


CASES = {
    "over": ({}, {}, ()),
    "under": ({"used": 10}, {}, ()),
    "rearm": ({"used": 10}, {}, (MARKER,)),
    "asked-already": ({}, {}, (MARKER,)),
    "continuation": ({}, {"active": True}, (MARKER,)),
    "continuation-no-marker": ({}, {"active": True}, ()),
    "disabled": ({"config": '{"context": {"enabled": false}}'}, {}, ()),
    "padded-false": ({"config": '{"context": {"enabled": "false ", "warnAt": 0.8}}'}, {}, ()),
    "malformed": ({"config": '{"context": null}'}, {}, ()),
    "no-config": ({"config": None}, {}, ()),
    "no-transcript": ({}, {"transcript_path": "nowhere"}, ()),
}


@needs_bash
@pytest.mark.parametrize("case", sorted(CASES))
def test_the_entry_and_the_wrapper_leave_the_same_result(case, tmp_path):
    repo, payload, files = CASES[case]
    seen = []
    for name, run in (("shell", _shell), ("entry", _entry)):
        base = tmp_path / name
        root = _repo(base, **repo)
        _arrange(files)(root)
        done = run(base, root, _scripts(base), _payload(root, **payload))
        state = _state(root)
        asked = state.pop("asked", None)
        if asked is not None:
            path, args = json.loads(asked)
            asked = (path.endswith(os.path.normcase(os.path.join(ODD, "repo"))), args)
        out = done.stdout.replace(b"\r\n", b"\n")
        seen.append((done.returncode, out, done.stderr, asked, state))

    assert seen[1] == seen[0]
    assert seen[1][0] == (2 if case == "over" else 0), seen[1]
    assert (seen[1][3] is not None) == (case in ("asked-already", "continuation")), seen[1]


@needs_bash
def test_the_real_sender_logs_the_same_refusal_on_both_routes(tmp_path):
    seen = []
    for name, run in (("shell", _shell), ("entry", _entry)):
        base = tmp_path / name
        root = _repo(base)
        _arrange((MARKER,))(root)
        machine = base / "home" / ".claude" / "crew"
        machine.mkdir(parents=True)
        (machine / "config.json").write_text(
            '{"context": {"autoClear": {"enabled": true, "method": "notify"}}}', encoding="utf-8")
        done = run(base, root, _scripts(base, sender=None), _payload(root, active=True))
        seen.append((done.returncode, done.stdout, done.stderr, _state(root)))

    assert seen[1] == seen[0]
    assert ".autoclear.log" in seen[1][3], seen[1]


def _inheriting_lane(tmp_path):
    """A linked worktree with no config of its own, and a reading over the threshold."""
    main = pathlib.Path(init_repo(tmp_path / ODD))
    (main / ".crew").mkdir()
    (main / ".crew" / "config.json").write_text('{"context": {"warnAt": 0.8}}', encoding="utf-8")
    lane = tmp_path / "lane"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", str(lane)], check=True, capture_output=True)
    (lane / ".crew").mkdir(exist_ok=True)
    record = {"type": "assistant", "message": {"model": "claude-opus-4", "usage": {
        "input_tokens": 190_000, "cache_read_input_tokens": 0}}}
    (tmp_path / "trans cript's.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    return lane


def _without_tools(tmp_path, root):
    """An environment whose PATH holds neither git nor cygpath."""
    (tmp_path / "empty").mkdir()
    env = _env(tmp_path, root)
    env = {key: value for key, value in env.items() if key.upper() != "PATH"}
    env["PATH"] = str(tmp_path / "empty")
    return env


def _git_bash_spelling(path):
    drive, rest = os.path.splitdrive(str(path))
    return f"/{drive[0].lower()}{rest}".replace("\\", "/") if drive else f"/c/no/such{path}"


def _left_to_the_wrapper(done, root):
    assert done.returncode not in (0, 2) and (done.stdout, done.stderr) == (b"", b""), done
    assert not (root / ".crew" / MARKER).exists()


def test_an_inherited_config_is_read_and_blocks(tmp_path):
    lane = _inheriting_lane(tmp_path)

    done = _entry(tmp_path, lane, _scripts(tmp_path), _payload(lane))

    assert done.returncode == 2, done


def test_no_git_on_path_is_left_to_the_wrapper(tmp_path):
    lane = _inheriting_lane(tmp_path)

    done = _entry(tmp_path, lane, _scripts(tmp_path), _payload(lane), _without_tools(tmp_path, lane))

    _left_to_the_wrapper(done, lane)


def test_a_config_that_git_cannot_place_is_left_to_the_wrapper(tmp_path):
    lane = _inheriting_lane(tmp_path)
    (lane / ".git").unlink()  # git hides it, and Windows will not open a hidden file for writing
    (lane / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")

    done = _entry(tmp_path, lane, _scripts(tmp_path), _payload(lane))

    _left_to_the_wrapper(done, lane)


def test_a_git_bash_cwd_with_no_cygpath_is_left_to_the_wrapper(tmp_path):
    root = _repo(tmp_path)
    raw = _payload(root, cwd=_git_bash_spelling(root))

    done = _entry(tmp_path, root, _scripts(tmp_path), raw, _without_tools(tmp_path, root))

    if sys.platform == "win32":
        _left_to_the_wrapper(done, root)
    else:
        assert done.returncode not in (0, 2), done


@pytest.mark.skipif(sys.platform != "win32", reason="on POSIX a leading slash is an ordinary path")
def test_a_git_bash_transcript_with_no_cygpath_is_left_to_the_wrapper(tmp_path):
    root = _repo(tmp_path)
    raw = _payload(root, transcript_path=_git_bash_spelling(root.parent / "trans cript's.jsonl"))
    env = _without_tools(tmp_path, root)
    env["PATH"] = os.path.dirname(shutil.which("git"))  # git alone

    done = _entry(tmp_path, root, _scripts(tmp_path), raw, env)

    _left_to_the_wrapper(done, root)


@pytest.mark.parametrize("raw", [b"", b"not json", b"{}"])
def test_a_payload_that_leads_nowhere_allows_and_writes_nothing(raw, tmp_path):
    root = _repo(tmp_path)
    env = _env(tmp_path, root)
    env.pop("CLAUDE_PROJECT_DIR")

    done = _entry(tmp_path, root, _scripts(tmp_path), raw, env)

    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    assert sorted(os.listdir(root / ".crew")) == ["config.json"]


def test_a_directory_without_crew_is_left_alone(tmp_path):
    root = tmp_path / ODD
    root.mkdir()

    raw = json.dumps({"cwd": str(root)}, ensure_ascii=False).encode("utf-8")

    done = _entry(tmp_path, root, _scripts(tmp_path), raw)

    assert (done.returncode, done.stdout, done.stderr, os.listdir(root)) == (0, b"", b"", [])


def test_a_sender_that_fails_is_logged_and_never_blocks(tmp_path):
    root = _repo(tmp_path)
    _arrange((MARKER,))(root)

    done = _entry(tmp_path, root, _scripts(tmp_path, "raise SystemExit(3)\n"), _payload(root, active=True))

    assert (done.returncode, done.stdout) == (0, b""), done.stderr
    log = (root / ".crew" / ".autoclear.log").read_bytes()
    assert b"refusing - could not read the plan" in log and b"auto-clear exited 0 - stderr: " in log


@pytest.mark.skipif(sys.platform != "win32" or _BASH is None, reason="only native Windows names the sender's bash")
def test_the_sender_is_given_git_bash_and_never_a_bare_name(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.delenv("CREW_AC_BASH", raising=False)
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: seen.append(kw["env"]["CREW_AC_BASH"])
                        or subprocess.CompletedProcess(cmd, 0, b"", b""))
    for found in ("C:/Git/bin/bash.exe", None):
        monkeypatch.setattr(crew_shell, "resolve_gitbash", lambda found=found, **_kw: (found, "stub"))
        crew_context_watch._send_direct(None, "s1")  # pylint: disable=protected-access

    assert seen == ["C:/Git/bin/bash.exe", "crew-no-git-bash"]


def test_an_inherited_malformed_config_is_left_to_the_wrapper(tmp_path):
    """The wrapper names an inherited file in Git Bash's spelling, so the entry does not try."""
    main = pathlib.Path(init_repo(tmp_path / ODD))
    (main / ".crew").mkdir()
    (main / ".crew" / "config.json").write_text('{"context": null}', encoding="utf-8")
    lane = tmp_path / "lane"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", str(lane)], check=True, capture_output=True)
    (lane / ".crew").mkdir(exist_ok=True)
    (tmp_path / "trans cript's.jsonl").write_text("x\n", encoding="utf-8")

    done = _entry(tmp_path, lane, _scripts(tmp_path), _payload(lane))

    assert done.returncode not in (0, 2) and (done.stdout, done.stderr) == (b"", b""), done


def test_an_entry_that_cannot_run_through_is_not_a_block_or_a_pass(tmp_path):
    root = _repo(tmp_path)
    scripts = _scripts(tmp_path)
    (scripts / "crew_autocycle.py").write_text("raise RuntimeError('broken')\n", encoding="utf-8")

    done = _entry(tmp_path, root, scripts, _payload(root))

    assert done.returncode not in (0, 2), done


# --- a claim is kept only when its request was said (CLDDEV-338) -----------------------------

_ESCALATED = ".wrapup-escalated-s1"


def _run_main(root, monkeypatch, **answers):
    """`main` over the threshold, in this process. `answers` are crew_autocycle.py's, by verb."""
    monkeypatch.chdir(root)
    monkeypatch.setattr(crew_context_watch, "autocycle",
                        lambda verb, *_args: answers.get(verb.replace("-", "_"), b""))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(_payload(root))))
    sent = []
    status = crew_context_watch.main(["s1", "0", ".crew/config.json", None],
                                     send=lambda *_args: sent.append("asked"))
    return status, sent


def _silent(_text):
    raise OSError("stderr is gone")


def _armed_wrap_up(root):
    _arrange((MARKER,))(root)
    return {"wrapup_armed": b"on", "wrapup_check": b"no handoff yet"}


@pytest.mark.parametrize("message", [b"", b"crew wrap-up"], ids=["wrap-up-off", "wrap-up-armed"])
def test_a_request_that_could_not_be_said_gives_its_marker_back(message, tmp_path, monkeypatch):
    root = _repo(tmp_path)
    with monkeypatch.context() as broken:
        broken.setattr(crew_context_watch, "say", _silent)
        with pytest.raises(OSError):
            _run_main(root, broken, wrapup_message=message)
    assert sorted(os.listdir(root / ".crew")) == ["config.json"]

    assert _run_main(root, monkeypatch, wrapup_message=message) == (crew_context_watch.BLOCK, [])
    assert (root / ".crew" / MARKER).exists()


def test_a_wrap_up_complaint_that_could_not_be_said_is_made_again(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    answers = _armed_wrap_up(root)
    with monkeypatch.context() as broken:
        broken.setattr(crew_context_watch, "say", _silent)
        with pytest.raises(OSError):
            _run_main(root, broken, **answers)
    assert not (root / ".crew" / _ESCALATED).exists() and (root / ".crew" / MARKER).exists()

    assert _run_main(root, monkeypatch, **answers) == (crew_context_watch.BLOCK, [])
    assert _run_main(root, monkeypatch, **answers) == (crew_context_watch.ALLOW, ["asked"])


def test_the_marker_is_written_only_when_the_request_is_ready(tmp_path, monkeypatch):
    """What is worked out before the claim cannot lose it, however the run ends."""
    root = _repo(tmp_path)
    seen = []
    monkeypatch.chdir(root)
    monkeypatch.setattr(crew_context_watch, "autocycle",
                        lambda verb, *_args: seen.append((verb, os.path.exists(f".crew/{MARKER}"))) or b"")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(_payload(root))))

    status = crew_context_watch.main(["s1", "0", ".crew/config.json", None])

    assert (status, seen) == (crew_context_watch.BLOCK, [("wrapup-message", False)])
    assert (root / ".crew" / MARKER).exists()


def test_a_stop_that_loses_the_claim_says_nothing_and_leaves_the_winners_marker(tmp_path, monkeypatch, capfd):
    root = _repo(tmp_path)
    marker = root / ".crew" / MARKER
    monkeypatch.chdir(root)
    monkeypatch.setattr(crew_context_watch, "autocycle",
                        lambda *_args: marker.write_text("winner", encoding="utf-8") and b"")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(_payload(root))))

    status = crew_context_watch.main(["s1", "0", ".crew/config.json", None])

    assert (status, capfd.readouterr().err) == (crew_context_watch.ALLOW, "")
    assert marker.read_text(encoding="utf-8") == "winner"


def test_a_claim_that_could_not_be_written_leaves_no_file(tmp_path, monkeypatch):
    """A full disk: the file is made and its record is not. Left behind, it would read as "already asked"."""
    path = tmp_path / "claimed"
    real = open

    class Full:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self.handle.close()

        def write(self, _data):
            raise OSError("no space left")

    with monkeypatch.context() as full:
        # pylint: disable-next=consider-using-with
        full.setattr(crew_context_watch, "open", lambda *args, **kw: Full(real(*args, **kw)), raising=False)
        assert crew_context_watch.claim(str(path), b"x") is False
    assert not path.exists()

    assert crew_context_watch.claim(str(path), b"x") is True
    assert crew_context_watch.claim(str(path), b"y") is False
    assert path.read_bytes() == b"x"
