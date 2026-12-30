"""scope_guard: awk and find are judged as the command they amount to (CLDDEV-397).

Every command here is text the guard judges: none is run, and no trust file or config is touched.
"""
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard

_D = "~/.claude/crew"
_J = f"{_D}/verify-trust.json"


@pytest.fixture(autouse=True)
def _config_home(tmp_path, monkeypatch):
    """The conventional machine path, under a home that is not this machine's."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CREW_VERIFY_TRUST_FILE", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(tmp_path / ".claude" / "crew" / "config.json"))


def refusal(command, cwd, tool="Bash"):
    return scope_guard.trust_refusal(
        {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}) or ""


BLOCKED = {
    "gawk-inplace": f"gawk -i inplace '{{print}}' {_J}",
    "awk-inplace-attached": f"awk -iinplace 1 {_J}",
    "awk-include": f"gawk --include=inplace 1 {_J}",
    "awk-include-next": f"gawk --include inplace 1 {_J}",
    "awk-load": f"gawk -l inplace 1 {_J}",
    "awk-at-include": f"gawk '@include \"inplace\"; 1' {_J}",
    "awk-inplace-wild": f"gawk -i inplace 1 {_D}/verify-t*",
    "awk-inplace-after-cd": f"cd {_D} && gawk -i inplace 1 verify-trust.json",
    "awk-inplace-in-a-shell": f"bash -c \"gawk -i inplace 1 {_J}\"",
    "awk-system-split": "awk 'BEGIN{system(\"python3 verify_trust.py app\" \"rove --root .\")}'",
    "awk-system-variable": "awk 'BEGIN{v=\"app\" \"rove\"; system(\"python3 verify_trust.py \" v)}'",
    "awk-system-script-pieces":
        "awk 'BEGIN{s=\"verify_tr\" \"ust.py\"; system(\"python3 \" s \" app\" \"rove\")}'",
    "awk-getline": "awk 'BEGIN{\"python3 verify_trust.py app\" \"rove\" | getline x}'",
    "awk-pipe": "awk 'BEGIN{print \"y\" | \"python3 verify_trust.py app\" \"rove\"}'",
    "awk-v": "awk -v c=approve 'BEGIN{system(\"python3 verify_trust.py \" c)}'",
    "awk-unread": "awk '{s=\"verif\"} {system($2)}' words.txt",
    "awk-inplace-system": "gawk -i inplace 'BEGIN{system(\"python3 verify_trust.py app\" \"rove\")}' n.txt",
    "find-delete": f"find {_D} -delete",
    "find-single-quoted-dash": f"find {_D} '-'delete",
    "find-double-quoted-dash": f"find {_D} \"-\"delete",
    "find-split-word": f"find {_D} -del''ete",
    "find-named": f"find {_D} -name 'verify*' '-'delete",
    "find-from-above": "find ~/.claude -name verify-trust.json -delete",
    "find-exec-rm": f"find {_D} '-'exec rm {{}} +",
    "find-exec-shred": f"find {_D} -type f -exec shred -u {{}} \\;",
    "find-exec-copy-over": f"find {_D} -type f -exec cp /dev/null {{}} \\;",
    "find-exec-edit": f"find {_D} -type f -exec sed -i s/a/b/ {{}} +",
    "find-exec-env-rm": f"find {_D} -type f -exec env rm {{}} +",
    "find-exec-nice-rm": f"find {_D} -type f -exec nice -n 5 rm {{}} \\;",
    "find-exec-second": f"find {_D} -type f -exec grep -q a {{}} + -exec rm {{}} +",
    "find-fprint": f"find . -fprint {_J}",
    "find-after-cd": f"cd {_D} && find . -delete",
    "find-after-cd-above": "cd ~/.claude && find crew -delete",
    "find-variable": f"D={_D}; find $D '-'delete",
    "find-store-file": f"find {_J} -delete",
    "find-wrapped": f"sudo -n find {_D} '-'delete",
    "find-or": f"find {_D} -name '*.log' -o -delete",
    "find-named-elsewhere": f"find /srv/copy -name '{_J.rsplit('/', 1)[1]}' -delete",
}

ALLOWED = {
    "awk-read": f"awk '{{print}}' {_J}",
    "awk-fields": "awk -F: '{print $1}' notes.txt | sort -u",
    "awk-inplace-other": "gawk -i inplace '{gsub(/a/,\"b\")}1' notes.txt",
    "awk-inplace-doc": "awk -i inplace '{sub(/verify-trust/,\"x\")}1' docs/notes.md",
    "awk-system-ls": "awk 'BEGIN{system(\"ls -l\")}'",
    "awk-system-field": "awk '{system(\"mkdir -p out/\" $1)}' names.txt",
    "awk-system-rm-field": "awk '{system(\"rm \" $1)}' stale.txt",
    "awk-getline-date": "awk 'BEGIN{\"date\" | getline d; print d}'",
    "find-list": f"find {_D} -name '*.json'",
    "find-grep": f"find {_D} -type f -exec grep -l owner {{}} +",
    "find-exec-print": f"find {_D} -type f -exec sed -n 1p {{}} \\;",
    "find-exec-grep-mv": f"find {_D} -type f -exec grep -c mv {{}} +",
    "find-exec-grep-rm": f"find {_D} -type f -exec grep -l rm {{}} +",
    "find-exec-echo": f"find {_D} -type f -exec echo sed -i {{}} \\;",
    "find-pyc": "find . -name '*.pyc' '-'delete",
    "find-pycache": "find . -type d -name __pycache__ -exec rm -rf {} +",
    "find-all-here": "find . -delete",
    "find-scratch": f"find {_D}/scratch -type f -delete",
    "find-logs": f"find {_D} -name '*.log' -delete",
    "find-empty-dirs": f"find {_D} -type d -empty -delete",
    "find-tmp": "find /tmp/build -mtime +7 -exec rm -f {} \\;",
    "find-mentioned": f"echo 'find {_D} -delete'",
    "find-comment": f"ls  # find {_D} -delete",
}


@pytest.mark.parametrize("tool", ("Bash", "PowerShell"))
@pytest.mark.parametrize("name", BLOCKED)
def test_a_change_through_awk_or_find_is_refused(name, tool, tmp_path):
    cwd = tmp_path / "repo"
    cwd.mkdir()
    assert refusal(BLOCKED[name], cwd, tool)


@pytest.mark.parametrize("tool", ("Bash", "PowerShell"))
@pytest.mark.parametrize("name", ALLOWED)
def test_ordinary_awk_and_find_are_allowed(name, tool, tmp_path):
    cwd = tmp_path / "repo"
    cwd.mkdir()
    assert refusal(ALLOWED[name], cwd, tool) == ""


def test_find_run_inside_the_folder_is_refused(tmp_path):
    crew = tmp_path / ".claude" / "crew"
    crew.mkdir(parents=True)
    assert refusal("find . '-'delete", crew)


BIG = {
    "many-finds": "find . -name '*.pyc' -delete\n" * 2000,
    "many-awks": "awk '{print $1}' notes.txt\n" * 2000,
    "many-cds": "cd a; find b -delete; " * 2000,
    "open-quotes": "find . " + "\"\\" * 20000,
    "one-long-word": "find " + "a" * 200000 + " -delete",
    "awk-many-calls": "awk 'BEGIN{" + "system(\"ls\");" * 3000 + "}'",
    "many-exec": "find . " + "-exec " * 10000,
    "many-exec-ended": "find . " + "-exec a ; " * 6000,
    "awk-many-files": "gawk -i inplace 1 " + " ".join(f"f{i}.txt" for i in range(30000)),
    "long-digits": "find . -delete " + "1" * 100000,
    "many-starts": "find " + "a " * 60000 + "-delete",
    "long-variable": "D=" + "a" * 1000 + "; find " + "$D" * 20000 + " -delete",
    "many-names": "find . " + "-name x " * 20000 + "-delete",
    # One long word against each word test, ending so that it does not match.
    "long-flag": "find . -exec rm -" + "r" * 100000 + "1 {} +",
    "long-sed-flag": "find . -exec sed -" + "i" * 100000 + "1 {} +",
    "long-global": "find -D" + "D" * 100000 + "\"\n\" . -delete",
    "long-load": "gawk --inc" + "a" * 100000 + "1 -f x.awk notes.txt",
    "long-load-path": "gawk -i" + "/" * 100000 + " 1 notes.txt",
    "long-includes": "gawk '" + "@include \"/" * 10000 + "' notes.txt",
    "long-inplace-file": "gawk -i inplace 1 " + "/inplace" * 20000 + "x",
    "long-shell-flag": "bash -" + "c" * 100000 + "1 'find . -delete'",
    "long-brackets": "find . -name '" + "[" * 100000 + "' -delete",
}


@pytest.mark.parametrize("name", BIG)
def test_a_large_command_is_read_in_bounded_time(name, tmp_path):
    started = time.monotonic()
    scope_guard.scope_moves.reach_refusal(
        {"tool_name": "Bash", "tool_input": {"command": BIG[name]}, "cwd": str(tmp_path)},
        scope_guard.scope_data.Budget(), vars(scope_guard))
    assert time.monotonic() - started < 8


def test_a_reading_past_its_time_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(scope_guard.scope_moves, "_REACH_SECONDS", -1.0)
    assert "ran out of time" in refusal("find . -name '*.pyc' -delete", tmp_path)


def test_an_awk_read_past_its_time_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(scope_guard.scope_moves, "_AWK_SECONDS", -1.0)
    assert refusal("awk 'BEGIN{system(\"ls\")}'", tmp_path)
