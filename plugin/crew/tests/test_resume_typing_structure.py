"""T-0013: the ORDER of the resume typing path, read from the sender.

Static text only -- nothing here executes a sender. Each check asserts that a
gate sits before the keystroke it guards, in the one order that makes it
load-bearing: claim the per-handoff marker after every refusal, record the
run, then spawn; in the tmux sender, delay -> ready probe -> inhibit ->
send-keys. A gate moved after its keystroke still passes
every behavioural test that sets CREW_AUTOCLEAR_INHIBIT, which is why this
file exists (after test_auto_clear_review_fixes.py's structural order test).
"""
import inspect

import context  # noqa: F401  pylint: disable=unused-import
import crew_auto_clear


def _in_order(text, markers):
    """The offset of each marker, each searched after the previous one; -1
    for one that is missing or out of order."""
    offsets, at = [], 0
    for marker in markers:
        found = text.find(marker, at)
        offsets.append(found)
        at = found + len(marker) if found >= 0 else at
    return offsets


def _sender():
    return crew_auto_clear.resume_script(
        "/t/own", "/r", {"target": "%1", "command": "/crew:done", "timeout": "15", "delay": "2"})


def test_sh_resume_block_claims_records_then_spawns():
    block = inspect.getsource(crew_auto_clear.resume)
    markers = ['read_plan("resume_plan"', 'if status != "send":', "claim(marker)", "record_run(root",
               'if recorded != "ok":', "spawn(sender)"]

    assert -1 not in _in_order(block, markers), list(zip(markers, _in_order(block, markers)))
    assert '"crew_resume.py"), "record"' in inspect.getsource(crew_auto_clear.record_run)


def test_sh_sender_delays_probes_then_inhibits_then_sends():
    block = _sender()
    markers = ["sleep 2\n", 'while [ "$state" != "ready" ]; do',
               'if [ -n "${CREW_AUTOCLEAR_INHIBIT:-}" ]; then', 'tmux send-keys -t "$PANE" -l "$TEXT"',
               "sleep 0.5", 'tmux send-keys -t "$PANE" Enter']

    assert -1 not in _in_order(block, markers), list(zip(markers, _in_order(block, markers)))
    assert block.count("send-keys") == 2


def test_sh_resume_block_exits_before_the_clear_path():
    main = inspect.getsource(crew_auto_clear.main)
    markers = ['if resuming == "1":', "resume(root", "else:", "clear(root"]

    assert -1 not in _in_order(main, markers), main
    assert "clear_script" not in inspect.getsource(crew_auto_clear.resume)
