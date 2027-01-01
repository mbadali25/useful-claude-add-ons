"""The shape of hooks.json and its agreement with crew_hook.TABLE (L-0727, A8).

hooks.json registers 8 launcher commands: one per event, the bash one (crew 1.3.60: the second,
PowerShell registration cost about 0.4 s of start-up per hook and ran every guard twice; crew-hook.ps1
is registered by nothing since CLDDEV-338 P7). `TABLE` in crew_hook.py is the one contract for what the
launcher runs. These tests keep
the rest of the system on that contract:

  * hooks.json is exactly what `crew_instructions.claude_hooks()` renders from TABLE;
  * every TABLE row is a hook that was registered before the dispatcher, with the
    same event, matcher, script, argument and timeout (the recorded entry list);
  * every script TABLE names exists, and so does each PowerShell twin the plugin ships
    (a twin whose file is gone is not used: the row's `.sh` judges the call);
  * both launchers' event timeouts equal TABLE (without python the launcher starts no script, and
    test_crew_hook_no_python.py holds it to refusing every call a guard row of TABLE would see);
  * the Codex registrations are the HOOK_TABLE rows, through the launcher.
"""
import glob
import json
import os
import re
import sys

import context  # noqa: F401  pylint: disable=unused-import
import crew_hook
import crew_hook_harness as h
import crew_instructions as ci
import record_golden_hooks as rgh

PLUGIN = context._ROOT  # pylint: disable=protected-access
SCRIPTS = os.path.join(PLUGIN, "hooks", "scripts")
HOOKS_JSON = os.path.join(PLUGIN, "hooks", "hooks.json")
SH_TEXT = h.read_text(os.path.join(SCRIPTS, "crew-hook.sh"))
PS1_TEXT = h.read_text(os.path.join(SCRIPTS, "crew-hook.ps1"))


def _hooks():
    with open(HOOKS_JSON, encoding="utf-8") as handle:
        return json.load(handle)["hooks"]


def _registrations():
    out = []
    for event, rows in _hooks().items():
        for row in rows:
            for hook in row["hooks"]:
                out.append((event, row.get("matcher", ""), hook))
    return out


def test_hooks_json_has_exactly_eight_registrations_one_bash_launcher_per_event():
    registrations = _registrations()

    assert len(registrations) == 8
    assert sorted(e for e, _, _ in registrations) == sorted(crew_hook.EVENTS)
    for event, _, hook in registrations:
        assert hook.get("shell", "bash") == "bash", event


def test_every_registration_runs_the_bash_launcher_and_names_its_event():
    for event, _, hook in _registrations():
        assert hook["command"] == f'bash "${{CLAUDE_PLUGIN_ROOT}}/hooks/scripts/crew-hook.sh" {event}'


def _tool_names(matcher):
    """(plain tool names, whether the vault regex is part of it)."""
    vault = crew_hook.VAULT_MATCHER in matcher
    rest = matcher.replace(crew_hook.VAULT_MATCHER, "")
    return {name for name in rest.split("|") if name}, vault


def test_the_matchers_are_the_union_of_the_rows_tool_names():
    for event in crew_hook.EVENTS:
        rows = [row for row in crew_hook.TABLE if row.event == event]
        registered = crew_hook.REGISTERED_MATCHER[event]
        if any(not row.matcher for row in rows):
            assert registered == "", event
            continue
        names, vault = set(), False
        for row in rows:
            row_names, row_vault = _tool_names(row.matcher)
            names |= row_names
            vault = vault or row_vault
        assert _tool_names(registered) == (names, vault), event
    for event, matcher, _ in _registrations():
        assert matcher == crew_hook.REGISTERED_MATCHER[event]


def test_the_timeouts_are_the_largest_row_plus_ten_seconds():
    for event, _, hook in _registrations():
        assert hook["timeout"] == max(r.timeout for r in crew_hook.TABLE if r.event == event) + 10


def test_hooks_json_is_what_the_instruction_generator_renders_from_the_table():
    assert _hooks() == ci.claude_hooks()["hooks"]


REMOVED_TWINS = frozenset({"cloud-guard.ps1", "env-guard.ps1"})

# L-0727's whole point, stated as one number. Fifteen of the sixteen hook `.ps1`
# files are gone (slice 1-4; L-0869 took verify-gate, completion-audit,
# scope-guard and approval-hook, CLDDEV-334 took promote-gate). What is left is
# crew-hook.ps1, the launcher itself.
#
# This is deliberately a GLOB and not a check of `row.twin`: none of the four
# L-0869 deleted ever had a `twin=` row (they have been judged by their `.sh`
# since slice 2), so a `row.twin` assertion cannot see them come back. A
# re-added `.ps1` beside the launcher is exactly the regression to catch -
# whether or not any TABLE row points at it.
HOOK_PS1_LEFT = ["crew-hook.ps1"]


def test_only_the_launcher_remains_as_hook_ps1():
    found = sorted(os.path.basename(p) for p in glob.glob(os.path.join(SCRIPTS, "*.ps1")))

    assert found == HOOK_PS1_LEFT, (
        f"hooks/scripts holds {found}; L-0727 leaves exactly {HOOK_PS1_LEFT}. A new "
        "hook .ps1 needs its own ticket: on Windows the dispatcher runs the .sh "
        "through a strictly resolved Git Bash, and the python gate reads a PowerShell "
        "tool call itself.")


def test_every_table_script_exists_and_so_does_each_twin_that_ships():
    for row in crew_hook.TABLE:
        assert os.path.isfile(os.path.join(SCRIPTS, row.script)), row.script
        if row.twin in REMOVED_TWINS:
            assert not os.path.exists(os.path.join(SCRIPTS, row.twin)), row.twin
        elif row.twin:
            assert os.path.isfile(os.path.join(SCRIPTS, row.twin)), row.twin


def test_a_table_twin_with_no_file_is_not_used_for_a_power_shell_call_on_windows(monkeypatch):
    # no shipped row names a twin (CLDDEV-334), so the branch is exercised through synthetic ones
    monkeypatch.setattr(crew_hook, "TABLE", tuple(
        row._replace(twin=row.script.replace(".sh", ".ps1")) if row.script in ("cloud-guard.sh", "env-guard.sh")
        else row for row in crew_hook.TABLE))
    chosen = crew_hook.select("PreToolUse", "claude", {"tool_name": "PowerShell"}, windows=True)
    argvs = [argv for _, argv in chosen]

    for script in ("cloud-guard.sh", "env-guard.sh"):
        assert [script] in argvs, script
        assert [script.replace(".sh", ".ps1")] not in argvs, script


def test_the_table_rows_are_the_hooks_that_were_registered_before_the_dispatcher():
    before = [e for e in rgh.registrations() if e["flavour"] == "bash"]

    now = [(r.event, r.matcher, r.script, list(r.extra), r.timeout) for r in crew_hook.TABLE]

    # CLDDEV-136: the one deliberate difference from the recording is the approval row's limit, 20 -> 30
    for e in before:
        if (e["event"], e["script"], e["timeout"]) == ("UserPromptSubmit", "approval-hook.sh", 20):
            e["timeout"] = 30
    # CLDDEV-334: and the promote row also matches the PowerShell tool (it reached that tool as a `.ps1` twin before)
    for e in before:
        if (e["event"], e["script"], e["matcher"]) == ("PreToolUse", "promote-gate.sh", "Bash"):
            e["matcher"] = "Bash|PowerShell"
    assert now == [(e["event"], e["matcher"], e["script"], e["extra"], e["timeout"]) for e in before]


def test_a_power_shell_twin_is_a_row_that_had_one_registered_for_the_power_shell_tool():
    before = rgh.registrations()
    twins = {r.script.replace(".sh", ".ps1") for r in crew_hook.TABLE if r.twin}
    registered_ps = {e["script"] for e in before if e["flavour"] == "powershell"}

    assert twins <= registered_ps
    assert {r.twin for r in crew_hook.TABLE if r.twin} == set()  # CLDDEV-334: no row names a twin


def test_the_table_covers_every_script_the_event_needs_and_dedupes_nothing_by_accident():
    keys = [(r.event, r.script, r.extra, r.matcher) for r in crew_hook.TABLE]

    assert len(keys) == len(set(keys)) == 18


def test_the_sh_launcher_timeouts_equal_the_registration_timeouts():
    block = SH_TEXT[SH_TEXT.index('case "$EVENT" in\n  SessionStart|PreToolUse) TIMEOUT'):]
    block = block[:block.index("esac")]
    found = {}
    for line in block.splitlines():
        match = re.match(r"\s*([A-Za-z|]+)\) TIMEOUT=(\d+)", line)
        if match:
            for event in match.group(1).split("|"):
                found[event] = int(match.group(2))

    assert found == {event: crew_hook.event_timeout(event) for event in crew_hook.EVENTS}


def test_the_ps1_launcher_timeouts_equal_the_registration_timeouts():
    table = PS1_TEXT[PS1_TEXT.index("$crewTimeouts = @{"):]
    table = table[:table.index("}")]
    found = {name: int(value) for name, value in re.findall(r"(\w+) = (\d+)", table)}

    assert found == {event: crew_hook.event_timeout(event) for event in crew_hook.EVENTS}


def test_the_ps1_restricted_roles_equal_the_tables():
    mine = re.search(r"\$crewRestrictedRoles = @\(([^)]*)\)", PS1_TEXT).group(1)

    assert re.findall(r"'([^']+)'", mine) == list(crew_hook.RESTRICTED_ROLES)


def test_the_codex_rows_are_the_five_crew_context_rows_registered_before_the_dispatcher():
    mine = sorted((r.event, r.script, r.codex) for r in crew_hook.TABLE if r.codex is not None)

    assert mine == sorted([
        ("SessionStart", "crew-context.sh", ""), ("UserPromptSubmit", "crew-context.sh", ""),
        ("PostToolUse", "crew-context.sh", "apply_patch|Edit|Write"),
        ("PostToolUse", "crew-context.sh", crew_hook.VAULT_MATCHER),
        ("SubagentStart", "crew-context.sh", "")])


def test_instruction_generator_codex_rows_are_derived_from_the_table_not_copied():
    derived = [(row["event"], row["codex"]) for row in ci.HOOK_TABLE]

    assert derived == [(r.event, r.codex or None) for r in crew_hook.TABLE if r.codex is not None]


def test_a_table_matcher_is_an_empty_string_the_vault_regex_or_a_plain_tool_list():
    """The no-python fallback in crew-hook.sh judges nothing else, and runs a row it cannot judge;
    a general regex in TABLE needs that fallback taught first."""
    plain = re.compile(r"[A-Za-z0-9_|]+\Z")

    odd = [(r.script, m) for r in crew_hook.TABLE for m in (r.matcher, r.codex or "")
           if m and m != crew_hook.VAULT_MATCHER and not plain.match(m)]

    assert odd == []


def test_codex_registrations_go_through_the_launcher_with_the_harness_flag():
    hooks = ci.codex_hooks("/opt/crew")["hooks"]

    for event, entries in hooks.items():
        for entry in entries:
            hook = entry["hooks"][0]
            assert hook["command"] == f'bash "/opt/crew/hooks/scripts/crew-hook.sh" {event} --harness codex'
            script = os.path.normpath("/opt/crew/hooks/scripts/crew_hook.py")
            assert hook["commandWindows"] == (
                f"& '{sys.executable}' -E -s -X utf8 '{script}' {event} --harness codex")
            assert hook["timeout"] == crew_hook.event_timeout(event)


def test_no_registration_names_a_hook_script_directly():
    text = h.read_text(HOOKS_JSON)

    scripts = set(re.findall(r"hooks/scripts/([\w.-]+)", text))

    assert scripts == {"crew-hook.sh"}


def test_the_ps1_launcher_catches_an_unexpected_error_and_exits_2_for_an_armed_blocking_event():
    """Security re-read (L-0850): without it a terminating error ends the script with no exit code and the
    registration's `exit $LASTEXITCODE` says 0. The try opens before the first statement that can fail and
    closes at the end of the file; the flavour guard stays outside it, as test_flavour_guard.py requires."""
    opened = PS1_TEXT.index("\ntry {\n# Registration timeout")
    catch = PS1_TEXT[PS1_TEXT.rindex("\n} catch {"):]

    assert PS1_TEXT.index("if ($env:OS -ne 'Windows_NT') { exit 0 }") < opened
    assert PS1_TEXT.index("function Resolve-CrewPython") < opened < PS1_TEXT.index("$crewTimeouts = @{")
    assert "Test-CrewArmed" in catch and "-and $crewCatchArmed) { exit 2 }" in catch and catch.rstrip().endswith("}")


def test_the_sh_watchdog_stops_on_done_and_does_not_hold_the_payload():
    commands = [line.strip() for line in SH_TEXT.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert commands[0] == "set +e +o posix"
    stop = commands[commands.index("_unwatch() {") + 1:]
    assert not re.search(r"\b(kill|wait)\b", "\n".join(stop[:stop.index("}")]))

    watch = commands[commands.index("_watchdog() {") + 1:]
    watch = watch[:watch.index("}")]
    fallback = watch[watch.index(") || {") + 1:]
    assert fallback[:2] == ["(", "exec 3<&-"]
    assert fallback[-1] == ") >/dev/null 2>&1 &"
    child = watch[watch.index("exec 4> >(") + 1:watch.index("} >/dev/null 2>&1")]
    assert child[:2] == ["{", "exec 3<&-"]
    read = child.index('IFS= read -r -t "$secs" line || :')
    assert child[read + 1:read + 3] == ['[ "$line" = done ] && exit 0', "[ -e /dev/fd/0 ] || exit 0"]


def test_the_ps1_flavour_guard_trusts_the_platform_not_only_the_environment():
    """Security pass (L-0850): on Windows this launcher is the only one that runs, so an unset or
    changed OS variable must not make it exit 0. Real Windows is told by the platform."""
    guard = [line for line in PS1_TEXT.splitlines() if line.startswith("if ($env:OS -ne")]
    default = ("[string]$CrewPlatformMarker = $(if ([System.Environment]::OSVersion.Platform -eq "
               "[System.PlatformID]::Win32NT) { $env:OS = 'Windows_NT' })")

    # the guard stays the exact line tests/test_flavour_guard.py holds every registered .ps1 to, and the
    # parameter default (which runs before it) puts OS back on a real Windows host
    assert guard == ["if ($env:OS -ne 'Windows_NT') { exit 0 }"]
    assert default in PS1_TEXT
