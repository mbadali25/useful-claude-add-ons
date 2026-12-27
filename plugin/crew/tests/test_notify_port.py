"""CLDDEV-335: `crew_notify.py entry` does what the body of `notify.sh` did.

`tests/data/notify_frozen.sh` is `notify.sh` as it was before its body moved to
Python. Each case builds the same repo twice, runs the frozen script on one and
today's `notify.sh` on the other, against one fake Telegram, and compares the
exit code, stdout, stderr, the messages sent and the files left behind. The
expected answer always comes from the frozen script, never from the new code.
Do not edit the frozen copy to make a case pass.

Replaced before comparing, because they differ between any two runs: the repo
and script paths, bash's own `line N`, and the times and random ids in the
state files.
"""
import http.server
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import urllib.parse

import pytest

import context
import crew_fixtures
import crew_notify
import event_claim
from review_fixtures import init_repo

_SCRIPTS = pathlib.Path(context._ROOT) / "hooks" / "scripts"  # pylint: disable=protected-access
_FROZEN = pathlib.Path(context._ROOT) / "tests" / "data" / "notify_frozen.sh"  # pylint: disable=protected-access
_TOKEN = "123456789:" + "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
_BASH = crew_fixtures.resolve_bash()
needs_bash = pytest.mark.skipif(_BASH is None, reason="needs bash")


class _Telegram(http.server.BaseHTTPRequestHandler):
    sent = []

    def do_POST(self):  # pylint: disable=invalid-name
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
        form = urllib.parse.parse_qs(body)
        _Telegram.sent.append((form.get("text"), form.get("disable_notification")))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok": true, "result": {}}')

    def log_message(self, *_args):  # pylint: disable=arguments-differ
        pass


@pytest.fixture(name="base")
def _base():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Telegram)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(name="old_scripts", scope="module")
def _old_scripts(tmp_path_factory):
    """hooks/scripts with the frozen file in notify.sh's place."""
    return _copy_scripts(tmp_path_factory.mktemp("frozen"), _FROZEN)


def _copy_scripts(where, notify=None):
    # The whole plugin: crew's modules read files beside hooks/ when they start.
    shutil.copytree(_SCRIPTS.parent.parent, where / "crew",
                    ignore=shutil.ignore_patterns("tests", "evals", "_test", "__pycache__"))
    target = where / "crew" / "hooks" / "scripts"
    if notify:
        shutil.copyfile(notify, target / "notify.sh")
    return target


def _repo(parent):
    root = pathlib.Path(init_repo(parent / "repo"))
    (root / ".crew").mkdir()
    (root / ".crew" / "config.json").write_text(json.dumps({"notify": {
        "provider": "telegram", "chatId": "4242", "events": ["blocker", "deploy", "question"]}}),
        encoding="utf-8")
    machine = parent / "home" / ".claude" / "crew"
    machine.mkdir(parents=True)
    (machine / "config.json").write_text(
        json.dumps({"notify": {"tokenEnv": "CREW_TEST_TG_TOKEN"}}), encoding="utf-8")
    return root


def _state(root):
    """Every file crew left in the repo, with times and random ids blanked."""
    found = {}
    for top in (root / ".crew", root / ".git" / "crew"):
        for path in sorted(top.rglob("*")):
            if path.is_file():
                name = re.sub(r"\.sent-[0-9a-f]{16}$", ".sent-ID", path.relative_to(root).as_posix())
                text = path.read_text(encoding="utf-8")
                text = re.sub(r'"nonce": "[0-9a-f]{16}"', '"nonce": "ID"', text)
                text = re.sub(r"\d{4}-\d\d-\d\dT[\d:.+Z-]+|\b\d{9,}(\.\d+)?\b", "TIME", text)
                found[name] = text
    return found


def _tidy(raw, root, scripts):
    text = raw.decode("utf-8", "replace").replace("\r\n", "\n")
    for path, name in ((scripts, "SCRIPTS"), (root, "ROOT")):
        for shape in (str(path), path.as_posix()):
            text = text.replace(shape, name)
    return re.sub(r"line \d+", "line N", text)


def _observe(scripts, parent, base, calls, **env):
    """What `calls` ((args, stdin bytes) in order, one repo) did."""
    root = _repo(parent)
    _Telegram.sent = []
    full = {**os.environ, "CLAUDE_PROJECT_DIR": str(root), "CREW_NOTIFY_TELEGRAM_BASE": base,
            "CREW_TEST_TG_TOKEN": _TOKEN, "HOME": str(parent / "home"),
            "USERPROFILE": str(parent / "home"), **env}
    full.pop("OS", None)
    runs = []
    for args, stdin in calls:
        done = subprocess.run([_BASH, str(scripts / "notify.sh"), *args], input=stdin, cwd=str(root),
                              env=full, capture_output=True, check=False,
                              timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)
        runs.append((done.returncode, _tidy(done.stdout, root, scripts), _tidy(done.stderr, root, scripts)))
    return {"runs": runs, "sent": list(_Telegram.sent), "state": _state(root)}


def _both(old_scripts, tmp_path, base, calls, new_scripts=_SCRIPTS, **env):
    old = _observe(old_scripts, tmp_path / "old", base, calls, **env)
    new = _observe(new_scripts, tmp_path / "new", base, calls, **env)
    assert new == old
    return new


def _note(ntype="permission_prompt", prompt="p-1", message="Claude needs your permission", **more):
    data = {"session_id": "port", "hook_event_name": "Notification", "message": message, **more}
    if ntype:
        data["notification_type"] = ntype
    if prompt:
        data["prompt_id"] = prompt
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


# name -> (payloads sent one after another, messages expected in total)
HOOK = {
    "permission": ([_note()], 1),
    "elicitation": ([_note("elicitation_dialog")], 1),
    "idle": ([_note("idle_prompt")], 0),
    "unknown-type": ([_note("brand_new_type")], 0),
    "no-type": ([_note(None)], 0),
    "same-event-twice": ([_note(), _note()], 1),
    "two-events": ([_note(), _note(prompt="p-2", message="Another question")], 2),
    "no-prompt-id": ([_note(prompt=None)], 1),
    "non-ascii": ([_note(message="Caf\u00e9 \u2013 d\u00e9ployer ?")], 1),
    "bom-and-newlines": ([b"\xef\xbb\xbf" + _note("idle_prompt") + b"\n\n"], 0),
    "trailing-newline-is-the-same-event": ([_note(), _note() + b"\n"], 1),
    "not-json": ([b"{"], 0),
    "not-utf8": ([b"\xff\xfe{}"], 0),
    "not-an-object": ([b"[1]"], 0),
    "blank": ([b" \n"], 0),
    "empty": ([b""], 0),
}


@needs_bash
@pytest.mark.parametrize("name", HOOK)
def test_the_hook_does_what_the_old_script_did(old_scripts, tmp_path, base, name):
    payloads, messages = HOOK[name]
    seen = _both(old_scripts, tmp_path, base, [(["hook"], body) for body in payloads])
    assert len(seen["sent"]) == messages
    assert {run[0] for run in seen["runs"]} == {0}


# name -> (arguments, messages expected)
DIRECT = {
    "pass": (["deploy", "qa abc - pass", "--outcome", "pass"], 1),
    "fail": (["deploy", "qa abc - gate 3 broke", "--outcome", "fail"], 1),
    "no-outcome": (["deploy", "qa abc"], 1),
    "no-reason": (["deploy"], 1),
    "empty-reason": (["deploy", "", "--outcome", "fail"], 1),
    "shell-characters": (["deploy", "a  'b' \"c\" $HOME * \\d `e` <f> & ;g", "--outcome", "fail"], 1),
    "blocker-kind": (["blocker", "stuck", "--kind", "lane", "--ticket", "T-1", "--unblock", "do x"], 1),
    "legacy-gate": (["gate", "qa abc - pass"], 1),
    "legacy-review": (["review", "0 BLOCK, 1 FIX (x)"], 0),
    "unknown-event": (["nonsense", "why"], 0),
    "event-named-entry": (["entry", "hook"], 0),
    "hook-is-only-a-mode-in-first-place": (["deploy", "hook"], 1),
    "bad-outcome": (["deploy", "why", "--outcome", "maybe"], 0),
    "unknown-flag": (["deploy", "why", "--loud"], 0),
    "reason-like-a-flag": (["deploy", "--outcome"], 0),
    "no-arguments": ([], 0),
    "empty-event": (["", "why"], 0),
}


@needs_bash
@pytest.mark.parametrize("name", DIRECT)
def test_a_direct_call_does_what_the_old_script_did(old_scripts, tmp_path, base, name):
    args, messages = DIRECT[name]
    # A payload is on stdin to show that a direct call takes no claim from it.
    seen = _both(old_scripts, tmp_path, base, [(args, _note())])
    assert len(seen["sent"]) == messages
    assert not [path for path in seen["state"] if "event-claims" in path]


@needs_bash
def test_a_project_directory_that_is_gone_is_quietly_left_alone(old_scripts, tmp_path, base):
    seen = _both(old_scripts, tmp_path, base, [(["hook"], _note())],
                 CLAUDE_PROJECT_DIR="/no/such/crew/dir")
    assert (seen["runs"][0][0], seen["sent"]) == (0, [])


@needs_bash
@pytest.mark.parametrize("args", [["hook"], ["deploy", "why"]], ids=["hook", "direct"])
@pytest.mark.parametrize("resolver", ["return 1", "echo false"], ids=["no-python", "python-that-fails"])
def test_without_a_working_python_nothing_is_sent_and_nothing_fails(tmp_path, base, args, resolver):
    pair = []
    for name, notify in (("frozen", _FROZEN), ("today", None)):
        scripts = _copy_scripts(tmp_path / name, notify)
        with open(scripts / "_common.sh", "a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"\ncrew_py() {{ {resolver}; }}\ncrew_py_strict() {{ return 1; }}\n")
        pair.append(scripts)
    seen = _both(pair[0], tmp_path, base, [(args, _note())], new_scripts=pair[1])
    assert (seen["runs"], seen["sent"]) == ([(0, "", "")], [])


# --- what the shell wrote as `|| send anyway`, held in process -------------------------------

@pytest.fixture(name="hooked")
def _hooked(monkeypatch):
    """`entry hook` with a payload on stdin and `hook` replaced by a recorder."""
    seen = []

    class _Stdin:
        buffer = io.BytesIO(_note())

        @staticmethod
        def isatty():
            return False

    monkeypatch.setattr(crew_notify.sys, "stdin", _Stdin)
    monkeypatch.setattr(crew_notify, "hook", lambda _root, raw: seen.append(raw) or "sent")
    return seen


def test_a_claim_that_cannot_be_decided_sends(monkeypatch, hooked, capsys):
    def broken(*_args):
        raise RuntimeError("no")
    monkeypatch.setattr(event_claim, "decide", broken)

    assert (crew_notify.main(["entry", "hook"]), hooked) == (0, [_note()])
    assert "RuntimeError" in capsys.readouterr().err


def test_a_lost_claim_sends_nothing_and_reports_nothing(monkeypatch, hooked, capsys):
    monkeypatch.setattr(event_claim, "decide", lambda *_args: (False, ""))

    assert (crew_notify.main(["entry", "hook"]), hooked, capsys.readouterr().out) == (0, [], "")


def test_the_claim_is_reported_sent_after_the_send_even_when_it_fails(monkeypatch, hooked):
    order = []
    monkeypatch.setattr(event_claim, "decide", lambda *_args: (True, "nonce path"))
    monkeypatch.setattr(event_claim, "mark_sent", lambda token: order.append((token, len(hooked))))

    crew_notify.main(["entry", "hook"])

    def stopped(_root, _raw):
        raise SystemExit(3)
    monkeypatch.setattr(crew_notify, "hook", stopped)
    crew_notify.sys.stdin.buffer.seek(0)
    with pytest.raises(SystemExit):
        crew_notify.main(["entry", "hook"])

    assert order == [("nonce path", 1), ("nonce path", 1)]


def test_a_terminal_on_stdin_is_not_a_payload(monkeypatch, hooked):
    monkeypatch.setattr(crew_notify.sys.stdin, "isatty", lambda: True)

    assert (crew_notify.main(["entry", "hook"]), hooked) == (0, [])


def test_the_body_lives_in_the_python_file():
    text = (_SCRIPTS / "notify.sh").read_text(encoding="utf-8")
    code = [line for line in text.splitlines() if not line.startswith("#")]
    assert not [line for line in code if "event_claim" in line or "mktemp" in line]
