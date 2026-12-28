"""CLDDEV-247 mutations (a sed line range numbered on the line), in `sabotage.py`'s tuple shape.

UNWIRED, as `arith_shift_mutations.py` is and for its reason: `sabotage*.py` is in the review harness and
the guard changed here is not. Run it with `sabotage.py`'s own machinery:

    cd plugin/crew/tests && python3 -c "import sabotage, sed_range_mutations as m; \
        sabotage.MUTATIONS = m.SED_RANGE_MUTATIONS; raise SystemExit(sabotage.main())"

Each entry names the case that has to go red.
"""
import os

GUARDS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "hooks", "scripts", "crew_guards.py")
_T = "tests/test_cloud_guard.py::test_clddev247_"
_BLOCK = _T + "anything_else_stays_refused"

SED_RANGE_MUTATIONS = (
    ("sed range: the grammar lets nothing through", GUARDS,
     "    return None if found is not None and _numbered_range_line(text) else found\n",
     "    return found\n", _T + "a_numbered_range_is_allowed[peer-line]"),
    ("sed range: only the start of the line has to match", GUARDS,
     "        if joined is None:\n            return False\n",
     "        if joined is None:\n            return ranged\n", _BLOCK + "[pipe-to-sh]"),
    ("sed range: a statement not listed ends the reading", GUARDS,
     "        if found is None:\n            return False\n        groups",
     "        if found is None:\n            return ranged\n        groups", _BLOCK + "[command-after]"),
    ("sed range: any part of the line may match", GUARDS,
     "(kind, regex.match(text, pos))", "(kind, regex.search(text, pos))", _BLOCK + "[path-is-a-substitution]"),
    ("sed range: a number may be inherited", GUARDS,
     "groups[g] not in numbers\n", "groups[g] is None\n", _BLOCK + "[inherited-number]"),
    ("sed range: a path may be inherited", GUARDS,
     'groups["dir"] not in paths:', 'groups["dir"] is None:', _BLOCK + "[inherited-path]"),
    ("sed range: a number set again as a path stays a number", GUARDS,
     '            numbers.discard(groups["set"])\n', "", _BLOCK + "[number-then-path]"),
    ("sed range: a path counts as a number", GUARDS,
     '(numbers if kind == "number" else paths).add', "numbers.add", _BLOCK + "[path-as-a-number]"),
    ("sed range: any name may hold a path", GUARDS,
     'rf"(?P<set>[A-Za-z])={_RANGE_FILE}"', 'rf"(?P<set>[A-Za-z_]+)={_RANGE_FILE}"',
     _BLOCK + "[path-is-a-shell-file]"),
    ("sed range: any lower-case name may hold a number", GUARDS,
     "(?:[A-Za-z]|[a-z][a-z0-9]|start", "(?:[A-Za-z]|[a-z][a-z0-9]+|start", _BLOCK + "[name-is-the-zsh-path]"),
    ("sed range: wc may count more than lines", GUARDS,
     r"\$\(wc -l ?< ?", r"\$\(wc(?: -l)? ?< ?", _BLOCK + "[count-words-too]"),
    ("sed range: wc may name its file", GUARDS,
     r"\$\(wc -l ?< ?", r"\$\(wc -l ?<? ?", _BLOCK + "[count-names-its-file]"),
    ("sed range: the output may go to any program", GUARDS,
     '_RANGE_SOME = r"(?:head|tail)', '_RANGE_SOME = r"(?:head|tail|sh)', _BLOCK + "[sed-piped-to-sh]"),
    ("sed range: grep may read its patterns from a file", GUARDS,
     "-[cniEFvw]+", "-[cniEFvwf]+(?: p)?", _BLOCK + "[sed-piped-to-a-pattern-file]"),
    ("sed range: grep may print context lines", GUARDS,
     r'''rf"(?: -[niEFw]+)* {_RANGE_PATTERN} {_RANGE_PATH}"''',
     r'''rf"(?: -[niEFwA0-9]+)* {_RANGE_PATTERN} {_RANGE_PATH}"''',
     _BLOCK + "[context-lines]"),
    ("sed range: grep need not number its lines", GUARDS,
     '_RANGE_NUMBERED = r" -[iEFw]*n[', '_RANGE_NUMBERED = r" -[iEFw]*n?[', _BLOCK + "[no-line-numbers]"),
    ("sed range: every match is kept", GUARDS,
     r'''rf" \| {_RANGE_ONE}{_RANGE_CUT}\)"''', r'''rf"(?: \| {_RANGE_ONE})?{_RANGE_CUT}\)"''', _BLOCK + "[no-head]"),
    ("sed range: separators may be mixed", GUARDS,
     r'''(r"; ?|\n", " && ")''', r'''(r"; ?|\n| && ", " && ")''',
     _BLOCK + "[mixed-and-then-semicolon]"),
    ("sed range: the range may name another variable", GUARDS,
     r"(?:\$\{{{name % 'brace'}\}}|", r"(?:\$\{{[a-z]\}}|\$\{{{name % 'brace'}\}}|", _BLOCK + "[another-name]"),
    ("sed range: a bare name may run into the `p`", GUARDS,
     r"{name % 'bare'}(?![A-Za-z0-9_])", r"{name % 'bare'}", _BLOCK + "[bare-name-joined-to-p]"),
    ("sed range: a pattern may hold a substitution", GUARDS,
     '''r'|"(?!-)[^"$`''', '''r'|"(?!-)[^"''', _BLOCK + "[substitution-in-pattern]"),
    ("sed range: the tool's verb is not looked for", GUARDS,
     "        and _verb_on_line(text) is None\n", "        and True\n", _BLOCK + "[verb-in-pattern]"),
    ("sed range: the tool's name is not looked for", GUARDS,
     "        and _RANGE_TOOL_RE.search(text) is None \\\n", "        and True \\\n",
     _BLOCK + "[tool-in-longer-word]"),
    ("sed range: a bash that PowerShell starts is let through", GUARDS,
     "            return _bash_trigger(positional[0], positional[0], helpers,\n"
     "                                 depth + 1, None, tool)\n",
     "            return command_trigger(positional[0], helpers)\n",
     _T + "bash_started_by_powershell_stays_refused"),
)
