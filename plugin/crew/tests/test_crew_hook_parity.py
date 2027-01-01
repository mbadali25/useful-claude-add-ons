"""Golden parity: the launcher gives what the registrations it replaced gave (L-0727, A5).

`record_golden_hooks.py` recorded, at the base SHA, what each `.sh` hook does
for a matrix of payloads (every event, the tool names of every matcher including
`PowerShell` and an MCP vault tool, a must-block and a must-allow payload per
guard, an armed and an unarmed repo, and stdin with a BOM, non-ASCII, CRLF and a
malformed JSON body). This suite replays each case through the REAL launcher for
this OS, in a fresh fixture, and holds the combined result to the spec's U2 merge
of the recorded children: exit code, block/allow, permissionDecision and every
blocking child's stderr.

The recorded argv of every child is also held against `crew_hook.select`, the
pure selector the dispatcher uses (the A5 `select` check), and the Codex-shaped
payloads are replayed with `--harness codex`. The command Codex runs on Windows is held to
crew-hook.ps1, which it replaced (CLDDEV-338 P7), on every Codex event and both PostToolUse matchers.

Without python the launcher answers by itself (CLDDEV-338 P2). What the scripts did then is recorded
too, and is replayed under a PATH with no python in it: the launcher may be stricter in the cases
STRICTER_WITHOUT_PYTHON names, and never looser.

Windows: golden stdout carries Linux paths and platform fields, so there the
comparison is exit code, block/allow and permissionDecision (`assert_same` with
`strict=False`); the win-repo-2 run of this file is spec A10's evidence.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import context_fixtures
import crew_hook
import crew_hook_harness as h
import crew_instructions
import record_golden_hooks as rgh
import test_crew_hook_no_python as no_python

PYTHON_KEYS = h.golden_keys(False)
NO_PYTHON_KEYS = h.golden_keys(True)


def _payload_obj(record):
    try:
        value = json.loads(record["payload"].encode("utf-8").decode("utf-8-sig"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def test_the_golden_corpus_is_there_and_covers_every_event():
    events = {key[1] for key in PYTHON_KEYS}

    assert events == set(crew_hook.EVENTS)
    assert len(PYTHON_KEYS) >= 100 and len(NO_PYTHON_KEYS) >= 100
    assert {key[4] for key in PYTHON_KEYS} == {True, False}


@pytest.mark.parametrize("key", PYTHON_KEYS, ids=h.golden_ids)
def test_select_returns_the_recorded_argv_for_every_golden_case(key):
    record = rgh.load_golden()[key]

    chosen = crew_hook.select(record["event"], record["harness"], _payload_obj(record))

    recorded = [row["argv"] for row in record["rows"]]
    if _promote_row_added(record):
        recorded = [["promote-gate.sh"], *recorded]
    assert [argv for _, argv in chosen] == recorded


def _promote_row_added(record):
    """CLDDEV-334, the one named difference from the recording: the `.sh` registrations it was taken from never
    saw a PowerShell tool call at the promotion gate; the table sends one there now."""
    return record["case"].startswith("powershell-")


RECORDED_OS = ("this is linux;", "platform.os: None -> 'linux'")


def _expected_here(record, system=sys.platform):
    """`h.expected`, with the one fact that names the machine told for this one: the corpus was recorded on Linux, and
    platform-sync.sh reports `macos` on a Mac. Everything else is compared as recorded."""
    want = h.expected(record)
    if system == "darwin":
        for text in RECORDED_OS:
            want["pieces"] = [piece.replace(text, text.replace("linux", "macos")) for piece in want["pieces"]]
    return want


def test_only_the_name_of_the_system_is_told_for_a_mac():
    changed = {}
    for key in PYTHON_KEYS:
        record = rgh.load_golden()[key]
        linux, mac = _expected_here(record, "linux"), _expected_here(record, "darwin")
        assert linux == h.expected(record)
        assert {**mac, "pieces": None} == {**linux, "pieces": None}
        lines = [pair for one, two in zip(linux["pieces"], mac["pieces"], strict=True)
                 for pair in zip(one.splitlines(), two.splitlines(), strict=True) if pair[0] != pair[1]]
        if lines:
            changed[h.golden_ids(key)] = lines

    told = [("## platform - config said unset, this is linux; updated 3 field(s) in .crew/config.json",
             "## platform - config said unset, this is macos; updated 3 field(s) in .crew/config.json"),
            ("- platform.os: None -> 'linux'", "- platform.os: None -> 'macos'")]
    assert changed == {f"SessionStart/{case}.armed": told for case in ("clear", "compact", "startup")}


@h.needs_bash
@pytest.mark.parametrize("flavour", h.POSIX_FLAVOURS)
@pytest.mark.parametrize("key", PYTHON_KEYS, ids=h.golden_ids)
def test_launcher_matches_the_golden_result(key, flavour, tmp_path):
    if h.WINDOWS and flavour == "sh":
        pytest.skip("the sh launcher is run on Windows by test_crew_hook_windows.py and test_crew_hook_direct.py")
    record = rgh.load_golden()[key]
    if flavour == "ps1" and not h.WINDOWS and record["case"].startswith("powershell-cloud"):
        pytest.skip("the fake OS=Windows_NT stands the bash cloud-guard down for a PowerShell call (its twin "
                    "judges it on real Windows): test_crew_hook_windows.py runs that case natively")
    root, home = rgh.build_repo(str(tmp_path), record["armed"], record.get("dirty") or None)

    got = h.run_launcher(flavour, record["event"], h.payload_bytes(record, root), root, home,
                         harness=record["harness"])

    # CLDDEV-334, named difference: the armed fixture declares `deploy-prod` with no rollback runbook, so the
    # promotion gate now refuses it through PowerShell too. The recording, taken without that row, allowed it.
    if record["case"] == "powershell-declared-deploy" and record["armed"]:
        assert got[0] == 2 and "PROMOTION BLOCKED" in got[2], got
        return
    h.assert_same(_expected_here(record), got, root, home, strict=not h.WINDOWS)


# PreToolUse calls the scripts let through without python and the launcher refuses. A Read never reaches the hook
# (hooks.json's matcher); a payload that cannot be read may be any call.
STRICTER_WITHOUT_PYTHON = {"PreToolUse/read-no-match.armed", "PreToolUse/bash-cloud-blocked+malformed.unarmed",
                           "PreToolUse/write-out-of-touch+malformed.unarmed"}


@pytest.mark.skipif(h.BASH is None, reason="no bash - crew-hook.sh was NOT run")
@pytest.mark.parametrize("key", NO_PYTHON_KEYS, ids=h.golden_ids)
def test_launcher_without_python_matches_the_recorded_no_python_outcome(key, tmp_path):
    record = rgh.load_golden()[key]
    root, home = rgh.build_repo(str(tmp_path), record["armed"], record.get("dirty") or None)
    recorded = max(row["exit"] for row in record["rows"]) if record["rows"] else 0

    code, out, err, _ = no_python.launch(
        record["event"], h.payload_bytes(record, root), root,
        {"HOME": home, "USERPROFILE": home, "CLAUDE_PROJECT_DIR": root},
        no_python.tools_path("plain", str(tmp_path / "tools")), str(tmp_path), codex=record["harness"] == "codex")

    assert recorded in (0, 2)
    assert code == (2 if h.golden_ids(key) in STRICTER_WITHOUT_PYTHON else recorded), err
    if record["event"] == "SessionStart":
        assert json.loads(out)["systemMessage"].startswith("crew: Python 3.8 or later is required")
    else:
        assert out == "" and "crew: Python 3.8 or later is required" in err


def test_the_golden_matrix_has_a_must_block_and_a_must_allow_per_guard():
    golden = rgh.load_golden()
    seen = {}
    for key, record in golden.items():
        if key[0] or record["variant"]:
            continue
        for row in record["rows"]:
            blocked = row["exit"] == 2 or '"permissionDecision": "deny"' in row["stdout"]
            seen.setdefault(row["script"], set()).add(blocked)
    guards = {"promote-gate.sh", "role-write-guard.sh", "cloud-guard.sh", "env-guard.sh", "scope-guard.sh",
              "approval-hook.sh"}

    assert {g for g in guards if seen.get(g) != {True, False}} == set()


def test_the_recorder_reports_drift_when_a_recorded_output_changes(tmp_path, monkeypatch):
    golden = rgh.load_golden()
    key = next(k for k in golden if not k[0] and k[1] == "Notification" and k[4])
    tampered = json.loads(json.dumps(golden[key]))
    tampered["rows"][0]["stdout"] = "changed"
    monkeypatch.setattr(rgh, "load_golden", lambda: {key: tampered})
    monkeypatch.setattr(rgh, "matrix", lambda no_python: iter([] if no_python else [golden[key]]))

    assert rgh.check() == 1


def test_a_temp_directory_name_in_a_recording_is_normalised_away():
    with tempfile.TemporaryDirectory() as base:
        root = os.path.join(base, "r")
        home = os.path.join(base, "home")

        text = rgh.normalise(f"in {root}/src and {home}/.claude", root, home)

    assert text == "in <ROOT>/src and <HOME>/.claude" and re.search(r"<ROOT>", text)

def test_both_launchers_export_the_python_they_resolved_next_to_the_deadline():
    """PR A: CREW_PYTHON is set where CREW_HOOK_DEADLINE is, in the .sh and the .ps1 alike, so a
    guard script the dispatcher starts can use the interpreter the launcher proved instead of probing."""
    sh, ps1 = h.read_text(h.SH), h.read_text(h.PS1)

    assert re.search(r'CREW_PYTHON="\$1"\s+PYTHONUTF8=1', sh)
    assert "EnvironmentVariables['CREW_PYTHON'] = [string]$py" in ps1
    assert "EnvironmentVariables['CREW_HOOK_DEADLINE']" in ps1 and 'export CREW_HOOK_DEADLINE=' in sh


# --- Codex's Windows command against crew-hook.ps1 (CLDDEV-338 P7) ---------------

# How Codex hands a hook command to PowerShell (codex-rs/hooks/src/engine/command_runner.rs, read 2026-12-30):
# one -Command argument, with this appended because -Command alone reduces a native exit code to 1.
CODEX_EXIT = "\nif ($?) { exit 0 }\nif ($LASTEXITCODE) { exit $LASTEXITCODE }\nexit 1"
SHELLS = [pytest.param("pwsh", marks=h.needs_pwsh),
          pytest.param("powershell", marks=pytest.mark.skipif(
              not h.WINDOWS, reason="Windows PowerShell 5.1 exists on Windows only"))]
CODEX_CASES = {
    "session": ("SessionStart", {"source": "startup"}, True),
    "prompt": ("UserPromptSubmit", {"prompt": "fix alpha caf\u00e9 \u65e5\u672c", "prompt_id": "p1"}, True),
    "subagent": ("SubagentStart", {"agent_id": "a1", "agent_type": "explorer"}, True),
    "edit": ("PostToolUse", {"tool_name": "apply_patch", "tool_input": {
        "input": "*** Begin Patch\n*** Update File: src/alpha/core.py\n"}}, True),
    "vault": ("PostToolUse", {"tool_name": "mcp__vault__read", "tool_input": {"query": "x"}}, False),
}


# A subagent is told what its session's last prompt named, so its case sends that prompt first.
CODEX_BEFORE = {"subagent": "prompt"}


def _codex_payload(event, fields, root):
    return json.dumps(dict({"hook_event_name": event, "session_id": "s-1", "cwd": root}, **fields),
                      ensure_ascii=False).encode("utf-8")


def _run_codex_command(shell, command, data, root, home):
    program = h.PWSH if shell == "pwsh" else "powershell"
    done = subprocess.run([program, "-NoProfile", "-Command", command + CODEX_EXIT], input=data, capture_output=True,
                          env=rgh.env_for(root, home), cwd=root, timeout=180, check=False)
    return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8", "replace")


def _windows_command(event, plugin, python=None):
    return crew_instructions.codex_hooks(plugin, python=python)["hooks"][event][0]["hooks"][0]["commandWindows"]


def test_the_codex_cases_cover_every_codex_event_and_matcher():
    rows = {(row["event"], row["codex"]) for row in crew_instructions.HOOK_TABLE}
    hit = {(row.event, row.codex or None) for event, fields, _ in CODEX_CASES.values() for row in crew_hook.TABLE
           if row.event == event and row.codex is not None
           and (not row.codex or re.fullmatch(row.codex, fields.get("tool_name", "")))}

    assert hit == rows


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("name", sorted(CODEX_CASES))
def test_codex_windows_command_answers_as_the_ps1_launcher_did(name, shell, tmp_path):
    steps = [CODEX_CASES[step] for step in (CODEX_BEFORE.get(name), name) if step]
    made = context_fixtures.make_repo(tmp_path, subsystems={"alpha": (
        ["src/alpha/core.py", "src/alpha/util.py", "src/alpha/io.py"], ["ALPHA-LANDMINE na\u00efve \u65e5\u672c"])})
    results = []
    for side in ("ps1", "direct"):
        base = tmp_path / side
        root, home = str(base / "repo"), str(base / "home")
        shutil.copytree(made, root)
        os.makedirs(home)
        for event, fields, _ in steps:
            data = _codex_payload(event, fields, root)
            if side == "ps1":
                got = h.run_launcher("ps1", event, data, root, home, harness="codex")
            else:
                got = _run_codex_command(shell, _windows_command(event, context._ROOT), data, root, home)  # pylint: disable=protected-access
        results.append((got[0], *(rgh.normalise(text.replace("\r\n", "\n"), root, home) for text in got[1:])))

    assert results[0] == results[1]
    assert results[1][0] == 0 and bool(results[1][1]) is steps[-1][2], results[1]


@pytest.mark.parametrize("shell", SHELLS)
def test_codex_windows_command_runs_from_paths_with_spaces_and_quotes(shell, tmp_path):
    plugin = tmp_path / "a sp'ace \u2019 $HOME dir" / "crew"
    shutil.copytree(h.SCRIPTS, plugin / "hooks" / "scripts", ignore=shutil.ignore_patterns("_test", "__pycache__"))
    root, home = rgh.build_repo(str(tmp_path), True)

    code, out, err = _run_codex_command(shell, _windows_command("SessionStart", str(plugin)),
                                        _codex_payload("SessionStart", {"source": "startup"}, root), root, home)

    assert code == 0, err
    assert json.loads(out)["hookSpecificOutput"]["hookEventName"] == "SessionStart"


@pytest.mark.parametrize("shell", SHELLS)
def test_codex_windows_command_with_its_python_gone_is_reported_and_never_a_block(shell, tmp_path):
    """The named change: crew-hook.ps1 refused the prompt (exit 2) in an armed repo with no Python. Codex blocks on
    exit 2 only, so exit 1 with a message is a failed hook and the prompt goes on without crew's context."""
    root, home = rgh.build_repo(str(tmp_path), True)
    gone = str(tmp_path / "gone" / "python.exe")

    code, out, err = _run_codex_command(shell, _windows_command("UserPromptSubmit", context._ROOT, gone),  # pylint: disable=protected-access
                                        _codex_payload("UserPromptSubmit", {"prompt": "hi"}, root), root, home)

    assert (code, out) == (1, "")
    assert "python.exe" in err
