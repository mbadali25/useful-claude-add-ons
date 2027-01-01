"""Measure crew launcher latency and process counts. No load without explicit opt-in."""
# pylint: disable=use-dict-literal
import argparse
import csv
import ctypes
import hashlib
import json
import math
import os
import platform
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from contextlib import ExitStack, contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path

WIN = os.name == "nt"
UNKNOWN = "could-not-tell"
ROOT = Path(__file__).resolve().parents[1]
COLUMNS = ("event", "procs_total", "procs_rows", "idle p50 ms", "idle p95 ms",
           "loaded p50 ms", "loaded p95 ms", "slowest row (loaded p50 ms)", "timeouts")
CASES = {
    "SessionStart": ("startup", dict(source="startup")),
    "UserPromptSubmit": ("plain", dict(prompt="hello", prompt_id="p-1")),
    "PreToolUse": ("bash-plain", dict(tool_name="Bash", tool_input=dict(command="ls -la"))),
    "PostToolUse": ("read", dict(tool_name="Read", tool_input=dict(file_path="{ROOT}/src/app.py"))),
    "SubagentStart": ("reviewer", dict(agent_type="crew:reviewer")),
    "PreCompact": ("manual", dict(trigger="manual")),
    "Notification": ("idle", dict(notification_type="idle_prompt", message="waiting")),
    "Stop": ("clean-tree", dict(stop_hook_active=False)),
}
# More cases, named EVENT:CASE on --events and in the report: event, payload case,
# fields, harness. The Codex ones are the rows crew_instructions.HOOK_TABLE registers.
VARIANTS = {
    "PreToolUse:powershell": ("PreToolUse", "powershell-plain", dict(
        tool_name="PowerShell", tool_input=dict(command="Get-ChildItem")), "claude"),
    "SessionStart:codex": ("SessionStart", "codex-session", dict(source="startup"), "codex"),
    "UserPromptSubmit:codex": ("UserPromptSubmit", "codex-plain", dict(prompt="hello"), "codex"),
    "SubagentStart:codex": ("SubagentStart", "codex-reviewer", dict(agent_type="reviewer"), "codex"),
    "PostToolUse:codex": ("PostToolUse", "codex-apply-patch", dict(
        tool_name="apply_patch", tool_input=dict(command="*** Update File: src/app.py")), "codex"),
}
# The rows the dispatcher starts without their wrapper: crew_hook.DIRECT's keys (the self-test compares them).
DIRECT = {"scope-guard", "cloud-guard", "env-guard", "role-write-guard", "approval-hook",
          "promote-gate", "crew-context", "completion-audit", "platform-sync", "notify",
          "handoff-read", "handoff-write", "context-watch"}


def read(path):
    with path.open(encoding="utf-8", errors="strict", newline=None) as stream:
        return stream.read()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data.encode("utf-8", "strict"))
            stream.close()
            tmp.replace(path)
        finally:
            stream.close()
            tmp.unlink(missing_ok=True)


def remaining(end):
    left = end - time.perf_counter()
    if left <= 0:
        raise TimeoutError
    return left


class Job:
    """Assign a suspended child before its first instruction. Parent stays outside the count."""
    def __init__(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = ctypes.c_void_p
        self.kernel = kernel
        self.handle = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION begins with two LARGE_INTEGERs and LimitFlags.
        size = 144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112
        limits = ctypes.create_string_buffer(size)
        ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000  # KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(self.handle, 9, limits, size):
            error = ctypes.WinError(ctypes.get_last_error())
            kernel.CloseHandle(self.handle)
            raise error

    def start(self, proc):
        child = ctypes.c_void_p(int(proc._handle))
        if not self.kernel.AssignProcessToJobObject(self.handle, child):
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.WinDLL("ntdll").NtResumeProcess(child):
            raise OSError("Could not resume child")

    def count(self):
        # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION, TotalProcesses after four times and PageFaultCount.
        info = ctypes.create_string_buffer(48)
        if self.kernel.QueryInformationJobObject(self.handle, 1, info, len(info), None):
            return ctypes.c_uint32.from_buffer(info, 36).value or UNKNOWN
        return UNKNOWN

    def close(self):
        self.kernel.TerminateJobObject(self.handle, 1)
        # Termination is asynchronous: a dying grandchild still holds its cwd, which
        # fails the temp-directory removal with WinError 32. Wait, bounded.
        info = ctypes.create_string_buffer(48)
        end = time.perf_counter() + 5
        while (time.perf_counter() < end
               and self.kernel.QueryInformationJobObject(self.handle, 1, info, len(info), None)
               and ctypes.c_uint32.from_buffer(info, 40).value):  # ActiveProcesses
            threading.Event().wait(.01)
        self.kernel.CloseHandle(self.handle)


def reap_orphans(protected):
    """Linux crew rows start new sessions. As subreaper we adopt even detached grandchildren."""
    children = Path(f"/proc/self/task/{os.getpid()}/children")
    end = time.perf_counter() + 2
    while True:
        adopted = set(map(int, read(children).split())) - protected
        if not adopted:
            return
        for pid in adopted:
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)  # pylint: disable=no-member
        for pid in adopted:
            with suppress(ChildProcessError):
                os.waitpid(pid, os.WNOHANG)  # pylint: disable=no-member
        remaining(end)


class Runner:
    def __init__(self, tmp, env, end):
        self.tmp, self.env, self.end = tmp, env, end
        self.active = set()
        if sys.platform.startswith("linux") and ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):
            raise OSError("Could not enable Linux child subreaper")

    @contextmanager
    def process(self, argv, *, env=None, cwd=None, stdin=None, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL):
        remaining(self.end)
        job = Job() if WIN else None
        proc = None
        try:
            flags = dict(creationflags=4) if WIN else dict(start_new_session=True)
            proc = subprocess.Popen(argv, env=env or self.env, cwd=cwd or self.tmp,
                                    stdin=stdin or subprocess.DEVNULL, stdout=stdout,
                                    stderr=stderr, **flags)
            self.active.add(proc.pid)
            if job:
                job.start(proc)
            yield proc, job
        finally:
            if job:
                job.close()
            if proc:
                if not WIN:
                    with suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)  # pylint: disable=no-member
                proc.kill()
                proc.wait(timeout=2)
                self.active.remove(proc.pid)
                if sys.platform.startswith("linux"):
                    reap_orphans(self.active)

    def probe(self, argv, cwd=None, required=False):
        if not argv[0]:
            if required:
                raise OSError("Missing executable")
            return None
        with tempfile.TemporaryFile(dir=self.tmp) as output, tempfile.TemporaryFile(dir=self.tmp) as errors:
            with self.process(argv, cwd=cwd, stdout=output, stderr=errors) as (proc, _):
                # A required command gets all that is left of the run; an optional one is capped.
                limit = remaining(self.end) if required else min(5, remaining(self.end))
                try:
                    # The margin keeps a required timeout past the run's end despite timer rounding.
                    code = proc.wait(timeout=limit + .05 if required else limit)
                except subprocess.TimeoutExpired:
                    if required:
                        raise TimeoutError(
                            f"Failed to run {argv[0]} {argv[1]}: timed out after {limit:.1f} s") from None
                    remaining(self.end)
                    code = None
            if code != 0:
                if required:
                    errors.seek(0)
                    said = errors.read().decode("utf-8", "replace").strip()
                    raise RuntimeError(f"Failed to run {argv[0]} {argv[1]}: exit {code}: {said}")
                return None
            output.seek(0)
            return output.read().decode("utf-8", "replace").strip()


def environment(tmp, isolated):
    keep = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE", "PROGRAMDATA",
            "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS", "LANG", "LC_ALL", "USERNAME", "USER", "TERM"}
    # Even in real-home mode a parent Git command must not redirect fixture writes
    # through GIT_DIR, GIT_INDEX_FILE, GIT_WORK_TREE or config overrides.
    env = {k: v for k, v in os.environ.items()
           if (k.upper() in keep if isolated else not k.upper().startswith("GIT_"))}
    if isolated:
        home = tmp / "home"
        (home / ".claude").mkdir(parents=True)
        for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
            env[name] = str(home)
        env["CLAUDE_CONFIG_DIR"] = str(home / ".claude")
    env.update(TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp), PYTHONDONTWRITEBYTECODE="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0",
               GIT_CONFIG_COUNT="0")
    return env


def snapshot(source, target, end):
    """Copy regular working files only. Never follow links, junctions or linked worktree pointers."""
    for item in source.iterdir():
        remaining(end)
        info = item.lstat()
        if item.name.lower() == ".git" or getattr(info, "st_file_attributes", 0) & 0x400:
            continue
        dest = target / item.name
        if stat.S_ISDIR(info.st_mode):
            dest.mkdir()
            snapshot(item, dest, end)
        elif stat.S_ISREG(info.st_mode):
            with item.open("rb") as src, dest.open("xb") as dst:
                while chunk := src.read(1024 * 1024):
                    remaining(end)
                    dst.write(chunk)


@contextmanager
def workspace(seconds=10):
    """A temp directory whose removal is retried: Windows releases a dead process's cwd late."""
    tmp = tempfile.TemporaryDirectory(prefix="crew-bench-")
    try:
        yield tmp.name
    finally:
        end = time.perf_counter() + seconds
        while True:
            try:
                tmp.cleanup()
                break
            except OSError as exc:
                if time.perf_counter() >= end:
                    print(f"Could not remove {tmp.name}: {exc}", file=sys.stderr)
                    break
                threading.Event().wait(.05)


def project(args, runner, git):
    path = runner.tmp / "project"
    path.mkdir()
    if args.project != "fixture":
        snapshot(Path(args.project).resolve(), path, runner.end)
    if args.armed:
        # The guard modes record_golden_hooks.py arms. No tickets or environments are set up.
        write(path / ".crew/config.json", json.dumps(
            {"scope": {"mode": "block"},
             "guards": {"cloudGuard": "block", "envGuard": "block", "roleWrites": "block"}}) + "\n")
    if args.armed or (path / ".crew/verify.json").is_file():
        # Never run a copied project's verification commands against absolute paths.
        write(path / ".crew/verify.json", '{"rules":[],"default":[],"unmapped":"pass"}\n')
    runner.probe([git, "init", "--quiet", "--template="], path, required=True)
    runner.probe([git, "add", "-f", "."], path, required=True)
    runner.probe([git, "-c", "core.hooksPath=" + os.devnull, "-c", "user.name=Bench",
                  "-c", "user.email=bench@example.invalid",
                  "commit", "--allow-empty", "-qm", "fixture"], path, required=True)
    return path


def layers(path, home):
    hashes = {}
    for label, file in [(".crew/config.json", path / ".crew/config.json"),
                        ("~/.claude/crew/config.json", home / ".claude/crew/config.json")]:
        try:
            data = file.read_bytes()
        except FileNotFoundError:
            continue
        hashes[label] = hashlib.sha256(data).hexdigest()
    return ("both" if len(hashes) == 2 else next(iter(hashes), "none")), hashes


def event_case(label):
    """(event, payload case, fields, harness) for an --events name."""
    return VARIANTS[label] if label in VARIANTS else (label, *CASES[label], "claude")


def payload(root, label, armed, path):
    event, case, fields, _ = event_case(label)
    name = f"{case}.{'armed' if armed else 'unarmed'}.json"
    try:
        data = read(root / "tests/golden_hooks" / event / name)
    except FileNotFoundError:
        name = "embedded fallback"
        raw = json.dumps(dict(hook_event_name=event, session_id="s-1", cwd="{ROOT}", **fields))
    else:
        golden = json.loads(data)
        if not isinstance(golden, dict) or not isinstance(golden.get("payload"), str):
            raise ValueError(f"Invalid golden {name}")
        raw = golden["payload"]
    raw = raw.replace("{ROOT}", json.dumps(path.as_posix())[1:-1])
    if not isinstance(json.loads(raw), dict):
        raise ValueError(f"Invalid payload {name}")
    return raw.encode("utf-8", "strict"), name


def direct_rows(env, windows=WIN):
    """The rows that skip their wrapper in `env`, on every system since crew 2.0.286. On Windows
    platform-sync does so only under Git Bash, as crew_hook.direct_plan has it."""
    if env.get("CREW_HOOK_DIRECT") == "0":
        root = Path(env.get("CLAUDE_PLUGIN_ROOT", ROOT / "plugin/crew"))
        try:
            with (root / "hooks/scripts/crew_hook.py").open(encoding="utf-8", errors="strict", newline="") as src:
                source = src.read()
        except (OSError, UnicodeError):
            return set()
        if re.search(r"""['"]CREW_HOOK_DIRECT['"]""", source):
            return set()
    return DIRECT - {"platform-sync"} if windows and not env.get("MSYSTEM") else DIRECT


def timing(line, direct=()):
    match = re.fullmatch(
        r"(\S+) (.+) (\d+) attempts=(\d+) start_ms=\d+ end_ms=\d+ ms=(\d+)"
        r'((?: (?:first_said|fell_back)="(?:[^"\\]|\\.)*")*) (timeout|exit=(?:None|-?\d+))', line)
    if not match:
        raise ValueError("Invalid crew timing record")
    event, argv, pid, attempts, ms, notes, outcome = match.groups()
    script = argv.split()[0]
    flavour = "ps1" if script.endswith(".ps1") else "bash"
    if script.removesuffix(".sh") in direct and " fell_back=" not in notes:
        flavour = "direct"
    return dict(event=event, script=script, flavour=flavour, pid=int(pid),
                ms=int(ms), attempts=int(attempts), outcome=outcome)


def strace_count(path):
    """Count successful process creations, including resumed syscalls, excluding thread clones."""
    pending = {}
    total = 1
    launched = False
    for line in read(path).split("\n"):
        parts = line.split(maxsplit=1)
        if len(parts) != 2:
            continue
        pid, call = parts
        if call.startswith("execve(") and call.endswith("= 0"):
            launched = True
        if call.endswith("<unfinished ...>"):
            pending[pid] = call
            continue
        if call.startswith("<... "):
            call = pending.pop(pid, "") + call
        if re.match(r"(clone3?|v?fork)\(", call) and re.search(r"= [1-9]\d*$", call):
            if "CLONE_THREAD" not in call:
                total += 1
    return total if launched and not pending else UNKNOWN


def wait_sample(proc, end, sampled):
    if not sampled:
        if WIN:
            return proc.wait(timeout=remaining(end)), None
        # POSIX Popen.wait(timeout) can add up to 50 ms of polling latency.
        done = threading.Event()

        def wait_exit():
            proc.wait()
            done.set()

        threading.Thread(target=wait_exit, daemon=True).start()
        if not done.wait(remaining(end)):
            raise TimeoutError
        return proc.returncode, None
    import psutil  # optional, only for --count sample  # pylint: disable=import-error
    seen = {proc.pid}
    try:
        parent = psutil.Process(proc.pid)
    except psutil.Error:
        return proc.wait(timeout=remaining(end)), UNKNOWN
    while proc.poll() is None:
        with suppress(psutil.Error):
            seen.update(p.pid for p in parent.children(recursive=True))
        try:
            proc.wait(timeout=min(.005, remaining(end)))
        except subprocess.TimeoutExpired:
            continue
    return proc.returncode, f">={len(seen)} (sampled lower bound)"


def separate_count(count):
    """True when counting processes slows the launcher, so it needs samples of its own."""
    return count == "sample" or (sys.platform.startswith("linux") and shutil.which("strace") is not None)


def sample(runner, argv, path, label, data, timeout, number, count, counting):
    event = event_case(label)[0]
    trace = runner.tmp / f"{number}.crew-trace"
    times = runner.tmp / f"{number}.timing.crew-trace"
    log = runner.tmp / f"{number}.strace"
    env = dict(runner.env, CREW_HOOK_TRACE_FILE=str(trace), CREW_HOOK_TIMING_FILE=str(times))
    separate = separate_count(count)
    tracer = shutil.which("strace") if counting and separate and count == "auto" else None
    sampled = counting and count == "sample"
    if tracer:
        argv = [tracer, "-f", "-qq", "-e", "trace=execve,clone,clone3,fork,vfork", "-o", str(log), *argv]
    result = dict(event=label, wall_ms=UNKNOWN, exit=None, timed_out=False, rows=[],
                  procs_total=UNKNOWN, procs_rows=UNKNOWN)
    with tempfile.TemporaryFile(dir=runner.tmp) as inp:
        inp.write(data)
        inp.seek(0)
        start = time.perf_counter()
        end = min(runner.end, start + timeout)
        try:
            with runner.process(argv, env=env, cwd=path, stdin=inp) as (proc, job):
                try:
                    code, lower = wait_sample(proc, end, sampled)
                    finished = time.perf_counter()
                    result.update(exit=code, timed_out=finished > end)
                    if not counting:
                        result["wall_ms"] = round((finished - start) * 1000, 3)
                except (TimeoutError, subprocess.TimeoutExpired):
                    result["timed_out"] = True
                    lower = None
                if lower or (job and not separate):
                    result["procs_total"] = lower or job.count()
        except TimeoutError:
            result["timed_out"] = True
        except OSError as exc:
            result["error"] = f"launch failure ({exc.errno})"
    if tracer and not result["timed_out"]:
        with suppress(OSError, UnicodeError):
            result["procs_total"] = strace_count(log)
    direct = direct_rows(env)
    try:
        lines = read(trace).rstrip("\n").split("\n")
        if all(re.fullmatch(re.escape(event) + r" .+ \d+", line) for line in lines):
            result["procs_rows"] = len(lines)
        rows = [timing(line, direct) for line in read(times).rstrip("\n").split("\n")]
        if len(rows) != result["procs_rows"] or any(row["event"] != event for row in rows):
            raise ValueError
        result["rows"] = rows
        if any(row["outcome"] != "exit=0" for row in rows):
            result["error"] = "row failed or timed out"
    except (OSError, ValueError):
        result.setdefault("error", "missing or invalid instrumentation")
    if result["timed_out"]:
        result["error"] = "launcher timeout"
    elif result["exit"] != 0:
        result.setdefault("error", f"launcher exit {result['exit']}")
    return result


# A worker outlives neither its deadline nor its parent, even when the parent is killed outright.
# Windows needs no parent check: closing the parent's job handle kills the worker.
WORKER = """
import ctypes, os, sys, threading, time, subprocess
from pathlib import Path
rate, seconds, parent = int(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])
if sys.platform.startswith("linux"):
    ctypes.CDLL(None).prctl(1, 9, 0, 0, 0)  # PR_SET_PDEATHSIG, SIGKILL
end = time.monotonic() + seconds


def wanted():
    return time.monotonic() < end and (os.name == "nt" or os.getppid() == parent)


Path(sys.argv[1]).write_bytes(str(os.getpid()).encode("ascii"))
if not rate:
    while wanted():
        for _ in range(100000):
            pass
wait = threading.Event()
while rate and wanted():
    start = time.perf_counter()
    subprocess.run([sys.executable, '-I', '-S', '-c', 'pass'], timeout=5, check=True)
    wait.wait(max(0, 1/rate - (time.perf_counter() - start)))
"""


def load_workers(stack, runner, args):
    workers = []
    for i in range(args.load + bool(args.spawn_storm)):
        ready = runner.tmp / f"ready-{i}"
        rate = args.spawn_storm if i == args.load else 0
        proc, _ = stack.enter_context(runner.process([sys.executable, "-I", "-S", "-c", WORKER, str(ready),
                                                      str(rate), str(remaining(runner.end) + 5),
                                                      str(os.getpid())]))
        workers.append(proc)
        while not ready.exists():
            if proc.poll() is not None:
                raise RuntimeError("Load worker failed to start")
            threading.Event().wait(min(.01, remaining(runner.end)))
    return workers


def load_figure(runner):
    try:
        if not WIN:
            return os.getloadavg()[0]  # pylint: disable=no-member
        raw = runner.probe([shutil.which("typeperf"), r"\Processor(_Total)\% Processor Time", "-sc", "1"])
        for fields in csv.reader((raw or "").split("\n")):
            if len(fields) == 2:
                with suppress(ValueError):
                    value = float(fields[1].replace(",", "."))
                    if math.isfinite(value) and 0 <= value <= 100:
                        return value
    except OSError:
        remaining(runner.end)
    return UNKNOWN


def percentile(values, p):
    if not values:
        return UNKNOWN
    value = sorted(values)[math.ceil(len(values) * p / 100) - 1]
    return f"{value} (n<20)" if p == 95 and len(values) < 20 else value


def summarize(report):
    summary, details, overhead = [], [], {}
    totals, costs = [], []
    for event in report["events"]:
        measured = [s for s in report["samples"] if s["event"] == event and not s["warmup"]]
        samples = [s for s in measured if s["kind"] == "timed"]
        valid = [s for s in samples if "error" not in s]
        counted = [s for s in measured if s["kind"] == "count"]
        walls, rows = defaultdict(list), defaultdict(list)
        for s in valid:
            walls[s["phase"]].append(s["wall_ms"])
            for row in s["rows"]:
                rows[row["script"], row["flavour"]].append((s["phase"], row))
        slow = []
        for (script, flavour), entries in sorted(rows.items()):
            medians = [percentile([r["ms"] for ph, r in entries if ph == phase], 50)
                       for phase in ("idle", "loaded")]
            details.append([event, script, flavour, *medians, sum(r["attempts"] > 1 for _, r in entries)])
            if medians[1] != UNKNOWN:
                slow.append((medians[1], script))
                costs.append((medians[1], event, script, flavour))
        latency = [percentile(walls[phase], p) for phase in ("idle", "loaded") for p in (50, 95)]
        counts = []
        for key in ("procs_total", "procs_rows"):
            source = valid
            if key == "procs_total" and counted:
                source = [s for s in counted if "error" not in s]
            values = [s[key] for s in source]
            if not values or UNKNOWN in values:
                counts.append(UNKNOWN)
            elif isinstance(values[0], str):
                n = percentile([int(v.split()[0][2:]) for v in values], 50)
                counts.append(f">={n} (sampled lower bound)")
            else:
                counts.append(percentile(values, 50))
        if counts[0] != UNKNOWN:
            totals.append((int(str(counts[0]).split()[0].removeprefix(">=")), event, counts[0]))
        slowest = UNKNOWN
        overhead[event] = UNKNOWN
        if slow:
            ms, name = max(slow)
            slowest = f"{name} ({ms})"
            overhead[event] = round(latency[2] - ms, 3)
        timeouts = sum(s["timed_out"] or any(r["outcome"] == "timeout" for r in s["rows"]) for s in samples)
        summary.append(dict(zip(COLUMNS, [event, *counts, *latency, slowest, timeouts], strict=True)))
    report.update(summary=summary, rows=details, top_rows=sorted(costs, reverse=True)[:3],
                  highest_procs=max(totals)[1:] if totals else UNKNOWN, derived_overhead_ms=overhead)


def table_line(values):
    return "| " + " | ".join(str(v).replace("|", r"\|").replace("\n", " ") for v in values) + " |"


def markdown(report):
    lines = ["# Crew hook measurements", "", "~~~json", json.dumps(report["metadata"], indent=2), "~~~", "",
             "Counts are medians across successful measured samples. Where counting slows the launcher "
             "(strace on Linux, --count sample) procs_total comes from separate samples that are not timed, "
             "so no latency here includes tracing. Row flavour is inferred from the "
             "dispatcher routes and fallback records. Windows counts are could-not-tell for breakaway children.",
             "", table_line(COLUMNS), table_line(["---"] * len(COLUMNS))]
    lines.extend(table_line(row.values()) for row in report["summary"])
    lines.extend(["", "| event | script | flavour | idle p50 | loaded p50 | attempts>1 count |",
                  table_line(["---"] * 6)])
    lines.extend(table_line(row) for row in report["rows"])
    lines.extend(["", "## Dominant costs", "", "Top rows by loaded p50 ms", ""])
    lines.extend(f"- {event} {script} ({flavour}) {ms} ms" for ms, event, script, flavour in report["top_rows"])
    if not report["top_rows"]:
        lines.append(UNKNOWN)
    lines += ["", f"Highest observed procs_total {report['highest_procs']}", "",
              "Launcher overhead in ms (*derived*, loaded wall p50 minus max row p50)", ""]
    lines.extend(f"- {event} {value}" for event, value in report["derived_overhead_ms"].items())
    lines += ["", "## Skips and failures", ""]
    lines.extend(f"- {event} {why}" for event, why in report["skipped"].items())
    for i, s in enumerate(report["samples"]):
        if "error" in s:
            lines.append(f"- Sample {i} {s['event']} {s['phase']} warmup={s['warmup']} {s['error']}")
    return "\n".join(lines) + "\n"


def bash_path(runner, git):
    if not WIN:
        return shutil.which("bash")
    candidates = []
    if git:
        # git.exe sits at <Git>/cmd, <Git>/bin or <Git>/{mingw64,ucrt64}/bin.
        candidates.extend(up / "bin/bash.exe" for up in list(Path(git).resolve().parents)[1:3])
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if key in os.environ:
            candidates.append(Path(os.environ[key]) / ("Programs" if key == "LOCALAPPDATA" else "")
                              / "Git/bin/bash.exe")
    for path in candidates:
        if path.is_file() and (path.parents[1] / "usr/bin/msys-2.0.dll").is_file():
            if runner.probe([str(path), "--noprofile", "--norc", "-c", "echo \"$OSTYPE\""]) in ("msys", "cygwin"):
                return str(path.resolve())
    return None


def setup(args, runner, meta):
    git = shutil.which("git")
    root = args.plugin_root
    path = project(args, runner, git)
    env = runner.env
    env.update(CLAUDE_PROJECT_DIR=str(path), CLAUDE_PLUGIN_ROOT=str(root))
    home = Path(env.get("HOME") or env.get("USERPROFILE") or Path.home())
    meta["config_layer"], meta["config_sha256"] = layers(path, home)
    meta["ref"] = runner.probe([git, "rev-parse", "HEAD"], root) or UNKNOWN
    status = runner.probe([git, "-c", "core.fsmonitor=false", "status", "--porcelain"], root)
    meta["dirty"] = UNKNOWN if status is None else bool(status)
    manifest = json.loads(read(root / ".claude-plugin/plugin.json"))
    if isinstance(manifest, dict) and isinstance(manifest.get("version"), str):
        meta["crew_version"] = manifest["version"]
    bash = bash_path(runner, git)
    meta["bash"] = dict(path=bash or UNKNOWN, version=(runner.probe([bash, "--version"]) or UNKNOWN).split("\n")[0])
    scripts = root / "hooks/scripts"
    if args.launcher == "sh":
        if not bash or meta["bash"]["version"] == UNKNOWN:
            raise RuntimeError("Could not resolve Bash")
        cmd = [bash, (scripts / "crew-hook.sh").as_posix()]
    elif args.launcher == "ps1":
        pwsh = shutil.which("pwsh")
        meta["pwsh"] = runner.probe([pwsh, "--version"], required=True)
        meta["carrier"] = "Codex carrier"
        cmd = [pwsh, "-NoProfile", "-NonInteractive", "-File", str(scripts / "crew-hook.ps1")]
    elif args.launcher == "codex":
        # What crew_instructions writes into Codex's hooks: commandWindows, else command.
        meta["carrier"] = "Codex registration"
        if WIN:
            shell = shutil.which("pwsh") or shutil.which("powershell")  # the order Codex looks in
            if not shell:
                raise RuntimeError("Could not resolve PowerShell")
            quoted = ["'" + str(p).replace("'", "''") + "'" for p in (sys.executable, scripts / "crew_hook.py")]
            cmd = [shell, "-NoProfile", "-Command", "& " + " ".join(quoted)]  # -Command joins the event and flags on
        else:
            cmd = [bash, (scripts / "crew-hook.sh").as_posix()]
    elif args.launcher == "direct":
        # The spike: the dispatcher with no shell in front of it, as an exec-form
        # hook would start it. Nothing registers this. It has none of what the shell
        # launcher adds: finding python, the outer deadline, failing closed on a crash.
        meta["carrier"] = "no shell (spike, not registered)"
        cmd = [sys.executable, str(scripts / "crew_hook.py")]
    else:
        cmd = [sys.executable, "-I", "-S", str(Path(args.launcher[5:]).resolve())]
    return path, cmd


def benchmark(args, runner, report):
    meta = report["metadata"]
    path, cmd = setup(args, runner, meta)
    events = {}
    for event in report["events"]:
        if event not in report["skipped"]:
            events[event], meta["payload_sources"][event] = payload(args.plugin_root, event, args.armed, path)
    if not events:
        return
    fake = args.launcher.startswith("fake:")
    if not fake:
        meta["load_before"] = load_figure(runner)
    progress = ""
    for phase in (["idle", "loaded"] if args.load else ["idle"]):
        with ExitStack() as stack:
            workers = load_workers(stack, runner, args) if phase == "loaded" else []
            if workers and not fake:
                meta["load_during"] = load_figure(runner)
            for event, data in events.items():
                progress += f"{phase} {event}\n"
                if args.status_file:
                    write(args.status_file, progress)
                # Timed samples first (two warm-ups), then any untimed counting samples.
                plan = [("timed", index < 2) for index in range(args.runs + 2)]
                if separate_count(args.count):
                    plan += [("count", False)] * min(args.runs, 3)
                for kind, warmup in plan:
                    remaining(runner.end)
                    if any(p.poll() is not None for p in workers):
                        raise RuntimeError("Load worker exited early")
                    name, *_, harness = event_case(event)
                    flag = "-Harness" if cmd[-1].endswith(".ps1") else "--harness"
                    extra = [flag, harness] if harness != "claude" else []
                    item = sample(runner, [*cmd, name, *extra], path, event, data, args.timeouts[event],
                                  len(report["samples"]), args.count, kind == "count")
                    item.update(phase=phase, warmup=warmup, kind=kind)
                    report["samples"].append(item)
                    remaining(runner.end)
                    if any(p.poll() is not None for p in workers):
                        raise RuntimeError("Load worker exited early")


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", default="sh", help="sh, ps1 (Codex carrier under pwsh), codex (Codex's own "
                        "registration), direct (no shell, a spike), or fake:PATH")
    parser.add_argument("--events", help="comma-separated event names, or EVENT:CASE for "
                        + ", ".join(VARIANTS) + ". Default: every registered event, or with "
                        "--launcher codex every Codex case")
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--load", type=int, required=True, help="burners, 0 for idle only")
    parser.add_argument("--spawn-storm", type=int, default=0, help="extra spawns/s while loaded")
    parser.add_argument("--time-limit", type=float, required=True, help="whole run in seconds")
    parser.add_argument("--project", default="fixture", help="fixture or PATH copied without git history or links")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--armed", action="store_true")
    group.add_argument("--unarmed", dest="armed", action="store_false")
    parser.add_argument("--home", choices=("isolated", "real"), default="isolated",
                        help="real allows hooks to read and write your real home")
    parser.add_argument("--allow-notify", action="store_true", help="allow real notifications in either home mode")
    parser.add_argument("--plugin-root", type=Path, default=ROOT / "plugin/crew")
    parser.add_argument("--out", required=True, help="prefix for .json and .md")
    parser.add_argument("--status-file", type=Path)
    parser.add_argument("--count", choices=("auto", "sample"), default="auto",
                        help="sample polls with psutil; it and Linux strace count in separate untimed samples")
    args = parser.parse_args()
    if (args.runs < 1 or min(args.load, args.spawn_storm) < 0
            or not math.isfinite(args.time_limit) or args.time_limit <= 0):
        parser.error("runs and time-limit must be positive and load and spawn-storm nonnegative")
    if not args.load and args.spawn_storm:
        parser.error("--spawn-storm needs a loaded phase")
    is_fake = args.launcher.startswith("fake:") and Path(args.launcher[5:]).is_file()
    if args.launcher not in ("sh", "ps1", "codex", "direct") and not is_fake:
        parser.error("expected sh, ps1, codex, direct or fake:PATH")
    args.plugin_root = args.plugin_root.resolve()
    if args.launcher == "ps1" and not (args.plugin_root / "hooks/scripts/crew-hook.ps1").is_file():
        parser.error("--launcher ps1 needs crew-hook.ps1, which is missing from this plugin")
    protected = [args.plugin_root, ROOT / ".crew", Path.home() / ".claude"]
    if args.project != "fixture":
        source = Path(args.project).resolve()
        if args.armed or not source.is_dir() or Path(tempfile.gettempdir()).resolve().is_relative_to(source):
            parser.error("need an existing project outside the temp directory's ancestry and no --armed")
        protected.append(source)
    outputs = [Path(args.out + ext) for ext in (".json", ".md")]
    if args.status_file:
        outputs.append(args.status_file)
    if any(p.resolve().is_relative_to(base.resolve()) for p in outputs for base in protected):
        parser.error("output inside protected directory")
    if len(set(p.resolve() for p in outputs)) != len(outputs):
        parser.error("outputs must be distinct")
    config = json.loads(read(args.plugin_root / "hooks/hooks.json"))
    if not isinstance(config, dict) or not isinstance(config.get("hooks"), dict):
        raise ValueError("Invalid hook registrations")
    args.timeouts = {}
    for event, entries in config["hooks"].items():
        if event not in CASES or not isinstance(entries, list) or len(entries) != 1:
            raise ValueError("Unexpected registration")
        hooks = entries[0].get("hooks") if isinstance(entries[0], dict) else None
        if not isinstance(hooks, list) or len(hooks) != 1 or not isinstance(hooks[0], dict):
            raise ValueError("Expected a single hook")
        seconds = hooks[0].get("timeout")
        if type(seconds) is not int or seconds <= 0:  # pylint: disable=unidiomatic-typecheck
            raise ValueError("Invalid registration timeout")
        args.timeouts[event] = seconds
    codex = [name for name, variant in VARIANTS.items() if variant[3] == "codex"]
    for name, variant in VARIANTS.items():
        if variant[0] in args.timeouts:
            args.timeouts[name] = args.timeouts[variant[0]]
    if args.events is None:
        args.events = codex if args.launcher == "codex" else [e for e in args.timeouts if e not in VARIANTS]
    else:
        args.events = args.events.split(",")
    if args.launcher == "codex" and set(args.events) - set(codex):
        parser.error("--launcher codex runs the Codex cases only")
    if not args.events or len(set(args.events)) != len(args.events) or set(args.events) - args.timeouts.keys():
        parser.error("unknown or repeated event")
    return args


def stop_on_signal():
    """Turn SIGTERM and SIGHUP into SystemExit so every finally block runs. Later ones are ignored."""
    names = [getattr(signal, name) for name in ("SIGTERM", "SIGHUP") if hasattr(signal, name)]

    def stop(number, _frame):
        for name in names:
            signal.signal(name, signal.SIG_IGN)
        sys.exit(128 + number)

    for name in names:
        signal.signal(name, stop)


def main():
    stop_on_signal()
    start = time.perf_counter()
    started = datetime.now(timezone.utc).isoformat()
    args = arguments()
    meta = dict(ref=UNKNOWN, dirty=UNKNOWN, crew_version=UNKNOWN, host=socket.gethostname(),
                os=f"{platform.system()} {platform.release()} {platform.version()}",
                cpu_count=os.cpu_count() or UNKNOWN, python=platform.python_version(), bash=UNKNOWN,
                launcher=args.launcher, load=args.load, spawn_storm=args.spawn_storm, runs=args.runs,
                armed=args.armed, config_layer=UNKNOWN, home=args.home, CREW_HOOK_DIRECT="unset",
                started_utc=started, truncated=False, payload_sources={}, count=args.count,
                load_before=UNKNOWN, load_during=UNKNOWN, load_metric="CPU %" if WIN else "1-minute load",
                project="fixture" if args.project == "fixture" else "temporary snapshot")
    skipped = {}
    if "Notification" in args.events and not args.allow_notify:
        skipped["Notification"] = "skipped: could send real notifications"
    report = dict(metadata=meta, events=args.events, skipped=skipped, samples=[])
    end = start + args.time_limit
    try:
        with workspace() as tmp:
            env = environment(Path(tmp), args.home == "isolated")
            meta["CREW_HOOK_DIRECT"] = env.get("CREW_HOOK_DIRECT", "unset")
            benchmark(args, Runner(Path(tmp), env, end), report)
        remaining(end)
    except TimeoutError as error:
        if time.perf_counter() < end:
            raise
        if str(error):
            print(error, file=sys.stderr)
        meta["truncated"] = True
    meta["duration_s"] = round(time.perf_counter() - start, 3)
    summarize(report)
    write(Path(args.out + ".json"), json.dumps(report, indent=2) + "\n")
    write(Path(args.out + ".md"), markdown(report))
    if meta["truncated"]:
        return 3
    if any("error" in s for s in report["samples"]):
        print("Some samples failed. See report for details.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, ImportError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
