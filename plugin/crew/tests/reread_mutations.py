"""CLDDEV-367 mutations (PowerShell text the cloud guard judges as written only), in `sabotage.py`'s tuple shape.

UNWIRED, as `arith_shift_mutations.py` is and for its reason: `sabotage*.py` is in the review harness and
the guard changed here is not. Run it with `sabotage.py`'s own machinery:

    cd plugin/crew/tests && python3 -c "import sabotage, reread_mutations as m; \
        sabotage.MUTATIONS = m.REREAD_MUTATIONS; raise SystemExit(sabotage.main())"

Each entry names the case that has to go red.
"""
import os

_S = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
CLOUD = os.path.join(_S, "cloud_guard.py")
READ = os.path.join(_S, "crew_psreread.py")
_T = "tests/test_cloud_guard_reread.py::"
_BLOCK = _T + "test_a_guarded_command_past_a_doubtful_quote_is_refused[{}-cloudDestructive]"
_ROWS = "tests/test_cloud_guard_reread_rows.py::"

REREAD_MUTATIONS = (
    ("reread: PowerShell text is judged as written only", CLOUD,
     "            normal = _copy_of(normal) or normal\n", "            pass\n",
     _BLOCK.format("comment after a group")),
    ("reread: a refused command is judged again", CLOUD,
     '    if first.pop("before"):\n        return first\n', '    first.pop("before")\n',
     _T + "test_a_refused_command_is_judged_once"),
    ("reread: a further allow replaces the ordinary verdict", CLOUD,
     "return _stricter(first, again) if _strictness(again) else first", "return again",
     _T + "test_the_further_judgement_keeps_the_ordinary_allow"),
    ("reread: the budget is not checked", CLOUD,
     'time.monotonic() > _EXTRA["until"]:\n        raise _OutOfTime()\n',
     'time.monotonic() > _EXTRA["until"]:\n        pass\n',
     _T + "test_a_budget_that_runs_out_on_the_way_gives_the_ordinary_verdict[_judged]"),
    ("reread: the work is not bounded", CLOUD,
     '    if _WORK["left"] < 0:\n        raise _OutOfTime()\n', "",
     _T + "test_no_work_left_gives_the_ordinary_verdict[EXTRA_CHARS_FLOOR]"),
    ("reread: a text PowerShell cannot parse is copied", READ,
     "return None if left_open or out == text else out", "return None if out == text else out",
     _T + "test_the_copy[an unclosed braced name is left alone]"),
    ("reread: the walk does not check the budget", READ,
     "        while self.at < len(self.text):\n            self.tick()\n", "        while self.at < len(self.text):\n",
     _T + "test_the_walk_checks_the_budget"),
    ("reread: an error of the further judgement gets out", CLOUD,
     "    except (_OutOfTime, Exception):", "    except _OutOfTime:",
     _T + "test_an_error_in_the_further_judgement_gives_the_ordinary_verdict[ValueError]"),
    ("reread: a command turned down is copied", CLOUD,
     "    if not crew_psreread.wanted(command):\n        return None\n", "",
     _T + "test_a_command_that_is_not_copied_is_judged_as_before[the token, then a comment that hides a push]"),
    ("reread: a copy that runs the same commands is judged", CLOUD,
     "        if _same(before, _signature(*lexed)):\n", "        if False:\n",
     _T + "test_a_command_that_reads_the_same_is_judged_once"),
    ("reread: the dispatch gate does not see the copy", CLOUD,
     "        cnt = dispatch_gate(whole, shell,", "        cnt = dispatch_gate(text, shell,",
     _T + "test_the_copy_goes_to_the_dispatch_gate"),
    ("reread: a comment keeps its text", READ,
     '                self.fill(at, stop, " ")\n                self.at = stop\n',
     "                self.at = stop\n", _BLOCK.format("comment after a group")),
    ("reread: a comment opener inside a word is one", READ,
     "            if self.word is None or self.quoted or self.comment_here():\n", "            if True:\n",
     _BLOCK.format("comment opener in a word")),
    ("reread: an unusual blank goes on a word", READ,
     '            if c not in _BLANK:\n                self.out[at] = " "\n',
     "            if c not in _BLANK:\n                pass\n",
     _T + "test_the_copy[an unusual blank is a blank]"),
    ("reread: a hash after a braced name is a comment", READ,
     ' or self.text.startswith(("#", "<#"), stop):\n', ":\n", _BLOCK.format("a hash after a braced name")),
    ("reread: a braced name holds nothing in doubt", READ,
     "        if not _PLAIN_NAME.fullmatch(found.group(0)) or", "        if", _BLOCK.format("braced name")),
    ("reread: a doubled dollar opens a subexpression", READ,
     '        elif text.startswith("$$(", at):\n            self.fill(at, at + 2)\n',
     '        elif text.startswith("$$(", at):\n            pass\n', _BLOCK.format("doubled dollar")),
    ("reread: quotes after an equals and a subexpression open strings", READ,
     '        if self.text[word:at + 1] == "=$(" and', "        if False and",
     _BLOCK.format("quote after an equals and a subexpression")),
    ("reread: a label takes quotes as a word does", READ,
     "        if found is None:\n            self.at = at + 1\n", "        if True:\n            self.at = at + 1\n",
     _BLOCK.format("quote in a label")),
    ("reread: a parameter takes a backtick as a word does", READ,
     '        if (self.word is not None and', "        if (False and",
     _BLOCK.format("backtick in a parameter")),
    ("reread: an at sign inside a word opens a here-string", READ,
     "        if self.word is not None and not _ASSIGNED.search(", "        if False and not _ASSIGNED.search(",
     _BLOCK.format("at sign in a word")),
    ("reread: here-strings do not nest", READ,
     "        elif self.heres:\n", "        elif False:\n", _BLOCK.format("here-string in a here-string")),
    ("reread: a long text is copied", READ,
     "    return len(text) <= LIMIT and", "    return",
     _T + "test_the_length_bound"),
    ("reread: a text that opens many groups is copied", READ,
     ' and text.count("(") <= GROUPS', "",
     _T + "test_the_group_bound"),
    ("reread: a text with the stop-parsing token is copied", READ,
     ' and "--%" not in text\n', "\n",
     _T + "test_a_command_that_is_not_copied_is_judged_as_before[the token, then a comment that hides a push]"),
)
