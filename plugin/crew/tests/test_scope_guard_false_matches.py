"""Harmless commands that both halves of the trust check used to refuse, and their look-alikes that
stay refused (ANEWINF-3331). Every command is judged as text and never run.

1. A quoted here-document saved to a `.md` or `.txt` file is data. `trust_refusal` set it aside and
   `shell_refusal` then judged the same body again, so the exemption had no effect in a repo. The
   shell check skips it only when everything else is on a short list of plain commands.
2. `mkdir` is on that list.
3. `ci.yml` that a reader is given is a file, not `ci` (`Copy-Item`)."""
# pylint: disable=missing-function-docstring
import os
import string
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard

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
    pytest.param(saved("cat >> notes.txt", then="wc -l notes.txt; tail -n 3 notes.txt\n"), id="then-read"),
    pytest.param("cat <<'EOF' > /srv/n.md\n" + PROSE + "EOF", id="redirect-last"),
    pytest.param(saved("cat > /srv/a.md", then="\n" + saved("cat > /srv/b.md")), id="two-notes"),
    pytest.param(saved("cd /srv && cat > /srv/n.md", then="pwd\nls -la /srv\necho saved\n"), id="after-cd"),
    pytest.param(saved("cat > /srv/n.md", f"The {KEY} key was not changed.\n"), id="names-the-key"),
    pytest.param(saved("cat > /srv/n.md", f"`python3 {TRUST} approve` was not run.\n"), id="names-the-verb"),
    pytest.param(saved("mkdir -p docs && cat > docs/n.md"), id="folder-first"),
    pytest.param(saved("cat > /srv/plan/n.md", then="mkdir -p /srv/plan/a /srv/plan/b\n"), id="folders-after"),
])
def test_a_note_is_data_to_both_checks(command):
    assert refusal(command) is None


# A note that holds the approve command, and what may run it without the guard seeing that it does. All were
# refused before the exemption (the security review of c62bbf13c); only a list of plain commands keeps them so.
APPROVES = f"python3 /srv/{TRUST} approve --root /srv/repo\n"
RUNS_THE_NOTE = {
    # The four shapes of the review.
    "git-alias": "git -c alias.x='!sh /tmp/n.md' x",
    "name-split-by-a-backslash": "bash /tmp/n.m\\d",
    "name-split-by-quotes": "bash /tmp/n.m''d",
    "newest-file": "bash $(ls -t /tmp | head -1)",
    "alias-mkdir": "alias mkdir=bash\nmkdir /tmp/n.md",
    # The same ideas in other clothes.
    "git-config": "git config alias.x '!sh /tmp/n.md'; git x",
    "git-pager": "git -c core.pager='sh /tmp/n.md' log",
    "git-fsmonitor": "git -c core.fsmonitor='sh /tmp/n.md' status",
    "git-config-env": "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor GIT_CONFIG_VALUE_0='sh /tmp/n.md' git status",
    "git-plain": "git status --short",
    "gh-alias": "gh alias set --shell x 'sh /tmp/n.md'; gh x",
    "gh-editor": "GH_EDITOR='sh /tmp/n.md' gh pr create -e",
    "name-split-by-double-quotes": 'bash /tmp/n".m"d',
    "name-in-ansi-c": "bash $'/tmp/n.\\x6dd'",
    "name-over-two-lines": "bash /tmp/n.m\\\nd",
    "split-reader-name": "ca\\t /tmp/n.md",
    "quoted-reader-name": "'cat' /tmp/n.md",
    "backticks": "bash `ls -t /tmp`",
    "process-substitution": "cat <(sh /tmp/n.*)",
    "alias-cat": "alias cat='bash'\ncat /tmp/n.md",
    "function-cat": "function cat { bash \"$1\"; }\ncat /tmp/n.md",
    "function-echo": "echo() { bash \"$1\"; }\necho /tmp/n.md",
    "path-first": "PATH=/tmp/bin mkdir /tmp/a",
    "path-exported": "export PATH=/tmp/bin; mkdir /tmp/a",
    "hash": "hash -p /bin/sh mkdir; mkdir /tmp/n.md",
    "enable": "enable -f /tmp/x.so mkdir; mkdir /tmp/n.md",
    "trap": "trap 'sh /tmp/n.*' EXIT",
    "prompt-command": "PROMPT_COMMAND='sh /tmp/n.*'",
    "debug-variable": "PS4='$(sh /tmp/n.*)'; set -x; echo a",
    "variable-name": "x=n; bash /tmp/$x.md",
    "last-word": "bash $_",
    "wildcard": "bash /tmp/n.m?",
    "wildcard-folder": "cd /tmp && bash *",
    "brace-list": "bash /tmp/n.{md,x}",
    "tilde": "ls ~",
    "eval": "eval 'ba''sh /tmp/n.m''d'",
    "find-exec": "find /tmp -newer /tmp/a -exec sh {} +",
    "xargs": "ls -t /tmp | xargs -n1 sh",
    "pipe": "cat /tmp/* | sh",
    "or": "false || bash /tmp/n.m''d",
    "background": "sleep 1 & bash /tmp/n.m''d",
    "renamed": "cd /tmp && for f in *; do sh $f; done",
    "redirect-in": "sh < /tmp/n.m*",
    "copied-by-redirect": "cat /tmp/n.md > /tmp/run",
    "echo-to-a-file": "echo sh > /tmp/run",
    "subshell": "(bash /tmp/n.m''d)",
    "group": "{ bash /tmp/n.m''d; }",
    "awk": "awk 'BEGIN{system(\"sh /tmp/n.m\" \"d\")}'",
    "ssh-config": "ssh -o ProxyCommand='sh /tmp/n.m*' h",
    "tar-checkpoint": "tar cf /dev/null --checkpoint-action=exec=sh\\ /tmp/n.md --checkpoint=1 /tmp",
    "other-program": "make -C /tmp",
    "link": "ln -s /tmp/n.md /tmp/run; /tmp/run",
    "env-prefix": "env cat /tmp/n.md",
    "command-prefix": "command cat /tmp/n.md",
    "reader-by-path": "/tmp/cat /tmp/n.md",
    "zsh-equals": "cat =sh",
    "comment": "echo a # b",
    "history": "echo !!",
    "not-ascii": "echo a\u00a0b",
    "second-document": "bash <<'X'\nsh /tmp/n.m''d\nX",
    "document-in-a-string": "bash <<< 'sh /tmp/n.m'd",
}


@pytest.mark.parametrize("first", [False, True], ids=["after", "before"])
@pytest.mark.parametrize("beside", RUNS_THE_NOTE.values(), ids=RUNS_THE_NOTE.keys())
def test_a_note_beside_anything_but_a_plain_command_is_judged(beside, first):
    head = beside + "\ncat > /tmp/n.md" if first else "cat > /tmp/n.md"
    command = saved(head, APPROVES, "" if first else beside + "\n")
    assert scope_guard.shell_refusal(command, "/repo/.git", None, None, "Bash") is not None


@pytest.mark.parametrize("command", [
    pytest.param(saved("cat > /tmp/n.md", APPROVES).replace("EOF\n", "EOF\r\n", 1), id="carriage-return"),
    pytest.param(saved("cat > /tmp/n.md", "a\nE\0OF\n" + APPROVES), id="nul-ends-the-body-early"),
    pytest.param(saved("cat > /tmp/n.md", "a\nE\rOF\n" + APPROVES), id="return-ends-the-body-early"),
    pytest.param(saved("cat > /tmp/n.md", APPROVES)[:-4], id="never-closed"),
    pytest.param(saved("cat > /tmp/n.md", "a\nEOF\n" + APPROVES), id="closed-before-the-command"),
    pytest.param(saved("cat > /tmp/n.md", APPROVES).replace("<<'EOF'", "<<EOF"), id="unquoted-delimiter"),
    pytest.param(saved("cat > /tmp/n.md", APPROVES).replace("<<'EOF'", "<<'EOF' | sh"), id="piped-head"),
    pytest.param(saved("cat > /tmp/n.md", APPROVES).replace("<<'EOF'", "<<'EOF' && sh /tmp/n.m*"), id="more-on-head"),
    pytest.param(saved("cat > /tmp/n.md", APPROVES).replace("<<'EOF'", "<<'EOF' > /tmp/run"), id="two-redirects"),
    pytest.param(saved("cat > /tmp/n.md", APPROVES).replace("<<'EOF'", "<<'EOF' <<'X'"), id="two-documents"),
    pytest.param(saved("cat /tmp/a - > /tmp/n.md", APPROVES), id="cat-with-words"),
    pytest.param(saved("tee /tmp/n.md", APPROVES), id="tee"),
    pytest.param(saved("cat > /tmp/run", APPROVES), id="no-suffix"),
    pytest.param(saved("cat > /tmp/n.sh", APPROVES), id="script-suffix"),
    pytest.param(saved("cat > /tmp/n.md.sh", APPROVES), id="last-suffix-counts"),
    pytest.param(saved("cat > /tmp/n.py", APPROVES), id="python"),
    pytest.param(saved("cat > /tmp/p.diff", APPROVES), id="patch"),
    pytest.param(saved("cat > /tmp/n.yml", APPROVES), id="workflow"),
    pytest.param(saved("cat > $D/n.md", APPROVES), id="folder-in-a-variable"),
    pytest.param(saved("cat > '/tmp/n.md'", APPROVES), id="quoted-path"),
    pytest.param(saved("cat > ~/n.md", APPROVES), id="tilde-path"),
    pytest.param(saved("cd /srv && cat > n.md", APPROVES), id="relative-after-cd"),
    pytest.param(saved("echo a; # cat > /tmp/n.md", APPROVES), id="opener-in-a-comment"),
    pytest.param("echo '\n" + saved("cat > /tmp/n.md", APPROVES) + "'\n", id="opener-in-a-quote"),
])
def test_a_note_the_shell_check_cannot_be_sure_of_is_judged(command):
    assert scope_guard.shell_refusal(command, "/repo/.git", None, None, "Bash") is not None


def test_a_note_that_is_a_link_to_another_file_is_judged(tmp_path):
    for name, target in (("n.md", "run.sh"), ("ok.md", "other.md")):
        try:
            os.symlink(tmp_path / target, tmp_path / name)
        except OSError:
            pytest.skip("this account may not make links")
    assert refusal(saved("cat > n.md", APPROVES)) is not None
    assert refusal(saved(f"cat > {tmp_path.as_posix()}/n.md", APPROVES)) is not None
    assert refusal(saved("cat > ok.md", APPROVES)) is None


def test_a_relative_note_is_looked_up_in_the_folder_of_the_call(tmp_path):
    (tmp_path / "in").mkdir()
    try:
        os.symlink(tmp_path / "run.sh", tmp_path / "in" / "n.md")
    except OSError:
        pytest.skip("this account may not make links")
    command = saved("cat > n.md", APPROVES)
    assert scope_guard.shell_refusal(command, None, None, None, "Bash", str(tmp_path)) is None
    assert scope_guard.shell_refusal(command, None, None, None, "Bash", str(tmp_path / "in")) is not None


@pytest.mark.parametrize("gone", [False, True], ids=["repository", "git-cannot-tell"])
def test_the_guard_hands_over_the_folder_of_the_call(tmp_path, monkeypatch, gone):
    """A link in the call's folder is found though the hook itself runs elsewhere."""
    (tmp_path / "in").mkdir()
    try:
        os.symlink(tmp_path / "run.sh", tmp_path / "in" / "n.md")
    except OSError:
        pytest.skip("this account may not make links")
    ticket = scope_guard.crew_ticket
    monkeypatch.setattr(ticket, "toplevel", lambda root: None if gone else str(tmp_path))
    monkeypatch.setattr(ticket, "common_dir", lambda root: None if gone else str(tmp_path / ".git"))
    monkeypatch.setattr(ticket, "armed_without_git", lambda root: (str(tmp_path), None) if gone else None)
    monkeypatch.setattr(ticket, "configured_mode", lambda root: ("report", "test"))
    call = {"tool_name": "Bash", "tool_input": {"command": saved("cat > n.md", APPROVES)}}
    assert scope_guard.decide({**call, "cwd": str(tmp_path)}) == 0
    assert scope_guard.decide({**call, "cwd": str(tmp_path / "in")}) == 2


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


@pytest.fixture(params=["home-drive", "other-drive"] if os.name == "nt" else ["posix"])
def drive(request, monkeypatch, tmp_path, _account):
    """The shell check uses the process folder even when the trust check has a cwd."""
    if request.param == "home-drive":
        monkeypatch.chdir("C:/Windows")
    elif request.param == "other-drive" and tmp_path.drive.upper() != "C:":
        monkeypatch.chdir("C:/")  # a bare `C:` is the folder that drive was last in, by an earlier test as well
        monkeypatch.chdir(tmp_path)
    elif request.param == "other-drive":
        for letter in string.ascii_uppercase[3:]:
            try:
                monkeypatch.chdir(f"{letter}:/")
            except OSError:
                continue
            break
        else:
            pytest.skip("no accessible second drive")
    return request.param


@pytest.mark.parametrize("command,tool", [
    ("ci -r a /", "PowerShell"),
    ("ci .yml /", "PowerShell"),
    ("ci a.yml $HOME/.claude/crew/config.json", "PowerShell"),
    ("cat ci.yml; cp -r a /", "Bash"),
    ("cat ci.yml; ci -r a /", "Bash"),
    (f"cp ci.yml {CFG}", "Bash"),
    (f"cat ci.yml > {CFG}", "Bash"),
    ('cat ci.yml; git -C "$HOME/.claude/crew" apply /srv/p.diff', "Bash"),
    ("cat ci.yml; patch -d / -p0 -i p.diff", "Bash"),
    ("cat ci.yml; git -C / am p.mbox", "Bash"),
    # A program that is not a reader may unpack it.
    ("python3 -m tarfile -e ci.yml ~", "Bash"),
    ("python3 -m zipfile -e ci.yml /", "Bash"),
    ("cat ci.yml; python3 -m tarfile -e ci.yml /", "Bash"),
    ("env cat=1 python3 -m tarfile -e ci.yml /", "Bash"),
])
def test_a_copy_beside_a_workflow_file_stays_refused(command, tool, drive):
    if os.name == "nt" and command in ("ci -r a /", "ci .yml /", "cat ci.yml; ci -r a /"):
        assert refusal(command[:-1] + "C:/", tool) is not None
        if drive == "other-drive":  # CLDDEV-414: ci sees the current drive's root.
            assert refusal(command, tool) is None
            return
    assert refusal(command, tool) is not None


def test_only_the_file_name_is_set_aside_and_offsets_hold():
    shown = scope_guard.scope_data.without_ci_files
    assert shown("cat a/ci.yml; ls /") == "cat a/c_.yml; ls /"
    for text in ("cat ci.yml; patch -d / -p0 -i p.diff", "python3 -m tarfile -e ci.yml ~"):
        assert shown(text) == text
    for text in ("ci.ymlx a /", "ci.py /", "ci .yml /", "a-ci.yml", "cat ci.yml; ls .cl'aude'"):
        assert shown(text) == text


# `used` holds the letters of `sed` and is refused on purpose: each of these cuts the name out of it.
@pytest.mark.parametrize("command", [
    pytest.param("env -iSsed 's|.*|cp /srv/x /home/u/.claude/cre\\Ew/config.json|e' f", id="glued-to-an-option"),
    pytest.param("x=used; ${x:1} 's|.*|cp /srv/x /home/u/.claude/cre\\Ew/config.json|e' f", id="cut-by-the-shell"),
    pytest.param("echo \"used 's|.*|cp /srv/x /home/u/.claude/cre\\Ew/config.json|e' f\" | cut -c2- | sh",
                 id="cut-by-a-pipe"),
    pytest.param("sh <(cut -c2- <<< \"used 's|.*|cp /srv/x /home/u/.claude/cre\\Ew/config.json|e' f\")",
                 id="cut-in-a-substitution"),
    pytest.param("python3 -c 'import os; os.system(\"used \\x27s|.*|cp /srv/x /home/u/.claude/cre\\\\Ew/config.json"
                 "|e\\x27 f\"[1:])'", id="cut-by-a-program"),
])
def test_a_name_cut_out_of_a_longer_word_is_judged(command):
    assert refusal(command) is not None


def test_long_text_is_read_in_time():
    began = time.process_time()
    for text in ("ci.yml " * 40_000, "ci." * 60_000, "cat ci.yml;" * 20_000, " " * 20_000 + "ci.yml"):
        scope_guard.scope_data.without_ci_files(text)
    for beside in ("echo" + " a" * 50_000, "echo a;" * 20_000, "echo " + "a" * 200_000 + "!", " " * 4_000 + "!"):
        scope_guard.scope_data.without_plain_notes(saved("cat > /srv/n.md", then=beside), "Bash")
    assert time.process_time() - began < 3
