"""CLDDEV-334: the Python-route successors of the promote-gate.ps1 mutation rows,
in `sabotage.py`'s tuple shape, appended by promote_tree_mutations.py.

Each breaks, in the Python gate, the rule a `.ps1` row breaks in the old one, and
names the `powershell` flavour case that has to go red. A `.ps1` row whose rule
lives in code both languages share has no row here: its existing Python row
breaks that code. The `.ps1` rows about a host with no python have no successor
(owner's no-Python decision).
"""
import os

import sabotage_platform

_SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
GATE = os.path.join(_SCRIPTS, "_promote_gate.py")
PS = os.path.join(_SCRIPTS, "_promote_ps.py")
DISPATCH = os.path.join(_SCRIPTS, "_promote_dispatch.py")

_T = "tests/test_promote_gate_effective_tree.py::"
_D = "tests/test_promote_gate_dispatch.py::"
_L = "tests/test_promote_gate_literal_match.py::"
_M = "tests/test_promote_gate_match.py::"
_V = "tests/test_promote_gate_review.py::"
_P = "tests/test_promote_gate_tree_policy.py::"
_G = "tests/test_promote_gate_github.py::"

_GITHUB_REFUSAL = '        _refuse(f"{where} has a `github` that is not an object or a non-empty list of objects.")\n'

PROMOTE_PYTHON_ROUTE_MUTATIONS = (
    ("python route: a cd after the start of the command is ignored", PS,
     '        out.append(("midcd", match.group(0).strip()))\n    for match in _GITDIR',
     '        pass\n    for match in _GITDIR',
     _T + "test_a_cd_after_the_start_of_the_command_blocks[powershell]"),
    ("python route: the project dir is judged, not the deploy's tree", GATE,
     '            tree = top\n        self.same_repository',
     '            tree = known[0]\n        self.same_repository',
     _T + "test_a_pass_row_for_the_main_sha_does_not_admit_the_worktree_sha[powershell]"),
    # Both repository checks (PowerShellGate's and judge()'s) read this field.
    ("python route: a worktree of a different repository is accepted", GATE,
     '"common": lines[1], ',
     '"common": os.path.join(os.environ.get("CLAUDE_PROJECT_DIR", ""), ".git"), ',
     _T + "test_a_worktree_of_a_different_repository_blocks[powershell]"),
    ("python route: git inside quoted text is read", PS,
     '        if not live[match.start()]:\n',
     '        if False:\n',
     _T + "test_git_forms_outside_the_allowlist_are_could_not_tell"
     "[powershell-deploy-dev --note \"x git -C {wt} rev-parse HEAD\"]"),
    ("python route: the leading cd chain is case-sensitive", PS,
     '+ _TOKEN + r"\\s*(?:&&|;)", re.IGNORECASE)',
     '+ _TOKEN + r"\\s*(?:&&|;)", 0)',
     _T + "test_the_python_route_reads_powershell_directory_changes_in_any_case"),
    ("python route: a git -C outside a substitution names the sha", PS,
     '"Crun" if kind == "C" and not sub[match.start()] else kind',
     'kind',
     _T + "test_git_dash_C_outside_a_substitution_does_not_name_the_sha[powershell]"),
    ("python route: an unreadable committed map matches nothing", PS,
     '    doc = _parse(data.decode("utf-8-sig", errors="replace"), (where, f"{where} does not parse:"))\n',
     '    try:\n        doc = _parse(data.decode("utf-8-sig", errors="replace"), (where, f"{where} does not parse:"))\n'
     '    except _promote_match.Unreadable:\n        return {}\n',
     _T + "test_an_unreadable_committed_map_is_could_not_tell_while_the_map_is_dirty[powershell]"),
    ("python route: an unmatched command is not read as a dispatch", GATE,
     '                records += _promote_dispatch.decide(text, self.language, plain) if text.strip() else []\n',
     '                records += []\n',
     _D + "test_the_rest_spelling_of_a_prod_deploy_is_gated[powershell]"),
    ("python route: the dispatch helper's failure reads as empty output", GATE,
     ('            self.block("the command could not be read as a workflow dispatch (_promote_dispatch.py "\n'
      '                       "failed). This is not a pass.")\n'),
     '            records = []\n',
     "tests/test_promote_gate_one_process.py::test_the_python_route_dispatch_reader_that_raises_blocks"),
    ("python route: a dirty map that lost environments exits before the dispatch read", PS,
     '        return hits if hits or map_dirty else None\n',
     '        return hits if hits else None\n',
     _D + "test_a_working_map_without_environments_still_reads_the_committed_dispatches[powershell]"),
    ("python route: a fragment of a declared deploy matches", PS,
     '        if any(fold(d) in fold(command) for d in declared):\n',
     '        if any(fold(d) in fold(command) or fold(command) in fold(d) for d in declared):\n',
     _M + "test_a_fragment_of_a_declared_deploy_is_not_a_deploy_must_allow[git rev-parse HEAD-powershell]"),
    ("python route: a declared deploy is read as a wildcard pattern", PS,
     '        if any(fold(d) in fold(command) for d in declared):\n',
     '        if any(__import__("fnmatch").fnmatch(fold(command), "*" + fold(d) + "*") for d in declared):\n',
     _L + "test_a_deploy_holding_brackets_matches_itself_and_blocks[powershell]"),
    ("python route: a failed review helper blocks during an incident", GATE,
     '        if incident_active():\n            return f"the review-evidence',
     '        if False:\n            return f"the review-evidence',
     _V + "test_an_open_incident_records_a_failing_helper_as_a_skip[powershell-missing]"),
    ("python route: the github sha rule reads the project dir's map", GATE,
     '        policy = blob or None\n',
     '        policy = None\n',
     _P + "test_the_github_sha_rule_comes_from_the_deployed_map[powershell]"),
    ("python route: an unreadable map gates nothing", PS,
     '        _refuse(f"{unread} {exc}")\n    doc = _parse',
     '        return None\n    doc = _parse',
     "tests/test_promote_gate_unreadable_map.py::test_python_route_blocks_when_the_map_is_not_a_file_at_all"),
    ("python route: the sha rule does not run", GATE,
     '                super().github_rule(full, tree, blob)\n',
     '                pass\n',
     _G + "test_the_sha_input_must_be_the_reviewed_head[sha-input-short-powershell]"),
    ("python route: a malformed github reads as no github", PS,
     _GITHUB_REFUSAL, '        pass\n',
     _G + "test_a_malformed_github_value_refuses_the_map[string-powershell]"),
    ("python route: github null reads as no github", PS,
     'if "GITHUB" in keys and not isinstance(github, dict)',
     'if github is not None and not isinstance(github, dict)',
     _G + "test_a_malformed_github_value_refuses_the_map[null-powershell]"),
    # The two shared-reader rows whose target case is a .ps1 one.
    ("python route: a PowerShell comma array is missed", DISPATCH,
     'any("," in w.raw for w in argv\n',
     'any(False for w in argv\n',
     _D + "test_a_line_that_could_send_a_dispatch_is_still_could_not_tell"
     "[powershell-gh api repos/o/r/$P --jq $Q-gh api repos/o/r/$p --jq .$q,-XPOST]"),
    ("python route: a PowerShell word's literal text is forgotten", DISPATCH,
     '                out[index].raw = str(words[index])\n',
     '                out[index].raw = ""\n',
     _D + "test_a_variable_line_that_cannot_send_a_dispatch_runs"
     "[powershell-gh api repos/o/r/commits/$SHA-gh api repos/o/r/commits/$sha]"),
    ("python route: PowerShell input is read in the system code page", GATE,
     '        return gate.run(sys.stdin.buffer.read().decode("utf-8", errors="replace"))\n',
     '        return gate.run(sys.stdin.buffer.read().decode("mbcs", errors="replace"))\n',
     _D + "test_the_python_route_on_a_utf8_console_reads_the_command[gate-non-ascii-deploy]"),
)

# POSIX-only cases (FIFO, symlink, PATH shim): their rows cannot be exercised on Windows.
_POSIX = (
    ("python route: a map that is not a regular file is opened", GATE,
     '        if not stat.S_ISREG(mode) and not stat.S_ISDIR(mode):\n',
     '        if False:\n',
     _V + "test_the_python_route_refuses_a_map_that_is_not_a_regular_file[fifo]"),
    ("python route: no link is followed before judging the map's type", GATE,
     '            mode = os.stat(MAP).st_mode\n',
     '            mode = os.lstat(MAP).st_mode\n',
     _V + "test_a_map_reached_through_a_link_to_a_regular_file_is_read[powershell]"),
    ("python route: the deployed map is read with no deadline", GATE,
     '                         timeout=max(self.clock.left(), 0.5))\n',
     '                         )\n',
     _P + "test_a_stalled_map_read_blocks_inside_the_hook_timeout[powershell-cat-file blob]"),
)
for _row in _POSIX:
    sabotage_platform.PLATFORM_ONLY[_row[0]] = (
        frozenset({"linux"}), "its target test uses a FIFO, a symlink or a PATH shim (POSIX only)")
PROMOTE_PYTHON_ROUTE_MUTATIONS += _POSIX
sabotage_platform.PLATFORM_ONLY["python route: PowerShell input is read in the system code page"] = (
    frozenset({"win"}), "the `mbcs` codec and the console its target needs are Windows only")
