"""T-0022 step 3: autopilot's docs phase.

    python3 -m pytest plugin/crew/tests/test_crew_autopilot_docs.py -q

`crew_autopilot.next_phase` runs `/crew:docs <id>` before the refresh and
every review round while `crew_docs_check` reports a document owed, stops
after two recorded runs, reads the check's `unknown` as owed, and stops
without writing when a document is owed after an accepted receipt. Every
repository is under tmp_path.
"""
import json
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_autopilot
import crew_autopilot_docs
import crew_docs_check
import scope_base
from review_fixtures import git
from test_crew_autopilot import (T, _approved, _ledger, _receipt, _receipt_ok, _refresh,
                                 _round, _snapshot)


def _docs(monkeypatch, status, *missing, reason="scope base abc (recorded)"):
    rows = [{"doc": doc, "verdict": "MISSING", "reason": "owed"} for doc in missing]
    monkeypatch.setattr(crew_docs_check, "ticket_docs", lambda root, ticket, **_kw: {
        "status": status, "reason": reason, "documents": rows,
        "not_measured": ["adr", "runbooks"], "base_source": "record"})


def _before_review(tmp_path, monkeypatch, refresh="stale"):
    root = _approved(tmp_path)
    _ledger(root, [_round(1, "CLEAN")], state="ACCEPTED", receipt=_receipt(1))
    _receipt_ok(monkeypatch, False)
    _refresh(monkeypatch, refresh, command="graphify update .")
    return root


def _next(root, **kwargs):
    return crew_autopilot.next_phase(str(root), T, **kwargs)


def test_next_docs_before_refresh(tmp_path, monkeypatch):
    root = _before_review(tmp_path, monkeypatch)
    _docs(monkeypatch, "missing", "CHANGELOG.md (crew 1.0.1)")

    got = _next(root)

    assert (got["phase"], got["stop"], got["command"]) == ("docs", False, f"/crew:docs {T}")
    assert "CHANGELOG.md (crew 1.0.1)" in got["reason"]


def test_next_docs_ok_goes_on_to_refresh(tmp_path, monkeypatch):
    root = _before_review(tmp_path, monkeypatch)
    _docs(monkeypatch, "ok")

    assert _next(root)["phase"] == "refresh"


def test_next_docs_unknown_stops_at_once(tmp_path, monkeypatch):
    root = _before_review(tmp_path, monkeypatch, refresh="fresh")
    _docs(monkeypatch, "unknown", reason="no scope base for T-1 (none recorded)")

    got = _next(root)

    assert (got["phase"], got["stop"], got["command"]) == ("docs-unknown", True, "")
    assert "no scope base" in got["reason"] and "cannot settle" in got["reason"]


def test_next_docs_unknown_never_reruns_docs(tmp_path, monkeypatch):
    """No recorded attempt, and none would help: the first answer is the stop."""
    root = _before_review(tmp_path, monkeypatch, refresh="stale")
    _docs(monkeypatch, "unknown", reason="git could not read TODO.md at abc")
    record = os.path.join(str(root), ".work", "tickets", T, crew_autopilot_docs.DOCS_RECORD)

    got = _next(root, phases_run=0, max_phases=12)

    assert (got["phase"], got["stop"], os.path.exists(record)) == ("docs-unknown", True, False)


def test_next_docs_check_that_raises_stops(tmp_path, monkeypatch):
    root = _before_review(tmp_path, monkeypatch, refresh="fresh")

    def boom(root, ticket, **_kw):
        raise RuntimeError("git vanished")
    monkeypatch.setattr(crew_docs_check, "ticket_docs", boom)

    got = _next(root)

    assert (got["phase"], got["stop"], "git vanished" in got["reason"]) == (
        "docs-unknown", True, True)


def test_next_docs_two_attempts_then_stop(tmp_path, monkeypatch):
    root = _before_review(tmp_path, monkeypatch)
    _docs(monkeypatch, "missing", "SECURITY.md")
    command = f"/crew:docs {T}"

    first = _next(root, phases_run=0, max_phases=12)
    crew_autopilot_docs.record_docs_attempt(str(root), T)
    second = _next(root, phases_run=1, last_command=command, max_phases=12)
    crew_autopilot_docs.record_docs_attempt(str(root), T)
    third = _next(root, phases_run=2, last_command=command, max_phases=12)

    assert [(r["phase"], r["stop"]) for r in (first, second, third)] == [
        ("docs", False), ("docs", False), ("docs", True)]
    assert "still MISSING after 2" in third["reason"] and "SECURITY.md" in third["reason"]


def test_next_docs_rerun_without_a_recorded_attempt_is_no_progress(tmp_path, monkeypatch):
    root = _before_review(tmp_path, monkeypatch)
    _docs(monkeypatch, "missing", "SECURITY.md")

    got = _next(root, phases_run=1, last_command=f"/crew:docs {T}", max_phases=12)

    assert (got["stop"], got["reason"].startswith("no progress")) == (True, True)


def test_docs_attempts_count_since_the_latest_review_round(tmp_path, monkeypatch):
    root = _before_review(tmp_path, monkeypatch)
    _docs(monkeypatch, "missing", "SECURITY.md")
    record = os.path.join(str(root), ".work", "tickets", T, crew_autopilot_docs.DOCS_RECORD)
    with open(record, "w", encoding="utf-8") as handle:
        json.dump({"attempts": [{"round": 0}, {"round": 0}]}, handle)

    assert _next(root)["stop"] is False


def test_docs_attempts_of_an_earlier_plan_do_not_count(tmp_path, monkeypatch):
    """T-0022 port review FIX: a successor plan restarts the round count at
    zero; two attempts at round 0 of the earlier plan are not this plan's."""
    root = _before_review(tmp_path, monkeypatch)
    _ledger(root, [_round(1, "BLOCK")], state="IN_REVIEW",
            successors=[{"after_round": 1, "plan_sha256": "b" * 64}])
    _docs(monkeypatch, "missing", "SECURITY.md")
    record = os.path.join(str(root), ".work", "tickets", T, crew_autopilot_docs.DOCS_RECORD)
    with open(record, "w", encoding="utf-8") as handle:
        json.dump({"attempts": [{"round": 0}, {"round": 0}]}, handle)

    assert crew_autopilot_docs._docs_attempts(  # pylint: disable=protected-access
        str(root), T) == 0
    assert crew_autopilot_docs.record_docs_attempt(str(root), T) == 1
    with open(record, encoding="utf-8") as handle:
        assert json.load(handle)["attempts"][-1]["plan"] == 1


@pytest.mark.parametrize("attempts", [
    [{"round": "0"}, {"round": "0"}],
    [{"round": 0, "plan": "0"}],
    [{"round": True}],
    [{"plan": 0}],
    ["attempt"],
], ids=["string-round", "string-plan", "bool-round", "no-round", "not-an-object"])
def test_docs_malformed_attempt_reads_spent(tmp_path, monkeypatch, attempts):
    """Group review (G2) FIX: a malformed attempt is never skipped, which
    would reset the count and allow runs past the cap; it reads as spent."""
    root = _before_review(tmp_path, monkeypatch)
    _docs(monkeypatch, "missing", "SECURITY.md")
    record = os.path.join(str(root), ".work", "tickets", T, crew_autopilot_docs.DOCS_RECORD)
    with open(record, "w", encoding="utf-8") as handle:
        json.dump({"attempts": attempts}, handle)

    assert crew_autopilot_docs._docs_attempts(  # pylint: disable=protected-access
        str(root), T) == crew_autopilot_docs.DOCS_ATTEMPTS
    assert (_next(root)["phase"], _next(root)["stop"]) == ("docs", True)


def test_docs_record_unreadable_reads_spent(tmp_path, monkeypatch):
    root = _before_review(tmp_path, monkeypatch)
    _docs(monkeypatch, "missing", "SECURITY.md")
    record = os.path.join(str(root), ".work", "tickets", T, crew_autopilot_docs.DOCS_RECORD)
    with open(record, "w", encoding="utf-8") as handle:
        handle.write("{torn")

    got = _next(root)

    assert (got["phase"], got["stop"]) == ("docs", True)
    try:
        crew_autopilot_docs.record_docs_attempt(str(root), T)
        raised = False
    except RuntimeError:
        raised = True
    with open(record, encoding="utf-8") as handle:
        assert (raised, handle.read()) == (True, "{torn")


def test_next_docs_after_review_stops_without_writing(tmp_path, monkeypatch):
    root = _approved(tmp_path)
    _ledger(root, [_round(1, "CLEAN")], state="ACCEPTED", receipt=_receipt(1))
    _receipt_ok(monkeypatch, True)
    _refresh(monkeypatch, "fresh")
    _docs(monkeypatch, "missing", "TODO.md")
    before = _snapshot(root)

    got = _next(root)

    assert ((got["phase"], got["stop"], got["command"]), _snapshot(root) == before) == (
        ("docs-after-review", True, ""), True)
    assert "stales the receipt" in got["reason"] and "TODO.md" in got["reason"]


def test_next_done_when_documents_ok_after_review(tmp_path, monkeypatch):
    root = _approved(tmp_path)
    _ledger(root, [_round(1, "CLEAN")], state="ACCEPTED", receipt=_receipt(1))
    _receipt_ok(monkeypatch, True)
    _refresh(monkeypatch, "fresh")
    _docs(monkeypatch, "ok")

    assert _next(root)["phase"] == "done"


def test_docs_stops_are_listed():
    ids = [slug for slug, _text in crew_autopilot.FIXED_STOPS]
    assert {"docs-missing", "docs-unknown", "docs-after-review", "tracker-failed",
            "tracker-unavailable"} <= set(ids)


# --- integration: the real ticket_docs through next_phase (review round 1 FIX) ----
# No stub of `_docs_state` or `ticket_docs` here: a field `_docs_state` reads
# that `ticket_docs` renamed or dropped shows up as a wrong phase.

def _write(root, rel, text):
    path = os.path.join(str(root), *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def test_real_docs_check_drives_next_from_missing_changelog_to_review(tmp_path, monkeypatch):
    root = _approved(tmp_path)
    _write(root, ".claude-plugin/marketplace.json", json.dumps({"name": "m", "plugins": [
        {"name": "widget", "source": "./plugin/widget", "version": "0.2.0"}]}))
    _write(root, "plugin/widget/app.py", "x = 1\n")
    _write(root, "CHANGELOG.md", "# Changelog\n\n## [Unreleased]\n\n## [0.1.0]\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "a marketplace with one plugin")
    head = git(root, "rev-parse", "HEAD")
    # On a ticket branch: on the integration branch a bump cannot be told to be the
    # ticket's (review 1, F1) and reads `unknown`.
    git(root, "checkout", "-qb", "feature")
    scope_base.record(str(root), T)
    assert scope_base.resolve(str(root), T)[0] == head
    _ledger(root, [_round(1, "CLEAN")], state="ACCEPTED", receipt=_receipt(1))
    _receipt_ok(monkeypatch, False)
    _refresh(monkeypatch, "fresh")
    _write(root, "plugin/widget/app.py", "x = 2\n")
    # The change bumps its version: since 2026-12-01 ("Pre-landing mode") a line naming
    # the unchanged 0.2.0 no longer satisfies the strict check autopilot runs.
    _write(root, ".claude-plugin/marketplace.json", json.dumps({"name": "m", "plugins": [
        {"name": "widget", "source": "./plugin/widget", "version": "0.2.1"}]}))

    owed = _next(root)
    _write(root, "CHANGELOG.md", "# Changelog\n\n## [Unreleased]\n\n"
           "- `widget` 0.2.1: app counts to two\n\n## [0.1.0]\n")
    written = _next(root)

    assert (owed["phase"], owed["stop"], owed["command"]) == ("docs", False, f"/crew:docs {T}")
    assert "CHANGELOG.md (widget 0.2.1)" in owed["reason"]
    assert (written["phase"], written["stop"]) == ("review", False), written


# --- pre-landing mode: owner decision 2026-12-01 ("Pre-review call only") ---------
# The pre-review docs call passes pending_bump; the check after an accepted receipt,
# right before /crew:done, stays strict. Real ticket_docs, on a feature branch (the
# flag is ignored on main).

def _unbumped_widget(tmp_path, monkeypatch):
    root = _approved(tmp_path)
    _write(root, ".claude-plugin/marketplace.json", json.dumps({"name": "m", "plugins": [
        {"name": "widget", "source": "./plugin/widget", "version": "0.2.0"}]}))
    _write(root, "plugin/widget/app.py", "x = 1\n")
    _write(root, "CHANGELOG.md", "# Changelog\n\n## [Unreleased]\n\n## [0.1.0]\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "a marketplace with one plugin")
    head = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-qb", "feature")
    scope_base.record(str(root), T)
    # The range starts where widget is 0.2.0, so the change below is "unchanged", not new.
    assert scope_base.resolve(str(root), T)[0] == head
    _ledger(root, [_round(1, "CLEAN")], state="ACCEPTED", receipt=_receipt(1))
    _refresh(monkeypatch, "fresh")
    _write(root, "plugin/widget/app.py", "x = 2\n")
    return root



def test_unbumped_plugin_change_passes_the_pre_review_docs_step(tmp_path, monkeypatch):
    root = _unbumped_widget(tmp_path, monkeypatch)
    _receipt_ok(monkeypatch, False)

    got = _next(root)

    assert (got["phase"], got["stop"]) == ("review", False), got


def test_a_forgotten_bump_still_stops_before_done(tmp_path, monkeypatch):
    root = _unbumped_widget(tmp_path, monkeypatch)
    _receipt_ok(monkeypatch, True)

    got = _next(root)

    assert (got["phase"], got["stop"]) == ("docs-after-review", True), got
    # 0.2.0 is the unchanged version: the strict row names it and is MISSING.
    assert "MISSING: CHANGELOG.md (widget 0.2.0)" in got["reason"], got


def test_docs_state_passes_the_mode_through(monkeypatch):
    seen = []
    monkeypatch.setattr(crew_docs_check, "ticket_docs", lambda root, ticket, **kw: (
        seen.append(kw), {"status": "ok", "reason": "", "documents": []})[1])

    crew_autopilot_docs.before_review("r", T, lambda *a, **k: a)
    crew_autopilot_docs.after_review("r", T, lambda *a, **k: a)

    assert seen == [{"pending_bump": True}, {"pending_bump": False}]
