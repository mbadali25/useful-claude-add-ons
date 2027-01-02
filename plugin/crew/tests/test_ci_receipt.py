"""ci_receipt.py: the CI verify-gate receipt is accepted only when it provably
matches HEAD, and every other state -- missing, mismatched, failed, pending,
unreadable -- is refused. "Could not tell" (UNKNOWN) is its own state.

`build` runs the REAL verify-gate.sh --all on fixture repos. `check` gets a
fake `fetch` (API path -> bytes) so nothing here touches the network; the CLI
cases put a fake `gh` first on PATH for the same reason.
"""
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import zipfile

import pytest
import yaml

import context  # noqa: F401  pylint: disable=unused-import
import ci_receipt as cr
import crew_fixtures
import tool_fixtures
from review_fixtures import git, init_repo

_SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access
_SH = os.path.join(_SCRIPTS, "verify-gate.sh")
_CLI = os.path.join(_SCRIPTS, "ci_receipt.py")
_REPO_ROOT = os.path.dirname(os.path.dirname(context._ROOT))  # pylint: disable=protected-access
_WORKFLOW = os.path.join(_REPO_ROOT, ".github", "workflows", "verify-gate.yml")
_BASH = crew_fixtures.resolve_bash()
needs_bash = pytest.mark.skipif(_BASH is None, reason="runs the real verify-gate.sh")
SLUG = "owner/repo"
RUN_ID = 4242


def _map(run="echo RAN-ok"):
    return {"version": 1,
            "rules": [{"paths": ["**"], "seconds": 1, "run": [run], "why": "fixture"}],
            "default": [], "unmapped": "ignore"}


def _repo(tmp_path, run="echo RAN-ok", config=None):
    root = init_repo(tmp_path / "r")
    (root / ".crew").mkdir()
    (root / ".crew" / "verify.json").write_text(json.dumps(_map(run)), encoding="utf-8")
    (root / ".gitignore").write_text(".crew/.verify*\n.crew/config.json\n", encoding="utf-8")
    if config is not None:
        (root / ".crew" / "config.json").write_text(config, encoding="utf-8")
    for path in cr.GATE_IMPL:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(f"fixture copy of {path}\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "map")
    git(root, "remote", "add", "origin", f"https://github.com/{SLUG}.git")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return root


def _gate_all(root):
    return crew_fixtures.run_gate(
        [_BASH, _SH, "--all"], input="", cwd=str(root),
        env=dict(os.environ, CLAUDE_PROJECT_DIR=str(root)),
        capture_output=True, text=True, check=False,
        timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)


def _env(head):
    return {"GITHUB_RUN_ID": str(RUN_ID), "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_REPOSITORY": SLUG, "GITHUB_SHA": head, "GITHUB_EVENT_NAME": "push"}


# --- parse_log ----------------------------------------------------------------------

def test_parse_log_reads_pass_fail_and_skip_and_ignores_the_total_line():
    log = "\n".join([
        "verify-gate: 3s  echo a",
        "VERIFY FAILED: false",
        "some output",
        "verify-gate: 1s  false",
        "verify-gate: SKIP (rc 77, environment absent): sh -c 'exit 77'",
        "verify-gate: 0s  sh -c 'exit 77'",
        "verify-gate: 4s total across 3 command(s)",
    ])
    assert cr.parse_log(log) == [
        {"cmd": "echo a", "seconds": 3, "state": "PASS"},
        {"cmd": "false", "seconds": 1, "state": "FAIL"},
        {"cmd": "sh -c 'exit 77'", "seconds": 0, "state": "SKIP"},
    ]


# L-0673: lines captured from real runs of verify-gate.sh at the T-0082 merge.
# A rule that exited 130, and the trap's lines for a gate sent TERM mid-rule.
_TELL_130 = ("verify-gate: COULD NOT TELL (exit status 130: ended by signal 2, or the rule's "
             "own status): sh -c 'exit 130'")
_TELL_TERM = ("verify-gate: COULD NOT TELL (the gate received TERM while this command was "
              "running): sleep 20")


def test_parse_log_reads_could_not_tell_as_unknown():
    odd = "printf '%s): x' a"  # a command holding "): " is still matched whole
    log = "\n".join([
        "VERIFY FAILED: sh -c 'exit 130'", _TELL_130, "",
        "verify-gate: 0s  sh -c 'exit 130'",
        f"VERIFY FAILED: {odd}", f"verify-gate: COULD NOT TELL (a (nested): reason): {odd}",
        f"verify-gate: 2s  {odd}",
        "verify-gate: 2s total across 2 rule command(s)",
        "verify-gate: 2 rule command(s) COULD NOT BE JUDGED - counted as FAILED",
    ])
    assert cr.parse_log(log) == [
        {"cmd": "sh -c 'exit 130'", "seconds": 0, "state": "UNKNOWN"},
        {"cmd": odd, "seconds": 2, "state": "UNKNOWN"},
    ]
    assert cr.log_complete(log) is True


def test_parse_log_marks_a_log_without_the_total_line_incomplete(tmp_path):
    log = "\n".join([
        "verify-gate: 0s  echo first",
        "VERIFY FAILED: false", "verify-gate: 1s  false",
        "VERIFY FAILED: sleep 20", _TELL_TERM,
    ])
    assert cr.parse_log(log) == [
        {"cmd": "echo first", "seconds": 0, "state": "PASS"},
        {"cmd": "false", "seconds": 1, "state": "FAIL"},
        {"cmd": "sleep 20", "seconds": None, "state": "UNKNOWN"},
    ]
    assert cr.log_complete(log) is False
    root = _repo(tmp_path)
    env = _env(git(root, "rev-parse", "HEAD"))

    killed = cr.build(str(root), "143", log, env=env, since=0)
    whole = cr.build(str(root), "1", log + "\nverify-gate: 1s total across 3 rule command(s)",
                     env=env, since=0)
    quiet = cr.build(str(root), "0", log, env=env, since=0)

    assert (killed["log_complete"], whole["log_complete"], quiet["log_complete"]) == (
        False, True, False)
    assert killed["pass"] is False
    assert "partial" in cr._summary(killed)  # pylint: disable=protected-access
    assert "| UNKNOWN | - | `sleep 20` |" in cr._summary(killed)  # pylint: disable=protected-access
    assert "partial" not in cr._summary(whole)  # pylint: disable=protected-access
    assert "partial" not in cr._summary(quiet)  # pylint: disable=protected-access


def test_a_total_line_in_a_failing_rules_output_does_not_complete_the_log():
    """Captured from the real gate (review FIX 1): a failing rule prints a
    nested gate's total line, which the gate echoes in its last 25 lines of
    output; then the gate is sent TERM mid-rule and `echo third` never runs.
    Only a total line after the last per-rule line completes the log."""
    nested = "sh -c 'echo \"verify-gate: 1s total across 1 rule command(s)\"; exit 1'"
    log = "\n".join([
        f"VERIFY FAILED: {nested}",
        "verify-gate: 1s total across 1 rule command(s)",
        f"verify-gate: 0s  {nested}",
        "VERIFY FAILED: sleep 20", _TELL_TERM, "",
    ])
    assert cr.log_complete(log) is False
    assert cr.log_complete(log + "\nverify-gate: 1s total across 3 rule command(s)") is True
    assert [c["state"] for c in cr.parse_log(log)] == ["FAIL", "UNKNOWN"]


@needs_bash
def test_build_after_a_real_gate_that_could_not_tell_lists_the_rule_unknown(tmp_path):
    root = _repo(tmp_path, run="sh -c 'exit 130'")
    result = _gate_all(root)
    assert result.returncode == 2, result.stderr

    receipt = cr.build(str(root), str(result.returncode), result.stderr,
                       env=_env(git(root, "rev-parse", "HEAD")), since=0)

    assert receipt["pass"] is False
    assert receipt["log_complete"] is True
    # `seconds` is whole wall seconds from `date +%s`, so it can read 1 on a
    # boundary: its type is pinned, not its value.
    assert [(c["cmd"], c["state"]) for c in receipt["commands"]] == [
        ("sh -c 'exit 130'", "UNKNOWN")]
    assert isinstance(receipt["commands"][0]["seconds"], int)


# --- build, against the real gate ----------------------------------------------------

@needs_bash
def test_build_after_a_real_clean_gate_passes_and_binds_head_tree_and_map(tmp_path):
    root = _repo(tmp_path)
    since = int(time.time())
    result = _gate_all(root)
    assert result.returncode == 0, result.stderr
    head = git(root, "rev-parse", "HEAD")

    receipt = cr.build(str(root), str(result.returncode), result.stderr, env=_env(head),
                       since=since)

    assert receipt["pass"] is True, receipt["reasons"]
    assert (receipt["head"], receipt["tree"], receipt["verify_json"]) == (
        head, git(root, "rev-parse", "HEAD^{tree}"),
        git(root, "rev-parse", "HEAD:.crew/verify.json"))


@needs_bash
@pytest.mark.parametrize("run,needle", [
    ("false", "exited"),
    ("sh -c 'exit 77'", "gate state on the runner is UNVERIFIED"),
], ids=["failing-rule", "skipped-rule"])
def test_build_after_a_real_failing_or_skipping_gate_does_not_pass(tmp_path, run, needle):
    root = _repo(tmp_path, run=run)
    since = int(time.time())
    result = _gate_all(root)
    head = git(root, "rev-parse", "HEAD")

    receipt = cr.build(str(root), str(result.returncode), result.stderr, env=_env(head),
                       since=since)

    assert receipt["pass"] is False
    assert any(needle in r for r in receipt["reasons"]), receipt["reasons"]


@needs_bash
def test_build_with_a_material_change_after_the_gate_does_not_pass(tmp_path):
    root = _repo(tmp_path)
    result = _gate_all(root)
    (root / "late.txt").write_text("written after the gate\n", encoding="utf-8")

    receipt = cr.build(str(root), "0", result.stderr, env=_env(git(root, "rev-parse", "HEAD")),
                       since=0)

    assert receipt["clean"] is False
    assert receipt["pass"] is False


@needs_bash
@pytest.mark.parametrize("since", [None, "future"], ids=["no-start-time", "marker-older"])
def test_build_on_evidence_not_written_by_this_run_does_not_pass(tmp_path, since):
    root = _repo(tmp_path)
    result = _gate_all(root)
    assert result.returncode == 0, result.stderr
    start = int(time.time()) + 100 if since == "future" else None

    receipt = cr.build(str(root), "0", result.stderr, env=_env(git(root, "rev-parse", "HEAD")),
                       since=start)

    assert receipt["pass"] is False
    assert any("marker" in r for r in receipt["reasons"]), receipt["reasons"]


def test_build_with_rc_zero_but_no_marker_does_not_pass(tmp_path):
    root = _repo(tmp_path)

    receipt = cr.build(str(root), "0", "verify-gate: 0s  echo RAN-ok",
                       env=_env(git(root, "rev-parse", "HEAD")), since=0)

    assert receipt["pass"] is False
    assert receipt["gate"]["state"] == cr.UNVERIFIED


@pytest.mark.parametrize("rc", ["none", "", "1", "137"])
def test_build_with_a_non_zero_or_missing_rc_does_not_pass(tmp_path, rc):
    root = _repo(tmp_path)

    receipt = cr.build(str(root), rc, "", env=_env(git(root, "rev-parse", "HEAD")), since=0)

    assert receipt["pass"] is False


# --- check: the fake API -------------------------------------------------------------

def _receipt(root, **over):
    head = git(root, "rev-parse", "HEAD")
    receipt = {
        "schema": cr.SCHEMA, "pass": True, "reasons": [], "head": head,
        "tree": git(root, "rev-parse", "HEAD^{tree}"),
        "verify_json": git(root, "rev-parse", "HEAD:.crew/verify.json"),
        "gate_impl": cr.gate_impl(str(root)),
        "gate": {"rc": 0, "state": cr.VERIFIED, "reason": "clean"},
        "outstanding": [], "clean": True, "commands": [],
        "run": {"id": str(RUN_ID), "attempt": "1", "repository": SLUG},
    }
    for key, value in over.items():
        node = receipt
        parts = key.split("__")
        for part in parts[:-1]:
            node = node[part]
        node[parts[-1]] = value
    return receipt


def _zip(payload, name=cr.RECEIPT_NAME):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, payload)
    return buf.getvalue()


def _run(head, **over):
    run = {"id": RUN_ID, "run_attempt": 1, "head_sha": head, "path": cr.WORKFLOW,
           "event": "push", "status": "completed", "conclusion": "success",
           "created_at": "2026-10-01T10:00:00Z",
           "repository": {"full_name": SLUG}, "head_repository": {"full_name": SLUG}}
    run.update(over)
    return run


def _artifact(head, **over):
    art = {"id": 7, "name": cr.artifact_name(1), "expired": False,
           "workflow_run": {"id": RUN_ID, "head_sha": head}}
    art.update(over)
    return art


def _api(root, runs=None, artifacts=None, blob=None, receipt=None):
    head = git(root, "rev-parse", "HEAD")
    runs = [_run(head)] if runs is None else runs
    artifacts = [_artifact(head)] if artifacts is None else artifacts
    if blob is None:
        blob = _zip(json.dumps(receipt if receipt is not None else _receipt(root)))
    return {
        f"repos/{SLUG}/actions/workflows/{cr.WORKFLOW_FILE}/runs?head_sha={head}&per_page=100":
            json.dumps({"workflow_runs": runs}).encode(),
        f"repos/{SLUG}/actions/runs/{RUN_ID}/artifacts?per_page=100":
            json.dumps({"artifacts": artifacts}).encode(),
        f"repos/{SLUG}/actions/artifacts/7/zip": blob,
    }


def _fetcher(api):
    def fetch(path):
        if path not in api:
            raise cr.Unreadable(f"fake gh: no response for {path}")
        return api[path]
    return fetch


def _check(root, api=None):
    return cr.check(str(root), fetch=_fetcher(api if api is not None else _api(root)))


def test_check_accepts_a_matching_receipt_from_a_successful_run_at_head(tmp_path):
    root = _repo(tmp_path)

    state, reason, head = _check(root)

    assert (state, head) == (cr.VERIFIED, git(root, "rev-parse", "HEAD")), reason


def test_check_runs_the_git_which_resolves(tmp_path, monkeypatch):
    # L-1508: every probe judges the git PATH resolves the way bash, pwsh and
    # shutil.which do (PATHEXT: git.cmd), not whatever a bare "git" reaches.
    # The failing git is NOT on PATH: a bare "git" runs the real one and the
    # matching receipt reads VERIFIED.
    root = _repo(tmp_path)
    api = _api(root)
    tool_fixtures.which_only(monkeypatch, tmp_path / "resolved", "git")

    state, reason, _ = _check(root, api)

    assert (state, "fatal: broken" in reason) == (cr.UNKNOWN, True), reason


def test_check_could_not_tell_when_git_does_not_resolve(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    api = _api(root)
    tool_fixtures.which_none(monkeypatch, "git")

    state, reason, _ = _check(root, api)

    assert (state, "git is not on PATH" in reason) == (cr.UNKNOWN, True), reason


def _older_pass_newer_fail(root):
    head = git(root, "rev-parse", "HEAD")
    return _api(root, runs=[_run(head), _run(head, id=RUN_ID + 1, conclusion="failure",
                                              created_at="2026-10-01T11:00:00Z")])


def _older_pass_newer_queued(root):
    head = git(root, "rev-parse", "HEAD")
    return _api(root, runs=[_run(head), _run(head, id=RUN_ID + 1, status="queued",
                                              conclusion=None,
                                              created_at="2026-10-01T11:00:00Z")])


def _foreign_head_repo(root):
    return _api(root, runs=[_run(git(root, "rev-parse", "HEAD"),
                                 head_repository={"full_name": "fork/repo"})])


def _other_workflow(root):
    return _api(root, runs=[_run(git(root, "rev-parse", "HEAD"),
                                 path=".github/workflows/other.yml")])


def _pull_request_event(root):
    return _api(root, runs=[_run(git(root, "rev-parse", "HEAD"), event="pull_request")])


BLOCKED = {
    "no-run": lambda root: _api(root, runs=[]),
    "in-progress": lambda root: _api(root, runs=[_run(git(root, "rev-parse", "HEAD"),
                                                     status="in_progress", conclusion=None)]),
    "failed": lambda root: _api(root, runs=[_run(git(root, "rev-parse", "HEAD"),
                                                conclusion="failure")]),
    "cancelled": lambda root: _api(root, runs=[_run(git(root, "rev-parse", "HEAD"),
                                                   conclusion="cancelled")]),
    "newest-failed-older-passed": _older_pass_newer_fail,
    "newest-queued-older-passed": _older_pass_newer_queued,
    "run-for-other-sha": lambda root: _api(root, runs=[_run("0" * 40)]),
    "fork-head-repository": _foreign_head_repo,
    "other-workflow-path": _other_workflow,
    "pull-request-event": _pull_request_event,
    "head-mismatch": lambda root: _api(root, receipt=_receipt(root, head="1" * 40)),
    "tree-mismatch": lambda root: _api(root, receipt=_receipt(root, tree="2" * 40)),
    "verify-json-mismatch": lambda root: _api(root, receipt=_receipt(root, verify_json="3" * 40)),
    "gate-impl-forged": lambda root: _api(root, receipt=_receipt(root, gate_impl="5" * 64)),
    "gate-impl-missing": lambda root: _api(root, receipt={
        k: v for k, v in _receipt(root).items() if k != "gate_impl"}),
    "run-id-mismatch": lambda root: _api(root, receipt=_receipt(root, run__id="999")),
    "attempt-mismatch": lambda root: _api(root, receipt=_receipt(root, run__attempt="2")),
    "repository-mismatch": lambda root: _api(root, receipt=_receipt(root, run__repository="x/y")),
    "gate-not-verified": lambda root: _api(root, receipt=_receipt(root, gate__state="UNVERIFIED")),
    "gate-rc-nonzero": lambda root: _api(root, receipt=_receipt(root, gate__rc=2)),
    "outstanding-rules": lambda root: _api(root, receipt=_receipt(
        root, outstanding=[{"label": "r", "status": "skipped", "reason": "rc 77"}])),
    "not-clean": lambda root: _api(root, receipt=_receipt(root, clean=False)),
    "pass-false": lambda root: _api(root, receipt=_receipt(root, **{"pass": False})),
    # `==` alone holds 1 == True and False == 0: each of these matched before.
    "pass-is-int-one": lambda root: _api(root, receipt=_receipt(root, **{"pass": 1})),
    "clean-is-int-one": lambda root: _api(root, receipt=_receipt(root, clean=1)),
    "gate-rc-is-false": lambda root: _api(root, receipt=_receipt(root, gate__rc=False)),
}


@pytest.mark.parametrize("case", sorted(BLOCKED))
def test_check_refuses_every_receipt_that_is_not_a_proven_match(tmp_path, case):
    root = _repo(tmp_path)

    state, reason, _ = _check(root, BLOCKED[case](root))

    assert state in (cr.UNVERIFIED, cr.UNKNOWN), reason
    assert state != cr.VERIFIED


UNREADABLE = {
    "artifact-missing": lambda root: _api(root, artifacts=[]),
    "artifact-expired": lambda root: _api(root, artifacts=[
        _artifact(git(root, "rev-parse", "HEAD"), expired=True)]),
    "artifact-expiry-unknown": lambda root: _api(root, artifacts=[
        _artifact(git(root, "rev-parse", "HEAD"), expired=None)]),
    "artifact-of-an-earlier-attempt": lambda root: _api(root, artifacts=[
        _artifact(git(root, "rev-parse", "HEAD"), name=cr.artifact_name(0))]),
    "artifact-duplicated": lambda root: _api(root, artifacts=[
        _artifact(git(root, "rev-parse", "HEAD")), _artifact(git(root, "rev-parse", "HEAD"))]),
    "artifact-from-another-run": lambda root: _api(root, artifacts=[
        _artifact(git(root, "rev-parse", "HEAD"), workflow_run={"id": 1, "head_sha": "x"})]),
    "artifact-for-another-sha": lambda root: _api(root, artifacts=[
        _artifact(git(root, "rev-parse", "HEAD"),
                  workflow_run={"id": RUN_ID, "head_sha": "4" * 40})]),
    "artifact-not-a-zip": lambda root: _api(root, blob=b"not a zip"),
    "receipt-not-in-zip": lambda root: _api(root, blob=_zip("{}", name="other.json")),
    "receipt-not-json": lambda root: _api(root, blob=_zip("{nope")),
    "receipt-a-list": lambda root: _api(root, blob=_zip("[]")),
    "receipt-unknown-schema": lambda root: _api(root, receipt=_receipt(root, schema="v0")),
    "runs-response-a-list": lambda root: {
        **_api(root),
        f"repos/{SLUG}/actions/workflows/{cr.WORKFLOW_FILE}/runs?head_sha="
        f"{git(root, 'rev-parse', 'HEAD')}&per_page=100": b"[]"},
    "runs-response-no-list": lambda root: {
        **_api(root),
        f"repos/{SLUG}/actions/workflows/{cr.WORKFLOW_FILE}/runs?head_sha="
        f"{git(root, 'rev-parse', 'HEAD')}&per_page=100": b'{"workflow_runs": 3}'},
    "gh-fails": lambda root: {},
}


@pytest.mark.parametrize("case", sorted(UNREADABLE))
def test_check_says_could_not_tell_when_the_evidence_cannot_be_read(tmp_path, case):
    root = _repo(tmp_path)

    state, reason, _ = _check(root, UNREADABLE[case](root))

    assert state == cr.UNKNOWN, reason


def test_check_refuses_local_edits_on_top_of_head(tmp_path):
    root = _repo(tmp_path)
    api = _api(root)
    (root / "seed.txt").write_text("edited locally\n", encoding="utf-8")

    state, reason, _ = _check(root, api)

    assert state == cr.UNVERIFIED
    assert "differ from HEAD locally" in reason


def test_check_refuses_a_working_verify_map_that_differs_from_heads(tmp_path):
    root = _repo(tmp_path)
    api = _api(root)
    (root / ".crew" / "verify.json").write_text(json.dumps(_map("echo other")), encoding="utf-8")

    state, _, _ = _check(root, api)

    assert state == cr.UNVERIFIED


@pytest.mark.parametrize("producer", cr.PRODUCER_PATHS)
def test_check_refuses_a_branch_that_changes_the_receipt_producer(tmp_path, producer):
    root = _repo(tmp_path)
    target = root / producer
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed on this branch\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "edit the producer")

    state, reason, _ = _check(root)

    assert state == cr.UNVERIFIED
    assert "receipt producer" in reason


def test_check_allows_a_producer_change_that_came_from_main(tmp_path):
    root = _repo(tmp_path)
    target = root / cr.WORKFLOW
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("landed on main\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "main moved the producer")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")

    state, reason, _ = _check(root)

    assert state == cr.VERIFIED, reason


def test_check_refuses_a_head_without_the_gate_implementation(tmp_path):
    root = _repo(tmp_path)
    git(root, "rm", "-q", cr.GATE_IMPL[-1])
    git(root, "commit", "-qm", "drop one gate file")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")

    state, reason, _ = _check(root)

    assert state == cr.UNVERIFIED
    assert "gate implementation" in reason
    assert "crew-source-only" not in reason


@pytest.mark.parametrize("keep_workflow", [True, False])
def test_check_in_a_consumer_repo_says_receipts_are_crew_source_only(tmp_path, keep_workflow):
    root = _repo(tmp_path)
    paths = [p for p in cr.GATE_IMPL if not keep_workflow or p != cr.WORKFLOW]
    git(root, "rm", "-q", *paths)
    git(root, "commit", "-qm", "remove crew gate sources")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")

    state, reason, _ = _check(root)

    assert state == cr.UNVERIFIED
    assert cr.EXIT[state] == 1
    assert "crew-source-only" in reason
    assert "/crew:verify --all" in reason
    assert "\n" not in reason

    result = _cli(root, tmp_path, {})
    assert result.returncode == 1, result.stdout + result.stderr
    assert "crew-source-only" in result.stdout
    assert "/crew:verify --all" in result.stdout


def test_check_failed_gate_source_probes_are_unknown(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    real = cr._git_ok

    def fail_source_probe(repo, *args):
        if args[:2] == ("cat-file", "-e") and args[2].startswith("HEAD:plugin/crew/hooks/scripts/"):
            return False
        return real(repo, *args)

    monkeypatch.setattr(cr, "_git_ok", fail_source_probe)
    state, reason, _ = _check(root, api={})
    assert state == cr.UNKNOWN
    assert "crew-source-only" not in reason


# --- CLDDEV-337: a gate file that may be absent (the matcher's own module) --------------

_MATCHER = "plugin/crew/hooks/scripts/verify_match.py"
_PORT = ("verify_gate.py", "verify_gate_output.py", "verify_gate_base.py",
         "verify_gate_lock.py", "verify_gate_run.py", "verify_gate_receipt.py")


@pytest.fixture(name="port_head", params=_PORT)
def _port_head(request, monkeypatch):
    """Model HEAD at the Git boundary, including a failed listing distinct from absence."""
    path = "plugin/crew/hooks/scripts/" + request.param
    blobs = dict.fromkeys(cr.GATE_IMPL, "a" * 40)

    def read(_root, *args):
        if args[0] == "ls-tree":
            assert args[1:-1] == ("--full-tree", "--name-only", "HEAD", "--")
            if args[-1] in blobs and blobs[args[-1]] is None:
                raise cr.Unreadable("cannot list " + args[-1])
            return args[-1] if args[-1] in blobs else ""
        assert args[0] == "rev-parse" and args[1].startswith("HEAD:")
        return blobs[args[1][5:]]

    monkeypatch.setattr(cr, "_git", read)
    monkeypatch.setattr(cr, "_git_ok", lambda _root, *args: args[-1][5:] in blobs)
    return path, blobs


def test_gate_digest_tracks_optional_module_added_changed_and_removed(port_head):
    path, blobs = port_head
    legacy = hashlib.sha256(b"crew-ci-gate-impl-v1")
    for name, blob in blobs.items():
        legacy.update(b"\0" + name.encode() + b"\0" + blob.encode())
    assert cr.gate_impl(".") == legacy.hexdigest()
    for blob in ("b" * 40, "c" * 40):
        blobs[path] = blob
        expected = legacy.copy()
        expected.update(b"\0" + path.encode() + b"\0" + blob.encode())
        assert cr.gate_impl(".") == expected.hexdigest()
    del blobs[path]
    assert cr.gate_impl(".") == legacy.hexdigest()


def test_unreadable_optional_listing_refuses_receipt(port_head, monkeypatch):
    path, blobs = port_head
    blobs[path] = None
    monkeypatch.setattr(cr, "_gate_switch", lambda root: ("live", ""))
    monkeypatch.setattr(cr, "_local", lambda root: ("head", "tree", "map", "map", [], "live"))
    with pytest.raises(cr.Unreadable, match=re.escape(path)):
        cr.gate_impl(".")
    state, reason, _ = _check(".", {})
    assert state == cr.UNKNOWN and "cannot list " + path in reason


def _commit_matcher(root, text, main_too=False):
    """Write (or, with None, delete) the matcher module and commit it; `main_too`
    makes that commit origin/main, so it is not this branch's change."""
    target = root / _MATCHER
    if text is None:
        git(root, "rm", "-q", _MATCHER)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        git(root, "add", "-A")
    git(root, "commit", "-qm", "the matcher module")
    if main_too:
        git(root, "update-ref", "refs/remotes/origin/main", "HEAD")


def test_the_digest_without_the_matcher_module_is_the_one_from_before_it_was_named(tmp_path):
    root = _repo(tmp_path)
    digest = hashlib.sha256(b"crew-ci-gate-impl-v1")
    for path in (".github/workflows/verify-gate.yml",
                 *(f"plugin/crew/hooks/scripts/{name}" for name in (
                     "ci_receipt.py", "review_gate.py", "verify-gate.sh", "_common.sh",
                     "verify_record.py", "verify_fingerprint.py"))):
        blob = git(root, "rev-parse", f"HEAD:{path}")
        digest.update(b"\0" + path.encode() + b"\0" + blob.encode())

    assert cr.gate_impl(str(root)) == digest.hexdigest()


def test_the_digest_moves_when_the_matcher_module_appears_changes_and_goes(tmp_path):
    root = _repo(tmp_path)
    absent = cr.gate_impl(str(root))
    _commit_matcher(root, "one\n")
    added = cr.gate_impl(str(root))
    _commit_matcher(root, "two\n")
    edited = cr.gate_impl(str(root))
    _commit_matcher(root, None)

    assert None not in (absent, added, edited)
    assert len({absent, added, edited}) == 3
    assert cr.gate_impl(str(root)) == absent


@pytest.mark.parametrize("before, after", [(None, "new\n"), ("old\n", "new\n"), ("old\n", None)],
                         ids=["added", "edited", "removed"])
def test_check_refuses_a_branch_that_adds_edits_or_removes_the_matcher_module(
        tmp_path, before, after):
    root = _repo(tmp_path)
    if before is not None:
        _commit_matcher(root, before, main_too=True)
        assert _check(root)[0] == cr.VERIFIED
    _commit_matcher(root, after)

    state, reason, _ = _check(root)

    assert state == cr.UNVERIFIED
    assert "receipt producer" in reason and _MATCHER in reason


def test_check_refuses_a_receipt_from_another_matcher_module(tmp_path):
    root = _repo(tmp_path)
    before = cr.gate_impl(str(root))
    _commit_matcher(root, "landed on main\n", main_too=True)

    state, reason, _ = _check(root, _api(root, receipt=_receipt(root, gate_impl=before)))

    assert state == cr.UNVERIFIED
    assert "gate_impl" in reason


def test_check_in_a_consumer_repo_with_only_the_matcher_module_is_still_a_consumer(tmp_path):
    root = _repo(tmp_path)
    git(root, "rm", "-q", *cr.GATE_IMPL)
    _commit_matcher(root, "a copy\n", main_too=True)

    state, reason, _ = _check(root)

    assert state == cr.UNVERIFIED
    assert "crew-source-only" in reason


@pytest.mark.parametrize("probe", ["ls-tree", "rev-parse"])
def test_check_could_not_tell_when_the_matcher_module_cannot_be_read(tmp_path, monkeypatch, probe):
    root = _repo(tmp_path)
    _commit_matcher(root, "landed on main\n", main_too=True)
    api = _api(root)
    real = cr._git

    def blind(where, *args):
        if args[0] == probe and args[-1].endswith(_MATCHER):
            raise cr.Unreadable("fake: git cannot read the matcher module")
        return real(where, *args)

    monkeypatch.setattr(cr, "_git", blind)
    state, reason, _ = _check(root, api)

    assert state == cr.UNKNOWN
    assert "matcher module" in reason


def test_check_without_origin_main_could_not_tell(tmp_path):
    root = _repo(tmp_path)
    api = _api(root)
    git(root, "update-ref", "-d", "refs/remotes/origin/main")

    state, _, _ = _check(root, api)

    assert state == cr.UNKNOWN


@pytest.mark.parametrize("url", [
    "https://gitlab.example/owner/repo.git",
    f"https://gitlab.example/github.com/{SLUG}.git",
    f"git@gitlab.example:github.com/{SLUG}.git",
    f"https://github.com.evil.example/{SLUG}.git",
    f"https://notgithub.com/{SLUG}.git",
    f"ssh://git@gitlab.example/github.com/{SLUG}.git",
], ids=["other-host", "github-in-path", "scp-github-in-path", "github-prefix-host",
        "github-suffix-host", "ssh-github-in-path"])
def test_check_with_a_non_github_remote_could_not_tell(tmp_path, url):
    root = _repo(tmp_path)
    api = _api(root)
    git(root, "remote", "set-url", "origin", url)

    state, _, _ = _check(root, api)

    assert state == cr.UNKNOWN


@pytest.mark.parametrize("url", [
    f"https://github.com/{SLUG}.git",
    f"https://github.com/{SLUG}",
    f"https://x-access-token@github.com/{SLUG}.git",
    f"git@github.com:{SLUG}.git",
    f"ssh://git@github.com/{SLUG}.git",
], ids=["https", "https-no-suffix", "https-userinfo", "scp", "ssh"])
def test_check_accepts_every_github_remote_form(tmp_path, url):
    root = _repo(tmp_path)
    api = _api(root)
    git(root, "remote", "set-url", "origin", url)

    state, reason, _ = _check(root, api)

    assert state == cr.VERIFIED, reason


def test_check_when_the_stand_down_cannot_be_read_could_not_tell(tmp_path):
    root = _repo(tmp_path)
    api = _api(root)
    (root / ".crew" / "config.json").mkdir()

    state, _, _ = _check(root, api)

    assert state == cr.UNKNOWN


@pytest.mark.parametrize("config", [None, '{"verifyGate": false}'], ids=["no-map", "stood-down"])
def test_check_without_a_live_gate_is_no_gate(tmp_path, config):
    root = _repo(tmp_path, config=config)
    if config is None:
        git(root, "rm", "-q", ".crew/verify.json")
        git(root, "commit", "-qm", "no map")

    state, _, _ = _check(root, {})

    assert state == cr.NO_GATE


def test_check_when_head_moves_mid_check_could_not_tell(tmp_path):
    root = _repo(tmp_path)
    api = _api(root)
    zip_path = f"repos/{SLUG}/actions/artifacts/7/zip"

    def fetch(path):
        if path == zip_path:
            git(root, "commit", "-q", "--allow-empty", "-m", "moved")
        return _fetcher(api)(path)

    state, _, _ = cr.check(str(root), fetch=fetch)

    assert state == cr.UNKNOWN


def _rerun_mid_check(root, api):
    head = git(root, "rev-parse", "HEAD")
    runs_path = (f"repos/{SLUG}/actions/workflows/{cr.WORKFLOW_FILE}/runs?head_sha={head}"
                 "&per_page=100")
    api[runs_path] = json.dumps({"workflow_runs": [_run(head, run_attempt=2,
                                                        status="in_progress",
                                                        conclusion=None)]}).encode()


def _edit_mid_check(root, _api_map):
    (root / "seed.txt").write_text("edited during the check\n", encoding="utf-8")


def _map_mid_check(root, _api_map):
    (root / ".crew" / "verify.json").write_text(json.dumps(_map("echo x")), encoding="utf-8")


def _stand_down_mid_check(root, _api_map):
    (root / ".crew" / "config.json").write_text('{"verifyGate": false}', encoding="utf-8")


@pytest.mark.parametrize("change", [_rerun_mid_check, _edit_mid_check, _map_mid_check,
                                    _stand_down_mid_check],
                         ids=["rerun-started", "local-edit", "map-edited", "stood-down"])
def test_check_when_anything_changes_mid_check_could_not_tell(tmp_path, change):
    root = _repo(tmp_path)
    api = _api(root)
    zip_path = f"repos/{SLUG}/actions/artifacts/7/zip"

    def fetch(path):
        body = _fetcher(api)(path)
        if path == zip_path:
            change(root, api)
        return body

    state, _, _ = cr.check(str(root), fetch=fetch)

    assert state == cr.UNKNOWN


def test_check_with_a_fake_fetcher_never_runs_gh(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    api = _api(root)
    real = subprocess.run

    def guarded(argv, *a, **kw):
        assert argv[0] != "gh", "check() reached for the network with a fake fetcher"
        return real(argv, *a, **kw)  # pylint: disable=subprocess-run-check

    monkeypatch.setattr(cr.subprocess, "run", guarded)

    assert _check(root, api)[0] == cr.VERIFIED


# --- L-0753: a merge on main, gated as its PR head on the same tree ---------------------

def _landed(tmp_path, main_moves=False, pr_path="feature.txt"):
    """main gets the PR branch through a --no-ff merge and origin/main is
    that merge, as `gh pr merge --merge` leaves it. Returns (root, PR head)."""
    root = _repo(tmp_path)
    git(root, "checkout", "-qb", "L-1-work")
    target = root / pr_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("the ticket's change\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "L-1: the change")
    pr_head = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "main")
    if main_moves:
        (root / "other.txt").write_text("another PR landed first\n", encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-qm", "another PR")
    git(root, "merge", "-q", "--no-ff", "-m", "Merge pull request #1 from o/L-1-work", "L-1-work")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return root, pr_head


def _runs_path(sha):
    return f"repos/{SLUG}/actions/workflows/{cr.WORKFLOW_FILE}/runs?head_sha={sha}&per_page=100"


def _landed_api(root, pr_head, head_runs=None, receipt=None):
    """No run for HEAD (verify-gate.yml never runs on main); one passing run
    for the PR head, whose receipt binds HEAD's tree."""
    api = _api(root, runs=[], artifacts=[_artifact(pr_head)],
               receipt=receipt if receipt is not None else _receipt(root, head=pr_head))
    api[_runs_path(git(root, "rev-parse", "HEAD"))] = json.dumps(
        {"workflow_runs": head_runs or []}).encode()
    api[_runs_path(pr_head)] = json.dumps({"workflow_runs": [_run(pr_head)]}).encode()
    return api


def test_check_accepts_the_pr_heads_run_when_the_merge_has_its_tree(tmp_path):
    root, pr_head = _landed(tmp_path)

    state, reason, head = _check(root, _landed_api(root, pr_head))

    assert (state, head) == (cr.VERIFIED, git(root, "rev-parse", "HEAD")), reason
    assert f"through {pr_head[:12]}, which has the same tree" in reason


def test_check_refuses_a_merge_whose_tree_no_gated_parent_has(tmp_path):
    """main moved before the merge, so no parent has HEAD's tree. The PR
    head's receipt even claims HEAD's tree: only git's own tree answer counts."""
    root, pr_head = _landed(tmp_path, main_moves=True)

    state, reason, _ = _check(root, _landed_api(root, pr_head))

    assert state == cr.UNVERIFIED
    assert "nor for a parent with HEAD's tree" in reason


def test_check_refuses_a_parent_receipt_bound_to_another_tree(tmp_path):
    root, pr_head = _landed(tmp_path)
    other = git(root, "rev-parse", "HEAD^1^{tree}")

    state, reason, _ = _check(root, _landed_api(root, pr_head,
                                                receipt=_receipt(root, head=pr_head, tree=other)))

    assert state == cr.UNVERIFIED
    assert "receipt tree is" in reason


def test_check_refuses_a_merge_that_changes_the_receipt_producer(tmp_path):
    root, pr_head = _landed(tmp_path, pr_path=cr.GATE_IMPL[1])

    state, reason, _ = _check(root, _landed_api(root, pr_head))

    assert state == cr.UNVERIFIED
    assert "vouched for its own producer" in reason


def test_check_never_passes_over_heads_own_failed_run_for_a_parent(tmp_path):
    root, pr_head = _landed(tmp_path)
    head = git(root, "rev-parse", "HEAD")
    api = _landed_api(root, pr_head, head_runs=[_run(head, id=99, conclusion="failure")])

    state, reason, _ = _check(root, api)

    assert state == cr.UNVERIFIED
    assert "the newest for HEAD) concluded failure" in reason


def test_check_could_not_tell_when_the_parents_run_cannot_be_looked_up(tmp_path):
    root, pr_head = _landed(tmp_path)
    api = _landed_api(root, pr_head)
    del api[_runs_path(pr_head)]

    state, _, _ = _check(root, api)

    assert state == cr.UNKNOWN


def test_check_could_not_tell_when_a_parents_tree_cannot_be_read(tmp_path, monkeypatch):
    root, pr_head = _landed(tmp_path)
    real = cr._git  # pylint: disable=protected-access

    def blind(where, *args):
        if args[:1] == ("rev-parse",) and args[-1] == f"{pr_head}^{{tree}}":
            raise cr.Unreadable("fake: the tree cannot be read")
        return real(where, *args)

    monkeypatch.setattr(cr, "_git", blind)

    state, _, _ = _check(root, _landed_api(root, pr_head))

    assert state == cr.UNKNOWN


def test_gh_fetch_without_gh_on_path_is_unreadable(monkeypatch):
    monkeypatch.setattr(cr.shutil, "which", lambda _name: None)

    with pytest.raises(cr.Unreadable):
        cr.gh_fetch("repos/x/y")


def test_gh_fetch_that_cannot_start_is_unreadable(monkeypatch):
    def boom(*_a, **_kw):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(cr.shutil, "which", lambda _name: "/usr/bin/gh")
    monkeypatch.setattr(cr.subprocess, "run", boom)

    with pytest.raises(cr.Unreadable):
        cr.gh_fetch("repos/x/y")


# --- the CLI, with a fake gh on PATH --------------------------------------------------

_FAKE_GH = """#!{python}
import base64, json, os, sys
api = json.load(open(os.environ["FAKE_GH_MAP"]))
path = sys.argv[2] if len(sys.argv) > 2 and sys.argv[1] == "api" else None
if path not in api:
    sys.stderr.write("fake gh: HTTP 404 for %r\\n(second line of gh's stderr)\\n" % path)
    sys.exit(1)
sys.stdout.buffer.write(base64.b64decode(api[path]))
"""


def _cli(root, tmp_path, api):
    import base64  # pylint: disable=import-outside-toplevel
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(_FAKE_GH.format(python=sys.executable), encoding="utf-8", newline="\n")
    gh.chmod(0o755)
    mapping = tmp_path / "gh-map.json"
    mapping.write_text(json.dumps({k: base64.b64encode(v).decode() for k, v in api.items()}),
                       encoding="utf-8")
    env = dict(os.environ, FAKE_GH_MAP=str(mapping),
               PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    return subprocess.run([sys.executable, _CLI, "check", "--root", str(root)], env=env,
                          capture_output=True, text=True, check=False,
                          stdin=subprocess.DEVNULL, timeout=120)


@pytest.mark.skipif(os.name == "nt", reason="the fake gh is a shebang script")
@pytest.mark.parametrize("case,code,state", [
    ("verified", 0, cr.VERIFIED),
    ("failed", 1, cr.UNVERIFIED),
    ("gh-404", 3, cr.UNKNOWN),
])
def test_cli_exit_codes_and_last_line(tmp_path, case, code, state):
    root = _repo(tmp_path)
    head = git(root, "rev-parse", "HEAD")
    api = {"verified": _api(root),
           "failed": _api(root, runs=[_run(head, conclusion="failure")]),
           "gh-404": {}}[case]

    result = _cli(root, tmp_path, api)

    assert result.returncode == code, result.stdout + result.stderr
    assert result.stdout.strip().splitlines()[-1].startswith(f"CI_RECEIPT {state} head={head} ")
    assert not [line for line in result.stdout.splitlines() if line.startswith("(second line")]


def test_cli_usage_error_exits_2():
    result = subprocess.run([sys.executable, _CLI, "nonsense"], capture_output=True, text=True,
                            check=False, stdin=subprocess.DEVNULL, timeout=60)

    assert result.returncode == cr.EXIT_USAGE


def test_cli_build_writes_the_receipt_and_exits_1_when_not_passed(tmp_path):
    root = _repo(tmp_path)
    log = tmp_path / "gate.log"
    log.write_text("verify-gate: 0s  echo RAN-ok\n", encoding="utf-8")
    out = tmp_path / "out" / "receipt.json"

    result = subprocess.run([sys.executable, _CLI, "build", "--root", str(root), "--gate-rc", "0",
                             "--gate-log", str(log), "--out", str(out)],
                            capture_output=True, text=True, check=False,
                            stdin=subprocess.DEVNULL, timeout=120)

    assert (result.returncode, json.loads(out.read_text(encoding="utf-8"))["pass"]) == (1, False)


# --- the workflow -------------------------------------------------------------------

@pytest.fixture(name="workflow")
def _workflow():
    with open(_WORKFLOW, encoding="utf-8") as fh:
        text = fh.read()
    data = yaml.safe_load(text)
    return text, data


def test_workflow_triggers_only_on_lane_pushes_and_dispatch(workflow):
    _, data = workflow
    on = data.get("on", data.get(True))

    assert set(on) == {"push", "workflow_dispatch"}
    assert on["push"] == {"branches": ["L-*", "T-*", "W-*"]}


def test_workflow_holds_a_read_only_token_and_no_secrets(workflow):
    text, data = workflow

    assert data["permissions"] == {"contents": "read"}
    code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert not [line for line in code if "secrets" in line]


def test_workflow_job_runs_only_on_the_self_hosted_pool_when_opted_in(workflow):
    _, data = workflow
    job = data["jobs"]["verify-gate"]

    assert "vars.CREW_RUNNER == 'self-hosted'" in job["if"]
    assert "github.repository ==" in job["if"]
    assert job["runs-on"] == ["self-hosted", "linux", "x64", "crew"]


def test_workflow_checkout_keeps_no_credentials_and_fetches_main(workflow):
    _, data = workflow
    steps = data["jobs"]["verify-gate"]["steps"]
    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@"))

    assert checkout["with"] == {"fetch-depth": 0, "persist-credentials": False}


def test_workflow_runs_the_gate_with_all_then_always_builds_and_uploads(workflow):
    _, data = workflow
    steps = data["jobs"]["verify-gate"]["steps"]
    gate = next(s for s in steps if s.get("id") == "gate")
    build = next(s for s in steps if "ci_receipt.py build" in str(s.get("run", "")))
    upload = next(s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact@"))

    assert "verify-gate.sh --all" in gate["run"]
    assert "--since" in build["run"]
    assert any("rm -rf .crew/.verify-verified-at" in str(s.get("run", ""))
               for s in steps[:steps.index(gate)])
    assert (build["if"], upload["if"]) == ("always()", "always()")
    assert upload["with"]["name"] == cr.ARTIFACT + "-${{ github.run_attempt }}"


def test_workflow_installs_a_pinned_mmdc_so_the_diagram_rule_does_not_skip(workflow):
    _, data = workflow
    runs = [str(s.get("run", "")) for s in data["jobs"]["verify-gate"]["steps"]]

    assert any("@mermaid-js/mermaid-cli@12.0.0" in r for r in runs)


def test_workflow_installs_nothing_into_the_shared_toolcache(workflow):
    # Concurrent jobs on other branches share the host's toolcache: every
    # pip and npm install must land under this job's RUNNER_TEMP instead.
    _, data = workflow
    lines = [line.strip() for s in data["jobs"]["verify-gate"]["steps"]
             for line in str(s.get("run", "")).splitlines()]
    pip = [ln for ln in lines if "pip install" in ln]
    npm_global = [ln for ln in lines if re.search(r"npm install\b.*\s-g\b", ln)]

    assert pip and npm_global
    assert all(ln.startswith('"$RUNNER_TEMP/gate-venv/bin/python" -m pip') for ln in pip), pip
    assert all('--prefix "$RUNNER_TEMP/gate-npm"' in ln for ln in npm_global), npm_global
    assert any('"$RUNNER_TEMP/gate-venv/bin" >> "$GITHUB_PATH"' in ln for ln in lines)
    assert any('"$RUNNER_TEMP/gate-npm/bin" >> "$GITHUB_PATH"' in ln for ln in lines)
