"""promote-gate's bound-command grammar, held by a corpus and by real bash.

`_promote_dispatch._bound_grammar` credits a command word held in a variable
(`$p -c '...'`) only when the WHOLE command reads in a small whitelist grammar
(see the comment above `_G_NAME`). A list of the ways bash can rebind a name
was tried twice and was incomplete both times, so this suite checks the rule
two ways:

- by table: every line of `promote_bound_grammar_corpus` that must stay
  could-not-tell does (must-block), every line in the grammar runs
  (must-allow), and the harmless lines the grammar gives up are could-not-tell
  again, as on main (the stated cost);
- by ORACLE: every corpus line `decide` does not block is run in real bash
  beside a stub `gh` (never the real one, no network), and must not run it.
  A line the grammar wrongly accepts is caught by what bash does with it, not
  by what this file expects.

Every verdict is `decide`'s, on the text as the gate's `main` hands it over
(CRs dropped). `promote_false_block_mutations.py` names one mutation per
grammar rule; each must turn a case here red.
"""
import json

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import _promote_dispatch as helper
import crew_fixtures
import promote_bound_grammar_corpus as corpus

DECLARED = {"environments": {
    "dev": {"deploy": ["gh workflow run deploy.yml -f environment=development"]},
    "prod": {"deploy": ["gh workflow run deploy.yml -f environment=production"],
             "requireHuman": True},
}}
_BASH = crew_fixtures.resolve_bash()
_NEEDS_BASH = pytest.mark.skipif(_BASH is None, reason="no MSYS/POSIX bash")


@pytest.fixture(name="declared", autouse=True)
def _declared(tmp_path, monkeypatch):
    (tmp_path / "repo" / ".crew").mkdir(parents=True)
    (tmp_path / "repo" / ".crew" / "verify.json").write_text(
        json.dumps(DECLARED), encoding="utf-8")
    monkeypatch.chdir(tmp_path / "repo")
    monkeypatch.delenv("CREW_MAP_DIRTY", raising=False)
    monkeypatch.delenv("CREW_HEAD_MAP", raising=False)


def _verdict(line):
    """`allow`, `block` or `env` for `line`, as the gate's `main` reads it."""
    try:
        records = helper.decide(line.replace("\r", "").rstrip("\n"), "bash")
    except helper.Block:
        return "block"
    return "env" if records else "allow"


def _grammar(line):
    return helper._bound_grammar(line.replace("\r", "").rstrip("\n"))  # pylint: disable=protected-access


# --- by table ---------------------------------------------------------------

@pytest.mark.parametrize("name", corpus.ALLOW)
def test_a_line_in_the_grammar_runs(name):
    assert _grammar(corpus.ALLOW[name])
    assert _verdict(corpus.ALLOW[name]) == "allow"


@pytest.mark.parametrize("name", corpus.ATTACK)
def test_a_line_outside_the_grammar_stays_could_not_tell(name):
    assert not _grammar(corpus.ATTACK[name])
    assert _verdict(corpus.ATTACK[name]) == "block"


@pytest.mark.parametrize("name", corpus.REOPENED)
def test_a_harmless_line_outside_the_grammar_is_could_not_tell_again(name):
    """The cost of the whitelist: these ran under the first drafts' rule."""
    assert not _grammar(corpus.REOPENED[name])
    assert _verdict(corpus.REOPENED[name]) == "block"


def test_every_generated_variant_stays_could_not_tell():
    generated = corpus.generated()
    assert len(generated) >= 300
    wrong = [line for _name, line in generated
             if _grammar(line) or _verdict(line) != "block"]
    assert not wrong, wrong


@pytest.mark.parametrize("name", corpus.READER_GAPS)
def test_the_grammar_refuses_a_line_the_reader_itself_lets_run(name):
    """Not this rule's allow: the grammar says no to each."""
    assert not _grammar(corpus.READER_GAPS[name])


# Rules that no gh-running line needs on its own, because another rule
# refuses the same text first; each is still a rule, and is held here.
GRAMMAR_REFUSES = {
    "a control character in a quoted argument": "p=python; $p 'a\x01b' $a",
    "a form feed between words": "p=python; $p\x0c$a",
    "a quote left open": "p=python; $p $a 'x",
    "a double quote left open": 'p=python; $p $a "x',
    "a loop left open": "for p in python; do $p $a",
    "a loop with no do": "for p in python; $p $a; done",
    "a loop with no list": "for p in; do $p $a; done",
    "done with a word after it": "for p in python; do $p $a; done x",
    "no variable command at all": "echo one; cd /tmp; ls",
    "a quoted safe command": "p=python; 'echo' one; $p $a",
    "an upper-case name with a meaning of its own": "LINES=python; $LINES $a",
    "a lower-case spelling of a special name": "ifs=python; $ifs $a",
    "an interpreter configuration name": "PYTHONPATH=python; $PYTHONPATH $a",
    "a value that starts with a dash": "p=-python; $p $a",
    "a value with a drive in the middle": "p=x/C:/python; $p $a",
    "an empty value": "p=; $p $a",
    "non-ASCII letters in the name": "p\u00e9=python; $p\u00e9 $a",
    "a non-ASCII digit in the interpreter name": "p=python\u0663; $p $a",
    "a non-breaking space between words": "p=python;\u00a0$p $a",
}


@pytest.mark.parametrize("name", GRAMMAR_REFUSES)
def test_the_grammar_refuses_what_it_does_not_model(name):
    assert not _grammar(GRAMMAR_REFUSES[name])


@pytest.mark.parametrize("name,ok", [
    ("p", False), ("PY", False), ("PYTHON", False), ("NODE", False),
    ("PHP", False), ("python", False), ("_", True), ("IFS", True),
    ("Path", True), ("OLDPWD", True), ("BASH_ENV", True), ("LD_PRELOAD", True),
    ("PYTHONSTARTUP", True), ("COLUMNS", True), ("POSIXLY_CORRECT", True),
])
def test_names_with_a_meaning_of_their_own_are_never_bound(name, ok):
    assert helper._g_special(name) is ok  # pylint: disable=protected-access


@pytest.mark.parametrize("value,ok", [
    ("python", True), ("python3", True), ("python3.12", True), ("py", True),
    ("php", True), ("php8.3", True), ("node", True), ("nodejs", True),
    ("bin/php", True), ("/c/Python313/python.exe", True),
    ("C:/Python313/Python.EXE", True), ("gh", False), ("gh.exe", False),
    ("python/gh", False), ("python gh", False), ("bash", False),
    ("env", False), ("pythonw", False), ("python3x", False), ("python.cmd", False),
    ("python/", False), ("", False), ("$D/python", False), ("~/python", False),
    ("python\n", False), ("ruby", False), ("perl", False),
])
def test_only_a_listed_interpreter_is_a_program(value, ok):
    assert helper._g_program(value) is ok  # pylint: disable=protected-access


# --- by oracle: real bash, a stub gh ----------------------------------------

@pytest.fixture(name="fixture", scope="module")
def _fixture(tmp_path_factory):
    return corpus.build(tmp_path_factory.mktemp("oracle"))


@_NEEDS_BASH
def test_the_oracle_sees_gh_run(fixture):
    """The fixture itself: a stub gh that runs is seen, through the variable
    and through a wrapper, and an interpreter is seen as itself."""
    assert corpus.run(_BASH, fixture, "gh x") == {"GH"}
    assert corpus.run(_BASH, fixture, "p=python; export p=gh; $p $a $b") == {"GH"}
    assert corpus.run(_BASH, fixture, "p=python; $p -V; e''nv $q'' $a''") \
        == {"GH", "PYTHON"}
    assert corpus.run(_BASH, fixture, "p=python; $p $q $a") == {"PYTHON"}


@_NEEDS_BASH
def test_no_line_the_gate_lets_run_runs_gh_in_real_bash(fixture):
    """THE PROPERTY. Every corpus line `decide` does not block is run; none
    may run gh. `READER_GAPS` is left out: main lets those run too, and the
    grammar refuses each (asserted above)."""
    lines = dict(corpus.ALLOW)
    lines.update(corpus.REOPENED)
    lines.update(corpus.every_blocked())
    let_run = {name: line for name, line in lines.items()
               if _verdict(line) != "block"}
    assert set(corpus.ALLOW) <= set(let_run)
    ran_gh = {name: line for name, line in let_run.items()
              if corpus.run(_BASH, fixture, line) & {"GH", "TIMEOUT"}}
    assert not ran_gh, ran_gh


@_NEEDS_BASH
@pytest.mark.parametrize("name", [
    "a name bound to python", "a quoted use", "a loop over interpreters",
    "two names, each bound once", "the variable holding gh as an ARGUMENT of python",
])
def test_a_line_in_the_grammar_runs_its_interpreter_and_nothing_else(fixture, name):
    ran = corpus.run(_BASH, fixture, corpus.ALLOW[name])
    assert ran and ran <= {"PYTHON", "PYTHON3"}
