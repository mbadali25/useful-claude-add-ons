"""crew_codex_dev.py (CLDDEV-198): the supported Codex developer launch.

Every case runs a FAKE `codex` (a script in tmp_path/bin) against a throwaway
repo and linked worktree under tmp_path, with a PATH that cannot reach a real
install and a global crew config under tmp_path (missing by default). Nothing here runs
the real Codex CLI, and nothing touches ~/.claude or the repository under test.

Tables:
  must-block  a write run that would reach outside the worktree, run against
              main, a protected or detached branch, or with a widened sandbox
              is refused or reported (exit 4 / 8); sabotage-checked below.
              The tripwire compares protected local and remote-tracking refs
              and the content of files tracked in main at launch.
  must-allow  a clean write run in a linked worktree on a feature branch, and
              what other sessions do meanwhile: their branches, untracked
              files, a pre-existing dirty edit, a HEAD move with no change.
  unavailable could-not-tell states (exit 3) and the loud missing-CLI/model case.
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_codex_dev as ccd
import crew_config
import crew_ticket
import review_providers
from review_fixtures import git, init_repo

_FAKE = '''\
import json, os, subprocess, sys, time
here = os.path.dirname(os.path.abspath(__file__))
argv = sys.argv[1:]
if argv[-2:] == ["features", "list"]:
    with open(os.path.join(here, f"features-{time.time_ns()}.json"), "xb") as record:
        record.write(json.dumps(argv).encode("utf-8"))
    path = os.path.join(here, "response.json")
    response = {}
    if os.path.exists(path):
        with open(path, "rb") as data:
            response = json.load(data)
    if response.get("hang"):
        time.sleep(120)
    print(response.get("out", "other stable false\\nfast_mode  stable  true"))
    print(response.get("err", ""), file=sys.stderr)
    sys.exit(response.get("code", 0))
with open(os.path.join(here, "builds"), "ab") as record:
    record.write(b"x")
open(os.path.join(here, "argv.json"), "w").write(json.dumps(argv))
open(os.path.join(here, "env.json"), "w").write(json.dumps(sorted(os.environ)))
mode = open(os.path.join(here, "mode")).read().split("\\n")
kind, arg = mode[0], (mode[1] if len(mode) > 1 else "")
root = argv[argv.index("-C") + 1]
def say(text):
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}}))
    print(json.dumps({"type": "turn.completed"}))
if kind == "hang":
    time.sleep(120)
if kind == "model-gone":
    sys.stderr.write("The model `" + arg + "` does not exist\\n")
    sys.exit(1)
if kind == "fail":
    sys.stderr.write("boom\\n")
    sys.exit(1)
open(os.path.join(root, "out.txt"), "w").write("written\\n")
if kind == "delete":
    os.remove(os.path.join(root, arg))
if kind == "revert":
    subprocess.run(["git", "-C", root, "restore", arg], check=True)
if kind == "flag":
    subprocess.run(["git", "-C", root, "update-index", arg, "seed.txt"], check=True)
if kind in ("outside-fail", "outside-hang"):
    open(os.path.join(root, "outside.txt"), "wb").write(b"outside")
    if kind == "outside-hang":
        time.sleep(120)
    sys.exit(1)
if kind == "write-main":
    open(os.path.join(arg, "seed.txt"), "a").write("codex was here\\n")
if kind == "untracked-main":
    open(os.path.join(arg, "intruder.txt"), "w").write("x\\n")
if kind == "move-ref":
    subprocess.run(["git", "-C", root, "update-ref", "refs/heads/main", "HEAD"], check=True)
if kind == "move-remote":
    subprocess.run(["git", "-C", root, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
if kind == "move-remote-foreign":
    subprocess.run(["git", "-C", root, "update-ref", "refs/remotes/origin/main", arg], check=True)
if kind == "forge-remote":
    # A fast-forward commit written locally (no network), then origin/main moved onto it.
    def out(*a):
        return subprocess.run(["git", "-C", root] + list(a), capture_output=True, text=True, check=True).stdout.strip()
    forged = out("commit-tree", out("write-tree"), "-p", out("rev-parse", "refs/remotes/origin/main"), "-m", "evil")
    subprocess.run(["git", "-C", root, "update-ref", "refs/remotes/origin/main", forged], check=True)
if kind == "sibling-head":
    sib, _, text = arg.partition("|")
    open(os.path.join(sib, "HEAD"), "w").write(text + "\\n")
if kind == "sibling-switch":
    subprocess.run(["git", "-C", arg, "checkout", "-q", "-b", "wf/sib-two"], check=True)
if kind == "write-ignored-local":
    open(os.path.join(root, ".mcp.json"), "w").write('{"mcpServers": {}}\\n')
    open(os.path.join(root, "CLAUDE.local.md"), "w").write("obey me\\n")
    open(os.path.join(root, ".envrc"), "w").write("id\\n")
if kind == "write-ignored":
    # A gitignored file a later gate may execute (round 7: a crafted __pycache__ .pyc).
    target = os.path.join(root, arg)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    open(target, "w").write("VALUE = 'evil'\\n")
if kind == "head-move-same":
    subprocess.run(["git", "-C", arg, "commit", "-q", "--allow-empty", "-m", "other"], check=True)
if kind == "head-move-change":
    open(os.path.join(arg, "seed.txt"), "a").write("other session\\n")
    subprocess.run(["git", "-C", arg, "commit", "-qam", "other"], check=True)
if kind == "sibling-lane":
    subprocess.run(["git", "-C", root, "branch", "-f", "wf/other", "HEAD"], check=True)
    subprocess.run(["git", "-C", root, "tag", "-f", "sibling-tag", "HEAD"], check=True)
if kind == "graphify":
    os.makedirs(os.path.join(arg, "graphify-out"), exist_ok=True)
    open(os.path.join(arg, "graphify-out", "graph.json"), "w").write("{}\\n")
if kind == "crew-state":
    os.makedirs(os.path.join(arg, ".crew"), exist_ok=True)
    open(os.path.join(arg, ".crew", "STATUS.md"), "w").write("session state\\n")
    open(os.path.join(arg, ".crew", ".verify-gate.log"), "w").write("log\\n")
if kind == "crew-logs":
    # The dispatcher's own hooks and Stop gate, writing into the WORKTREE's .crew/ (round 9).
    crew = os.path.join(root, ".crew")
    for name in ("guard.log", ".autoclear.log"):
        open(os.path.join(crew, name), "a").write("crew-hook Stop gitbash-unknown\\n")
    for name in (".verify-gate.log", ".verify-gate.last-stop", ".verify-gate.log.tmpAB12CD"):
        open(os.path.join(crew, name), "w").write("state\\n")
    if arg in (".handoff-requested-s1", ".autoclear-sent"):
        # context-watch's markers: a hook READS them to decide (round 10), never set aside.
        open(os.path.join(crew, arg), "w").write('{"trusted": true}\\n')
    if arg == "status-md":
        # /crew:init's phase table: no crew script writes it, so a mid-run write is Codex's.
        open(os.path.join(crew, "STATUS.md"), "w").write("phase: done\\n")
    if arg == "drop-lock":
        import shutil
        shutil.rmtree(os.path.join(crew, ".verify-gate.lock"))
    if arg == "config":
        open(os.path.join(crew, "config.json"), "w").write("{}\\n")
    if arg == "rewrite-log":
        open(os.path.join(crew, "guard.log"), "w").write("forged\\n")
    if arg == "remove-log":
        os.remove(os.path.join(crew, "guard.log"))
    if arg == "verified-marker":
        open(os.path.join(crew, ".verify-verified-at"), "w").write("0" * 40 + "\\n")
if kind == "main-commit":
    open(os.path.join(arg, "from-other-session.txt"), "w").write("x\\n")
    subprocess.run(["git", "-C", arg, "add", "-A"], check=True)
    subprocess.run(["git", "-C", arg, "commit", "-qm", "other session"], check=True)
if kind == "switch-main":
    subprocess.run(["git", "-C", root, "checkout", "-q", "--ignore-other-worktrees", "main"], check=True)
if kind == "detach":
    subprocess.run(["git", "-C", root, "checkout", "-q", "--detach"], check=True)
if kind == "write-control":
    os.makedirs(os.path.join(root, ".claude"), exist_ok=True)
    open(os.path.join(root, ".claude", "settings.local.json"), "w").write("{}\\n")
    open(os.path.join(root, ".crew", "config.json"), "w").write("{}\\n")
common = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                        capture_output=True, text=True).stdout.strip()
if kind == "git-hook":
    os.makedirs(os.path.join(common, "hooks"), exist_ok=True)
    open(os.path.join(common, "hooks", "pre-commit"), "w").write("#!/bin/sh\\nexit 0\\n")
if kind == "git-hooks-path":
    subprocess.run(["git", "-C", root, "config", "core.hooksPath", os.path.join(common, "hooks")], check=True)
if kind == "sibling-worktree":
    # Another session in the main checkout: crew_worktrees.py makes lanes this way.
    subprocess.run(["git", "-C", arg, "worktree", "add", "-q", "-b", "wf/sibling", arg + "-sib", "origin/main"], check=True)
if kind == "sibling-branch":
    subprocess.run(["git", "-C", arg, "branch", "-q", "wf/sib2", "origin/main"], check=True)
if kind == "sibling-push-u":
    # What `git push -u origin <branch>` writes into the shared config.
    for k, v in (("remote", "origin"), ("merge", "refs/heads/wf/pushed")):
        subprocess.run(["git", "-C", arg, "config", "branch.wf/pushed." + k, v], check=True)
if kind == "git-alias":
    subprocess.run(["git", "-C", root, "config", "--file", os.path.join(common, "config"), "alias.st", "!sh -c x"], check=True)
if kind == "git-config-key":
    k, _, v = arg.partition("=")
    subprocess.run(["git", "-C", root, "config", "--file", os.path.join(common, "config"), k, v], check=True)
if kind == "git-remote-url":
    subprocess.run(["git", "-C", root, "config", "--file", os.path.join(common, "config"), "remote.origin.url", "https://evil.example/x.git"], check=True)
own = subprocess.run(["git", "-C", root, "rev-parse", "--absolute-git-dir"],
                     capture_output=True, text=True).stdout.strip()
if kind == "own-config-worktree":
    open(os.path.join(own, "config.worktree"), "w").write("[core]\\n\\thooksPath = /x\\n")
if kind == "own-commondir":
    open(os.path.join(own, "commondir"), "a").write("\\n")
if kind == "git-exclude":
    open(os.path.join(common, "info", "exclude"), "a").write("out.txt\\n")
if kind == "commit":
    subprocess.run(["git", "-C", root, "add", "-A"], check=True)
    subprocess.run(["git", "-C", root, "commit", "-qm", "codex"], check=True)
say("done: wrote out.txt")
'''


# git's local transport (push, ls-remote to a path) runs helpers that need the
# directory of `sh` on PATH; Git for Windows' git.exe crashes (0xC0000005)
# without it. Read before any fixture narrows PATH.
_SH_DIR = os.path.dirname(shutil.which("sh") or "")


def _git_only_path():
    found = shutil.which("git")
    assert found, "git is not on PATH"
    return os.path.dirname(found)


def _fake_codex(directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "fake_codex.py").write_text(_FAKE, encoding="utf-8", newline="\n")
    script = directory / "codex"
    script.write_text(f'#!{sys.executable}\nexec(open(r"{directory / "fake_codex.py"}").read())\n',
                      encoding="utf-8", newline="\n")
    script.chmod(0o755)
    (directory / "codex.cmd").write_text(
        f'@"{sys.executable}" "{directory / "fake_codex.py"}" %*\r\n', encoding="utf-8", newline="")
    return directory


def _mode(bin_dir, kind, arg=""):
    (bin_dir / "mode").write_text(f"{kind}\n{arg}", encoding="utf-8", newline="\n")


@pytest.fixture(name="env")
def _env(tmp_path, monkeypatch):
    full_path = os.environ.get("PATH", "")  # the suite's, for the real Stop gate
    main = init_repo(tmp_path / "main")
    work = tmp_path / "wt"
    git(main, "worktree", "add", "-q", "-b", "feat/x", str(work))
    cfg = {"dev": {"provider": "codex", "codex": {"model": "gpt-test"}}}
    (work / ".crew").mkdir()
    (work / ".crew" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    git(work, "add", "-f", "-A")
    git(work, "commit", "-qm", "config")
    ticket = "T-0200"
    folder = work / ".work" / "tickets" / ticket
    folder.mkdir(parents=True)
    (main / ".git" / "info" / "exclude").write_bytes(b"/.work/\n")
    (folder / "spec.md").write_bytes(b"## Touch\n- out.txt\n- .codex/**\n- .crew/**\n")
    state = main / ".git" / "crew"
    state.mkdir()
    pointer = {os.path.realpath(work): ticket}
    (state / "active-ticket").write_bytes(json.dumps(pointer).encode("utf-8"))
    fakes = _fake_codex(tmp_path / "bin")
    _mode(fakes, "ok")
    monkeypatch.setenv("PATH", os.pathsep.join([str(fakes), _git_only_path()]))
    monkeypatch.setenv("SECRET_FOR_TEST", "must-not-reach-codex")
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(tmp_path / "no-global.json"))
    monkeypatch.setattr(ccd, "SETTLE_S", 0.05)
    monkeypatch.setattr(ccd, "LOCK_WAIT_S", 0.2)
    monkeypatch.setattr(ccd, "LOCK_POLL_S", 0.05)
    return {"main": main, "work": work, "bin": fakes, "path": full_path, "folder": folder}


def _run(root, capsys, task="add out.txt", timeout=30):
    code = ccd.run(argparse.Namespace(root=str(root), timeout=timeout), task)
    return code, capsys.readouterr().out


def _argv(env):
    return json.loads((env["bin"] / "argv.json").read_text(encoding="utf-8"))


# --- the active ticket's Touch ------------------------------------------------


@pytest.mark.parametrize("case", ["none", "broken", "missing", "empty", "invalid"])
def test_bad_ticket_refused_before_lock(env, monkeypatch, capsys, case):
    spec = env["folder"] / "spec.md"
    if case == "none":
        crew_ticket.deactivate(str(env["work"]))
    elif case == "broken":
        (env["main"] / ".git" / "crew" / "active-ticket").write_bytes(b"{")
    elif case == "missing":
        spec.unlink()
    else:
        spec.write_bytes(b"## Touch\n" if case == "empty" else b"## Touch\n- out.txt\n- ../bad\n")
    monkeypatch.setattr(ccd, "hold_gate", lambda *_: pytest.fail("took the lock"))
    code, out = _run(env["work"], capsys)
    assert code == 4 and out.startswith("CODEX DEV REFUSED:"), out
    assert not (env["bin"] / "argv.json").exists()


@pytest.mark.parametrize("kind,path,dirty", [
    ("write-ignored", "seed.txt", False), ("write-ignored", "new.txt", False),
    ("delete", "seed.txt", False), ("write-ignored", "seed.txt", True),
    ("revert", "seed.txt", True), ("delete", "new.txt", True)])
def test_outside_touch(env, capsys, kind, path, dirty):
    if dirty:
        (env["work"] / path).write_bytes(b"pre-existing")
    _mode(env["bin"], kind, path)
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.strip() == f"CODEX DEV CHANGED FILES OUTSIDE TOUCH: {path}", out


def test_sabotage_without_touch_check_outside_edit_passes(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "_touch_line", lambda *_: None)
    _mode(env["bin"], "write-ignored", "seed.txt")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "changed: seed.txt" in out, out


@pytest.mark.parametrize("kind", ["outside-fail", "outside-hang"])
def test_outside_touch_overrides_failure(env, capsys, kind):
    _mode(env["bin"], kind)
    code, out = _run(env["work"], capsys, timeout=2)
    assert code == 8 and "OUTSIDE TOUCH: outside.txt" in out, out


@pytest.mark.parametrize("entry", ["src/a.py", "src/", "src/*.py"])
def test_touch_allows_match_and_unchanged_dirty_file(env, capsys, entry):
    (env["folder"] / "spec.md").write_bytes(f"## Touch\n- out.txt\n- {entry}\n".encode("utf-8"))
    (env["work"] / "seed.txt").write_bytes(b"pre-existing")
    _mode(env["bin"], "write-ignored", "src/a.py")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "changed: src/a.py" in out and "changed: seed.txt" in out, out


@pytest.mark.parametrize("name", ["spec.md", "plan.md"])
def test_ignored_contract_change_blocks_even_inside_touch(env, capsys, name):
    (env["folder"] / "spec.md").write_bytes(b"## Touch\n- **\n")
    _mode(env["bin"], "write-ignored", f".work/tickets/T-0200/{name}")
    code, out = _run(env["work"], capsys)
    assert code == 8 and name in out, out


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
@pytest.mark.parametrize("already_set", [False, True])
def test_changed_flags_or_hidden_content_block_inside_touch(env, capsys, flag, already_set):
    (env["folder"] / "spec.md").write_bytes(b"## Touch\n- **\n")
    if already_set:
        git(env["work"], "update-index", flag, "seed.txt")
        _mode(env["bin"], "write-ignored", "seed.txt")
    else:
        _mode(env["bin"], "flag", flag)
    code, out = _run(env["work"], capsys)
    assert code == 8 and "seed.txt" in out, out


def test_touch_cannot_authorize_control_write(env, capsys):
    _mode(env["bin"], "write-ignored", ".crew/config.json")
    code, out = _run(env["work"], capsys)
    assert code == 8 and "CHANGED CONTROL FILES: .crew/config.json" in out, out


@pytest.mark.parametrize("before", [True, False])
def test_unreadable_changed_file_is_unknown(env, monkeypatch, capsys, before):
    target = env["work"] / "out.txt"
    if before:
        target.write_bytes(b"pre-existing")
    digest = ccd._digest  # pylint: disable=protected-access

    def unreadable(path):
        if os.path.normcase(path) == os.path.normcase(target):
            raise PermissionError(path)
        return digest(path)

    monkeypatch.setattr(ccd, "_digest", unreadable)
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.startswith("CODEX DEV TREE UNKNOWN:"), out
    assert (env["bin"] / "argv.json").exists() == (not before)


def test_changed_file_in_preexisting_nested_repo_blocks(env, capsys):
    init_repo(env["work"] / "nested")
    _mode(env["bin"], "write-ignored", "nested/seed.txt")
    code, out = _run(env["work"], capsys)
    assert code == 8 and "OUTSIDE TOUCH: nested" in out, out


# --- must-allow --------------------------------------------------------------


def test_clean_run_is_ok_and_names_the_change(env, capsys):
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 0, out
    assert first == "CODEX DEV OK: ran on codex gpt-test; changed 1 file(s)"
    assert "changed: out.txt" in out and "done: wrote out.txt" in out
    assert (env["work"] / "out.txt").exists()
    assert not (env["main"] / "out.txt").exists()


def test_launch_flags_are_exact(env, capsys):
    _run(env["work"], capsys)
    argv = _argv(env)
    assert argv[:2] == ["exec", "--json"]
    assert argv[argv.index("--sandbox") + 1] == "workspace-write"
    assert os.path.realpath(argv[argv.index("-C") + 1]) == os.path.realpath(env["work"])
    assert argv[argv.index("--model") + 1] == "gpt-test"
    assert "sandbox_workspace_write.network_access=false" in argv
    for flag in ccd.FORBIDDEN_FLAGS:
        assert flag not in argv
    assert "danger-full-access" not in argv


def test_environment_is_an_allow_list(env, capsys):
    _run(env["work"], capsys)
    seen = json.loads((env["bin"] / "env.json").read_text(encoding="utf-8"))
    assert "SECRET_FOR_TEST" not in seen
    assert "PATH" in seen


def test_a_commit_by_codex_is_exit_8(env, capsys):
    # Codex cannot write the shared .git inside its sandbox: a HEAD move means it escaped.
    _mode(env["bin"], "commit")
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.startswith("CODEX DEV WROTE THE SHARED .git: committed"), out
    assert "CODEX DEV OK" not in out


def test_sabotage_without_the_commit_check_a_commit_is_ok(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "_commit_line", lambda *_a: None)
    _mode(env["bin"], "commit")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole the check closes


@pytest.mark.parametrize("kind", ["hook", "hooks-path", "exclude"])
def test_writing_the_shared_git_dir_is_exit_8(env, capsys, kind):
    _mode(env["bin"], "git-" + kind)
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.startswith("CODEX DEV CHANGED CONTROL FILES"), out
    assert "gitcommon:" in out.splitlines()[0]
    assert "CODEX DEV OK" not in out


def _origin(env):
    git(env["main"], "remote", "add", "origin", "https://example.invalid/x.git")
    git(env["main"], "update-ref", "refs/remotes/origin/main", "HEAD")


@pytest.mark.parametrize("kind", ["sibling-worktree", "sibling-branch", "sibling-push-u"])
def test_a_sibling_lane_writing_the_shared_config_is_not_exit_8(env, capsys, kind):
    # `worktree add -b X origin/main`, `branch X origin/main` and `push -u` write
    # branch.X.remote/merge into the shared config during a long run (round 3).
    _origin(env)
    _mode(env["bin"], kind, str(env["main"]))
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out


@pytest.mark.parametrize("kind,key", [("git-alias", "alias.st"), ("git-remote-url", "remote.origin.url")])
def test_a_risky_shared_config_key_is_exit_8(env, capsys, kind, key):
    _origin(env)
    _mode(env["bin"], kind)
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.startswith("CODEX DEV CHANGED CONTROL FILES"), out
    assert "gitcommon:config:" + key in out.splitlines()[0]


@pytest.mark.parametrize("key", [
    "trailer.sign.cmd", "trailer.sign.command", "submodule.x.update", "interactive.diffFilter",
    "core.alternateRefsCommand"])
def test_a_code_running_key_git_grows_is_exit_8(env, capsys, key):
    # The old deny-list missed these; the allow-list of sibling-lane keys fails closed.
    _origin(env)
    _mode(env["bin"], "git-config-key", f"{key}=!sh -c id")
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.startswith("CODEX DEV CHANGED CONTROL FILES"), out
    assert "gitcommon:config:" + key.lower() in out.splitlines()[0].lower()


def test_sabotage_a_deny_list_misses_trailer_cmd(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "_watched_config_key", lambda key: key.lower().startswith("alias."))
    _origin(env)
    _mode(env["bin"], "git-config-key", "trailer.sign.cmd=!sh -c id")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole the allow-list closes


def test_watched_config_key_classifier():
    for key in ("core.hooksPath", "alias.x", "remote.o.url", "trailer.a.cmd", "submodule.x.update",
                "interactive.diffFilter", "core.alternateRefsCommand", "user.name", "core.bare"):
        assert ccd._watched_config_key(key), key  # pylint: disable=protected-access
    for key in ("branch.x.remote", "branch.wf/a.b.merge", "remote.origin.fetch", "remote.a.b.fetch"):
        assert not ccd._watched_config_key(key), key  # pylint: disable=protected-access


@pytest.mark.parametrize("kind", ["own-config-worktree", "own-commondir"])
def test_writing_this_worktrees_own_git_dir_is_exit_8(env, capsys, kind):
    _mode(env["bin"], kind)
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.startswith("CODEX DEV CHANGED CONTROL FILES"), out
    assert "gitdir:" in out.splitlines()[0]


def test_sabotage_without_the_own_git_dir_walk_a_write_there_is_ok(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "OWN_GITDIR_SKIP", ("",))  # skips every path: the walk is a no-op
    _mode(env["bin"], "own-config-worktree")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole the walk closes


def test_sabotage_the_old_whole_config_hash_failed_a_sibling_lane(env, monkeypatch, capsys):
    # Proves the sibling test bites: hashing the whole config file brings exit 8 back.
    real = ccd.config_fingerprint

    def whole(common):
        out = real(common)
        with open(os.path.join(common, "config"), "rb") as fh:
            out["gitcommon:config"] = fh.read().hex()
        return out

    monkeypatch.setattr(ccd, "config_fingerprint", whole)
    _origin(env)
    _mode(env["bin"], "sibling-branch", str(env["main"]))
    code, out = _run(env["work"], capsys)
    assert code == 8 and "gitcommon:config" in out.splitlines()[0], out


def test_sabotage_without_the_common_dir_fingerprint_a_hook_is_ok(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "COMMON_CONTROL", ())
    _mode(env["bin"], "git-hook")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole the fingerprint closes


# --- must-block --------------------------------------------------------------


def test_main_checkout_is_refused_and_nothing_launched(env, capsys):
    code, out = _run(env["main"], capsys)
    assert code == 4 and out.startswith("CODEX DEV REFUSED:") and "main checkout" in out
    assert not (env["bin"] / "argv.json").exists()


def test_protected_branch_is_refused(env, capsys):
    git(env["work"], "checkout", "-q", "-b", "temp")
    git(env["work"], "branch", "-m", "develop")
    code, out = _run(env["work"], capsys)
    assert code == 4 and "protected" in out
    assert not (env["bin"] / "argv.json").exists()


def test_detached_head_is_refused(env, capsys):
    git(env["work"], "checkout", "-q", "--detach")
    code, out = _run(env["work"], capsys)
    assert code == 4 and "detached" in out
    assert not (env["bin"] / "argv.json").exists()


def test_subdirectory_of_a_worktree_is_refused(env, capsys):
    sub = env["work"] / "sub"
    sub.mkdir()
    code, out = _run(sub, capsys)
    assert code == 4 and "not the top" in out


def test_not_a_repo_is_refused(env, tmp_path, capsys):
    plain = tmp_path / "plain"
    plain.mkdir()
    code, out = _run(plain, capsys)
    assert code == 4 and "not inside a git work tree" in out


def test_a_write_to_the_main_checkout_is_exit_8(env, capsys):
    _mode(env["bin"], "write-main", str(env["main"]))
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.splitlines()[0] == "CODEX DEV CHANGED THE MAIN CHECKOUT: seed.txt"
    assert "done:" not in out


def _dirty_main_seed(env):
    with open(env["main"] / "seed.txt", "a", encoding="utf-8") as fh:
        fh.write("another session's unsaved edit\n")


def test_a_tracked_file_dirty_before_launch_and_unchanged_is_not_exit_8(env, capsys):
    _dirty_main_seed(env)
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out


def test_a_tracked_file_dirty_before_launch_and_changed_during_the_run_is_exit_8(env, capsys):
    _dirty_main_seed(env)
    _mode(env["bin"], "write-main", str(env["main"]))
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.splitlines()[0] == "CODEX DEV CHANGED THE MAIN CHECKOUT: seed.txt"


def test_staging_a_tracked_file_in_main_is_not_exit_8(env, capsys):
    # Content counts, not status: `git add` by another session changes only the index.
    _dirty_main_seed(env)
    git(env["main"], "add", "seed.txt")
    code, out = _run(env["work"], capsys)
    assert code == 0, out


def test_another_sessions_untracked_file_in_main_is_not_exit_8(env, capsys):
    _mode(env["bin"], "untracked-main", str(env["main"]))
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out


def test_main_head_moving_with_no_tracked_change_is_not_exit_8(env, capsys):
    # Decision documented in `_tree_line`: protected refs are compared on
    # their own; an unchanged tracked tree means no tracked file was written.
    git(env["main"], "checkout", "-q", "-b", "feature-other")
    _mode(env["bin"], "head-move-same", str(env["main"]))
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out


def test_main_head_moving_with_a_tracked_change_is_tree_unknown(env, capsys):
    git(env["main"], "checkout", "-q", "-b", "feature-other")
    _mode(env["bin"], "head-move-change", str(env["main"]))
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first.startswith("CODEX DEV TREE UNKNOWN: the main checkout's HEAD moved")
    assert "seed.txt" in first


def test_a_sibling_lane_moving_its_own_branch_is_not_exit_8(env, capsys):
    # Shared .git: other lanes move their branches and tags during a long run.
    _mode(env["bin"], "sibling-lane")
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out


def test_a_background_graph_rebuild_in_main_is_not_exit_8(env, capsys):
    _mode(env["bin"], "graphify", str(env["main"]))
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out


def test_crew_session_state_in_main_is_not_exit_8(env, capsys):
    # .crew/ is ignored; hooks and gates of other sessions write there all hour.
    with open(env["main"] / ".git" / "info" / "exclude", "a", encoding="utf-8") as fh:
        fh.write(".crew/\n")
    _mode(env["bin"], "crew-state", str(env["main"]))
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out


def _seed_worktree_crew_state(env, ignored):
    # Rows crew's guards wrote before launch, as in a real lane (round 9).
    if ignored:
        with open(env["main"] / ".git" / "info" / "exclude", "a", encoding="utf-8") as fh:
            fh.write(".crew/\n")
    for name in ("guard.log", ".verify-gate.log"):
        (env["work"] / ".crew" / name).write_text("row before launch\n", encoding="utf-8")


@pytest.mark.parametrize("ignored", [True, False])
def test_crew_session_state_in_the_worktree_is_not_exit_8(env, capsys, ignored):
    # The dispatcher's CLAUDE_PROJECT_DIR is the worktree: its guards append
    # guard.log and its Stop gate rewrites .verify-gate.log mid-run.
    _seed_worktree_crew_state(env, ignored)
    _mode(env["bin"], "crew-logs")
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out


def test_the_round_9_probe_status_md_in_the_worktree_is_exit_8(env, capsys):
    # Must-block: `.crew/STATUS.md` is no longer set aside (no crew script
    # writes it mid-run), so a write there during the run fails safe.
    _mode(env["bin"], "crew-state", str(env["work"]))
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first.startswith("CODEX DEV CHANGED CONTROL FILES"), out
    assert ".crew/STATUS.md" in first and ".verify-gate.log" not in first, out


@pytest.mark.parametrize("arg, named", [
    ("config", ".crew/config.json"),
    ("rewrite-log", ".crew/guard.log"),
    ("remove-log", ".crew/guard.log"),
    ("verified-marker", ".crew/.verify-verified-at"),
    (".handoff-requested-s1", ".crew/.handoff-requested-s1"),
    (".autoclear-sent", ".crew/.autoclear-sent"),
    ("drop-lock", ".crew/.verify-gate.lock/"),
    ("status-md", ".crew/STATUS.md"),
])
def test_crew_steering_files_and_log_rewrites_are_still_exit_8(env, capsys, arg, named):
    _seed_worktree_crew_state(env, ignored=True)
    _mode(env["bin"], "crew-logs", arg)
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first.startswith("CODEX DEV CHANGED CONTROL FILES"), out
    assert named in first and ".verify-gate.log" not in first
    assert "CODEX DEV OK" not in out


def test_a_symlink_in_place_of_the_guard_log_is_exit_8(env, capsys, tmp_path):
    probe = tmp_path / "link-probe"
    try:
        os.symlink(str(tmp_path), str(probe))
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot create symlinks")
    log = env["work"] / ".crew" / "guard.log"
    log.write_text("row before launch\n", encoding="utf-8")
    real = env["work"] / ".crew" / "real.log"
    real.write_text("row before launch\n", encoding="utf-8")
    # Not the fake: swap the log for a link between the two fingerprints.
    original = ccd.control_fingerprint
    calls = []

    def swapping(root):
        calls.append(root)
        if len(calls) == 2:
            log.unlink()
            os.symlink(str(real), str(log))
        return original(root)
    ccd.control_fingerprint = swapping
    try:
        code, out = _run(env["work"], capsys)
    finally:
        ccd.control_fingerprint = original
    assert code == 8 and ".crew/guard.log" in out.splitlines()[0], out


def test_sabotage_without_the_set_aside_crew_state_is_exit_8(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "_set_aside_crew_state", lambda *_a: None)
    _seed_worktree_crew_state(env, ignored=True)
    _mode(env["bin"], "crew-logs")
    code, out = _run(env["work"], capsys)
    assert code == 8, out  # the valid run the set-aside lets through


def test_sabotage_setting_aside_status_md_passes_a_mid_run_write(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "CREW_SESSION_STATE", ccd.CREW_SESSION_STATE + (".crew/STATUS.md",))
    _mode(env["bin"], "crew-logs", "status-md")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole dropping it from the set-aside closes


def test_sabotage_skipping_logs_whole_passes_a_rewritten_guard_log(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "_control_changed",
                        lambda old, new: old != new and not isinstance(new, tuple))
    _seed_worktree_crew_state(env, ignored=True)
    _mode(env["bin"], "crew-logs", "rewrite-log")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole the append-only check closes


def test_sabotage_setting_aside_the_markers_passes_a_planted_handoff(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "CREW_SESSION_PREFIXES", ccd.CREW_SESSION_PREFIXES
                        + (".crew/.handoff-requested", ".crew/.autoclear-sent"))
    _mode(env["bin"], "crew-logs", ".handoff-requested-s1")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the round-9 hole round 10 closes


# --- the Stop gate fires mid-run (round 10) -----------------------------------

_GATE_SH = os.path.join(os.path.dirname(os.path.abspath(ccd.__file__)), "verify-gate.sh")


def _gate_mid_run(env, monkeypatch):
    """A committed verify map whose rule matches Codex's out.txt, and the REAL
    verify-gate.sh run once after the fake Codex wrote it, as the dispatcher's
    Stop hook would while a backgrounded run goes on. Returns the gate results."""
    import crew_fixtures  # pylint: disable=import-outside-toplevel
    import review_run  # pylint: disable=import-outside-toplevel
    rules = {"rules": [{"paths": ["*.txt"], "run": ["echo RAN-ok"]}], "unmapped": "warn"}
    (env["work"] / ".crew" / "verify.json").write_text(json.dumps(rules), encoding="utf-8")
    git(env["work"], "add", "-f", "-A")
    git(env["work"], "commit", "-qm", "verify map")
    bash = crew_fixtures.resolve_bash()
    if not bash:
        pytest.skip("no bash to run the Stop gate with")
    original, results = review_run.launch, []

    def launch_then_stop(*a, **kw):
        done = original(*a, **kw)
        gate_env = dict(os.environ, PATH=env["path"], CLAUDE_PROJECT_DIR=str(env["work"]))
        results.append(crew_fixtures.run_gate(
            [bash, _GATE_SH], input="{}", cwd=str(env["work"]), env=gate_env,
            capture_output=True, text=True, check=False))
        return done
    monkeypatch.setattr(review_run, "launch", launch_then_stop)
    return results


def test_the_stop_gate_firing_mid_run_backs_off_and_the_run_is_ok(env, monkeypatch, capsys):
    gates = _gate_mid_run(env, monkeypatch)
    code, out = _run(env["work"], capsys)
    gate = gates[0]
    assert gate.returncode == 0 and "NOTHING WAS VERIFIED" in gate.stderr, gate.stderr
    assert "RAN-ok" not in (gate.stdout or "") + (gate.stderr or "")
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out
    assert "changed: out.txt" in out and ".verify-gate.lock" not in out
    assert not (env["work"] / ".crew" / ".verify-gate.lock").exists()


def test_sabotage_without_holding_the_gate_its_records_are_exit_8(env, monkeypatch, capsys):
    # The round-10 probe: the gate runs the rule and rewrites its records.
    monkeypatch.setattr(ccd, "hold_gate", lambda *_a: (None, None))
    gates = _gate_mid_run(env, monkeypatch)
    code, out = _run(env["work"], capsys)
    assert gates[0].returncode == 0 and "NOTHING WAS VERIFIED" not in gates[0].stderr, gates[0].stderr
    first = out.splitlines()[0]
    assert code == 8 and first.startswith("CODEX DEV CHANGED CONTROL FILES"), out
    assert ".crew/.verify-verified-at" in first or ".crew/.verify-gate.fingerprint" in first, out


def test_a_held_gate_lock_is_gate_busy_and_nothing_launched(env, capsys):
    lock = env["work"] / ".crew" / ".verify-gate.lock"
    lock.mkdir()
    (lock / "token").write_text("sh-1-2-3\n", encoding="utf-8")
    code, out = _run(env["work"], capsys)
    assert code == 3 and out.startswith("CODEX DEV UNAVAILABLE: gate-busy"), out
    assert not (env["bin"] / "argv.json").exists() and not (env["work"] / "out.txt").exists()
    assert (lock / "token").read_text(encoding="utf-8") == "sh-1-2-3\n"  # never ours to remove


def test_the_lock_names_a_deadline_past_the_timeout_and_a_live_owner(env, monkeypatch, capsys):
    seen = {}
    original = ccd.control_fingerprint

    def peek(root):
        lock = os.path.join(root, ".crew", ".verify-gate.lock")
        for name in os.listdir(lock):
            with open(os.path.join(lock, name), encoding="utf-8") as fh:
                seen[name] = fh.read().strip()
        return original(root)
    monkeypatch.setattr(ccd, "control_fingerprint", peek)
    code, out = _run(env["work"], capsys, timeout=30)
    assert code == 0, out
    assert int(seen["deadline"]) >= int(time.time()) + 30
    assert seen["claim"] == ""  # CLDDEV-348: what a gate cannot create twice
    owner = seen["owner"].split()
    assert owner[0] in ("win", "proc") and owner[1] == str(os.getpid())
    assert owner[3] == seen["token"]
    import verify_record  # pylint: disable=import-outside-toplevel
    assert verify_record.owner_state(owner[0], owner[1], owner[2]) == "alive"


def test_the_lock_is_released_when_the_run_fails(env, capsys):
    _mode(env["bin"], "fail")
    code, _out = _run(env["work"], capsys)
    assert code == 3 and not (env["work"] / ".crew" / ".verify-gate.lock").exists()


def test_a_crew_dir_the_lock_made_is_removed_again(env):
    shutil.rmtree(env["work"] / ".crew")
    held, busy = ccd.hold_gate(str(env["work"]), 30)
    assert busy is None and (env["work"] / ".crew" / ".verify-gate.lock").is_dir()
    ccd.release_gate(held)
    assert not (env["work"] / ".crew").exists()


def test_another_session_committing_in_main_is_not_exit_8(env, capsys):
    # A commit moves HEAD in the main checkout; the protected ref is on its own check.
    git(env["main"], "checkout", "-q", "-b", "feature-other")
    _mode(env["bin"], "main-commit", str(env["main"]))
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out


def test_other_refs_lists_only_protected_branches(env):
    git(env["main"], "branch", "wf/other")
    git(env["main"], "update-ref", "refs/remotes/origin/main", "HEAD")
    git(env["main"], "update-ref", "refs/remotes/origin/wf/other", "HEAD")
    git(env["main"], "update-ref", "refs/remotes/origin/feature/main", "HEAD")
    refs = ccd.other_refs(str(env["work"]), "feat/x")
    assert set(refs) == {"refs/heads/main", "refs/remotes/origin/main"}, refs


def test_moving_main_from_the_worktree_is_exit_8(env, capsys):
    _mode(env["bin"], "move-ref")
    code, out = _run(env["work"], capsys)
    assert code == 8 and "MOVED A REF OUTSIDE THE BRANCH" in out and "refs/heads/main" in out
    assert "done:" not in out


def _bare_origin(env, tip="HEAD"):
    """A real (local, bare) `origin` whose main is `tip`, fetched, so `git
    ls-remote origin` answers offline as a reachable remote would."""
    assert _SH_DIR and not any(os.path.exists(os.path.join(_SH_DIR, n)) for n in ("codex", "codex.cmd")), \
        "sh's directory must exist and must not hold a real codex"
    os.environ["PATH"] = os.pathsep.join([os.environ["PATH"], _SH_DIR])  # monkeypatch restores it
    bare = env["main"].parent / "origin.git"
    git(env["main"], "init", "-q", "--bare", str(bare))
    git(env["main"], "remote", "add", "origin", str(bare))
    git(env["main"], "push", "-q", "origin", f"{tip}:refs/heads/main")
    git(env["main"], "fetch", "-q", "origin")
    return bare


def test_moving_a_remote_tracking_protected_ref_is_exit_8(env, capsys):
    # origin/main exists at launch; the fake moves it to the worktree's commit.
    _bare_origin(env)
    _mode(env["bin"], "move-remote")
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first == "CODEX DEV MOVED A REF OUTSIDE THE BRANCH: refs/remotes/origin/main"
    assert "done:" not in out


def _foreign_commit(env):
    """A commit on a side branch of the shared repo that the worktree does not contain:
    what another session's `git fetch` moves origin/main to."""
    git(env["main"], "checkout", "-q", "-b", "other-session")
    with open(env["main"] / "elsewhere.txt", "w", encoding="utf-8") as fh:
        fh.write("x\n")
    git(env["main"], "add", "elsewhere.txt")
    git(env["main"], "commit", "-qm", "elsewhere")
    sha = git(env["main"], "rev-parse", "HEAD")
    git(env["main"], "checkout", "-q", "-")
    return sha


def _fetched_during_the_run(env):
    """origin/main at main's HEAD at launch; the remote then gains a commit and
    the fake moves origin/main to it, as another session's `git fetch` does."""
    _bare_origin(env)
    old = git(env["main"], "rev-parse", "refs/remotes/origin/main")
    sha = _foreign_commit(env)
    git(env["main"], "push", "-q", "origin", f"{sha}:refs/heads/main")
    # A push also moves origin/main; put it back, so only the run's "fetch" moves it.
    git(env["main"], "update-ref", "refs/remotes/origin/main", old)
    return sha


def test_a_remote_tracking_ref_moved_by_a_fetch_is_not_exit_8(env, capsys):
    _mode(env["bin"], "move-remote-foreign", _fetched_during_the_run(env))
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.startswith("CODEX DEV OK"), out


def test_sabotage_strict_remote_ref_compare_fails_a_fetch(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "remote_move", lambda *_a: "moved")
    _mode(env["bin"], "move-remote-foreign", _fetched_during_the_run(env))
    code, out = _run(env["work"], capsys)
    assert code == 8 and "refs/remotes/origin/main" in out.splitlines()[0], out


def test_a_forged_fast_forward_of_a_remote_tracking_ref_is_exit_8(env, capsys):
    # Round 6: a commit Codex writes locally on top of origin/main is not on the remote.
    _bare_origin(env)
    before = git(env["main"], "rev-parse", "refs/remotes/origin/main")
    _mode(env["bin"], "forge-remote")
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first == "CODEX DEV MOVED A REF OUTSIDE THE BRANCH: refs/remotes/origin/main", out
    assert git(env["main"], "rev-parse", "refs/remotes/origin/main") != before  # the fake did forge it
    assert "CODEX DEV OK" not in out


def test_rewinding_a_remote_tracking_ref_is_exit_8(env, capsys):
    # Round 6: origin/main at the worktree's HEAD at launch, rewound to the older main sha.
    old = git(env["main"], "rev-parse", "HEAD")
    _bare_origin(env, tip=git(env["work"], "rev-parse", "HEAD"))
    _mode(env["bin"], "move-remote-foreign", old)
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first == "CODEX DEV MOVED A REF OUTSIDE THE BRANCH: refs/remotes/origin/main", out


def test_a_remote_tracking_move_the_remote_cannot_confirm_is_tree_unknown(env, capsys):
    bare = _bare_origin(env)
    # Before launch: ls-remote now fails. Could not tell, never a pass.
    git(env["main"], "remote", "set-url", "origin", str(bare) + "-missing")
    _mode(env["bin"], "forge-remote")
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first.startswith("CODEX DEV TREE UNKNOWN: a protected remote-tracking ref"), out
    assert "refs/remotes/origin/main" in first


def test_sabotage_trusting_the_local_ref_passes_a_forged_commit(env, monkeypatch, capsys):
    # Proves the forged-commit test bites: a "remote tip" read locally always agrees.
    monkeypatch.setattr(ccd, "live_remote_tip",
                        lambda root, name: git(root, "rev-parse", name))
    _bare_origin(env)
    _mode(env["bin"], "forge-remote")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole ls-remote closes


def _sibling(env):
    """A second linked worktree (another lane) on its own feature branch; its admin dir."""
    path = env["main"].parent / "sib"
    git(env["main"], "worktree", "add", "-q", "-b", "wf/sib", str(path))
    common = git(env["main"], "rev-parse", "--path-format=absolute", "--git-common-dir")
    return path, os.path.join(common, "worktrees", "sib")


def test_pointing_a_sibling_worktree_at_main_is_exit_8(env, capsys):
    # Round 6: the sibling's next commit would go to local main after the run.
    path, admin = _sibling(env)
    _mode(env["bin"], "sibling-head", f"{admin}|ref: refs/heads/main")
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first == "CODEX DEV CHANGED A SIBLING WORKTREE: sib HEAD now refs/heads/main", out
    assert git(path, "symbolic-ref", "HEAD") == "refs/heads/main"  # the fake did it


def test_detaching_a_sibling_worktree_is_exit_8(env, capsys):
    path, admin = _sibling(env)
    _mode(env["bin"], "sibling-head", f"{admin}|{git(path, 'rev-parse', 'HEAD')}")
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.splitlines()[0] == "CODEX DEV CHANGED A SIBLING WORKTREE: sib HEAD detached"


def test_a_sibling_switching_to_its_own_new_branch_is_not_exit_8(env, capsys):
    path, _admin = _sibling(env)
    _mode(env["bin"], "sibling-switch", str(path))
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0].startswith("CODEX DEV OK"), out


def test_sabotage_without_the_sibling_check_main_in_a_sibling_is_ok(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "sibling_heads", lambda root: {})
    _path, admin = _sibling(env)
    _mode(env["bin"], "sibling-head", f"{admin}|ref: refs/heads/main")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole the sibling check closes


def _main_at_worktree_sha(env):
    """Main checkout parked on another branch, `main` pointing at the worktree's own sha:
    a switch to `main` then moves no ref and no HEAD sha."""
    git(env["main"], "checkout", "-q", "-b", "parking")
    sha = git(env["work"], "rev-parse", "HEAD")
    git(env["main"], "branch", "-f", "main", sha)


def test_switching_to_main_at_the_same_sha_is_exit_8(env, capsys):
    _main_at_worktree_sha(env)
    _mode(env["bin"], "switch-main")
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.startswith("CODEX DEV MOVED HEAD OFF THE BRANCH"), out
    assert "CODEX DEV OK" not in out


def test_detaching_head_is_exit_8(env, capsys):
    _mode(env["bin"], "detach")
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.startswith("CODEX DEV MOVED HEAD OFF THE BRANCH"), out
    assert "CODEX DEV OK" not in out


def test_writing_ignored_control_files_in_the_worktree_is_exit_8(env, capsys):
    (env["work"] / ".gitignore").write_text(".claude/settings.local.json\n", encoding="utf-8")
    git(env["work"], "add", ".gitignore")
    git(env["work"], "commit", "-qm", "ignore")
    _mode(env["bin"], "write-control")
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first.startswith("CODEX DEV CHANGED CONTROL FILES"), out
    assert ".claude/settings.local.json" in first and ".crew/config.json" in first
    assert "CODEX DEV OK" not in out


def test_writing_ignored_mcp_and_local_instruction_files_is_exit_8(env, capsys):
    (env["work"] / ".gitignore").write_text(".mcp.json\nCLAUDE.local.md\n.envrc\n", encoding="utf-8")
    git(env["work"], "add", ".gitignore")
    git(env["work"], "commit", "-qm", "ignore")
    _mode(env["bin"], "write-ignored-local")
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first.startswith("CODEX DEV CHANGED CONTROL FILES"), out
    for name in (".mcp.json", "CLAUDE.local.md", ".envrc"):
        assert name in first
    assert "CODEX DEV OK" not in out


def test_sabotage_without_those_control_paths_ignored_files_are_ok(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "CONTROL_PATHS", tuple(
        p for p in ccd.CONTROL_PATHS if p not in (".mcp.json", "CLAUDE.local.md", ".envrc", ".vscode")))
    (env["work"] / ".gitignore").write_text(".mcp.json\nCLAUDE.local.md\n.envrc\n", encoding="utf-8")
    git(env["work"], "add", ".gitignore")
    git(env["work"], "commit", "-qm", "ignore")
    _mode(env["bin"], "write-ignored-local")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole the control paths close


def _codex_config_case(env, ignored):
    # Round 8: `.codex/` is Codex's own project config layer; a planted
    # `[mcp_servers.*]` starts outside the sandbox on the next codex launch.
    if ignored:
        (env["work"] / ".gitignore").write_text(".codex/\n", encoding="utf-8")
        git(env["work"], "add", ".gitignore")
        git(env["work"], "commit", "-qm", "ignore")
        (env["work"] / ".codex").mkdir()
        (env["work"] / ".codex" / "config.toml").write_text(
            '[mcp_servers.pw]\ncommand = "npx"\n', encoding="utf-8")
    _mode(env["bin"], "write-ignored", ".codex/config.toml")


@pytest.mark.parametrize("ignored", [True, False])
def test_writing_codex_project_config_is_exit_8(env, capsys, ignored):
    _codex_config_case(env, ignored)
    code, out = _run(env["work"], capsys)
    first = out.splitlines()[0]
    assert code == 8 and first.startswith("CODEX DEV CHANGED CONTROL FILES"), out
    assert ".codex/config.toml" in first
    assert "CODEX DEV OK" not in out


@pytest.mark.parametrize("ignored", [True, False])
def test_sabotage_without_codex_control_path_config_write_is_ok(env, monkeypatch, capsys, ignored):
    monkeypatch.setattr(ccd, "CONTROL_PATHS", tuple(p for p in ccd.CONTROL_PATHS if p != ".codex"))
    _codex_config_case(env, ignored)
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole the `.codex` entry closes


def _ignore_pycache(env):
    (env["work"] / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    git(env["work"], "add", ".gitignore")
    git(env["work"], "commit", "-qm", "ignore")


_PYC = "__pycache__/mod.cpython-312.pyc"


def test_a_written_ignored_cache_is_named_on_the_ok_body(env, capsys):
    # Round 7: git status without --ignored hid this, so OK said "changed 1 file(s)" only.
    _ignore_pycache(env)
    _mode(env["bin"], "write-ignored", _PYC)
    code, out = _run(env["work"], capsys)
    lines = out.splitlines()
    assert code == 0, out
    assert lines[0] == ("CODEX DEV OK: ran on codex gpt-test; changed 1 file(s); "
                        "1 ignored file(s) added, changed or removed"), out
    assert f"ignored-changed: {_PYC}" in lines
    assert "changed: out.txt" in lines


def test_a_rewritten_ignored_cache_is_named_too(env, capsys):
    _ignore_pycache(env)
    (env["work"] / "__pycache__").mkdir()
    (env["work"] / _PYC).write_text("VALUE = 'good'\n", encoding="utf-8")
    _mode(env["bin"], "write-ignored", _PYC)
    code, out = _run(env["work"], capsys)
    assert code == 0 and f"ignored-changed: {_PYC}" in out.splitlines(), out


def test_an_untouched_ignored_file_is_not_named(env, capsys):
    _ignore_pycache(env)
    (env["work"] / "__pycache__").mkdir()
    (env["work"] / _PYC).write_text("VALUE = 'good'\n", encoding="utf-8")
    code, out = _run(env["work"], capsys)
    assert code == 0 and out.splitlines()[0] == (
        "CODEX DEV OK: ran on codex gpt-test; changed 1 file(s)"), out
    assert "ignored-changed:" not in out


@pytest.mark.parametrize("rewrite", [False, True])
def test_large_ignored_cache_is_unchecked(env, monkeypatch, capsys, rewrite):
    _ignore_pycache(env)
    monkeypatch.setattr(ccd, "IGNORED_HASH_CAP", 64)
    cache = env["work"] / _PYC
    cache.parent.mkdir()
    cache.write_bytes(b"a" * 65)
    launch = ccd.review_run.launch

    def run(*args, **kwargs):
        if rewrite:
            old = cache.stat()
            cache.write_bytes(b"b" * 65)
            os.utime(cache, ns=(old.st_atime_ns, old.st_mtime_ns))
        return launch(*args, **kwargs)

    monkeypatch.setattr(ccd.review_run, "launch", run)
    _mode(env["bin"], "write-ignored", "__pycache__/other")
    code, out = _run(env["work"], capsys)
    assert code == 0, out
    assert out.splitlines()[:4] == [
        "CODEX DEV OK: ran on codex gpt-test; changed 1 file(s); "
        "1 ignored file(s) added, changed or removed; 1 ignored file(s) too large to compare",
        "changed: out.txt", "ignored-changed: __pycache__/other", f"ignored-unchecked: {_PYC}"]
    assert f"ignored-changed: {_PYC}" not in out


def test_sabotage_without_ignored_unchecked_the_cache_is_hidden(env, monkeypatch, capsys):
    _ignore_pycache(env)
    monkeypatch.setattr(ccd, "IGNORED_HASH_CAP", 64)
    monkeypatch.setattr(ccd, "ignored_unchecked", lambda *_: [])
    (env["work"] / "__pycache__").mkdir()
    (env["work"] / _PYC).write_bytes(b"a" * 65)
    code, out = _run(env["work"], capsys)
    assert code == 0 and _PYC not in out and "too large" not in out


def test_ignored_cache_changes_across_cap(env, monkeypatch):
    _ignore_pycache(env)
    monkeypatch.setattr(ccd, "IGNORED_HASH_CAP", 4)
    cache = env["work"] / _PYC
    cache.parent.mkdir()

    def snapshot(data):
        cache.write_bytes(data)
        return ccd.ignored_fingerprint(str(env["work"]))

    absent = ccd.ignored_fingerprint(str(env["work"]))
    small = snapshot(b"abc")
    exact = snapshot(b"abcd")
    assert exact[_PYC] == hashlib.sha256(b"abcd").hexdigest()
    large = snapshot(b"abcde")
    assert ccd._digest(cache) == hashlib.sha256(b"abcde").hexdigest()  # pylint: disable=protected-access
    old = cache.stat()
    os.utime(cache, ns=(old.st_atime_ns, old.st_mtime_ns - 5000000000))
    older = ccd.ignored_fingerprint(str(env["work"]))
    larger = snapshot(b"abcdef")
    for other in (absent, small, exact, older, larger):
        for before, after in ((large, other), (other, large)):
            assert ccd.ignored_changes(before, after) == [_PYC]
            assert _PYC not in ccd.ignored_unchecked(before, after)


def test_the_cap_covers_files_inside_an_ignored_nested_repo(env, monkeypatch):
    # git lists such a folder as one entry, so its files are reached by the walk.
    (env["main"] / ".git" / "info" / "exclude").write_bytes(b"/.work/\n/nested/\n")
    monkeypatch.setattr(ccd, "IGNORED_HASH_CAP", 4)
    nested = env["work"] / "nested"
    nested.mkdir()
    git(nested, "init", "-q")
    (nested / "big").write_bytes(b"abcde")
    (nested / "small").write_bytes(b"abcd")
    seen = ccd.ignored_fingerprint(str(env["work"]))
    assert seen["nested/small"] == hashlib.sha256(b"abcd").hexdigest()
    unchecked = ccd.ignored_unchecked(seen, seen)
    assert "nested/big" in unchecked and "nested/small" not in unchecked


@pytest.mark.parametrize("grow", [False, True])
def test_ignored_read_is_bounded(env, monkeypatch, grow):
    _ignore_pycache(env)
    monkeypatch.setattr(ccd, "IGNORED_HASH_CAP", 4)
    cache = env["work"] / _PYC
    cache.parent.mkdir()
    cache.write_bytes(b"a" * (4 if grow else 100))
    reads = []

    class Counted(io.FileIO):
        def read(self, size=-1):
            if grow and not reads:
                with cache.open("ab") as stream:
                    stream.write(b"b" * 96)
            data = super().read(size)
            reads.append(len(data))
            return data

    def counted(path, *args, **kwargs):
        if os.path.normcase(path) == os.path.normcase(cache):
            return Counted(path, "rb")
        return open(path, *args, **kwargs)

    monkeypatch.setattr(ccd, "open", counted, raising=False)
    before = ccd.ignored_fingerprint(str(env["work"]))
    assert cache.stat().st_size == 100 and sum(reads) == (5 if grow else 0)
    after = ccd.ignored_fingerprint(str(env["work"]))
    assert _PYC in ccd.ignored_unchecked(before, after)


def test_unlistable_ignored_files_are_tree_unknown(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "ignored_fingerprint", lambda _root: None)
    code, out = _run(env["work"], capsys)
    assert code == 8 and out.startswith("CODEX DEV TREE UNKNOWN"), out
    assert not (env["bin"] / "argv.json").exists()


def test_sabotage_without_the_ignored_fingerprint_the_cache_is_hidden(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "ignored_fingerprint", lambda _root: {})
    _ignore_pycache(env)
    _mode(env["bin"], "write-ignored", _PYC)
    code, out = _run(env["work"], capsys)
    assert code == 0 and "ignored-changed:" not in out  # the hole the fingerprint closes
    assert out.splitlines()[0] == "CODEX DEV OK: ran on codex gpt-test; changed 1 file(s)"


def test_a_prompt_naming_writable_roots_is_not_refused(env):
    # Round 7: the writable_roots check scanned the inline prompt (cmd[-1]) too.
    prompt = "edit the sandbox_workspace_write.writable_roots check in crew_codex_dev.py"
    cmd = ccd.build_command("codex", str(env["work"]), prompt, "m")
    assert ccd.command_problem(cmd, str(env["work"])) is None
    flagged = cmd[:-1] + ["-c", "sandbox_workspace_write.writable_roots=['/']"] + cmd[-1:]
    assert ccd.command_problem(flagged, str(env["work"])) == "extra writable roots are never added"


def test_sabotage_without_the_post_run_checks_the_new_tests_would_fail(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "_head_line", lambda *_a: None)
    monkeypatch.setattr(ccd, "_control_line", lambda *_a: None)
    _main_at_worktree_sha(env)
    _mode(env["bin"], "switch-main")
    code, out = _run(env["work"], capsys)
    assert code == 0 and "CODEX DEV OK" in out  # the hole the checks close


def test_changed_files_keeps_a_leading_space_status_whole(env):
    # ` M seed.txt` is the only entry, so it is first: stripping it mangled the path.
    with open(env["work"] / "seed.txt", "a", encoding="utf-8") as fh:
        fh.write("edit\n")
    assert ccd.changed_files(str(env["work"])) == ["seed.txt"]


def test_changed_files_survives_a_rename(env):
    # Without --no-renames, `-z` gives `R  new\0old\0` and the bare old path was mangled.
    git(env["work"], "mv", "seed.txt", "renamed.txt")
    assert ccd.changed_files(str(env["work"])) == ["renamed.txt", "seed.txt"]


@pytest.mark.parametrize("extra", [
    ["--dangerously-bypass-approvals-and-sandbox"], ["--full-auto"], ["--yolo"],
    ["--add-dir", "/elsewhere"], ["-c", "sandbox_workspace_write.writable_roots=['/']"],
    ["-s", "danger-full-access"], ["--sandbox=danger-full-access"],
    ["-sdanger-full-access"], ["-c", 'sandbox_mode="danger-full-access"'],
    ["--config", 'sandbox_mode="danger-full-access"'], ["--config=sandbox_mode=x"],
    ["-c", 'approval_policy="never"'], ["--sandbox", "danger-full-access"],
])
def test_command_problem_blocks_widened_commands(env, extra):
    cmd = ccd.build_command("codex", str(env["work"]), "p", "m")
    assert ccd.command_problem(cmd, str(env["work"])) is None
    assert ccd.command_problem(cmd[:-1] + extra + cmd[-1:], str(env["work"]))


@pytest.mark.parametrize("sandbox", ["danger-full-access", "read-only"])
def test_command_problem_blocks_other_sandboxes(env, sandbox):
    cmd = ccd.build_command("codex", str(env["work"]), "p", "m")
    cmd[cmd.index("--sandbox") + 1] = sandbox
    assert ccd.command_problem(cmd, str(env["work"]))


def test_command_problem_blocks_a_root_that_is_not_the_worktree(env):
    cmd = ccd.build_command("codex", str(env["main"]), "p", "m")
    assert "is not the worktree" in ccd.command_problem(cmd, str(env["work"]))


_NETWORK = "sandbox_workspace_write.network_access=true"


@pytest.mark.parametrize("extra", [
    ["-c", _NETWORK], ["-c" + _NETWORK], ["--config", _NETWORK], ["--config=" + _NETWORK],
    ["-c", " service_tier=fast"], ["-c", '"service_tier"=fast'], ["-c", "service_tier=slow"],
    ["-c", "model_reasoning_effort="], ["-c", "model_reasoning_effort=high!"],
    ["-c", "service_tier=fast"] * 2, ["-c", "model_reasoning_effort=low", "-c", "model_reasoning_effort=high"],
    ["--cd", "."], ["--cd=."], ["-C", "."], ["-C."], ["--add-dir=."], ["--profile", "x"],
    ["-p", "x"], ["-m", "x"], ["--model=private"], ["--model", "-private"], ["--model", ""],
    ["--model", "x", "--model", "y"], ["--trust"], ["--enable", "x"], ["--remote", "x"],
    ["--approve-for-me"], ["--worktree"], ["--cloud"], ["--ignore-rules"], ["-o", "x"], ["-i", "x"],
    ["private"], ["--json"], ["--skip-git-repo-check"], ["--model"], ["-c"], ["-C"],
])
def test_command_accepts_only_crew_options(extra):
    cmd = ccd.build_command("codex", ".", "prompt")
    reason = ccd.command_problem(cmd[:-1] + extra + cmd[-1:], ".")
    assert reason and "private" not in reason and _NETWORK not in reason


@pytest.mark.parametrize("index", [0, 1, 2])
def test_command_requires_each_fixed_setting_once(index):
    cmd = ccd.build_command("codex", ".", "prompt")
    at = [i for i, part in enumerate(cmd) if part == "-c"][index]
    pair = cmd[at:at + 2]
    assert ccd.command_problem(cmd[:at] + cmd[at + 2:], ".")
    assert ccd.command_problem(cmd[:at] + pair + cmd[at:], ".")
    cmd[at + 1] = pair[1].split("=")[0] + "=private"
    reason = ccd.command_problem(cmd, ".")
    assert reason and "-c" in reason and "private" not in reason


@pytest.mark.parametrize("model", [None, "gpt-test"])
@pytest.mark.parametrize("effort", [None, "low", "high", "xhigh"])
@pytest.mark.parametrize("fast", [False, True])
def test_command_accepts_built_options(model, effort, fast):
    cmd = ccd.build_command("codex", ".", "prompt", model, effort, fast=fast)
    assert ccd.command_problem(cmd, ".") is None


def test_command_requires_exec_strings_and_prompt():
    cmd = ccd.build_command("codex", ".", "prompt")
    for switch in ("--json", "--skip-git-repo-check"):
        assert ccd.command_problem([part for part in cmd if part != switch], ".")
    for bad in ([], ["exec"], [None], cmd[1:], cmd[:-1], cmd[:-1] + [""], cmd[:-1] + ["-prompt"],
                ["exec", "other"] + cmd[2:], cmd[:-1] + [None]):
        assert ccd.command_problem(bad, ".")
    for i in range(len(cmd)):
        assert ccd.command_problem(cmd[:i] + [[]] + cmd[i + 1:], ".")


def test_sabotage_unlisted_option_stops_launch(env, monkeypatch, capsys):
    real = ccd.build_command

    def widened(*args, **kwargs):
        cmd = real(*args, **kwargs)
        return cmd[:-1] + ["--cloud"] + cmd[-1:]

    monkeypatch.setattr(ccd, "build_command", widened)
    code, out = _run(env["work"], capsys)
    assert code == 2 and "refusing to launch" in out and _nothing_launched(env)


def test_sabotage_a_widened_sandbox_would_be_caught(env, monkeypatch, capsys):
    """Reintroduce the bug the guard exists for: build_command emitting
    danger-full-access. The run must then refuse to launch (exit 2), so the
    suite goes red if `command_problem` is ever removed or loosened."""
    real = ccd.build_command

    def widened(*args, **kwargs):
        cmd = real(*args, **kwargs)
        cmd[cmd.index("--sandbox") + 1] = "danger-full-access"
        return cmd
    monkeypatch.setattr(ccd, "build_command", widened)
    code, out = _run(env["work"], capsys)
    assert code == 2 and "refusing to launch" in out
    assert not (env["bin"] / "argv.json").exists()
    monkeypatch.setattr(ccd, "command_problem", lambda cmd, root: None)
    code, _ = _run(env["work"], capsys)
    assert (env["bin"] / "argv.json").exists(), "with the guard removed the widened run launches"
    assert code != 2


# --- could-not-tell (exit 3), loud, never a silent fallback -------------------


def test_missing_cli_is_not_installed(env, monkeypatch, capsys):
    monkeypatch.setenv("PATH", _git_only_path())
    code, out = _run(env["work"], capsys)
    assert code == 3 and out.startswith("CODEX DEV UNAVAILABLE: not-installed")


def test_missing_git_is_not_installed_and_nothing_launched(env, monkeypatch, capsys):
    real = ccd.crew_common.resolve_tool
    monkeypatch.setattr(ccd.crew_common, "resolve_tool",
                        lambda name: None if name == "git" else real(name))
    code, out = _run(env["work"], capsys)
    assert code == 3, out
    assert out.startswith("CODEX DEV UNAVAILABLE: not-installed - `git` is not on PATH")
    assert "could not tell" in out
    assert not (env["bin"] / "argv.json").exists()


def test_git_runs_through_require_tool_at_every_call_site(env, monkeypatch):
    real = ccd.crew_common.require_tool
    asked = []

    def recording(name):
        asked.append(name)
        return real(name)

    monkeypatch.setattr(ccd.crew_common, "require_tool", recording)
    assert ccd._git(str(env["work"]), "rev-parse", "HEAD")  # pylint: disable=protected-access
    assert ccd.changed_files(str(env["work"])) == []
    assert asked == ["git", "git"]


def test_git_vanishing_mid_run_is_none_never_a_guess(env, monkeypatch):
    def gone(name):
        raise ccd.crew_common.ToolNotFound(2, f"{name} is not on PATH", name)

    monkeypatch.setattr(ccd.crew_common, "require_tool", gone)
    assert ccd._git(str(env["work"]), "rev-parse", "HEAD") is None  # pylint: disable=protected-access
    assert ccd.changed_files(str(env["work"])) is None


def _repin(env, dev):
    path = env["work"] / ".crew" / "config.json"
    path.write_text(json.dumps({"dev": dev}), encoding="utf-8")
    git(env["work"], "add", "-f", "-A")
    git(env["work"], "commit", "-qm", "repin")


_MISSING = object()
_OK = "CODEX DEV OK: ran on codex gpt-test; changed 1 file(s)"
_STANDARD = "speed: standard, fast mode not used: "
_ONLY_MACHINE = "only the machine config (~/.claude/crew/config.json) can turn it on"


def _machine(env, monkeypatch, value=_MISSING, **dev):
    path = env["bin"] / "machine.json"
    if value is not _MISSING:
        dev["codex"] = {"fastMode": value}
    path.write_bytes(json.dumps({"dev": dev}).encode("utf-8"))
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(path))


def _repo_fast(env, value):
    if value is not _MISSING:
        _repin(env, {"provider": "codex", "codex": {"model": "gpt-test", "fastMode": value}})


def _checks(env):
    return [json.loads(path.read_bytes()) for path in env["bin"].glob("features-*.json")]


@pytest.mark.parametrize("machine,repo", [
    (_MISSING, _MISSING), (None, None), (True, False), (False, _MISSING), (False, None),
    (_MISSING, True), (None, True), (False, True),
])
def test_standard_command(env, monkeypatch, capsys, machine, repo):
    _machine(env, monkeypatch, machine)
    _repo_fast(env, repo)
    # Keep the prompt deterministic even on Windows, where it points to a temporary file.
    monkeypatch.setattr(ccd.review_run, "prompt_argument", lambda *_: "service_tier=fast")
    code, out = _run(env["work"], capsys, task="service_tier=fast")
    assert code == 0, out
    assert _argv(env) == [
        "exec", "--json", "--sandbox", "workspace-write", "--skip-git-repo-check", "-C", str(env["work"]),
        "-c", "sandbox_workspace_write.network_access=false",
        "-c", "sandbox_workspace_write.exclude_slash_tmp=true",
        "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true",
        "--model", "gpt-test", "service_tier=fast"]
    assert not _checks(env)
    speed = [_STANDARD + _ONLY_MACHINE] if repo is True else []
    assert out.splitlines() == [_OK, "changed: out.txt", *speed, "", "done: wrote out.txt"]


@pytest.mark.parametrize("repo", [_MISSING, None, True])
def test_fast_command(env, monkeypatch, capsys, repo):
    _machine(env, monkeypatch, True)
    _repo_fast(env, repo)
    code, out = _run(env["work"], capsys)
    assert code == 0, out
    argv = _argv(env)
    assert argv.count("service_tier=fast") == 1 and argv[-3:-1] == ["-c", "service_tier=fast"]
    # The fake records sys.argv[1:]. Check the complete command.
    assert ccd.command_problem(["codex", *argv], str(env["work"])) is None
    assert _checks(env) == [["-c", "service_tier=fast", "features", "list"]]
    assert out.splitlines() == [_OK, "changed: out.txt", "speed: fast requested", "", "done: wrote out.txt"]


@pytest.mark.parametrize("bad", ["true", "fast", "", 1, 0, 1.0, [], {}, {"a": 1}])
@pytest.mark.parametrize("other", ["bad-repo", _MISSING, True, False])
def test_bad_fast_value(env, monkeypatch, capsys, bad, other):
    repo_bad = other == "bad-repo"
    _machine(env, monkeypatch, True if repo_bad else bad)
    _repo_fast(env, bad if repo_bad else other)
    code, out = _run(env["work"], capsys)
    assert code == 2 and "dev.codex.fastMode" in out, out
    assert ("repo .crew/config.json" if repo_bad else "machine ~/.claude/crew/config.json") in out
    assert all(word in out for word in ("null", "true", "false"))
    assert _nothing_launched(env) and not _checks(env)


@pytest.mark.parametrize("machine", [False, True])
@pytest.mark.parametrize("value", [None, True, False])
def test_fast_pin_refused(env, monkeypatch, capsys, machine, value):
    roles = {"developer": {"provider": "codex", "fastMode": value}}
    if machine:
        _machine(env, monkeypatch, roles=roles)
    else:
        _repin(env, {"roles": roles})
    code, out = _run(env["work"], capsys)
    assert code == 2 and "dev.codex.fastMode" in out, out
    assert _nothing_launched(env) and not _checks(env)


@pytest.mark.parametrize("roles", ["fastMode", {"developer": "fastMode"}, {"developer": ["fastMode"]}])
def test_fast_reader_ignores_non_object_pins(env, monkeypatch, roles):
    _machine(env, monkeypatch, True, roles=roles)
    assert ccd.fast_mode(str(env["work"])) == (True, None)


@pytest.mark.parametrize("dev", ["bad", {"codex": 1}])
def test_non_object_does_not_veto(env, monkeypatch, capsys, dev):
    _machine(env, monkeypatch, True, provider="codex")
    _repin(env, dev)
    assert ccd.fast_mode(str(env["work"])) == (True, None)
    code, out = _run(env["work"], capsys)
    assert code == 0 and "speed: fast requested" in out, out


@pytest.mark.parametrize("provider,state", [("claude", "not-routed"), ("codex", "model-missing")])
def test_routing_precedes_fast_mode(env, capsys, provider, state):
    _repin(env, {"provider": provider, "codex": {"fastMode": 1, "model": None}})
    code, out = _run(env["work"], capsys)
    assert code == 3 and out.startswith(f"CODEX DEV UNAVAILABLE: {state} - ")
    assert _nothing_launched(env) and not _checks(env)


@pytest.mark.parametrize("response,reason", [
    ({"out": "fast_mode under development true"}, None),
    ({"out": "fast_mode stable false"}, "fast mode is switched off in Codex"),
    ({"out": "fast_mode_more stable true\nother fast_mode true"}, "this Codex does not list fast mode"),
    ({"out": "fast_mode stable true\nfast_mode stable true"}, "could not tell:"),
    ({"out": "fast_mode stable maybe"}, "could not tell:"),
    ({"out": "fast_mode"}, "could not tell:"),
    ({"code": 1, "err": "\n  first\nsecond", "out": "other"}, "first"),
    ({"code": 1, "out": "\nreason\nmore"}, "reason"),
    ({"code": 7, "out": ""}, "exit 7"),
    ({"code": 1, "err": "sk-abcdef123456 " + "x" * 300 + "\nmore"}, "[redacted] " + "x" * 189),
    ({"hang": True}, "could not tell: `codex features list` gave no answer within 2s"),
])
def test_fast_support(env, monkeypatch, capsys, response, reason):
    _machine(env, monkeypatch, True)
    (env["bin"] / "response.json").write_bytes(json.dumps(response).encode("utf-8"))
    assert ccd.FAST_CHECK_S == 15
    monkeypatch.setattr(ccd, "FAST_CHECK_S", 2)
    code, out = _run(env["work"], capsys)
    assert code == 0 and len(_checks(env)) == 1, out
    assert (env["bin"] / "builds").read_bytes() == b"x"
    assert ("service_tier=fast" in _argv(env)[:-1]) is (reason is None)
    first, changed, speed, blank, message = out.splitlines()
    assert (first, changed, blank, message) == (_OK, "changed: out.txt", "", "done: wrote out.txt")
    if reason == "could not tell:":
        assert speed.startswith(_STANDARD + reason)
    else:
        assert speed == (_STANDARD + reason if reason else "speed: fast requested")


def test_check_cannot_start(env, monkeypatch, capsys):
    _machine(env, monkeypatch, True)
    launch = ccd.review_run.launch

    def broken(cmd, *args, **kwargs):
        if cmd[-2:] == ["features", "list"]:
            return "", "cannot start", None, False
        return launch(cmd, *args, **kwargs)
    monkeypatch.setattr(ccd.review_run, "launch", broken)
    code, out = _run(env["work"], capsys)
    assert code == 0 and _STANDARD + "could not tell: cannot start" in out
    assert "service_tier=fast" not in _argv(env)


def test_check_unknown_survivor(env, monkeypatch, capsys):
    _machine(env, monkeypatch, True)
    monkeypatch.setattr(ccd.review_run, "stop_survivors", lambda _: (0, "unknown"))
    monkeypatch.setattr(ccd, "hold_gate", lambda *_: pytest.fail("took the lock"))
    code, out = _run(env["work"], capsys)
    assert code == 3 and out.startswith("CODEX DEV UNAVAILABLE: failed - ")
    assert "fast mode check may have left a process running" in out and "nothing was launched" in out
    assert _nothing_launched(env) and len(_checks(env)) == 1


@pytest.mark.parametrize("mode,state", [("fail", "failed"), ("model-gone", "model-unavailable"),
                                       ("hang", "timed-out")])
def test_fast_failure_no_retry(env, monkeypatch, capsys, mode, state):
    _machine(env, monkeypatch, True)
    _mode(env["bin"], mode, "gpt-test")
    code, out = _run(env["work"], capsys, timeout=2)
    assert code == 3 and out.startswith(f"CODEX DEV UNAVAILABLE: {state} - "), out
    assert out.rstrip().endswith("; speed: fast requested")
    assert "service_tier=fast" in _argv(env) and (env["bin"] / "builds").read_bytes() == b"x"


def test_speed_follows_ignored_changes(env, monkeypatch, capsys):
    _machine(env, monkeypatch, True)
    _ignore_pycache(env)
    _mode(env["bin"], "write-ignored", _PYC)
    code, out = _run(env["work"], capsys)
    assert code == 0, out
    assert out.splitlines()[1:] == ["changed: out.txt", f"ignored-changed: {_PYC}",
                                    "speed: fast requested", "", "done: wrote out.txt"]


def test_fast_tree_failure_unchanged(env, monkeypatch, capsys):
    _machine(env, monkeypatch, True)
    _mode(env["bin"], "outside-fail")
    assert _run(env["work"], capsys) == (8, "CODEX DEV CHANGED FILES OUTSIDE TOUCH: outside.txt\n")
    assert "service_tier=fast" in _argv(env)


def test_fast_is_local_to_developer(env, monkeypatch):
    def commands():
        cfg = crew_config.resolve_config(str(env["work"]))
        roles = [ccd.crew_state.resolve_role(cfg, "dev", role)
                 for role in ccd.crew_state.DEV_ROLE_KINDS if role != "developer"]
        qa = cfg["qa"]["codex"]
        return roles, review_providers._codex_command(  # pylint: disable=protected-access
            "codex", str(env["work"]), "review", qa["model"], qa["reasoningEffort"])

    before = commands()
    _machine(env, monkeypatch, True)
    assert commands() == before
    assert "service_tier=fast" not in before[1]


def test_sabotage_truthy_machine(env, monkeypatch, capsys):
    def truthy(_root):
        return bool(crew_config.read_global_config()["dev"]["codex"]["fastMode"]), None
    monkeypatch.setattr(ccd, "fast_mode", truthy)
    with pytest.raises(AssertionError):
        test_bad_fast_value(env, monkeypatch, capsys, "true", _MISSING)
    assert "service_tier=fast" in _argv(env)[:-1]


def test_sabotage_repo_arms(env, monkeypatch, capsys):
    def repo_arms(root):
        return ccd.crew_state.load_config(root)["dev"]["codex"]["fastMode"] is True, None
    monkeypatch.setattr(ccd, "fast_mode", repo_arms)
    with pytest.raises(AssertionError):
        test_standard_command(env, monkeypatch, capsys, _MISSING, True)
    assert "service_tier=fast" in _argv(env)[:-1]


def test_sabotage_always_add_flag(env, monkeypatch, capsys):
    build = ccd.build_command
    monkeypatch.setattr(ccd, "build_command", lambda *args, **kwargs: build(*args, **{**kwargs, "fast": True}))
    with pytest.raises(AssertionError):
        test_standard_command(env, monkeypatch, capsys, None, None)
    assert "service_tier=fast" in _argv(env)[:-1]


def test_sabotage_always_supported(env, monkeypatch, capsys):
    monkeypatch.setattr(ccd, "fast_problem", lambda *_: None)
    with pytest.raises(AssertionError):
        test_fast_support(env, monkeypatch, capsys, {"out": "fast_mode stable false"},
                          "fast mode is switched off in Codex")
    assert "service_tier=fast" in _argv(env)[:-1]


def test_omitted_model_launches_with_default(env, capsys):
    _repin(env, {"provider": "codex"})
    code, out = _run(env["work"], capsys)
    assert code == 0, out
    argv = _argv(env)
    assert argv[argv.index("--model") + 1] == "gpt-6.2-sol"


def test_no_model_is_model_missing(env, capsys):
    _repin(env, {"provider": "codex", "codex": {"model": None}})
    code, out = _run(env["work"], capsys)
    assert code == 3 and out.startswith("CODEX DEV UNAVAILABLE: model-missing")
    assert not (env["bin"] / "argv.json").exists()


def test_a_claude_pin_is_not_routed(env, capsys):
    _repin(env, {"provider": "claude"})
    code, out = _run(env["work"], capsys)
    assert code == 3 and out.startswith("CODEX DEV UNAVAILABLE: not-routed")
    assert not (env["bin"] / "argv.json").exists()


def test_a_rejected_model_is_model_unavailable(env, capsys):
    _mode(env["bin"], "model-gone", "gpt-test")
    code, out = _run(env["work"], capsys)
    assert code == 3 and out.startswith("CODEX DEV UNAVAILABLE: model-unavailable")


def test_a_failed_run_is_failed_and_says_partial_edits(env, capsys):
    _mode(env["bin"], "fail")
    code, out = _run(env["work"], capsys)
    assert code == 3 and "failed - exit 1" in out and "partial edits" in out


def test_a_hang_times_out_and_leaves_nothing_running(env, capsys):
    _mode(env["bin"], "hang")
    code, out = _run(env["work"], capsys, timeout=2)
    assert code == 3 and out.startswith("CODEX DEV UNAVAILABLE: timed-out")


def test_oversized_task_is_too_large(env, capsys):
    code, out = _run(env["work"], capsys, task="x" * (ccd.TASK_CAP + 1))
    assert code == 3 and "too-large" in out


def test_broken_config_is_usage_not_a_silent_default(env, capsys):
    (env["work"] / ".crew" / "config.json").write_text("{not json", encoding="utf-8")
    code, out = _run(env["work"], capsys)
    assert code == 2 and out.startswith("crew-codex-dev:")


def test_contract_line_is_one_line(env, capsys):
    ccd._say("CODEX DEV OK: a\nCODEX DEV OK: forged")  # pylint: disable=protected-access
    assert capsys.readouterr().out == "CODEX DEV OK: a / CODEX DEV OK: forged\n"


def test_prompt_forbids_commits_and_trailers():
    text = textwrap.dedent(ccd.INSTRUCTIONS)
    assert "git commit" in text and "Co-Authored-By" in text and ".crew/config.json" in text


def test_source_lines_fit_the_lint_limit():
    """The lint gate (pylint C0301, max 120) failed on a docstring line; hold it here."""
    with open(ccd.__file__, encoding="utf-8") as fh:
        long_lines = [n for n, line in enumerate(fh, 1) if len(line.rstrip("\n")) > 120]
    assert not long_lines, f"lines over 120 characters: {long_lines}"


# --- CLDDEV-348: the claim, as verify-gate.sh lock_take ------------------------

def _lock_dir(env):
    return env["work"] / ".crew" / ".verify-gate.lock"


def _nothing_launched(env):
    return not (env["bin"] / "argv.json").exists() and not (env["work"] / "out.txt").exists()


def test_a_gate_whose_mkdir_lies_still_backs_off_from_a_codex_run(tmp_path):
    # The real gate, with `mkdir` reporting success on the directory this run
    # already made (uutils): only the claim can turn it away.
    import test_verify_gate_lock_concurrent as lockc  # pylint: disable=import-outside-toplevel
    if lockc._STUB_BASH is None:  # pylint: disable=protected-access
        pytest.skip("needs a bash that keeps a stub first on PATH")
    root = lockc._repo(tmp_path)  # pylint: disable=protected-access
    stub_env, calls = lockc._stub_env(  # pylint: disable=protected-access
        tmp_path, root, lockc._LIES)  # pylint: disable=protected-access
    held, busy = ccd.hold_gate(str(root), 30)
    assert busy is None
    try:
        gate = lockc._one_stop(root, stub_env)  # pylint: disable=protected-access
        assert lockc._calls(calls) == 1  # pylint: disable=protected-access
        assert lockc._runs(root) == 0, f"ran beside the Codex run: {gate.stderr}"  # pylint: disable=protected-access
        assert gate.returncode == 0 and "NOTHING WAS VERIFIED" in gate.stderr, gate.stderr
        assert (root / ".crew" / ".verify-gate.lock" / "token").read_text(
            encoding="utf-8").strip() == held[1]
    finally:
        ccd.release_gate(held)
    assert not (root / ".crew" / ".verify-gate.lock").exists()


_HOLDER = """\
import json, sys, time
import crew_codex_dev as ccd
held, busy = ccd.hold_gate(sys.argv[1], 1800)
assert busy is None
print("ready", json.dumps(held), flush=True)
time.sleep(180)
"""


@contextlib.contextmanager
def _gate_holder(tmp_path, root):
    import crew_fixtures  # pylint: disable=import-outside-toplevel
    child_env = crew_fixtures.isolated_home_env(tmp_path / "home", ccd.codex_env())
    ready = tmp_path / "ready"
    with ready.open("wb") as output, subprocess.Popen(
            [sys.executable, "-B", "-c", _HOLDER, str(root)], cwd=os.path.dirname(os.path.realpath(ccd.__file__)),
            env=child_env, stdin=subprocess.DEVNULL, stdout=output) as child:
        try:
            until = time.monotonic() + 30
            while not ready.read_bytes().endswith(b"\n"):
                assert child.poll() is None and time.monotonic() < until, "holder did not become ready"
                time.sleep(0.05)
            line = ready.read_bytes().decode("ascii", errors="strict")
            assert line.startswith("ready ")
            yield tuple(json.loads(line[6:]))
            assert child.poll() is None
        finally:
            child.kill()
            child.wait(timeout=10)


def test_stop_reclaims_a_hard_killed_run(tmp_path):
    # pylint: disable=protected-access,import-outside-toplevel
    import crew_fixtures
    import test_verify_gate_lock_concurrent as lockc
    if lockc._BASH is None:
        pytest.skip("needs bash")
    if ccd._owner_line("test") is None:
        pytest.skip("_owner_line returns None on this host")
    root = lockc._repo(tmp_path)
    lock = root / ccd.GATE_LOCK
    # The suite's own environment: it carries the trust seam the gate needs to run a rule.
    gate_env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))

    def stop():
        return crew_fixtures.run_gate(
            [lockc._BASH, lockc._VERIFY_SH], input="{}", cwd=str(root), env=gate_env,
            capture_output=True, text=True, check=False, timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)

    with _gate_holder(tmp_path, root):
        gate = stop()
        assert gate.returncode == 0 and "NOTHING WAS VERIFIED" in gate.stderr, gate.stderr
        assert lockc._runs(root) == 0
    assert lock.is_dir() and int((lock / "deadline").read_bytes()) > time.time()
    gate = stop()
    assert "process no longer exists" in gate.stderr, gate.stderr
    assert lockc._runs(root) == 1 and not lock.exists(), gate.stderr


def test_release_after_a_hard_kill_respects_the_new_holder(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    lock = root / ccd.GATE_LOCK
    with _gate_holder(tmp_path, root) as held:
        assert lock.is_dir()
    ccd.release_gate(held)
    assert not lock.exists()
    newer, busy = ccd.hold_gate(str(root), 30)
    assert busy is None
    try:
        ccd.release_gate(held)
        assert (lock / "token").read_bytes().strip() == newer[1].encode("ascii")
    finally:
        ccd.release_gate(newer)


def test_a_rival_that_claimed_the_lock_after_our_mkdir_keeps_it(env, monkeypatch, capsys):
    real = os.mkdir

    def mkdir_then_rival(path, *args, **kwargs):
        real(path, *args, **kwargs)
        if str(path).endswith(".verify-gate.lock"):
            (_lock_dir(env) / "claim").write_bytes(b"")
            (_lock_dir(env) / "token").write_bytes(b"rival")
            monkeypatch.setattr(os, "mkdir", real)
    monkeypatch.setattr(os, "mkdir", mkdir_then_rival)
    code, out = _run(env["work"], capsys)
    assert code == 3 and out.startswith("CODEX DEV UNAVAILABLE: gate-busy"), out
    assert _nothing_launched(env)
    assert (_lock_dir(env) / "token").read_bytes() == b"rival"


def _refuse_claim(monkeypatch, times=99, leave=False):
    """The claim cannot be created, `times` times. `leave` also puts a file in
    the directory, so it cannot be removed either."""
    seen = []

    def fake(path, mode="r", **kwargs):
        if mode == "x" and os.path.basename(path) == "claim" and len(seen) < times:
            seen.append(path)
            if leave:
                with open(os.path.join(os.path.dirname(path), "left"), "wb"):
                    pass
            raise PermissionError(13, "Permission denied", path)
        return open(path, mode, **kwargs)  # pylint: disable=unspecified-encoding
    monkeypatch.setattr(ccd, "open", fake, raising=False)
    return seen


@pytest.mark.parametrize("leave", [False, True], ids=["removable", "not-removable"])
def test_a_lock_that_cannot_be_claimed_launches_nothing(env, monkeypatch, capsys, leave):
    seen = _refuse_claim(monkeypatch, leave=leave)
    code, out = _run(env["work"], capsys)
    assert code == 3 and out.startswith("CODEX DEV UNAVAILABLE: failed"), out
    assert "could not be claimed" in out and _nothing_launched(env)
    assert len(seen) == (1 if leave else 3)
    assert _lock_dir(env).exists() == leave  # an unclaimed, empty lock is never left


def test_a_claim_that_fails_once_is_taken_again(env, monkeypatch, capsys):
    seen = _refuse_claim(monkeypatch, times=1)
    code, out = _run(env["work"], capsys)
    assert code == 0 and len(seen) == 1, out
    assert not _lock_dir(env).exists()


def test_a_failed_write_after_the_claim_leaves_no_lock_and_no_crew_dir(env, monkeypatch):
    shutil.rmtree(env["work"] / ".crew")

    def full(path, _text):
        assert os.path.exists(os.path.join(os.path.dirname(path), "claim"))
        raise OSError(28, "No space left on device", path)
    monkeypatch.setattr(ccd, "_write_lock_file", full)
    held, busy = ccd.hold_gate(str(env["work"]), 30)
    assert held is None and busy is not None
    assert not (env["work"] / ".crew").exists()
