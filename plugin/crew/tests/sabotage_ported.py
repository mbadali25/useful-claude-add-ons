"""The sabotage mutations whose target moves when the shell hooks move to Python
(CLDDEV-335).

Mutations in `sabotage_resume.py` and `sabotage_autocycle.py` anchor on exact
lines of the hook scripts that are moving. A port is feature
work and a sabotage table is harness, so the two cannot land together
(scripts/check-tooling-pr.py). This module lets the port land without editing
a table: each `Port` below holds the mutation used while its Python module
does not exist, and the ones used from the moment it does.

The choice is made by the module's presence alone, never by which anchor
happens to match. So once the module exists, a missing anchor is ANCHOR LOST
in the runners and a failure in the standing tests, not a quiet return to the
shell line.

WHAT THE PORT HAS TO PROVIDE:

- the modules `crew_handoff_read.py` and `crew_handoff_write.py`, each
  containing its `after` anchor exactly once;
- a shell route for a host with no python, keeping the lines the `after` shell
  mutations anchor on, plus the two `rm` / stuck-marker lines
  `sabotage_resume.py` still anchors on in `handoff-write.sh`;
- the two no-python tests the `after` shell mutations name.

THE CONTEXT WATCHER. The eight `WATCH_*` entries below follow
`context-watch.sh` to `crew_context_watch.py` the same way, and the port has to
provide that module with each `after` anchor exactly once. It has no shell
mutation: with no python, auto-clear.sh stands down, so the markers and the
handover have no shell behaviour left to hold.

THE SENDER. `SENDER_STDOUT` and the five `CLEAR_*` entries follow `auto-clear.sh`
to `crew_auto_clear.py`. The port has to provide that module with each `after`
anchor exactly once (the two gate entries share one), still writing its detached
sender as a script whose delay line is `f"sleep {delay}\\n"`, and starting it from
one place. `auto-clear.sh` must keep no `.crew/` gate of its own, or the gate
mutations are never reached. It has no shell mutation: with no python nothing is
checked, and nothing checked never clears.
"""
import os

CREW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CREW, "hooks", "scripts")
READ_SH = os.path.join(SCRIPTS, "handoff-read.sh")
WRITE_SH = os.path.join(SCRIPTS, "handoff-write.sh")
READ_PY = os.path.join(SCRIPTS, "crew_handoff_read.py")
WRITE_PY = os.path.join(SCRIPTS, "crew_handoff_write.py")
WATCH_SH = os.path.join(SCRIPTS, "context-watch.sh")
CLEAR_SH = os.path.join(SCRIPTS, "auto-clear.sh")
WATCH_PY = os.path.join(SCRIPTS, "crew_context_watch.py")
CLEAR_PY = os.path.join(SCRIPTS, "crew_auto_clear.py")
_CYCLE = "tests/test_auto_cycle.py::"
_HOOK = "tests/test_crew_resume_hook.py::"
_OFF = "  # pylint: disable=using-constant-test\n"


class Port:
    """`before`: the mutation while `module` does not exist. `after`: the
    mutations once it does. Each is a (label, target, find, replace, test)."""

    def __init__(self, module, before, after):
        self.module = module
        self.before = before
        self.after = tuple(after)

    def entries(self):
        return self.after if os.path.isfile(self.module) else (self.before,)


_READ_RESET_SH = (
    "rm -f \".crew/.handoff-requested-${KEY}\" \".crew/.autoclear-sent-${KEY}\"\n",
    "rm -f .crew/.handoff-requested-* .crew/.autoclear-sent-*\n",
)

READ_RESET = Port(
    READ_PY,
    ("one bash SessionStart re-arms every session", READ_SH, *_READ_RESET_SH,
     _CYCLE + "test_one_sessions_start_does_not_rearm_another[sh]"),
    (("one SessionStart re-arms every session", READ_PY,
      "for name in (f\".handoff-requested-{key}\", f\".autoclear-sent-{key}\"):\n",
      "for name in [n for n in os.listdir(\".crew\")\n"
      "                 if n.startswith((\".handoff-requested-\", \".autoclear-sent-\"))]:\n",
      _CYCLE + "test_one_sessions_start_does_not_rearm_another[sh]"),
     ("one no-python SessionStart re-arms every session", READ_SH, *_READ_RESET_SH,
      _CYCLE + "test_with_no_python_one_sessions_start_does_not_rearm_another[sh]")))

WRITE_RECORD = Port(
    WRITE_PY,
    ("handoff-write.sh stops writing the PreCompact record", WRITE_SH,
     '  printf \'%s\' "$INPUT" | "$CLAIM_PY" "$(dirname "${BASH_SOURCE[0]}")/crew_resume.py" '
     "precompact --root . >/dev/null 2>&1\n",
     "  :\n",
     _HOOK + "test_precompact_manual_compact_may_run"),
    (("handoff-write stops writing the PreCompact record", WRITE_PY,
      'crew_resume.write_precompact_record(crew_context.find_root("."), payload)\n',
      "None\n",
      _HOOK + "test_precompact_manual_compact_may_run"),))

_GATE_SH = (
    "[ -f .crew/config.json ] || [ -f .crew/crew.json ] || exit 0\n",
    "[ -f .crew/config.json ] || exit 0\n",
)

WRITE_GATE = Port(
    WRITE_PY,
    ("handoff-write.sh exits in a crew.json-only repo again", WRITE_SH, *_GATE_SH,
     _HOOK + "test_a_crew_json_only_repo_still_records_a_manual_compact[sh]"),
    (("handoff-write exits in a crew.json-only repo again", WRITE_PY,
      'os.path.isfile(".crew/config.json") or os.path.isfile(".crew/crew.json")',
      'os.path.isfile(".crew/config.json")',
      _HOOK + "test_a_crew_json_only_repo_still_records_a_manual_compact[sh]"),
     ("with no python, a crew.json-only repo keeps its old record", WRITE_SH, *_GATE_SH,
      _HOOK + "test_with_no_python_a_crew_json_only_repo_drops_the_old_record[sh]")))

WATCH_MARKER = Port(
    WATCH_PY,
    ("two bash sessions share one wrap-up marker again", WATCH_SH,
     "  MARKER=\".crew/.handoff-requested-${SESSION_KEY}\"\n",
     "  MARKER=\".crew/.handoff-requested\"\n",
     _CYCLE + "test_two_sessions_in_one_repo_each_get_their_own_wrap_up[sh]"),
    (("two sessions share one wrap-up marker again", WATCH_PY,
      '    marker = f".crew/.handoff-requested-{key}"\n',
      '    marker = ".crew/.handoff-requested"\n',
      _CYCLE + "test_two_sessions_in_one_repo_each_get_their_own_wrap_up[sh]"),))

WATCH_KEY = Port(
    WATCH_PY,
    ("the bash session key drifts from python's", WATCH_SH,
     "  local key=\"${1//[^A-Za-z0-9_-]/_}\"\n",
     "  local key=\"${1//[^A-Za-z0-9_]/_}\"\n",
     _CYCLE + "test_the_session_key_is_the_same_in_every_flavour[sh]"),
    (("the watcher's session key drifts from crew_autocycle's", WATCH_PY,
      '    key = crew_autocycle.session_key(session_id)\n',
      '    key = re.sub(r"[^A-Za-z0-9_]", "_", session_id)[:100]\n',
      _CYCLE + "test_the_session_key_is_the_same_in_every_flavour[sh]"),))

WATCH_REARM = Port(
    WATCH_PY,
    ("bash re-arms without the reading ever dropping", WATCH_SH,
     "  if [ \"${OVER:-0}\" -eq 0 ] && [ \"$SOURCE\" = \"exact\" ]; then\n",
     "  if [ \"$SOURCE\" = \"exact\" ]; then\n",
     _CYCLE + "test_wrap_up_blocks_once_per_crossing[sh]"),
    (("the watcher re-arms without the reading ever dropping", WATCH_PY,
      '        if over == 0 and source == "exact":\n',
      '        if source == "exact":\n',
      _CYCLE + "test_wrap_up_blocks_once_per_crossing[sh]"),))

WATCH_CONTINUATION = Port(
    WATCH_PY,
    ("bash skips auto-clear on the continuation turn again", WATCH_SH,
     "if [ \"$STOP_ACTIVE\" = 1 ]; then\n  if [ -f \"$MARKER\" ]; then\n",
     "if [ \"$STOP_ACTIVE\" = 1 ]; then\n  if false; then\n",
     _CYCLE + "test_the_forced_continuation_hands_over_to_auto_clear[sh]"),
    (("the watcher skips auto-clear on the continuation turn again", WATCH_PY,
      '    if stop_active:\n        if os.path.isfile(marker):\n',
      '    if stop_active:\n        if False:' + _OFF,
      _CYCLE + "test_the_forced_continuation_hands_over_to_auto_clear[sh]"),))

WATCH_ESTIMATE = Port(
    WATCH_PY,
    ("bash trusts an estimate", WATCH_SH,
     "trusted = 1 if why == \"measured\" else 0\n",
     "trusted = 1\n",
     _CYCLE + "test_the_marker_records_whether_the_reading_can_be_trusted["
     "estimated-estimated-from-transcript-size-sh]"),
    (("the watcher trusts an estimate", WATCH_PY,
      'trusted = 1 if why == "measured" else 0\n',
      'trusted = 1\n',
      _CYCLE + "test_the_marker_records_whether_the_reading_can_be_trusted["
      "estimated-estimated-from-transcript-size-sh]"),))

WATCH_COMPACTION = Port(
    WATCH_PY,
    ("bash trusts a reading from before a compaction", WATCH_SH,
     "elif boundary_at > last_at:\n",
     "elif False:" + _OFF,
     _CYCLE + "test_the_marker_records_whether_the_reading_can_be_trusted["
     "stale-stale-reading-before-compaction-sh]"),
    (("the watcher trusts a reading from before a compaction", WATCH_PY,
      'elif boundary_at > last_at:\n',
      'elif False:' + _OFF,
      _CYCLE + "test_the_marker_records_whether_the_reading_can_be_trusted["
      "stale-stale-reading-before-compaction-sh]"),))

SENDER_STDOUT = Port(
    CLEAR_PY,
    ("auto-clear.sh's detached sender keeps the hook's stdout", CLEAR_SH,
     'setsid bash "$send_script" 3>&- >/dev/null 2>&1 &',
     'setsid bash "$send_script" &',
     _CYCLE + "test_context_watch_stdout_reaches_eof_promptly_even_with_a_long_delay"),
    (("auto-clear's detached sender keeps the hook's stdout", CLEAR_PY,
      "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True",
      "start_new_session=True",
      _CYCLE + "test_context_watch_stdout_reaches_eof_promptly_even_with_a_long_delay"),))

_CLEAR = "tests/test_auto_clear.py::"
_NO_CONFIG = _CLEAR + "test_a_crew_directory_with_no_config_json_arms_and_reaches_the_session_check_sh"
_NO_CREW = _CLEAR + "test_no_crew_directory_at_all_stays_silent_and_creates_nothing_sh"
_PY_GATE = '    if not os.path.isdir(".crew"):\n        return 0\n'

# The `.crew/` directory gate (crew 1.0 F4): a `.crew/` with no config.json must ARM.
CLEAR_GATE = Port(
    CLEAR_PY,
    ("auto-clear.sh's .crew/ directory gate reverts to the old config.json check", CLEAR_SH,
     "[ -d .crew ] || exit 0\nLOG=\".crew/.autoclear.log\"\n",
     "[ -f .crew/config.json ] || exit 0\nLOG=\".crew/.autoclear.log\"\n",
     _NO_CONFIG),
    (("auto-clear's .crew/ directory gate reverts to the old config.json check", CLEAR_PY,
      _PY_GATE,
      '    if not os.path.isfile(".crew/config.json"):\n        return 0\n',
      _NO_CONFIG),))

# A repo with no `.crew/` must never get one. In shell the gate has to go with the
# mkdir, or the mkdir is dead code; in python one edit does both.
CLEAR_NEVER_CREATE = Port(
    CLEAR_PY,
    ("auto-clear.sh's directory gate is gone and note() creates .crew/ again", CLEAR_SH,
     "[ -d .crew ] || exit 0\n"
     "LOG=\".crew/.autoclear.log\"\n"
     "\n"
     "note() {  # one line to the log and to stderr; the log is the one anybody reads\n"
     "  # `.crew/` is guaranteed to exist by the gate above, which runs before this\n"
     "  # function is ever called -- no mkdir needed, and none may run here: a\n"
     "  # repo with no `.crew/` must never get one created as a side effect.\n"
     "  printf",
     "LOG=\".crew/.autoclear.log\"\n"
     "\n"
     "note() {  # one line to the log and to stderr; the log is the one anybody reads\n"
     "  mkdir -p .crew 2>/dev/null\n"
     "  printf",
     _NO_CREW),
    (("auto-clear's directory gate is gone and it creates .crew/ again", CLEAR_PY,
      _PY_GATE,
      '    os.makedirs(".crew", exist_ok=True)\n',
      _NO_CREW),))

_NOTIFY_DELAY = _CYCLE + "test_notify_dry_run_never_reports_a_delay_number[sh]"

CLEAR_NOTIFY_DELAY = Port(
    CLEAR_PY,
    ("auto-clear.sh's notify dry-run echoes the configured delay again", CLEAR_SH,
     '  [ "$RESOLVED" = "notify" ] && DELAY_LINE="delay: n/a (notify sends no keystroke)"\n',
     "",
     _NOTIFY_DELAY),
    (("auto-clear's notify dry-run echoes the configured delay again", CLEAR_PY,
      'delay_line = "delay: n/a (notify sends no keystroke)"\n',
      'delay_line = delay_line\n',
      _NOTIFY_DELAY),))

_SENDER_SLEEP = _CYCLE + "test_the_configured_delay_reaches_the_detached_senders_own_sleep_argument[9]"

CLEAR_SENDER_SLEEP = Port(
    CLEAR_PY,
    ("auto-clear.sh's detached sender hardcodes its own sleep again", CLEAR_SH,
     'echo "sleep $DELAY"\n',
     'echo "sleep 3"\n',
     _SENDER_SLEEP),
    (("auto-clear's detached sender hardcodes its own sleep again", CLEAR_PY,
      'f"sleep {delay}\\n"',
      '"sleep 3\\n"',
      _SENDER_SLEEP),))

_NO_TARGET = _CYCLE + "test_notifys_dry_run_plan_has_no_target_line[sh]"

CLEAR_TARGET_LINE = Port(
    CLEAR_PY,
    ("auto-clear.sh prints an empty target line for notify again", CLEAR_SH,
     '  if [ -n "$LABEL" ]; then\n'
     "    printf 'autoclear: would send\\n  method: %s\\n  target: %s\\n  command: %s\\n  %s\\n' \\\n"
     '      "$RESOLVED" "$LABEL" "$COMMAND" "$DELAY_LINE"\n'
     "  else\n"
     "    printf 'autoclear: would send\\n  method: %s\\n  command: %s\\n  %s\\n' \\\n"
     '      "$RESOLVED" "$COMMAND" "$DELAY_LINE"\n'
     "  fi\n",
     "  printf 'autoclear: would send\\n  method: %s\\n  target: %s\\n  command: %s\\n  %s\\n' \\\n"
     '    "$RESOLVED" "$LABEL" "$COMMAND" "$DELAY_LINE"\n',
     _NO_TARGET),
    (("auto-clear prints an empty target line for notify again", CLEAR_PY,
      '    if label:\n',
      '    if True:' + _OFF,
      _NO_TARGET),))

WATCH_NOTIFY = Port(
    WATCH_PY,
    ("context-watch.sh swallows auto-clear's stdout when mktemp fails again", WATCH_SH,
     "  exec 3>&1\n"
     "  err=$(bash \"$(dirname \"${BASH_SOURCE[0]}\")/auto-clear.sh\" --root \"$PWD\" "
     "--session \"$SESSION_ID\" 2>&1 1>&3)\n"
     "  rc=$?\n"
     "  exec 3>&-\n",
     "  out_file=$(mktemp 2>/dev/null) || out_file=\"\"\n"
     "  if [ -n \"$out_file\" ]; then\n"
     "    err=$(bash \"$(dirname \"${BASH_SOURCE[0]}\")/auto-clear.sh\" --root \"$PWD\" --session \"$SESSION_ID\" \\\n"
     "          2>&1 1>\"$out_file\")\n"
     "    rc=$?\n"
     "    out=$(cat \"$out_file\" 2>/dev/null)\n"
     "    rm -f \"$out_file\"\n"
     "    [ -n \"$out\" ] && printf '%s\\n' \"$out\"\n"
     "  else\n"
     "    err=$(bash \"$(dirname \"${BASH_SOURCE[0]}\")/auto-clear.sh\" --root \"$PWD\" "
     "--session \"$SESSION_ID\" 2>&1 1>/dev/null)\n"
     "    rc=$?\n"
     "  fi\n",
     "tests/test_auto_clear_review_fixes.py::"
     "test_context_watch_forwards_the_notify_json_even_when_mktemp_fails"),
    (("the watcher swallows auto-clear's stdout", WATCH_PY,
      'done = subprocess.run(cmd, stdout=None, stderr=subprocess.PIPE, check=False)\n',
      'done = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=False)\n',
      "tests/test_auto_clear_review_fixes.py::"
      "test_context_watch_forwards_the_notify_json_even_when_mktemp_fails"),))

PORTS = (READ_RESET, WRITE_RECORD, WRITE_GATE,
         WATCH_MARKER,
         WATCH_KEY,
         WATCH_REARM,
         WATCH_CONTINUATION,
         WATCH_ESTIMATE,
         WATCH_COMPACTION,
         SENDER_STDOUT,
         WATCH_NOTIFY,
         CLEAR_GATE,
         CLEAR_NEVER_CREATE,
         CLEAR_NOTIFY_DELAY,
         CLEAR_SENDER_SLEEP,
         CLEAR_TARGET_LINE)
