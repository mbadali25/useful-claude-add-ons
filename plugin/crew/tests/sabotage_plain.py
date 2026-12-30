"""Sabotage cases for the plain-word readings: properties, quoted queries and the `\\(` of a `find`."""
import os

_S = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
GUARD = os.path.join(_S, "scope_guard.py")
DATA = os.path.join(_S, "scope_data.py")
_PLAIN_ = "tests/test_scope_guard_plain_words.py::"

PLAIN_MUTATIONS = (
    # Properties, quoted queries and the `\(` of a `find`, read as what the shell makes of them.
    ("scope guard: a property or a quoted query is a wildcard script again", GUARD,
     "    return scope_data.without_plain_members(text, tool)\n", "    return text\n",
     _PLAIN_ + "test_allowed[event-properties]"),
    ("scope guard: a property handed to a called program is plain too", DATA,
     'if tool == "PowerShell" and (".p" in text or ".P" in text) and _only_reads(text):',
     'if tool == "PowerShell":',
     _PLAIN_ + "test_blocked[called-program-property]"),
    ("scope guard: an `aws` on any path is the AWS CLI", DATA,
     'if _AWS_CLI_RE.fullmatch(hit["value"]):', 'if "aws" in hit["value"]:',
     _PLAIN_ + "test_blocked[another-aws]"),
    ("scope guard: any program's query is the AWS CLI's", DATA,
     'and hit["word"].strip(\'"\')[1:] in clis):', '):',
     _PLAIN_ + "test_blocked[query-to-an-unknown-program]"),
    ("scope guard: `\\(` holds a folder's separator again", GUARD,
     'given = (scope_data.without_find_groups(command, written if tool == "Bash" else None, _as_written), bare)',
     "given = (command, bare)",
     _PLAIN_ + "test_allowed[find-group]"),
    ("scope guard: any command's `\\(` is a group of `find`", DATA,
     '            if not head:\n                return command\n', '',
     _PLAIN_ + "test_a_group_that_may_be_other_text_is_left"),
    ("scope guard: a `find` word off the list is passed over", DATA,
     '        if not hit:\n            return command\n        at = hit.end()\n        word',
     '        if not hit:\n            at += 1\n            continue\n        at = hit.end()\n        word',
     _PLAIN_ + "test_a_find_with_a_word_off_the_plain_list_is_blocked"),
    ("scope guard: an `aws` word off the list is passed over", DATA,
     '        if not hit:\n            return text\n        at = hit.end()\n        if hit["blank"]',
     '        if not hit:\n            return _MEMBER_RE.sub("_", '
     're.sub(r"--query [^;]*?(?= [$])", "--query _", text))\n'
     '        at = hit.end()\n        if hit["blank"]',
     _PLAIN_ + "test_a_query_beside_a_word_off_the_plain_list_is_blocked"),
)
