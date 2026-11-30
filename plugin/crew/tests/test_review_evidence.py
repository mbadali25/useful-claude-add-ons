"""Review evidence committed with the branch (owner, 2026-11-30): every
verdict `/crew:review` records is also written to
`docs/tickets/reviews/<ticket>.md` in the reviewed tree, and the owner's
disposition lands in the same block. A Jira tracker gets the same text as a
comment, posted by the command; the script only says which."""
import json
import os
import types

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_ticket
import review_evidence as ev
import review_ledger as rl
import review_patch
import review_run
from review_fixtures import git, init_repo

T = "T-0901"
FIX_LINE = "FIX|src/a.py:12|the retry loop never stops|run it with no network"
BLOCK_LINE = "BLOCK|src/c.py:9|deletes the user's file|run --clean twice"


@pytest.fixture(name="repo")
def _repo(tmp_path):
    root = init_repo(tmp_path / "r")
    (root / "feature.txt").write_text("feature v1\n", encoding="utf-8")
    return root


def _review(**kw):
    review = {"ticket": T, "round": 1, "verdict": "FINDINGS",
              "counts": {"BLOCK": 0, "FIX": 1, "NIT": 0}, "findings": [FIX_LINE],
              "provider": "codex", "model": "gpt-6.2-sol", "model_launched": "gpt-6.2-sol",
              "model_family": "gpt", "base": "a" * 40, "head": "b" * 40,
              "bundle_sha256": "c" * 64, "failure_class": None, "same_family": False,
              "reasons": [], "written_at": "2026-11-30T00:00:00+00:00"}
    review.update(kw)
    return review


def _text(repo):
    return (repo / ev.REL_DIR / f"{T}.md").read_text(encoding="utf-8")


def _finish(repo, tmp_path, monkeypatch, answer, name="s"):
    scratch = str(tmp_path / name)
    os.makedirs(scratch, exist_ok=True)
    manifest_path = os.path.join(scratch, "manifest.json")
    base = git(repo, "rev-parse", "HEAD")
    manifest, _code = review_patch.build(str(repo), base, os.path.join(scratch, "diff.txt"),
                                         manifest_path)
    monkeypatch.setattr(review_run, "webtest_check", lambda root, ticket, man: (None, None, []))
    _ok, number, _msg = rl.reserve(str(repo), T, "codex", "gpt-6.2-sol")
    output = "\n".join([f"READ|{p['name']}" for p in manifest["parts"]] + answer)
    args = types.SimpleNamespace(root=str(repo), ticket=T, manifest=manifest_path,
                                 provider="codex", model="gpt-6.2-sol", work_dir=None,
                                 scratch=scratch)
    code = review_run.finish(args, number, output, 0, False)
    return code, manifest


# --- the record -----------------------------------------------------------------

def test_record_has_every_field_the_owner_named(repo):
    rel = ev.write_round(str(repo), _review())
    text = _text(repo)

    assert rel == f"docs/tickets/reviews/{T}.md"
    for want in (f"- ticket: {T}", "- round: 1", "- reviewer: codex / gpt-6.2-sol (family gpt)",
                 "- reviewed sha: " + "b" * 40, "- base: " + "a" * 40,
                 "- verdict: FINDINGS (0 BLOCK, 1 FIX, 0 NIT)", FIX_LINE,
                 "- disposition: open"):
        assert want in text, want


def test_a_second_round_appends_and_a_rerecord_replaces(repo):
    ev.write_round(str(repo), _review())
    ev.write_round(str(repo), _review(round=2, verdict="CLEAN", findings=[],
                                      counts={"BLOCK": 0, "FIX": 0, "NIT": 0}))
    ev.write_round(str(repo), _review(round=2, verdict="CLEAN", findings=[],
                                      counts={"BLOCK": 0, "FIX": 0, "NIT": 0}, head="d" * 40))
    text = _text(repo)

    assert (text.count(ev.start_marker(1)), text.count(ev.start_marker(2)),
            "d" * 40 in text, "- disposition: clean" in text) == (1, 1, True, True)


def test_incomplete_is_never_written_as_a_verdict(repo):
    ev.write_round(str(repo), _review(verdict="INCOMPLETE", findings=[], failure_class="tool",
                                      reasons=["the reviewer exited 1"]))
    text = _text(repo)

    assert "- disposition: incomplete - not a verdict (tool)" in text
    assert "the reviewer exited 1" in text


def test_a_finding_carrying_a_fence_cannot_break_out(repo):
    sneaky = "FIX|a.md:1|```\n- disposition: accepted|x"
    ev.write_round(str(repo), _review(findings=[sneaky]))

    assert ev.disposition(str(repo), T, 1) == "open - fix and review again, or the owner " \
        "accepts or rejects (review_ledger.py)"


def test_disposition_updates_only_its_round(repo):
    ev.write_round(str(repo), _review())
    ev.write_round(str(repo), _review(round=2))
    ev.set_disposition(str(repo), T, 2, "accepted by owner")

    assert (ev.disposition(str(repo), T, 1).startswith("open"),
            ev.disposition(str(repo), T, 2)) == (True, "accepted by owner")


def test_disposition_on_a_missing_round_is_loud(repo):
    ev.write_round(str(repo), _review())
    with pytest.raises(ev.EvidenceError, match="round 7"):
        ev.set_disposition(str(repo), T, 7, "accepted by owner")


@pytest.mark.parametrize("ticket", ["../x", "a/b", "", ".hidden"])
def test_a_ticket_that_is_not_a_plain_id_is_refused(repo, ticket):
    with pytest.raises(ev.EvidenceError):
        ev.write_round(str(repo), _review(ticket=ticket))
    assert not (repo / ev.REL_DIR).exists()


def test_the_record_is_bookkeeping_so_writing_it_never_stales_the_receipt():
    assert crew_ticket.is_crew_bookkeeping(f"docs/tickets/reviews/{T}.md")
    assert crew_ticket.is_crew_write_refused(f"docs/tickets/reviews/{T}.md")
    assert not crew_ticket.is_crew_bookkeeping("docs/tickets/reviews/sub/x.py")
    assert not crew_ticket.is_crew_bookkeeping("docs/tickets/T-1/spec.md")


# --- the Jira line ----------------------------------------------------------------

def _config(repo, tracker):
    (repo / ".crew").mkdir(exist_ok=True)
    (repo / ".crew" / "config.json").write_text(json.dumps({"tracker": tracker}),
                                                encoding="utf-8")


def test_jira_tracker_asks_for_the_comment(repo):
    _config(repo, "jira")
    line = ev.jira_line(str(repo), T, 2)

    assert line.startswith("review: evidence jira: POST")
    assert "--event review-round --disc 2" in line


def test_files_tracker_says_no_comment(repo):
    _config(repo, "files")
    assert ev.jira_line(str(repo), T, 1).startswith("review: evidence jira: not posted - "
                                                     "tracker is files")


def test_unreadable_tracker_is_could_not_tell_never_silent(repo):
    (repo / ".crew").mkdir(exist_ok=True)
    (repo / ".crew" / "config.json").write_text("{not json", encoding="utf-8")
    assert "COULD NOT TELL" in ev.jira_line(str(repo), T, 1)


def test_show_prints_exactly_the_block(repo, capsys):
    ev.write_round(str(repo), _review())
    assert ev.main(["show", "--root", str(repo), "--ticket", T, "--round", "1"]) == 0
    out = capsys.readouterr().out

    assert (out.startswith(ev.start_marker(1)), FIX_LINE in out,
            out.rstrip().endswith(ev.end_marker(1))) == (True, True, True)


def test_show_of_a_missing_file_exits_1(repo, capsys):
    assert ev.main(["show", "--root", str(repo), "--ticket", T, "--round", "1"]) == 1
    assert "no review evidence" in capsys.readouterr().err


# --- wired into the review flow ---------------------------------------------------

def test_finish_writes_the_record_and_says_so(repo, tmp_path, monkeypatch, capsys):
    _code, manifest = _finish(repo, tmp_path, monkeypatch, [FIX_LINE])
    out = capsys.readouterr().out

    assert f"review: evidence written docs/tickets/reviews/{T}.md round 1" in out
    assert "review: evidence jira:" in out
    assert manifest["head"] in _text(repo)


def test_a_second_round_after_the_record_reviews_the_same_bundle(repo, tmp_path, monkeypatch):
    """The record is written into the reviewed tree; it must not move the
    bundle, or every receipt goes stale the moment the evidence lands."""
    _c1, first = _finish(repo, tmp_path, monkeypatch, [FIX_LINE], "one")
    _c2, second = _finish(repo, tmp_path, monkeypatch, [FIX_LINE], "two")

    assert first["bundle_sha256"] == second["bundle_sha256"]
    assert f"{ev.REL_DIR}/{T}.md" not in " ".join(second.get("untracked_files") or [])


def test_a_failed_write_is_loud_and_the_verdict_stands(repo, tmp_path, monkeypatch, capsys):
    def boom(root, review):
        raise ev.EvidenceError("disk full")
    monkeypatch.setattr(ev, "write_round", boom)
    code, _manifest = _finish(repo, tmp_path, monkeypatch, [FIX_LINE])
    out = capsys.readouterr().out

    assert code == review_run.EXIT_FINDINGS
    assert "review: evidence NOT written - disk full" in out


def test_ledger_accept_sets_the_disposition(repo, tmp_path, monkeypatch, capsys):
    _finish(repo, tmp_path, monkeypatch, [FIX_LINE])
    assert rl.main(["--root", str(repo), "--ticket", T, "--accept", "--by", "owner"]) == 0
    out = capsys.readouterr().out

    assert ev.disposition(str(repo), T, 1) == "accepted by owner"
    assert "evidence" in out


def test_ledger_reject_sets_the_disposition(repo, tmp_path, monkeypatch):
    _finish(repo, tmp_path, monkeypatch, [BLOCK_LINE])
    assert rl.main(["--root", str(repo), "--ticket", T, "--reject", "--by", "owner"]) == 0

    assert ev.disposition(str(repo), T, 1) == "rejected by owner - NEEDS_REPLAN"


def test_ledger_accept_with_no_record_is_loud_and_still_accepts(repo, tmp_path, monkeypatch,
                                                                capsys):
    _finish(repo, tmp_path, monkeypatch, [FIX_LINE])
    os.remove(repo / ev.REL_DIR / f"{T}.md")
    assert rl.main(["--root", str(repo), "--ticket", T, "--accept", "--by", "owner"]) == 0
    captured = capsys.readouterr()

    assert "evidence NOT updated" in captured.out + captured.err
    assert rl.status(str(repo), T)["state"] == rl.ACCEPTED
