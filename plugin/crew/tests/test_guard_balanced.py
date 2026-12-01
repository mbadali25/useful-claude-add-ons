"""R-35: the `balanced` guard profile and the `tiered` guard value.

Acceptance (docs/plans/crew-revamp-2026-11-18.md, R-35): dev/QA deploys are
allowed and logged; unknown is never unattended. Spec: the approved R-35 spec,
revision 3 (CLDDEV-48). Row names follow its section 4: A must-allow, B
must-block, then the guard_decision, note, menu, ratchet, comparator, inert,
migration and parity rows, and the in-file sabotage table at the end.

Every fixture is a temp directory: the machine file and the repo file are two
explicit arguments with no default (None writes no file), and
`crew_config.GLOBAL_CONFIG_PATH` is pointed at the temp machine file. Nothing
here reads or writes real config. Rows go through `cloud_guard.evaluate`, so
the flag, the root, `scan`, `dispatch_gate` and the verdict are all on the road.

The sabotage rows re-execute one mutated source file into its own module for
the length of one check (the `test_crew_policy.py` in-file pattern; the shared
`tests/sabotage*.py` files are review harness and are not edited here).
"""
import contextlib
import copy
import hashlib
import io
import itertools
import json
import os
import re
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import cloud_guard
import crew_backup
import crew_config
import crew_config_menu
import crew_dispatch
import crew_guard_notes
import crew_guards
import crew_policy
import crew_protected
import crew_state
import crew_upgrade

SCRIPTS = os.path.dirname(os.path.abspath(crew_guards.__file__))
PLUGIN = os.path.dirname(os.path.dirname(SCRIPTS))

BAL = {"profile": "balanced"}
RUN = "gh workflow run deploy.yml"
API = ("gh api -X POST repos/o/r/actions/workflows/deploy.yml/dispatches "
       "-f ref=main")
STAGING = "gh workflow run deploy.yml -f environment=staging"
PLAN = "p.tfplan"
TF_APPLY = f"TF_WORKSPACE=dev terraform apply {PLAN}"
INPUT_MAP = {"workflows": {"deploy.yml": "input:environment"}}


def _layer(guards=None, tiers=None, environments=None, **extra):
    out = {}
    if guards is not None:
        out["guards"] = guards
    if tiers is not None:
        out["tiers"] = tiers
    if environments is not None:
        out["environments"] = environments
    out.update(extra)
    return out


def _dev(target="workflow:deploy.yml", tier="dev"):
    return {target: {"tier": tier}}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("TF_WORKSPACE", "TF_VAR_environment", "TF_DATA_DIR", "CI"):
        monkeypatch.delenv(name, raising=False)


def _world(base, monkeypatch, machine, repo):
    """`root` for one case. `machine` and `repo` are each a dict (written as
    JSON), a str (written raw) or None (no file) -- always both given."""
    root = base / "repo"
    (root / ".crew").mkdir(parents=True, exist_ok=True)
    gpath = base / "machine.json"
    for path, data in ((gpath, machine), (root / ".crew" / "config.json", repo)):
        if data is None:
            continue
        path.write_text(data if isinstance(data, str) else json.dumps(data),
                        encoding="utf-8")
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(gpath))
    monkeypatch.setattr(crew_state, "GLOBAL_CONFIG_PATH", str(gpath))
    return str(root)


def _eval(monkeypatch, root, command, attended, tool="Bash"):
    monkeypatch.setenv("CREW_UNATTENDED", "0" if attended else "1")
    return cloud_guard.evaluate(root, tool, command, data={"cwd": root})


def _rows(out, rule="deployWorkflow"):
    return [r for r in out["rows"] if r[0] == rule]


def _case(base, monkeypatch, machine, repo, command, tool="Bash"):
    """`(root, attended, unattended)` evaluations of `command`."""
    root = _world(base, monkeypatch, machine, repo)
    return (root, _eval(monkeypatch, root, command, True, tool),
            _eval(monkeypatch, root, command, False, tool))


def _allowed(base, monkeypatch, machine, repo, command, policy, tool="Bash"):
    _root, att, alone = _case(base, monkeypatch, machine, repo, command, tool)
    for out in (att, alone):
        assert out["decision"] == "allow", out
        rows = _rows(out)
        assert len(rows) == 1 and rows[0][2] == "allow", out["rows"]
        assert rows[0][1] == policy + ";account:unchecked", rows
    return att, alone


def _blocked(base, monkeypatch, machine, repo, command, policy=None, tool="Bash",
             rule="deployWorkflow"):
    """Denied unattended, never allowed attended; `policy` (exact, or a
    prefix ending in `*`) is the guard.log policy column of the row."""
    _root, att, alone = _case(base, monkeypatch, machine, repo, command, tool)
    assert alone["decision"] == "deny", alone
    assert att["decision"] in ("ask", "deny"), att
    for out in (att, alone):
        rows = _rows(out, rule)
        assert rows, out
        assert all(r[2] != "allow" for r in rows), rows
        if policy is not None:
            got = [r[1] for r in rows]
            if policy.endswith("*"):
                assert any(p.startswith(policy[:-1]) for p in got), got
            else:
                assert policy in got, got
    return att, alone


# --- A: must-allow ---------------------------------------------------------------------

@pytest.mark.parametrize("tier", ["dev", "qa"])
@pytest.mark.parametrize("command", [RUN, API], ids=["run", "api"])
def test_a1_machine_dev_qa_no_environments_block(tmp_path, monkeypatch, tier, command):
    _allowed(tmp_path, monkeypatch, _layer(BAL, _dev(tier=tier)), _layer(BAL), command,
             f"tier:{tier}:workflow:deploy.yml")


@pytest.mark.parametrize("environments", [{"workflows": {}}, {"nonProd": ["x"]}],
                         ids=["empty-workflows", "no-workflows-key"])
def test_a2_empty_or_missing_workflows(tmp_path, monkeypatch, environments):
    _allowed(tmp_path, monkeypatch, _layer(BAL, _dev()),
             _layer(BAL, environments=environments), RUN, "tier:dev:workflow:deploy.yml")


def test_a3_input_value_selects_the_at_entry(tmp_path, monkeypatch):
    _allowed(tmp_path, monkeypatch, _layer(BAL, _dev("workflow:deploy.yml@staging")),
             _layer(BAL, environments=INPUT_MAP), STAGING,
             "tier:dev:workflow:deploy.yml@staging")


def _marker_from(out):
    match = re.search(r"create (\S+) and re-run", out["reason"])
    assert match, out["reason"]
    return match.group(1)


@pytest.mark.parametrize("tiers", [_dev(), _dev(tier="prod"), {}],
                         ids=["dev", "prod", "unlisted"])
def test_a4_a_live_marker_allows_whatever_the_tier(tmp_path, monkeypatch, tiers):
    command = "gh workflow run other.yml" if tiers.get("workflow:deploy.yml") \
        == {"tier": "dev"} else RUN
    root = _world(tmp_path, monkeypatch, _layer(BAL, tiers), _layer(BAL))
    denied = _eval(monkeypatch, root, command, False)
    assert denied["decision"] == "deny", denied
    with open(_marker_from(denied), "w", encoding="utf-8"):
        pass
    for attended in (True, False):
        out = _eval(monkeypatch, root, command, attended)
        assert out["decision"] == "allow", out


def test_a5_override_tiered_in_both_layers(tmp_path, monkeypatch):
    over = {"profile": "off", "overrides": {"deployWorkflow": "tiered"}}
    _allowed(tmp_path, monkeypatch, _layer(over, _dev()), _layer(over), RUN,
             "tier:dev:workflow:deploy.yml")


# --- B: must-block ---------------------------------------------------------------------

def test_b1_empty_workflows_unlisted_target(tmp_path, monkeypatch):
    _blocked(tmp_path, monkeypatch, _layer(BAL, _dev("workflow:other.yml")),
             _layer(BAL, environments={"workflows": {}}), RUN,
             "tier:unknown:workflow:deploy.yml:unlisted")


def test_b2_absent_environments_unlisted_target(tmp_path, monkeypatch):
    _blocked(tmp_path, monkeypatch, _layer(BAL, {}), _layer(BAL), RUN,
             "tier:unknown:workflow:deploy.yml:unlisted")


def test_b3_repo_lists_another_workflow_only(tmp_path, monkeypatch):
    _blocked(tmp_path, monkeypatch, _layer(BAL, {}),
             _layer(BAL, environments={"workflows": {"other.yml": "staging"}}), RUN,
             "tier:unknown:workflow:deploy.yml:unlisted")


_B4 = {
    "machine-prod": (_layer(BAL, _dev(tier="prod")), _layer(BAL),
                     "tier:prod:workflow:deploy.yml"),
    "narrowed-by-repo": (_layer(BAL, _dev()), _layer(BAL, _dev(tier="prod")),
                         "tier:prod:workflow:deploy.yml"),
    "case-mismatch": (_layer(BAL, _dev("workflow:Deploy.yml")), _layer(BAL),
                      "tier:unknown:workflow:deploy.yml:unlisted"),
    "case-twins": ('{"guards": {"profile": "balanced"}, "tiers": {'
                   '"workflow:deploy.yml": {"tier": "dev"}, '
                   '"workflow:DEPLOY.yml": {"tier": "dev"}}}', _layer(BAL),
                   "tier:unknown:workflow:deploy.yml:conflicting"),
    "machine-unreadable": ('{"guards": {"profile": "balanced"}, "tiers": ', _layer(BAL),
                           None),
    "repo-unreadable": (_layer(BAL, _dev()), '{"guards": {"profile": "balanced"', None),
    # The tier read fails while the guard profile still reads `balanced` in
    # both layers: the row is judged on the tiered path and names the reason.
    "machine-tiers-null": ({"guards": BAL, "tiers": None}, _layer(BAL),
                           "tier:unknown:workflow:deploy.yml:machine-unreadable"),
    "repo-tiers-not-object": (_layer(BAL, _dev()), {"guards": BAL, "tiers": ["x"]},
                              "tier:unknown:workflow:deploy.yml:repo-unreadable"),
    "repo-only-dev": (_layer(BAL, {}), _layer(BAL, _dev()),
                      "tier:unknown:workflow:deploy.yml:unlisted"),
}


@pytest.mark.parametrize("name", sorted(_B4))
def test_b4_tier_map_cases(tmp_path, monkeypatch, name):
    machine, repo, policy = _B4[name]
    _blocked(tmp_path, monkeypatch, machine, repo, RUN, policy)


def test_b5_repo_cannot_widen_through_nonprod(tmp_path, monkeypatch):
    env = {"nonProd": ["*"], "prodUnattended": True,
           "workflows": {"deploy.yml": "staging"}}
    _blocked(tmp_path, monkeypatch,
             _layer(BAL, {}, environments={"prodUnattended": True}),
             _layer(BAL, environments=env), RUN,
             "tier:unknown:workflow:deploy.yml:unlisted")


def test_b6_at_entry_with_no_repo_mapping(tmp_path, monkeypatch):
    _blocked(tmp_path, monkeypatch, _layer(BAL, _dev("workflow:deploy.yml@staging")),
             _layer(BAL), STAGING, "tier:unknown:workflow:deploy.yml:unlisted")


def test_b7_a_fixed_repo_name_never_selects_an_at_entry(tmp_path, monkeypatch):
    _blocked(tmp_path, monkeypatch, _layer(BAL, _dev("workflow:deploy.yml@staging")),
             _layer(BAL, environments={"workflows": {"deploy.yml": "staging"}}), RUN,
             "tier:unknown:workflow:deploy.yml:unlisted")


def test_b8_bare_is_not_used_once_the_line_shows_a_value(tmp_path, monkeypatch):
    _blocked(tmp_path, monkeypatch, _layer(BAL, _dev()),
             _layer(BAL, environments=INPUT_MAP), "gh workflow run deploy.yml -f environment=prod",
             "tier:unknown:workflow:deploy.yml@prod:unlisted")


def test_b9_at_entry_listed_prod(tmp_path, monkeypatch):
    tiers = {**_dev(), **_dev("workflow:deploy.yml@prod", "prod")}
    _blocked(tmp_path, monkeypatch, _layer(BAL, tiers),
             _layer(BAL, environments=INPUT_MAP), "gh workflow run deploy.yml -f environment=prod",
             "tier:prod:workflow:deploy.yml@prod")


@pytest.mark.parametrize("command", [
    RUN, "gh workflow run deploy.yml -f environment=staging -f environment=prod"],
    ids=["missing", "twice"])
def test_b10_input_missing_or_conflicting(tmp_path, monkeypatch, command):
    tiers = {**_dev(), **_dev("workflow:deploy.yml@staging")}
    _blocked(tmp_path, monkeypatch, _layer(BAL, tiers),
             _layer(BAL, environments=INPUT_MAP), command,
             "tier:unknown:workflow:deploy.yml:unreadable")


@pytest.mark.parametrize("command,policy", [
    ("gh workflow run", "tier:unknown:workflow:-:no-target"),
    ("gh workflow run deploy.yml other.yml", "tier:unknown:workflow:deploy.yml:no-target"),
    ('gh workflow run "$WF"', "could-not-tell"),
    ("gh workflow run deploy.yml && gh workflow run other.yml", "*"),
], ids=["no-workflow", "second-workflow", "non-literal", "two-dispatches"])
def test_b11_unreadable_shapes(tmp_path, monkeypatch, command, policy):
    if policy != "*":
        _blocked(tmp_path, monkeypatch, _layer(BAL, _dev()), _layer(BAL), command, policy)
    else:
        # The line's verdict is the strictest of its dispatches: the dev one
        # is allowed on its own row, the unlisted one refuses the line.
        _root, att, alone = _case(tmp_path, monkeypatch, _layer(BAL, _dev()), _layer(BAL),
                                  command)
        assert (att["decision"], alone["decision"]) == ("ask", "deny"), (att, alone)
        rows = _rows(alone)
        assert ("deployWorkflow", "tier:dev:workflow:deploy.yml;account:unchecked", "allow",
                RUN) in rows, rows
        assert any(r[1] == "tier:unknown:workflow:other.yml:unlisted" for r in rows), rows


def test_b12_a_raising_lookup_is_unknown(tmp_path, monkeypatch):
    import crew_tiers  # pylint: disable=import-outside-toplevel

    def boom(*_a, **_k):
        raise RuntimeError("lookup broke")
    monkeypatch.setattr(crew_tiers, "resolve", boom)
    _blocked(tmp_path, monkeypatch, _layer(BAL, _dev()), _layer(BAL), RUN,
             "tier:unknown:workflow:deploy.yml:lookup-failed (RuntimeError)")


def test_b12_a_raising_flag_read_still_judges(tmp_path, monkeypatch):
    real = crew_config.resolve_guard
    calls = []

    def flaky(root, name, path=None):
        if name == "deployWorkflow" and not calls:
            calls.append(name)
            raise OSError("flag read broke")
        return real(root, name, path)
    root = _world(tmp_path, monkeypatch, _layer(BAL, {}), _layer(BAL))
    monkeypatch.setattr(crew_config, "resolve_guard", flaky)
    out = _eval(monkeypatch, root, RUN, False)
    assert calls and _rows(out), out
    assert out["decision"] == "deny", out


def _tf_world(base, monkeypatch, machine, repo, workspace="dev"):
    root = _world(base, monkeypatch, machine, repo)
    data = f"plan bytes for {base.name}".encode("utf-8")
    with open(os.path.join(root, PLAN), "wb") as handle:
        handle.write(data)
    folder = os.path.join(root, ".crew", "tfplan")
    os.makedirs(folder, exist_ok=True)
    body = {"plan": PLAN, "workspace": workspace, "environment": None,
            "deletes": [], "tool": "terraform", "created": 0}
    with open(os.path.join(folder, hashlib.sha256(data).hexdigest() + ".json"), "w",
              encoding="utf-8") as handle:
        handle.write(json.dumps(body))
    return root


_NONPROD_ALL = {"nonProd": ["*"], "prodUnattended": True}


def test_b13_named_terraform_dev_never_unattended(tmp_path, monkeypatch):
    """The named row: machine `workspace:dev: dev`, repo nonProd `*`,
    prodUnattended in both layers, a clean saved plan in workspace dev."""
    machine = _layer(BAL, _dev("workspace:dev"), environments={"prodUnattended": True})
    repo = _layer(BAL, environments=_NONPROD_ALL)
    root = _tf_world(tmp_path / "bal", monkeypatch, machine, repo)
    alone = _eval(monkeypatch, root, TF_APPLY, False)
    att = _eval(monkeypatch, root, TF_APPLY, True)
    assert (alone["decision"], att["decision"]) == ("deny", "ask"), (alone, att)
    for out in (alone, att):
        assert [r[1] for r in _rows(out, "terraformApply")] == [
            "tier:dev:workspace:dev:cost-unknown"], out["rows"]
    # The same fixture under `ask` in both layers reaches the nonProd allow, so
    # the row above is known to be on the branch it is about, not the destroy one.
    ask = {"profile": "off", "overrides": {"terraformApply": "ask"}}
    root = _tf_world(tmp_path / "ask", monkeypatch,
                     _layer(ask, _dev("workspace:dev"), environments={"prodUnattended": True}),
                     _layer(ask, environments=_NONPROD_ALL))
    out = _eval(monkeypatch, root, TF_APPLY, False)
    assert out["decision"] == "allow", out
    assert [r[1] for r in _rows(out, "terraformApply")] == ["env:nonProd:dev"], out["rows"]


@pytest.mark.parametrize("tiers,command,policy", [
    (_dev("workspace:dev", "qa"), TF_APPLY, "tier:qa:workspace:dev:cost-unknown"),
    (_dev("workspace:dev", "prod"), TF_APPLY, "tier:prod:workspace:dev"),
    ({}, TF_APPLY, "tier:unknown:workspace:dev:unlisted"),
    (_dev("workspace:dev"), "TF_WORKSPACE=dev terraform destroy -auto-approve", "destroy:ask"),
], ids=["qa", "prod", "unlisted", "destroy"])
def test_b13_terraform_never_unattended(tmp_path, monkeypatch, tiers, command, policy):
    root = _tf_world(tmp_path, monkeypatch, _layer(BAL, tiers),
                     _layer(BAL, environments=_NONPROD_ALL))
    for attended in (True, False):
        out = _eval(monkeypatch, root, command, attended)
        assert out["decision"] == ("ask" if attended else "deny"), out
        assert policy in [r[1] for r in _rows(out, "terraformApply")], out["rows"]


_ONE_LAYER_REPOS = {"no-file": None, "no-guards": {}, "standard": _layer({"profile": "standard"})}


@pytest.mark.parametrize("shape", sorted(_ONE_LAYER_REPOS))
def test_b14_balanced_in_the_machine_layer_only(tmp_path, monkeypatch, shape):
    machine = _layer(BAL, _dev())
    repo = _ONE_LAYER_REPOS[shape]
    mapped = dict(repo or {}, environments=INPUT_MAP)
    root = _world(tmp_path / "a", monkeypatch, machine, mapped)
    assert crew_config.resolve_guard(root, "deployWorkflow")["effective"] == "block"
    assert cloud_guard._deploy_tiered(root) is False  # pylint: disable=protected-access
    for attended in (True, False):
        out = _eval(monkeypatch, root, STAGING, attended)
        assert out["decision"] == "deny", out
        assert [r[1] for r in _rows(out)] == ["block"], out["rows"]
    _b14_unjudged(tmp_path, monkeypatch, machine, repo)


def _b14_unjudged(tmp_path, monkeypatch, machine, repo):
    root = _world(tmp_path / "b", monkeypatch, machine, repo)
    got = [_eval(monkeypatch, root, RUN, a) for a in (True, False)]
    off = {"profile": "off"}
    root = _world(tmp_path / "off", monkeypatch, _layer(off, _dev()), _layer(off))
    want = [_eval(monkeypatch, root, RUN, a) for a in (True, False)]
    assert got == want, (got, want)
    assert all(not _rows(out) and out["decision"] == "allow" for out in got), got


@pytest.mark.parametrize("machine", [_layer(None, _dev()), None], ids=["no-guards", "absent"])
def test_b15_balanced_in_the_repo_layer_only(tmp_path, monkeypatch, machine):
    root = _world(tmp_path, monkeypatch, machine, _layer(BAL))
    assert crew_config.resolve_guard(root, "deployWorkflow")["effective"] == "block"
    for attended in (True, False):
        out = _eval(monkeypatch, root, RUN, attended)
        assert not any(r[1].startswith("tier:") for r in out["rows"]), out["rows"]
        assert out["decision"] == "allow" and not _rows(out), out
    # The mapped control, as B14: a dispatch the repo maps is judged at the
    # effective `block`, attended and unattended, with no `tier:` row.
    root = _world(tmp_path / "mapped", monkeypatch, machine,
                  _layer(BAL, environments=INPUT_MAP))
    assert cloud_guard._deploy_tiered(root) is False  # pylint: disable=protected-access
    for attended in (True, False):
        out = _eval(monkeypatch, root, STAGING, attended)
        assert out["decision"] == "deny", out
        assert [r[1] for r in _rows(out)] == ["block"], out["rows"]


def _main_rows(monkeypatch, root, command=RUN):
    """Run the hook's own `main` unattended; the `.crew/guard.log` rows it
    wrote (an empty list when it wrote no log)."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command},
                          "cwd": root}).encode("utf-8")

    class _In:  # pylint: disable=too-few-public-methods
        buffer = __import__("io").BytesIO(payload)
    monkeypatch.setattr(sys, "stdin", _In)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", root)
    monkeypatch.setenv("CREW_UNATTENDED", "1")
    monkeypatch.delenv(cloud_guard.FLAVOUR_VAR, raising=False)
    assert cloud_guard.main() == 0
    log = os.path.join(root, crew_state.GUARD_LOG_PATH)
    if not os.path.isfile(log):
        return []
    with open(log, encoding="utf-8") as handle:
        return [line.rstrip("\n").split("\t") for line in handle]


_TIER_ROW = ["deployWorkflow", "tier:dev:workflow:deploy.yml;account:unchecked", "allow"]


def test_b20_the_allow_row_reaches_guard_log(tmp_path, monkeypatch):
    """The tiered allow is logged by the hook itself (`main`), not only
    returned by `evaluate`: one `.crew/guard.log` row with the tier label."""
    root = _world(tmp_path, monkeypatch, _layer(BAL, _dev()), _layer(BAL))
    rows = _main_rows(monkeypatch, root)
    assert [r[1:4] for r in rows if r[1] == "deployWorkflow"] == [_TIER_ROW], rows


def _a5_main(tmp_path, monkeypatch, cloud):
    over = {"profile": "off", "overrides": {"deployWorkflow": "tiered", **cloud}}
    root = _world(tmp_path, monkeypatch, _layer(over, _dev()), _layer(over))
    return _main_rows(monkeypatch, root)


def _a5_off_row(tmp_path, monkeypatch):
    assert _a5_main(tmp_path, monkeypatch, {}) == []


def test_a5_main_with_cloud_guard_off_writes_no_tiered_row(tmp_path, monkeypatch, capsys):
    """A5 goes through `evaluate`, which never reads `guards.cloudGuard`. The
    hook does: with it off (A5's own layers), `main` judges and logs nothing."""
    _a5_off_row(tmp_path, monkeypatch)
    assert capsys.readouterr().out == ""


def test_a5_main_with_cloud_guard_block_uses_the_override(tmp_path, monkeypatch):
    rows = _a5_main(tmp_path, monkeypatch, {"cloudGuard": "block"})
    assert [r[1:4] for r in rows] == [_TIER_ROW], rows


@pytest.mark.parametrize("envs", [{}, {"root": None}, {"root": ""}, {"root": 7}],
                         ids=["absent", "none", "empty", "int"])
def test_b16_no_root_is_unknown_and_reads_no_map(tmp_path, monkeypatch, envs):
    import crew_tiers  # pylint: disable=import-outside-toplevel
    _world(tmp_path, monkeypatch, _layer(BAL, _dev()), _layer(BAL))

    def forbidden(*_a, **_k):
        raise AssertionError("crew_tiers.resolve was called with no root")
    monkeypatch.setattr(crew_tiers, "resolve", forbidden)
    scope = {"state": "unknown", "workflow": "deploy.yml", "extra": [], "unlisted": True,
             "value": None, "key": None}
    out = {"policy": "tiered", "marker": str(tmp_path / "m"), "reason": ""}
    got = crew_dispatch.deploy_verdict("w", dict(scope, dispatches=[("unknown", "", scope)]),
                                       out, dict(envs), lambda _m: False)
    assert got[0] == "ask" and got[2] == "tier:unknown:workflow:deploy.yml:no-root", got


_SHAPE_KEYS = (("deploy.yml", "staging"), ("deploy.*", "input:environment"))


@pytest.mark.parametrize("order", ["fixed-first", "input-first"])
def test_b17_keys_with_different_target_shapes_are_unknown(tmp_path, monkeypatch, order):
    """A fixed-name key and an `input:` key both give `staging`, but name
    different tier targets (`workflow:deploy.yml` / `...@staging`); config
    order must not pick one. Both targets are dev, so either pick allows."""
    keys = _SHAPE_KEYS if order == "fixed-first" else _SHAPE_KEYS[::-1]
    tiers = {**_dev(), **_dev("workflow:deploy.yml@staging")}
    _blocked(tmp_path, monkeypatch, _layer(BAL, tiers),
             _layer(BAL, environments={"workflows": dict(keys)}), STAGING,
             "tier:unknown:workflow:deploy.yml:unreadable")


@pytest.mark.parametrize("order", ["fixed-first", "input-first"])
@pytest.mark.parametrize("tiered", [None, False], ids=["absent", "false"])
def test_b17_legacy_classification_ignores_target_shape(order, tiered):
    """Outside `tiered` (`ask`/`allow`, `/crew:ghdeploy`) the classifier
    judges the value alone, as before R-35: two keys that both give
    `staging` agree, whatever their shape."""
    keys = _SHAPE_KEYS if order == "fixed-first" else _SHAPE_KEYS[::-1]
    envs = {"workflows": dict(keys), "nonProd": ["staging"]}
    if tiered is not None:
        envs["tiered"] = tiered
    scope = crew_dispatch.dispatch_scopes(STAGING.split()[1:])[0]
    klass, value, _why, _key = crew_dispatch.dispatch_environment(scope, envs)
    assert (klass, value) == (crew_dispatch.ENV_NONPROD, "staging"), (klass, value, _why)


def test_b18_a_workflow_named_with_at_has_no_target(tmp_path, monkeypatch):
    """`deploy.yml@staging` as a workflow name would spell the target of
    `deploy.yml` given `staging`, so its entry must not authorize it."""
    _blocked(tmp_path, monkeypatch, _layer(BAL, _dev("workflow:deploy.yml@staging")),
             _layer(BAL), "gh workflow run deploy.yml@staging",
             "tier:unknown:workflow:deploy.yml@staging:no-target")


def test_b19_tiered_terraform_never_reads_the_repo_environment(tmp_path, monkeypatch):
    """D6: under `tiered` the repo's nonProd classification is not read at
    all, not merely ignored."""
    calls = []
    real = cloud_guard._tf_environment  # pylint: disable=protected-access

    def spy(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(cloud_guard, "_tf_environment", spy)
        machine = _layer(BAL, _dev("workspace:dev"), environments={"prodUnattended": True})
        root = _tf_world(tmp_path, monkeypatch, machine,
                         _layer(BAL, environments=_NONPROD_ALL))
        out = _eval(monkeypatch, root, TF_APPLY, True)
    assert out["decision"] == "ask", out
    assert [r[1] for r in _rows(out, "terraformApply")] == [
        "tier:dev:workspace:dev:cost-unknown"], out["rows"]
    assert not calls, calls


def test_b16_evaluate_hands_its_root_to_deploy_verdict(tmp_path, monkeypatch):
    root = _world(tmp_path, monkeypatch, _layer(BAL, _dev()), _layer(BAL))
    seen = []
    real = crew_dispatch.deploy_verdict

    def spy(what, scope, out, envs, live):
        seen.append(envs.get("root"))
        return real(what, scope, out, envs, live)
    monkeypatch.setattr(crew_dispatch, "deploy_verdict", spy)
    assert _eval(monkeypatch, root, RUN, False)["decision"] == "allow"
    assert seen == [root], seen


# --- unchanged behaviour ---------------------------------------------------------------

@pytest.mark.parametrize("policy", ["block", "ask", "allow"])
def test_unchanged_an_unlisted_dispatch_is_not_judged(tmp_path, monkeypatch, policy):
    over = {"profile": "off", "overrides": {"deployWorkflow": policy}}
    root = _world(tmp_path, monkeypatch, _layer(over, _dev()),
                  _layer(over, environments={"workflows": {}}))
    for attended in (True, False):
        out = _eval(monkeypatch, root, RUN, attended)
        assert out["decision"] == "allow" and not _rows(out), out


def test_unchanged_ghdeploy_still_refuses_an_unmapped_workflow(tmp_path, monkeypatch):
    import crew_ghdeploy  # pylint: disable=import-outside-toplevel
    root = _world(tmp_path, monkeypatch, _layer(BAL, _dev()),
                  _layer(BAL, environments={"workflows": {"other.yml": "staging"}}))
    envs = cloud_guard.environments_config(root)
    assert "tiered" not in envs and "root" not in envs
    scope = {"workflow": "deploy.yml", "extra": [], "inputs": []}
    assert crew_dispatch.dispatch_environment(scope, dict(envs, tiered=True)) is None
    assert crew_dispatch.dispatch_environment(
        scope, {"workflows": {}, "tiered": True}) is None
    with pytest.raises(crew_ghdeploy.Refused) as refused:
        crew_ghdeploy.classify(root, "staging", RUN)
    assert refused.value.reason == "unmapped-workflow", refused.value.args


# --- guard_decision (D11) --------------------------------------------------------------

_ASK_REASONS = (
    "guards.{n} is `ask`: the approval at {m} is outside the {w}-minute window",
    "guards.{n} is `ask`: an approval is good for {w} minutes, so it cannot "
    "become a standing grant nobody revisits",
    "approved for this command: {m}",
)


@pytest.mark.parametrize("name", crew_guards.TIERED_GUARD_NAMES)
def test_guard_decision_under_tiered(tmp_path, monkeypatch, name):
    tiered = {"profile": "off", "overrides": {name: "tiered"}}
    root = _world(tmp_path, monkeypatch, _layer(tiered), _layer(tiered))
    command = "the command"
    out = crew_config.guard_decision(root, name, command)
    assert (out["policy"], out["decision"]) == ("tiered", "ask"), out
    assert "`tiered`" in out["reason"], out
    # A terraform apply under `tiered` always asks, so its reason must not
    # promise that a dev/qa tier lets it through (Codex review 2, round 2).
    if name == "terraformApply":
        assert "always" in out["reason"] and "dev or qa" not in out["reason"], out
    else:
        assert "tier map" in out["reason"], out
    marker = out["marker"]
    assert marker
    with open(marker, "w", encoding="utf-8"):
        pass
    live = crew_config.guard_decision(root, name, command)
    assert (live["policy"], live["decision"]) == ("tiered", "allow"), live
    assert live["reason"] == f"approved for this command: {marker}"
    old = os.path.getmtime(marker) - crew_state.GUARD_APPROVAL_TTL - 60
    os.utime(marker, (old, old))
    stale = crew_config.guard_decision(root, name, command)
    assert stale["decision"] == "ask" and "`tiered`" in stale["reason"] \
        and "window" in stale["reason"], stale


def test_guard_decision_tiered_in_one_layer_or_another_guard_is_block(tmp_path, monkeypatch):
    tiered = {"profile": "off", "overrides": {"deployWorkflow": "tiered"}}
    root = _world(tmp_path / "a", monkeypatch, _layer(tiered), _layer({"profile": "off"}))
    out = crew_config.guard_decision(root, "deployWorkflow", "x")
    assert (out["policy"], out["decision"]) == ("block", "block"), out
    fp = {"profile": "off", "overrides": {"forcePush": "tiered"}}
    root = _world(tmp_path / "b", monkeypatch, _layer(fp), _layer(fp))
    out = crew_config.guard_decision(root, "forcePush", "x")
    assert (out["policy"], out["decision"]) == ("block", "block"), out


def test_guard_decision_ask_reasons_are_byte_identical(tmp_path, monkeypatch):
    ask = {"profile": "off", "overrides": {"forcePush": "ask"}}
    root = _world(tmp_path, monkeypatch, _layer(ask), _layer(ask))
    window = crew_state.GUARD_APPROVAL_TTL // 60
    out = crew_config.guard_decision(root, "forcePush", "x")
    marker = out["marker"]
    assert out["reason"] == _ASK_REASONS[1].format(n="forcePush", w=window)
    with open(marker, "w", encoding="utf-8"):
        pass
    assert crew_config.guard_decision(root, "forcePush", "x")["reason"] == \
        _ASK_REASONS[2].format(m=marker)
    old = os.path.getmtime(marker) - crew_state.GUARD_APPROVAL_TTL - 60
    os.utime(marker, (old, old))
    assert crew_config.guard_decision(root, "forcePush", "x")["reason"] == \
        _ASK_REASONS[0].format(n="forcePush", m=marker, w=window)


# --- widening notes (D12) and the menu rank (D13) --------------------------------------

@pytest.mark.parametrize("name", crew_state.GUARD_NAMES)
def test_every_note_table_is_total_over_its_tiers(name):
    notes = crew_guard_notes.guard_widening_notes(name, "x")
    assert set(notes) == set(crew_state.guard_tiers(name)[0])


def test_widening_notes_for_tiered():
    deploy = crew_config.widening_note("guards.deployWorkflow", "tiered")
    assert deploy == crew_config.widening_note("guards.overrides.deployWorkflow", "tiered")
    assert "machine tier map" in deploy and "nonProd" not in deploy, deploy
    tf = crew_config.widening_note("guards.terraformApply", "tiered")
    assert "never run unattended" in tf, tf
    assert crew_config.widening_note("guards.deployWorkflow", "allow") == (
        "crew will run a `gh workflow run` or `gh api .../dispatches` of a workflow "
        "listed in `environments.workflows` WITHOUT asking when its environment is "
        f"nonProd, and write a row to `{crew_state.GUARD_LOG_PATH}`. It still asks -- and refuses "
        "when nobody is attending -- for production unless "
        "environments.prodUnattended is true in both config layers, and for an "
        "environment crew cannot identify, whatever this key says.")
    assert crew_config.widening_note("guards.forcePush", "tiered") == \
        crew_config.widening_note("guards.forcePush", "block")


# Every move that widens `terraformApply` or `deployWorkflow`; any other move,
# and a value that does not change, does not. Absent and unreadable are `block`.
_WIDENING_MOVES = frozenset((
    ("block", "tiered"), ("block", "ask"), ("block", "allow"), ("ask", "allow"),
    ("tiered", "ask"), ("ask", "tiered"), ("tiered", "allow"), ("allow", "tiered")))
_VALUES = ("block", "tiered", "ask", "allow")
_RAW = _VALUES + (None, "off", 7)  # absent, then two unreadable values
_MENU = [(b, a, (b if b in _VALUES else "block", a if a in _VALUES else "block")
          in _WIDENING_MOVES) for b in _RAW for a in _RAW]


@pytest.mark.parametrize("name", crew_guards.TIERED_GUARD_NAMES)
@pytest.mark.parametrize("before,after,widens", _MENU)
def test_menu_ranks_tiered_between_block_and_ask(name, before, after, widens):
    """The writer and the menu give the owner's move table."""
    dotted = f"guards.{name}"
    assert crew_config_menu._widens(dotted, before, after) is widens  # pylint: disable=protected-access
    assert crew_config._widens(dotted, before, after) is widens  # pylint: disable=protected-access


def test_moves_of_a_three_value_guard_are_unchanged():
    for before, after, widens in (("ask", "tiered", False), ("tiered", "ask", True),
                                  ("ask", "allow", True), ("allow", "ask", False)):
        for widener in (crew_config_menu._widens, crew_config._widens):  # pylint: disable=protected-access
            assert widener("guards.forcePush", before, after) is widens, (before, after)


# --- ratchet ---------------------------------------------------------------------------

_RATCHET = {
    "standard+balanced": ({"profile": "standard"}, BAL, "block"),
    "balanced+balanced": (BAL, BAL, "tiered"),
    "balanced+absent": (BAL, None, "block"),
    "absent+balanced": (None, BAL, "block"),
    "balanced+override-ask": (BAL, {"overrides": {"deployWorkflow": "ask"}}, "block"),
    "override-ask+override-tiered": ({"overrides": {"deployWorkflow": "ask"}},
                                     {"overrides": {"deployWorkflow": "tiered"}}, "block"),
    "case-and-space": ({"profile": "Balanced "}, {"profile": "Balanced "}, "tiered"),
}


@pytest.mark.parametrize("name", sorted(_RATCHET))
def test_ratchet(tmp_path, monkeypatch, name):
    machine, repo, want = _RATCHET[name]
    root = _world(tmp_path, monkeypatch, None if machine is None else _layer(machine),
                  None if repo is None else _layer(repo))
    assert crew_config.resolve_guard(root, "deployWorkflow")["effective"] == want


# --- the owner's mix rules (2026-11-30): one table for two layers and for one file -------

# The test's own copy; a pair in neither order here is `block`.
_FINAL = {("tiered", "tiered"): "tiered", ("ask", "ask"): "ask", ("ask", "allow"): "ask",
          ("allow", "allow"): "allow"}


def _final(one, two):
    return _FINAL.get((one, two)) or _FINAL.get((two, one)) or "block"


def _over(value, name="deployWorkflow"):
    """One layer with `value` for `name` as an override; None sets nothing."""
    return {} if value is None else {"overrides": {name: value}}


def _same_file(base, old, name="deployWorkflow"):
    """One layer with an override and an old per-guard key for `name`."""
    return {"overrides": {name: base}, name: old}


@pytest.mark.parametrize("name", crew_guards.TIERED_GUARD_NAMES)
@pytest.mark.parametrize("machine", _RAW)
@pytest.mark.parametrize("repo", _RAW)
def test_final_value_of_two_layers(tmp_path, monkeypatch, name, machine, repo):
    root = _world(tmp_path, monkeypatch, _layer(_over(machine, name)), _layer(_over(repo, name)))
    row = crew_config.resolve_guard(root, name)
    assert row["effective"] == _final(machine, repo), row
    if {machine, repo} in ({"tiered", "ask"}, {"tiered", "allow"}):
        assert row["heldDownBy"] == "both", row


@pytest.mark.parametrize("name", crew_guards.TIERED_GUARD_NAMES)
@pytest.mark.parametrize("base", _VALUES + ("off", 7))
@pytest.mark.parametrize("old", _RAW)
def test_same_file_value_uses_the_same_table(name, base, old):
    got = crew_guards.layer_guard_value({"guards": _same_file(base, old, name)}, name)
    want = (base if base in _VALUES else "block") if old is None else _final(base, old)
    assert got == want
    alone = crew_guards.layer_guard_value({"guards": {name: old}}, name)
    assert alone == (old if old in _VALUES or old is None else "block")


_BAL_OLD_ASK = {"profile": "balanced", "deployWorkflow": "ask"}


@pytest.mark.parametrize("order", ["machine", "repo"])
@pytest.mark.parametrize("old", ["ask", "allow"])
def test_a_same_file_mix_is_not_lost_before_the_layers_meet(tmp_path, monkeypatch, order, old):
    """The owner's example: that layer was `tiered`, so a `balanced` other
    layer made the final value `tiered` and the old key was gone."""
    layers = [_layer(dict(_BAL_OLD_ASK, deployWorkflow=old)), _layer(BAL)]
    machine, repo = layers if order == "machine" else layers[::-1]
    root = _world(tmp_path, monkeypatch, machine, repo)
    row = crew_config.resolve_guard(root, "deployWorkflow")
    held = "global" if order == "machine" else "repo"
    assert (row["effective"], row["heldDownBy"], row[held]) == ("block", held, "block"), row
    assert row["conflicts"] == [held], row


def test_an_override_over_its_profile_is_not_a_mix(tmp_path, monkeypatch):
    layer = {"profile": "balanced", "overrides": {"deployWorkflow": "ask"}}
    root = _world(tmp_path, monkeypatch, _layer(layer), _layer(layer))
    assert crew_config.resolve_guard(root, "deployWorkflow")["effective"] == "ask"


@pytest.mark.parametrize("before", _RAW)
@pytest.mark.parametrize("after", _RAW)
def test_a_machine_edit_is_judged_by_its_layer_value(before, after):
    changes = crew_config._guard_derived_changes(  # pylint: disable=protected-access
        {"guards": _over(before)}, {"guards": _over(after)}, "machine", None)
    pair = tuple(v if v in _VALUES else "block" for v in (before, after))
    want = [pair[1]] if pair in _WIDENING_MOVES else []
    assert [c["widensTo"] for c in changes if c["widens"]] == want, changes


@pytest.mark.parametrize("machine", _RAW)
@pytest.mark.parametrize("before", _RAW)
@pytest.mark.parametrize("after", _RAW)
def test_a_repo_edit_is_judged_by_final_values(machine, before, after):
    changes = crew_config._guard_derived_changes(  # pylint: disable=protected-access
        {"guards": _over(before)}, {"guards": _over(after)}, "repo", {"guards": _over(machine)})
    move = (_final(machine, before), _final(machine, after))
    want = [move[1]] if move in _WIDENING_MOVES else []
    assert [c["widensTo"] for c in changes if c["widens"]] == want, changes
    single = crew_config.repo_widens("guards.deployWorkflow", before, after, machine)
    assert single["widens"] is (move in _WIDENING_MOVES), single


def test_removing_the_old_key_of_a_mix_is_a_widening():
    changes = crew_config._guard_derived_changes(  # pylint: disable=protected-access
        {"guards": _BAL_OLD_ASK}, {"guards": BAL}, "machine", None)
    assert [(c["path"], c["before"], c["after"]) for c in changes if c["widens"]] == [
        ("guards.deployWorkflow", "block", "tiered")], changes
    # `--set` and `--unset` refuse an old key. `--restore` and `--rebuild` can
    # still add, change or remove one: the tests below cover both.
    for layer in ("machine", "repo"):
        assert crew_config.unset_allowed("guards.deployWorkflow", layer), layer


# --- every config writer marks each widening by the value in force ------------------------

def _shapes(name):
    """`{label: (guards, value)}`: ways one file sets `name`, and what it gives."""
    both = {"profile": "balanced", "overrides": {name: "ask"}}
    return {
        "empty": ({}, "block"),
        "old-ask": ({name: "ask"}, "ask"),
        "old-tiered": ({name: "tiered"}, "tiered"),
        "override-ask": (_over("ask", name), "ask"),
        "override-allow": (_over("allow", name), "allow"),
        "override-tiered": (_over("tiered", name), "tiered"),
        "override-ask+old-ask": (_same_file("ask", "ask", name), "ask"),
        "override-ask+old-tiered": (_same_file("ask", "tiered", name), "block"),
        "balanced": (BAL, "tiered"),
        "balanced+old-null": (dict(BAL, **{name: None}), "tiered"),
        "balanced+old-ask": (dict(BAL, **{name: "ask"}), "block"),
        "balanced+old-block": (dict(BAL, **{name: "block"}), "block"),
        "balanced+override-ask": (both, "ask"),
        "balanced+overrides-null": (dict(BAL, overrides=None), "block"),
        "strict": ({"profile": "strict"}, "block"),
    }


def _said(call, *args):
    """`(result, what it printed)`; usable from a sabotage row, as capsys is not."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = call(*args)
    return result, out.getvalue()


def _bang_lines(text, name):
    """The `!` lines in `text` about guard `name`, whichever row they are on."""
    return [line for line in text.splitlines()
            if re.match(rf"  ! guards\.(overrides\.)?{name} widens to ", line)]


def _check_marks(text, name, want, where):
    """Exactly one `!` line, naming `want` and its note; none when it is None."""
    lines = _bang_lines(text, name)
    assert len(lines) == (want is not None), (where, want, text)
    if want is not None:
        note = crew_config.widening_note(f"guards.{name}", want)
        assert lines[0].endswith(f" widens to `{want}`: {note}"), (where, lines)


def _wanted(was, now, layer, machine):
    """The value a move must be marked with, or None: a machine edit by its
    layer values, a repo edit by the final values under `machine`."""
    move = (was, now) if layer == "machine" else (_final(machine, was), _final(machine, now))
    return move[1] if move in _WIDENING_MOVES else None


@pytest.mark.parametrize("layer", ["machine", "repo"])
@pytest.mark.parametrize("before,after", list(itertools.permutations(sorted(_shapes("x")), 2)))
def test_a_whole_file_change_is_marked_by_the_value_in_force(before, after, layer):
    """What `--restore` and `--rebuild` print. An old key's own row never
    decides: beside a profile or override its value is not the layer's."""
    for name in crew_guards.TIERED_GUARD_NAMES:
        (old, was), (new, now) = _shapes(name)[before], _shapes(name)[after]
        for machine in (None,) if layer == "machine" else (None,) + _VALUES:
            changes = crew_config._diff_changes(  # pylint: disable=protected-access
                {"guards": old}, {"guards": new}, layer, {"guards": _over(machine, name)})
            want = _wanted(was, now, layer, machine)
            where = (name, machine, changes)
            got = [c.get("widensTo", c["after"]) for c in changes if c["widens"] and c["path"] in (
                f"guards.{name}", f"guards.overrides.{name}")]
            assert got == ([] if want is None else [want]), where
            _check_marks(_said(crew_config.print_changes, changes)[1], name, want, where)


# The ten guards without `tiered`, written out (not read from crew_state):
# `(narrowest, middle, widest)`, what absence gives, and the values of
# `strict`, `standard` and `balanced`. Widest is last: a move up widens.
_PLAIN = {
    "forcePush": (("block", "ask", "allow"), "block", ("block", "block", "block")),
    "adminMerge": (("block", "ask", "allow"), "block", ("block", "ask", "ask")),
    "mergeGate": (("block", "ask", "allow"), "block", ("block", "block", "block")),
    "cloudDestructive": (("block", "ask", "allow"), "block", ("block", "block", "block")),
    "sqlDestructive": (("block", "ask", "allow"), "block", ("block", "block", "block")),
    "prodDatabase": (("none", "read", "full"), "none", ("none", "none", "none")),
    "prodServer": (("none", "read", "full"), "none", ("none", "none", "none")),
    "roleWrites": (("block", "report", "off"), "off", ("block", "report", "report")),
    "cloudGuard": (("block", "report", "off"), "off", ("block", "block", "block")),
    "envGuard": (("block", "report", "off"), "off", ("block", "off", "off")),
}


def _plain_shapes(name):
    """`{label: (guards, layer value)}` for a guard without `tiered`; None is
    absent. In one file the narrowest value named wins, and anything crew
    cannot read is the narrowest. `envGuard: null` is `block`."""
    (low, mid, high), _absent, (strict, standard, balanced) = _PLAIN[name]
    return {
        "empty": ({}, None),
        "old-narrow": ({name: low}, low),
        "old-middle": ({name: mid}, mid),
        "old-wide": ({name: high}, high),
        "old-null": ({name: None}, "block" if name == "envGuard" else None),
        "override-middle": (_over(mid, name), mid),
        "override-wide": (_over(high, name), high),
        "override-wide+old-narrow": (_same_file(high, low, name), low),
        "strict": ({"profile": "strict"}, strict),
        "standard": ({"profile": "standard"}, standard),
        "balanced": (BAL, balanced),
        "standard+old-wide": (dict({"profile": "standard"}, **{name: high}), standard),
        "balanced+overrides-null": (dict(BAL, overrides=None), low),
        "unreadable": ("x", low),
    }


def _plain_wanted(name, was, now, layer, machine):
    """As `_wanted`, for a guard without `tiered`: absent is its floor, and
    two layers give the narrower value."""
    tiers, absent, _profiles = _PLAIN[name]
    rank = tiers.index

    def final(value):
        mine = absent if value is None else value
        return mine if layer == "machine" else tiers[min(
            rank(mine), rank(absent if machine is None else machine))]
    move = (final(was), final(now))
    return move[1] if rank(move[1]) > rank(move[0]) else None


def test_the_plain_table_names_every_other_guard():
    assert sorted(list(_PLAIN) + list(crew_guards.TIERED_GUARD_NAMES)) == sorted(
        crew_state.ALL_GUARD_NAMES) and len(crew_state.ALL_GUARD_NAMES) == 12


@pytest.mark.parametrize("layer", ["machine", "repo"])
@pytest.mark.parametrize("before,after", list(itertools.permutations(
    sorted(_plain_shapes("forcePush")), 2)))
def test_a_whole_file_change_marks_every_other_guard_by_the_value_in_force(
        before, after, layer):
    """NIT-2 (review 2): the old-key strip covers all twelve guards, so the
    ten without `tiered` get the same check as the two above."""
    for name, (tiers, _absent, _profiles) in sorted(_PLAIN.items()):
        (old, was), (new, now) = _plain_shapes(name)[before], _plain_shapes(name)[after]
        for machine in (None,) if layer == "machine" else (None,) + tiers:
            changes = crew_config._diff_changes(  # pylint: disable=protected-access
                {"guards": old}, {"guards": new}, layer, {"guards": _over(machine, name)})
            want = _plain_wanted(name, was, now, layer, machine)
            where = (name, machine, changes)
            got = [c.get("widensTo", c["after"]) for c in changes if c["widens"] and c["path"] in (
                f"guards.{name}", f"guards.overrides.{name}")]
            assert got == ([] if want is None else [want]), where
            _check_marks(_said(crew_config.print_changes, changes)[1], name, want, where)


_HOLDERS = [({"profile": "strict"}, "held down by the machine-global layer at block - "),
            ({}, "at block (unset there, and unset is the floor) - "),
            (_over("tiered"), "does not mix")]


@pytest.mark.parametrize("repo", [_over("ask"), {"deployWorkflow": "ask"}], ids=["override", "old"])
@pytest.mark.parametrize("machine,said", _HOLDERS, ids=["profile", "unset", "mix"])
def test_a_whole_file_change_names_what_holds_it_down(machine, said, repo):
    changes = crew_config._diff_changes(  # pylint: disable=protected-access
        {}, {"guards": repo}, "repo", {"guards": machine})
    _none, text = _said(crew_config.print_changes, changes)
    held = [line for line in text.splitlines() if ": held" in line and "deployWorkflow" in line]
    assert len(held) == 1 and said in held[0], text
    assert ("unset there" in held[0]) is (machine == {}), held
    assert _bang_lines(text, "deployWorkflow") == [], text


def test_an_old_key_that_does_not_set_the_value_is_not_held_down():
    """The old `ask` makes this layer `block` (a mix), so a machine `block`
    holds nothing down, whatever the old key's own row says."""
    changes = crew_config._diff_changes(  # pylint: disable=protected-access
        {"guards": BAL}, {"guards": _BAL_OLD_ASK}, "repo", {"guards": _over("block")})
    _none, text = _said(crew_config.print_changes, changes)
    assert "guards.deployWorkflow: null -> \"ask\"" in text, text
    assert ": held" not in text and _bang_lines(text, "deployWorkflow") == [], text


# `(key, the machine's value, the repo's value before, after)`: the machine
# holds each repo edit down.
_HELD_SETTINGS = [("install.policy", "manual", "manual", "auto"),
                  ("change.requireForProduction", True, True, False)]


@pytest.mark.parametrize("machine_sets", [True, False], ids=["machine-sets", "machine-unset"])
@pytest.mark.parametrize("dotted,machine,before,after", _HELD_SETTINGS,
                         ids=[s[0] for s in _HELD_SETTINGS])
def test_a_whole_file_change_names_the_machine_value_of_any_setting(
        dotted, machine, before, after, machine_sets):
    """NIT-1 (review 2): a restore or rebuild held-down line for a setting
    that is not a guard says "unset there" only when the machine file does
    not set it."""
    section, key = dotted.split(".")
    held_cfg = {section: {key: machine}} if machine_sets else {}
    changes = crew_config._diff_changes(  # pylint: disable=protected-access
        {section: {key: before}}, {section: {key: after}}, "repo", held_cfg)
    _none, text = _said(crew_config.print_changes, changes)
    held = [line for line in text.splitlines() if f"{dotted}: held" in line]
    if not machine_sets:
        assert all("unset there" in line for line in held), text
        return
    assert len(held) == 1 and "held down by the machine-global layer" in held[0], text
    assert "unset there" not in held[0], held


def _cli_world(base, monkeypatch, layer, guards, machine):
    """`(root, the layer's path, common CLI arguments)`, with `guards` in that
    layer; for a repo row the machine layer's override is `machine`."""
    mine = _layer(guards)
    root = _world(base, monkeypatch, mine if layer == "machine" else _layer(machine),
                  {} if layer == "machine" else mine)
    gpath = crew_config.GLOBAL_CONFIG_PATH
    path = gpath if layer == "machine" else os.path.join(root, ".crew", "config.json")
    flag = "--global" if layer == "machine" else "--repo"
    return root, path, ["--root", root, "--global-path", gpath, flag]


def _guards_in(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle).get("guards", {})


# Both directions, then a move to `block` whose old key's row alone looks wider.
_FILE_MOVES = [("balanced+old-ask", "balanced"), ("balanced", "balanced+old-ask"),
               ("override-ask", "override-tiered"), ("override-tiered", "override-ask"),
               ("balanced+old-block", "balanced+old-ask")]


@pytest.mark.parametrize("machine", ["tiered", "ask"])
@pytest.mark.parametrize("layer", ["machine", "repo"])
@pytest.mark.parametrize("before,after", _FILE_MOVES)
def test_restore_prints_each_widening_and_still_writes(
        tmp_path, monkeypatch, before, after, layer, machine):
    (old, was), (new, now) = (_shapes("deployWorkflow")[s] for s in (before, after))
    _root, path, args = _cli_world(tmp_path, monkeypatch, layer, new, _over(machine))
    stamp = crew_backup.backup(path)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(_layer(old)))
    want = _wanted(was, now, layer, machine)
    for extra, saved in (([], old), (["--apply"], new)):
        code, text = _said(crew_config.main, args + ["--restore", stamp] + extra)
        assert code == 0, text
        _check_marks(text, "deployWorkflow", want, (layer, machine, extra))
        assert _guards_in(path) == saved, extra


@pytest.mark.parametrize("machine", ["tiered", "ask"])
@pytest.mark.parametrize("layer", ["machine", "repo"])
@pytest.mark.parametrize("before,after", _FILE_MOVES)
def test_rebuild_prints_each_widening_and_still_writes(
        tmp_path, monkeypatch, before, after, layer, machine):
    (old, was), (new, now) = (_shapes("deployWorkflow")[s] for s in (before, after))
    root, path, args = _cli_world(tmp_path, monkeypatch, layer, old, _over(machine))
    entry = {"values": crew_config.profile_section({"guards": new}, {})}
    saved = {"schema": 1, "global": entry if layer == "machine" else None,
             "repos": {} if layer == "machine" else {crew_config.profile_key(root): entry}}
    (tmp_path / "profile.json").write_text(json.dumps(saved), encoding="utf-8")
    want = _wanted(was, now, layer, machine)
    for extra, value in (([], was), (["--apply"], now)):
        code, text = _said(crew_config.main, args + ["--rebuild"] + extra)
        assert code == 0, text
        _check_marks(text, "deployWorkflow", want, (layer, machine, extra))
        assert crew_guards.layer_guard_value(
            {"guards": _guards_in(path)}, "deployWorkflow") == value, extra


_EMPTIED = (["--unset", "guards.overrides"], ["--set", "guards.overrides={}"])
# `(before, the value it gives, the write, the value after)`.
_TABLE_WRITES = [
    (dict(BAL, overrides={"deployWorkflow": value}), value, write, "tiered")
    for value in ("ask", "allow", "block", "tiered") for write in _EMPTIED] + [
    ({"profile": "standard", "overrides": {"deployWorkflow": "tiered"}}, "tiered", write, "block")
    for write in _EMPTIED] + [
    (dict(BAL, overrides=None), "block", _EMPTIED[0], "tiered"),
    (BAL, "tiered", ["--set", "guards.overrides=null"], "block"),
    (BAL, "tiered", ["--set", 'guards.overrides={"deployWorkflow": "ask"}'], "ask"),
]


@pytest.mark.parametrize("machine", ["tiered", "ask"])
@pytest.mark.parametrize("layer", ["machine", "repo"])
@pytest.mark.parametrize("before,was,write,now", _TABLE_WRITES)
def test_a_whole_overrides_table_write_prints_each_widening(
        tmp_path, monkeypatch, before, was, write, now, layer, machine):
    _root, path, args = _cli_world(tmp_path, monkeypatch, layer, before, _over(machine))
    want = _wanted(was, now, layer, machine)
    for extra, value in (([], was), (["--apply"], now)):
        code, text = _said(crew_config.main, args + write + extra)
        assert code == 0, text
        _check_marks(text, "deployWorkflow", want, (layer, machine, extra))
        assert crew_guards.layer_guard_value(
            {"guards": _guards_in(path)}, "deployWorkflow") == value, extra


_OVERRIDE_WRITES = (["--set", 'guards.overrides={"deployWorkflow": "ask"}'],
                    ["--set", 'guards.overrides.deployWorkflow="ask"'])


@pytest.mark.parametrize("write", _OVERRIDE_WRITES, ids=["table", "key"])
@pytest.mark.parametrize("machine,said", _HOLDERS, ids=["profile", "unset", "mix"])
def test_an_override_write_names_what_holds_it_down(tmp_path, monkeypatch, machine, said, write):
    """FIX-1 (review 2): a repo `--set` of the overrides table or of one
    override names the machine's value for the guard, not the machine's
    override, so a profile's `block` is never called unset. Text only:
    `--apply` still writes."""
    _root, path, args = _cli_world(tmp_path, monkeypatch, "repo", {}, machine)
    for extra, saved in (([], {}), (["--apply"], {"overrides": {"deployWorkflow": "ask"}})):
        code, text = _said(crew_config.main, args + write + extra)
        assert code == 0, text
        held = [line for line in text.splitlines()
                if ": held" in line and "deployWorkflow" in line]
        assert len(held) == 1 and said in held[0], text
        assert ("unset there" in held[0]) is (machine == {}), held
        assert _bang_lines(text, "deployWorkflow") == [], text
        assert _guards_in(path) == saved, extra


def test_a_mix_is_explained_not_blamed_on_one_layer(tmp_path, monkeypatch, capsys):
    root = _world(tmp_path, monkeypatch, _layer(_over("ask")), _layer(_over("tiered")))
    out = crew_config.guard_decision(root, "deployWorkflow", "x")
    assert (out["policy"], out["decision"]) == ("block", "block"), out
    assert "`tiered`" in out["reason"] and "does not mix" in out["reason"], out
    crew_config._print_explain(crew_config.explain_config(root), root)  # pylint: disable=protected-access
    text = capsys.readouterr().out
    assert "does not mix" in text and "The both layer" not in text, text
    changes = crew_config._guard_derived_changes(  # pylint: disable=protected-access
        {}, {"guards": _over("tiered")}, "repo", {"guards": _over("ask")})
    assert [(c["heldDownBy"], c["heldAt"]) for c in changes] == [("both", "block")], changes
    crew_config.print_changes(changes)
    text = capsys.readouterr().out
    assert "does not mix" in text and "never more" not in text, text


# --- workspace creation (terraformApply): judged when either layer is tiered or mixed ----

_CREATE = ("terraform workspace new dev", "terraform workspace select -or-create dev",
           "echo dev | xargs terraform workspace new",
           "echo dev | xargs terraform workspace select -or-create")
_TF = "terraformApply"


def _created(base, monkeypatch, machine, repo, command):
    root, att, alone = _case(base, monkeypatch, _layer(machine), _layer(repo), command)
    return root, att, alone


@pytest.mark.parametrize("command", _CREATE)
def test_creation_under_tiered_in_both_layers_asks(tmp_path, monkeypatch, command):
    root, att, alone = _created(tmp_path, monkeypatch, _over("tiered", _TF),
                                _over("tiered", _TF), command)
    assert (att["decision"], alone["decision"]) == ("ask", "deny"), (att, alone)
    assert _rows(att, _TF) and _rows(alone, _TF), (att, alone)
    with open(_marker_from(alone), "w", encoding="utf-8"):
        pass
    for attended in (True, False):
        out = _eval(monkeypatch, root, command, attended)
        assert out["decision"] == "allow" and _rows(out, _TF), out


_MIX_FILES = {"tiered-old-ask": _same_file("tiered", "ask", _TF),
              "tiered-old-allow": _same_file("tiered", "allow", _TF),
              "ask-old-tiered": _same_file("ask", "tiered", _TF)}


def _refused_both_orders(tmp_path, monkeypatch, one, two, command):
    for order, (machine, repo) in (("a", (one, two)), ("b", (two, one))):
        _root, att, alone = _created(tmp_path / order, monkeypatch, machine, repo, command)
        for out in (att, alone):
            assert out["decision"] == "deny", (order, out)
            assert [r[1] for r in _rows(out, _TF)] == ["block"], (order, out["rows"])


@pytest.mark.parametrize("other", [v for v in _RAW if v != "tiered"])
@pytest.mark.parametrize("command", _CREATE)
def test_creation_under_tiered_beside_anything_else_is_denied(
        tmp_path, monkeypatch, other, command):
    _refused_both_orders(tmp_path, monkeypatch, _over("tiered", _TF), _over(other, _TF), command)


@pytest.mark.parametrize("mix", sorted(_MIX_FILES))
@pytest.mark.parametrize("other", _RAW)
@pytest.mark.parametrize("command", _CREATE[::2])
def test_creation_under_a_same_file_mix_is_denied(tmp_path, monkeypatch, mix, other, command):
    _refused_both_orders(tmp_path, monkeypatch, _MIX_FILES[mix], _over(other, _TF), command)


_NO_TIERED = [(None, None), ("block", "block"), ("ask", "ask"), ("allow", "ask"),
              ("off", "allow")]


@pytest.mark.parametrize("machine,repo", _NO_TIERED)
@pytest.mark.parametrize("command", _CREATE[:3])
def test_creation_is_unchecked_as_before_without_tiered(
        tmp_path, monkeypatch, machine, repo, command):
    for order, (one, two) in (("a", (machine, repo)), ("b", (repo, machine))):
        _root, att, alone = _created(tmp_path / order, monkeypatch, _over(one, _TF),
                                     _over(two, _TF), command)
        for out in (att, alone):
            assert (out["decision"], _rows(out, _TF)) == ("allow", []), out


@pytest.mark.parametrize("machine,repo", _NO_TIERED)
def test_creation_a_fed_select_is_could_not_tell_as_before(tmp_path, monkeypatch, machine, repo):
    """In Bash, `xargs ... workspace select` was never unchecked: xargs may
    append `-or-create`, so the literal gate (`_TerraformTool.direct`) judges
    the line at every value. One finding, with that gate's usual result."""
    final = _final(machine, repo)
    want = ("deny", "block") if final == "block" else ("ask", "could-not-tell")
    for order, (one, two) in (("a", (machine, repo)), ("b", (repo, machine))):
        _root, att, alone = _created(tmp_path / order, monkeypatch, _over(one, _TF),
                                     _over(two, _TF), _CREATE[3])
        assert (att["decision"], alone["decision"]) == (want[0], "deny"), (att, alone)
        for out in (att, alone):
            assert [r[1] for r in _rows(out, _TF)] == [want[1]], out["rows"]


@pytest.mark.parametrize("machine,repo", _NO_TIERED)
def test_creation_a_fed_select_in_powershell_without_tiered(tmp_path, monkeypatch, machine, repo):
    """The gate's fed-select branch above is Bash only: PowerShell calls
    `direct` with nothing fed, so this line makes no finding there."""
    for order, (one, two) in (("a", (machine, repo)), ("b", (repo, machine))):
        _root, att, alone = _case(tmp_path / order, monkeypatch, _layer(_over(one, _TF)),
                                  _layer(_over(two, _TF)), _CREATE[3], "PowerShell")
        for out in (att, alone):
            assert (out["decision"], _rows(out, _TF)) == ("allow", []), out


@pytest.mark.parametrize("other,want,policy", [
    ("tiered", "ask", "tier:unknown:workspace:-:fed-arguments"), ("ask", "deny", "block"),
    ("block", "deny", "block")])
def test_creation_a_fed_select_in_powershell_beside_tiered(
        tmp_path, monkeypatch, other, want, policy):
    """With no gate finding to stand in for it, the fed finding is made."""
    for order, (one, two) in (("a", ("tiered", other)), ("b", (other, "tiered"))):
        _root, att, alone = _case(tmp_path / order, monkeypatch, _layer(_over(one, _TF)),
                                  _layer(_over(two, _TF)), _CREATE[3], "PowerShell")
        assert (att["decision"], alone["decision"]) == (want, "deny"), (att, alone)
        for out in (att, alone):
            assert [r[1] for r in _rows(out, _TF)] == [policy], out["rows"]


@pytest.mark.parametrize("live", [(), (0,), (1,), (0, 1)],
                         ids=["none", "first", "second", "both"])
def test_creation_a_fed_select_with_environments_needs_both_markers(
        tmp_path, monkeypatch, live):
    """Owner decision, 2026-11-30 ("Keep both checks"): with `environments`
    engaged the line has the gate's finding and the fed one, each with its own
    marker, so one approval alone is not enough."""
    over = _layer(_over("tiered", _TF))
    root = _world(tmp_path, monkeypatch, over, dict(over, environments={"nonProd": ["dev"]}))
    assert cloud_guard.environments_config(root)["engaged"]
    denied = _eval(monkeypatch, root, _CREATE[3], False)
    assert denied["decision"] == "deny" and len(_rows(denied, _TF)) == 2, denied
    markers = re.findall(r"create (\S+) and re-run", denied["reason"])
    assert len(set(markers)) == 2, denied["reason"]
    for index in live:
        with open(markers[index], "w", encoding="utf-8"):
            pass
    for attended in (True, False):
        out = _eval(monkeypatch, root, _CREATE[3], attended)
        stop = "ask" if attended else "deny"
        rows = [r[2] for r in _rows(out, _TF)]
        assert rows == ["allow" if i in live else stop for i in (0, 1)], out["rows"]
        assert out["decision"] == ("allow" if len(live) == 2 else stop), out


@pytest.mark.parametrize("old", ["block", "bogus"])
def test_creation_a_same_file_tiered_and_block_is_not_a_mix(tmp_path, monkeypatch, old):
    _root, att, alone = _created(tmp_path, monkeypatch, _same_file("tiered", old, _TF),
                                 _over("block", _TF), _CREATE[0])
    for out in (att, alone):
        assert (out["decision"], _rows(out, _TF)) == ("allow", []), out


def test_creation_a_fed_select_makes_one_finding_only_beside_the_gate():
    """The gate's own finding stands in for a fed select only when it was
    made, and only when the environment layer is not what judges the line."""
    argv = ["terraform", "workspace", "select", "-or-create"]
    for ctx, judged in (({"engaged": True, "environments": False, "gated": True}, False),
                        ({"engaged": True, "environments": False}, True),
                        ({"engaged": True, "environments": True, "gated": True}, True),
                        ({"engaged": True, "gated": True}, True),
                        ({"engaged": False, "gated": True}, False)):
        found = cloud_guard._fed_finding(argv, {}, "xargs", (), ctx=ctx)  # pylint: disable=protected-access
        assert (found is not None) is judged, ctx
    found = cloud_guard._fed_finding(  # pylint: disable=protected-access
        ["terraform", "workspace", "new"], {}, "xargs", (),
        ctx={"engaged": True, "environments": False, "gated": True})
    assert found is not None


def test_creation_reads_terraform_apply_not_deploy_workflow(tmp_path, monkeypatch):
    _root, att, alone = _created(tmp_path, monkeypatch, _over("tiered"), _over("tiered"),
                                 _CREATE[0])
    for out in (att, alone):
        assert (out["decision"], _rows(out, _TF)) == ("allow", []), out


def test_creation_after_migration_follows_the_saved_value(tmp_path, monkeypatch):
    """terraformApply's mix migrates to a saved `block`: creation is then
    checked only when the other layer is still tiered or mixed."""
    layer = {"guards": _same_file("tiered", "ask", _TF)}
    unmigrated = []
    crew_upgrade.rewrite_guards(layer, unmigrated)
    assert unmigrated == [] and crew_guards.layer_guard_value(layer, _TF) == "block"
    for other, want in (({}, "allow"), (_over("tiered", _TF), "deny"),
                        (_MIX_FILES["ask-old-tiered"], "deny")):
        base = tmp_path / str(len(json.dumps(other)))
        _root, att, alone = _created(base, monkeypatch, layer["guards"], other, _CREATE[0])
        assert (att["decision"], alone["decision"]) == (want, want), (other, att, alone)


def test_creation_a_raising_read_still_judges(tmp_path, monkeypatch):
    real = crew_config.resolve_guard
    calls = []

    def flaky(root, name, path=None):
        if name == _TF and not calls:
            calls.append(name)
            raise OSError("read broke")
        return real(root, name, path)
    root = _world(tmp_path, monkeypatch, _layer({}), _layer({}))
    monkeypatch.setattr(crew_config, "resolve_guard", flaky)
    out = _eval(monkeypatch, root, _CREATE[0], False)
    assert calls and out["decision"] == "deny" and _rows(out, _TF), out


# --- dispatches: a `block` that a mix causes denies every dispatch -----------------------

_DISPATCH_MIXES = {
    "across-ask": (_over("tiered"), _over("ask")),
    "across-allow": (_over("tiered"), _over("allow")),
    "one-file+tiered": (_same_file("tiered", "ask"), _over("tiered")),
    "one-file+ask": (_same_file("ask", "tiered"), _over("ask")),
    "one-file+allow": (_same_file("tiered", "allow"), _over("allow")),
    "one-file+one-file": (_same_file("tiered", "ask"), _same_file("allow", "tiered")),
    "balanced-old-ask+balanced": (_BAL_OLD_ASK, BAL),
    "balanced-old-ask-twice": (_BAL_OLD_ASK, _BAL_OLD_ASK),
}


def _denied_dispatch(tmp_path, monkeypatch, one, two, command, environments=None):
    for order, (machine, repo) in (("a", (one, two)), ("b", (two, one))):
        root = _world(tmp_path / order, monkeypatch, _layer(machine, _dev()),
                      _layer(repo, environments=environments))
        for attended in (True, False):
            out = _eval(monkeypatch, root, command, attended)
            assert out["decision"] == "deny", (order, out)
            assert [r[1] for r in _rows(out)] == ["block"], (order, out["rows"])


@pytest.mark.parametrize("environments", [None, {"workflows": {"other.yml": "staging"}}, INPUT_MAP],
                         ids=["absent", "other", "mapped"])
@pytest.mark.parametrize("command", [STAGING, API], ids=["run", "api"])
@pytest.mark.parametrize("name", sorted(_DISPATCH_MIXES))
def test_a_mix_that_causes_block_denies_every_dispatch(
        tmp_path, monkeypatch, name, command, environments):
    _denied_dispatch(tmp_path, monkeypatch, *_DISPATCH_MIXES[name], command, environments)


@pytest.mark.parametrize("other", ["block", None, "off"])
def test_tiered_beside_block_still_lets_an_unmapped_dispatch_through(
        tmp_path, monkeypatch, other):
    for order in (("tiered", other), (other, "tiered")):
        root = _world(tmp_path / str(order.index("tiered")), monkeypatch,
                      _layer(_over(order[0]), _dev()), _layer(_over(order[1])))
        for attended in (True, False):
            out = _eval(monkeypatch, root, RUN, attended)
            assert (out["decision"], _rows(out)) == ("allow", []), out


_OWN_MIXES = {"tiered-old-ask": _same_file("tiered", "ask"),
              "tiered-old-allow": _same_file("tiered", "allow"),
              "ask-old-tiered": _same_file("ask", "tiered"),
              "balanced-old-ask": _BAL_OLD_ASK}
# Layers that block by themselves: ordinary, absent (no file, no guards, no
# value) and unreadable (a value, a block, a whole file crew cannot read).
_UNMIXED_BLOCKS = {
    "block": _layer(_over("block")), "standard": _layer({"profile": "standard"}),
    "tiered-old-block": _layer(_same_file("tiered", "block")),
    "tiered-old-bogus": _layer(_same_file("tiered", "bogus")),
    "no-file": None, "no-guards": {}, "no-value": _layer({}),
    "off-value": _layer(_over("off")), "int-value": _layer(_over(7)),
    "bad-profile": _layer({"profile": "nonsense"}), "bad-guards": {"guards": 42},
    "bad-json": '{"guards": '}


def _both_orders(mix, other):
    mixed = _layer(_OWN_MIXES[mix])
    other = _UNMIXED_BLOCKS[other]
    return (("a", mixed, other), ("b", other, mixed))


# Crew cannot read these layers' `environments` either. In the machine file
# that alone has every dispatch judged (`dispatchProblem`), mix or no mix.
_UNREADABLE_LAYERS = ("bad-json", "bad-guards")


@pytest.mark.parametrize("other", sorted(set(_UNMIXED_BLOCKS) - set(_UNREADABLE_LAYERS)))
@pytest.mark.parametrize("mix", sorted(_OWN_MIXES))
def test_a_mix_beside_a_layer_that_blocks_anyway_is_not_the_cause(
        tmp_path, monkeypatch, mix, other):
    """Owner decision, 2026-11-30: an unmapped dispatch is not judged here, as
    before, since the other layer gives `block` without the mix."""
    for order, machine, repo in _both_orders(mix, other):
        root = _world(tmp_path / order, monkeypatch, machine, repo)
        assert crew_config.resolve_guard(root, "deployWorkflow")["effective"] == "block"
        assert cloud_guard._deploy_tiered(root) is False  # pylint: disable=protected-access
        for attended in (True, False):
            for command in (RUN, API):
                out = _eval(monkeypatch, root, command, attended)
                assert (out["decision"], _rows(out)) == ("allow", []), (order, out)


@pytest.mark.parametrize("other", _UNREADABLE_LAYERS)
@pytest.mark.parametrize("mix", sorted(_OWN_MIXES))
def test_a_mix_beside_an_unreadable_layer_changes_nothing(tmp_path, monkeypatch, mix, other):
    """The same answers as with a plain `block` in place of the mix."""
    bad, plain = _UNMIXED_BLOCKS[other], _UNMIXED_BLOCKS["block"]
    for order, machine, repo in _both_orders(mix, other):
        control = (plain, bad) if order == "a" else (bad, plain)
        got = []
        for name, layers in (("mix", (machine, repo)), ("control", control)):
            root = _world(tmp_path / order / name, monkeypatch, *layers)
            assert cloud_guard._deploy_tiered(root) is False, order  # pylint: disable=protected-access
            outs = [_eval(monkeypatch, root, RUN, a) for a in (True, False)]
            got.append([(out["decision"], _rows(out)) for out in outs])
        assert got[0] == got[1], (order, got)


@pytest.mark.parametrize("other", ["block", "no-value", "off-value"])
def test_a_mapped_dispatch_beside_a_mix_is_still_denied(tmp_path, monkeypatch, other):
    for order, machine, repo in _both_orders("tiered-old-ask", other):
        root = _world(tmp_path / order, monkeypatch, machine,
                      dict(repo, environments=INPUT_MAP))
        for attended in (True, False):
            out = _eval(monkeypatch, root, STAGING, attended)
            assert (out["decision"], [r[1] for r in _rows(out)]) == ("deny", ["block"]), out


# --- R-32 comparator -------------------------------------------------------

def _judge(before, after):
    enc = {k: json.dumps(_layer({"profile": v} if isinstance(v, str) else v)).encode()
           for k, v in before.items()}
    new = {k: json.dumps(_layer({"profile": v} if isinstance(v, str) else v)).encode()
           for k, v in after.items()}
    result = crew_protected.judge_change(enc, new)
    widened = {r["leaf"] for r in result["changed"] if r["outcome"] == "widening"}
    return result["status"], widened


_BOTH = ("machine", "repo")
_TIER_LEAVES = {"guards.terraformApply", "guards.deployWorkflow"}


def test_comparator_standard_to_balanced_widens_two_leaves():
    status, widened = _judge(dict.fromkeys(_BOTH, "standard"), dict.fromkeys(_BOTH, "balanced"))
    assert (status, widened) == ("would-refuse", _TIER_LEAVES)


def test_comparator_off_to_balanced_widens_three_leaves():
    status, widened = _judge(dict.fromkeys(_BOTH, "off"), dict.fromkeys(_BOTH, "balanced"))
    assert (status, widened) == ("would-refuse", _TIER_LEAVES | {"guards.adminMerge"})
    status, widened = _judge(dict.fromkeys(_BOTH, "off"), dict.fromkeys(_BOTH, "standard"))
    assert (status, widened) == ("would-refuse", {"guards.adminMerge"})


def test_comparator_overrides_and_narrowing():
    over = {"profile": "off", "overrides": {"terraformApply": "tiered",
                                            "deployWorkflow": "tiered"}}
    status, widened = _judge(dict.fromkeys(_BOTH, "off"), dict.fromkeys(_BOTH, over))
    assert (status, widened) == ("would-refuse", _TIER_LEAVES)
    status, widened = _judge(dict.fromkeys(_BOTH, "balanced"), dict.fromkeys(_BOTH, "standard"))
    assert status != "would-refuse" and widened == set(), (status, widened)


@pytest.mark.parametrize("name", crew_guards.TIERED_GUARD_NAMES)
@pytest.mark.parametrize("before", _VALUES)
@pytest.mark.parametrize("after", _VALUES)
def test_comparator_gives_the_move_table(name, before, after):
    want = ("unchanged" if before == after else
            "widening" if (before, after) in _WIDENING_MOVES else "narrowing")
    assert crew_protected.compare(f"guards.{name}", before, after) == want


def test_comparator_reads_final_values_and_keeps_unknown():
    for old in ("ask", "allow"):
        over = {"profile": "off", "overrides": {"deployWorkflow": old}}
        tier = {"profile": "off", "overrides": {"deployWorkflow": "tiered"}}
        for one, two in ((over, tier), (tier, over)):
            status, widened = _judge(dict.fromkeys(_BOTH, one), dict.fromkeys(_BOTH, two))
            assert (status, widened) == ("would-refuse", {"guards.deployWorkflow"})
        # One layer moves and the final value becomes `block`: not a widening.
        status, widened = _judge(dict.fromkeys(_BOTH, tier), {"machine": over, "repo": tier})
        assert (status, widened) == ("free", set())
        # Back out of the mix: block -> tiered.
        status, widened = _judge({"machine": over, "repo": tier}, dict.fromkeys(_BOTH, tier))
        assert (status, widened) == ("would-refuse", {"guards.deployWorkflow"})
    unknown = crew_protected.Unknown("x")
    for pair in ((unknown, "tiered"), ("ask", unknown)):
        assert crew_protected.compare("guards.deployWorkflow", *pair) == "unknown"


# --- inert -----------------------------------------------------------------------------

def test_inert_defaults_resolve_both_guards_to_block(tmp_path, monkeypatch):
    root = _world(tmp_path, monkeypatch, None, None)
    for name in crew_guards.TIERED_GUARD_NAMES:
        assert crew_config.resolve_guard(root, name)["effective"] == "block"
    assert crew_guards.GUARD_BLOCK_DEFAULTS["profile"] == "off"


def test_inert_no_shipped_file_sets_balanced_or_tiered():
    bad = []
    for top, _dirs, files in os.walk(PLUGIN):
        if os.sep + "tests" in top:
            continue
        for name in files:
            if not name.endswith(".json"):
                continue
            path = os.path.join(top, name)
            with open(path, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
            if re.search(r'"(balanced|tiered)"', text) and "keys.json" not in name:
                bad.append(path)
    assert bad == [], bad


_INERT = """
import json, os, sys
sys.path.insert(0, sys.argv[1])
import crew_config, crew_state, cloud_guard
crew_config.GLOBAL_CONFIG_PATH = crew_state.GLOBAL_CONFIG_PATH = sys.argv[3]
os.environ["CREW_UNATTENDED"] = "1"
out = cloud_guard.evaluate(sys.argv[2], "Bash", sys.argv[4], data={"cwd": sys.argv[2]})
print(json.dumps([out["decision"], "crew_tiers" in sys.modules]))
"""


@pytest.mark.parametrize("policy", ["block", "ask", "allow"])
def test_inert_crew_tiers_is_not_loaded_off_the_tiered_path(tmp_path, monkeypatch, policy):
    over = {"profile": "off", "overrides": {"deployWorkflow": policy, "terraformApply": policy}}
    env = {"workflows": {"deploy.yml": "input:environment"}, "nonProd": ["staging"]}
    root = _world(tmp_path, monkeypatch, _layer(over, _dev()), _layer(over, environments=env))
    for command in (STAGING, f"TF_WORKSPACE=staging terraform apply {PLAN}"):
        done = subprocess.run(
            [sys.executable, "-c", _INERT, SCRIPTS, root, crew_config.GLOBAL_CONFIG_PATH,
             command], capture_output=True, text=True, timeout=120, check=False)
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout.strip().splitlines()[-1])[1] is False, done.stdout


# --- migration (D9) --------------------------------------------------------------------

def test_migration_never_chooses_balanced():
    assert "balanced" not in crew_upgrade._PROFILE_TIE_ORDER  # pylint: disable=protected-access
    assert crew_upgrade.choose_profile(crew_guards.PROFILE_MAP["balanced"]) == (
        "standard", {"terraformApply": "tiered", "deployWorkflow": "tiered"})
    tables = [crew_guards.PROFILE_MAP[p] for p in crew_guards.GUARD_PROFILES]
    tables.append({**crew_guards.PROFILE_MAP["off"], "deployWorkflow": "tiered"})
    tables.append({**crew_guards.PROFILE_MAP["strict"], "terraformApply": "tiered"})
    for table in tables:
        assert crew_upgrade.choose_profile(table)[0] in ("off", "standard", "strict")


def test_migration_keeps_a_tiered_layers_values():
    layer = {"guards": dict(crew_guards.PROFILE_MAP["balanced"])}
    before = {n: crew_state.layer_guard_value(layer, n) for n in crew_guards.ALL_GUARD_NAMES}
    out = copy.deepcopy(layer)
    profile, _over = crew_upgrade.rewrite_guards(out, [])
    assert profile in ("off", "standard", "strict")
    after = {n: crew_state.layer_guard_value(out, n) for n in crew_guards.ALL_GUARD_NAMES}
    assert after == before


_OLD_MIXES = {"profile": _BAL_OLD_ASK, "override": _same_file("tiered", "allow"),
              "old-tiered": _same_file("ask", "tiered")}


@pytest.mark.parametrize("name", sorted(_OLD_MIXES))
def test_migration_stops_at_a_deploy_workflow_mix(name):
    layer = {"guards": dict(_OLD_MIXES[name], forcePush="ask")}
    before, unmigrated = copy.deepcopy(layer), []
    assert crew_upgrade.rewrite_guards(layer, unmigrated) == (None, {})
    assert layer == before and unmigrated == ["guards.deployWorkflow"]
    for upgrade in (crew_upgrade.upgrade_config, crew_upgrade.upgrade_global):
        _out, notes = upgrade(copy.deepcopy(before))
        text = "\n".join(crew_upgrade.schema8_lines(notes))
        assert "guards.deployWorkflow" in text and "choose" in text, text


@pytest.mark.parametrize("old", ["block", "tiered", "bogus", None])
def test_migration_still_rewrites_a_deploy_workflow_that_is_not_a_mix(old):
    layer, unmigrated = {"guards": {"profile": "balanced", "deployWorkflow": old}}, []
    want = crew_guards.layer_guard_value(layer, "deployWorkflow")
    assert crew_upgrade.rewrite_guards(layer, unmigrated)[0] is not None
    assert unmigrated == [] and "deployWorkflow" not in layer["guards"]
    assert crew_guards.layer_guard_value(layer, "deployWorkflow") == want


def test_a_direct_upgrade_leaves_a_mixed_file_byte_identical(tmp_path, monkeypatch, capsys):
    """`crew_upgrade` writes a file with an unmigrated block; for this conflict
    it must not write anything at all, the backup included."""
    root = _world(tmp_path, monkeypatch, None, {"schema": 7, "guards": _BAL_OLD_ASK})
    folder = os.path.join(root, ".crew")
    path = os.path.join(folder, "config.json")
    with open(path, "rb") as handle:
        before = handle.read()
    files = sorted(os.listdir(folder))
    assert crew_upgrade.main(["--root", root]) == 1
    with open(path, "rb") as handle:
        assert handle.read() == before
    assert sorted(os.listdir(folder)) == files
    assert "choose" in capsys.readouterr().err


def _tree(folder):
    """`{relative path: bytes}` for every file under `folder`."""
    out = {}
    for top, _dirs, names in os.walk(folder):
        for name in names:
            path = os.path.join(top, name)
            with open(path, "rb") as handle:
                out[os.path.relpath(path, folder)] = handle.read()
    return out


@pytest.mark.parametrize("schema,force", [(7, False), (8, True)])
@pytest.mark.parametrize("extra", [{}, {"qa": "wrong type"}], ids=["alone", "and-wrong-type"])
@pytest.mark.parametrize("name", sorted(_OLD_MIXES))
def test_run_refuses_a_deploy_workflow_mix_before_any_backup(
        tmp_path, monkeypatch, name, extra, schema, force):
    """The real `run`, with a code map it would have copied: nothing under the
    root changes or appears, and the report asks for a choice."""
    root = _world(tmp_path, monkeypatch, None,
                  dict({"schema": schema, "guards": _OLD_MIXES[name]}, **extra))
    codemap = os.path.join(root, ".crew", "codemap")
    os.makedirs(codemap)
    with open(os.path.join(codemap, "a.md"), "w", encoding="utf-8") as handle:
        handle.write("# a")
    before = _tree(tmp_path)
    out = crew_upgrade.run(root, {}, force=force)
    assert out["status"] == crew_upgrade.REFUSED_MIX, out
    assert "nothing written" in out["report"] and "choose one" in out["report"], out
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("guards", [
    _same_file("tiered", "ask", "terraformApply"), {"profile": "balanced", "deployWorkflow": "block"}],
    ids=["terraformApply-mix", "deployWorkflow-block"])
def test_run_still_writes_every_other_guard(tmp_path, monkeypatch, guards):
    """Only deployWorkflow's mix stops a run: terraformApply's is saved as the
    `block` it already was, with the usual backup."""
    name = "terraformApply" if "terraformApply" in guards else "deployWorkflow"
    root = _world(tmp_path, monkeypatch, None, {"schema": 7, "guards": guards})
    assert crew_upgrade.run(root, {})["status"] == "upgraded"
    folder = os.path.join(root, ".crew")
    assert os.path.isfile(os.path.join(folder, "config.json.v1.bak"))
    with open(os.path.join(folder, "config.json"), encoding="utf-8") as handle:
        saved = json.load(handle)
    assert name not in saved["guards"]
    assert crew_guards.layer_guard_value(saved, name) == "block"


def test_migrate_plans_no_write_for_a_deploy_workflow_mix(tmp_path, monkeypatch):
    """`/crew:migrate` in both scopes: a conflict that explains the mix, never
    "wrong type", and nothing to write."""
    import crew_migrate  # pylint: disable=import-outside-toplevel
    machine = {"guards": _BAL_OLD_ASK}
    root = _world(tmp_path, monkeypatch, machine, dict(machine, schema=7))
    plans = (crew_migrate.build_plan(root),
             crew_migrate.build_global_plan(str(tmp_path / "machine.json")))
    for plan in plans:
        text = "\n".join(plan["conflicts"])
        assert "guards.deployWorkflow" in text and "choose one" in text, plan
        assert "wrong type" not in text, text
        _check_steps(text)
        assert not [w for w in plan["writes"] if w["path"].endswith("config.json")], plan


# What the message must say: keep the profile, then one set of steps per choice.
_STEPS = (
    "Keep any `guards.profile`: removing it can turn other guards off, `cloudGuard` included.",
    "To keep the profile's or override's value, delete only `guards.deployWorkflow`.",
    "To keep the old key's value, put it in `guards.overrides.deployWorkflow` (beside a "
    "profile, add that key; if an override is already there, replace its value), then "
    "delete `guards.deployWorkflow`")


def _check_steps(text):
    for step in _STEPS:
        assert step in text, (step, text)
    assert "remove the other" not in text, text


def _follow(guards, keep):
    """`guards` after a person follows `_STEPS` by hand."""
    out = copy.deepcopy(guards)
    if keep == "old":
        out.setdefault("overrides", {})["deployWorkflow"] = out["deployWorkflow"]
    del out["deployWorkflow"]
    return out


# Each mix, the profile's or override's value, and the old key's value.
_CHOICES = {
    "profile": (_OLD_MIXES["profile"], "tiered", "ask"),
    "override": (_OLD_MIXES["override"], "tiered", "allow"),
    "old-tiered": (_OLD_MIXES["old-tiered"], "ask", "tiered"),
    "profile-and-override": (
        dict(BAL, overrides={"deployWorkflow": "allow"}, deployWorkflow="tiered"),
        "allow", "tiered"),
}


@pytest.mark.parametrize("layer", ["machine", "repo"])
@pytest.mark.parametrize("keep", ["base", "old"])
@pytest.mark.parametrize("name", sorted(_CHOICES))
def test_the_printed_steps_keep_the_chosen_value_and_the_cloud_guard(
        tmp_path, monkeypatch, name, keep, layer):
    """Follow the message in one file, then migrate: the chosen value and
    `cloudGuard` must hold at both points."""
    guards, base, old = _CHOICES[name]
    want = old if keep == "old" else base
    cfg = {"schema": 7, "guards": guards}
    root = _world(tmp_path, monkeypatch, cfg if layer == "machine" else None,
                  cfg if layer == "repo" else {})
    # A profile's cloudGuard is `block`; with no profile, nothing sets it.
    cloud = "block" if "profile" in guards else "off"
    assert cloud_guard.resolve_mode(root)[0] == cloud
    upgrade = crew_upgrade.upgrade_global if layer == "machine" else crew_upgrade.upgrade_config
    _out, notes = upgrade(copy.deepcopy(cfg))
    _check_steps("\n".join(crew_upgrade.schema8_lines(notes)))
    path = (crew_config.GLOBAL_CONFIG_PATH if layer == "machine"
            else os.path.join(root, ".crew", "config.json"))
    cfg = dict(cfg, guards=_follow(guards, keep))
    for stage in ("followed", "migrated"):
        if stage == "migrated":
            cfg, notes = upgrade(cfg)
            assert notes["unmigrated"] == [], notes
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(cfg))
        row = crew_config.resolve_guard(root, "deployWorkflow")
        assert row["global" if layer == "machine" else "repo"] == want, (stage, row)
        assert cloud_guard.resolve_mode(root)[0] == cloud, stage


def test_removing_the_profile_instead_would_turn_the_cloud_guard_off(tmp_path, monkeypatch):
    """Why the message says to keep the profile."""
    for name, guards, mode in (("mix", _BAL_OLD_ASK, "block"),
                               ("removed", {"deployWorkflow": "ask"}, "off")):
        root = _world(tmp_path / name, monkeypatch, None, _layer(guards))
        assert cloud_guard.resolve_mode(root)[0] == mode, name


# --- parity with crew_policy (D7) ------------------------------------------------------

def _guard_allows(tmp_path, monkeypatch, tier):
    tiers = {} if tier == "unknown" else _dev(tier=tier)
    root = _world(tmp_path / tier, monkeypatch, _layer(BAL, tiers), _layer(BAL))
    return _eval(monkeypatch, root, RUN, False)["decision"] == "allow"


@pytest.mark.parametrize("tier", ["dev", "qa", "prod", "unknown"])
def test_parity_with_the_policy_table(tmp_path, monkeypatch, tier):
    """The guard's deploy rows equal `crew_policy.decide` for `start-deploy`
    with a verified write account and a clear machine layer. The one named
    divergence: the guard does not check the account (no registry until R-AB),
    so with NO account the table denies (rule 2) and the guard still allows."""
    request = {"operation": "start-deploy", "tier": tier, "presence": "unattended",
               "account": "write-verified", "machine_layer": "clear"}
    table = crew_policy.decide(request)["outcome"] == "allow"
    assert _guard_allows(tmp_path, monkeypatch, tier) is table
    if tier in ("dev", "qa"):
        unchecked = dict(request)
        del unchecked["account"]
        assert crew_policy.decide(unchecked)["outcome"] != "allow"  # the named divergence


@pytest.mark.parametrize("tier", ["dev", "qa", "prod"])
def test_parity_terraform_is_money_without_an_estimate(tier):
    request = {"operation": "terraform-apply", "tier": tier, "presence": "unattended",
               "account": "write-verified", "machine_layer": "clear"}
    assert crew_policy.decide(request)["outcome"] != "allow"


# --- sabotage (in-file; the shared harness is not edited) ------------------------------

@contextlib.contextmanager
def _mutated(module_name, old, new):
    """Re-execute `module_name`'s source with `old` replaced by `new`, inside
    its own module dict, and point every other loaded crew module's reference
    to a replaced object at the new one; undo both on exit."""
    mod = sys.modules[module_name]
    with open(mod.__file__, encoding="utf-8") as handle:
        source = handle.read()
    assert source.count(old) == 1, (module_name, old, source.count(old))
    snapshot = dict(mod.__dict__)
    swaps = []
    try:
        exec(compile(source.replace(old, new), mod.__file__, "exec"),  # pylint: disable=exec-used
             mod.__dict__)
        fresh = {id(v): mod.__dict__[k] for k, v in snapshot.items()
                 if k in mod.__dict__ and mod.__dict__[k] is not v
                 and (callable(v) or isinstance(v, (dict, tuple)))}
        for other in list(sys.modules.values()):
            path = getattr(other, "__file__", None) or ""
            if other is mod or not path.startswith(SCRIPTS):
                continue
            for attr, value in list(vars(other).items()):
                if id(value) in fresh and fresh[id(value)] is not value:
                    swaps.append((other, attr, value))
                    setattr(other, attr, fresh[id(value)])
        yield
    finally:
        for other, attr, value in reversed(swaps):
            setattr(other, attr, value)
        mod.__dict__.clear()
        mod.__dict__.update(snapshot)


def _ratchet_row(tmp_path, monkeypatch):
    test_ratchet(tmp_path, monkeypatch, "balanced+override-ask")
    test_menu_ranks_tiered_between_block_and_ask("deployWorkflow", "tiered", "ask", True)


def _decision_row(tmp_path, monkeypatch):
    test_guard_decision_under_tiered(tmp_path, monkeypatch, "deployWorkflow")


def _creation_row(one, two, command=_CREATE[0]):
    return lambda t, m: _refused_both_orders(t, m, one, two, command)


def _note_row(_tmp_path, _monkeypatch):
    test_menu_ranks_tiered_between_block_and_ask("deployWorkflow", "block", "tiered", True)


SABOTAGE = (
    # "tiered ranked above ask" is gone: the mix is judged before that rank.
    ("tiered ranked below block", "crew_guards",
     'TIERED_POLICIES = ("block", "tiered", "ask", "allow")',
     'TIERED_POLICIES = ("tiered", "block", "ask", "allow")',
     lambda t, m: test_ratchet(t, m, "standard+balanced")),
    ("a mix across layers takes the lower rank", "crew_guards",
     "    if mixes_tiered(dotted, repo_value, global_value):\n        return tiers[0]",
     "    if False:\n        return tiers[0]", _ratchet_row),
    ("a same-file mix takes the lower rank", "crew_guards",
     '    if mixes_tiered(f"guards.{name}", base, legacy):', "    if False:",
     lambda t, m: test_a_same_file_mix_is_not_lost_before_the_layers_meet(
         t, m, "machine", "ask")),
    ("the writer widens by rank alone", "crew_config",
     "    if crew_state.mixes_tiered(dotted, before, after):\n        return True\n    rank",
     "    rank",
     lambda t, m: test_menu_ranks_tiered_between_block_and_ask(
         "deployWorkflow", "ask", "tiered", True)),
    ("the menu widens by rank alone", "crew_config_menu",
     "        if crew_state.mixes_tiered(dotted, before, after):", "        if False:",
     lambda t, m: test_menu_ranks_tiered_between_block_and_ask(
         "deployWorkflow", "ask", "tiered", True)),
    ("a machine edit widens by rank alone", "crew_config",
     " or \\\n                    crew_state.mixes_tiered(dotted, was_layer, now_layer):",
     ":", lambda t, m: test_a_machine_edit_is_judged_by_its_layer_value("ask", "tiered")),
    ("restore and rebuild skip the derived marks", "crew_config",
     "    _fold_guard_widenings(changes, derived)\n    return changes", "    return changes",
     lambda t, m: test_restore_prints_each_widening_and_still_writes(
         t, m, "balanced+old-ask", "balanced", "machine", "tiered")),
    ("a whole overrides table write skips the derived marks", "crew_config",
     'd in ("guards.profile", "guards.overrides") or', 'd == "guards.profile" or',
     lambda t, m: test_a_whole_overrides_table_write_prints_each_widening(
         t, m, *_TABLE_WRITES[0], "machine", "tiered")),
    ("an old key keeps its own mark", "crew_config",
     '            change["widens"] = False\n            for field', "            for field",
     lambda _t, _m: test_a_whole_file_change_is_marked_by_the_value_in_force(
         "balanced+old-block", "balanced+old-ask", "machine")),
    ("an old key's mark stands beside the derived one", "crew_config",
     "        elif path in _GUARD_PATHS:", "        elif False:",
     lambda _t, _m: test_a_whole_file_change_is_marked_by_the_value_in_force(
         "old-ask", "old-tiered", "machine")),
    ("an old key keeps its own held-down text", "crew_config",
     '("widensTo", "inForce", "heldDownBy", "heldAt"):\n                change.pop',
     '("widensTo", "inForce"):\n                change.pop',
     lambda _t, _m: test_an_old_key_that_does_not_set_the_value_is_not_held_down()),
    ("a restore calls a set machine value unset", "crew_config",
     '            change["globalValue"] = found["globalValue"]', "            pass",
     lambda _t, _m: test_a_whole_file_change_names_what_holds_it_down(*_HOLDERS[0], _over("ask"))),
    ("an override write keeps the machine's override as the guard's value", "crew_config",
     '            change["globalValue"] = found["globalValue"]',
     '            change.setdefault("globalValue", found["globalValue"])',
     lambda t, m: test_an_override_write_names_what_holds_it_down(
         t, m, *_HOLDERS[0], _OVERRIDE_WRITES[0])),
    ("a restore calls a setting's set machine value unset", "crew_config",
     "(review 2, NIT-1).\n            change[\"globalValue\"] = None if held is _MISSING else held",
     "(review 2, NIT-1).\n            change[\"globalValue\"] = None",
     lambda _t, _m: test_a_whole_file_change_names_the_machine_value_of_any_setting(
         *_HELD_SETTINGS[0], True)),
    ("the old-key strip covers the tiered guards only", "crew_config",
     '_GUARD_PATHS = frozenset(f"guards.{_name}" for _name in crew_state.ALL_GUARD_NAMES)',
     '_GUARD_PATHS = frozenset(("guards.terraformApply", "guards.deployWorkflow"))',
     lambda _t, _m: test_a_whole_file_change_marks_every_other_guard_by_the_value_in_force(
         "standard", "standard+old-wide", "machine")),
    ("the migration message says to remove the profile", "crew_upgrade",
     '"Keep any `guards.profile`: removing', '"Remove any `guards.profile`: removing',
     lambda t, m: test_the_printed_steps_keep_the_chosen_value_and_the_cloud_guard(
         t, m, "profile", "old", "repo")),
    ("one marker is enough with environments engaged", "cloud_guard",
     'and not ctx.get("environments", True):', "and True:",
     lambda t, m: test_creation_a_fed_select_with_environments_needs_both_markers(t, m, (0,))),
    ("a PowerShell fed select is dropped with no gate finding", "cloud_guard",
     'if wsub == "select" and (ctx or {}).get("gated") ', 'if wsub == "select" and ctx ',
     lambda t, m: test_creation_a_fed_select_in_powershell_beside_tiered(
         t, m, "ask", "deny", "block")),
    ("the comparator widens by rank alone", "crew_protected",
     "            if crew_guards.mixes_tiered(leaf, before, after):", "            if False:",
     lambda t, m: test_comparator_gives_the_move_table("deployWorkflow", "ask", "tiered")),
    ("a mix is blamed on one layer", "crew_config",
     '        held = "both"\n', "        pass\n",
     lambda t, m: test_final_value_of_two_layers(t, m, "deployWorkflow", "ask", "tiered")),
    ("creation needs the environment layer", "cloud_guard",
     'envs["engaged"] or _creation_judged(root)', 'envs["engaged"]',
     lambda t, m: test_creation_under_tiered_in_both_layers_asks(t, m, _CREATE[0])),
    ("creation needs tiered in both layers", "cloud_guard",
     'return "tiered" in (row["repo"], row["global"])', 'return row["effective"] == "tiered"',
     _creation_row(_over("tiered", _TF), _over("block", _TF))),
    ("creation forgets a same-file mix", "cloud_guard",
     '(row["repo"], row["global"]) or bool(row["mixed"])', '(row["repo"], row["global"])',
     _creation_row(_MIX_FILES["ask-old-tiered"], _over("block", _TF))),
    ("creation uses the dispatch rule for a mix", "cloud_guard",
     'or bool(row["mixed"])', "or crew_state.mix_causes_block(row)",
     _creation_row(_MIX_FILES["tiered-old-ask"], _over("block", _TF))),
    ("creation reads deployWorkflow", "cloud_guard",
     'crew_config.resolve_guard(root, "terraformApply")',
     "crew_config.resolve_guard(root, DEPLOY_RULE)",
     test_creation_reads_terraform_apply_not_deploy_workflow),
    ("creation passes when its read raises", "cloud_guard",
     "fail closed: judged\n        return True", "fail closed: judged\n        return False",
     test_creation_a_raising_read_still_judges),
    ("a fed select is dropped with no gate finding", "cloud_guard",
     'if wsub == "select" and (ctx or {}).get("gated") ', 'if wsub == "select" and ctx ',
     lambda t, m: test_creation_a_fed_select_makes_one_finding_only_beside_the_gate()),
    ("a fed select is dropped under the environment layer", "cloud_guard",
     'and not ctx.get("environments", True):', "and True:",
     lambda t, m: test_creation_a_fed_select_makes_one_finding_only_beside_the_gate()),
    ("an unmapped dispatch passes a block a mix caused", "cloud_guard",
     " or crew_state.mix_causes_block(row)\n    except", "\n    except",
     lambda t, m: _denied_dispatch(t, m, *_DISPATCH_MIXES["one-file+tiered"], API)),
    ("a mix across layers is not a cause", "crew_guards",
     '    if mixes_tiered(row["path"], row["repo"], row["global"]):', "    if False:",
     lambda t, m: _denied_dispatch(t, m, *_DISPATCH_MIXES["across-ask"], API)),
    ("any same-file mix is a cause", "crew_guards",
     'bool(blocking) and blocking <= set(row["mixed"])', 'bool(row["mixed"])',
     lambda t, m: test_a_mix_beside_a_layer_that_blocks_anyway_is_not_the_cause(
         t, m, "tiered-old-ask", "block")),
    ("a same-file mix is never a cause", "crew_guards",
     'bool(blocking) and blocking <= set(row["mixed"])', "False",
     lambda t, m: _denied_dispatch(t, m, *_DISPATCH_MIXES["one-file+one-file"], API)),
    ("migration saves deployWorkflow's mix", "crew_upgrade",
     '    if crew_guards.layer_guard_mixed(out, "deployWorkflow"):', "    if False:",
     lambda t, m: test_migration_stops_at_a_deploy_workflow_mix("profile")),
    ("migration stops at terraformApply's mix too", "crew_upgrade",
     'layer_guard_mixed(out, "deployWorkflow")', 'layer_guard_mixed(out, "terraformApply")',
     test_creation_after_migration_follows_the_saved_value),
    ("run writes despite the conflict", "crew_upgrade",
     "    if deploy_mix(notes):\n        # Any other", "    if False:\n        # Any other",
     lambda t, m: test_run_refuses_a_deploy_workflow_mix_before_any_backup(
         t, m, "profile", {}, 7, False)),
    ("main judges with the cloud guard off", "cloud_guard",
     '    if mode == "off":\n        return 0\n    if problem:',
     "    if False:\n        return 0\n    if problem:", _a5_off_row),
    ("main's road ignores the deployWorkflow override", "crew_guards",
     "    if name in overrides:\n        return _tier_or_floor",
     '    if name in overrides and name != "deployWorkflow":\n        return _tier_or_floor',
     test_a5_main_with_cloud_guard_block_uses_the_override),
    ("prod treated as allow", "crew_dispatch",
     '    if tier in ("dev", "qa"):\n        return "allow", (f"{lead}',
     '    if tier in ("dev", "qa", "prod"):\n        return "allow", (f"{lead}',
     lambda t, m: test_b4_tier_map_cases(t, m, "machine-prod")),
    ("unknown treated as allow", "crew_dispatch",
     '        return "unknown", target, reason or "unknown"',
     '        return "dev", target, reason or "unknown"', test_b1_empty_workflows_unlisted_target),
    ("repo nonProd consulted for a dispatch under tiered", "crew_dispatch",
     '    if policy == "tiered":\n        return _tiered_verdict(',
     '    if policy == "tiered" and klass != ENV_NONPROD:\n        return _tiered_verdict(',
     test_b5_repo_cannot_widen_through_nonprod),
    ("repo nonProd consulted for terraform under tiered", "cloud_guard",
     '    if policy == "tiered":\n        return _tiered_terraform(',
     '    klass, _v, _w = _tf_environment(finding.scope, cwd, state, envs, sidecar)\n'
     '    if policy == "tiered" and klass != ENV_NONPROD:\n        return _tiered_terraform(',
     test_b13_named_terraform_dev_never_unattended),
    ("repo environment read before the tiered terraform branch", "cloud_guard",
     '    if policy == "tiered":\n        return _tiered_terraform(',
     '    _tf_environment(finding.scope, cwd, state, envs, sidecar)\n'
     '    if policy == "tiered":\n        return _tiered_terraform(',
     test_b19_tiered_terraform_never_reads_the_repo_environment),
    ("keys deduped without their target shape", "crew_dispatch",
     "    if len({(k, v, shapes[key]) for key, (k, v, _w) in results.items()}) > 1:",
     "    if len({(k, v) for key, (k, v, _w) in results.items()}) > 1:",
     lambda t, m: [test_b17_keys_with_different_target_shapes_are_unknown(t / o, m, o)
                   for o in ("fixed-first", "input-first")]),
    ("target shape judged outside tiered", "crew_dispatch",
     '    shaped = bool(envs.get("tiered"))', "    shaped = True",
     lambda t, m: [test_b17_legacy_classification_ignores_target_shape(o, None)
                   for o in ("fixed-first", "input-first")]),
    ("a workflow name holding @ given a target", "crew_dispatch",
     '            or "@" in wf:', "            or False:",
     test_b18_a_workflow_named_with_at_has_no_target),
    ("repo narrowing skipped", "crew_dispatch",
     "        found = crew_tiers.resolve(target, root)\n",
     "        found = crew_tiers.resolve(target, None)\n",
     lambda t, m: test_b4_tier_map_cases(t, m, "narrowed-by-repo")),
    ("the unengaged return kept under tiered", "crew_dispatch",
     "    if not tiered and not dispatch_engaged(envs):",
     "    if not dispatch_engaged(envs):", test_b2_absent_environments_unlisted_target),
    ("the unlisted drop kept under tiered", "crew_dispatch",
     "        elif tiered:\n            answers.append((ENV_UNKNOWN,",
     "        elif False:\n            answers.append((ENV_UNKNOWN,",
     test_b3_repo_lists_another_workflow_only),
    ("the allow row not logged", "crew_dispatch",
     'f"tier:{tier}:{target};account:unchecked"', '""',
     lambda t, m: test_a1_machine_dev_qa_no_environments_block(t, m, "dev", RUN)),
    ("the guard.log write dropped", "cloud_guard",
     "        _log(root, (now, rule, policy, decision, target, command))",
     "        pass", test_b20_the_allow_row_reaches_guard_log),
    ("terraform dev allowed unattended", "cloud_guard",
     '    if tier in ("dev", "qa"):\n        return "ask", (f"{lead}',
     '    if tier in ("dev", "qa"):\n        return "allow", (f"{lead}',
     test_b13_named_terraform_dev_never_unattended),
    ("a fixed repo name selects an at entry", "crew_dispatch",
     '    if isinstance(source, str) and source.startswith("input:"):',
     "    if isinstance(source, str):", test_b7_a_fixed_repo_name_never_selects_an_at_entry),
    ("bare used when the line shows a value", "crew_dispatch",
     '        return f"workflow:{wf}@{value}", None',
     '        return f"workflow:{wf}", None', test_b8_bare_is_not_used_once_the_line_shows_a_value),
    ("guard_decision's tiered branch removed", "crew_config",
     '    elif policy == "tiered":\n        decision, reason = _tiered_decision(name, marker)\n',
     "", _decision_row),
    ("_RATCHETED back on guard_policy_rank", "crew_config",
     "        crew_state.guard_tiers(_name)[2],\n        crew_state.guard_tiers(_name)[1],",
     "        crew_state.guard_policy_rank,\n        crew_state.normalise_guard_policy,",
     _note_row),
    ("the flag is False when its read raises", "cloud_guard",
     "    except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001 - fail closed: any failure reads as unknown/judged\n        return True",
     "    except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001 - fail closed: any failure reads as unknown/judged\n        return False",
     test_b12_a_raising_flag_read_still_judges),
    ("a missing root falls back to resolve(target, None)", "crew_dispatch",
     '    if not isinstance(root, str) or not root:\n        return "unknown", target, "no-root"',
     '    if False:\n        return "unknown", target, "no-root"',
     lambda t, m: test_b16_no_root_is_unknown_and_reads_no_map(t, m, {})),
    ("evaluate does not set the root", "cloud_guard",
     'envs["tiered"], envs["root"] = _deploy_tiered(root), root',
     'envs["tiered"] = _deploy_tiered(root)',
     lambda t, m: test_a1_machine_dev_qa_no_environments_block(t, m, "dev", RUN)),
    ("the flag read from the machine layer", "cloud_guard",
     'return row["effective"] == "tiered" or',
     'return row["global"] == "tiered" or',
     lambda t, m: test_b14_balanced_in_the_machine_layer_only(t, m, "standard")),
    ("the ratchet takes the higher layer", "crew_guards",
     "    return tiers[min(rank(repo_value), rank(global_value))]",
     "    return tiers[max(rank(repo_value), rank(global_value))]",
     lambda t, m: test_b15_balanced_in_the_repo_layer_only(t, m, _layer(None, _dev()))),
)


@pytest.mark.parametrize("label,module,old,new,row", SABOTAGE, ids=[s[0] for s in SABOTAGE])
def test_a_weakened_rule_turns_a_row_red(tmp_path, monkeypatch, label, module, old, new, row):
    row(tmp_path / "green", monkeypatch)  # green before the mutation
    with _mutated(module, old, new):
        with pytest.raises(AssertionError) as red:
            row(tmp_path / "red", monkeypatch)
    # Shown by `pytest -rP`: which check went red, and why.
    where, why = red.traceback[-1], (str(red.value).splitlines() or ["(no message)"])[0]
    print(f"RED [{label}] {where.name}:{where.lineno + 1}: {why}")
    row(tmp_path / "again", monkeypatch)  # and green again after it, label: label
