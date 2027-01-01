"""CLDDEV-338: the direct route answers what the wrappers answered, state by state.

`crew_hook.dispatch` starts each hook's Python file itself on every system. The states here are the ones
a wrapper used to settle in shell: which project folder and which deployment map there is, what a guard's
exit that is no decision means, and which Python may run the dispatcher. Real repositories, the real
modules and the real wrappers, on this host's own system; where a module has to fail, a stand-in takes its
place in a copy of the scripts folder.

Every map state is run on both routes against the same expected decision, so the wrapper is the oracle and
the direct route may never be the looser of the two.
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
import record_golden_hooks as rgh
from _train_base import TRAIN_BASE, train_base_repo
from test_crew_hook_no_python import launch, tools_path
from test_crew_hook_python_install import WINGET

ROUTES = pytest.mark.parametrize("direct", [False, True], ids=["wrapper", "direct"])
BOTH_TOOLS = pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
needs_both = pytest.mark.skipif(shutil.which("git") is None or crew_fixtures.resolve_bash() is None,
                                reason="needs git and a bash: the wrapper route was NOT run")
DEPLOY = "deploy-prod"
MAP = json.dumps({"environments": {"prod": {
    "deploy": [DEPLOY], "rollback": "none", "rollbackReason": "the fixture deploys nothing",
    "requireReview": False, "reviewReason": "the fixture deploys nothing", "reviewWaiverSha": TRAIN_BASE}}})
REFUSED, PASSED = 2, 0
GIT_NOTE = "git could not tell whether"


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=str(root), check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL).stdout.strip()


def _commit(root, body=MAP):
    """A repository whose HEAD holds `body` as its map (None: no map)."""
    train_base_repo(root)
    (root / ".crew").mkdir()
    (root / "src").mkdir()
    (root / "src" / "a.txt").write_text("a\n", encoding="utf-8")
    if body is not None:
        (root / ".crew" / "verify.json").write_text(body, encoding="utf-8", newline="\n")
        _git(root, "add", "-f", ".crew/verify.json")
    _git(root, "add", "src")
    _git(root, "commit", "-q", "-m", "fixture")
    return root


def _map(root):
    return root / ".crew" / "verify.json"


def _link(target, link):
    try:
        os.symlink(target, link, target_is_directory=os.path.isdir(target))
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"this host cannot make a symlink: {exc}")


# --- the map states -------------------------------------------------------------------------------

def _regular(root):
    _map(_commit(root)).write_text(MAP + "\n", encoding="utf-8")  # differs from HEAD, so its deploy is refused


def _link_to_file(root):
    _commit(root, None)
    (root / "map.json").write_text(MAP, encoding="utf-8")
    _link(root / "map.json", _map(root))


def _link_to_folder(root):
    _commit(root, None)
    (root / "maps").mkdir()
    _link(root / "maps", _map(root))


def _folder(root):
    _commit(root, None)
    _map(root).mkdir()


def _dangling_over_committed(root):
    _map(_commit(root)).unlink()
    _link(root / "gone.json", _map(root))


def _dangling(root):
    _commit(root, None)
    _link(root / "gone.json", _map(root))


def _fifo(root):
    _commit(root, None)
    os.mkfifo(_map(root))


def _not_json(root):
    _commit(root, "{ not json")


def _unreadable(root):
    _regular(root)
    _map(root).chmod(0)


def _deleted(root):
    _map(_commit(root)).unlink()


def _folder_gone(root):
    shutil.rmtree(_commit(root) / ".crew")


def _no_map(root):
    _commit(root, None)


def _no_repository(root):
    root.mkdir()


def _no_commit(root):
    root.mkdir()
    _git(root, "init", "-q")


STATES = {
    "regular": (_regular, REFUSED), "link-to-the-map": (_link_to_file, REFUSED),
    "link-to-a-folder": (_link_to_folder, REFUSED), "a-folder": (_folder, REFUSED),
    "dangling-over-a-committed-map": (_dangling_over_committed, REFUSED),
    "dangling-with-none-committed": (_dangling, PASSED), "not-json": (_not_json, REFUSED),
    "deleted-but-committed": (_deleted, REFUSED), "whole-folder-deleted": (_folder_gone, REFUSED),
    "no-map": (_no_map, PASSED), "no-repository": (_no_repository, PASSED), "no-commit-yet": (_no_commit, PASSED),
}
if hasattr(os, "mkfifo"):
    STATES["fifo"] = (_fifo, REFUSED)
if hasattr(os, "geteuid") and os.geteuid() != 0:  # root reads it all the same
    STATES["unreadable"] = (_unreadable, REFUSED)
# The gate ends with a code of its own for this one, which is no decision: its wrapper turns it into the refusal.
# A map it may not read it refuses itself.
WRAPPER_ANSWERS = {("not-json", "Bash")}


def _payload(tool, command=DEPLOY, **extra):
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": command},
                       "session_id": "s-1", **extra}).encode()


def _only(monkeypatch, script, timeout=None):
    """The dispatcher's table holding only `script`'s rows, with `timeout` seconds each."""
    rows = [row for row in crew_hook.TABLE if row.script == script]
    monkeypatch.setattr(crew_hook, "TABLE", tuple(row._replace(timeout=timeout or row.timeout) for row in rows))


def _record_starts(monkeypatch):
    real, started = crew_hook.run_child, []

    def run(argv, raw, timeout, env, cwd=None):
        started.append([str(part) for part in argv])
        return real(argv, raw, timeout, env, cwd=cwd)

    monkeypatch.setattr(crew_hook, "run_child", run)
    return started


def _wrappers(started):
    return [os.path.basename(part) for argv in started for part in argv if part.endswith(".sh")]


def _gate(monkeypatch, tmp_path, root, tool, direct, *, payload=None, project=None, armed=True, env_extra=None):
    """(exit, stderr, what was started) of the promotion gate's row on one call."""
    _only(monkeypatch, "promote-gate.sh")
    started = _record_starts(monkeypatch)
    env = rgh.env_for(str(root) if project is None else project, str(tmp_path / "home"))
    for name, value in (env_extra or {}).items():
        env[name] = value
        monkeypatch.setenv(name, value)
    code, _, err = crew_hook.dispatch("PreToolUse", "claude", payload or _payload(tool),
                                      crew_hook.now_ms() + 120000, env, env["CLAUDE_PROJECT_DIR"],
                                      windows=h.WINDOWS, armed_fn=lambda _root: armed, direct=direct)
    return code, err.decode("utf-8", "replace"), started


@needs_both
@ROUTES
@BOTH_TOOLS
@pytest.mark.parametrize("state", sorted(STATES))
def test_every_map_state_is_judged_as_the_wrapper_judged_it(state, tool, direct, tmp_path, monkeypatch):
    build, expected = STATES[state]
    root = tmp_path / "repo"
    build(root)

    code, err, started = _gate(monkeypatch, tmp_path, root, tool, direct)

    assert code == expected, err
    assert ("PROMOTION BLOCKED" in err) == (expected == REFUSED), err
    assert GIT_NOTE not in err
    if direct:
        assert _wrappers(started) == (["promote-gate.sh"] if (state, tool) in WRAPPER_ANSWERS else []), started


@needs_both
@ROUTES
@BOTH_TOOLS
@pytest.mark.parametrize("state", ["regular", "link-to-the-map", "deleted-but-committed", "whole-folder-deleted"])
def test_a_command_that_deploys_nothing_passes_in_every_map_state(state, tool, direct, tmp_path, monkeypatch):
    root = tmp_path / "repo"
    STATES[state][0](root)

    code, err, _ = _gate(monkeypatch, tmp_path, root, tool, direct, payload=_payload(tool, "npm test"))

    assert code == 0, err


@needs_both
@ROUTES
@BOTH_TOOLS
@pytest.mark.parametrize("name", ["with space", "it's", "\u00fcml\u00e4ut", "linked"])
def test_the_name_of_the_project_folder_changes_nothing(name, tool, direct, tmp_path, monkeypatch):
    root = tmp_path / name
    _regular(tmp_path / "real" if name == "linked" else root)
    if name == "linked":
        _link(tmp_path / "real", root)

    code, err, started = _gate(monkeypatch, tmp_path, root, tool, direct)

    assert code == 2 and "PROMOTION BLOCKED" in err, err
    if direct:
        assert _wrappers(started) == []


@needs_both
@ROUTES
@BOTH_TOOLS
@pytest.mark.parametrize("state", ["regular", "link-to-the-map", "deleted-but-committed"])
@pytest.mark.parametrize("spelling", ["relative", "unset"])
def test_a_project_folder_named_from_the_current_one_is_entered_once(spelling, state, tool, direct, tmp_path,
                                                                     monkeypatch):
    root = tmp_path / "repo"
    STATES[state][0](root)
    monkeypatch.chdir(tmp_path if spelling == "relative" else root)

    code, err, _ = _gate(monkeypatch, tmp_path, root, tool, direct,
                         project="repo" if spelling == "relative" else "")

    assert code == 2 and "PROMOTION BLOCKED" in err, err


@needs_both
@ROUTES
@BOTH_TOOLS
@pytest.mark.parametrize("project", ["gone", "a-file"])
def test_a_project_folder_that_cannot_be_entered_passes(project, tool, direct, tmp_path, monkeypatch):
    _regular(tmp_path / "repo")
    (tmp_path / "a-file").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path / "repo")  # the dispatcher's own folder holds a map: it must not be judged

    code, err, _ = _gate(monkeypatch, tmp_path, None, tool, direct, project=str(tmp_path / project))

    assert code == 0 and "PROMOTION BLOCKED" not in err, err


@needs_both
@BOTH_TOOLS
def test_a_relative_project_folder_that_holds_one_of_its_own_name_is_entered_once(tool, tmp_path, monkeypatch):
    """Entered twice, `repo` is `repo/repo`, which has a map that declares nothing."""
    _regular(tmp_path / "repo")
    inner = tmp_path / "repo" / "repo" / ".crew"
    inner.mkdir(parents=True)
    (inner / "verify.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    code, err, _ = _gate(monkeypatch, tmp_path, None, tool, True, project="repo")

    assert code == 2 and "PROMOTION BLOCKED" in err, err


@needs_both
@ROUTES
@BOTH_TOOLS
@pytest.mark.parametrize("state", ["regular", "link-to-the-map", "deleted-but-committed"])
def test_a_nul_behind_the_payload_does_not_hide_the_deploy(state, tool, direct, tmp_path, monkeypatch):
    root = tmp_path / "repo"
    STATES[state][0](root)

    code, err, _ = _gate(monkeypatch, tmp_path, root, tool, direct, payload=_payload(tool) + b"\0")

    assert code == 2, err


@needs_both
@pytest.mark.parametrize("payload", [b"{not json", b"", b'{"tool_input": {"command": "deploy-prod"}}',
                                     b'{"tool_name": 7}'], ids=["not-json", "empty", "no-tool", "not-a-name"])
def test_a_payload_that_names_no_tool_is_left_to_the_wrapper(payload, tmp_path):
    root = tmp_path / "repo"
    _regular(root)

    plan = crew_hook.direct_plan(["promote-gate.sh"], crew_hook.parse_payload(payload), payload,
                                 {"CLAUDE_PROJECT_DIR": str(root)}, h.SCRIPTS)

    assert plan is None


# --- git gives no answer ---------------------------------------------------------------------------

class _Git:
    """`subprocess.run` for the probe: the real one until call `at`, which then ends as `how` says."""

    def __init__(self, monkeypatch, how, at=1):
        self.calls, self.how, self.at, self.real = [], how, at, subprocess.run
        monkeypatch.setattr(crew_hook.subprocess, "run", self)

    def __call__(self, argv, **kwargs):
        self.calls.append(kwargs.get("timeout"))
        if len(self.calls) == self.at:
            raise self.how
        return self.real(argv, check=kwargs.pop("check", False), **kwargs)


@needs_both
@BOTH_TOOLS
@pytest.mark.parametrize("how", [subprocess.TimeoutExpired("git", 5), FileNotFoundError("git")],
                         ids=["timed-out", "missing"])
@pytest.mark.parametrize("at", [1, 2])
def test_a_git_that_gives_no_answer_leaves_the_call_to_the_wrapper(at, how, tool, tmp_path, monkeypatch):
    root = tmp_path / "repo"
    _drop_object("HEAD")(root)  # the first question is an error, so there is a second one
    git = _Git(monkeypatch, how, at)

    plan = crew_hook.direct_plan(["promote-gate.sh"], {"tool_name": tool}, _payload(tool),
                                 {"CLAUDE_PROJECT_DIR": str(root)}, h.SCRIPTS)

    assert plan is None and len(git.calls) == at
    assert all(0 < limit <= crew_hook.GIT_PROBE_SECONDS for limit in git.calls)


@needs_both
@BOTH_TOOLS
def test_a_git_that_is_not_installed_leaves_the_call_to_the_wrapper(tool, tmp_path, monkeypatch):
    import crew_common  # pylint: disable=import-outside-toplevel

    def gone(name):
        raise FileNotFoundError(name)

    root = tmp_path / "repo"
    _no_map(root)
    monkeypatch.setattr(crew_common, "require_tool", gone)

    assert crew_hook.direct_plan(["promote-gate.sh"], {"tool_name": tool}, _payload(tool),
                                 {"CLAUDE_PROJECT_DIR": str(root)}, h.SCRIPTS) is None


# --- git answers with an error --------------------------------------------------------------------

def _drop_object(rev):
    def build(root):
        _deleted(root)
        sha = _git(root, "rev-parse", rev)
        loose = root / ".git" / "objects" / sha[:2] / sha[2:]
        loose.chmod(0o600)  # git writes objects read-only, which Windows will not unlink
        loose.unlink()
        return {}
    return build


def _broken_head(root):
    _deleted(root)
    (root / ".git" / "HEAD").write_text("nonsense\n", encoding="utf-8")
    return {}


def _main_checkout_gone(root):
    main = root.parent / "main"
    _commit(main)
    _git(main, "worktree", "add", "-q", "-b", "linked", str(root))
    _map(root).unlink()
    main.rename(root.parent / "moved")
    return {}


def _another_owner(root):
    """git's own test switch for a repository that belongs to someone else. The system and global settings
    are left out: a `safe.directory = *` there would hide the refusal."""
    _deleted(root)
    return {"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_COUNT": "0"}


GIT_ERRORS = {"no-commit-object": _drop_object("HEAD"), "no-tree-object": _drop_object("HEAD^{tree}"),
              "no-subtree-object": _drop_object("HEAD:.crew"), "broken-head": _broken_head,
              "main-checkout-gone": _main_checkout_gone, "another-owner": _another_owner}


@needs_both
@ROUTES
@BOTH_TOOLS
@pytest.mark.parametrize("armed", [True, False], ids=["armed", "unarmed"])
@pytest.mark.parametrize("state", sorted(GIT_ERRORS))
def test_no_map_and_a_git_that_answers_with_an_error_passes_and_says_so(state, armed, tool, direct, tmp_path,
                                                                        monkeypatch):
    root = tmp_path / "repo"
    env_extra = GIT_ERRORS[state](root)

    code, err, started = _gate(monkeypatch, tmp_path, root, tool, direct, armed=armed, env_extra=env_extra)

    assert code == 0 and "PROMOTION BLOCKED" not in err, err
    if direct:
        assert started == []
        assert GIT_NOTE in err and re.search(r"git exit \d+", err), err


@needs_both
@BOTH_TOOLS
def test_the_git_note_is_also_a_message_for_the_user(tool, tmp_path, monkeypatch):
    """Claude Code keeps the stderr of a hook that exits 0 in its debug log; `systemMessage` is the field it shows."""
    root = tmp_path / "repo"
    _drop_object("HEAD")(root)
    _only(monkeypatch, "promote-gate.sh")
    env = rgh.env_for(str(root), str(tmp_path / "home"))

    code, out, err = crew_hook.dispatch("PreToolUse", "claude", _payload(tool), crew_hook.now_ms() + 60000, env,
                                        str(root), windows=h.WINDOWS, armed_fn=lambda _root: True, direct=True)

    said = json.loads(out)
    assert code == 0 and said["systemMessage"] in err.decode("utf-8")
    assert GIT_NOTE in said["systemMessage"] and "permissionDecision" not in out.decode("utf-8")


@needs_both
@BOTH_TOOLS
def test_a_git_dir_that_names_no_repository_is_an_error_and_not_no_repository(tool, tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    env_extra = {"GIT_DIR": str(tmp_path / "gone.git")}

    code, err, _ = _gate(monkeypatch, tmp_path, root, tool, True, env_extra=env_extra)

    assert code == 0 and GIT_NOTE in err, err


# --- a guard that ends without a decision: the role guard ------------------------------------------

def _scripts(tmp_path, module, source):
    """A copy of the plugin (its scripts import siblings in skills/) with `module` replaced."""
    plugin = os.path.dirname(os.path.dirname(h.SCRIPTS))
    dest = tmp_path / "crew"
    shutil.copytree(plugin, dest, ignore=shutil.ignore_patterns("tests", "_test", "evals", "docs", "__pycache__"))
    (dest / "hooks" / "scripts" / module).write_text(source, encoding="utf-8")
    return str(dest / "hooks" / "scripts")


ENDS_124 = "import sys\nsys.stdin.buffer.read()\nsys.exit(124)\n"
CRASHES = "raise RuntimeError('boom')\n"
HANGS_THEN_124 = ("import os, sys, time\nseen = __file__ + '.seen'\n"
                  "if not os.path.exists(seen):\n    open(seen, 'w').close()\n    time.sleep(60)\nsys.exit(124)\n")
WRITE = {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": "a", "content": "x"}}
ROLES = {
    "restricted": (json.dumps({**WRITE, "agent_type": "reviewer"}), 2, "restricted role 'reviewer'"),
    "restricted-with-prefix-and-case": (json.dumps({**WRITE, "agent_type": "Crew:SECURITY"}), 2,
                                        "restricted role 'SECURITY'"),
    "no-role": (json.dumps(WRITE), 0, "role '' is not restricted"),
    "another-role": (json.dumps({**WRITE, "agent_type": "crew:builder"}), 0, "role 'builder' is not restricted"),
    "unreadable-role": (json.dumps({**WRITE, "agent_type": 7}), 2, "could not read a value"),
    "first-of-two": ('{"agent_type": "pm", "agent_type": "builder"}', 2, "restricted role 'pm'"),
    "padded": (json.dumps({**WRITE, "agent_type": " pm"}), 0, "role ' pm' is not restricted"),
    "after-a-nul": ('{"tool_name": "Write"}\0{"agent_type": "pm"}', 0, "role '' is not restricted"),
}


def _role(monkeypatch, tmp_path, scripts, payload, direct, armed, seconds=60.0, timeout=None):
    _only(monkeypatch, "role-write-guard.sh", timeout)
    started = _record_starts(monkeypatch)
    root = tmp_path / "project"
    root.mkdir()
    env = rgh.env_for(str(root), str(tmp_path / "home"))
    code, _, err = crew_hook.dispatch("PreToolUse", "claude", payload.encode(),
                                      crew_hook.now_ms() + int(seconds * 1000), env, str(root), windows=h.WINDOWS,
                                      scripts=scripts, armed_fn=lambda _root: armed, direct=direct)
    return code, err.decode("utf-8", "replace"), started


@needs_both
@ROUTES
@pytest.mark.parametrize("armed", [True, False], ids=["armed", "unarmed"])
@pytest.mark.parametrize("role", sorted(ROLES))
def test_a_role_guard_that_ends_with_its_own_time_limit_gives_the_wrappers_answer(role, armed, direct, tmp_path,
                                                                                  monkeypatch):
    payload, expected, says = ROLES[role]
    scripts = _scripts(tmp_path, "role_write_guard.py", ENDS_124)

    code, err, started = _role(monkeypatch, tmp_path, scripts, payload, direct, armed)

    assert code == expected and says in err, err
    assert "to judge this write (exit 124)" in err, err
    if direct:
        assert _wrappers(started) == [] and len(started) == 1


@needs_both
@ROUTES
@pytest.mark.parametrize("role", ["restricted", "no-role", "unreadable-role"])
def test_a_role_guard_that_crashes_gives_the_wrappers_answer(role, direct, tmp_path, monkeypatch):
    payload, expected, says = ROLES[role]
    scripts = _scripts(tmp_path, "role_write_guard.py", CRASHES)

    code, err, started = _role(monkeypatch, tmp_path, scripts, payload, direct, True)

    assert code == expected and says in err, err
    if direct:
        assert _wrappers(started) == []


@needs_both
@pytest.mark.parametrize("armed", [True, False], ids=["armed", "unarmed"])
@pytest.mark.parametrize("role", ["restricted", "no-role", "unreadable-role"])
def test_a_role_guard_whose_retry_ends_with_124_needs_no_time_for_a_wrapper(role, armed, tmp_path, monkeypatch):
    """The first run is killed at the row's limit, and the retry ends itself."""
    payload, expected, says = ROLES[role]
    scripts = _scripts(tmp_path, "role_write_guard.py", HANGS_THEN_124)

    code, err, started = _role(monkeypatch, tmp_path, scripts, payload, True, armed, seconds=40.0, timeout=3)

    assert code == expected and says in err, err
    assert _wrappers(started) == [] and len(started) == 2


@needs_both
@pytest.mark.parametrize("armed", [True, False], ids=["armed", "unarmed"])
@pytest.mark.parametrize("role", ["restricted", "no-role", "unreadable-role"])
def test_a_role_guard_started_late_still_gives_its_answer(role, armed, tmp_path, monkeypatch):
    """`dispatch` got the payload with little of the deadline left; the module ends as that runs out."""
    payload, expected, says = ROLES[role]
    scripts = _scripts(tmp_path, "role_write_guard.py", "import sys, time\ntime.sleep(3)\nsys.exit(124)\n")

    code, err, started = _role(monkeypatch, tmp_path, scripts, payload, True, armed, seconds=7.0)

    assert code == expected and says in err, err
    assert _wrappers(started) == []


def test_the_restricted_names_are_the_wrappers():
    text = h.read_text(os.path.join(h.SCRIPTS, "role-write-guard.sh"))
    names = re.search(r"^\s*(explorer\|[a-z|]+)\) return 0 ;;$", text, re.MULTILINE).group(1)

    assert tuple(names.split("|")) == crew_hook.RESTRICTED_ROLES


# --- a promotion gate that ends without a decision --------------------------------------------------

@needs_both
@BOTH_TOOLS
@pytest.mark.parametrize("armed", [True, False], ids=["armed", "unarmed"])
@pytest.mark.parametrize("state", ["regular", "deleted-but-committed"])
def test_a_gate_at_its_own_time_limit_is_a_refusal_and_no_wrapper_is_started(state, armed, tool, tmp_path,
                                                                             monkeypatch):
    root = tmp_path / "repo"
    STATES[state][0](root)
    scripts = _scripts(tmp_path, "_promote_gate.py", ENDS_124)
    _only(monkeypatch, "promote-gate.sh")
    started = _record_starts(monkeypatch)
    env = rgh.env_for(str(root), str(tmp_path / "home"))

    code, _, err = crew_hook.dispatch("PreToolUse", "claude", _payload(tool), crew_hook.now_ms() + 60000, env,
                                      str(root), windows=h.WINDOWS, scripts=scripts, armed_fn=lambda _root: armed,
                                      direct=True)

    assert code == 2 and b"PROMOTION BLOCKED" in err and b"124" in err, err
    assert _wrappers(started) == [] and len(started) == 1


@needs_both
@BOTH_TOOLS
@pytest.mark.parametrize("armed", [True, False], ids=["armed", "unarmed"])
def test_a_gate_that_crashes_with_no_time_left_for_the_wrapper_is_a_refusal(armed, tool, tmp_path, monkeypatch):
    root = tmp_path / "repo"
    _regular(root)
    scripts = _scripts(tmp_path, "_promote_gate.py", "import time\ntime.sleep(2.5)\nraise RuntimeError('late')\n")
    with open(os.path.join(scripts, "promote-gate.sh"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("#!/usr/bin/env bash\nsleep 30\n")
    _only(monkeypatch, "promote-gate.sh")
    env = rgh.env_for(str(root), str(tmp_path / "home"))

    code, _, err = crew_hook.dispatch("PreToolUse", "claude", _payload(tool), crew_hook.now_ms() + 4000, env,
                                      str(root), windows=h.WINDOWS, scripts=scripts, armed_fn=lambda _root: armed,
                                      direct=True)

    assert code == 2 and b"PROMOTION BLOCKED" in err, err


# --- the Python that runs the dispatcher -----------------------------------------------------------

class _Untouched:
    """A stdin that fails the test when anything is asked of it."""

    def __getattr__(self, name):
        raise AssertionError(f"stdin.{name} was used before the version was checked")


@pytest.mark.parametrize("direct", [None, "0", "1"])
@pytest.mark.parametrize("version", [(2, 7, 18), (3, 6, 15), (3, 7, 17)])
def test_an_old_python_answers_1_and_leaves_the_payload_unread(version, direct, monkeypatch):
    monkeypatch.setattr(sys, "version_info", version)
    env = {} if direct is None else {"CREW_HOOK_DIRECT": direct}

    assert crew_hook.main(["PreToolUse"], stdin=_Untouched(), env=env) == 1


@pytest.mark.parametrize("version", [(3, 8, 0), (3, 10, 1), (4, 0, 0)])
def test_a_python_that_is_new_enough_goes_on(version, monkeypatch):
    monkeypatch.setattr(sys, "version_info", version)

    assert crew_hook.main(["no such event"], stdin=_Untouched(), env={}) == 0


# A python3 that says it is 3.7: nothing for the launcher's own probe, and the real dispatcher with that version.
STAND_IN = """#!/bin/sh
printf 'x' >> "{log}"
if [ "$1" = -E ]; then shift 4; [ "$1" != -B ] || shift; fi  # the launcher's own flags
case "$1" in -*) exit 0 ;; esac
exec "{python}" -c 'import os, runpy, sys
sys.version_info = (3, 7, 9, "final", 0)
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
runpy.run_path(sys.argv[0], run_name="__main__")' "$@"
"""


def _launch_old(tmp_path, payload, better, env_extra=None):
    """(exit, stderr, the rows that were judged) with the 3.7 stand-in first on PATH."""
    root, home = rgh.build_repo(str(tmp_path), True)
    old, log, trace = tmp_path / "old", tmp_path / "started", tmp_path / "trace.crew-trace"
    old.mkdir()
    with open(old / "python3", "w", encoding="utf-8", newline="\n") as handle:
        handle.write(STAND_IN.format(log=log.as_posix(), python=sys.executable.replace("\\", "/")))
    (old / "python3").chmod(0o755)
    path = [str(old), tools_path("plain", str(tmp_path / "tools"))]
    if better:
        path.append(os.path.dirname(os.path.realpath(sys.executable)))
    env = {"HOME": home, "USERPROFILE": home, "CLAUDE_PROJECT_DIR": root, "CREW_HOOK_TRACE_FILE": str(trace)}
    env.update(env_extra or {})
    (tmp_path / "tmp").mkdir()

    code, _, err, _ = launch("PreToolUse", payload, root, env, os.pathsep.join(path), str(tmp_path / "tmp"))

    assert log.read_text(encoding="utf-8").startswith("x"), "the stand-in was never started"
    ran = [line.split()[1] for line in h.read_text(str(trace)).splitlines()] if trace.exists() else []
    return code, err, sorted(ran)


@needs_both
@pytest.mark.parametrize("env_extra", [None, {"CREW_HOOK_DIRECT": "0"}], ids=["default", "wrappers"])
def test_an_old_python3_in_front_of_a_better_one_is_passed_over_and_the_call_judged_once(env_extra, tmp_path):
    payload = json.dumps({**WRITE, "agent_type": "crew:reviewer"})

    code, err, ran = _launch_old(tmp_path, payload, True, env_extra)

    assert code == 2 and "ROLE WRITE BLOCKED" in err, err
    assert ran == ["role-write-guard.sh", "scope-guard.sh"]


@needs_both
@pytest.mark.parametrize("payload,expected", [(json.dumps(WRITE), 2), (_payload("Bash", WINGET).decode(), 0)],
                         ids=["a-write", "the-install-command"])
def test_an_old_python3_alone_is_answered_as_no_python(payload, expected, tmp_path):
    code, err, ran = _launch_old(tmp_path, payload, False)

    assert code == expected and ran == [], err
