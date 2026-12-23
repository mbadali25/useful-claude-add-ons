"""CLDDEV-305 mutations (a subshell skipped as arithmetic), in `sabotage.py`'s tuple shape.

UNWIRED for the reason `arith_shift_mutations.py` gives: `sabotage*.py` is review harness and
`env_guard.py` is not. Run it with `sabotage.py`'s own machinery:

    cd plugin/crew/tests && python3 -c "import sabotage, env_subshell_mutations as m; \
        sabotage.MUTATIONS = m.ENV_SUBSHELL_MUTATIONS; raise SystemExit(sabotage.main())"

Each entry names the case that has to go red.
"""
import os

ENV = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "hooks", "scripts", "env_guard.py")
_T = "tests/test_env_guard_subshell.py::"
_REFUSED = _T + "test_an_env_dump_in_a_subshell_is_refused"
_LINEAR = _T + "test_the_work_is_linear"

ENV_SUBSHELL_MUTATIONS = (
    ("env subshell: only the old reading is made", ENV,
     "    for subshells in (True, False) if", "    for subshells in (False,) if", _REFUSED + "[ticket]"),
    ("env subshell: only the new reading is made", ENV,
     "    for subshells in (True, False) if", "    for subshells in (True,) if",
     _T + "test_what_was_could_not_tell_stays_could_not_tell"),
    ("env subshell: an escaped opener does not ask for the second reading", ENV,
     'for c in "(`\\\\")', 'for c in "(`")', _REFUSED + "[escaped-opener]"),
    ("env subshell: every `((` is arithmetic", ENV,
     'end = last + 1 if self.s.startswith(")", last) else None', "end = last + 1", _REFUSED + "[ticket]"),
    ("env subshell: no `((` is arithmetic", ENV,
     'end = last + 1 if self.s.startswith(")", last) else None', "end = None",
     _T + "test_arithmetic_and_harmless_subshells_are_allowed"),
    ("env subshell: a parenthesis in quotes is skipped with them", ENV,
     'elif token in _ARITH_UNREAD or "(" in token or ")" in token:', "elif token in _ARITH_UNREAD:",
     _T + "test_a_miscount_is_read_as_commands"),
    ("env subshell: the `(( ))` command is always arithmetic", ENV,
     "            if end is None:\n                return False\n",
     "            if end is None:\n                end = self.n\n", _REFUSED + "[command]"),
    ("env subshell: `)` ends a substitution whatever is open", ENV,
     "                if not inside:\n", "                if True:\n", _REFUSED + "[early-close]"),
    ("env subshell: a `case` pattern ends a substitution", ENV,
     '            inside.append("case")\n', "", _REFUSED + "[early-close-case]"),
    ("env subshell: a `case` never closes", ENV,
     '            if inside and inside[-1] == "case":\n', "            if False:\n",
     _T + "test_arithmetic_and_harmless_subshells_are_allowed"),
    ("env subshell: text in `${ }` is read the old way", ENV,
     "                    inner = _BashReader(rest, True)\n",
     "                    inner = _BashReader(rest, False)\n", _REFUSED + "[in-braces]"),
    ("env subshell: `${ }` nests without a limit", ENV,
     "                    inner.nest = self.nest + 1\n", "                    inner.nest = self.nest\n",
     _T + "test_braces_nested_past_the_limit_are_could_not_tell"),
    ("env subshell: text nested too deep is read the old way too", ENV,
     '        if "could-not-tell:nesting" in found:\n', "        if False:\n", _LINEAR + "[nested-braces]"),
    ("env subshell: a quote ends the text of a `${ }` or a body", ENV,
     "            if c == '\"' and quoted:\n", "            if c == '\"':\n",
     _REFUSED + "[after-a-quote-in-a-here-document]"),
    ("env subshell: a comment is counted as arithmetic", ENV,
     '"$[", "#"))', '"$["))', _REFUSED + "[comment]"),
    ("env subshell: a here-document body it cannot read is allowed", ENV,
     '                if ctx.subshells:\n                    ctx.add(f"could',
     '                if False:\n                    ctx.add(f"could',
     _T + "test_a_here_document_the_guard_cannot_read_is_refused"),
    ("env subshell: a lone backtick does not ask for the newer reading", ENV,
     'for c in "(`\\\\")', 'for c in "(\\\\")',
     _T + "test_a_here_document_the_guard_cannot_read_is_refused[backticks-only]"),
    ("env subshell: text in backticks is read the old way", ENV,
     '_BashReader("".join(out), self.subshells)', '_BashReader("".join(out))', _REFUSED + "[in-backticks]"),
    ("env subshell: a here-document body is read the old way", ENV,
     "                    word = _BashReader(body, True).expansions()\n",
     "                    word = _BashReader(body, False).expansions()\n", _REFUSED + "[in-a-here-document]"),
    ("env subshell: the reading of a shift is the old one", ENV,
     "        again = _Ctx(ctx.subshells)\n", "        again = _Ctx()\n",
     _REFUSED + "[after-a-hidden-shift]"),
    ("env subshell: nested subshells are scanned without a budget", ENV,
     "        if self.scanned > _PARSE_NEST_LIMIT * self.n:\n", "        if False:\n",
     _LINEAR + "[nested-subshells]"),
)
