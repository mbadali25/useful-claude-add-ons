"""CLDDEV-420: `crew_value.TEXT` reaches every Claude Code session and subagent
start, and nothing else changes.

One test per row of the ticket's delivery table (A1-A17; A18, a killed hook or
no Python, has nothing to run), each through `crew_context.run`, and one
SubagentStart through the dispatcher Claude Code starts. `_today` is the same
call with the value switched off: what an emission must still carry, and what a
Codex, reviewer or relay emission must still be, byte for byte.
"""
import json
import os
import re
import subprocess
import sys
import types

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_codex_dev
import crew_context
import crew_incident
import crew_value
import record_golden_hooks as rgh
from context_fixtures import (log_records, make_obsidian_config, make_repo,
                              make_stub_cli, payload)

VALUE = crew_value.TEXT
EXTRA = len(VALUE) + 1
SCRIPTS = os.path.dirname(os.path.abspath(crew_context.__file__))
HANDOFF = "# Handoff\n\n## Next action\nFinish HANDOFF-TOKEN work.\n"
EXEMPT = ["reviewer", "crew:reviewer", "session-relay", "crew:session-relay"]


@pytest.fixture(autouse=True)
def _isolated_recall(tmp_path, monkeypatch):
    monkeypatch.setenv("CREW_VAULT_OPS", str(tmp_path / "absent-vault-ops.py"))
    monkeypatch.setenv("CREW_OBSIDIAN_CONFIG", str(tmp_path / "absent-obsidian.json"))
    monkeypatch.delenv("OBSIDIAN_VAULT_PLUGIN_ROOT", raising=False)


def _run(data, harness="claude"):
    return crew_context.run(data, json.dumps(data).encode(), harness=harness)


def _start(root, source="startup", session="s1", harness="claude"):
    return _run(payload("SessionStart", root, source=source, session_id=session), harness)


def _sub(root, agent_type="explorer", agent_id="a1", harness="claude", **extra):
    return _run(payload("SubagentStart", root, agent_type=agent_type, agent_id=agent_id, **extra), harness)


def _today(monkeypatch, call):
    """`call()` with the value switched off."""
    with monkeypatch.context() as patch:
        patch.setattr(crew_context, "value_item", lambda *_a: None)
        return call()


def _without_value(text):
    lines = text.split("\n")
    assert lines.count(VALUE) == 1, text
    lines.remove(VALUE)
    return "\n".join(lines)


def _slices(monkeypatch, *widths):
    """Code-map items of exactly these widths, whatever the task names."""
    monkeypatch.setattr(crew_context, "codemap_items", lambda *_a: [
        {"id": f"codemap:s{i}", "text": f"S{i}".ljust(width, "x"), "source": {"kind": "codemap"}}
        for i, width in enumerate(widths)])


# --- the text ------------------------------------------------------------------

def test_the_text_is_one_line_and_within_its_agreed_size():
    """165 tokens were agreed for 656 characters; a longer text needs a new decision."""
    assert (len(crew_value.CORE), len(crew_value.DELETE), len(VALUE)) == (362, 293, 656)
    assert VALUE == f"{crew_value.CORE} {crew_value.DELETE}" and "\n" not in VALUE


# --- A1-A3: session start --------------------------------------------------------

def test_a1_a_new_session_gets_the_value_right_after_the_git_line(tmp_path, monkeypatch):
    root = make_repo(tmp_path, handoff=HANDOFF)

    text = _start(root)

    assert text.split("\n")[1] == VALUE, text
    assert _without_value(text) == _today(monkeypatch, lambda: _start(root, session="s2"))
    assert [s["kind"] for s in log_records(root)[0]["sources"]][:2] == ["git", "value"]


@pytest.mark.parametrize("source", ["resume", "clear", "compact"])
def test_a2_a_resumed_session_keeps_the_same_handoff_text(tmp_path, monkeypatch, source):
    """The 600-character reserve in the handoff cut stays as it was, so the body
    is cut at the same character with the value as without it."""
    root = make_repo(tmp_path, handoff=HANDOFF + "z" * 5000)

    text = _start(root, source)
    today = _today(monkeypatch, lambda: _start(root, source, session="s2"))

    assert _without_value(text) == today
    assert "HANDOFF-TOKEN" in today and today.count("z") > 2000
    assert len(today) <= crew_context.RESUME_CHARS == 3000


def test_a3_a_full_startup_loses_nothing_it_has_today(tmp_path, monkeypatch):
    many = {f"sub{i:02d}": ([f"s{i}/a.py"], [f"mark {i}"]) for i in range(40)}
    cfg = {"autopilot": {f"frobnicate{i:02d}": i for i in range(12)}}
    root = make_repo(tmp_path, subsystems=many, config=cfg,
                     handoff="# Handoff\n\n## Next action\n" + "x" * 2000 + "\n")
    crew_incident.declare(str(root), "prod is down")
    monkeypatch.setenv("CREW_VAULT_OPS", str(make_stub_cli(tmp_path)))
    monkeypatch.setenv("CREW_OBSIDIAN_CONFIG", str(make_obsidian_config(
        tmp_path, {"primary-v": {"path": str(tmp_path), "role": "primary"}})))
    monkeypatch.setenv("STUB_JSON", json.dumps([{"vault": "primary-v", "path": f"n{i}.md", "text": "r" * 200}
                                                for i in range(9)]))

    def steady(text):  # the banner counts down, and a minute can pass between the two calls
        return re.sub(r"\d+m left", "Nm left", text)

    text = steady(_start(root))
    today = steady(_today(monkeypatch, lambda: _start(root, session="s2")))

    assert text.split("\n")[1].startswith("INCIDENT ") and text.split("\n")[2] == VALUE, text
    kept = [line for line in today.split("\n") if "[vault:" not in line]
    assert "Handoff note at .work/HANDOFF.md." in today
    assert [line for line in kept if line not in text.split("\n")] == []


def test_a_startup_that_fills_todays_budget_exactly_still_fits_with_the_value(tmp_path, monkeypatch):
    """`fit` counts the line break that joins items, so the allowance is the
    value's length plus ONE: one character less drops the last item."""
    root = make_repo(tmp_path, handoff=HANDOFF)
    monkeypatch.setattr(crew_context, "inert_line", lambda _root: "i")
    room = crew_context.STARTUP_CHARS - len(_today(monkeypatch, lambda: _start(root)))
    monkeypatch.setattr(crew_context, "inert_line", lambda _root: "i" * (room + 1))

    today = _today(monkeypatch, lambda: _start(root, session="s2"))
    text = _start(root, session="s3")

    assert len(today) == crew_context.STARTUP_CHARS and "HANDOFF-TOKEN" in today
    assert _without_value(text) == today
    assert len(text) == crew_context.STARTUP_CHARS + EXTRA


def test_the_extra_startup_line_comes_only_with_the_value(tmp_path, monkeypatch):
    """Twelve lines today; thirteen only where the value is one of them."""
    root = make_repo(tmp_path, handoff=HANDOFF)
    # git + inert + codemap index + handoff pointer = 12 lines, then 13.
    for rows, fits in ((9, True), (10, False)):
        monkeypatch.setattr(crew_context, "inert_line", lambda _root, n=rows: "\n".join(["i"] * n))
        codex = _start(root, session=f"x{rows}", harness="codex")
        claude = _start(root, session=f"c{rows}")
        assert ("HANDOFF-TOKEN" in codex, "HANDOFF-TOKEN" in claude) == (fits, fits), (codex, claude)
        assert _without_value(claude) == codex


# --- A4-A10: subagents -------------------------------------------------------------

def test_a4_a_subagent_gets_header_value_then_its_slices(tmp_path, monkeypatch):
    root = make_repo(tmp_path)
    _run(payload("UserPromptSubmit", root, prompt="fix alpha", prompt_id="p1"))

    text = _sub(root)

    lines = text.split("\n")
    assert lines[0].startswith("crew context for this explorer subagent") and lines[1] == VALUE, text
    assert "ALPHA-LANDMINE" in text
    assert _without_value(text) == _today(monkeypatch, lambda: _sub(root, agent_id="a2"))


def test_a4_a_subagent_that_fills_todays_budget_keeps_every_slice(tmp_path, monkeypatch):
    root = make_repo(tmp_path)
    header = len("crew context for this explorer subagent (code map + vault recall; each line names its source):")
    _slices(monkeypatch, 900, crew_context.SUBAGENT_CHARS - header - 902)

    today = _today(monkeypatch, lambda: _sub(root))
    text = _sub(root, agent_id="a2")

    assert len(today) == crew_context.SUBAGENT_CHARS == 2000
    assert _without_value(text) == today


@pytest.mark.parametrize("agent_type", ["general-purpose", "Explore", "Plan", "crew:explorer", "crew:security",
                                        "my-reviewer", "nobody-knows-this-one"])
def test_a5_a10_a_subagent_with_no_match_still_gets_the_value(tmp_path, monkeypatch, agent_type):
    root = make_repo(tmp_path)

    text = _sub(root, agent_type=agent_type)

    assert text.split("\n")[1:] == [VALUE]
    assert _today(monkeypatch, lambda: _sub(root, agent_type=agent_type, agent_id="a2")) == ""


def test_a6_an_ambiguous_task_still_gets_the_value(tmp_path):
    root = make_repo(tmp_path)
    transcript = tmp_path / "t.jsonl"
    calls = [{"type": "tool_use", "id": f"t{i}", "name": "Agent",
              "input": {"subagent_type": "explorer", "prompt": f"task {i}"}} for i in range(2)]
    transcript.write_text(json.dumps({"type": "assistant", "message": {"content": calls}}) + "\n", encoding="utf-8")

    text = _sub(root, transcript_path=str(transcript))

    assert text.split("\n")[1] == VALUE
    assert log_records(root)[-1]["query_from"] == "ambiguous"


def test_a7_a_second_subagent_and_a_resumed_one_get_it_again(tmp_path):
    """No id, so the per-context dedup never holds it back."""
    root = make_repo(tmp_path)

    texts = [_sub(root, agent_id="a1", n=1), _sub(root, agent_id="a2", n=2), _sub(root, agent_id="a1", n=3)]

    assert [t.split("\n").count(VALUE) for t in texts] == [1, 1, 1]


@pytest.mark.parametrize("agent_type", EXEMPT)
def test_a8_the_reviewer_and_the_relay_are_as_today(tmp_path, monkeypatch, agent_type):
    """Filled past today's budget: a raised shared constant would let S2 in."""
    root = make_repo(tmp_path)
    assert _sub(root, agent_type=agent_type) == ""
    _slices(monkeypatch, 900, 900, 400)

    text = _sub(root, agent_type=agent_type, agent_id="a2")

    assert text == _today(monkeypatch, lambda: _sub(root, agent_type=agent_type, agent_id="a3"))
    assert [line[:2] for line in text.split("\n")] == ["cr", "S0", "S1"]


@pytest.mark.parametrize("extra", [{}, {"agent_type": ""}, {"agent_type": None}, {"agent_type": ["x"]}])
def test_a9_an_unknown_agent_type_gets_the_value(tmp_path, extra):
    root = make_repo(tmp_path)

    text = _run(payload("SubagentStart", root, agent_id="a1", **extra))

    assert text.split("\n")[1] == VALUE


# --- A11-A14: failures and repos without crew -----------------------------------------

def _unwritable(monkeypatch):
    def refuse(*_a, **_k):
        raise OSError("read-only state dir")
    monkeypatch.setattr(crew_context, "_write_json_atomic", refuse)


def test_a11_an_unsaved_state_keeps_the_value(tmp_path, monkeypatch):
    root = make_repo(tmp_path, handoff=HANDOFF)
    _slices(monkeypatch, 50)
    _unwritable(monkeypatch)

    session, agent = _start(root, "resume"), _sub(root)

    assert session.split("\n")[1:] == [VALUE]
    assert agent == VALUE
    assert log_records(root)[-1]["stateWrite"] == "failed"
    assert _sub(root, agent_type="crew:reviewer") == ""


def _hold_lock(root, monkeypatch, session="sess-1"):
    monkeypatch.setattr(crew_context, "LOCK_WAIT_SECONDS", 0.2)
    # pylint: disable-next=protected-access
    lock = crew_context._session_file(str(root), session)[:-len(".json")] + ".lock"
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    with open(lock, "w", encoding="utf-8"):
        pass


@pytest.mark.parametrize("event,extra", [("SessionStart", {"source": "compact"}),
                                         ("SubagentStart", {"agent_type": "explorer", "agent_id": "a1"})])
def test_a12_a_lock_timeout_still_sends_the_value_alone(tmp_path, monkeypatch, event, extra):
    root = make_repo(tmp_path)
    _hold_lock(root, monkeypatch)

    text = _run(payload(event, root, **extra))

    record = log_records(root)[-1]
    assert (text, record["skipped"], record["chars"]) == (VALUE, "state-lock-timeout", len(VALUE))
    assert record["sources"] == [{"kind": "value"}]


@pytest.mark.parametrize("event,extra,harness", [
    ("UserPromptSubmit", {"prompt": "fix alpha"}, "claude"),
    ("SubagentStart", {"agent_type": "crew:reviewer", "agent_id": "a1"}, "claude"),
    ("SessionStart", {"source": "startup"}, "codex")])
def test_a12_a_lock_timeout_elsewhere_sends_nothing_and_logs_as_today(tmp_path, monkeypatch, event, extra, harness):
    root = make_repo(tmp_path)
    _hold_lock(root, monkeypatch)

    text = _run(payload(event, root, **extra), harness)

    record = log_records(root)[-1]
    record.pop("ts")
    assert (text, record) == ("", {"harness": harness, "event": event, "session": "sess-1", "chars": 0,
                                   "skipped": "state-lock-timeout"})


def test_a13_an_event_already_claimed_sends_it_once(tmp_path):
    root = make_repo(tmp_path)

    first, second = _start(root), _start(root)

    assert (VALUE in first, second) == (True, "")


def test_a14_a_repo_without_crew_gets_nothing(tmp_path):
    root = tmp_path / "plain"
    root.mkdir()

    assert (_start(root), _sub(root)) == ("", "")


# --- A15-A16: everything else is as it was ----------------------------------------------

def test_a15_prompts_and_file_reads_carry_no_value(tmp_path, monkeypatch):
    root = make_repo(tmp_path)

    def both(session):
        return [_run(payload("UserPromptSubmit", root, session_id=session, prompt="fix alpha", prompt_id="p")),
                _run(payload("PostToolUse", root, session_id=session, tool_name="Read",
                             tool_input={"file_path": str(root / "src" / "beta" / "main.py")}))]

    texts = both("s1")

    assert "ALPHA-LANDMINE" in texts[0] and "BETA-LANDMINE" in texts[1]
    assert VALUE not in "".join(texts)
    assert texts == _today(monkeypatch, lambda: both("s2"))


def test_a16_codex_is_as_today_with_a_full_budget(tmp_path, monkeypatch):
    """A Codex reviewer is a whole session nothing here can tell from any other."""
    root = make_repo(tmp_path, handoff=HANDOFF)
    monkeypatch.setattr(crew_context, "inert_line", lambda _root: "i" * 1400)
    _slices(monkeypatch, 900, 900, 400)

    session, agent = _start(root, harness="codex"), _sub(root, harness="codex", session_id="s3")

    assert session == _today(monkeypatch, lambda: _start(root, session="s2", harness="codex"))
    assert agent == _today(monkeypatch, lambda: _sub(root, harness="codex", session_id="s4"))
    # The pointer does not fit today; 657 more characters would let it in.
    assert "HANDOFF-TOKEN" not in session and len(session) <= crew_context.STARTUP_CHARS
    assert [line[:2] for line in agent.split("\n")] == ["cr", "S0", "S1"]


def test_a16a_the_codex_developer_gets_it_in_its_instructions():
    lines = crew_codex_dev.INSTRUCTIONS.split("\n")

    assert (lines.count(f"- {crew_value.CORE}"), lines.count(f"- {crew_value.DELETE}")) == (1, 1)
    assert crew_codex_dev.INSTRUCTIONS.endswith("\nTASK\n\n")


def test_slice_for_subagent_is_unchanged(tmp_path, monkeypatch):
    """`--slice-for-subagent` prints text for a dispatch prompt; the subagent's
    own start brings the value."""
    root = make_repo(tmp_path)

    text = crew_context.slice_for_subagent(str(root), "review alpha caching", [])

    assert "[codemap:alpha" in text and VALUE not in text
    assert text == _today(monkeypatch, lambda: crew_context.slice_for_subagent(
        str(root), "review alpha caching", []))


# --- A17: a missing or broken crew_value.py --------------------------------------------

def _module(**names):
    module = types.ModuleType("crew_value")
    for name, text in names.items():
        setattr(module, name, text)
    return module


@pytest.mark.parametrize("module", [None, _module(), _module(TEXT=""), _module(TEXT="a\nb"), _module(TEXT=7)],
                         ids=["missing", "no-TEXT", "empty", "two-lines", "not-text"])
def test_a17_a_broken_value_costs_only_itself(tmp_path, monkeypatch, module):
    root = make_repo(tmp_path, handoff=HANDOFF)
    monkeypatch.setattr(crew_context, "inert_line", lambda _root: "i" * 1400)
    today = _today(monkeypatch, lambda: _start(root))
    monkeypatch.setitem(sys.modules, "crew_value", module)

    text = _start(root, session="s2")

    failed = [r for r in log_records(root) if r.get("value") == "value-failed"]
    assert text == today and "HANDOFF-TOKEN" not in text
    assert (len(failed), failed[0]["event"], failed[0]["chars"], bool(failed[0]["reason"])) == \
        (1, "SessionStart", 0, True)


# --- through the dispatcher -------------------------------------------------------------

@pytest.mark.parametrize("event,extra,expect", [
    ("SubagentStart", {"agent_type": "general-purpose", "agent_id": "a1"}, True),
    ("SessionStart", {"source": "startup"}, True),
    ("SubagentStart", {"agent_type": "crew:reviewer", "agent_id": "a1"}, False)])
def test_claude_code_reads_it_in_the_dispatchers_json(tmp_path, event, extra, expect):
    """`crew_hook.py` is what hooks.json starts; its stdout is what Claude Code parses."""
    root = make_repo(tmp_path)
    home = tmp_path / "home"
    home.mkdir()

    done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "crew_hook.py"), event], cwd=root,
                          input=json.dumps(payload(event, root, **extra)).encode(), capture_output=True,
                          env=rgh.env_for(str(root), str(home)), timeout=180, check=False)

    out = done.stdout.decode("utf-8", "replace").strip()
    assert done.returncode == 0, done.stderr
    if not expect:
        assert VALUE not in out
        return
    said = json.loads(out)["hookSpecificOutput"]
    assert said["hookEventName"] == event
    assert said["additionalContext"].split("\n")[1] == VALUE
