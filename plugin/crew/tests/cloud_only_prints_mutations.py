"""CLDDEV-381 mutations for sabotage.py. Each target is a pytest node id."""
import os

_GUARD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts", "crew_guards.py")
_TEST = "tests/test_cloud_guard_only_prints.py::"


def _change(label, find, replacement, case):
    if not case.startswith("test_"):
        case = f"test_row[{case}]"
    return "only prints " + label, _GUARD, find, replacement, _TEST + case


def _mutations():
    # Restore the early return for one formerly exempt shape in each family.
    for family, prefix, case in (("php", '("', "H1.1"), ("perl", "print", "B1.1"),
                                 ("ruby", "puts", "B2.1"), ("node", "/", "N1.1")):
        yield _change(family + " shortcut", "    if not code:\n        return None",
                      f"    if not code or (family == {family!r} and "
                      f"code.startswith({prefix!r})):\n        return None",
                      case)
    yield _change("python shortcut", "def _node_ambiguous(code):",
                  "def _code_is_inert(code):\n    return True\n\n\ndef _node_ambiguous(code):", "test_shortcut_gone")
    for path, args, top in (("plain", "words", "line.top"), ("xargs", "args", "top")):
        for label, find, replacement, case in (
                ("join", 'if len(reading) > 1:', 'if False:', "A4.1"),
                ("perl options", 'if family == "perl":\n        for index, word', 'if False:\n        for index, word',
                 "C2b.1"),
                ("second reading", "top):\n        if index in judged:", "top):\n        if True:", "O1.1")):
            yield _change(path + " " + label, find, replacement, f"test_each_reader[{path}-{case}]")
        yield _change(path + " first join only", "(codes, parts, combined)", "(codes,)",
                      f"test_each_reader[{path}-A5.1]")
        yield _change(path + " exact operands", 'if spec[7] == "perl" and parts:', "if False:",
                      f"test_each_reader[{path}-C6.1]")
        yield _change(path + " helper", f"_extra_readings(spec, {args}, codes, unknown, {top}, stdin)",
                      "(None, stdin)", f"test_each_reader[{path}-O1.1]")
    yield _change("exact join", "(codes, parts, combined)", "(codes, combined)", "test_exact_join[A6.1]")
    yield _change("loose join", "(codes, parts, combined)", "(codes, parts)", "A6.3")
    yield _change("late options", "else _bundle(family, word, letters)",
                  "else _bundle(family, word, set() if parts else letters)", "C6.8")
    for flag, case in (("i", "C6.9"), ("F", "C6.10")):
        yield _change("tail " + flag, "iFMmxdDV", "iFMmxdDV".replace(flag, ""), case)
    yield _change("runtime option", "if index in unknown and not parts and", "if False and", "C6.11")
    for flag, case in (("a", "C7.1"), ("F", "C7.2")):
        yield _change("implicit loop " + flag, '"npiaF"', '"npiaF"'.replace(flag, ""), case)
    yield _change("module letters", '"npi"', '"npiaF"', "allow.63")
    for family, other, case in (("perl", "ruby", "C1.1"), ("ruby", "perl", "C1.2")):
        yield _change("dynamic " + family, 'dynamic and family in ("perl", "ruby")', f'dynamic and family == "{other}"',
                      case)
    yield _change("node ambiguity", " or _node_ambiguous(code)", "", "N2.1")
    for mark, case in (("/", "N2.1"), ("<!--", "test_mark"), ("-->", "test_mark"), ("#!", "test_mark"),
                       ("<[A-Za-z>]", "J1.1")):
        marks = "/|<!--|-->|#!|<[A-Za-z>]"
        yield _change("mark " + mark, marks, "|".join(m for m in marks.split("|") if m != mark), case)
    yield _change("process", "if not (_NODE_PROCESS_RE.search(code) or", "if not (False or", "extra.17")
    yield _change("plus", '"+" in code or _NODE_ESCAPE_RE.search(code)', "_NODE_ESCAPE_RE.search(code)", "N6.1")
    yield _change("escapes", " or _NODE_ESCAPE_RE.search(code)", "", "test_assembly")
    yield _change("empty", "if not code:\n        return None", "if False:\n        return None", "allow.1")
    for family, case in (("php", "O2.1"), ("node", "O3.1"), ("perl", "O6.1"), ("ruby", "O6.3"), ("python", "O7.1")):
        yield _change("following " + family, "if word[-1] in letters and",
                      f'if family != "{family}" and word[-1] in letters and', case)
    for index, name in enumerate(("run", "process-begin", "process-code", "process-end"), 1):
        yield _change(name, f'"--{name}"', '"--unused"', f"O1.{index}")
    yield _change("attached", "if word[pos] in letters:", "if False:", "O7.2")
    yield _change("value", "if word[pos] in values:", "if False:", "allow.8")
    yield _change("deno", "elif after_eval:", "elif False:", "O8.1")
    for index, family in enumerate(("php", "perl", "node", "python"), 1):
        yield _change("stdin " + family, "if not short and not long:",
                      f'if spec[7] == "{family}" or not short and not long:', f"S{index}.1")


MUTATIONS = tuple(_mutations())
