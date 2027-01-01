"""CLDDEV-134 smoke test. Only uses a temporary fake launcher."""
import ctypes
import hashlib
import json
import os
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "measure-crew-hooks.py"
bench = runpy.run_path(str(SCRIPT))
UNKNOWN = "could-not-tell"
HEADER = ("event|procs_total|procs_rows|idle p50 ms|idle p95 ms|loaded p50 ms|loaded p95 ms|"
          "slowest row (loaded p50 ms)|timeouts").split("|")
META = set("ref dirty crew_version host os cpu_count python bash launcher load spawn_storm runs armed "
           "config_layer home CREW_HOOK_DIRECT started_utc duration_s truncated".split())
FAKE = r'''
import json, os, subprocess, sys, threading
from pathlib import Path
base = Path(__file__).parent
marker = str(base)
env = os.environ
assert sys.argv[1] == "PreToolUse"
data = json.load(sys.stdin)
status = Path("/proc/self/status")
traced = status.is_file() and "TracerPid:\t0" not in status.read_text(encoding="utf-8")
with (base / "tracers").open("a", encoding="utf-8", newline="\n") as f:
    print(int(traced), file=f)
assert Path(data["cwd"]) == Path.cwd() == Path(env["CLAUDE_PROJECT_DIR"])
assert data["tool_name"] == "Bash"
for key in ("CLAUDE_BAD", "CODEX_BAD", "CREW_BAD", "API_KEY", "PASSWORD", "MY_TOKEN",
            "WEBHOOK", "SECRET", "CREDENTIAL"):
    assert key not in env
temp = Path(env["TEMP"])
for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
            "CLAUDE_CONFIG_DIR", "TMPDIR", "TMP"):
    assert Path(env[key]).is_relative_to(temp)
Path("fake-write").touch()
second = (base / "hang").exists()
hang = second and (temp / "ready-0").exists()
children = []
for i in range(int(hang) if second else 3):
    child = subprocess.Popen([sys.executable, "-I", "-S", "-c",
                              "import threading; threading.Event().wait(30)" if hang else "pass", marker],
                             start_new_session=os.name != "nt")
    children.append(child)
with (base / "pids").open("a", encoding="utf-8", errors="strict", newline="\n") as f:
    print(os.getpid(), *(p.pid for p in children), file=f)
    if hang:
        print(int((temp / "ready-0").read_bytes()), file=f)
if hang:
    (base / "hanging").touch()
for child in children:
    child.wait(timeout=35)
threading.Event().wait(.05)  # the latency the bench has to see
outcome = "timeout" if (base / "row-timeout").exists() else "exit=0"
for key, suffix in [("TRACE", ""), ("TIMING", " attempts=1 start_ms=10 end_ms=13 ms=3 " + outcome)]:
    Path(env["CREW_HOOK_" + key + "_FILE"]).write_bytes(("PreToolUse fake.sh 42" + suffix + "\n").encode("ascii"))
sys.exit(7 if second else 0)
'''

# Answers any event and writes down how it was called.
ECHO = r'''
import json, os, sys
from pathlib import Path
data = json.load(sys.stdin)
with (Path(__file__).parent / "calls").open("a", encoding="utf-8", newline="\n") as f:
    print(json.dumps([sys.argv[1:], data["hook_event_name"], data.get("tool_name")]), file=f)
for key, suffix in [("TRACE", ""), ("TIMING", " attempts=1 start_ms=10 end_ms=13 ms=3 exit=0")]:
    Path(os.environ["CREW_HOOK_" + key + "_FILE"]).write_bytes(
        (sys.argv[1] + " fake.sh 42" + suffix + "\n").encode("ascii"))
'''


def variants(base, env):
    """PowerShell-tool and Codex cases reach the launcher as their own rows, with process counts."""
    echo = base / "echo.py"
    echo.write_bytes(ECHO.encode("utf-8", "strict"))
    prefix = base / "variants"

    def run(expected, launcher, events):
        cmd = [sys.executable, "-B", str(SCRIPT), "--launcher", launcher, "--runs", "1", "--events", events,
               "--out", str(prefix), "--load", "0", "--time-limit", "40"]
        done = subprocess.run(cmd, env=env, cwd=base, timeout=60, capture_output=True, check=False)
        assert done.returncode == expected, (done.returncode, done.stderr)
        return done

    names = ["PreToolUse", *bench["VARIANTS"]]
    run(0, f"fake:{echo}", ",".join(names))
    calls = {tuple(json.dumps(part) for part in json.loads(line))
             for line in (base / "calls").read_text(encoding="utf-8").splitlines()}
    want = {(json.dumps(argv), json.dumps(argv[0]), json.dumps(tool)) for argv, tool in [
        (["PreToolUse"], "Bash"),
        (["PreToolUse"], "PowerShell"),
        (["SessionStart", "--harness", "codex"], None),
        (["UserPromptSubmit", "--harness", "codex"], None),
        (["SubagentStart", "--harness", "codex"], None),
        (["PostToolUse", "--harness", "codex"], "apply_patch")]}
    assert calls == want, calls ^ want
    report = json.loads(prefix.with_suffix(".json").read_text(encoding="utf-8"))
    assert [row["event"] for row in report["summary"]] == names
    exact = os.name == "nt" or (sys.platform.startswith("linux") and shutil.which("strace"))
    for row in report["summary"]:
        assert row["procs_total"] == (1 if exact else UNKNOWN) and row["procs_rows"] == 1, row
    assert "only" in run(2, "codex", "PreToolUse").stderr.decode("utf-8", "replace")
    run(2, f"fake:{echo}", "PreToolUse:nope")


def alive(pid, recorded):
    """Whether the process recorded at `recorded` (epoch seconds) is still running."""
    if os.name == "nt":
        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        dll.OpenProcess.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(dll.OpenProcess(0x101000, False, pid))  # SYNCHRONIZE | QUERY_LIMITED
        if not handle:
            assert ctypes.get_last_error() in (5, 87)  # reused by a protected process, or gone
            return False
        try:
            times = (ctypes.c_uint64 * 4)()
            assert dll.GetProcessTimes(handle, *(ctypes.byref(times, i * 8) for i in range(4)))
            if times[0] / 1e7 - 11644473600 > recorded + 1:
                return False  # the pid was reused after ours was written down
            return dll.WaitForSingleObject(handle, 2000) != 0  # termination can lag TerminateJobObject
        finally:
            dll.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def gone(pid, seconds=5):
    """Bounded poll: True once the process is no longer running (a zombie counts as gone)."""
    end = time.monotonic() + seconds
    while True:
        if os.name == "nt":
            running = alive(pid, time.time())
        else:
            try:
                stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
                running = stat.rsplit(")", 1)[1].split()[0] != "Z"
            except (FileNotFoundError, ProcessLookupError):
                running = False
        if not running or time.monotonic() > end:
            return not running
        threading.Event().wait(.05)


def worker_deadline(base):
    """A burner ends by itself even while its parent stays alive."""
    ready = base / "ready-own"
    cmd = [sys.executable, "-I", "-S", "-c", bench["WORKER"], str(ready), "0", "1", str(os.getpid())]
    with subprocess.Popen(cmd) as proc:
        try:
            assert proc.wait(timeout=10) == 0
        finally:
            proc.kill()
    assert ready.exists()


def signals(base, fake, env):
    """The tool is signalled mid-load: no burner survives, and SIGTERM also removes the temp dir."""
    (base / "hang").touch()
    for case in ["kill"] if os.name == "nt" else ["terminate", "kill"]:
        (base / "hanging").unlink(missing_ok=True)
        (base / "pids").unlink(missing_ok=True)
        temp = base / f"signal-{case}"
        temp.mkdir()
        child_env = dict(env, TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
        cmd = [sys.executable, "-B", str(SCRIPT), "--launcher", f"fake:{fake}", "--runs", "1", "--events",
               "PreToolUse", "--out", str(base / case), "--load", "1", "--time-limit", "40"]
        pids = []
        with subprocess.Popen(cmd, env=child_env, cwd=base, stderr=subprocess.DEVNULL) as tool:
            try:
                end = time.monotonic() + 20
                while not (base / "hanging").exists():
                    assert tool.poll() is None and time.monotonic() < end, f"{case}: no loaded phase"
                    threading.Event().wait(.05)
                pids = [int(p) for p in bench["read"](base / "pids").split()]
                burner = pids[-1]
                getattr(tool, case)()
                tool.wait(timeout=10)
                assert gone(burner), f"{case}: burner {burner} still running"
                if case == "terminate":
                    assert tool.returncode == 143, tool.returncode
                    assert not list(temp.glob("crew-bench-*")), "temp dir left behind"
            finally:
                tool.kill()
                for pid in pids:
                    with suppress(OSError):
                        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    (base / "hang").unlink()


def probes(base):
    """CLDDEV-341: required setup commands get the run's time limit, and a failure names its cause."""
    def probe(limit, code, required=True):
        runner = bench["Runner"](base, dict(os.environ), time.perf_counter() + limit)
        return runner.probe([sys.executable, "-c", code], required=required)

    def failure(limit, code, kind):
        try:
            probe(limit, code)
        except kind as error:
            return str(error)
        raise AssertionError(f"required probe did not raise {kind.__name__}: {code}")

    slow = "import threading; threading.Event().wait(6); print('done')"
    assert probe(30, slow) == "done"
    said = failure(2, "import threading; threading.Event().wait(30)", TimeoutError)
    assert "timed out after" in said, said
    said = failure(30, "import sys; sys.stderr.write('index.lock exists'); sys.exit(3)", RuntimeError)
    assert "exit 3" in said and "index.lock exists" in said, said
    assert probe(30, "import sys; sys.exit(3)", required=False) is None


def checks(base):
    read = bench["read"]
    fake = base / "fake.py"
    fake.write_bytes(FAKE.encode("utf-8", "strict"))
    prefix = base / "result"
    env = bench["environment"](base, True)
    poisoned = "CLAUDE_BAD CODEX_BAD CREW_BAD API_KEY PASSWORD MY_TOKEN WEBHOOK SECRET CREDENTIAL"
    env.update(dict.fromkeys(poisoned.split(), "poison"))

    def run(expected, *args):
        cmd = [sys.executable, "-B", str(SCRIPT), "--launcher", f"fake:{fake}", "--runs", "1",
               "--events", "PreToolUse,Notification", "--out", str(prefix), *args]
        (base / "pids").unlink(missing_ok=True)
        done = subprocess.run(cmd, env=env, cwd=base, timeout=60, capture_output=True, check=False)
        assert done.returncode == expected, (done.returncode, done.stderr)
        if expected == 2:
            return None
        for pid in map(int, read(base / "pids").split()):
            assert not alive(pid, (base / "pids").stat().st_mtime), f"stray marker process {pid}"
        raw = read(prefix.with_suffix(".json"))
        md = read(prefix.with_suffix(".md"))
        assert "never-print-this" not in raw + md
        assert "skipped: could send real notifications" in md
        assert "| " + " | ".join(HEADER) + " |" in md
        report = json.loads(raw)
        assert META <= report["metadata"].keys()
        assert list(report["summary"][0]) == HEADER
        return report

    run(2, "--load", "0")
    run(2, "--time-limit", "10")
    project = base / "source"
    (project / ".crew").mkdir(parents=True)
    sentinel = b'{"sentinel":"never-print-this"}'
    (project / ".crew/config.json").write_bytes(sentinel)
    args = ["--load", "0", "--time-limit", "10", "--project", str(project)]
    run(2, *args, "--armed")
    report = run(0, *args)
    assert not (project / "fake-write").exists()
    assert report["metadata"]["config_sha256"][".crew/config.json"] == hashlib.sha256(sentinel).hexdigest()
    exact = os.name == "nt" or (sys.platform.startswith("linux") and shutil.which("strace"))
    timed = [item for item in report["samples"] if item.get("kind", "timed") == "timed"]
    assert len(timed) == 3
    for item in timed:
        assert item["procs_rows"] == 1 and item["rows"][0]["ms"] == 3
        assert item["wall_ms"] >= 50, item
    row = report["summary"][0]
    assert row["procs_total"] == (4 if exact else UNKNOWN), report["samples"]
    assert row["idle p50 ms"] >= 50 and row["timeouts"] == 0, row
    assert "(n<20)" in row["idle p95 ms"]
    # No timed sample may run under a tracer: tracing is what made Linux latency wrong.
    tracers = read(base / "tracers").split()
    assert tracers[:3] == ["0", "0", "0"], f"timed samples ran traced: {tracers}"

    loaded = run(0, "--load", "1", "--time-limit", "40")
    row = loaded["summary"][0]
    assert row["loaded p50 ms"] >= 50 and row["idle p50 ms"] >= 50, row
    assert row["procs_total"] == (4 if exact else UNKNOWN), row
    assert loaded["rows"][0][4] == 3 and row["timeouts"] == 0

    (base / "row-timeout").touch()
    slow = run(1, "--load", "0", "--time-limit", "20")
    assert slow["summary"][0]["timeouts"] == 1, slow["summary"]
    (base / "row-timeout").unlink()

    (base / "hang").touch()
    partial = run(3, "--load", "1", "--time-limit", "8", "--armed")
    seen = len(partial["samples"])
    assert seen >= 4 and (base / "hanging").exists(), f"setup too slow for the 8 s limit: {seen} samples"
    assert partial["summary"][0]["idle p50 ms"] == UNKNOWN
    assert partial["samples"][2]["exit"] == 7
    assert partial["metadata"]["truncated"] and partial["samples"][-1]["timed_out"]
    assert partial["metadata"]["duration_s"] < 13
    (base / "hang").unlink()

    print("ok   runs, reports and time limits")
    for name, part in (("variants", lambda: variants(base, env)), ("worker deadline", lambda: worker_deadline(base)),
                       ("signals", lambda: signals(base, fake, env)), ("probes", lambda: probes(base))):
        part()
        print(f"ok   {name}")  # one line per finished part: scripts/preflight.py counts them


def main():
    start = time.perf_counter()
    percentile = bench["percentile"]
    assert percentile([3, 1, 4, 2], 50) == 2
    assert percentile(list(range(1, 21)), 95) == 19
    assert percentile(list(range(1, 22)), 95) == 20
    assert percentile([], 50) == UNKNOWN
    line = "PreToolUse scope-guard.sh 231 attempts=2 start_ms=123 end_ms=140 ms=17"
    for note in (' first_said="first try failed"', ' fell_back="exit 1"', ''):
        for outcome in ("exit=0", "timeout"):
            row = bench["timing"](line + note + " " + outcome, bench["direct_rows"]({}))
            assert (row["ms"], row["attempts"], row["outcome"]) == (17, 2, outcome)
            assert row["flavour"] == ("bash" if "fell_back" in note else "direct")
    sys.path.insert(0, str(SCRIPT.parents[1] / "plugin/crew/hooks/scripts"))
    import crew_hook  # pylint: disable=import-outside-toplevel,import-error
    every = {name.removesuffix(".sh") for name in crew_hook.DIRECT}
    rows = bench["direct_rows"]
    assert rows({}, False) == rows({"MSYSTEM": "MINGW64"}, True) == every
    assert rows({}, True) == every - {"platform-sync"}
    with tempfile.TemporaryDirectory(prefix="crew-launcher-") as tmp:
        root = Path(tmp)
        off = {"CREW_HOOK_DIRECT": "0", "CLAUDE_PLUGIN_ROOT": tmp}
        assert rows(off, False) == set()
        dispatcher = root / "hooks/scripts/crew_hook.py"
        dispatcher.parent.mkdir(parents=True)
        dispatcher.write_bytes(b'env.get("CREW_HOOK_DIRECT")\n')
        assert rows(off, True) == rows(off, False) == set()
        dispatcher.write_bytes(b"direct = True\n")
        assert rows(off, False) == every
        missing = subprocess.run([sys.executable, "-B", str(SCRIPT), "--launcher", "ps1", "--plugin-root", tmp,
                                  "--load", "0", "--time-limit", "5", "--out", str(root / "out")],
                                 capture_output=True, timeout=10, check=False)
        assert missing.returncode == 2 and b"crew-hook.ps1" in missing.stderr, missing.stderr
    assert bench["timing"](line + " exit=0", set())["flavour"] == "bash"
    print("ok   percentiles and timing rows")
    with tempfile.TemporaryDirectory(prefix="crew-fake-") as tmp:
        checks(Path(tmp))
    print(f"measure-crew-hooks self-test passed ({time.perf_counter() - start:.2f}s)")


if __name__ == "__main__":
    main()
