"""Measure Python work by line events and native work by process CPU ratios."""
import gc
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


def cpu_seconds(fn, min_sample=0.15):
    """Average over enough calls to span several coarse Windows CPU ticks."""
    start = time.process_time()
    calls = 0
    while True:
        fn()
        calls += 1
        elapsed = time.process_time() - start
        if elapsed >= min_sample:
            return elapsed / calls


def _ratio(reference, workload, tries):
    # Set the test session's objects aside: a full collection inside a sample would walk all of
    # them (0.3 s for a collected suite) and count as the workload's. Its own are still collected.
    gc.freeze()
    try:
        samples = [(cpu_seconds(reference), cpu_seconds(workload)) for _ in range(tries)]
    finally:
        gc.unfreeze()
    return min(work for _, work in samples) / min(base for base, _ in samples)


def cpu_growth(run_at, factor=4, tries=3):
    """Interleave the two sizes and compare their fastest CPU samples."""
    return _ratio(lambda: run_at(1), lambda: run_at(factor), tries)


_TEXT = "echo alpha-123 beta-456 " * 50_000


def _calibration():
    """Fixed Python and regex work independent of the guards."""
    total = 0
    for i in range(3_000_000):
        total += i % 17
    return total + len(re.findall(r"\w+-\d+", _TEXT))


def cpu_budget(fn, tries=3):
    """Cost of fn in calibration units, using interleaved samples."""
    return _ratio(_calibration, fn, tries)
