"""Measure Python work by line events and native work by process CPU time.

Timing tests go through `cpu_growth`, `cpu_budget` or `cpu_fastest`, never a clock of their own: a
wall clock counts the other test workers, and a bare CPU clock counts the collection of every
object pytest holds (CLDDEV-315)."""
import contextlib
import functools
import gc
import os
import re
import sys
import time


def line_events(fn, filenames):
    """Count only lines executed in selected files during fn()."""
    count = 0

    def local_trace(_frame, event, _arg):
        nonlocal count
        if event == "line":
            count += 1
        return local_trace

    def select(frame, _event, _arg):
        return local_trace if frame.f_code.co_filename in filenames else None

    previous = sys.gettrace()
    try:
        sys.settrace(select)
        fn()
    finally:
        sys.settrace(previous)
    return count


def count_growth(judge, make, n, factor=4, *, filenames=None):
    """Compare two judgements, excluding construction of the inputs."""
    if filenames is None:
        filenames = {judge.__code__.co_filename}

    def count(size):
        command = make(size)
        return line_events(lambda: judge(command), filenames)

    small = count(n)
    return count(factor * n) / small


_SCRIPTS = os.path.normcase(os.path.abspath(
    os.path.join(os.path.dirname(__file__), os.pardir, "hooks", "scripts")))


def _guard_caches():
    """Every `lru_cache` of the loaded guards. A hook is a new process, so it never has a warm one."""
    found = []
    for module in list(sys.modules.values()):
        path = getattr(module, "__file__", None)
        if path and os.path.normcase(os.path.dirname(os.path.abspath(path))) == _SCRIPTS:
            found += [value for value in vars(module).values()
                      if isinstance(value, functools._lru_cache_wrapper)]  # pylint: disable=protected-access
    return found


@contextlib.contextmanager
def _sessions_objects_aside():
    """A full collection inside a sample would walk every object the test session holds (0.3 s for a
    collected suite) and count as the workload's. The workload's own are still collected."""
    gc.freeze()
    try:
        yield
    finally:
        gc.unfreeze()


def cpu_seconds(fn, min_sample=0.15):
    """Average over enough calls to span several coarse Windows CPU ticks, each with cold caches."""
    caches = _guard_caches()
    start = time.process_time()
    calls = 0
    while True:
        for cache in caches:
            cache.cache_clear()
        fn()
        calls += 1
        elapsed = time.process_time() - start
        if elapsed >= min_sample:
            return elapsed / calls


def _ratio(reference, workload, tries):
    with _sessions_objects_aside():
        samples = [(cpu_seconds(reference), cpu_seconds(workload)) for _ in range(tries)]
    return min(work for _, work in samples) / min(base for base, _ in samples)


def cpu_growth(run_at, factor=4, tries=3):
    """Interleave the two sizes and compare their fastest CPU samples."""
    return _ratio(lambda: run_at(1), lambda: run_at(factor), tries)


def cpu_fastest(fn, limit, tries=3):
    """The CPU seconds of `fn`, as `(its last result, the fastest run)`. It runs again only while over
    `limit`: a busy machine can slow one run, a slow guard is over it every time."""
    result, fastest = None, float("inf")

    def run():
        nonlocal result
        result = fn()

    with _sessions_objects_aside():
        for _ in range(tries):
            fastest = min(fastest, cpu_seconds(run, 0))
            if fastest < limit:
                break
    return result, fastest


_TEXT = "echo alpha-123 beta-456 " * 50_000


def _python_work():
    total = 0
    for i in range(3_000_000):
        total += i % 17
    return total


def _calibration():
    """Fixed Python and regex work independent of the guards."""
    return _python_work() + len(re.findall(r"\w+-\d+", _TEXT))


_MEMBERS = re.compile(r"(?:\.\w+)*\(")
_MEMBER_CHAIN = ".b" * 75_000


def deep_match_calibration():
    """The unit for a shape whose cost is one regex group repeated tens of thousands of times. Each
    repeat is kept on a match stack, and on Windows that memory costs 5 times what it does on Linux
    on the same CPU: against `_calibration` one guard read 1.4 on Linux and 5.7 on a Windows Xeon.
    Nine matches cost what the `findall` above does on Linux, so the unit is the same size there."""
    _python_work()
    for _ in range(9):
        assert _MEMBERS.match(_MEMBER_CHAIN) is None


def cpu_budget(fn, tries=3, unit=_calibration):
    """Cost of fn in calibration units, using interleaved samples."""
    return _ratio(unit, fn, tries)
