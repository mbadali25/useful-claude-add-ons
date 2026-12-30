"""CLDDEV-335: the handoff, context-watch and auto-clear mutations follow their code to python
without a harness edit (tests/sabotage_ported.py)."""
import pathlib
import re

import pytest

import sabotage_autocycle
import sabotage_ported
import sabotage_resume

_SCRIPTS = pathlib.Path(sabotage_ported.SCRIPTS)


@pytest.mark.parametrize("port", sabotage_ported.PORTS, ids=lambda p: p.before[0])
def test_the_modules_presence_alone_picks_the_mutations(tmp_path, port):
    module = tmp_path / "ported.py"
    moved = sabotage_ported.Port(str(module), port.before, port.after)

    absent = moved.entries()
    module.write_text("", encoding="utf-8")

    # An empty module holds no anchor, and is still the choice: a port that
    # loses an anchor fails rather than falling back to the shell line.
    assert (absent, moved.entries()) == ((port.before,), port.after)


@pytest.mark.parametrize("port", sabotage_ported.PORTS, ids=lambda p: p.before[0])
def test_every_ported_mutation_aims_at_the_module_or_a_shell_route(port):
    targets = [entry[1] for entry in port.after]

    shells = {sabotage_ported.READ_SH, sabotage_ported.WRITE_SH}
    assert (targets[0], set(targets[1:]) <= shells) == \
        (port.module, True)


@pytest.mark.parametrize("port", sabotage_ported.PORTS, ids=lambda p: p.before[0])
def test_both_tables_carry_the_entries_in_force(port):
    table = sabotage_autocycle.AUTOCYCLE_MUTATIONS + sabotage_resume.RESUME_MUTATIONS

    assert [table.count(entry) for entry in port.entries()] == [1] * len(port.entries())


@pytest.mark.parametrize("module, script, expected", [
    (sabotage_ported.READ_PY, "handoff-read.sh", set()),
    (sabotage_ported.WRITE_PY, "handoff-write.sh",
     {"event_claim.py", "crew_resume.py", "crew_autopilot.py"}),
    (sabotage_ported.WATCH_PY, "context-watch.sh", {"crew_autocycle.py"}),
    (sabotage_ported.CLEAR_PY, "auto-clear.sh", {"crew_autocycle.py", "crew_resume.py"}),
])
def test_a_port_under_another_name_is_noticed(module, script, expected):
    """While the module does not exist, the shell script runs no other python
    that could be the port under a name the tables do not watch."""
    if pathlib.Path(module).is_file():
        return
    lines = (_SCRIPTS / script).read_text(encoding="utf-8").splitlines()
    named = {name for line in lines if not line.lstrip().startswith("#")
             for name in re.findall(r"\b\w+\.py\b", line)}

    assert named == expected
