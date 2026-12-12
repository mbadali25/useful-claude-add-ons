"""crew_config_doctor: the read-only config report. Fixtures are throwaway tmp
files; nothing here reads or writes a real ~/.claude or a real .crew."""

import copy
import hashlib
import json
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_config
import crew_config_doctor as doctor
import crew_dropped
import crew_keys
import crew_state

SENTINEL = "SENTINEL-VALUE-123"


def _write(path, data):
    text = data if isinstance(data, str) else json.dumps(data)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return str(path)


def _set(cfg, dotted, value):
    parts = dotted.split(".")
    node = cfg
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value
    return cfg


def _repo():
    return copy.deepcopy(crew_config.default_config())


def _machine():
    return copy.deepcopy(crew_config.default_global_config())


def _find(findings, key):
    return [f for f in findings if f["key"] == key]


def _action(layer, cfg, key):
    rows = _find(doctor.diagnose_layer(layer, cfg), key)
    assert len(rows) == 1, rows
    return rows[0]


# --- must-not-flag -----------------------------------------------------------

def test_default_layers_are_clean():
    assert doctor.diagnose_layer("repo", _repo()) == []
    assert doctor.diagnose_layer("machine", _machine()) == []


def test_every_registry_key_at_a_valid_value_is_clean():
    for key, row in crew_keys.KEY_META.items():
        if row["kind"] not in ("tuple", "ratchet"):
            continue
        values = crew_keys.values_of(key)
        if not values:
            continue
        for value in values:
            if isinstance(value, (list, dict)):
                continue
            for layer in ("repo", "machine"):
                if layer == "machine" and not crew_config.is_global_path(key):
                    continue
                if layer == "repo" and crew_keys.layer_of(key) == "machine-only":
                    continue
                cfg = _set({}, key, [value] if row["type"] == "list of" else value)
                bad = [f for f in doctor.diagnose_layer(layer, cfg)
                       if f["kind"] == "invalid-value" and f["key"] == key]
                assert not bad, (layer, key, bad)


def test_platform_runtime_keys_are_not_flagged():
    cfg = _repo()
    cfg["platform"] = {"os": "windows", "somethingNew": "x"}
    assert doctor.diagnose_layer("repo", cfg) == []


def test_coming_key_is_pending_not_unknown():
    cfg = _set(_repo(), "coord.ttlMinutes", 30)
    row = _action("repo", cfg, "coord.ttlMinutes")
    assert row["kind"] == "pending" and row["action"] == doctor.REPORT_ONLY


# --- must-report, per kind ---------------------------------------------------

def test_obsolete_at_default_would_remove():
    name, (default, _) = next(iter(crew_dropped.DROPPED.items()))
    row = _action("repo", _set(_repo(), name, default), name)
    assert (row["kind"], row["action"]) == ("obsolete", doctor.WOULD_REMOVE)
    assert "old default" in row["detail"]


def test_obsolete_non_default_needs_owner_and_narrowed_is_flagged():
    cfg = _set(_repo(), "pm.maxLines", 999)
    row = _action("repo", cfg, "pm.maxLines")
    assert (row["kind"], row["action"]) == ("obsolete", doctor.NEEDS_OWNER)
    assert "non-default" in row["detail"] and not row.get("narrowed")
    narrowed = _action("repo", _set(_repo(), "emergency.ttlMinutes", 5), "emergency.ttlMinutes")
    assert narrowed["narrowed"] is True and "restrict" in narrowed["detail"]


def test_machine_shell_route_default_is_the_machine_one():
    cfg = _set(_machine(), "shellRoute.mode", "auto")
    row = _action("machine", cfg, "shellRoute.mode")
    assert row["action"] == doctor.WOULD_REMOVE


def test_unknown_key_would_remove_and_block_is_named_once():
    cfg = _repo()
    cfg["zzTypo"] = {"a": 1, "b": 2}
    rows = _find(doctor.diagnose_layer("repo", cfg), "zzTypo")
    assert len(rows) == 1 and rows[0]["kind"] == "unknown"
    assert rows[0]["action"] == doctor.WOULD_REMOVE
    assert not _find(doctor.diagnose_layer("repo", cfg), "zzTypo.a")


def test_wrong_layer_machine_file_holding_a_repo_key():
    key = next(k for k in crew_keys.KEY_META
               if k != "schema" and not crew_config.is_global_path(k))
    row = _action("machine", _set(_machine(), key, "x"), key)
    assert row["kind"] == "wrong-layer"


def test_wrong_layer_repo_file_holding_a_machine_only_key():
    cfg = _set(_repo(), "notify.tokenEnv", SENTINEL)
    row = _action("repo", cfg, "notify.tokenEnv")
    assert row["kind"] == "wrong-layer" and row["action"] == doctor.REPORT_ONLY


def test_invalid_value_names_key_and_allowed_set_not_the_value():
    cfg = _set(_repo(), "qa.provider", SENTINEL)
    row = _action("repo", cfg, "qa.provider")
    assert row["kind"] == "invalid-value"
    assert "claude" in row["detail"] and SENTINEL not in json.dumps(row)


def test_schema_below_current():
    cfg = _repo()
    cfg["schema"] = crew_state.SCHEMA_CURRENT - 1
    row = _action("repo", cfg, "schema")
    assert row["kind"] == "schema" and "/crew:migrate" in row["detail"]


def test_schema_newer_than_plugin():
    cfg = _repo()
    cfg["schema"] = crew_state.SCHEMA_CURRENT + 1
    row = _action("repo", cfg, "schema")
    assert "newer schema: nothing will be rewritten" in row["detail"] and row["newer"]


# --- report-only under protected roots ---------------------------------------

# Keys that are genuinely unknown, so each MUST produce a finding, and only a report-only one.
PROTECTED_UNKNOWN = ["guards.zzUnknownGuard", "humanOnly.zzUnknown", "autopilot.sleep.zz",
                     "production.zzNew", "scope.zzNew", "environments.zzNew", "zzTop.child"]
# Known or open-table keys under a protected root: whatever is reported is never removable.
PROTECTED_KNOWN = ["humanOnly.approve", "scope.allowCliApproval", "guards.git.allow",
                   "approvals.run.zzNew", "environments.prodUnattended"]


@pytest.mark.parametrize("key", PROTECTED_UNKNOWN)
def test_unknown_key_under_protected_root_is_report_only(key):
    rows = doctor.diagnose_layer("repo", _set(_repo(), key, SENTINEL))
    assert rows, key
    if key.startswith("zzTop"):
        assert [r["action"] for r in rows] == [doctor.WOULD_REMOVE]  # control: not protected
        return
    assert {r["action"] for r in rows} == {doctor.REPORT_ONLY}, rows


@pytest.mark.parametrize("key", PROTECTED_KNOWN)
def test_known_protected_key_is_never_would_remove(key):
    for layer, base in (("repo", _repo()), ("machine", _machine())):
        for value in (SENTINEL, 12345, ["x"]):
            for row in doctor.diagnose_layer(layer, _set(base, key, value)):
                assert row["action"] == doctor.REPORT_ONLY, row


def test_protected_roots_are_derived_not_hard_coded():
    roots = doctor.protected_roots()
    for needed in ("humanOnly.approve", "scope.allowCliApproval", "guards.git.allow",
                   "approvals", "environments.prodUnattended"):
        assert needed in roots, needed
    assert doctor.is_protected("approvals.run.anything")
    assert not doctor.is_protected("qa.provider")


def test_dropped_key_under_a_protected_root_is_never_would_remove(monkeypatch):
    table = dict(crew_dropped.DROPPED)
    table["approvals.old"] = (None, "x")
    monkeypatch.setattr(crew_dropped, "DROPPED", table)
    row = _action("repo", _set(_repo(), "approvals.old", None), "approvals.old")
    assert row["kind"] == "obsolete" and row["action"] == doctor.REPORT_ONLY


# --- files, exit codes, output -----------------------------------------------

def _run(tmp_path, repo, machine, *extra):
    repo_dir = tmp_path / "repo"
    (repo_dir / ".crew").mkdir(parents=True, exist_ok=True)
    rf = _write(repo_dir / ".crew" / "config.json", repo) if repo is not None else None
    if repo is None and (repo_dir / ".crew" / "config.json").exists():
        os.remove(repo_dir / ".crew" / "config.json")
    mf = str(tmp_path / "machine.json")
    if machine is not None:
        _write(mf, machine)
    return rf, mf, list(extra) + ["--repo", str(repo_dir), "--global-file", mf]


def test_clean_run_exit_0_and_absent_layers_are_not_errors(tmp_path, capsys):
    _, _, argv = _run(tmp_path, None, None)
    assert doctor.main(argv) == 0
    out = capsys.readouterr().out
    assert "absent" in out and out.strip().endswith("nothing was changed")
    assert "0 config findings" in out


def test_findings_exit_1_and_summary_line_shape(tmp_path, capsys):
    cfg = _set(_set(_repo(), "pm.maxLines", 3), "zzTypo", 1)
    _, _, argv = _run(tmp_path, cfg, _machine())
    assert doctor.main(argv) == 1
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last.startswith("crew ") and "2 config findings (1 removable, 1 need the owner, " \
        "0 report-only) - nothing was changed" in last


def test_unreadable_file_is_could_not_tell_exit_3(tmp_path, capsys):
    _, _, argv = _run(tmp_path, "{not json", _machine())
    assert doctor.main(argv) == 3
    out = capsys.readouterr().out
    assert "could not tell" in out and "unreadable" in out


def test_unreadable_machine_file_exit_3_even_with_clean_repo(tmp_path):
    _, _, argv = _run(tmp_path, _repo(), "[1, 2]")
    assert doctor.main(argv) == 3


def test_json_output_has_no_values_and_is_valid(tmp_path, capsys):
    cfg = _set(_set(_repo(), "qa.provider", SENTINEL), "zzTypo", SENTINEL)
    _set(cfg, "pm.maxLines", SENTINEL)
    _set(cfg, "approvals.run.zz", SENTINEL)
    machine = _set(_machine(), "zzOther", SENTINEL)
    _, _, argv = _run(tmp_path, cfg, machine, "--json")
    assert doctor.main(argv) == 1
    out = capsys.readouterr().out
    assert SENTINEL not in out
    data = json.loads(out)
    assert data["changed"] is False and data["total"] == len(data["findings"])


def test_text_output_has_no_values(tmp_path, capsys):
    cfg = _set(_set(_repo(), "qa.provider", SENTINEL), "zzTypo", SENTINEL)
    _set(cfg, "notify.tokenEnv", SENTINEL)
    _, _, argv = _run(tmp_path, cfg, _set(_machine(), "pm.mode", SENTINEL))
    doctor.main(argv)
    assert SENTINEL not in capsys.readouterr().out


def test_newer_schema_flag_in_report(tmp_path, capsys):
    cfg = _repo()
    cfg["schema"] = crew_state.SCHEMA_CURRENT + 5
    _, _, argv = _run(tmp_path, cfg, None, "--json")
    assert doctor.main(argv) == 1
    assert json.loads(capsys.readouterr().out)["newerSchema"] is True


def test_files_are_byte_identical_after_a_run(tmp_path):
    cfg = _set(_set(_repo(), "pm.maxLines", 3), "zzTypo", SENTINEL)
    rf, mf, argv = _run(tmp_path, cfg, _set(_machine(), "zzOther", 1))
    before = {p: hashlib.sha256(open(p, "rb").read()).hexdigest() for p in (rf, mf)}
    mtimes = {p: os.stat(p).st_mtime_ns for p in (rf, mf)}
    doctor.main(argv)
    doctor.main(argv + ["--json"])
    after = {p: hashlib.sha256(open(p, "rb").read()).hexdigest() for p in (rf, mf)}
    assert before == after
    assert mtimes == {p: os.stat(p).st_mtime_ns for p in (rf, mf)}
    assert sorted(os.listdir(tmp_path / "repo" / ".crew")) == ["config.json"]
