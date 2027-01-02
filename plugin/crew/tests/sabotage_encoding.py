"""The CLDDEV-364 mutations: the gate's text is UTF-8, and what cannot be read back
fails. Same tuple shape as `sabotage.py`'s MUTATIONS -- (label, target, find,
replace, test) -- and appended to it there. Run `sabotage.py`, not this file.

Every target is a case in `test_verify_gate_encoding.py`. The entries that put a
code page back are Windows-only (`sabotage_platform.PLATFORM_ONLY`): elsewhere the
locale is UTF-8 and nothing would change. The two about opening a name are Linux-only:
Windows and macOS do not take a file name's encoding from the locale.
"""
import os

CREW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_S = os.path.join(CREW, "hooks", "scripts")
SH = os.path.join(_S, "verify-gate.sh")
MATCHER = os.path.join(_S, "verify_match.py")
FINGERPRINT = os.path.join(_S, "verify_fingerprint.py")
_T = "tests/test_verify_gate_encoding.py::"

WINDOWS_ENTRIES = (
    ("encoding: the matcher prints in the machine's code page", SH,
     '"$PY" -X utf8 -I "$GATE_SCRIPT_DIR/verify_match.py" "$CHANGED_FILE"',
     '"$PY" -I "$GATE_SCRIPT_DIR/verify_match.py" "$CHANGED_FILE"',
     _T + "test_an_unmatched_file_name_does_not_stop_the_matcher[cjk]"),
    ("encoding: a declared value is printed in the machine's code page", SH,
     'ENV_LINES=$(printf \'%s\' "$ENV_JSON" | "$PY" -X utf8 -I -c',
     'ENV_LINES=$(printf \'%s\' "$ENV_JSON" | "$PY" -I -c',
     _T + "test_a_declared_value_reaches_the_rule[cjk]"),
    ("encoding: the fingerprint reads its list in the machine's code page", FINGERPRINT,
     "        sys.stdin.reconfigure(**_TEXT)\n", "        pass\n",
     _T + "test_an_untracked_edit_moves_the_fingerprint[cjk]"),
    ("encoding: the fingerprint reads the index in the machine's code page", FINGERPRINT,
     '"ls-files", "-s", "-z"),\n            cwd=root, capture_output=True, **_TEXT,',
     '"ls-files", "-s", "-z"),\n            cwd=root, capture_output=True, text=True,',
     _T + "test_a_staged_edit_moves_the_fingerprint[cjk]"),
    ("encoding: the review's gate check lists names in the machine's code page",
     os.path.join(_S, "review_gate.py"),
     'capture_output=True, encoding="utf-8", errors="surrogateescape",',
     "capture_output=True, text=True,",
     _T + "test_the_review_reads_the_same_tree_as_the_gate[cjk]"),
    ("encoding: the not-verified report prints in the machine's code page",
     os.path.join(_S, "verify_record.py"),
     '            stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\\n")\n',
     '            stream.reconfigure(newline="\\n")\n',
     _T + "test_a_not_verified_reminder_is_still_printed"),
    ("encoding: the trust status prints in the machine's code page",
     os.path.join(_S, "verify_trust.py"),
     '            _stream.reconfigure(encoding="utf-8", errors="backslashreplace")\n',
     "            pass\n",
     _T + "test_the_trust_status_prints_a_path_outside_the_code_page"),
    ("encoding: a tracked name Windows cannot hold is fingerprinted as absent", FINGERPRINT,
     '    if windows and re.search("[\\ud800-\\udfff]", rel):\n', "    if False:\n",
     _T + "test_stop_runs_again_after_an_edit_to_an_ignored_raw_name[e9]"),
    ("encoding: a path too long for Windows is fingerprinted as absent", FINGERPRINT,
     "or (windows and len(os.path.abspath(full)) >= _WINDOWS_MAX_PATH)", "or False",
     _T + "test_a_path_past_the_windows_limit_never_matches_there"),
)

LINUX_ENTRIES = (
    ("encoding: the tree snapshot opens names in the locale's encoding",
     os.path.join(_S, "verify_record.py"),
     "        full = verify_fingerprint.on_disk(root, rel)\n",
     "        full = os.path.join(root, rel)\n",
     _T + "test_a_mode_change_moves_the_tree_snapshot_in_another_locale"),
    ("encoding: the fingerprint opens names in the locale's encoding", FINGERPRINT,
     "        full = on_disk(root, rel)\n", "        full = os.path.join(root, rel)\n",
     _T + "test_an_edit_moves_the_fingerprint_in_another_locale[e-acute]"),
)

POSIX_ENTRIES = (
    ("encoding: a name git quoted is fingerprinted as absent", FINGERPRINT,
     "or rel.startswith('\"')", "or False",
     _T + "test_a_name_that_cannot_be_opened_never_matches_a_fingerprint[quoted-tab]"),
)

ENCODING_MUTATIONS = WINDOWS_ENTRIES + LINUX_ENTRIES + POSIX_ENTRIES + (
    ("encoding: a file that cannot be read is fingerprinted as absent", FINGERPRINT,
     'return "absent" if os.path.isdir(path) else os.urandom(16).hex()', 'return "absent"',
     _T + "test_a_file_that_is_there_but_cannot_be_read_never_matches"),
    ("encoding: a name is not given back as the bytes git printed", FINGERPRINT,
     '    if os.name == "nt":\n        return os.path.join(root, rel)\n',
     "    if True:\n        return os.path.join(root, rel)\n",
     _T + "test_a_name_is_opened_by_its_utf_8_bytes_on_posix"),
    ("encoding: a command holding half a surrogate pair runs", MATCHER,
     "        if SURROGATE.search(c):\n", "        if False:\n",
     _T + "test_a_command_holding_half_a_surrogate_pair_is_refused[run-low]"),
    ("encoding: a declared value holding half a surrogate pair reaches the rule", SH,
     'sys.stdout.reconfigure(errors="strict")\n', "\n",
     _T + "test_a_declared_value_that_cannot_be_written_fails_the_rule[low]"),
    ("encoding: a name that is not UTF-8 stops the matcher", MATCHER,
     'encoding="utf-8",errors="surrogateescape").read()', 'encoding="utf-8").read()',
     _T + "test_a_name_that_is_not_utf_8_does_not_stop_the_matcher"),
    ("encoding: a name git could not spell is fingerprinted as absent", FINGERPRINT,
     '    return ("\\ufffd" in rel or ', "    return (",
     _T + "test_a_name_git_cannot_spell_never_matches_a_fingerprint"),
    ("encoding: a rule runs although its declared environment could not be read back", SH,
     '    if [ "${ENV_LINES##*$\'\\n\'}" != "END" ]; then\n', "    if false; then\n",
     _T + "test_an_environment_step_that_dies_fails_the_rule"),
    ("encoding: an empty command with an environment passes", SH,
     '  if [ -z "$c" ]; then\n', "  if false; then\n",
     _T + "test_an_empty_command_with_an_environment_fails"),
    ("encoding: a command that could not be read back does not fail the run", SH,
     '  STATUS_AT[$POS]="unknown"\n  FAILED=1\n', '  STATUS_AT[$POS]="unknown"\n',
     _T + "test_an_environment_step_that_dies_fails_the_rule"),
)
