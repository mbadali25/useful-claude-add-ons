"""Sabotage cases for CLDDEV-402: a listing robocopy, a tag in an edit script, an unpack in a session."""
import os

_SCRIPTS_ = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
DATA = os.path.join(_SCRIPTS_, "scope_data.py")
GUARD = os.path.join(_SCRIPTS_, "scope_guard.py")
_K_ = "tests/test_scope_guard_known_shapes.py::"
_ROBO_ = _K_ + "test_any_other_robocopy_is_no_reader"

SHAPE_MUTATIONS = (
    ("scope guard: a listing robocopy is no reader (CLDDEV-402)", DATA,
     "        if name in _ROBOCOPY and _robocopy_lists(words[1:]):", "        if False:",
     _K_ + "test_a_robocopy_that_only_lists_is_a_reader[as-reported]"),
    ("scope guard: a robocopy that copies is a reader (CLDDEV-402)", DATA,
     'return "/l" in map(str.lower, words) and all(', "return all(", _ROBO_ + "[no-list]"),
    ("scope guard: any robocopy switch is a listing one (CLDDEV-402)", DATA,
     "|(?:r|w|mt|lev|min|max|minage|maxage):[0-9]+)", "|[a-z+]+:.*)", _ROBO_ + "[log-file]"),
    ("scope guard: a robocopy word may hold anything (CLDDEV-402)", DATA,
     "all(map(_ROBOCOPY_PATH_RE.fullmatch, paths))", "True", _ROBO_ + "[quoted-switch-1]"),
    ("scope guard: a quoted robocopy word may start with a blank (CLDDEV-402)", DATA,
     """|(?P<quote>['"])[\\w.*?\\\\][""", """|(?P<quote>['"])[""", _ROBO_ + "[quoted-switch-5]"),
    ("scope guard: a quoted robocopy word may hold a slash (CLDDEV-402)", DATA,
     "[\\w .*?\\\\:~()&,+=-]*", "[\\w .*?\\\\:~()&,+=/-]*", _ROBO_ + "[quoted-switch-9]"),
    ("scope guard: a quoted robocopy word may end in a backslash (CLDDEV-402)", DATA,
     "(?<!\\\\)(?P=quote)", "(?P=quote)", _ROBO_ + "[swallowed-by-a-quote]"),
    ("scope guard: a robocopy switch with a dash is a path (CLDDEV-402)", DATA,
     """(?P<quote>['"])[\\w.*?\\\\]""", """(?P<quote>['"])[\\w.*?\\\\-]""", _ROBO_ + "[log-with-a-dash]"),
    ("scope guard: a tag in an edit script beside a copy is no folder (CLDDEV-402)", GUARD,
     "command = scope_data.without_cmd_switches(command)",
     'command = re.sub("/(?=>)", " ", scope_data.without_cmd_switches(command))',
     _K_ + "test_an_edit_of_a_file_that_a_program_then_reads_blocked[program]"),
    ("scope guard: an unpack in a session is no unpack (CLDDEV-402)", GUARD,
     'command = _strip_heredocs(scope_data.without_plain_notes(command, tool, data.get("cwd")), tool, "prose")',
     'command = _strip_heredocs(scope_data.without_plain_notes(command.replace(\'b.zip" $d\', \'b.zip" x\'), tool,\n'
     '                                                          data.get("cwd")), tool, "prose")',
     _K_ + "test_an_unpack_in_a_session_blocked[short]"),
)
