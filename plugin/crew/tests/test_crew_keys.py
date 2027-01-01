"""T-0048: `crew_keys.py`, the one table the settings reference is generated
from. Each check here is what keeps that table honest against the code:
one row per leaf, value tuples held by identity (never copied), code-branch
values run through the real reader, and no "coming" key already in the code.
"""
import importlib.util
import json
import os
import re

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import l0725_keyset
import crew_autocycle
import crew_autopilot
import crew_codex_dev
import crew_config
import crew_guards
import crew_keys
import crew_mode
import crew_platform
import crew_resume
import crew_route
import crew_state
import crew_ticket
import crew_tracker

PLUGIN = context._ROOT  # pylint: disable=protected-access


def _leaves():
    return set(crew_config.leaf_paths(crew_config.default_config())) | set(
        crew_config.leaf_paths(crew_config.default_global_config()))


# --- Step 1: one row per leaf, and no copied tuples ---------------------------

def test_every_leaf_has_a_row():
    assert _leaves() <= set(crew_keys.KEY_META)
    assert not [p for p in crew_keys.problems() if p.startswith("missing")]


def test_no_orphan_rows():
    assert set(crew_keys.KEY_META) <= _leaves()
    assert not [p for p in crew_keys.problems() if p.startswith("orphan")]


def test_problems_names_a_deleted_and_an_extra_row(monkeypatch):
    """The two checks above go red on the change they exist to catch."""
    meta = dict(crew_keys.KEY_META)
    del meta["pm.maxDispatches"]
    meta["pm.noSuchKey"] = meta["pm.authority"]
    monkeypatch.setattr(crew_keys, "KEY_META", meta)
    found = crew_keys.problems()
    assert "missing: pm.maxDispatches is a config leaf with no KEY_META row" in found
    assert "orphan: pm.noSuchKey has a KEY_META row and is not a config leaf" in found


def test_problems_guards_field_types(monkeypatch):
    """A non-string summary, type or since is a named problem, not an exception."""
    meta = dict(crew_keys.KEY_META)
    meta["pm.authority"] = dict(meta["pm.authority"], summary=5)
    meta["pm.maxDispatches"] = dict(meta["pm.maxDispatches"], type=["x"], since=123)
    monkeypatch.setattr(crew_keys, "KEY_META", meta)
    found = crew_keys.problems()
    assert "no summary: pm.authority" in found
    assert any(p.startswith("bad type text: pm.maxDispatches") for p in found)
    assert any(p.startswith("bad arrival version: pm.maxDispatches") for p in found)


def test_ratcheted_rows_do_not_restate_tiers():
    ratcheted = [k for k in crew_keys.KEY_META if crew_guards.ratchet_spec(k)]
    assert ratcheted, "no ratcheted key found: the test would pass vacuously"
    for key in ratcheted:
        assert crew_keys.KEY_META[key]["values"] is None, key
        assert crew_keys.KEY_META[key]["kind"] == "ratchet", key
        assert crew_keys.values_of(key) is crew_guards.RATCHETED_KEYS[key][0], key
    assert not [p for p in crew_keys.problems() if p.startswith("restated")]


def test_a_restated_tier_tuple_is_a_problem(monkeypatch):
    meta = dict(crew_keys.KEY_META)
    meta["install.policy"] = dict(meta["install.policy"],
                                  values=("manual", "ask", "auto"))
    monkeypatch.setattr(crew_keys, "KEY_META", meta)
    assert any(p.startswith("restated tiers: install.policy")
               for p in crew_keys.problems())


@pytest.mark.parametrize("key, obj", [
    ("dev.provider", crew_state.DEV_PROVIDERS),
    ("qa.order", crew_state.QA_PROVIDERS),
    ("pm.authority", crew_state.AUTHORITIES),
    ("mode", crew_mode.MODES),
    ("scope.mode", crew_ticket.MODES),
    ("tracker", crew_tracker.KINDS),
    ("autopilot.deploy", crew_autopilot.DEPLOY_VALUES),
    ("autopilot.approval", crew_autopilot.POLICIES),
    ("autopilot.questions", crew_autopilot.POLICIES),
    ("autopilot.ship", crew_autopilot.SHIP_POLICIES),
])
def test_tuple_backed_values_are_the_same_object(key, obj):
    assert crew_keys.values_of(key) is obj


def test_qa_provider_is_auto_then_qa_providers_own_items():
    values = crew_keys.values_of("qa.provider")
    assert values is crew_keys.values_of("qa.provider")
    assert values[0] == "auto"
    tail = values[1:]
    assert len(tail) == len(crew_state.QA_PROVIDERS)
    assert all(a is b for a, b in zip(tail, crew_state.QA_PROVIDERS))


def test_autoclear_methods_are_the_platform_table():
    row = crew_keys.KEY_META["context.autoClear.method"]
    table = crew_platform._AUTOCLEAR_METHODS  # pylint: disable=protected-access
    assert row["values_by_os"] is table
    union = []
    for methods in table.values():
        union += [m for m in methods if m not in union]
    assert crew_keys.values_of("context.autoClear.method") == tuple(union)


def test_values_agree_with_the_writers_enum_values():
    """`crew_config.enum_values` is what both config writers refuse against;
    the reference must print the same list for every key it covers."""
    covered = 0
    for key in crew_keys.KEY_META:
        allowed = crew_config.enum_values(key)
        if allowed is None:
            continue
        covered += 1
        if key in crew_guards.PERSONAL_KEYS:
            # T-0050: a personal key's writer lists its tiers strictest first
            # (rank order, `crew_guards.PERSONAL_KEYS`), while the reference
            # prints the reader's own tuple (`crew_autopilot.POLICIES`, ...).
            # Same values, so neither side refuses what the other accepts.
            assert sorted(crew_keys.values_of(key)) == sorted(allowed), key
            assert allowed == crew_guards.PERSONAL_KEYS[key][1], key
            continue
        assert tuple(crew_keys.values_of(key)) == allowed, key
    assert covered >= 10


# `branch` rows whose reader checks a shape rather than a closed value list.
_OPEN_BRANCH_ROWS = ("autopilot.maxPhases", "autopilot.maxAutoReplans", "tickets.baseBranch",
                     "git.forbiddenTrailers", "autopilot.sleep.schedule",
                     "autopilot.maxLanes",
                     "autopilot.maxTicketsPerRun", "autopilot.maxTokensPerSession")


def test_every_row_has_a_summary_and_a_values_kind():
    for key, row in crew_keys.KEY_META.items():
        assert row["summary"].strip(), key
        assert row["kind"] in crew_keys.KINDS, key
        if row["kind"] in ("tuple", "prose", "branch") and key not in _OPEN_BRANCH_ROWS:
            assert row["values"], key
        if row["kind"] in ("unvalidated", "prose", "type", "branch", "open-table"):
            assert row["source"], key
    assert not crew_keys.problems()


def test_dev_codex_model_summary_reports_missing_model():
    summary = crew_keys.KEY_META["dev.codex.model"]["summary"]
    assert "null passes no flag" not in summary
    assert "model-missing" in summary


def test_every_source_is_a_file_in_the_plugin():
    for key, row in crew_keys.KEY_META.items():
        if row["source"]:
            assert os.path.isfile(os.path.join(PLUGIN, row["source"])), (key, row["source"])


def test_machine_arms_keys_render_as_machine_arms():
    assert crew_config.REPO_VETO_ONLY
    for key in crew_config.REPO_VETO_ONLY:
        assert crew_keys.layer_of(key) == "machine-arms", key
    for name in crew_state.AUTOCLEAR_MACHINE_ONLY_KEYS:
        assert crew_keys.layer_of("context.autoClear." + name) == "machine-only"


def test_notify_env_name_keys_render_as_machine_only():
    """T-0051. `crew_notify.effective_config` honours `notify.tokenEnv` and
    `notify.tokenEnv` from the machine file alone; the layer is derived from the
    table it enforces with, never restated here."""
    import crew_notify  # pylint: disable=import-outside-toplevel
    assert set(crew_notify.GLOBAL_ONLY_KEYS) == {"tokenEnv"}
    for name in crew_notify.GLOBAL_ONLY_KEYS:
        assert crew_keys.layer_of("notify." + name) == "machine-only"
    assert crew_keys.layer_of("notify.chatId") == "both"


def test_relay_transport_contract():
    key = "relay.transport"
    assert crew_config.default_config()["relay"]["transport"] == "auto"
    assert crew_config.default_global_config()["relay"]["transport"] == "auto"
    assert crew_keys.layer_of(key) == "both"
    assert crew_keys.values_of(key) == crew_config.enum_values(key) == ("auto", "ai-connect", "internal")
    assert not crew_config.crew_humanonly.is_path(key)


@pytest.mark.parametrize("machine, repo, expected", [
    ("internal", {}, "internal"),
    ("internal", {"transport": "ai-connect"}, "ai-connect"),
    ("internal", {"transport": "auto"}, "auto"),
    ("internal", {"transport": "other"}, "auto"),
    (["bad"], {}, "auto"),
])
def test_relay_transport_resolution(tmp_path, monkeypatch, machine, repo, expected):
    path = _machine(tmp_path, {"relay": {"transport": machine}})
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", path)
    root = _repo(tmp_path, {"relay": repo})
    assert crew_config.resolve_config(root)["relay"]["transport"] == expected
    rows = crew_config.explain_config(root)
    assert next(r["value"] for r in rows if r["path"] == "relay.transport") == expected


@pytest.mark.parametrize("value, warns", [("invalid", True), ("internal", False)])
def test_relay_transport_check(tmp_path, capsys, value, warns):
    root = _repo(tmp_path, {"relay": {"transport": value}})
    assert crew_config.main(["--check", "--root", root, "--global-path", _machine(tmp_path, {})]) == 0
    assert ("relay.transport" in capsys.readouterr().out) == warns


def test_layer_follows_is_global_path():
    for key in crew_keys.KEY_META:
        layer = crew_keys.layer_of(key)
        assert (layer == "repo") == (not crew_config.is_global_path(key)), key
    assert crew_keys.layer_of("pm.authority") == "both, widening warned"
    assert crew_keys.layer_of("install.policy") == "both, ratchet"
    assert crew_keys.layer_of("qa.provider") == "both"
    # T-0050: the personal keys combine per key, the stricter layer winning.
    for key in crew_guards.PERSONAL_KEYS:
        assert crew_keys.layer_of(key) == "both, stricter wins", key


# --- Step 2: arrival versions, code branches, prose, COMING -------------------

def _version(text):
    return tuple(int(p) for p in text.split("."))


def test_since_is_a_version_no_newer_than_the_plugin():
    with open(os.path.join(PLUGIN, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
        plugin = _version(json.load(fh)["version"])
    for key, row in crew_keys.KEY_META.items():
        since = row["since"]
        assert since is not None, key
        if since == "<=0.11.0" or (since == crew_keys.AT_LANDING and key.startswith("load.")):
            continue
        assert re.fullmatch(r"\d+\.\d+\.\d+", since), (key, since)
        assert _version(since) <= plugin, (key, since)


def _repo(tmp_path, cfg):
    (tmp_path / ".crew").mkdir(exist_ok=True)
    (tmp_path / ".crew" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    return str(tmp_path)


@pytest.mark.parametrize("value", ["off", "plan", "Plan"])
def test_autopilot_mode_values_agree_with_the_reader(tmp_path, value):
    declared = crew_keys.values_of("autopilot.mode")
    got = crew_autopilot.settings(_repo(tmp_path, {"autopilot": {"mode": value}}))
    assert got["armed"] == (value == "plan")
    assert (value in declared) == (not any("autopilot.mode" in w for w in got["warnings"]))


@pytest.mark.parametrize("key", ["approval", "questions"])
@pytest.mark.parametrize("value", [None, "human", "self", "risk", "Self"])
def test_sleep_override_values_agree_with_the_reader(tmp_path, key, value):
    """T-0053: every declared value is read without a warning; one that is
    not declared warns. The tail of the tuple is POLICIES' own items."""
    declared = crew_keys.values_of(f"autopilot.sleep.{key}")
    got = crew_autopilot.settings(_repo(tmp_path, {"autopilot": {"sleep": {key: value}}}))
    assert declared[1:] == crew_autopilot.POLICIES
    assert all(a is b for a, b in zip(declared[1:], crew_autopilot.POLICIES))
    assert (value in declared) == (
        not any(f"autopilot.sleep.{key}" in w for w in got["warnings"]))


@pytest.mark.parametrize("value, kept", [(1, True), (12, True), (0, False), ("12", False)])
def test_autopilot_max_phases_agrees_with_the_reader(tmp_path, value, kept):
    got = crew_autopilot.settings(_repo(tmp_path, {"autopilot": {"maxPhases": value}}))
    assert got["maxPhases"] == (value if kept else 12)
    assert kept == (not any("maxPhases" in w for w in got["warnings"]))
    assert crew_keys.KEY_META["autopilot.maxPhases"]["type"] == "positive integer"


@pytest.mark.parametrize("value", ["pr", "merge", "Merge", "squash", True])
def test_autopilot_ship_values_agree_with_the_reader(tmp_path, value):
    declared = crew_keys.values_of("autopilot.ship")
    got = crew_autopilot.settings(_repo(tmp_path, {"autopilot": {"ship": value}}))
    assert got["ship"] == (value if value in declared else "pr")
    assert (value in declared) == (not any("autopilot.ship" in w for w in got["warnings"]))


@pytest.mark.parametrize("value, kept", [
    (None, True), ("main", True), ("release/2.x", True),
    ("", False), ("   ", False), (7, False), (True, False), (["main"], False),
])
def test_tickets_base_branch_is_checked_not_coerced(tmp_path, value, kept):
    # scope_base.read_base_branch refuses a non-string or blank value, and the
    # scope base becomes "could not tell": nothing is coerced, so the row is
    # kind `branch` ("checked in"), never `type` ("coerced in").
    import scope_base
    got, problem = scope_base.read_base_branch(
        _repo(tmp_path, {"tickets": {"baseBranch": value}}))
    assert (problem is None) == kept, (value, problem)
    if not kept:
        assert got is None
    row = crew_keys.KEY_META["tickets.baseBranch"]
    assert row["kind"] == "branch"
    assert row["type"] == "branch name or null"
    assert row["source"] == "hooks/scripts/scope_base.py"


@pytest.mark.parametrize("value, kept", [
    ([], True), (["Co-Authored-By"], True), (["Signed-off-by", "X-1"], True),
    ("Co-Authored-By", False), (["Co-Authored-By:"], False), ([7], False),
    (None, False), ({"a": 1}, False),
])
def test_git_forbidden_trailers_is_checked_not_coerced(tmp_path, value, kept):
    # crew_trailers.forbidden refuses anything but a list of tokens and the
    # list becomes unknown, never `[]`: nothing is coerced, so the row is kind
    # `branch` ("checked in"), never `type` ("coerced in").
    import crew_trailers
    root = _repo(tmp_path, {"git": {"forbiddenTrailers": value}})
    got, unknown = crew_trailers.forbidden(root, global_path=str(tmp_path / "none.json"))
    assert (unknown is None) == kept, (value, unknown)
    if kept:
        assert got == tuple(value)
    else:
        assert got == ()
    row = crew_keys.KEY_META["git.forbiddenTrailers"]
    assert row["kind"] == "branch"
    assert row["source"] == "hooks/scripts/crew_trailers.py"
    assert crew_keys.layer_of("git.forbiddenTrailers") == "both"


def _machine(tmp_path, cfg):
    path = tmp_path / "machine.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("repo, machine, armed", [
    (True, None, False),     # a repo `true` alone arms nothing
    (None, True, True),      # the machine arms it
    (False, True, False),    # a repo `false` vetoes
    ("true", "true", False),  # an undeclared value (a string) never arms
])
def test_machine_armed_values_agree_with_the_readers(tmp_path, monkeypatch, repo, machine, armed):
    for key in ("resume.auto", "context.autoClear.enabled", "context.autoClear.wrapUp", "dev.codex.fastMode"):
        declared = crew_keys.values_of(key)
        assert crew_keys.layer_of(key) == "machine-arms"
        block, leaf = key.rsplit(".", 1)

        def nest(value, block=block, leaf=leaf):
            out = {leaf: value}
            for part in reversed(block.split(".")):
                out = {part: out}
            return out
        root = _repo(tmp_path, nest(repo) if repo is not None else {})
        gpath = _machine(tmp_path, nest(machine) if machine is not None else {})
        if key == "dev.codex.fastMode":
            monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", gpath)
            if isinstance(machine, str):
                with pytest.raises(ValueError, match="fastMode"):
                    crew_codex_dev.fast_mode(root)
                continue
            got, _ = crew_codex_dev.fast_mode(root)
        elif key == "resume.auto":
            got = crew_resume.settings(root, global_path=gpath)["armed"]
        else:
            got = crew_autocycle.settings(root, global_path=gpath)[leaf]
        assert got is armed, (key, repo, machine)
        if armed:
            assert machine in declared


@pytest.mark.parametrize("value", [True, False, "true", 1])
def test_route_enabled_values_agree_with_the_reader(tmp_path, value):
    got = crew_route.settings(_repo(tmp_path, {"route": {"enabled": value}}))
    declared = crew_keys.values_of("route.enabled")
    assert got["enabled"] is (value is True)
    assert any(value is d for d in declared) == (value in (True, False) and
                                                 isinstance(value, bool))


@pytest.mark.parametrize("value", [True, False, "true", 1])
def test_allow_cli_approval_values_agree_with_the_reader(tmp_path, value):
    root = _repo(tmp_path, {"scope": {"allowCliApproval": value}})
    assert crew_ticket.cli_approval_allowed(root) is (value is True)


def test_prose_values_appear_in_their_source():
    rows = [(k, r) for k, r in crew_keys.KEY_META.items() if r["kind"] == "prose"]
    assert rows
    for key, row in rows:
        with open(os.path.join(PLUGIN, row["source"]), encoding="utf-8") as fh:
            text = fh.read()
        for value in row["values"]:
            assert f"`{value}`" in text, (key, value, row["source"])


def test_no_coming_key_is_in_code():
    landed = crew_keys.coming_in_code()
    assert not landed, "; ".join(
        f"{key} ({ticket}) is in the code now: move this row to KEY_META and set since"
        for key, ticket in landed)


def test_coming_in_code_names_a_landed_key(monkeypatch):
    coming = crew_keys.COMING + (dict(crew_keys.COMING[0], key="pm.maxDispatches",
                                      ticket="T-9999"),)
    monkeypatch.setattr(crew_keys, "COMING", coming)
    assert ("pm.maxDispatches", "T-9999") in crew_keys.coming_in_code()


def test_coming_rows_name_a_ticket():
    assert crew_keys.COMING
    for row in crew_keys.COMING:
        assert re.fullmatch(r"T-\d{4}", row["ticket"]), row
        assert row["summary"] and row["default"] and row["layer"], row


def test_coming_changes_name_an_existing_key():
    for row in crew_keys.COMING:
        assert row["change"] == "new key" or row["change"].startswith("changes "), row
        if row["change"] != "new key":
            assert row["key"] in crew_keys.KEY_META, row


# --- L-0725: families, the new guard rows, the committed key set ----------------

def test_every_row_has_a_family():
    for key, row in crew_keys.KEY_META.items():
        assert row["family"] in crew_keys.FAMILIES, key


def test_families_tuple_is_the_declared_ten():
    assert crew_keys.FAMILIES == ("core", "providers", "guards", "cloud", "trackers",
                                  "autopilot", "context", "notify", "memory",
                                  "platform")


def test_guards_profile_row_references_the_tuple():
    row = crew_keys.KEY_META["guards.profile"]

    assert row["values"] is crew_guards.GUARD_PROFILES
    assert crew_keys.values_of("guards.profile") is crew_guards.GUARD_PROFILES


def test_guards_overrides_row_is_an_open_table():
    assert crew_keys.KEY_META["guards.overrides"]["kind"] == "open-table"


def test_no_legacy_guard_row_remains():
    legacy = [k for k in crew_keys.KEY_META
              if k.startswith("guards.") and k.split(".", 1)[1] in crew_guards.ALL_GUARD_NAMES]

    assert legacy == []


def test_verify_trust_is_machine_only_and_off_by_default():
    assert "verifyTrust.autoOwners" in crew_keys.KEY_META
    assert crew_keys.layer_of("verifyTrust.autoOwners") == "machine-only"
    assert crew_config.default_global_config()["verifyTrust"] == {"autoOwners": []}


def test_key_set_is_the_l0725_set_plus_machine_timing_and_trust():
    repo = set(crew_config.leaf_paths(crew_config.default_config()))
    machine = set(crew_config.leaf_paths(crew_config.default_global_config()))

    additions = {"production.hours", "production.windows", "verifyTrust.autoOwners"}
    caps = {f"load.caps.{tier}.{kind}" for tier in ("idle", "busy", "overloaded")
            for kind in ("agents", "lanes", "suites", "landers", "watchers")}
    additions |= caps | {"load.mode", "load.busyCpuPct", "load.overloadedCpuPct",
                         "load.busyFreeMemPct", "load.overloadedFreeMemPct"}
    assert repo | machine == l0725_keyset.L0725_KEYS | additions
    assert repo == l0725_keyset.L0725_REPO_KEYS | caps
    assert machine == l0725_keyset.L0725_MACHINE_KEYS | additions
    assert (len(l0725_keyset.L0725_KEYS), len(repo | machine), len(repo), len(machine)) == (
        106, 129, 117, 90)


def test_no_dropped_key_is_a_leaf():
    leaves = _leaves()

    assert not leaves & l0725_keyset.L0725_DROPPED


# --- L-0725: a dropped key has no reader ------------------------------------------

_SCAN_ROOTS = (("hooks", "scripts"), ("skills",))
_SCAN_SUFFIXES = (".py", ".sh", ".ps1")
# Files that legitimately NAME a dropped key: the registry, and the module that
# tells a person the key is dropped.
_NAMES_DROPPED_KEYS = {"crew_dropped.py"}

# Reviewed hits that are not readers. (path relative to plugin/crew, stripped
# line) -> why. Empty is the goal; each entry is a sentence, not a shrug.
_ROLE_PINS = ('a qa/dev role-pin table (kept) or the 0.20 legacy file read by status and migrate, '
              'not the retired top-level key')
_NOT_A_READER = {
    ('hooks/scripts/crew_policy.py',
     'tier = _pick(req.get("tier"), TIERS)'):
        "a field of the policy table's request dict (dev, qa or prod), not the retired config key",
    ('hooks/scripts/crew_actions.py',
     'tier = action.get("tier", _MISSING)'):
        "a field of a planned action in the Actions block (dev, qa or prod), not the retired config key",
    ('hooks/scripts/crew_codex_dev.py',
     'roles = crew_state.dict_or_empty(dev.get("roles"))'):
        _ROLE_PINS,
    ('hooks/scripts/crew_config.py',
     'table = block.get("roles")'):
        _ROLE_PINS,
    ('hooks/scripts/crew_config.py',
     'pinned = crew_state.dict_or_empty(block.get("roles"))'):
        _ROLE_PINS,
    ('hooks/scripts/crew_coord.py',
     'value = coord.get("ttlMinutes", DEFAULT_TTL_MINUTES) if isinstance(coord, dict) else DEFAULT_TTL_MINUTES'):
        "the incident's own state field and the coordination claim's key; the config value is the constant",
    ('hooks/scripts/crew_incident.py',
     '"ttlMinutes": ttl,'):
        "the incident's own state field and the coordination claim's key; the config value is the constant",
    ('hooks/scripts/crew_incident.py',
     'ttl = _int_or(ttl_minutes, emergency["ttlMinutes"])'):
        "the incident's own state field and the coordination claim's key; the config value is the constant",
    ('hooks/scripts/crew_incident.py',
     'state["ttlMinutes"] = ttl'):
        "the incident's own state field and the coordination claim's key; the config value is the constant",
    ('hooks/scripts/crew_migrate.py',
     'roles = legacy.get("roles")'):
        _ROLE_PINS,
    ('hooks/scripts/crew_notify.py',
     '_say("notify.provider teams has no webhook to post to since L-0725 (notify.urlEnv is "'):
        'records that the key was removed (message or docstring)',
    ('hooks/scripts/crew_notify_hold.py',
     'L-0725: nothing holds a ping any more. `autopilot.sleep.notifyHold` is gone'):
        'records that the key was removed (message or docstring)',
    ('hooks/scripts/crew_state.py',
     'STALE_HANDOFF_DEFAULTS = {"maxAgeHours": 72, "maxCommitsBehind": 3}'):
        "the constant's own definition",
    ('hooks/scripts/crew_state.py',
     'STALE_HANDOFF_MAX_AGE_HOURS = STALE_HANDOFF_DEFAULTS["maxAgeHours"]'):
        "the constant's own definition",
    ('hooks/scripts/crew_state.py',
     'STALE_HANDOFF_MAX_COMMITS_BEHIND = STALE_HANDOFF_DEFAULTS["maxCommitsBehind"]'):
        "the constant's own definition",
    ('hooks/scripts/crew_state.py',
     'OBSIDIAN_COLUMNS = {"backlog": "Backlog", "ready": "Ready", "inProgress": "In Progress",'):
        "the constant's own definition",
    ('hooks/scripts/crew_state.py',
     'pin = dict_or_empty(dict_or_empty(block.get("roles")).get(role))'):
        _ROLE_PINS,
    ('hooks/scripts/crew_state.py',
     'L-0725: this was `worktree.root`; it is fixed at `WORKTREE_ROOT` (None),'):
        'records that the key was removed (message or docstring)',
    ('hooks/scripts/crew_status.py',
     'roles = legacy.get("roles", [])'):
        _ROLE_PINS,
    ('hooks/scripts/crew_tracker.py',
     'done = board["columns"]["done"]'):
        "the tracker's own board dictionary built from the constant",
    ('hooks/scripts/crew_tracker.py',
     '"in-progress": "inProgress",'):
        "the tracker's own board dictionary built from the constant",
    ('hooks/scripts/crew_wave.py',
     'crew_state.dict_or_empty(cfg.get("dev")).get("roles")).get(role))'):
        _ROLE_PINS,
}


def _scan_files():
    out = []
    for parts in _SCAN_ROOTS:
        base = os.path.join(PLUGIN, *parts)
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in ("_test", "__pycache__", "node_modules")]
            if os.path.basename(dirpath) == "tests":
                continue
            for name in filenames:
                if name.endswith(_SCAN_SUFFIXES) and name not in _NAMES_DROPPED_KEYS:
                    out.append(os.path.join(dirpath, name))
    return sorted(out)


def _triples():
    """(key, leaf, block) for each dropped key; block is the key's parent
    segment, or None for a top-level key."""
    out = []
    for key in sorted(l0725_keyset.L0725_DROPPED):
        parts = key.split(".")
        out.append((key, parts[-1], parts[-2] if len(parts) > 1 else None))
    return out


def _kept_leaves():
    return {k.split(".")[-1] for k in l0725_keyset.L0725_KEYS}


def _hits():
    """Every line that reads a dropped key, by the three searches: the dotted
    name; the block accessor (`"block"` ... `get("leaf")` / `["leaf"]` on one
    line); and the quoted leaf when it is a camelCase name no KEPT key shares (a
    plain word like `mode`, `command` or `done` is everywhere, so only the first
    two searches can tell a reader from a coincidence for it)."""
    kept = _kept_leaves()
    found = []
    for path in _scan_files():
        rel = os.path.relpath(path, PLUGIN).replace(os.sep, "/")
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().split("\n")
        for key, leaf, block in _triples():
            dotted = re.compile(
                r"(?<![\w.])" + re.escape(key) + r"(?![\w])" if block else
                r"""(?:get\(\s*|\[\s*)["']""" + re.escape(key) + r"""["']""")
            access = re.compile(
                r"""["']""" + re.escape(block) + r"""["'][^\n]{0,60}?(?:get\(\s*|\[\s*)["']"""
                + re.escape(leaf) + r"""["']""") if block else None
            quoted = re.compile(r"""["']""" + re.escape(leaf) + r"""["']""") \
                if leaf not in kept and re.search(r"[a-z][A-Z]", leaf) else None
            for number, line in enumerate(lines, 1):
                text = line.strip()
                if text.startswith(("#", "//")):
                    continue
                for search, pattern in (("dotted", dotted), ("block", access), ("leaf", quoted)):
                    if pattern is not None and pattern.search(line):
                        if (rel, text) not in _NOT_A_READER:
                            found.append(f"{rel}:{number}: [{key}] ({search}) {text[:100]}")
                        break
    return found


def test_no_dropped_key_is_read():
    hits = _hits()

    assert hits == [], "a dropped key still has a reader:\n" + "\n".join(hits[:60])


def test_every_not_a_reader_entry_still_matches_a_line():
    live = set()
    for path in _scan_files():
        rel = os.path.relpath(path, PLUGIN).replace(os.sep, "/")
        with open(path, encoding="utf-8", errors="replace") as handle:
            live.update((rel, line.strip()) for line in handle.read().split("\n"))

    assert set(_NOT_A_READER) <= live


def test_dropped_registry_equals_the_committed_list():
    import crew_dropped  # pylint: disable=import-outside-toplevel
    assert set(crew_dropped.DROPPED) == set(l0725_keyset.L0725_DROPPED)
    assert len(crew_dropped.DROPPED) == 60


def test_every_dropped_constant_exists_and_holds_the_old_default():
    import crew_dropped  # pylint: disable=import-outside-toplevel
    for key, (default, where) in crew_dropped.DROPPED.items():
        if where.startswith("retired"):
            continue
        module, name = where.split(".")
        value = getattr(crew_state, name)
        if key.startswith("obsidian.columns."):
            value = value[key.rsplit(".", 1)[1]]
        if key == "shellRoute.mode":
            default = crew_dropped.GLOBAL_DEFAULTS[key]
        assert module == "crew_state", key
        assert tuple(value) == tuple(default) if isinstance(default, list) else value == default, key


_CITATION = re.compile(r"CONFIG\.md[^§\n]{0,3}§ ?[0-9]+")
# Recorded history and the harness files the follow-up tooling PR owns.
_CITATION_EXEMPT_PREFIXES = (
    ".work/", "CHANGELOG.md", "docs/tickets/", "plugin/crew/tests/golden/", "cloud-handoff-notes.md",
    "pending-tickets.md", "docs/review/", "docs/handoff/", "plugin/crew/tests/sabotage",
    "plugin/crew/commands/review.md", "plugin/crew/agents/reviewer.md", "graphify-out/",
)


def test_no_section_citations():
    import subprocess  # pylint: disable=import-outside-toplevel
    repo = os.path.dirname(os.path.dirname(PLUGIN))
    listed = subprocess.run(["git", "grep", "-lE", r"CONFIG\.md[^§]{0,3}§ ?[0-9]+"], cwd=repo,
                            capture_output=True, text=True, check=False)
    if listed.returncode not in (0, 1):
        pytest.skip("git grep unavailable here")
    offenders = [p for p in listed.stdout.split() if not p.startswith(_CITATION_EXEMPT_PREFIXES)]

    assert offenders == [], "CONFIG.md section citations remain in:\n" + "\n".join(offenders)


# --- R-C1: a row is complete (summary, allowed values, layer, arrival version) --

def _with_row(monkeypatch, key, **changes):
    meta = dict(crew_keys.KEY_META)
    meta[key] = dict(meta[key], **changes)
    monkeypatch.setattr(crew_keys, "KEY_META", meta)
    return crew_keys.problems()


def _load_config_reference():
    path = os.path.join(os.path.dirname(os.path.dirname(PLUGIN)), "docs", "guides",
                        "crew", "src", "config_reference.py")
    spec = importlib.util.spec_from_file_location("config_reference_r_c1", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_committed_table_is_complete():  # A1
    assert crew_keys.problems() == []


def test_blank_summary_is_a_problem(monkeypatch):  # B1
    assert "no summary: pm.authority" in _with_row(monkeypatch, "pm.authority", summary="   ")


def test_missing_arrival_version_is_a_problem(monkeypatch):  # B2
    assert "no arrival version: qa.order" in _with_row(monkeypatch, "qa.order", since=None)


def test_malformed_arrival_version_is_a_problem(monkeypatch):  # B3
    assert "bad arrival version: qa.order ('1.3')" in _with_row(monkeypatch, "qa.order", since="1.3")


def test_the_first_version_marker_is_an_arrival_version(monkeypatch):  # A2
    found = _with_row(monkeypatch, "qa.order", since=crew_keys.FIRST)
    assert not [p for p in found if "arrival version" in p]


def test_a_row_with_neither_values_nor_type_is_a_problem(monkeypatch):  # B4
    key = "unattendedCloud.aws.readOnly.region"
    assert crew_keys.KEY_META[key]["values"] is None
    assert f"no allowed values: {key}" in _with_row(monkeypatch, key, type=None)


def test_a_tuple_row_with_no_values_is_a_problem(monkeypatch):  # B5
    key = next(k for k, r in crew_keys.KEY_META.items()
               if r["kind"] == "tuple" and not crew_guards.ratchet_spec(k))
    assert f"no allowed values: {key}" in _with_row(monkeypatch, key, values=(), type=None)


def test_a_list_row_with_a_type_but_no_values_is_a_problem(monkeypatch):  # B8
    key = "qa.order"
    assert crew_keys.KEY_META[key]["type"] == "list of"
    assert f"no allowed values: {key}" in _with_row(monkeypatch, key, values=())


def test_an_open_table_row_with_values_but_no_type_is_a_problem(monkeypatch):  # B9
    key = "unattendedCloud.aws.nonProd"
    assert crew_keys.KEY_META[key]["kind"] == "open-table"
    assert f"no allowed values: {key}" in _with_row(
        monkeypatch, key, values=("a",), type=None)


def test_a_blank_layer_definition_stops_the_generator(monkeypatch):  # B10
    module = _load_config_reference()
    module.Model()
    monkeypatch.setattr(module, "LAYER_TERMS", (("repo", "   "),) + module.LAYER_TERMS[1:])
    with pytest.raises(RuntimeError, match="repo"):
        module.Model()


def test_a_none_layer_definition_stops_the_generator(monkeypatch):  # B10b
    module = _load_config_reference()
    monkeypatch.setattr(module, "LAYER_TERMS", (("repo", None),) + module.LAYER_TERMS[1:])
    with pytest.raises(RuntimeError, match="repo"):
        module.Model()


def test_values_alone_or_type_alone_is_allowed():  # A3, A4
    assert crew_keys.KEY_META["dev.provider"]["type"] is None
    assert crew_keys.KEY_META["qa.fallback"]["values"] is None
    assert not [p for p in crew_keys.problems() if "allowed values" in p]


def test_a_layer_outside_layers_is_a_problem(monkeypatch):  # B6
    key = "pm.authority"
    real = crew_keys.layer_of
    monkeypatch.setattr(crew_keys, "layer_of", lambda k: "nowhere" if k == key else real(k))
    assert f"no layer class: {key} ('nowhere')" in crew_keys.problems()


def test_layers_is_exactly_what_layer_of_returns():  # A5
    observed = {crew_keys.layer_of(k) for k in crew_keys.KEY_META}
    assert observed == set(crew_keys.LAYERS)


def test_a_layer_with_no_definition_stops_the_generator(monkeypatch):  # B7
    module = _load_config_reference()
    module.Model()
    monkeypatch.setattr(crew_keys, "LAYERS", crew_keys.LAYERS + ("protected",))
    with pytest.raises(RuntimeError, match="protected"):
        module.Model()


def test_the_nonprod_table_describes_its_shape():  # A6
    assert (crew_keys.KEY_META["unattendedCloud.aws.nonProd"]["type"] or "").strip()


# --- R-C2: the copy-safe blanks (BLANK_EXCLUDED and the rules R1/R2) ----------

def _with_exclusions(monkeypatch, layer, **changes):
    table = {name: dict(rows) for name, rows in crew_keys.BLANK_EXCLUDED.items()}
    for key, reason in changes.items():
        key = key.replace("__", ".")
        if reason is None:
            table[layer].pop(key, None)
        else:
            table[layer][key] = reason
    monkeypatch.setattr(crew_keys, "BLANK_EXCLUDED", table)
    return crew_keys.problems()


def test_the_committed_exclusions_have_no_problem():
    assert crew_keys.blank_problems() == []


def test_a_two_layer_key_back_in_the_repo_blank_breaks_r1(monkeypatch):
    found = _with_exclusions(monkeypatch, "repo", dev__provider=None)
    assert [p for p in found if p.startswith("blank R1: dev.provider ")], found


def test_a_personal_key_back_in_the_machine_blank_breaks_r2(monkeypatch):
    found = _with_exclusions(monkeypatch, "machine", autopilot__mode=None)
    assert [p for p in found if p.startswith("blank R2: autopilot.mode ")], found


def test_a_blank_exclusion_reason_is_a_problem(monkeypatch):
    found = _with_exclusions(monkeypatch, "repo", autopilot__mode="  ")
    assert "no exclusion reason: repo autopilot.mode" in found


def test_an_exclusion_outside_the_registry_is_a_problem(monkeypatch):
    found = _with_exclusions(monkeypatch, "machine", zz__nokey="a reason")
    assert "bad exclusion: machine zz.nokey is not a registry key" in found


def test_an_exclusion_outside_its_layer_is_a_problem(monkeypatch):
    # `scope.mode` is repo-only: the machine file never sets it.
    found = _with_exclusions(monkeypatch, "machine", scope__mode="a reason")
    assert [p for p in found
            if p.startswith("bad exclusion: machine scope.mode is not a machine-layer key")]


def test_a_repo_layer_key_needs_no_exclusion():
    # A repo-only key and a null-default two-layer key pass R1 as they are.
    assert crew_keys.blank_rule_problem("repo", "scope.mode") is None
    assert crew_keys.blank_rule_problem("repo", "qa.codex.reasoningEffort") is None
    assert crew_keys.blank_rule_problem("repo", "qa.codex.model") is not None


def test_a_blank_that_drops_a_layer_key_breaks_the_partition(monkeypatch):
    real = crew_keys.blank_config

    def short(layer):
        out = real(layer)
        if layer == "repo":
            out.pop("verifyGate")
        return out
    monkeypatch.setattr(crew_keys, "blank_config", short)
    found = crew_keys.problems()
    assert [p for p in found if p.startswith("blank partition: repo") and "verifyGate" in p]


def test_an_exclusion_problem_stops_the_generator(monkeypatch):
    module = _load_config_reference()
    _with_exclusions(monkeypatch, "repo", dev__provider=None)
    with pytest.raises(RuntimeError, match="blank R1: dev.provider"):
        module.Model()
