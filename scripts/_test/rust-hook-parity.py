#!/usr/bin/env python3
"""Suite: plugin/crew/hooks/native/crew-hook picks the same hooks as crew_hook.py (CLDDEV-357).

    python3 scripts/_test/rust-hook-parity.py

The Rust crate is not wired to any hook. This holds its copy of the table and
its reading of the payload to crew_hook.py, for every event, tool, system and
harness, including payloads that cannot be read.

CREW_HOOK_BIN names a built binary. Without it the crate is built with cargo, in
CARGO_TARGET_DIR or else <repo>/target/crew-hook, which git ignores; with
neither, exit 77: the check DID NOT RUN, which is not a pass.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(REPO, "plugin", "crew", "hooks", "scripts")
CRATE = os.path.join(REPO, "plugin", "crew", "hooks", "native", "crew-hook")
sys.dont_write_bytecode = True
sys.path.insert(0, SCRIPTS)
import crew_hook  # noqa: E402  pylint: disable=wrong-import-position,import-error

EXIT_MISSING = 77
BINARY = ""

TOOLS = (
    "Bash", "PowerShell", "Write", "Edit", "MultiEdit", "NotebookEdit", "Read", "apply_patch", "Task",
    "mcp__obsidian__read", "mcp__claude_vault__x", "mcp__basic-memory__y", "mcp__basic_memory", "mcp__vault",
    "mcp__x__y", "xmcp__vault", "mcp_vault", "mcp__Vault", "mcp__a\nvault", "mcp__vault\n", "", "bash",
    "Bash\n", "Write|Edit", "Bash ", "B\u00e4sh",
)


def _tool(name):
    return json.dumps({"tool_name": name, "tool_input": {"command": "ls"}}).encode("utf-8")


def payloads():
    """label -> the raw bytes a hook would be handed."""
    cases = {f"tool {name!r}": _tool(name) for name in TOOLS}
    bash = b'{"tool_name":"Bash"}'
    power = b'"tool_name":"PowerShell"'
    cases.update({
        "no tool_name": b'{"prompt":"hi"}', "tool_name number": b'{"tool_name":5}',
        "tool_name null": b'{"tool_name":null}', "tool_name list": b'{"tool_name":["Bash"]}',
        "nested only": b'{"a":{"tool_name":"PowerShell"}}', "empty": b"", "blank": b"  \n ",
        "not json": b"ls -la", "truncated": b'{"tool_name":"Bash"', "trailing text": bash + b" x",
        "two objects": bash + bash, "trailing comma": b'{"tool_name":"Bash",}', "single quotes": b"{'a':1}",
        "comment": b'{/*c*/"tool_name":"Bash"}', "top list": b"[" + bash + b"]", "top string": b'"Bash"',
        "top number": b"7", "top null": b"null", "whitespace": b" \t\r\n" + bash + b"\r\n",
        "form feed": b"\x0c" + bash, "one BOM": b"\xef\xbb\xbf" + bash, "two BOMs": b"\xef\xbb\xbf" * 2 + bash,
        "UTF-16": '{"tool_name":"Bash"}'.encode("utf-16"), "bad UTF-8": b'{"tool_name":"Bash","x":"\xff"}',
        "encoded surrogate": b'{"tool_name":"Bash","x":"\xed\xa0\x80"}',
        "NaN": b'{"x":NaN,' + power + b"}", "infinities": b'{"x":[Infinity,-Infinity],' + power + b"}",
        "-NaN": b'{"x":-NaN,' + power + b"}", "huge float": b'{"x":1e400,' + power + b"}",
        "long int": b'{"x":' + b"9" * 4300 + b"," + power + b"}",
        "too long int": b'{"x":' + b"9" * 4301 + b"," + power + b"}",
        "too long int, signed": b'{"x":-' + b"9" * 4301 + b"," + power + b"}",
        "long float": b'{"x":' + b"9" * 5000 + b".5," + power + b"}",
        "leading zero": b'{"x":01,' + power + b"}", "bare dot": b'{"x":1.,' + power + b"}",
        "plus sign": b'{"x":+1,' + power + b"}", "exponent": b'{"x":[-0,0.5,2E+3,1e-2],' + power + b"}",
        "empty exponent": b'{"x":1e,' + power + b"}", "literals": b'{"x":[true,false,null,{},[]],' + power + b"}",
        "bad literal": b'{"x":tru,' + power + b"}", "lone surrogate": b'{"x":"\\ud800",' + power + b"}",
        "surrogate tool": b'{"tool_name":"\\ud800"}', "surrogate pair": b'{"tool_name":"\\ud83d\\ude00"}',
        "escaped name": b'{"tool_name":"\\u0042ash"}', "escaped key": b'{"tool\\u005fname":"PowerShell"}',
        "all escapes": b'{"x":"\\"\\\\\\/\\b\\f\\n\\r\\t",' + power + b"}",
        "bad escape": b'{"x":"\\q",' + power + b"}", "short unicode": b'{"x":"\\u12",' + power + b"}",
        "signed unicode": b'{"x":"\\u+123",' + power + b"}",
        "raw control": b'{"x":"a\x01b",' + power + b"}", "raw tab": b'{"x":"a\tb",' + power + b"}",
        "DEL byte": b'{"x":"\x7f",' + power + b"}", "duplicate, string last": b'{"tool_name":5,' + power + b"}",
        "duplicate, number last": b'{"tool_name":"Bash","tool_name":5}',
        "duplicate tool": b'{"tool_name":"Bash",' + power + b"}",
        "deep": b'{"x":' + b"[" * 500 + b"]" * 500 + b"," + power + b"}",
        "unbalanced": b'{"x":[1,2},' + power + b"}", "key not string": b'{1:2}', "missing colon": b'{"a" 1}',
        "empty object": b"{}",
    })
    return cases


def python_choice(event, harness, raw, windows, scripts):
    chosen = crew_hook.select(event, harness, crew_hook.parse_payload(raw), windows=windows, scripts=scripts)
    return [{"argv": list(argv), "timeout": row.timeout, "guard": row.guard} for row, argv in chosen]


def rust_run(args, raw=b""):
    got = subprocess.run([BINARY, *args], input=raw, capture_output=True, timeout=60, check=False)
    if got.returncode != 0:
        raise AssertionError(f"{args} exited {got.returncode}: {got.stderr!r}")
    return json.loads(got.stdout.decode("utf-8"))


def rust_choice(event, harness, raw, windows, scripts):
    return rust_run(["select", event, "--harness", harness, "--windows", "1" if windows else "0",
                     "--scripts", scripts], raw)


def differences(cases):
    """The cases where the two disagree. `cases`: (label, event, harness, raw, windows, scripts)."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        got = list(pool.map(lambda c: rust_choice(*c[1:]), cases))
    return [(c[0], c[1], c[2], c[4], python_choice(*c[1:]), rust) for c, rust in zip(cases, got)
            if python_choice(*c[1:]) != rust]


class Parity(unittest.TestCase):
    def setUp(self):
        empty = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(empty.cleanup)
        self.no_twins = empty.name

    def test_table_is_the_python_table(self):
        want = [{"event": r.event, "matcher": r.matcher, "script": r.script, "extra": list(r.extra),
                 "timeout": r.timeout, "guard": r.guard, "twin": r.twin, "codex": r.codex}
                for r in crew_hook.TABLE]
        self.assertEqual(rust_run(["table"]), want)

    def test_every_event_tool_system_and_harness(self):
        cases = [(f"tool {tool!r} twins={scripts == SCRIPTS}", event, harness, _tool(tool), windows, scripts)
                 for event in (*crew_hook.EVENTS, "NoSuchEvent")
                 for harness in ("claude", "codex")
                 for tool in TOOLS
                 for windows in (False, True)
                 for scripts in ((SCRIPTS, self.no_twins) if windows and tool == "PowerShell" else (SCRIPTS,))]
        self.assertEqual(differences(cases), [])

    def test_payloads_that_are_odd_or_unreadable(self):
        cases = [(label, event, harness, raw, windows, SCRIPTS)
                 for label, raw in payloads().items()
                 for event in ("PreToolUse", "PostToolUse", "Stop")
                 for harness in ("claude", "codex")
                 for windows in (False, True)]
        self.assertEqual(differences(cases), [])

    def test_an_argument_that_is_not_utf8_is_refused_by_name(self):
        bad = "a\udcff"  # byte 0xff on Linux and macOS, a lone surrogate on Windows
        for args in ([bad], ["table", bad], ["select", bad, "--scripts", SCRIPTS],
                     ["select", "Stop", "--scripts", bad]):
            got = subprocess.run([BINARY, *args], input=b"{}", capture_output=True, timeout=60, check=False)
            self.assertEqual(got.returncode, 64, (args, got.stderr))
            self.assertIn(f"argument {args.index(bad) + 1} is not valid UTF-8".encode(), got.stderr)
            self.assertEqual(got.stdout, b"", args)

    def test_an_environment_value_that_is_not_utf8_changes_nothing(self):
        env = dict(os.environ, CREW_HOOK_ODD="a\udcff")
        got = subprocess.run([BINARY, "table"], env=env, capture_output=True, timeout=60, check=False)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(json.loads(got.stdout.decode("utf-8")), rust_run(["table"]))

    def test_one_changed_row_is_seen(self):
        original = crew_hook.TABLE
        self.addCleanup(setattr, crew_hook, "TABLE", original)
        index = next(i for i, row in enumerate(original) if row.script == "env-guard.sh")
        cases = [("bash", "PreToolUse", "claude", _tool("Bash"), False, SCRIPTS)]
        for change in ({"matcher": "PowerShell"}, {"timeout": 16}, {"guard": False}):
            crew_hook.TABLE = original[:index] + (original[index]._replace(**change),) + original[index + 1:]
            self.assertNotEqual(differences(cases), [], change)


def find_binary():
    named = os.environ.get("CREW_HOOK_BIN")
    if named:
        return os.path.abspath(named)
    cargo = shutil.which("cargo") or shutil.which("cargo", path=os.path.expanduser("~/.cargo/bin"))
    if not cargo:
        return ""
    env = dict(os.environ, PATH=os.path.dirname(cargo) + os.pathsep + os.environ.get("PATH", ""))
    # Not cargo's own default: a target/ inside the plugin is read by every test that copies the plugin tree.
    env["CARGO_TARGET_DIR"] = env.get("CARGO_TARGET_DIR") or os.path.join(REPO, "target", "crew-hook")
    subprocess.run([cargo, "build", "--release", "--locked"], cwd=CRATE, env=env, check=True)
    target = os.path.abspath(os.path.join(CRATE, env["CARGO_TARGET_DIR"]))
    return os.path.join(target, "release", "crew-hook.exe" if os.name == "nt" else "crew-hook")


if __name__ == "__main__":
    BINARY = find_binary()
    if not BINARY:
        print("TOOL MISSING: cargo is not installed and CREW_HOOK_BIN is not set, so the Rust parity check "
              "DID NOT RUN. This is not a pass.", file=sys.stderr)
        sys.exit(EXIT_MISSING)
    if not os.path.isfile(BINARY):
        sys.exit(f"no binary at {BINARY}")
    unittest.main(verbosity=2)
