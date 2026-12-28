"""scope_guard: four more programs that only read may be given the machine config (CLDDEV-356).

Reading the file is not changing it. `jq`, `sha256sum`, `cmp` and `diff` join the programs whose
pipelines are dropped before the machine-config check, each with its own option list, in Bash
only. Every command here is text the guard judges: none is run, and no config is touched.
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
    "jq": f"jq . {_C}",
    "jq-filter": f"jq -r '.pm.authority' {_C}",
    "jq-head": f"jq .pm {_C} | head",
    "sha256sum": f"sha256sum {_C}",
    "sha256sum-head": f"sha256sum -b {_C} | head -1",
    "cmp": f"cmp -s {_C} /tmp/a.json",
    "cmp-head": f"cmp {_C} /tmp/a.json | head",
    "diff": f"diff -u {_C} /tmp/a.json",
    "diff-head": f"diff {_C} /tmp/a.json 2>/dev/null | head -20",
}


@pytest.mark.parametrize("name", ALLOWED)
def test_reading_the_machine_config_is_allowed(name, tmp_path):
    assert refusal(ALLOWED[name], tmp_path) == ""


BLOCKED = {
    # A write beside, or fed by, a reader.
    "jq-redirect": f"jq . /tmp/a.json > {_C}",
    "jq-redirect-self": f"jq '.pm={{}}' {_C} > {_C}",
    "jq-append": f"jq . /tmp/a.json >> {_C}",
    "jq-tee": f"jq . /tmp/a.json | tee {_C}",
    "cmp-redirect": f"cmp /tmp/a /tmp/b > {_C}",
    "diff-redirect": f"diff /tmp/a /tmp/b > {_C}",
    "diff-tee": f"diff /tmp/a /tmp/b | tee {_C}",
    "sha-then-copy": f"sha256sum {_C}; cp /tmp/a.json {_C}",
    "diff-then-move": f"diff {_C} /tmp/a && mv /tmp/a {_C}",
    "jq-xargs": f"jq -r .p /tmp/a.json | xargs cp /tmp/b {_C}",
    "jq-into-shell": f"jq -r .cmd {_C} | sh",
    "jq-substitution": f"jq . {_C} $(cp /tmp/a.json {_C})",
    # An option that is not on the program's list.
    "diff-output": f"diff --output={_C} /tmp/a /tmp/b",
    "diff-paginate": f"diff -l {_C} /tmp/a",
    "jq-from-file": f"jq -f /tmp/prog {_C}",
    "sha-check": f"sha256sum -c {_C}",
    "cmp-unknown": f"cmp --output={_C} /tmp/a /tmp/b",
    # Not this program.
    "path-jq": f"./jq . {_C}",
    "own-path": f"PATH=/tmp; jq . {_C}",
    "beside-python": f"sha256sum {_C}; python3 -c 'print(1)'",
}


@pytest.mark.parametrize("name", BLOCKED)
def test_a_command_that_may_change_it_is_refused(name, tmp_path):
    assert refusal(BLOCKED[name], tmp_path)


@pytest.mark.parametrize("command", [f"jq . {_C}", f"sha256sum {_C}", f"cmp {_C} a", f"diff {_C} a"])
def test_powershell_is_judged_as_before(command, tmp_path):
    assert "verifyTrust.autoOwners" in refusal(command, tmp_path, "PowerShell")
