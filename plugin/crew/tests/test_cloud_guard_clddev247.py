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
import crew_guards  # noqa: E402  pylint: disable=wrong-import-position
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
}

_N = 'n=$(grep -n "def main" terraform-apply.py | head -1 | cut -d: -f1); '
SED_REFUSED = {
    # round 3 (Codex r2 on #888): rendering a commit can run configured text
    # conversion or signature checking, so no git producer at all
    "git-show-grep-n":
        'n=$(git show HEAD:f.py | grep -n "def main" | cut -d: -f1); '
        'sed -n "${n},$((n+9))p" terraform-apply.py',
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

_ENV = "env={'GIT_CONFIG_NOSYSTEM': '1'}"
_LOG = ("import subprocess",
        "r = subprocess.run(['/usr/bin/git', 'rev-list', '--oneline', '-5',"
        " 'HEAD', '--', 'terraform'], " + _ENV + ","
        " capture_output=True, text=True)",
        "print(r.stdout)")

GIT_ALLOWED = {
    "rev-list": _py(*_LOG),
    "cat-file-path": _py(
        "import subprocess",
        "print(subprocess.check_output(['/usr/bin/git', 'cat-file', '-p',"
        " 'HEAD:terraform-apply.md'], " + _ENV + ", text=True))"),
    "ls-tree": _py(
        "import subprocess",
        "print(subprocess.run(['/usr/bin/git', 'ls-tree', '--name-only',"
        " 'HEAD', '--', 'terraform'], " + _ENV + ","
        " capture_output=True, text=True).stdout)"),
    "literal-loop": _py(
        "import subprocess",
        "for ref in ['HEAD', 'origin/main']:",
        "    print(subprocess.run(['/usr/bin/git', 'rev-parse', ref, '--',"
        " 'terraform'], " + _ENV + ", capture_output=True, text=True).stdout)"),
}

_GITBIN = "'/usr/bin/git'"


def _call(*argv, env=_ENV, extra="", fn="subprocess.run"):
    """One git call written the way the proof accepts it; `env=None` leaves
    the environment out, `extra` adds a keyword."""
    if "--" not in argv:
        argv = argv + ("--", "terraform")   # the word the guard looks for
    words = ", ".join([_GITBIN] + [repr(a) for a in argv])
    tail = ", ".join(x for x in (env, extra) if x)
    return "%s([%s]%s)" % (fn, words, ", " + tail if tail else "")


_OK = _call("rev-list", "HEAD", "--", "terraform")

GIT_REFUSED = {
    "write-subcommand": _py("import subprocess",
                            _call("push", "terraform")),
    "config-subcommand": _py("import subprocess",
                             _call("config", "terraform", "y")),
    "option-off-the-list": _py("import subprocess", _call(
        "rev-list", "--ext-diff", "--", "terraform")),
    "output-option": _py("import subprocess", _call(
        "rev-list", "--output=f", "--", "terraform")),
    "word-may-be-option": _py(
        "import subprocess", "import sys",
        "subprocess.run(['/usr/bin/git', 'rev-list', sys.argv[1], '--',"
        " 'terraform'], " + _ENV + ")"),
    "string-argv": _py(
        "import subprocess", "subprocess.run('git log terraform', shell=True)"),
    "other-program": _py(
        "import subprocess", "subprocess.run(['ls', 'terraform'])"),
    "shell-key": _py("import subprocess", _call(
        "rev-list", "HEAD", extra="shell=True")),
    "file-write": _py("import subprocess", _OK,
                      "open('out', 'w').write('x')"),
    "environment": _py("import subprocess", "import os",
                       "os.environ['GIT_EXTERNAL_DIFF'] = 'x'", _OK),
    "popen": _py("import subprocess", _call(
        "rev-list", "HEAD", fn="subprocess.Popen")),
    "subprocess-alias": _py("import subprocess as sp", _call(
        "rev-list", "HEAD", fn="sp.run")),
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


# --- round 2 (Codex r1 on #888): controls chosen from what the code treats
# differently. Each REFUSED row was allowed by the round 1 code. ----------------

_G = 'n=$(%s | cut -d: -f1); '
_SED = 'sed -n "${n},$((n+45))p" terraform-apply.py'

_GREP_N = 'grep -n "x" terraform-apply.py'
_PROVED = _G % _GREP_N          # `n=$(grep -n ... | cut -d: -f1); `
_PROVED_BARE = _PROVED[:-2]     # the same without the `; `

SED2_REFUSED = {
    # git show with an output option, and with a second revision word
    "git-show-output-option":
        _G % 'git show --output=x HEAD | grep -n "x"' + _SED,
    "git-show-two-words":
        _G % 'git show HEAD HEAD~1 | grep -n "x"' + _SED,
    "git-show-var-word":
        'r=--output=x; ' + _G % 'git show $r | grep -n "x"' + _SED,
    # an arithmetic operand the line never proves numeric
    "arith-operand-unset":
        _PROVED + 'sed -n "${n},$((m+45))p" terraform-apply.py',
    "arith-operand-from-cat":
        'm=$(cat terraform-apply.md); ' + _PROVED
        + 'sed -n "${n},$((m+45))p" terraform-apply.py',
    "arith-assignment-operand-unproved":
        'm=$(cat terraform-apply.md); n=$((m+1)); ' + _SED,
    "arith-assignment-self": _PROVED + 'n=$((n+1)); ' + _SED,
    # the assignment does not run before the sed, or not always
    "assignment-after-sed": _SED + '; ' + _PROVED_BARE,
    "assignment-skipped-by-and": 'false && ' + _PROVED + _SED,
    "assignment-skipped-by-or": 'true || ' + _PROVED + _SED,
    "assignment-in-block": 'if false; then ' + _PROVED + 'fi; ' + _SED,
    "assignment-in-pipeline": _PROVED_BARE + ' | cat; ' + _SED,
    "assignment-in-background": _PROVED_BARE + ' & ' + _SED,
    # a quoted positional or array expansion is several words
    "grep-pattern-positional": _G % 'grep -n "$@" terraform-apply.py' + _SED,
    "grep-pattern-array": _G % 'grep -n "${a[@]}" terraform-apply.py' + _SED,
    "grep-pattern-prefix-positional":
        _G % 'grep -n "x$@" terraform-apply.py' + _SED,
    "grep-file-positional": _G % 'grep -n "x" "$@"' + _SED,
    # a bare name the line makes something else
    "grep-is-a-function": 'grep() { echo 1; }; ' + _PROVED + _SED,
    "grep-is-hashed": 'hash -p /tmp/x grep; ' + _PROVED + _SED,
    "grep-is-an-alias": 'alias grep=x; ' + _PROVED + _SED,
    # the sed call is more than `-n SCRIPT FILE`
    "sed-in-place": _PROVED + 'sed -n -i "${n},$((n+1))p" terraform-apply.py',
    "sed-separate": _PROVED + 'sed -n -s "${n},$((n+1))p" terraform-apply.py',
    "sed-file-from-variable":
        _PROVED + 'f=terraform-apply.py; sed -n "${n},$((n+1))p" "$f"',
    "sed-file-positional": _PROVED + 'sed -n "${n},$((n+1))p" "$@"',
    "sed-no-n": _PROVED + 'sed "${n},$((n+1))p" terraform-apply.py',
}


@pytest.mark.parametrize("name", sorted(SED2_REFUSED))
def test_round2_sed_shapes_that_are_not_proved_are_refused(name):
    assert _rules(SED2_REFUSED[name]) != [], SED2_REFUSED[name]


def _git(*argv, head="python3 -I - <<'EOF'", pre=""):
    return pre + _py("import subprocess", _call(*argv), head=head)


PY2_REFUSED = {
    # a call that does not switch off the helper or the index write
    "status-writes-index": _git("status", "--porcelain", "--", "terraform"),
    "status-no-fsmonitor-off": _git("--no-optional-locks", "status", "--",
                                    "terraform"),
    "status-no-quiet-index": _git("-c", "core.fsmonitor=false", "status", "--",
                                  "terraform"),
    "fsmonitor-switched-on": _git("--no-optional-locks", "-c",
                                  "core.fsmonitor=true", "status", "--",
                                  "terraform"),
    "diff-no-textconv-off": _git("--no-optional-locks", "-c",
                                 "core.fsmonitor=false", "diff",
                                 "--no-ext-diff", "--", "terraform"),
    "diff-no-ext-diff-off": _git("--no-optional-locks", "-c",
                                 "core.fsmonitor=false", "diff",
                                 "--no-textconv", "--", "terraform"),
    "show-no-textconv-off": _git("show", "HEAD:terraform-apply.md"),
    "log-textconv-flag-only-after-paths": _git("log", "--", "terraform",
                                               "--no-textconv"),
    "blame-is-off-the-list": _git("blame", "--no-textconv", "--",
                                  "terraform"),
    "format-runs-gpg": _git("log", "--no-textconv", "--format=%GG", "--",
                            "terraform"),
    "format-placeholder-call": _git("log", "--no-textconv",
                                    "--pretty=%(trailers)", "--", "terraform"),
    # the line changes how `git` is found or what it inherits
    "path-changed": _git("rev-list", "HEAD", "--", "terraform",
                         pre="PATH=/tmp:$PATH "),
    "git-env-assigned": _git("rev-list", "HEAD", "--", "terraform",
                             pre="GIT_EXTERNAL_DIFF=x "),
    "home-assigned": _git("rev-list", "HEAD", "--", "terraform",
                          pre="HOME=/tmp "),
    "git-hashed": "hash -p /tmp/x git\n" + _git("rev-list", "HEAD", "--", "terraform"),
    "git-aliased": "alias git=x\n" + _git("rev-list", "HEAD", "--", "terraform"),
    "env-exported": "export GIT_DIR=x\n" + _git("rev-list", "HEAD", "--", "terraform"),
    # an empty loop value lets the suffix decide
    "empty-loop-value-prefix": _py(
        "import subprocess",
        "for ref in ['', 'HEAD']:",
        "    subprocess.run(['git', 'rev-parse', ref + '--output=f', '--',"
        " 'terraform'])"),
    "empty-loop-value-word": _py(
        "import subprocess",
        "for ref in ['', 'HEAD']:",
        "    subprocess.run(['git', 'rev-parse', ref, '--', 'terraform'])"),
    # a file change or an environment read next to the call
    "path-unlink": _py(
        "import subprocess", "from pathlib import Path",
        "subprocess.run(['git', 'rev-parse', 'HEAD', '--', 'terraform'])",
        "Path('x').unlink()"),
    "path-rmdir": _py(
        "import subprocess", "from pathlib import Path",
        "subprocess.run(['git', 'rev-parse', 'HEAD', '--', 'terraform'])",
        "Path('x').rmdir()"),
    "path-chmod": _py(
        "import subprocess", "from pathlib import Path",
        "subprocess.run(['git', 'rev-parse', 'HEAD', '--', 'terraform'])",
        "Path('x').chmod(0)"),
    "os-getenv": _py(
        "import subprocess", "import os",
        "print(os.getenv('HOME'))",
        "subprocess.run(['git', 'rev-parse', 'HEAD', '--', 'terraform'])"),
}


@pytest.mark.parametrize("name", sorted(PY2_REFUSED))
def test_round2_git_shapes_that_are_not_proved_are_refused(name):
    assert _rules(PY2_REFUSED[name]) != [], PY2_REFUSED[name]


def test_round2_the_loop_allowlist_still_takes_a_written_out_literal():
    assert crew_pyinert.provably_git_reads("\n".join((
        "import subprocess",
        "for ref in ['HEAD', 'origin/main']:",
        "    subprocess.run(['/usr/bin/git', 'rev-parse', ref + '~1', '--', 'x'],"
        " " + _ENV + ")")))
    assert not crew_pyinert.provably_git_reads("\n".join((
        "import subprocess",
        "for ref in ['', 'HEAD']:",
        "    subprocess.run(['/usr/bin/git', 'rev-parse', ref + '--x', '--', 'x'],"
        " " + _ENV + ")")))


# The reader lets a line it can read cleanly through whatever the sed script
# is (a limit of the guard that predates this change), so the proof itself is
# asked directly for the shapes the scan cannot tell apart.
@pytest.mark.parametrize("line", [
    _PROVED_BARE + ' true; ' + _SED,                       # env-only prefix
    _SED + '; ' + _PROVED_BARE,                            # after the sed
    'n=12 echo; ' + _SED,
    'n=12; sed -n "${n},$((m+45))p" terraform-apply.py',   # unproved operand
])
def test_round2_the_numbered_range_proof_refuses(line):
    assert not crew_guards._numbered_range(
        '"${n},$((n+45))p"' if "$((m" not in line else '"${n},$((m+45))p"',
        crew_guards._Line(line, line), {})


def test_round2_the_numbered_range_proof_still_accepts_the_allowed_forms():
    for line in SED_ALLOWED.values():
        raw = line.split("sed -n ")[1].split(" ")[0]
        assert crew_guards._numbered_range(
            raw, crew_guards._Line(line, line), {}), line


@pytest.mark.parametrize("pre", ["PATH=/tmp:$PATH ", "GIT_EXTERNAL_DIFF=x ",
                                 "HOME=/tmp ", "export GIT_DIR=x\n",
                                 "hash -p /tmp/x git\n", "alias git=x\n"])
def test_round2_the_same_call_is_allowed_without_the_environment_change(pre):
    call = ("rev-list", "HEAD", "--", "terraform")
    assert _rules(_git(*call)) == []
    assert _rules(_git(*call, pre=pre)) != [], pre


# --- round 3 (Codex r2 on #888): the three highs. Each REFUSED row below was
# allowed by the round 2 code (4 of them with the old `git` word and call
# shape); each is paired with its accepted baseline, one property changed. ---

ROUND3_BASELINE = _py("import subprocess", _OK)


def test_round3_the_baseline_is_allowed():
    assert _rules(ROUND3_BASELINE) == []


def _swap(old, new):
    assert old in ROUND3_BASELINE
    return ROUND3_BASELINE.replace(old, new)


ROUND3_PY_REFUSED = {
    # high 1: configured helpers and signature checking are reachable
    "diff-runs-clean-filters": _git(
        "--no-optional-locks", "-c", "core.fsmonitor=false", "diff",
        "--no-textconv", "--no-ext-diff", "--", "terraform"),
    "log-runs-signature-check": _git("log", "--no-textconv", "HEAD"),
    "show-runs-signature-check": _git("show", "--no-textconv", "HEAD"),
    "named-pretty-format-hides-signature": _git(
        "log", "--no-textconv", "--pretty=short", "HEAD"),
    "status-runs-filters": _git(
        "--no-optional-locks", "-c", "core.fsmonitor=false", "status",
        "--porcelain"),
    "ls-files-runs-filters": _git(
        "--no-optional-locks", "-c", "core.fsmonitor=false", "ls-files", "-m"),
    "rev-list-format-option": _git("rev-list", "--format=%an", "HEAD"),
    # high 3: executable identity, repository and inherited state
    "bare-git-word": _swap("'/usr/bin/git'", "'git'"),
    "other-git-path": _swap("'/usr/bin/git'", "'/tmp/git'"),
    "other-repository": _swap("'rev-list'", "'-C', '/other', 'rev-list'"),
    "git-dir-option": _swap("'rev-list'", "'--git-dir=/other', 'rev-list'"),
    "cwd-key": _swap(_ENV, _ENV + ", cwd='/other'"),
    "no-environment": _swap(_ENV, "check=True"),
    "inherited-environment": _swap(_ENV, "env=os.environ"),
    "environment-adds-variable": _swap(
        "{'GIT_CONFIG_NOSYSTEM': '1'}",
        "{'GIT_CONFIG_NOSYSTEM': '1', 'GIT_DIR': '/other'}"),
    "environment-other-value": _swap("'1'}", "'0'}"),
    "environment-is-a-name": _swap(_ENV, "env=dict()"),
}


@pytest.mark.parametrize("name", sorted(ROUND3_PY_REFUSED))
def test_round3_git_shapes_off_the_narrowed_list_are_refused(name):
    line = ROUND3_PY_REFUSED[name]
    assert line is not None and line != ROUND3_BASELINE, name
    assert "terraformApply" in _rules(line), (name, _rules(line))
    body = "\n".join(line.split("\n")[1:-1])
    assert not crew_pyinert.provably_git_reads(body), name


def test_round3_the_git_producer_is_gone_from_the_sed_range():
    line = ('n=$(git show HEAD:f.py | grep -n "def main" | cut -d: -f1); '
            'sed -n "${n},$((n+9))p" terraform-apply.py')
    assert "terraformApply" in _rules(line)
    assert _rules(SED_ALLOWED["grep-n-line-number"]) == []


# The exact shapes the round 2 code ACCEPTED (bare `git`, no environment):
# the failing controls for the three highs. Each is allowed by 04ba5591f.
_QUIET = ("--no-optional-locks", "-c", "core.fsmonitor=false")
ROUND2_ACCEPTED_SHAPES = {
    "log-no-textconv": ("log", "--no-textconv", "--oneline", "-5", "HEAD"),
    "show-no-textconv": ("show", "--no-textconv", "HEAD"),
    "log-named-pretty": ("log", "--no-textconv", "--pretty=short", "HEAD"),
    "log-custom-format": ("log", "--no-textconv", "--format=%an", "HEAD"),
    "diff-both-switches": _QUIET + ("diff", "--no-textconv", "--no-ext-diff"),
    "status": _QUIET + ("status", "--porcelain"),
    "ls-files": _QUIET + ("ls-files", "-m"),
    "other-repository": ("-C", "/other", "rev-list", "HEAD"),
    "bare-git-rev-parse": ("rev-parse", "HEAD"),
}


@pytest.mark.parametrize("name", sorted(ROUND2_ACCEPTED_SHAPES))
def test_round3_what_round2_accepted_is_refused(name):
    argv = ROUND2_ACCEPTED_SHAPES[name] + ("--", "terraform")
    code = "subprocess.run(%r, capture_output=True)" % (["git", *argv],)
    assert "terraformApply" in _rules(_py("import subprocess", code)), name
