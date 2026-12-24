"""CLDDEV-134 smoke test. Only uses a temporary fake launcher."""
import ctypes
import hashlib
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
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
                              "import threading; threading.Event().wait(15)" if hang else "pass", marker],
                             start_new_session=os.name != "nt")
    children.append(child)
with (base / "pids").open("a", encoding="utf-8", errors="strict", newline="\n") as f:
    print(os.getpid(), *(p.pid for p in children), file=f)
    if hang:
        print(int((temp / "ready-0").read_bytes()), file=f)
if hang:
    (base / "hanging").touch()
for child in children:
    child.wait(timeout=18)
threading.Event().wait(.003)
for key, suffix in [("TRACE", ""), ("TIMING", " attempts=1 start_ms=10 end_ms=13 ms=3 exit=0")]:
    Path(env["CREW_HOOK_" + key + "_FILE"]).write_bytes(("PreToolUse fake.sh 42" + suffix + "\n").encode("ascii"))
sys.exit(7 if second else 0)
'''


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
        done = subprocess.run(cmd, env=env, cwd=base, timeout=12, capture_output=True, check=False)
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
    assert len(report["samples"]) == 3
    for item in report["samples"]:
        assert item["procs_total"] == (4 if exact else UNKNOWN), item
        assert item["procs_rows"] == 1 and item["rows"][0]["ms"] == 3
    assert "(n<20)" in report["summary"][0]["idle p95 ms"]
    (base / "hang").touch()
    partial = run(3, "--load", "1", "--time-limit", "3", "--armed")
    assert partial["summary"][0]["idle p50 ms"] == UNKNOWN
    assert partial["samples"][2]["exit"] == 7
    assert (base / "hanging").exists() and partial["metadata"]["truncated"]
    assert partial["samples"][-1]["timed_out"]
    assert partial["metadata"]["duration_s"] < 5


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
            row = bench["timing"](line + note + " " + outcome, True)
            assert (row["ms"], row["attempts"], row["outcome"]) == (17, 2, outcome)
            assert row["flavour"] == ("bash" if "fell_back" in note else "direct")
    with tempfile.TemporaryDirectory(prefix="crew-fake-") as tmp:
        checks(Path(tmp))
    print(f"measure-crew-hooks self-test passed ({time.perf_counter() - start:.2f}s)")


if __name__ == "__main__":
    main()
