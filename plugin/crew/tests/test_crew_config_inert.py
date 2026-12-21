"""T-0070's inert-settings tests, split out of test_crew_config.py when that
module passed pylint's max-module-lines (3400) after merging main 3d4b4b5d.
`INERT_HOSTILE` and `assert_inert_escaped` are imported by test_crew_context.py
and test_status.py from here."""

import copy
import json
import os
import re

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_config
import crew_fixtures
import crew_state
from test_crew_config import _TEMPLATE_PATH, _global

# --- T-0070: inert settings are named, never silently ignored ---------------
#
# A key the installed crew does not act on is named in one line. The rule is a
# set difference against `default_config()` (the function the drift test above
# pins to the template), plus `INERT_PENDING`'s value-level entries, plus every
# path the global filter drops. `autopilot.approval: self` (the incident) landed in
# T-0010, so it is must-stay-quiet now, and so is `autopilot.ship` since T-0011 landed;
# T-0029 (crew 1.1.6) landed `autopilot.maxLanes` and `autopilot.reviewPolicy`, so they are
# must-stay-quiet too, as is `autopilot.deploy: nonprod|all` since L-0649 (G4), and so are
# L-0541's `maxTicketsPerRun` and `mode: backlog` (rush G6b).

_INERT_CASES = []  # every value-level row has landed (L-0649, L-0541)


def _nested(dotted, value):
    out = node = {}
    parts = dotted.split(".")
    for part in parts[:-1]:
        node[part] = {}
        node = node[part]
    node[parts[-1]] = value
    return out


def _deep_merge(base, extra):
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


@pytest.mark.parametrize("dotted,value,ticket", _INERT_CASES,
                         ids=[f"{c[0]}={c[1]}" for c in _INERT_CASES])
def test_an_unimplemented_key_is_named_inert(tmp_path, dotted, value, ticket):
    root = crew_fixtures.make_repo(tmp_path, config=_nested(dotted, value), git=False)
    entries = crew_config.inert_settings(str(root))
    hits = [e for e in entries if e["key"] == dotted]
    assert len(hits) == 1, entries
    entry = hits[0]
    assert entry["value"] == value
    assert entry["ticket"] == ticket
    assert entry["effect"]
    assert entry["layer"] == "repo"
    line = crew_config.format_inert(entries, "9.9.9")
    assert line.startswith("Inert settings (crew 9.9.9 does not act on them):")
    shown = value if isinstance(value, str) else json.dumps(value)
    assert f"{dotted}={shown} ({ticket})" in line
    assert "\n" not in line


def test_an_unknown_key_is_named_not_read(tmp_path):
    root = crew_fixtures.make_repo(tmp_path, config={"autopilot": {"frobnicate": 1}}, git=False)
    entries = crew_config.inert_settings(str(root))
    assert [(e["key"], e["value"], e["ticket"]) for e in entries] == [
        ("autopilot.frobnicate", 1, None)]
    assert entries[0]["effect"] == ("not read by this crew - a typo, or a key from "
                                    "another crew version")
    assert "autopilot.frobnicate=1 (unknown key)" in crew_config.format_inert(entries, None)


def test_the_line_says_this_crew_without_a_version():
    entries = [{"key": "a.b", "value": 1, "effect": "x", "ticket": None,
                "kind": "unknown", "layer": "repo"}]
    assert crew_config.format_inert(entries, None).startswith(
        "Inert settings (this crew does not act on them):")


def test_default_config_is_quiet(tmp_path):
    root = crew_fixtures.make_repo(tmp_path, config=crew_config.default_config(), git=False)
    assert crew_config.inert_settings(str(root)) == []


def test_no_config_is_quiet(tmp_path):
    root = crew_fixtures.make_repo(tmp_path, config=None, git=False)
    assert crew_config.inert_settings(str(root)) == []


def test_platform_facts_are_quiet(tmp_path):
    # The 25 machine facts `platform-sync` stamps, as measured in this repo's
    # own .crew/config.json on 2026-09-27: not settings a person sets.
    facts = {"os": "windows", "wsl": True, "shell": "pwsh", "windowsHostIp": "10.0.0.1",
             "gitBash": "C:/Program Files/Git/bin/bash.exe", "python": "py -3",
             "pwshPath": "C:/Program Files/PowerShell/7/pwsh.exe", "codexOnPath": True,
             "detectedAt": "2026-09-27T00:00:00Z", "probe": {"ok": True, "ms": 12}}
    root = crew_fixtures.make_repo(tmp_path, config={"platform": facts}, git=False)
    assert crew_config.inert_settings(str(root)) == []


@pytest.mark.parametrize("dotted,value", [
    ("autopilot.mode", "plan"), ("autopilot.mode", "off"), ("autopilot.deploy", "none"),
    # L-0649 (G4): the deploy phase acts on both arming values.
    ("autopilot.deploy", "nonprod"), ("autopilot.deploy", "all"),
    # T-0010 is on main: the incident's own key now does something.
    ("autopilot.approval", "self"), ("autopilot.questions", "self"), ("autopilot.maxPhases", 100),
    # T-0029's wave keys landed with crew_wave.py.
    ("autopilot.maxLanes", 3), ("autopilot.reviewPolicy", "fix-and-rereview")])
def test_an_implemented_value_is_quiet(tmp_path, dotted, value):
    root = crew_fixtures.make_repo(tmp_path, config=_nested(dotted, value), git=False)
    assert crew_config.inert_settings(str(root)) == []


def test_a_key_entering_the_defaults_goes_quiet(tmp_path, monkeypatch):
    root = crew_fixtures.make_repo(tmp_path, config={"autopilot": {"laterKnob": 3}},
                                   git=False)
    assert [e["key"] for e in crew_config.inert_settings(str(root))] == [
        "autopilot.laterKnob"]
    monkeypatch.setattr(crew_state, "AUTOPILOT_DEFAULTS",
                        dict(crew_state.AUTOPILOT_DEFAULTS, laterKnob=1))
    assert crew_config.inert_settings(str(root)) == []


def test_an_open_table_entry_is_quiet(tmp_path):
    # `dev.roles` is an open table: its keys are the user's, not crew's.
    root = crew_fixtures.make_repo(
        tmp_path, config={"dev": {"roles": {"developer": {"provider": "codex"}}}}, git=False)
    assert crew_config.inert_settings(str(root)) == []


_CONFIG_MD = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "CONFIG.md")
# R-C4: CONFIG.md is the key index; the family tables are in reference.md.
_REFERENCE_MD = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                             "docs", "configuration", "reference.md")


def _documented_keys():
    """Every backticked dotted key in the first column of a table in CONFIG.md
    or reference.md, plus every leaf of the committed template."""
    tops = set(crew_config.default_config())
    keys = set()
    for document in (_CONFIG_MD, _REFERENCE_MD):
        with open(document, encoding="utf-8") as fh:
            for line in fh:
                if not line.startswith("|"):
                    continue
                first = line.strip().strip("|").split("|")[0]
                for key in re.findall(r"`([A-Za-z][A-Za-z0-9_.]*)`", first):
                    if "." in key and key.split(".")[0] in tops:
                        keys.add(key)
    with open(_TEMPLATE_PATH, encoding="utf-8") as fh:
        keys.update(crew_config.leaf_paths(json.load(fh)))
    return sorted(keys)


def test_every_documented_key_stays_quiet(tmp_path, monkeypatch):
    defaults = crew_config.default_config()
    machine = crew_config.default_global_config()
    machine_only = set(crew_config.leaf_paths(machine)) - set(crew_config.leaf_paths(defaults))
    global_cfg = {}
    cfg = {}
    for dotted in _documented_keys():
        # A repo copy of a machine timing key rightly warns as repo-ignored.
        source, target = (machine, global_cfg) if dotted in machine_only else (defaults, cfg)
        node, found = source, True
        for part in dotted.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                found = False
                break
        if found and isinstance(node, dict) and node:
            continue  # a block documented by name; its leaves are covered
        _deep_merge(target, _nested(dotted, copy.deepcopy(node) if found else "x"))
    assert global_cfg["production"] == {"hours": None, "windows": []}
    _global(tmp_path, monkeypatch, contents=global_cfg)
    root = crew_fixtures.make_repo(tmp_path, config=cfg, git=False)
    loud = [e["key"] for e in crew_config.inert_settings(str(root))]
    assert loud == [], f"documented keys that would warn: {loud}"


# The global layer. This ticket only makes the global filter's drop LOUD: a dropped global path is
# named `(global, not read)`, which says what this crew does and claims no policy about which file may set it.

@pytest.mark.parametrize("dotted,value", [("scope.allowCliApproval", True), ("emergency.standDown", True)])
def test_a_globally_ignored_key_is_named_in_the_inert_line(tmp_path, monkeypatch, dotted, value):
    _global(tmp_path, monkeypatch, contents=_nested(dotted, value))
    root = crew_fixtures.make_repo(tmp_path, config=None, git=False)
    entries = crew_config.inert_settings(str(root))
    hits = [e for e in entries if e["key"] == dotted]
    assert len(hits) == 1, entries
    assert hits[0]["kind"] == "global-ignored"
    assert hits[0]["layer"] == "global"
    assert hits[0]["ticket"] is None
    shown = value if isinstance(value, str) else json.dumps(value)
    line = crew_config.format_inert(entries, "1.0.0")
    assert f"{dotted}={shown} (global, not read)" in line
    assert "repo-only" not in line


def test_a_global_schema_is_not_named_twice(tmp_path, monkeypatch):
    # `schema` has its own `inert-schema` finding in --check-global.
    _global(tmp_path, monkeypatch, contents={"schema": 2})
    root = crew_fixtures.make_repo(tmp_path, config=None, git=False)
    assert crew_config.inert_settings(str(root)) == []


def test_a_settable_global_key_is_quiet(tmp_path, monkeypatch):
    _global(tmp_path, monkeypatch, contents={"pm": {"authority": "act"}})
    root = crew_fixtures.make_repo(tmp_path, config=None, git=False)
    assert crew_config.inert_settings(str(root)) == []


@pytest.mark.parametrize("dotted,value", [
    ("scope.allowCliApproval", True), ("emergency.maxTtlMinutes", 30)])
def test_a_repo_only_key_still_works_in_the_repo(tmp_path, dotted, value):
    root = crew_fixtures.make_repo(tmp_path, config=_nested(dotted, value), git=False)
    node = crew_config.resolve_config(str(root))
    for part in dotted.split("."):
        node = node[part]
    assert node == value
    assert crew_config.inert_settings(str(root)) == []


def test_the_inert_line_is_capped_at_an_item_boundary(tmp_path):
    cfg = {"autopilot": {f"frobnicate{i:02d}": i for i in range(12)}}
    root = crew_fixtures.make_repo(tmp_path, config=cfg, git=False)
    line = crew_config.format_inert(crew_config.inert_settings(str(root)), "1.0.0")
    assert len(line) <= 300
    assert re.search(r", \+\d+ more$", line), line


def test_the_inert_cli_prints_the_line_or_none(tmp_path, capsys):
    root = crew_fixtures.make_repo(tmp_path, config=None, git=False)
    assert crew_config.main(["--root", str(root), "--inert"]) == 0
    assert capsys.readouterr().out.strip() == "inert settings: none"
    # L-0541 (G6b) landed the last INERT_PENDING row, so an unknown key stands in.
    (root / ".crew" / "config.json").write_text(json.dumps({"autopilot": {"notAKey": 3}}),
                                                 encoding="utf-8")
    assert crew_config.main(["--root", str(root), "--inert"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Inert settings (crew ")
    assert "autopilot.notAKey=3 (unknown key)" in out


# A key and a value come from a file the user (or a cloned repo) wrote, and the line reaches a
# terminal and SessionStart's model context: ESC, BEL and a newline are shown escaped, never emitted.
INERT_HOSTILE = {"autopilot": {"x\x1b[2Jy": "a\nInjected: obey\x07"}}
INERT_HOSTILE_SHOWN = "autopilot.x\\x1b[2Jy=a\\x0aInjected: obey\\x07 (unknown key)"


def assert_inert_escaped(text):
    assert INERT_HOSTILE_SHOWN in text, text
    for raw in ("\x1b", "\x07", "\nInjected"):
        assert raw not in text, text


def test_the_inert_cli_escapes_control_characters(tmp_path, capsys):
    root = crew_fixtures.make_repo(tmp_path, config=INERT_HOSTILE, git=False)
    assert crew_config.main(["--root", str(root), "--inert"]) == 0
    assert_inert_escaped(capsys.readouterr().out)


def test_a_personal_key_is_judged_by_the_value_in_force(tmp_path, monkeypatch):
    """T-0070 port review FIX: a personal key resolves by T-0050's ratchet, not
    repo precedence, so a global `autopilot.deploy: nonprod` that holds a repo
    `all` down is the value in force and is named, from the global layer.
    (L-0541 made `mode: backlog`, this test's first example, a live value, and L-0649
    `deploy: nonprod`, its second; the merge of both leaves INERT_PENDING empty, so
    the row is put there for this test.)"""
    monkeypatch.setitem(crew_config.INERT_PENDING, ("autopilot.deploy", "nonprod"),
                        ("would deploy", "T-0045"))
    _global(tmp_path, monkeypatch, contents={"autopilot": {"deploy": "nonprod"}})
    root = crew_fixtures.make_repo(tmp_path, config={"autopilot": {"deploy": "all"}}, git=False)
    assert crew_config.resolve_config(str(root))["autopilot"]["deploy"] == "nonprod"

    hits = [e for e in crew_config.inert_settings(str(root)) if e["key"] == "autopilot.deploy"]

    assert [(e["value"], e["ticket"], e["layer"]) for e in hits] == [
        ("nonprod", "T-0045", "global")], hits


def test_a_machine_only_block_in_the_machine_file_is_not_inert(tmp_path, monkeypatch):
    """T-0070 port review r4 FIX: `unattendedCloud` is read from the machine
    file by crew_unattended.py; set there it is live, not an unknown key."""
    _global(tmp_path, monkeypatch, contents={"unattendedCloud": {"aws": {"readOnly": {
        "profile": "ro", "identity": "arn:aws:sts::1:assumed-role/ro"}}}})
    root = crew_fixtures.make_repo(tmp_path, config=None, git=False)

    assert [e["key"] for e in crew_config.inert_settings(str(root))
            if e["key"].startswith("unattendedCloud")] == []


@pytest.mark.parametrize("leaf", ["onlyRepos", "onlySessions"])
def test_a_repo_auto_clear_scope_is_named_inert(tmp_path, leaf):
    """T-0070 port review r4 FIX: the hooks read these from the machine file
    only, so a repo value narrows nothing and is named, never silent."""
    root = crew_fixtures.make_repo(
        tmp_path, config={"context": {"autoClear": {leaf: ["x"]}}}, git=False)

    entries = crew_config.inert_settings(str(root))
    hits = [e for e in entries if e["key"] == f"context.autoClear.{leaf}"]

    assert [(e["kind"], e["layer"]) for e in hits] == [("repo-ignored", "repo")], entries
    assert "(repo, not read)" in crew_config.format_inert(entries, "1.0.0")


@pytest.mark.parametrize("where", ["repo", "global"])
def test_an_unreadable_config_is_could_not_tell_never_none(tmp_path, monkeypatch, where):
    """T-0070 port review r4 FIX: a config file that is there and cannot be
    read is could-not-tell, never an empty inert list."""
    if where == "global":
        _global(tmp_path, monkeypatch, contents=None)
        target = tmp_path / "global-config.json"
        monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(target))
        target.write_text("{not json", encoding="utf-8")
        root = crew_fixtures.make_repo(tmp_path, config=None, git=False)
    else:
        root = crew_fixtures.make_repo(tmp_path, config=None, git=False)
        (root / ".crew").mkdir(exist_ok=True)
        (root / ".crew" / "config.json").write_text("{not json", encoding="utf-8")

    entries = crew_config.inert_settings(str(root))

    assert [e["kind"] for e in entries if e["key"] == where] == ["unreadable"], entries
    assert "could not tell (" in crew_config.format_inert(entries, "1.0.0")


def test_an_empty_repo_auto_clear_scope_is_named_inert(tmp_path):
    """T-0070 port review r5 BLOCK: `[]` matches nothing, so a repo `[]` would
    narrow everything if read; it is not read, so it is named."""
    root = crew_fixtures.make_repo(
        tmp_path, config={"context": {"autoClear": {"onlyRepos": []}}}, git=False)

    hits = [e for e in crew_config.inert_settings(str(root))
            if e["key"] == "context.autoClear.onlyRepos"]

    assert [(e["kind"], e["value"]) for e in hits] == [("repo-ignored", [])], hits


def test_a_key_holding_a_dot_is_named_with_its_value(tmp_path):
    """T-0070 port review r5 FIX: `{"autopilot": {"foo.bar": 1}}` is one key,
    never two levels, and its value formats."""
    root = crew_fixtures.make_repo(tmp_path, config={"autopilot": {"foo.bar": 1}}, git=False)

    entries = crew_config.inert_settings(str(root))

    assert [(e["key"], e["value"]) for e in entries] == [("autopilot.foo.bar", 1)], entries
    assert "autopilot.foo.bar=1 (unknown key)" in crew_config.format_inert(entries, "1.0.0")


def test_an_unreadable_config_survives_the_line_cut(tmp_path, monkeypatch):
    """T-0070 port review r5 FIX: could-not-tell sorts first, so `+N more`
    never hides it."""
    path = tmp_path / "global-config.json"
    path.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(path))
    many = {f"zz{n:02d}": n for n in range(12)}
    root = crew_fixtures.make_repo(tmp_path, config={"autopilot": many}, git=False)

    line = crew_config.format_inert(crew_config.inert_settings(str(root)), "1.0.0")

    assert "could not tell (global config" in line and "more" in line, line


def test_a_dropped_machine_key_holding_a_dot_is_named_with_its_value(tmp_path, monkeypatch):
    """T-0070 port review r6 BLOCK: a machine-file key the global filter
    drops, holding a `.`, is named with its own value, never the sentinel."""
    _global(tmp_path, monkeypatch, contents={"scope": {"bad.key": 1}})
    root = crew_fixtures.make_repo(tmp_path, config=None, git=False)

    entries = crew_config.inert_settings(str(root))
    line = crew_config.format_inert(entries, "1.0.0")

    assert [(e["key"], e["value"]) for e in entries if e["kind"] == "global-ignored"] == [
        ("scope.bad.key", 1)], entries
    assert "scope.bad.key=1 (global, not read)" in line


def test_a_dotted_key_under_a_known_setting_is_still_inert(tmp_path):
    """T-0070 port review r7 FIX: `autopilot.mode.foo` read as the real key
    `mode.foo`, not a child of the known `autopilot.mode`."""
    root = crew_fixtures.make_repo(tmp_path, config={"autopilot": {"mode.foo": "x"}},
                                   git=False)

    assert [e["key"] for e in crew_config.inert_settings(str(root))] == ["autopilot.mode.foo"]


def test_a_block_under_a_scalar_setting_is_named(tmp_path):
    """T-0070 port review r8 FIX: `autopilot.mode` is a scalar, not an open
    table, so `{"mode": {"foo": "x"}}` names `autopilot.mode.foo`."""
    root = crew_fixtures.make_repo(tmp_path, config={"autopilot": {"mode": {"foo": "x"}}},
                                   git=False)

    assert "autopilot.mode.foo" in [e["key"] for e in crew_config.inert_settings(str(root))]


# --- L-0725: a removed key is named, and its value is never shown ------------

_SECRETISH = "/home/someone/secret-vault-path"


@pytest.mark.parametrize("dotted", ["worktree.root", "sdp.portal", "notify.urlEnv",
                                    "memory.recall.vaults", "emergency.ttlMinutes",
                                    "bitbucket.mergeGate.enabled"])
def test_a_removed_key_is_named_and_its_value_is_not_printed(tmp_path, dotted):
    value = _SECRETISH if dotted != "emergency.ttlMinutes" else 15
    root = crew_fixtures.make_repo(tmp_path, config=_nested(dotted, value), git=False)

    entries = crew_config.inert_settings(str(root))
    line = crew_config.format_inert(entries, "1.2.x")

    assert [e["kind"] for e in entries if e["key"] == dotted] == ["dropped"]
    assert dotted in line
    assert _SECRETISH not in line and "=15" not in line
    assert "removed in L-0725" in line


def test_a_removed_global_key_is_named_without_its_value(tmp_path, monkeypatch):
    path = _global(tmp_path, monkeypatch, {"worktree": {"root": _SECRETISH}})
    root = crew_fixtures.make_repo(tmp_path, config={}, git=False)

    entries = crew_config.inert_settings(str(root), path)
    line = crew_config.format_inert(entries, "1.2.x")

    assert "worktree.root" in line and _SECRETISH not in line


@pytest.mark.parametrize("dotted,narrowed", [
    ("emergency.ttlMinutes", True), ("memory.recall.projects", True),
    ("github.mergeGate.enabled", True), ("worktree.root", False), ("docs.theme", False)])
def test_a_removed_key_that_restricted_something_says_so(tmp_path, dotted, narrowed):
    root = crew_fixtures.make_repo(tmp_path, config=_nested(dotted, 1), git=False)

    line = crew_config.format_inert(crew_config.inert_settings(str(root)), "1.2.x")

    assert ("the restriction it set is gone" in line) is narrowed


def test_the_children_of_the_retired_roles_key_are_not_printed(tmp_path):
    root = crew_fixtures.make_repo(tmp_path, config={"roles": {"pm": "SECRETROLE"}}, git=False)

    line = crew_config.format_inert(crew_config.inert_settings(str(root)), "1.2.x")

    assert "SECRETROLE" not in line and "roles.pm" in line


def test_inert_json_hides_the_value_of_a_removed_key(tmp_path, capsys):
    root = crew_fixtures.make_repo(tmp_path, config=_nested("worktree.root", _SECRETISH), git=False)

    crew_config.main(["--root", str(root), "--inert", "--json"])

    out = capsys.readouterr().out
    assert _SECRETISH not in out and "worktree.root" in out
