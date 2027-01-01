"""CLDDEV-425 mutation cases."""
import os

_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
_TEST = "tests/test_cloud_guard_clddev425.py::test_"


def _changes():
    def change(label, find, replace, case, module="crew_guards"):
        return label, os.path.join(_ROOT, module + ".py"), find, replace, _TEST + case

    def cloud(label, find, replace, case):
        return change(label, find, replace, case, "cloud_guard")

    answer = "return _stricter(earlier, judge())"
    yield cloud("earlier", answer, "return judge()", "row[s12]")
    yield cloud("later", answer, "return earlier", "row[s01]")
    yield cloud("first reader", "crew_guards.ansi_reading(body, _earlier_ansi_c(body))",
                "_earlier_ansi_c(body)", "row[s11a]")
    yield change("second reader", "return ansi_reading(body, _earlier_ansi_c(body))",
                 "return _earlier_ansi_c(body)", "row[s09a]")
    yield change("width one", "max(braced.start(1), braced.end(1) - 2)", "braced.start(1)", "row[s02]")
    yield change("width two", "int(octal, 8) & 0xff", "int(octal, 8)", "row[s04]")
    yield change("surrogate", r'"\ufffd" if 0xd800 <= value <= 0xdfff else chr(value)', "chr(value)",
                 "surrogate_decoder")
    yield cloud("log", 'errors="backslashreplace"', 'errors="strict"', "surrogate_log")
    yield cloud("tie", "if base == full:", "if not _strictness(full):", "stricter_tie[allow]")
    yield change("closing", "if braced:", 'if braced and braced[0].endswith("}"):', "row[s03]")
    yield change("end", r'if char == "\0":', "if False:", "word_end")
    yield change("local cache", "reader.cache_clear()", "pass", "cache")
    yield change("registered cache", "for clear in _ANSI_CLEAR:", "for clear in ():", "dispatch_cache")
    yield cloud("start", "crew_guards.set_ansi_reading(False)\n    try:\n        earlier",
                "try:\n        earlier", "repeat")
    yield change("note", "_ANSI.update(bash=bash, differs=False)", '_ANSI.update(bash=bash)', "repeat")
    trigger = 'if not crew_guards._ANSI["differs"]:'
    yield cloud("tool", trigger, 'if tool_name != "Bash" or ' + trigger[3:], "row[s13a]")
    yield cloud("shell", trigger, 'if tool_name == "PowerShell" or ' + trigger[3:], "row[s13b]")
    yield cloud("off", 'if not _ADDED["seen"]:', 'if crew_guards._ANSI["bash"] or not _ADDED["seen"]:',
                "additions[False]")
    yield cloud("on", "_ADDED.update(on=True, seen=False)",
                '_ADDED.update(on=not crew_guards._ANSI["bash"], seen=False)', "additions[True]")
    yield cloud("restore", "finally:\n        crew_guards.set_ansi_reading(False)", "finally:\n        pass",
                "restore[False]")
    yield cloud("trigger", trigger, "if False:", "trigger")


MUTATIONS = tuple(_changes())
