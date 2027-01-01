"""Section 3 mutations for sabotage.py."""
import os

MARKS = ("`", "#", "//", "/*", "<<<", "<?", "?>", "<%", "%>", "$$", "$"+"{", "{$", "->$", "_ENV", "_SERVER", "GLOBALS")
_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
_TEST = "tests/test_cloud_guard_php_inert.py::test_"


def _changes():
    def change(find, replace="False", test="code", module="crew_phpinert"):
        label = f"php inert {module} {find!r} to {replace!r}"
        return label, os.path.join(_ROOT, module + ".py"), find, replace, _TEST + test

    for mark in MARKS:
        yield change(repr(mark) + ", ", "")
    for op in ("<<", ">>", "**", "::"):
        ops = ("<<", ">>", "**", "::")
        yield change(repr(ops), repr(tuple(item for item in ops if item != op)))
    yield change('or "\'" in code', "")
    yield change("word == _STDIN", "False")
    yield change("path == _STDIN", "False")
    for check in (
        "len(code) > 8192", "not code.isascii()", "pair == '|>'", "prev_kind != 'constant'",
        "next_kind != 'constant'", "'$' in path", "chr(92) in path", "'://' in path",
        "after not in (',', ')')", "kind != 'string'", "kind != 'name'",
        "or following == '('", "following != '('", "word not in _OPEN",
        "prev_kind == 'number'", "prev_kind == 'string'", "prev_kind == 'variable'",
        "prev == ')'", "prev == ']'", "prev == '}'", "prev_kind == 'constant'",
        "kind == 'string' and following.startswith('\"')", "code.startswith('...', pos)",
        "tokens[-1][1] in ('->', '?->')",
    ):
        yield change(check, "" if check.startswith("or ") else "False")
    for char in "#(){}[]*?~!<&>":
        chars = "#(){}[]*?~!<&>"
        yield change(repr(chars), repr(chars.replace(char, "")), "line")
    for timing in ("piped", "not piped"):
        yield change("safe &= head in _SAFE", f"safe &= {timing} or head in _SAFE", "line")
    for check in (
        "len(text) > 8192", "not (' ' <= c <= '~' or c in '\\t\\n')",
        "sep == '\\n' and last in _CONTINUE", "head not in _COMMANDS",
        "piped and not safe", "need_filter and head not in _FILTERS",
        "not arg", "arg.startswith('-') and words[3][0] != '--'", "not _END.match(text, end)",
        "_RANGE_TOOL_RE.search(text)", "_verb_on_line(text) is not None",
        "not inert(raw[1:-1])", "sep not in ('', '\\n')",
        "words[1][0] != '-r'", "raw.count(\"'\") != 2", "last in _CONTINUE and not word_present",
        "any(w[1].startswith('-r') for w in words[1:])",
    ):
        yield change(check, test="line")
    for char in "$`\\":
        yield change(repr("$`\\"), repr("$`\\".replace(char, "")), "line")
    yield change("c in '$`\\\\'", "not double and c in '$`\\\\'", "line")
    yield change("c in '$`\\\\'", "double and c in '$`\\\\'", "line")
    for check in (
        "len(code) > 65536", "not code.isascii()", "not imported", "alias.asname is not None",
        "alias.name == '*'", "binding == 're'", "attr not in _RE_NAMES", "before == '.'",
        "tail.startswith('.')", "pos not in imports", "node not in loads", "not imports",
        "any(\".\" in a.name for a in node.names)",
    ):
        yield change(check, test="compile", module="crew_guards")
    yield change("if not isinstance(node.ctx, ast.Load):", "if False:", "compile", "crew_guards")
    yield change('tail.startswith("(")', 'True', 'compile', 'crew_guards')
    yield change('if not whole:\n            bare = _py_harmless',
                 'if True:\n            bare = _py_harmless', 'compile', 'crew_guards')
    yield change("except (SyntaxError, ValueError, RecursionError, MemoryError):\n        return scan",
                 "except SyntaxError:\n        return ''", "compile", "crew_guards")
    for find, replacement, case in (
        ("depth == 0 and shell == 'bash'", "shell == 'bash'", "scope"),
        ("depth == 0 and shell == 'bash'", "depth == 0", "scope"),
        ("gate_text = ''.join(parts)", "gate_text = text.replace(text[start:end], \"''\")", "offsets"),
        ("gated = gated._replace(text=text)", "pass", "offsets"),
        ("if named == 'php' else", "if False else", "message"),
        ("crew stopped on", "stopped on", "message"),
        ("len(named) <= 40", "True", "message"),
    ):
        yield change(find, replacement, case, "cloud_guard")


MUTATIONS = tuple(_changes())
