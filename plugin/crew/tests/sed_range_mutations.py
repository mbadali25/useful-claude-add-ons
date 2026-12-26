"""CLDDEV-247 mutations (a sed line range numbered by `grep -n`), in `sabotage.py`'s tuple shape.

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
     "any(line.fullmatch(text) for line in _RANGE_LINES)",
     "any(line.match(text) for line in _RANGE_LINES)", _BLOCK + "[command-after]"),
    ("sed range: any part of the line may match", GUARDS,
     "any(line.fullmatch(text) for line in _RANGE_LINES)",
     "any(line.search(text) for line in _RANGE_LINES)", _BLOCK + "[path-first]"),
    ("sed range: grep may print context lines", GUARDS,
     r'''    r"(?P<v>[a-z])=\$\(grep(?: -[iEFw]+)* -[iEFw]*n[niEFw]*(?: -[niEFw]+)*"''',
     r'''    r"(?P<v>[a-z])=\$\(grep(?: -[iEFw]+)* -[iEFw]*n[niEFw]*(?: -[niEFwA0-9]+)*"''',
     _BLOCK + "[context-lines]"),
    ("sed range: grep need not number its lines", GUARDS,
     "-[iEFw]*n[niEFw]*(?:", "-[iEFw]*n?[niEFw]*(?:", _BLOCK + "[no-line-numbers]"),
    ("sed range: every match is kept", GUARDS,
     r'''r" \| head (?:-1|-n ?1) \| cut''', r'''r"(?: \| head (?:-1|-n ?1))? \| cut''', _BLOCK + "[no-head]"),
    ("sed range: separators may be mixed", GUARDS,
     r'''(r"(?:; ?|\n)", " && "))''', r'''(r"(?:; ?|\n| && )", " && "))''',
     _BLOCK + "[mixed-and-then-semicolon]"),
    ("sed range: the range may name another variable", GUARDS,
     r'''_RANGE_END = (r"(?:\$\{(?P=v)\}|''', r'''_RANGE_END = (r"(?:\$\{[a-z]\}|''', _BLOCK + "[another-name]"),
    ("sed range: a bare name may run into the `p`", GUARDS,
     r"\$(?P=v)(?![A-Za-z0-9_])", r"\$(?P=v)", _BLOCK + "[bare-name-joined-to-p]"),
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
