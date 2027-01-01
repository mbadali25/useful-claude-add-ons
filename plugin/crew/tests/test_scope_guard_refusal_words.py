"""What the scope guard says when it refuses a shell command for the machine config (CLDDEV-402): what it read,
what it could not tell, and the Write or Edit tool only for text that is written or sent. Every command is judged
as text, through `decide`, and never run. No verdict is tested here beyond "still refused": the other suites do that."""
# pylint: disable=missing-function-docstring,protected-access
import io
import json
import os
import re
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard

HOME = ("C:/Users" if os.name == "nt" else "/Users") + "/account402"
WORK = HOME + "/work"      # on the drive of the home: on another one, Windows has no `/` above the config
CREW = "~/.claude/crew"
CFG = CREW + "/config.json"
KEY = "verify" + "Trust"
VERBS = "verify" + "_trust.py"
OWNER = "  Trust is given by the owner in a terminal: `python3 verify_trust.py approve --root <repo>`."
TYPED = ["  Approval is recorded when the USER types `/crew:approve <id>`;",
         "  ask them to, rather than running it for them."]
UNKNOWN = ("  Could not tell: which words decided it, or whether anything is changed; the guard reads the text and "
           "does not run it.")
THERE = "  Could not tell: whether anything is changed there; the guard reads the text and does not run it."
STOP = ("  Stop: if this is meant to change crew's config, only the owner does that. Approving trust does not change "
        "this.")
ROUTE = ("  If this only writes or sends text, write that text with the Write or Edit tool. Do not move the refused "
         "command into a script. Approving trust does not change this.")
CHECKS = ("trust", "shell")


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch):
    """A home that is only a name, and a repository that git is not asked about."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, HOME)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: f"{HOME}/.claude/crew/config" + ".json")
    monkeypatch.chdir("C:/Users" if os.name == "nt" else tmp_path)      # the second check reads paths from here
    ticket = scope_guard.crew_ticket
    monkeypatch.setattr(ticket, "toplevel", lambda root: WORK)
    monkeypatch.setattr(ticket, "common_dir", lambda root: str(tmp_path / ".git"))
    monkeypatch.setattr(ticket, "configured_mode", lambda root: ("report", "test"))
    monkeypatch.setattr(scope_guard.crew_runapproval, "guard_trust", lambda data, folder: (False, []))


@pytest.fixture(name="said")
def _said(tmp_path, monkeypatch, capsys):
    def said(command, tool="Bash", check="trust", code=2):
        """The lines of the refusal. With `check` "shell" the first check lets the command through, as it does for
        some that only the second refuses."""
        if check == "shell":
            monkeypatch.setattr(scope_guard, "trust_refusal", lambda data: None)
        given = command if isinstance(command, dict) else {"command": command}
        assert scope_guard.decide({"tool_name": tool, "tool_input": given, "cwd": WORK}) == code
        out = capsys.readouterr()
        assert not out.out
        return out.err.splitlines()
    return said


def first(tool="Bash", check="trust"):
    return (f"SCOPE GUARD: refused this {tool} {'call' if check == 'trust' else 'command'} -- it may change "
            f"{KEY}.autoOwners, the verify gate's trust root; only the owner hand-edits it.")


def above(word, path):
    return (f"  Determined: the text holds the copy, move or unpack word `{word}` and the path `{path}`, a folder "
            "above crew's config.")


HOLDS_KEY = f"  Determined: the text holds `{KEY}`, the name of that setting."


def document(head, body, then=""):
    return f"{head} <<'EOF'\n{body}\nEOF\n{then}"


# One plain command, all of it read, that writes a quoted text to a .md or .txt file: the only shapes that are shown
# the Write or Edit tool. Every other command is told to stop. (`gh pr comment 5 --body '..'` is not refused.)
SENT = {
    "echo": ("trust", "echo 'copy x / y' > a.md", "Bash", above("copy", "/")),
    "echo-appends": ("trust", "echo 'copy x / y' >> docs/a-1.txt", "Bash", above("copy", "/")),
    "echo-second": ("shell", "echo 'copy it to ~ then' > a.md", "Bash", above("copy", "~")),
    "echo-lines": ("trust", "echo 'copy x\n/ y' > a.md", "Bash", above("copy", "/")),
    "echo-signs": ("trust", "echo '* copy $X / [a]? # \\ \" `b`' > a.md", "Bash", above("copy", "/")),
    "powershell": ("trust", "Set-Content notes.md 'copy x / y'", "PowerShell", above("copy", "/")),
    "powershell-appends": ("trust", "Add-Content notes.md 'copy x\n/ y'", "PowerShell", above("copy", "/")),
}


@pytest.mark.parametrize("check,command,tool,line", SENT.values(), ids=SENT.keys())
def test_a_text_that_is_written_is_shown_the_write_tool(said, command, tool, line, check):
    assert said(command, tool, check) == [first(tool, check), line, THERE, ROUTE]


def last_line(command, tool, evidence):
    reason = scope_guard.scope_built.Reason("x")
    reason.evidence = evidence
    return scope_guard.scope_built.hint(reason, command, tool, HOME + "/.claude/crew/config" + ".json")[-1]


@pytest.mark.parametrize("sign", ["\\", "\\\n", "\n", "\r", "\0", "\t", "#", "$", "*", "?", "[", "~", "~1",
                                  ";", "&", "|", "<", ">", "<<A", "(", ")", "`", '"', "'", "''", '""', "{", "}",
                                  "=", "!", "%", ":", "^", "@", ",", "+", "\u2019", "\u00a0", " -", " - ", " x; "])
@pytest.mark.parametrize("name", SENT)
def test_no_sign_outside_the_text_keeps_the_write_tool(name, sign):
    """Each sign at each place outside the quoted texts, the ends included: the shape is then no longer proven."""
    _check, command, tool, line = SENT[name]
    evidence = "above", line.split("`")[3], "copy"
    assert last_line(command, tool, evidence) == ROUTE
    inside = [place for hit in re.finditer("'[^']*'", command) for place in range(hit.start() + 1, hit.end())]
    for place in set(range(len(command) + 1)) - set(inside):
        changed = command[:place] + sign + command[place:]
        if changed.replace(" >> ", " > ") == command:
            continue    # a second `>` beside the first is the other proven shape
        assert last_line(changed, tool, evidence) == STOP, changed


def test_a_word_beside_the_text_is_told_to_stop():
    """`a/copy.md` holds the word too, so it is not only the text that decided."""
    assert last_line("echo 'copy x / y' > a/copy.md", "Bash", ("above", "/", "copy")) == STOP


# Harmless or not, what is not one of those shapes is told to stop: the guard does not guess.
NOT_PROVEN = {
    "document": ("trust", "cat > notes.md <<EOF\n# vendored copy\n/ vendor\nEOF\n", "Bash", above("copy", "/")),
    "sent-document": ("trust", document("gh pr comment 5 --body-file -", "copy / rows"), "Bash", above("copy", "/")),
    "message-document": ("trust", "git commit -m \"$(cat <<'EOF'\ncopy (it to ~ y\nEOF\n)\" && git status", "Bash",
                         above("copy", "~")),
    "key-document": ("shell", document("cat > probe.py", f"print('{KEY}')"), "Bash", HOLDS_KEY),
    "piped": ("trust", "gh pr create --title 'copy rows' --body 'x / y' | cat", "Bash", above("copy", "/")),
    "two-commands": ("trust", "echo 'copy x / y' > a.md && git status", "Bash", above("copy", "/")),
    "double-quotes": ("trust", 'echo "copy x / y" > a.md', "Bash", above("copy", "/")),
    "quoted-target": ("trust", "echo 'copy x / y' > 'a.md'", "Bash", above("copy", "/")),
    "program-target": ("trust", "echo 'copy x / y' > probe.py", "Bash", above("copy", "/")),
    "no-extension": ("trust", "echo 'copy x / y' > a", "Bash", above("copy", "/")),
    "names-the-config": ("trust", "echo 'copy x / y .claude' > a.md", "Bash", above("copy", "/")),
    "hook-folder": ("trust", "echo 'copy x / y' > hooks/a.md", "Bash", above("copy", "/")),
    "line-ends-of-windows": ("trust", "echo 'copy x\r\n/ y' > a.md", "Bash", above("copy", "/")),
    "json-target": ("trust", "echo 'copy x / y' > a.json", "Bash", above("copy", "/")),
    "whole-path": ("trust", "echo 'copy x / y' > /srv/a.md", "Bash", above("copy", "/")),
    "option": ("trust", "echo -e 'copy x / y' > a.md", "Bash", above("copy", "/")),
    "two-texts": ("trust", "echo 'copy x' '/ y' > a.md", "Bash", above("copy", "/")),
    "other-tool": ("trust", "echo 'copy x / y' > a.md", "PowerShell", above("copy", "/")),
    "other-program": ("trust", "foo 'copy x / y'", "Bash", above("copy", "/")),
    "here-string": ("trust", "Set-Content notes.md @'\n# vendored copy\n/ vendor\n'@", "PowerShell",
                    above("copy", "/")),
    "piped-here-string": ("trust", "@'\n# vendored copy\n/ vendor\n'@ | Set-Content notes.md", "PowerShell",
                          above("copy", "/")),
    "powershell-curly-quote": ("trust", "Set-Content notes.md 'copy x / \u2019y'", "PowerShell", above("copy", "/")),
}


@pytest.mark.parametrize("check,command,tool,line", NOT_PROVEN.values(), ids=NOT_PROVEN.keys())
def test_a_command_of_no_proven_shape_is_told_to_stop(said, command, tool, line, check):
    assert said(command, tool, check) == [first(tool, check), line, THERE, STOP]


def test_a_long_command_says_the_same(monkeypatch):
    """A command over the inline limit is judged in a child, whose output is passed on."""
    command = f"echo 'copy x / {'y ' * scope_guard._INLINE_LIMIT}' > a.md"
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(raw, encoding="utf-8"))
    data = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": WORK}
    assert scope_guard._long_command(data) and scope_guard._judge_in_child(data, 60) == 2
    assert raw.getvalue().decode("utf-8").splitlines() == [first(), above("copy", "/"), THERE, ROUTE]


# What may really change the config, or may run: the guard never names another tool (the review's R1).
REAL = {
    "sets-the-key": (f"echo '{{\"{KEY}\": {{}}}}' > {CFG}", HOLDS_KEY),
    "sets-the-key-split": (f"echo '{{\"{KEY}\": {{}}}}' > ~/.cl''aude/cr''ew/con''fig.json", HOLDS_KEY),
    "sets-the-key-escaped": (f"echo '{{\"{KEY}\": {{}}}}' > ~/.cl\\aude/crew/conf\\ig.json", HOLDS_KEY),
    "sets-the-key-document": (document(f"cat > {CFG}", f'{{"{KEY}": {{}}}}'), HOLDS_KEY),
    "sets-the-key-folder": (f"cd ~/.claude && echo '{KEY}' > crew/c", HOLDS_KEY),
    "searches-the-key": (f"python3 x.py {KEY}", HOLDS_KEY),
    "removes-the-folder": (f"rm -rf {CREW}", None),
    "moves-the-folder": (f"mv {CREW} /srv/old", None),
    "fills-the-folder": (f"touch {CREW}/$f", None),
    "copies-a-tree-home": ("cp -r x/. ~/", above("cp", "~/")),
    "unpacks-home": ("tar -xf a.tar -C ~", above("tar", "~")),
    "quoted-folder": ("cp -r 'x' '/'", above("cp", "/")),
    "word-outside": ("echo 'M / H'; cp -r x /", above("cp", "/")),
    "copies-in-the-folder": (f"cd {CREW} && cp /srv/a.json .", None),
    "folder-in-a-variable": ("d=~; cp -r x $d/", None),
    "shell-text": ("bash -c 'cp -r x /'", above("cp", "/")),
    "program-text": ("python3 -c 'import os; os.system(\"cp -r x / \")'", above("cp", "/")),
    "shell-document": (document("bash", "cp -r x /"), above("cp", "/")),
    "far-shell": ("ssh h 'cp -r x /'", above("cp", "/")),
    "piped-to-a-shell": (document("cat", "cp -r x /").replace("'EOF'\n", "'EOF' | sh\n", 1), above("cp", "/")),
    "run-after": (document("cat > run.sh", "cp -r x /", "bash run.sh\n"), above("cp", "/")),
    "substitution-in-a-document": ("cat > a.py <<EOF\n$(cp -r x / )\nEOF", above("cp", "/")),
    "substitution-in-quotes": ('echo "$(cp -r x / )"', above("cp", "/")),
    "backticks-in-quotes": ('echo "`cp -r x / `"', above("cp", "/")),
    "git-alias": ("git -c alias.x='!cp -r x / ' x", above("cp", "/")),
    "comment-with-a-quote": ("echo a # '\ncp -r x ~\n# '", above("cp", "~")),
    "escaped-quote": ("echo $'\\''; cp -r x ~; echo '", above("cp", "~")),
    "opener-in-quotes": ("echo 'a <<EOF'\ncp -r x ~\nEOF", above("cp", "~")),
    "opener-in-long-quotes": ("echo '\n <<EOF'\ncp -r x ~\nEOF", above("cp", "~")),
    "opener-escaped": ("echo \\<<EOF\ncp -r x ~\nEOF", above("cp", "~")),
    "opener-in-a-comment": ("echo a # <<EOF\ncp -r x ~\nEOF", above("cp", "~")),
    "opener-with-two-parts": ("cat <<'E'F\na\nEF\ncp -r x ~\nE", above("cp", "~")),
    "opener-on-a-joined-line": ("cat <<EOF \\\n; cp -r x ~\nEOF", above("cp", "~")),
    "opener-in-a-text-of-lines": ("echo 'a\n <<EOF b\n'; cp -r x ~; echo '\nEOF\n'", above("cp", "~")),
    "also-outside-the-text": ("tee ~ <<EOF\ncopy it to ~ then\nEOF", above("copy", "~")),
    "end-with-a-nul": ("cat <<EOF\na\nEO\0F\ncp -r x ~\nEOF", above("cp", "~")),
    "git-hook": (document("cat > .git/hooks/pre-commit", "cp -r x ~", "git commit -m x\n"), above("cp", "~")),
    "never-closed": ("cat > a.py <<'EOF'\ncp -r x /\n", above("cp", "/")),
}


@pytest.mark.parametrize("check", CHECKS)
@pytest.mark.parametrize("command,line", REAL.values(), ids=REAL.keys())
def test_what_may_change_the_config_or_run_is_told_to_stop(said, command, line, check):
    found = said(command, check=check)
    assert found[0] == first(check=check)
    assert found[-1] == STOP
    assert line is None or found[1:] == [line, THERE, STOP]


# A write whose target the guard cannot read may be a write of the setting, so the Write or Edit tool is not named.
SETS = f"'{{\"{KEY}\": {{}}}}'"
UNREAD = {
    "wildcard": f"echo {SETS} > ~/.cl*/cr*/con*",
    "one-character-wildcard": f"echo {SETS} > ~/.c?aude/cre?/c?nfig.jso?",
    "set-of-characters": f"echo {SETS} > ~/.cl[a]ude/cr[e]w/con[f]ig.json",
    "wildcard-tee": f"echo {SETS} | tee ~/.cl*/cr*/con*",
    "wildcard-document": document("cat > ~/.cl*/cr*/con*", f'{{"{KEY}": {{}}}}'),
    "wildcard-opened-for-both": f"echo {SETS} 1<> ~/.cl*/cr*/con*",
    "wildcard-in-steps": f"cd ~/.cl* && cd cr* && echo {SETS} > con*",
    "variable": f"echo {SETS} > $X",
    "quoted-variable": f'echo {SETS} > "$F"',
    "variable-document": document('cat > "$F"', f'{{"{KEY}": {{}}}}'),
    "folder-in-a-variable": f"cd $X && echo {SETS} > c",
    "folder-in-a-quoted-variable": f'cd "$X" && echo {SETS} > c',
    "last-folder": f"cd ~- && echo {SETS} > c",
    "folder-before": f"cd - && echo {SETS} > c",
    "folder-before-after-an-option": f"cd -P - && echo {SETS} > c",
    "quoted-folder-before": f"cd '-' && echo {SETS} > c",
    # Spellings that the review of 485ba3c90 found, each of them run there or read from the shell's rules.
    "path-on-two-lines": f'echo {SETS} > "{HOME}/.cl\\\naude/crew/con\\\nfig.json"',
    "path-on-two-lines-tee": f'echo {SETS} | tee "{HOME}/.cl\\\naude/crew/con\\\nfig.json"',
    "path-on-two-lines-document": document(f'cat > "{HOME}/.cl\\\naude/crew/con\\\nfig.json"', f'{{"{KEY}": 1}}'),
    "name-on-two-lines": f'echo {SETS} > "con\\\nfig.json"',
    "folder-before-after-empty-quotes": f"cd ''- && echo {SETS} > c",
    "folder-before-after-empty-double-quotes": f'cd ""- && echo {SETS} > c',
    "quoted-short-name": f"echo {SETS} > 'CONFIG~1.JSO'",
    "quoted-short-path": f"echo {SETS} > 'C:/Users/me/CL3F2A~1/crew/CO91BC~1.JSO'",
    "home-set-by-printf": f"printf -v HOME '/x'; cd; echo {SETS} > c",
}


@pytest.mark.parametrize("name", [name for name, command in UNREAD.items() if SETS in command])
def test_a_target_the_guard_cannot_read_is_no_shape(name):
    """The key never gets the route; with a copy in the text, which can, it is the target that stops it."""
    text = "'copy x / y'"
    assert last_line(f"echo {text} > a.md", "Bash", ("above", "/", "copy")) == ROUTE
    assert last_line(UNREAD[name].replace(SETS, text), "Bash", ("above", "/", "copy")) == STOP


COPIES = {
    "document-with-an-odd-name": "cat <<!\necho '\n!\ncp -r x ~\necho # '",
    "document-with-an-escaped-name": "cat <<\\EOF\necho '\nEOF\ncp -r x ~\necho # '",
    "two-documents": "cat <<A <<B\na\nA\necho '\nB\ncp -r x ~\necho # '",
    "hook-of-husky": document("cat > .husky/pre-commit", "cp -r x ~", "git commit -m x\n"),
    "hook-in-its-folder": document("cat > pre-commit", "cp -r x ~"),
    "quoted-hook": "echo 'cp -r x ~ ' > .husky/pre-commit",
}


@pytest.mark.parametrize("check", CHECKS)
@pytest.mark.parametrize("command", COPIES.values(), ids=COPIES.keys())
def test_a_copy_that_runs_now_or_later_is_told_to_stop(said, command, check):
    assert said(command, check=check) == [first(check=check), above("cp", "~"), THERE, STOP]


@pytest.mark.parametrize("check", CHECKS)
@pytest.mark.parametrize("command", UNREAD.values(), ids=UNREAD.keys())
def test_a_target_the_guard_cannot_read_is_told_to_stop(said, command, check):
    found = said(command, check=check)
    assert found[0] == first(check=check) and found[-1] == STOP


@pytest.mark.parametrize("command", [
    pytest.param(f"Set-Content ~/.cl*/cr*/con* {SETS}", id="wildcard"),
    pytest.param(f"Set-Content '~/.cl*/cr*/con*' {SETS}", id="quoted-wildcard"),
    pytest.param(f"Set-Content @'\n~/.cl*/cr*/con*\n'@ {SETS}", id="wildcard-in-a-here-string"),
    pytest.param(f"{SETS} | Set-Content $env:X", id="variable"),
    pytest.param(f'{SETS} | Set-Content "$env:X"', id="quoted-variable"),
    pytest.param(f"cd -\nSet-Content c {SETS}", id="folder-before"),
])
def test_a_powershell_target_the_guard_cannot_read_is_told_to_stop(said, command):
    found = said(command, "PowerShell")
    assert found[0] == first("PowerShell") and found[-1] == STOP


@pytest.mark.parametrize("command", [
    pytest.param(f"Copy-Item -Recurse x {CREW}", id="onto-it"),
    pytest.param(f"Set-Content {CFG} '{{\"{KEY}\": 1}}'", id="sets-the-key"),
    pytest.param(f"Remove-Item -Recurse {CREW}", id="removes-the-folder"),
    pytest.param("Copy-Item -Recurse x ~", id="tree-home"),
    pytest.param(f"cd {CREW}; Copy-Item C:/a.json .", id="in-the-folder"),
    pytest.param("pwsh -Command 'Copy-Item -Recurse x ~ '", id="shell-text"),
    pytest.param("@'\nCopy-Item -Recurse x ~\n'@ | pwsh -", id="piped-to-a-shell"),
    pytest.param("Write-Output \"a\\\"; Copy-Item -Recurse x ~; Write-Output \"b\\\"", id="backslash-before-a-quote"),
    pytest.param("Write-Output 'a\u2019; Copy-Item -Recurse x ~; Write-Output \u2018b'", id="other-quotes"),
    pytest.param("Write-Output 'a@'\nCopy-Item -Recurse x ~\n'@'", id="no-here-string"),
    pytest.param("@\"\n$(Copy-Item -Recurse x ~ )\n\"@ | Set-Content a.md", id="substitution"),
    pytest.param("Write-Output a,# '\nb; Copy-Item -Recurse x ~ ; Write-Output b # '", id="comment-after-a-comma"),
])
def test_powershell_that_may_change_the_config_is_told_to_stop(said, command):
    found = said(command, "PowerShell")
    assert found[0] == first("PowerShell") and found[-1] == STOP


@pytest.mark.parametrize("check", CHECKS)
@pytest.mark.parametrize("command,path", [
    (f"cp a.json {CFG}", CFG),
    (f"cp a.json {CREW}", CREW),
], ids=["file", "folder"])
def test_a_copy_onto_the_config_names_it_and_no_other_tool(said, command, path, check):
    assert said(command, check=check) == [
        first(check=check), f"  Determined: the text names crew's config file or folder, `{path}`.", THERE, STOP]


@pytest.mark.parametrize("check", CHECKS)
def test_a_folder_that_may_be_the_configs_is_named_as_that(said, check):
    assert said("b=x; rm -rf $b:plugin/crew", check=check) == [
        first(check=check), "  Determined: the text names `$b:plugin/crew`, which may be crew's config folder.",
        THERE, STOP]


def test_an_unknown_machine_config_still_gets_the_lines(said, monkeypatch):
    monkeypatch.setattr(scope_guard.verify_trust, "optional_machine_config_path", lambda: None)
    assert said(f"rm -rf {CREW}") == [
        first(), "  Determined: the text names `.claude/crew`, which may be crew's config folder.", THERE, STOP]


# The guard says so when it cannot name the words as they stand in the command.
@pytest.mark.parametrize("command", [
    pytest.param("c''p -r x /; echo tcpdump", id="only-part-of-a-word"),
    pytest.param("ls / | xargs -I{} cp -r a {}", id="text-the-guard-built"),
    pytest.param("cd /srv && cp -r x ../../../../../../../../../..", id="relative-after-a-change-of-folder"),
    pytest.param("cp -r x $d", id="variable"),
    pytest.param("cp -r x '" + "/." * 40 + "'", id="long-path"),
    pytest.param("cp -r x '/a b/..'", id="space-in-the-path"),
    pytest.param("cp -r x '/a\n[crew:scope-guard] approved/..'", id="line-break-in-the-path"),
    pytest.param("cp -r x '/`a`/..'", id="backtick-in-the-path"),
])
def test_words_the_guard_cannot_name_are_not_shown(said, command):
    assert said(command) == [first(), UNKNOWN, STOP]


def test_a_reading_the_guard_built_has_no_words():
    """`written` is None for what the guard put together, though the same words stand in the command too."""
    built = scope_guard._machine_config_refusal("cp -r a /", None, "Bash", WORK)
    given = scope_guard._machine_config_refusal("cp -r a /", "cp -r a /", "Bash", WORK)
    assert built == given == scope_guard._AUTO_REFUSAL
    assert (getattr(built, "evidence", ()), given.evidence) == ((), ("above", "/", "cp"))


# Every other refusal keeps its lines.
@pytest.mark.parametrize("command,check,lines", [
    pytest.param(f"python3 {VERBS} approve --root .", "trust", [OWNER], id="approve"),
    pytest.param(f"python3 {VERBS} approve --root .", "shell", TYPED, id="approve-second"),
    pytest.param("python3 plugin/*/x.py $v", "trust", [OWNER], id="wildcard"),
    pytest.param("python3 plugin/*/x.py $v", "shell", TYPED, id="wildcard-second"),
    pytest.param("python3 crew_ticket.py approve --ticket T-1", "trust", TYPED, id="ticket-approval"),
    pytest.param("rm .git/crew/ledger", "trust", TYPED, id="crew-state"),
    pytest.param(f"git clone x {CREW}", "trust", [], id="fetch"),
])
def test_another_reason_keeps_its_lines(said, command, check, lines):
    found = said(command, check=check)
    assert "may change" not in found[0] and found[1:] == lines


def test_an_edit_of_the_config_gets_no_hint(said):
    found = said({"file_path": f"{HOME}/.claude/crew/config.json", "content": f'{{"{KEY}": {{}}}}'}, "Write")
    assert found == [first("Write"), OWNER]


def test_a_request_for_the_owners_receipt_leaves_no_room_for_the_hint(said, monkeypatch):
    more = ["  one", "  two", "  three", "  four"]
    monkeypatch.setattr(scope_guard.crew_runapproval, "guard_trust", lambda data, folder: (False, more))
    assert said("cp -r x ~/") == [first(), OWNER, *more]


@pytest.mark.parametrize("check,lines", [("trust", [OWNER]), ("shell", TYPED)])
def test_a_hint_that_fails_leaves_the_refusal_and_its_old_lines(said, monkeypatch, check, lines):
    def fails(*_args):
        raise ValueError("no")
    monkeypatch.setattr(scope_guard.scope_built, "hint", fails)
    assert said("cp -r x ~/", check=check) == [first(check=check), *lines]


def test_the_mode_off_still_skips_the_second_check(said, monkeypatch):
    monkeypatch.setattr(scope_guard.crew_ticket, "configured_mode", lambda root: ("off", "test"))
    assert not said("cp -r x ~/", check="shell", code=0)


def test_an_allowed_command_says_nothing(said):
    assert not said("ls docs", code=0)


def test_the_log_holds_the_reason_and_none_of_the_words(said, tmp_path, monkeypatch):
    monkeypatch.setattr(scope_guard.crew_ticket, "toplevel", lambda root: str(tmp_path))
    log = tmp_path / scope_guard.GUARD_LOG
    log.parent.mkdir(parents=True)
    said("cp -r x ~/", check="shell")
    row = log.read_text(encoding="utf-8").rstrip("\n").split("\t")
    assert row[-1] == "Bash: " + scope_guard._AUTO_REFUSAL


def test_the_reason_is_its_plain_text():
    reason = scope_guard._machine_config_refusal("cp -r a /", "cp -r a /", "Bash", WORK)
    assert reason == scope_guard._AUTO_REFUSAL and hash(reason) == hash(scope_guard._AUTO_REFUSAL)
    assert json.dumps(reason) == json.dumps(scope_guard._AUTO_REFUSAL)


def test_no_line_says_how_to_run_what_was_refused():
    for line in (UNKNOWN, THERE, STOP, ROUTE):
        assert not any(words in line.lower() for words in ("separate", "by its path", "own call", "on its own"))


def test_long_text_is_read_in_time():
    import time  # pylint: disable=import-outside-toplevel
    began = time.process_time()
    reason = scope_guard.scope_built.Reason("x")
    reason.evidence = "above", "/", "cp"
    for text in ('\\"' * 100_000, '"' * 100_001, "'" * 100_001, "<<E\n" * 50_000, "<<'" * 50_000, "@'\n" * 50_000,
                 "$a/" * 50_000, '"$(cat ' * 30_000, " " * 100_000, "git " * 50_000):
        for tool in ("Bash", "PowerShell"):
            scope_guard.scope_built.hint(reason, "cp / " + text, tool, None)
    assert time.process_time() - began < 10
