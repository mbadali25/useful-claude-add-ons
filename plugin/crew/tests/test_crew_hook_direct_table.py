"""CLDDEV-338: which route each hook row takes, and what the end of a direct run means.

`crew_hook.dispatch` starts a row's Python file itself on every system. Two tables are held here: the route of
every row under every value of the switch, and the answer for every way a direct run can end. Most of it
runs on a faked `run_child`, with the system given as `windows=`. The last part is real: the real launcher with a
guard module that fails, and the whole plugin in a folder whose name needs quoting.
test_crew_hook_direct_states.py holds the states of the project, the map and the interpreter.
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import crew_hook
import crew_hook_harness as h
import crew_selflimit
import record_golden_hooks as rgh

FAKE_BASH = "C:/fake/bash.exe"
both_systems = pytest.mark.parametrize("windows", [True, False], ids=["windows", "posix"])
both_arms = pytest.mark.parametrize("armed", [True, False], ids=["armed", "unarmed"])
needs_bash = pytest.mark.skipif(shutil.which("git") is None or crew_fixtures.resolve_bash() is None,
                                reason="needs git and a bash: crew-hook.sh was NOT run")


def _result(code=0, out=b"", err=b"", timed_out=False, error=""):
    return {"exit": None if timed_out or error else code, "stdout": out, "stderr": err, "timed_out": timed_out,
            "error": error, "pid": 1}


class Spy:
    """`run_child` replaced: a wrapper answers `wrapper`, the module of `script` answers `ended`, the rest exit 0."""

    def __init__(self, monkeypatch, script=None, ended=None, wrapper=None):
        self.started = []
        module = crew_hook.DIRECT[script].module if script else None

        def run(argv, raw, timeout, env, cwd=None):
            name = next(os.path.basename(str(part)) for part in argv if str(part).endswith((".sh", ".py")))
            self.started.append(name)
            if name == script:
                return dict(wrapper or _result(0, err=b"THE WRAPPER ANSWERED\n"))
            return dict(ended if name == module else _result(0))

        monkeypatch.setattr(crew_hook, "run_child", run)

    def of(self, script):
        """What was started for one row, in order: "wrapper" or "module"."""
        module = crew_hook.DIRECT[script].module if script in crew_hook.DIRECT else None
        return ["wrapper" if name == script else "module" for name in self.started if name in (script, module)]


def _payload(event, tool=None, **extra):
    said = {"hook_event_name": event, "session_id": "s-1", **extra}
    if tool:
        said.update(tool_name=tool, tool_input={"command": "ls", "file_path": "a", "content": "x"})
    if event == "UserPromptSubmit":
        said["prompt"] = "/crew:approve T-1"
    return json.dumps(said).encode()


def _dispatch(tmp_path, event, tool=None, *, windows=True, armed=True, env_extra=None, harness="claude", raw=None,
              seconds=30, folder_map=False, **kwargs):
    project = tmp_path / "project"
    crew = project / ".crew"
    crew.mkdir(parents=True, exist_ok=True)
    if folder_map:
        (crew / "verify.json").mkdir(exist_ok=True)
    else:
        (crew / "verify.json").write_text("{}", encoding="utf-8")
    env = {"CLAUDE_PROJECT_DIR": str(project), "MSYSTEM": "MINGW64", "TMPDIR": str(tmp_path), **(env_extra or {})}
    code, out, err = crew_hook.dispatch(
        event, harness, _payload(event, tool) if raw is None else raw, crew_hook.now_ms() + seconds * 1000, env,
        str(project), windows=windows, resolve_bash=lambda strict=True: (FAKE_BASH, ""),
        resolve_pwsh=lambda: (None, ""), armed_fn=lambda _root: armed, stop_state=str(tmp_path), **kwargs)
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


# --- the route ------------------------------------------------------------------------------------

EVENTS = [("PreToolUse", "Bash"), ("PreToolUse", "PowerShell"), ("PreToolUse", "Write"), ("PreToolUse", "Edit"),
          ("PreToolUse", "MultiEdit"), ("PreToolUse", "NotebookEdit"), ("PostToolUse", "Read"),
          ("UserPromptSubmit", None), ("SessionStart", None), ("SubagentStart", None), ("PreCompact", None),
          ("Notification", None), ("Stop", None)]
every_event = pytest.mark.parametrize("event,tool", EVENTS, ids=[f"{e}-{t}" if t else e for e, t in EVENTS])


def _rows(event, tool, windows, harness="claude"):
    return [argv[0] for _, argv in crew_hook.select(event, harness, {"tool_name": tool} if tool else {},
                                                    windows=windows)]


def test_the_events_above_reach_every_row_of_the_table():
    reached = {name for event, tool in EVENTS for name in _rows(event, tool, False)}

    assert {row.script for row in crew_hook.TABLE if row.script.endswith(".sh")} == reached


@both_systems
@every_event
@pytest.mark.parametrize("value", [None, "", "1", "no"], ids=["unset", "empty", "one", "other"])
def test_every_row_but_the_verify_gate_starts_its_python_file(value, event, tool, windows, tmp_path, monkeypatch):
    spy = Spy(monkeypatch)

    _dispatch(tmp_path, event, tool, windows=windows, env_extra={} if value is None else {"CREW_HOOK_DIRECT": value})

    rows = _rows(event, tool, windows)
    assert rows
    for script in rows:
        assert spy.of(script) == (["wrapper"] if script == "verify-gate.sh" else ["module"]), script


@both_systems
@every_event
@pytest.mark.parametrize("off", [{"env_extra": {"CREW_HOOK_DIRECT": "0"}}, {"direct": False}],
                         ids=["variable", "argument"])
def test_the_switch_puts_every_row_back_on_its_wrapper(off, event, tool, windows, tmp_path, monkeypatch):
    spy = Spy(monkeypatch)

    _dispatch(tmp_path, event, tool, windows=windows, **off)

    for script in _rows(event, tool, windows):
        assert spy.of(script) == ["wrapper"], script


@both_systems
def test_an_explicit_direct_wins_over_the_variable_for_a_guard(windows, tmp_path, monkeypatch):
    spy = Spy(monkeypatch)

    _dispatch(tmp_path, "PreToolUse", "Bash", windows=windows, direct=True, env_extra={"CREW_HOOK_DIRECT": "0"})

    assert spy.of("scope-guard.sh") == ["module"]


@both_systems
def test_codex_starts_the_python_file_too(windows, tmp_path, monkeypatch):
    spy = Spy(monkeypatch)

    code, _, _ = _dispatch(tmp_path, "SessionStart", windows=windows, harness="codex")

    assert code == 0 and spy.started == ["crew_context.py"] * len(_rows("SessionStart", None, windows, "codex"))
    assert spy.started


@pytest.mark.parametrize("script", sorted(crew_hook.DIRECT))
def test_a_row_whose_python_file_or_interpreter_is_missing_is_left_to_its_wrapper(script, tmp_path):
    env = {"CLAUDE_PROJECT_DIR": str(tmp_path), "TMPDIR": str(tmp_path), "MSYSTEM": "MINGW64"}
    (tmp_path / ".crew").mkdir()
    (tmp_path / ".crew" / "verify.json").write_text("{}", encoding="utf-8")
    raw = _payload("UserPromptSubmit") if script == "approval-hook.sh" else _payload("PreToolUse", "Bash")
    said = json.loads(raw)
    empty = tmp_path / "scripts"
    empty.mkdir()

    assert crew_hook.direct_plan([script], said, raw, env, h.SCRIPTS) is not None
    assert crew_hook.direct_plan([script], said, raw, env, str(empty)) is None
    assert crew_hook.direct_plan([script], said, raw, env, h.SCRIPTS, executable="") is None


@both_arms
def test_a_missing_wrapper_is_still_a_fault(armed, tmp_path, monkeypatch):
    scripts = tmp_path / "scripts"
    shutil.copytree(h.SCRIPTS, scripts, ignore=shutil.ignore_patterns("_test", "__pycache__"))
    (scripts / "scope-guard.sh").unlink()
    spy = Spy(monkeypatch)

    code, _, err = _dispatch(tmp_path, "PreToolUse", "Bash", armed=armed, scripts=str(scripts))

    assert code == (2 if armed else 0) and "scope-guard.sh is missing" in err and spy.of("scope-guard.sh") == []


# --- how a direct run can end -----------------------------------------------------------------------

GUARDS = {"scope-guard.sh": ("PreToolUse", "Bash", (0, 2)), "cloud-guard.sh": ("PreToolUse", "Bash", (0,)),
          "env-guard.sh": ("PreToolUse", "Bash", (0,)), "promote-gate.sh": ("PreToolUse", "Bash", (0, 2)),
          "role-write-guard.sh": ("PreToolUse", "Write", (0, 2)),
          "approval-hook.sh": ("UserPromptSubmit", None, (0, 2)), "completion-audit.sh": ("Stop", None, (0, 2))}
NOT_GUARDS = {"crew-context.sh": ("SubagentStart", None), "handoff-read.sh": ("SessionStart", None),
              "handoff-write.sh": ("PreCompact", None)}
CODES = [0, 1, 2, 3, 124, 126, 127, 137, -9, -15]


def test_the_guards_above_are_the_guards_of_the_table():
    assert set(GUARDS) | {"verify-gate.sh"} == {row.script for row in crew_hook.TABLE if row.guard
                                                and row.script.endswith(".sh")}
    assert crew_hook.SELF_LIMIT_EXIT == crew_selflimit.EXIT_CODE


@both_systems
@both_arms
@pytest.mark.parametrize("code", CODES)
@pytest.mark.parametrize("script", sorted(GUARDS))
def test_every_exit_of_every_guard(script, code, armed, windows, tmp_path, monkeypatch):
    event, tool, accepted = GUARDS[script]
    spy = Spy(monkeypatch, script, _result(code, err=b"THE MODULE SAID THIS\n"))

    got, _, err = _dispatch(tmp_path, event, tool, windows=windows, armed=armed)

    if code in accepted:
        assert got == code and spy.of(script) == ["module"] and "THE MODULE SAID THIS" in err
    elif script == "role-write-guard.sh":  # the payload names no role
        assert got == 0 and spy.of(script) == ["module"] and "allowing it unjudged (role '' is not" in err
    elif script == "promote-gate.sh" and code == 124:
        assert got == 2 and spy.of(script) == ["module"] and "PROMOTION BLOCKED" in err
        assert "THE MODULE SAID THIS" in err
    else:
        assert got == 0 and spy.of(script) == ["module", "wrapper"] and "THE WRAPPER ANSWERED" in err
        assert "THE MODULE SAID THIS" not in err


@both_systems
@both_arms
@pytest.mark.parametrize("script", sorted(GUARDS))
def test_a_guard_that_could_not_start_is_judged_by_its_wrapper(script, armed, windows, tmp_path, monkeypatch):
    event, tool, _ = GUARDS[script]
    spy = Spy(monkeypatch, script, _result(error="could not start python"), _result(2, err=b"THE WRAPPER REFUSED\n"))

    got, _, err = _dispatch(tmp_path, event, tool, windows=windows, armed=armed)

    assert got == 2 and "THE WRAPPER REFUSED" in err and spy.of(script) == ["module", "wrapper"]


@both_systems
@both_arms
@pytest.mark.parametrize("script", sorted(GUARDS))
def test_a_guard_that_times_out_is_a_fault_and_never_reaches_its_wrapper(script, armed, windows, tmp_path,
                                                                          monkeypatch):
    event, tool, _ = GUARDS[script]
    spy = Spy(monkeypatch, script, _result(timed_out=True))

    got, _, err = _dispatch(tmp_path, event, tool, windows=windows, armed=armed)

    assert got == (2 if armed else 0) and f"{script} timed out" in err
    assert spy.of(script) == ["module"] * (2 if script in crew_hook.RETRY_SAFE else 1)


@both_systems
@both_arms
@pytest.mark.parametrize("wrapper", [_result(1), _result(timed_out=True), _result(error="could not start bash")],
                         ids=["crashed", "timed-out", "not-started"])
@pytest.mark.parametrize("script", sorted(set(GUARDS) - {"role-write-guard.sh"}))
def test_a_guard_whose_wrapper_gives_no_answer_either(script, wrapper, armed, windows, tmp_path, monkeypatch):
    """A fault, which an unarmed repo lets pass. The promotion gate is a refusal in both."""
    event, tool, _ = GUARDS[script]
    Spy(monkeypatch, script, _result(3), wrapper)

    got, _, err = _dispatch(tmp_path, event, tool, windows=windows, armed=armed)

    gate = script == "promote-gate.sh"
    assert got == (2 if armed or gate else 0), err
    assert ("PROMOTION BLOCKED" in err) == gate
    if gate and wrapper["error"]:
        assert "could not start bash" in err


@both_systems
@pytest.mark.parametrize("code", [1, 2, 124, -9])
@pytest.mark.parametrize("script", sorted(NOT_GUARDS))
def test_a_row_that_is_no_guard_goes_to_its_wrapper_and_never_blocks(script, code, windows, tmp_path, monkeypatch):
    event, tool = NOT_GUARDS[script]
    spy = Spy(monkeypatch, script, _result(code))

    got, _, _ = _dispatch(tmp_path, event, tool, windows=windows)

    assert got == 0 and spy.of(script) == ["module", "wrapper"]


@both_systems
@pytest.mark.parametrize("script,event", [("notify.sh", "Notification"), ("platform-sync.sh", "SessionStart")])
def test_a_row_with_side_effects_is_never_run_twice(script, event, windows, tmp_path, monkeypatch):
    spy = Spy(monkeypatch, script, _result(-9))

    got, _, _ = _dispatch(tmp_path, event, windows=windows)

    assert got == 0 and spy.of(script) == ["module"]


# --- the promotion gate's three ways to be started ------------------------------------------------

ROUTES = {"plain": ("Bash", False), "power-shell": ("PowerShell", False), "as-wrapper": ("Bash", True),
          "power-shell-odd-map": ("PowerShell", True)}


@both_systems
@both_arms
@pytest.mark.parametrize("code", [1, 11, 124, 137, -9])
@pytest.mark.parametrize("route", sorted(ROUTES))
def test_a_gate_that_gives_no_decision(route, code, armed, windows, tmp_path, monkeypatch):
    """At its own time limit it is refused on every route; `--as-wrapper` is refused for any other end as well."""
    tool, folder_map = ROUTES[route]
    spy = Spy(monkeypatch, "promote-gate.sh", _result(code))

    got, _, err = _dispatch(tmp_path, "PreToolUse", tool, windows=windows, armed=armed, folder_map=folder_map)

    if code == 124 or route == "as-wrapper":
        assert got == 2 and "PROMOTION BLOCKED" in err and f"exit {code}" in err
        assert spy.of("promote-gate.sh") == ["module"]
    else:
        assert got == 0 and spy.of("promote-gate.sh") == ["module", "wrapper"]


@both_systems
@pytest.mark.parametrize("route", sorted(ROUTES))
def test_a_gate_that_could_not_start_is_judged_by_its_wrapper_on_every_route(route, windows, tmp_path, monkeypatch):
    tool, folder_map = ROUTES[route]
    spy = Spy(monkeypatch, "promote-gate.sh", _result(error="could not start python"))

    got, _, err = _dispatch(tmp_path, "PreToolUse", tool, windows=windows, folder_map=folder_map)

    assert got == 0 and "THE WRAPPER ANSWERED" in err and spy.of("promote-gate.sh") == ["module", "wrapper"]


def test_an_answer_given_without_a_wrapper_is_not_timed_as_one(tmp_path, monkeypatch):
    """scripts/measure-crew-hooks.py reads `fell_back` as "a bash ran"."""
    timing = tmp_path / "timing.crew-trace"
    Spy(monkeypatch, "promote-gate.sh", _result(124))
    _dispatch(tmp_path, "PreToolUse", "Bash", env_extra={"CREW_HOOK_TIMING_FILE": str(timing)})
    assert "fell_back" not in timing.read_text(encoding="utf-8")

    Spy(monkeypatch, "promote-gate.sh", _result(1))
    _dispatch(tmp_path, "PreToolUse", "Bash", env_extra={"CREW_HOOK_TIMING_FILE": str(timing)})
    assert "fell_back" in timing.read_text(encoding="utf-8")


# --- the prompt filter, and a payload that is not plain JSON ------------------------------------------

@needs_bash
@pytest.mark.parametrize("prompt", ["what is the plan", "please approve this plan", "I APPROVED it", "",
                                    "see /crew:approve in the docs"])
def test_a_prompt_that_approves_nothing_passes_by_either_route(prompt, tmp_path):
    root, home = rgh.build_repo(str(tmp_path), True)
    raw = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "s-1", "prompt": prompt}).encode()

    codes = [crew_hook.dispatch("UserPromptSubmit", "claude", raw, crew_hook.now_ms() + 120000,
                                rgh.env_for(root, home), root, windows=h.WINDOWS, direct=direct)[0]
             for direct in (False, True)]

    assert codes == [0, 0]


ROLE = {"hook_event_name": "PreToolUse", "tool_name": "Write", "agent_type": "crew:reviewer",
        "tool_input": {"file_path": "docs/a.md", "content": "x"}}


@needs_bash
@pytest.mark.parametrize("raw", [json.dumps(ROLE).encode(), json.dumps(ROLE).encode() + b"\0",
                                 json.dumps(ROLE).encode() + b'\0{"agent_type": "builder"}',
                                 json.dumps(ROLE).encode()[:-1], b"\xef\xbb\xbf" + json.dumps(ROLE).encode()],
                         ids=["plain", "nul-behind", "nul-and-another-role", "cut-off", "bom"])
def test_a_role_guard_refusal_is_not_lost_to_the_bytes_around_it(raw, tmp_path, monkeypatch):
    """The module is given what the wrapper gave it: the payload up to the first NUL."""
    rows = [row for row in crew_hook.TABLE if row.script == "role-write-guard.sh"]
    monkeypatch.setattr(crew_hook, "TABLE", tuple(rows))
    root, home = rgh.build_repo(str(tmp_path), True)

    codes = [crew_hook.dispatch("PreToolUse", "claude", raw, crew_hook.now_ms() + 120000, rgh.env_for(root, home),
                                root, windows=h.WINDOWS, direct=direct)[0] for direct in (False, True)]

    assert codes[1] >= codes[0], codes


@needs_bash
@pytest.mark.parametrize("raw", [b'{"hook_event_name": "UserPromptSubmit", "prompt": "/crew:approve T-9"}\0',
                                 b'{"hook_event_name": "UserPromptSubmit", "prompt": "/crew:app\0rove T-9"}',
                                 b'{"hook_event_name": "UserPromptSubmit", "prompt": "/crew:approve T-9"'],
                         ids=["nul-behind", "nul-in-the-name", "cut-off"])
def test_an_approval_prompt_gets_the_wrappers_answer_whatever_bytes_are_in_it(raw, tmp_path, monkeypatch):
    rows = [row for row in crew_hook.TABLE if row.script == "approval-hook.sh"]
    monkeypatch.setattr(crew_hook, "TABLE", tuple(rows))
    root, home = rgh.build_repo(str(tmp_path), True)

    wrapper, direct = [crew_hook.dispatch("UserPromptSubmit", "claude", raw, crew_hook.now_ms() + 120000,
                                          rgh.env_for(root, home), root, windows=h.WINDOWS, direct=way)
                       for way in (False, True)]

    said = b"".join(line for line in wrapper[2].splitlines(True) if b"ignored null byte" not in line)  # bash's own
    assert direct == (*wrapper[:2], said)


# --- a guard that fails, through the real launcher ------------------------------------------------------

def _plugin(dest):
    """A copy of the plugin (its scripts import siblings in skills/)."""
    shutil.copytree(os.path.dirname(os.path.dirname(h.SCRIPTS)), dest,
                    ignore=shutil.ignore_patterns("tests", "_test", "evals", "docs", "__pycache__"))
    return dest / "hooks" / "scripts"


KILLED = ("import os, signal, sys\n"
          "os.kill(os.getpid(), signal.SIGKILL) if hasattr(signal, 'SIGKILL') else sys.exit(137)\n")
FAILS = {"crash": "raise RuntimeError('boom')\n", "124": "import sys\nsys.exit(124)\n", "killed": KILLED,
         "hangs": "import time\ntime.sleep(60)\n", "missing": None}


def _launch(scripts, event, raw, root, home, launcher=True, **env_extra):
    env = dict(rgh.env_for(root, home), CLAUDE_PLUGIN_ROOT=str(scripts.parent.parent), **env_extra)
    start = [h.BASH, (scripts / "crew-hook.sh").as_posix()] if launcher else [sys.executable, "-X", "utf8",
                                                                              str(scripts / "crew_hook.py")]
    done = subprocess.run([*start, event], input=raw, capture_output=True, env=env, cwd=root, timeout=180, check=False)
    return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


def _failing_cases():
    kept = {("scope-guard.sh", "crash"), ("promote-gate.sh", "124"), ("role-write-guard.sh", "killed"),
            ("completion-audit.sh", "missing"), ("cloud-guard.sh", "124")}
    return [pytest.param(script, fails, id=f"{script[:-3]}-{fails}",
                         marks=() if (script, fails) in kept else (crew_fixtures.SLOW,))
            for script in sorted(GUARDS) for fails in sorted(FAILS)]


@needs_bash
@pytest.mark.parametrize("script,fails", _failing_cases())
@both_arms
def test_a_guard_that_fails_is_never_looser_than_its_wrapper(script, fails, armed, tmp_path):
    """The launcher, the dispatcher and the wrappers are the real ones; one module fails. Both routes run it.
    A module that hangs is given to the dispatcher itself: the launcher's watchdog ends the dispatcher 2 s after the
    deadline and answers in its place, on either route, if the hung processes took longer than that to end."""
    event, tool, _ = GUARDS[script]
    scripts = _plugin(tmp_path / "crew")
    module = scripts / crew_hook.DIRECT[script].module
    if FAILS[fails] is None:
        module.unlink()
    else:
        module.write_text(FAILS[fails], encoding="utf-8")
    raw = _payload(event, tool, **({"agent_type": "reviewer"} if script == "role-write-guard.sh" else {}))
    codes, said = {}, {}
    for route in ("0", "1"):
        root, home = rgh.build_repo(str(tmp_path / route), armed)
        extra = {"CREW_HOOK_DIRECT": route}
        if fails == "hangs":
            extra["CREW_HOOK_DEADLINE"] = str(crew_hook.now_ms() + 12000)
        codes[route], _, said[route] = _launch(scripts, event, raw, root, home, launcher=fails != "hangs", **extra)

    assert codes["1"] >= codes["0"], (codes, said)
    if armed:
        assert codes["1"] == 2, said["1"]


# --- a plugin folder whose name needs quoting -------------------------------------------------------------

def _odd_run(monkeypatch, tmp_path, folder, event, tool):
    """The dispatcher with the plugin and the project in `folder`: (exit code, [(module or wrapper, its exit)]).

    The repository is built in a plain folder and moved: the fixture approves its ticket inside this process, whose
    text encoding is not the hooks' own. The launcher is left out: on Windows Git Bash does not hand python a path
    with an apostrophe as a Windows path, so there it cannot start the dispatcher from such a folder at all."""
    scripts = _plugin(tmp_path / folder / "crew")
    rgh.build_repo(str(tmp_path / "made"), True)
    os.rename(tmp_path / "made", tmp_path / folder / "repo")
    root, home = str(tmp_path / folder / "repo" / "r"), str(tmp_path / folder / "repo" / "home")
    real, started = crew_hook.run_child, []

    def run(argv, raw, timeout, env, cwd=None):
        res = real(argv, raw, timeout, env, cwd=cwd)
        name = next(os.path.basename(str(part)) for part in argv if str(part).endswith((".sh", ".py")))
        started.append((name, res["exit"]))
        return res

    monkeypatch.setattr(crew_hook, "run_child", run)
    code, _, err = crew_hook.dispatch(event, "claude", _payload(event, tool), crew_hook.now_ms() + 120000,
                                      dict(rgh.env_for(root, home), TMPDIR=str(tmp_path), MSYSTEM="MINGW64"), root,
                                      windows=h.WINDOWS, scripts=str(scripts), armed_fn=lambda _root: True)
    return code, sorted(started), err


@needs_bash
@every_event
@pytest.mark.parametrize("name", ["it's here", "\u00fcml\u00e4ut", "a b"])
def test_a_plugin_and_project_folder_with_an_odd_name_change_no_answer(name, event, tool, tmp_path, monkeypatch):
    """Every row's own module runs and is believed: the same modules with the same exits as from a plain folder."""
    if event == "Stop":  # verify-gate.sh has no direct route
        monkeypatch.setattr(crew_hook, "TABLE", tuple(row for row in crew_hook.TABLE if row.script != "verify-gate.sh"))

    with monkeypatch.context() as patch:
        plain = _odd_run(patch, tmp_path, "plain", event, tool)
    odd = _odd_run(monkeypatch, tmp_path, name, event, tool)

    assert odd[:2] == plain[:2], (odd, plain)
    assert odd[1] and all(module.endswith(".py") for module, _ in odd[1]), odd


def test_the_comment_at_direct_names_the_rows_that_keep_their_wrapper():
    text = h.read_text(os.path.join(h.SCRIPTS, "crew_hook.py"))
    comment = text[text.index("# The direct route"):text.index("\nDirect = namedtuple")]

    assert re.search(r"A row that is not here \(verify-gate\.sh\) always runs its wrapper", comment)
    assert sys.executable  # what every direct row is started with
