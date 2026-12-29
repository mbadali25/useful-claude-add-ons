"""scope_guard: searching for the trust keys is not changing them (CLDDEV-370).

More shapes that only read are allowed by the machine-config check: `awk` and `sed` programs
that write nothing, `sort`, `tr`, `find`, `xargs` over a reader, a locale or `timeout` prefix,
whole-line comments, and in PowerShell the reading cmdlets.
Every command here is text the guard judges: none is run, and no config is touched.
"""
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard

_C = "~/.claude/crew/config.json"
_F = "plugin/crew/CONFIG.md"


@pytest.fixture(autouse=True)
def _config_home(tmp_path, monkeypatch):
    """The conventional machine path, under a home that is not this machine's."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(tmp_path / ".claude" / "crew" / "config.json"))


def refusal(command, cwd, tool="Bash"):
    return scope_guard.trust_refusal(
        {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}) or ""


ALLOWED = {
    "awk-regex": f"awk '/verifyTrust/' {_F}",
    "awk-alternation": f"awk '/verifyTrust|autoOwners/ {{n++}} END {{print n+0}}' {_F}",
    "awk-and": f"awk '/verifyTrust/ && NR==10' {_F} | head",
    "awk-match": "awk -F'\\t' '$1 ~ /verifyTrust|x/ {c++} END {print c+0}' notes.txt",
    "awk-var": f"awk -v k=verifyTrust 'index($0,k)' {_F}",
    "awk-fields": "grep -rn verifyTrust plugin/crew | awk -F: '{print $1}' | sort | uniq -c",
    "sed-print": f"sed -n '/verifyTrust/p' {_F}",
    "sed-range": f"sed -n '/verifyTrust/,+5p' {_F}",
    "sed-subst": f"sed 's/verifyTrust/X/g' {_F} | head",
    "sort-key": "grep -rn verifyTrust plugin/crew | sort -t: -k1,1 -u",
    "sort-number": "grep -rc verifyTrust plugin/crew | sort -t: -k2 -rn | head",
    "tr": "grep -rn verifyTrust plugin/crew 2>&1 | tr -d '\\r' | head",
    "nl-column": "grep -rn verifyTrust plugin/crew | nl | column -t",
    "xargs": "grep -rl verifyTrust plugin | xargs ls -l | head",
    "find-xargs": "find plugin/crew -name '*.py' -newer README.md -print | xargs grep -n verifyTrust",
    "true": f"grep -n verifyTrust {_F} || true",
    "timeout": "timeout 60 grep -rn verifyTrust plugin/crew",
    "locale": f"LC_ALL=C grep -n verifyTrust {_F}",
    "comment": "# look for the keys\ngrep -rn verifyTrust plugin/crew/hooks",
}

PS_ALLOWED = {
    "select-string": f"Select-String -Path {_F} -Pattern verifyTrust",
    "get-content": f"Get-Content {_F} | Select-String 'verifyTrust|autoOwners'",
    "tree": "Get-ChildItem plugin/crew -Recurse -Filter *.py | Select-String -Pattern verifyTrust",
    "git-diff": "git diff origin/main -- plugin/crew | Select-String verifyTrust",
    "git-log": "git log -S verifyTrust --oneline",
    "git-grep": "git grep -n verifyTrust -- plugin/crew",
    "rg": "rg -n verifyTrust plugin/crew | Select-Object -First 5",
    "config": f"Select-String -Path {_C} -Pattern verifyTrust",
    "config-json": f"Get-Content {_C} | ConvertFrom-Json | Select-Object -ExpandProperty verifyTrust",
}


@pytest.mark.parametrize("name", ALLOWED)
def test_a_bash_search_for_the_keys_is_allowed(name, tmp_path):
    assert refusal(ALLOWED[name], tmp_path) == ""


@pytest.mark.parametrize("name", PS_ALLOWED)
def test_a_powershell_search_for_the_keys_is_allowed(name, tmp_path):
    assert refusal(PS_ALLOWED[name], tmp_path, "PowerShell") == ""


BLOCKED = {
    "awk-redirect": f"awk '/verifyTrust/ {{print > \"{_C}\"}}' /tmp/a",
    "awk-append": f"awk '{{print >> \"{_C}\"}}' /tmp/a.json # verifyTrust",
    "awk-pipe": f"awk '{{print | \"tee {_C}\"}}' /tmp/verifyTrust",
    "awk-system": f"awk 'BEGIN {{system(\"cp /tmp/verifyTrust {_C}\")}}'",
    "awk-getline": f"awk 'BEGIN {{\"cp /tmp/verifyTrust {_C}\" | getline}}'",
    "awk-slashes-in-strings": "awk 'BEGIN {print \"~/\" | \"sh\"; x=\"/\"}' /tmp/verifyTrust",
    "awk-pipe-after-regex": "awk '/a/ {print | \"sh\"} /verifyTrust/' /tmp/a",
    "awk-indirect": "awk 'BEGIN {f=\"sys\" \"tem\"; @f(\"x verifyTrust\")}'",
    "awk-inplace": f"awk -i inplace '/verifyTrust/' {_C}",
    "awk-program-file": f"awk -f /tmp/verifyTrust.awk {_C}",
    "awk-unquoted": f"P=x; awk \"$P\" {_C} # verifyTrust",
    "awk-to-shell": f"awk '/verifyTrust/' {_C} | sh",
    "awk-output": f"awk '/verifyTrust/' /tmp/a > {_C}",
    "awk-tilde-inside-a-regex": "awk -v c=sh 'NR==1 && /~/ {print | c; x=1/2}' /tmp/verifyTrust",
    "awk-pipe-after-first-regex": "awk -v c=sh '/a~/ {print | c} /verifyTrust/' /tmp/a",
    "find-glob-start": "find * -name verifyTrust",
    "find-glob-value": "find . -name * -newer verifyTrust",
    "sed-inplace": f"sed -i 's/a/verifyTrust/' {_C}",
    "sed-inplace-late": f"sed -n '/verifyTrust/p' {_C} -i",
    "sed-write": f"sed -n '/verifyTrust/w {_C}' /tmp/a",
    "sed-write-flag": f"sed 's/a/verifyTrust/w {_C}' /tmp/a",
    "sed-exec": "sed 's/.*/cp a b/e' verifyTrust",
    "sed-variable": f"O=-i; sed -n '/verifyTrust/p' $O {_C}",
    "sed-two-scripts": f"sed -n -e '/verifyTrust/p' -i {_C}",
    "sort-output": f"grep verifyTrust /tmp/a | sort -r -o {_C}",
    "sort-output-cluster": f"sort -uo {_C} /tmp/verifyTrust",
    "sort-compress": "sort --compress-program=sh verifyTrust",
    "find-delete": "find ~/.claude/crew -name verifyTrust -delete",
    "find-exec": f"find . -name verifyTrust -exec cp {{}} {_C} \\;",
    "find-fprint": f"find . -name verifyTrust -fprint {_C}",
    "xargs-writer": "grep -l verifyTrust /tmp/a | xargs cp -t ~/.claude/crew",
    "xargs-shell": "grep verifyTrust /tmp/a | xargs sh -c",
    "xargs-replace": f"grep verifyTrust /tmp/a | xargs -I@ cp @ {_C}",
    "timeout-writer": f"timeout 5 cp /tmp/verifyTrust {_C}",
    "locale-writer": f"LC_ALL=C tee {_C} < /tmp/verifyTrust",
    "path-prefix": f"PATH=/tmp grep verifyTrust {_C}",
    "comment-then-write": f"# verifyTrust\ncp /tmp/a.json {_C}",
    "comment-hides-nothing": f"grep 'verifyTrust\n#' x; cp /tmp/a {_C}",
}

# Review of 3bd4008d0: a word awk reads as an option, however it is quoted, and its neighbours.
BLOCKED.update({
    "awk-quoted-inplace": f"awk '-i' inplace '/verifyTrust/' {_C}",
    "awk-double-quoted-inplace": f"awk \"-i\" inplace '/verifyTrust/' {_C}",
    "awk-quoted-source": "awk '-e' 'BEGIN{system(\"sh x\")}' /tmp/verifyTrust",
    "awk-quoted-program-file": f"awk '-f' /tmp/verifyTrust.awk {_C}",
    "awk-quoted-pretty-print": f"awk '-o{_C}' '/verifyTrust/' /tmp/a",
    "awk-quoted-dump": f"awk '-d{_C}' '/verifyTrust/' /tmp/a",
    "awk-quoted-profile": f"awk '-p{_C}' '/verifyTrust/' /tmp/a",
    "awk-empty-then-option": f"awk ''-i inplace '/verifyTrust/' {_C}",
    "awk-option-after-options": f"awk -F: '-i' inplace '/verifyTrust/' {_C}",
    "awk-glob-variable": f"awk -v k=* '/verifyTrust/' {_C}",
    "awk-glob-separator": f"awk -F * '/verifyTrust/' {_C}",
    "sed-quoted-inplace": f"sed '-i' 's/a/verifyTrust/' {_C}",
    "sed-quoted-inplace-late": f"sed -n '/verifyTrust/p' {_C} '-i'",
    "find-quoted-delete": "find ~/.claude/crew -name verifyTrust '-delete'",
    "sort-quoted-output": f"grep verifyTrust /tmp/a | sort '-o' {_C}",
})

PS_BLOCKED = {
    "set-content": f"Get-Content a | Set-Content {_C} # verifyTrust",
    "redirect": f"Select-String verifyTrust a > {_C}",
    "out-file": f"Select-String verifyTrust a | Out-File {_C}",
    "tee": f"Get-Content verifyTrust | Tee-Object {_C}",
    "script-block": f"Get-Content verifyTrust | ForEach-Object {{ Set-Content {_C} $_ }}",
    "subexpression": f"Select-String verifyTrust (Remove-Item {_C})",
    "second-command": f"Select-String verifyTrust a; Copy-Item b {_C}",
    "newline": f"Select-String verifyTrust a\nCopy-Item b {_C}",
    "call-operator": f"Select-String verifyTrust a & Copy-Item b {_C}",
    "git-output": f"git diff --output={_C} -S verifyTrust",
    "rg-pre": f"rg --pre cp verifyTrust {_C}",
    "stop-parsing": f"git log --% -S verifyTrust --output={_C}",
    "git-array-argument": f"git log -S verifyTrust,--output={_C}",
    "curly-quote": f"Select-String ‘verifyTrust’; Remove-Item {_C}",
}

# Review of 3bd4008d0: where PowerShell makes two words or two statements of what reads as one.
PS_BLOCKED.update({
    "bare-cr": f"Get-Content verifyTrust\rRemove-Item {_C}",
    "space-then-cr": f"Get-Content verifyTrust \rRemove-Item {_C}",
    "crlf": f"Get-Content verifyTrust\r\nRemove-Item {_C}",
    "cr-in-a-pipeline": f"Get-Content verifyTrust |\rRemove-Item {_C}",
    "vertical-tab": f"Get-Content verifyTrust\x0bRemove-Item {_C}",
    "quoted-then-bare-git": f"git log -S verifyTrust 'x'--output={_C}",
    "double-quoted-then-bare-git": f"git log -S verifyTrust \"x\"--output={_C}",
    "quoted-then-bare-rg": f"rg 'verifyTrust'--pre=cp {_C}",
    "bare-then-quoted": f"git log -S verifyTrust x'y' --output={_C}",
    "two-quoted": f"git log -S 'verifyTrust''--output={_C}'",
    "embedded-double-quote": f"git log -S verifyTrust 'x\\\" --output={_C}'",
    "embedded-double-quote-rg": f"rg verifyTrust 'x\" --pre=cp' {_C}",
    "embedded-single-quote": f"git log -S verifyTrust \"x' --output={_C}\"",
    "trailing-backslash": f"git log -S 'verifyTrust \\' ' --output={_C}'",
    "colon-option": f"git log -S:--output={_C} -S verifyTrust",
    "empty-argument": f"git log -S '' verifyTrust --output={_C}",
})


@pytest.mark.parametrize("name", BLOCKED)
def test_a_bash_command_that_may_change_it_is_refused(name, tmp_path):
    assert refusal(BLOCKED[name], tmp_path)


@pytest.mark.parametrize("name", PS_BLOCKED)
def test_a_powershell_command_that_may_change_it_is_refused(name, tmp_path):
    assert refusal(PS_BLOCKED[name], tmp_path, "PowerShell")


@pytest.mark.parametrize("command", [
    "awk '" + "~/" * 20000 + "' verifyTrust",
    "awk '/" + "\\\\" * 20000 + "' verifyTrust",
    "sed -n '/" + "a/,/" * 10000 + "' verifyTrust",
    "\n".join(["# verifyTrust"] * 3000) + "\ngrep x y",
    "true; " * 3000 + "grep verifyTrust y",
    "awk '" + " " * 49000 + "x' verifyTrust",
    "awk '$1" + " " * 49000 + "x' verifyTrust",
    "awk '" + "~ " * 24000 + "x' verifyTrust",
    "awk '" + "~" + " " * 24000 + "!" + " " * 24000 + "x' verifyTrust",
    "LANG=C " * 7000 + "grep verifyTrust y",
    "xargs " + "-r " * 16000 + "grep verifyTrust",
], ids=["awk-tildes", "awk-escapes", "sed-addresses", "comments", "stages", "awk-blanks", "awk-field-blanks",
        "awk-tilde-blanks", "awk-bang-blanks", "prefixes", "xargs-options"])
def test_long_searches_are_judged_in_time(command, tmp_path):
    began = time.monotonic()
    refusal(command, tmp_path)
    assert time.monotonic() - began < 8


@pytest.mark.parametrize("command", [
    "awk '" + " " * 49000 + "x' y", "awk '$1" + " " * 49000 + "x' y",
    "awk '" + "~" + " " * 24000 + "!" + " " * 24000 + "x' y",
], ids=["blanks", "field-blanks", "bang-blanks"])
def test_the_awk_regex_reading_is_linear(command):
    began = time.monotonic()
    scope_guard.scope_data.without_reads(command)
    assert time.monotonic() - began < 1


def test_an_apostrophe_in_double_quotes_hides_no_variable():
    assert scope_guard.scope_data._bare_variable(['"\'"$O"\'"'])  # pylint: disable=protected-access
    assert not scope_guard.scope_data._bare_variable(["'$O'"])  # pylint: disable=protected-access


def test_a_very_long_powershell_command_is_not_read_for_an_allowance():
    assert not scope_guard.scope_data.ps_only_reads("Select-String verifyTrust " + "a " * 30000)
