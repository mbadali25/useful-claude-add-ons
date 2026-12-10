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
print("GATE CLEAN: fixture")
'''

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
