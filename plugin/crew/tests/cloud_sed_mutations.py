"""CLDDEV-385 mutations (what sed is told to run), in `sabotage.py`'s tuple shape.

UNWIRED, as `cloud_assign_mutations.py` is and for its reason: `sabotage*.py` is in the review harness and
the guard changed here is not. Each anchor is kept unique by `test_cloud_guard_sed.py`. To run them:

    cd plugin/crew/tests && python3 -c "import sabotage, cloud_sed_mutations as m; \\
        sabotage.MUTATIONS = m.MUTATIONS; raise SystemExit(sabotage.main())"
"""
import os

_SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
GUARD = os.path.join(_SCRIPTS, "cloud_guard.py")
GUARDS = os.path.join(_SCRIPTS, "crew_guards.py")
_T = "tests/test_cloud_guard_sed.py::"
_BLOCK = _T + "test_must_refuse"

MUTATIONS = (
    ("cloud sed: sed is not read", GUARD,
     "        return _sed_findings(sed_args, text, env, depth, ctx, seq, mark=mark)\n",
     "        return []\n", _BLOCK),
    ("cloud sed: unreadable text passes", GUARD,
     "    if opaque is not None:\n        out.append(Finding(UNREADABLE_RULE, text, f\"{tool} runs",
     "    if False:\n        out.append(Finding(UNREADABLE_RULE, text, f\"{tool} runs", _BLOCK),
    ("cloud sed: the literal gate is not asked", GUARD,
     "        gated = _literal_gate(\"bash\", command)\n        if gated",
     "        gated = None\n        if gated", _BLOCK),
    ("cloud sed: the words crew reads are not capped", GUARD,
     "    if _SED_LEFT[\"chars\"] < 0:\n", "    if False:\n", _T + "test_a_long_script_crew_does_not_read_is_refused"),
    ("cloud sed: the commands crew judges are not capped", GUARD,
     "        if _SED_LEFT[\"commands\"] < 0:\n", "        if False:\n",
     _T + "test_more_command_text_than_crew_reads_is_refused"),
    ("cloud sed: an e command ends at a semicolon", GUARDS,
     "            while pos < size and script[pos] != \"\\n\":\n                pos += 2",
     "            while pos < size and script[pos] not in \"\\n;\":\n                pos += 2", _BLOCK),
    ("cloud sed: the e flag is skipped", GUARDS,
     "                    yield \"s\", \"\"\n", "                    pass\n", _BLOCK),
    ("cloud sed: a substitution is read as sed syntax", GUARDS,
     "    masked = list(_sed_events(_sed_masked(script))) if run_time else events\n",
     "    masked = events\n", _T + "test_must_pass"),
    ("cloud sed: every run-time script is refused", GUARDS,
     "        if not run_time or _verb_on_line(\" \".join(words)) is not None:\n",
     "        if True:\n", _T + "test_must_pass"),
)
