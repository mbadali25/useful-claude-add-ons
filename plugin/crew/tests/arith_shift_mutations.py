"""CLDDEV-299 mutations (an arithmetic `<<` read as a here-document), in `sabotage.py`'s tuple shape.

UNWIRED, as `preproduction_mutations.py` is: `sabotage*.py` is in the review harness (`HARNESS` in
`scripts/check-tooling-pr.py`) and the guards changed here are not, so registering this family there
is a harness-only follow-up. Until then run it with `sabotage.py`'s own machinery:

    cd plugin/crew/tests && python3 -c "import sabotage, arith_shift_mutations as m; \
        sabotage.MUTATIONS = m.ARITH_SHIFT_MUTATIONS; raise SystemExit(sabotage.main())"

Each entry names the case that has to go red.
"""
import os

_S = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
ARITH = os.path.join(_S, "crew_arith.py")
CLOUD = os.path.join(_S, "cloud_guard.py")
ENV = os.path.join(_S, "env_guard.py")
GUARDS = os.path.join(_S, "crew_guards.py")
TRAILERS = os.path.join(_S, "crew_trailers.py")
_T = "tests/test_guard_arith_shift.py::"
_CLOUD = _T + "test_cloud_guard_judges_the_line_after_a_shift"
_DATA = _T + "test_a_real_here_document_is_still_data"
_LINEAR = _T + "test_the_reader_does_linear_work"

ARITH_SHIFT_MUTATIONS = (
    ("arith shift: cloud guard judges only the text as written", CLOUD,
     "            subs.append(plain)\n", "            pass\n", _CLOUD + "[if-end-line]"),
    ("arith shift: cloud guard drops a body with no end line", CLOUD,
     "            subs.append(unended[0])\n", "            pass\n",
     _T + "test_cloud_guard_judges_what_follows_a_here_document_with_no_end_line"),
    ("arith shift: a cut-short substitution's body is judged as commands", CLOUD,
     "        if unended and depth == 0:\n", "        if unended:\n",
     _T + "test_a_commit_message_cut_short_at_a_bracket_is_still_data"),
    ("arith shift: env guard judges only the text as written", ENV,
     "        for label in again.found:\n            ctx.add(label)\n", "",
     _T + "test_env_guard_judges_the_line_after_a_shift[if-end-line]"),
    ("arith shift: the terraform trigger reads only the text as written", GUARDS,
     "    if found is None:\n        plain = crew_arith", "    if False:\n        plain = crew_arith",
     _T + "test_the_terraform_trigger_reads_the_line_after_a_shift[if-end-line]"),
    ("arith shift: the trailer check reads only the text as written", TRAILERS,
     "dict.fromkeys((command, crew_arith.shifts_as_words(command)))", "(command,)",
     _T + "test_a_commit_after_a_shift_is_still_a_commit"),
    ("arith shift: `((` split by a continuation is not arithmetic", ARITH,
     "        second = _CONTINUATIONS_RE.match(self.text, at + 1).end()\n", "        second = at + 1\n",
     _CLOUD + "[continued-end-line]"),
    ("arith shift: a subscript is not arithmetic", ARITH,
     "(self.prev.replace(\"_\", \"a\").isalnum()", "(False", _CLOUD + "[subscript-end-line]"),
    ("arith shift: an array element's subscript is not arithmetic", ARITH,
     "or kind == _ARRAY and at_word_start)", "or False)", _CLOUD + "[array-spaced-end-line]"),
    ("arith shift: `$[ ]` is not arithmetic", ARITH,
     '        elif char == "[":\n', '        elif char == "[" and False:\n',
     _CLOUD + "[old-arithmetic-end-line]"),
    ("arith shift: only the first shift counts", ARITH,
     "        if run:\n", "        if run and not self.shifts:\n",
     _T + "test_every_shift_becomes_a_word_and_nothing_else_moves"),
    ("arith shift: a real body is read as commands", ARITH,
     "            self.pos = min(end + 1, len(self.text))\n", "",
     _DATA + "[opener-text-in-a-body]"),
    ("arith shift: an unquoted body's substitutions are not read", ARITH,
     "            if not quoted:\n", "            if False:\n",
     _T + "test_every_guard_reads_a_shift_inside_a_substitution[here-document]"),
    ("arith shift: an unquoted body is read as commands", ARITH,
     "[_BODY if nest else _ROOT, 0]", "[_ROOT, 0]",
     _T + "test_every_guard_reads_a_shift_inside_a_substitution[here-document]"),
    ("arith shift: a comment is read", ARITH,
     '        if char == "#" and at_word_start:\n', "        if False:\n",
     _DATA + "[opener-text-in-a-comment]"),
    ("arith shift: a double-quoted string is read as commands", ARITH,
     "            elif kind in (_DOUBLE, _BODY):\n", "            elif kind == _BODY:\n",
     _T + "test_text_with_no_shift_comes_back_as_the_same_text"),
    ("arith shift: an unclosed bracket hides the rest", ARITH,
     "        _mark(text, 0, shifts, 0, False, _Lines(text))\n", "        pass\n",
     _CLOUD + "[after-an-open-bracket-end-line]"),
    ("arith shift: arithmetic never closes", ARITH,
     "            self.stack[-1][1] -= 1\n", "            pass\n",
     _DATA + "[after-arithmetic-on-the-line]"),
    ("arith shift: an end line is searched for once per opener", ARITH,
     "            first[delimiter] = number\n", "            pass\n",
     _LINEAR + "[bodies]"),
    ("arith shift: nested bodies are followed without a limit", ARITH,
     "_MAX_NEST = 16\n", "_MAX_NEST = 1000\n", _LINEAR + "[nested-bodies]"),
    ("arith shift: the text is searched once per shift, inside one C call", ARITH,
     "        start = max(start, at)", "        text.count(\"<<<<<\", start)\n        start = max(start, at)",
     _T + "test_the_reader_takes_linear_time[nested-bodies]"),
)
