"""CLDDEV-338: missing working maps and incomplete git histories."""
import io
import json
import os
import shutil
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import _promote_gate as gate
import crew_fixtures
from test_git_allow import _arm, _machine  # noqa: F401  pylint: disable=unused-import
from test_promote_gate_as_wrapper import _repo, _run, _MAP, _DEPLOY, SCRIPTS

MAP = gate.MAP
MODES = ("wrapper", "powershell")


def git(root, *args, data=None):
    return subprocess.run([shutil.which("git"), *args], cwd=root, input=data or b"", capture_output=True,
                          timeout=10, check=True).stdout.decode("utf-8", errors="strict").strip()


def lose(root, rev):
    sha = git(root, "rev-parse", rev)
    path = root / ".git/objects" / sha[:2] / sha[2:]
    path.chmod(0o600)
    path.unlink()


def run(root, mode, command=_DEPLOY):
    if mode == "wrapper":
        return _run("module", root, command)
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
    for key in ("CREW_HEAD_MAP", "CREW_MAP_DIRTY", "CREW_GATE_START"):
        env.pop(key, None)
    args = [] if mode == "bash" else ["--language", mode]
    raw = json.dumps({"tool_name": "PowerShell" if args else "Bash", "tool_input": {"command": command}})
    return crew_fixtures.run_gate([sys.executable, str(SCRIPTS / "_promote_gate.py"), *args], cwd=str(root),
                                  input=raw, env=env, capture_output=True, text=True, timeout=25)


def judged(root):
    for mode in MODES:
        for cmd in (_DEPLOY, "ls", "git fsck"):
            done = run(root, mode, cmd)
            assert done.returncode == (2 if cmd == _DEPLOY else 0), (mode, cmd, done.stderr)
            if cmd != _DEPLOY:
                assert "BLOCKED" not in done.stderr
            yield cmd, done.stderr


@pytest.mark.parametrize("state", ["commit", "tree", "garbage", "gone", "orphan", "packed", "soft",
                                   "staged", "subfolder", "alternate", "trace"])
def test_index(tmp_path, monkeypatch, state):
    root = _repo(tmp_path, None if state in ("staged", "subfolder", "packed") else _MAP)
    if state == "packed":
        git(root, "pack-refs", "--all")
    if state == "subfolder":
        root /= "sub"
        (root / ".crew").mkdir(parents=True)
    if state in ("staged", "subfolder", "packed"):
        (root / MAP).write_text(_MAP, encoding="utf-8", newline="\n")
        git(root, "add", MAP)
    if state == "packed":
        git(root, "commit", "-qm", "map")
    if state in ("gone", "garbage", "packed"):
        ref = root / ".git" / git(root, "symbolic-ref", "HEAD")
        if state == "garbage":
            ref.write_bytes(b"garbage\n")
        else:
            ref.unlink()
    if state == "orphan":
        git(root, "checkout", "--orphan", "fresh")
    if state in ("soft", "alternate", "trace"):
        git(root, "reset", "--soft", "HEAD^")
    if state in ("commit", "tree"):
        lose(root, "HEAD" if state == "commit" else "HEAD^{tree}")
    (root / MAP).unlink()
    if state == "alternate":
        monkeypatch.setenv("GIT_INDEX_FILE", str(root / "missing"))
    if state == "trace":
        monkeypatch.setenv("GIT_TRACE", "1")
    for cmd, err in judged(root):
        if state in ("commit", "tree"):
            assert "git could not tell whether one is committed" in err
        if state == "staged" and cmd == _DEPLOY:
            assert "index" in err and "not the committed state" in err


@pytest.mark.parametrize("state", ["removed", "intent", "missing-index", "plain"])
def test_silent(tmp_path, state):
    root = tmp_path if state == "plain" else _repo(tmp_path, _MAP if state == "removed" else None)
    if state == "removed":
        git(root, "rm", MAP)
        git(root, "commit", "-qm", "remove")
    if state == "intent":
        (root / MAP).write_bytes(_MAP.encode())
        git(root, "add", "-N", MAP)
        (root / MAP).unlink()
    if state == "missing-index":
        (root / ".git/index").unlink()
    for mode in MODES:
        done = run(root, mode)
        assert (done.returncode, done.stderr) == (0, "")


@pytest.mark.parametrize("intent", [False, True])
def test_missing_commit(tmp_path, intent):
    root = _repo(tmp_path, None)
    if intent:
        (root / MAP).write_bytes(_MAP.encode())
        git(root, "add", "-N", MAP)
        (root / MAP).unlink()
    lose(root, "HEAD")
    for mode in MODES:
        done = run(root, mode, "ls")
        assert done.returncode == 2
        if intent:
            assert "git rm --cached .crew/verify.json" in done.stderr and "editing tool" in done.stderr
        else:
            assert done.stderr == ("PROMOTION BLOCKED: there is no .crew/verify.json here and git could not tell "
                                   "whether one is committed (git rev-parse exit 1), so crew cannot tell whether "
                                   "this command deploys. This is not a pass.\n")


def conflict(tmp_path, bodies):
    root = _repo(tmp_path)
    git(root, "rm", MAP)
    rows = []
    for stage, body in enumerate(bodies, 2):
        sha = git(root, "hash-object", "-w", "--stdin", data=body.encode())
        rows.append(f"100644 {sha} {stage}\t{MAP}\n")
    git(root, "update-index", "--index-info", data="".join(rows).encode())
    lose(root, "HEAD")
    return root


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("deploy_stage", [2, 3, None])
def test_conflict_git_exemption(tmp_path, machine, mode, deploy_stage):
    _arm(machine, "all")
    bodies = [_MAP, _MAP.replace('"prod"', '"live"')]
    if deploy_stage:
        command = "git push prod-remote main"
        bodies[deploy_stage - 2] = _MAP.replace(_DEPLOY, command)
    else:
        # Matching a non-git deploy by remote name would block with the switch off.
        command = f"git push {_DEPLOY} main"
    root = conflict(tmp_path, bodies)
    done = run(root, mode, command)
    if deploy_stage:
        assert done.returncode == 2, done.stderr
        assert "PROMOTION BLOCKED (prod)" in done.stderr
    else:
        assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("state", ["both", "partial", "none", "empty", "distinct"])
def test_conflict(tmp_path, state):
    bodies = {"both": ["{}", _MAP], "partial": ["bad", _MAP], "none": ["bad", "[]"], "empty": ["", _MAP],
              "distinct": [_MAP, _MAP.replace('"prod"', '"live"')]}
    root = conflict(tmp_path, bodies[state])
    if state == "none":
        repair(root)
    else:
        for cmd, err in judged(root):
            if state == "distinct" and cmd == _DEPLOY:
                assert "PROMOTION BLOCKED (prod,live):" in err
            if state in ("partial", "empty"):
                assert "stage 2" in err
        if state == "both":
            deploy = "gh workflow run deploy.yml -f environment=production"
            body = _MAP.replace(_DEPLOY, deploy)
            sha = git(root, "hash-object", "-w", "--stdin", data=body.encode())
            git(root, "update-index", "--index-info", data=f"100644 {sha} 3\t{MAP}\n".encode())
            for mode in MODES:
                done = run(root, mode, deploy.replace("-f", "-f x=1 -f"))
                assert done.returncode == 2, done.stderr


def repair(root):
    for mode in MODES:
        done = run(root, mode, "ls")
        assert done.returncode == 2
        assert "git fetch" in done.stderr and "git add .crew/verify.json" in done.stderr
        assert "editing tool" in done.stderr


@pytest.mark.parametrize("head", [True, False])
def test_missing_blob(tmp_path, head):
    root = _repo(tmp_path)
    (root / MAP).unlink()
    lose(root, "HEAD:" + MAP)
    if not head:
        lose(root, "HEAD")
    repair(root)


@pytest.mark.parametrize("mode", [*MODES, "bash"])
def test_present(tmp_path, monkeypatch, capsys, mode):
    """Fail only the comparison. A missing tree would also break the later policy listing."""
    root = _repo(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.setenv("CREW_HEAD_MAP", "")
    monkeypatch.setenv("CREW_MAP_DIRTY", "")
    real_git = gate.git

    def fail_comparison(args, **kwargs):
        if args[:3] == ["rev-parse", "-q", "--verify"]:
            return 128, ""
        return real_git(args, **kwargs)

    monkeypatch.setattr(gate, "git", fail_comparison)
    raw = json.dumps({"tool_name": "PowerShell" if mode == "powershell" else "Bash",
                      "tool_input": {"command": _DEPLOY}})
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw.encode()), encoding="utf-8"))
    routes = {"wrapper": ["--as-wrapper"], "powershell": ["--language", "powershell"], "bash": []}
    assert gate.main(routes[mode]) == 2
    assert "could not be compared with HEAD" in capsys.readouterr().err


def test_failed_untracked_probe(tmp_path, monkeypatch):
    root = _repo(tmp_path, None)
    monkeypatch.chdir(root)
    (root / MAP).write_bytes(_MAP.encode())
    monkeypatch.setenv("CREW_HEAD_MAP", "")
    monkeypatch.setenv("CREW_MAP_DIRTY", "")
    real_git = gate.git

    def fail_others(args, **kwargs):
        if args[:2] == ["ls-files", "--others"]:
            return 128, ""
        return real_git(args, **kwargs)

    monkeypatch.setattr(gate, "git", fail_others)
    check = gate.Gate()
    check.hash_dirt()
    assert check.map_dirty == "could not be compared with HEAD"


@pytest.mark.parametrize("status", [124, 127, 128])
def test_git_failure(tmp_path, monkeypatch, status):
    monkeypatch.chdir(_repo(tmp_path, None))
    monkeypatch.setattr(gate, "git", lambda *a, **kw: (status, ""))
    with pytest.raises(gate.Stop) as stopped:
        gate.committed_map()
    assert stopped.value.code == 2


def test_drive(monkeypatch):
    monkeypatch.setattr(gate, "WINDOWS", True)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", "/c/project")
    entered = []
    monkeypatch.setattr(os, "chdir", entered.append)
    gate.PowerShellGate()
    assert entered == [os.path.abspath("c:/project")]


def test_index_error(monkeypatch):
    monkeypatch.setattr(gate, "git_answer", lambda *a, **kw: (0, "", "error: missing tree\n"))
    assert gate.index_maps() is None
    monkeypatch.setattr(gate, "git_answer", lambda *a, **kw: (0, "", "hint: advice\n"))
    assert gate.index_maps() == []


@pytest.mark.parametrize("mode, suffix", [("120000", ""), ("160000", ""), ("100644", "/child")])
def test_non_file(monkeypatch, mode, suffix):
    line = f"{mode} {'a' * 40} 0\t{MAP}{suffix}\n"
    monkeypatch.setattr(gate, "git_answer", lambda *a, **kw: (0, line, ""))
    assert gate.index_maps() == [("0", "")]


def test_index_environment(monkeypatch):
    monkeypatch.setenv("GIT_TRACE_PACKET", "1")
    monkeypatch.setenv("GIT_TRACE", "1")
    monkeypatch.setenv("GIT_INDEX_FILE", "alternate")

    def answer(args, timeout, env):
        assert args == ["ls-files", "--cached", "-s", "--", MAP]
        assert timeout == gate.WRAPPER_GIT_SECONDS
        assert env["LC_ALL"] == "C" and "GIT_INDEX_FILE" not in env
        assert not any(k.startswith("GIT_TRACE") for k in env)
        return 0, "bad line\n", ""

    monkeypatch.setattr(gate, "git_answer", answer)
    assert gate.index_maps() is None


def test_sparse(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    monkeypatch.chdir(root)
    try:
        git(root, "sparse-checkout", "set", "--sparse-index", "--cone", "other")
    except subprocess.CalledProcessError:
        pytest.skip("no sparse index")
    lose(root, "HEAD:.crew")
    result = subprocess.run([shutil.which("git"), "ls-files", "--cached", "-s", "--", MAP],
                            capture_output=True, timeout=10, check=False)
    if b"error:" not in result.stderr:
        pytest.skip("git does not give a sparse index error")
    assert result.returncode in (0, 128)
    assert not result.stdout
    assert gate.index_maps() is None
