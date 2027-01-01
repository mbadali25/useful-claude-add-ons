"""review_run.py --provider kimi (T-0028): probe before reserve, a read-only
agent file, the stream-json parse, and the working-tree fingerprint.

Every case runs a fake `kimi` (kimi_fixtures.fake_kimi_bin) against a
throwaway repo and a fixture KIMI_CODE_HOME under tmp_path; the ledger lands in
THAT repo's git-common-dir. Nothing here calls the real Kimi CLI.
"""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest
import yaml

import context  # noqa: F401  pylint: disable=unused-import
import kimi_box
import kimi_probe
import review_ledger as rl
import review_run
from kimi_fixtures import (KIMI_REVIEW, LATE_WRITE_S, carry_knobs, fake_kimi_bin, kimi_home,
                           pass_knobs)
from review_fixtures import env_with_path, git, init_repo

_SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access
_PATCH = os.path.join(_SCRIPTS, "review_patch.py")


@pytest.fixture(autouse=True)
def _knobs_reach_the_fake(monkeypatch):
    pass_knobs(monkeypatch)
    # The fake's version is a verified one on whatever platform this runs on.
    monkeypatch.setattr(kimi_box, "VERIFIED", frozenset({("2.11.1", sys.platform)}))


@pytest.fixture(name="repo")
def _repo(tmp_path):
    repo = init_repo(tmp_path / "r")
    (repo / "change.txt").write_text("change\n", encoding="utf-8")
    return repo


def _bundle(repo, scratch, prompt=None):
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True,
                          text=True, check=True).stdout.strip()
    scratch.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, _PATCH, "--root", str(repo), "--base", base,
                    "--out", str(scratch / "diff.txt"),
                    "--manifest", str(scratch / "manifest.json")],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL)
    names = " ".join(p["name"] for p in json.loads(
        (scratch / "manifest.json").read_text(encoding="utf-8"))["parts"])
    (scratch / "prompt.txt").write_text(prompt or f"Review. {names}", encoding="utf-8",
                                        newline="\n")


def _run(repo, tmp_path, probe="ok", mode="clean", model="k3", args=(), **env_extra):
    scratch, work = tmp_path / "scratch", tmp_path / "work"
    if not (scratch / "prompt.txt").exists():
        _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    home = kimi_home(tmp_path / "kimi-home")
    env = env_with_path(fakes, FAKE_KIMI_PROBE=probe, FAKE_KIMI_MODE=mode,
                        KIMI_CODE_HOME=str(home), **{"FAKE_KIMI_ROOT": str(repo), **env_extra})
    carry_knobs(fakes, env)
    result = subprocess.run(
        [*KIMI_REVIEW, "--root", str(repo), "--ticket", "T1", "--scratch",
         str(scratch), "--provider", "kimi", "--model", model, "--work-dir", str(work),
         *args],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False, env=env,
        timeout=120)
    review_path = work / "review.json"
    review = json.loads(review_path.read_text(encoding="utf-8")) \
        if review_path.exists() else None
    return result, review


def test_run_kimi_quota_spends_no_round(repo, tmp_path):
    result, review = _run(repo, tmp_path, probe="quota:exceeded_current_quota_error")

    assert result.returncode == 2 and "rate-limited" in result.stderr
    assert (rl.status(str(repo), "T1")["rounds"], review) == ([], None)


def test_run_kimi_not_authenticated_spends_no_round(repo, tmp_path):
    result, _ = _run(repo, tmp_path, probe="401")

    assert result.returncode == 2 and "not-authenticated" in result.stderr
    assert rl.status(str(repo), "T1")["rounds"] == []


def test_run_kimi_unknown_spends_no_round(repo, tmp_path):
    result, _ = _run(repo, tmp_path, probe="garbage")

    assert result.returncode == 2 and "unknown" in result.stderr
    assert rl.status(str(repo), "T1")["rounds"] == []


def test_run_kimi_not_installed_spends_no_round(repo, tmp_path):
    scratch = tmp_path / "scratch"
    _bundle(repo, scratch)
    env = dict(os.environ, PATH=os.path.dirname(sys.executable),
               KIMI_CODE_HOME=str(kimi_home(tmp_path / "kimi-home")))

    result = subprocess.run(
        [*KIMI_REVIEW, "--root", str(repo), "--ticket", "T1", "--scratch",
         str(scratch), "--provider", "kimi", "--model", "k3"],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False, env=env,
        timeout=120)

    assert result.returncode == 2 and "not-installed" in result.stderr
    assert rl.status(str(repo), "T1")["rounds"] == []


def test_run_kimi_clean(repo, tmp_path):
    result, review = _run(repo, tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (review["verdict"], review["provider"], review["model"],
            review["model_family"]) == ("CLEAN", "kimi", "k3", "kimi")


def test_run_kimi_findings(repo, tmp_path):
    result, review = _run(repo, tmp_path, mode="findings")

    assert (result.returncode, review["verdict"]) == (1, "FINDINGS")


def test_run_kimi_failed_turn_is_incomplete_at_exit_0(repo, tmp_path):
    result, review = _run(repo, tmp_path, mode="turnfail")

    assert (result.returncode, review["verdict"], review["exit_code"]) == (3, "INCOMPLETE", 0)
    assert any(r.startswith("kimi: ") for r in review["reasons"])


def test_run_kimi_tree_change_is_incomplete(repo, tmp_path):
    result, review = _run(repo, tmp_path, mode="write")

    assert (result.returncode, review["verdict"]) == (3, "INCOMPLETE")
    assert any("working tree changed" in r for r in review["reasons"])
    # Must-block (group review r4 of #540): a reviewer's write is the tree's
    # failure, counted against the budget, never a refunded tool round.
    assert (review["failure_class"], review["refunded"],
            rl.status(str(repo), "T1")["rounds_refunded"]) == ("tree", False, 0)


def test_run_kimi_a_stream_error_alone_is_still_a_tool_round(repo, tmp_path):
    """Must-allow: an answer that never arrived intact, with an unchanged tree,
    is the tool's failure and refunded as before."""
    result, review = _run(repo, tmp_path, mode="turnfail")

    assert (result.returncode, review["failure_class"], review["refunded"]) == (
        3, "tool", True), review["reasons"]


def test_run_kimi_argv_and_env(repo, tmp_path):
    dump = tmp_path / "dump.jsonl"
    scratch = tmp_path / "scratch"

    _run(repo, tmp_path, FAKE_KIMI_DUMP=str(dump), KIMI_CODE_INFINITE_RETRY="1",
         KIMI_MODEL_THINKING_EFFORT="max")
    calls = [json.loads(line) for line in dump.read_text(encoding="utf-8").splitlines()]

    probe, review = calls
    argv = review["argv"]
    assert probe["argv"][:2] == ["-p", "Reply with exactly: PROBE_OK"]
    assert argv[argv.index("-m") + 1] == "kimi-code/k3"
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    # CLDDEV-403: beside the copy the round works in, never in the scratch directory.
    beside = argv[argv.index("--add-dir") + 1]
    assert beside == os.path.join(os.path.dirname(review["cwd"]), kimi_box.IO)
    assert argv[argv.index("--agent-file") + 1] == os.path.join(beside, "kimi-reviewer.md")
    assert argv[argv.index("--skills-dir") + 1] == os.path.join(beside, "kimi-no-skills")
    assert review["skills"] == []
    assert not (scratch / "kimi-reviewer.md").exists()
    for call in calls:
        assert call["stdin"] == ""
        assert not [k for k in call["env"]
                    if k == "KIMI_CODE_INFINITE_RETRY" or k.startswith("KIMI_MODEL_")]


@pytest.mark.parametrize("size", ["inline", "over-limit"])
def test_kimi_prompt_argument_is_byte_identical_to_codex(repo, tmp_path, size):
    scratch = tmp_path / "scratch"
    _bundle(repo, scratch)
    if size == "over-limit":
        text = (scratch / "prompt.txt").read_text(encoding="utf-8")
        (scratch / "prompt.txt").write_text(
            # Prose: one unbroken run this long is itself withheld (kimi_box).
            text + "\n" + "over it " * (review_run.INLINE_PROMPT_LIMIT // 8 + 1), encoding="utf-8",
            newline="\n")
    dump = tmp_path / "dump.jsonl"

    _run(repo, tmp_path, FAKE_KIMI_DUMP=str(dump))
    review = json.loads(dump.read_text(encoding="utf-8").splitlines()[-1])
    argv = review["argv"]
    # Codex's argument for the binary Kimi resolved to: on Windows the fake is
    # `kimi.cmd`, a batch shim, and both providers get the file pointer there
    # (CI on #540), exactly as a real npm-installed `codex.cmd` would.
    exe = shutil.which("kimi", path=str(tmp_path / "bin"))
    codex = review_run.command_for("codex", "codex", str(repo),
                                   review_run.prompt_argument(str(scratch / "prompt.txt"), exe),
                                   "", "")
    # CLDDEV-403: a prompt given by file is the copy beside the box, word for word.
    beside = argv[argv.index("--add-dir") + 1]

    assert argv[argv.index("-p") + 1] == codex[-1].replace(str(scratch), beside)
    assert (review["prompt_file"] is None) == (codex[-1].startswith("Review. "))
    if review["prompt_file"] is not None:
        assert review["prompt_file"] == (scratch / "prompt.txt").read_text(encoding="utf-8")


def test_kimi_agent_file_is_read_only(tmp_path):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / "prompt.txt").write_text("Review this.\nREAD every part.\n", encoding="utf-8")

    path = kimi_probe.write_agent_file(str(scratch))
    text = open(path, encoding="utf-8").read()  # pylint: disable=consider-using-with
    front = yaml.safe_load(text.split("---\n")[1])
    body = text.split("---\n", 2)[2]

    assert (front["tools"], front["disallowedTools"]) == (
        ["Read", "Grep", "Glob"], ["Write", "Edit", "Bash"])
    assert not [line for line in ("Review this.", "READ every part.") if line in body]


def test_tree_fingerprint_ignores_work_and_sees_an_edit(repo):
    before = review_run.tree_fingerprint(str(repo))
    (repo / ".work").mkdir(exist_ok=True)
    (repo / ".work" / "note.txt").write_text("scratch\n", encoding="utf-8")
    unchanged = review_run.tree_fingerprint(str(repo))
    (repo / "seed.txt").write_text("edited\n", encoding="utf-8")

    assert before == unchanged != review_run.tree_fingerprint(str(repo))


def test_tree_fingerprint_sees_a_committed_edit(repo):
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=repo, check=True, capture_output=True)
    before = review_run.tree_fingerprint(str(repo))
    (repo / "seed.txt").write_text("edited\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-qam", "reviewer fixed it"], cwd=repo, check=True,
                   capture_output=True)

    assert review_run.tree_fingerprint(str(repo)) != before


def test_tree_fingerprint_sees_a_move_of_head_alone(repo):
    """Every tracked file is hashed now (round 3), so a committed edit is seen
    through its file too; `:HEAD` is what sees a commit that changes no file,
    and a `reset --soft` that un-commits one."""
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    before = review_run.tree_fingerprint(str(repo))

    git(repo, "commit", "-q", "--allow-empty", "-m", "reviewer was here")

    assert review_run.reviewer_changes(before, review_run.tree_fingerprint(str(repo)),
                                       None)[0] == [review_run.HEAD_KEY]


def test_tree_fingerprint_outside_a_repository_is_none(tmp_path):
    assert review_run.tree_fingerprint(str(tmp_path)) is None


def test_run_kimi_unfingerprintable_tree_is_incomplete(repo, tmp_path, monkeypatch, capsys):
    """"Could not tell" whether the reviewer wrote must never read as "it
    did not": an AFTER fingerprint that failed makes the round INCOMPLETE. (A
    failed BEFORE fingerprint stops earlier, spending nothing - round 2.)"""
    scratch, work = tmp_path / "scratch", tmp_path / "work"
    _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))
    real, taken = review_run.tree_fingerprint, []

    def fingerprint(root, problems=None):
        taken.append(root)
        return real(root, problems) if len(taken) <= 2 else None

    monkeypatch.setattr(review_run, "tree_fingerprint", fingerprint)

    code = review_run.main(["--root", str(repo), "--ticket", "T1", "--scratch", str(scratch),
                            "--provider", "kimi", "--model", "k3", "--work-dir", str(work)])
    review = json.loads((work / "review.json").read_text(encoding="utf-8"))
    capsys.readouterr()

    assert (code, review["verdict"]) == (3, "INCOMPLETE")
    assert any("could not be fingerprinted" in r for r in review["reasons"])


# --- round 1 FIX review_run.py:179: untracked and ignored contents --------------


def _ignored_repo(repo):
    (repo / ".gitignore").write_text(".crew/config.json\ncache/\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ignore")
    (repo / ".crew").mkdir()
    (repo / ".crew" / "config.json").write_text('{"a": 1}\n', encoding="utf-8")
    (repo / "cache").mkdir()
    (repo / "cache" / "old.bin").write_text("old\n", encoding="utf-8")
    (repo / "u.py").write_text("x = 1\n", encoding="utf-8")
    return repo


def _edit_untracked(repo):
    (repo / "u.py").write_text("x = 2\n", encoding="utf-8")


def _edit_ignored(repo):
    (repo / ".crew" / "config.json").write_text('{"a": 2}\n', encoding="utf-8")


def _new_file_in_ignored_dir(repo):
    (repo / "cache" / "new.bin").write_text("new\n", encoding="utf-8")


def _delete_untracked(repo):
    (repo / "u.py").unlink()


def _stage_untracked(repo):
    git(repo, "add", "u.py")


def _restage_under_the_same_status(repo):
    """Status stays `MM` and the worktree bytes stay the same; only what is
    staged changes -- the case the per-path entries cannot see."""
    (repo / "seed.txt").write_text("staged by the reviewer\n", encoding="utf-8")
    git(repo, "add", "seed.txt")
    (repo / "seed.txt").write_text("worktree\n", encoding="utf-8")


@pytest.mark.parametrize("edit", [_edit_untracked, _edit_ignored, _new_file_in_ignored_dir,
                                  _delete_untracked, _stage_untracked,
                                  _restage_under_the_same_status])
def test_tree_fingerprint_sees_untracked_and_ignored_contents(repo, edit):
    """Round 1: hashing only the porcelain LINE of an already-untracked file,
    and skipping ignored files, let an edit to either leave before == after."""
    _ignored_repo(repo)
    (repo / "seed.txt").write_text("staged\n", encoding="utf-8")
    git(repo, "add", "seed.txt")
    (repo / "seed.txt").write_text("worktree\n", encoding="utf-8")
    before = review_run.tree_fingerprint(str(repo))

    edit(repo)

    assert review_run.tree_fingerprint(str(repo)) != before


@pytest.mark.parametrize("failure", [OSError("git vanished"),
                                     review_run.subprocess.TimeoutExpired("git", 1)])
def test_tree_fingerprint_git_that_fails_to_run_is_none(repo, monkeypatch, failure):
    """Round 1 NIT: an OSError or a hung git must be "could not tell", never
    a crash or a hang after the round is reserved."""
    def boom(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(review_run.crew_common, "git_out", lambda *_a: "0" * 40)
    monkeypatch.setattr(review_run.subprocess, "run", boom)

    assert review_run.tree_fingerprint(str(repo)) is None


# --- round 1 FIX review_run.py:464: a background graph rebuild ------------------


def _graph_repo(repo):
    (repo / ".gitignore").write_text("graphify-out/cache/\n", encoding="utf-8")
    (repo / "graphify-out").mkdir()
    (repo / "graphify-out" / "graph.json").write_text("{}\n", encoding="utf-8")
    git(repo, "add", ".gitignore", "graphify-out")
    git(repo, "commit", "-qm", "graph")
    return repo


def test_run_kimi_graph_rebuild_during_the_review_is_not_the_reviewers(repo, tmp_path):
    """graphify's post-commit rebuild rewrites graph.json and its cache in the
    background; that must not spoil and spend the round."""
    _graph_repo(repo)

    result, review = _run(repo, tmp_path, FAKE_KIMI_WRITES="graphify-out/graph.json,"
                                                           "graphify-out/cache/ast.json")

    assert (result.returncode, review["verdict"]) == (0, "CLEAN"), review["reasons"]
    assert "graphify-out/graph.json" in result.stderr


@pytest.mark.parametrize("writes,named", [
    ("graphify-out/graph.json,seed.txt", "seed.txt"),
    ("graphify-outX/graph.json", "graphify-outX/graph.json"),
])
def test_run_kimi_a_write_beside_the_graph_is_still_incomplete(repo, tmp_path, writes, named):
    _graph_repo(repo)

    result, review = _run(repo, tmp_path, FAKE_KIMI_WRITES=writes)

    assert (result.returncode, review["verdict"]) == (3, "INCOMPLETE")
    reason = next(r for r in review["reasons"] if "working tree changed" in r)
    assert named in reason and "graphify-out/graph.json" not in reason.replace(named, "")


def test_run_kimi_honours_a_configured_graph_out(repo, tmp_path):
    (repo / ".crew").mkdir()
    (repo / ".crew" / "config.json").write_text('{"graph": {"out": "docs/graph"}}\n',
                                                encoding="utf-8")
    git(repo, "add", ".crew")
    git(repo, "commit", "-qm", "cfg")

    result, review = _run(repo, tmp_path, FAKE_KIMI_WRITES="docs/graph/graph.json")

    # Kimi's own fingerprint watch still sets the configured graph.out aside
    # (no "working tree changed" reason for it), but a graph.out outside
    # review_patch.EXCLUDED is in the bundle, so a rewrite during the round
    # means the reviewer read old bytes: INCOMPLETE (tree), TSS-4123, Codex
    # round 4 of #824. The default graphify-out/ is excluded from the bundle
    # and stays CLEAN (test_run_kimi_graph_rebuild_during_the_review_...).
    assert (result.returncode, review["verdict"], review["failure_class"]) == (
        3, "INCOMPLETE", "tree"), review["reasons"]
    assert not any("working tree changed" in r for r in review["reasons"]), review["reasons"]
    assert any("docs/graph/graph.json" in r and "reviewed bundle" in r
               for r in review["reasons"]), review["reasons"]


# --- round 1 FIX kimi_probe.py:219: the probe is watched and read-only ---------


def test_run_kimi_probe_is_read_only_and_runs_outside_the_repo(repo, tmp_path):
    dump = tmp_path / "dump.jsonl"

    _run(repo, tmp_path, FAKE_KIMI_DUMP=str(dump))
    probe = json.loads(dump.read_text(encoding="utf-8").splitlines()[0])
    front = yaml.safe_load(probe["agent_file"].split("---\n")[1])

    assert (front["tools"], front["disallowedTools"], probe["skills"]) == (
        ["Read", "Grep", "Glob"], ["Write", "Edit", "Bash"], [])
    assert os.path.realpath(probe["cwd"]) != os.path.realpath(repo)


def test_run_kimi_probe_that_writes_the_tree_spends_no_round(repo, tmp_path):
    """The `before` fingerprint is taken BEFORE the probe, so a probe call
    that wrote into the repository is seen -- and refused before any round is
    reserved, with EXIT_PROBE_CHANGED (round 4), never the exit 2 that walks
    on to the next provider."""
    result, review = _run(repo, tmp_path, FAKE_KIMI_PROBE_WRITE=str(repo / "seed.txt"))

    assert (result.returncode, review) == (review_run.EXIT_PROBE_CHANGED, None)
    assert "seed.txt" in result.stderr
    assert rl.status(str(repo), "T1")["rounds"] == []


# --- round 1 NITs ------------------------------------------------------------------


def test_run_kimi_stream_error_is_redacted_in_the_reasons(repo, tmp_path):
    result, review = _run(repo, tmp_path, mode="turnfail-secret")

    assert review["verdict"] == "INCOMPLETE"
    assert "eyJzdWIiOi" not in json.dumps(review["reasons"]) + result.stdout


@pytest.mark.parametrize("model,alias", [("", "kimi-code/kimi-for-coding"),
                                         ("k3", "kimi-code/k3")])
def test_run_kimi_records_the_alias_it_launched(repo, tmp_path, model, alias):
    _result, review = _run(repo, tmp_path, model=model)

    assert (review["model"], review["model_launched"]) == (model or None, alias)


def test_run_kimi_with_the_budget_spent_spends_no_probe_request(repo, tmp_path):
    for _ in range(rl.BUDGET):
        rl.reserve(str(repo), "T1", "kimi", "k3")
    dump = tmp_path / "dump.jsonl"

    result, _review = _run(repo, tmp_path, FAKE_KIMI_DUMP=str(dump))

    assert (result.returncode, dump.exists()) == (4, False)


def test_run_kimi_with_no_round_in_the_status_is_refused_before_reserve(
        repo, tmp_path, monkeypatch, capsys):
    """Round 4 FIX 5 (review_run.py:896): the unlocked status said no round was
    left, yet `reserve` would have granted one (a successor plan landed in
    between), and a failing probe then spent that round. A Kimi round is never
    reserved unprobed: the status refuses first, and nothing is reserved."""
    scratch, work = tmp_path / "scratch", tmp_path / "work"
    _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    dump = tmp_path / "dump.jsonl"
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))
    monkeypatch.setenv("FAKE_KIMI_PROBE", "quota:exceeded_current_quota_error")
    monkeypatch.setenv("FAKE_KIMI_DUMP", str(dump))
    real_status = rl.status
    monkeypatch.setattr(review_run.review_ledger, "status",
                        lambda *_a: {"state": rl.NEEDS_REPLAN, "rounds_left": 0})

    code = review_run.main(["--root", str(repo), "--ticket", "T1", "--scratch", str(scratch),
                            "--provider", "kimi", "--model", "k3", "--work-dir", str(work)])
    err = capsys.readouterr().err

    assert (code, real_status(str(repo), "T1")["rounds"], dump.exists(),
            (work / "review.json").exists()) == (review_run.EXIT_REFUSED, [], False, False)
    assert "no round left per the ledger's status" in err


def test_run_kimi_probes_before_it_reserves(repo, tmp_path, monkeypatch, capsys):
    """Must-allow for FIX 5: with a round available the probe runs BEFORE
    `reserve`, and an `ok` probe still launches the review."""
    scratch, work = tmp_path / "scratch", tmp_path / "work"
    _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    dump = tmp_path / "dump.jsonl"
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))
    monkeypatch.setenv("FAKE_KIMI_DUMP", str(dump))
    real, calls_at_reserve = review_run.review_ledger.reserve, []

    def reserve(*args, **kwargs):
        calls_at_reserve.append(len(dump.read_text(encoding="utf-8").splitlines())
                                if dump.exists() else 0)
        return real(*args, **kwargs)

    monkeypatch.setattr(review_run.review_ledger, "reserve", reserve)

    code = review_run.main(["--root", str(repo), "--ticket", "T1", "--scratch", str(scratch),
                            "--provider", "kimi", "--model", "k3", "--work-dir", str(work)])
    capsys.readouterr()

    assert (code, calls_at_reserve, len(dump.read_text(encoding="utf-8").splitlines())) == (
        review_run.EXIT_CLEAN, [1], 2)



# --- successor 2026-09-30 (1): the Kimi probe, then main's #264 preflight, then reserve -


def _gated(repo):
    """A tracked `.crew/verify.json` and no clean pass recorded, so
    review_gate reads the tree UNVERIFIED: the verify gate has not passed it."""
    (repo / ".crew").mkdir(exist_ok=True)
    (repo / ".crew" / "verify.json").write_text('{"rules": []}\n', encoding="utf-8")
    git(repo, "add", ".crew/verify.json")
    git(repo, "commit", "-qm", "verify map")
    return repo


def test_run_kimi_probes_before_the_gate_preflight(repo, tmp_path):
    """Must-block: the order is the Kimi probe, then the gate, as Codex's
    `--probe` runs before its round. A rate-limited Kimi on a tree the gate
    has not passed is skipped (exit 2, walk to the next provider), not
    refused as unverified (5), which would stop the walk for every provider."""
    dump = tmp_path / "dump.jsonl"
    _gated(repo)

    result, review = _run(repo, tmp_path, probe="quota:exceeded_current_quota_error",
                          FAKE_KIMI_DUMP=str(dump))

    assert (result.returncode, "rate-limited" in result.stderr, review) == (2, True, None), \
        result.stderr
    assert (len(dump.read_text(encoding="utf-8").splitlines()),
            rl.status(str(repo), "T1")["rounds"]) == (1, [])


def test_run_kimi_an_ok_probe_on_an_unverified_tree_reserves_nothing(repo, tmp_path):
    """Must-allow: the probe answers ok, then the gate refuses (5) with no
    round reserved and no review call."""
    dump = tmp_path / "dump.jsonl"
    _gated(repo)

    result, review = _run(repo, tmp_path, FAKE_KIMI_DUMP=str(dump))

    assert (result.returncode, review, len(dump.read_text(encoding="utf-8").splitlines()),
            rl.status(str(repo), "T1")["rounds"]) == (review_run.EXIT_UNVERIFIED, None, 1, []), \
        result.stderr


def test_run_kimi_an_ok_probe_with_allow_unverified_launches(repo, tmp_path):
    """Must-allow: `--allow-unverified` reviews the unverified tree, and
    review.json records the override."""
    _gated(repo)

    result, review = _run(repo, tmp_path, args=("--allow-unverified",))

    assert (result.returncode, review["verdict"], review["gate"]["overridden"]) == (
        review_run.EXIT_CLEAN, "CLEAN", True), result.stderr


# --- round 2 FIX review_run.py:301: graph.out is resolved before the review -----


def _crew_repo(repo, crew_json=None):
    """`.crew/config.json` gitignored and present, `.crew/verify.json` tracked
    -- the shape of this repository -- and optionally a committed crew.json."""
    (repo / ".gitignore").write_text(".crew/config.json\n", encoding="utf-8")
    (repo / ".crew").mkdir()
    (repo / ".crew" / "config.json").write_text('{"a": 1}\n', encoding="utf-8")
    (repo / ".crew" / "verify.json").write_text('{"rules": []}\n', encoding="utf-8")
    if crew_json is not None:
        (repo / ".crew" / "crew.json").write_text(crew_json, encoding="utf-8")
    git(repo, "add", ".gitignore", ".crew")
    git(repo, "commit", "-qm", "crew")
    return repo


def test_run_kimi_a_reviewer_that_moves_graph_out_is_incomplete(repo, tmp_path):
    """Round 2: graph.out was read AFTER the review, from the tree the reviewer
    could write, so writing `.crew/crew.json` = {"graph":{"out":"<dir>"}}
    excused every other write under that directory. Since round 4 `.crew`
    itself can no longer be graph.out, so the reviewer here moves it to `gen`."""
    _crew_repo(repo)

    result, review = _run(repo, tmp_path, args=("--allow-unverified",), FAKE_KIMI_PUT=json.dumps({
        ".crew/crew.json": '{"graph": {"out": "gen"}}\n',
        ".crew/config.json": '{"a": 2}\n',
        "gen/fix.py": "FIXED = True\n"}))

    assert (result.returncode, review["verdict"]) == (3, "INCOMPLETE")
    reason = next(r for r in review["reasons"] if "working tree changed" in r)
    assert [p for p in (".crew/crew.json", ".crew/config.json", "gen/fix.py")
            if p not in reason] == []


@pytest.mark.parametrize("name", ["config.json", "crew.json"])
def test_run_kimi_a_crew_config_write_counts_even_under_graph_out(repo, name):
    """A reviewer that writes crew config is itself a change, even under a
    graph.out that contains `.crew/`. `graph_out` refuses such a directory
    since round 4, so this holds `reviewer_changes` to it directly."""
    _crew_repo(repo, crew_json='{"graph": {"out": ".crew"}}\n')
    before = review_run.tree_fingerprint(str(repo))
    (repo / ".crew" / name).write_text('{"b": 1}\n', encoding="utf-8")

    changed, _set_aside = review_run.reviewer_changes(
        before, review_run.tree_fingerprint(str(repo)), ".crew")

    assert f".crew/{name}" in changed


def test_run_kimi_graph_out_is_resolved_once_before_the_probe(repo, tmp_path, monkeypatch,
                                                              capsys):
    scratch, work = tmp_path / "scratch", tmp_path / "work"
    _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))
    real, resolved = review_run.graph_out, []
    monkeypatch.setattr(review_run, "graph_out",
                        lambda root: resolved.append(root) or real(root))

    review_run.main(["--root", str(repo), "--ticket", "T1", "--scratch", str(scratch),
                     "--provider", "kimi", "--model", "k3", "--work-dir", str(work)])
    capsys.readouterr()

    assert resolved == [str(repo)]


# --- round 2 FIX review_run.py:623: no "before" fingerprint, nothing spent -------


def _env_repo(repo):
    (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
    (repo / ".env").write_text("TOKEN=placeholder\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "env")
    return repo


def test_run_kimi_unreadable_file_spends_no_probe_and_no_round(repo, tmp_path, monkeypatch,
                                                               capsys):
    """A "before" fingerprint that could not be taken already decides the
    round (INCOMPLETE), so the probe request and the reservation are both
    waste - round 2 measured one root-owned `.env` spending every round."""
    _env_repo(repo)
    scratch, work, dump = tmp_path / "scratch", tmp_path / "work", tmp_path / "dump.jsonl"
    _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))
    monkeypatch.setenv("FAKE_KIMI_DUMP", str(dump))
    real = review_run._path_digest  # pylint: disable=protected-access
    monkeypatch.setattr(review_run, "_path_digest",
                        lambda p, *a: None if os.path.basename(p) == ".env" else real(p, *a))

    code = review_run.main(["--root", str(repo), "--ticket", "T1", "--scratch", str(scratch),
                            "--provider", "kimi", "--model", "k3", "--work-dir", str(work)])
    err = capsys.readouterr().err

    assert (code, dump.exists(), rl.status(str(repo), "T1")["rounds"]) == (2, False, [])
    assert "unknown - cannot fingerprint the tree" in err and ".env" in err


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0,
                    reason="root reads a mode-000 file, and NTFS has no mode bits: the "
                           "file is not unreadable there")
def test_run_kimi_mode_000_ignored_file_spends_no_round(repo, tmp_path):
    _env_repo(repo)
    os.chmod(repo / ".env", 0)
    dump = tmp_path / "dump.jsonl"
    try:
        result, review = _run(repo, tmp_path, FAKE_KIMI_DUMP=str(dump))
    finally:
        os.chmod(repo / ".env", 0o600)

    assert (result.returncode, review, dump.exists()) == (2, None, False)
    assert rl.status(str(repo), "T1")["rounds"] == []


# --- round 2 FIX review_run.py:221, round 3 FIX :127 and NIT :360: what is set aside


def test_set_aside_names_are_the_fixed_tuples():
    assert (review_run.IDE_DIRS, review_run.CREW_LOGS, review_run.CREW_MARKERS) == (
        (".idea", ".vscode"), (".crew/guard.log", ".crew/.autoclear.log"),
        (".crew/.handoff-requested", ".crew/.autoclear-sent"))


def _ignore_repo(repo, lines=(".crew/*", ".idea/", ".vscode/", "__pycache__/", ".pytest_cache/",
                              ".ruff_cache/", ".mypy_cache/", "node_modules/", ".env",
                              ".coverage", "*.swp")):
    (repo / ".gitignore").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (repo / ".env").write_text("TOKEN=placeholder\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ignore")
    return repo


_NOT_THE_REVIEWERS = (".crew/guard.log", ".crew/.autoclear.log",
                      ".crew/.handoff-requested", ".crew/.handoff-requested-a1b2",
                      ".crew/.autoclear-sent-a1b2", ".idea/workspace.xml",
                      ".vscode/settings.json", "sub/.idea/misc.xml")


def test_run_kimi_crew_hook_logs_and_ide_files_are_not_the_reviewers(repo, tmp_path):
    """Round 3: crew's own hooks (guard.log, the auto-clear log and markers) and
    an IDE write ignored files mid-review, and each one spent the round."""
    _ignore_repo(repo)

    result, review = _run(repo, tmp_path, FAKE_KIMI_WRITES=",".join(_NOT_THE_REVIEWERS))

    assert (result.returncode, review["verdict"]) == (0, "CLEAN"), review["reasons"]
    assert [p for p in _NOT_THE_REVIEWERS if p not in result.stderr] == []


@pytest.mark.parametrize("path", [
    "pkg/__pycache__/m.cpython-314.pyc", ".pytest_cache/v/cache/lastfailed", ".ruff_cache/0.6/abc",
    "sub/.mypy_cache/3.12/m.json", "node_modules/.cache/babel/x.json",
    ".crew/.verify-verified-at", ".crew/.verify-gate.fingerprint",
    ".crew/.verify-gate.record.json", ".crew/.verify-gate.timings.json", ".crew/.scope-base",
    ".crew/guard.log.1", ".crew/.handoff-requestedX", ".crew/.handoff-requested-a/b",
    ".crew/config.json", ".env", ".coverage", ".seed.txt.swp", "x.idea/y", ".idea"])
def test_run_kimi_a_cache_or_gate_input_write_still_counts(repo, tmp_path, path):
    """Round 3 NIT :360: CPython runs a `__pycache__` .pyc whose header matches
    its source, so a write there changes what the tests execute. Every tool
    cache has that shape (a cached verdict or cached output a later run trusts),
    and so does every crew file a gate reads -- the verify marker above all."""
    _ignore_repo(repo)

    result, review = _run(repo, tmp_path, FAKE_KIMI_WRITES=path)

    assert (result.returncode, review["verdict"]) == (3, "INCOMPLETE")
    assert any(path in r for r in review["reasons"] if "working tree changed" in r)


def test_run_kimi_an_ide_path_that_is_not_ignored_still_counts(repo, tmp_path):
    """The exemption is for IGNORED paths: an untracked, non-ignored file under
    `.idea/` is a reviewer write like any other."""
    _ignore_repo(repo, lines=(".env",))

    result, review = _run(repo, tmp_path, FAKE_KIMI_WRITES=".idea/workspace.xml")

    assert (result.returncode, review["verdict"]) == (3, "INCOMPLETE")


def test_a_rewrite_with_the_same_content_is_no_change(repo):
    """The verify gate rewrites `.crew/.verify-verified-at` on every clean Stop
    (verify-gate.sh:122); at an unchanged HEAD it writes the same sha, and the
    fingerprint hashes CONTENT, so that rewrite is not a change."""
    _ignore_repo(repo)
    marker = repo / ".crew" / ".verify-verified-at"
    marker.parent.mkdir()
    marker.write_text(git(repo, "rev-parse", "HEAD") + "\n", encoding="utf-8")
    before = review_run.tree_fingerprint(str(repo))

    marker.write_text(git(repo, "rev-parse", "HEAD") + "\n", encoding="utf-8")

    assert review_run.tree_fingerprint(str(repo)) == before


# --- round 3 BLOCK review_run.py:317: "ignored THROUGHOUT" has a failing control --


@pytest.mark.parametrize("rel", [".idea/workspace.xml", ".crew/guard.log"])
@pytest.mark.parametrize("now_ignored", [True, False])
def test_a_set_aside_path_whose_ignore_state_flipped_still_counts(repo, rel, now_ignored):
    """A reviewer that adds a path to `.git/info/exclude` (which the fingerprint
    does not hash) and then rewrites it moves it from `??` to `!!`; the reverse
    edit moves it from `!!` to `??`. Neither state held throughout."""
    target, exclude = repo / rel, repo / ".git" / "info" / "exclude"
    target.parent.mkdir(parents=True, exist_ok=True)
    exclude.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("before\n", encoding="utf-8")
    exclude.write_text("" if now_ignored else rel + "\n", encoding="utf-8")
    before = review_run.tree_fingerprint(str(repo))

    exclude.write_text(rel + "\n" if now_ignored else "", encoding="utf-8")
    target.write_text("after\n", encoding="utf-8")

    assert review_run.reviewer_changes(before, review_run.tree_fingerprint(str(repo)),
                                       None) == ([rel], [])


@pytest.mark.parametrize("rel,kept", [
    ("pkg/.idea/x", True), (".vscode/a/b.json", True), (".idea", False), ("my.idea/x", False),
    (".idea-old/x", False), (".crew/guard.log", True), ("sub/.crew/guard.log", False),
    (".crew/.autoclear-sent", True), (".crew/.autoclear-sent-k", True),
    (".crew/.autoclear-sent-k/x", False), (".crew/.autoclear-sentk", False),
    ("pkg/__pycache__/m.pyc", False),
])
def test_set_aside_matches_by_whole_segment_and_whole_name(rel, kept):
    assert review_run._not_a_check_input(rel) is kept  # pylint: disable=protected-access


# --- round 3 FIX review_run.py:246: every tracked file is hashed ------------------


_OLD_NS = 1_600_000_000_000_000_000


def _old_mtime(repo):
    """seed.txt given a 2020 mtime and re-added, so the index records it."""
    os.utime(repo / "seed.txt", ns=(_OLD_NS, _OLD_NS))
    git(repo, "add", "seed.txt")


def _index_flag(flag):
    def hide(repo):
        git(repo, "update-index", flag, "seed.txt")
        (repo / "seed.txt").write_text("FIXED\n", encoding="utf-8")
    return hide


def _stat_config(key, value):
    def hide(repo):
        git(repo, "config", key, value)
        size = (repo / "seed.txt").stat().st_size
        (repo / "seed.txt").write_text("X" * (size - 1) + "\n", encoding="utf-8")
        os.utime(repo / "seed.txt", ns=(_OLD_NS, _OLD_NS))
    return hide


@pytest.mark.parametrize("hide", [_index_flag("--skip-worktree"),
                                  _index_flag("--assume-unchanged"),
                                  _stat_config("core.trustctime", "false"),
                                  _stat_config("core.checkStat", "minimal")],
                         ids=["skip-worktree", "assume-unchanged", "trustctime", "checkStat"])
def test_tree_fingerprint_sees_an_edit_git_status_does_not_report(repo, hide):
    """Round 3: an index flag hides a tracked file's edit from `git status`,
    and so (measured) does a same-size rewrite that restores the mtime once
    `.git/config` -- which the fingerprint does not hash -- stops git trusting
    ctime. Hashing every tracked file's contents does not ask git."""
    _old_mtime(repo)
    before = review_run.tree_fingerprint(str(repo))

    hide(repo)

    assert review_run.reviewer_changes(before, review_run.tree_fingerprint(str(repo)),
                                       None)[0] == ["seed.txt"]


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
def test_tree_fingerprint_sees_an_edit_under_a_flag_set_before_the_review(repo, flag):
    git(repo, "update-index", flag, "seed.txt")
    before = review_run.tree_fingerprint(str(repo))

    (repo / "seed.txt").write_text("FIXED\n", encoding="utf-8")

    assert review_run.reviewer_changes(before, review_run.tree_fingerprint(str(repo)),
                                       None)[0] == ["seed.txt"]


# --- round 3 FIX review_run.py:194: a nested repository is hashed, not "dir" -------


def _nested(repo, where):
    inner = init_repo(repo / "vendor" / "lib")
    if where == "ignored":
        (repo / ".gitignore").write_text("vendor/\n", encoding="utf-8")
        git(repo, "add", ".gitignore")
        git(repo, "commit", "-qm", "ignore vendor")
    return inner


def _submodule(repo, tmp_path, ignore_all=False):
    src = init_repo(tmp_path / "src")
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(src), "lib")
    git(repo, "commit", "-qm", "submodule")
    if ignore_all:
        git(repo, "config", "submodule.lib.ignore", "all")
    return repo / "lib"


@pytest.mark.parametrize("where", ["untracked", "ignored"])
@pytest.mark.parametrize("dirty_before", [False, True])
def test_tree_fingerprint_sees_an_edit_inside_a_nested_repository(repo, where, dirty_before):
    inner = _nested(repo, where)
    if dirty_before:
        (inner / "seed.txt").write_text("dirty\n", encoding="utf-8")
    before = review_run.tree_fingerprint(str(repo))

    (inner / "seed.txt").write_text("FIXED\n", encoding="utf-8")

    assert review_run.reviewer_changes(before, review_run.tree_fingerprint(str(repo)),
                                       None)[0] == ["vendor/lib"]


@pytest.mark.parametrize("ignore_all", [False, True])
@pytest.mark.parametrize("dirty_before", [False, True])
def test_tree_fingerprint_sees_an_edit_inside_a_submodule(repo, tmp_path, ignore_all,
                                                          dirty_before):
    """A dirty submodule stayed ` M lib` / `dir` whatever changed inside it;
    `submodule.<name>.ignore=all` in `.git/config` hides it from status."""
    inner = _submodule(repo, tmp_path, ignore_all)
    if dirty_before:
        (inner / "seed.txt").write_text("dirty\n", encoding="utf-8")
    before = review_run.tree_fingerprint(str(repo))

    (inner / "seed.txt").write_text("FIXED\n", encoding="utf-8")

    assert review_run.reviewer_changes(before, review_run.tree_fingerprint(str(repo)),
                                       None)[0] == ["lib"]


def test_tree_fingerprint_of_a_nested_repository_with_no_commit(repo):
    inner = repo / "scratch-clone"
    inner.mkdir()
    git(inner, "init", "-q")
    (inner / "a.txt").write_text("a\n", encoding="utf-8")
    before = review_run.tree_fingerprint(str(repo))

    (inner / "a.txt").write_text("FIXED\n", encoding="utf-8")

    assert before is not None
    assert review_run.reviewer_changes(before, review_run.tree_fingerprint(str(repo)),
                                       None)[0] == ["scratch-clone"]


def test_tree_fingerprint_sees_a_write_into_an_uninitialised_submodule(repo, tmp_path):
    """Neighbour of the nested-repository FIX, measured: after `git submodule
    deinit`, a file written into the empty `lib/` is listed by no `git status`
    mode. A directory is walked, never hashed as a constant."""
    _submodule(repo, tmp_path)
    git(repo, "submodule", "deinit", "-q", "-f", "lib")
    before = review_run.tree_fingerprint(str(repo))

    (repo / "lib" / "conftest.py").write_text("FIXED = True\n", encoding="utf-8")

    assert review_run.reviewer_changes(before, review_run.tree_fingerprint(str(repo)),
                                       None)[0] == ["lib"]


def test_tree_fingerprint_a_broken_nested_git_file_is_walked_as_plain_files(repo):
    """git lists a directory whose `.git` names no repository file by file;
    those files are hashed like any untracked file (control)."""
    inner = repo / "vendor" / "broken"
    inner.mkdir(parents=True)
    (inner / ".git").write_text("gitdir: /nonexistent/crew-test\n", encoding="utf-8")
    (inner / "a.txt").write_text("a\n", encoding="utf-8")
    before = review_run.tree_fingerprint(str(repo))

    (inner / "a.txt").write_text("FIXED\n", encoding="utf-8")

    assert review_run.reviewer_changes(before, review_run.tree_fingerprint(str(repo)),
                                       None)[0] == ["vendor/broken/a.txt"]


# --- round 3 NIT review_run.py:250: a worktree rename --------------------------------


def test_tree_fingerprint_reads_a_worktree_rename_as_two_paths(repo):
    """`git add -N` on a moved file gave ` R`, and its source path was parsed
    as an entry of its own: a key `.txt` stat'ing a truncated path."""
    (repo / "seed.txt").rename(repo / "moved.txt")
    git(repo, "add", "-N", "moved.txt")

    snapshot = review_run.tree_fingerprint(str(repo))

    assert sorted(k for k in snapshot
                  if k not in (review_run.HEAD_KEY, review_run.INDEX_KEY)) == [
        "change.txt", "moved.txt", "seed.txt"]
    assert snapshot["seed.txt"].endswith(" missing")


# --- round 3 NIT review_run.py:628: a probe fingerprint that failed ----------------


def test_run_kimi_unfingerprintable_tree_after_the_probe_spends_no_round(repo, tmp_path,
                                                                        monkeypatch, capsys):
    scratch, work = tmp_path / "scratch", tmp_path / "work"
    _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))
    real, taken = review_run.tree_fingerprint, []

    def fingerprint(root, problems=None):
        taken.append(root)
        return real(root, problems) if len(taken) == 1 else None

    monkeypatch.setattr(review_run, "tree_fingerprint", fingerprint)

    code = review_run.main(["--root", str(repo), "--ticket", "T1", "--scratch", str(scratch),
                            "--provider", "kimi", "--model", "k3", "--work-dir", str(work)])
    err = capsys.readouterr().err

    # Must-block (group review of L-0527): could-not-tell stops like a change
    # (exit 8); exit 2 would walk on to the next provider with the old bundle.
    assert (code, (work / "review.json").exists()) == (review_run.EXIT_PROBE_CHANGED, False)
    assert rl.status(str(repo), "T1")["rounds"] == []
    assert "could not be fingerprinted after the probe" in err
    assert "do not walk to the next provider" in err


# --- round 3 NIT review_run.py:643: a process the reviewer left running ------------


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups; see review_run's NOT SEEN")
@pytest.mark.parametrize("knob", ["FAKE_KIMI_LATE", "FAKE_KIMI_PROBE_LATE"])
def test_run_kimi_a_process_left_running_cannot_write_after_the_check(repo, tmp_path, knob):
    """A background process the review (or probe) call started wrote the tree
    a moment after the leader exited -- after the fingerprint was taken, so
    the round read CLEAN and the write landed unreviewed."""
    seed = (repo / "seed.txt").read_text(encoding="utf-8")

    result, review = _run(repo, tmp_path, **{knob: str(repo / "seed.txt")})
    time.sleep(LATE_WRITE_S + 1.5)

    assert (repo / "seed.txt").read_text(encoding="utf-8") == seed
    assert (result.returncode, review["verdict"]) == (0, "CLEAN"), review["reasons"]


def test_a_git_dir_that_is_not_its_own_repository_is_could_not_tell(repo):
    """A `.git` git does not accept (here an empty directory) makes git inside
    it walk UP to the parent: that subtree must never be fingerprinted as if it
    were a repository of its own. Driven through `_entry_digest` directly,
    because a top-level `git status` over such a submodule already fails."""
    (repo / "d" / ".git").mkdir(parents=True)
    (repo / "d" / "a.txt").write_text("a\n", encoding="utf-8")
    problems = []

    assert review_run._entry_digest(str(repo), "d", problems, 0) is None  # pylint: disable=protected-access
    assert any(p.startswith("d holds a .git") for p in problems), problems


def test_tree_fingerprint_nested_deeper_than_the_cap_is_none(repo):
    where = repo
    for _ in range(review_run.NESTED_DEPTH + 1):
        where = where / "n"
        where.mkdir()
        git(where, "init", "-q")
        (where / "a.txt").write_text("a\n", encoding="utf-8")
    problems = []

    assert review_run.tree_fingerprint(str(repo), problems) is None
    assert any("nested more than" in p for p in problems), problems


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="reads /proc")
def test_group_alive_ignores_a_zombie_and_sees_a_live_member():
    """A killed member stays a zombie until something reaps it, and a zombie
    still answers signal 0: it must not read as a survivor."""
    live = subprocess.Popen(["sleep", "30"], start_new_session=True)  # pylint: disable=consider-using-with
    dead = subprocess.Popen(["true"], start_new_session=True)  # pylint: disable=consider-using-with
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with open(f"/proc/{dead.pid}/stat", encoding="ascii") as fh:
                if fh.read().rsplit(")", 1)[1].split()[0] == "Z":
                    break
            time.sleep(0.05)

        assert (review_run._group_alive(live.pid),  # pylint: disable=protected-access
                review_run._group_alive(dead.pid)) == (True, False)  # pylint: disable=protected-access
    finally:
        live.kill()
        live.wait()
        dead.wait()


@pytest.mark.skipif(os.name == "nt", reason="no process group is probed on Windows")
def test_stop_survivors_that_will_not_die_is_could_not_tell(monkeypatch):
    monkeypatch.setattr(review_run, "_group_alive", lambda _pgid: True)
    monkeypatch.setattr(review_run.os, "killpg", lambda *_a: None)
    monkeypatch.setattr(review_run, "POST_KILL_TIMEOUT", 0.2)

    assert review_run.stop_survivors([12345]) == (True, review_run.KIMI_SURVIVOR_UNKNOWN)


def _main_with_survivor_unknown(repo, tmp_path, monkeypatch, capsys):
    scratch, work = tmp_path / "scratch", tmp_path / "work"
    _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))
    calls = []

    def stop(started):
        calls.append(started)
        return (True, review_run.KIMI_SURVIVOR_UNKNOWN) if len(calls) == 3 else (False, None)

    monkeypatch.setattr(review_run, "stop_survivors", stop)
    code = review_run.main(["--root", str(repo), "--ticket", "T1", "--scratch", str(scratch),
                            "--provider", "kimi", "--model", "k3", "--work-dir", str(work)])
    capsys.readouterr()
    review_path = work / "review.json"
    return code, json.loads(review_path.read_text(encoding="utf-8")) \
        if review_path.exists() else None


def test_run_kimi_a_review_survivor_that_will_not_die_is_incomplete(repo, tmp_path, monkeypatch,
                                                                   capsys):
    code, review = _main_with_survivor_unknown(repo, tmp_path, monkeypatch, capsys)

    assert (code, review["verdict"]) == (3, "INCOMPLETE")
    assert review_run.KIMI_SURVIVOR_UNKNOWN in review["reasons"]


def test_run_kimi_a_probe_survivor_that_will_not_die_spends_no_round(repo, tmp_path,
                                                                    monkeypatch, capsys):
    monkeypatch.setattr(review_run, "stop_survivors",
                        lambda _started: (True, review_run.KIMI_SURVIVOR_UNKNOWN))
    scratch, work = tmp_path / "scratch", tmp_path / "work"
    _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))

    code = review_run.main(["--root", str(repo), "--ticket", "T1", "--scratch", str(scratch),
                            "--provider", "kimi", "--model", "k3", "--work-dir", str(work)])
    err = capsys.readouterr().err

    # Must-block (group review of #540): spends no round AND stops (exit 8),
    # since the process may still write; exit 2 would walk on to the next
    # provider with the bundle already built.
    assert (code, rl.status(str(repo), "T1")["rounds"]) == (review_run.EXIT_PROBE_CHANGED, [])
    assert "kimi probe: unknown" in err
    assert "do not walk to the next provider" in err


def _kimi_main_timing_out(repo, tmp_path, monkeypatch, capsys, timeout_call):
    """review_run.main for kimi where launch call `timeout_call` (1 = the version,
    2 = the probe, 3 = the review) times out and stop_survivors cannot stop what it
    left; every other call is real."""
    scratch, work = tmp_path / "scratch", tmp_path / "work"
    _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))
    real, calls = review_run.launch, []

    def launch(*args, **kwargs):
        calls.append(1)
        done = real(*args, **kwargs)
        return ("", "", None, True) if len(calls) == timeout_call else done

    monkeypatch.setattr(review_run, "launch", launch)
    monkeypatch.setattr(review_run, "stop_survivors", lambda _started: (
        (False, review_run.KIMI_SURVIVOR_UNKNOWN) if len(calls) == timeout_call
        else (False, None)))
    code = review_run.main(["--root", str(repo), "--ticket", "T1", "--scratch", str(scratch),
                            "--provider", "kimi", "--model", "k3", "--work-dir", str(work)])
    review_path = work / "review.json"
    return code, capsys.readouterr().err, json.loads(review_path.read_text(encoding="utf-8")) \
        if review_path.exists() else None


def test_run_kimi_a_timed_out_probe_with_an_unstoppable_survivor_stops(repo, tmp_path,
                                                                      monkeypatch, capsys):
    """Must-block (group review r3 of #540): a timed-out probe is checked for
    survivors too; one that cannot be stopped exits 8, never 2."""
    code, err, review = _kimi_main_timing_out(repo, tmp_path, monkeypatch, capsys, 2)

    assert (code, review, rl.status(str(repo), "T1")["rounds"]) == (
        review_run.EXIT_PROBE_CHANGED, None, []), err
    assert "do not walk to the next provider" in err


def test_run_kimi_a_timed_out_review_is_checked_for_survivors(repo, tmp_path, monkeypatch,
                                                              capsys):
    """Must-block (group review r3): a timed-out review round still asks
    stop_survivors; one it cannot stop is a reason on the INCOMPLETE round."""
    code, err, review = _kimi_main_timing_out(repo, tmp_path, monkeypatch, capsys, 3)

    assert (code, review["verdict"]) == (3, "INCOMPLETE"), err
    assert review_run.KIMI_SURVIVOR_UNKNOWN in review["reasons"]


# --- review round 4 (T-0028) ---------------------------------------------------------
# One must-block and one must-allow case per FIX; sabotage_kimi.py turns each
# must-block case red.

_POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, FIFOs and "
                                                         "':' in file names")


def _symlink_or_skip(target, link):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create a symlink here: {exc}")


# FIX 1 (review_run.py:459): graph.out is never a directory that holds checks.


def test_run_kimi_a_crew_graph_out_sets_nothing_aside(repo, tmp_path):
    """graph.out configured as `.crew` BEFORE the round: a rewrite of the
    tracked `.crew/verify.json` was set aside as a graph rebuild."""
    _crew_repo(repo, crew_json='{"graph": {"out": ".crew"}}\n')

    result, review = _run(repo, tmp_path, args=("--allow-unverified",), FAKE_KIMI_PUT=json.dumps({
        ".crew/verify.json": '{"rules": ["weakened"]}\n'}))

    assert (result.returncode, review["verdict"]) == (3, "INCOMPLETE")
    assert any(".crew/verify.json" in r for r in review["reasons"])


def _graph_config(repo, value, tracked=(), untracked=()):
    """graph.out set in an ignored `.crew/config.json`, as in this repository,
    so `.crew/` holds no tracked file unless `tracked` puts one there."""
    (repo / ".gitignore").write_text(".crew/config.json\n", encoding="utf-8")
    (repo / ".crew").mkdir(exist_ok=True)
    (repo / ".crew" / "config.json").write_text(json.dumps({"graph": {"out": value}}) + "\n",
                                                encoding="utf-8")
    for rel in tracked:
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
    git(repo, "add", ".gitignore", ".crew", *tracked)
    git(repo, "commit", "-qm", "graph config")
    for rel in untracked:
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")


@pytest.mark.parametrize("value,tracked,untracked", [
    (".crew", (), ()),
    (".crew/graph", (), (".crew/graph/graph.json",)),
    ("pkg", ("pkg/graph.json",), ("pkg/sub/.crew/config.json",)),
    ("gen", ("gen/graph.json", "gen/app.py"), ()),
], ids=["is-crew", "under-crew", "contains-crew", "holds-a-tracked-file"])
def test_graph_out_that_could_hold_a_check_input_is_none(repo, value, tracked, untracked):
    _graph_config(repo, value, tracked, untracked)

    assert review_run.graph_out(str(repo)) is None


@pytest.mark.parametrize("value,tracked", [
    ("graphify-out", ("graphify-out/graph.json", "graphify-out/GRAPH_REPORT.md")),
    ("docs/graph", ("docs/graph/graph.json",)),
    ("graphify-out", ()),
], ids=["default-with-both-tracked", "configured", "default-empty"])
def test_graph_out_that_holds_only_the_graph_is_set_aside(repo, value, tracked):
    _graph_config(repo, value, tracked, ("graphify-out/cache/x", "docs/graph/cache/x"))

    assert review_run.graph_out(str(repo)) == value


def test_run_kimi_a_crew_graph_out_with_nothing_tracked_in_it_sets_nothing_aside(repo,
                                                                                tmp_path):
    """The `.crew` branch alone: an ignored `.crew/config.json` names `.crew`,
    no file under it is tracked, and the reviewer forges a gate input."""
    _graph_config(repo, ".crew")

    result, review = _run(repo, tmp_path, FAKE_KIMI_WRITES=".crew/.verify-verified-at")

    assert (result.returncode, review["verdict"]) == (3, "INCOMPLETE")
    assert any(".crew/.verify-verified-at" in r for r in review["reasons"])


def test_run_kimi_default_graph_out_still_sets_its_cache_aside(repo, tmp_path):
    _graph_repo(repo)

    result, review = _run(repo, tmp_path, FAKE_KIMI_WRITES="graphify-out/graph.json,"
                                                           "graphify-out/cache/x")

    assert (result.returncode, review["verdict"]) == (0, "CLEAN"), review["reasons"]


# FIX 2 (review_run.py:221): a symlink is digested with its target.


def test_run_kimi_an_edit_through_a_tracked_symlink_is_incomplete(repo, tmp_path):
    """Tracked `app.py` -> ignored `.vscode/app.py`: the link's own digest
    never moved, and the target is ignored IDE state, so the edit was set
    aside and the round read CLEAN."""
    (repo / ".gitignore").write_text(".vscode/\n", encoding="utf-8")
    (repo / ".vscode").mkdir()
    (repo / ".vscode" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    _symlink_or_skip(os.path.join(".vscode", "app.py"), repo / "app.py")
    git(repo, "add", ".gitignore", "app.py")
    git(repo, "commit", "-qm", "link")

    result, review = _run(repo, tmp_path, FAKE_KIMI_WRITES=".vscode/app.py")

    assert (result.returncode, review["verdict"]) == (3, "INCOMPLETE")
    reason = next(r for r in review["reasons"] if "working tree changed" in r)
    assert "app.py" in reason.replace(".vscode/app.py", "")


def test_tree_fingerprint_an_unchanged_symlink_and_target_compare_equal(repo):
    (repo / "target.txt").write_text("t\n", encoding="utf-8")
    (repo / "d").mkdir()
    (repo / "d" / "f.txt").write_text("f\n", encoding="utf-8")
    _symlink_or_skip("target.txt", repo / "file-link")
    _symlink_or_skip("d", repo / "dir-link")
    _symlink_or_skip("nowhere", repo / "dangling")

    before = review_run.tree_fingerprint(str(repo))

    assert before is not None and before == review_run.tree_fingerprint(str(repo))
    assert "missing" in before["dangling"]


def test_tree_fingerprint_sees_an_edit_through_a_directory_symlink(repo):
    (repo / "d").mkdir()
    (repo / "d" / "f.txt").write_text("f\n", encoding="utf-8")
    _symlink_or_skip("d", repo / "dir-link")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "dir link")
    before = review_run.tree_fingerprint(str(repo))

    (repo / "d" / "f.txt").write_text("FIXED\n", encoding="utf-8")

    assert "dir-link" in review_run.reviewer_changes(
        before, review_run.tree_fingerprint(str(repo)), None)[0]


def test_tree_fingerprint_a_link_to_a_directory_outside_the_repo_is_could_not_tell(
        repo, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    _symlink_or_skip(str(outside), repo / "out-link")
    problems = []

    assert review_run.tree_fingerprint(str(repo), problems) is None
    assert any("out-link" in p for p in problems), problems


# FIX 3 (review_run.py:334): the metadata keys cannot collide with a path.


@_POSIX_ONLY
def test_run_kimi_files_named_like_the_metadata_keys_are_hashed(repo, tmp_path):
    (repo / ":HEAD").write_text("h\n", encoding="utf-8")
    (repo / ":index").write_text("i\n", encoding="utf-8")
    git(repo, "add", ":(literal):HEAD", ":(literal):index")
    git(repo, "commit", "-qm", "odd names")

    result, review = _run(repo, tmp_path, FAKE_KIMI_PUT=json.dumps({
        ":HEAD": "FIXED\n", ":index": "FIXED\n"}))

    assert (result.returncode, review["verdict"]) == (3, "INCOMPLETE")
    reason = next(r for r in review["reasons"] if "working tree changed" in r)
    assert ":HEAD" in reason and ":index" in reason


def test_metadata_keys_hold_a_nul_no_git_path_can():
    assert (review_run.HEAD_KEY, review_run.INDEX_KEY) == ("\0HEAD", "\0index")


# FIX 4 (review_run.py:224): permission bits count.


@_POSIX_ONLY
def test_run_kimi_a_chmod_under_filemode_false_is_incomplete(repo, tmp_path):
    (repo / "run.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    os.chmod(repo / "run.sh", 0o644)
    git(repo, "config", "core.filemode", "false")
    git(repo, "add", "run.sh")
    git(repo, "commit", "-qm", "script")

    result, review = _run(repo, tmp_path, FAKE_KIMI_CHMOD="run.sh")

    assert (result.returncode, review["verdict"]) == (3, "INCOMPLETE")
    assert any("run.sh" in r for r in review["reasons"])


# FIX 6 (review_run.py:629): a PermissionError from killpg is could-not-tell.


@pytest.mark.skipif(os.name == "nt", reason="no process group is probed on Windows")
def test_stop_survivors_a_kill_refused_with_permission_error_is_could_not_tell(monkeypatch):
    def refuse(*_a):
        raise PermissionError("not ours")

    monkeypatch.setattr(review_run, "_group_alive", lambda _pgid: True)
    monkeypatch.setattr(review_run.os, "killpg", refuse)

    assert review_run.stop_survivors([12345]) == (False, review_run.KIMI_SURVIVOR_UNKNOWN)


@pytest.mark.skipif(os.name == "nt", reason="no process group is probed on Windows")
def test_stop_survivors_a_group_already_gone_is_nothing_left_running(monkeypatch):
    def gone(*_a):
        raise ProcessLookupError

    monkeypatch.setattr(review_run, "_group_alive", lambda _pgid: True)
    monkeypatch.setattr(review_run.os, "killpg", gone)

    assert review_run.stop_survivors([12345]) == (False, None)


@pytest.mark.parametrize("error,alive", [(PermissionError, True), (ProcessLookupError, False)])
def test_group_alive_without_proc_reads_a_permission_error_as_alive(monkeypatch, error, alive):
    real_isdir = os.path.isdir

    def killpg(*_a):
        raise error

    monkeypatch.setattr(review_run.os.path, "isdir",
                        lambda p: False if p == "/proc/self" else real_isdir(p))
    monkeypatch.setattr(review_run.os, "killpg", killpg, raising=False)

    assert review_run._group_alive(12345) is alive  # pylint: disable=protected-access


def _main_with_a_refused_kill(repo, tmp_path, monkeypatch, capsys, from_call):
    scratch, work = tmp_path / "scratch", tmp_path / "work"
    _bundle(repo, scratch)
    fakes = fake_kimi_bin(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))
    calls = []

    def alive(_pgid):
        calls.append(_pgid)
        return len(calls) >= from_call

    def refuse(*_a):
        raise PermissionError("not ours")

    monkeypatch.setattr(review_run, "_group_alive", alive)
    monkeypatch.setattr(review_run.os, "killpg", refuse)
    code = review_run.main(["--root", str(repo), "--ticket", "T1", "--scratch", str(scratch),
                            "--provider", "kimi", "--model", "k3", "--work-dir", str(work)])
    err = capsys.readouterr().err
    review_path = work / "review.json"
    return code, err, json.loads(review_path.read_text(encoding="utf-8")) \
        if review_path.exists() else None


@_POSIX_ONLY
def test_run_kimi_a_review_kill_refused_is_incomplete(repo, tmp_path, monkeypatch, capsys):
    code, _err, review = _main_with_a_refused_kill(repo, tmp_path, monkeypatch, capsys, 3)

    assert (code, review["verdict"]) == (3, "INCOMPLETE")
    assert review_run.KIMI_SURVIVOR_UNKNOWN in review["reasons"]


@_POSIX_ONLY
def test_run_kimi_a_probe_kill_refused_is_unknown_and_spends_no_round(repo, tmp_path,
                                                                     monkeypatch, capsys):
    code, err, review = _main_with_a_refused_kill(repo, tmp_path, monkeypatch, capsys, 2)

    # Group review of #540: a probe process that could not be stopped stops
    # the review (exit 8), never "Kimi unavailable" (2).
    assert (code, review, rl.status(str(repo), "T1")["rounds"]) == (
        review_run.EXIT_PROBE_CHANGED, None, [])
    assert "kimi probe: unknown" in err


# FIX 7 (review_run.py:792): a failing probe that wrote the tree.


def test_run_kimi_a_failing_probe_that_wrote_the_tree_exits_probe_changed(repo, tmp_path):
    result, review = _run(repo, tmp_path, probe="quota:exceeded_current_quota_error",
                          FAKE_KIMI_PROBE_WRITE=str(repo / "seed.txt"))

    assert (result.returncode, review) == (review_run.EXIT_PROBE_CHANGED, None)
    assert "seed.txt" in result.stderr
    assert rl.status(str(repo), "T1")["rounds"] == []


def test_the_probe_changed_exit_code_is_no_other_exit_code():
    """8 is EXIT_PROBE_CHANGED's alone: `run` returns EXIT_UNVERIFIED (9 since
    L-0528) and `--probe` 5-7; test_review_run_launch.py's distinct-codes test
    covers every pair, this one pins the value review.md documents."""
    codes = {name: value for name, value in vars(review_run).items()
             if name.startswith("EXIT_")}
    others = {name: value for name, value in codes.items() if name != "EXIT_PROBE_CHANGED"}

    assert (codes["EXIT_PROBE_CHANGED"], codes["EXIT_PROBE_CHANGED"] in others.values()) == (8, False), codes


# FIX 8 (review_run.py:225): a special file is recorded, never opened.

_FINGERPRINT_ONLY = (
    "import sys; sys.path.insert(0, sys.argv[1]); import review_run; "
    "print(review_run.tree_fingerprint(sys.argv[2]) is not None)")


@_POSIX_ONLY
def test_tree_fingerprint_never_opens_a_fifo(repo, tmp_path):
    """A FIFO inside an uninitialised submodule directory: the walk reached
    `_path_digest`, whose open blocked with no deadline."""
    _submodule(repo, tmp_path)
    git(repo, "submodule", "deinit", "-q", "-f", "lib")
    os.mkfifo(repo / "lib" / "pipe")

    done = subprocess.run([sys.executable, "-c", _FINGERPRINT_ONLY, _SCRIPTS, str(repo)],
                          capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=10, check=False)
    before = review_run.tree_fingerprint(str(repo))
    os.remove(repo / "lib" / "pipe")
    (repo / "lib" / "pipe").write_text("now a file\n", encoding="utf-8")

    assert done.stdout.strip() == "True", done.stderr
    assert review_run.reviewer_changes(before, review_run.tree_fingerprint(str(repo)),
                                       None)[0] == ["lib"]


def test_path_digest_of_regular_files_links_and_directories(repo):
    (repo / "d").mkdir()
    digest = review_run._path_digest  # pylint: disable=protected-access

    assert (digest(str(repo / "d")), digest(str(repo / "nope"))) == ("dir", "missing")
    assert digest(str(repo / "seed.txt")) == digest(str(repo / "seed.txt"))


@pytest.mark.parametrize("text", ["{not json\n", "[]\n", '"graphify-out"\n'],
                         ids=["invalid-json", "array", "string"])
def test_graph_out_with_a_config_that_does_not_parse_as_an_object_is_none(repo, text):
    """Round 5 of T-0028: an invalid repository config fell back to the
    default `graphify-out` exemption, so an uncertain graph.out still hid
    reviewer writes under it."""
    _graph_config(repo, "graphify-out")
    (repo / ".crew" / "config.json").write_text(text, encoding="utf-8")

    assert review_run.graph_out(str(repo)) is None


def test_graph_out_with_a_config_that_exists_but_cannot_be_read_is_none(repo, monkeypatch):
    _graph_config(repo, "graphify-out")
    real = review_run.review_checks.read_regular

    def unreadable(path, base):
        if path.endswith("config.json"):
            raise PermissionError(13, "denied", path)
        return real(path, base)

    monkeypatch.setattr(review_run.review_checks, "read_regular", unreadable)

    assert review_run.graph_out(str(repo)) is None


def test_graph_out_reads_a_bom_prefixed_config(repo):
    """Must-allow (L-0527 review r2): a config saved with a BOM (Windows
    Notepad's default) is valid, as crew_common.read_text reads it."""
    _graph_config(repo, "graphify-out")
    path = repo / ".crew" / "config.json"
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())

    assert review_run.graph_out(str(repo)) == "graphify-out"


def test_graph_out_with_no_config_file_is_the_default(repo):
    """Must-allow: absence is not uncertainty -- no config means the default."""
    assert review_run.graph_out(str(repo)) == "graphify-out"


# --- L-0527 review (the port onto main) -----------------------------------------------

def test_run_kimi_with_no_round_left_still_answers_a_clean_receipt(repo, tmp_path):
    """A CLEAN receipt on the last round answers CLEAN, nothing spent, as for
    every other provider; the no-round-left refusal comes only without one."""
    for _ in range(rl.BUDGET - 1):
        first, _ = _run(repo, tmp_path, mode="findings")
        assert first.returncode == 1
    second, _ = _run(repo, tmp_path, mode="clean")
    assert (second.returncode, rl.status(str(repo), "T1")["rounds_left"]) == (0, 0), second.stderr

    third, _ = _run(repo, tmp_path, mode="clean")

    assert (third.returncode, "CLEAN from the existing receipt" in third.stdout,
            len(rl.status(str(repo), "T1")["rounds"])) == (0, True, rl.BUDGET), (
        third.stdout + third.stderr)


def test_run_kimi_an_incident_skip_logged_by_crews_gates_is_not_the_reviewers(repo, tmp_path):
    """During an incident the standards gate stands down and appends
    .crew/incident-skips.log after the "before" fingerprint; that write is
    crew's own, so a Kimi that wrote nothing still reviews CLEAN."""
    import crew_incident  # pylint: disable=import-outside-toplevel
    import crew_ticket  # pylint: disable=import-outside-toplevel
    import scope_base  # pylint: disable=import-outside-toplevel
    scope_base.record(str(repo), "T1")
    path = crew_ticket.approval_path(str(repo), "T1")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"ticket": "T1", "approved_by": "fixture"}, fh)
    crew_incident.declare(str(repo), "prod is down")

    result, review = _run(repo, tmp_path)

    assert (result.returncode, review["verdict"],
            os.path.exists(repo / crew_incident.SKIP_LOG_PATH)) == (0, "CLEAN", True), (
        result.stdout + result.stderr)


# --- group review of L-0527: what Kimi leaves running on Windows ----------------------

def test_stop_survivors_without_a_survivor_check_is_could_not_tell(monkeypatch):
    """Must-block: where no group can be probed (Windows) and no job was
    ended, "nothing left running" cannot be told; never (False, None)."""
    monkeypatch.setattr(review_run, "KIMI_SURVIVORS_SEEN", False)
    monkeypatch.setattr(review_run, "_group_alive", lambda _pgid: False)

    assert review_run.stop_survivors([12345]) == (False, review_run.KIMI_SURVIVOR_UNKNOWN)


def test_stop_survivors_answers_what_the_ended_job_recorded(monkeypatch):
    monkeypatch.setattr(review_run, "KIMI_SURVIVORS_SEEN", False)
    record = (review_run._JOB_ENDED, True, None)  # pylint: disable=protected-access

    assert review_run.stop_survivors([12345, record]) == (True, None)


class _SurvivorJob:
    """A job whose `alive` processes stay until `terminate` (or never)."""

    def __init__(self, alive, dies=True, broken=False):
        self.alive, self.dies, self.broken, self.calls = alive, dies, broken, []

    def active_processes(self):
        if self.broken:
            raise OSError(5, "denied")
        return self.alive

    def terminate(self):
        self.calls.append("terminate")
        if self.dies:
            self.alive = 0


@pytest.mark.parametrize("job, expected, calls", [
    (_SurvivorJob(0), (False, None), []),
    (_SurvivorJob(2), (True, None), ["terminate"]),
    (_SurvivorJob(1, dies=False), (True, review_run.KIMI_SURVIVOR_UNKNOWN), ["terminate"]),
    (_SurvivorJob(1, broken=True), (False, review_run.KIMI_SURVIVOR_UNKNOWN), []),
], ids=["empty", "ended", "will-not-empty", "cannot-ask"])
def test_end_job_ends_what_kimi_left_and_waits_for_the_job_to_empty(monkeypatch, job, expected,
                                                                  calls):
    """Must-block: a child left running after Kimi exits is ended before the
    "after" fingerprint, and a job that will not empty or cannot be asked is
    could-not-tell; must-allow: an empty job is nothing left running."""
    monkeypatch.setattr(review_run, "POST_KILL_TIMEOUT", 0.2)

    ended = review_run._end_job(job)  # pylint: disable=protected-access

    assert (ended[1:], job.calls) == (expected, calls)


@pytest.mark.skipif(os.name == "nt", reason="drives the Windows branch with a fake job on POSIX")
def test_launch_with_a_job_ends_it_for_a_caller_watching_survivors(tmp_path, monkeypatch):
    """The Windows launch path records the ended job in `started`, so
    `stop_survivors` answers from it; a caller passing no `started` (every
    other provider) leaves its job alone."""
    jobs = []

    class _Job(_SurvivorJob):
        def adopt(self, _proc):
            self.calls.append("adopt")

        def close(self):
            self.calls.append("close")

    def new_job(kill_on_close):
        jobs.append(_Job(1))
        return jobs[-1]

    monkeypatch.setattr(review_run.review_checks, "_WINDOWS", True)
    monkeypatch.setattr(review_run.review_checks, "new_job", new_job)
    monkeypatch.setattr(review_run, "_launch_flags", lambda j: {"start_new_session": True})
    started = []

    review_run.launch([sys.executable, "-c", "pass"], str(tmp_path), 30, started=started)
    review_run.launch([sys.executable, "-c", "pass"], str(tmp_path), 30)

    assert (review_run.stop_survivors(started), jobs[0].calls, jobs[1].calls) == (
        (True, None), ["adopt", "terminate", "close"], ["adopt", "close"])


@pytest.mark.skipif(os.name == "nt", reason="drives the Windows branch with a fake job on POSIX")
def test_launch_that_times_out_with_a_job_still_ends_it(tmp_path, monkeypatch):
    """Group review r3: the timeout path records the ended job as well, so
    a timed-out Kimi call is never "nothing left running" by default."""
    class _Job(_SurvivorJob):
        def adopt(self, _proc):
            self.calls.append("adopt")

        def close(self):
            self.calls.append("close")

    job = _Job(1)
    monkeypatch.setattr(review_run.review_checks, "_WINDOWS", True)
    monkeypatch.setattr(review_run.review_checks, "new_job", lambda kill_on_close: job)
    monkeypatch.setattr(review_run, "_launch_flags", lambda j: {"start_new_session": True})
    started = []

    timed_out = review_run.launch([sys.executable, "-c", "import time; time.sleep(30)"],
                                  str(tmp_path), 1, started=started)[3]

    ended = [entry for entry in started if isinstance(entry, tuple)]
    assert (timed_out, ended, job.calls[-1]) == (
        True, [(review_run._JOB_ENDED, False, None)], "close")  # pylint: disable=protected-access
