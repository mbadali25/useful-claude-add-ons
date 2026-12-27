"""TEMPORARY, not for merging: raw CPU samples for CLDDEV-322 on the CI runners."""
import json
import os
import platform
import re
import sys

import pytest

import complexity as c
import test_scope_guard_trust_shapes as t

guard = t.scope_guard
TEXT = t.quoted_json(4, *t.DOUBLE[1:])
VERBS = re.compile(r"(?<![.\w-])(?:cp|scp|install|copy|move|ren|rsync|robocopy|ln|tar|unzip)(?![\w-])", re.I)
MARKS = re.compile(r"[\\`$({\"']")
WORD = re.compile(r"\"[^\"']*\"|'[^\"']*'|[^ \"']+")


def walk():
    """A search from each mark to the next, as the guard's quote readers do."""
    out, at, search = [], 0, MARKS.search
    while hit := search(TEXT, at):
        at = hit.start()
        if TEXT.startswith("\\", at):
            out.append(TEXT[at:at + 2])
            at += 2
        else:
            out.append(" ")
            at += 1
    return "".join(out)


def chars():
    """Each character read once in Python, with the tests a shell splitter makes."""
    out, frames, at, size = [], [""], 0, len(TEXT)
    while at < size:
        char, frame, step = TEXT[at], frames[-1], 1
        if char == "\\" and at + 1 < size:
            step, shown = 2, char + TEXT[at + 1]
        elif TEXT.startswith("${", at):
            step, shown = 2, "$x"
        elif frame == '"':
            shown = char
            if char == '"':
                frames.pop()
            elif TEXT.startswith("$(", at):
                frames.append(")")
        else:
            shown = char
            if char == '"':
                frames.append(char)
        out.append(shown)
        at += step
    return "".join(out)


PARTS = {
    "chars": chars,
    "loop": c._python_work,
    "findall": lambda: re.findall(r"\w+-\d+", c._TEXT),
    "verbs": lambda: VERBS.search(TEXT),
    "delete": lambda: re.sub(r"[\"'\\]", "", TEXT),
    "spaces": lambda: re.sub(r" +", " ", TEXT),
    "words": lambda: WORD.findall(TEXT),
    "literal": lambda: re.search(r"__import__|\bimportlib\b|\bexec\(|\beval\(", TEXT),
    "walk": walk,
    "split": lambda: [part.strip() for part in re.split(r"[{};\n]", TEXT)],
}


def cpu():
    if os.path.exists("/proc/cpuinfo"):
        with open("/proc/cpuinfo", encoding="utf-8") as lines:
            return next((line.split(":")[1].strip() for line in lines if line.startswith("model name")), "?")
    return platform.processor()


def sample(fn):
    for clear in c._guard_caches():
        clear()
    began = c._CLOCK()
    fn()
    return c._CLOCK() - began


@pytest.mark.wallclock
@pytest.mark.parametrize("part", [1, 2, 3, 4])
def test_measure_allow_322(part, record_property, monkeypatch):
    real, store = guard._trust_reading_refusal, guard._STORE_DIR_RE

    def work():
        assert t.refusal("Bash", TEXT) is None

    def slow(reading, *rest):
        for _ in range(4):
            sorted(reading)
        return real(reading, *rest)

    rows = {}
    monkeypatch.setattr(guard.scope_data, "_READING_SECONDS", 120.0)
    work()
    with c._sessions_objects_aside():
        for _ in range(5):
            for name, fn in PARTS.items():
                rows.setdefault(name, []).append(sample(fn))
            rows.setdefault("clean", []).append(sample(work))
            with monkeypatch.context() as patch:
                patch.setattr(guard, "_trust_reading_refusal", slow)
                rows.setdefault("sorted", []).append(sample(work))
            with monkeypatch.context() as patch:
                patch.setattr(guard, "_STORE_DIR_RE", re.compile(r"[^\n]{0,60}?" + store.pattern, store.flags))
                rows.setdefault("regex", []).append(sample(work))
    main = [round(c.cpu_budget(work), 3) for _ in range(2)]
    low = {name: min(row) for name, row in rows.items()}
    line = json.dumps({"part": part, "py": sys.version.split()[0], "os": sys.platform, "cpu": cpu(), "main": main,
                       "low": low})
    record_property("m322", line)
    print("M322 " + line)
