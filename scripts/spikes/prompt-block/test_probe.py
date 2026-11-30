"""Tests for the R-21 prompt-block probe (ADR 0012).

Run: python -m pytest scripts/spikes/prompt-block -q
Each test works in a throwaway directory; nothing touches real Claude config.
"""
import json
import pathlib
import subprocess
import sys

import pytest

PROBE = pathlib.Path(__file__).with_name("probe.py")


def run(args, stdin=b""):
    return subprocess.run([sys.executable, str(PROBE), *args], input=stdin,
                          capture_output=True, check=False)


def payload(prompt, session="s-1"):
    return json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": session,
                       "prompt": prompt}).encode("utf-8")


def events(d):
    lines = (d / "log.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines]


@pytest.fixture(name="probe_dir")
def fixture_probe_dir(tmp_path):
    d = tmp_path / "probe"
    r = run(["setup", "--dir", str(d)])
    assert r.returncode == 0, r.stderr
    return d


def test_setup_writes_settings_with_one_prompt_hook(probe_dir):
    settings = json.loads((probe_dir / "settings.json").read_text(encoding="utf-8"))
    hooks = settings["hooks"]["UserPromptSubmit"]
    assert len(hooks) == 1
    cmd = hooks[0]["hooks"][0]["command"]
    assert "probe.py" in cmd and " hook --dir " in cmd
    assert "\\" not in cmd  # Git Bash runs hook commands on Windows: forward slashes only


def test_exit2_block_shows_code_on_stderr_and_logs_it(probe_dir):
    r = run(["hook", "--dir", str(probe_dir)], payload("r21 block exit2"))
    assert r.returncode == 2
    ev = events(probe_dir)[-1]
    assert ev["action"] == "block-exit2"
    assert ev["code"] in r.stderr.decode("utf-8")
    assert r.stdout == b""


def test_json_block_prints_decision_and_logs_code(probe_dir):
    r = run(["hook", "--dir", str(probe_dir)], payload("R21 BLOCK JSON"))
    assert r.returncode == 0
    out = json.loads(r.stdout)
    assert out["decision"] == "block"
    ev = events(probe_dir)[-1]
    assert ev["action"] == "block-json"
    assert ev["code"] in out["reason"]


def test_codes_differ_per_block(probe_dir):
    run(["hook", "--dir", str(probe_dir)], payload("r21 block exit2"))
    run(["hook", "--dir", str(probe_dir)], payload("r21 block exit2"))
    a, b = events(probe_dir)[-2:]
    assert a["code"] != b["code"]


def test_reply_is_logged_exactly_and_echoed_back(probe_dir):
    prompt = "  go ahead  "
    r = run(["hook", "--dir", str(probe_dir)], payload(prompt))
    assert r.returncode == 2
    ev = events(probe_dir)[-1]
    assert ev["action"] == "echo"
    assert ev["prompt"] == prompt
    assert repr(prompt) in r.stderr.decode("utf-8")


def test_pass_prefix_lets_prompt_through(probe_dir):
    r = run(["hook", "--dir", str(probe_dir)], payload("r21 pass what hook text did you see?"))
    assert r.returncode == 0 and r.stdout == b""
    assert events(probe_dir)[-1]["action"] == "pass"


def test_unicode_and_raw_bytes_survive(probe_dir):
    prompt = "apprové — ok"
    run(["hook", "--dir", str(probe_dir)], payload(prompt))
    ev = events(probe_dir)[-1]
    assert ev["prompt"] == prompt
    assert ev["stdin_sha256"] and ev["prompt_codepoints"][-1] == ord("k")


def test_unreadable_payload_never_blocks(probe_dir):
    r = run(["hook", "--dir", str(probe_dir)], b"not json")
    assert r.returncode == 0
    assert events(probe_dir)[-1]["action"] == "unreadable"


def test_report_marks_expected_replies(probe_dir):
    for p in ("yes", "confirm b", "go ahead", "yes but only staging"):
        run(["hook", "--dir", str(probe_dir)], payload(p))
    r = run(["report", "--dir", str(probe_dir), "--no-version"])
    text = r.stdout.decode("utf-8")
    assert r.returncode == 0
    assert "yes: EXACT" in text
    assert "confirm b: EXACT" in text
    assert "  go ahead  : CHANGED" in text  # owner was asked to type surrounding spaces
    assert "yes but only staging: EXACT" in text


def test_report_lists_block_codes(probe_dir):
    run(["hook", "--dir", str(probe_dir)], payload("r21 block exit2"))
    code = events(probe_dir)[-1]["code"]
    text = run(["report", "--dir", str(probe_dir), "--no-version"]).stdout.decode("utf-8")
    assert f"block-exit2 code={code}" in text


def test_version_is_could_not_tell_without_claude(monkeypatch):
    sys.path.insert(0, str(PROBE.parent))
    import probe  # pylint: disable=import-outside-toplevel
    monkeypatch.setattr(probe.shutil, "which", lambda _name: None)
    assert probe._version().startswith("could not tell")  # pylint: disable=protected-access
