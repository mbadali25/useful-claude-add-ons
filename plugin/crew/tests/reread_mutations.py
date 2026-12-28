"""CLDDEV-367 mutations (PowerShell text the cloud guard judges once only), in `sabotage.py`'s tuple shape.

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
_JOINED = _T + "test_what_stands_before_the_place_still_counts[{}]"
_ALLOW = _T + "test_ordinary_text_is_allowed[{}]"

REREAD_MUTATIONS = (
    ("reread: PowerShell text is judged once only", CLOUD,
     '    if shell == "powershell" and isinstance(text, str) and depth <= MAX_DEPTH:\n', "    if False:\n",
     _BLOCK.format("token, single")),
    ("reread: bash text is judged again too", CLOUD,
     '    if shell == "powershell" and isinstance(text, str) and depth <= MAX_DEPTH:\n',
     "    if isinstance(text, str) and depth <= MAX_DEPTH:\n", _T + "test_bash_text_is_not_read_again"),
    ("reread: the further findings replace the ordinary ones", CLOUD,
     "        findings += _reread(", "        findings = _reread(",
     _T + "test_every_finding_of_the_ordinary_reading_is_kept"),
    ("reread: the dispatch gate does not see a further reading", CLOUD,
     "            if sent is not None:\n", "            if False:\n",
     _T + "test_a_further_reading_goes_to_the_dispatch_gate"),
    ("reread: a further git finding is taken for the line's own", CLOUD,
     "                    finding = finding._replace(scope=None)\n", "                    pass\n",
     _T + "test_a_git_finding_of_a_further_reading_is_not_the_lines_own"),
    ("reread: what a further reading notes is dropped", CLOUD,
     "                ctx.update((name, True) for name, value in notes.items() if value is True)\n", "",
     _T + "test_what_a_further_reading_notes_stays_noted"),
    ("reread: too much text is passed unread", CLOUD,
     "        if not outer:\n            raise\n        more.append(",
     "        if not outer:\n            raise\n        str(", _T + "test_a_text_past_the_bound_is_refused"),
    ("reread: only what follows a place is read", READ,
     "        for prefix, offset in ((None, 0), *tails):\n", "        for prefix, offset in tails:\n",
     _JOINED.format("a variable set before the place")),
    ("reread: an earlier place is not made plain", READ,
     "        mended = mended[:start]", "        mended = text[:start]", _JOINED.format("past two places")),
    ("reread: ordinary text is in doubt from the start", READ,
     "    first = _agreed_until(text)\n", "    first = 0\n", _T + "test_a_long_ordinary_script_is_read_once"),
    ("reread: a here-string is always in doubt", READ,
     "    r\"|(?<=[ \\t\\n(,;])@'[ \\t]*(?=\\n).*?\\n'@\"\n", "",
     _T + "test_agreed_text_is_not_read_again[here-string]"),
    ("reread: a label's quote is taken for a string", READ,
     "    r\"|:(?![^\\s'\\\"]{0,200}['\\\"])|(?<=[^\\s;{}|&\\d]):\"\n", "    r\"|:\"\n",
     _T + "test_a_label_puts_the_text_in_doubt"),
    ("reread: nothing after the token's line", READ,
     '        yield start, end, words, (("", end),)\n', "", _BLOCK.format("token, single")),
    ("reread: a pipe does not end what the token covers", READ,
     '        for stop in re.finditer(r"\\||&&", text[start:end]):\n', "        for stop in ():\n",
     _T + "test_a_guarded_command_past_a_doubtful_quote_is_refused[token, a pipe-sqlDestructive]"),
    ("reread: the words after the token are dropped", READ,
     '''        return _MARKS.sub("x", text[start:stop]).replace('"', " ")\n''',
     "        return _blanks(start, stop)\n", _JOINED.format("words after the token")),
    ("reread: a comment opener inside a word is one", READ,
     '        if at > 1 and text[at - 1] == "<" and (\n', "        if False and (\n",
     _BLOCK.format("comment opener in a word")),
    ("reread: an escaped blank ends a word", READ,
     ''' or text[max(0, at - 3)] == "`"):\n''', "):\n",
     _BLOCK.format("comment opener after an escaped blank")),
    ("reread: a hash after a closing brace is a comment", READ,
     '        if text[at - 1:at] == "}":\n', "        if False:\n", _BLOCK.format("a hash after a braced name")),
    ("reread: a hash after a token is never a comment", READ,
     "        if quote >= at and (", "        if False and (", _BLOCK.format("comment after a group")),
    ("reread: a braced name holds nothing in doubt", READ,
     "        if not _PLAIN_NAME_RE.fullmatch(found.group(0)):\n", "        if False:\n", _BLOCK.format("braced name")),
    ("reread: a doubled dollar opens a subexpression", READ,
     "        if token.start() >= first:\n            yield token.start(), token.start() + 2",
     "        if False:\n            yield token.start(), token.start() + 2", _BLOCK.format("doubled dollar")),
    ("reread: a subexpression with an odd quote is not in doubt", READ,
     "        if token.start() >= first and not", "        if False and not",
     _BLOCK.format("subexpression in a word")),
    ("reread: a label takes quotes as a word does", READ,
     "        if token.end() > first:\n", "        if False:\n", _BLOCK.format("quote in a label")),
    ("reread: a parameter takes a backtick as a word does", READ,
     "        if token.start(1) >= first:\n", "        if False:\n", _BLOCK.format("backtick in a parameter")),
    ("reread: an at sign inside a word opens a here-string", READ,
     "        if at >= first and not _ASSIGNED.search(\n",
     "        if False and not _ASSIGNED.search(\n", _BLOCK.format("at sign in a word")),
    ("reread: here-strings do not nest", READ,
     '''    if opener and "$(" in text:\n''', "    if False:\n",
     _BLOCK.format("here-string in a here-string")),
    ("reread: a hash that stood inside a word is a comment", READ,
     '''                one = "x" + one  # it stood''', '''                pass  # it stood''',
     _T + "test_a_tail_that_starts_with_a_hash_is_not_a_comment"),
    ("reread: any blank ends a word", READ,
     '_BLANK = " \\t\\n"\n', '_BLANK = " \\t\\n\\x0b\\x0c\\x85\\xa0\\u2028\\u3000"\n',
     _T + "test_a_comment_after_an_unusual_blank_hides_nothing[no-break space-cloudDestructive]"),
    ("reread: a braced name with parentheses is in doubt", READ,
     "        if not _PLAIN_NAME_RE.fullmatch(found.group(0)):\n",
     '        if re.search(r"[^\\w:]", found.group(1)):\n',
     _T + "test_nothing_in_a_plain_braced_name_is_a_place"),
    ("reread: a plain subexpression is in doubt", READ,
     "not _PLAIN_GROUP_RE.match(text, token.start()) and any(\n", "any(\n",
     _T + "test_a_plain_subexpression_is_not_a_place"),
    ("reread: a plain here-string may stand in another", READ,
     "        if plain is None:\n            break\n", "        break\n",
     _T + "test_a_plain_here_string_is_not_a_place"),
    ("reread: what stands in parentheses costs nothing more", CLOUD,
     "            _spend(crew_psreread.cost(one))", "            _spend(len(one))",
     _T + "test_nested_groups_are_read_again_only_so_far[100]"),
)
