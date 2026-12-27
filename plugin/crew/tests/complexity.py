"""Measure Python work by line events, regex work by the characters read, and any other native work
by process CPU time.

Timing tests go through `cpu_growth`, `cpu_budget` or `cpu_units`, never a clock of their own: a
wall clock counts the other test workers, and a bare CPU clock counts the collection of every
object pytest holds (CLDDEV-315). CPU time cannot see a guard that waits, so each guard also has
one `wall_seconds` bound, in the serial `wallclock` set."""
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


class _Reads:
    """A compiled pattern that adds the characters each call reads to `total[0]`: to the end of the
    match, or all it was given when there is none or the call goes through the whole text."""

    def __init__(self, pattern, total):
        self._pattern, self._total = pattern, total

    def __getattr__(self, name):
        found = getattr(self._pattern, name)
        if name not in ("match", "fullmatch", "search", "sub", "subn", "split", "findall", "finditer"):
            return found

        def call(*args, **kwargs):
            result = found(*args, **kwargs)
            text = args[1] if name in ("sub", "subn") else args[0]
            start = args[1] if len(args) > 1 and name not in ("sub", "subn", "split") else 0
            single = name in ("match", "fullmatch", "search") and result
            self._total[0] += (result.end() if single else len(text)) - start
            return result
        return call


def regex_reads(fn, modules):
    """The characters read during fn() by the compiled patterns `modules` hold by name, and by every
    `re.sub(...)` and the like. Line events count such a call as one line, however long its text."""
    total, kept, compiled = [0], [], re._compile  # pylint: disable=protected-access

    def compile_counted(pattern, flags):
        return pattern if isinstance(pattern, _Reads) else _Reads(compiled(pattern, flags), total)

    try:
        for module in modules:
            for name, value in list(vars(module).items()):
                if isinstance(value, re.Pattern):
                    kept.append((module, name, value))
                    setattr(module, name, _Reads(value, total))
        re._compile = compile_counted  # pylint: disable=protected-access
        fn()
    finally:
        re._compile = compiled  # pylint: disable=protected-access
        for module, name, value in kept:
            setattr(module, name, value)
    return total[0]


_SCRIPTS = os.path.normcase(os.path.abspath(
    os.path.join(os.path.dirname(__file__), os.pardir, "hooks", "scripts")))


# The guards' caches that are plain dicts. `test_every_plain_cache_of_the_scripts_is_cleared` fails
# when a script gains one that is not named here.
PLAIN_CACHES = {"_RUNNER_WORDS", "_MAIN_CHECKOUTS", "_PROBED"}


def _guard_modules():
    return [module for module in list(sys.modules.values())
            if getattr(module, "__file__", None)
            and os.path.normcase(os.path.dirname(os.path.abspath(module.__file__))) == _SCRIPTS]


def _guard_caches():
    """What empties each cache of the loaded guards. A hook is a new process, so it never has a
    warm one."""
    found = []
    for module in _guard_modules():
        for name, value in vars(module).items():
            if isinstance(value, functools._lru_cache_wrapper):  # pylint: disable=protected-access
                found.append(value.cache_clear)
            elif name in PLAIN_CACHES:
                found.append(value.clear)
    return found


def guard_work(fn):
    """`(lines run, characters read by regexes)` of a cold `fn` in the loaded guards. The same on
    every machine, however busy, so a limit can sit close to it."""
    modules = _guard_modules()

    def cold():
        for clear in _guard_caches():
            clear()
        fn()
    return line_events(cold, {module.__file__ for module in modules}), regex_reads(cold, modules)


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
        for clear in caches:
            clear()
        fn()
        calls += 1
        elapsed = time.process_time() - start
        if elapsed >= min_sample:
            return elapsed / calls


def wall_seconds(fn):
    """The elapsed seconds of one cold run of `fn`, waits included. Only for a `wallclock` test
    whose limit is many times the usual cost: it also counts whatever else the machine does."""
    for clear in _guard_caches():
        clear()
    with _sessions_objects_aside():
        start = time.perf_counter()
        fn()
        return time.perf_counter() - start


def _ratio(reference, workload, tries):
    with _sessions_objects_aside():
        samples = [(cpu_seconds(reference), cpu_seconds(workload)) for _ in range(tries)]
    return min(work for _, work in samples) / min(base for base, _ in samples)


def cpu_growth(run_at, factor=4, tries=3):
    """Interleave the two sizes and compare their fastest CPU samples."""
    return _ratio(lambda: run_at(1), lambda: run_at(factor), tries)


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
    Nine matches cost what the `findall` above does on Linux, so the unit is the same size there.
    On Linux the deep-match budget only catches a guard about 2.5 times slower overall."""
    _python_work()
    for _ in range(9):
        assert _MEMBERS.match(_MEMBER_CHAIN) is None


def cpu_budget(fn, tries=3, unit=_calibration):
    """Cost of fn in calibration units, using interleaved samples."""
    return _ratio(unit, fn, tries)


def cpu_units(fn, limit, tries=3, unit=_calibration):
    """`cpu_budget` for a `fn` that takes seconds, as `(its last result, its cost in units)`. It runs
    again only while over `limit`: a busy machine can slow one run, a slow guard is over it every
    time. Not seconds: the same guard and command took 3.8 s on one CI runner and 6.6 s on another."""
    results, work, base = [], float("inf"), float("inf")

    def run():
        results[:] = [fn()]

    with _sessions_objects_aside():
        for _ in range(tries):
            base = min(base, cpu_seconds(unit))
            work = min(work, cpu_seconds(run, 0))
            if work / base < limit:
                break
    return results[0], work / base
