"""CLDDEV-247 (follow-up to SRL-2344 and CLDDEV-178): two read-only shapes were
refused as `terraformApply`: a `sed` line range made at run time, and `python
-I` whose only process is a written-out read-only `git` call. The ALLOWED rows
are the new allowances; every REFUSED row is a failing control chosen from an
input the implementation treats differently (a name set by something other than
digits, a line that names the tool, a git option or subcommand off the list, a
write, an environment read, a word that could be an option)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "hooks", "scripts"))
import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
import crew_pyinert  # noqa: E402  pylint: disable=wrong-import-position


def _rules(line):
    return [f.rule for f in cloud_guard.scan("bash", line)]


def _py(*lines, head="python3 -I - <<'EOF'"):
    return "\n".join((head,) + lines + ("EOF",))


# --- sed line range ---------------------------------------------------------

SED_ALLOWED = {
    "digits-and-arithmetic": 'n=12; sed -n "${n},$((n+45))p" terraform-apply.md',
    "arithmetic-only": 'sed -n "$((10+1)),$((10+40))p" terraform-apply.md',
    "grep-n-line-number":
        'n=$(grep -n "def main" terraform-apply.py | head -1 | cut -d: -f1); '
        'sed -n "${n},$((n+45))p" terraform-apply.py',
    "git-show-grep-n":
        'n=$(git show HEAD:f.py | grep -n "def main" | cut -d: -f1); '
        'sed -n "${n},$((n+9))p" terraform-apply.py',
}

_N = 'n=$(grep -n "def main" terraform-apply.py | head -1 | cut -d: -f1); '
SED_REFUSED = {
    # the value comes from a command that is not a numbered grep
    "name-from-other-command":
        'n=$(cat terraform-apply.md); sed -n "${n},$((n+45))p" terraform-apply.md',
    "grep-without-n":
        'n=$(grep "def main" terraform-apply.py | cut -d: -f1); '
        'sed -n "${n},$((n+45))p" terraform-apply.py',
    "grep-unlisted-flag":
        'n=$(grep -nr "def main" terraform-apply.py | cut -d: -f1); '
        'sed -n "${n},$((n+45))p" terraform-apply.py',
    "grep-two-files":
        'n=$(grep -n "x" terraform-apply.py terraform-apply.md | cut -d: -f1); '
        'sed -n "${n},$((n+45))p" terraform-apply.py',
    "pattern-is-a-variable":
        'p=-f; n=$(grep -n "$p" terraform-apply.py | cut -d: -f1); '
        'sed -n "${n},$((n+45))p" terraform-apply.py',
    "other-cut-field":
        'n=$(grep -n "x" terraform-apply.py | cut -d: -f2); '
        'sed -n "${n},$((n+45))p" terraform-apply.py',
    "name-set-twice":
        _N + 'n=$(cat terraform-apply.md); sed -n "${n},$((n+45))p" terraform-apply.py',
    "name-read-from-input": _N + 'read n; sed -n "${n},$((n+45))p" terraform-apply.py',
    "name-in-a-loop":
        _N + 'for n in a b; do sed -n "${n},$((n+45))p" terraform-apply.py; done',
    "path-reassigned": 'PATH=/tmp; ' + _N + 'sed -n "${n},$((n+45))p" terraform-apply.py',
    "ifs-reassigned": 'IFS=:; ' + _N + 'sed -n "${n},$((n+45))p" terraform-apply.py',
    # the sed script is a command or a write, not a numbered range
    "script-runs-command": _N + 'sed -n "${n},$((n+1))e" terraform-apply.py',
    "script-writes-file": _N + 'sed -n "${n},$((n+1))w out" terraform-apply.py',
    # the line names the tool
    "line-names-tool":
        _N + 'sed -n "${n},$((n+45))p" terraform-apply.py; terraform apply -auto-approve',
}


@pytest.mark.parametrize("name", sorted(SED_ALLOWED))
def test_a_run_time_sed_line_range_is_allowed(name):
    assert _rules(SED_ALLOWED[name]) == []


@pytest.mark.parametrize("name", sorted(SED_REFUSED))
def test_what_is_not_a_numbered_range_is_judged_as_before(name):
    line = SED_REFUSED[name]
    assert _rules(line) != [], line


# --- python that only reads git ---------------------------------------------

_LOG = ("import subprocess",
        "r = subprocess.run(['git', 'log', '--oneline', '-5', '--', 'terraform'],"
        " capture_output=True, text=True)",
        "print(r.stdout)")

GIT_ALLOWED = {
    "log": _py(*_LOG),
    "show-path": _py(
        "import subprocess",
        "print(subprocess.check_output(['git', 'show', 'HEAD:terraform-apply.md'],"
        " text=True))"),
    "dash-C": _py(
        "import subprocess",
        "print(subprocess.run(['git', '-C', 'd', 'status', '--porcelain', '--', 'terraform'],"
        " capture_output=True, text=True).stdout)"),
    "literal-loop": _py(
        "import subprocess",
        "for ref in ['HEAD', 'origin/main']:",
        "    print(subprocess.run(['git', 'rev-parse', ref, '--', 'terraform'],"
        " capture_output=True, text=True).stdout)"),
}

GIT_REFUSED = {
    "write-subcommand": _py(
        "import subprocess", "subprocess.run(['git', 'push', 'terraform'])"),
    "config-subcommand": _py(
        "import subprocess", "subprocess.run(['git', 'config', 'terraform', 'y'])"),
    "option-off-the-list": _py(
        "import subprocess",
        "subprocess.run(['git', 'diff', '--ext-diff', '--', 'terraform'])"),
    "output-option": _py(
        "import subprocess",
        "subprocess.run(['git', 'log', '--output=f', '--', 'terraform'])"),
    "word-may-be-option": _py(
        "import subprocess", "import sys",
        "subprocess.run(['git', 'log', sys.argv[1], '--', 'terraform'])"),
    "string-argv": _py(
        "import subprocess", "subprocess.run('git log terraform', shell=True)"),
    "other-program": _py(
        "import subprocess", "subprocess.run(['ls', 'terraform'])"),
    "shell-key": _py(
        "import subprocess",
        "subprocess.run(['git', 'log', 'terraform'], shell=True)"),
    "file-write": _py(
        "import subprocess",
        "subprocess.run(['git', 'log', 'terraform'])",
        "open('out', 'w').write('x')"),
    "environment": _py(
        "import subprocess", "import os",
        "os.environ['GIT_EXTERNAL_DIFF'] = 'x'",
        "subprocess.run(['git', 'diff', 'terraform'])"),
    "popen": _py(
        "import subprocess", "subprocess.Popen(['git', 'log', 'terraform'])"),
    "subprocess-alias": _py(
        "import subprocess as sp", "sp.run(['git', 'log', 'terraform'])"),
    "no-isolation": "python3 - <<'EOF'\n" + "\n".join(_LOG) + "\nEOF",
}


@pytest.mark.parametrize("name", sorted(GIT_ALLOWED))
def test_python_that_only_reads_git_is_allowed(name):
    assert _rules(GIT_ALLOWED[name]) == []


@pytest.mark.parametrize("name", sorted(GIT_REFUSED))
def test_the_git_proof_refuses_what_it_cannot_vouch_for(name):
    line = GIT_REFUSED[name]
    body = "\n".join(line.split("\n")[1:-1])
    if name != "no-isolation":
        assert not crew_pyinert.provably_git_reads(body), name
    assert _rules(line) != [], name


def test_the_git_proof_is_not_the_inert_proof():
    body = "\n".join(_LOG)
    assert crew_pyinert.provably_git_reads(body)
    assert not crew_pyinert.provably_inert(body, True)
