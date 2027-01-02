"""CLDDEV-423 mutation cases."""
import os

_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
_TEST = "tests/test_cloud_guard_clddev423.py::test_"


def _changes():
    def change(label, find, replace, case, module="crew_guards"):
        return label, os.path.join(_ROOT, module + ".py"), find, replace, _TEST + case

    def cloud(label, find, replace, case):
        return change(label, find, replace, case, "cloud_guard")

    def php(label, find, replace, case):
        return change(label, find, replace, case, "crew_phpinert")

    yield change("interpreter", "if spec is None or (spec[7] == ", "if True or (spec[7] == ", "row[U2]")
    yield change("program", "if _HOLE in first:\n        found = _TF_TOOL.hole",
                 "if False:\n        found = _TF_TOOL.hole", "row[N1]")
    yield cloud("script", "out.extend(_word_script(argv, env, depth, mark))", "pass", "row[F1]")
    yield change("lookup", "if any(_changes_lookup(words) for words in commands):\n            return",
                 "if False:\n            return", "row[F5]")
    readings = r'(None, "\n", "") if _GATE_CONTROL_RE.search(text)'
    for label, kept in (("original", r'("\n", "")'), ("line end", '(None, "")'), ("joined", r'(None, "\n")')):
        yield change(label, readings, kept + " if _GATE_CONTROL_RE.search(text)", "code_readings")
    yield cloud("spelling", "return word.raw", "return str(word)", "row[D8]")
    yield cloud("assigned word", "_Written(out, word.raw)", "out", "row[F12]")
    yield change("python", "if index not in unknown and _inert_python(", "if False and _inert_python(", "row[K1]")
    yield cloud("php command", 'and crew_phpinert.proven(_CONTROL_RE.sub("", " ".join(map(_raw, cmd.words))))',
                "and True", "row[H5]")
    yield php("php names", "if _gated(text):\n        return False",
              "if False:\n        return False", "row[H13]")
    yield php("php commands", "return heads <= (_SAFE if piped else _COMMANDS)", "return True", "row[H14]")
    yield php("php output", "if cmd.writes or not cmd.words:", "if not cmd.words:", "row[H16]")
    yield php("php assignment", r'if re.search(r"\$\{[a-zA-Z_]\w*:?=", text):', "if False:", "row[H17]")
    yield cloud("php scope", "mark.direct and mark.php", "mark.php", "php_nested")
    yield cloud("php count", "if depth == 0 and \"php\" in text:",
                'if depth == 0 and "php" in text:\n                crew_phpinert.php_line(text, cmds)', "php_once")
    yield cloud("parent", "if parent.unread:", "if False:", "row[U16]")
    yield cloud("remote", "depth + 1, ctx, seq, mark=_OFF", "depth + 1, ctx, seq, mark=mark", "row[M8]")
    yield change("shift", "max(state, _state(plain)", "min(state, _state(plain)", "row[RA1]")
    yield change("stdin", "line = _Line(top, top)", "line = _Line(text, top)", "row[RB1]")
    yield cloud("find", 'f.destructive and (f.scope or {}).get("op") != OP_UNREADABLE_LINE for f in found',
                "f.destructive for f in found", "row[RC1]")
    yield cloud("judgement", 'if first.pop("before"):', 'if first.pop("before") or _strictness(first):', "row[RC6]")
    blank = r'if crew_guards._HOLE not in first and any(c in argv[0] for c in " \t\n"):'
    yield cloud("script parent", blank, "if mark.unread and " + blank[3:], "row[RD1]")
    yield cloud("script state", blank, 'if crew_guards.line_state(" ".join(argv)) == "unread" and ' + blank[3:],
                "row[RD3]")
    yield cloud("copy", 'or _EXTRA["copy"] or parent == _OFF', "or parent == _OFF", "copy")
    yield cloud("program first", blank, r'if any(c in argv[0] for c in " \t\n"):', "program_first")
    yield cloud("script and command", "if mark.unread:\n                php =",
                "elif mark.unread:\n                php =", "row[U32]")


MUTATIONS = tuple(_changes())
