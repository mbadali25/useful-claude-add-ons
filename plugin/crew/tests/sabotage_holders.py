"""Sabotage cases for `scope_folder.py`: the folders that hold the trust files (CLDDEV-397)."""
import os

_S = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
MOVED = os.path.join(_S, "scope_moves.py")
HOLDERS = os.path.join(_S, "scope_folder.py")
_HOLDERS_ = "tests/test_scope_guard_folder_holders.py::"

HOLDER_MUTATIONS = (
    ('scope guard: the folders that hold the trust files are not read (CLDDEV-397)', MOVED,
     'else scope_folder.refusal(data, guard))',
     'else None)',
     _HOLDERS_ + "test_bash_change_of_a_holding_folder_is_refused[tree]"),
    ('scope guard: a tree removal takes no folder (CLDDEV-397)', HOLDERS,
     'self.protected.folders, self.dots) if recursive else []',
     'self.protected.folders, self.dots) if False else []',
     _HOLDERS_ + "test_bash_change_of_a_holding_folder_is_refused[tree]"),
    ('scope guard: any removal takes a folder (CLDDEV-397)', HOLDERS,
     'self.protected.folders, self.dots) if recursive else []',
     'self.protected.folders, self.dots)',
     _HOLDERS_ + "test_the_folder_reader_adds_nothing_to_other_rules[Bash-user-top-files-all]"),
    ('scope guard: a wildcard takes a name that begins with a dot in bash (CLDDEV-397)', HOLDERS,
     'if name.startswith(".") and not dots and not pattern.startswith("."):',
     'if False:',
     _HOLDERS_ + "test_the_folder_reader_adds_nothing_to_other_rules[Bash-home-visible-contents]"),
    ('scope guard: a find filter never spares the folders (CLDDEV-397)', HOLDERS,
     'if simple and ("-empty" in expression or kinds == {"l"}):',
     'if False:',
     _HOLDERS_ + "test_ordinary_bash_is_allowed[find-links]"),
    ('scope guard: a listing piped to a removal is not read (CLDDEV-397)', HOLDERS,
     '        if any(recursive or files for _, files in listed):',
     '        if False:',
     _HOLDERS_ + "test_powershell_change_of_a_holding_folder_is_refused[pipe]"),
    ('scope guard: a change of folder is not followed to a removal (CLDDEV-397)', HOLDERS,
     '        if name in _CHANGE:\n',
     '        if False:\n',
     _HOLDERS_ + "test_bash_change_of_a_holding_folder_is_refused[after-cd-home]"),
)
