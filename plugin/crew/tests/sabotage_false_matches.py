"""Sabotage cases for the narrowed false matches of the trust rules (ANEWINF-3331): each exemption, and what
bounds it."""
import os

_S = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
GUARD = os.path.join(_S, "scope_guard.py")
DATA = os.path.join(_S, "scope_data.py")
TICKET = os.path.join(_S, "crew_ticket.py")
_F_ = "tests/test_scope_guard_false_matches.py::"

FALSE_MATCH_MUTATIONS = (
    ('scope guard: the shell check reads a saved note again (ANEWINF-3331)', GUARD,
     'agent_type, tool, (judged, kept))', 'agent_type, tool)',
     _F_ + 'test_a_note_is_data_to_both_checks[note]'),
    ('scope guard: the approval rules skip a saved note too (ANEWINF-3331)', GUARD,
     '_reading_refusal(reading, command, common, top, agent_type, tool, (judged, kept))',
     '_reading_refusal(judged, kept, common, top, agent_type, tool)',
     _F_ + 'test_a_body_that_may_act_stays_refused[approval-verb]'),
    ('scope guard: mkdir may run a saved note (ANEWINF-3331)', DATA,
     'head|ls|mkdir|pwd', 'head|ls|pwd',
     _F_ + 'test_a_note_is_data_to_both_checks[folders-after]'),
    ('scope guard: the shell check skips a note on the wider list (ANEWINF-3331)', GUARD,
     'kept = scope_data.without_plain_notes(command, tool, cwd)', 'kept = _strip_heredocs(command, tool, "prose")',
     _F_ + 'test_a_note_beside_anything_but_a_plain_command_is_judged[git-alias-after]'),
    ('scope guard: git is a plain command beside a note (ANEWINF-3331)', DATA,
     'echo|head|ls|', 'echo|git|head|ls|',
     _F_ + 'test_a_note_beside_anything_but_a_plain_command_is_judged[git-plain-after]'),
    ('scope guard: a command beside a note is not looked at (ANEWINF-3331)', DATA,
     'if not beside:\n                return command', 'if not beside:\n                continue',
     _F_ + 'test_a_note_beside_anything_but_a_plain_command_is_judged[alias-mkdir-after]'),
    ('scope guard: a NUL does not end a note early (ANEWINF-3331)', DATA,
     r're.search(r"[\0\r]", command):  # bash drops', r're.search(r"[\r]", command):  # bash drops',
     _F_ + 'test_a_note_the_shell_check_cannot_be_sure_of_is_judged[nul-ends-the-body-early]'),
    ('scope guard: a carriage return does not end a note early (ANEWINF-3331)', DATA,
     r're.search(r"[\0\r]", command):  # bash drops', r're.search(r"[\0]", command):  # bash drops',
     _F_ + 'test_a_note_the_shell_check_cannot_be_sure_of_is_judged[return-ends-the-body-early]'),
    ('scope guard: a note may be a link to a script (ANEWINF-3331)', DATA,
     'target.endswith(_NOTE_FILES) and real.endswith(_NOTE_FILES)', 'target.endswith(_NOTE_FILES)',
     _F_ + 'test_a_note_that_is_a_link_to_another_file_is_judged'),
    ('scope guard: a note is looked up in the wrong folder (ANEWINF-3331)', DATA,
     'if moved and not os.path.isabs(target):\n                return command',
     'if moved and not os.path.isabs(target):\n                pass',
     _F_ + 'test_a_note_the_shell_check_cannot_be_sure_of_is_judged[relative-after-cd]'),
    ('scope guard: a note that never closes is skipped (ANEWINF-3331)', DATA,
     'return command if end is not None else "\\n".join(kept)', 'return "\\n".join(kept)',
     _F_ + 'test_a_note_the_shell_check_cannot_be_sure_of_is_judged[never-closed]'),
    ('scope guard: ci.yml is a copy (ANEWINF-3331)', GUARD,
     '_TRANSFER.search(scope_data.without_ci_files(text))', '_TRANSFER.search(text)',
     _F_ + 'test_a_workflow_file_is_not_a_copy[grep -n uses ci.yaml; df -h /]'),
    ('scope guard: ci.yml is set aside beside a patch (ANEWINF-3331)', DATA,
     'or _NO_CI_FILE_RE.search(re.sub(', 'or False and _NO_CI_FILE_RE.search(re.sub(',
     _F_ + 'test_a_copy_beside_a_workflow_file_stays_refused[cat ci.yml; patch -d / -p0 -i p.diff-Bash]'),
    ('scope guard: ci.yml is set aside for any program (ANEWINF-3331)', DATA,
     'return _CI_READER_RE.sub(lambda stage: _CI_FILE_RE.sub(r"\\1_", stage[0]), text)',
     'return _CI_FILE_RE.sub(r"\\1_", text)',
     _F_ + 'test_a_copy_beside_a_workflow_file_stays_refused[python3 -m tarfile -e ci.yml ~-Bash]'),
    ('scope guard: the folder of the call is not handed over (ANEWINF-3331)', GUARD,
     'data.get("agent_type"), tool, root)', 'data.get("agent_type"), tool)',
     _F_ + 'test_the_guard_hands_over_the_folder_of_the_call[repository]'),
    ('crew ticket: the folder of the call is not handed over (ANEWINF-3331)', TICKET,
     'data.get("agent_type"), tool, root)', 'data.get("agent_type"), tool)',
     _F_ + 'test_the_guard_hands_over_the_folder_of_the_call[git-cannot-tell]'),
)
