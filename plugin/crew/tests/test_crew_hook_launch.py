"""CLDDEV-417: crew starts its Python files the same way everywhere, whatever PYTHON* variables the caller has.

`Seen` keeps two logs. `loaded` is written by a module the environment names: a line there is a Python process that
took the environment's word. `started` is written by the test virtualenv for every Python whatever its flags, so an
empty `loaded` can be told from a hook that never ran. verify-gate.sh has its own file, test_crew_hook_launch_gate.py.
"""
import ast
import json
import os
import pathlib
import re
import shutil
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import crew_hook
import crew_hook_harness as h
import crew_instructions
import crew_worktrees
import record_golden_hooks as rgh
import test_promote_gate_review as receipts
import test_promote_review_external as external
from test_crew_hook_launch_gate import _entries, _writer

SCRIPTS = pathlib.Path(h.SCRIPTS)
needs_bash = pytest.mark.skipif(h.BASH is None, reason="no bash - crew-hook.sh was NOT run")
native = pytest.mark.skipif(not h.WINDOWS or h.PWSH is None, reason="Windows with pwsh only")
ROUTES = pytest.mark.parametrize("direct", ["1", "0"], ids=["direct", "wrapper"])
LONG = "echo " + "x" * 5000
BUILDS = "python3 - <<'EOF'\nx = chr(118)\nopen('n.txt', 'w').write(x)\nEOF\n"
CASES = {name: (event, payload) for event, name, payload in rgh._cases()}  # pylint: disable=protected-access


class Seen:
    """The planted folder, the two logs and the environment that carries them."""

    def __init__(self, base, module="sitecustomize.py"):
        self.named, self.base = base / "named", base
        self.named.mkdir()
        (self.named / module).write_text(_writer(base / "loaded"), encoding="utf-8")
        (base / "start.py").write_text(_writer(base / "started"), encoding="utf-8")
        self.env = {"PYTHONPATH": str(self.named), "CREW_TEST_START_FILE": str(base / "start.py")}

    @property
    def loaded(self):
        return _entries(self.base / "loaded")

    @property
    def starts(self):
        return _entries(self.base / "started")

    @property
    def started(self):
        return {os.path.basename(word) for argv in self.starts for word in argv if word.endswith(".py")}


def _launch(event, payload, root, home, env, scripts=SCRIPTS):
    """(exit code, stderr then stdout: a guard refuses with exit 2 or with a `deny` on stdout)."""
    full = dict(rgh.env_for(root, home), **env)
    data = payload if isinstance(payload, bytes) else rgh._encode(payload, "", root)  # pylint: disable=protected-access
    full = {name: value for name, value in full.items() if value is not None}
    argv = [h.BASH, (pathlib.Path(scripts) / "crew-hook.sh").as_posix(), event]
    done = subprocess.run(crew_fixtures.bash_command(argv), input=data, capture_output=True, env=full, cwd=root,
                          timeout=180, check=False)
    return done.returncode, (done.stderr + done.stdout).decode("utf-8", "replace")


def _copied_plugin(folder):
    """A copy of the plugin's code; its hooks/scripts folder."""
    left_out = shutil.ignore_patterns("__pycache__", "_test", "tests", "*.md")
    shutil.copytree(SCRIPTS.parents[1], folder, ignore=left_out)
    return folder / "hooks" / "scripts"


def _bash(command):
    return rgh._tool("Bash", command=command)  # pylint: disable=protected-access


def test_the_planted_module_does_load_where_nothing_stops_it(tmp_path, seam_python):
    """The control for every empty log below."""
    seen = Seen(tmp_path)
    subprocess.run([seam_python, "-c", "pass"], env=dict(os.environ, **seen.env), check=True, timeout=60)

    assert len(seen.loaded) == 1


@needs_bash
@ROUTES
@pytest.mark.parametrize("event,name,armed,runs", [
    ("PreToolUse", "bash-plain", True, {"_promote_gate.py", "cloud_guard.py", "env_guard.py", "scope_guard.py"}),
    ("PreToolUse", "write-in-touch", True, {"role_write_guard.py", "scope_guard.py"}),
    ("PostToolUse", "read", True, {"crew_context.py"}),
    ("SessionStart", "startup", True, {"crew_context.py", "crew_platform.py", "crew_handoff_read.py"}),
    ("UserPromptSubmit", "approve-ticket", True, {"approval_hook.py", "crew_context.py"}),
    ("SubagentStart", "reviewer", True, {"crew_context.py"}),
    ("PreCompact", "manual", True, {"crew_handoff_write.py", "crew_autopilot.py"}),
    ("Notification", "idle", True, {"crew_notify.py"}),
    ("Stop", "clean-tree", False, {"completion_audit.py"}),
])
def test_an_event_starts_its_files_alone(event, name, armed, runs, direct, tmp_path):
    root, home = rgh.build_repo(str(tmp_path), armed)
    seen = Seen(tmp_path)

    code, err = _launch(event, CASES[name][1], root, home, dict(seen.env, CREW_HOOK_DIRECT=direct))

    assert code == 0, err
    assert runs | {"crew_hook.py"} <= seen.started, err
    assert seen.loaded == []


@needs_bash
@ROUTES
@pytest.mark.parametrize("command,child", [(LONG, "scope_guard.py"), (BUILDS, "scope_fold.py")],
                         ids=["long", "builds-names"])
def test_a_guards_own_child_starts_alone(command, child, direct, tmp_path):
    root, home = rgh.build_repo(str(tmp_path), True)
    seen = Seen(tmp_path)

    code, err = _launch("PreToolUse", _bash(command), root, home, dict(seen.env, CREW_HOOK_DIRECT=direct))

    assert code == 0 and child in seen.started, err
    assert seen.loaded == []


@needs_bash
@pytest.mark.parametrize("script,payload,starts", [
    ("scope-guard.sh", _bash(LONG), "scope_guard.py"), ("scope-guard.sh", _bash(BUILDS), "scope_fold.py"),
    ("approval-hook.sh", CASES["approve-ticket"][1], "approval_hook.py"),
    ("completion-audit.sh", CASES["clean-tree"][1], "completion_audit.py")],
    ids=["judge", "fold", "approval", "audit"])
def test_a_wrapper_started_by_hand_starts_its_file_and_that_files_child_alone(script, payload, starts, tmp_path):
    """No dispatcher, so nothing has cleared the environment: the flags at each start are all there is."""
    root, home = rgh.build_repo(str(tmp_path), True)
    seen = Seen(tmp_path)
    env = dict(rgh.env_for(root, home), **seen.env)

    subprocess.run([h.BASH, (SCRIPTS / script).as_posix()], input=json.dumps(dict(payload, cwd=root)).encode(),
                   capture_output=True, env=env, cwd=root, timeout=180, check=False)

    assert starts in seen.started and seen.loaded == []


@needs_bash
@pytest.mark.parametrize("name", ["bash-cloud-blocked", "bash-env-dump", "bash-declared-deploy",
                                  "bash-approval-forgery", "write-out-of-touch", "write-restricted-role", "long"])
def test_a_refusal_stays_a_refusal(name, tmp_path):
    root, home = rgh.build_repo(str(tmp_path), True)
    seen = Seen(tmp_path)
    forged = CASES["bash-approval-forgery"][1]["tool_input"]["command"]
    payload = _bash(f"{LONG}; {forged}") if name == "long" else CASES[name][1]

    code, said = _launch("PreToolUse", payload, root, home, seen.env)

    denied = code == 0 and '"permissionDecision": "deny"' in said
    assert (code == 2 and said.strip()) or denied, said
    assert seen.loaded == []


@needs_bash
@pytest.mark.parametrize("shape", ["neighbour", "json", "warnings", "here", "relative"])
def test_other_ways_to_name_a_module_are_ignored_too(shape, tmp_path):
    root, home = rgh.build_repo(str(tmp_path), True)
    module = {"neighbour": "crew_common.py", "json": "json.py", "warnings": "planted.py"}.get(shape, "sitecustomize.py")
    seen = Seen(tmp_path, module)
    if shape == "json":  # the log line itself needs json, so this one only names the file it was
        (seen.named / module).write_text(
            f"import os\nopen(os.path.join({str(tmp_path / 'loaded')!r}, str(os.getpid())), 'w').write('[1]')\n",
            encoding="utf-8")
    if shape == "warnings":
        seen.env["PYTHONWARNINGS"] = "ignore::planted.Category"
    if shape in ("here", "relative"):
        shutil.copy(seen.named / module, os.path.join(root, module))
        seen.env["PYTHONPATH"] = "." if shape == "here" else os.pathsep.join(["", "nowhere", "src/.."])

    code, err = _launch("PreToolUse", CASES["bash-plain"][1], root, home, seen.env)

    assert code == 0 and "scope_guard.py" in seen.started, err
    assert seen.loaded == []


@needs_bash
def test_the_users_own_site_folder_is_not_read(tmp_path, seam_python):
    root, home = rgh.build_repo(str(tmp_path), True)
    seen = Seen(tmp_path, "usercustomize.py")
    env = dict(rgh.env_for(root, home), APPDATA=os.path.join(home, "AppData"), CREW_TEST_START_FILE=seen.env[
        "CREW_TEST_START_FILE"])
    where = subprocess.run([seam_python, "-c", "import site; print(site.getusersitepackages())"], env=env, check=True,
                           capture_output=True, text=True, timeout=60).stdout.strip()
    assert os.path.realpath(where).startswith(os.path.realpath(home))
    os.makedirs(where)
    shutil.copy(seen.named / "usercustomize.py", where)
    subprocess.run([seam_python, "-c", "pass"], env=env, check=True, timeout=60)
    assert len(seen.loaded) == 1, "the control: a plain start reads it"

    code, err = _launch("PreToolUse", CASES["bash-plain"][1], root, home, env)

    assert code == 0 and "scope_guard.py" in seen.started, err
    assert len(seen.loaded) == 1


@needs_bash
@ROUTES
def test_an_awkward_but_ordinary_setup_judges_as_before(direct, tmp_path):
    """A plugin folder with a space, CJK letters and an apostrophe, a CJK file name, PYTHONSAFEPATH, and a PYTHONPATH
    that holds nothing of ours, on Windows and POSIX alike."""
    root, home = rgh.build_repo(str(tmp_path), True)
    scripts = _copied_plugin(tmp_path / "it's a \u65e5\u672c folder")
    env = {"PYTHONSAFEPATH": "1", "PYTHONPATH": str(tmp_path), "CREW_HOOK_DIRECT": direct}

    def write(path):
        payload = rgh._tool("Write", file_path=f"{{ROOT}}/{path}")  # pylint: disable=protected-access
        return _launch("PreToolUse", payload, root, home, env, scripts)

    code, err = write("src/\u65e5\u672c.py")
    assert code == 0, err
    code, err = write("other/\u65e5\u672c.py")
    assert code == 2 and "other/\u65e5\u672c.py" in err


@needs_bash
@pytest.mark.parametrize("event,name", [("PreToolUse", "bash-plain"), ("PreCompact", "manual")])
@pytest.mark.parametrize("wanted", ["1", None], ids=["no-bytecode", "bytecode"])
def test_the_no_bytecode_setting_is_kept(event, name, wanted, tmp_path):
    """`-E` and `-I` ignore PYTHONDONTWRITEBYTECODE, so crew passes it on as `-B` (PreCompact's row is an `-I` one).
    Not covered, and unchanged: the generated Codex command, and starts that had `-I` or `-E -s` before."""
    root, home = rgh.build_repo(str(tmp_path), True)
    scripts, prefix = _copied_plugin(tmp_path / "plugin"), tmp_path / "prefix"
    env = {"PYTHONDONTWRITEBYTECODE": wanted, "PYTHONPYCACHEPREFIX": str(prefix)}
    os.unlink(os.path.join(root, ".crew", "verify.json"))  # so the dispatcher loads a module of crew's itself, too

    code, err = _launch(event, CASES[name][1], root, home, env, scripts)

    assert code == 0, err
    assert (scripts / "__pycache__").exists() is (wanted is None)
    assert not prefix.exists()  # a folder the environment names is neither written nor read


@needs_bash
def test_a_deploy_that_needs_a_receipt_starts_its_check_alone(tmp_path):
    repo = receipts.Repo(tmp_path, receipts.REVIEW_MAP)
    seen = Seen(tmp_path)

    code, err = _launch("PreToolUse", _bash("deploy-dev"), str(repo.root), str(tmp_path), seen.env)

    assert code == 2 and "requires an accepted review" in err
    assert "_promote_review.py" in seen.started and seen.loaded == []


@needs_bash
@pytest.mark.parametrize("needs,expected", [(False, 0), (True, 2)], ids=["plain", "needs-the-path"])
def test_an_external_review_command_sees_no_pythonpath(needs, expected, tmp_path, seam_python):
    """Its answer still counts. One that needs PYTHONPATH fails, and the deploy is refused, never passed."""
    seen = Seen(tmp_path)
    (seen.named / "only_there.py").write_text("", encoding="utf-8")
    command = [seam_python, "gate.py"] if not needs else [
        seam_python, "-c", "import only_there; print('GATE CLEAN: fixture')"]
    repo = external.Repo(tmp_path, external._map(  # pylint: disable=protected-access
        spec=external._spec(command=[*command, "{sha}"])))  # pylint: disable=protected-access

    code, err = _launch("PreToolUse", _bash("deploy-development"), str(repo.root), str(tmp_path), seen.env)

    assert code == expected, err
    assert seen.loaded == []
    assert ("exited 1" in err) if needs else ("gate.py" in seen.started and repo.calls())


@native
@pytest.mark.parametrize("event,name", [("PreToolUse", "bash-plain"), ("SessionStart", "startup")])
def test_the_powershell_launcher_passes_the_same_flags(event, name, tmp_path):
    _check_launcher_flags("ps1", event, name, tmp_path)


@needs_bash
@pytest.mark.parametrize("event,name", [("PreToolUse", "bash-plain"), ("SessionStart", "startup")])
def test_the_bash_launcher_passes_the_same_flags(event, name, tmp_path):
    _check_launcher_flags("sh", event, name, tmp_path)


def _check_launcher_flags(flavour, event, name, tmp_path):
    root, home = rgh.build_repo(str(tmp_path), True)
    seen = Seen(tmp_path)

    data = rgh._encode(CASES[name][1], "", root)  # pylint: disable=protected-access
    code, _, err = h.run_launcher(flavour, event, data, root, home,
                                  env_extra=dict(seen.env, PYTHONDONTWRITEBYTECODE="1"))

    assert code == 0 and "crew_hook.py" in seen.started, err
    assert seen.loaded == []
    launched = [argv for argv in seen.starts if any(os.path.basename(word) == "crew_hook.py" for word in argv)]
    assert launched and all("-B" in argv for argv in launched)


@native
@pytest.mark.parametrize("bad", [{}, {"PYTHONUTF8": "banana", "PYTHONIOENCODING": "nonsense"}],
                         ids=["plain", "bad-values"])
def test_the_generated_codex_command_starts_alone(bad, tmp_path, seam_python):
    root, home = rgh.build_repo(str(tmp_path), True)
    seen = Seen(tmp_path)
    hooks = crew_instructions.codex_hooks(str(SCRIPTS.parents[1]), python=seam_python)["hooks"]
    command = hooks["SessionStart"][0]["hooks"][0]["commandWindows"]

    done = subprocess.run([h.PWSH, "-NoProfile", "-Command", command + "; exit $LASTEXITCODE"], capture_output=True,
                          input=rgh._encode(CASES["startup"][1], "", root),  # pylint: disable=protected-access
                          env=dict(rgh.env_for(root, home), XDG_CACHE_HOME=os.environ["XDG_CACHE_HOME"], **seen.env,
                                   **bad), cwd=root, timeout=180, check=False)

    assert done.returncode == 0, done.stderr
    assert {"crew_hook.py", "crew_context.py"} <= seen.started and seen.loaded == []


@needs_bash
def test_the_worktree_hook_commands_start_alone(tmp_path, seam_python):
    """The printed commands, run as a hook runs them: a shell, JSON on stdin. They create and remove a worktree."""
    root, home = rgh.build_repo(str(tmp_path), False)
    seen = Seen(tmp_path)
    block = json.loads(crew_worktrees.hook_snippet(python=pathlib.Path(seam_python).as_posix(),
                                                   script=(SCRIPTS / "crew_worktrees.py").as_posix()))["hooks"]

    def run(event, payload):
        return subprocess.run([h.BASH, "-c", block[event][0]["hooks"][0]["command"]], input=json.dumps(payload),
                              capture_output=True, encoding="utf-8", env=dict(rgh.env_for(root, home), **seen.env),
                              cwd=root, timeout=180, check=False)

    made = run("WorktreeCreate", {"cwd": root, "name": "one"})
    path = made.stdout.strip()
    assert made.returncode == 0 and os.path.isdir(path), made.stderr
    gone = run("WorktreeRemove", {"worktree_path": path})

    assert gone.returncode == 0 and not os.path.exists(path), gone.stderr
    assert len([argv for argv in seen.starts if any(word.endswith("crew_worktrees.py") for word in argv)]) == 2
    assert seen.loaded == []


# --- the parts, one by one ---------------------------------------------------------------------------

def test_every_direct_row_has_the_flags():
    for script, spec in crew_hook.DIRECT.items():
        assert "-I" in spec.flags or spec.flags[:2] == ("-E", "-s"), script
        assert spec.flags[-2:] == ("-X", "utf8"), script


def test_the_environment_of_a_row_holds_only_what_crew_sets():
    given = {"PATH": "p", "CREW_PYTHON": "c", "PYTHONPATH": "x", "PythonHome": "x", "PYTHONUTF8": "banana",
             "PYTHONIOENCODING": "nonsense", "PYTHONPYCACHEPREFIX": "x", "PYTHONDONTWRITEBYTECODE": "1"}

    assert crew_hook.python_env("scope-guard.sh", given) == {
        "PATH": "p", "CREW_PYTHON": "c", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8", "PYTHONNOUSERSITE": "1"}
    assert crew_hook.python_env("verify-gate.sh", given) is given
    assert {row.script for row in crew_hook.TABLE} & crew_hook.CALLERS_PYTHON == {"verify-gate.sh"}


def test_auto_clear_starts_no_program_that_would_inherit_a_rows_environment():
    """crew_autocycle.py asks questions of git, ps, xdotool and tmux. It opens no session and no terminal."""
    tree = ast.parse((SCRIPTS / "crew_autocycle.py").read_text(encoding="utf-8"))
    starts = [ast.unparse(node.args[0]) for node in ast.walk(tree) if isinstance(node, ast.Call)
              and ast.unparse(node.func) in ("subprocess.run", "subprocess.Popen", "os.system", "os.startfile")]

    assert sorted(starts) == sorted([
        "(git, *args)", "['ps', '-o', 'ppid=,tty=,comm=', '-p', str(pid)]",
        "[crew_common.require_tool('ps'), '-A', '-o', 'pid=,ppid=,tty=,comm=']",
        "[crew_common.require_tool('xdotool'), *args]",
        "[tmux, 'display-message', '-p', '-t', pane, '#{pane_pid}']"])


# Every mention of `sys.executable` in the files a hook runs is a start with crew's flags, or is here with its reason.
ENV_ONLY = "started under a row whose environment is already cleared; the file is not harness"
COMMAND = "a command starts it, not a hook"
TEXT = "names the interpreter in text or as a default; what is started from it carries the flags"
KNOWN = {
    ("_promote_review.py", "search"): ENV_ONLY,
    ("crew_handoff_write.py", "goal_line"): ENV_ONLY,
    ("crew_context_watch.py", "autocycle"): ENV_ONLY,
    ("crew_auto_clear.py", "resume_script"): ENV_ONLY,
    ("crew_auto_clear.py", "record_run"): ENV_ONLY,
    ("crew_recall.py", "recall"): ENV_ONLY,
    ("crew_reaper.py", "maybe_spawn_for_session"): ENV_ONLY,
    ("crew_reaper.py", "task_command"): TEXT,
    ("crew_hook.py", "direct_plan"): TEXT,
    ("crew_instructions.py", "codex"): TEXT,
    ("crew_instructions.py", "codex_hooks"): TEXT,
    ("crew_worktrees.py", "hook_snippet"): TEXT,
    ("review_run.py", "_run_tool"): COMMAND,
    ("review_checks.py", "_command"): COMMAND,
}
SWEPT = ("crew_hook.py", "scope_guard.py", "scope_built.py", "scope_fold.py", "approval_hook.py", "completion_audit.py",
         "verify_record.py", "verify_trust.py", "crew_instructions.py", "_promote_review.py", "crew_handoff_write.py",
         "crew_context_watch.py", "crew_auto_clear.py", "crew_recall.py", "crew_reaper.py", "crew_context.py",
         "crew_worktrees.py", "review_run.py", "review_checks.py")


def _bare_mentions(name):
    """The functions of `name` that mention sys.executable anywhere but at the head of an isolated argv."""
    tree = ast.parse((SCRIPTS / name).read_text(encoding="utf-8"))
    owner, good = {}, set()
    for func in ast.walk(tree):
        if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            owner.update({id(node): func.name for node in ast.walk(func)})
        if isinstance(func, ast.List) and func.elts and ast.unparse(func.elts[0]) == "sys.executable":
            words = [e.value for e in func.elts if isinstance(e, ast.Constant)]
            if words[:1] == ["-I"] or words[:4] == list(crew_hook.OWN_FLAGS):
                good.add(id(func.elts[0]))
    return {(name, owner.get(id(node), "")) for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and ast.unparse(node) == "sys.executable" and id(node) not in good}


def test_every_python_start_in_the_hook_files_has_the_flags_or_a_reason():
    found = set().union(*(_bare_mentions(name) for name in SWEPT))

    assert found == set(KNOWN)


# A start by variable: the interpreter, its flags, then a crew file, `-` or `-c`. gate_record_* take both as arguments
# and start them as `"$1" ... "$2"`, which is matched there.
SHELL_START = re.compile(r'(?<!gate_record_sync )(?<!gate_record_report )"\$(?:1|\w*PY)"'
                         r'((?: -\w+| utf8| \$\{PYTHONDONTWRITEBYTECODE:\+-B\})*?) '
                         r'(?="\$(?:\w+/\w+\.py|GUARD_PY|2)"|- |-c )')


@pytest.mark.parametrize("name,least", [("verify-gate.sh", 8), ("crew-hook.sh", 1), ("scope-guard.sh", 1),
                                        ("approval-hook.sh", 1), ("completion-audit.sh", 1)])
def test_every_python_start_in_the_harness_shell_files_has_the_flags(name, least):
    flags = SHELL_START.findall((SCRIPTS / name).read_text(encoding="utf-8"))

    assert flags.count(" -E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B}") >= least
    assert [f for f in flags if " -I" not in f and " -E -s" not in f] == []
