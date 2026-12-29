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
     "        out.extend(_find_findings(find_args, stdin, env, shell, depth, ctx, seq))\n",
     "        pass\n", _T + "test_judged_as_typed"),
    ("cloud find: a filled-in operation passes", GUARD,
     "        found = [_filled_by_find(f, argv) for f in found]\n", "        pass\n", _T + "test_must_refuse"),
    ("cloud find: a switch among az's words ends them", GUARD,
     "        elif cloud == \"az\" and not (_abbreviates(arg, _AZ_SWITCHES)",
     "        elif cloud == \"az\" and not (False",
     _T + "test_an_operation_written_as_braces_is_refused"),
    ("cloud find: an earlier command takes the piped script", GUARD,
     "        if kind and not fed:\n            read.add(kind)\n", "        stdin = None if found else stdin\n",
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
)
