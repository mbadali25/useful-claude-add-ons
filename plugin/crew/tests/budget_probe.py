"""TEMPORARY (CLDDEV-315): what each `cpu_units` test and each growth costs on this CPU, under the suite's load."""
import os
import platform
import sys

import complexity

OUT = os.environ["PROBE_OUT"]
_growth, _budget = complexity.cpu_growth, complexity.cpu_budget
UNITS = {"old": complexity._calibration, "loop": complexity._python_work, "deep": complexity.deep_match_calibration}


def note(line):
    test = os.environ.get("PYTEST_CURRENT_TEST", "?").split("::")[-1].encode("ascii", "backslashreplace").decode()
    with open(os.path.join(OUT, str(os.getpid())), "a", encoding="utf-8") as fh:
        fh.write(line + " " + test.replace("\n", " ")[:110] + "\n")


def cpu_units(fn, limit, tries=3, unit=None):  # pylint: disable=unused-argument
    results, runs = [], []
    units = {name: float("inf") for name in UNITS}
    with complexity._sessions_objects_aside():
        for _ in range(2):
            for name, one in UNITS.items():
                units[name] = min(units[name], complexity.cpu_seconds(one))
            runs.append(complexity.cpu_seconds(lambda: results.append(fn()), 0))
    note("RUN %.3f %.3f %s" % (min(runs), max(runs), " ".join("%s=%.4f" % kv for kv in units.items())))
    return results[-1], 0.0


def cpu_growth(run_at, factor=4, tries=3):
    value = _growth(run_at, factor, tries)
    note("GROWTH %.2f %d" % (value, factor))
    return 4.0


def cpu_budget(fn, tries=3, unit=complexity._calibration):
    value = _budget(fn, tries, unit)
    note("BUDGET %.2f" % value)
    return 0.0


complexity.cpu_units, complexity.cpu_growth, complexity.cpu_budget = cpu_units, cpu_growth, cpu_budget
if not os.path.exists(os.path.join(OUT, "cpu")):
    CPU = platform.processor()
    if os.path.exists("/proc/cpuinfo"):
        with open("/proc/cpuinfo", encoding="utf-8") as info:
            CPU = next((line.split(":")[1].strip() for line in info if line.startswith("model name")), CPU)
    with open(os.path.join(OUT, "cpu"), "w", encoding="utf-8") as handle:
        handle.write("CPU %s | %s\n" % (CPU, sys.version.split()[0]))
