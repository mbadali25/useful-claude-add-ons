"""Mutations for promote-gate's "could not tell" false-positive fix, in
`sabotage.py`'s tuple shape.

Two kinds, as the repo's "Adding a hook" rule asks. The OVER-BLOCK ones put
back the false block (a must-allow case in test_promote_dispatch_false_blocks.py
has to go red). The FAIL-OPEN ones put back a way the narrowing could let an
unreadable dispatch through (a must-block case has to go red); the last of them,
a pipe into `bash`, is a hole the first draft of the fix really had.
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
_PS_ALLOW = _F + "test_a_powershell_expression_statement_is_not_could_not_tell[{}]"
_BASH_ALLOW = _F + "test_a_bash_line_that_cannot_run_gh_is_not_could_not_tell[{}]"
_BASH_BLOCK = _F + "test_an_unreadable_bash_dispatch_target_stays_could_not_tell[{}]"
_PS_BLOCK = _F + "test_an_unreadable_powershell_dispatch_target_stays_could_not_tell[{}]"
_BOUND_BLOCK = _F + "test_a_binding_the_line_cannot_prove_stays_could_not_tell[{}]"
_COMMENT_BLOCK = _F + "test_a_comment_apostrophe_never_hides_a_dispatch_from_the_gate[{}]"
_GATED = _F + "test_a_declared_dispatch_beside_harmless_words_is_still_a_deploy[{}]"

PROMOTE_FALSE_BLOCK_MUTATIONS = (
    # --- over-block: the false positive comes back ---------------------------
    ("_promote_dispatch.py reads a PowerShell expression statement as a command word again",
     DISPATCH,
     '    if shell == "powershell" and not re.search(\n',
     '    if False and not re.search(\n',
     _PS_ALLOW.format("static member call")),
    ("_promote_dispatch.py reads a loop variable bound to python as a command word again",
     DISPATCH,
     '    if shell == "bash" and words[0] == _HOLE and _command_variables_bound(top) \\\n',
     '    if False and words[0] == _HOLE and _command_variables_bound(top) \\\n',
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
    ("_promote_dispatch.py takes a call operator on a variable for an expression",
     DISPATCH,
     '        if before and before[-1] not in ";\\n{}()=,]":\n',
     '        if False:\n',
     _PS_BLOCK.format("a call on a variable program")),
    ("_promote_dispatch.py lets any .NET type through as an expression statement",
     DISPATCH,
     '    if text.startswith("[") and not _PS_TYPES_RUN_NOTHING.match(text):\n',
     '    if False:\n',
     _PS_BLOCK.format("a program started by the VisualBasic shell")),
    ("_promote_dispatch.py ignores a launcher or a call on a value in an expression statement",
     DISPATCH,
     '                   or _PS_RUNS_SOMETHING.search(one) for one in texts)\n',
     '                   or False for one in texts)\n',
     _PS_BLOCK.format("a scriptblock invoked from a variable")),
    ("_promote_dispatch.py takes any command variable for bound",
     DISPATCH,
     '    return bool(_bound_to_programs(top))\n',
     '    return True\n',
     _BASH_BLOCK.format("an unbound variable program")),
    ("_promote_dispatch.py takes gh, a wrapper or a shell for a bound program",
     DISPATCH,
     '    return named not in _NOT_A_PROGRAM and named not in _NOT_A_BOUND_PROGRAM \\\n',
     '    return True or named not in _NOT_A_BOUND_PROGRAM \\\n',
     _BASH_BLOCK.format("a loop that includes gh")),
    ("_promote_dispatch.py takes a guarded assignment for a certain binding",
     DISPATCH,
     '                    or not settled:\n',
     '                    or False:\n',
     _BASH_BLOCK.format("an assignment guarded by &&")),
    ("_promote_dispatch.py ignores a variable read from input",
     DISPATCH,
     '        if first in _COMPOUND_START or first in _REBINDING \\\n',
     '        if first in _COMPOUND_START \\\n',
     _BASH_BLOCK.format("a variable read from input")),
    ("_promote_dispatch.py tidies a pipe into a command it does not read",
     DISPATCH,
     '                return None  # a pipe into a command crew does not read\n',
     '                pass\n',
     _BASH_BLOCK.format("a nested shell fed by a pipe")),
    # --- narrowing (a): a variable list assigned from a shell ---------------
    ("_promote_dispatch.py clears `$a, $b = bash -c $c` as an expression statement",
     DISPATCH,
     '    if any(_PS_LIST_FROM_COMMAND.match(one) for one in texts):\n',
     '    if False:\n',
     _PS_BLOCK.format("a variable list assigned from a shell")),
    # --- narrowing (b), (c): a binding the line cannot prove -----------------
    ("_promote_dispatch.py reads past a comment: an apostrophe in it swallows the next lines",
     DISPATCH,
     '    if _has_comment(command) or _TIDY_REFUSES.search(\n',
     '    if _TIDY_REFUSES.search(\n',
     _COMMENT_BLOCK.format("an apostrophe in a comment before a dispatch of a declared workflow")),
    ("_promote_dispatch.py reads a binding out of a comment",
     DISPATCH,
     '    if _has_comment(text):\n',
     '    if False:\n',
     _BOUND_BLOCK.format("a binding read from a comment")),
    ("_promote_dispatch.py credits a prefix assignment (`A=1 p=gh`) as a binding",
     DISPATCH,
     '            if len(words) > 1 or element or append or name in bound \\\n',
     '            if element or append or name in bound \\\n',
     _BOUND_BLOCK.format("a prefix assignment rebinds")),
    ("_promote_dispatch.py keeps the first of two assignments of one name",
     DISPATCH,
     '            if len(words) > 1 or element or append or name in bound \\\n'
     '                    or not settled:\n'
     '                return None\n'
     '            bound[name] = [value]\n',
     '            if len(words) > 1 or element or append \\\n'
     '                    or not settled:\n'
     '                return None\n'
     '            bound.setdefault(name, [value])\n',
     _BASH_BLOCK.format("two assignments, one is gh")),
    ("_promote_dispatch.py credits a binding inside an if or while",
     DISPATCH,
     '        if first in _COMPOUND_START or first in _REBINDING \\\n',
     '        if first in _REBINDING \\\n',
     _BOUND_BLOCK.format("an if branch rebinds")),
    ("_promote_dispatch.py clears a variable after a wrapper because another one is bound",
     DISPATCH,
     '                if program not in _INERT and (\n',
     '                if False and (\n',
     _BOUND_BLOCK.format("another variable after env")),
)
