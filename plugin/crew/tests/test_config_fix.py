"""crew_config_fix (`crew_config_doctor.py --apply`): the write step. It removes a
tombstoned key (crew_dropped.DROPPED) holding its old default, after a backup,
and nothing else. Fixtures are throwaway tmp files and a tmp git repo; nothing
here reads or writes a real ~/.claude or a real .crew."""

import copy
import glob
import hashlib
import json
import os
import stat
import pathlib
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_config
import crew_config_doctor as doctor
import crew_config_fix as fix
import crew_confirm_config
import crew_dropped
import crew_gitallow
import crew_migrate
import crew_state

SENTINEL = "SENTINEL-VALUE-123"
# One tombstoned key per shape: nested, a whole-block sibling set, a top-level one.
TOMBS = {"graph.tool": "graphify", "pm.mode": "adaptive", "autopilot.ciTimeoutMinutes": 60,
         "tier": 0}
MACHINE_TOMBS = {"shellRoute.mode": "auto", "memory.inject": True}


@pytest.fixture(autouse=True)
def _never_the_real_machine_file(tmp_path_factory, monkeypatch):
    """A run that forgets `--global-file` must hit a trap path, not ~/.claude."""
    trap = tmp_path_factory.mktemp("trap") / "config.json"
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(trap))
    return trap


def _set(cfg, dotted, value):
    node = cfg
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value
    return cfg


def _repo(**tombs):
    cfg = copy.deepcopy(crew_config.default_config())
    for key, value in (tombs or TOMBS).items():
        _set(cfg, key, value)
    return cfg


def _machine(**tombs):
    cfg = copy.deepcopy(crew_config.default_global_config())
    for key, value in (tombs or MACHINE_TOMBS).items():
        _set(cfg, key, value)
    return cfg


def _bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def _put(path, cfg, newline="\n", indent=2, bom=False):
    data = json.dumps(cfg, indent=indent, ensure_ascii=False) + "\n"
    raw = data.replace("\n", newline).encode("utf-8")
    with open(path, "wb") as handle:
        handle.write((b"\xef\xbb\xbf" + raw) if bom else raw)
    return str(path)


def _load(path):
    with open(path, encoding="utf-8-sig") as handle:
        return json.load(handle)


def _leaf_set(cfg):
    return dict(doctor._leaves(cfg))  # pylint: disable=protected-access


def _git_init(path):
    path.mkdir(parents=True, exist_ok=True)
    if not (path / ".git").exists():
        subprocess.run(["git", "init", "-q", str(path)], check=True, stdin=subprocess.DEVNULL,
                       capture_output=True)


def _setup(tmp_path, repo, machine):
    repo_dir = tmp_path / "repo"
    _git_init(repo_dir)
    (repo_dir / ".crew").mkdir(exist_ok=True)
    rf = str(repo_dir / ".crew" / "config.json")
    mf = str(tmp_path / "machine" / "config.json")
    os.makedirs(os.path.dirname(mf), exist_ok=True)
    if repo is not None:
        _put(rf, repo)
    if machine is not None:
        _put(mf, machine)
    return str(repo_dir), rf, mf


def _backups(path):
    return sorted(p for p in glob.glob(path + ".bak-*") if not p.endswith(".report.json"))


def _apply(repo_dir, mf, *extra):
    return doctor.main(["--repo", repo_dir, "--global-file", mf, "--apply", *extra])


# --- must-fix ------------------------------------------------------------------

def test_tombstoned_keys_at_their_default_are_removed_with_a_backup(tmp_path, capsys):
    repo_dir, rf, mf = _setup(tmp_path, _repo(), _machine())
    before_repo, before_machine = _bytes(rf), _bytes(mf)
    assert _apply(repo_dir, mf, "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "apply" and report["exit"] == 0
    by_layer = {item["layer"]: item for item in report["layers"]}
    assert set(by_layer["repo"]["removed"]) == set(TOMBS)
    assert set(by_layer["machine"]["removed"]) == set(MACHINE_TOMBS)
    for path, original, removed in ((rf, before_repo, TOMBS), (mf, before_machine, MACHINE_TOMBS)):
        now = _load(path)
        for key in removed:
            node = now
            for part in key.split("."):
                node = node.get(part, "<gone>") if isinstance(node, dict) else "<gone>"
            assert node == "<gone>", key
        (backup,) = _backups(path)
        assert _bytes(backup) == original  # the copy is the file as it was, byte for byte
        assert os.path.exists(backup + ".report.json")
    # Every other leaf is exactly what it was.
    for path, original in ((rf, before_repo), (mf, before_machine)):
        old = _leaf_set(json.loads(original))
        new = _leaf_set(_load(path))
        assert {k: v for k, v in old.items() if k in new} == new
        assert all(".".join(k) in {**TOMBS, **MACHINE_TOMBS} or k in new for k in old)
    assert doctor.diagnose_layer("repo", _load(rf)) == []
    assert doctor.diagnose_layer("machine", _load(mf)) == []


def test_a_block_left_empty_by_the_removal_goes_too_but_a_prior_empty_one_stays(tmp_path):
    cfg = _repo()
    cfg["obsidian"] = {"columns": {"backlog": "Backlog", "done": "Done"}}
    cfg["tiers"] = {}  # was empty before, is protected: untouched
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    assert _apply(repo_dir, mf) == 0
    now = _load(rf)
    assert "obsidian" not in now and now["tiers"] == {}


def test_report_file_has_names_not_values(tmp_path):
    cfg = _repo()
    _set(cfg, "docs.diagramsDir", SENTINEL)  # kept, unregistered: its value must not leak
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    assert _apply(repo_dir, mf) == 0
    (backup,) = _backups(rf)
    with open(backup + ".report.json", encoding="utf-8") as fh:
        body = fh.read()
    data = json.loads(body)
    assert data["valuesIncluded"] is False and any(k.startswith("docs") for k in data["keptUnknown"])
    assert SENTINEL not in body
    assert data["removed"] == sorted(TOMBS)


def test_text_and_json_output_never_print_a_value(tmp_path, capsys):
    cfg = _repo()
    _set(cfg, "graph.tool", SENTINEL)  # non-default tombstone: kept, needs the owner
    _set(cfg, "docs.diagramsDir", SENTINEL)
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    for extra in ((), ("--json",)):
        assert _apply(repo_dir, mf, *extra) == 0
        assert SENTINEL not in capsys.readouterr().out
    assert SENTINEL in _bytes(rf).decode()


# --- must-not-touch -------------------------------------------------------------

def test_tombstone_with_a_non_default_value_is_kept_and_needs_the_owner(tmp_path, capsys):
    cfg = _repo(**{"graph.tool": "something-else", "pm.mode": "adaptive"})
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    assert _apply(repo_dir, mf, "--json") == 0
    now = _load(rf)
    assert now["graph"]["tool"] == "something-else"
    assert "mode" not in now["pm"]
    repo = {i["layer"]: i for i in json.loads(capsys.readouterr().out)["layers"]}["repo"]
    assert repo["needsOwner"] == ["graph.tool"] and repo["removed"] == ["pm.mode"]


def test_a_value_equal_in_python_but_not_in_json_is_not_the_default(tmp_path):
    # `0 == False` and `60 == 60.0` in Python; neither is the key's old default.
    cfg = _repo(**{"autopilot.ciTimeoutMinutes": 60.0, "graph.enabled": 1,
                   "graph.commitHook": 0})
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    before = _bytes(rf)
    assert _apply(repo_dir, mf) == 0
    assert _bytes(rf) == before and not _backups(rf)


PROTECTED_KEYS = {"scope.allowCliApproval": True, "humanOnly.something": "x",
                  "guards.git.allow": ["push"], "approvals.run.anything": {"a": 1},
                  "environments.prodUnattended": "on", "production.level": "high"}


@pytest.mark.parametrize("key", sorted(PROTECTED_KEYS))
def test_humanonly_and_trust_root_keys_are_never_modified(tmp_path, key):
    cfg = _set(copy.deepcopy(crew_config.default_config()), key, PROTECTED_KEYS[key])
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    before = _bytes(rf)
    assert _apply(repo_dir, mf) == 0
    assert _bytes(rf) == before and not _backups(rf)


def test_a_tombstone_under_a_protected_root_is_not_removed(tmp_path, monkeypatch):
    table = dict(crew_dropped.DROPPED)
    table["approvals.old"] = (None, "x")
    table["scope.oldThing"] = (False, "x")
    monkeypatch.setattr(crew_dropped, "DROPPED", table)
    cfg = _set(_set(_repo(), "approvals.old", None), "scope.oldThing", False)
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    assert _apply(repo_dir, mf) == 0
    now = _load(rf)
    assert "old" in now["approvals"] and now["scope"]["oldThing"] is False
    assert "tool" not in now["graph"]  # the unprotected tombstones still went


def test_removing_never_empties_a_protected_parent(tmp_path, monkeypatch):
    table = dict(crew_dropped.DROPPED)
    table["guards.git.old"] = (None, "x")
    monkeypatch.setattr(crew_dropped, "DROPPED", table)
    cfg = _set(copy.deepcopy(crew_config.default_config()), "guards.git.old", None)
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    before = _bytes(rf)
    assert _apply(repo_dir, mf) == 0
    assert _bytes(rf) == before


READ_BUT_UNREGISTERED = ("docs.diagramsDir", "webtest.storageState", "coord.remote",
                         "context.tempDir", "install.installPath", "guards.deployWorkflow")


@pytest.mark.parametrize("key", READ_BUT_UNREGISTERED)
def test_keys_crew_reads_that_the_registry_lacks_are_reported_never_removed(tmp_path, key,
                                                                           capsys):
    cfg = _set(copy.deepcopy(crew_config.default_config()), key, "kept-value")
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    before = _bytes(rf)
    assert _apply(repo_dir, mf, "--json") == 0
    assert _bytes(rf) == before and not _backups(rf)  # nothing to do: no write, no backup
    repo = {i["layer"]: i for i in json.loads(capsys.readouterr().out)["layers"]}["repo"]
    assert repo["status"] == fix.CLEAN
    assert any(k == key or key.startswith(k + ".") or k.startswith(key.split(".")[0])
               for k in repo["keptUnknown"] + repo["protectedKept"] + repo["otherKept"])


def test_unknown_key_beside_a_tombstone_survives_the_removal(tmp_path):
    cfg = _set(_repo(), "zzUnknownBlock.thing", {"a": 1})
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    assert _apply(repo_dir, mf) == 0
    now = _load(rf)
    assert now["zzUnknownBlock"] == {"thing": {"a": 1}}


def test_only_the_two_named_files_and_their_siblings_change(tmp_path):
    repo_dir, rf, mf = _setup(tmp_path, _repo(), _machine())
    other = tmp_path / "otherrepo" / ".crew"
    other.mkdir(parents=True)
    _put(other / "config.json", _repo())
    neighbour = os.path.join(os.path.dirname(rf), "crew.json")
    with open(neighbour, "w", encoding="utf-8") as handle:
        handle.write("{}")
    snap = {p: hashlib.sha256(_bytes(p)).hexdigest()
            for p in (str(other / "config.json"), neighbour)}
    assert _apply(repo_dir, mf) == 0
    assert snap == {p: hashlib.sha256(_bytes(p)).hexdigest() for p in snap}
    assert not os.path.exists(crew_config.GLOBAL_CONFIG_PATH)  # the trap was never touched


def test_no_tombstoned_key_is_a_ratchet_and_a_protected_one_is_kept(tmp_path):
    """The write step only ever removes DROPPED keys. A ratchet could loosen
    something if removed, so none is one. A DROPPED key under a protected root
    (today `autopilot.sleep.notifyHold`, under the unattended-cloud sleep
    root) is reported and kept, even at its old default."""
    import crew_keys  # pylint: disable=import-outside-toplevel
    for key in crew_dropped.DROPPED:
        row = crew_keys.KEY_META.get(key)
        assert row is None or row["kind"] != "ratchet", key
    protected = [k for k in crew_dropped.DROPPED if doctor.is_protected(k)]
    assert protected == ["autopilot.sleep.notifyHold"], protected
    cfg = _set(copy.deepcopy(crew_config.default_config()), "autopilot.sleep.notifyHold", None)
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    before = _bytes(rf)
    assert _apply(repo_dir, mf) == 0
    assert _bytes(rf) == before and not _backups(rf)


# --- must-warn --------------------------------------------------------------------

def test_a_newer_schema_is_warned_about_and_not_rewritten(tmp_path, capsys):
    cfg = _repo()
    cfg["schema"] = crew_state.SCHEMA_CURRENT + 1
    repo_dir, rf, mf = _setup(tmp_path, cfg, _machine())
    before = _bytes(rf)
    assert _apply(repo_dir, mf, "--json") == 1
    assert _bytes(rf) == before and not _backups(rf)
    layers = {i["layer"]: i for i in json.loads(capsys.readouterr().out)["layers"]}
    assert layers["repo"]["status"] == fix.SKIP_NEWER and layers["repo"]["removed"] == []
    assert layers["machine"]["status"] == fix.WROTE  # a layer with no schema is its own file


def test_newer_schema_text_says_so(tmp_path, capsys):
    cfg = _repo()
    cfg["schema"] = crew_state.SCHEMA_CURRENT + 5
    repo_dir, _, mf = _setup(tmp_path, cfg, None)
    assert _apply(repo_dir, mf) == 1
    assert "newer than this crew: not rewritten" in capsys.readouterr().out


def test_unreadable_file_is_could_not_tell_and_nothing_is_written(tmp_path, capsys):
    repo_dir, rf, mf = _setup(tmp_path, None, _machine())
    with open(rf, "w", encoding="utf-8") as handle:
        handle.write("{ not json")
    before = _bytes(mf)
    assert _apply(repo_dir, mf) == 3
    assert "skipped-unreadable" in capsys.readouterr().out
    assert _bytes(rf) == b"{ not json"
    # The other layer is a different file: it is still fixed.
    assert _bytes(mf) != before


def test_outside_a_git_repo_the_repo_layer_is_skipped_not_guessed(tmp_path, monkeypatch, capsys):
    plain = tmp_path / "plain"
    (plain / ".crew").mkdir(parents=True)
    _put(plain / ".crew" / "config.json", _repo())
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    mf = str(tmp_path / "m.json")
    assert doctor.main(["--repo", str(plain), "--global-file", mf, "--apply"]) == 3
    assert "not inside a git repository" in capsys.readouterr().out
    assert not _backups(str(plain / ".crew" / "config.json"))


def test_a_linked_worktree_that_reads_the_main_checkouts_config_is_not_rewritten(tmp_path,
                                                                                 capsys):
    main = tmp_path / "main"
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t")
    _git_init(main)
    subprocess.run(["git", "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"],
                   check=True, capture_output=True, env=env)
    (main / ".crew").mkdir()
    cfg_path = _put(main / ".crew" / "config.json", _repo())
    work = tmp_path / "wt"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "-b", "b", str(work)],
                   check=True, capture_output=True, env=env)
    before = _bytes(cfg_path)
    assert doctor.main(["--repo", str(work), "--global-file", str(tmp_path / "m.json"),
                        "--apply"]) == 1
    assert "skipped-inherited" in capsys.readouterr().out
    assert _bytes(cfg_path) == before and not _backups(cfg_path)
    # From the main checkout itself the same file is fixed.
    assert doctor.main(["--repo", str(main), "--global-file", str(tmp_path / "m.json"),
                        "--apply"]) == 0
    assert _bytes(cfg_path) != before


def test_a_symlinked_config_is_not_replaced(tmp_path):
    repo_dir, rf, mf = _setup(tmp_path, None, None)
    target = tmp_path / "real.json"
    _put(target, _repo())
    try:
        os.symlink(target, rf)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks need privilege here")
    before = _bytes(str(target))
    assert _apply(repo_dir, mf) == 1
    assert os.path.islink(rf) and _bytes(str(target)) == before


# --- atomicity, idempotence, concurrency -------------------------------------------

def test_a_second_apply_changes_nothing(tmp_path, capsys):
    repo_dir, rf, mf = _setup(tmp_path, _repo(), _machine())
    assert _apply(repo_dir, mf) == 0
    after_repo, after_machine = _bytes(rf), _bytes(mf)
    backups = (_backups(rf), _backups(mf))
    capsys.readouterr()
    assert _apply(repo_dir, mf, "--json") == 0
    assert (_bytes(rf), _bytes(mf)) == (after_repo, after_machine)
    assert (_backups(rf), _backups(mf)) == backups  # no second backup either
    data = json.loads(capsys.readouterr().out)
    assert [i["status"] for i in data["layers"]] == [fix.CLEAN, fix.CLEAN]


def test_dry_run_writes_nothing_and_says_what_apply_would_do(tmp_path):
    repo_dir, rf, mf = _setup(tmp_path, _repo(), _machine())
    before = (_bytes(rf), _bytes(mf))
    report = fix.run(repo_dir, mf, apply=False)
    assert (_bytes(rf), _bytes(mf)) == before and not _backups(rf) and not _backups(mf)
    assert [i["status"] for i in report["layers"]] == [fix.WOULD_WRITE, fix.WOULD_WRITE]
    assert report["removedTotal"] == len(TOMBS) + len(MACHINE_TOMBS)
    assert "add --apply" in fix.render(report)


def test_report_mode_without_apply_is_unchanged_and_read_only(tmp_path, capsys):
    repo_dir, rf, mf = _setup(tmp_path, _repo(), _machine())
    before = (_bytes(rf), _bytes(mf))
    assert doctor.main(["--repo", repo_dir, "--global-file", mf]) == 1
    assert "nothing was changed" in capsys.readouterr().out
    assert (_bytes(rf), _bytes(mf)) == before and not _backups(rf)


def test_line_endings_bom_indent_and_mode_are_kept(tmp_path):
    repo_dir, rf, mf = _setup(tmp_path, None, None)
    _put(rf, _repo(), newline="\r\n", indent="\t", bom=True)
    if os.name != "nt":
        os.chmod(rf, 0o640)
    assert _apply(repo_dir, mf) == 0
    raw = _bytes(rf)
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")  # no bare LF mixed in
    assert b'\n\t"' in raw.replace(b"\r\n", b"\n")
    assert raw.endswith(b"\r\n")
    if os.name != "nt":
        assert (os.stat(rf).st_mode & 0o777) == 0o640
        assert (os.stat(_backups(rf)[0]).st_mode & 0o777) == 0o600
    assert "tool" not in _load(rf)["graph"]


def test_a_failed_write_leaves_the_file_untouched_and_no_stray_files(tmp_path, monkeypatch,
                                                                    capsys):
    repo_dir, rf, mf = _setup(tmp_path, _repo(), None)
    before = _bytes(rf)
    names = set(os.listdir(os.path.dirname(rf)))

    def boom(path, data, mode=None):
        raise OSError("disk full")
    monkeypatch.setattr(crew_migrate, "atomic_write", boom)
    assert _apply(repo_dir, mf) == 3
    assert "disk full" in capsys.readouterr().out
    assert _bytes(rf) == before
    assert set(os.listdir(os.path.dirname(rf))) == names  # the redundant backup is gone


def test_the_real_atomic_write_leaves_no_temp_file(tmp_path):
    repo_dir, rf, mf = _setup(tmp_path, _repo(), None)
    assert _apply(repo_dir, mf) == 0
    left = [n for n in os.listdir(os.path.dirname(rf)) if n.endswith(".tmp")]
    assert left == []


def _intruder(monkeypatch, path, times):
    """After the backup is made, another session rewrites `path`, `times` times."""
    real = fix._exclusive_copy  # pylint: disable=protected-access
    calls = {"n": 0}

    def wrapper(target, data, stamp):
        name = real(target, data, stamp)
        calls["n"] += 1
        if calls["n"] <= times:
            cfg = _load(target)
            cfg.setdefault("zzOther", {})[f"session{calls['n']}"] = True
            _put(target, cfg)
        return name
    monkeypatch.setattr(fix, "_exclusive_copy", wrapper)
    return calls


def test_a_concurrent_write_is_picked_up_by_one_re_read(tmp_path, monkeypatch):
    repo_dir, _, mf = _setup(tmp_path, None, _machine())
    _intruder(monkeypatch, mf, times=1)
    assert _apply(repo_dir, mf) == 0
    now = _load(mf)
    assert now["zzOther"] == {"session1": True}  # the other session's write survived
    assert "mode" not in now.get("shellRoute", {})  # and the tombstone is gone
    (backup,) = _backups(mf)  # only the backup of the bytes actually replaced remains
    assert _load(backup)["zzOther"] == {"session1": True}


def test_a_second_concurrent_write_gives_up_without_overwriting(tmp_path, monkeypatch, capsys):
    repo_dir, _, mf = _setup(tmp_path, None, _machine())
    _intruder(monkeypatch, mf, times=2)
    assert _apply(repo_dir, mf, "--json") == 1
    layer = {i["layer"]: i for i in json.loads(capsys.readouterr().out)["layers"]}["machine"]
    assert layer["status"] == fix.SKIP_CHANGED
    now = _load(mf)
    assert now["zzOther"] == {"session1": True, "session2": True}  # their last write stands
    assert now["shellRoute"]["mode"] == "auto"  # ours did not land
    assert _backups(mf) == []


def test_two_back_to_back_fixes_get_two_distinct_backups(tmp_path):
    repo_dir, rf, mf = _setup(tmp_path, _repo(), None)
    stamp = "20260101T000000Z"
    first = fix.run(repo_dir, mf, apply=True, stamp=stamp)
    _put(rf, _repo())
    second = fix.run(repo_dir, mf, apply=True, stamp=stamp)
    assert first["layers"][0]["backup"] != second["layers"][0]["backup"]
    assert len(_backups(rf)) == 2


# --- the doctor module itself stays a reader ------------------------------------------

def test_diagnose_never_writes_even_with_tombstones(tmp_path):
    _, rf, mf = _setup(tmp_path, _repo(), _machine())
    before = (_bytes(rf), _bytes(mf))
    doctor.diagnose(rf, mf)
    assert (_bytes(rf), _bytes(mf)) == before


# --- review defects (CLDDEV-180) ---------------------------------------------------

def test_a_protected_parent_left_empty_by_the_removal_is_not_a_failure(tmp_path, capsys):
    cfg = {"schema": crew_state.SCHEMA_CURRENT, "autopilot": {"ciTimeoutMinutes": 60}}
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    assert doctor.is_protected("autopilot")
    assert _apply(repo_dir, mf, "--json") == 0
    repo = {i["layer"]: i for i in json.loads(capsys.readouterr().out)["layers"]}["repo"]
    assert repo["status"] == fix.WROTE and repo["removed"] == ["autopilot.ciTimeoutMinutes"]
    assert json.loads(_bytes(rf).decode("utf-8")).get("autopilot") == {}


def test_the_self_check_still_catches_a_removal_that_took_something_else(monkeypatch):
    raw = json.dumps({"schema": crew_state.SCHEMA_CURRENT, "autopilot": {"ciTimeoutMinutes": 60},
                      "keep": {"a": 1}}).encode()
    real = fix._remove_key  # pylint: disable=protected-access

    def greedy(cfg, parts):
        real(cfg, parts)
        cfg.pop("keep", None)

    monkeypatch.setattr(fix, "_remove_key", greedy)
    with pytest.raises(fix._Internal):  # pylint: disable=protected-access
        fix._plan("repo", raw)  # pylint: disable=protected-access


def test_a_failed_backup_write_leaves_no_partial_backup(tmp_path, monkeypatch, capsys):
    repo_dir, rf, mf = _setup(tmp_path, _repo(), None)
    before = _bytes(rf)

    def boom(_fd):
        raise OSError("disk full")

    monkeypatch.setattr(fix.os, "fsync", boom)
    assert _apply(repo_dir, mf, "--json") == 3
    capsys.readouterr()
    assert _bytes(rf) == before
    assert not glob.glob(rf + ".bak-*")


def test_a_non_integer_schema_is_not_rewritten(tmp_path, capsys):
    cfg = _repo()
    cfg["schema"] = 9.0
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    before = _bytes(rf)
    assert _apply(repo_dir, mf, "--json") == 3
    repo = {i["layer"]: i for i in json.loads(capsys.readouterr().out)["layers"]}["repo"]
    assert repo["status"] == fix.SKIP_UNREADABLE and "schema" in repo["why"]
    assert _bytes(rf) == before and not _backups(rf)


@pytest.mark.skipif(os.name != "nt", reason="read-only files block os.replace on Windows only")
def test_atomic_write_leaves_no_temp_file_when_the_target_is_read_only(tmp_path):
    target = tmp_path / "config.json"
    target.write_bytes(b'{"a": 1}\n')
    os.chmod(target, stat.S_IREAD)
    try:
        with pytest.raises(OSError):
            crew_migrate.atomic_write(str(target), b'{"secret": "SENTINEL"}\n', stat.S_IREAD)
        assert not glob.glob(str(target) + ".*" + crew_migrate.TMP_SUFFIX)
        assert target.read_bytes() == b'{"a": 1}\n'
    finally:
        os.chmod(target, stat.S_IWRITE | stat.S_IREAD)


# --- CLDDEV-180 slice 2b: hostile inputs and the git-allow receipt ----------------

_DOCTOR = pathlib.Path(__file__).resolve().parents[1] / "hooks" / "scripts" / "crew_config_doctor.py"


def _siblings(path):
    """Every file beside `path` other than `path` itself (backups, temp files)."""
    here = pathlib.Path(path)
    return sorted(p.name for p in here.parent.iterdir() if p.name != here.name)


def test_apply_deep_json_is_exit_3_and_writes_nothing(tmp_path, capsys):
    """T6: 100,000 `[` through the CLI and `fix.run`: exit 3, bytes unchanged, no
    backup, no temp file, no traceback."""
    repo_dir, rf, mf = _setup(tmp_path, None, _machine())
    with open(rf, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("[" * 100_000)
    before, siblings = _bytes(rf), _siblings(rf)
    assert _apply(repo_dir, mf, "--json") == 3
    capsys.readouterr()
    report = fix.run(repo_dir, mf, apply=True)
    repo = {i["layer"]: i for i in report["layers"]}["repo"]
    assert report["exit"] == 3 and repo["status"] == fix.SKIP_UNREADABLE
    proc = subprocess.run([sys.executable, "-B", str(_DOCTOR), "--repo", repo_dir,
                           "--global-file", mf, "--apply"], capture_output=True, text=True,
                          check=False, stdin=subprocess.DEVNULL)
    assert proc.returncode == 3 and "Traceback" not in proc.stderr, proc.stderr[-400:]
    assert _bytes(rf) == before and not _backups(rf) and _siblings(rf) == siblings


def test_fix_layer_maps_a_recursion_error_to_could_not_tell(tmp_path, monkeypatch):
    """F1: the bytes re-read inside the write step can overflow too (belt and braces)."""
    _, rf, _ = _setup(tmp_path, _repo(), None)

    def boom(*_args, **_kwargs):
        raise RecursionError

    monkeypatch.setattr(fix, "_plan", boom)
    out = fix.fix_layer("repo", rf, True)
    assert out["status"] == fix.SKIP_UNREADABLE and not _backups(rf)


def test_flat_and_nested_tombstone_apply(tmp_path, capsys):
    """T7: both spellings of `autopilot.ciTimeoutMinutes` at 60. `--apply` exits 0, the
    nested key goes, the flat (unregistered) key is kept and listed, one backup, no
    KeyError. (The flat key is never deleted: it is not the tombstoned key.)"""
    cfg = _repo()
    cfg["autopilot.ciTimeoutMinutes"] = 60
    repo_dir, rf, mf = _setup(tmp_path, cfg, None)
    assert _apply(repo_dir, mf, "--json") == 0
    repo = {i["layer"]: i for i in json.loads(capsys.readouterr().out)["layers"]}["repo"]
    now = _load(rf)
    assert now["autopilot.ciTimeoutMinutes"] == 60
    assert "ciTimeoutMinutes" not in now.get("autopilot", {})
    assert "autopilot.ciTimeoutMinutes" in repo["keptUnknown"]
    assert "autopilot.ciTimeoutMinutes" in repo["removed"]
    assert len(_backups(rf)) == 1


def test_removable_is_deduplicated(monkeypatch):
    """T8: the same key reported twice is removed once."""
    cfg = _repo(**{"graph.tool": "graphify"})
    row = doctor.diagnose_layer("repo", cfg)
    twice = [f for f in row if f["key"] == "graph.tool"] * 2
    monkeypatch.setattr(doctor, "diagnose_layer", lambda *_a: twice)
    assert fix.removable("repo", cfg) == ["graph.tool"]


def test_remove_key_on_a_path_already_gone_is_a_no_op():
    cfg = {"a": {"b": 1}}
    fix._remove_key(cfg, ("a", "c"))  # pylint: disable=protected-access
    fix._remove_key(cfg, ("x", "y"))  # pylint: disable=protected-access
    assert cfg == {"a": {"b": 1}}


def _machine_with_switch(tmp_path, monkeypatch, confirmed=True):
    """A machine file holding a tombstone and `guards.git.allow: all`, plus a tmp git
    repo. Confirmed the real way (propose + two confirms), never a hand-written receipt."""
    home = tmp_path / "home"
    mf = home / ".claude" / "crew" / "config.json"
    mf.parent.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(mf))
    for name in ("CI", "CREW_UNATTENDED"):
        monkeypatch.delenv(name, raising=False)
    cfg = _machine()
    if confirmed:
        _put(mf, cfg)
        cid = crew_confirm_config.propose("machine", crew_gitallow.KEY, global_path=str(mf),
                                          value="all")["change_id"]
        crew_confirm_config.confirm(cid, "user-prompt", f"p1-{cid}", global_path=str(mf))
        record = crew_confirm_config.confirm(cid, "user-prompt", f"p2-{cid}",
                                             global_path=str(mf))
        assert record["state"] == "applied", record
    else:
        _set(cfg, crew_gitallow.KEY, "all")
        _put(mf, cfg)
    repo_dir = tmp_path / "repo"
    _git_init(repo_dir)
    (repo_dir / ".crew").mkdir(exist_ok=True)
    return str(repo_dir), str(mf)


def _switch(repo_dir, mf):
    return crew_gitallow.settings(repo_dir, global_path=mf)["allow"]


def test_machine_apply_keeps_confirmed_git_allow(tmp_path, monkeypatch):
    """T9 (must-allow): a confirmed switch survives the machine-file rewrite."""
    repo_dir, mf = _machine_with_switch(tmp_path, monkeypatch)
    assert _switch(repo_dir, mf) == "all"
    report = fix.run(repo_dir, mf, apply=True)
    machine = {i["layer"]: i for i in report["layers"]}["machine"]
    assert "shellRoute.mode" in machine["removed"] and machine["status"] == fix.WROTE
    assert "shellRoute" not in _load(mf) or "mode" not in _load(mf)["shellRoute"]
    assert _switch(repo_dir, mf) == "all"
    assert machine["gitAllowRebound"] is True


def test_machine_apply_without_receipt_stays_off(tmp_path, monkeypatch):
    """T10 (must-block): a hand-written `guards.git.allow` has no receipt; the fix
    never mints one."""
    repo_dir, mf = _machine_with_switch(tmp_path, monkeypatch, confirmed=False)
    assert _switch(repo_dir, mf) == "off"
    report = fix.run(repo_dir, mf, apply=True)
    machine = {i["layer"]: i for i in report["layers"]}["machine"]
    assert machine["status"] == fix.WROTE and machine["gitAllowRebound"] is None
    assert _switch(repo_dir, mf) == "off"


def test_repo_apply_never_rebinds(tmp_path, monkeypatch):
    """T11: only the machine file carries the switch; a repo-layer apply never calls rebind."""
    calls = []
    monkeypatch.setattr(crew_gitallow, "rebind", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(crew_gitallow, "backing", lambda *a, **k: calls.append(a))
    repo_dir, rf, mf = _setup(tmp_path, _repo(), None)
    assert _apply(repo_dir, mf) == 0 and _backups(rf)
    assert not calls


def test_a_failed_rebind_does_not_fail_the_fix_and_says_so(tmp_path, monkeypatch, capsys):
    repo_dir, mf = _machine_with_switch(tmp_path, monkeypatch)
    monkeypatch.setattr(crew_gitallow, "rebind", lambda *a, **k: False)
    assert _apply(repo_dir, mf) == 0
    out = capsys.readouterr().out
    assert "could not be re-bound" in out and "confirmed again" in out
    assert _switch(repo_dir, mf) == "off"
