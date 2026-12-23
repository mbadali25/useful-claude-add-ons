"""TEMPORARY (CLDDEV-315): print what each budget shape and each candidate unit costs on this CPU."""
import gc
import os
import platform
import re
import sys

import complexity

ROWS = []
_LOOP = compile("t = 0\nfor i in range(3_000_000):\n    t += i % 17\n", "loop", "exec")
_MEMBERS = re.compile(r"(?:\.\w+)*\(")
_LAZY = re.compile(r"(?:[^\s;]|;(?!x))*y")
_CHAIN = ".b" * 75_000
_WORDS = "a" * 150_000


def _loop():
    exec(_LOOP, {})  # pylint: disable=exec-used


UNITS = {
    "loop": _loop,
    "findall": lambda: re.findall(r"\w+-\d+", complexity._TEXT),
    "members": lambda: _MEMBERS.match(_CHAIN),
    "branches": lambda: _LAZY.match(_WORDS),
    "old": complexity._calibration,
}
_growth = complexity.cpu_growth


def best(fn):
    gc.freeze()
    try:
        return 1000 * min(complexity.cpu_seconds(fn, 0.3) for _ in range(4))
    finally:
        gc.unfreeze()


def name():
    return os.environ.get("PYTEST_CURRENT_TEST", "?").split("::")[-1]


def cpu_growth(run_at, factor=4, tries=3):
    value = _growth(run_at, factor, tries)
    ROWS.append(f"GROWTH {value:6.2f} {name()}")
    return value


def cpu_budget(fn, tries=3):  # pylint: disable=unused-argument
    ROWS.append(f"SHAPE {best(fn):8.1f} ms {name()}")
    return 0.0


complexity.cpu_growth = cpu_growth
complexity.cpu_budget = cpu_budget


def pytest_terminal_summary(terminalreporter):
    cpu = platform.processor()
    if os.path.exists("/proc/cpuinfo"):
        with open("/proc/cpuinfo", encoding="utf-8") as fh:
            cpu = next((line.split(":")[1].strip() for line in fh if line.startswith("model name")), cpu)
    terminalreporter.write_line(f"PROBE CPU {cpu} | {os.environ.get('PROCESSOR_IDENTIFIER')} | {sys.version.split()[0]}")
    for unit, fn in UNITS.items():
        terminalreporter.write_line(f"PROBE UNIT {best(fn):8.1f} ms {unit}")
    for row in ROWS:
        terminalreporter.write_line("PROBE " + row)
