"""CLDDEV-305 and CLDDEV-311 mutations (a subshell skipped as arithmetic, a `${ }` ended late), in `sabotage.py`'s tuple shape.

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
_ALONE = _T + "test_the_reading_of_clddev_305_still_refuses_by_itself"
_PARENS = _T + "test_two_parentheses_are_two_subshells_where_the_shell_may_lack_the_command"
_BRACES = _T + "test_a_brace_expansion_ends_where_bash_ends_it"
_SH_BRACES = _T + "test_an_apostrophe_in_quoted_braces_is_text_for_sh"
_HARMLESS = _T + "test_what_runs_no_dump_stays_allowed"
_LINEAR = _T + "test_the_work_is_linear"

ENV_SUBSHELL_MUTATIONS = (
    ("env subshell: only the old reading is made", ENV,
     "[(True, False), (False, False)]", "[(False, False)]", _REFUSED + "[ticket]"),
    ("env subshell: only the new reading is made", ENV,
     "[(True, False), (False, False)]", "[(True, False)]",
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
     "                    inner = _BashReader(rest, False)\n", _ALONE + "[in-braces]"),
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
     _T + "test_a_here_document_the_guard_cannot_read_is_refused[lone-backtick]"),
    ("env subshell: text in backticks is read the old way", ENV,
     '_BashReader("".join(out), self.subshells, self.exact', '_BashReader("".join(out), False, self.exact',
     _REFUSED + "[in-backticks]"),
    ("env subshell: a here-document body is read the old way", ENV,
     "                    word = ctx.reader(body).expansions()\n",
     "                    word = _BashReader(body, False).expansions()\n", _REFUSED + "[in-a-here-document]"),
    ("env subshell: the reading of a shift is the old one", ENV,
     "        again = _Ctx(ctx.subshells, ctx.exact", "        again = _Ctx(False, ctx.exact",
     _REFUSED + "[after-a-hidden-shift]"),
    ("env subshell: nested subshells are scanned without a budget", ENV,
     "        if self.scanned > _PARSE_NEST_LIMIT * self.n:\n", "        if False:\n",
     _LINEAR + "[nested-subshells]"),
    # CLDDEV-311
    ("env exact: the exact reading is not made", ENV,
     "        readings.append((True, True))\n", "        pass\n", _BRACES + "[ticket]"),
    ("env exact: a `${` with no parenthesis does not ask for it", ENV,
     'if len(readings) > 1 or "{" in text:', "if len(readings) > 1:", _BRACES + "[ticket]"),
    ("env exact: it replaces the older readings", ENV,
     "        readings.append((True, True))\n", "        readings = [(True, True)]\n",
     _T + "test_the_exact_reading_only_adds[bash]"),
    ("env exact: sh has the `(( ))` command", ENV,
     '_ARITH_SHELLS = frozenset(("bash",', '_ARITH_SHELLS = frozenset(("sh", "bash",', _PARENS + "[sh]"),
    ("env exact: bash has no `(( ))` command", ENV,
     '_ARITH_SHELLS = frozenset(("bash",', "_ARITH_SHELLS = frozenset((", _HARMLESS),
    ("env exact: `((` is always a command", ENV,
     "        if self.posix:\n            return False\n", "        if False:\n            return False\n",
     _PARENS + "[dash]"),
    ("env exact: a bash inside sh is read as sh", ENV,
     "ctx.exact and not arith", "ctx.posix or ctx.exact and not arith", _HARMLESS),
    ("env exact: the text after a nested script is read as that script's shell", ENV,
     "    ctx.posix = outer\n", "", _HARMLESS),
    ("env exact: backticks forget the shell", ENV,
     '"".join(out), self.subshells, self.exact, self.posix)', '"".join(out), self.subshells, self.exact)',
     _PARENS + "[in-backticks]"),
    ("env exact: the reading of a shift forgets the shell", ENV,
     "ctx.exact, ctx.posix)\n", "ctx.exact)\n", _PARENS + "[after-a-shift]"),
    ("env exact: a plain `{` nests", ENV,
     "    def _exact_braces(self, word):\n", "    def _exact_braces(self, word):\n        return self._old(word)\n\n"
     "    def _old(self, word):\n        self.exact = False\n        self._dollar(word, [])\n"
     "        self.exact = True\n"
     "        return\n", _BRACES + "[ticket]"),
    ("env exact: quotes in a `${ }` are characters", ENV,
     "        elif c == '\"':\n            self.i += 1\n            self._dq(inner", "        elif False:\n"
     "            self.i += 1\n            self._dq(inner", _BRACES + "[closing-brace-in-quotes]"),
    ("env exact: sh pairs an apostrophe in quoted braces", ENV,
     "self.within == '\"' and not self.posix)", "self.within == '\"')", _SH_BRACES),
    ("env exact: bash does not pair one", ENV,
     "self.within == '\"' and not self.posix)", "False)", _HARMLESS),
    ("env exact: a pattern's quotes are characters", ENV,
     'self._peek() in tuple("#%/^,") or (', "(", _HARMLESS),
    ("env exact: a process substitution in a `${ }` is text", ENV,
     'elif c in "<>" and nxt == "(" and not self.within:', "elif False:", _BRACES + "[process-substitution]"),
    ("env exact: `${ }` nests without a limit", ENV,
     "        self.nest += 1\n        if self.nest > _PARSE_NEST_LIMIT:\n"
     "            raise Unparsed(\"nesting\")\n        self.i += 2\n",
     "        self.i += 2\n        self.nest += 1\n", _T + "test_open_braces_alone_are_nesting"),
)
