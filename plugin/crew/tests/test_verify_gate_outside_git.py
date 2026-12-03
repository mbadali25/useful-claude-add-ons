"""`verifyGateOutsideGit` (crew 1.3.225): what the Stop verify gate does in a directory that is not a git work tree.

Before the key, the plain Stop path in such a directory printed "0 rules ran" and "could not
write the diff baseline" and exited 2 (a block) on EVERY turn: with no work tree there is no
diff, no baseline file to write and nothing a rule could check. The default (`skip`) now exits 0
quietly there. `run` keeps the old behaviour. The value is read from the repo's own
`.crew/config.json`, then the machine file (`~/.claude/crew/config.json`; a non-git folder
usually has no repo file), then the built-in default `skip`.

MUST-SKIP (silent exit 0, nothing written): a non-repo with no config at all, with the machine
file saying `skip`, with the repo file saying `skip` over a machine `run`, with a value the key
does not take (reads as the default), and a directory git answers `false` for (inside `.git`).

MUST-STILL-RUN (the old, blocking behaviour): a non-repo with the machine file saying `run`, with
the repo file saying `run` over a machine `skip`; a non-repo where git fails in any way other than
"not a git repository" (a bad global git config, the stand-in for dubious ownership); `--ci` and
`--all` in a non-repo, whatever the key says; and a real work tree, whose rules still run with the
key at its default and at `skip`.
"""
import json
import os
import subprocess

import pytest

import crew_fixtures

import context  # noqa: F401  pylint: disable=unused-import

_ROOT = context._ROOT  # pylint: disable=protected-access
_SH = os.path.join(_ROOT, "hooks", "scripts", "verify-gate.sh")
_BASH = crew_fixtures.resolve_bash()

pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")

_BASELINE = os.path.join(".crew", ".verify-gate.base-at")
_BLOCKED = "could not write the diff baseline"


def _git(root, *args):
    subprocess.run(("git",) + args, cwd=root, check=True, capture_output=True,
                   timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)


def _write_config(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"verifyGateOutsideGit": value}), encoding="utf-8")


def _non_repo(tmp_path):
    """An empty directory that no git work tree contains (the precondition is checked, not assumed)."""
    root = tmp_path / "plain"
    root.mkdir()
    probe = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=root,
                           capture_output=True, text=True, check=False,
                           timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)
    if probe.returncode == 0:
        pytest.skip("the temp directory sits inside a git work tree")
    return root


def _machine(tmp_path, value):
    """The machine file `~/.claude/crew/config.json` under an isolated HOME; returns the HOME."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    if value is not None:
        _write_config(home / ".claude" / "crew" / "config.json", value)
    return home


def _run(root, home, *args, env_extra=None):
    env = crew_fixtures.isolated_home_env(home)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    env.update(env_extra or {})
    return crew_fixtures.run_gate([_BASH, _SH, *args], input="{}", cwd=str(root), env=env,
                                  capture_output=True, text=True, check=False,
                                  timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)


def _assert_skipped(done, root):
    assert done.returncode == 0, done.stderr
    assert done.stdout == "" and done.stderr == "", (done.stdout, done.stderr)
    assert not (root / _BASELINE).exists()


def _assert_ran(done):
    """The gate ran, and its old non-repo verdict is a block."""
    assert done.returncode == 2, (done.returncode, done.stderr)
    assert _BLOCKED in done.stderr, done.stderr


@pytest.mark.parametrize("machine", [None, "skip"])
def test_non_repo_default_is_a_silent_exit_0(tmp_path, machine):
    """MUST-SKIP: no key anywhere, and the key spelled `skip`, both stand the gate down quietly."""
    root = _non_repo(tmp_path)

    _assert_skipped(_run(root, _machine(tmp_path, machine)), root)


def test_non_repo_unrecognised_value_reads_as_the_default(tmp_path):
    """MUST-SKIP: a value that is neither `skip` nor `run` is ignored, so the default answers."""
    root = _non_repo(tmp_path)

    _assert_skipped(_run(root, _machine(tmp_path, "off")), root)


def test_non_repo_machine_run_keeps_the_old_behaviour(tmp_path):
    """MUST-STILL-RUN: the opt-out. The gate runs and blocks as it did before the key."""
    root = _non_repo(tmp_path)

    _assert_ran(_run(root, _machine(tmp_path, "run")))


def test_repo_config_beats_the_machine_file_both_ways(tmp_path):
    """The repo file wins over the machine file: `run` over `skip` runs, `skip` over `run` skips."""
    root = _non_repo(tmp_path)

    _write_config(root / ".crew" / "config.json", "run")
    _assert_ran(_run(root, _machine(tmp_path, "skip")))

    _write_config(root / ".crew" / "config.json", "skip")
    _assert_skipped(_run(root, _machine(tmp_path, "run")), root)


def test_a_null_repo_value_inherits_the_machine_value(tmp_path):
    """A repo `null` is not a value, so the machine's `run` still applies."""
    root = _non_repo(tmp_path)
    (root / ".crew").mkdir()
    (root / ".crew" / "config.json").write_text('{"verifyGateOutsideGit": null}', encoding="utf-8")

    _assert_ran(_run(root, _machine(tmp_path, "run")))


def test_git_answering_false_also_skips(tmp_path):
    """MUST-SKIP: inside `.git` git answers `false` (not "not a git repository"), a definite no."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    inside = repo / ".git"

    _assert_skipped(_run(inside, _machine(tmp_path, None)), inside)


def test_a_git_error_other_than_not_a_repository_still_runs_the_gate(tmp_path):
    """MUST-STILL-RUN: git failing for another reason (here a bad global git config, the stand-in
    for a dubious-ownership refusal) is not git saying "no work tree", so the gate is not skipped."""
    root = _non_repo(tmp_path)
    bad = tmp_path / "badgitconfig"
    bad.write_text("[bad\n", encoding="utf-8")
    probe = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=root,
                           env=dict(os.environ, GIT_CONFIG_GLOBAL=str(bad)),
                           capture_output=True, text=True, check=False,
                           timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)
    assert probe.returncode != 0 and "not a git repository" not in probe.stderr, probe.stderr

    done = _run(root, _machine(tmp_path, None), env_extra={"GIT_CONFIG_GLOBAL": str(bad)})

    assert done.returncode == 2, (done.returncode, done.stdout, done.stderr)
    assert done.stderr != "", "the gate was skipped silently"


@pytest.mark.parametrize("machine", [None, "skip", "run"])
def test_ci_in_a_non_repo_is_unchanged(tmp_path, machine):
    """MUST-STILL-RUN: `--ci` never skips; it fails because nothing was checked, whatever the key says."""
    root = _non_repo(tmp_path)

    done = _run(root, _machine(tmp_path, machine), "--ci")

    assert done.returncode == 2, done.stderr
    assert "no tracked files found" in done.stderr, done.stderr


@pytest.mark.parametrize("machine", [None, "skip"])
def test_all_in_a_non_repo_is_unchanged(tmp_path, machine):
    """MUST-STILL-RUN: `--all` (a deliberate whole-map run) is not a Stop turn, so it never skips."""
    root = _non_repo(tmp_path)

    _assert_ran(_run(root, _machine(tmp_path, machine), "--all"))


@pytest.mark.parametrize("machine", [None, "skip", "run"])
def test_inside_a_work_tree_the_gate_is_unchanged(tmp_path, machine):
    """MUST-ALLOW: in a real repo the key changes nothing; a rule on a changed file still runs."""
    root = tmp_path / "repo"
    (root / ".crew").mkdir(parents=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    (root / "a.py").write_text("x = 1", encoding="utf-8")
    ran = tmp_path / "ran.txt"
    (root / ".crew" / "verify.json").write_text(json.dumps(
        {"version": 1, "always": [], "default": [], "unmapped": "ignore",
         "rules": [{"paths": ["a.py"], "seconds": 1, "why": "fixture", "reach": "local",
                    "run": [f"echo ran > '{ran}'"]}]}), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture")
    (root / "a.py").write_text("x = 2", encoding="utf-8")

    done = _run(root, _machine(tmp_path, machine))

    assert ran.is_file(), (done.returncode, done.stderr)
    assert done.returncode == 0, done.stderr
