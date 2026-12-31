"""Sabotage cases for CLDDEV-402: a listing robocopy, a folder new on another machine, a tag in an edit script."""
import os

_SCRIPTS_ = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
DATA = os.path.join(_SCRIPTS_, "scope_data.py")
GUARD = os.path.join(_SCRIPTS_, "scope_guard.py")
_K_ = "tests/test_scope_guard_known_shapes.py::"
_ROBO_ = _K_ + "test_any_other_robocopy_is_no_reader"
_NEW_ = _K_ + "test_an_unpack_in_a_folder_not_surely_new_blocked"
_HERE_ = _K_ + "test_an_unpack_in_a_session_back_to_this_machine_blocked"

SHAPE_MUTATIONS = (
    ("scope guard: a listing robocopy is no reader (CLDDEV-402)", DATA,
     "        if name in _ROBOCOPY and _robocopy_lists(words[1:]):", "        if False:",
     _K_ + "test_a_robocopy_that_only_lists_is_a_reader[as-reported]"),
    ("scope guard: a robocopy that copies is a reader (CLDDEV-402)", DATA,
     'return ("/l" in switches and all(', "return (all(", _ROBO_ + "[no-list]"),
    ("scope guard: any robocopy switch is a listing one (CLDDEV-402)", DATA,
     "all(map(_ROBOCOPY_SWITCH_RE.fullmatch, switches))", "True", _ROBO_ + "[log-file]"),
    ("scope guard: a robocopy word may hold anything (CLDDEV-402)", DATA,
     "            and all(map(_ps_native_word, words)) and not any(", "            and not any(",
     _ROBO_ + "[swallowed-by-a-quote]"),
    ("scope guard: a robocopy switch with a dash is not seen (CLDDEV-402)", DATA,
     ' and not any(value[:1] == "-" for value in values))', ")", _ROBO_ + "[log-with-a-dash]"),
    ("scope guard: a tag in an edit script beside a copy is no folder (CLDDEV-402)", GUARD,
     "command = scope_data.without_cmd_switches(command)",
     'command = re.sub("/(?=>)", " ", scope_data.without_cmd_switches(command))',
     _K_ + "test_an_edit_of_a_file_that_a_program_then_reads_blocked[program]"),
    ("scope guard: a new folder of a session is unknown (CLDDEV-402)", DATA,
     "return command[:unpack.start(\"to\")] + '\"$env:TEMP\\\\new\"' + command[unpack.end(\"to\"):]", "return command",
     _K_ + "test_an_unpack_in_a_new_folder_of_another_machine_is_allowed[short]"),
    ("scope guard: a session's folder may be set again (CLDDEV-402)", DATA,
     "            if name in names | _PS_FIXED_NAMES:", "            if name in _PS_FIXED_NAMES:",
     _NEW_ + "[set-again-in-capitals]"),
    ("scope guard: a session's folder may stand below any variable (CLDDEV-402)", DATA,
     "=[ ]*Join-Path[ ]+\\$env:TEMP[ ]+", "=[ ]*Join-Path[ ]+\\$[\\w:]+[ ]+", _NEW_ + "[home]"),
    ("scope guard: a session's folder may go up (CLDDEV-402)", DATA,
     '\\("[\\w-]+"\\+\\[guid\\]', '\\("[^"]+"\\+\\[guid\\]', _NEW_ + "[a-name-that-goes-up]"),
    ("scope guard: a new folder may be another one's (CLDDEV-402)", DATA,
     'if not (unpack and folder == (unpack["given"].lower(), unpack["on"].lower())', "if not (unpack and folder",
     _NEW_ + "[another-argument]"),
    ("scope guard: home may be an unpack's parameter (CLDDEV-402)", DATA,
     '            and unpack["name"].lower() not in _PS_FIXED_NAMES):', "            ):",
     _NEW_ + "[home-for-the-parameter]"),
    ("scope guard: home may be the new folder's name (CLDDEV-402)", DATA,
     ' or step["made"].lower() in _PS_FIXED_NAMES:', ":",
     _NEW_ + "[home-for-the-new-folder]"),
    ("scope guard: any archive option may stand before an unpack (CLDDEV-402)", DATA,
     "-(?:Path|DestinationPath|Force|Update)|", "-[A-Za-z]+|", _NEW_ + "[set-by-an-option]"),
    ("scope guard: a string before an unpack may run a command (CLDDEV-402)", DATA,
     '"(?:[^"`$\\n]|\\$[A-Za-z]\\w*)*")', '"[^"\\n]*")', _NEW_ + "[a-command-in-a-string]"),
    ("scope guard: curly quotes before an unpack are text (CLDDEV-402)", DATA,
     '"-Session" not in command or not command.isascii(\n            ) or', '"-Session" not in command or',
     _NEW_ + "[curly-quotes]"),
    ("scope guard: a session to this machine is another machine (CLDDEV-402)", DATA,
     " or _this_host(host)\n", "\n", _HERE_ + "[computer-name]"),
    ("scope guard: an address is another machine (CLDDEV-402)", DATA,
     "bool(not _HOST_NAME_RE.fullmatch(host) or", "bool(", _HERE_ + "[an-address]"),
    ("scope guard: a name below localhost is another machine (CLDDEV-402)", DATA,
     'or re.search("localhost|loopback", host, re.IGNORECASE))', ")", _HERE_ + "[below-localhost]"),
    ("scope guard: any session is another machine (CLDDEV-402)", DATA,
     'if step["on"].lower() not in sessions or ', "if ", _NEW_ + "[a-session-from-elsewhere]"),
)
