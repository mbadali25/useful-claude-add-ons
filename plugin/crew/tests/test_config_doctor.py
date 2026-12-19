"""crew_config_doctor: the read-only config report. Fixtures are throwaway tmp
files; nothing here reads or writes a real ~/.claude or a real .crew."""

import copy
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_config
import crew_config_doctor as doctor
import crew_dropped
import crew_keys
import crew_protected
import crew_state

SENTINEL = "SENTINEL-VALUE-123"


def _write(path, data):
    text = data if isinstance(data, str) else json.dumps(data)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return str(path)


def _sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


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


@pytest.mark.parametrize("layer, cfg", [
    ("repo", {}), ("repo", {"mode": None}), ("repo", {"mode": "guided"}),
    ("machine", {"mode": "guided"}), ("machine", {"mode": "directive"}),
])
def test_mode_valid_for_layer_is_clean(layer, cfg):
    if layer == "repo":
        cfg = {"schema": _repo()["schema"], **cfg}
    assert doctor.diagnose_layer(layer, cfg) == []


@pytest.mark.parametrize("layer, value", [
    ("repo", "directive"), ("repo", "junk"), ("repo", ["guided"]),
    ("repo", {"nested": True}), ("machine", None), ("machine", "junk"),
    ("machine", []), ("machine", {"nested": True}),
])
def test_invalid_mode_is_report_only(layer, value):
    row = _action(layer, {"mode": value}, "mode")
    assert (row["kind"], row["action"]) == ("invalid-value", doctor.REPORT_ONLY)
    assert row["allowed"] == (["null", "guided"] if layer == "repo" else ["guided", "directive"])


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
                if (layer, key, value) == ("repo", "mode", "directive"):
                    assert len(bad) == 1 and bad[0]["action"] == doctor.REPORT_ONLY
                else:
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


def test_unregistered_key_is_report_only_and_block_is_named_once():
    cfg = _repo()
    cfg["zzTypo"] = {"a": 1, "b": 2}
    rows = _find(doctor.diagnose_layer("repo", cfg), "zzTypo")
    assert len(rows) == 1 and rows[0]["kind"] == "unregistered"
    assert rows[0]["action"] == doctor.REPORT_ONLY
    assert "nothing will remove it" in rows[0]["detail"]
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
        assert [r["kind"] for r in rows] == ["unregistered"]  # control: not protected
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


def test_trust_roots_cover_every_root_the_comparator_protects():
    roots = set(doctor.protected_roots())
    wanted = set(crew_protected.PROTECTED) | set(crew_protected.LEAVES)
    wanted |= set(crew_protected.RECEIPT_BOUND)
    for root in sorted(wanted):
        assert root in roots or any(root.startswith(r + ".") for r in roots), root


def test_dropped_key_under_a_protected_root_is_never_would_remove(monkeypatch):
    table = dict(crew_dropped.DROPPED)
    table["approvals.old"] = (None, "x")
    monkeypatch.setattr(crew_dropped, "DROPPED", table)
    row = _action("repo", _set(_repo(), "approvals.old", None), "approvals.old")
    assert row["kind"] == "obsolete" and row["action"] == doctor.REPORT_ONLY


# --- files, exit codes, output -----------------------------------------------

def _git_init(path):
    if not (path / ".git").exists():
        subprocess.run(["git", "init", "-q", str(path)], check=True, stdin=subprocess.DEVNULL,
                       capture_output=True)


def _run(tmp_path, repo, machine, *extra):
    repo_dir = tmp_path / "repo"
    (repo_dir / ".crew").mkdir(parents=True, exist_ok=True)
    _git_init(repo_dir)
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
    assert last.startswith("crew ") and "2 config findings (0 removable, 1 need the owner, " \
        "1 report-only) - nothing was changed" in last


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
    before = {p: _sha256(p) for p in (rf, mf)}
    mtimes = {p: os.stat(p).st_mtime_ns for p in (rf, mf)}
    doctor.main(argv)
    doctor.main(argv + ["--json"])
    after = {p: _sha256(p) for p in (rf, mf)}
    assert before == after
    assert mtimes == {p: os.stat(p).st_mtime_ns for p in (rf, mf)}
    assert sorted(os.listdir(tmp_path / "repo" / ".crew")) == ["config.json"]


# --- review round: tombstones only are removable -----------------------------

READ_BUT_UNREGISTERED = ["docs.diagramsDir", "webtest.storageState", "coord.remote",
                         "change.actions", "context.tempDir", "dev.order"]


@pytest.mark.parametrize("key", READ_BUT_UNREGISTERED)
def test_keys_crew_reads_today_are_never_would_remove(key):
    rows = doctor.diagnose_layer("repo", _set(_repo(), key, SENTINEL))
    assert all(r["action"] != doctor.WOULD_REMOVE for r in rows), rows


def _scan_config_reads():
    """Dotted keys that crew's scripts read from a config dict, found by regex:
    `x.get("root").get("leaf")`, `["root"]["leaf"]`, `<root>.get("leaf")` where the
    variable is named like a registered root, and dotted string literals under a
    registered root. It cannot see keys built at run time, read through a helper
    with a variable name, or read from a dict named otherwise."""
    roots = ({k.split(".")[0] for k in crew_keys.KEY_META}
             | {k.split(".")[0] for k in crew_dropped.DROPPED})
    scripts = os.path.dirname(doctor.__file__)
    chain = re.compile(r'\.get\(\s*"(\w+)"\s*(?:,\s*\{\}\s*)?\)\s*\.get\(\s*"(\w+)"')
    sub = re.compile(r'\["(\w+)"\]\s*\[\s*"(\w+)"\s*\]')
    var = re.compile(r'\b(\w+)\.get\(\s*"(\w+)"')
    dotted = re.compile(r'"([a-z][A-Za-z]*(?:\.[A-Za-z]+)+)"')
    skip = {"json", "md", "txt", "sh", "exe", "log", "py", "com", "lock", "yml", "yaml", "ps1"}
    found = set(READ_BUT_UNREGISTERED)
    for name in sorted(os.listdir(scripts)):
        if not name.endswith(".py") or name == "crew_config_doctor.py":
            continue
        with open(os.path.join(scripts, name), encoding="utf-8") as fh:
            text = fh.read()
        for a, b in chain.findall(text) + sub.findall(text) + var.findall(text):
            if a in roots:
                found.add(f"{a}.{b}")
        for d in dotted.findall(text):
            if d.split(".")[0] in roots and d.split(".")[-1] not in skip:
                found.add(d)
    return sorted(found)


def test_no_key_the_code_reads_is_ever_would_remove(capsys):
    found = _scan_config_reads()
    assert len(found) > 100
    unregistered = []
    for dotted in found:
        for layer in ("repo", "machine"):
            rows = doctor.diagnose_layer(layer, _set({}, dotted, SENTINEL))
            for row in rows:
                if row["action"] == doctor.WOULD_REMOVE:
                    assert row["kind"] == "obsolete", (dotted, row)
                    assert crew_dropped.DROPPED.get(row["key"]) is not None, (dotted, row)
        if dotted not in crew_keys.KEY_META and not any(
                dotted == d or dotted.startswith(d + ".") for d in crew_dropped.DROPPED) \
                and not any(dotted.startswith(k + ".") for k in crew_keys.KEY_META):
            unregistered.append(dotted)
    with capsys.disabled():
        print("\nread-but-unregistered keys (registry follow-up):", ", ".join(unregistered))


def test_only_a_tombstone_at_its_default_is_would_remove():
    for layer, base in (("repo", _repo()), ("machine", _machine())):
        for name, (default, _) in crew_dropped.DROPPED.items():
            rows = doctor.diagnose_layer(layer, _set(copy.deepcopy(base), name, default))
            assert all(r["action"] != doctor.WOULD_REMOVE or r["kind"] == "obsolete"
                       for r in rows), (name, rows)


# --- review round: location, worktree, repeated keys ---------------------------

def test_run_from_a_subdirectory_finds_the_repo_config(tmp_path, capsys):
    cfg = _set(_repo(), "pm.maxLines", 3)
    _, _, argv = _run(tmp_path, cfg, None, "--json")
    deep = tmp_path / "repo" / "sub" / "deep"
    deep.mkdir(parents=True)
    argv[argv.index("--repo") + 1] = str(deep)
    assert doctor.main(argv) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["layers"]["repo"] == "present" and data["total"] == 1


def test_outside_a_git_repo_is_could_not_tell_not_clean(tmp_path, capsys, monkeypatch):
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    assert doctor.main(["--repo", str(plain), "--global-file", str(tmp_path / "m.json")]) == 3
    out = capsys.readouterr().out
    assert "not inside a git repository" in out and "could not tell" in out


def test_linked_worktree_without_crew_dir_reports_inheritance(tmp_path, capsys):
    main = tmp_path / "main"
    main.mkdir()
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t")
    for args in (["init", "-q", str(main)],):
        subprocess.run(["git"] + args, check=True, capture_output=True, env=env)
    subprocess.run(["git", "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"],
                   check=True, capture_output=True, env=env)
    (main / ".crew").mkdir()
    _write(main / ".crew" / "config.json", _set(_repo(), "pm.maxLines", 3))
    work = tmp_path / "wt"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "-b", "b", str(work)],
                   check=True, capture_output=True, env=env)
    assert doctor.main(["--repo", str(work), "--global-file", str(tmp_path / "m.json"),
                        "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["inherited"] is True and "main checkout" in data["sourceNote"]
    own = doctor.main(["--repo", str(main), "--global-file", str(tmp_path / "m.json"), "--json"])
    assert own == 1 and json.loads(capsys.readouterr().out)["inherited"] is False


def test_repeated_key_in_one_object_is_could_not_tell(tmp_path, capsys):
    _, _, argv = _run(tmp_path, '{"schema": 8, "qa": {"provider": "auto", "provider": "x"}}',
                      None)
    assert doctor.main(argv) == 3
    out = capsys.readouterr().out
    assert "repeats a key" in out and "x" not in out.split("repeats a key")[1].splitlines()[0]


# --- CLDDEV-180 slice 2b: hostile inputs keep the exit-3 contract ----------------

_DOCTOR = pathlib.Path(__file__).resolve().parents[1] / "hooks" / "scripts" / "crew_config_doctor.py"


def test_deep_array_is_could_not_tell(tmp_path, capsys):
    """T1: 100,000 `[` is exit 3 ("could not tell"), never a RecursionError traceback."""
    _, _, argv = _run(tmp_path, "[" * 100_000, None, "--json")
    assert doctor.main(argv) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["layers"]["repo"] == "unreadable" and report["exit"] == 3
    assert "nested too deeply" in report["findings"][0]["detail"]
    proc = subprocess.run([sys.executable, "-B", str(_DOCTOR)] + argv,
                          capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
    assert proc.returncode == 3 and "Traceback" not in proc.stderr, proc.stderr[-400:]


def test_deep_objects_is_walked_or_could_not_tell(tmp_path, capsys):
    """T2: 5,000 nested objects. Chosen: `_leaves` is iterative, so where json.load
    parses the file (it does on this Python) the walk finishes: exit 1 with an
    `unregistered` finding. Where json.load overflows instead, that is `unreadable`,
    exit 3. Never a traceback."""
    _, _, argv = _run(tmp_path, '{"a":' * 5000 + "1" + "}" * 5000, None, "--json")
    code = doctor.main(argv)
    report = json.loads(capsys.readouterr().out)
    if report["layers"]["repo"] == "unreadable":
        assert code == 3
    else:
        assert code == 1 and any(f["kind"] == "unregistered" for f in report["findings"])


def test_leaves_walks_a_deep_dict_without_recursing():
    node = {"x": 1}
    for _ in range(5000):
        node = {"a": node}
    leaves = doctor._leaves(node)  # pylint: disable=protected-access
    assert len(leaves) == 1
    parts, value = leaves[0]
    assert len(parts) == 5001 and parts[-1] == "x" and value == 1


def test_leaves_keeps_depth_first_order():
    tree = {"a": {"b": 1, "c": {"d": 2}}, "e": 3, "f": {}, "g": {"h": 4}}
    assert [p for p, _ in doctor._leaves(tree)] == [  # pylint: disable=protected-access
        ("a", "b"), ("a", "c", "d"), ("e",), ("f",), ("g", "h")]


@pytest.mark.parametrize("bad", ['"9"', "9.0", "true", "null"])
def test_odd_schema_values_are_exit_3(tmp_path, capsys, bad):
    """T3: a `schema` that is not an integer cannot be called newer or older."""
    _, _, argv = _run(tmp_path, '{"schema": %s}' % bad, None, "--json")
    assert doctor.main(argv) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["exit"] == 3 and report["schemaUnreadable"] is True
    assert any(f["kind"] == "schema" and f.get("unreadableSchema") for f in report["findings"])


def test_flat_key_named_like_dropped_is_not_would_remove():
    """T4: `"autopilot.ciTimeoutMinutes"` as ONE key is not the nested tombstone."""
    findings = [f for f in doctor.diagnose_layer("repo", {"autopilot.ciTimeoutMinutes": 60})
                if f["kind"] != "schema"]
    assert findings and not any(f["action"] == doctor.WOULD_REMOVE for f in findings)
    assert all(f["kind"] == "unregistered" and f["action"] == doctor.REPORT_ONLY
               for f in findings)


def test_nested_dropped_key_is_still_would_remove():
    """T5: the real nested tombstone at its default stays removable."""
    row = _action("repo", _set(_repo(), "autopilot.ciTimeoutMinutes", 60),
                  "autopilot.ciTimeoutMinutes")
    assert row["action"] == doctor.WOULD_REMOVE


def test_doctor_has_no_line_over_100_characters():
    for number, line in enumerate(_DOCTOR.read_text(encoding="utf-8").splitlines(), 1):
        assert len(line) <= 100, f"{_DOCTOR.name}:{number}"
