"""A fake `kimi` (the Kimi Code CLI) and a fixture KIMI_CODE_HOME for the Kimi
provider tests (T-0028). Everything is built under pytest's tmp_path: nothing
here reads the real `~/.kimi-code` or calls the real CLI.

Kept apart from review_fixtures.py on purpose: that module is part of the
review harness (scripts/check-tooling-pr.py's HARNESS), and the provider tests
are feature tests. The review launch's tests (L-0527) import these helpers."""
import json
import os
import sys
import textwrap

# The fake `kimi`: kimi_probe.py and review_run.py (since L-0527) call it.
#
# The stream it prints follows the shape PromptJsonWriter in the Kimi Code
# 2.1.1 bundle writes -- one JSON object per line, `{"role": "assistant",
# "content": "<text>"}` for the assistant, `{"role": "meta", "type": ...}` for
# everything else. A successful call prints the three lines the owner's real
# run printed (`tests/fixtures/kimi-stream-2.1.1/ok.jsonl`): system.version,
# the assistant text, then a session.resume_hint whose `content` is a string.
# The tool-call, tool-result, retry, 401, quota and turn-failure records are
# NOT captured; that directory's README says which of its files are.
#
# Two knobs, because one review_run.py invocation calls `kimi` twice (the
# probe, then the review) with one environment:
#   FAKE_KIMI_PROBE  how the probe call (prompt == "Reply with exactly:
#                    PROBE_OK") answers: ok | 401 | nomodel | quota:<marker>
#                    | garbage | nomarker | flood:<bytes> (that many bytes, then
#                    PROBE_OK) | hang | hang-child:<pidfile> (leaves a
#                    descendant holding stdout, its pid written to <pidfile>)
#   FAKE_KIMI_MODE   how a review call answers: clean | findings | turnfail
#                    | turnfail-secret (the failure message carries a bearer
#                    token) | write (appends to seed.txt, then answers clean)
#                    | fail | hang (sleeps 60 s) | empty (no assistant text)
#   FAKE_KIMI_GIT    a JSON list of argv lists; a review call runs `git <argv>`
#                    for each, in order, after its writes (stage, commit)
#   FAKE_KIMI_WRITES comma-separated repo-relative paths a review call appends
#                    to (parent dirs created) before it answers
#   FAKE_KIMI_PUT    a JSON object {repo-relative path: text}; a review call
#                    overwrites each path with its text, in order, before
#                    it answers (parent dirs created)
#   FAKE_KIMI_ROOT   the directory those relative paths, and FAKE_KIMI_GIT and
#                    FAKE_KIMI_CHMOD, are taken from: the repository. The working
#                    directory is crew's copy, so a write there changes nothing
#   FAKE_KIMI_CHMOD  comma-separated repo-relative paths a review call sets
#                    executable (chmod +x) before it answers, contents untouched
#   FAKE_KIMI_PROBE_WRITE  an absolute path the PROBE call appends to
#   FAKE_KIMI_LATE / FAKE_KIMI_PROBE_LATE  an absolute path that a process the
#                    review (or probe) call leaves running in its own process
#                    group appends to LATE_WRITE_S after the call has answered
#   FAKE_KIMI_DETACHED an absolute path that a process the review call starts in
#                    a NEW session (out of its process group) appends to after
#                    FAKE_KIMI_DETACHED_S seconds (default 0.5)
#   FAKE_KIMI_PROBE_DETACHED  the same, started by the PROBE call
#   FAKE_KIMI_ANSWER when set, a review call's assistant text, in place of the
#                    READ lines and verdict
#   FAKE_KIMI_LOGGED the model id a review call's session log records as
#                    requested (default: the one -m's alias names). none writes
#                    no log; alias:<a> records <a> as the alias used
#   FAKE_KIMI_DUMP   when set, each call appends {argv, env, stdin, cwd,
#                    agent_file, skills} as one JSON line to this file --
#                    `agent_file` is the text --agent-file named AT CALL TIME,
#                    `skills` the listing of --skills-dir, `names` every
#                    environment variable's name, `files` the text of every
#                    file under the working directory, `path` the PATH it was given.
#   FAKE_KIMI_LISTED when set, a review call opens every part at the path its prompt
#                    lists and answers READ with that path, not the bare name
#   FAKE_KIMI_VERSION what `kimi --version` prints (default 2.11.1)
#   FAKE_KIMI_CALLS  a JSON list of [tool name, arguments] a review call reports
#                    in its stream, in place of one Read of seed.txt
#
# `kimi_probe.kimi_env` hands a child no FAKE_KIMI_* variable (CLDDEV-403), so a
# test either lets them through in this process (`pass_knobs`) or, when crew runs
# as a subprocess, leaves them in a file beside the fake (`carry_knobs`).
_FAKE_KIMI = r'''
import json, os, re, sys, time
argv = sys.argv[1:]
knobs = os.path.join(os.path.dirname(os.path.abspath(__file__)), "knobs.json")
if os.path.isfile(knobs):
    with open(knobs, encoding="utf-8") as fh:
        for name, value in json.load(fh).items():
            os.environ.setdefault(name, value)
if argv == ["--version"]:
    print(os.environ.get("FAKE_KIMI_VERSION", "2.11.1"))
    sys.exit(0)
stdin_text = sys.stdin.read()
dump = os.environ.get("FAKE_KIMI_DUMP")
def flag(name):
    return argv[argv.index(name) + 1] if name in argv else None
if dump:
    agent = flag("--agent-file")
    skills = flag("--skills-dir")
    files = {}
    for folder, _dirs, names in os.walk("."):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8", errors="replace") as fh:
                files[os.path.relpath(path, ".").replace(os.sep, "/")] = fh.read()
    with open(dump, "a", encoding="utf-8") as fh:
        pointed = None
        given = flag("-p") or ""
        if given.startswith("Your complete instructions are in the file "):
            target = given[len("Your complete instructions are in the file "):].split(". Read", 1)[0]
            pointed = open(target, encoding="utf-8").read() if os.path.isfile(target) else None
        fh.write(json.dumps({"argv": argv, "stdin": stdin_text, "cwd": os.getcwd(),
                             "prompt_file": pointed,
                             "agent_file": open(agent, encoding="utf-8").read()
                             if agent and os.path.isfile(agent) else None,
                             "skills": sorted(os.listdir(skills))
                             if skills and os.path.isdir(skills) else None,
                             "names": sorted(os.environ), "files": files,
                             "path": os.environ.get("PATH", ""),
                             "env": {k: v for k, v in os.environ.items()
                                     if k.startswith("KIMI_")}}) + "\n")
prompt = argv[argv.index("-p") + 1] if "-p" in argv else ""
VERSION = {"role": "meta", "type": "system.version", "version": "2.1.1"}
RESUME = {"role": "meta", "type": "session.resume_hint",
          "session_id": "00000000-0000-0000-0000-fixture00001",
          "command": "kimi -r 00000000-0000-0000-0000-fixture00001",
          "content": "To resume this session: kimi -r 00000000-0000-0000-0000-fixture00001"}
def say(*events):
    print("\n".join(json.dumps(e) for e in events))
def late(path):
    if path:
        import subprocess
        subprocess.Popen(  # pylint: disable=consider-using-with
            [sys.executable, "-c", "import sys, time; time.sleep(float(sys.argv[2])); "
             "open(sys.argv[1], 'a').write('late fix')", path, "LATE_WRITE_S"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def detached(path):
    # Leaves the call's process group and session, so stopping the group
    # cannot reach it: what crew_kimi_agent.SETTLE_S exists to catch.
    if path:
        import subprocess
        extra = ({"creationflags": 0x00000008 | 0x00000200} if os.name == "nt"
                 else {"start_new_session": True})
        subprocess.Popen(  # pylint: disable=consider-using-with
            [sys.executable, "-c", "import sys, time; time.sleep(float(sys.argv[2])); "
             "open(sys.argv[1], 'a').write('detached fix')", path,
             os.environ.get("FAKE_KIMI_DETACHED_S", "0.5")],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **extra)
if prompt == "Reply with exactly: PROBE_OK":
    late(os.environ.get("FAKE_KIMI_PROBE_LATE"))
    detached(os.environ.get("FAKE_KIMI_PROBE_DETACHED"))
    mode = os.environ.get("FAKE_KIMI_PROBE", "ok")
    if os.environ.get("FAKE_KIMI_PROBE_WRITE"):
        with open(os.environ["FAKE_KIMI_PROBE_WRITE"], "a", encoding="utf-8") as fh:
            fh.write("the probe wrote this\n")
    if mode == "ok":
        say(VERSION, {"role": "assistant", "content": "PROBE_OK"}, RESUME)
    elif mode == "401":
        sys.stderr.write("Error: 401 invalid_authentication_error: Invalid Authentication\n")
        sys.exit(1)
    elif mode == "nomodel":
        sys.stderr.write("Error: No model configured. Run `kimi` and use /login to sign in, then retry\n")
        sys.exit(1)
    elif mode.startswith("quota:"):
        marker = mode.split(":", 1)[1]
        say({"role": "meta", "type": "turn.step.retrying", "status_code": 429,
             "error_message": marker})
        sys.stderr.write("Error: 429 " + marker + "\n")
        sys.exit(1)
    elif mode == "garbage":
        sys.stderr.write("something nobody has seen before\n")
        sys.exit(3)
    elif mode == "nomarker":
        say({"role": "assistant", "content": "Sure! Here you go."})
    elif mode.startswith("flood:"):
        sys.stdout.write("x" * int(mode.split(":", 1)[1]) + "\n")
        say(VERSION, {"role": "assistant", "content": "PROBE_OK"}, RESUME)
    elif mode == "hang":
        time.sleep(60)
    elif mode.startswith("hang-child:"):
        import subprocess
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # pylint: disable=consider-using-with
        with open(mode.split(":", 1)[1], "w", encoding="utf-8") as fh:
            fh.write(str(child.pid))
        time.sleep(60)
    sys.exit(0)
mode = os.environ.get("FAKE_KIMI_MODE", "clean")
late(os.environ.get("FAKE_KIMI_LATE"))
detached(os.environ.get("FAKE_KIMI_DETACHED"))
if mode == "fail":
    sys.stderr.write("boom\n")
    sys.exit(1)
if mode == "hang":
    time.sleep(60)
if mode == "empty":
    say(VERSION, RESUME)
    sys.exit(0)
here = os.getcwd()
os.chdir(os.environ.get("FAKE_KIMI_ROOT") or here)
if mode == "write":
    with open("seed.txt", "a", encoding="utf-8") as fh:
        fh.write("fixed it instead of reporting it\n")
for rel in filter(None, os.environ.get("FAKE_KIMI_WRITES", "").split(",")):
    if os.path.dirname(rel):
        os.makedirs(os.path.dirname(rel), exist_ok=True)
    with open(rel, "a", encoding="utf-8") as fh:
        fh.write("written during the review\n")
for rel in filter(None, os.environ.get("FAKE_KIMI_CHMOD", "").split(",")):
    os.chmod(rel, os.stat(rel).st_mode | 0o111)
for rel, body in json.loads(os.environ.get("FAKE_KIMI_PUT") or "{}").items():
    if os.path.dirname(rel):
        os.makedirs(os.path.dirname(rel), exist_ok=True)
    with open(rel, "w", encoding="utf-8") as fh:
        fh.write(body)
for git_argv in json.loads(os.environ.get("FAKE_KIMI_GIT") or "[]"):
    import subprocess
    subprocess.run(["git", *git_argv], check=True, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
os.chdir(here)
def session_log():
    # The record Kimi Code keeps per session (read from a 2.x probe session):
    # usage.record names the alias, turn.ended.replyModel the model id.
    logged = os.environ.get("FAKE_KIMI_LOGGED")
    home, alias = os.environ.get("KIMI_CODE_HOME"), flag("-m")
    if logged == "none" or not home or not alias:
        return
    used = alias
    if logged and logged.startswith("alias:"):
        used, logged = logged[len("alias:"):], None
    logged = logged or alias.split("/", 1)[-1]
    where = os.path.join(home, "sessions", "wd_fake", "session_" + RESUME["session_id"],
                         "agents", "main")
    os.makedirs(where, exist_ok=True)
    with open(os.path.join(where, "wire.jsonl"), "w", encoding="utf-8") as fh:
        for row in ({"type": "metadata"},
                    {"type": "usage.record", "model": used},
                    {"type": "turn.ended", "replyModel": {"model": logged}}):
            fh.write(json.dumps(row) + "\n")
session_log()
text = prompt
if prompt.startswith("Your complete instructions are in the file "):
    path = prompt[len("Your complete instructions are in the file "):].split(". Read", 1)[0]
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
parts = sorted(set(re.findall(r"part-\d{3}-of-\d{3}\.patch", text)))
if os.environ.get("FAKE_KIMI_LISTED"):
    parts = re.findall(r"(?m)^  (.*part-\d{3}-of-\d{3}\.patch)$", text)
    for part in parts:
        with open(part, encoding="utf-8") as fh:
            fh.read()
body = "\n".join("READ|" + p for p in parts)
body += "\nFIX|seed.txt:1|breaks|repro" if mode == "findings" else "\nCLEAN"
body = os.environ.get("FAKE_KIMI_ANSWER") or body
if mode == "turnfail":
    say({"role": "assistant", "content": body},
        {"role": "meta", "type": "turn.failed",
         "error": {"code": "provider.error", "message": "stream died"}})
    sys.exit(0)
if mode == "turnfail-secret":
    say({"role": "assistant", "content": body},
        {"role": "meta", "type": "turn.failed",
         "message": "Bearer eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl rejected"})
    sys.exit(0)
calls = json.loads(os.environ.get("FAKE_KIMI_CALLS") or '[["Read", {"path": "seed.txt"}]]')
say(VERSION,
    {"role": "assistant", "content": None,
     "tool_calls": [{"type": "function", "id": "t1",
                     "function": {"name": name, "arguments": json.dumps(given)}}
                    for name, given in calls]},
    {"role": "tool", "tool_call_id": "t1", "content": "..."},
    {"role": "assistant", "content": body},
    RESUME)
'''


# review_run.py as a process, told that the fake's version is a verified one on
# this platform and that a retry waits for nothing: argv[1:] are review_run's own.
KIMI_REVIEW = [
    sys.executable, "-c",
    "import sys; sys.path.insert(0, sys.argv.pop(1)); import kimi_box, review_run; "
    "kimi_box.VERIFIED = {('2.11.1', sys.platform)}; review_run.RETRY_BACKOFF_SECONDS = 0; "
    "sys.exit(review_run.main(sys.argv[1:]))",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")]


# How long a FAKE_KIMI_LATE process waits before it writes: long enough that
# the call has answered and review_run.py has moved on, short enough to wait for.
LATE_WRITE_S = 1.5


def fake_kimi_bin(directory):
    """Write an executable fake `kimi` into `directory` (plus a .cmd shim for
    Windows) and return the directory, for PATH."""
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "kimi"
    body = textwrap.dedent(_FAKE_KIMI).replace('"LATE_WRITE_S"', repr(str(LATE_WRITE_S)))
    script.write_text(f"#!{sys.executable}\n" + body, encoding="utf-8", newline="\n")
    script.chmod(0o755)
    (directory / "kimi.cmd").write_text(
        f'@"{sys.executable}" "%~dp0kimi" %*\r\n', encoding="utf-8", newline="")
    return directory


def npm_kimi_bin(directory, node):
    """`fake_kimi_bin`, installed as npm installs it: the launcher starts a bare
    `node`. A stand-in for that `node` is written into the directory `node`."""
    fake_kimi_bin(directory)
    os.replace(directory / "kimi", directory / "main.mjs")
    node.mkdir(parents=True, exist_ok=True)
    for path, text in ((directory / "kimi",
                        '#!/bin/sh\nexec node "$(dirname "$0")/main.mjs" "$@"\n'),
                       (node / "node", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')):
        path.write_text(text, encoding="utf-8", newline="\n")
        path.chmod(0o755)
    (directory / "kimi.cmd").write_text("\r\n".join((
        "@ECHO off", "GOTO start", ":find_dp0", "SET dp0=%~dp0", "EXIT /b", ":start", "SETLOCAL",
        "CALL :find_dp0", "", 'IF EXIST "%dp0%\\node.exe" (', '  SET "_prog=%dp0%\\node.exe"',
        ") ELSE (", '  SET "_prog=node"', "  SET PATHEXT=%PATHEXT:;.JS;=;%", ")", "",
        'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\main.mjs" %*',
        "")), encoding="utf-8", newline="")
    (node / "node.cmd").write_text(f'@"{sys.executable}" %*\r\n', encoding="utf-8", newline="")
    return directory


def plant(folder, marker, *names):
    """Put programs called `names` into `folder`; one that is run writes `marker`."""
    for name in names:
        (folder / name).write_text(f'#!/bin/sh\necho {name} >> "{marker}"\nexit 1\n',
                                   encoding="utf-8", newline="\n")
        (folder / name).chmod(0o755)
        (folder / f"{name}.cmd").write_text(f'@echo {name}>>"{marker}"\r\n@exit /b 1\r\n',
                                            encoding="utf-8", newline="")


def only_absolute(call):
    """True when the PATH a dumped `call` was given has absolute folders only. The copy's
    files are not executable on POSIX, so what ran does not show a relative entry there."""
    return all(os.path.isabs(folder) for folder in call["path"].split(os.pathsep))


def pass_knobs(monkeypatch):
    """Let this process's FAKE_KIMI_* variables reach the fake."""
    import kimi_probe  # pylint: disable=import-outside-toplevel
    monkeypatch.setattr(kimi_probe, "CHILD_ENV_PREFIXES",
                        (*kimi_probe.CHILD_ENV_PREFIXES, "FAKE_KIMI_"))


def carry_knobs(directory, env):
    """Leave `env`'s FAKE_KIMI_* variables beside the fake in `directory`."""
    text = json.dumps({k: v for k, v in env.items() if k.startswith("FAKE_KIMI_")})
    with open(os.path.join(str(directory), "knobs.json"), "w", encoding="utf-8") as fh:
        fh.write(text)


# The owner's three ids and the alias each is logged under in a real
# `~/.kimi-code/config.toml` (Kimi Code 2.1.1, structure read 2026-09-25).
KIMI_ALIASES = {"kimi-code/k3": "k3",
                "kimi-code/kimi-for-coding": "kimi-for-coding",
                "kimi-code/kimi-for-coding-highspeed": "kimi-for-coding-highspeed"}


def kimi_home(directory, provider_type="kimi", credential=True, api_key="",
              default_model="kimi-code/kimi-for-coding", config=True,
              extra_models=None):
    """A fixture KIMI_CODE_HOME: `config.toml` with one provider and the three
    aliases, and (when `credential`) one file under `credentials/`. No value
    in it is a real secret."""
    directory.mkdir(parents=True, exist_ok=True)
    if config:
        lines = []
        if default_model:
            lines.append(f'default_model = "{default_model}"')
        lines += ['', '[providers."managed:kimi-code"]', f'type = "{provider_type}"',
                  f'api_key = "{api_key}"', 'base_url = "https://example.invalid/v1"',
                  '', '[providers."managed:kimi-code".oauth]', 'storage = "file"',
                  'key = "oauth/kimi-code"']
        models = dict(KIMI_ALIASES, **(extra_models or {}))
        for alias, model in models.items():
            lines += ['', f'[models."{alias}"]', 'provider = "managed:kimi-code"',
                      f'model = "{model}"']
        (directory / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8",
                                               newline="\n")
    if credential:
        (directory / "credentials").mkdir(exist_ok=True)
        (directory / "credentials" / "kimi-code.json").write_text(
            '{"placeholder": true}\n', encoding="utf-8", newline="\n")
    return directory
