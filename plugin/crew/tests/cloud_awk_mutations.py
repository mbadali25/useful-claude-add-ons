"""CLDDEV-393 mutations (what awk is told to run), in `sabotage.py`'s tuple shape.

UNWIRED, as `cloud_sed_mutations.py` is and for its reason: `sabotage*.py` is in the review harness and
the guard changed here is not. Each anchor is kept unique by `test_cloud_guard_awk.py`. To run them:

    cd plugin/crew/tests && python3 -c "import sabotage, cloud_awk_mutations as m; \\
        sabotage.MUTATIONS = m.MUTATIONS; raise SystemExit(sabotage.main())"
"""
import os

_SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
GUARD = os.path.join(_SCRIPTS, "cloud_guard.py")
AWK = os.path.join(_SCRIPTS, "crew_awk.py")
_T = "tests/test_cloud_guard_awk.py::"
_BLOCK = _T + "test_must_refuse"
_PASS = _T + "test_must_pass"

MUTATIONS = (
    ("cloud awk: awk is not read", GUARD,
     "        return _awk_findings(awk_args, stdin, text, env, depth, ctx, seq, mark=mark)\n",
     "        return []\n", _BLOCK),
    ("cloud awk: the words crew reads are not capped", GUARD,
     "        return [_sed_too_long(text, \"awk\")]\n", "        pass\n",
     _T + "test_more_program_than_crew_reads_is_refused"),
    ("cloud awk: system is not read", AWK,
     "                self.run(here + 2, self.match[here + 1])\n", "                pass\n", _BLOCK),
    ("cloud awk: an input pipe is not read", AWK,
     "                    self.run(starts[-1], here)\n", "                    pass\n", _BLOCK),
    ("cloud awk: an output pipe is not read", AWK,
     "                    self.run(here + 1, at, fed=True)\n", "                    pass\n", _BLOCK),
    ("cloud awk: a command made from input passes", AWK,
     "                self.refuse(\"it runs a command made while it reads its input\")\n",
     "                pass\n", _BLOCK),
    ("cloud awk: an unread program passes", AWK,
     "        return [], \"a program crew cannot read that may start a command\" if risky else None\n",
     "        return [], None\n", _BLOCK),
    ("cloud awk: variables are not followed", AWK,
     "        found = dict.fromkeys(self.values.get(name, ()))\n", "        found = {}\n", _PASS),
    ("cloud awk: every made-up part is refused", AWK,
     "            if _made_head(text, heads, self.budget):\n",
     "            if UNKNOWN in text:\n", _PASS),
    ("cloud awk: any pipe character is a pipe", AWK,
     "            elif text in (\"|\", \"|&\"):\n",
     "            elif \"|\" in token[1]:\n", _PASS),
    ("cloud awk: a shell fed by awk passes", AWK,
     "                self.refuse(\"it hands a shell text to run\")\n", "                pass\n", _BLOCK),
    ("cloud awk: what a database client is fed is not judged", AWK,
     "            elif fed and _SQL_HEAD_RE.match(text):\n", "            elif False:\n", _BLOCK),
    ("cloud awk: spelled text is not capped", AWK,
     "        if self.budget[\"spelled\"] < 0:\n", "        if False:\n",
     _T + "test_text_spelled_from_variables_stops_the_reading"),
    ("cloud awk: a quoted separator starts a command", AWK,
     "    heads = None if _UNQUOTABLE_RE.search(text) else _quoted_heads(text, budget)\n", "    heads = None\n", _PASS),
    ("cloud awk: quotes hide what a shell runs", AWK,
     "    heads = None if _UNQUOTABLE_RE.search(text) else _quoted_heads(text, budget)\n",
     "    heads = _quoted_heads(text, budget)\n", _BLOCK),
    ("cloud awk: a slash in brackets ends a regex", AWK,
     "        elif char == \"/\":\n", "        if char == \"/\":\n", _PASS),
    ("cloud awk: the deadline is ignored", AWK,
     "    return deadline is not None and _clock() >= deadline\n", "    return False\n",
     _T + "test_no_time_left_refuses"),
    ("cloud awk: the deadline is not asked between commands", GUARD,
     "        if deadline is not None and awk_late(deadline):\n", "        if False:\n",
     _T + "test_a_deadline_that_passes_between_commands_refuses"),
    ("cloud awk: a nested awk gets new time", GUARD,
     "outer or time.monotonic()", "time.monotonic()",
     _T + "test_a_nested_awk_keeps_the_outer_deadline"),
    ("cloud awk: an unclosed bracket is read for free", AWK,
     "            self.spend(1)  # each step, so no way out is free\n", "",
     _T + "test_reading_past_an_unclosed_bracket_is_charged"),
    ("cloud awk: a regex after a condition is division", AWK,
     "    if not out or after_head:\n", "    if not out:\n", _PASS),
)
