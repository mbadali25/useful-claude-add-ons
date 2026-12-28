"""scope_guard: three more programs that only read may be given the machine config (CLDDEV-356).

Reading the file is not changing it. `sha256sum`, `cmp` and `diff` join the programs whose
pipelines are dropped before the machine-config check, each with its own option list, in Bash
only. `jq` is not one of them: `test_scope_guard_trust_data` holds a `jq` read as refused.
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
    "jq": f"jq . {_C}",
}


@pytest.mark.parametrize("name", BLOCKED)
def test_a_command_that_may_change_it_is_refused(name, tmp_path):
    assert refusal(BLOCKED[name], tmp_path)


@pytest.mark.parametrize("command", [f"sha256sum {_C}", f"cmp {_C} a", f"diff {_C} a"])
def test_powershell_is_judged_as_before(command, tmp_path):
    assert "verifyTrust.autoOwners" in refusal(command, tmp_path, "PowerShell")
