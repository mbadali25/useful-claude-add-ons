"""Mutations for promote-gate's "could not tell" false-positive fix, in
`sabotage.py`'s tuple shape.

Two kinds, as the repo's "Adding a hook" rule asks. The OVER-BLOCK ones put
back the false block (a must-allow case in test_promote_dispatch_false_blocks.py
has to go red). The FAIL-OPEN ones put back a way the narrowing could let an
unreadable dispatch through (a must-block case has to go red): one per rule of
the bash bound-command grammar (`_bound_grammar`), one per rule of the
PowerShell line whitelist (`_ps_line_runs_nothing`), and the earlier ones; the
pipe into `bash` is a hole the first draft of the fix really had.
`promote_tree_mutations.py` appends this family to its own tuple, and
`sabotage.py` imports that, so the full run and the anchor-present-exactly-once
test cover it without a change to the harness. To run this family alone:

    cd plugin/crew/tests && python3 -c "import sabotage, promote_false_block_mutations as m; \
        sabotage.MUTATIONS = m.PROMOTE_FALSE_BLOCK_MUTATIONS; raise SystemExit(sabotage.main())"
"""
import os

CREW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DISPATCH = os.path.join(CREW, "hooks", "scripts", "_promote_dispatch.py")
_F = "tests/test_promote_dispatch_false_blocks.py::"
_G = "tests/test_promote_bound_grammar.py::"
_PS_ALLOW = _F + "test_a_powershell_expression_statement_is_not_could_not_tell[{}]"
_BASH_ALLOW = _F + "test_a_bash_line_that_cannot_run_gh_is_not_could_not_tell[{}]"
_BASH_BLOCK = _F + "test_an_unreadable_bash_dispatch_target_stays_could_not_tell[{}]"
_PS_BLOCK = _F + "test_an_unreadable_powershell_dispatch_target_stays_could_not_tell[{}]"
_PS_LINE = _F + "test_a_powershell_line_outside_the_whitelist_is_refused[{}]"
_BOUND_BLOCK = _F + "test_a_binding_the_line_cannot_prove_stays_could_not_tell[{}]"
_COMMENT_BLOCK = _F + "test_a_comment_apostrophe_never_hides_a_dispatch_from_the_gate[{}]"
_GATED = _F + "test_a_declared_dispatch_beside_harmless_words_is_still_a_deploy[{}]"
_ATTACK = _G + "test_a_line_outside_the_grammar_stays_could_not_tell[{}]"
_REOPENED = _G + "test_a_harmless_line_outside_the_grammar_is_could_not_tell_again[{}]"
_REFUSES = _G + "test_the_grammar_refuses_what_it_does_not_model[{}]"

PROMOTE_FALSE_BLOCK_MUTATIONS = (
    # --- over-block: the false positive comes back ---------------------------
    ("_promote_dispatch.py reads a PowerShell expression statement as a command word again",
     DISPATCH,
     '    if shell == "powershell" and not re.search(\n',
     '    if False and not re.search(\n',
     _PS_ALLOW.format("static member call")),
    ("_promote_dispatch.py reads a loop variable bound to python as a command word again",
     DISPATCH,
     '    if shell == "bash" and words[0] == _HOLE and _bound_grammar(whole) \\\n',
     '    if False and words[0] == _HOLE and _bound_grammar(whole) \\\n',
     _BASH_ALLOW.format("a loop variable bound to literal programs")),
    ("_promote_dispatch.py refuses an undeclared literal dispatch for a word after it again",
     DISPATCH,
     '    if kind == "unsure" and shell == "bash" and "is not a plain literal" in why:\n',
     '    if False and shell == "bash" and "is not a plain literal" in why:\n',
     _BASH_ALLOW.format("a literal dispatch of an undeclared workflow, then an echo of $?")),
    ("_promote_dispatch.py stops reading a declared dispatch that an echo follows",
     DISPATCH,
     '            if again[0] != "unsure":\n',
     '            if False:\n',
     _GATED.format("declared dev dispatch then echo $?")),
    # --- fail-open: an unreadable target is let through ----------------------
    ("_promote_dispatch.py tidies a pipe into a command it does not read",
     DISPATCH,
     '                return None  # a pipe into a command crew does not read\n',
     '                pass\n',
     _BASH_BLOCK.format("a nested shell fed by a pipe")),
    ("_promote_dispatch.py reads past a comment: an apostrophe in it swallows the next lines",
     DISPATCH,
     '    if _has_comment(command) or _TIDY_REFUSES.search(\n',
     '    if _TIDY_REFUSES.search(\n',
     _COMMENT_BLOCK.format("an apostrophe in a comment before a dispatch of a declared workflow")),
    # --- narrowing (a): the PowerShell line whitelist ------------------------
    ("_promote_dispatch.py clears a variable list assigned from a program as an expression",
     DISPATCH,
     '    if any(_ps_list_from_command(one) for one in texts):\n',
     '    if False:\n',
     _PS_BLOCK.format("a variable list assigned from a program no list names")),
    ("_promote_dispatch.py holds only the nested part of a PowerShell line to the whitelist",
     DISPATCH,
     '            re.IGNORECASE) and _ps_line_runs_nothing(whole) \\\n',
     '            re.IGNORECASE) and _ps_line_runs_nothing(top) \\\n',
     _PS_BLOCK.format("a process started inside a chained assignment")),
    ("_promote_dispatch.py lets a call operator stand on a PowerShell expression line",
     DISPATCH,
     '    if _PS_RUNS_SOMETHING.search(top) or _PS_RUNS_SOMETHING.search(flat):\n',
     '    if False:\n',
     _PS_BLOCK.format("a call operator on a parenthesis")),
    ("_promote_dispatch.py misses a launcher spelled with a backtick",
     DISPATCH,
     '    if _PS_RUNS_SOMETHING.search(top) or _PS_RUNS_SOMETHING.search(flat):\n',
     '    if _PS_RUNS_SOMETHING.search(top):\n',
     _PS_LINE.format("a launcher spelled with a backtick")),
    ("_promote_dispatch.py lets a member named at run time through",
     DISPATCH,
     '        return False  # a member named at run time\n',
     '        pass\n',
     _PS_LINE.format("a static member named by a variable")),
    ("_promote_dispatch.py lets a script file run beside a PowerShell expression",
     DISPATCH,
     '        return False  # a script or program file\n',
     '        pass\n',
     _PS_BLOCK.format("a script written and run")),
    ("_promote_dispatch.py lets a shell run behind a PowerShell cast",
     DISPATCH,
     '    if any(word.lower() in _PS_RUNNERS for word in _PS_WORD.findall(flat)):\n',
     '    if False:\n',
     _PS_BLOCK.format("a shell behind a cast")),
    ("_promote_dispatch.py lets a static call on a type held in a value through",
     DISPATCH,
     '            return False  # `$t::Start(...)`: the type is held in a value\n',
     '            continue\n',
     _PS_LINE.format("a static call on a variable")),
    ("_promote_dispatch.py lets a static call on any .NET type through",
     DISPATCH,
     '            return False  # a type the list does not hold\n',
     '            continue\n',
     _PS_BLOCK.format("an unlisted type behind an assignment with no blanks")),
    ("_promote_dispatch.py lets any method call through on a PowerShell expression line",
     DISPATCH,
     '    return all(name.lower() in _PS_INERT_METHODS\n',
     '    return all(True or name.lower() in _PS_INERT_METHODS\n',
     _PS_BLOCK.format("a method the list does not hold")),
    # --- narrowing (b): the bash bound-command grammar, one per rule ---------
    ("_promote_dispatch.py skips a character outside the grammar's alphabet",
     DISPATCH,
     '        else:\n            return None  # outside the alphabet\n',
     '        else:\n            i += 1\n',
     _ATTACK.format("a || branch rebinds")),
    ("_promote_dispatch.py lets a control character into the grammar",
     DISPATCH,
     '    if _G_CONTROL.search(text):\n',
     '    if False:\n',
     _REFUSES.format("a control character in a quoted argument")),
    ("_promote_dispatch.py reads a quote left open as closed",
     DISPATCH,
     '                return None  # a quote left open\n',
     '                end = len(text)\n',
     _REFUSES.format("a quote left open")),
    ("_promote_dispatch.py lets a substitution stand in a double-quoted argument",
     DISPATCH,
     '            if char == \'"\' and not _G_DOUBLE.fullmatch(text[i + 1:end]):\n',
     '            if False and not _G_DOUBLE.fullmatch(text[i + 1:end]):\n',
     _ATTACK.format("a substitution in a double-quoted argument")),
    ("_promote_dispatch.py takes any `$` form for a plain variable",
     DISPATCH,
     '            found = _G_EXPANSION.match(text, i)\n',
     '            found = _G_EXPANSION.match(text, i) or re.compile(r"\\$(\\b\\B)?.?").match(text, i)\n',
     _REOPENED.format("a positional parameter as an argument")),
    ("_promote_dispatch.py takes a wrapper for a safe command",
     DISPATCH,
     '                     "head", "tail", "grep", "wc", "sleep", "date"))\n',
     '                     "head", "tail", "grep", "wc", "sleep", "date", "env"))\n',
     _BOUND_BLOCK.format("another variable after env")),
    ("_promote_dispatch.py takes any command variable for bound",
     DISPATCH,
     '            if name not in bound:\n',
     '            if False:\n',
     _BASH_BLOCK.format("an unbound variable program")),
    ("_promote_dispatch.py lets a name be bound twice",
     DISPATCH,
     '            if name is None or name in bound:\n'
     '                return False  # no statement of the grammar, or a second binding\n',
     '            if name is None:\n'
     '                return False\n',
     _REOPENED.format("a second binding of the same name")),
    ("_promote_dispatch.py credits the first of two assignments in one statement",
     DISPATCH,
     '    if len(words) != 1 or words[0][0][0] != "bare":\n',
     '    if words[0][0][0] != "bare":\n',
     _ATTACK.format("two assignments in one statement")),
    ("_promote_dispatch.py takes gh, a wrapper or a shell for a bound program",
     DISPATCH,
     '    return bool(_G_PROGRAM.fullmatch(value.rsplit("/", 1)[-1].lower()))\n',
     '    return True\n',
     _BASH_BLOCK.format("a wrapper bound to the variable")),
    ("_promote_dispatch.py takes a value of several words for a program path",
     DISPATCH,
     '    if not _G_VALUE.fullmatch(value) or value.startswith("-"):\n',
     '    if value.startswith("-"):\n',
     _ATTACK.format("several words that end in a program name")),
    ("_promote_dispatch.py binds a name bash changes by itself",
     DISPATCH,
     '    if _g_special(name) or not _g_program(value):\n',
     '    if not _g_program(value):\n',
     _ATTACK.format("the last-argument variable")),
    ("_promote_dispatch.py binds a loop to a name bash changes by itself",
     DISPATCH,
     '    if not re.fullmatch(_G_NAME, name) or _g_special(name):\n',
     '    if not re.fullmatch(_G_NAME, name):\n',
     _ATTACK.format("the last-argument variable in a loop")),
    ("_promote_dispatch.py credits an append as a binding",
     DISPATCH,
     '    if found is None or found.group(2):\n',
     '    if found is None:\n',
     _ATTACK.format("an append to a name the environment set")),
    ("_promote_dispatch.py takes any loop list for a list of programs",
     DISPATCH,
     '    if not all(_g_program(_g_literal(value) or "") for value in words[3:]):\n',
     '    if False:\n',
     _BASH_BLOCK.format("a loop that includes gh")),
    ("_promote_dispatch.py lets a loop body hold a binding",
     DISPATCH,
     '        elif loop:\n',
     '        elif False:\n',
     _REOPENED.format("an assignment inside a loop body")),
    ("_promote_dispatch.py takes a word that only starts with a bound variable",
     DISPATCH,
     '    if len(word) != 1:\n        return None\n    kind, text = word[0]\n',
     '    if not word:\n        return None\n    kind, text = word[0]\n',
     _REOPENED.format("a use glued to an empty variable")),
)
