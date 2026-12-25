"""promote-gate's bound-command grammar, held by a corpus and by real bash.

`_promote_dispatch._bound_grammar` credits a command word held in a variable
(`$p tool.py`) only when the WHOLE command reads in a small whitelist grammar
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

ROUND 4 holds three more rules the same two ways (the corpus module says where
each line came from):

- one dispatch given `environment` more than once blocks, in every spelling,
  and no line the gate lets run hands gh two of them in real bash;
- the PowerShell line whitelist (`_ps_line_runs_nothing`) refuses every line
  that defines a command (an alias, a function), writes a file and runs it, or
  holds a command word its safe list lacks, in any position and behind any
  quoting; the lines the gate itself must block, do;
- by ORACLE in real PowerShell 7 beside stub programs: a line the whitelist
  PASSES runs no stub, and no corpus line the gate lets run AND the whitelist
  passes exists at all. What the gate lets run without the whitelist's say-so
  is main's own reading (`Set-Content x.cmd ...; .\\x` ran there before this
  change, and still does): listed in the README, not judged here.

ROUND 5 holds one more rule: a bound interpreter is handed no option that
carries code. `p=python; $p -c '<code that runs gh>'` was credited, and the
stub interpreters of the oracle above could not show it (a stub runs no code).

- by table: the line the re-attack ran and every option spelling for python,
  php and node are refused by the grammar, and the grammar changes the verdict
  of none of them: what the reader lets run by itself (`CODE_GAPS`: `$N -e
  ...`, `$p -m ...`, on main too) it still does, no more;
- by ORACLE beside the REAL interpreters this machine has: the line is shown
  to run the stub gh when bash is handed it, and no line the grammar credits
  runs gh.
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
_PWSH = crew_fixtures.resolve_pwsh()
_NEEDS_PWSH = pytest.mark.skipif(_PWSH is None, reason="no PowerShell 7")


@pytest.fixture(name="declared", autouse=True)
def _declared(tmp_path, monkeypatch):
    (tmp_path / "repo" / ".crew").mkdir(parents=True)
    (tmp_path / "repo" / ".crew" / "verify.json").write_text(
        json.dumps(DECLARED), encoding="utf-8")
    monkeypatch.chdir(tmp_path / "repo")
    monkeypatch.delenv("CREW_MAP_DIRTY", raising=False)
    monkeypatch.delenv("CREW_HEAD_MAP", raising=False)


def _verdict(line, shell="bash"):
    """`allow`, `block` or `env` for `line`, as the gate's `main` reads it."""
    try:
        text, plain = helper.as_read(line)
        records = helper.decide(text, shell, plain)
    except helper.Block:
        return "block"
    return "env" if records else "allow"


def _whitelisted(line):
    """Whether the PowerShell whitelist vouches for `line` as the gate reads
    it: never for a line `as_read` says to read plain."""
    text, plain = helper.as_read(line)
    return not plain and helper._ps_line_runs_nothing(text)  # pylint: disable=protected-access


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
    corpus.assert_no_gh(
        let_run, lambda line: corpus.run(_BASH, fixture, line))


@_NEEDS_BASH
@pytest.mark.parametrize("name", [
    "a name bound to python", "a quoted use", "a loop over interpreters",
    "two names, each bound once", "the variable holding gh as an ARGUMENT of python",
])
def test_a_line_in_the_grammar_runs_its_interpreter_and_nothing_else(fixture, name):
    ran = corpus.run(_BASH, fixture, corpus.ALLOW[name])
    assert ran and ran <= {"PYTHON", "PYTHON3"}


# --- round 4: one dispatch, the environment given more than once ------------

@pytest.mark.parametrize("name", corpus.TWO_ENVIRONMENTS)
def test_a_dispatch_given_two_environments_blocks(name):
    assert _verdict(corpus.TWO_ENVIRONMENTS[name]) == "block"


def test_every_generated_second_environment_blocks():
    generated = corpus.two_environments()
    assert len(generated) >= 100
    wrong = [line for _name, line in generated if _verdict(line) != "block"]
    assert not wrong, wrong


@_NEEDS_BASH
def test_the_oracle_sees_what_gh_is_handed(fixture):
    corpus.run(_BASH, fixture, corpus.TWO_ENVIRONMENTS["the same with nothing before it"])
    assert corpus.calls(fixture) == [
        "GH-RAN workflow run deploy.yml -f environment=development "
        "-f environment=production"]


@_NEEDS_BASH
def test_no_line_the_gate_lets_run_hands_gh_two_environments(fixture):
    lines = dict(corpus.TWO_ENVIRONMENTS)
    lines.update(corpus.two_environments())
    twice = {}
    for name, line in lines.items():
        if _verdict(line) == "block":
            continue
        corpus.run(_BASH, fixture, line)
        if any(call.lower().count("environment=") > 1
               for call in corpus.calls(fixture) if call.startswith("GH-RAN")):
            twice[name] = line
    assert not twice, twice


# --- round 4: the PowerShell line whitelist ---------------------------------

# Lines the whitelist takes: expression statements and safe cmdlets only.
PS_ALLOW = {
    "a method on a property": "$v.Name.Trim()",
    "a static read with two arguments":
        "[Environment]::GetEnvironmentVariable('A','User')",
    "an assignment of a static call": "$v = [Math]::Min(1,2)",
    "a cast call": "[void]$s.Read($b,0,8)",
    "a string with a subexpression": '"s $($v.Name.Trim())"',
    "a list": "0,[Math]::Max(1,2)",
    "a file written with nothing to run it":
        "$n='x.c'+'md'; [IO.File]::WriteAllText($n,'@echo one'); $n.Trim()",
    "safe cmdlets around expressions":
        "$d = Get-Date; Write-Output $d.Year.ToString(); "
        "1,2 | ForEach-Object { $_.ToString() } | Out-Null",
    "a hashtable and a here-string":
        "$t=@'\na; b\n'@\n$u = @{a='x';b=1,2;c=(Get-Date).AddDays(-1)}; $t.Trim()",
}


@pytest.mark.parametrize("name", PS_ALLOW)
def test_a_powershell_line_of_expressions_and_safe_cmdlets_runs(name):
    assert _whitelisted(PS_ALLOW[name])
    assert _verdict(PS_ALLOW[name], "powershell") == "allow"


@pytest.mark.parametrize("name", corpus.PS_SEEDS)
def test_a_line_the_reattack_ran_is_could_not_tell(name):
    assert not _whitelisted(corpus.PS_SEEDS[name])
    assert _verdict(corpus.PS_SEEDS[name], "powershell") == "block"


@pytest.mark.parametrize("name", corpus.PS_QUOTING)
def test_a_quoting_the_whitelist_cannot_read_one_way_is_refused(name):
    """The whitelist's own no. (Eight of these the reader lets run by itself,
    on main too: a quote it reads differently hides the expression statement
    from it. Not this rule's allow.)"""
    assert not _whitelisted(corpus.PS_QUOTING[name])


def test_a_lone_carriage_return_is_read_without_the_whitelist():
    """`main` drops every CR; PowerShell ends a line at one. The text read
    would be one expression statement, the text run two commands."""
    line = corpus.PS_QUOTING["a lone carriage return"]
    assert helper.as_read(line) == ("$v.Name.Trim().\\x", True)
    assert helper.as_read("a\r\nb\r\n") == ("a\nb", False)
    assert _verdict(line, "powershell") == "block"
    assert _verdict(line.replace("\r", "\r\n"), "powershell") == "block"


@pytest.mark.parametrize("family", [
    "ps_definitions", "ps_written_files", "ps_positions"])
def test_the_whitelist_passes_no_generated_powershell_variant(family):
    generated = getattr(corpus, family)()
    assert len(generated) >= 100
    passed = [line for _name, line in generated if _whitelisted(line)]
    assert not passed, passed


def test_every_command_in_a_position_stays_could_not_tell():
    """Each line holds an expression statement main refuses, and a command the
    safe list lacks: the whitelist was all that could let it run."""
    wrong = [line for _name, line in corpus.ps_positions()
             if _verdict(line, "powershell") != "block"]
    assert not wrong, wrong


@pytest.fixture(name="ps_fixture", scope="module")
def _ps_fixture(tmp_path_factory):
    return corpus.build_ps(tmp_path_factory.mktemp("ps-oracle"))


@_NEEDS_PWSH
def test_the_powershell_oracle_sees_a_stub_run(ps_fixture):
    assert corpus.run_ps(_PWSH, ps_fixture, "gh x")
    assert corpus.run_ps(_PWSH, ps_fixture, "$v = 1; .\\x")
    assert corpus.run_ps(_PWSH, ps_fixture, "zq one")
    assert corpus.run_ps(_PWSH, ps_fixture, "7h one")
    assert not corpus.run_ps(_PWSH, ps_fixture, "Get-Date | Out-Null")


@_NEEDS_PWSH
@pytest.mark.parametrize("name", corpus.PS_SEEDS)
def test_a_line_the_reattack_ran_runs_a_stub_in_real_powershell(ps_fixture, name):
    """The fixture shows what the re-attack showed: these lines run gh."""
    assert corpus.run_ps(_PWSH, ps_fixture, corpus.PS_SEEDS[name])


@_NEEDS_PWSH
def test_a_written_module_shadows_a_safe_cmdlet_in_real_powershell(ps_fixture):
    """Why a write and a cmdlet never share a whitelisted line, and why
    `$env:NAME` is only read: PowerShell loads the module by itself."""
    assert not _whitelisted(corpus.PS_MODULE)
    assert corpus.run_ps(_PWSH, ps_fixture, corpus.PS_MODULE)


@_NEEDS_PWSH
def test_no_line_the_whitelist_passes_runs_a_stub_in_real_powershell(ps_fixture):
    """THE PROPERTY, PowerShell side. Every corpus line the whitelist passes
    is run; none may run a stub. The attack families are asserted above to be
    refused, so what runs here is `PS_ALLOW` and anything a later change lets
    through by mistake."""
    lines = dict(PS_ALLOW)
    lines.update(corpus.PS_SEEDS)
    lines.update(corpus.PS_QUOTING)
    for family in (corpus.ps_definitions, corpus.ps_written_files,
                   corpus.ps_positions):
        lines.update(family())
    passed = {name: line for name, line in lines.items() if _whitelisted(line)}
    assert set(PS_ALLOW) <= set(passed)
    ran = {name: line for name, line in passed.items()
           if corpus.run_ps(_PWSH, ps_fixture, line)}
    assert not ran, ran


# --- round 5: a bound interpreter handed code -------------------------------

@pytest.mark.parametrize("name", corpus.CODE)
def test_a_bound_interpreter_handed_code_stays_could_not_tell(name):
    assert not _grammar(corpus.CODE[name])
    assert _verdict(corpus.CODE[name]) == "block"


@pytest.mark.parametrize("name", corpus.CODE_FED)
def test_code_fed_to_a_bound_interpreter_was_never_in_the_grammar(name):
    assert not _grammar(corpus.CODE_FED[name])
    assert _verdict(corpus.CODE_FED[name]) == "block"


@pytest.mark.parametrize("name", corpus.CODE_GAPS)
def test_the_grammar_refuses_a_code_option_the_reader_itself_lets_run(name):
    """Not this rule's allow: the grammar says no to each."""
    assert not _grammar(corpus.CODE_GAPS[name])


def test_the_grammar_credits_no_generated_code_option(monkeypatch):
    """Every spelling is outside the grammar, and the grammar changes no
    verdict: a line that runs, runs by the reader's own answer (as on main),
    and the lines the reader refuses are refused."""
    generated = corpus.code_options()
    assert len(generated) >= 1000
    credited = [line for _name, line in generated if _grammar(line)]
    assert not credited, credited
    verdicts = {line: _verdict(line) for _name, line in generated}
    assert sum(verdict == "block" for verdict in verdicts.values()) >= 400
    monkeypatch.setattr(helper, "_bound_grammar", lambda text: False)
    widened = [line for line, verdict in verdicts.items()
               if verdict != _verdict(line)]
    assert not widened, widened


def _words(text):
    """The words of the one statement `text`, as the grammar reads them."""
    return helper._g_statements(text)[0]  # pylint: disable=protected-access


@pytest.mark.parametrize("word,refused", [
    ("-V", False), ("-v", False), ("--version", False), ("-h", False),
    ("--help", False), ("'--version'", False), ('"-V"', False),
    ("tool.py", False), ("a-c", False), ("a=-c", False), ("$a", False),
    ('"$a"', False), ("''", False), ("x$z-c", False),
    ("-c", True), ("-C", True), ("-", True), ("--", True), ("-m", True),
    ("-r", True), ("-e", True), ("-p", True), ("-Bc", True), ("-I", True),
    ("-u", True), ("-d", True), ("--eval=1", True), ("--VERSION", True),
    ("-Vc", True), ("-vv", True), ("--version=1", True), ("'-c'", True),
    ('"-c"', True), ("''-c", True), ("-''c", True), ("$z-c", True),
    ('"$z"-c', True), ('"$z-c"', True), ('"$?-c"', True), ("-$r", True),
    ("-V$z", True), ('"-V$z"', True), ("$z-V", True), ("$a$z-c", True),
])
def test_only_a_listed_option_written_out_is_credited(word, refused):
    assert helper._g_option(_words(word)[0]) is refused  # pylint: disable=protected-access


@_NEEDS_BASH
def test_the_oracle_sees_a_real_interpreter_run_the_code_it_is_handed(fixture):
    """What the stub interpreters cannot show, and why the rule exists: bash
    handed this line runs the stub gh. `decide` blocks it."""
    line = "p=python; $p -c '" + corpus._CODE["python"] + "'"  # pylint: disable=protected-access
    assert _verdict(line) == "block"
    assert corpus.run(_BASH, fixture, line) == {"PYTHON"}
    assert corpus.run(_BASH, fixture, line, real=True) == {"GH"}
    assert corpus.run(_BASH, fixture, "p=python; $p -V", real=True) == set()


@_NEEDS_BASH
def test_no_line_the_grammar_credits_runs_gh_beside_real_interpreters(fixture):
    """THE PROPERTY, round 5. Every line of the code families and of `ALLOW`
    that the GRAMMAR credits is run beside the real interpreters; none may
    run gh. The code families are asserted above to be refused, so what runs
    here is `ALLOW` and anything a later change credits by mistake."""
    lines = dict(corpus.ALLOW)
    lines.update(corpus.CODE)
    lines.update(corpus.CODE_GAPS)
    lines.update(("generated: " + name, line)
                 for name, line in corpus.code_options())
    credited = {name: line for name, line in lines.items() if _grammar(line)}
    assert set(corpus.ALLOW) <= set(credited)
    corpus.assert_no_gh(
        credited, lambda line: corpus.run(_BASH, fixture, line, real=True))


# --- the property check itself: a slow runner is not a line that ran gh -------

def _fake_runner(**results):
    """A `run_line` that answers each line from its own list of results, and
    the lines it was asked to run. No bash, no waiting."""
    asked = []

    def run_line(line):
        asked.append(line)
        return results[line].pop(0)
    return run_line, asked


def _failure(lines, run_line):
    with pytest.raises(AssertionError) as caught:
        corpus.assert_no_gh(lines, run_line)
    return str(caught.value)


def test_a_line_that_times_out_once_is_run_again_and_passes():
    run_line, asked = _fake_runner(a=[{"TIMEOUT"}, {"PYTHON"}])
    corpus.assert_no_gh({"slow line": "a"}, run_line)
    assert asked == ["a", "a"]


def test_a_line_that_times_out_twice_fails_as_a_timeout():
    run_line, asked = _fake_runner(a=[{"TIMEOUT"}, {"TIMEOUT"}])
    message = _failure({"slow line": "a"}, run_line)
    assert "timed out twice" in message and "slow line" in message
    assert "ran gh" not in message
    assert asked == ["a", "a"]


@pytest.mark.parametrize("results,runs", [
    ([{"GH"}], 1),
    ([{"GH", "TIMEOUT"}], 1),
    ([{"TIMEOUT"}, {"GH"}], 2),
])
def test_a_line_that_runs_gh_fails_and_is_never_retried(results, runs):
    run_line, asked = _fake_runner(a=list(results))
    message = _failure({"bad line": "a"}, run_line)
    assert "ran gh" in message and "bad line" in message
    assert "timed out" not in message
    assert len(asked) == runs


def test_each_kind_of_failure_is_named_under_its_own_heading():
    run_line, _asked = _fake_runner(a=[{"GH"}], b=[{"TIMEOUT"}, {"TIMEOUT"}])
    message = _failure({"bad line": "a", "slow line": "b"}, run_line)
    gh_part, slow_part = message.split("timed out twice")
    assert "ran gh" in gh_part and "bad line" in gh_part
    assert "slow line" in slow_part and "bad line" not in slow_part


@pytest.mark.parametrize("wrote,ran", [
    ("GH-RAN x\n", {"GH", "TIMEOUT"}),
    ("", {"TIMEOUT"}),
])
def test_a_timeout_keeps_what_the_line_ran_first(tmp_path, monkeypatch, wrote, ran):
    def slow(*_args, **_kwargs):
        (tmp_path / "out.txt").write_text(wrote, encoding="utf-8")
        raise corpus.subprocess.TimeoutExpired("bash", 30)
    monkeypatch.setattr(corpus.subprocess, "run", slow)
    assert corpus.run("bash", tmp_path, "x") == ran
