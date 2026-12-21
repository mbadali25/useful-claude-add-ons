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


# Round 6 (Codex r5 on #888) empties `crew_pyinert._GIT_READS`: each of the
# round 5 subcommands can start a lazy fetch in a partial clone. The rest of
# the git proof (argv, environment, prefix, options, runners, writes) is still
# what a subcommand put back on the list would pass through, so the rounds 1
# to 5 tests below run it against the five non-`cat-file` subcommands patched
# in. The round 6 tests (named `test_round6_*`) see the real, empty list.
_TEST_READS = frozenset((
    "for-each-ref", "ls-tree", "merge-base", "rev-list", "rev-parse"))


@pytest.fixture(autouse=True)
def _vouched_for_the_proof_tests(request, monkeypatch):
    if not request.node.name.startswith("test_round6_"):
        monkeypatch.setattr(crew_pyinert, "_GIT_READS", _TEST_READS)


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

_ENV = "env={'GIT_CONFIG_NOSYSTEM': '1', 'GIT_NO_LAZY_FETCH': '1'}"
_PFX = ("'--no-pager', '--no-optional-locks', '-c', 'core.fsmonitor=false', "
        "'-c', 'core.useReplaceRefs=false', ")
_SHA = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
_LOG = ("import subprocess",
        "r = subprocess.run(['/usr/bin/git', " + _PFX + "'rev-list', '--oneline', '-5',"
        " 'HEAD', '--', 'terraform'], " + _ENV + ","
        " capture_output=True, text=True)",
        "print(r.stdout)")

GIT_ALLOWED = {
    "rev-list": _py(*_LOG),
    "ls-tree": _py(
        "import subprocess",
        "print(subprocess.run(['/usr/bin/git', " + _PFX + "'ls-tree', '--name-only',"
        " 'HEAD', '--', 'terraform'], " + _ENV + ","
        " capture_output=True, text=True).stdout)"),
    "literal-loop": _py(
        "import subprocess",
        "for ref in ['HEAD', 'origin/main']:",
        "    print(subprocess.run(['/usr/bin/git', " + _PFX + "'rev-parse', ref, '--',"
        " 'terraform'], " + _ENV + ", capture_output=True, text=True).stdout)"),
}

_GITBIN = "'/usr/bin/git'"


_PREFIX = ("--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false",
           "-c", "core.useReplaceRefs=false")


def _call(*argv, env=_ENV, extra="capture_output=True", fn="subprocess.run",
          raw=False):
    """One git call written the way the proof accepts it (the fixed global
    options first, stdout captured); `raw=True` writes `argv` as given,
    `env=None` leaves the environment out, `extra` adds a keyword."""
    if "--" not in argv and argv[0] != "cat-file":   # cat-file takes no `--`
        argv = argv + ("--", "terraform")   # the word the guard looks for
    if not raw:
        argv = _PREFIX + argv
    words = ", ".join([_GITBIN] + [repr(a) for a in argv])
    tail = ", ".join(x for x in (env, extra) if x)
    sep = ", " + tail if tail else ""
    return f"{fn}([{words}]{sep})"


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


def _git(*argv, head="python3 -I - <<'EOF'", pre="", raw=False):
    return pre + _py("import subprocess", _call(*argv, raw=raw), head=head)


PY2_REFUSED = {
    # a call that does not switch off the helper or the index write
    "status-writes-index": _git("status", "--porcelain", "--", "terraform"),
    "status-no-fsmonitor-off": _git("--no-optional-locks", "status", "--",
                                    "terraform", raw=True),
    "status-no-quiet-index": _git("-c", "core.fsmonitor=false", "status", "--",
                                  "terraform", raw=True),
    "fsmonitor-switched-on": _git("--no-optional-locks", "-c",
                                  "core.fsmonitor=true", "status", "--",
                                  "terraform", raw=True),
    "diff-no-textconv-off": _git("--no-optional-locks", "-c",
                                 "core.fsmonitor=false", "diff",
                                 "--no-ext-diff", "--", "terraform", raw=True),
    "diff-no-ext-diff-off": _git("--no-optional-locks", "-c",
                                 "core.fsmonitor=false", "diff",
                                 "--no-textconv", "--", "terraform", raw=True),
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
        "    subprocess.run(['/usr/bin/git', " + _PFX + "'rev-parse', ref + '~1',"
        " '--', 'x'], " + _ENV + ", capture_output=True)")))
    assert not crew_pyinert.provably_git_reads("\n".join((
        "import subprocess",
        "for ref in ['', 'HEAD']:",
        "    subprocess.run(['/usr/bin/git', " + _PFX + "'rev-parse', ref + '--x',"
        " '--', 'x'], " + _ENV + ", capture_output=True)")))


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
        "diff", "--no-textconv", "--no-ext-diff", "--", "terraform"),
    "log-runs-signature-check": _git("log", "--no-textconv", "HEAD"),
    "show-runs-signature-check": _git("show", "--no-textconv", "HEAD"),
    "named-pretty-format-hides-signature": _git(
        "log", "--no-textconv", "--pretty=short", "HEAD"),
    "status-runs-filters": _git("status", "--porcelain"),
    "ls-files-runs-filters": _git("ls-files", "-m"),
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
        "'GIT_NO_LAZY_FETCH': '1'}",
        "'GIT_NO_LAZY_FETCH': '1', 'GIT_DIR': '/other'}"),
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
    code = f"subprocess.run({['git', *argv]!r}, capture_output=True)"
    assert "terraformApply" in _rules(_py("import subprocess", code)), name


# --- round 4 (Codex r3 on #888): pager, file-system monitor on object
# operands, the working directory, and the test gaps. Each REFUSED row is
# paired with the accepted baseline (ROUND3_BASELINE, one property changed);
# ROUND4_OLD_ACCEPTED are the shapes the round 3 code ACCEPTED (d2fa630c). ---

_SHA = "a" * 40
def _git_note(*argv):
    """A git call whose text still names `terraform` (a comment), for the
    bare-id forms that carry no path: without a word the guard looks for, an
    accepted call and a refused call would both scan clean."""
    return _py("import subprocess", _call(*argv), "# terraform")


_CAT = ("cat-file", "-p", _SHA + ":terraform-apply.md")
ROUND4_ACCEPTED = {
    "rev-list-pipe": _git("rev-list", "HEAD", "--", "terraform"),
    "stdout-pipe": _py("import subprocess", _call(
        "rev-list", "HEAD", extra="stdout=subprocess.PIPE")),
    "env-with-spaces": _py("import subprocess", _OK.replace("env=", "env = ")),
}

ROUND4_REFUSED = {
    # high 1: a configured pager (stdout inherited) and missing options
    "stdout-inherited": _py("import subprocess", _call(
        "rev-list", "HEAD", extra="")),
    "capture-output-false": _py("import subprocess", _call(
        "rev-list", "HEAD", extra="capture_output=False")),
    "stdout-devnull-not-pipe": _py("import subprocess", _call(
        "rev-list", "HEAD", extra="stdout=subprocess.DEVNULL")),
    "no-pager-missing": _swap("'--no-pager', ", ""),
    "no-optional-locks-missing": _swap("'--no-optional-locks', ", ""),
    "fsmonitor-off-missing": _swap("'-c', 'core.fsmonitor=false', ", ""),
    "fsmonitor-on": _swap("core.fsmonitor=false", "core.fsmonitor=true"),
    "pager-config-instead-of-no-pager": _swap(
        "'--no-pager'", "'-c', 'core.pager=cat'"),
    "options-out-of-order": _swap(
        "'--no-pager', '--no-optional-locks'",
        "'--no-optional-locks', '--no-pager'"),
    # high 2: object operands that resolve through the index
    "cat-file-ref": _git("cat-file", "-p", "HEAD:terraform-apply.md"),
    "cat-file-index-path": _git("cat-file", "-p", ":terraform-apply.md"),
    "cat-file-stage-path": _git("cat-file", "-p", ":0:terraform-apply.md"),
    "cat-file-short-id": _git("cat-file", "-p", "aaaaaaa:terraform-apply.md"),
    "cat-file-upper-id": _git("cat-file", "-p", "A" * 40 + ":terraform"),
    "cat-file-relative-path": _git("cat-file", "-p", _SHA + ":./terraform"),
    "cat-file-name": _git("cat-file", "-p", "refs/heads/terraform"),
    "cat-file-two-words": _git_note("cat-file", "-p", _SHA, _SHA),
    "cat-file-ref-bare": _git_note("cat-file", "-t", "HEAD"),
    "cat-file-batch": _git("cat-file", "--batch", _SHA + ":terraform"),
    "cat-file-computed": _py(
        "import subprocess", "import sys",
        _call("cat-file", "-p", "sys.argv[1]").replace(
            "'sys.argv[1]'", "sys.argv[1] + ':terraform'")),
    # medium: the repository comes from the working directory
    "cd-before-the-python": "cd docs && " + ROUND3_BASELINE,
    "cd-on-an-earlier-line": "cd docs\n" + ROUND3_BASELINE,
    "pushd-before-the-python": "pushd docs\n" + ROUND3_BASELINE,
}

# The round 3 code accepted each of these; each is refused now.
_OLD_ENV = "env={'GIT_CONFIG_NOSYSTEM': '1', 'GIT_NO_LAZY_FETCH': '1'}"
ROUND4_OLD_ACCEPTED = {
    "old-inherited-stdout": _py("import subprocess", _call(
        "rev-list", "HEAD", raw=True, extra="")),
    "old-cat-file-ref": _py("import subprocess", _call(
        "cat-file", "-p", "HEAD:terraform-apply.md", raw=True,
        extra="capture_output=True")),
}


def test_round4_the_baseline_and_accepted_shapes_are_allowed():
    for name, line in ROUND4_ACCEPTED.items():
        assert _rules(line) == [], (name, _rules(line))


@pytest.mark.parametrize("name", sorted(ROUND4_REFUSED))
def test_round4_shapes_that_are_not_proved_are_refused(name):
    line = ROUND4_REFUSED[name]
    assert line != ROUND3_BASELINE, name
    assert "terraformApply" in _rules(line), (name, _rules(line))


@pytest.mark.parametrize("name", sorted(ROUND4_OLD_ACCEPTED))
def test_round4_what_round3_accepted_is_refused(name):
    assert "terraformApply" in _rules(ROUND4_OLD_ACCEPTED[name]), name


@pytest.mark.parametrize("sub", ["diff", "ls-files", "status", "log", "show"])
def test_round4_a_subcommand_off_the_list_is_refused_at_the_subcommand(sub):
    # the call is otherwise complete (fixed options, captured stdout), so only
    # the allowlist can refuse it: putting the word back on `_GIT_READS` makes
    # this red. The paired baseline (rev-list) is accepted above.
    assert sub not in crew_pyinert._GIT_READS
    assert "terraformApply" in _rules(_git(sub, "--", "terraform")), sub
    body = "\n".join(_git(sub, "--", "terraform").split("\n")[1:-1])
    assert not crew_pyinert.provably_git_reads(body)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(crew_pyinert, "_GIT_READS",
                   crew_pyinert._GIT_READS | {sub})
        assert crew_pyinert.provably_git_reads(body), sub


@pytest.mark.parametrize("line", ["cd docs && python3 -I - <<'EOF'",
                                  "pushd docs; python3 -I - <<'EOF'",
                                  "python3 -I - <<'EOF'\ncd docs"])
def test_round4_a_directory_change_on_the_line_is_not_vouched_for(line):
    assert not crew_guards._git_env_clean(line)
    assert crew_guards._git_env_clean("python3 -I - <<'EOF'")


def test_round4_spaces_around_env_equals_do_not_trigger_the_env_word():
    code = "python3 -I - <<< \"import subprocess; r = run(env = {'a': 1})\""
    assert crew_guards._git_env_clean(code)
    assert not crew_guards._git_env_clean("env GIT_DIR=x python3 -I -")
    assert not crew_guards._git_env_clean("env python3 -I -")


# --- round 5 (Codex r4 on #888): lazy fetch, the sed proof, call/check_call,
# the operand count. Each REFUSED row is paired with the accepted baseline
# (ROUND3_BASELINE / ROUND4_ACCEPTED, one property changed). ---

ROUND5_REFUSED = {
    # high 1: a missing object starts a lazy fetch in a partial clone
    "no-lazy-fetch-variable-missing": _swap(
        ", 'GIT_NO_LAZY_FETCH': '1'", ""),
    "no-lazy-fetch-variable-off": _swap(
        "'GIT_NO_LAZY_FETCH': '1'", "'GIT_NO_LAZY_FETCH': '0'"),
    "replace-refs-option-missing": _swap(
        "'-c', 'core.useReplaceRefs=false', ", ""),
    "replace-refs-on": _swap("core.useReplaceRefs=false",
                             "core.useReplaceRefs=true"),
    # cheap: call and check_call never read the pipe
    # (round 6: `stdout=subprocess.PIPE`, the shape round 4 accepted for
    # these runners; `capture_output=True` makes `call` raise before git runs)
    "call-with-a-pipe": _py("import subprocess", _call(
        "rev-list", "HEAD", fn="subprocess.call",
        extra="stdout=subprocess.PIPE")),
    "check-call-with-a-pipe": _py("import subprocess", _call(
        "rev-list", "HEAD", fn="subprocess.check_call",
        extra="stdout=subprocess.PIPE")),
    # cheap: exactly one cat-file operand
    "cat-file-no-operand": _git_note("cat-file", "-p"),
    "cat-file-two-bare-ids": _git_note("cat-file", "-p", _SHA, _SHA),
}


def test_round5_the_baselines_stay_allowed():
    assert _rules(ROUND3_BASELINE) == []
    assert _rules(ROUND4_ACCEPTED["stdout-pipe"]) == []


@pytest.mark.parametrize("name", sorted(ROUND5_REFUSED))
def test_round5_shapes_that_are_not_proved_are_refused(name):
    line = ROUND5_REFUSED[name]
    assert line != ROUND3_BASELINE, name
    assert "terraformApply" in _rules(line), (name, _rules(line))
    body = "\n".join(line.split("\n")[1:-1])
    assert not crew_pyinert.provably_git_reads(body), name


_N45 = 'sed -n "${n},$((n+45))p" terraform-apply.py'
ROUND5_SED_REFUSED = {
    # high 2: a wrapped `printf -v` with the name attached sets the value
    "wrapped-printf-attached-name":
        "n=12; command printf -vn abc; " + _N45,
    "wrapped-printf-separate-name":
        "n=12; builtin printf -v n abc; " + _N45,
    # high 2: a newline after `&&` / `||` / a pipe is still conditional
    "assignment-after-and-newline": "false &&\nn=12\n" + _N45,
    "assignment-after-or-newline": "true ||\nn=12\n" + _N45,
    "assignment-after-pipe-newline": "echo x |\nn=12\n" + _N45,
}


@pytest.mark.parametrize("name", sorted(ROUND5_SED_REFUSED))
def test_round5_the_sed_proof_refuses_what_it_cannot_prove(name):
    line = ROUND5_SED_REFUSED[name]
    assert not crew_guards._numbered_range(
        '"${n},$((n+45))p"', crew_guards._Line(line, line), {}), name


def test_round5_the_sed_proof_still_accepts_the_plain_assignment():
    for line in ("n=12; " + _N45, "n=12\n" + _N45, "true && x=1; n=12; " + _N45):
        assert crew_guards._numbered_range(
            '"${n},$((n+45))p"', crew_guards._Line(line, line), {}), line
    # a newline after `;` is not an operator
    assert _rules("n=12;\n" + _N45) == []


def test_round5_the_splitter_keeps_the_operator_over_a_newline():
    splitter = crew_guards._CommandSplitter("a &&\n\nb\nc ||\nd")
    splitter.split()
    assert [m["before"] for m in splitter.metas] == [None, "&&", "\n", "||"]


def test_round5_the_range_runs_the_normal_sed_script_check(monkeypatch):
    line = "n=12; " + _N45
    raw = '"${n},$((n+45))p"'
    assert crew_guards._numbered_range(raw, crew_guards._Line(line, line), {})
    monkeypatch.setattr(crew_guards, "_sed_runs", lambda _script: True)
    assert not crew_guards._numbered_range(
        raw, crew_guards._Line(line, line), {})


# --- round 6 (Codex r5 on #888): the duplicate environment key, lazy fetch on
# every subcommand, an expanded `printf` option, the redirection-only command
# and the call/check_call fixtures. Each control is red on a9a35cf6. ---

# The shapes round 5 accepted, one per subcommand it vouched for; each can
# start a lazy fetch in a partial clone (see `crew_pyinert._GIT_READS`).
ROUND6_FORMER_READS = {
    "cat-file": _git_note("cat-file", "-t", _SHA),
    "cat-file-path": _git("cat-file", "-p", _SHA + ":terraform-apply.md"),
    "for-each-ref": _git("for-each-ref", "refs/heads/terraform"),
    "ls-tree": _git("ls-tree", "--name-only", "HEAD", "--", "terraform"),
    "merge-base": _git("merge-base", "HEAD", "origin/main", "--",
                       "terraform"),
    "rev-list": ROUND3_BASELINE,
    "rev-parse": _git("rev-parse", "HEAD~1", "--", "terraform"),
}


def test_round6_no_git_subcommand_is_vouched_for():
    assert crew_pyinert._GIT_READS == frozenset()


@pytest.mark.parametrize("name", sorted(ROUND6_FORMER_READS))
def test_round6_a_former_read_is_refused(name):
    line = ROUND6_FORMER_READS[name]
    body = "\n".join(line.split("\n")[1:-1])
    assert not crew_pyinert.provably_git_reads(body), name
    assert "terraformApply" in _rules(line), (name, _rules(line))


@pytest.mark.parametrize("name", sorted(ROUND6_FORMER_READS))
def test_round6_only_the_empty_list_refuses_a_former_read(name, monkeypatch):
    # the paired baseline: the same call passes once its subcommand is back on
    # the list, so the refusal above is the allowlist and nothing else
    line = ROUND6_FORMER_READS[name]
    sub = name.split("-path")[0]
    body = "\n".join(line.split("\n")[1:-1])
    monkeypatch.setattr(crew_pyinert, "_GIT_READS", frozenset((sub,)))
    if sub != "cat-file":   # round 6 also drops the cat-file operand rules
        assert crew_pyinert.provably_git_reads(body), name


_KEYS = ("GIT_CONFIG_NOSYSTEM", "GIT_NO_LAZY_FETCH")
ROUND6_ENV_REFUSED = {
    "duplicate-first-key": "{'GIT_CONFIG_NOSYSTEM': '1', "
                           "'GIT_CONFIG_NOSYSTEM': '1'}",
    "duplicate-second-key": "{'GIT_NO_LAZY_FETCH': '1', "
                            "'GIT_NO_LAZY_FETCH': '1'}",
    "duplicate-and-both": "{'GIT_CONFIG_NOSYSTEM': '1', "
                          "'GIT_NO_LAZY_FETCH': '1', 'GIT_NO_LAZY_FETCH': '1'}",
    "key-is-a-number": "{1: '1', 'GIT_NO_LAZY_FETCH': '1'}",
}


@pytest.mark.parametrize("name", sorted(ROUND6_ENV_REFUSED))
def test_round6_the_environment_must_name_each_key_once(name, monkeypatch):
    import ast   # pylint: disable=import-outside-toplevel
    literal = ROUND6_ENV_REFUSED[name]
    assert not crew_pyinert._env_is_clean(ast.parse(literal, mode="eval").body)
    good = "{'GIT_CONFIG_NOSYSTEM': '1', 'GIT_NO_LAZY_FETCH': '1'}"
    assert crew_pyinert._env_is_clean(ast.parse(good, mode="eval").body)
    # and through the whole proof, with a subcommand on the list
    monkeypatch.setattr(crew_pyinert, "_GIT_READS", _TEST_READS)
    body = "\n".join(ROUND3_BASELINE.split("\n")[1:-1])
    assert crew_pyinert.provably_git_reads(body)
    assert not crew_pyinert.provably_git_reads(
        body.replace(_ENV, "env=" + literal)), name


ROUND6_SED_REFUSED = {
    # high 3: the option reaches printf through an expansion or quotes
    "expanded-option-wrapped":
        "n=12; opt=-vn; command printf \"$opt\" abc; " + _N45,
    "expanded-option": "n=12; opt=-vn; printf \"$opt\" abc; " + _N45,
    "expanded-option-unquoted": "n=12; opt=-vn; printf $opt abc; " + _N45,
    "substituted-option": "n=12; printf $(echo -vn) abc; " + _N45,
    "quote-built-option": "n=12; printf -\"\"vn abc; " + _N45,
    "quote-built-name": "n=12; printf -v \"n\" abc; " + _N45,
    # a command word made at run time may be printf
    "command-word-from-variable": "n=12; p=printf; $p -vn abc; " + _N45,
    "wrapped-command-word": "n=12; p=printf; command \"$p\" -vn abc; " + _N45,
}


@pytest.mark.parametrize("name", sorted(ROUND6_SED_REFUSED))
def test_round6_the_sed_proof_refuses_a_printf_it_cannot_read(name):
    line = ROUND6_SED_REFUSED[name]
    assert not crew_guards._numbered_range(
        '"${n},$((n+45))p"', crew_guards._Line(line, line), {}), name
    assert crew_guards.command_word_names_tool(line) is not None, name


def test_round6_the_sed_proof_still_accepts_a_plain_printf():
    for line in ("n=12; printf abc; " + _N45, "n=12; " + _N45):
        assert crew_guards._numbered_range(
            '"${n},$((n+45))p"', crew_guards._Line(line, line), {}), line
        assert crew_guards.command_word_names_tool(line) is None, line


def test_round6_a_redirection_only_command_ends_at_the_newline():
    line = "true && </dev/null\nn=12\n" + _N45
    assert crew_guards._numbered_range(
        '"${n},$((n+45))p"', crew_guards._Line(line, line), {})
    assert crew_guards.command_word_names_tool(line) is None
    splitter = crew_guards._CommandSplitter("true && </dev/null\nn=12")
    splitter.split()
    assert [m["before"] for m in splitter.metas] == [None, "\n"]
    # the operator over a newline with no command between is still carried
    assert crew_guards.command_word_names_tool(
        "false &&\n\nn=12\n" + _N45) is not None


@pytest.mark.parametrize("fn", ["call", "check_call"])
def test_round6_the_runner_fixtures_use_the_pipe_shape(fn, monkeypatch):
    line = ROUND5_REFUSED[fn.replace("_", "-") + "-with-a-pipe"]
    assert "stdout=subprocess.PIPE" in line and "capture_output" not in line
    body = "\n".join(line.split("\n")[1:-1])
    monkeypatch.setattr(crew_pyinert, "_GIT_READS", _TEST_READS)
    assert not crew_pyinert.provably_git_reads(body)
    # only the runner refuses it: with the runner back on the list it passes
    monkeypatch.setattr(crew_pyinert, "_RUNNERS",
                        crew_pyinert._RUNNERS | {fn})
    assert crew_pyinert.provably_git_reads(body), fn
