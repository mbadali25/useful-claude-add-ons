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
     "    if again:\n", "    if False:\n",
     _BLOCK.format("comment after a group")),
    ("reread: bash text is copied too", CLOUD,
     'and shell == "powershell" and isinstance(text, str)', "and isinstance(text, str)",
     _T + "test_bash_text_is_not_read_again"),
    ("reread: the further findings replace the ordinary ones", CLOUD,
     "        findings += _reread(", "        findings = _reread(",
     _T + "test_every_finding_of_the_ordinary_reading_is_kept"),
    ("reread: the dispatch gate does not see the copy", CLOUD,
     "    if sent is not None:\n        gates.append(", "    if False:\n        gates.append(",
     _T + "test_a_further_reading_goes_to_the_dispatch_gate"),
    ("reread: a further git finding is taken for the line's own", CLOUD,
     "            finding = finding._replace(scope=None)\n", "            pass\n",
     _T + "test_a_git_finding_of_a_further_reading_is_not_the_lines_own"),
    ("reread: what the copy notes is dropped", CLOUD,
     "        ctx.update((name, True) for name, value in before.items() if value is True)\n", "        pass\n",
     _T + "test_what_a_further_reading_notes_stays_noted"),
    ("reread: the copy counts on top of the ordinary reading", CLOUD,
     "        findings += _reread(text, env, depth, ctx, seq, findings, before)\n",
     "        findings += _reread(text, env, depth, ctx, seq, findings, ctx and dict(ctx))\n",
     _T + "test_the_two_readings_do_not_add_up_their_commands"),
    ("reread: a copy that runs the same commands is judged", CLOUD,
     " or _ps_commands(one) == _ps_commands(normal):\n", ":\n",
     _ROWS + "test_a_comment_changes_no_allow_or_ask"),
    ("reread: nesting past the bound is passed unread", CLOUD,
     '    if not _REREADING["left"]:\n        return [', '    if not _REREADING["left"]:\n        return [] and [',
     _T + "test_scripts_nested_past_the_bound_are_refused"),
    ("reread: the line-shape gate refuses a refused text twice", CLOUD,
     '        gates = [] if _literal_gate("powershell", text) is not None else [',
     "        gates = [",
     _T + "test_one_line_shape_refusal_is_enough"),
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
     _T + "test_a_text_that_is_not_copied_is_judged_as_before[the token, then a comment that hides a push]"),
    ("reread: a script nested in a command turned down is copied", CLOUD,
     '    again = _REREADING["wanted"] and', "    again =",
     _T + "test_a_text_that_is_not_copied_is_judged_as_before[a long bash line that hands over a short script]"),
)
