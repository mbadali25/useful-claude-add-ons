"""Machine load, stabilised tiers and per-user admission slots."""
import argparse
import contextlib
import ctypes
import json
import math
import os
from pathlib import Path
import threading
import time
import uuid

import crew_config
import crew_coord
import crew_migrate
import crew_state

MAX_AGE = 300  # seconds; an older cached reading is dropped, not stabilised against
CORRUPT_AGE = 3600  # seconds before an unparseable slot file is taken for a crash remnant
RANK = {"idle": 0, "busy": 1,"unknown": 1, "overloaded": 2}
ERRORS = (OSError, TypeError, ValueError, IndexError, KeyError, ZeroDivisionError, OverflowError,
          AttributeError, RecursionError)


def _probe(reader):
    try:
        return reader()
    except ERRORS:
        return None


def _text(path):
    return path.read_bytes().decode("ascii", errors="strict")


def _positive(value):
    number = int(value)
    if number <= 0:
        raise ValueError("expected positive count")
    return number


def _groups(proc, root):
    """Include ancestor limits, also when the process is in a delegated subtree."""
    try:
        membership = _text(proc / "self/cgroup")
    except FileNotFoundError:
        return [root]
    for line in membership.split("\n"):
        if line.startswith("0::/"):
            parts = line[4:].split("/")
            if ".." in parts:
                raise ValueError("cgroup outside mount")
            return [root.joinpath(*parts[:i]) for i in range(len(parts)+1)]
    return []


def _limit(path):
    try:
        return _text(path).strip()
    except FileNotFoundError:
        return "max"


def linux_signals(proc=Path("/proc"), cgroup=Path("/sys/fs/cgroup")):
    """Load average as a percentage of effective logical CPUs can exceed 100."""
    def cpu():
        count = _positive(os.cpu_count())
        for group in _groups(proc, cgroup):
            quota = _limit(group / "cpu.max").split()
            if quota[0] != "max":
                count = min(count, _positive(quota[0]) / _positive(quota[1]))
        return 100 * float(_text(proc / "loadavg").split()[0]) / count

    def memory():
        fields = {line.split(":")[0]: int(line.split()[1]) * 1024
                  for line in _text(proc / "meminfo").split("\n")
                  if line.startswith(("MemAvailable:", "MemTotal:"))}
        available = 100 * fields["MemAvailable"] / _positive(fields["MemTotal"])
        if not 0 <= available <= 100:
            raise ValueError("invalid memory")
        for group in _groups(proc, cgroup):
            limit = _limit(group / "memory.max")
            if limit != "max":
                used = int(_text(group / "memory.current"))
                if used < 0:
                    raise ValueError("invalid usage")
                total = _positive(limit)
                available = min(available, 100 * max(0, total - used) / total)
        return available

    return {"cpuPct": _probe(cpu), "freeMemPct": _probe(memory)}


class _Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                ("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                ("remaining", ctypes.c_uint64 * 5)]


class _Performance(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("commit", ctypes.c_size_t),
                ("limit", ctypes.c_size_t), ("remaining", ctypes.c_size_t * 8),
                ("counts", ctypes.c_uint32 * 3)]


def _call(library, name, *args):
    function = getattr(ctypes.WinDLL(library), name)
    function.argtypes = [ctypes.POINTER(type(arg)) for arg in args]
    values = [ctypes.byref(arg) for arg in args]
    if name == "GetPerformanceInfo":
        function.argtypes = [*function.argtypes, ctypes.c_uint32]
        values.append(ctypes.sizeof(args[0]))
    function.restype = ctypes.c_int
    if not function(*values):
        raise OSError(name)


def windows_signals():
    """GetSystemTimes kernel time includes idle time."""
    def sample():
        times = [ctypes.c_uint64() for _ in range(3)]
        _call("kernel32", "GetSystemTimes", *times)
        return [item.value for item in times]

    def cpu():
        before = sample()
        threading.Event().wait(0.1)
        idle, kernel, user = (b - a for a, b in zip(before, sample()))
        if min(idle, kernel, user) < 0 or idle > kernel:
            raise ValueError("inconsistent counters")
        return 100 * (kernel + user - idle) / (kernel + user)

    def memory():
        info = _Memory(ctypes.sizeof(_Memory))
        _call("kernel32", "GlobalMemoryStatusEx", info)
        return 100 * info.available / info.total

    def commit():
        info = _Performance(ctypes.sizeof(_Performance))
        _call("psapi", "GetPerformanceInfo", info)
        return 100 * info.commit / info.limit

    return {"cpuPct": _probe(cpu), "freeMemPct": _probe(memory), "commitPct": _probe(commit)}


def read_signals():
    return windows_signals() if os.name == "nt" else linux_signals()


def _valid(key, value):
    return (type(value) in (int, float) and 0 <= value < math.inf
            and (key == "cpuPct" or value <= 100))


def classify(signals, config):
    """Missing expected readings impose a busy floor."""
    levels, missing = [], []
    for key, busy, high in (("cpuPct", config["busyCpuPct"], config["overloadedCpuPct"]),
                            ("freeMemPct", config["busyFreeMemPct"], config["overloadedFreeMemPct"]),
                            ("commitPct", 75, 90)):
        if key == "commitPct" and key not in signals and os.name != "nt":
            continue
        value = signals.get(key)
        if not _valid(key, value):
            missing.append(key)
        elif key == "freeMemPct":
            levels.append(int(value < busy) + int(value < high))
        else:
            levels.append(int(value >= busy) + int(value >= high))
    reason = "unavailable: " + ", ".join(missing) if missing else "worst measured signal"
    if not levels:
        return "unknown", reason
    return ("idle", "busy", "overloaded")[max(levels + [int(bool(missing))])], reason


def _read(path):
    return json.loads(path.read_bytes().decode("utf-8", errors="strict"))


def _write(path, data):
    crew_migrate.atomic_write(str(path), json.dumps(data, allow_nan=False).encode("utf-8"))


def _cached(path, now, thresholds):
    data = _read(path)
    stamp, since = data["time"], data["better"]
    # An old reading must not hold today's tier up through the recovery rule.
    if not (_valid("cpuPct", stamp) and 0 <= now - stamp <= MAX_AGE
            and data["thresholds"] == thresholds
            and data["level"] in RANK and (since is None or
                                          (_valid("cpuPct", since) and since <= stamp))):
        return None
    signals = data["signals"]
    keys = {"cpuPct", "freeMemPct"} | ({"commitPct"} if os.name == "nt" else set())
    if not isinstance(signals, dict) or set(signals) != keys or any(
            v is not None and not _valid(k, v) for k, v in signals.items()):
        return None
    raw, _ = classify(signals, thresholds)
    if (raw != data["level"] if since is None else RANK[raw] >= RANK[data["level"]]):
        return None
    return data


def _sample(path, now, thresholds):
    try:
        old = _cached(path, now, thresholds)
    except ERRORS:
        old = None
    if old and now - old["time"] < 15:
        return old
    signals = {k: v if _valid(k, v) else None for k, v in read_signals().items()}
    level, _ = classify(signals, thresholds)
    since = None
    if old and level != "unknown" and RANK[level] < RANK[old["level"]]:
        since = old["better"] if old["better"] is not None else now
        if now - since < 60:
            level = old["level"]
        else:
            since = None
    data = {"time": now, "thresholds": thresholds, "signals": signals,
            "level": level, "better": since}
    with contextlib.suppress(OSError):
        _write(path, data)
    return data


@contextlib.contextmanager
def _lock(path):
    """Bound contention even on POSIX, where a blocking flock has no deadline."""
    deadline = time.monotonic() + 1
    with path.open("a+b") as handle:
        while True:
            handle.seek(0)
            try:
                crew_coord._lock_fd(handle.fileno(), wait=False)
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                threading.Event().wait(0.02)
            else:
                break
        yield  # closing the descriptor releases the OS lock


def directory():
    return Path(crew_config.GLOBAL_CONFIG_PATH).parent


def settings(root):
    return crew_config.load_settings(crew_config.read_global_config(), crew_state.load_config(root))


def status(root=".", directory_path=None, now=None):
    """Read the machine cache under lock. Mode and caps are always resolved per repo."""
    config, warnings = settings(root)
    mode = config["mode"]
    if mode == "off":
        return {"mode": mode, "level": "unknown", "signals": {}, "reason": "disabled",
                "caps": {}, "warnings": warnings}
    home = Path(directory_path) if directory_path else directory()
    thresholds = {k: v for k, v in config.items() if k.endswith("Pct")}
    try:
        home.mkdir(parents=True, exist_ok=True)
        with _lock(home / "load.lock"):
            data = _sample(home / "load.json", time.time() if now is None else now, thresholds)
        level, signals = data["level"], data["signals"]
        _, reason = classify(signals, config)
        if data["better"] is not None:
            reason += ", waiting for confirmation of lower load"
    except OSError:
        level, signals, reason = "unknown", {}, "load cache unavailable"
    return {"mode": mode, "level": level, "signals": signals, "reason": reason,
            "warnings": warnings, "caps": config["caps"]["busy" if level == "unknown" else level]}


def _abandoned(path):
    """Slot files are written whole, under the lock. One that does not parse is a
    crash remnant once it is old; a file that cannot be read at all stays taken."""
    try:
        if isinstance(_read(path), dict):
            return False
    except OSError:
        return False
    except (ValueError, RecursionError):
        pass
    age = _probe(lambda: time.time() - path.stat().st_mtime)
    return age is not None and age > CORRUPT_AGE


def _stale(path):
    owner = _probe(lambda: _read(path))
    if not isinstance(owner, dict):
        return _abandoned(path)
    pid, start = owner.get("pid"), owner.get("start")
    if not (isinstance(pid, int) and not isinstance(pid, bool) and 0 < pid < 2**31
            and isinstance(start, str) and not start.startswith("0")
            and start.isascii() and start.isdecimal() and isinstance(owner.get("session"), str)):
        return False
    # probe_holder, not probe_pid: `gone` seen from another PID namespace proves nothing.
    live = crew_coord.probe_holder(owner)
    return live.state == "gone" or (
        live.state == "alive" and live.start is not None and live.start != start)


def acquire(kind, limit, session, directory_path=None, *, check_only=False):
    """Serialise reclaim and creation. Count all owners even after a cap shrinks."""
    if (kind not in crew_state.LOAD_DEFAULTS["caps"]["idle"] or not limit
            or not isinstance(session, str)):
        return None
    home = Path(directory_path) if directory_path else directory()
    slots = home / "slots"
    try:
        slots.mkdir(parents=True, exist_ok=True)
        with _lock(home / "slots.lock"):
            count = 0
            for path in slots.iterdir():
                if path.name.startswith(kind + "-") and path.suffix == ".json":
                    if _stale(path):
                        if not check_only:
                            path.unlink()
                    else:
                        count += 1
            if count >= limit:
                return None
            if check_only:
                return True
            pid = os.getpid()
            start = crew_coord.process_start(pid)
            if not start:
                return None
            path = slots / f"{kind}-{uuid.uuid4().hex}.json"
            owner = {"pid": pid, "start": start, "session": session,
                     "pidns": crew_coord.holder_pidns(pid)}
            _write(path, owner)
            return path, owner
    except OSError:
        return None


def release(slot):
    """A stale handle cannot remove another acquisition."""
    path, owner = slot
    if owner["pid"] != os.getpid() or owner["start"] != crew_coord.process_start(os.getpid()):
        return False
    with contextlib.suppress(OSError):
        with _lock(path.parent.parent / "slots.lock"):
            if _probe(lambda: _read(path)) == owner:
                path.unlink()
                return True
    return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["status"])
    parser.add_argument("--root", default=".")
    print(json.dumps(status(parser.parse_args().root), indent=2))
