"""CLDDEV-367: the cloud guard judges PowerShell text again from each place where
its reader and PowerShell may disagree on where a string or a comment ends
(`crew_psreread.readings`, `cloud_guard._reread`).

Text is only ever judged, never run. Both directions: a guarded command is
refused wherever it stands, and the same shapes around ordinary commands are
allowed. The further readings only add, which the last group holds.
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
    "token, single": "Write-Output --% '\n@\n# '",
    "token, double": 'Write-Output --% "\n@\n# "',
    "token, a pipe": "Write-Output --% ' | @\n# '",
    "token, a second pipe": "Write-Output --% ' | Out-Null | @\n# '",
    "token, a comment opener": "Write-Output --% <# | @\n#>",
    "braced name": "Write-Output ${a'}; @\n# '",
    "braced name in a string": '"${a$(}"; @; ")"',
    "comment after a group": "Write-Output (1)#'\n@\n# '",
    "comment in a subexpression": "\"$(1 #'\n)\"; @\n# '",
    "comment opener in a word": "Write-Output a<#\n@\n#>",
    "comment opener after an escaped blank": "Write-Output `\t<#\n@\n#>",
    "doubled dollar": 'Write-Output "$$("; @; ")"',
    "subexpression in a word": 'Write-Output =$(")a\n@\n# "',
    "at sign in a word": "Write-Output a@'\n'; @\n# '\n'@",
    "here-string in a here-string": '$t = @"\n$(@"\nx\n"@)\n"@; @\n# "',
    "a word that starts with a hash": "Write-Output ${b'}#; @\n# '",
    "a hash after a braced name": "Write-Output ${b}#; @",
    "quote in a label": "Write-Output 1\n:a'\n@\n# '",
    "backtick in a parameter": "Write-Output -x`; @",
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
    "a variable set before the place": "$c = 'aws'; Write-Output --% '\n& $c s3 rb s3://example\n# '",
    "past two places": "Write-Output ${a'}; $c = 'aws'; Write-Output --% '\n& $c s3 rb s3://example\n# '",
    "words after the token": "aws --% s3 \"rb s3://example",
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
    line = "pwsh -Command \"Write-Output --% '\n{}\n# '\""
    assert "forcePush" in _rules(line.format(GUARDED["forcePush"]), "bash")
    assert _rules(line.format("Get-Date"), "bash") == set()


def test_a_script_inside_a_further_reading_is_read_the_same_way():
    inner = "Write-Output --% ''\ngit push --force\n# ''"
    assert "forcePush" in _rules(f"Write-Output --% '\niex '{inner}'\n# '")


def test_bash_text_is_not_read_again(monkeypatch):
    monkeypatch.setattr(crew_psreread, "readings", lambda *_a: pytest.fail("read again"))
    assert _rules("echo a#'b' ${x} # it's", "bash") == set()


def test_a_dispatch_past_a_doubtful_quote_is_judged():
    ctx = {"dispatch": {"workflows": {"deploy.yml": "prod"}, "nonProd": [], "problem": "",
                        "dispatchProblem": ""}}
    text = _text(SHAPES["token, single"], "gh workflow run deploy.yml")
    assert cloud_guard.DEPLOY_RULE in _rules(text, ctx=ctx)


def test_a_further_reading_goes_to_the_dispatch_gate(monkeypatch):
    monkeypatch.setattr(cloud_guard, "dispatch_gate",
                        lambda text, *_a: None if "--%" in text else {"what": "gated reading"})
    found = cloud_guard.scan("powershell", _text(SHAPES["token, single"], "Get-Date"), ctx={})
    assert "gated reading" in [f.what for f in found]


# --- they only add ------------------------------------------------------------

def test_every_finding_of_the_ordinary_reading_is_kept():
    for shape in SHAPES.values():
        for command in GUARDED.values():
            text = command + "\n" + _text(shape, "Get-Date")
            ordinary = cloud_guard._scan("powershell", text, ctx={})  # pylint: disable=protected-access
            assert cloud_guard.scan("powershell", text, ctx={})[:len(ordinary)] == ordinary


def test_a_git_finding_of_a_further_reading_is_not_the_lines_own():
    """`guards.git.allow` exempts what the line was read to hold, no more."""
    text = _text(SHAPES["token, single"], GUARDED["forcePush"])
    found = [f for f in cloud_guard.scan("powershell", text, ctx={}) if f.rule == "forcePush"]
    assert found and all(f.scope is None for f in found)


def test_what_a_further_reading_notes_stays_noted():
    ctx = {"cd": False}
    cloud_guard.scan("powershell", "Write-Output --% '\nSet-Location x\n# '", ctx=ctx)
    assert ctx["cd"] is True and ctx["commands"] >= 2


# --- the bound ----------------------------------------------------------------

def test_too_much_text_to_read_again_is_refused():
    text = "Write-Output ${a'}\n" * 2000
    work = line_events(lambda: _rules(text), READERS)
    assert _rules(text) == {cloud_guard.UNREADABLE_RULE}
    assert work < 6_000_000, work


def test_a_text_past_the_bound_is_refused(monkeypatch):
    monkeypatch.setattr(crew_psreread, "readings",
                        lambda _text, spend: iter([spend(cloud_guard.REREAD_CHARS + 1)]))
    assert _rules("Get-Date") == {cloud_guard.UNREADABLE_RULE}


def test_a_long_ordinary_script_is_read_once():
    line = "$h = $h.Replace('old', '<li style=\"color:#0E2841\">it''s</li>') # don't\n"
    assert not list(crew_psreread.readings(line * 500, lambda _size: None))
    assert _rules(line * 500) == set()


AGREED = {
    "here-string": "Write-Output @'\n${a'} it's a#'b'\n'@",
    "expanding here-string": 'Write-Output @"\n${x} is a#\'b\'\n"@',
    "strings": "Write-Output 'a#b' \"it's $x\" 'don''t' # don't",
}


@pytest.mark.parametrize("name", AGREED)
def test_agreed_text_is_not_read_again(name):
    assert not list(crew_psreread.readings(AGREED[name], lambda _size: None))


def test_a_label_puts_the_text_in_doubt():
    text = "Write-Output 1\n:a\"\n" + GUARDED["cloudDestructive"] + '\n# "\n'
    assert "cloudDestructive" in _rules(text)


def test_a_tail_that_starts_with_a_hash_is_not_a_comment():
    tails = list(crew_psreread.readings("Write-Output ${b'}#; Get-Date", lambda _size: None))
    assert tails and not any(one.startswith("#") for one in tails)


ODD_BLANKS = {"next line": "\x85", "no-break space": "\xa0", "vertical tab": "\x0b",
              "form feed": "\x0c", "line separator": "\u2028", "ideographic space": "\u3000"}


@pytest.mark.parametrize("rule", GUARDED)
@pytest.mark.parametrize("name", ODD_BLANKS)
def test_a_comment_after_an_unusual_blank_hides_nothing(name, rule):
    shape = "Write-Output a" + ODD_BLANKS[name] + "#'\n{}\n# '"
    assert rule in _rules(shape.format(GUARDED[rule]))
    assert _rules(shape.format("Get-Date")) == set()


@pytest.mark.parametrize("piece", ["#", "${", "--%|", "<#", "x@'\n", ":a'", "-a`", "'", "`"])
def test_a_repeated_piece_is_answered_in_bounded_work(piece):
    text = "Write-Output ${a'}" + piece * 5_000
    assert line_events(lambda: _rules(text), READERS) < 12_000_000


# Ordinary PowerShell: none of it puts the text in doubt, however much of it
# there is, so it is read once.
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
        assert not list(crew_psreread.readings(text, lambda _size: None))
        assert _rules(text) == set()


@pytest.mark.parametrize("rule", GUARDED)
@pytest.mark.parametrize("name", PLAIN)
def test_an_ordinary_construct_hides_nothing_after_it(name, rule):
    for shape in ("token, single", "comment after a group"):
        assert rule in _rules(PLAIN[name] + _text(SHAPES[shape], GUARDED[rule]))


@pytest.mark.parametrize("times", [100, 250, 400])
def test_nested_groups_are_read_again_only_so_far(times, monkeypatch):
    """Counted in `crew_psreread.cost`, the work of the further readings."""
    spent, keep = [], cloud_guard._scan  # pylint: disable=protected-access

    def counting(shell, text, *rest):  # rest: env, depth, ctx, seq
        if rest[1] == 1 and cloud_guard._REREADING["on"]:  # pylint: disable=protected-access
            spent.append(crew_psreread.cost(text))
        return keep(shell, text, *rest)

    monkeypatch.setattr(cloud_guard, "_scan", counting)
    assert cloud_guard.UNREADABLE_RULE in _rules("$$(" * times)
    assert sum(spent) <= cloud_guard.REREAD_CHARS, sum(spent)


DOUBT = "Write-Output ${a'}\n"


def _places(text):
    return len(list(crew_psreread.readings(text, lambda _size: None)))


def test_nothing_in_a_plain_braced_name_is_a_place():
    assert _places(DOUBT + PLAIN["a braced name"] * 9) == _places(DOUBT + "Get-Date\n" * 9)


def test_a_plain_subexpression_is_not_a_place():
    assert _places(DOUBT + "$t = $(@'\nit's\n'@)\n") == _places(DOUBT + "Get-Date\n")


def test_a_plain_here_string_is_not_a_place():
    assert _places(DOUBT + PLAIN["a here-string with a subexpression"]) == _places(DOUBT + "Get-Date\n")


def test_every_mutation_anchor_is_present_exactly_once():
    import reread_mutations  # pylint: disable=import-outside-toplevel
    for label, target, find, _replace, test in reread_mutations.REREAD_MUTATIONS:
        with open(target, encoding="utf-8", newline="") as fh:
            text = fh.read().replace("\r\n", "\n")
        assert text.count(find) == 1, label
        assert test.split("::", 1)[1].split("[", 1)[0] in globals(), label
