"""Which PATH entries `verify-gate.sh` keeps before its trust decision (CLDDEV-351).

An entry is kept only when it is shown to be outside the checkout. The walk is run on
its own for the entry shapes, then the whole gate is run from each way of naming the
project directory, with an interpreter in the checkout that records being started.
Everything here runs on Linux and on Git Bash alike.
"""
import os
import re
import subprocess

import pytest

import crew_fixtures

import context  # noqa: F401  pylint: disable=unused-import

_SH = os.path.join(context._ROOT, "hooks", "scripts", "verify-gate.sh")  # pylint: disable=protected-access
_BASH = crew_fixtures.resolve_bash()
_T = crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S

pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")

# $1 is the fixture directory. MSYS=winsymlinks:lnk gives Git Bash a real link without
# the Windows symlink privilege; a link that could not be made is reported.
_SETUP = r'''
export MSYS=winsymlinks:lnk CYGWIN=winsymlinks:lnk
base=$(cd "$1" && pwd -P)
repo="$base/Repo"
mkdir -p "$base/out/bin" "$base/bin" "$repo/bin" "$repo/sub/deep" "$repo/sub/bin"
link() { ln -s "$1" "$2" 2>/dev/null; [ -L "$2" ] || echo "NO-LINK $2"; }
link "$repo/sub/deep" "$base/out/inward"
link "$base/out/bin" "$repo/outward"
link /proc/self/cwd "$base/self"
link "$base/self" "$base/self2"
cd "$repo"
'''


def _walk():
    with open(_SH, encoding="utf-8") as handle:
        text = handle.read()
    start = text.index("\ngate_dir_outside() {\n") + 1
    return text[start:text.index("\n}\n", text.index("\ngate_safe_path() {\n")) + 3]


def _git(root, *args):
    subprocess.run(("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid") + args, cwd=root,
                   check=True, capture_output=True, timeout=_T)


def _repo(tmp_path):
    root = tmp_path / "Repo"
    (root / ".crew").mkdir(parents=True)
    _git(root, "init", "-q")
    _git(root, "commit", "-q", "--allow-empty", "-m", "fixture")
    return root


def _bash(tmp_path, program, env=None):
    script = tmp_path / "probe.sh"
    script.write_bytes(program.encode("utf-8"))
    done = subprocess.run([_BASH, script.as_posix(), tmp_path.as_posix()], cwd=str(tmp_path), check=False,
                          stdin=subprocess.DEVNULL, env=dict(os.environ, **(env or {})), capture_output=True,
                          timeout=_T)
    out = done.stdout.decode("utf-8", "replace")
    assert "NO-LINK" not in out, out
    return out, done.stderr.decode("utf-8", "replace")


def _kept(tmp_path, entries, before=""):
    """The entries kept from `/usr/bin:<entries>:/usr`, as the shell spells them."""
    program = (_SETUP + _walk() + before + f'\nGATE_USER_PATH="/usr/bin:{":".join(entries)}:/usr"\n'
               'got=$(gate_safe_path x) || echo "rc=$?"\nprintf "%s\\n" "${got//"$base"/BASE}"\n')
    out, err = _bash(tmp_path, program)
    line = out.splitlines()[-1]
    assert line.startswith("/usr/bin") and line.endswith(":/usr") and "rc=" not in out, out + err
    return line.split(":")[1:-1]


@pytest.mark.parametrize("entry", [
    "$base/out/inward/..",
    "$base/out/inward/../bin",
    "$base/out/inward/../../bin",
    "$repo/outward/../bin",
])
def test_an_entry_is_outside_only_when_both_readings_are(tmp_path, entry):
    _repo(tmp_path)

    assert _kept(tmp_path, [entry]) == []


def test_an_entry_outside_by_both_readings_is_kept(tmp_path):
    """Must-allow: a `..` alone, or a link alone, is no reason to drop an entry."""
    _repo(tmp_path)

    kept = _kept(tmp_path, ["$base/out/../bin", "$repo/outward", "$base/out/bin", "$repo/../out"])

    assert kept == ["BASE/out/../bin", "BASE/Repo/outward", "BASE/out/bin", "BASE/Repo/../out"]


def test_the_repo_directory_is_known_by_identity(tmp_path):
    """One directory in other letter case. Where the file system tells case apart, these
    name nothing, and an entry that cannot be resolved is dropped too."""
    _repo(tmp_path)

    assert _kept(tmp_path, ["$base/repo/bin", "$base/REPO/sub", "$base/repo", "$repo/bin"]) == []


def test_a_parent_that_cannot_be_read_is_not_outside(tmp_path):
    _repo(tmp_path)
    program = (_SETUP + _walk() + '_tpr="$repo" _tmain="" _ttop=. _tout=""\n'
               'for _tentry in "$base/gone/bin" "relative" "" "$base/out/bin"; do\n'
               '  gate_dir_outside "$_tentry" && echo outside || echo "not shown"\ndone\n')

    out, err = _bash(tmp_path, program)

    assert out.splitlines() == ["not shown", "not shown", "not shown", "outside"], err


@pytest.mark.parametrize("answer", ["return 1", ":", "echo '(unreachable)/Repo'"])
def test_a_directory_with_no_readable_path_is_unknown(tmp_path, answer):
    _repo(tmp_path)
    program = (_SETUP + _walk() + f"pwd() {{ {answer}; }}\n" + 'GATE_USER_PATH="/usr/bin:$repo/bin"\n'
               'got=$(gate_safe_path x); echo "rc=$? [$got]"\n')

    out, err = _bash(tmp_path, program)

    assert out.splitlines() == ["rc=13 []"], out + err
    assert "UNKNOWN, not run - nothing was verified" in err


@pytest.mark.parametrize("start", ["$repo", "/proc/self/cwd", "$base/self"])
def test_a_checkout_made_again_under_the_walk_keeps_no_entry_of_its_own(tmp_path, start):
    _repo(tmp_path)
    program = (_SETUP + _walk() + f'cd "{start}"\n'
               'mv "$repo" "$base/old" && rm -r "$base/old"; mkdir -p "$repo/bin" || echo NOT-MADE\n'
               'GATE_USER_PATH="/usr/bin:$repo/bin"\ngot=$(gate_safe_path x); echo "rc=$? [$got]"\n')

    out, err = _bash(tmp_path, program)

    assert out.splitlines() in (["rc=13 []"], ["rc=0 [/usr/bin]"], ["rc=0 []"]), out + err


@pytest.mark.parametrize("nested", [False, True])
def test_the_whole_checkout_is_stripped_from_below_its_top(tmp_path, nested):
    """The top is the NEAREST parent with a `.git`: a repo nested in another strips its own."""
    root = _repo(tmp_path)
    if nested:
        _git(root, "init", "-q", "sub")

    kept = _kept(tmp_path, ["$repo/bin", "$repo/sub/bin", "$base/out/bin"], before='cd "$repo/sub/deep"\n')

    assert kept == (["BASE/Repo/bin"] if nested else []) + ["BASE/out/bin"]


# ------------------------------------------------------------- the whole gate

# An interpreter in the checkout that records being started, then answers as the real one.
_PLANT = r'''
unset CREW_PYTHON CREW_TEST_TRUST_ALL
real=$(type -P python3 || type -P python)
printf '#!/bin/sh\n: >> "%s"\nexec "%s" "$@"\n' "$base/started" "$real" > "$repo/bin/python3"
chmod +x "$repo/bin/python3"
'''
_STARTS = {"its path": "$repo", "process link": "/proc/self/cwd", "link to it": "$base/self",
           "link to that link": "$base/self2"}
_MAP = '{"version":1,"always":["echo ran > ../rule-ran"],"default":[],"rules":[],"unmapped":"ignore"}'


@pytest.mark.parametrize("project", list(_STARTS) + ["unset"])
@pytest.mark.parametrize("start", list(_STARTS))
def test_an_interpreter_in_the_checkout_is_never_started_before_trust(tmp_path, start, project):
    root = _repo(tmp_path)
    (root / ".crew" / "verify.json").write_text(_MAP, encoding="utf-8")
    entries = ["$repo/bin", "/proc/self/cwd/bin", "$base/self/bin", "$base/self2/bin", "$base/out/inward/../../bin",
               "$base/repo/bin", "bin"]
    export = f'export CLAUDE_PROJECT_DIR="{_STARTS[project]}"\n' if project != "unset" else "unset CLAUDE_PROJECT_DIR\n"
    program = (_SETUP + _PLANT + f'cd "{_STARTS[start]}"\n' + export
               + f'PATH="{":".join(entries)}:$PATH" "$BASH" "{_SH.replace(os.sep, "/")}" --all </dev/null 2>&1\n'
               'echo "rc=$?"\n')

    out, err = _bash(tmp_path, program)

    assert not (tmp_path / "started").exists(), out + err
    assert not (tmp_path / "rule-ran").exists(), out + err
    assert "nothing was verified" in out and out.splitlines()[-1] == "rc=0", out + err


@pytest.mark.parametrize("project", list(_STARTS))
def test_a_smoke_script_is_not_run_before_trust_however_the_project_is_named(tmp_path, project):
    root = _repo(tmp_path)
    (root / "_verify").mkdir()
    (root / "_verify" / "smoke.sh").write_text("echo ran > ../rule-ran\n", encoding="utf-8")
    program = (_SETUP + "unset CREW_TEST_TRUST_ALL\n" + f'cd "{_STARTS[project]}"\n'
               + f'export CLAUDE_PROJECT_DIR="{_STARTS[project]}"\n'
               f'"$BASH" "{_SH.replace(os.sep, "/")}" --all </dev/null 2>&1\necho "rc=$?"\n')

    out, err = _bash(tmp_path, program)

    assert not (tmp_path / "rule-ran").exists(), out + err
    assert "nothing was verified" in out and out.splitlines()[-1] == "rc=0", out + err


def test_the_gate_tells_the_trust_check_there_is_something_to_run():
    """A check that finds nothing must not answer for a gate that has something to run."""
    with open(_SH, encoding="utf-8") as handle:
        calls = re.findall(r'verify_trust\.py" check [^\n]*', handle.read())

    assert len(calls) == 1 and " --expect-target " in calls[0], calls
