"""CLDDEV-367: a command the cloud guard would let through is judged once more,
with PowerShell comments blanked and doubtful quoting made plain
(`crew_psreread.plain`, `cloud_guard.evaluate`).

Text is only ever judged, never run. Both directions: a guarded command is
refused wherever it stands, and the same shapes around ordinary commands are
allowed. The further judgement only adds and keeps to its budget, which the
last groups hold. `reread_mutations.py` names the mutations that must turn
these red.
"""
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "hooks", "scripts"))
# pylint: disable=wrong-import-position,protected-access,redefined-outer-name
import cloud_guard  # noqa: E402
import crew_psreread  # noqa: E402
import test_cloud_guard as tcg  # noqa: E402
from complexity import line_events  # noqa: E402

READERS = {os.path.abspath(module.__file__) for module in (cloud_guard, crew_psreread)}
GUARDED = {
    "cloudDestructive": "aws s3 rb s3://example --force",
    "forcePush": "git push --force origin main",
    "terraformApply": "terraform destroy -auto-approve",
}

# `@` is the guarded command.
SHAPES = {
    "braced name": "Write-Output ${a'}; @\n# '",
    "braced name in a string": '"${a$(}"; @; ")"',
    "comment after a group": "Write-Output (1)#'\n@\n# '",
    "comment in a subexpression": "\"$(1 #'\n)\"; @\n# '",
    "comment opener in a word": "Write-Output a<#\n@\n#>",
    "comment opener after an escaped blank": "Write-Output `\t<#\n@\n#>",
    "doubled dollar": 'Write-Output "$$("; @; ")"',
    "quote after an equals and a subexpression": "=$(it's ); @",
    "at sign in a word": "Write-Output a@'\n'; @\n# '\n'@'",
    "here-string in a here-string": '$t = @"\n$(@"\nx\n"@)\n"@; @\n# "',
    "a word that starts with a hash": "Write-Output ${b'}#; @\n# '",
    "a hash after a braced name": "Write-Output ${b}#; @",
    "quote in a label": "Write-Output 1\n:a'\n@\n# '",
    "backtick in a parameter": "Write-Output -x`; @",
    "backtick ending a parameter": "Write-Output -x`\n@\n#> ",
}


def _text(shape, command):
    at = shape.rindex("@", 0, shape.rindex("@")) if shape.endswith("'@'") else shape.rindex("@")
    return shape[:at] + command + shape[at + 1:]


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return str(tcg._fixture(tmp_path_factory.mktemp("armed"), tcg.ARMED))


@pytest.fixture
def judge(repo):
    """`judge(command, tool)`: the whole verdict, as the hook would reach it."""
    def call(command, tool="PowerShell", mode="block"):
        return cloud_guard.evaluate(repo, tool, command, {"cwd": repo}, mode)
    return call


def _rules(result):
    return {row[0] for row in result["rows"] if row[2] != "allow"}


def _ordinary_only(monkeypatch, call):
    with monkeypatch.context() as patch:
        patch.setattr(cloud_guard, "_read_again", lambda *_a: None)
        return call()


@pytest.mark.parametrize("rule", GUARDED)
@pytest.mark.parametrize("name", SHAPES)
def test_a_guarded_command_past_a_doubtful_quote_is_refused(judge, name, rule):
    result = judge(_text(SHAPES[name], GUARDED[rule]))
    assert result["decision"] != "allow" and rule in _rules(result), result


@pytest.mark.parametrize("name", SHAPES)
def test_an_ordinary_command_past_a_doubtful_quote_is_allowed(judge, name):
    assert judge(_text(SHAPES[name], "Get-ChildItem -Name"))["decision"] == "allow"


JOINED = {
    "a command that goes on after the place": 'aws "--region=${a$(}" s3 rb s3://example; ")"',
    "a variable set before the place": "$c = 'aws'; Write-Output (1)#'\n& $c s3 rb s3://example\n# '",
    "past two places": "Write-Output ${a'}; $c = 'aws'; Write-Output (1)#'\n& $c s3 rb s3://example\n# '",
}


@pytest.mark.parametrize("name", JOINED)
def test_what_stands_before_the_place_still_counts(judge, name):
    assert "cloudDestructive" in _rules(judge(JOINED[name]))


ALLOWED = {
    "token, balanced quotes": "git log --% --format='%h' -3\nWrite-Output 'done'",
    "token, then a comment line": "git log --% -3\n# it's done, no aws s3 rb needed",
    "token named in a string": "Write-Output 'pass --% to git push --force'\nGet-Date",
    "braced name": '$x = 1\nWrite-Output "${x}px"',
    "apostrophes in comments": "$d = (Get-Date) # don't git push --force\nWrite-Output (1) # it's fine",
    "a here-string of prose": "$t = @'\nit's #1: don't run terraform-docs (yet)\n'@\nWrite-Output $t",
    "a here-string that names a guarded command":
        "$t = 'x'\nSet-Content a.md @'\n# don't\naws s3 rb s3://example --force\n'@",
    "a string that names a guarded command after a colour":
        "Write-Output 'a#b' 'then: aws s3 rb s3://example'",
    "a nested index in a string": "Write-Output \"$($x['a']) of $($x['b'])\"",
    "a drive path in quotes": "Get-Content C:\"\\a b\\c.txt\"",
}


@pytest.mark.parametrize("name", ALLOWED)
def test_ordinary_text_is_allowed(judge, name):
    assert judge(ALLOWED[name])["decision"] == "allow"


def test_a_script_a_bash_line_hands_to_powershell_is_read_the_same_way(judge):
    line = "pwsh -Command \"Write-Output (1)#'\n{}\n# '\""
    assert "forcePush" in _rules(judge(line.format(GUARDED["forcePush"]), "Bash"))
    assert judge(line.format("Get-Date"), "Bash")["decision"] == "allow"


def test_bash_text_is_not_read_again(judge, monkeypatch):
    monkeypatch.setattr(crew_psreread, "plain", lambda *_a: pytest.fail("read again"))
    assert judge("echo a#'b' ${x} # it's", "Bash")["decision"] == "allow"


def test_the_copy_goes_to_the_dispatch_gate(judge, monkeypatch):
    seen = []
    monkeypatch.setattr(cloud_guard, "dispatch_gate", lambda text, *_a: seen.append(text))
    text = _text(SHAPES["comment after a group"], "Get-Date")
    judge(text)
    assert seen == [text, crew_psreread.plain(text)]


def test_report_mode_names_what_only_the_copy_holds(judge):
    result = judge(_text(SHAPES["comment after a group"], GUARDED["forcePush"]), mode="report")
    assert result["decision"] is None and "would deny" in result["note"]


# --- texts that are never copied ----------------------------------------------

NOT_COPIED = {
    "the token, then a comment": "cmd --% /c echo \"a|b\" > x.txt # don't terraform destroy",
    "the token, then a comment that hides a push": "Write-Output --% x\nWrite-Output (1)#'\ngit push --force\n# '",
    "braced openers": "${" * 8000,
    "hashes": "#" * 16_000,
    "a long script": "Write-Output ${a'}; git push --force origin main\n# '\n" + "Get-Date\n" * 600,
}


@pytest.mark.parametrize("name", NOT_COPIED)
def test_a_command_that_is_not_copied_is_judged_as_before(judge, name, monkeypatch):
    before = _ordinary_only(monkeypatch, lambda: judge(NOT_COPIED[name]))
    monkeypatch.setattr(crew_psreread, "plain", lambda *_a: pytest.fail("copied"))
    assert judge(NOT_COPIED[name]) == before


def test_the_group_bound(judge):
    text = "Write-Output ${a'}; git push --force origin main\n# '\n#"
    assert "forcePush" in _rules(judge(text + "(" * crew_psreread.GROUPS))
    assert judge(text + "(" * (crew_psreread.GROUPS + 1))["decision"] == "allow"


def test_the_length_bound(judge):
    text = "Write-Output ${a'}; git push --force origin main\n# '\n#"
    at_bound = text + "x" * (crew_psreread.LIMIT - len(text))
    assert "forcePush" in _rules(judge(at_bound))
    assert judge(at_bound + "x")["decision"] == "allow"


# --- one further judgement, and only for what would be let through ------------

def _nested(inner, levels=5, tail="\nWrite-Output a<#\nb\n#>"):
    """`inner` as a script nested `levels` deep, each layer with a place the
    copy reads differently."""
    text = inner
    for _ in range(levels):
        text = "iex '" + text.replace("'", "''") + "'" + tail
    return text


def _longest(piece):
    count = 1
    while True:
        text = _nested(piece * (count + 1))
        if not crew_psreread.wanted(text):
            return _nested(piece * count)
        count += 1


def _judgements(monkeypatch):
    calls = []
    real = cloud_guard._judged
    monkeypatch.setattr(cloud_guard, "_judged", lambda *a: calls.append(1) or real(*a))
    return calls


def test_a_refused_command_is_judged_once(judge, monkeypatch):
    calls = _judgements(monkeypatch)
    text = _longest("az x delete;")
    before = _ordinary_only(monkeypatch, lambda: judge(text))
    calls.clear()
    assert judge(text) == before and before["decision"] == "deny"
    assert len(calls) == 1


@pytest.mark.parametrize("piece", ["Get-Date;", "az x list;"])
def test_nested_layers_get_one_further_judgement(judge, monkeypatch, piece):
    calls = _judgements(monkeypatch)
    judge(_longest(piece))
    assert len(calls) <= 2


def test_a_script_nested_in_a_script_is_read_the_same_way(judge):
    inner = "Write-Output (1)#''\ngit push --force\n# ''"
    assert "forcePush" in _rules(judge(f"Write-Output (1)#'\niex '{inner}'\n# '"))


def test_a_command_that_reads_the_same_is_judged_once(judge, monkeypatch):
    calls = _judgements(monkeypatch)
    assert judge("Get-Date  # it's")["decision"] == "allow"
    assert len(calls) == 1


# --- the budget, and errors: the ordinary verdict stands ------------------------

HIDDEN = _text(SHAPES["comment after a group"], GUARDED["forcePush"])


def test_the_hidden_push_is_found_within_the_budget(judge):
    assert judge(HIDDEN)["decision"] == "deny"


@pytest.mark.parametrize("name, value", [("EXTRA_SECONDS", 0), ("EXTRA_MARGIN_S", 60)])
def test_no_budget_gives_the_ordinary_verdict(judge, monkeypatch, name, value):
    before = _ordinary_only(monkeypatch, lambda: judge(HIDDEN))
    monkeypatch.setattr(cloud_guard, name, value)
    assert judge(HIDDEN) == before and before["decision"] == "allow"


@pytest.mark.parametrize("where", ["plain", "_judged"])
def test_a_budget_that_runs_out_on_the_way_gives_the_ordinary_verdict(judge, monkeypatch, where):
    """The clock passes the deadline inside the walk, or inside the judgement."""
    before = _ordinary_only(monkeypatch, lambda: judge(HIDDEN))
    now = [time.monotonic()]
    monkeypatch.setattr(cloud_guard.time, "monotonic", lambda: now[0])
    module = crew_psreread if where == "plain" else cloud_guard
    real = getattr(module, where)

    def late(*args):
        if where == "plain" or cloud_guard._EXTRA["copy"]:
            now[0] += cloud_guard.EXTRA_SECONDS + 1
        return real(*args)
    monkeypatch.setattr(module, where, late)
    assert judge(HIDDEN) == before


@pytest.mark.parametrize("error", [ValueError, RecursionError, MemoryError])
def test_an_error_in_the_further_judgement_gives_the_ordinary_verdict(judge, monkeypatch, error):
    before = _ordinary_only(monkeypatch, lambda: judge(HIDDEN))

    def broken(*_args):
        raise error()
    monkeypatch.setattr(crew_psreread, "plain", broken)
    assert judge(HIDDEN) == before
    assert cloud_guard._EXTRA == {"until": None, "copy": False, "seen": None}


def test_the_further_judgement_only_adds(judge, monkeypatch):
    for shape in SHAPES.values():
        for command in [*GUARDED.values(), "Get-Date"]:
            for text in (_text(shape, command), command + "\n" + _text(shape, "Get-Date")):
                with_it = judge(text)
                without = _ordinary_only(monkeypatch, lambda text=text: judge(text))
                assert cloud_guard._strictness(with_it) >= cloud_guard._strictness(without), text
                if without["decision"] != "allow":
                    assert with_it == without, text


def test_the_further_judgement_keeps_the_ordinary_allow(judge, monkeypatch):
    """What an allowed command logged is not dropped for a second allow."""
    real = cloud_guard._judged

    def marked(*args):
        return dict(real(*args), note="second" if cloud_guard._EXTRA["copy"] else "first")
    monkeypatch.setattr(cloud_guard, "_judged", marked)
    assert judge(_text(SHAPES["comment after a group"], "Get-Date"))["note"] == "first"


def test_the_walk_checks_the_budget():
    ticks = []

    def tick():
        ticks.append(1)
        if len(ticks) > 3:
            raise cloud_guard._OutOfTime()
    with pytest.raises(cloud_guard._OutOfTime):
        crew_psreread.plain("Get-Date\n" * 50, tick)


# --- the cost and the copy ----------------------------------------------------

PIECES = ["#", "${", "<#", "x@'\n", ":a'", "-a`", "'", "`", "$(", "$$(", '@"\n$(', "=$("]


@pytest.mark.parametrize("piece", PIECES)
def test_a_repeated_piece_costs_about_one_more_judgement(judge, monkeypatch, piece):
    """Work is counted, against the same command judged once."""
    text = "Write-Output ${a'}\n" + piece * 4_096
    text = text[:19 + 60 * len(piece)] if "(" in piece else text[:crew_psreread.LIMIT]
    assert crew_psreread.wanted(text)

    def work():
        return line_events(lambda: judge(text), READERS)
    ordinary = _ordinary_only(monkeypatch, work)
    assert work() <= 4 * ordinary + 60 * len(text) + 10_000, ordinary


@pytest.mark.parametrize("piece", PIECES)
def test_a_repeated_piece_costs_no_more_on_a_fast_machine(judge, monkeypatch, piece):
    """The same bound with the clock out of the way: the work has its own limit."""
    monkeypatch.setattr(cloud_guard, "EXTRA_SECONDS", 100_000)
    monkeypatch.setattr(cloud_guard.crew_selflimit, "limit_seconds", lambda *_a: 1_000_000)
    test_a_repeated_piece_costs_about_one_more_judgement(judge, monkeypatch, piece)


@pytest.mark.parametrize("name", ["EXTRA_CHARS_FACTOR", "EXTRA_CHARS_FLOOR"])
def test_no_work_left_gives_the_ordinary_verdict(judge, monkeypatch, name):
    before = _ordinary_only(monkeypatch, lambda: judge(HIDDEN))
    monkeypatch.setattr(cloud_guard, "EXTRA_CHARS_FACTOR", 0)
    monkeypatch.setattr(cloud_guard, "EXTRA_CHARS_FLOOR", 0)
    assert judge(HIDDEN) == before and before["decision"] == "allow", name


def test_text_that_needs_no_copy_is_read_once():
    assert crew_psreread.plain("$a = 'x#y'\nWrite-Output \"b $($a.Length)\"\n") is None


COPIES = {
    "a comment is blank": ("a # it's\nb", "a       \nb"),
    "a block comment is blank": ("a <# '\n' #> b", "a           b"),
    "a hash inside a word stays": ("a#b 'c'", None),
    "a label takes its quote": (":a'\nb", ":ax\nb"),
    "an unclosed string is left alone": ("a # x\n'b", None),
    "an unclosed braced name is left alone": ("a # x\n${b", None),
    "an unclosed comment is left alone": ("a # x\nb <# c", None),
    "an unclosed group is left alone": ("a # x\nb $(c", None),
    "an unclosed here-string is left alone": ("a # x\nb @'\nc", None),
    "an unusual blank is a blank": ("a\xa0b", "a b"),
}


@pytest.mark.parametrize("name", COPIES)
def test_the_copy(name):
    text, copy = COPIES[name]
    assert crew_psreread.plain(text) == copy


# Ordinary PowerShell, however much of it there is.
PLAIN = {
    "a braced name in a string": '$p = "${env:ProgramFiles(x86)}\\tool.exe"  # it\'s here\n',
    "a braced name": "$p = ${env:ProgramFiles(x86)}\n",
    "a here-string with a subexpression": '$t = @"\nit\'s $($x.Name) done\n"@\n',
    "a here-string with a format": '$t = @"\nit\'s $(Get-Date -Format \'yyyy\') `n\n"@\n',
    "a here-string in a subexpression": "$t = $(@'\nit's\n'@)\n",
    "a continued line": 'Write-Output "a`nb" `\n  -NoNewline  # it\'s\n',
    "strings in a subexpression": 'Write-Output "$($x[\'a\']) it\'s $("b")"  # don\'t\n',
}


def _script(line, size):
    filler = "$items = Get-ChildItem -Name  # it's the list\n"
    return (line + filler * 4) * (size // len(line + filler * 4))


@pytest.mark.parametrize("name", PLAIN)
def test_a_long_script_of_ordinary_constructs_is_allowed(judge, name):
    for text in (_script(PLAIN[name], 3_000), PLAIN[name] * 20):
        assert judge(text)["decision"] == "allow"


@pytest.mark.parametrize("rule", GUARDED)
@pytest.mark.parametrize("name", PLAIN)
def test_an_ordinary_construct_hides_nothing_after_it(judge, name, rule):
    for shape in ("braced name", "comment after a group"):
        assert rule in _rules(judge(PLAIN[name] + _text(SHAPES[shape], GUARDED[rule])))


def test_every_mutation_anchor_is_present_exactly_once():
    import reread_mutations  # pylint: disable=import-outside-toplevel
    for label, target, find, _replace, test in reread_mutations.REREAD_MUTATIONS:
        with open(target, encoding="utf-8", newline="") as fh:
            text = fh.read().replace("\r\n", "\n")
        assert text.count(find) == 1, label
        path, case = test.split("::", 1)
        home = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.path.basename(path))
        with open(home, encoding="utf-8") as fh:
            assert "def " + case.split("[", 1)[0] + "(" in fh.read(), label
