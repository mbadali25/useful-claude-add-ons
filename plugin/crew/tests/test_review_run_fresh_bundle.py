"""TSS-4123: a review round reads the tree as it is, never a bundle left in a
reused `--scratch` folder. review_run.py refuses a stale bundle before any
round is reserved, records the live HEAD and bundle on the ledger row, marks
a round INCOMPLETE (tree) when the tree moved while it ran, and `--prepare`
never rebuilds a used folder in place. Every case runs against a throwaway
repo under tmp_path with a fake codex."""
import json
import os
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import review_fixtures
import review_ledger as rl
from review_fixtures import env_with_path, fake_reviewer_bin, git, init_repo

_SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access
_RUN = os.path.join(_SCRIPTS, "review_run.py")


@pytest.fixture(name="setup")
def _setup(tmp_path):
    repo = init_repo(tmp_path / "r")
    (repo / "change.txt").write_text("change\n", encoding="utf-8")
    scratch = tmp_path / "scratch"
    review_fixtures.bundle(repo, scratch)
    fakes = fake_reviewer_bin(tmp_path / "bin")
    return repo, scratch, fakes, tmp_path / "work"


def _run(setup, provider, *extra):
    repo, scratch, fakes, work = setup
    argv = [sys.executable, _RUN, "--root", str(repo), "--ticket", "T1", "--scratch",
            str(scratch), "--provider", provider, "--work-dir", str(work),
            "--authors", "claude" if provider != "claude" else "gpt"] + list(extra)
    return subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          check=False, env=env_with_path(fakes, FAKE_REVIEWER_MODE="clean"),
                          timeout=120)


def _manifest(scratch):
    return json.loads((scratch / "manifest.json").read_text(encoding="utf-8"))


def _commit_more(repo):
    (repo / "later.txt").write_text("a later commit\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "later")


def test_a_bundle_cut_before_a_new_commit_is_refused_with_no_round_spent(setup):
    _commit_more(setup[0])

    result = _run(setup, "codex")

    assert (result.returncode, "stale bundle: HEAD is" in result.stderr,
            rl.status(str(setup[0]), "T1")["rounds_used"]) == (2, True, 0), result.stderr


def test_a_bundle_cut_before_an_uncommitted_edit_is_refused_with_no_round_spent(setup):
    (setup[0] / "change.txt").write_text("edited after the bundle\n", encoding="utf-8")

    result = _run(setup, "codex")

    assert (result.returncode, "stale bundle: the tree now builds bundle" in result.stderr,
            rl.status(str(setup[0]), "T1")["rounds_used"]) == (2, True, 0), result.stderr


def test_a_claude_reservation_on_a_stale_bundle_is_refused(setup):
    _commit_more(setup[0])

    result = _run(setup, "claude", "--reserve-only")

    assert (result.returncode, "stale bundle" in result.stderr,
            rl.status(str(setup[0]), "T1")["rounds_used"]) == (2, True, 0), result.stderr


def test_an_unreadable_manifest_spends_no_round(setup):
    """The pre-review gate reads the manifest first and answers 9; the
    freshness check behind it would answer 2. Either way nothing is spent."""
    (setup[1] / "manifest.json").write_text("{not json", encoding="utf-8")

    result = _run(setup, "codex")

    assert (result.returncode in (2, 9),
            rl.status(str(setup[0]), "T1")["rounds_used"]) == (True, 0), result.stderr


def test_the_freshness_check_reads_the_manifest_itself(setup, monkeypatch):
    import review_run  # pylint: disable=import-outside-toplevel
    scratch = setup[1]
    (scratch / "manifest.json").write_text("{not json", encoding="utf-8")
    args = type("A", (), {"manifest": str(scratch / "manifest.json"),
                          "scratch": str(scratch), "root": str(setup[0])})()

    reason, live = review_run.bundle_staleness(args)

    assert ("could not be read" in (reason or ""), live) == (
        True, {"head": None, "bundle_sha256": None})


def test_a_fresh_bundle_runs_and_the_row_records_the_live_tree(setup):
    repo, scratch = setup[0], setup[1]
    manifest = _manifest(scratch)

    result = _run(setup, "codex")

    ledger = rl.status(str(repo), "T1")
    row = ledger["rounds"][0]
    assert (result.returncode, row["status"], row["verdict"]) == (0, "completed", "CLEAN"), (
        result.stdout + result.stderr)
    assert (row["reserved_head"], row["reserved_bundle"]) == (
        manifest["head"], manifest["bundle_sha256"])
    assert (row["head"], row["bundle_sha256"], ledger["stale_reads"]) == (
        manifest["head"], manifest["bundle_sha256"], [])


def test_a_commit_during_a_claude_round_makes_it_incomplete_tree(setup):
    repo, scratch = setup[0], setup[1]
    reserved = _run(setup, "claude", "--reserve-only")
    assert reserved.returncode == 0, reserved.stderr
    (scratch / "out.txt").write_text(
        "".join(f"READ|{p['path']}\n" for p in _manifest(scratch)["parts"]) + "CLEAN\n",
        encoding="utf-8")
    _commit_more(repo)

    done = _run(setup, "claude", "--round", "1", "--output", str(scratch / "out.txt"),
                "--exit-code", "0")

    row = rl.status(str(repo), "T1")["rounds"][0]
    assert (done.returncode, row["verdict"], row["failure_class"], row["refunded"]) == (
        3, "INCOMPLETE", "tree", False), done.stdout + done.stderr
    assert "not the reviewed bundle after the round" in done.stdout


def test_prepare_refuses_a_scratch_that_already_holds_a_bundle(setup):
    repo, scratch = setup[0], setup[1]
    before = (scratch / "manifest.json").read_bytes()

    result = subprocess.run([sys.executable, _RUN, "--root", str(repo), "--ticket", "T1",
                             "--prepare", "--scratch", str(scratch)],
                            capture_output=True, text=True, stdin=subprocess.DEVNULL,
                            check=False, timeout=120)

    assert (result.returncode, "already holds manifest.json" in result.stderr,
            (scratch / "manifest.json").read_bytes() == before) == (2, True, True), result.stderr


def _completed(**over):
    row = {"round": 1, "status": "completed", "verdict": "FINDINGS", "head": "a" * 40,
           "bundle_sha256": "b" * 64, "reserved_head": "a" * 40, "reserved_bundle": "b" * 64}
    row.update(over)
    return row


@pytest.mark.parametrize("row,stale", [
    (_completed(), False),
    (_completed(reserved_head="c" * 40), True),
    (_completed(reserved_bundle="d" * 64), True),
    ({k: v for k, v in _completed(reserved_head="c" * 40).items()
      if k not in ("reserved_head", "reserved_bundle")}, False),
    (_completed(status="reserved", reserved_head="c" * 40), False),
])
def test_stale_read_compares_the_read_bundle_with_the_reserved_tree(row, stale):
    assert (rl.stale_read(row) is not None) is stale


def test_status_and_auto_accept_name_a_stale_read():
    data = {"ticket": "T1", "budget": 1, "state": "REVIEWED", "receipt": None,
            "rounds": [_completed(reserved_head="c" * 40)]}

    summary = rl.summary(data, "ok", "T1", "ledger.json")

    assert [r["round"] for r in summary["stale_reads"]] == [1]
    assert "stale" in (rl.auto_accept_refusal(data, "T1") or "")


def _section(header, body):
    return f"diff --git {header}\n{body}".encode("utf-8")


_OWN = ".crew/incident-skips.log"


@pytest.mark.parametrize("old,new,excused", [
    # Only crew's own skip log moved: excused.
    ([(f"a/{_OWN} b/{_OWN}", "+1\n"), ("a/x.py b/x.py", "+x\n")],
     [(f"a/{_OWN} b/{_OWN}", "+2\n"), ("a/x.py b/x.py", "+x\n")], True),
    # A quoted (non-ASCII) path moved alongside: never excused (Codex r1 P1).
    ([(f"a/{_OWN} b/{_OWN}", "+1\n"), ('"a/caf\\303\\251.py" "b/caf\\303\\251.py"', "+v1\n")],
     [(f"a/{_OWN} b/{_OWN}", "+2\n"), ('"a/caf\\303\\251.py" "b/caf\\303\\251.py"', "+v2\n")],
     False),
    # A rename out of an own-write path into reviewed code: never excused.
    ([], [(f"a/{_OWN} b/src/evil.py", "rename\n")], False),
])
def test_only_an_exact_own_write_section_is_excused(old, new, excused):
    import review_run  # pylint: disable=import-outside-toplevel
    old_map = review_run._sections(b"".join(_section(h, b) for h, b in old))  # pylint: disable=protected-access
    new_map = review_run._sections(b"".join(_section(h, b) for h, b in new))  # pylint: disable=protected-access
    moved = {k for k in set(old_map) | set(new_map) if old_map.get(k) != new_map.get(k)}

    assert (bool(moved) and moved <= review_run._OWN_HEADERS) is excused  # pylint: disable=protected-access


def test_a_claude_completion_naming_another_bundle_is_incomplete(setup, tmp_path):
    """Codex r1 P1: the finishing call names a scratch folder prepared for a
    newer tree; the round still records the bundle it was reserved on."""
    repo, scratch = setup[0], setup[1]
    reserved = _run(setup, "claude", "--reserve-only")
    assert reserved.returncode == 0, reserved.stderr
    (repo / "change.txt").write_text("edited after the reservation\n", encoding="utf-8")
    other = tmp_path / "scratch2"
    review_fixtures.bundle(repo, other)
    (other / "out.txt").write_text(
        "".join(f"READ|{p['path']}\n" for p in _manifest(other)["parts"]) + "CLEAN\n",
        encoding="utf-8")

    done = _run((repo, other, setup[2], setup[3]), "claude", "--round", "1", "--output",
                str(other / "out.txt"), "--exit-code", "0")

    row = rl.status(str(repo), "T1")["rounds"][0]
    assert (row["verdict"], row["failure_class"]) == ("INCOMPLETE", "tree"), (
        done.stdout + done.stderr)
    assert "was reserved on bundle_sha256" in done.stdout


def test_prepare_refuses_a_scratch_inside_the_checkout_that_is_not_ignored(setup):
    repo = setup[0]
    inside = repo / "review-scratch"

    result = subprocess.run([sys.executable, _RUN, "--root", str(repo), "--ticket", "T1",
                             "--prepare", "--scratch", str(inside)],
                            capture_output=True, text=True, stdin=subprocess.DEVNULL,
                            check=False, timeout=120)

    assert (result.returncode, "inside the checkout and not ignored" in result.stderr,
            inside.exists()) == (2, True, False), result.stderr


def test_an_ignore_rule_for_one_scratch_file_does_not_admit_the_folder(setup):
    """Codex r2 P2: only a rule covering the whole folder keeps every file
    --prepare writes there out of the bundle; the refusal's next: line says
    to prepare without --scratch (Codex r2 P3)."""
    repo = setup[0]
    (repo / ".gitignore").write_text("review-scratch/manifest.json\n", encoding="utf-8")
    inside = repo / "review-scratch"

    result = subprocess.run([sys.executable, _RUN, "--root", str(repo), "--ticket", "T1",
                             "--prepare", "--scratch", str(inside)],
                            capture_output=True, text=True, stdin=subprocess.DEVNULL,
                            check=False, timeout=120)

    assert (result.returncode, "not ignored" in result.stderr,
            "again without --scratch" in result.stdout) == (2, True, True), (
                result.stdout + result.stderr)


def test_a_head_that_moves_during_the_rebuild_is_stale(setup, monkeypatch):
    import crew_common  # pylint: disable=import-outside-toplevel
    import review_run  # pylint: disable=import-outside-toplevel
    scratch = setup[1]
    args = type("A", (), {"manifest": str(scratch / "manifest.json"),
                          "scratch": str(scratch), "root": str(setup[0])})()
    monkeypatch.setattr(crew_common, "git_out", lambda *a, **k: "f" * 40)

    reason, _ = review_run.bundle_staleness(args)

    assert "while the bundle was rebuilt" in (reason or ""), reason


def _finish_args(setup, provider):
    scratch = setup[1]
    return type("A", (), {"manifest": str(scratch / "manifest.json"), "scratch": str(scratch),
                          "root": str(setup[0]), "provider": provider})()


@pytest.mark.parametrize("head_after", ["f" * 40, None])
def test_a_kimi_round_never_drops_a_head_that_moved_during_the_check(setup, monkeypatch,
                                                                    head_after):
    """Codex r3 P2: for Kimi only the working-tree comparison is left to its
    fingerprint watch; a HEAD that moved during the after-round rebuild, or
    could not be read, still makes the round INCOMPLETE (tree)."""
    import crew_common  # pylint: disable=import-outside-toplevel
    import review_run  # pylint: disable=import-outside-toplevel
    manifest = _manifest(setup[1])
    monkeypatch.setattr(crew_common, "git_out", lambda *a, **k: head_after)

    reason = review_run._after_round(_finish_args(setup, "kimi"), manifest)  # pylint: disable=protected-access

    assert "while the bundle was rebuilt" in (reason or ""), reason


def test_a_tree_edit_during_the_round_is_stale_for_kimi_too(setup):
    """Codex r4 P2: Kimi's fingerprint watch sets graph.out aside, but a
    path the bundle carries is reviewed code; the bundle comparison is kept
    for every provider."""
    import review_run  # pylint: disable=import-outside-toplevel
    manifest = _manifest(setup[1])
    (setup[0] / "change.txt").write_text("edited during the round\n", encoding="utf-8")

    found = [review_run._after_round(_finish_args(setup, p), manifest)  # pylint: disable=protected-access
             for p in ("kimi", "codex")]

    assert all("the tree now builds bundle" in (r or "") for r in found), found


def test_a_kimi_round_after_a_commit_is_stale(setup):
    import review_run  # pylint: disable=import-outside-toplevel
    manifest = _manifest(setup[1])
    _commit_more(setup[0])

    reason = review_run._after_round(_finish_args(setup, "kimi"), manifest)  # pylint: disable=protected-access

    assert "HEAD is" in (reason or ""), reason


@pytest.mark.parametrize("rule,admitted", [
    ("review-scratch/.*\n", False),
    ("review-scratch/*.json\n", False),
    ("review-scratch/\n", True),
    ("/review-scratch\n", True),
])
def test_git_is_asked_whether_the_scratch_folder_itself_is_ignored(setup, rule, admitted):
    """Codex r3 P2: a rule matching only some names in the folder (here a
    dot-name rule, which a synthetic probe would have satisfied) never admits
    it; a rule ignoring the folder itself does."""
    import review_run  # pylint: disable=import-outside-toplevel
    repo = setup[0]
    (repo / ".gitignore").write_text(rule, encoding="utf-8")

    why = review_run._scratch_in_bundle(str(repo), str(repo / "review-scratch"))  # pylint: disable=protected-access

    assert (why is None) is admitted, why


def test_an_ignored_scratch_folder_holding_a_tracked_file_is_refused(setup):
    """Codex r4 P2: check-ignore --no-index answers for tracked files too, so
    an ignored folder with a tracked prompt.txt would be overwritten."""
    import review_run  # pylint: disable=import-outside-toplevel
    repo = setup[0]
    (repo / "review-scratch").mkdir()
    (repo / "review-scratch" / "prompt.txt").write_text("tracked\n", encoding="utf-8")
    git(repo, "add", "review-scratch/prompt.txt")
    git(repo, "commit", "-qm", "tracked scratch file")
    (repo / ".gitignore").write_text("review-scratch/\n", encoding="utf-8")

    why = review_run._scratch_in_bundle(str(repo), str(repo / "review-scratch"))  # pylint: disable=protected-access

    assert "holds tracked files" in (why or ""), why


def test_the_reservation_asks_freshness_again_under_the_lock(setup):
    """Codex r4 P2: a tree that moves after the unlocked check (while the run
    waits for the ledger lock) is refused inside reserve, nothing written."""
    import review_run  # pylint: disable=import-outside-toplevel
    repo, scratch = setup[0], setup[1]
    args = type("A", (), {"manifest": str(scratch / "manifest.json"), "scratch": str(scratch),
                          "root": str(repo), "live": None})()
    assert review_run.bundle_staleness(args)[0] is None
    (repo / "change.txt").write_text("edited while waiting for the lock\n", encoding="utf-8")

    ok, number, message = rl.reserve(str(repo), "T1", "codex",
                                     fresh=review_run._locked_freshness(args))  # pylint: disable=protected-access

    assert (ok, number, message.startswith(rl.STALE_BUNDLE),
            rl.status(str(repo), "T1")["rounds_used"]) == (False, None, True, 0), message


def test_a_locked_freshness_pass_records_what_it_found(setup):
    import review_run  # pylint: disable=import-outside-toplevel
    repo, scratch = setup[0], setup[1]
    manifest = _manifest(scratch)
    args = type("A", (), {"manifest": str(scratch / "manifest.json"), "scratch": str(scratch),
                          "root": str(repo), "live": None})()

    ok, number, _ = rl.reserve(str(repo), "T1", "codex", reserved_head="x", reserved_bundle="y",
                               fresh=review_run._locked_freshness(args))  # pylint: disable=protected-access

    row = rl.status(str(repo), "T1")["rounds"][0]
    assert (ok, number, row["reserved_head"], row["reserved_bundle"]) == (
        True, 1, manifest["head"], manifest["bundle_sha256"])
