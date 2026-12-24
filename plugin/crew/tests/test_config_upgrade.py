"""SessionStart config checks run only against files under tmp_path."""
import json
import os
from pathlib import Path

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_common
import crew_config
import crew_config_files
import crew_config_fix as fix
import crew_config_upgrade as upgrade
import crew_confirm_config as confirm
import crew_dropped
import crew_gitallow
import crew_humanonly
import crew_migrate
import crew_state


def _put(path, cfg):
    path.write_bytes((json.dumps(cfg, indent=2, ensure_ascii=False) + "\n").encode())


def _marker(path):
    return path.with_name("config-doctor-version")


def _run(repo):
    return "\n".join(upgrade.on_session_start(repo.parent.parent))


@pytest.fixture
def files(tmp_path, monkeypatch):
    home = tmp_path / "home"
    machine = home / ".claude" / "crew" / "config.json"
    repo = tmp_path / "repo" / ".crew" / "config.json"
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    for name in ("CI", "CREW_UNATTENDED"):
        monkeypatch.delenv(name, raising=False)
    for module in (crew_config, crew_state):
        monkeypatch.setattr(module, "GLOBAL_CONFIG_PATH", str(machine))
    for path in (repo, machine):
        path.parent.mkdir(parents=True)
        _put(path, {"tier": 0, "other": "hidden-value"})
    return repo, machine


def _snapshot(path):
    return path.read_bytes(), path.stat().st_mtime_ns


@pytest.mark.parametrize("old", [None, "0.0.1"])
def test_first_run(files, old):
    repo, machine = files
    if old:
        for path in files:
            _put(_marker(path), {"version": old})
    repo_raw = repo.read_bytes()
    raw = machine.read_bytes()
    out = _run(repo)
    assert (old or "unseen") + " -> " in out and len(out.splitlines()) <= 8
    assert out.count("fixed: 1 removed (tier)") == 2 and "hidden-value" not in out
    assert repo.read_bytes() == repo_raw.replace(b'  "tier": 0,\n', b'')
    repo_backup, = (p for p in repo.parent.glob("*.bak-*") if not p.name.endswith(".report.json"))
    assert repo_backup.read_bytes() == repo_raw
    assert machine.read_bytes() == raw.replace(b'  "tier": 0,\n', b'')
    report, = machine.parent.glob("*.report.json")
    backup = Path(str(report).removesuffix(".report.json"))
    assert backup.read_bytes() == raw and str(backup) in out
    assert b"hidden-value" not in report.read_bytes()
    version = json.loads(report.read_bytes())["crew"]
    assert version == crew_config.installed_version()
    for path in files:
        record = json.loads(_marker(path).read_bytes())
        assert set(record) == {"version", "at", "status"} and record["version"] == version


def test_idempotent(files, monkeypatch):
    repo, machine = files
    _run(repo)
    _put(machine, {"tier": 0})
    before = _snapshot(machine)
    backups = set(machine.parent.glob("*.bak-*"))
    monkeypatch.setattr(fix, "run", lambda *a, **kw: pytest.fail("ran again"))
    assert not _run(repo)
    assert _snapshot(machine) == before and set(machine.parent.glob("*.bak-*")) == backups


@pytest.mark.parametrize("confirmed", [True, False])
def test_machine_hold(files, monkeypatch, confirmed):
    repo, machine = files
    if confirmed:
        change = confirm.propose("machine", crew_gitallow.KEY, global_path=str(machine),
                                 value="all")["change_id"]
        for prompt in ("first", "second"):
            record = confirm.confirm(change, "user-prompt", prompt, global_path=str(machine))
        assert record["state"] == "applied"
        assert crew_gitallow.backing(str(machine), global_path=str(machine))
    else:
        _put(machine, {"tier": 0, "guards": {"git": {"allow": "all"}}})
    store = Path(crew_humanonly.store_dir(str(machine)))
    def receipts():
        return {p: _snapshot(p) for p in store.glob("*")}
    before = _snapshot(machine), receipts()
    for method in ("backing", "rebind"):
        monkeypatch.setattr(crew_gitallow, method, lambda *a, name=method, **kw: pytest.fail(name))
    out = _run(repo)
    assert "by hand" in out and "need confirming" in out and "guards.git.allow" in out
    assert (_snapshot(machine), receipts()) == before
    assert _marker(machine).exists() and not _run(repo)


@pytest.mark.parametrize("guards", [[], {"git": False}, {"git": {"allow": []}},
                                    {"git": {"allow": ["push"]}}, {"git": {"allow": "all"}},
                                    {"git": {"allow": "invalid"}}])
def test_indeterminate_switch(files, guards):
    repo, machine = files
    _put(machine, {"tier": 0, "guards": guards})
    before = _snapshot(machine)
    assert "by hand" in _run(repo)
    assert _snapshot(machine) == before and not _run(repo)


def test_pending_confirmation(files):
    repo, machine = files
    confirm.propose("machine", crew_gitallow.KEY, global_path=str(machine), value="all")
    before = _snapshot(machine)
    assert "pending confirmation" in _run(repo)
    assert _snapshot(machine) == before


def test_switch_probe_exception(files, monkeypatch):
    repo, machine = files
    before = _snapshot(machine)
    def broken(_cfg):
        raise RuntimeError("hidden-value")
    monkeypatch.setattr(fix, "_switch_off", broken)
    out = _run(repo)
    assert "by hand" in out and "hidden-value" not in out
    assert _snapshot(machine) == before and not _run(repo)


def test_failed_report_prevents_write_and_retries(files, monkeypatch):
    repo, machine = files
    before = _snapshot(machine)
    def broken(*_args):
        raise PermissionError
    monkeypatch.setattr(fix, "_write_report", broken)
    assert "could not check" in _run(repo)
    assert _snapshot(machine) == before and not _marker(machine).exists()


def test_manual_apply_still_removes_held_keys(files):
    repo, machine = files
    machine.write_bytes(b'{"memory":{"inject":true}}')
    assert "memory.inject" in _run(repo)
    result = fix.fix_layer("machine", str(machine), apply=True)
    assert result["status"] == fix.WROTE and result["removed"] == ["memory.inject"]
    assert json.loads(machine.read_bytes()) == {}


def test_symlink_decision_without_os_privileges(files, monkeypatch):
    repo, machine = files
    before = _snapshot(machine)
    original = os.path.islink
    monkeypatch.setattr(os.path, "islink", lambda p: Path(p) == machine or original(p))
    assert "symlink" in _run(repo) and _snapshot(machine) == before
    assert not _run(repo)


@pytest.mark.parametrize("value", [b"1e5", b"1.10", b'"\\u00e9"', b'{"a": 1}', b"[1, 2]", None])
def test_formatting(files, value):
    repo, machine = files
    raw = machine.read_bytes()
    machine.write_bytes(raw.replace(b'"hidden-value"', value) if value else raw[:-1])
    before = _snapshot(machine)
    assert "formatting" in _run(repo)
    assert _snapshot(machine) == before and not _run(repo)


def test_held_keys_and_bom_crlf(files, monkeypatch):
    repo, machine = files
    cfg = {"tier": 0}
    keys = set(crew_dropped.NARROWED) | {
        "context.autoClear.unsafeFocus", "secondOpinion.sendsCode", "sdp.closeOnDone",
        "graph.commitHook", "autopilot.knownFailures", "sdp.noteVisibility",
        "context.autoClear.command", "autopilot.sleep.notifyHold"}
    keys.update(k for k in crew_dropped.DROPPED if ".mergeGate." in k)
    for key in sorted(keys):
        node = cfg
        *parents, leaf = key.split(".")
        for parent in parents:
            node = node.setdefault(parent, {})
        node[leaf] = crew_dropped.DROPPED[key][0]
    raw = (json.dumps(cfg, indent=2) + "\n").replace("\n", "\r\n").encode("utf-8-sig")
    machine.write_bytes(raw)
    for method in ("backing", "rebind"):
        monkeypatch.setattr(crew_gitallow, method, lambda *a, **kw: pytest.fail())
    out = _run(repo)
    assert "held:" in out and all(k in out for k in keys)
    assert machine.read_bytes() == raw.replace(b'  "tier": 0,\r\n', b'')


def test_recheck_after_race(files, monkeypatch):
    repo, machine = files
    copy = fix._exclusive_copy
    def race(*args):
        backup = copy(*args)
        _put(machine, {"tier": 0, "guards": {"git": {"allow": "all"}}})
        return backup
    monkeypatch.setattr(fix, "_exclusive_copy", race)
    assert "by hand" in _run(repo)
    assert "tier" in json.loads(machine.read_bytes())
    assert not list(machine.parent.glob("*.bak-*"))


@pytest.mark.parametrize("index", [0, 1])
def test_unreadable_retries_only_failed_layer(files, index):
    path = files[index]
    path.write_bytes(b"{")
    out = _run(files[0])
    assert "could not check" in out and not _marker(path).exists()
    if index:
        assert "by hand" in out
    _put(path, {"tier": 0})
    other = _snapshot(_marker(files[1-index]))
    assert _run(files[0]) and _marker(path).exists()
    assert _snapshot(_marker(files[1-index])) == other


def test_safe_skips(files):
    repo, machine = files
    _put(repo, {"schema": 99999, "tier": 0})
    before = _snapshot(repo)
    assert "newer" in _run(repo) and _snapshot(repo) == before
    repo.unlink()
    _marker(repo).unlink()
    assert _marker(machine).exists()


@pytest.mark.parametrize("source", [crew_common.SOURCE_MAIN, crew_common.SOURCE_UNKNOWN])
def test_config_not_this_checkouts_own(files, monkeypatch, tmp_path, source):
    other = tmp_path / "main" / ".crew"
    other.mkdir(parents=True)
    _put(other / "config.json", {"tier": 0})
    before = _snapshot(other / "config.json")
    monkeypatch.setattr(crew_common, "repo_config_dir", lambda _: (str(other), source, "why"))
    out = _run(files[0])
    assert ("worktree" if source == crew_common.SOURCE_MAIN else "could not check") in out
    assert _snapshot(other / "config.json") == before
    assert _marker(files[0]).exists() == (source == crew_common.SOURCE_MAIN)


def test_symlink(files):
    repo, machine = files
    machine.unlink()
    try:
        machine.symlink_to(repo)
    except OSError:
        pytest.skip("symlinks unavailable")
    assert "symlink" in _run(repo) and machine.is_symlink() and not _run(repo)


def test_lock(files):
    repo, machine = files
    lock = _marker(machine).with_suffix(".lock")
    lock.touch()
    before = _snapshot(machine)
    assert not _run(repo) and not _marker(repo).exists() and _snapshot(machine) == before
    os.utime(lock, (1, 1))
    assert "fixed" in _run(repo) and not lock.exists()


@pytest.mark.parametrize("version", ["unknown", "bad", None])
def test_unknown_version(files, monkeypatch, version):
    monkeypatch.setattr(crew_config, "installed_version", lambda: version)
    assert "could not tell the crew version" in _run(files[0])
    assert not any(_marker(p).exists() for p in files)


def test_marker_failure(files, monkeypatch):
    repo, machine = files
    _marker(machine).write_bytes(b"{")
    assert "could not run" in _run(repo) and not _marker(repo).exists()
    _marker(machine).unlink()
    def denied(*_):
        raise PermissionError
    monkeypatch.setattr(upgrade, "_save", denied)
    out = _run(repo)
    assert "fixed" in out and "will be shown again" in out and not _marker(machine).exists()


@pytest.mark.parametrize("guards", [None, {"git": None}, {"git": {}}, {"git": {"allow": None}},
                                    {"git": {"allow": "off"}}])
def test_off_switch_spellings_are_fixed(files, guards):
    repo, machine = files
    _put(machine, {"tier": 0, "guards": guards})
    assert crew_gitallow.read_layer(str(machine))[0] in (crew_gitallow.UNSET, crew_gitallow.SET)
    assert "by hand" not in _run(repo)
    assert json.loads(machine.read_bytes()) == {"guards": guards}


@pytest.mark.parametrize("index", [0, 1], ids=["repo", "machine"])
def test_busy_lock_writes_nothing_and_retries(files, monkeypatch, index):
    path = files[index]
    monkeypatch.setattr(fix, "LOCK_WAIT", 0)
    before = _snapshot(path)
    with crew_config_files.Lock(str(path), 0):
        out = _run(files[0])
    assert "could not check" in out and f"{path}.lock" in out and "by hand" in out
    assert _snapshot(path) == before and not _marker(path).exists()
    assert not list(path.parent.glob("*.bak-*"))
    assert "fixed" in _run(files[0]) and _marker(path).exists()


@pytest.mark.parametrize("index", [0, 1], ids=["repo", "machine"])
def test_lock_held_from_read_to_replace(files, monkeypatch, index):
    path = files[index]
    seen = []

    def probe(name, real):
        def wrapped(target, *args):
            if str(target) == str(path):
                with pytest.raises(crew_config_files.Busy):
                    with crew_config_files.Lock(str(path), 0):
                        pass
                seen.append(name)
            return real(target, *args)
        return wrapped

    monkeypatch.setattr(fix, "_read_bytes", probe("read", fix._read_bytes))
    monkeypatch.setattr(crew_migrate, "atomic_write", probe("replace", crew_migrate.atomic_write))
    _run(files[0])
    assert seen[0] == "read" and "replace" in seen
    assert not path.with_name(path.name + ".lock").exists()
