"""CLDDEV-367: the cloud guard also judges a copy of PowerShell text in which
comments are blank and doubtful quoting is made plain (`crew_psreread.plain`,
`cloud_guard._reread`).

Text is only ever judged, never run. Both directions: a guarded command is
refused wherever it stands, and the same shapes around ordinary commands are
allowed. The further reading only adds, which the last group holds.
`reread_mutations.py` names the mutations that must turn these red.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "hooks", "scripts"))
import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
import crew_psreread  # noqa: E402  pylint: disable=wrong-import-position
from complexity import line_events  # noqa: E402  pylint: disable=wrong-import-position

READERS = {os.path.abspath(module.__file__) for module in (cloud_guard, crew_psreread)}
GUARDED = {
    "cloudDestructive": "aws s3 rb s3://example --force",
    "forcePush": "git push --force origin main",
    "terraformApply": "terraform destroy -auto-approve",
    "sqlDestructive": "psql -c 'DROP TABLE example'",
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
    "at sign in a word": "Write-Output a@'\n'; @\n# '\n'@",
    "here-string in a here-string": '$t = @"\n$(@"\nx\n"@)\n"@; @\n# "',
    "a word that starts with a hash": "Write-Output ${b'}#; @\n# '",
    "a hash after a braced name": "Write-Output ${b}#; @",
    "quote in a label": "Write-Output 1\n:a'\n@\n# '",
    "backtick in a parameter": "Write-Output -x`; @",
    "backtick ending a parameter": "Write-Output -x`\n@\n#> ",
}


def _text(shape, command):
    at = shape.rindex("@", 0, shape.rindex("@")) if shape.endswith("'@") else shape.rindex("@")
    return shape[:at] + command + shape[at + 1:]


def _rules(text, shell="powershell", ctx=None):
    return {f.rule for f in cloud_guard.scan(shell, text, ctx={} if ctx is None else ctx)
            if f.destructive}


@pytest.mark.parametrize("rule", GUARDED)
@pytest.mark.parametrize("name", SHAPES)
def test_a_guarded_command_past_a_doubtful_quote_is_refused(name, rule):
    assert rule in _rules(_text(SHAPES[name], GUARDED[rule]))


@pytest.mark.parametrize("name", SHAPES)
def test_an_ordinary_command_past_a_doubtful_quote_is_allowed(name):
    assert _rules(_text(SHAPES[name], "Get-ChildItem -Name")) == set()


JOINED = {
    "a command that goes on after the place": 'aws "--region=${a$(}" s3 rb s3://example; ")"',
    "a variable set before the place": "$c = 'aws'; Write-Output (1)#'\n& $c s3 rb s3://example\n# '",
    "past two places": "Write-Output ${a'}; $c = 'aws'; Write-Output (1)#'\n& $c s3 rb s3://example\n# '",
}


@pytest.mark.parametrize("name", JOINED)
def test_what_stands_before_the_place_still_counts(name):
    assert "cloudDestructive" in _rules(JOINED[name])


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
def test_ordinary_text_is_allowed(name):
    assert _rules(ALLOWED[name]) == set()


def test_a_script_a_bash_line_hands_to_powershell_is_read_the_same_way():
    line = "pwsh -Command \"Write-Output (1)#'\n{}\n# '\""
    assert "forcePush" in _rules(line.format(GUARDED["forcePush"]), "bash")
    assert _rules(line.format("Get-Date"), "bash") == set()


def test_a_script_inside_a_further_reading_is_read_the_same_way():
    inner = "Write-Output (1)#''\ngit push --force\n# ''"
    assert "forcePush" in _rules(f"Write-Output (1)#'\niex '{inner}'\n# '")


def test_bash_text_is_not_read_again(monkeypatch):
    monkeypatch.setattr(crew_psreread, "plain", lambda _text: pytest.fail("read again"))
    assert _rules("echo a#'b' ${x} # it's", "bash") == set()


def test_a_dispatch_past_a_doubtful_quote_is_judged():
    ctx = {"dispatch": {"workflows": {"deploy.yml": "prod"}, "nonProd": [], "problem": "",
                        "dispatchProblem": ""}}
    text = _text(SHAPES["comment after a group"], "gh workflow run deploy.yml")
    assert cloud_guard.DEPLOY_RULE in _rules(text, ctx=ctx)


def test_a_further_reading_goes_to_the_dispatch_gate(monkeypatch):
    monkeypatch.setattr(cloud_guard, "dispatch_gate",
                        lambda text, *_a: None if "'" in text else {"what": "gated reading"})
    found = cloud_guard.scan("powershell", _text(SHAPES["comment after a group"], "Get-Date"), ctx={})
    assert "gated reading" in [f.what for f in found]


# --- texts that are never copied ----------------------------------------------

# Over the length bound, opening many groups, or holding the stop-parsing token:
# the ordinary reading is the whole judgement.
NOT_COPIED = {
    "the token, then a comment": "cmd --% /c echo \"a|b\" > x.txt # don't terraform destroy",
    "the token before a doubtful quote": "Write-Output --% '\ngit push --force\n# '",
    "the token in a script a bash line hands over": "pwsh -Command \"cmd --% /c echo # don't terraform destroy\"",
    "the token, then a comment that hides a push": "Write-Output --% x\nWrite-Output (1)#'\ngit push --force\n# '",
    "a long bash line that hands over a short script":
        "pwsh -Command \"Write-Output (1)#'\ngit push --force\n# '\" # " + "x" * 5_000,
    "braced openers": "${" * 8000,
    "hashes": "#" * 16_000,
    "a word of hashes": "a" + "#" * 16_000,
    "block comment openers": "<#" * 8000,
    "nested here-strings": ("Write-Output ${a'}\n" + "@\"\n$(" * 900)[:4096],
    "nested subexpressions": ("Write-Output ${a'}\n" + "$(" * 2048)[:4096],
    "a long script": "Write-Output ${a'}; git push --force origin main\n# '\n" + "Get-Date\n" * 600,
}


def _judged(text):
    ctx, found = {}, []
    shell = "bash" if text.startswith("pwsh ") else "powershell"
    work = line_events(lambda: found.extend(cloud_guard.scan(shell, text, ctx=ctx)), READERS)
    return found, ctx, work


@pytest.mark.parametrize("name", NOT_COPIED)
def test_a_text_that_is_not_copied_is_judged_as_before(name, monkeypatch):
    found, ctx, work = _judged(NOT_COPIED[name])
    monkeypatch.setattr(cloud_guard, "_reread", lambda *_a: [])
    before, before_ctx, before_work = _judged(NOT_COPIED[name])
    assert (found, ctx) == (before, before_ctx)
    assert work <= before_work + 1_000, (before_work, work)


def test_the_group_bound():
    text = "Write-Output ${a'}; git push --force origin main\n# '\n#"
    assert "forcePush" in _rules(text + "(" * crew_psreread.GROUPS)
    assert "forcePush" not in _rules(text + "(" * (crew_psreread.GROUPS + 1))


def test_the_length_bound():
    text = "Write-Output ${a'}; git push --force origin main\n# '\n#"
    at_bound = text + "x" * (crew_psreread.LIMIT - len(text))
    assert "forcePush" in _rules(at_bound)
    assert "forcePush" not in _rules(at_bound + "x")


# --- they only add ------------------------------------------------------------

def test_every_finding_of_the_ordinary_reading_is_kept():
    for shape in SHAPES.values():
        for command in GUARDED.values():
            text = command + "\n" + _text(shape, "Get-Date")
            ordinary = cloud_guard._scan("powershell", text, ctx={})  # pylint: disable=protected-access
            assert cloud_guard.scan("powershell", text, ctx={})[:len(ordinary)] == ordinary


def test_one_line_shape_refusal_is_enough(monkeypatch):
    monkeypatch.setattr(cloud_guard, "_literal_gate", lambda _shell, text: cloud_guard.Finding(
        cloud_guard.UNREADABLE_RULE, text, "line shape", None, True, None))
    found = cloud_guard.scan("powershell", _text(SHAPES["comment after a group"], "git push --force"), ctx={})
    assert [f.what for f in found].count("line shape") == 1


def test_a_git_finding_of_a_further_reading_is_not_the_lines_own():
    """`guards.git.allow` exempts what the line was read to hold, no more."""
    text = _text(SHAPES["comment after a group"], GUARDED["forcePush"])
    found = [f for f in cloud_guard.scan("powershell", text, ctx={}) if f.rule == "forcePush"]
    assert found and all(f.scope is None for f in found)


def test_what_a_further_reading_notes_stays_noted():
    ctx = {"cd": False}
    cloud_guard.scan("powershell", "Write-Output (1)#'\nSet-Location x\n# '", ctx=ctx)
    assert ctx["cd"] is True and ctx["commands"] >= 2


def test_the_two_readings_do_not_add_up_their_commands():
    """A saved plan's apply must be the only command, so the count may not grow
    by being read twice (`_tf_destroy`)."""
    text = _text(SHAPES["comment after a group"], "Get-Date")
    counts = []
    for judge, one in ((cloud_guard._scan, text), (cloud_guard._scan, crew_psreread.plain(text)),
                       (cloud_guard.scan, text)):  # pylint: disable=protected-access
        ctx = {}
        judge("powershell", one, ctx=ctx)
        counts.append(ctx["commands"])
    assert counts[2] == max(counts[:2]), counts


# --- the cost and the copy ----------------------------------------------------

def _work(judge, text):
    return line_events(lambda: judge("powershell", text, ctx={}), READERS)


PIECES = ["#", "${", "<#", "x@'\n", ":a'", "-a`", "'", "`", "$(", "$$(", '@"\n$(', "=$("]


@pytest.mark.parametrize("piece", PIECES)
def test_a_repeated_piece_costs_about_one_more_reading(piece):
    """Work is counted, against the same text read without the copy."""
    text = "Write-Output ${a'}\n" + piece * 4_096
    text = text[:19 + 60 * len(piece)] if "(" in piece else text[:crew_psreread.LIMIT]
    assert crew_psreread.wanted(text)
    ordinary = _work(cloud_guard._scan, text)  # pylint: disable=protected-access
    both = _work(cloud_guard.scan, text)
    assert both <= 4 * ordinary + 60 * len(text) + 10_000, (ordinary, both)


def test_scripts_nested_past_the_bound_are_refused(monkeypatch):
    monkeypatch.setattr(cloud_guard, "REREADS", 0)
    assert _rules(_text(SHAPES["comment after a group"], "Get-Date")) == {cloud_guard.UNREADABLE_RULE}
    assert _rules("Get-Date # it's") == set()


def test_text_that_needs_no_copy_is_read_once():
    assert crew_psreread.plain("$a = 'x#y'\nWrite-Output \"b $($a.Length)\"\n") is None


COPIES = {
    "a comment is blank": ("a # it's\nb", "a       \nb"),
    "a block comment is blank": ("a <# '\n' #> b", "a           b"),
    "a hash inside a word stays": ("a#b 'c'", None),
    "a label takes its quote": (":a'\nb", ":ax\nb"),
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
def test_a_long_script_of_ordinary_constructs_is_allowed(name):
    for text in (_script(PLAIN[name], 20_000), PLAIN[name] * 60):
        assert _rules(text) == set()


@pytest.mark.parametrize("rule", GUARDED)
@pytest.mark.parametrize("name", PLAIN)
def test_an_ordinary_construct_hides_nothing_after_it(name, rule):
    for shape in ("braced name", "comment after a group"):
        assert rule in _rules(PLAIN[name] + _text(SHAPES[shape], GUARDED[rule]))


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
