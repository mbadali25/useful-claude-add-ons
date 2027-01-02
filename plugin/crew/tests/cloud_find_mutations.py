"""CLDDEV-396 mutations (what `find` is told to run), in `sabotage.py`'s tuple shape.

UNWIRED, as `cloud_sed_mutations.py` is and for its reason: `sabotage*.py` is in the review harness and
the guard changed here is not. Each anchor is kept unique by `test_cloud_guard_find.py`. To run them:

    cd plugin/crew/tests && python3 -c "import sabotage, cloud_find_mutations as m; \\
        sabotage.MUTATIONS = m.MUTATIONS; raise SystemExit(sabotage.main())"
"""
import os

GUARD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts",
                     "cloud_guard.py")
_T = "tests/test_cloud_guard_find.py::"

MUTATIONS = (
    ("cloud find: what find runs is not judged", GUARD,
     "        out.extend(_find_findings(head, find_args, stdin, env, shell, depth, ctx, seq, mark=mark, cmd=cmd))\n",
     "        pass\n", _T + "test_judged_as_typed"),
    ("cloud find: a filled-in operation passes", GUARD,
     "        found = [_filled_by_find(f, argv, taken) for f in found]\n", "        pass\n", _T + "test_must_refuse"),
    ("cloud find: a switch among az's words ends them", GUARD,
     "        elif cloud == \"az\" and not (_abbreviates(arg, _AZ_SWITCHES)",
     "        elif cloud == \"az\" and not (False",
     _T + "test_an_operation_written_as_braces_is_refused"),
    ("cloud find: an earlier command takes the piped script", GUARD,
     "        if once and not fed:\n            read.add(once)\n", "        stdin = None if found else stdin\n",
     _T + "test_a_piped_script_is_judged_after_an_earlier_command"),
    ("cloud find: every log row holds the whole line", GUARD,
     "        shown = command if not number or left >= 0 else", "        shown = command if True else",
     _T + "test_a_long_command_is_not_repeated_into_every_log_row"),
    ("cloud find: a command with no end is dropped", GUARD,
     "                words.append(word)\n    if words:\n        yield moves, words\n",
     "                words.append(word)\n", _T + "test_must_refuse"),
    ("cloud find: the folder is not marked as moved", GUARD,
     "        if found and moves:\n", "        if False:\n",
     _T + "test_execdir_marks_the_folder_as_moved_only_for_what_is_judged"),
    ("cloud find: a repeated command is judged again", GUARD,
     "        seen.add(key)\n", "        pass\n", _T + "test_a_repeated_command_is_judged_once"),
    ("cloud find: what fd runs is not judged", GUARD,
     "    find_args = args if head in _FD_HEADS else _find_args(head, args)\n",
     "    find_args = _find_args(head, args)\n", _T + "test_what_fd_runs_is_judged_as_typed"),
    ("cloud find: a found program is not named", GUARD,
     "            ran += [([program, *argv[1:]], literal) for program, literal in sorted(programs.items())]\n",
     "            pass\n", _T + "test_a_found_program_run_with_cloud_words_is_refused"),
    ("cloud find: a variable operation in a handed script passes", GUARD,
     "        taken = _found_names(argv)\n", "        taken = None\n",
     _T + "test_an_operation_taken_from_a_found_file_is_refused"),
    ("cloud find: one shell reads the piped script for all", GUARD,
     "        once = kind if kind in SQL_CLIENTS else None\n", "        once = kind\n",
     _T + "test_each_shell_that_reads_the_piped_script_is_judged"),
    ("cloud find: no overall deadline", GUARD,
     "    timer = _arm_deadline(root, mode)\n", "    timer = None\n",
     _T + "test_judging_that_outlasts_the_deadline_is_refused"),
    ("cloud find: every variable may hold a found file", GUARD,
     "    return taken\n\n\ndef _reads_found", "    return lambda name: True\n\n\ndef _reads_found",
     _T + "test_a_found_file_passed_to_a_script_as_an_argument_passes"),
    ("cloud find: a value does not carry to a variable", GUARD,
     "        if value is True or value and reaches(value):\n", "        if False:\n",
     _T + "test_an_operation_taken_from_a_found_file_is_refused"),
    ("cloud find: fd appends after az's verb", GUARD,
     "                and not _az_verb_given(words):\n", "                and True:\n",
     _T + "test_what_fd_runs_must_pass"),
)
