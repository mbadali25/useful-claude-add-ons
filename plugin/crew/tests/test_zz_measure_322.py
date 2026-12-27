"""TEMPORARY, not for merging: main's check and the new one, clean and planted, repeated (CLDDEV-322)."""
import json
import os
import platform
import re
import sys
import threading

import pytest

import complexity as c
import test_scope_guard_trust_shapes as t

guard = t.scope_guard
TEXT = t.quoted_json(4, *t.DOUBLE[1:])


def cpu():
    if os.path.exists("/proc/cpuinfo"):
        with open("/proc/cpuinfo", encoding="utf-8") as lines:
            return next((line.split(":")[1].strip() for line in lines if line.startswith("model name")), "?")
    return platform.processor()


@pytest.mark.wallclock
@pytest.mark.parametrize("part", [1, 2, 3, 4])
def test_measure_allow_322(part, record_property, monkeypatch):
    real, store = guard._trust_reading_refusal, guard._STORE_DIR_RE

    def work():
        assert t.refusal("Bash", TEXT) is None

    def threaded(reading, *rest):
        thread = threading.Thread(target=lambda: [sorted(reading) for _ in range(4)])
        thread.start()
        thread.join()
        return real(reading, *rest)

    plants = {"clean": {}, "thread": {"_trust_reading_refusal": threaded},
              "regex": {"_STORE_DIR_RE": re.compile(r"[^\n]{0,60}?" + store.pattern, store.flags)}}
    got = {}
    for turn in range(4):
        for name, plant in plants.items():
            if name != "clean" and turn > 1:
                continue
            with monkeypatch.context() as patch:
                for target, value in plant.items():
                    patch.setattr(guard, target, value)
                got.setdefault("main " + name, []).append(round(c.cpu_budget(work), 2))
                got.setdefault("new " + name, []).append(round(c.scan_units(work, TEXT), 3))
    line = json.dumps({"part": part, "py": sys.version.split()[0], "os": sys.platform, "cpu": cpu(), "got": got})
    record_property("m322", line)
    print("M322 " + line)
