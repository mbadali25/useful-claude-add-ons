"""promote-gate's opt-in `externalReview` (the repository's own merge gate as
review evidence when no crew ledger covers the sha).

Driven through `_promote_review.main`, the entry both gate flavours run, in a
repository built under tmp_path. The "gate" is a small python script the
fixture commits; it records the argv it was given and behaves as the
untracked `gate-mode.txt` says (clean, fail, sleep, quiet). The deployed sha
is a GitHub-style merge commit of a PR branch that was up to date with main,
so its tree equals the PR head's tree - the shape a merged train deploys.

Must-allow: exit 0 with the expected line covers, on development. Must-block:
key absent (unchanged), non-zero, timeout, missing command, no expected line,
production without the explicit key, a tree that differs from the reviewed
head, a malformed spec.
"""
import json
import subprocess
import sys
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import _promote_review
from _train_base import TRAIN_BASE, seed_train_base

_GATE = r'''import json, pathlib, sys, time
here = pathlib.Path(__file__).resolve().parent
with open(here / "gate-argv.jsonl", "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
mode = (here / "gate-mode.txt").read_text(encoding="utf-8").strip()
if mode == "sleep":
    time.sleep(30)
if mode == "fail":
    print("GATE NOT CLEAN: fixture")
    sys.exit(1)
if mode == "quiet":
    print("nothing to see")
    sys.exit(0)
if mode == "slowfail":
    time.sleep(3.2)
    sys.exit(1)
if mode == "needs-followups" and "--followups-accepted" not in sys.argv:
    print("GATE NOT CLEAN: 1 follow-up(s) await the owner's acceptance")
    sys.exit(1)
if mode == "needs-single" and "--single-pass" not in sys.argv:
    print("GATE NOT CLEAN: no adversarial verdict")
    sys.exit(1)
print("GATE CLEAN: fixture")
'''

# A stand-in for `gh`: records its argv, then answers from comments.json as
# `gh api --paginate` does (one JSON array per page, back to back), or fails
# or hangs as gh-mode.txt says.
_FAKE_GH = r'''import json, pathlib, sys, time
here = pathlib.Path(__file__).resolve().parent
with open(here / "gh-argv.jsonl", "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
mode = (here / "gh-mode.txt").read_text(encoding="utf-8").strip()
if mode == "fail":
    print("HTTP 404", file=sys.stderr)
    sys.exit(1)
if mode == "sleep":
    time.sleep(30)
comments = json.loads((here / "comments.json").read_text(encoding="utf-8"))
sys.stdout.write(json.dumps(comments[:1]) + json.dumps(comments[1:]))
'''

_PR_URL = "https://github.com/example/repo/pull/42#issuecomment-"

_ROLLBACK = {"rollback": "none", "rollbackReason": "fixture"}


def _git(cwd, *args):
    return subprocess.run(("git",) + args, cwd=cwd, check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL).stdout.strip()


def _spec(**over):
    spec = {"command": [sys.executable, "gate.py", "--pr", "{pr}", "--sha", "{sha}",
                        "--deployed", "{deployed}"],
            "match": "tree", "expect": "GATE CLEAN:", "timeoutSeconds": 8}
    spec.update(over)
    return spec


def _map(env="development", spec=None, **entry):
    cfg = {"deploy": f"deploy-{env}", **_ROLLBACK, **entry}
    if spec is not None:
        cfg["externalReview"] = spec
    return {"environments": {env: cfg}}


class Repo:
    """main: train base, base commit (map + gate), then a PR branch merged with
    GitHub's merge subject. `moved` adds a main commit first, so the merge
    tree differs from the PR head's."""

    def __init__(self, tmp_path, verify, mode="clean", moved=False):
        self.root = tmp_path / "repo"
        self.root.mkdir()
        _git(self.root, "init", "-q", "-b", "main")
        _git(self.root, "config", "user.email", "t@example.invalid")
        _git(self.root, "config", "user.name", "T")
        _git(self.root, "config", "commit.gpgsign", "false")
        seed_train_base(self.root)
        _git(self.root, "remote", "add", "origin", "https://github.com/example/repo.git")
        (self.root / ".gitignore").write_text("gate-mode.txt\ngate-argv.jsonl\n.work/\n",
                                              encoding="utf-8")
        (self.root / ".crew").mkdir()
        (self.root / ".crew" / "verify.json").write_text(json.dumps(verify, indent=2) + "\n",
                                                         encoding="utf-8")
        (self.root / "gate.py").write_text(_GATE, encoding="utf-8")
        (self.root / "app.txt").write_text("v1\n", encoding="utf-8")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "base")
        _git(self.root, "checkout", "-q", "-b", "feat")
        (self.root / "app.txt").write_text("v2\n", encoding="utf-8")
        _git(self.root, "commit", "-q", "-am", "feature")
        self.pr_head = _git(self.root, "rev-parse", "HEAD")
        _git(self.root, "checkout", "-q", "main")
        if moved:
            (self.root / "other.txt").write_text("main moved\n", encoding="utf-8")
            _git(self.root, "add", "-A")
            _git(self.root, "commit", "-q", "-m", "main moved")
        _git(self.root, "merge", "-q", "--no-ff", "-m",
             "Merge pull request #42 from example/feat", "feat")
        self.deployed = _git(self.root, "rev-parse", "HEAD")
        self.set_mode(mode)

    def set_mode(self, mode):
        (self.root / "gate-mode.txt").write_text(mode + "\n", encoding="utf-8")

    def calls(self):
        path = self.root / "gate-argv.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]


def _run(repo, monkeypatch, capsys, env="development"):
    monkeypatch.chdir(repo.root)
    code = _promote_review.main([str(repo.root), repo.deployed, str(time.time() + 15), env])
    out = capsys.readouterr().out
    assert code == 0, out
    return out


def test_fixture_merge_tree_equals_pr_head(tmp_path):
    """Control: the deployed merge commit has the PR head's tree, so `match:
    tree` has a candidate to find - otherwise every allow case below would
    pass for the wrong reason or not at all."""
    repo = Repo(tmp_path, _map())
    assert _git(repo.root, "rev-parse", f"{repo.deployed}^{{tree}}") == \
        _git(repo.root, "rev-parse", f"{repo.pr_head}^{{tree}}")


def test_absent_key_unchanged(tmp_path, monkeypatch, capsys):
    """No externalReview: review required exactly as before, the gate never
    runs, and the refusal does not mention externalReview."""
    repo = Repo(tmp_path, _map())
    out = _run(repo, monkeypatch, capsys)
    assert "requires an accepted review" in out
    assert "externalReview" not in out
    assert repo.calls() == []


def test_gate_exit_zero_covers(tmp_path, monkeypatch, capsys):
    """Must-allow: the gate exits 0 and prints the expected line for the PR
    head whose tree is the deployed tree; the PR number comes from GitHub's
    merge subject."""
    repo = Repo(tmp_path, _map(spec=_spec()))
    assert _run(repo, monkeypatch, capsys) == ""
    calls = repo.calls()
    assert ["--pr", "42", "--sha", repo.pr_head, "--deployed", repo.deployed] in calls


def test_gate_nonzero_no_cover(tmp_path, monkeypatch, capsys):
    repo = Repo(tmp_path, _map(spec=_spec()), mode="fail")
    out = _run(repo, monkeypatch, capsys)
    assert "requires an accepted review" in out
    assert "exited 1" in out
    assert repo.calls()


def test_gate_timeout_no_cover(tmp_path, monkeypatch, capsys):
    repo = Repo(tmp_path, _map(spec=_spec(timeoutSeconds=1.5)), mode="sleep")
    start = time.monotonic()
    out = _run(repo, monkeypatch, capsys)
    assert time.monotonic() - start < 12
    assert "did not finish inside" in out
    assert "requires an accepted review" in out


def test_exit_zero_without_expected_line_no_cover(tmp_path, monkeypatch, capsys):
    repo = Repo(tmp_path, _map(spec=_spec()), mode="quiet")
    out = _run(repo, monkeypatch, capsys)
    assert "printed no line starting" in out


def test_missing_command_no_cover(tmp_path, monkeypatch, capsys):
    spec = _spec(command=["crew-no-such-gate-binary-xyz", "--sha", "{sha}"])
    repo = Repo(tmp_path, _map(spec=spec))
    out = _run(repo, monkeypatch, capsys)
    assert "was not found" in out
    assert "requires an accepted review" in out


def test_production_refused_by_default(tmp_path, monkeypatch, capsys):
    """Must-block: a clean gate is NOT evidence for production unless the
    entry also opts in explicitly; the gate is not even run."""
    for env in ("production", "prod"):
        sub = tmp_path / env
        sub.mkdir()
        repo = Repo(sub, _map(env=env, spec=_spec()))
        out = _run(repo, monkeypatch, capsys, env=env)
        assert "honoured only for an environment named development" in out
        assert "requires an accepted review" in out
        assert repo.calls() == []


def test_production_with_explicit_key_is_honoured(tmp_path, monkeypatch, capsys):
    """The separate key is the only way past the refusal above (control: the
    refusal is the key, not something else about the production entry)."""
    repo = Repo(tmp_path, _map(env="production", spec=_spec(),
                               externalReviewOutsideDevelopment=True))
    assert _run(repo, monkeypatch, capsys, env="production") == ""


def test_tree_mismatch_no_cover(tmp_path, monkeypatch, capsys):
    """Must-block: main moved before the merge, so the merge tree is not the PR
    head's tree. The PR head is never asked about; the deployed sha itself has
    no PR number, so nothing runs and review stays required."""
    repo = Repo(tmp_path, _map(spec=_spec()), moved=True)
    assert _git(repo.root, "rev-parse", f"{repo.deployed}^{{tree}}") != \
        _git(repo.root, "rev-parse", f"{repo.pr_head}^{{tree}}")
    out = _run(repo, monkeypatch, capsys)
    assert "requires an accepted review" in out
    assert "no PR number" in out
    assert all(repo.pr_head not in call for call in repo.calls())


def test_match_sha_asks_only_about_deployed_sha(tmp_path, monkeypatch, capsys):
    spec = _spec(match="sha", command=[sys.executable, "gate.py", "--sha", "{sha}"])
    repo = Repo(tmp_path, _map(spec=spec))
    assert _run(repo, monkeypatch, capsys) == ""
    assert repo.calls() == [["--sha", repo.deployed]]


def test_malformed_spec_is_a_problem(tmp_path, monkeypatch, capsys):
    bad = [
        "php gate",                                   # a shell string, not an argv
        {"command": [], "match": "tree"},
        {"command": ["x"], "match": "ancestor"},
        {"command": ["x", "{branch}"], "match": "tree"},
        {"command": ["{sha}"], "match": "tree"},
        {"command": ["x"], "match": "tree", "timeoutSeconds": 0},
        {"command": ["x"], "match": "tree", "extra": 1},
    ]
    for i, spec in enumerate(bad):
        sub = tmp_path / str(i)
        sub.mkdir()
        repo = Repo(sub, _map(spec=spec))
        out = _run(repo, monkeypatch, capsys)
        assert "externalReview that is not usable" in out, (spec, out)
        assert "requires an accepted review" not in out
        assert repo.calls() == []


def test_outside_key_without_spec_is_a_problem(tmp_path, monkeypatch, capsys):
    repo = Repo(tmp_path, _map(externalReviewOutsideDevelopment=True))
    out = _run(repo, monkeypatch, capsys)
    assert "externalReviewOutsideDevelopment without externalReview" in out


def test_shell_metacharacters_are_not_interpreted(tmp_path, monkeypatch, capsys):
    """The argv is passed as a list: a `;` or `&&` reaches the gate as text."""
    spec = _spec(match="sha", command=[sys.executable, "gate.py", "a;b", "c&&d", "{sha}"])
    repo = Repo(tmp_path, _map(spec=spec))
    assert _run(repo, monkeypatch, capsys) == ""
    assert repo.calls() == [["a;b", "c&&d", repo.deployed]]


def test_waiver_unaffected_by_external_key(tmp_path, monkeypatch, capsys):
    """An environment that waives review never runs the external gate."""
    repo = Repo(tmp_path, _map(spec=_spec(), requireReview=False, reviewReason="fixture",
                               reviewWaiverSha=TRAIN_BASE))
    # The deployed merge is not on the base branch's history, so its train
    # base is the merge-base with origin/main: TRAIN_BASE.
    out = _run(repo, monkeypatch, capsys)
    assert out == ""
    assert repo.calls() == []


# --------------------------------------------------------------------------
# variants and {followups_url}

_FOLLOWUPS = {"prefix": "ACCEPTED-FOLLOWUPS:", "authors": ["mbadali25", "anew-mbadali"]}
_VARIANTS = [["--followups-accepted", "{followups_url}"], ["--single-pass"]]


def _comment(cid, login, body, created, updated=None):
    return {"id": cid, "user": {"login": login}, "body": body, "created_at": created,
            "updated_at": updated or created, "html_url": f"{_PR_URL}{cid}"}


class FakeGh:
    """The fake gh lives outside the repository, and `_gh_program` is pointed
    at it - the module has no environment override to do it with."""

    def __init__(self, tmp_path, monkeypatch, comments=(), mode="ok"):
        self.dir = tmp_path / "fakegh"
        self.dir.mkdir()
        (self.dir / "gh.py").write_text(_FAKE_GH, encoding="utf-8")
        (self.dir / "comments.json").write_text(json.dumps(list(comments)), encoding="utf-8")
        (self.dir / "gh-mode.txt").write_text(mode + "\n", encoding="utf-8")
        monkeypatch.setattr(_promote_review, "_gh_program",
                            lambda: [sys.executable, str(self.dir / "gh.py")])

    def calls(self):
        path = self.dir / "gh-argv.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]


def _variant_spec(**over):
    return _spec(variants=_VARIANTS, followupsComment=_FOLLOWUPS, **over)


def test_followups_variant_uses_newest_allowlisted_comment(tmp_path, monkeypatch, capsys):
    """Must-allow: the base gate is NOT CLEAN (a follow-up awaits acceptance);
    the variant runs with the html_url of the NEWEST comment by an
    allowlisted author whose body starts with the prefix. A newer comment by
    someone else, and a newer allowlisted one not starting with the prefix,
    are ignored. The repo comes from the origin remote."""
    gh = FakeGh(tmp_path, monkeypatch, comments=[
        _comment(100, "mbadali25", "ACCEPTED-FOLLOWUPS: a-F1", "2026-12-01T00:00:00Z"),
        _comment(200, "Anew-Mbadali", "ACCEPTED-FOLLOWUPS: a-F1, a-F2", "2026-12-02T00:00:00Z"),
        _comment(300, "intruder", "ACCEPTED-FOLLOWUPS: a-F1, a-F2", "2026-12-03T00:00:00Z"),
        _comment(400, "mbadali25", "thanks; ACCEPTED-FOLLOWUPS: later", "2026-12-04T00:00:00Z"),
    ])
    repo = Repo(tmp_path, _map(spec=_variant_spec()), mode="needs-followups")
    assert _run(repo, monkeypatch, capsys) == ""
    base = ["--pr", "42", "--sha", repo.pr_head, "--deployed", repo.deployed]
    assert repo.calls()[-2:] == [base, base + ["--followups-accepted", f"{_PR_URL}200"]]
    assert len(gh.calls()) == 1
    assert "repos/example/repo/issues/42/comments?per_page=100" in gh.calls()[0]
    assert gh.calls()[0][:4] == ["api", "--hostname", "github.com", "--paginate"]


def test_followups_non_allowlisted_author_ignored(tmp_path, monkeypatch, capsys):
    """Must-block: the only prefixed comment is by an author not on the list,
    so the follow-ups variant is skipped, never run with a hole in it."""
    FakeGh(tmp_path, monkeypatch, comments=[
        _comment(300, "intruder", "ACCEPTED-FOLLOWUPS: a-F1", "2026-12-03T00:00:00Z")])
    spec = _spec(variants=[_VARIANTS[0]], followupsComment=_FOLLOWUPS)
    repo = Repo(tmp_path, _map(spec=spec), mode="needs-followups")
    out = _run(repo, monkeypatch, capsys)
    assert "requires an accepted review" in out
    assert "skipped, no comment on PR #42" in out
    assert all("--followups-accepted" not in call for call in repo.calls())


def test_followups_gh_failure_or_timeout_no_cover(tmp_path, monkeypatch, capsys):
    """Must-block: gh exiting non-zero, or hanging past the timeout, gives no
    url; the variant is skipped and review stays required."""
    for mode, said in (("fail", "gh exited 1"), ("sleep", "gh did not finish inside")):
        sub = tmp_path / mode
        sub.mkdir()
        FakeGh(sub, monkeypatch, comments=[
            _comment(100, "mbadali25", "ACCEPTED-FOLLOWUPS: a-F1", "2026-12-01T00:00:00Z")],
            mode=mode)
        spec = _spec(variants=[_VARIANTS[0]], followupsComment=_FOLLOWUPS, timeoutSeconds=1.5)
        repo = Repo(sub, _map(spec=spec), mode="needs-followups")
        start = time.monotonic()
        out = _run(repo, monkeypatch, capsys)
        assert time.monotonic() - start < 12
        assert "requires an accepted review" in out, out
        assert said in out, out
        assert all("--followups-accepted" not in call for call in repo.calls())


def test_single_pass_variant(tmp_path, monkeypatch, capsys):
    """Must-allow: no follow-ups comment exists, so that variant is skipped,
    and the `--single-pass` variant (a docs-only PR) covers."""
    FakeGh(tmp_path, monkeypatch, comments=[])
    repo = Repo(tmp_path, _map(spec=_variant_spec()), mode="needs-single")
    assert _run(repo, monkeypatch, capsys) == ""
    base = ["--pr", "42", "--sha", repo.pr_head, "--deployed", repo.deployed]
    assert repo.calls()[-2:] == [base, base + ["--single-pass"]]


# wallclock: a 4 s deadline under a 5 s bound leaves 1 s for starting and stopping processes, and
# under -n the whole test took up to 5.2 s on CI.
@pytest.mark.wallclock
def test_variants_stop_when_deadline_runs_out(tmp_path, monkeypatch):
    """Must-block: the base try spends the time that is left, so no variant
    is started, and running out of time is no cover."""
    FakeGh(tmp_path, monkeypatch, comments=[])
    spec_raw = _spec(match="sha", command=[sys.executable, "gate.py", "{sha}"],
                     variants=[["--single-pass"]])
    repo = Repo(tmp_path, _map(spec=spec_raw), mode="slowfail")
    cfg = _promote_review.no_case_twins(list(spec_raw.items()))
    spec, problem = _promote_review.external_spec("development", {"EXTERNALREVIEW": cfg})
    assert problem is None
    start = time.monotonic()
    covered, detail = _promote_review.external_cover(str(repo.root), repo.deployed, spec,
                                                     time.time() + 4)
    assert time.monotonic() - start < 5
    assert covered is False
    assert repo.calls() == [[repo.deployed]], detail
    assert "deadline ran out" in detail or "did not finish inside" in detail, detail


def test_malformed_variants_and_followups_are_problems(tmp_path, monkeypatch, capsys):
    bad = [
        _spec(variants="--single-pass"),
        _spec(variants=[[]]),
        _spec(variants=[["--x"]] * 5),
        _spec(variants=[["--followups-accepted", "{followups_url}"]]),    # no followupsComment
        _spec(followupsComment=_FOLLOWUPS),                                # nothing uses it
        _spec(variants=_VARIANTS, followupsComment={"prefix": "A:", "authors": []}),
        _spec(variants=_VARIANTS, followupsComment={"prefix": "A:", "authors": ["a b"]}),
        _spec(variants=_VARIANTS, followupsComment={"prefix": "", "authors": ["a"]}),
        _spec(variants=_VARIANTS, followupsComment={"prefix": "A:", "authors": ["a"],
                                                    "repo": "not a repo"}),
        _spec(variants=_VARIANTS, followupsComment={**_FOLLOWUPS, "extra": 1}),
    ]
    for i, spec in enumerate(bad):
        sub = tmp_path / str(i)
        sub.mkdir()
        repo = Repo(sub, _map(spec=spec))
        out = _run(repo, monkeypatch, capsys)
        assert "externalReview that is not usable" in out, (spec, out)
        assert repo.calls() == []


def test_followups_edited_comment_ignored(tmp_path, monkeypatch, capsys):
    """Must-block: an allowlisted acceptance comment that was EDITED (updated_at
    differs from created_at, or is missing) no longer counts - a collaborator
    with write access can edit another author's comment. The variant is
    skipped; a fresh comment is needed."""
    edited = _comment(100, "mbadali25", "ACCEPTED-FOLLOWUPS: a-F1", "2026-12-01T00:00:00Z",
                      updated="2026-12-05T00:00:00Z")
    unstamped = _comment(101, "mbadali25", "ACCEPTED-FOLLOWUPS: a-F1", "2026-12-02T00:00:00Z")
    del unstamped["updated_at"]
    FakeGh(tmp_path, monkeypatch, comments=[edited, unstamped])
    spec = _spec(variants=[_VARIANTS[0]], followupsComment=_FOLLOWUPS)
    repo = Repo(tmp_path, _map(spec=spec), mode="needs-followups")
    out = _run(repo, monkeypatch, capsys)
    assert "requires an accepted review" in out
    assert "skipped, no comment on PR #42" in out
    assert all("--followups-accepted" not in call for call in repo.calls())
