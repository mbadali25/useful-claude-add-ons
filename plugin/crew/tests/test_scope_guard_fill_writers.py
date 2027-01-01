"""CLDDEV-429. Judge destinations as text, without running any of the commands."""
# pylint: disable=missing-function-docstring
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
import scope_moves
from test_scope_guard_false_matches import HOME, _account, drive, refusal, saved  # noqa: F401  pylint: disable=unused-import

ZIP = "python3 -m zipfile"
TAR = "python3 -m tarfile"
UNZIP = f"{ZIP} -e a.zip"
UNTAR = f"{TAR} -e a.tar"
GIT = ("pull", "checkout -f", "stash pop", "reset --hard", "am x")
WINDOWS = os.name == "nt"


@pytest.mark.usefixtures("drive")
@pytest.mark.parametrize("command", [
    *("patch " + option for option in (
        "-d /", "-d/", "--directory=/", "--directory /", "--dir=~", "-d ~",
        "-d ~/.claude", "-p0d ~", "-d ~ < p.diff")),
    "gpatch -d ~", "patch.exe -d ~", "/usr/bin/patch -d ~", "cat p.diff | patch -d ~",
    *(f"cd {folder} && patch -p0 -i /g/p.diff" for folder in ("/", "~", "~/.claude")),
    "cd ~ && patch < p.diff",
    "cd ~ && patch -id.diff", "cd ~ && patch -zd.orig -i p.diff",
    "patch -sF12ud ~", "patch -p12Nd~",
    *(f"{lead} patch -d ~" for lead in ("sudo", "command", "env A=1", "A=1")),
    "( patch -d ~ )", "if true; then patch -d ~; fi", "bash -c 'patch -d ~'",
    "bash -c 'patch -d /'", "sh -c 'cd / && patch'", f"bash -c '{UNTAR} ~'",
    "echo ~ | xargs patch -p0 -d", "ls *.diff | xargs -n1 patch -d ~ -i", f"echo ~ | xargs {UNZIP}",
    "X=~; patch -d $X", 'X=/; patch -d "$X"', f"X=~; {UNZIP} $X", "patch -d $HOME", f"{UNZIP} $HOME",
    *(f"git -C / {step}" for step in (*GIT, "apply x", "cherry-pick abc")),
    *(f"cd / && git {step}" for step in GIT),
    *(["patch --dir=/c", "patch -d /c", "patch -d C:/", "patch -d /proc/cygdrive/c", "patch -d C:",
       "cd /c && cat x | patch -p0", "git -C / -C c pull", "cd / && git -C c pull", "git -C /c am",
       "git apply --directory=/c", "git -C /g apply --directory=/c", f"{UNZIP} /c", f"{UNZIP} C:/",
       f"{UNTAR} /c"] if WINDOWS else []),
    "git -C ~ apply", "git -C /. pull",
    "git --work-tree=/ checkout -f", "git apply --directory=/",
    "git apply --dir=/ p.diff",
    *(["git apply --dir=/c p.diff", "git apply --dir /c p.diff", "git apply --direct=/c p.diff"] if WINDOWS else []),
    *(f"{UNZIP} {folder}" for folder in ("/", "~", "~/.claude", "~/.claude/crew")),
    f"{ZIP} --extract a.zip ~", f"{ZIP} --ext a.zip ~",
    f"{ZIP} --e a.zip ~", f"{ZIP} --ex a.zip ~", f"cd ~ && {TAR} -ea.tar",
    *(f"cd ~ && {TAR} -e {option} data a.tar" for option in ("--f", "--fil")),
    *(f"cd ~ && {ZIP} -e {option} cp437 a.zip" for option in ("--m", "--meta", "--metadata-encoding")),
    *(f"python3 {option} -m zipfile -e a.zip ~" for option in (
        "--check-hash-based-pycs default", "-IW ignore", "-BX dev")),
    "uv run -m zipfile -e a.zip ~", "uv run --module zipfile -e a.zip ~",
    *(f"{runner} -e a.zip ~" for runner in (
        "python3 -I -m zipfile", "python3 -Im zipfile", "python3 -mzipfile", "python3 -W ignore -m zipfile",
        "py -3 -m zipfile", "python3.12 -m zipfile", "uv run python -m zipfile", "pypy3 -m zipfile",
        f"sudo {ZIP}", f"timeout 5 {ZIP}")),
    f"cd ~ && {ZIP} -e /g/a.zip .", "python3 -mtarfile -e a.tar ~",
    *(f"{UNTAR} {folder}" for folder in ("~", "/")),
    f"{TAR} -ve a.tar ~", f"{TAR} --filter data -e a.tar ~", f"{UNTAR} ~ --filter data", f"cd ~ && {UNTAR}",
])
def test_bash_writer(command):
    assert refusal(command) is not None


@pytest.mark.parametrize("command", ["git -C / am", "git -C / pull", "patch -d /"])
def test_current_root(command, drive):  # noqa: F811
    assert (refusal(command, "PowerShell") is None) == (drive == "other-drive")


@pytest.mark.usefixtures("drive")
@pytest.mark.parametrize("command", [
    "ci -r a $HOME", f"{UNZIP} ~", "patch -d $HOME", "cd ~; patch",
    *(["patch -d C:/", "bash -c 'patch -d /c'", "ci -r a C:\\", f"{UNZIP} C:\\"] if WINDOWS else []),
    *(f"bash -c '{inner}'" for inner in (
        "patch -d /", "patch -d ~", "git -C / pull", "cd / && git pull", f"{UNZIP} /")),
])
def test_powershell_writer(command):
    assert refusal(command, "PowerShell") is not None


@pytest.mark.parametrize("folder", ["C:/" if WINDOWS else "/", HOME.rsplit("/", 1)[0],
                                    HOME, f"{HOME}/.claude", f"{HOME}/.claude/crew"])
@pytest.mark.parametrize("command", ["patch", UNTAR, f"{UNZIP} .", "git am", "git pull"])
def test_call_folder(command, folder):
    data = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": folder}
    reason = scope_guard.trust_refusal(data) or scope_guard.shell_refusal(
        command, "/repo/.git", tool="Bash", cwd=folder)
    assert (reason is None) == (command.startswith("git ") and not folder.startswith(HOME))


@pytest.mark.usefixtures("drive")
@pytest.mark.parametrize("command", [
    "patch -p1 -i p.diff", "patch < p.diff", "patch -d out", "patch -d /g/out", "patch -d G:/", "patch -d /g", UNTAR,
    "patch -p1 -i id.diff", "git am --directory=sub p", "patch -p1 --dry-run -i p.diff",
    "patch -p1 -i p.diff; ls /", "git apply p.diff; ls /", "echo patch; ls /", "npm version patch; ls /",
    "git log --grep patch; df -h /", "git commit -m 'patch the zipfile reader'; ls /",
    "git am", "git apply", "git pull", "git -C . pull",
    *(f"{lead} {step}" for lead in ("git -C /g/repo", "cd /g/repo && git") for step in ("am x", "pull", "checkout -f")),
    f"{UNZIP} out", f"{UNZIP} /tmp/out", f"{ZIP} -e ~/a.zip out", f"{ZIP} -l ~/a.zip", f"{ZIP} -c a.zip ~/notes",
    f"{ZIP} -l a.zip; ls /", f"{TAR} -l a.tar; ls /",
    saved("cd /srv && cat > /srv/n.md"), saved("cd /srv && cat > /c/srv/n.md"),
    'cd /srv && echo "verifyTrust unchanged" > /srv/n.md', saved("cat > /srv/n.md"),
    *([saved("cd /srv && cat > C:/srv/n.md")] if WINDOWS else []),
])
def test_ordinary_bash(command):
    assert refusal(command) is None


@pytest.mark.usefixtures("drive")
@pytest.mark.parametrize("command", [
    "patch -p1", "git pull", "git -C G:/repo pull", "bash -c 'git pull'", "bash -c 'patch -p1 -i p.diff'",
    f"{UNZIP} out",
])
def test_ordinary_powershell(command):
    assert refusal(command, "PowerShell") is None


@pytest.mark.usefixtures("drive")
@pytest.mark.parametrize("target", [
    "n.md", "/proc/self/cwd/n.md", "/./proc/self/cwd/n.md", "/srv/../proc/self/cwd/n.md",
    "/PROC/self/cwd/n.md", "/dev/fd/../cwd/n.md", "//proc/self/cwd/n.md",
])
def test_note_after_cd(target):
    assert refusal(saved(f"cd /srv && cat > {target}")) is not None
    assert refusal(f'cd /srv && echo "verifyTrust unchanged" > {target}') is not None


def test_inner_shell_reading(monkeypatch):
    # On POSIX both shells see the same root, so check the second reading directly too.
    seen = []
    judge = scope_moves._judge_folders  # pylint: disable=protected-access

    def record(found, data, first, guard):
        if found:
            seen.append(data["tool_name"])
        return judge(found, data, first, guard)

    monkeypatch.setattr(scope_moves, "_judge_folders", record)
    assert refusal("bash -c 'patch -d out'", "PowerShell") is None
    assert "Bash" in seen
