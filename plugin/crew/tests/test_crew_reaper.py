"""The orphan reaper (crew_reaper.py) and the hook self-limit (crew_selflimit.py).

The reaper tests run REAL throwaway processes: an orphan is a child whose
parent really exited. Every run is restricted with `pids=` to the fixtures this
file spawned, so a test can never judge, let alone end, a real process on the
host. Every fixture is killed in teardown.
"""
# pylint: disable=consider-using-with
import json
import os
import subprocess
import sys
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_reaper
import crew_selflimit

HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "hooks", "scripts")
NOWIN = 0x08000000 if os.name == "nt" else 0
# A starved spinner still clears this; a blocked one (< BLOCKED_CPU_PCT) cannot.
SPIN_TEST_PCT = 5.0
assert SPIN_TEST_PCT > crew_reaper.BLOCKED_CPU_PCT
# Thresholds that make a fresh fixture eligible on a loaded runner: low on purpose (a real
# config uses spinCpuPct 50 and cannot say 0 minutes).
EAGER = {"enabled": True, "dryRun": True, "spinCpuPct": SPIN_TEST_PCT, "spinMinAgeMin": 0.0,
         "blockedMinAgeHours": 0.0, "protectedRegex": None, "intervalMin": 10, "onSessionStart": False}
SPIN = "while True:\n    pass\n"
POSIX = os.name != "nt"
# pids Fleet.orphan() made: real processes whose real parent really exited.
ORPHANS = set()
# pids whose fixture code spins (Fleet.orphan / Fleet.live_child with SPIN in it).
SPINNERS = set()


def _gone_pid():
    """A pid that names no process: a child that has exited and been reaped."""
    child = subprocess.Popen([sys.executable, "-c", "pass"], creationflags=NOWIN)
    child.wait(timeout=30)
    return child.pid


def posix_view(snapshot=None):
    """Snapshot seam for POSIX. Linux and macOS reparent an orphan to init (or to a
    subreaper such as the WSL relay or a CI runner), and that parent is alive, so the
    reaper's own rule says "live parent, never ended" and the host decides the result.
    A fixture must not depend on that: this view reports each fixture orphan with the
    parent it has on Windows, a pid that no longer exists. The process, its CPU, its
    age and the kill are all still real."""
    snapshot = snapshot or crew_reaper.snapshot
    dead = _gone_pid()

    def view():
        procs = snapshot()
        for pid in ORPHANS:
            if pid in procs:
                procs[pid] = dict(procs[pid], ppid=dead)
        return procs
    return view


def older_rows_under(pid):
    """["pid:name"] of processes that sit under `pid` by parent id alone but are older than the
    process holding that id, so they belong to an exited process that had the id before."""
    procs = crew_reaper.snapshot()
    real = set(crew_reaper.descendants(pid, procs))
    return [f"{k}:{procs[k]['name']}" for k in crew_reaper.descendants(pid, procs, by_id=True)
            if k not in real]


def parent_id_taken(pid, procs):
    """["pid:name"] of a new process that got the id of the exited parent of `pid` within the 2 seconds
    in which the reaper takes it for the parent. On POSIX `posix_view` gives the orphan its parent."""
    proc = procs.get(pid)
    if POSIX or proc is None or not crew_reaper.parent_alive(proc, procs):
        return []
    return [f"{proc['ppid']}:{procs[proc['ppid']]['name']}"]


def alive(pid):
    try:
        return pid in crew_reaper.snapshot()
    except OSError:
        return False


class Fleet:
    """Spawns orphans and live-parent children; kills everything at the end."""

    def __init__(self):
        self.pids = []
        self.handles = []

    def _read_pid(self, proc):
        line = proc.stdout.readline().strip()
        pid = int(line)
        self.pids.append(pid)
        return pid

    def orphan(self, child_code, hold_stdin=False):
        """pid of a child whose parent has really exited. With `hold_stdin` the
        child inherits a stdin pipe whose write end THIS process keeps open.

        An orphan on a reused id is replaced: the reaper skips it on purpose when older,
        unrelated processes still name that id as their parent. So is one whose dead parent's id a
        new process has: the reaper takes that one for a live parent (CLDDEV-429). A rejected orphan is
        ended only after its replacement exists, so the replacement cannot get the same id."""
        rejected = []
        for _ in range(5):
            pid = self._spawn_orphan(child_code, hold_stdin)
            older = older_rows_under(pid) or parent_id_taken(pid, crew_reaper.snapshot())
            if not older:
                break
            rejected.append((pid, older))
        else:
            pytest.fail(f"every fixture orphan got a reused parent id: {rejected}")
        for old, _older_rows in rejected:
            crew_reaper.kill_pid(old)
        return pid

    def _spawn_orphan(self, child_code, hold_stdin):
        parent_code = (
            "import subprocess, sys\n"
            f"c = subprocess.Popen([sys.executable, '-c', {child_code!r}], "
            f"creationflags={NOWIN})\n"
            "print(c.pid, flush=True)\n")
        parent = subprocess.Popen([sys.executable, "-c", parent_code], stdout=subprocess.PIPE,
                                  stdin=subprocess.PIPE if hold_stdin else subprocess.DEVNULL,
                                  text=True, creationflags=NOWIN)
        pid = self._read_pid(parent)
        ORPHANS.add(pid)
        if "while True" in child_code:
            SPINNERS.add(pid)
        parent.wait(timeout=30)
        if hold_stdin:
            self.handles.append(parent)  # keeps the write end of the child's stdin open
        time.sleep(0.5)
        return pid

    def live_child(self, child_code):
        """(parent handle, child pid): the parent stays alive."""
        parent_code = (
            "import subprocess, sys, time\n"
            f"c = subprocess.Popen([sys.executable, '-c', {child_code!r}], "
            f"creationflags={NOWIN})\n"
            "print(c.pid, flush=True)\n"
            "time.sleep(600)\n")
        parent = subprocess.Popen([sys.executable, "-c", parent_code], stdout=subprocess.PIPE,
                                  stdin=subprocess.DEVNULL, text=True, creationflags=NOWIN)
        self.handles.append(parent)
        pid = self._read_pid(parent)
        if "while True" in child_code:
            SPINNERS.add(pid)
        time.sleep(0.5)
        return parent, pid

    def close(self):
        for handle in self.handles:
            try:
                handle.kill()
            except OSError:
                pass
            if handle.stdin:
                try:
                    handle.stdin.close()
                except OSError:
                    pass
        for pid in self.pids:
            crew_reaper.kill_pid(pid)
        for handle in self.handles:
            try:
                handle.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass


@pytest.fixture(name="fleet")
def _fleet():
    fleet = Fleet()
    try:
        yield fleet
    finally:
        fleet.close()


def judge(pid, apply=False, cfg=None):
    """The reaper's record for `pid`. A spinner is judged again (up to 4 passes) when a
    pass saw it under the configured spin limit, or not at all. On a loaded shared runner the spinner
    can get less than one CPU-second in a sample window (ps reports whole seconds on
    POSIX): that is sampling noise, not a decision. Such a pass is left, never ended as
    "blocked" (see below), so the retry cannot hide a kill."""
    spinner = pid in SPINNERS
    config = dict(cfg or EAGER)
    if spinner:
        # a starved sample reads ~0% CPU, which the blocked rule would end as "blocked":
        # a spinner may only be ended by the spinning rule, so a bad sample is left, then retried
        config["blockedMinAgeHours"] = 1e6
    rec = None
    for _ in range(4 if spinner else 1):
        records = crew_reaper.run(dict(config), apply=apply, sample_s=1.5, pids={pid},
                                  snap=posix_view() if POSIX and pid in ORPHANS else None)
        rec = next((r for r in records if r["pid"] == pid), None)
        if not spinner or (rec is not None and (rec.get("cpuPct") or 0) >= config["spinCpuPct"]):
            break
        if rec is not None and rec.get("applied"):
            break
    return rec


def wait_gone(pid, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        if not alive(pid):
            return True
        time.sleep(0.3)
    return False


# ------------------------------------------------------------------ must kill

@pytest.mark.skipif(not POSIX, reason="reparenting to init or a subreaper is a POSIX behaviour")
def test_a_posix_orphan_reparented_to_a_live_process_is_never_ended(fleet):
    """The real kernel behaviour, no seam: the orphan's new parent is alive, so the rule
    "a live parent is never ended" holds and nothing is killed (reported at most)."""
    pid = fleet.orphan(SPIN)
    records = crew_reaper.run(dict(EAGER), apply=True, sample_s=1.5, pids={pid})
    rec = next((r for r in records if r["pid"] == pid), None)
    assert rec is None or (rec["decision"] == "report" and rec["applied"] is False), rec
    assert alive(pid)


# The three `wallclock` tests below need the reaper to read a spinner's CPU share over a
# short wall-clock window. `ps` counts CPU in whole seconds, so beside xdist workers a
# starved spinner reads 0% on every pass and is left (or dropped, when its parent lives):
# they run in the serial step (CLDDEV-246). The other spinners in this file are skipped as
# protected before CPU is looked at.
@pytest.mark.wallclock
def test_a_spinning_orphan_is_ended(fleet):
    pid = fleet.orphan(SPIN)
    rec = judge(pid, apply=True)
    assert rec["decision"] == "kill" and rec["applied"] is True, rec
    assert rec["parent"] == "dead" and rec["cpuPct"] >= SPIN_TEST_PCT
    assert wait_gone(pid)


def test_a_blocked_orphan_reading_stdin_is_ended(fleet):
    pid = fleet.orphan("import sys\nsys.stdin.read()\n", hold_stdin=True)
    rec = judge(pid, apply=True)
    assert rec["decision"] == "kill" and "blocked" in rec["reason"], rec
    assert wait_gone(pid)


def test_a_self_matching_pgrep_watcher_is_detected_and_ended(fleet):
    code = "# until ! pgrep -f ZQ7731; do sleep 5; done\nimport time\ntime.sleep(600)\n"
    pid = fleet.orphan(code)
    rec = judge(pid, apply=True, cfg=dict(EAGER, blockedMinAgeHours=999))
    assert rec["selfMatchingWatcher"] is True
    assert rec["decision"] == "kill" and "pgrep" in rec["reason"], rec
    assert wait_gone(pid)


def test_an_orphan_whose_id_older_processes_name_as_parent_is_replaced(fleet, monkeypatch):
    """Windows reuses pids and never clears a dead parent's id: the CI fixture once got the id of
    the exited process that started winlogon and csrss, so the reaper rightly skipped it. Here the
    first orphan is given such a row, and the fixture must hand out one that has none."""
    real = crew_reaper.snapshot
    seen = []

    def reused():
        procs = real()
        first = procs.get(fleet.pids[0]) if fleet.pids else None
        if first:
            seen.append(first["pid"])
            procs[2 ** 30] = _row(2 ** 30, first["pid"], "winlogon", first["start"] - 810_000)
        return procs

    monkeypatch.setattr(crew_reaper, "snapshot", reused)
    pid = fleet.orphan("# until ! pgrep -f ZQ7732; do sleep 5; done\nimport time\ntime.sleep(600)\n")
    rec = judge(pid, apply=True, cfg=dict(EAGER, blockedMinAgeHours=999))
    assert seen, "the reused id was never in a snapshot"
    assert rec["decision"] == "kill" and "pgrep" in rec["reason"], rec
    assert pid != fleet.pids[0] and wait_gone(pid)


def test_the_watcher_pattern_is_recognised_only_when_it_matches_itself():
    assert crew_reaper.self_matching_watcher("bash -c 'until ! pgrep -f 2530; do sleep 5; done'")
    assert crew_reaper.self_matching_watcher('while pgrep -f "build.sh" >/dev/null; do sleep 1; done')
    assert not crew_reaper.self_matching_watcher("bash -c 'until ! pgrep -f [2]530; do sleep 5; done'")
    assert not crew_reaper.self_matching_watcher("pgrep -f 2530")
    assert not crew_reaper.self_matching_watcher("sleep 5")


# ---------------------------------------------------------------- must not kill

@pytest.mark.wallclock
def test_dry_run_ends_nothing(fleet):
    pid = fleet.orphan(SPIN)
    rec = judge(pid, apply=False)
    assert rec["decision"] == "would-kill" and rec["applied"] is False and rec["dryRun"] is True, rec
    time.sleep(1)
    assert alive(pid)


@pytest.mark.wallclock
def test_a_live_parent_is_reported_and_never_ended(fleet):
    parent, pid = fleet.live_child(SPIN)
    rec = judge(pid, apply=True)
    assert rec["decision"] == "report" and rec["parent"] == "live", rec
    assert rec["chain"] and rec["chain"][0].endswith(":live")
    assert rec["applied"] is False
    time.sleep(1)
    assert alive(pid) and parent.poll() is None


def test_a_protected_name_is_never_ended(fleet):
    pid = fleet.orphan("# tailscale\n" + SPIN)
    rec = judge(pid, apply=True)
    assert rec["decision"] == "skip" and rec["reason"] == "protected", rec
    time.sleep(1)
    assert alive(pid)


def test_the_configured_protected_regex_replaces_the_built_in_list(fleet):
    pid = fleet.orphan("# zzkeepme\n" + SPIN)
    rec = judge(pid, apply=True, cfg=dict(EAGER, protectedRegex="zzkeepme"))
    assert rec["decision"] == "skip" and rec["reason"] == "protected", rec
    time.sleep(1)
    assert alive(pid)


def test_a_process_with_a_protected_child_is_skipped_not_tree_killed(fleet, tmp_path):
    """A blocked orphan is a candidate regardless of CPU load; the ready file proves grandchild exec.
    Wait for its protected command line to appear in the snapshot before judging the orphan."""
    ready = tmp_path / "ready"
    grandchild = ("\nimport time\n"
                  f"with open({str(ready)!r}, 'w', encoding='utf-8', errors='strict', newline='') as out:\n"
                  "    out.write('ok')\n"
                  "time.sleep(600)\n")
    child = ("import subprocess, sys, time\n"
             f"subprocess.Popen([sys.executable, '-c', '# tai' + 'lscale' + {grandchild!r}], "
             f"creationflags={NOWIN})\n"
             "time.sleep(600)\n")
    pid = fleet.orphan(child)
    deadline = time.monotonic() + 60
    while not ready.exists():
        if time.monotonic() >= deadline:
            pytest.fail("the protected grandchild never wrote its ready file")
        time.sleep(0.05)
    kids = []
    while time.monotonic() < deadline:
        snap = crew_reaper.snapshot()
        kids = crew_reaper.descendants(pid, snap)
        if any("tailscale" in snap[k]["cmd"] for k in kids):
            break
        time.sleep(0.1)
    else:
        fleet.pids.extend(kids)
        pytest.fail(f"the protected grandchild never appeared in the snapshot; descendants seen: {kids}")
    fleet.pids.extend(kids)
    rec = judge(pid, apply=True)
    assert rec["decision"] == "skip" and "child" in rec["reason"], rec
    time.sleep(1)
    assert alive(pid) and all(alive(k) for k in kids)


def test_a_young_or_quiet_orphan_is_left(fleet):
    pid = fleet.orphan("import time\ntime.sleep(600)\n")
    rec = judge(pid, apply=True, cfg=dict(EAGER, blockedMinAgeHours=2, spinMinAgeMin=15))
    assert rec["decision"] == "leave", rec
    assert alive(pid)


def test_an_image_off_the_allow_list_is_never_a_candidate():
    me = {"pid": 1, "name": "ms-teams", "cmd": "ms-teams.exe", "ppid": 0, "age_s": 9e5, "cpu_s": 1e6, "start": 1}
    assert not crew_reaper.image_allowed(me)
    assert crew_reaper.image_allowed(dict(me, name="python3"))
    assert crew_reaper.image_allowed(dict(me, name="python3.12"))
    assert crew_reaper.image_allowed(dict(me, name="weird", cmd="x /plugins/crew/hooks/scripts/cloud_guard.py"))
    for script in ("vault-hook.sh", "vault_hook.py", "vault_guard.py"):
        cmd = f"x /plugins/obsidian-vault/hooks/scripts/{script} post-tool-use"
        assert crew_reaper.image_allowed(dict(me, name="weird", cmd=cmd)), script
    assert not crew_reaper.image_allowed(dict(me, name="weird", cmd="x /srv/vault_hooks.py"))


def test_a_hook_script_path_is_not_judged_by_its_directory_names():
    cmd = r'C:\Python314\python3.exe C:/Users/u/.claude/plugins/cache/obsidian-vault/1.0/vault_guard.py'
    rx = crew_reaper.protected_re(crew_reaper.DEFAULTS)
    proc = {"name": "python3", "cmd": cmd}
    assert not crew_reaper.is_protected(proc, rx)
    assert crew_reaper.is_protected({"name": "python3", "cmd": "python3 /opt/ai-connect/server.py"}, rx)
    assert crew_reaper.is_protected({"name": "claude", "cmd": "claude.exe --continue"}, rx)


def test_a_pid_reused_by_a_younger_process_is_not_the_parent():
    procs = {10: {"pid": 10, "ppid": 1, "name": "bash", "cmd": "", "start": 5000, "age_s": 0, "cpu_s": 0},
             20: {"pid": 20, "ppid": 10, "name": "python3", "cmd": "", "start": 1000, "age_s": 0, "cpu_s": 0}}
    assert not crew_reaper.parent_alive(procs[20], procs)
    procs[10]["start"] = 900
    assert crew_reaper.parent_alive(procs[20], procs)


def test_an_orphan_whose_parent_id_was_taken_at_once_is_replaced(monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "POSIX", False)
    procs = {10: {"pid": 10, "ppid": 9, "name": "python", "start": 1000.0},
             9: {"pid": 9, "ppid": 1, "name": "other", "start": 1001.0}}
    assert parent_id_taken(10, procs) == ["9:other"]
    procs[9]["start"] = 1003.0
    assert parent_id_taken(10, procs) == []
    del procs[9]
    assert parent_id_taken(10, procs) == []


# ------------------------------------ reused parent ids (made-up tables, no real process)

# the orphan under judgement is pid 50 (started at T0); its parent, pid 1, is gone
T0 = 1_000_000.0


def _row(pid, ppid, name, start, cpu=0.0):
    return {"pid": pid, "ppid": ppid, "name": name, "cmd": name, "start": start,
            "age_s": 90_000.0, "cpu_s": cpu}


def _table(*rows):
    return {p["pid"]: p for p in (_row(50, 1, "python", T0, cpu=5.0),) + rows}


def _judge_table(procs):
    """decide() on pid 50, spinning at 100% of a core."""
    cfg = dict(crew_reaper.DEFAULTS)
    first = dict(procs[50], cpu_s=0.0)
    decision, _reason, extra = crew_reaper.decide(procs[50], first, procs[50], 5.0, procs, cfg,
                                                  crew_reaper.protected_re(cfg))
    return decision, extra


def _older(rows):
    """Rows older than the holder of their parent id: a reused id, or a clock step back."""
    return _judge_table(_table(*rows))


def test_table_an_older_allowed_process_is_not_in_the_tree():
    decision, extra = _older([_row(7, 50, "python", T0 - 810_000)])
    assert decision == "kill" and extra["tree"] == [], (decision, extra)


@pytest.mark.parametrize("name", ["explorer", "claude"])
def test_an_older_protected_or_unlisted_row_still_skips(name):
    for start in (T0 - 810_000, T0 - 5):
        decision, extra = _older([_row(7, 50, name, start)])
        assert decision == "skip" and "tree" not in extra, (decision, extra)


def test_table_an_older_unlisted_row_still_skips():
    test_an_older_protected_or_unlisted_row_still_skips("explorer")


def test_table_an_older_protected_row_still_skips():
    test_an_older_protected_or_unlisted_row_still_skips("claude")


def test_table_a_protected_row_under_an_older_row_still_skips():
    decision, extra = _older([_row(7, 50, "python", T0 - 500), _row(8, 7, "claude", T0 - 400)])
    assert decision == "skip" and "tree" not in extra, (decision, extra)


def test_table_real_children_and_grandchildren_stay_in_the_tree():
    decision, extra = _judge_table(_table(_row(7, 50, "python", T0 + 10),
                                          _row(8, 7, "sleep", T0 + 20)))
    assert decision == "kill" and sorted(extra["tree"]) == [7, 8], (decision, extra)


def test_table_a_real_protected_child_still_skips():
    decision, _extra = _judge_table(_table(_row(7, 50, "claude", T0 + 10)))
    assert decision == "skip"


def test_table_a_reused_id_one_level_down_is_not_adopted():
    decision, extra = _judge_table(_table(_row(7, 50, "python", T0 + 10),
                                          _row(8, 7, "sleep", T0 - 500)))
    assert decision == "kill" and extra["tree"] == [7], (decision, extra)


def test_table_an_unlisted_row_one_level_down_on_a_reused_id_still_skips():
    decision, _extra = _judge_table(_table(_row(7, 50, "python", T0 + 10),
                                           _row(8, 7, "explorer", T0 - 500)))
    assert decision == "skip"


def test_table_the_two_second_tolerance():
    _d, extra = _judge_table(_table(_row(7, 50, "python", T0 - 2),
                                    _row(8, 50, "python", T0 - 2.5)))
    assert extra["tree"] == [7], extra


def test_table_a_child_with_no_start_time_means_nothing_is_killed():
    for name, ppid in (("python", 50), ("sleep", 7)):
        rows = [_row(9, ppid, name, 0.0)]
        if ppid == 7:
            rows.append(_row(7, 50, "python", T0 + 10))
        decision, extra = _judge_table(_table(*rows))
        assert decision == "skip" and "tree" not in extra, (decision, extra)


def test_table_an_orphan_with_no_start_time_is_left():
    procs = _table()
    procs[50]["start"] = 0.0
    decision, extra = _judge_table(procs)
    assert decision == "leave" and "tree" not in extra, (decision, extra)


def test_table_a_parent_id_cycle_ends():
    procs = _table(_row(7, 50, "python", T0 + 1), _row(8, 7, "python", T0 + 1))
    procs[50]["ppid"] = 8
    assert sorted(crew_reaper.descendants(50, procs)) == [7, 8]


def _apply_with(latest_child):
    """run(apply=True) over made-up snapshots; `latest_child` replaces pid 7 just before the kill."""
    before = _table(_row(7, 50, "sleep", T0 + 10), _row(8, 50, "sleep", T0 + 10))
    after = dict(before)
    if latest_child is None:
        del after[7]
    else:
        after[7] = latest_child
    snaps = [before, before, after]
    killed = []
    records = crew_reaper.run(dict(crew_reaper.DEFAULTS), apply=True, sleeper=lambda _s: None,
                              snap=lambda: snaps.pop(0), pids={50},
                              kill=lambda pid: killed.append(pid) or True)
    return killed, records[0]


def test_table_a_child_whose_id_was_reused_before_the_kill_is_not_killed():
    killed, rec = _apply_with(_row(7, 1, "explorer", T0 + 5000))
    assert killed == [8, 50] and "child 7 changed before the kill" in rec["reason"], (killed, rec)
    assert rec["applied"] is True


def test_table_a_child_that_exited_before_the_kill_is_not_killed():
    killed, rec = _apply_with(None)
    assert killed == [8, 50] and rec["applied"] is True, (killed, rec)


# --------------------------------------------------------- config, log, tasks

def test_config_defaults_are_off_and_dry(tmp_path):
    cfg = crew_reaper.load_config(str(tmp_path / "missing.json"))
    assert cfg["enabled"] is False and cfg["dryRun"] is True and cfg["onSessionStart"] is False


def test_config_bad_values_read_as_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"reaper": {"enabled": "yes", "spinCpuPct": -4, "spinMinAgeMin": True,
                                           "blockedMinAgeHours": "2", "protectedRegex": "(",
                                           "intervalMin": 0, "dryRun": False}}), encoding="utf-8")
    cfg = crew_reaper.load_config(str(path))
    assert cfg["enabled"] is False and cfg["dryRun"] is False
    assert cfg["spinCpuPct"] == 50 and cfg["spinMinAgeMin"] == 15 and cfg["blockedMinAgeHours"] == 2
    assert cfg["protectedRegex"] is None and cfg["intervalMin"] == 10


def test_log_is_json_lines_and_rotates(tmp_path):
    path = str(tmp_path / "reaper.log")
    crew_reaper.write_log([{"pid": 1, "decision": "leave"}], path)
    assert json.loads(open(path, encoding="utf-8").read().strip())["pid"] == 1
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("x" * (crew_reaper.LOG_MAX_BYTES + 1))
    crew_reaper.write_log([{"pid": 2}], path)
    assert os.path.exists(path + ".1") and json.loads(open(path, encoding="utf-8").read())["pid"] == 2


def test_a_scheduled_pass_does_nothing_unless_enabled(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("CREW_REAPER_CONFIG", str(cfg))
    monkeypatch.setenv("CREW_REAPER_LOG", str(tmp_path / "reaper.log"))
    assert crew_reaper.main(["--scheduled"]) == 0
    assert not (tmp_path / "reaper.log").exists()


def test_the_task_command_is_built_not_run():
    cmd = crew_reaper.task_command(script="/x/crew_reaper.py", python="/py/python")
    assert cmd[:2] == ["schtasks", "/Create"] and "--scheduled" in cmd[cmd.index("/TR") + 1]
    assert "/RU" not in cmd and "SYSTEM" not in " ".join(cmd)  # per user, no admin
    assert "crontab" in crew_reaper.schedule_text(script="/x/crew_reaper.py")


def test_session_start_option_is_off_by_default_and_rate_limited(tmp_path):
    spawned = []
    marker = str(tmp_path / "reaper.last")
    assert not crew_reaper.maybe_spawn_for_session(dict(EAGER, enabled=False, onSessionStart=True),
                                                   marker, popen=lambda *a, **k: spawned.append(a))
    assert not crew_reaper.maybe_spawn_for_session(dict(EAGER, enabled=True, onSessionStart=False),
                                                   marker, popen=lambda *a, **k: spawned.append(a))
    assert not spawned
    on = dict(EAGER, enabled=True, onSessionStart=True)
    assert crew_reaper.maybe_spawn_for_session(on, marker, popen=lambda *a, **k: spawned.append(a))
    assert not crew_reaper.maybe_spawn_for_session(on, marker, popen=lambda *a, **k: spawned.append(a))
    assert len(spawned) == 1


# ------------------------------------------------------------- hook self-limit

def test_selflimit_fires_and_exits_124():
    seen = []
    crew_selflimit.disarm()
    timer = crew_selflimit.arm(0.05, "t", exit_fn=seen.append)
    timer.join(5)
    crew_selflimit.disarm()
    assert seen == [124]


def test_selflimit_env_override_and_bad_values():
    assert crew_selflimit.limit_seconds(13, {"CREW_SELF_LIMIT_S": "2.5"}) == 2.5
    for bad in ("0", "-3", "abc", ""):
        assert crew_selflimit.limit_seconds(13, {"CREW_SELF_LIMIT_S": bad}) == 13.0


@pytest.mark.parametrize("script", ["cloud_guard.py", "env_guard.py", "role_write_guard.py"])
def test_a_guard_whose_stdin_never_closes_ends_itself(script):
    env = dict(os.environ, CREW_SELF_LIMIT_S="1")
    proc = subprocess.Popen([sys.executable, os.path.join(HOOKS, script)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, creationflags=NOWIN)
    try:
        code = proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise
    finally:
        proc.stdin.close()
        proc.stdout.close()
        proc.stderr.close()
    assert code == 124, (script, code)


def test_a_guard_that_decides_in_time_keeps_its_own_exit_code():
    env = dict(os.environ, CREW_SELF_LIMIT_S="30")
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "echo hi"}, "cwd": os.getcwd()})
    res = subprocess.run([sys.executable, os.path.join(HOOKS, "cloud_guard.py")], input=payload,
                         capture_output=True, text=True, env=env, timeout=60, check=False,
                         creationflags=NOWIN)
    assert res.returncode == 0, res.stderr


# ------------------------------------------------- any command line on the host is readable

@pytest.mark.skipif(POSIX, reason="the PowerShell process table is Windows only")
@pytest.mark.parametrize("shell", ["pwsh", "powershell"])
def test_a_command_line_outside_the_console_code_page_is_read_exactly(monkeypatch, shell):
    """CLDDEV-369: PowerShell wrote the table through the console's code page. In 437 a bullet is
    the raw byte 0x07 and a curly quote a plain one, so one such command line anywhere on the host
    made the whole table unreadable. 437 is forced here: a runner may have another."""
    found = crew_reaper.shutil.which(shell)
    assert found, f"{shell} is not on PATH"
    monkeypatch.setattr(crew_reaper, "_powershell", lambda: found)
    monkeypatch.setattr(crew_reaper, "_PS_SCRIPT",
                        "[Console]::OutputEncoding=[Text.Encoding]::GetEncoding(437);" + crew_reaper._PS_SCRIPT)
    text = "\u2022 \u00b6 \u00a7 \u201cq\u201d caf\u00e9 \u65e5\u672c \U0001f600 back\\slash \\u2022"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)", text],
                             stdin=subprocess.DEVNULL, creationflags=NOWIN)
    try:
        assert text in crew_reaper.snapshot_windows()[child.pid]["cmd"]
    finally:
        child.kill()
        child.wait(timeout=30)


# ------------------------------------------------- could not tell, not "no orphans"

def test_a_missing_ps_is_could_not_tell_not_an_empty_table(monkeypatch):
    monkeypatch.setattr(crew_reaper.crew_common, "resolve_tool", lambda name: None)
    with pytest.raises(OSError):
        crew_reaper.snapshot_posix()
    with pytest.raises(OSError):
        crew_reaper.run(dict(EAGER), snap=crew_reaper.snapshot_posix)


def test_a_missing_taskkill_fails_the_kill_loudly_not_silently(monkeypatch):
    monkeypatch.setattr(crew_reaper, "IS_WINDOWS", True)
    monkeypatch.setattr(crew_reaper.crew_common, "resolve_tool", lambda name: None)
    assert crew_reaper.kill_pid(2 ** 22 - 1) is False
