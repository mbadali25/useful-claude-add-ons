"""The handoff mutations whose target moves when the shell hooks move to Python
(CLDDEV-335).

Five mutations in `sabotage_resume.py` and `sabotage_autocycle.py` anchor on
exact lines of `handoff-read.sh` and `handoff-write.sh`. A port is feature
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
"""
import os

CREW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CREW, "hooks", "scripts")
READ_SH = os.path.join(SCRIPTS, "handoff-read.sh")
WRITE_SH = os.path.join(SCRIPTS, "handoff-write.sh")
READ_PY = os.path.join(SCRIPTS, "crew_handoff_read.py")
WRITE_PY = os.path.join(SCRIPTS, "crew_handoff_write.py")
_CYCLE = "tests/test_auto_cycle.py::"
_HOOK = "tests/test_crew_resume_hook.py::"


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

PORTS = (READ_RESET, WRITE_RECORD, WRITE_GATE)
