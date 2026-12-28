"""CLDDEV-379 mutations (keyword matching becomes lowercase-only), in
`sabotage.py`'s tuple shape.

UNWIRED for the reason `arith_shift_mutations.py` gives: `sabotage*.py` is review harness and
`env_guard.py` is not. Run it with `sabotage.py`'s own machinery:

    cd plugin/crew/tests && python3 -c "import sabotage, env_keyword_mutations as m; \
        sabotage.MUTATIONS = m.ENV_KEYWORD_MUTATIONS; raise SystemExit(sabotage.main())"

Each entry names the case that has to go red.
"""
import os

ENV = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "hooks", "scripts", "env_guard.py")
_T = "tests/test_env_guard.py::"
_FOLLOWS = _T + "test_powershell_what_follows_a_keyword_is_judged"
_LATER = _T + "test_powershell_a_later_keyword_in_any_case_is_stepped_over"
_GLUED_GROUP = _FOLLOWS + "[If ($a) $env:FAKE_API_TOKEN]"

ENV_KEYWORD_MUTATIONS = (
    ("env keyword: a statement's first word is matched in lowercase only", ENV,
     '(head.literal or "").lower() not in _PS_KEYWORDS', '(head.literal or "") not in _PS_KEYWORDS',
     _GLUED_GROUP),
    ("env keyword: a keyword with its group is matched in lowercase only", ENV,
     'r"(?: \\()? \\{)", re.IGNORECASE)', 'r"(?: \\()? \\{)")', _GLUED_GROUP),
    ("env keyword: a later keyword is matched in lowercase only", ENV,
     're.IGNORECASE)\n\n\ndef _ps_shape', ')\n\n\ndef _ps_shape',
     _LATER + "[If ($a) {1} Else {2} $env:FAKE_API_TOKEN]"),
    ("env keyword: what follows a block statement is not judged", ENV,
     "            _ps_hear_tail(words, depth, ctx, alone)\n        if len(words) > 1",
     "            pass\n        if len(words) > 1",
     _T + "test_powershell_what_follows_a_block_is_judged"),
    ("env keyword: a whole control statement is matched in lowercase only", ENV,
     '(?ai:param) \\(', 'param \\(',
     _T + "test_powershell_control_blocks_in_any_case_are_allowed"),
    ("env keyword: a function's name is matched in ASCII only", ENV,
     'r"(?: \\()? \\{")', 'r"(?: \\()? \\{", re.ASCII)',
     _T + "test_powershell_names_outside_ascii_are_allowed"),
    ("env keyword: a comment against a bracket is read as part of the word", ENV,
     "amp_ends, glued=True)", "amp_ends, glued=False)",
     _T + "test_powershell_a_comment_against_a_block_is_allowed"),
)
