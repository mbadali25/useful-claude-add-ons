"""Sabotage cases for the narrowed false matches of the trust rules (ANEWINF-3331): each exemption, and what
bounds it."""
import os

_S = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
GUARD = os.path.join(_S, "scope_guard.py")
DATA = os.path.join(_S, "scope_data.py")
MOVED = os.path.join(_S, "scope_moves.py")
_F_ = "tests/test_scope_guard_false_matches.py::"

FALSE_MATCH_MUTATIONS = (
    ('scope guard: the shell check reads a saved note again (ANEWINF-3331)', GUARD,
     'agent_type, tool, (judged, kept))', 'agent_type, tool)',
     _F_ + 'test_a_note_is_data_to_both_checks[note]'),
    ('scope guard: the approval rules skip a saved note too (ANEWINF-3331)', GUARD,
     '_reading_refusal(reading, command, common, top, agent_type, tool, (judged, kept))',
     '_reading_refusal(judged, kept, common, top, agent_type, tool)',
     _F_ + 'test_a_body_that_may_act_stays_refused[approval-verb]'),
    ('scope guard: mkdir may run a saved note (ANEWINF-3331)', GUARD,
     '"test", "[", "cd", "mkdir"})', '"test", "[", "cd"})',
     _F_ + 'test_a_note_is_data_to_both_checks[folders-after]'),
    ('scope guard: ci.yml is a copy (ANEWINF-3331)', GUARD,
     '_TRANSFER.search(scope_data.without_ci_files(text))', '_TRANSFER.search(text)',
     _F_ + 'test_a_workflow_file_is_not_a_copy[grep -n uses ci.yaml; df -h /]'),
    ('scope guard: ci.yml is set aside beside a patch (ANEWINF-3331)', DATA,
     'or _NO_CI_FILE_RE.search(re.sub(', 'or False and _NO_CI_FILE_RE.search(re.sub(',
     _F_ + 'test_a_copy_beside_a_workflow_file_stays_refused[cat ci.yml; patch -d / -p0 -i p.diff-Bash]'),
    ('scope guard: a longer word is sed (ANEWINF-3331)', MOVED,
     'return "-" if longer else hit[0]', 'return hit[0]',
     _F_ + 'test_a_longer_word_is_not_sed[used]'),
    ('scope guard: gsed is a longer word (ANEWINF-3331)', MOVED,
     ' and re.search("[aeiou]", before)', '',
     _F_ + 'test_each_name_of_sed_is_judged[gsed]'),
    ('scope guard: an escape before sed hides it (ANEWINF-3331)', MOVED,
     r'(?<![A-Za-z0-9_\\`^%])[A-Za-z]+', r'(?<![A-Za-z])[A-Za-z]+',
     _F_ + 'test_an_escape_before_the_name_does_not_hide_it'),
)
