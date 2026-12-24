"""Synthetic load and isolated, cross-process admission tests."""
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

import context
import crew_config
import crew_coord
import crew_load as load
import crew_state


def readings(**changes):
    row = {"cpuPct": 1, "freeMemPct": 90}
    if os.name == "nt":
        row["commitPct"] = 1
    return dict(row, **changes)


@pytest.mark.parametrize("key,threshold,expected", [
    ("cpuPct", 60, ("idle", "busy", "busy")),
    ("cpuPct", 85, ("busy", "overloaded", "overloaded")),
    ("freeMemPct", 25, ("busy", "idle", "idle")),
    ("freeMemPct", 10, ("overloaded", "busy", "busy")),
    ("commitPct", 75, ("idle", "busy", "busy")),
    ("commitPct", 90, ("busy", "overloaded", "overloaded")),
])
def test_boundaries(key, threshold, expected):
    assert tuple(load.classify(readings(**{key: threshold + delta}), crew_state.LOAD_DEFAULTS)[0]
                 for delta in (-0.1, 0, 0.1)) == expected


def test_missing_and_worst():
    for signals, tier in [({}, "unknown"), (readings(cpuPct=None), "busy"),
                          (readings(cpuPct=None, freeMemPct=9), "overloaded"),
                          (readings(cpuPct=75, commitPct=95), "overloaded")]:
        actual, reason = load.classify(signals, crew_state.LOAD_DEFAULTS)
        assert actual == tier and reason


def test_windows_counters(monkeypatch):
    samples = iter([(100, 200, 300), (120, 260, 340)])

    def fake_call(_library, name, *args):
        if name == "GetSystemTimes":
            for target, counter in zip(args, next(samples)):
                target.value = counter
        elif name == "GlobalMemoryStatusEx":
            args[0].available, args[0].total = 1, 4
        else:
            assert name == "GetPerformanceInfo"
            args[0].commit, args[0].limit = 9, 10

    monkeypatch.setattr(load, "_call", fake_call)
    monkeypatch.setattr(load.threading.Event, "wait", lambda *_: None)
    assert load.windows_signals() == {"cpuPct": 80, "freeMemPct": 25, "commitPct": 90}


def test_proc(tmp_path, monkeypatch):
    proc, group = tmp_path / "proc", tmp_path / "group"
    assert load.linux_signals(proc, group) == {"cpuPct": None, "freeMemPct": None}
    (proc / "self").mkdir(parents=True)
    (proc / "self/cgroup").write_bytes(b"0::/child\n")
    (proc / "meminfo").write_bytes(b"MemTotal: 100 kB\nMemAvailable: 60 kB\n")
    (proc / "loadavg").write_bytes(b"0.50 0 0\n")
    monkeypatch.setattr(os, "cpu_count", lambda: 0)
    assert load.linux_signals(proc, group)["cpuPct"] is None
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    (group / "child").mkdir(parents=True)
    (group / "cpu.max").write_bytes(b"50000 100000")
    (group / "child/memory.max").write_bytes(b"10000")
    (group / "child/memory.current").write_bytes(b"9500")
    assert load.linux_signals(proc, group) == {"cpuPct": 100, "freeMemPct": 5}


def test_cache(tmp_path, monkeypatch):
    machine = crew_state.LOAD_DEFAULTS.copy()
    monkeypatch.setattr(load, "settings", lambda _: (machine, []))
    samples = iter([readings(), readings(cpuPct=90), readings(), readings(), readings(),
                    readings(cpuPct=None), {}, readings()])
    monkeypatch.setattr(load, "read_signals", lambda: next(samples))

    def at(now):
        return load.status(".", tmp_path, now)

    assert [at(t)["level"] for t in (100, 114, 115, 130, 189, 204)] == [
        "idle", "idle", "overloaded", "overloaded", "overloaded", "idle"]
    assert at(200)["level"] == "busy"  # future cache
    (tmp_path / "load.json").write_bytes(b"{")
    unknown = at(201)
    assert unknown["level"] == "unknown" and unknown["caps"] == machine["caps"]["busy"]
    assert at(216)["level"] == "idle"
    machine["mode"] = "off"
    assert at(300)["reason"] == "disabled"


def test_old_cache_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(load, "settings", lambda _: (crew_state.LOAD_DEFAULTS, []))
    samples = iter([readings(cpuPct=99), readings()])
    monkeypatch.setattr(load, "read_signals", lambda: next(samples))
    assert load.status(".", tmp_path, 100)["level"] == "overloaded"
    assert load.status(".", tmp_path, 101 + load.MAX_AGE)["level"] == "idle"


def test_config():
    config, warnings = crew_config.load_settings(
        {"load": {"mode": "enforce", "busyCpuPct": 90, "overloadedCpuPct": 80,
                  "busyFreeMemPct": False, "caps": {"busy": {"agents": 5}}}},
        {"load": {"mode": "off", "busyCpuPct": 1, "caps": {"busy": {"agents": 6, "lanes": 1}}}})
    assert config["mode"] == "enforce" and len(warnings) == 5
    assert (config["busyCpuPct"], config["overloadedCpuPct"], config["busyFreeMemPct"]) == (60, 85, 25)
    assert config["caps"]["busy"]["agents"] == 5 and config["caps"]["busy"]["lanes"] == 1


def test_layers(tmp_path, monkeypatch):
    home = tmp_path / "machine.json"
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(home))
    load._write(home, {"load": {"mode": "enforce", "busyCpuPct": 55,
                                "caps": {"busy": {"lanes": 4, "suites": 2}}}})
    load._write(tmp_path / ".crew/config.json", {"load": {
        "mode": "off", "busyCpuPct": 80, "caps": {"busy": {"lanes": 3, "suites": 5}}}})
    cfg = crew_config.resolve_config(str(tmp_path))["load"]
    assert cfg == load.settings(str(tmp_path))[0]
    assert cfg["mode"] == "enforce" and cfg["busyCpuPct"] == 55
    assert (cfg["caps"]["busy"]["lanes"], cfg["caps"]["busy"]["suites"]) == (3, 2)
    assert crew_config.value_allowed("load.mode", "repo", "off")
    assert crew_config.value_allowed("load.busyCpuPct", "machine", False)
    assert crew_config.value_allowed("load.caps.busy.lanes", "repo", -1)
    assert crew_config.value_allowed("load.caps.busy.lanes", "repo", 0) is None


def test_shrinking_cap(tmp_path):
    a, b = (load.acquire("suites", 2, name, tmp_path) for name in ("a", "b"))
    assert a and b and load.release(a)
    assert not load.acquire("suites", 1, "c", tmp_path)
    assert load.release(b)


def _contend(home, barrier, results):
    barrier.wait(30)
    token = load.acquire("suites", 1, "race", home)
    results.put(bool(token))
    barrier.wait(30)


def test_shared_slot(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    barrier, results = ctx.Barrier(2), ctx.Queue()
    children = [ctx.Process(target=_contend, args=(tmp_path, barrier, results)) for _ in range(2)]
    for child in children:
        child.start()
    try:
        assert sorted(results.get(timeout=45) for _ in children) == [False, True]
        for child in children:
            child.join(30)
            assert child.exitcode == 0
        assert load.release(load.acquire("suites", 1, "after exit", tmp_path))
    finally:
        for child in children:
            if child.is_alive():
                child.kill()
                child.join(5)


def test_owner(tmp_path, monkeypatch):
    def claim():
        return load.acquire("suites", 1, "session", tmp_path)

    token = claim()
    path, owner = token
    load._write(path, dict(owner, session="other"))
    assert not load.release(token) and not claim()
    with monkeypatch.context() as patch:
        patch.setattr(crew_coord, "probe_pid", lambda _: crew_coord.PidProbe("alive", None, True))
        assert not claim()
    load._write(path, dict(owner, start="1" if owner["start"] != "1" else "2"))
    other = claim()
    assert other and load.release(other)
    path.write_bytes(b"bad")
    assert not claim()


def test_owner_other_namespace(tmp_path, monkeypatch):
    """`gone` seen from another PID namespace proves nothing: the slot stays taken."""
    monkeypatch.setattr(crew_coord.sys, "platform", "linux")
    monkeypatch.setattr(crew_coord, "probe_pid", lambda _: crew_coord.PidProbe("gone", None, True))
    monkeypatch.setattr(crew_coord, "pid_namespace", lambda: "pid:[2]")
    slot = tmp_path / "slots/suites-a.json"
    slot.parent.mkdir()
    load._write(slot, {"pid": 4242, "start": "7", "session": "s", "pidns": "pid:[1]"})
    assert not load.acquire("suites", 1, "c", tmp_path, check_only=True)
    monkeypatch.setattr(crew_coord, "pid_namespace", lambda: "pid:[1]")
    assert load.acquire("suites", 1, "c", tmp_path, check_only=True)


@pytest.mark.parametrize("content", [b"", b"{", b"[]"])
def test_corrupt_slot_reclaimed_only_when_old(tmp_path, content):
    slot = tmp_path / "slots/suites-a.json"
    slot.parent.mkdir()
    slot.write_bytes(content)
    assert not load.acquire("suites", 1, "c", tmp_path)
    assert slot.exists()
    old = time.time() - load.CORRUPT_AGE - 60
    os.utime(slot, (old, old))
    token = load.acquire("suites", 1, "c", tmp_path)
    assert token and not slot.exists() and load.release(token)


def run_gate(tmp_path, mode, runner=None):
    home = tmp_path / ".claude/crew"
    home.mkdir(parents=True)
    (home / "config.json").write_bytes(json.dumps({"load": {"mode": mode}}).encode())
    thresholds = {k: v for k, v in crew_state.LOAD_DEFAULTS.items() if k.endswith("Pct")}
    load._write(home / "load.json", {"time": time.time(), "thresholds": thresholds, "better": None,
                                     "signals": readings(cpuPct=99), "level": "overloaded"})
    runner = runner or Path(context._ROOT).parents[1] / "scripts/gate-runner.py"
    table = tmp_path / "table.json"
    load._write(table, {"steps": [{"name": p, "phase": p, "argv": [sys.executable, "-V"],
                                    **({"group": "A"} if p == "heavy" else {})}
                                  for p in ("cheap", "heavy", "solo")]})
    env = {k: os.environ[k] for k in ("SystemRoot", "PATH", "TEMP", "TMP") if k in os.environ}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path), HEAVY_RUN="none")
    out = tmp_path / "out"
    result = subprocess.run([sys.executable, str(runner), "--root", str(tmp_path), "--out",
                             str(out), "--table", str(table), "--heavy-timeout",
                             "0.1" if mode == "enforce" else "120"],
                            env=env, timeout=90, check=False, capture_output=True, text=True)
    return result, json.loads((out / "status.json").read_bytes())["steps"]


def test_gate_timeout(tmp_path):
    result, steps = run_gate(tmp_path, "enforce")
    assert result.returncode
    assert [row["state"] for row in steps] == ["PASS", "COULD-NOT-TELL", "COULD-NOT-TELL"]
    assert "suites slot" in steps[-1]["reason"]


def test_gate_warn_runs_everything(tmp_path):
    result, steps = run_gate(tmp_path, "warn")
    assert result.returncode == 0, result.stderr
    assert [row["state"] for row in steps] == ["PASS"] * 3
    assert "would wait for a suites slot" in result.stderr


@pytest.mark.parametrize("mode,states,said", [
    ("off", ["PASS"] * 3, False),
    ("warn", ["PASS"] * 3, True),
    ("enforce", ["PASS", "COULD-NOT-TELL", "COULD-NOT-TELL"], True),
])
def test_gate_without_crew_load(tmp_path, mode, states, said):
    """A runner that cannot import the reader reports it; it never crashes."""
    alone = tmp_path / "copy/scripts/gate-runner.py"
    alone.parent.mkdir(parents=True)
    alone.write_bytes((Path(context._ROOT).parents[1] / "scripts/gate-runner.py").read_bytes())
    result, steps = run_gate(tmp_path, mode, alone)
    assert [row["state"] for row in steps] == states, result.stderr
    assert ("crew_load" in result.stderr) is said
    assert "Traceback" not in result.stderr
