"""CLDDEV-353. What a command fetches is judged by the folder that it goes to, however the command names it, and never
by what it fetches. Each shape stands beside the ordinary one it must not refuse. Commands are judged in process and
never run."""
import io
import json
import os
import random

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
import scope_moves
from complexity import cpu_units

USERS = "C:/Users" if os.name == "nt" else "/Users"  # an absolute path here, or the config is below the test folder
HOME = f"{USERS}/account353"
FOLDER = "~/.claude"
CREW = f"{FOLDER}/crew"
WINDOWS = r"$HOME\.claude\crew"


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch):
    """A home that is only a name: nothing is read or written there."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, HOME)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: f"{HOME}/.claude/crew/config" + ".json")
    monkeypatch.chdir(tmp_path)


def refusal(command, tool="Bash", cwd=None):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}, "cwd": cwd})


def rows(named):
    return pytest.mark.parametrize("command", named.values(), ids=named)


# The programs, each with TO where it names a folder.
PROGRAMS = {
    "clone": "git clone o/r TO", "clone-address": "git clone https://h/o/r.git TO",
    "clone-branch": "git clone -b x o/r TO",
    "clone-long-option": "git clone --branch x --single-branch o/r TO", "clone-short-form": "git clone --bra x o/r TO",
    "clone-listed-name": "git clone ci/r TO", "worktree": "git worktree add TO x",
    "worktree-branch": "git worktree add -b y TO origin/x", "worktree-move": "git worktree move ../a TO",
    "submodule": "git submodule add o/r TO", "checkout": "git -C TO checkout x -- .", "pull": "git -C TO pull",
    "work-tree": "git --work-tree TO checkout x -- .", "work-tree-joined": "git --work-tree=TO checkout x -- .",
    "work-tree-apart": "git --git-dir /x/.git --work-tree TO reset --hard",
    "work-tree-setting": "git -c core.worktree=TO checkout x", "work-tree-kept": "git config core.worktree TO",
    "index": "git checkout-index -a --prefix=TO/", "gh": "gh repo clone o/r TO",
    "gh-option": "gh repo clone o/r TO -- --depth 1",
    "gh-release": "gh release download v1 -D TO", "gh-run": "gh run download 1 --dir TO",
    "curl": "curl --output-dir TO -O https://h/f", "wget": "wget -P TO https://h/f",
    "wget-joined": "wget -qPTO https://h/f",
    "wget-long": "wget --directory-prefix=TO https://h/f", "wget-tree": "wget -r -P TO https://h/",
    "aria": "aria2c -d TO https://h/f", "aws": "aws --profile p s3 sync s3://b/k TO",
    "aws-copy": "aws s3 cp --recursive s3://b/k TO", "gsutil": "gsutil -m rsync -r gs://b/k TO",
    "rclone": "rclone copy r:x TO", "azcopy": "azcopy copy https://h/x TO --recursive",
    "svn": "svn checkout https://h/x TO", "hg": "hg clone x TO", "degit": "npx degit o/r TO",
    "container": "docker cp c:/x TO", "not-known": "restic restore latest --target TO",
    "not-known-joined": "restic restore latest --target=TO",
}


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("program", PROGRAMS.values(), ids=PROGRAMS)
def test_what_is_fetched_into_the_folder_is_refused(program, tool):
    assert refusal(program.replace("TO", f"{HOME}/.claude/crew"), tool) is not None


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("folder", [
    "/srv/r", "../r", "~/repos/r", "~/crew", "~/.claude/skills/r", "~/.claude/plugins/crew"])
@pytest.mark.parametrize("program", PROGRAMS.values(), ids=PROGRAMS)
def test_it_is_allowed_into_another(program, folder, tool):
    assert refusal(program.replace("TO", folder), tool) is None


SPELLED = {
    "plain": CREW, "slash": f"{CREW}/", "two-slashes": f"{FOLDER}//crew", "dot": f"{FOLDER}/./crew",
    "up-again": f"{FOLDER}/x/../crew", "variable": "$HOME/.claude/crew", "braces": "${HOME}/.claude/crew",
    "quoted": '"$HOME/.claude/crew"', "in-pieces": f"{FOLDER}/cr''ew", "escaped": f"{FOLDER}/cr\\ew",
    "case": "~/.CLAUDE/crew", "wildcard": f"{FOLDER}/cre?", "list": f"{FOLDER}/{{crew,x}}", "above": FOLDER,
    "home": "~", "not-set": f"{FOLDER}/$X", "printed": f"$(echo {CREW})", "moved-to": f'"$(cd {FOLDER} && pwd)/crew"',
    "path": f"{HOME}/.claude/crew",
}


@rows(SPELLED)
def test_every_spelling_of_the_folder_is_refused(command):
    for fetch in ("git clone o/r TO", "git worktree add TO x", "gh repo clone o/r TO"):
        assert refusal(fetch.replace("TO", command)) is not None, fetch


BLOCKED = {
    # After a change of folder, a name in it, also the name that the program takes from the source.
    "moved": f"cd {FOLDER} && git clone o/r crew", "moved-dot": f"cd {CREW} && git clone o/r .",
    "cmd-moved": f'cmd //c "cd /d {HOME}/.claude && git clone o/crew"',
    "moved-twice": "cd ~ && cd .claude && git clone o/crew", "moved-home": "cd; git clone o/r .claude/crew",
    "moved-up": f"cd {FOLDER}/plugins && git clone o/r ../crew",
    "moved-and-back": f"cd {FOLDER}; cd x; cd ..; git clone o/crew",
    "moved-pushd": f"pushd {FOLDER} && git clone o/crew", "moved-subshell": f"(cd {FOLDER} && git clone o/crew)",
    "own-name": f"cd {FOLDER} && git clone https://h/o/crew.git",
    "own-name-gh": f"cd {FOLDER} && gh repo clone o/crew",
    "own-name-short-form": f"cd {FOLDER} && git clone --bra x o/crew",
    "own-name-submodule": f"cd {FOLDER} && git submodule add o/crew",
    "own-worktree": f"cd {FOLDER} && git worktree add crew x",
    "option-folder": f"git -C {FOLDER} clone o/r crew", "option-folders": f"git -C {FOLDER} -C crew pull",
    "moved-download": f"cd {CREW} && curl -OJ https://h/f", "moved-wget": f"cd {CREW} && wget https://h/f",
    "moved-release": f"cd {CREW} && gh release download v1", "moved-request": f"cd {CREW} && gh pr checkout 1",
    # A checkout that is there, or that is around the folder.
    "restore": f"cd {CREW} && git restore .", "switch": f"cd {CREW} && git switch x",
    "folder-not-known-twice": 'cd "$D/crew" && git -C . pull',
    "folder-not-known": 'cd "$D/crew" && git pull', "option-not-known": 'git -C "$D/crew" pull',
    "stash": f"cd {CREW} && git stash pop",
    "part": f"cd {FOLDER} && git checkout x -- crew", "part-below": "git -C ~ checkout x -- .claude/crew",
    "part-removed": f"cd {FOLDER} && git rm -r crew", "tree-removed": f"git worktree remove {CREW}",
    "tree-variable": f"GIT_WORK_TREE={CREW} git checkout x -- .",
    "tree-of-a-clone": f"GIT_WORK_TREE={CREW} git clone o/r /srv/x",
    "tree-of-a-clone-exported": f"export GIT_WORK_TREE={CREW}; git clone o/r",
    "tree-of-a-clone-option": f"git --work-tree={CREW} clone o/r /srv/x",
    "tree-of-a-clone-gh": f"GIT_WORK_TREE={CREW} gh repo clone o/r /srv/x",
    "tree-exported": f"export GIT_WORK_TREE={CREW}; git reset --hard",
    # Names that the command sets.
    "value": f"D={CREW}; git clone o/r $D", "value-quoted": f'D={CREW}; git clone o/r "$D"',
    "value-above": 'D=$HOME/.claude; git clone o/r "${D}/crew"',
    "value-moved": f"D={FOLDER}; cd $D && git clone o/crew",
    "value-option": f"D={FOLDER}; git -C $D clone o/r crew", "value-part": "D=.claude/crew; git clone o/r ~/$D",
    "value-not-set": "aws s3 sync s3://b/k $D/crew", "value-program": f"G=git; $G clone o/r {CREW}",
    "value-empty": "D=; cd $D; git checkout x -- .claude/crew",
    "value-loop": f"for d in {CREW}; do git clone o/r $d; done",
    # Where the command stands, and what stands before the program.
    "path-program": f"/usr/bin/git clone o/r {CREW}", "exe": f"git.exe clone o/r {CREW}",
    "sudo": f"sudo git clone o/r {CREW}",
    "env": f"env -u X git clone o/r {CREW}", "timeout": f"timeout 60 git clone o/r {CREW}",
    "split-name": f"g''it clone o/r {CREW}",
    "group": f"{{ git clone o/r {CREW}; }}", "inside": f"x=$(git clone o/r {CREW})",
    "background": f"git clone o/r {CREW} &",
    "branch": f"if true; then git clone o/r {CREW}; fi", "piped": f"git clone o/r {CREW} 2>&1 | tail -1",
    "next-line": f"git clone o/r \\\n  {CREW}", "shell-text": f'bash -c "git clone o/r {CREW}"',
    "shell-text-moved": f'bash -c "cd {FOLDER} && git clone o/crew"', "eval": f'eval "git clone o/r {CREW}"',
    "function": f'u(){{ git clone o/r "$1"; }}; u {CREW}',
    # Through `xargs`.
    "xargs": f"echo {CREW} | xargs git clone o/r",
    "xargs-marker": f"echo {FOLDER} | xargs -I{{}} git clone o/r {{}}/crew",
    "xargs-other-marker": f"echo {FOLDER} | xargs -I X git clone o/r X/crew",
    "xargs-loop": f"for d in a {CREW}; do echo $d; done | xargs git clone o/r",
    "xargs-all": f"{{ echo o/r; echo {CREW}; }} | xargs git clone",
}


@rows(BLOCKED)
def test_what_is_fetched_there_another_way_is_refused(command):
    assert refusal(command) is not None


SHELL = {
    "home": f'git clone o/r "{WINDOWS}"', "profile": r'git clone o/r "$env:USERPROFILE\.claude\crew"',
    "tilde": r"git clone o/r ~\.claude\crew",
    "path": f"git clone o/r '{HOME}/.claude/crew'".replace("/", "\\").replace("o\\r", "o/r"),
    "moved": r"cd ~\.claude; git clone o/crew",
    "moved-long": r"Set-Location -LiteralPath $HOME\.claude; gh repo clone o/crew",
    "moved-short": r"sl $HOME\.claude; git worktree add crew x",
    "pushed": r"Push-Location ~\.claude; git clone o/crew",
    "called": f"& git clone o/r {WINDOWS}",
    "called-path": rf'& "C:\Program Files\Git\bin\git.exe" clone o/r {WINDOWS}',
    "started": f'Start-Process git -ArgumentList \'clone\',\'o/r\',"{WINDOWS}"', "option": f"git -C {WINDOWS} pull",
    "tree-variable": f'$env:GIT_WORK_TREE = "{WINDOWS}"; git checkout x -- .',
    "joined": r"git clone o/r (Join-Path $HOME '.claude\crew')", "added": r"git clone o/r ($HOME + '\.claude\crew')",
    "joined-value": r"$p = Join-Path $HOME '.claude\crew'; git clone o/r $p",
    "value": f'$d = "{WINDOWS}"; git clone o/r $d',
    "bits": f"Start-BitsTransfer https://h/f {WINDOWS}",
    "bits-named": f"Start-BitsTransfer -Source https://h/f -Destination {WINDOWS}",
    "web": f"iwr https://h/f -OutFile {WINDOWS}", "next-line": f"git clone o/r `\n  {WINDOWS}",
    "started-text": f'Start-Process git -ArgumentList "clone o/r {WINDOWS}"',
    "started-text-named": f'Start-Process -FilePath git.exe -Wait -ArgumentList "clone o/r {WINDOWS}"',
    "started-text-path": f"saps git 'clone o/r {HOME}/.claude/crew'",
    "started-text-moved": r"cd ~\.claude; Start-Process git 'clone o/crew'",
    "started-in": r'Start-Process git -WorkingDirectory ~\.claude -ArgumentList "clone","o/crew"',
    "started-in-last": r"Start-Process git 'clone o/crew' -WorkingDirectory ~\.claude",
    "started-cmd": f'Start-Process cmd -ArgumentList "/c cd /d {HOME}/.claude && git clone o/crew"',
    "shell-escape": r"bash -c 'git clone o/r ~/.claude/cr\ew'",
    "cmd-moved": r'cmd /c "cd /d %USERPROFILE%\.claude && git clone o/crew"',
    "cmd-moved-path": f'cmd.exe /s /c "cd /d {HOME}/.claude && git clone o/crew"',
    "cmd-moved-plain": r'cmd /c "cd %USERPROFILE%\.claude & git clone o/crew"',
    "pwsh-moved": r'pwsh -NoProfile -Command "cd ~\.claude; git clone o/crew"',
    "tree-of-a-clone": f'$env:GIT_WORK_TREE = "{WINDOWS}"; git clone o/r C:\\x',
    "profile-below": r'git worktree add "$env:USERPROFILE\.claude\crew" main',
    "cmd": r'cmd /c "git clone o/r %USERPROFILE%\.claude\crew"', "block": f"if ($true) {{ git clone o/r {WINDOWS} }}",
}


@rows(SHELL)
def test_what_powershell_fetches_there_is_refused(command):
    assert refusal(command, "PowerShell") is not None


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("cwd, command", [
    (".claude", "git clone o/r crew"), (".claude", "git clone o/crew"), (".claude/crew", "git clone o/r ."),
    (".claude/crew", "git pull"), (".claude/crew", "curl -O https://h/f"),
    ("x/y", "git clone o/r ../../.claude/crew")])
def test_the_folder_that_the_session_is_in_counts(cwd, command, tool):
    assert refusal(command, tool, f"{HOME}/{cwd}") is not None
    if ".claude" not in command:  # a copy into any `.claude/crew` is refused too
        assert refusal(command, tool, f"{HOME}/repos/a/b") is None


FINE = {
    "clone": "git clone o/r", "clone-of-that-name": "git clone o/crew", "clone-to-that-name": "git clone o/r crew",
    "worktree": "git worktree add ../crew x", "moved": "cd ~/repos && git clone o/crew",
    "new-folder": 'D=$(mktemp -d); git clone o/r "$D/crew"',
    "new-folder-used": 'D=$(mktemp -d) && git clone o/r "$D/r" && cd "$D/r" && git checkout x',
    "value": 'W=/w/x; git worktree add "$W" main && cd "$W" && git merge x',
    "value-late": 'git fetch && W=/w/x && git worktree add "$W" x | tail -1; cd "$W" && git merge x',
    "part-of-a-checkout": 'W=/w/x; cd "$W" && git checkout x -- plugin/crew', "part": "git checkout x -- plugin/crew",
    "checkout-not-known": 'cd "$D" && git pull', "option-not-known": 'git -C "$D" checkout -q x', "pull": "git pull",
    "from-it": f"git clone {CREW} /srv/x", "sync-from-it": f"aws s3 sync {CREW} s3://b/k",
    "sync": "aws s3 sync s3://b/k ./out",
    "log": f"git -C {CREW} log", "status": f"cd {CREW} && git status", "list": f"ls -la {CREW}",
    "test": f"[ -d {CREW} ] && echo y",
    "find": f"find {CREW} -name x", "size": f"du -sh {CREW}", "make": f"mkdir -p {CREW}",
    "said": f"echo git clone o/r {CREW}", "message": f"git commit -m 'no git clone into {CREW}'",
    "body": f"gh pr create --title x --body 'git clone o/r {CREW}'", "download": "curl -O https://h/f",
    "download-named": "curl -sS https://h/f -o out.json", "download-folder": 'gh run download 1 -D "$S/logs"',
    "xargs": "git branch --list | xargs git checkout",
    "xargs-files": "git ls-files plugin/crew | xargs git checkout x --",
    "xargs-each": "echo a b | xargs -n1 git clone", "tests": "python -m pytest plugin/crew/tests -q",
    "check": "ruff check plugin/crew",
    "loop-of-checkouts": "for w in a b; do git worktree remove $w; done",
    "text-that-lists": f"wsl -e sh -c 'date; ls -la {CREW}/'",
    "text-that-lists-quoted": f'wsl -e sh -c "date; ls -la {CREW}/"',
    "script": f"python x.py {CREW}", "index-only": f"git rm --cached {CREW}/x",
    "tree-of-a-clone": "GIT_WORK_TREE=/srv/x git clone o/r /srv/y",
    "tree-not-known": 'GIT_WORK_TREE="$W" git clone o/r /srv/y', "cmd": 'cmd //c "cd /d C:/x && git clone o/crew"',
    "update": "git submodule update --init", "packages": "npm ci",
}


@rows(FINE)
def test_ordinary_fetches_are_allowed(command):
    assert refusal(command) is None


FINE_SHELL = {
    "clone": "git clone o/crew", "folder": r"git clone o/r C:\repos\crew",
    "value": r"$w='G:\w\x'; git worktree add $w main; cd $w; git merge x",
    "test": f"Test-Path {WINDOWS}", "list": f"Get-ChildItem {WINDOWS}", "not-known": "git -C $w pull",
    "not-known-below": r'git clone o/r "$env:TEMP\x"', "tree-not-known-below": r'git worktree add "$dir\x" main',
    "not-known-bare": r"git clone o/r $env:TEMP\x", "tree-branch": r'git worktree add -b y "$root\w\x" origin/main',
    "gh-not-known-below": r'gh repo clone o/r "$env:TEMP\x"',
    "started-in": r"Start-Process git 'clone o/crew' -WorkingDirectory C:\x",
    "started": r"Start-Process git 'clone o/r C:\x'",
    "started-not-known": r'Start-Process git -ArgumentList "clone o/r $env:TEMP\x"',
    "filter": "cd $w; git pull; $p | ? name -eq 'crew'",
    "cmd": r'cmd /c "cd /d C:\x && git clone o/crew"',
    "download": "iwr https://h/f -OutFile f", "part": r"git checkout x -- plugin\crew",
}


@rows(FINE_SHELL)
def test_ordinary_fetches_of_powershell_are_allowed(command):
    assert refusal(command, "PowerShell") is None


# What names each folder that it fills, or is only data, is read as what it is. Each has its twin below.
KNOWN = {
    "loop": "for n in head base; do git clone -q o/r $n; done",
    "loop-inside": "if true; then for n in a b; do git clone o/r $n; done; fi",
    "loop-gh": "for n in head base; do gh repo clone o/r $n; done",
    "loop-both": "for n in a b; do gh repo clone o/$n $n -- --depth 1; done",
    "loop-tree": 'for d in /srv/a /srv/b; do git worktree add "$d" main; done',
    "inner-shell": "bash -lc 'D=/srv/x && git clone -q o/r \"$D\"'",
    "inner-new": "bash -lc 'D=$(mktemp -d)/x && git clone -q o/r \"$D\"; echo ${PIPESTATUS[0]} $?'",
    "loop-moves": "git worktree add -q /srv/w x; for m in a b c; do" + (
        ' f=$(cd $m && ls); (cd $m && ls "$f");' * 3) + " done",
    "inner-tree": "bash -c 'D=/srv/x; git worktree add $D main'",
    "message": "L=/srv/x; cd \"$L\"; git commit -q -F - <<'EOF'\nfix: what goes in crew\n\nabout crew\nEOF",
    "message-plain": 'L=/srv/x; cd "$L"; git commit -q -F - <<EOF\nfix: what goes in crew\nEOF\ngit push',
    "script": "cat > /srv/x/s.sh <<'EOF'\nDIR=$1\ngit clone o/r \"$DIR\"\nEOF",
    "script-after": "cat <<'EOF' > s.sh\ngit clone o/r \"$DIR\"\nEOF\nchmod +x s.sh",
    "script-tee": "tee s.sh <<'EOF'\ngit clone o/r \"$DIR\"\nEOF",
    "path": f"cygpath -w {CREW}", "list-eza": f"eza -la {CREW}", "list-exa": f"exa -l {CREW}",
    "find-fd": f"fd . {CREW}",
    "open": f"explorer.exe {CREW}", "open-path": f'explorer.exe "$(cygpath -w {CREW})"',
    "stash-list": f"cd {FOLDER} && git stash list", "stash-show": f"git -C {FOLDER} stash show -p",
}


@rows(KNOWN)
def test_a_fetch_that_names_its_folders_and_data_are_allowed(command):
    assert refusal(command) is None


NOT_KNOWN = {
    "loop": f"for n in head {CREW}; do git clone -q o/r $n; done",
    "loop-gh": f"cd {FOLDER}; for n in head crew; do gh repo clone o/r $n; done",
    "loop-below": f"for n in head crew; do git clone -q o/r {FOLDER}/$n; done",
    "loop-command": "for n in $(cat f); do git clone -q o/r $n; done",
    "loop-variable": "for n in $L; do git clone -q o/r $n; done",
    "loop-arguments": 'for n in "$@"; do git clone -q o/r $n; done',
    "loop-wildcard": f"for n in {FOLDER}/cr*; do git clone -q o/r $n; done",
    "loop-read": "for n in head base; do read n; git clone -q o/r $n; done",
    "loop-set": "for n in a; do n=$1; git clone -q o/r $n; done",
    "loop-moved": f"for d in /srv {CREW}; do cd $d; git clone o/r .; done",
    "loop-operand": f"while aws s3 sync s3://b/k for n in {CREW}; do ls; done",
    "loops": f"for a in x {FOLDER}; do for b in y crew; do git clone o/r $a/$b; done; done",
    "inner-shell": f"bash -lc 'D={CREW} && git clone -q o/r \"$D\"'",
    "inner-not-set": "bash -lc 'git clone -q o/r \"$D\"'",
    "inner-set-outside": "cd ~/.claude; D=/srv/x; bash -c 'E=x; cd \"$D\" && git clone o/r crew'",
    "loop-moves": "for m in a b c; do" + " (cd $m && ls);" * 6 + f" done; git clone o/r {CREW}",
    "inner-argument": f"bash -c 'D=$1; git clone o/r \"$D\"' x {CREW}",
    "inner-only": "bash -c 'D=/srv/x'; git clone o/r $D",
    "message-then": f"git commit -F - <<'EOF' && git clone o/r {CREW}\nx\nEOF",
    "message-runs": f"git commit -F - <<EOF\n$(git clone o/r {CREW})\nEOF",
    "body-shell": f"bash <<'EOF'\ngit clone o/r {CREW}\nEOF",
    "body-piped": f"cat <<'EOF' | bash\ngit clone o/r {CREW}\nEOF",
    "body-teed": f"tee s.sh <<'EOF' | bash\ngit clone o/r {CREW}\nEOF",
    "body-ssh": f"ssh h <<'EOF'\ngit clone o/r {CREW}\nEOF",
    "script-run": f"cat > s.txt <<'EOF'\ngit clone o/r {CREW}\nEOF\nbash s.txt",
    "script-later": f"cat > s.sh <<'EOF'\ngit clone o/r {CREW}\nEOF",
    "script-given": f"cat > s.sh <<'EOF'\ngit clone o/r \"$1\"\nEOF\nbash s.sh {CREW}",
    "script-variable": f"cat > s.sh <<'EOF'\ngit clone o/r \"$DIR\"\nEOF\nDIR={CREW} ./s.sh",
    "script-hook": f"cat > .git/hooks/post-commit <<'EOF'\ngit clone o/r {CREW}\nEOF\ngit commit -m x",
    "fd-each": f"fd . {CREW} -x touch", "fd-all": f"fd . /srv --exec-batch git clone o/r {CREW}",
    "fd-joined": f"fd -Hx git clone o/r {CREW}",
    "list-then": f"eza -la {CREW}; git clone o/r {CREW}",
    "stash": f"cd {FOLDER} && git stash", "stash-pop": f"cd {FOLDER} && git stash pop",
    "stash-branch": f"git -C {CREW} stash branch x", "stash-both": f"cd {CREW}; git stash list; git stash apply",
}


@rows(NOT_KNOWN)
def test_one_that_does_not_or_that_runs_is_refused(command):
    assert refusal(command) is not None


@pytest.mark.parametrize("folder, allowed", [
    (r'"C:\w" "x"', True), ("'C:\\w' 'x'", True), (r'-Path "C:\w" -ChildPath "x"', True),
    (r'"$HOME\.claude" "crew"', False), (r'$HOME ".claude\crew"', False), ('$x "crew"', False),
    (r'"C:\w" "x"; $d = $env:Y', False)])
def test_a_joined_path_of_powershell_is_read(folder, allowed):
    for fetch in ("git worktree add $d main", "git clone o/r $d"):
        assert (refusal(f"$d = Join-Path {folder}; {fetch}", "PowerShell") is None) == allowed, fetch


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_opening_the_folder_is_allowed(tool):
    assert refusal("explorer.exe $HOME/.claude/crew", tool) is None


@pytest.mark.parametrize("command", [f"git clone o/r {CREW}", 'git clone o/r "$E"'])
def test_the_refusal_says_what_the_command_may_do(command, monkeypatch, capsys):
    call = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": f"{HOME}/repos/x"}
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(json.dumps(call).encode())))
    assert scope_guard.main() == 2
    said = "".join(capsys.readouterr())
    assert "may put files in crew's machine config folder" in said and "use another folder" in said
    assert "verifyTrust" not in said and "Trust is given" not in said


def test_only_a_loop_that_begins_a_command_is_read():
    loops_set = scope_moves._loops_set  # pylint: disable=protected-access
    operand = "while x for n in a; do y; done"
    assert loops_set(operand) == operand
    for before in ("", "x; ", "x && ", "if y; then ", "for m in *; do\n        ", "( "):
        assert "n=a" in loops_set(f"{before}for n in a; do y; done"), before


def test_loops_past_the_limit_are_not_read():
    limit = scope_moves._VALUE_LIMIT  # pylint: disable=protected-access
    loop = "for n in a b; do git pull; done; "
    for count, read in ((limit, True), (limit + 1, False)):
        assert (scope_moves._loops_set(loop * count) != loop * count) == read  # pylint: disable=protected-access


def test_the_source_never_decides():
    names = ["o/r", "ci/r", "main", "cp/x", "https://h/install/ln.git", "git@h:mv/rsync.git", "../a", "feature/tar"]
    for source in names:
        assert refusal(f"git clone {source} {CREW}") is not None, source
        assert refusal(f"git clone {source} /srv/x") is None, source


def test_it_only_adds_refusals(monkeypatch):
    """What the other rules refuse stays refused, whatever this reading says."""
    words = random.Random(353)
    parts = ["git clone o/r", "cp -r x", "cd", "tar xf a.tar -C", CREW, FOLDER, "~", "/srv/x", "$E", "&&", ";", "|",
             "xargs", "ls"]
    commands = [" ".join(words.choices(parts, k=words.randint(2, 7))) for _ in range(400)]
    now = [refusal(command) for command in commands]
    monkeypatch.setattr(scope_moves, "fetched_refusal", lambda *_args: None)
    before = [refusal(command) for command in commands]
    assert not [command for command, old, new in zip(commands, before, now) if old and not new]
    assert any(new and not old for old, new in zip(before, now))


def test_a_folder_that_cannot_be_read_is_refused(monkeypatch):
    monkeypatch.setattr(scope_moves, "_git_fills", lambda *_args: 1 // 0)
    said = refusal("git clone o/r x")
    assert "could not read the folders that this command fetches into (ZeroDivisionError)" in said


def test_it_shares_the_time_limit_and_refuses_past_it(monkeypatch):
    monkeypatch.setattr(scope_moves, "listed_refusal",
                        lambda _readings, _data, first, _guard: setattr(first, "end", -1.0))
    assert "ran out of time reading the folders that this command fetches into" in refusal("git clone o/r x")
    assert refusal("ls") is None


def test_more_folders_than_the_limit_are_refused(monkeypatch):
    monkeypatch.setattr(scope_guard.scope_data, "_READING_SECONDS", 120.0)
    limit = scope_moves._RUN_LIMIT  # pylint: disable=protected-access
    many = "; ".join(f"git clone o/r /srv/{n}" for n in range(limit + 1))
    assert "ran out of time reading the folders that this command fetches into" in refusal(many)


def test_a_checkout_around_the_home_folder_is_allowed():
    for command in ("git merge --no-ff origin/main", "git pull"):
        assert refusal(command, cwd=USERS) is None
        assert refusal(command, cwd=f"{HOME}/.claude") is not None


@pytest.mark.parametrize("command", [
    "cd /srv/x && git pull", "cd /srv/x; git merge y", "git -C /srv/x pull", "cd /srv/x && git restore a",
    "cd repos/x && git switch y", "git clone o/r x; cd x && git checkout y", "cd /srv && git clone o/crew",
    "cd /srv/x && curl -O https://h/f"])
def test_a_session_in_the_home_folder_may_work_elsewhere(command):
    assert refusal(command, cwd=HOME) is None
    assert refusal(command.replace("/srv/x", CREW).replace("repos/x", ".claude/crew").replace(
        "/srv ", f"{FOLDER} ").replace("o/r x; cd x", "o/r .claude/crew; cd .claude/crew"), cwd=HOME) is not None


@pytest.mark.parametrize("quote", ["'", '"'])
def test_a_long_upload_is_not_read_as_a_command(quote):
    body = "[" + '{\\"a\\":[1,2]},' * 9_000 + "]"
    shown = scope_moves._without_bodies(f"curl -d {quote}{body}{quote} $U")  # pylint: disable=protected-access
    assert shown == "curl -d '' $U"
    assert refusal(f"curl -d {quote}{body}{quote} $U; git clone o/r {CREW}") is not None


UNITS = ["git clone o/r ", "git clone o/r x; ", "cd a; ", "cd $E; ", "(", ")", "| xargs git clone ", "echo ~/a | ",
         "crew/", "crew.",
         "git -C a ", "-C a ", "--work-tree=", "GIT_WORK_TREE= ", "wget -P", "a=", "a,", "git ", "{a,b} ", "$X ",
         "u(){ git pull; }; ",
         "for x in a ", "for x in a; do git clone o/r $x; done; ", "sh -c 'D=1; echo $D'; ", "sh -a ",
         "cat > f <<'E'\nx\nE\n", "git commit -m \"$(cat <<'E'\n"]


@pytest.mark.parametrize("unit", UNITS)
def test_a_long_fetch_is_judged_in_bounded_time(unit):
    command = f"git clone o/r x; {unit * (4_000 // len(unit))}"
    assert cpu_units(lambda: refusal(command), 60)[1] < 60
