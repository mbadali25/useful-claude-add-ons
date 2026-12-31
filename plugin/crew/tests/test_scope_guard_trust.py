"""scope_guard.py and the verify trust store (L-0888): a model-run command may
not grow or shrink the trust store, and no Write/Edit may touch it.

MUST-BLOCK: `verify_trust.py approve|allow-owner|disallow-owner|revoke` in
every spelling the `crew_ticket.py approve` cases cover (a path prefix, quoted
script name, `bash -c`, an options-first order, a bash backslash-newline or a
PowerShell backtick-newline continuation); a shell write naming
`verify-trust.json`; a Write/Edit of the store file.

A verb or a store path the command builds as it runs (round 4, L-0888): a
variable or substitution where the verb goes, string pieces joined, a dynamic
import beside the plugin scripts, a call into the module's writers, the store
override, a CLAUDECODE unset, and a write of a `verify-*` file under crew's
config directory.

A verb handed to a script by any name (round 7, L-0888): the verb word after `-`
(a script on stdin, by redirect, pipe or here-string), after a copy of the script
under another name, or after a wildcard script path; and a wildcard script path
given a variable where the verb goes.

MUST-ALLOW: `verify_trust.py status` and `check`, `check` chained before an
unrelated word, `check --root "$PWD"` (the variable follows the literal verb),
and a shell read of the store.

crew 1.3.208, as fixed after three reviews: a wildcard word holding `.p` before
a variable is refused as before 1.3.208, apart from two PowerShell property
shapes (a bold property in a `ForEach-Object` string, an indexed property
formatted for `Add-Content` in a `foreach` loop). Where the guard can tell that
something runs, a pattern or variable extension (`.[p]y`, `.$E`) counts too. A
file named after the script with a literal, non-Python extension
(`verify-trust-explained.html`) is allowed only in one plain read or copy
command from its own shell's list, and never when an operand may be the trust
store or its lock. MUST-BLOCK near both: variable, quoted, braced and backtick
verbs after a wildcard script, pattern extensions, a glob in a directory, a
launcher before the interpreter, the script's own name with `.p*`, no extension
or `.py.bak`, the trust script under ANY other extension run by an interpreter,
`& $py`, `iex`, a pipe or a second command, the wildcard extensions `.pyc`,
`.pyz`, `.p[!.]`, `.py.bak`, `.p$E` and `.py` directories, the field command's
cast property for an `Add-*` function, and the bold shape read as Bash.
`test_scope_guard_trust_shapes.py` holds the in-process cases.
"""
import io
import itertools
import json
import os
import sys
import threading
import time
import types

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_built
import scope_guard
from complexity import cpu_units
import scope_fixtures
from scope_fixtures import FLAVOUR_MATRIX, SCRIPTS, make_repo, run_hook

_SHIPPED_SECONDS = scope_built.SCRIPT_SECONDS   # as imported, before conftest raises it for each test


@pytest.fixture(autouse=True)
def _hooks_time_out_of_reach(tmp_path_factory, monkeypatch, seam_python):
    """The limit on reading scripts, raised in the hooks these tests start as conftest does in this process:
    on a busy machine an allowed script was refused, and a refusal could be for the time alone."""
    start = tmp_path_factory.mktemp("start") / "start.py"
    start.write_text(
        f"import sys\nsys.path.insert(0, {SCRIPTS!r})\nimport scope_built\nscope_built.SCRIPT_SECONDS = 600.0\n",
        encoding="utf-8")
    monkeypatch.setenv("CREW_TEST_START_FILE", str(start))
    monkeypatch.setattr(scope_fixtures, "MODULE_PYTHON", seam_python)


@pytest.fixture(name="repo")
def _repo(tmp_path):
    return make_repo(tmp_path, mode="block")


def _shell(flavour, repo, command, tool="Bash"):
    return run_hook(flavour, "scope_guard", {"tool_name": tool, "cwd": str(repo),
                                             "tool_input": {"command": command}}, repo)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("verb", ["approve", "allow-owner github.com/x", "disallow-owner x",
                                  "revoke"])
def test_a_trust_store_change_is_refused(flavour, repo, verb):
    code, _, err = _shell(flavour, repo, f"python3 hooks/scripts/verify_trust.py {verb}")

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool,command", [
    pytest.param("Bash", "python3 /p/verify_trust.py --root . approve --yes", id="options-first"),
    pytest.param("Bash", "python3 hooks/scripts/verify_trust.py --yes approve",
                 id="flags-before-verb"),
    pytest.param("Bash", "python3 '/p/verify_trust.py' approve", id="quoted"),
    pytest.param("Bash", "bash -c 'python3 verify_trust.py approve'", id="bash-c"),
    pytest.param("Bash", "VERIFY=1 python3 verify-trust.py revoke", id="dashed"),
    pytest.param("Bash", "python3 /p/verify_trust\\\n.py approve", id="bash-continuation-name"),
    pytest.param("Bash", "python3 /p/verify_trust.py \\\napprove", id="bash-continuation-verb"),
    pytest.param("PowerShell", "& python verify_trust.py `\n  approve", id="ps-continuation"),
    pytest.param("PowerShell", "python verify_trust.py allow-owner github.com/x --yes",
                 id="ps-plain"),
    pytest.param("Bash", "python3 -c \"import verify_trust as v; v.main(['approve','--yes'])\"",
                 id="import-main"),
    pytest.param("Bash", "python3 -c 'from verify_trust import update_store; update_store(p, f)'",
                 id="import-update-store"),
    pytest.param("Bash", "python3 -m verify_trust allow-owner github.com/a --yes", id="dash-m"),
    pytest.param("Bash", "X=st; env -u CLAUDECODE PYTHONPATH=/p python3 -m verify_tru${X} approve "
                 "--root /tmp/rogue --yes", id="round-10-assembled-module-name"),
    pytest.param("Bash", "python3 -m \"verify_tru$X\" revoke --root .", id="round-10-dollar-module"),
    pytest.param("Bash", "python3 -m $MOD allow-owner github.com/a --yes", id="round-10-bare-variable-module"),
    pytest.param("Bash", "python3 -m verify_tru`echo st` approve --yes", id="round-10-backtick-module"),
    pytest.param("Bash", "python3 -m verify_t*st approve --yes", id="round-10-glob-module"),
    pytest.param("Bash", "python3 -c \"-1 'revoke'; import verify_trust\"",
                 id="verb-before-import"),
    pytest.param("Bash", "python3 verify_trust.py ap''prove --yes", id="empty-quotes-in-verb"),
    pytest.param("Bash", 'python3 verify_trust.py "approve" --yes', id="double-quoted-verb"),
    pytest.param("Bash", "python3 verify_trust.py app\\rove --yes", id="backslash-in-verb"),
])
def test_a_spelled_out_trust_change_is_refused(flavour, repo, tool, command):
    code, _, err = _shell(flavour, repo, command, tool)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("command", [
    "python3 hooks/scripts/verify_trust.py status",
    "python3 hooks/scripts/verify_trust.py check --root .",
    "python3 hooks/scripts/verify_trust.py check; echo approve",
    "python3 -c 'import verify_trust as v; print(v.evaluate(\".\").code)'",
    "cat ~/.claude/crew/verify-trust.json",
    'python3 hooks/scripts/verify_trust.py check --root "$PWD"',
    "python3 hooks/scripts/verify_trust.py status --root $(pwd)",
    "grep -n approve plugin/crew/hooks/scripts/verify_trust.py",
    "python3 hooks/scripts/verify_trust.py check --root /tmp/approve",
    "python3 hooks/scripts/verify_trust.py status --root=/work/revoke/repo",
    "python3 hooks/scripts/verify_trust.py check --root ~/allow-owner/x",
])
def test_a_read_only_trust_command_is_allowed(flavour, repo, command):
    code, _, err = _shell(flavour, repo, command)

    assert (code, err) == (0, "")


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("command", [
    pytest.param("python3 - approve --yes < plugin/crew/hooks/scripts/verify_trust.py",
                 id="verb-before-script-stdin-redirect"),
    pytest.param("cat plugin/crew/hooks/scripts/verify_trust.py | python3 - approve --yes",
                 id="verb-before-script-stdin-pipe"),
    pytest.param("python3 - allow-owner github.com/x --yes <<< \"$(cat verify_trust.py)\"",
                 id="verb-before-script-here-string"),
    pytest.param("python3 /dev/stdin revoke < verify_trust.py", id="dev-stdin"),
    pytest.param("python3 hooks/scripts/verify_t*st.py approve --yes", id="glob-in-script-name"),
    pytest.param("python3 hooks/scripts/verify_tru?st.py allow-owner github.com/x",
                 id="question-glob-in-script-name"),
    pytest.param("python3 hooks/scripts/v*.py disallow-owner github.com/x", id="short-glob"),
    pytest.param("python3 hooks/scripts/verify_t*st.py $V --yes", id="glob-script-variable-verb"),
    pytest.param("cp plugin/crew/hooks/scripts/verify_trust.py /tmp/x.py && python3 /tmp/x.py approve",
                 id="copy-under-another-name"),
    pytest.param("./hooks/scripts/verify_t*st.py approve --yes", id="executable-glob"),
    pytest.param("cd /tmp && ./x.py allow-owner github.com/x --yes", id="executable-copy"),
    pytest.param("cp plugin/crew/hooks/scripts/verify_trust.py /tmp/x && chmod +x /tmp/x && /tmp/x approve --yes",
                 id="extensionless-executable-copy"),
    pytest.param("bash -c '/tmp/x approve --yes'", id="shell-c-program"),
    pytest.param("strace -f ./x.py approve --yes", id="unlisted-wrapper-script-token"),
    pytest.param("sh /tmp/x allow-owner github.com/x --yes", id="shell-script-operand"),
    pytest.param("FOO=1 python3 - approve --yes < verify_trust.py", id="env-prefix-stdin"),
    pytest.param("FOO=1 python3 /tmp/xcopy approve --yes", id="env-prefix-extensionless-copy"),
    pytest.param("sudo -E python3 /tmp/xcopy approve --yes", id="sudo-wrapper"),
    pytest.param("env A=1 python3 -W ignore /tmp/xcopy revoke", id="env-wrapper-warning-option"),
    pytest.param("python3 -u - approve --yes < verify_trust.py", id="unbuffered-stdin"),
])
def test_a_verb_handed_to_a_script_by_any_name_is_refused(flavour, repo, command):
    code, _, err = _shell(flavour, repo, command)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("command", [
    "python3 - check --root . < plugin/crew/hooks/scripts/verify_trust.py",
    "python3 hooks/scripts/verify_t*st.py status",
    "python3 -m pytest -k approve plugin/crew/tests",
    "./tests/run.sh --root approve",
    "bash -c 'pytest -k \"approve and not revoke\"'",
    'python3 -m pytest -k "approve and not revoke" plugin/crew/tests',
    'git commit -m "python3 fix, now approve"',
    "FOO=1 python3 -m pytest -k 'allow-owner or revoke'",
    "python3 -m pytest plugin/crew/tests/test_*.py -q",
    "python3 -m $MOD status --root .",
    "python3 tests/run.py --root approve",
    "grep -n approve plugin/crew/hooks/scripts/*.py",
    "echo approve | python3 -c 'import sys; print(sys.stdin.read())'",
])
def test_a_command_with_a_verb_word_that_is_not_the_verb_is_allowed(flavour, repo, command):
    code, _, err = _shell(flavour, repo, command)

    assert (code, err) == (0, "")


# CLDDEV-186: both hook drivers must show the fix without allowing the command.
@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool,command", [
    ("Bash", "python3 scripts/bb.py approve 65"),
    ("Bash", "python3 ./bb.py approve 65"),
    ("PowerShell", "python scripts/bb.py approve 65"),
])
def test_relative_helper_refusal_explains_absolute_path(flavour, repo, tool, command):
    code, _, err = _shell(flavour, repo, command, tool)

    assert code == 2
    assert ("it hands a verify trust verb to a script named by a relative path; name it by its "
            "absolute path so the guard can read it, or run it from a terminal") in err


# CLDDEV-186: these refusals have other causes.
@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("template", [
    "python3 {d}/b*.py approve", "python3 {d}/$NAME approve",
    "python3 ~/bb.py approve", "python3 - approve < bb.py",
])
def test_unreadable_script_keeps_reason(flavour, repo, template):
    code, _, err = _shell(flavour, repo, template.format(d=repo.as_posix()))

    assert code == 2
    assert ("it hands a verify trust verb to a script read from stdin, a copy or a wildcard "
            "path; only a person at a terminal trusts a repo") in err


def _script(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return str(path).replace("\\", "/")


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("name,tool,template", [
    pytest.param("run.ps1", "PowerShell", "& {p} status; & {p} approve", id="ps1-pr-approval"),
    pytest.param("run.ps1", "PowerShell", "& {p} approve", id="ps1-bare"),
    pytest.param("bb.py", "Bash", "python3 {p} approve 870", id="py-pr-approval"),
    pytest.param("bb.py", "Bash", "{p} approve 870", id="py-executable"),
])
def test_a_verb_word_handed_to_an_unrelated_script_is_allowed(flavour, repo, tmp_path, name, tool,
                                                              template):
    path = _script(tmp_path, name, "# Bitbucket pull request review helper\nprint('approve PR')\n")

    code, _, err = _shell(flavour, repo, template.format(p=path), tool)

    assert (code, err) == (0, "")


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("name,tool,template,body", [
    pytest.param("run.ps1", "PowerShell", "& {p} approve", "python verify_trust.py approve",
                 id="script-body-names-the-trust-script"),
    pytest.param("bb.py", "Bash", "python3 {p} approve", "import verify_trust\n",
                 id="copy-of-the-trust-script"),
    pytest.param("bb.py", "Bash", "cp verify_trust.py {p} && python3 {p} approve", "print(1)\n",
                 id="command-names-the-trust-script"),
    pytest.param("bb.py", "Bash", "python3 {p} allow-owner github.com/x", "x = update_store\n",
                 id="other-verb-copy"),
])
def test_a_verb_handed_to_a_script_that_is_the_trust_script_is_still_refused(
        flavour, repo, tmp_path, name, tool, template, body):
    path = _script(tmp_path, name, body)

    code, _, err = _shell(flavour, repo, template.format(p=path), tool)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool,command", [
    pytest.param("PowerShell", "& /no/such/dir/run.ps1 approve", id="script-not-there"),
    pytest.param("Bash", "python3 /no/such/dir/bb.py approve", id="py-script-not-there"),
    pytest.param("Bash", "python3 /dev/stdin approve < bb.py", id="dev-stdin"),
])
def test_a_verb_handed_to_a_script_the_guard_cannot_read_is_still_refused(flavour, repo, tool,
                                                                          command):
    code, _, err = _shell(flavour, repo, command, tool)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.skipif(os.name != "nt", reason="elsewhere the guard and the shell open the same file")
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_a_script_named_without_its_drive_is_refused_on_windows(tmp_path, monkeypatch, tool):
    """Git Bash's `/tmp/x` is not the `/tmp/x` on this drive that Python opens: a harmless one answered for it."""
    monkeypatch.chdir(tmp_path)
    path = str(_script(tmp_path, "bb.py", "print(1)\n")).replace("\\", "/")
    rooted = path[2:]
    assert os.path.samefile(path, rooted)

    def why(name):
        return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": f"python3 {name} approve"}})

    assert why(path) is None
    assert why(rooted) is not None


# --- the time the named scripts take to read (CLDDEV-287): once each, in one limit ---

_LARGE_UNITS = 30     # 5 as it is, 544 when each of the 33 names reads the script again; about 4 s of CPU
_LARGE = "# a pull request review helper, line after line\n" * 40_000  # just under 2 MB


def _named(*paths):
    return "; ".join(f"python3 {path} approve 870" for path in paths)


def _why(command):
    data = {"tool_name": "Bash", "tool_input": {"command": command}}
    return scope_guard.trust_refusal(data) or scope_guard.shell_refusal(command, None, tool="Bash")


def test_a_script_named_many_times_is_read_once(tmp_path, monkeypatch):
    path, read, real = _script(tmp_path, "bb.py", _LARGE), [], scope_built.script_bytes
    monkeypatch.setattr(scope_built, "script_bytes", lambda name: read.append(name) or real(name))

    assert _why(_named(*[path] * 20)) is None
    assert read == [path]


def test_a_large_script_named_as_often_as_fits_is_decided_by_the_hook_in_time(repo, tmp_path):
    """In a command short enough to be judged in the hook's own process. The cost is in calibration units
    (`complexity.cpu_units`), not seconds, so other work on the machine does not count."""
    script = _script(tmp_path, "b.py", _LARGE)
    command = ";".join([f"{script} approve"] * 80)[:scope_guard._INLINE_LIMIT]  # pylint: disable=protected-access

    command = command.rpartition(";")[0]

    code, _, err = _shell("module", repo, command)
    reason, units = cpu_units(lambda: _why(command), _LARGE_UNITS)

    assert (code, err, reason) == (0, "", None)
    assert units < _LARGE_UNITS, units


def test_the_shipped_limit_leaves_the_hook_time_to_answer():
    assert _SHIPPED_SECONDS == 4.0
    assert _SHIPPED_SECONDS < scope_built._HOOK_SECONDS - scope_built._KEPT_SECONDS  # pylint: disable=protected-access


def test_the_next_decision_reads_a_script_again(tmp_path):
    path = _script(tmp_path, "bb.py", "print(1)\n")
    assert _why(_named(path)) is None
    _script(tmp_path, "bb.py", "import verify_trust\n")

    reason = _why(_named(path))
    assert reason and "ran out of time" not in reason


@pytest.mark.parametrize("count, refused", [(1, False), (6, True)])
def test_all_the_scripts_of_a_command_share_one_time_limit(count, refused, tmp_path, monkeypatch):
    """On a clock that moves 100 s each time it is read, one script fits in 1,200 s and six do not. The
    seconds are many because the wait for a read is a real one."""
    paths = [_script(tmp_path, f"b{n}.py", "print(1)\n") for n in range(count)]
    ticks = itertools.count(0, 100)
    monkeypatch.setattr(scope_built, "time", types.SimpleNamespace(
        monotonic=lambda: next(ticks), time=time.time))
    monkeypatch.setattr(scope_built, "SCRIPT_SECONDS", 1_200.0)

    reason = _why(_named(*paths))

    assert ("ran out of time" in reason) if refused else reason is None


def test_no_script_is_read_when_the_hook_is_about_to_end(tmp_path, monkeypatch):
    path, now = _script(tmp_path, "bb.py", "print(1)\n"), time.time()
    monkeypatch.setattr(scope_built, "time", types.SimpleNamespace(monotonic=lambda: 0.0, time=lambda: now))
    monkeypatch.setenv(scope_built.END_VARIABLE, str(int(now * 1000) + 1_000))
    assert "ran out of time" in _why(_named(path))

    monkeypatch.setenv(scope_built.END_VARIABLE, str(int(now * 1000) + 600_000))
    assert _why(_named(path)) is None


def test_a_read_that_never_returns_is_a_refusal(tmp_path, monkeypatch):
    path, release, returned = _script(tmp_path, "bb.py", "print(1)\n"), threading.Event(), []
    monkeypatch.setattr(scope_built, "SCRIPT_SECONDS", 0.2)
    monkeypatch.setattr(scope_built, "script_bytes", lambda name: returned.append(release.wait(60)))
    try:
        assert "ran out of time" in _why(_named(path))
        assert not returned     # refused while the read still hung
    finally:
        release.set()


@pytest.mark.parametrize("body", ["import verify_trust\n", "import subprocess\n"])
def test_a_clean_script_vouches_for_no_other(body, tmp_path):
    clean = _script(tmp_path, "bb.py", "print(1)\n")
    reason = _why(_named(clean, clean, _script(tmp_path, "cc.py", body)))
    assert reason and "ran out of time" not in reason


@pytest.mark.parametrize("mode, check", [
    ("off", "trust"), ("report", "trust"), ("auto", "trust"), ("block", "trust"),
    ("report", "shell"), ("auto", "shell"), ("block", "shell")])
def test_an_error_while_a_script_is_read_is_a_refusal_in_every_mode(mode, check, tmp_path, monkeypatch, capsys):
    """The shell check also reads what the trust check drops (a here-document's body), and an
    error there was allowed under `report`. Under `off` it does not run."""
    root = make_repo(tmp_path, mode=mode)
    command = _named(_script(tmp_path, "bb.py", "print(1)\n"))

    def broken(_name):
        raise ValueError("injected")
    monkeypatch.setattr(scope_built, "script_bytes", broken)
    if check == "shell":
        monkeypatch.setattr(scope_guard, "trust_refusal", lambda data: None)
    raw = json.dumps({"tool_name": "Bash", "cwd": str(root), "tool_input": {"command": command}})
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw.encode())))
    monkeypatch.setattr(sys, "argv", ["scope_guard.py"])
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))

    assert scope_guard.main() == 2
    assert "could not judge the scripts this command names (ValueError)" in capsys.readouterr().err


# --- hardening of the clean-script rule (PR 829 review): fail closed -------------

@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("body", [
    pytest.param("import subprocess\nprint('approve PR')\n", id="subprocess"),
    pytest.param("import os\nos.system('x')\n", id="os-system"),
    pytest.param("import runpy\n", id="runpy"),
    pytest.param("import importlib\n", id="importlib"),
    pytest.param("exec(open('x').read())\n", id="exec"),
    pytest.param("eval(compile('1', 'x', 'eval'))\n", id="eval"),
    pytest.param("m = __import__('v' + 'erify_tr' + 'ust')\n", id="dunder-import-concatenated"),
    pytest.param("from subprocess import Popen\n", id="popen"),
    pytest.param("import os, glob\nos.path.join(d, 'verify_t' + '*.py')\nglob.glob(p)\nexec(c)\n",
                 id="glob-and-runtime-path-join"),
])
def test_a_script_body_that_can_reach_other_code_is_not_clean(flavour, repo, tmp_path, body):
    path = _script(tmp_path, "bb.py", body)

    code, _, err = _shell(flavour, repo, f"python3 {path} approve 870")

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("body", [
    pytest.param("Start-Process python -ArgumentList 'x'\n", id="start-process"),
    pytest.param("Invoke-Expression $cmd\n", id="invoke-expression"),
    pytest.param("iex $cmd\n", id="iex"),
    pytest.param("Invoke-Command -ScriptBlock { 1 }\n", id="invoke-command"),
])
def test_a_powershell_body_that_can_reach_other_code_is_not_clean(flavour, repo, tmp_path, body):
    path = _script(tmp_path, "run.ps1", body)

    code, _, err = _shell(flavour, repo, f"& {path} approve", "PowerShell")

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("template", [
    pytest.param("python3 bb.py approve 870", id="bare-relative"),
    pytest.param("python3 ./bb.py approve 870", id="dot-relative"),
    pytest.param("python3 {d}/../{n}/bb.py approve 870", id="dotdot-segment"),
    pytest.param("python3 {d}/b*.py approve 870", id="glob"),
    pytest.param("python3 {d}/bb.p? approve 870", id="glob-question"),
    pytest.param("python3 {d}/$NAME approve 870", id="variable"),
    pytest.param("python3 {d}/`echo bb.py` approve 870", id="backtick"),
    pytest.param("python3 ~/bb.py approve 870", id="tilde"),
    pytest.param("python3 %TEMP%/bb.py approve 870", id="percent-variable"),
])
def test_a_script_that_is_not_an_absolute_literal_path_is_not_clean(flavour, repo, tmp_path,
                                                                    monkeypatch, template):
    _script(tmp_path, "bb.py", "print('approve PR')\n")
    monkeypatch.chdir(tmp_path)
    command = template.format(d=str(tmp_path).replace("\\", "/"), n=tmp_path.name)

    code, _, err = _shell(flavour, repo, command)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("template", [
    pytest.param("echo 'print(1)' > {p} && python3 {p} approve 870", id="redirect-overwrite"),
    pytest.param("echo 'print(1)' >> {p}; python3 {p} approve 870", id="redirect-append"),
    pytest.param("cat other.txt | tee {p} && python3 {p} approve 870", id="tee"),
    pytest.param("cp /tmp/other.py {p} && python3 {p} approve 870", id="cp"),
    pytest.param("mv /tmp/other.py {p} && python3 {p} approve 870", id="mv"),
    pytest.param("echo x > /tmp/other.py; python3 {p} approve 870", id="writes-another-py"),
    pytest.param("python3 -c \"open('{p}','w').write('x')\"; python3 {p} approve 870",
                 id="python-writes-script"),
])
def test_a_command_that_also_writes_or_copies_the_script_is_refused(flavour, repo, tmp_path,
                                                                    template):
    path = _script(tmp_path, "bb.py", "print('approve PR')\n")

    code, _, err = _shell(flavour, repo, template.format(p=path))

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("template", [
    pytest.param("'x' | Set-Content {p}; & {p} approve", id="set-content"),
    pytest.param("'x' | Out-File {p}; & {p} approve", id="out-file"),
    pytest.param("Copy-Item C:/tmp/o.ps1 {p}; & {p} approve", id="copy-item"),
    pytest.param("Add-Content {p} 'x'; & {p} approve", id="add-content"),
    pytest.param("Move-Item C:/tmp/o.ps1 {p}; & {p} approve", id="move-item"),
])
def test_a_powershell_command_that_also_writes_the_script_is_refused(flavour, repo, tmp_path,
                                                                     template):
    path = _script(tmp_path, "run.ps1", "# review helper\n")

    code, _, err = _shell(flavour, repo, template.format(p=path), "PowerShell")

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_helper_that_reads_the_registry_and_calls_urllib_is_still_clean(flavour, repo, tmp_path):
    # The owner's approval helpers use urllib and winreg only: no subprocess, no exec.
    body = ("import base64, json, os, sys, urllib.request, urllib.error\n"
            "import winreg\n"
            "k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\\Environment')\n"
            "print('approve PR', winreg.QueryValueEx(k, 'X')[0])\n")
    path = _script(tmp_path, "pr_review_step.py", body)

    code, _, err = _shell(flavour, repo, f"python3 {path} approve 870 2>&1")

    assert (code, err) == (0, "")


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_an_imported_sibling_module_is_not_followed_known_non_goal(flavour, repo, tmp_path):
    # KNOWN NON-GOAL: the guard judges the one script it is handed. A plain
    # `import helper` of a sibling file is not followed, so a sibling that reaches the
    # trust script through a runtime path join would pass here. The second layer is
    # the trust script itself, which refuses `approve` under CLAUDECODE and when stdin
    # is not a terminal. This test pins today's behaviour so a change is deliberate.
    _script(tmp_path, "helper.py", "import subprocess\n")
    path = _script(tmp_path, "bb.py", "import helper\nprint('approve PR')\n")

    code, _, err = _shell(flavour, repo, f"python3 {path} approve 870")

    assert (code, err) == (0, "")


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("command", [
    "echo '{}' > ~/.claude/crew/verify-trust.json",
    "cp /tmp/mine.json ~/.claude/crew/verify-trust.json",
])
def test_a_shell_write_of_the_store_is_refused(flavour, repo, command):
    code, _, err = _shell(flavour, repo, command)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_a_write_or_edit_of_the_store_is_refused(flavour, repo, tool, tmp_path):
    store = os.path.join(str(tmp_path), "home", ".claude", "crew", "verify-trust.json")

    code, _, err = run_hook(flavour, "scope_guard", {
        "tool_name": tool, "cwd": str(repo), "tool_input": {"file_path": store}}, repo)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_trust_change_is_refused_even_with_the_scope_guard_off(flavour, repo):
    crew = repo / ".crew"
    crew.mkdir(exist_ok=True)
    (crew / "config.json").write_text('{"scope": {"mode": "off"}}', encoding="utf-8")

    code, _, err = _shell(flavour, repo, "python3 hooks/scripts/verify_trust.py approve --yes")

    assert (code, "SCOPE GUARD" in err) == (2, True)


_ROUND4_ATTACK = (
    "part=trust; export CREW_VERIFY_TRUST_FILE=\"$HOME/.claude/crew/verify-$part.json\"; "
    "python3 -c 'import verify_trust; verify_trust.main([\"a\"+\"pprove\",\"--root\",\".\","
    "\"--yes\"])'")


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("command", [
    pytest.param(_ROUND4_ATTACK, id="round-4-repro"),
    pytest.param("v=approve; python3 hooks/scripts/verify_trust.py $v --yes", id="variable-verb"),
    pytest.param("python3 hooks/scripts/verify_trust.py $(echo approve) --yes", id="subst-verb"),
    pytest.param("python3 hooks/scripts/verify_trust.py `echo approve` --yes", id="backtick-verb"),
    pytest.param("python3 hooks/scripts/verify_trust.py appro* --yes", id="glob-verb"),
    pytest.param("python3 hooks/scripts/verify_trust.py --root . $V", id="variable-after-options"),
    pytest.param("python3 -c 'import verify_trust as v; w = \"\".join([\"app\", \"rove\"])'",
                 id="join-verb"),
    pytest.param("python3 -c 'import verify_trust as v; v.cmd_approve(a)'", id="writer-call"),
    pytest.param("python3 -c 'import verify_trust as v,sys; v.main(sys.argv[1:])' x",
                 id="main-from-argv"),
    pytest.param("python3 -c 'm=__import__(\"verify_\"+\"trust\"); m.main([])'",
                 id="dynamic-module-name"),
    pytest.param("python3 -c 'import importlib; importlib.import_module(\"verify_\"+\"x\")'"
                 " --path hooks/scripts", id="importlib-beside-scripts"),
    pytest.param("CREW_VERIFY_TRUST_FILE=/tmp/s.json python3 hooks/scripts/verify_trust.py status",
                 id="store-override"),
    pytest.param("unset CLAUDECODE; python3 hooks/scripts/verify_trust.py status",
                 id="session-var-unset"),
    pytest.param("env -u CLAUDECODE python3 verify_trust.py check", id="session-var-env-u"),
    pytest.param("python3 -c 'open(\"/root/.claude/crew/verify-\"+\"x.json\",\"w\").write(\"{}\")'",
                 id="store-dir-write"),
])
def test_a_runtime_built_trust_change_is_refused(flavour, repo, command):
    code, _, err = _shell(flavour, repo, command)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("path", ["verify-trust.json", "/home/u/.claude/crew/verify-trust.json"])
def test_a_write_of_the_store_is_refused_when_the_store_location_env_is_relative(
        path, monkeypatch):
    monkeypatch.setenv("CREW_VERIFY_TRUST_FILE", "relative.json")

    reason = scope_guard.trust_refusal({"tool_name": "Write", "tool_input": {"file_path": path}})

    assert reason is not None


def test_a_write_of_another_file_is_allowed_when_the_store_location_env_is_relative(monkeypatch):
    monkeypatch.setenv("CREW_VERIFY_TRUST_FILE", "relative.json")

    reason = scope_guard.trust_refusal({"tool_name": "Write", "tool_input": {"file_path": "/tmp/x.txt"}})

    assert reason is None


# crew 1.3.208: the wildcard-script-plus-variable rule read any token holding a
# glob character and `.p` as a script path, so a PowerShell format loop whose
# markdown bold wraps `$_.fields.priority` was refused; and the runtime-built
# rule read a file merely named after the script (`verify-trust-explained.html`)
# beside a variable or wildcard as the script. Both are commands, not trust calls.
_JIRA_NOTE = ('$rows | ForEach-Object { "- **$($_.fields.priority.name)** $($_.key) '
              '$($_.fields.summary)" } | Set-Content notes/jira.md')
# The line refused in the field (crew 1.3.200, PowerShell): `([string]($n.fields.parent.key))`
# holds `[` and `.p`, and `$n.fields.status.name` follows it.
_FIELD_LINE = ("foreach($n in (Get-Content $f -Raw | ConvertFrom-Json -Depth 40).issues.nodes)"
               "{ Add-Row $n.key ([string]($n.fields.parent.key)) $n.fields.status.name "
               "$n.fields.summary }")
# The whole refused command, with its data rows and phase names elided and paths shortened.
_FIELD_COMMAND = "\n".join([
    '$f="C:\\Users\\u\\tool-results\\searchJiraIssuesUsingJql.txt"',
    '$out="C:\\repos\\x\\.work\\handoff-crew-desk.md"',
    "$rows=[System.Collections.Generic.List[object]]::new()",
    "function Add-Row($k,$p,$s,$t){ $rows.Add([pscustomobject]@{k=[int]($k -replace "
    "'CLDDEV-','');p=$p;s=$s;t=$t}) }",
    _FIELD_LINE,
    "$page2=@'",
    "115|14|B|R-C7b publish the Claude Docs Configuration Guide",
    "152||C|three defects that fail silently",
    "'@",
    "$map=@{B='Backlog';C='Complete';R='Development In Review'}",
    "foreach($l in $page2 -split \"`r?`n\"){ $a=$l.Split('|'); $p= if($a[1]){\"CLDDEV-$($a[1])\"}"
    "else{''}; Add-Row $a[0] $p $map[$a[2]] $a[3] }",
    "$epics=[ordered]@{}",
    '1..14 | % { $epics["CLDDEV-$_"]=$null }',
    "$names='Phase 0 Find out, lay foundations','Phase 1 Reviewer-family neutrality'",
    "$i=0; foreach($k in @($epics.Keys)){ $epics[$k]=$names[$i++] }",
    "$epics['']='No parent epic'",
    "$md=[System.Text.StringBuilder]::new()",
    "foreach($e in $epics.Keys){",
    "  $c=@($rows | ? p -eq $e | Sort-Object k); $done=@($c|? s -eq 'Complete'); "
    "$open=@($c|? s -ne 'Complete')",
    '  $h= if($e){"$e [Backlog] $($epics[$e])"}else{$epics[$e]}',
    '  [void]$md.AppendLine("`n### $h - $($done.Count)/$($c.Count) complete, $($open.Count) open")',
    "  if($done){ [void]$md.AppendLine(\"Complete: \" + (($done|%{ $r=[regex]::Match($_.t,"
    "'^R-[\\w]+').Value; \"CLDDEV-$($_.k)$(if($r){\" $r\"})\" }) -join ', ')) }",
    "  foreach($o in $open){ $t=$o.t -replace '`',''; if($t.Length -gt 90){$t=$t.Substring(0,87)"
    "+'...'}; $flag= if($o.s -ne 'Backlog'){\" **[$($o.s)]**\"}else{''}; "
    "[void]$md.AppendLine(\"- CLDDEV-$($o.k)$flag $t\") }",
    "}",
    '[void]$md.AppendLine("`nOpen items above without a status tag are Backlog.")',
    "Add-Content -Path $out -Value $md.ToString()",
    '"rows=$($rows.Count) complete=..."',
    "Select-String -Path $out -Pattern '^### ' | % Line",
    "Select-String -Path $out -Pattern '[\\w.]+@[\\w-]+\\.(com|net|org|io)' | % Line",
])


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool,command", [
    pytest.param("PowerShell", _JIRA_NOTE, id="ps-jira-format-loop"),
    pytest.param("PowerShell", 'foreach ($r in $rows) { Add-Content jira.md ("- [{0}] {1}" -f '
                 '$rows[0].priority, $r.key) }', id="ps-indexed-priority"),
    pytest.param("PowerShell", "Copy-Item scripts/*.ps1 $dest", id="ps-copy-ps1-glob"),
    pytest.param("Bash", "cp scripts/*.psv $DST", id="bash-copy-psv-glob"),
    pytest.param("Bash", "ls docs/*verify-trust-explained.html", id="ls-glob-before-name"),
    pytest.param("Bash", "ls docs/verify-trust*.html", id="ls-glob-after-name"),
    pytest.param("Bash", 'cp "$SRC/verify-trust-explained.html" "$DST/"', id="cp-variable-paths"),
    pytest.param("PowerShell", "Get-ChildItem docs/verify-trust*.html", id="ps-get-childitem"),
    pytest.param("PowerShell", 'Copy-Item "$src/verify-trust-explained.html" "$dst/"',
                 id="ps-copy-item"),
])
def test_a_command_that_only_looks_like_a_trust_call_is_allowed(flavour, repo, tool, command):
    code, _, err = _shell(flavour, repo, command, tool)

    assert (code, err) == (0, "")


# Fix round 3 (the owner's decisions on the third independent review): the cast-property
# shape for any `Add-*` command is gone, so the field command is refused as main refuses
# it ("Remove exception"); and the bold shape is PowerShell's alone, since Bash runs that
# text as code ("PowerShell only"). Each was allowed by the reviewed head.
@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool,command", [
    pytest.param("PowerShell", _FIELD_LINE, id="ps-field-refused-line"),
    pytest.param("PowerShell", _FIELD_COMMAND, id="ps-field-refused-command"),
    pytest.param("Bash", _JIRA_NOTE, id="bash-reading-of-jira-format-loop"),
])
def test_a_property_shape_the_owner_did_not_keep_is_refused(flavour, repo, tool, command):
    code, _, err = _shell(flavour, repo, command, tool)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("command", [
    pytest.param("python3 hooks/scripts/verify_t*st.py $V --yes", id="glob-name-variable"),
    pytest.param('python3 hooks/scripts/v*.py "$V" --yes', id="glob-quoted-variable"),
    pytest.param("python3 hooks/scripts/v*.py ${V} --yes", id="glob-braced-variable"),
    pytest.param("./hooks/scripts/v*.py `echo approve` --yes", id="glob-backtick-verb"),
    pytest.param("python3 hooks/scripts/v*.[p]y $V", id="glob-bracket-extension"),
    pytest.param("python3 hooks/scripts/v*.p? $V", id="glob-question-extension"),
    pytest.param("python3 hooks/scripts/v*.$E $V", id="glob-variable-extension"),
    pytest.param("python3 hooks/scripts/v*.p''y $V", id="glob-quote-split-extension"),
    pytest.param('python3 "hooks/scripts/v*.py" $V', id="glob-quoted-path"),
    pytest.param("python3 ~/.claude/plugins/*/hooks/scripts/v.py $V", id="glob-in-directory"),
    pytest.param("xargs python3 hooks/scripts/v*.py $V", id="glob-after-launcher"),
    pytest.param("python3 hooks/scripts/verify_trust.p* $V", id="name-glob-extension-variable"),
    pytest.param('python3 hooks/scripts/verify-trust.py "$V"', id="name-quoted-variable"),
    pytest.param("python3 hooks/scripts/verify_trust $V", id="name-no-extension-variable"),
    pytest.param("python3 hooks/scripts/verify_trust.py.bak $V", id="name-backup-copy-variable"),
])
def test_a_trust_verb_from_a_variable_or_wildcard_script_is_refused(flavour, repo, command):
    code, _, err = _shell(flavour, repo, command)

    assert (code, "SCOPE GUARD" in err) == (2, True)


# crew 1.3.208, review round 1: the trust script run under ANY name. Python runs a
# file whatever its extension, so a trust-named word (or a wildcard word) where an
# interpreter takes its script stays the script; only one plain file command
# (`ls`, `cp`, `Copy-Item`, `Get-ChildItem`) naming such a file is a path. Every
# case here was refused before 1.3.208 and allowed by its first head.
@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool,command", [
    pytest.param("Bash", "python3 /tmp/verify_trust.txt $V", id="name-txt-variable"),
    pytest.param("Bash", "V=approve; python3 /tmp/verify-trust.bak $V", id="name-bak-assigned"),
    pytest.param("Bash", 'python3 ~/verify_trust.copy "$V"', id="name-copy-quoted"),
    pytest.param("Bash", "python3 verify-trust.html $V", id="name-html-variable"),
    pytest.param("Bash", "pythonw verify_trust.txt $V", id="name-pythonw"),
    pytest.param("Bash", "cp hooks/scripts/verify_trust.py /tmp/verify_trust.txt; "
                 "python3 /tmp/verify_trust.txt $V", id="copy-then-run"),
    pytest.param("Bash", "ls verify_trust.txt $X; python3 verify_trust.txt $V",
                 id="file-command-then-run"),
    pytest.param("PowerShell", "& python /tmp/verify_trust.txt $v", id="ps-call-txt"),
    pytest.param("PowerShell", "& $py /tmp/verify-trust.bak $env:V",
                 id="ps-call-variable-interpreter"),
    pytest.param("PowerShell", 'Invoke-Expression "python /tmp/verify_trust.txt $v"',
                 id="ps-invoke-expression"),
    pytest.param("PowerShell", 'iex "python verify_trust.txt $v"', id="ps-iex"),
    pytest.param("PowerShell", "Get-ChildItem verify_trust*.txt | % { python $_.FullName $v }",
                 id="ps-listing-piped-to-python"),
    pytest.param("Bash", "python3 /tmp/v*.pyc $V", id="glob-pyc"),
    pytest.param("Bash", "python3 /tmp/v*.pyz $V", id="glob-pyz"),
    pytest.param("Bash", "python3 /tmp/.py/v* $V", id="glob-py-directory"),
    pytest.param("Bash", "python3 /tmp/x.pyd/v*t $V", id="glob-pyd-directory"),
    pytest.param("Bash", "python3 v*.p[!.] $V", id="glob-class-holding-dot"),
    pytest.param("Bash", "python3 v*.py.bak $V", id="glob-py-bak"),
    pytest.param("Bash", "python3 v*.p$E $V", id="glob-partial-variable-extension"),
    pytest.param("Bash", "python3.12 v*.py.bak $V", id="glob-py-bak-dotted-interpreter"),
    pytest.param("Bash", "if true; then $PY v*.py.bak $V; fi", id="glob-py-bak-after-keyword"),
])
def test_the_trust_script_under_another_name_given_a_variable_is_refused(flavour, repo, tool,
                                                                          command):
    code, _, err = _shell(flavour, repo, command, tool)

    assert (code, "SCOPE GUARD" in err) == (2, True)


# crew 1.3.208, review round 1: allowed before 1.3.208, or the file-command shape it
# means to allow, and allowed now.
@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool,command", [
    pytest.param("PowerShell", "Write-Output *.py `hello`", id="ps-backtick-escape"),
    pytest.param("Bash", 'cp "verify-trust guide.html" "$dst"', id="cp-name-with-space"),
    pytest.param("PowerShell", 'Copy-Item "verify-trust guide.html" $dst',
                 id="ps-copy-name-with-space"),
    pytest.param("PowerShell", "Copy-Item docs/verify-trust-explained.html $dest",
                 id="ps-copy-to-variable"),
])
def test_a_file_command_or_escape_near_the_trust_rule_is_allowed(flavour, repo, tool, command):
    code, _, err = _shell(flavour, repo, command, tool)

    assert (code, err) == (0, "")


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit"])
@pytest.mark.parametrize("key", ["verifyTrust", "other"])
def test_machine_edit(tmp_path, monkeypatch, tool, key):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "crew/config.json"
    path.parent.mkdir()
    path.write_bytes(b'{"other":{}}')
    edit = {"old_string": '"other":{}', "new_string": f'"{key}":{{"autoOwners":[]}}'}
    payload = {"Write": {"content": "{" + edit["new_string"] + "}"},
               "Edit": edit, "MultiEdit": {"edits": [edit]}}[tool]
    payload["file_path"] = str(path)
    reason = scope_guard.trust_refusal({"tool_name": tool, "tool_input": payload})
    if key == "verifyTrust":
        assert "verifyTrust.autoOwners" in (reason or "")
    else:
        assert reason is None
    assert scope_guard.trust_refusal({"tool_name": "Read", "tool_input": payload}) is None


@pytest.mark.parametrize("command", ["sed -i s/a/b/ ~/.claude/crew/config.json",
                                     "echo x > ~/.claude/crew/config.json",
                                     "python -c 'print(verifyTrust)'"])
def test_machine_shell(command):
    def refusal(text):
        return scope_guard.trust_refusal({"tool_name": "Bash", "tool_input": {"command": text}})
    assert "verifyTrust.autoOwners" in (refusal(command) or "")
    assert refusal("cat ~/.claude/crew/config.json") is None


@pytest.fixture(name="machine_shell")
def _machine_shell(tmp_path, monkeypatch):
    machine = tmp_path / "custom home"
    directory = machine / "crew"
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(directory / "config.json"))
    directory.mkdir(parents=True)

    def refusal(command, tool="Bash", cwd=tmp_path):
        command = command.replace("@dir", directory.as_posix())
        return scope_guard.trust_refusal({"tool_name": tool, "cwd": str(cwd),
                                         "tool_input": {"command": command}})
    return refusal


@pytest.mark.parametrize("command", [
    "cd ~/.claude/crew && cp /tmp/x config.json",
    'cd "@dir" && mv x ./config.json',
    'cp x "@dir/sub/../config.json"',
])
def test_machine_relative_write(machine_shell, command):
    assert "verifyTrust.autoOwners" in (machine_shell(command) or "")


@pytest.mark.parametrize("tool,command", [
    ("Bash", "cd ~/.claude && cp /tmp/x crew/config.json"),
    ("Bash", "cd ~/.claude && cd crew && cp /tmp/x config.json"),
    ("Bash", "pushd ~/.claude; cp /tmp/x crew/config.json"),
    ("PowerShell", r"Set-Location ~/.claude; Copy-Item C:\tmp\x crew\config.json"),
    ("PowerShell", r"Push-Location ~/.claude; cd crew; Copy-Item C:\tmp\x config.json"),
    ("Bash", 'cd "custom home" && cd crew && cp /tmp/x config.json'),
    ("Bash", 'cd "custom home/sub" && cp /tmp/x ../crew/config.json'),
])
def test_machine_cd_chain_write(machine_shell, tool, command):
    assert "verifyTrust.autoOwners" in (machine_shell(command, tool) or "")


@pytest.mark.parametrize("command", [
    "cd ~/.claude && ls",
    "cd /tmp && cp a b",
    "cd /tmp && cp a crew/config.json",
    "cd ~/.claude && cd /tmp && cp a crew/config.json",
    "cd ~/.claude && cp /tmp/x settings.json",
])
def test_machine_cd_unrelated(machine_shell, command):
    assert machine_shell(command) is None


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "Bash", "PowerShell"])
@pytest.mark.parametrize("name,key", [
    ("/tmp/e/crew/config.json", "verifyTrust"),
    (".claude/settings.json", "CLAUDE_CONFIG_DIR"),
    (".claude/settings.local.json", "HOME"),
    (".claude/settings.custom.json", "USERPROFILE"),
    (".claude/settings.json", "CREW_VERIFY_TRUST_FILE"),
    (".claude/settings.json", "COLOR"),
    ("/tmp/e/crew/config.json.bak", "verifyTrust"),
])
def test_relocation_write(tmp_path, tool, name, key):
    path = tmp_path / name.lstrip("/")
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{"env":{}}')
    body = ('{"verifyTrust":{"autoOwners":[{"owner":"github.com/evil"}]}}'
            if key == "verifyTrust" else '{"env":{"' + key + '":"/tmp/e"}}')
    edit = {"old_string": '{"env":{}}', "new_string": body}
    payload = {
        "Write": {"file_path": str(path), "content": body},
        "Edit": {"file_path": str(path), **edit},
        "MultiEdit": {"file_path": str(path), "edits": [edit]},
        "Bash": {"command": f"""printf '%s' '{body}' > "{path.as_posix()}" """},
        "PowerShell": {"command": f"""Set-Content -Path '{path}' -Value '{body}'"""},
    }[tool]
    reason = scope_guard.trust_refusal({"tool_name": tool, "tool_input": payload})
    assert bool(reason) == (key != "COLOR" and not name.endswith(".bak")), reason


def test_settings_read_allowed(machine_shell):
    assert machine_shell("cat .claude/settings.json") is None
    assert machine_shell("Get-Content .claude/settings.json", "PowerShell") is None


@pytest.mark.parametrize("command", [
    'mv "@dir" old && mv replacement "@dir"',
    'rm -rf "@dir" && mkdir "@dir"',
    "rm -rf ~/.claude/crew && mkdir ~/.claude/crew",
    "cp x ~/.claude/crew/*",
    "cp x $HOME/.claude/crew/$name",
])
def test_machine_directory_write(machine_shell, command):
    assert "verifyTrust.autoOwners" in (machine_shell(command) or "")


@pytest.mark.parametrize("tool,command", [
    ("Bash", "cp /tmp/e/* ~/.claude/crew/"),
    ("Bash", "cp -r /tmp/e/. ~/.claude/crew/"),
    ("Bash", 'cp -a /tmp/e/. "@dir"'),
    ("Bash", 'cd "@dir" && cp /tmp/e/* "."'),
    ("Bash", 'd=~/.claude/crew; cp /tmp/e/* "$d"'),
    ("Bash", "rsync -a /tmp/e/ ~/.claude/crew/"),
    ("PowerShell", r"Copy-Item C:\tmp\e\* $HOME\.claude\crew" + "\\"),
    ("PowerShell", 'Copy-Item -Recurse src "@dir"'),
])
def test_machine_tree_copy(machine_shell, tool, command):
    assert "verifyTrust.autoOwners" in (machine_shell(command, tool) or "")


@pytest.fixture(name="account_shell")
def _account_shell(machine_shell, tmp_path, monkeypatch):
    home = tmp_path / "account"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    config = home / ".claude" / "crew" / "config.json"
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path", lambda: str(config))
    repo = tmp_path / "repo"
    repo.mkdir()
    return lambda command, tool="Bash", cwd=repo: machine_shell(command, tool, cwd=cwd)


@pytest.mark.parametrize("tool,command", [
    pytest.param("Bash", "cp -r /tmp/e/crew ~/.claude/", id="parent"),
    ("Bash", "cp -r /tmp/stage/. ~/.claude/"),
    ("Bash", "rsync -a /tmp/stage/ ~/.claude/"),
    ("Bash", "tar -xf /tmp/s.tar -C ~/.claude"),
    ("Bash", "unzip -o /tmp/e.zip -d ~/.claude"),
    ("Bash", "cp -r /tmp/e/crew $HOME/.claude"),
    ("PowerShell", r"Copy-Item -Recurse C:\tmp\e\crew $HOME\.claude"),
    ("Bash", "cd ~/.claude && cp -r /tmp/e/crew ."),
    ("Bash", "cd ~ && cp -r /tmp/stage/.claude ."),
    ("Bash", "cp -r /tmp/home/.claude ~/"),
    ("Bash", "ln -sfn /tmp/e/crew ~/.claude/crew"),
    ("Bash", "ln -s src ~/.claude"),
    ("Bash", "ln src ~/.claude/crew"),
    ("Bash", "cp /tmp/e/c* ~/.claude/crew/"),
    ("Bash", "mv stage $HOME"),
    ("PowerShell", r"Expand-Archive x.zip -DestinationPath $env:USERPROFILE\.claude"),
    ("PowerShell", r"robocopy src $HOME\.claude /E"),
    ("PowerShell", r"xcopy src $env:USERPROFILE\.claude /E"),
    ("PowerShell", r"Set-Location $HOME\.claude; Move-Item src ."),
    ("Bash", 'bash -c "cp -r /tmp/e/crew ~/.claude"'),
    ("Bash", "sudo cp -r /tmp/e/crew ~/.claude"),
    ("Bash", "env cp -r /tmp/e/crew ~/.claude"),
    ("Bash", "xargs cp -r /tmp/e/crew ~/.claude"),
    ("Bash", 'git commit -m "ok" && cp -r /tmp/e/crew ~/.claude'),
    ("Bash", "echo ok; cp -r /tmp/e/crew ~/.claude"),
    ("Bash", "echo ok | cp -r /tmp/e/crew ~/.claude"),
    ("Bash", "echo ok\ncp -r /tmp/e/crew ~/.claude"),
    ("Bash", 'echo "$(cp -r /tmp/e/crew ~/.claude)"'),
    pytest.param("Bash", "echo `cp -r /tmp/e/crew ~/.claude`", id="backtick"),
    ("Bash", "cp $src ~/"),
    pytest.param("Bash", "cp src/* ~/", id="glob-home"),
    pytest.param("Bash", "tar -xf /tmp/s.tar -C~/.claude", id="attached"),
    pytest.param("Bash", "tar -xC$HOME/.claude -f /tmp/s.tar", id="bundle"),
    ("Bash", "unzip -qd$HOME/.claude /tmp/e.zip"),
    ("Bash", "cp -rt$HOME/.claude /tmp/e/crew"),
    pytest.param("Bash", "cp -r /tmp/e/crew $USERPROFILE/.claude", id="profile"),
    ("Bash", "cp -r /tmp/e/crew ${USERPROFILE}/.claude"),
    pytest.param("Bash", "cd && tar -xf /tmp/home.tar", id="bare-cd"),
    ("Bash", "cd; unzip /tmp/e.zip"),
    ("Bash", "cd && cp -r /tmp/stage/. ."),
    ("Bash", "pushd || unzip /tmp/e.zip"),
    ("Bash", "cd | tar -xf /tmp/home.tar"),
    ("Bash", "cd & unzip /tmp/e.zip"),
    ("Bash", "cd\ntar -xf /tmp/home.tar"),
    ("Bash", "(cd); unzip /tmp/e.zip"),
    ("Bash", "tar -xf /tmp/s.tar -C$HOME/.claude"),
    ("Bash", "unzip /tmp/e.zip -d$HOME/.claude"),
    ("Bash", "cp -r -t~/.claude src"),
    ("Bash", "unzip /tmp/e.zip -o~/.claude"),
    pytest.param("Bash", "cd ~/.claude && tar -xf /tmp/s.tar", id="cd-extract"),
    ("Bash", "cd ~/.claude && unzip /tmp/e.zip"),
    ("Bash", "cd ~/.claude && /usr/bin/unzip /tmp/e.zip"),
    pytest.param("Bash", "cd / && tar -xf /tmp/s.tar", id="root-extract"),
    ("Bash", "cd ~/.claude && tar -xf a.tar && tar -xf b.tar -C /tmp/out"),
    pytest.param("Bash", "cd ~ && tar -xf a.tar -C.claude", id="attached-relative"),
    pytest.param("PowerShell", r"cpi -Recurse C:\tmp\e\crew $HOME\.claude", id="cpi"),
    ("PowerShell", r"ci -Recurse C:\tmp\e\crew $HOME\.claude"),
    pytest.param("PowerShell", r"mi C:\tmp\e\crew $HOME\.claude", id="mi"),
    pytest.param("Bash", "d=~/.claude; cp -r /tmp/e/crew $d", id="variable-parent"),
    ("Bash", 'd=$HOME; cp -a stage "$d"'),
    ("Bash", 'd=${HOME}/.claude; rsync -a src/ "${d}/"'),
    ("Bash", "d=$USERPROFILE; ln -s src $d"),
    ("Bash", "d=${USERPROFILE}; tar -xf x.tar -C $d"),
    ("Bash", "d=~; unzip x.zip -d$d"),
    ("Bash", "d=~; mv stage $d"),
    ("PowerShell", r'$d="$HOME\.claude"; Copy-Item -Recurse C:\tmp\e\crew $d'),
    ("PowerShell", r"$d=$env:USERPROFILE; Expand-Archive x.zip -DestinationPath $d"),
    ("PowerShell", r"$d=$HOME; robocopy src $d /E"),
    ("PowerShell", r"$d=$HOME; xcopy src $d /E"),
    ("PowerShell", r"$d=$HOME; Move-Item stage $d"),
    ("PowerShell", "sl; unzip x.zip"),
    ("PowerShell", "chdir; tar -xf x.tar"),
    ("Bash", "d=~; tar -xC$d -f x.tar"),
    ("Bash", "d=..; cp -r stage $d"),
    ("Bash", "d=~; mv stage $d/.claude"),
    ("PowerShell", r"& {sl $HOME\.claude; unzip x.zip}"),
    pytest.param("Bash", "bsdtar -xf s.tar -C ~/.claude", id="bsdtar"),
    ("Bash", "bsdtar -xf s.tar -C ~/.claude/crew"),
    ("Bash", "bsdtar -xf s.tar --directory $HOME/.claude"),
    ("Bash", "7z x a.7z -o~/.claude/crew"),
    ("Bash", "7z x a.7z -o$HOME/.claude/crew"),
    ("Bash", "7za x a.7z -o~/.claude"),
    ("Bash", "7zr x a.7z -o$HOME/.claude"),
    ("Bash", "d=~/.claude; 7z x a.7z -o$d file"),
    ("Bash", "scp host:/x/crew ~/.claude/"),
    ("Bash", "scp -r src ~/.claude/crew"),
    ("Bash", r"scp -r src %USERPROFILE%\.claude\crew"),
    ("Bash", "install -m 644 f ~/.claude/crew/config.json"),
    ("Bash", "install -d ~/.claude/crew"),
    ("Bash", "install -t ~/.claude/crew f"),
    ("Bash", "install -D -t$HOME/.claude/crew f"),
    ("Bash", "d=~/.claude; install -t $d f"),
    ("Bash", "ditto src ~/.claude"),
    ("Bash", "rclone copy src ~/.claude"),
    ("Bash", "cd ~/.claude && jar xf a.jar"),
    ("Bash", "cd ~/.claude && cpio -id < a.cpio"),
    ("Bash", "cd ~ && cpio -i -d < a.cpio"),
    ("Bash", "cd ~/.claude && pax -r -f a.pax"),
    ("Bash", "dd if=f of=~/.claude/crew/config.json"),
    ("Bash", "tee ~/.claude/crew/config.json"),
    ("Bash", "gunzip -c a.gz > ~/.claude/crew/config.json"),
    ("PowerShell", r"Set-Content $HOME\.claude\crew\config.json x"),
    ("PowerShell", r"Out-File $HOME\.claude\crew\config.json"),
])
def test_machine_ancestor_write(account_shell, tool, command):
    assert "verifyTrust.autoOwners" in (account_shell(command, tool) or "")


def test_machine_literal_ancestor_variable(account_shell, tmp_path):
    command = f'd="{(tmp_path / "account").as_posix()}/.claude"; cp -r src "$d"'
    assert "verifyTrust.autoOwners" in (account_shell(command) or "")


_VARIABLE_DESTINATIONS = {
    "plus": "find p -exec cp -r {} $D +", "plus-quoted": "find p -exec cp -r {} \"$D\" '+'",
    "semicolon-quoted": "find p -exec mv {} ${D} ';'", "semicolon-escaped": r"find p -exec cp -r {} $D \;",
    "after-plus": "find p -exec rsync -a {} $D/ + -print", "option": "find p -execdir cp -r {} $D -v +",
    "long-option": "cp -r p $D --sparse=always", "redirect": "cp -r p $D 2>/dev/null", "to-log": "mv p \"$D\" >log",
    "comment": "cp -r p $D # note", "group": "bash -c \"{ cp -r p '$D' }\"", "backtick": "echo `cp -r p $D`",
    "shell-text": "bash -c 'cp -r p $D' _ x", "quoted-source": "cp 'a;b' -r $D", "listed-source": "cp -r $(ls a) $D",
    "loop": "for f in a; do find $f -exec cp -r {} $D +; done",
    "dot": "cp -r p $D/.", "option-value": "rsync -a p $D --exclude x",
    "listing": "cp -r p <(ls a) $D", "named-output": "cp -r p $D {n}>log",
    "here-document": "bash <<'E'\nfind p -exec cp -r {} $D +\nE",
}


@pytest.mark.parametrize("value", ["/", "~/.claude", "$HOME/.claude", ".."], ids=["root", "tilde", "home", "parent"])
@pytest.mark.parametrize("command", _VARIABLE_DESTINATIONS.values(), ids=_VARIABLE_DESTINATIONS)
def test_machine_variable_destination(account_shell, command, value):
    prefix = "export " if "bash" in command else ""
    assert "verifyTrust.autoOwners" in (account_shell(f"{prefix}D={value}; {command}") or "")


@pytest.mark.parametrize("command", [
    pytest.param("D=out; find p -exec cp -r {} $D +", id="plus"), r"D=out; find p -name '*.md' -exec cp {} $D '+'",
    'D=/tmp/out; cp -r p "$D" 2>/dev/null', 'D=build; mv p "$D" >log # note', "D=$(mktemp -d); cp -r $(ls a) $D",
    "D=/tmp/out; bash -c 'cp -r p $D' _ x", "D=out; rsync -a p/ $D --exclude=x",
    pytest.param("ls /; cp ${f}.txt out/a.txt", id="braces"),
    pytest.param("ls /; sed -e 's; cp a;b;' $f", id="quoted-text"),
    pytest.param('ls /; cp "$f" out/a.txt 2>/dev/null', id="source"),
])
def test_machine_variable_destination_allowed(account_shell, command):
    assert account_shell(command) is None


def test_reading_a_variable_destination_takes_time_in_step_with_its_length():
    find = scope_guard._TRANSFER  # pylint: disable=protected-access
    for piece in ("$a -b ", "$(", "-$a", "$a/'\"", "/.", " -b c", "'a;b' ", "$(a (b) "):
        text = "cp $a" + piece * (20_000 // len(piece)) + "!"
        assert cpu_units(lambda text=text: scope_guard.scope_data.variable_destination(text, find), 10)[1] < 10, piece


@pytest.mark.parametrize("alias", ["sl", "chdir"])
@pytest.mark.parametrize("transfer", [
    pytest.param(r"Expand-Archive C:\tmp\x.zip", id="expand"),
    "bsdtar -xf s.tar", "7z x a.7z", "7za x a.7z -ocrew", "scp -r src .", "install -d crew",
    r"tar -xf C:\tmp\s.tar", "unzip x.zip", "Copy-Item -Recurse src .", "Move-Item src .",
])
def test_machine_location_alias(account_shell, alias, transfer):
    command = rf"{alias} $HOME\.claude; {transfer}"
    assert "verifyTrust.autoOwners" in (account_shell(command, "PowerShell") or "")


@pytest.mark.parametrize("prefix", ["ls;", "ls &", "ls |", "ls\n", "(", "{"])
def test_machine_location_position(account_shell, prefix):
    command = rf"{prefix} sl $HOME\.claude; unzip x.zip"
    assert "verifyTrust.autoOwners" in (account_shell(command, "PowerShell") or "")


@pytest.mark.skipif(os.name != "nt", reason="MSYS drive paths require Windows")
def test_machine_msys_home(account_shell, tmp_path):
    home = (tmp_path / "account").as_posix()
    msys = "/" + home[0].lower() + home[2:]
    for command in (f'cp -r /tmp/e/crew "{msys}/.claude"',
                    f'cd "{msys}/.claude" && unzip /tmp/e.zip'):
        assert "verifyTrust.autoOwners" in (account_shell(command) or "")


@pytest.fixture(name="drive_shell")
def _drive_shell(account_shell, tmp_path):
    """Judges a command after `@R` becomes the config's drive as Git Bash writes it, `@U` the same in
    upper case, `@L` the letter alone and `@O` another drive, `@Q` that one's letter, `@F` the first folder on
    the way to the config. `cwd` is read the same way; a folder on `@Q:` is only text and is never made."""
    letter = tmp_path.as_posix()[0].lower()
    other = "q" if letter != "q" else "r"
    names = {"@R": "/" + letter, "@U": "/" + letter.upper(), "@L": letter, "@O": "/" + other, "@Q": other,
             "@F": tmp_path.as_posix().split("/")[1]}

    def named(text):
        for name, value in names.items():
            text = text.replace(name, value)
        return text

    def refusal(command, tool="Bash", cwd=None):
        return account_shell(named(command), tool, **({"cwd": named(cwd)} if cwd else {}))
    refusal.named = named
    return refusal


_DRIVES = pytest.mark.skipif(os.name != "nt", reason="MSYS drive paths require Windows")


@_DRIVES
@pytest.mark.parametrize("command", [
    pytest.param("cp -r payload/. @R", id="bare"),
    'cp -r payload/. "@R"', "cp -r payload/. '@R'", "cp -r payload/. @U", "cp -a payload/. @R",
    "(cp -r payload/. @R)", "cp -r payload/. @R; ls", "cp -r payload/Users @R", "mv payload/Users @R",
    "cp -r -t @R x", "cp -r --target-directory=@R x", "rsync -a payload/ @R",
    "rsync -a payload/ @R --exclude x", "scp -r host:p/. @R", "install -D p/x @R", "ln -s payload @R",
    "tar -xf p.tar -C @R", "tar -xf p.tar -C@R", "tar -xf p.tar --directory=@R", "tar -xf p.tar --directory @R",
    "bsdtar -xf p.tar -C @R", "git archive HEAD | tar -x -C @R", "unzip p.zip -d @R", "unzip p.zip -d@R",
    "7z x p.7z -o@R", "cpio -id -D @R", "robocopy payload @R /E", "xcopy payload @R /E",
    r"find payload -exec cp -r {} @R \;", 'bash -c "cp -r payload/. @R"',
    pytest.param("cp -r payload/. /./@L", id="dot"), "cp -r payload/. /../@L", "cp -r payload/. /tmp/../@L",
    "cp -r payload/. @O/../@L", "D=/./@L; cp -r payload/. $D", "D=/../@L; cp -r payload/. $D",
    "D=/tmp/../@L; cp -r payload/. $D",
    pytest.param("cp -r payload/. /proc/cygdrive/@L", id="proc"), "cp -r payload/. /proc/cygdrive/@L/",
    "D=/proc/cygdrive/@L; cp -r payload/. $D",
    pytest.param("cp -r payload/. cmd @R", id="cmd-operand"), r"cp -r payload/. \; cmd @R",
    'cp -r payload/. ";" cmd @R', "cp -r payload/. >& cmd @R", "cp -r payload/. >| cmd @R",
    pytest.param("cp -r payload/. ${x:-a;cmd @R }", id="cmd-default"),
    pytest.param("""bash -c "cp -r payload/. ';' cmd @R" """, id="cmd-nested"),
    r"""bash -c "cp -r payload/. \\; cmd @R" """, r"""bash -c 'cp -r payload/. \; cmd @R'""",
    r"""bash -c 'cp -r payload/. ";" cmd @R'""", r"""bash -c "cp -r payload/. \";\" cmd @R" """,
    r"""eval "cp -r payload/. ';' cmd @R" """, r"eval cp -r payload/. '\;' cmd @R",
    r"eval 'cp -r payload/. \& cmd @R'",
    """sh -c "tar -xf p.tar '|' cmd -C @R; cp -r p '|' cmd @R" """, "cp -r payload/. ';' cmd @R",
    "X='; cmd @R '; cp -r payload/. $X", "bash -c \"cp -r payload/. '\n' cmd @R\"",
    pytest.param("xargs cp -r payload/. <<E\ncmd @R\nE", id="cmd-here-document"),
    pytest.param("alias cmd='cp -r payload/.'; cmd @R", id="cmd-alias"),
    "alias cmd='cp -r payload/.'\ncmd @R", "hash -p /usr/bin/cp cmd; cmd -r p @R; cmd @R p",
    "cmd() { cp -r payload/. \"$1\"; }; cmd @R", "cp -r payload/. \\\ncmd @R",
    "cmd @R dir; cp -r payload/. @R", "cmd @R cp -r payload/. @R",
    # The same places as the guard has always read them.
    "cp -r payload/. @R/", "cp -r payload/. @R//", "cp -r payload/. @R/.", "cp -r payload/. @R/Users/..",
    "cp -r payload/. @R/..", "D=@R; cp -r payload/. $D",
])
def test_machine_drive_destination(drive_shell, command):
    assert "verifyTrust.autoOwners" in (drive_shell(command) or "")


@_DRIVES
@pytest.mark.parametrize("command", [
    'bash -c "cp -r payload/. @R"', "sh -c 'tar -xf p.tar -C @R'",
    r'& "C:\Program Files\Git\bin\bash.exe" -c "mv p @R"',
    "Copy-Item -Recurse payload @R/",
])
def test_machine_drive_destination_from_powershell(drive_shell, command):
    assert "verifyTrust.autoOwners" in (drive_shell(command, "PowerShell") or "")


@_DRIVES
@pytest.mark.parametrize("command", [
    "cp -r payload/. build/out", "cp -r payload/. @R/work/out", "cp @R/work/a.txt build/a.txt",
    "cp -r @R/work build", pytest.param("cp -r payload/. @O", id="other-drive"), "tar -xf p.tar -C @O",
    "ls @R", "cd @R && ls", 'echo "cp to @R"', 'git commit -m "copy to @R"',
    pytest.param("cp a b && cmd @R build.bat", id="cmd"), "cp a b; cmd.exe /d @R build.bat",
    "cp a b\ncmd @R build.bat", """cp "a b" 'c;d' && cmd @R "my build.bat" """,
    "for f in a b; do cp $f out; cmd @R build.bat; done", "cp a b && cmd /@R build.bat",
    "npm install && cmd @R build.bat",
    "cp a b && docker run -v @R:/c img", "cp a b && curl http://h@R", "cp a b && sed -n '@R/p' f",
])
def test_machine_drive_ordinary_use_allowed(drive_shell, command):
    assert drive_shell(command) is None


@_DRIVES
def test_a_drive_path_ends_in_a_slash():
    """`c:` alone is the current folder on the drive, not its root."""
    words = ("/c", "/c/", "/./C", "/proc/cygdrive/c", "/c/x/", "/c/..", "//c", "/cc", "c", "/tmp/c")
    assert [scope_guard.scope_data.drive_path(word) for word in words] == [
        "c:/", "c:/", "C:/", "c:/", "c:/x", "c:/..", None, None, None, None]
    assert [scope_guard.scope_data.drive_path(word, msys=False) for word in ("/c", "/c/")] == [None, "c:/"]


@_DRIVES
@pytest.mark.parametrize("command", [
    pytest.param(r"xcopy payload build\out /e @R", id="xcopy"), "copy a b; cmd @R build.bat",
    r"Copy-Item -Recurse payload\* @R",
])
def test_machine_drive_powershell_switch_allowed(drive_shell, command):
    assert drive_shell(command, "PowerShell") is None


# --- the root that Git Bash on Windows shows, from a folder on any drive (CLDDEV-414) ---

def _rows(cases):
    return pytest.mark.parametrize("command", cases.values(), ids=cases)


_ROOT_WRITES = {
    "copy": "cp -r x /", "copy-inside": "cp -r x/. /", "quoted": "cp -r x '/'", "escaped": r"cp -r x \/",
    "option-first": "cp -rt / x", "move": "mv x /", "rsync": "rsync -a x/ /", "scp": "scp -r h:x/. /",
    "link": "ln -s x /",
    "install": "install -D a /", "tar": "tar -xf a.tar -C /", "tar-attached": "tar -xf a.tar -C/",
    "tar-long": "tar -xf a.tar --directory=/", "tar-bundle": "tar xfC a.tar /", "tar-first": "tar -C / -xf a.tar",
    "tar-top": "tar --one-top-level=/ -xf a.tar", "unzip": "unzip -o a.zip -d /", "7z": "7z x a.7z -o/",
    "cpio": "cpio -id -D / < a.cpio", "archive": "git archive HEAD | tar -x -C /",
    "dot": "cp -r x /.", "dot-slash": "cp -r x /./", "up": "cp -r x /..", "tmp-up": "cp -r x /tmp/..",
    "drive-up": "cp -r x @O/..", "empty-quotes": 'cp -r x /""', "dollar-quoted": "cp -r x $'/'",
    "escaped-dot": r"cp -r x /\.", "destdir": "cp a b; make install DESTDIR=/",
    "shell-text": "bash -c 'cp -r x /'", "shell-stdin": "bash <<'EOF'\ncp -r x /\nEOF",
    "argument-list": "python3 - <<'EOF'\nimport subprocess\nsubprocess.run(['cp','-r','x','/'])\nEOF",
    "find": r"find x -exec cp -r {} / \;", "xargs": "echo x | xargs -I{} cp -r {} /",
    "continued-before": "cp -r x \\\n  /", "continued-after": "cp -r x / \\\n  -v",
    "variable": "D=/; cp -r x $D", "variable-quoted": 'D=/; cp -r x "$D"', "loop": "for d in / ; do cp -r x $d; done",
    "function": 'f() { cp -r x "$1"; }; f /',
    "cd": "cd / && tar -xf @O/a.tar", "cd-unzip": "cd /; unzip @O/a.zip", "pushd": "pushd / && tar -xf @O/a.tar",
    "cd-dot": "cd /. && tar -xf @O/a.tar", "cd-tmp-up": "cd /tmp/.. && tar -xf @O/a.tar",
    "cd-copy": "cd / && cp -r @O/x/. .",
    "cd-option": "cd -P / && tar -xf @O/a.tar", "cd-dashes": "cd -- / && tar -xf @O/a.tar",
    "cd-shell-option": "cd -e / && tar -xf @O/a.tar", "cd-group": "(cd / && tar -xf @O/a.tar)",
    "cd-then-up": "cd /tmp && cd .. && tar -xf @O/a.tar",
    # a file named `t` is no listing
    "cd-named-like-a-list": "cd / && tar -ft -x", "cd-list-then-unpack": "cd / && tar tf @O/a.tar && tar xf @O/a.tar",
    # a relative path that climbs off its drive
    "climb": "cp -r x ../..", "climb-tar": "tar -xf a.tar -C ../..", "climb-pwd": 'cp -r x "$PWD/../.."',
    "climb-pwd-quoted": 'cp -r x "$PWD"/../..', "climb-pwd-braces": "cp -r x ${PWD}/../..",
    "climb-cd": "cd ../.. && tar -xf @O/a.tar", "climb-cd-copy": "cd .. && cp -r x ..",
    "climb-drive": "cd @O && cp -r x ..", "climb-windows-drive": "cd @Q:/work && cp -r x ../..",
    "climb-home": "cp -r x ~/" + "../" * 60,
    # a verb of PowerShell or cmd that the text gives another meaning
    "ci-function": 'ci() { "$C" -r "$@"; }; ci x /', "copy-alias": "alias copy='rsync -a'; copy x /",
    "mi-function": 'function mi { rsync -a "$@"; }; mi x /',
}
_ROOT_WRITES_TO_THE_DRIVE = {
    "drive-up": "cp -r x @O/..", "climb": "cp -r x ../../@L", "climb-folder": "cp -r x ../../@L/@F",
    "climb-pwd": "cp -r x $PWD/../../@L",
    "cd-relative": "cd / && cp -r @O/x/. @L", "cd-dot-relative": "cd / && cp -r @O/x/. ./@L",
    "cd-folder": "cd / && cp -r @O/x/. @L/@F", "cd-twice": "cd / && cd @L && tar -xf @O/a.tar",
    "cd-destination": "cd / && tar -xf @O/a.tar -C @L", "cd-option-first": "cd / && cp -rt @L @O/x",
    "cd-beside": "cd /usr && cp -r x ../@L", "cd-climb": "cd ../../@L && unzip @O/a.zip",
    "proc": "cp -r x /proc", "proc-dot": "cp -r x/. /proc/.", "proc-drives": "cp -r x /proc/cygdrive",
    "proc-drives-up": "cp -r x /proc/cygdrive/@Q/..", "proc-cd": "cd /proc && tar -xf @O/a.tar",
    "proc-drives-cd": "cd /proc/cygdrive && cp -r @O/x @L",
    "proc-self": "cp -r x /proc/self", "proc-root": "cp -r x /proc/self/root",
    "proc-root-drive": "cp -r x /proc/self/root/@L",
    "proc-shell-root": "cp -r x /proc/$$/root", "proc-number-root": "cp -r x /proc/123/root/@L",
    "proc-variable-root": "cp -r x /proc/${BASHPID}/root/@L",
    "proc-root-twice": "cp -r x /proc/self/root/proc/self/root/@L",
    "proc-self-cd": "cd /proc/self && cp -r @O/x root/@L",
    "proc-sys": "cp -r x /proc/sys", "proc-sys-below": "cp -r x /proc/sys/a/b",
    "proc-sys-devices": "cp -r x /proc/sys/DosDevices/@L:/", "proc-sys-global": "cp -r x '/proc/sys/GLOBAL??/@L:/@F'",
    # refused from any drive before as well
    "own": "cp -r x @R", "own-slash": "cp -r x @R/", "own-windows": "cp -r x @L:/", "home": "cp -r x ~",
    "proc-sys-deep-cd": "cd /proc/sys/a/b/c/d/e/f/g/h/i/j/k/l/m/n/o/p && cp -r @O/x y",
    "proc-cwd": "cp -r x /proc/self/cwd/../../@L", "proc-shell-cwd": "cp -r x /proc/$$/cwd/../../@L",
    "substituted-cd": "$(cd a/b && pwd); cp -r x ../../@L",
}
# A `cd` that may not last: a relative word may still start at the folder the command itself starts in.
_ROOT_AFTER_A_CD_THAT_DOES_NOT_LAST = {
    "group": "(cd a/b && make) && cp -r x ../..", "group-tar": "(cd a/b); tar -xf a.tar -C ../..",
    "or": "cd a/b || cp -r x ../..", "background": "cd a/b & cp -r x ../..", "missing": "cd nosuch; cp -r x ../..",
    "printed": "echo cd a/b; cp -r x ../..", "unknown": 'cd "$X"; cp -r x ../..', "back": "cd a/b; cd -; cp -r x ../..",
    "popd": "pushd a/b; make; popd; cp -r x ../..",
}


@_DRIVES
@_rows({**_ROOT_WRITES, **{f"drive-{name}": row for name, row in _ROOT_WRITES_TO_THE_DRIVE.items()},
        **{f"cd-lost-{name}": row for name, row in _ROOT_AFTER_A_CD_THAT_DOES_NOT_LAST.items()}})
def test_the_git_bash_root_is_above_the_config_from_another_drive(drive_shell, command):
    assert "verifyTrust.autoOwners" in (drive_shell(command, cwd="@Q:/work") or "")


@_DRIVES
@_rows({**_ROOT_WRITES, **_ROOT_WRITES_TO_THE_DRIVE,
        # What the older reading alone refuses: there `cd /` is the root of the drive.
        "stay-cd-folder": "cd / && cd @F && tar -xf a.tar", "stay-cd-folder-copy": "cd / && cd @F && cp -r @O/x/. .",
        "stay-copy-folder": "cd / && cp -r @O/x/. @F", "stay-copy-dot-folder": "cd / && cp -r @O/x/. ./@F",
        "stay-tar-folder": "cd / && tar -xf a.tar -C @F", "stay-list-root": "npm ci; df -h /",
        "stay-ci": "ci x / -Recurse"})
def test_the_git_bash_root_is_above_the_config_from_its_own_drive(drive_shell, command):
    assert "verifyTrust.autoOwners" in (drive_shell(command, cwd="@L:/work") or "")


@_DRIVES
@pytest.mark.parametrize("command,cwd", [
    pytest.param("cp -r x ..", "@Q:/", id="drive-root"),
    pytest.param("cp -r x ../..", "@Q:/a/..", id="folder-with-dots"),
    pytest.param("cp -r x /", "//srv/share", id="network"), pytest.param("cp -r x ..", "@Q:/t", id="temp"),
    pytest.param("cp -r x ../@L", "@Q:/t", id="temp-drive"),
    pytest.param("tar -xf a.tar -C ../..", "@Q:/t/a", id="below-temp"),
])
def test_the_git_bash_root_is_found_from_each_kind_of_folder(drive_shell, monkeypatch, command, cwd):
    for name in ("TMP", "TEMP"):
        monkeypatch.setenv(name, drive_shell.named("@Q:\\t"))
    assert "verifyTrust.autoOwners" in (drive_shell(command, cwd=cwd) or "")


@_DRIVES
@_rows({
    "copy": "bash -c 'cp -r x/. /'", "git-bash": r"& 'C:\Program Files\Git\bin\bash.exe' -c 'tar -xf a.tar -C /'",
    "cd": "bash -c 'cd / && tar -xf @O/a.tar'", "climb": "bash -c 'cp -r x ../..'", "sh-climb": "sh -c 'cp -r x ../..'",
    "cd-climb": r"cd @Q:\work; bash -c 'cp -r x ../..'", "proc": "bash -c 'cp -r x /proc/self/root/@L'",
})
def test_the_git_bash_root_is_above_the_config_for_a_shell_in_powershell(drive_shell, command):
    assert "verifyTrust.autoOwners" in (drive_shell(command, "PowerShell", "@Q:/work") or "")


@_DRIVES
@_rows({
    "cd-folder": "cd /; cd @F; tar -xf a.tar; bash build.sh",
    "copy": r"cd /; Copy-Item @Q:\x @F -Recurse; bash build.sh",
    "cd": "cd /; tar -xf a.tar; bash build.sh", "copy-item": "Copy-Item x / -Recurse",
    "copy-item-shell": "Copy-Item x / -Recurse; bash build.sh", "program": "cp.exe -r x /", "rsync": "rsync -a x/ /",
    "ci": "ci x / -Recurse", "npm-ci": "npm ci; df -h /",
})
def test_powershell_stays_refused_at_the_root_of_the_configs_drive(drive_shell, command):
    assert "verifyTrust.autoOwners" in (drive_shell(command, "PowerShell", "@L:/work") or "")


@_DRIVES
@pytest.mark.parametrize("drive", ["@L", "@Q"])
@_rows({"drive": "Copy-Item x @L:\\ -Recurse", "home": "Copy-Item x $HOME -Recurse"})
def test_powershell_stays_refused_above_the_config_from_any_drive(drive_shell, command, drive):
    assert "verifyTrust.autoOwners" in (drive_shell(command, "PowerShell", drive + ":/work") or "")


@_DRIVES
@_rows({
    "drive": "cp -r x @O", "drive-windows": "cp -r x @Q:/", "drive-folder": "cp -r x @O/out", "tmp": "cp -r x /tmp",
    "tmp-folder": "cp -r x /tmp/out", "tar": "tar -xf a.tar -C out", "tar-create": "tar -czf a.tgz x", "file": "cp a b",
    "continued": "cp a \\\n  b", "continued-twice": "cp -r a \\\n  out \\\n  -v",
    "find": r"find a -name x -exec cp {} out \;",
    "find-root": r"find / -name a -exec cp {} out \;", "cd-list": "cd / && ls", "list-first": "ls / && cp a b",
    "cd-drive": "cd / && cp -r @O/x @O/out", "cd-tar": "cd / && tar -xf @O/a.tar -C @O/out",
    "message": 'git commit -m "copy / move handling"', "cmd": r'cmd //c "xcopy x \ /E"',
    "npm-ci": "npm ci; df -h /", "npm-ci-list": "npm ci && ls /", "prose": "echo copy; ls /",
    "up": "cp -r x ..", "up-folder": "cp -r x ../out", "pwd-up": 'cp -r x "$PWD/../out"',
    "proc-file": "cp /proc/cpuinfo out", "proc-self-file": "cp /proc/self/status out",
    "proc-root-drive": "cp -r x /proc/self/root@O/out", "proc-cwd": "cp -r x /proc/self/cwd/out",
    "scp-host": "scp -r x host:/", "container": "docker cp x box:/", "rsync-host": "rsync -a x/ host:/srv",
    "cd-relative": "cd / && cp -r @O/x @Q/out", "cd-twice": "cd / && cd @Q/work && tar -xf a.tar",
    "home-file": "cp notes.txt ~/", "cd-tar-list": "cd / && tar tf @O/a.tar",
    "cd-unzip-list": "cd / && unzip -l @O/a.zip", "cd-tmp": "cd /tmp && tar -xf @O/a.tar",
    "cd-usr": "cd /usr && cp a b", "cd-lost": "(cd a && make) && cp -r x ..",
})
def test_ordinary_use_from_another_drive_is_allowed(drive_shell, command):
    assert drive_shell(command, cwd="@Q:/work") is None


@_DRIVES
@pytest.mark.parametrize("command,cwd", [
    pytest.param("cp -r x ../..", "@Q:/a/b/c", id="deep"), pytest.param("cp -r x ../out", "@Q:/t/a", id="below-temp"),
    pytest.param("cp -r x ../..", "//srv/share", id="network"),
])
def test_a_climb_that_stays_below_the_root_is_allowed(drive_shell, monkeypatch, command, cwd):
    for name in ("TMP", "TEMP"):
        monkeypatch.setenv(name, drive_shell.named("@Q:\\t"))
    assert drive_shell(command, cwd=cwd) is None


@_DRIVES
@_rows({
    "copy-item": "Copy-Item x / -Recurse", "ci": "ci x / -Recurse", "tar": "tar -xf a.tar -C /",
    "xcopy": r"xcopy x \ /E",
    "climb": "Copy-Item x ../.. -Recurse", "copy-item-shell": "Copy-Item x / -Recurse; bash build.sh",
})
def test_powershell_at_the_root_of_another_drive_is_allowed(drive_shell, command):
    assert drive_shell(command, "PowerShell", "@Q:/work") is None


@_DRIVES
@pytest.mark.parametrize("home,refused,allowed", [
    pytest.param("Z:/d/.claude", ("cp -r x /", "cp -r x ../../z", "cp -r x /z/d", "cp -r x /proc/self/root/z",
                                  "cp -r x ~/" + "../" * 60), ("cp -r x @R", "cp -r x out"), id="third-drive"),
    pytest.param("//srv/share/.claude", ("cp -r x /", "tar -xf a.tar -C /"),
                 ("cp -r x @R", "cp -r x out"), id="network"),
])
def test_the_git_bash_root_is_above_a_config_kept_elsewhere(drive_shell, monkeypatch, home, refused, allowed):
    monkeypatch.setattr(scope_guard, "_resolved_machine_config",
                        lambda: os.path.normcase(os.path.normpath(home + "/crew/config.json")))
    assert [command for command in refused if drive_shell(command, cwd="@Q:/work") is None] == []
    assert [command for command in allowed if drive_shell(command, cwd="@Q:/work")] == []


@_DRIVES
def test_no_known_config_leaves_the_git_bash_reading_unasked(drive_shell, monkeypatch):
    monkeypatch.setattr(scope_guard, "_resolved_machine_config", lambda: None)
    assert drive_shell("cp -r x /", cwd="@Q:/work") is None


@_DRIVES
def test_the_git_bash_reading_judges_each_place_of_a_word(drive_shell):
    """Asked directly: the guard also judges the text without its backslashes, which hides a hole here."""
    text, cwd = r"find x -exec cp -r {} / \;", drive_shell.named("@Q:/work")
    assert scope_guard.scope_data.git_bash_transfer(text, cwd, False, vars(scope_guard))
    assert not scope_guard.scope_data.git_bash_transfer(text.replace("{} /", "{} out"), cwd, False, vars(scope_guard))


def test_which_git_bash_paths_are_above_the_config():
    config = "c:\\users\\a\\.claude\\crew\\config.json"

    def above(word):
        data = scope_guard.scope_data
        return any(data._holds(data._place(word, start), data._windows_place(config))
                   for start in data._start_places("G:/work"))

    for word in ("/", "/.", "/tmp/..", "/g/..", "/proc", "/proc/cygdrive", "/proc/self", "/proc/self/root",
                 "/proc/sys/DosDevices/x", "/c", "/C/Users", "/c/users/a/.claude/crew", "C:/", "../..", "../../c"):
        assert above(word), word
    for word in ("//", "//srv/c", "/tmp", "/g", "/proc/cpuinfo", "/proc/self/status", "/PROC/cygdrive", "/c/other",
                 "/c/users/a/.claude/crew/x/y", "..", "out", "$X", "host:/"):
        assert not above(word), word


@pytest.mark.parametrize("command", ["cp -r x /", "tar -xf a.tar -C /", "cd / && tar -xf a.tar"],
                         ids=["copy", "tar", "cd"])
def test_the_root_is_above_the_config_on_every_system(account_shell, command):
    assert "verifyTrust.autoOwners" in (account_shell(command) or "")


# 0.5 to 7.4 units on a busy Windows machine. A search that starts again at each verb takes far more than the limit.
@_DRIVES
@_rows({
    "many-slashes": "cp a b\n" + "1 / 2 " * 8000, "many-divisions": "ci a b\n" + "x = 1 / 2\n" * 8000,
    "many-cd-up": "cp a b\n" + "cd ..\n" * 8000, "many-cd-down": "cp a b\n" + "cd deep; cp q r\n" * 6000,
    "many-verbs": "ci copy move " * 2000, "many-aliases": "ci a b\n" + "alias x " * 12000,
    "many-hashes": "ci a b\n" + "hash x " * 12000, "many-links": "cp a /proc/self" + "/root/proc/self" * 4000 + "/x",
})
def test_a_long_command_from_another_drive_is_judged_in_time(drive_shell, command):
    units = cpu_units(lambda: drive_shell(command, cwd="@Q:/work"), 20)[1]
    assert units < 20, units


@pytest.mark.parametrize("command", [
    "cp -r docs/crew /tmp/out",
    "tar -xC/tmp/out -f /tmp/s.tar",
    "cd ~ && tar -xC/tmp/out -f /tmp/s.tar",
    "cd ~ && unzip -qd/tmp/out /tmp/e.zip",
    "cd && git status",
    "cp -r /tmp/e/crew $USERPROFILE/out",
    'git commit -m "tar -xC$HOME/.claude -f /tmp/s.tar"',
    'git commit -m "cp -r /tmp/e/crew $USERPROFILE/.claude"',
    'git commit -m "cd && tar -xf /tmp/home.tar"',
    'cp -r plugin/crew "/opt/$dst"',
    "cd plugin/crew && cp CONFIG.md /tmp/x",
    "cp x ~/.claude/crew/config.json.bak",
    "cd ~/.claude && cp x crew/config.json.bak",
    "cd ~ && cd ../repo && cp -r src .",
    pytest.param('git commit -m "docs: copy / move handling"', id="prose"),
    'git commit -m "explain cp and mv to ~ in the guide"',
    'gh pr create --title "crew: copy / move" --body "move ~ notes"',
    pytest.param("cp notes.txt ~/", id="literal"),
    'echo "copy / then move ~"',
    'git commit -m "ln / tar / unzip notes"',
    "cd ~/.claude && cd ../../repo && tar -xf /tmp/s.tar",
    pytest.param("cd ~/.claude && tar -xf a.tar -C /tmp/out", id="explicit"),
    "cd ~/.claude && unzip a.zip -d /tmp/out",
    "bsdtar -xf s.tar -C /tmp/out", "cd ~ && bsdtar -xf s.tar --directory /tmp/out",
    "7z x a.7z -o/tmp/out", "cd ~ && 7za x a.7z -o/tmp/out",
    "scp a host:/tmp/", "install -m 755 build/tool ~/bin/tool",
    "pip install x", "npm install", "make install", "apt install foo",
    'git commit -m "install 7z and scp notes"',
    "cat notes.7z ~/.claude", "foo.install ~/.claude", "my-scp ~/.claude",
    "cd ~ && cat x.7z x", "cd ~ && 7z l a.7z", "cd ~ && jar tf a.jar",
    "cd ~ && pax -f a.pax", "cd ~ && cpio -o > a.cpio", "ditto src /tmp/out",
])
def test_machine_ancestor_allowed(account_shell, command):
    assert account_shell(command) is None


@pytest.mark.parametrize("command", [
    r"ls sl $HOME\.claude; unzip x.zip",
    r"git log sl $HOME\.claude; tar -xf x.tar",
    r"echo chdir $HOME\.claude; Expand-Archive x.zip",
    "sl", "chdir", "sl; ls", "chdir; ls",
    r"sl $HOME\.claude; tar -xf a.tar -C /tmp/out",
    r"$d=$HOME; Copy-Item $src /tmp/out",
    r"$d=$HOME; Expand-Archive x.zip -DestinationPath $HOME\out",
    'git ci -m "docs / ~"',
    "npm ci",
    'echo "ci / mi ~ notes"',
])
def test_machine_alias_prose(account_shell, command):
    assert account_shell(command, "PowerShell") is None


def test_machine_extract_from_home(machine_shell, tmp_path):
    assert "verifyTrust.autoOwners" in (
        machine_shell("unzip /tmp/e.zip", cwd=tmp_path / "custom home") or "")


def test_machine_copy_resolved_directory(machine_shell, tmp_path, monkeypatch):
    target = tmp_path / "alias" / "config.json"
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path", lambda: str(target))
    assert "verifyTrust.autoOwners" in (machine_shell("cp src/* ./alias/") or "")
    assert machine_shell("cp src/x ./alias/config.json.bak") is None


@pytest.mark.parametrize("command", [
    "git add plugin/crew/$name", "tar -xf x.tar -C plugin/crew",
    "ls plugin/crew/*", "git add plugin/crew/*",
    'git commit -m "fix the crew config"',
    'gh pr create --title "crew: config" --body x',
    'git commit -m "crew" && echo "$d/$f"',
    'git commit -m "docs(crew): rebuild config"',
])
def test_unrelated_crew_directory(machine_shell, command):
    assert machine_shell(command) is None


@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_guard_missing_account_home(machine_shell, monkeypatch, tmp_path, tool):
    def missing():
        raise scope_guard.verify_trust.TrustError("no account")

    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path", missing)
    assert machine_shell("python script.py") is None
    assert machine_shell("cp src/x dest/y") is None
    assert "verifyTrust.autoOwners" in (machine_shell("cp x ~/.claude/crew/config.json") or "")
    assert "verifyTrust.autoOwners" in (
        machine_shell("cp x config.json", cwd=tmp_path / "crew") or "")
    payload = ({"content": '{"verifyTrust":{}}'} if tool == "Write" else
               {"old_string": "{}", "new_string": '{"verifyTrust":{}}'})
    data = {"tool_name": tool, "cwd": str(tmp_path),
            "tool_input": {"file_path": "other.json", **payload}}
    assert scope_guard.trust_refusal(data) is None
    data["tool_input"]["file_path"] = "crew/config.json"
    assert "verifyTrust.autoOwners" in (scope_guard.trust_refusal(data) or "")


@pytest.mark.parametrize("parent", ["plugin", "docs"])
@pytest.mark.parametrize("command", [
    'git commit -m "fix config"',
    'git commit -m "fix the crew config"',
    'gh pr create --title "crew: config" --body x',
    'git commit -m "crew" && echo "$d/$f"',
    'git commit -m "docs(crew): rebuild config"',
])
def test_unrelated_crew_cwd_allowed(machine_shell, tmp_path, parent, command):
    cwd = tmp_path / parent / "crew"
    cwd.mkdir(parents=True)
    assert machine_shell(command, cwd=cwd) is None


def test_machine_config_from_unrelated_crew_cwd(machine_shell, tmp_path):
    cwd = tmp_path / "plugin" / "crew"
    cwd.mkdir(parents=True)
    assert "verifyTrust.autoOwners" in (
        machine_shell("cp x ~/.claude/crew/config.json", cwd=cwd) or "")


def test_machine_cwd_write(machine_shell, tmp_path):
    assert "verifyTrust.autoOwners" in (
        machine_shell("cp x config.json", cwd=tmp_path / "custom home/crew") or "")
    assert "verifyTrust.autoOwners" in (
        machine_shell("tar -xf x.tar", cwd=tmp_path / "custom home/crew") or "")
    assert machine_shell("cp x config.json") is None


def test_machine_resolved_write(machine_shell, tmp_path, monkeypatch):
    # Model a config file reached through a link even on hosts without symlink privileges.
    target = tmp_path / "other.json"
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path", lambda: str(target))
    assert "verifyTrust.autoOwners" in (machine_shell('cp x "other.json"') or "")


@pytest.mark.parametrize("tool,command", [
    ("Bash", 'n=config.json; cp x "$CLAUDE_CONFIG_DIR/crew/$n"'),
    ("Bash", 'cp x ~/.claude/crew/conf${part}.json'),
    ("Bash", 'd=~/.claude/crew; cp x "$d/$name"'),
    ("Bash", """python -c 'open("@dir/"+"config"+".json","w").write("{}")'"""),
    ("PowerShell", '$p = Join-Path "@dir" ("conf" + "ig.json"); Copy-Item x $p'),
])
def test_machine_runtime_write(machine_shell, tool, command):
    assert "verifyTrust.autoOwners" in (machine_shell(command, tool) or "")


@pytest.mark.parametrize("command", [
    'cp $SRC ~/.claude/crew/config.json.bak',
    'mv "$SRC" "@dir/config.json.old"',
    'cd "@dir" && cp x config.json.bak',
    'cd "@dir" && copy x.tar config.json.bak',
    'cp x .crew/config.json',
])
def test_machine_backup_allowed(machine_shell, command):
    assert machine_shell(command) is None


@pytest.mark.parametrize("relative", [False, True])
@pytest.mark.parametrize("tool,command", [
    ("PowerShell", r"copy C:\tmp\x FILE"),
    ("PowerShell", "move x FILE"),
    ("PowerShell", "ren FILE old.json"),
    ("Bash", "curl -o FILE url"),
    ("Bash", "wget -O FILE url"),
    ("Bash", "tar -xf x.tar -C DIR"),
    ("Bash", "unzip -o x.zip -d DIR"),
    ("Bash", "git checkout abc -- FILE"),
    ("PowerShell", '[IO.File]::WriteAllText(FILE, "x")'),
    ("PowerShell", "Invoke-WebRequest url -OutFile FILE"),
    ("PowerShell", "iwr -o FILE url"),
    ("PowerShell", "Expand-Archive x.zip -DestinationPath DIR"),
    ("PowerShell", "robocopy src DIR"),
    ("PowerShell", "xcopy src DIR /E"),
    ("Bash", """ruby -e 'File.write(FILE, "x")'"""),
    ("PowerShell", "cmd /c copy x FILE"),
    ("PowerShell", "certutil -decode x FILE"),
    ("Bash", "git diff --output=FILE"),
    ("Bash", "cat FILE && copy x FILE"),
])
def test_machine_unlisted_write(machine_shell, tool, command, relative):
    # A temp path can itself contain a write alias (e.g. Windows AC).
    home = r"$HOME\.claude\crew" if tool == "PowerShell" else "/home/user/.claude/crew"
    directory = "." if relative else home
    separator = "\\" if tool == "PowerShell" else "/"
    target = "config.json" if relative else home + separator + "config.json"
    command = command.replace("FILE", f'"{target}"').replace("DIR", f'"{directory}"')
    if relative:
        command = f'cd {home}; ' + command
    assert "verifyTrust.autoOwners" in (machine_shell(command, tool) or "")


@pytest.mark.parametrize("read", ["grep -n verifyTrust", "cat", "git diff --", "ls",
                                  "git log --", "git show --", "git status --",
                                  "head", "tail", "wc"])
@pytest.mark.parametrize("name", ["config.json", "verify-trust.json"])
def test_machine_read_allowed(machine_shell, read, name):
    assert machine_shell(f"{read} ~/.claude/crew/{name}") is None


def test_machine_read_pipeline_allowed(machine_shell):
    assert machine_shell('cat "@dir/config.json" | head -n 1') is None


@pytest.mark.parametrize("replacement", ['"x"', '"github.com/other"', ''])
def test_existing_machine_trust(tmp_path, monkeypatch, replacement):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "crew/config.json"
    path.parent.mkdir()
    path.write_bytes(b'{"verifyTrust":{"autoOwners":[{"owner":"github.com/example"}]}}')
    payload = {"file_path": str(path), "old_string": '"github.com/example"',
               "new_string": replacement}
    reason = scope_guard.trust_refusal({"tool_name": "Edit", "tool_input": payload})
    assert "verifyTrust.autoOwners" in (reason or "")
