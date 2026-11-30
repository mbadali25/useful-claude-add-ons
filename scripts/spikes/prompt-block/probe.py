"""R-21 probe: does the owner SEE a blocked prompt's hook text, and does a plain reply reach the
hook unchanged? (ADR 0012, plan docs/plans/crew-revamp-2026-11-18.md section 4.2.)

Stdlib only. Nothing here installs a hook: `setup` writes a settings file into a throwaway
directory, and the owner opts in for one session with `claude --settings <dir>/settings.json`.

    python probe.py setup  --dir D   # write D/settings.json, print the launch line
    python probe.py hook   --dir D   # the UserPromptSubmit hook (reads the payload on stdin)
    python probe.py report --dir D   # what the hook received and which codes it showed

What the hook does with a prompt (after logging the raw payload's sha256 and the exact prompt):
  "r21 block exit2"  -> exit 2, a fresh one-time code on stderr      (the exit-code block form)
  "r21 block json"   -> {"decision":"block","reason":...} on stdout  (the JSON block form)
  "r21 pass ..."     -> exit 0, nothing printed: the prompt reaches the model
  anything else      -> exit 2, echoing repr(prompt) so the owner sees what arrived
A payload it cannot read is logged and let through: the probe never traps a session.
"""
import argparse
import datetime
import hashlib
import json
import pathlib
import secrets
import shutil
import subprocess
import sys

EXPECTED_REPLIES = ("yes", "confirm b", "  go ahead  ", "yes but only staging")
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L: read off a screen


def _code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))


def _log(d, event):
    event["ts"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with (d / "log.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(event, ensure_ascii=True) + "\n")


def cmd_setup(d):
    d.mkdir(parents=True, exist_ok=True)
    py = pathlib.Path(sys.executable).resolve().as_posix()
    probe = pathlib.Path(__file__).resolve().as_posix()
    command = f'"{py}" "{probe}" hook --dir "{d.resolve().as_posix()}"'
    settings = {"hooks": {"UserPromptSubmit": [
        {"hooks": [{"type": "command", "command": command, "timeout": 15}]}]}}
    text = json.dumps(settings, indent=2) + "\n"
    (d / "settings.json").write_text(text, encoding="utf-8", newline="\n")
    print(f'cd "{d.resolve().as_posix()}" && claude --settings "{(d / "settings.json").resolve().as_posix()}"')
    return 0


def cmd_hook(d):
    raw = sys.stdin.buffer.read()
    d.mkdir(parents=True, exist_ok=True)
    base = {"stdin_sha256": hashlib.sha256(raw).hexdigest(), "stdin_len": len(raw)}
    try:
        data = json.loads(raw.decode("utf-8"))
        prompt = data["prompt"]
        if not isinstance(prompt, str):
            raise TypeError("prompt is not a string")
    except (ValueError, KeyError, TypeError) as exc:
        _log(d, {**base, "action": "unreadable", "error": repr(exc)})
        return 0
    base.update(prompt=prompt, prompt_codepoints=[ord(c) for c in prompt],
                session_id=data.get("session_id"), prompt_id=data.get("prompt_id"),
                payload_keys=sorted(data))
    word = prompt.strip().lower()
    if word == "r21 block exit2":
        code = _code()
        _log(d, {**base, "action": "block-exit2", "code": code})
        sys.stderr.write(f"R21 PROBE (exit-2 form): code {code}. "
                         "If you can read this line, report the code.\n")
        return 2
    if word == "r21 block json":
        code = _code()
        _log(d, {**base, "action": "block-json", "code": code})
        reason = f"R21 PROBE (JSON form): code {code}. If you can read this line, report the code."
        sys.stdout.write(json.dumps({"decision": "block", "reason": reason}) + "\n")
        return 0
    if word.startswith("r21 pass"):
        _log(d, {**base, "action": "pass"})
        return 0
    _log(d, {**base, "action": "echo"})
    sys.stderr.write(f"R21 PROBE received {len(prompt)} chars: {prompt!r}\n")
    return 2


def _version():
    exe = shutil.which("claude")  # resolves claude.CMD on Windows, which a bare name does not
    if not exe:
        return "could not tell (claude not on PATH)"
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True,
                           timeout=30, check=False)
        return (r.stdout or r.stderr).strip() or f"could not tell (rc={r.returncode})"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"could not tell ({exc!r})"


def cmd_report(d, with_version=True):
    path = d / "log.jsonl"
    evs = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] \
        if path.exists() else []
    if with_version:
        print(f"client: {_version()}")
    print(f"events: {len(evs)} (log {path.as_posix()})")
    for ev in evs:
        line = f"- {ev['ts']} {ev['action']}"
        if "code" in ev:
            line += f" code={ev['code']}"
        if "prompt" in ev:
            line += f" prompt={ev['prompt']!r} sha256(stdin)={ev['stdin_sha256'][:12]}"
        print(line)
    print("replies (typed by the owner, compared with what the hook received):")
    echoed = [ev["prompt"] for ev in evs if ev["action"] == "echo"]
    for want in EXPECTED_REPLIES:
        if want in echoed:
            print(f"{want}: EXACT")
            continue
        near = [p for p in echoed if p.strip().lower() == want.strip().lower()]
        print(f"{want}: CHANGED (received {near[0]!r})" if near else f"{want}: MISSING")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=("setup", "hook", "report"))
    ap.add_argument("--dir", required=True, type=pathlib.Path)
    ap.add_argument("--no-version", action="store_true", help="report: skip claude --version")
    a = ap.parse_args(argv)
    if a.action == "setup":
        return cmd_setup(a.dir)
    if a.action == "hook":
        return cmd_hook(a.dir)
    return cmd_report(a.dir, with_version=not a.no_version)


if __name__ == "__main__":
    sys.exit(main())
