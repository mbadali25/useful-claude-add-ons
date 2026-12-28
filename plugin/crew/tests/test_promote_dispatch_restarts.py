"""CLDDEV-366: promote-gate reads a PowerShell command again from each place
where crew's reader and PowerShell may disagree on where a string or a comment
ends (`_promote_dispatch._ps_restarts`).

Both directions, on `_promote_dispatch.decide`, the function every promote gate
calls. Commands are only ever judged as text:

- must-block: a dispatch the gate cannot read is could-not-tell wherever it
  stands;
- must-allow: the same shapes around ordinary commands run untouched.

The extra readings only add: a last group holds that what the ordinary reading
found is kept. `promote_false_block_mutations.py` names the mutations that must
turn these red.
"""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import _promote_dispatch as helper
from test_promote_dispatch_false_blocks import (  # noqa: F401  pylint: disable=unused-import
    ADMIN, ADMIN_ALLOW, _declared, _verdict)

HIDDEN = "& $g $w run deploy.yml"

BLOCK = {
    "token, single": f"Write-Output --% '\n{HIDDEN}\n# '",
    "token, double": f'Write-Output --% "\n{HIDDEN}\n# "',
    "token after an assignment": f"$x = 1; Write-Output --% '\n{HIDDEN}\n# '",
    "token after a property": f"$x.y; Write-Output --% '\n{HIDDEN}\n# '",
    "token, a pipe": f"Write-Output --% ' | {HIDDEN}\n# '",
    "token, a comment opener": f"Write-Output --% <# | {HIDDEN}\n#>",
    "braced name": f"Write-Output ${{a'}}; {HIDDEN}\n# '",
    "braced name in a string": f"\"${{a$(}}\"; {HIDDEN}; \")\"",
    "comment after a group": f"Write-Output (1)#'\n{HIDDEN}\n# '",
    "comment in a subexpression": f"\"$(1 #'\n)\"; {HIDDEN}\n# '",
    "comment opener in a word": f"Write-Output a<#\n{HIDDEN}\n#>",
    "doubled dollar": f"Write-Output \"$$(\"; {HIDDEN}; \")\"",
    "subexpression in a word": f"Write-Output =$(\")a\n{HIDDEN}\n# \"",
    "at sign in a word": f"Write-Output a@'\n'; {HIDDEN}\n# '\n'@",
    "here-string in a here-string":
        f"$t = @\"\n$(@\"\nx\n\"@)\n\"@; {HIDDEN}\n# \"",
    "a word that starts with a hash": f"Write-Output ${{b'}}#; {HIDDEN}\n# '",
}

ALLOW = {
    "token, balanced quotes": "git log --% --format='%h' -3\nWrite-Output 'done'",
    "token, an apostrophe before an ordinary command":
        "icacls a.txt --% /grant 'x\nGet-ChildItem -Name\n# '",
    "token, an undeclared literal dispatch after it":
        "git log --% '\ngh workflow run other.yml -f x=1",
    "token, then a comment line": "git log --% -3\n# it's done",
    "token named in a string": "Write-Output 'pass --% to git'\nGet-Date",
    "braced name": "$x = 1\nWrite-Output \"${x}px\"",
    "apostrophes in comments":
        "$d = (Get-Date) # don't cache\nWrite-Output (1) # it's fine\nGet-Date",
    "a here-string holding prose":
        "$t = @'\nit's (a) #1 note, don't run it\n'@\nWrite-Output $t",
    "a nested index in a string": "Write-Output \"$($x['a']) of $($x['b'])\"",
}


@pytest.mark.parametrize("name", BLOCK)
def test_a_dispatch_past_a_doubtful_quote_is_could_not_tell(name):
    assert _verdict(BLOCK[name], "powershell").startswith("block:")


@pytest.mark.parametrize("name", ALLOW)
def test_an_ordinary_command_past_a_doubtful_quote_runs(name):
    assert _verdict(ALLOW[name], "powershell") == "allow"


# CLDDEV-365: the administrator check is cleared only on a line the whitelist
# passes, so it vouches for none of the shapes above, wherever it stands.
ADMIN_AROUND = {
    "before": "{admin}; {block}",
    "on the line before": "{admin}\n{block}",
    "after": "{block}\n{admin}",
    "both sides": "{admin}\n{block}\n{admin}",
    "the reported line before": "{line}\n{block}",
    "in a condition before": "if ({admin}) {{ 1 }}\n{block}",
}
ADMIN_HIDDEN = {
    "token after the user name program": f"{ADMIN}; whoami --% '\n{HIDDEN}\n# '",
    "token after the time zone": f"{ADMIN}; Get-TimeZone --% \"\n{HIDDEN}\n# \"",
    "token, a pipe after the user name program":
        f"{ADMIN}; whoami --% ' | {HIDDEN}\n# '",
    "token before the check":
        f"whoami --% '\n{HIDDEN}\n# '; {ADMIN}",
    "token in the condition's body":
        f"if ({ADMIN}) {{ whoami --% '\n{HIDDEN}\n# '\n}}",
    "the check inside the doubtful string":
        f"whoami --% '({ADMIN})\n{HIDDEN}\n# '",
    "a literal dispatch with a variable target past the token":
        f"{ADMIN}; whoami --% '\ngh workflow run $w\n# '",
}


@pytest.mark.parametrize("where", ADMIN_AROUND)
@pytest.mark.parametrize("name", BLOCK)
def test_an_administrator_check_hides_no_dispatch_past_a_doubtful_quote(name, where):
    line = ADMIN_AROUND[where].format(
        admin=ADMIN, block=BLOCK[name], line=ADMIN_ALLOW["the reported line"])
    assert _verdict(line, "powershell").startswith("block:")
    assert helper._ps_admin_check_out(line) == line  # pylint: disable=protected-access


@pytest.mark.parametrize("name", ADMIN_HIDDEN)
def test_a_command_cleared_with_the_administrator_check_hides_no_dispatch(name):
    line = ADMIN_HIDDEN[name]
    assert _verdict(line, "powershell").startswith("block:")
    assert helper._ps_admin_check_out(line) == line  # pylint: disable=protected-access


def test_the_mask_does_not_vouch_for_a_text_holding_the_token():
    assert helper._ps_mask("Write-Output 'a'") is not None  # pylint: disable=protected-access
    assert helper._ps_mask("Write-Output --% 'a'") is None  # pylint: disable=protected-access


def test_a_script_a_bash_line_hands_to_powershell_is_read_the_same_way():
    line = "pwsh -Command \"Write-Output --% '\n& \\$g \\$w run deploy.yml\n# '\""
    assert _verdict(line, "bash").startswith("block:")
    assert _verdict("pwsh -Command \"Get-Date # it's\nGet-Date\"", "bash") == "allow"


def test_too_much_text_to_read_again_is_could_not_tell(monkeypatch):
    line = ALLOW["token, balanced quotes"]
    monkeypatch.setattr(helper, "_PS_RESTART_CHARS", 5)
    assert _verdict(line, "powershell").startswith("block:")


def test_what_the_ordinary_reading_found_is_kept_when_a_restart_blocks(monkeypatch):
    """The retry without the declared deploy must not drop a record."""
    dev = "gh workflow run deploy.yml -f environment=development"
    real = helper._decide_text  # pylint: disable=protected-access

    def reads(command, shell, maps, plain=False):
        if command == "RESTART":
            raise helper.Block("could not tell")
        return real(command, shell, maps, plain)

    monkeypatch.setattr(helper, "_decide_text", reads)
    monkeypatch.setattr(helper, "_ps_restarts",
                        lambda command: ["RESTART"] if dev in command else [])
    assert helper.decide(dev, "powershell") == ["env\tdev"]
