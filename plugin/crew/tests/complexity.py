"""Measure Python work by line events, regex work by the characters read, and any other native work
by process CPU time.

Timing tests go through `cpu_growth`, `cpu_budget` or `cpu_units`, never a clock of their own: a
wall clock counts the other test workers, and a bare CPU clock counts the collection of every
object pytest holds (CLDDEV-315). CPU time cannot see a guard that waits, so each guard also has
one `wall_seconds` bound, in the serial `wallclock` set."""
import contextlib
import ctypes
import functools
import gc
import os
import re
import statistics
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


def _fine_clock(of):
    """A fine clock of the work of this "Thread" or of all threads of this "Process", which stops while
    other processes hold the CPU. Its unit differs by system, so only compare two readings. Windows' CPU
    clocks step by 16 ms; its cycle counts do not."""
    if sys.platform != "win32":
        return time.thread_time_ns if of == "Thread" else time.process_time_ns
    kernel, cycles = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.c_uint64()
    current, read = getattr(kernel, f"GetCurrent{of}"), getattr(kernel, f"Query{of}CycleTime")
    current.restype = ctypes.c_void_p
    read.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
    handle = current()

    def clock():
        if not read(handle, ctypes.byref(cycles)):
            raise ctypes.WinError(ctypes.get_last_error())
        return cycles.value
    return clock


_CLOCK, _PROCESS_CLOCK = _fine_clock("Thread"), _fine_clock("Process")


class _Reads:
    """A compiled pattern that adds to `tally[pattern]` the thread time each call takes, the characters it
    reads (to the end of the match, or all it was given when there is none or the call goes through
    the whole text) and the call itself."""

    def __init__(self, pattern, tally):
        self._pattern, self._tally = pattern, tally

    def __getattr__(self, name):
        found = getattr(self._pattern, name)
        if name not in ("match", "fullmatch", "search", "sub", "subn", "split", "findall", "finditer"):
            return found

        def call(*args, **kwargs):
            began = _CLOCK()
            result = found(*args, **kwargs)
            if name == "finditer":  # it matches only as it is read
                result = list(result)
            spent = _CLOCK() - began
            text = args[1] if name in ("sub", "subn") else args[0]
            start = args[1] if len(args) > 1 and name not in ("sub", "subn", "split") else 0
            single = name in ("match", "fullmatch", "search") and result
            row = self._tally.setdefault(self._pattern, [0.0, 0, 0])
            row[0] += spent
            row[1] += (result.end() if single else len(text)) - start
            row[2] += 1
            return iter(result) if name == "finditer" else result
        return call


def _regex_tally(fn, modules):
    """`{pattern: [thread time, characters read, calls]}` during fn(), for the compiled patterns `modules`
    hold by name and for every `re.sub(...)` and the like."""
    tally, kept, compiled = {}, [], re._compile  # pylint: disable=protected-access

    def compile_counted(pattern, flags):
        return pattern if isinstance(pattern, _Reads) else _Reads(compiled(pattern, flags), tally)

    try:
        for module in modules:
            for name, value in list(vars(module).items()):
                if isinstance(value, re.Pattern):
                    kept.append((module, name, value))
                    setattr(module, name, _Reads(value, tally))
        re._compile = compile_counted  # pylint: disable=protected-access
        fn()
    finally:
        re._compile = compiled  # pylint: disable=protected-access
        for module, name, value in kept:
            setattr(module, name, value)
    return tally


def regex_reads(fn, modules):
    """The characters regexes read during fn(). Line events count such a call as one line, however
    long its text."""
    return sum(characters for _, characters, _ in _regex_tally(fn, modules).values())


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


_PLAIN = re.compile(r"\w+-\d+")


def slowest_regex(fn, limit, tries=10):
    """`(rate, pattern)` of the loaded guards' slowest regex in a cold `fn`: its time for each character
    it reads, where a plain `findall` is 1. A pattern that tries many ways from each place reads no more
    characters and runs no more lines, and among 80 others it hides in the cost of the whole guard. Each
    call counts as 100 characters, and a pattern that reads under 2000 is left out: its time is the
    clock's. Thread time still varies with a shared core, so use it in a `wallclock` test: each pattern
    keeps its fastest of the runs, and `fn` runs again only while one is over `limit`."""
    modules, text = _guard_modules(), _TEXT[:36_000]
    plain, best = float("inf"), {}

    def cold():
        for clear in _guard_caches():
            clear()
        fn()
    with _sessions_objects_aside():
        for _ in range(tries):
            for _ in range(40):
                began = _CLOCK()
                _PLAIN.findall(text)
                plain = min(plain, (_CLOCK() - began) / len(text))
            for pattern, (spent, characters, calls) in _regex_tally(cold, modules).items():
                size = characters + 100 * calls
                if size >= 2000:
                    best[pattern] = min(best.get(pattern, float("inf")), spent / size)
            rate, slowest = max((rate / plain, pattern.pattern) for pattern, rate in best.items())
            if rate < limit:
                break
    return rate, slowest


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


_VERB = re.compile(r"(?<![.\w-])(?:cp|scp|install|copy|move|ren|rsync|robocopy|ln|tar|unzip)(?![\w-])", re.I)
_CUT = re.compile(r"[{};\n]")
_MARK = re.compile(r"[\\`$({\"']")
_WORD = re.compile(r"\"[^\"']*\"|'[^\"']*'|[^ \"']+")


def _scan_work(text):
    """What the guard does to a long text, in about the shares it does it: searches for a word that is not
    there, splits, a search from each mark to the next, words found and marks deleted."""
    for _ in range(2):
        re.findall(r"\w+-\d+", _TEXT)
        re.sub(r"[\"'\\]", "", text)
        out, at = [], 0
        while hit := _MARK.search(text, at):
            at = hit.start()
            step = 2 if text.startswith("\\", at) else 1
            out.append(text[at:at + step])
            at += step
        "".join(out)
    for _ in range(3):
        _WORD.findall(text)
    for _ in range(10):
        assert _VERB.search(text) is None
    for _ in range(14):
        for part in _CUT.split(text):
            part.strip()


def scan_units(fn, text, tries=7):
    """The cost of a cold `fn` that mostly scans `text` with regexes, in units of `_scan_work(text)`.
    `_calibration` is four fifths an integer loop, and how fast that is beside a regex differs by CPU and
    Python: against it one allowed command read 4.1 on Python 3.13 and 6.1 on 3.11, both on an EPYC 7763
    (CLDDEV-322). The clock counts every thread of the process, as `cpu_budget`'s does. The median of
    `tries` ratios, each of `fn` and the units right before and after it: the fastest of each read up to
    a quarter high on a machine with bursts of other work, where only a unit met a quiet moment."""
    def spent(work):
        for clear in _guard_caches():
            clear()
        began = _PROCESS_CLOCK()
        work()
        return _PROCESS_CLOCK() - began

    ratios = []
    with _sessions_objects_aside():
        before = spent(lambda: _scan_work(text))
        for _ in range(tries):
            cost, after = spent(fn), spent(lambda: _scan_work(text))
            ratios.append(2 * cost / (before + after))
            before = after
    return statistics.median(ratios)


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
