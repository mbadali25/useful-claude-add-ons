"""Harmless commands that both halves of the trust check used to refuse, and their look-alikes that
stay refused (ANEWINF-3331). Every command is judged as text and never run.

1. A quoted here-document written to a prose file is data. `trust_refusal` set it aside and
   `shell_refusal` then judged the same body again, so the exemption had no effect in a repo.
2. `mkdir` beside such a file does not run it.
3. `ci.yml` is a file, not `ci` (`Copy-Item`).
4. `used`, `passed` and `closed` hold the letters of `sed` and do not run it."""
# pylint: disable=missing-function-docstring
import os
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
import scope_moves

HOME = ("C:/Users" if os.name == "nt" else "/Users") + "/account3331"
CREW = "~/.claude/crew"
CFG = CREW + "/config.json"
TRUST = "verify" + "_trust.py"
KEY = "verify" + "Trust"
PROSE = "Rules: do not install it.\nThe path is / or a copy of it.\n"


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch):
    """A home that is only a name, below `/`: nothing is read or written there."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, HOME)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: f"{HOME}/.claude/crew/config" + ".json")
    monkeypatch.chdir(tmp_path)


def refusal(command, tool="Bash"):
    """What `decide` asks: the trust check, then the shell check, which holds a trust check of its own."""
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}}) \
        or scope_guard.shell_refusal(command, "/repo/.git", None, None, tool)


def saved(head, body=PROSE, then=""):
    return f"{head} <<'EOF'\n{body}EOF\n{then}"


@pytest.mark.parametrize("command", [
    pytest.param(saved("cat > /srv/n.md"), id="note"),
    pytest.param(saved("cat >> notes.txt", then="git status --short\n"), id="then-status"),
    pytest.param("S=/srv/pad; " + saved("cat > $S/pr.md", then="gh pr create --body-file $S/pr.md\n"), id="posted"),
    pytest.param(saved("cat > /srv/n.md", f"The {KEY} key was not changed.\n"), id="names-the-key"),
    pytest.param(saved("cat > /srv/n.md", f"`python3 {TRUST} approve` was not run.\n"), id="names-the-verb"),
    pytest.param(saved("mkdir -p docs && cat > docs/n.md"), id="folder-first"),
    pytest.param(saved("cat > /srv/plan/n.md", then="mkdir -p /srv/plan/{a,b}\n"), id="folders-after"),
    pytest.param('D=/srv/plan; mkdir -p "$D"\n' + saved("cat > $D/n.md"), id="folder-in-a-variable"),
])
def test_a_note_is_data_to_both_checks(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    # The body is run, sourced, piped or copied.
    pytest.param(saved("cat > n.md", f"cp -r crew {CREW}\n", "bash n.md\n"), id="then-run"),
    pytest.param(saved("cat > n.md", f"cp -r crew {CREW}\n", "mkdir a; . n.md\n"), id="sourced-after-mkdir"),
    pytest.param(saved("cat > n.md", f"cp -r crew {CREW}\n", "mkdir a && cat n.md | sh\n"), id="piped-after-mkdir"),
    pytest.param(saved("cat > n.md", f"cp -r crew {CREW}\n", "mkdir $(bash n.md)\n"), id="run-inside-mkdir"),
    pytest.param(saved("cat > n.md", f"cp -r crew {CREW}\n", 'mkdir "$(cd a; bash *.md)"\n'), id="wildcard-in-mkdir"),
    pytest.param(saved("cat > n.md", f"cp -r crew {CREW}\n", "mkdir() { bash n.md; }; mkdir a\n"), id="mkdir-defined"),
    pytest.param(saved("cat > n.json", f'{{"{KEY}": {{}}}}\n', f"cp n.json {CFG}\n"), id="copied-onto-it"),
    # The body goes to a protected file, or to a shell.
    pytest.param(saved(f"cat > {CFG}", "{}\n"), id="written-to-it"),
    pytest.param(saved(f"mkdir -p {CREW} && cat > {CFG}", "{}\n"), id="folder-then-written-to-it"),
    pytest.param(saved("bash", f"cp -r crew {CREW}\n"), id="shell-reads-it"),
    pytest.param(saved("cat > run.sh", f"python3 {TRUST} approve --root .\n", "sh run.sh\n"), id="script"),
    # What stands outside the body is judged as before.
    pytest.param(saved("cat > n.md", then=f"cp a.json {CFG}\n"), id="copy-after"),
    pytest.param(saved(f"python3 {TRUST} approve --root .; cat > n.md"), id="verb-before"),
    pytest.param(f"cat > n.md <<EOF\n$(cp -r crew {CREW})\nEOF\n", id="unquoted-body-runs"),
    # The other rules of the shell check still read the body.
    pytest.param(saved("cat > n.md", "python3 crew_ticket.py approve --ticket T-1\n"), id="approval-verb"),
])
def test_a_body_that_may_act_stays_refused(command):
    assert refusal(command) is not None


def test_without_a_tool_a_body_is_judged():
    assert scope_guard.shell_refusal(saved("cat > /srv/n.md"), None) is not None


@pytest.mark.parametrize("command", [
    # Each beside a program, since a command that only reads was allowed before.
    "cat .github/workflows/ci.yml; ls /; python3 x.py",
    "sed -n '/^jobs:/,$p' .github/workflows/ci.yml; find / -maxdepth 6 -name 'node-v22*' 2>/dev/null; which pwsh",
    "grep -n uses ci.yaml; df -h /",
    "wc -l 'a/ci.yml'; ls /; python3 x.py",
])
def test_a_workflow_file_is_not_a_copy(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command,tool", [
    ("ci -r a /", "PowerShell"),
    ("ci .yml /", "PowerShell"),
    ("ci a.yml $HOME/.claude/crew/config.json", "PowerShell"),
    ("cat ci.yml; cp -r a /", "Bash"),
    ("cat ci.yml; ci -r a /", "Bash"),
    (f"cp ci.yml {CFG}", "Bash"),
    (f"cat ci.yml > {CFG}", "Bash"),
    # The stray `ci` may be all that refuses these, so it still counts beside such words.
    ('cat ci.yml; git -C "$HOME/.claude/crew" apply /srv/p.diff', "Bash"),
    ("cat ci.yml; patch -d / -p0 -i p.diff", "Bash"),
    ("cat ci.yml; git -C / am p.mbox", "Bash"),
])
def test_a_copy_beside_a_workflow_file_stays_refused(command, tool):
    assert refusal(command, tool) is not None


def test_only_the_file_name_is_set_aside_and_offsets_hold():
    shown = scope_guard.scope_data.without_ci_files
    assert shown("cat a/ci.yml; ls /") == "cat a/c_.yml; ls /"
    for text in ("ci.ymlx a /", "ci.py /", "ci .yml /", "a-ci.yml", "cat ci.yml; ls .cl'aude'"):
        assert shown(text) == text


# More separators than `_RUN_LIMIT` replacements, one of them read as sed's `e`, and no sed.
MANY = "".join(f"s/a{n}/b{n}/g;" for n in range(scope_moves._RUN_LIMIT + 5))  # pylint: disable=protected-access


@pytest.mark.parametrize("word", ["used", "passed", "aria-pressed", "closed", "Based", "processedItems", "unused"])
def test_a_longer_word_is_not_sed(word):
    assert refusal(f"echo '{word} {MANY}e'") is None


@pytest.mark.parametrize("name", [
    "sed", "gsed", "/bin/sed", "s''ed", "s\\ed", "ssed", "bsdsed", "minised", "gnused", "SED", "busybox sed",
])
def test_each_name_of_sed_is_judged(name):
    assert refusal(f"echo used; {name} 's/x/cp -r crew ~\\/.claude/e' f") is not None


@pytest.mark.parametrize("command", [
    "printf 'passed\\nsed \"s/x/cp -r crew ~\\/.claude/e\" f' | sh",
    "printf 'echo a\\x0ased \"s/x/cp -r crew ~\\/.claude/e\" f' | sh",
    "printf '%ssed \"s/x/cp -r crew ~\\/.claude/e\" f' '' | sh",
    "echo closed; bash -c \"sed 's/x/cp -r crew ~\\/.claude/e' f\"",
])
def test_an_escape_before_the_name_does_not_hide_it(command):
    assert refusal(command) is not None


def test_long_text_is_read_in_time():
    began = time.process_time()
    for text in ("a" * 200_000 + "sed", "used " * 40_000, "ci.yml " * 40_000, "ci." * 60_000):
        scope_moves._without_longer_words(text)  # pylint: disable=protected-access
        scope_guard.scope_data.without_ci_files(text)
    assert time.process_time() - began < 3
