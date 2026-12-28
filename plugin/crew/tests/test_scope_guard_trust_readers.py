"""scope_guard: more programs that only read may be given the machine config (CLDDEV-356).

Reading the file is not changing it. `sha256sum`, `cmp` and `diff` join the programs whose
pipelines are dropped before the machine-config check, each with its own option list, in Bash
only. `jq` joins them with no option that loads a file or a module: one filter and at most
one file.
Every command here is text the guard judges: none is run, and no config is touched.
"""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard

_C = "~/.claude/crew/config.json"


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
    "sha256sum": f"sha256sum {_C}",
    "sha256sum-head": f"sha256sum -b {_C} | head -1",
    "cmp": f"cmp -s {_C} /tmp/a.json",
    "cmp-head": f"cmp {_C} /tmp/a.json | head",
    "diff": f"diff -u {_C} /tmp/a.json",
    "diff-head": f"diff {_C} /tmp/a.json 2>/dev/null | head -20",
    "jq-read": f"jq '.verifyTrust.autoOwners' {_C}",
    "jq": f"jq . {_C}",
    "jq-options": f"jq -r -c -e -S -M -j -a . {_C}",
    "jq-cluster": f"jq -rc . {_C}",
    "jq-long": f"jq --raw-output --compact-output --exit-status --sort-keys . {_C}",
    "jq-head": f"jq -r . {_C} 2>/dev/null | head -5",
    "jq-fed": f"cat {_C} | jq .",
    "jq-quoted-filter-marks": f"jq '.a? | .[] | {{b: .c}} | . * 2' {_C}",
}


@pytest.mark.parametrize("name", ALLOWED)
def test_reading_the_machine_config_is_allowed(name, tmp_path):
    assert refusal(ALLOWED[name], tmp_path) == ""


BLOCKED = {
    # A write beside, or fed by, a reader.
    "sha-redirect": f"sha256sum /tmp/a.json > {_C}",
    "sha-redirect-self": f"sha256sum {_C} > {_C}",
    "sha-append": f"sha256sum /tmp/a.json >> {_C}",
    "cmp-redirect": f"cmp /tmp/a /tmp/b > {_C}",
    "cmp-tee": f"cmp /tmp/a /tmp/b | tee {_C}",
    "diff-redirect": f"diff /tmp/a /tmp/b > {_C}",
    "diff-tee": f"diff /tmp/a /tmp/b | tee {_C}",
    "sha-then-copy": f"sha256sum {_C}; cp /tmp/a.json {_C}",
    "diff-then-move": f"diff {_C} /tmp/a && mv /tmp/a {_C}",
    "diff-xargs": f"diff /tmp/a /tmp/b | xargs cp /tmp/b {_C}",
    "diff-into-shell": f"diff {_C} /tmp/a | sh",
    "cmp-substitution": f"cmp {_C} a $(cp /tmp/a.json {_C})",
    # An option that is not on the program's list.
    "diff-output": f"diff --output={_C} /tmp/a /tmp/b",
    "diff-paginate": f"diff -l {_C} /tmp/a",
    "sha-check": f"sha256sum -c {_C}",
    "cmp-unknown": f"cmp --output={_C} /tmp/a /tmp/b",
    # Not this program.
    "path-sha": f"./sha256sum {_C}",
    "own-path": f"PATH=/tmp; sha256sum {_C}",
    "beside-python": f"sha256sum {_C}; python3 -c 'print(1)'",
    # jq: a write beside or after it.
    "jq-redirect": f"jq . /tmp/a.json > {_C}",
    "jq-redirect-self": f"jq . {_C} > {_C}",
    "jq-append": f"jq . /tmp/a.json >> {_C}",
    "jq-tee": f"jq . /tmp/a.json | tee {_C}",
    "jq-sponge": f"jq . {_C} | sponge {_C}",
    "jq-into-shell": f"jq -r .x {_C} | sh",
    "jq-into-bash": f"jq -r .x {_C} | bash",
    "jq-into-xargs": f"jq -r .x {_C} | xargs rm",
    "jq-into-writer": f"jq . {_C} | sort -o {_C}",
    "jq-then-move": f"jq . {_C} && mv /tmp/a {_C}",
    "jq-substitution": f"jq . {_C} $(cp /tmp/a.json {_C})",
    "jq-inside-substitution": f"echo $(jq . {_C})",
    "jq-backtick": f"jq `cp /tmp/a.json {_C}` {_C}",
    "jq-process-substitution": f"jq . <(cat {_C})",
    "jq-bare-variable": f"O=x; jq $O {_C}",
    # jq: an option that is not on its list, or an operand too many.
    "jq-from-file": f"jq -f /tmp/f.jq {_C}",
    "jq-from-file-long": f"jq --from-file /tmp/f.jq {_C}",
    "jq-from-file-cluster": f"jq -rf /tmp/f.jq {_C}",
    "jq-from-file-quoted": f"jq \"-f\" /tmp/f.jq {_C}",
    "jq-library": f"jq -L /tmp . {_C}",
    "jq-library-long": f"jq --library-path=/tmp . {_C}",
    "jq-rawfile": f"jq --rawfile a {_C} .",
    "jq-slurpfile": f"jq --slurpfile a {_C} . /tmp/a.json",
    "jq-arg": f"jq --arg a b . {_C}",
    "jq-args": f"jq --args . {_C}",
    "jq-jsonargs": f"jq --jsonargs . {_C}",
    "jq-unbuffered": f"jq --unbuffered . {_C}",
    "jq-abbreviated": f"jq --raw-out . {_C}",
    "jq-abbreviated-from": f"jq --from /tmp/f.jq {_C}",
    "jq-option-value": f"jq --raw-output=1 . {_C}",
    "jq-unknown": f"jq -i . {_C}",
    "jq-end-of-options": f"jq -- . {_C}",
    "jq-null-input": f"jq -n . {_C}",
    "jq-extra-operand": f"jq . {_C} /tmp/a.json",
    "jq-no-filter": f"jq -r | cat {_C}",
    "jq-import": f"jq 'import \"a\" as a; .' {_C}",
    "jq-include": f"jq 'include \"a\"; .' {_C}",
    "jq-modulemeta": f"jq '\"a\" | modulemeta' {_C}",
    "jq-path": f"./jq . {_C}",
    "jq-own-path": f"PATH=/tmp; jq . {_C}",
    "jq-beside-python": f"jq . {_C}; python3 -c 'print(1)'",
    # jq: a word the shell may rewrite, so that what is read here is not what jq is given.
    "jq-filter-variable": f"F=.; jq \"$F\" {_C}",
    "jq-filter-variable-bare": f"F=modulemeta; jq $F {_C}",
    "jq-filter-holds-import": f"X=import; jq \"$X \\\"a\\\" as a; .\" {_C}",
    "jq-filter-assembled": f"A=module; B=meta; jq \".a|$A$B\" {_C}",
    "jq-filter-assembled-braced": f"A=mod; jq \".a|${{A}}ulemeta\" {_C}",
    "jq-filter-backtick": f"jq \"`cat /tmp/f`\" {_C}",
    "jq-single-quoted-dollar": f"jq '. as $a | $a' {_C}",
    "jq-option-variable": f"O=r; jq \"-$O\" . {_C}",
    "jq-file-variable": f"F=x; cat {_C} | jq . \"$F\"",
    "jq-file-home": "jq . \"$HOME/.claude/crew/config.json\"",
    "jq-file-star": f"jq . {_C}*",
    "jq-file-star-dir": "jq . ~/.claude/crew/*.json",
    "jq-file-question": "jq . ~/.claude/crew/config.jso?",
    "jq-file-bracket": "jq . ~/.claude/crew/config.jso[n]",
    "jq-file-brace": f"jq . {_C} /tmp/{{a,b}}.json",
    "jq-filter-glob": f"jq .a* {_C}",
    "jq-option-glob": f"jq -r* . {_C}",
    "jq-fed-file-star": f"cat {_C} | jq . /tmp/*",
}


@pytest.mark.parametrize("name", BLOCKED)
def test_a_command_that_may_change_it_is_refused(name, tmp_path):
    assert refusal(BLOCKED[name], tmp_path)


@pytest.mark.parametrize("command", [f"sha256sum {_C}", f"cmp {_C} a", f"diff {_C} a", f"jq . {_C}"])
def test_powershell_is_judged_as_before(command, tmp_path):
    assert "verifyTrust.autoOwners" in refusal(command, tmp_path, "PowerShell")
