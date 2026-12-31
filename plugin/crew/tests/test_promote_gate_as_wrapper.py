"""`_promote_gate.py --as-wrapper` answers what promote-gate.sh answers (CLDDEV-338, P1).

The wrapper decides a few things before it starts python: an unusable project folder, a map that is not
a regular file, no map in the checkout or at HEAD, and the framing round the gate's own exit statuses.
The mode answers those in python. The dispatcher uses it where the map is not a regular file, and the
promote suites use it for every Bash call; it is what replaces the wrapper.

Each case runs both routes against the same fixture: the text below is the wrapper's, recorded, and the
mode must give the same exit code and the same stderr.
"""
import json
import os
import pathlib
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import _promote_gate
import crew_fixtures
from _train_base import TRAIN_BASE, train_base_repo

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "scripts"
BASH = crew_fixtures.resolve_bash()
needs_bash = pytest.mark.skipif(BASH is None, reason="no MSYS/POSIX bash")

_DEPLOY = "deploy-prod"
_MAP = json.dumps({"environments": {"prod": {
    "deploy": [_DEPLOY], "rollback": "none", "rollbackReason": "the fixture deploys nothing",
    "requireReview": False, "reviewReason": "the fixture deploys nothing",
    "reviewWaiverSha": TRAIN_BASE}}})

_IRREGULAR = ("PROMOTION BLOCKED: .crew/verify.json is not a regular file (a FIFO, socket or device), so "
              "crew cannot read the deployment map without hanging. This is not a pass. Replace it with "
              "the map file.")
_UNREADABLE_TAIL = """\
  The reason is printed above this line, on stderr, by the check itself
  - or, if nothing is there, the check crashed and the traceback is.
  This is NOT a pass. Crew cannot tell whether this command deploys,
  so it cannot tell whether a pre-deploy gate applies to it. Fix the
  JSON, or delete .crew/verify.json if this repo should not be gated.
"""


def _git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def _repo(tmp_path, body=_MAP, name="repo"):
    """A committed repo whose HEAD holds `body` as its map (None: no map at all)."""
    root = tmp_path / name
    train_base_repo(root)
    (root / ".crew").mkdir()
    (root / ".gitignore").write_text(".work/\n.crew/*\n!.crew/verify.json\n", encoding="utf-8")
    if body is not None:
        (root / ".crew" / "verify.json").write_text(body, encoding="utf-8", newline="\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture")
    return root


def _run(route, root, command=_DEPLOY, tool="Bash", project=None, cwd=None):
    payload = json.dumps({"tool_name": tool, "tool_input": {"command": command}})
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root) if project is None else project)
    for name in ("CREW_HEAD_MAP", "CREW_MAP_DIRTY", "CREW_GATE_START"):
        env.pop(name, None)
    return crew_fixtures.run_guard(SCRIPTS, "promote-gate", route, input=payload, env=env,
                                   cwd=str(cwd or root))


def _both(root, **kwargs):
    """The mode's answer, held to the wrapper's on the same fixture. The in-flight marker an allow
    writes is compared and removed between the two."""
    marker = root / ".crew" / ".deploy-in-flight"
    wrapper = _run("wrapper", root, **kwargs)
    marked = marker.exists()
    if marked:
        marker.unlink()
    module = _run("module", root, **kwargs)
    assert (module.returncode, module.stderr) == (wrapper.returncode, wrapper.stderr)
    assert marker.exists() == marked
    return module


def _link(target, link):
    try:
        os.symlink(target, link, target_is_directory=os.path.isdir(target))
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"this host cannot make a symlink: {exc}")


# --- an unusable project folder ---------------------------------------------


@needs_bash
def test_a_project_folder_that_cannot_be_entered_is_the_wrappers_exit_0(tmp_path):
    root = _repo(tmp_path)

    done = _both(root, project=str(tmp_path / "gone"))

    assert (done.returncode, done.stderr) == (0, "")


@needs_bash
def test_a_project_folder_that_is_a_file_is_the_wrappers_exit_0(tmp_path):
    root = _repo(tmp_path)

    done = _both(root, project=str(root / ".gitignore"))

    assert (done.returncode, done.stderr) == (0, "")


@needs_bash
def test_the_project_folder_is_entered_from_another_cwd(tmp_path):
    root = _repo(tmp_path)
    (root / ".crew" / "verify.json").unlink()

    done = _both(root, cwd=tmp_path)

    assert done.returncode == 2, done.stderr


@needs_bash
@pytest.mark.skipif(os.name != "nt", reason="a /c/... project dir is a Git Bash spelling")
def test_a_git_bash_spelling_of_the_project_folder_is_not_read_as_unusable(tmp_path):
    root = _repo(tmp_path)
    (root / ".crew" / "verify.json").unlink()
    posix = "/" + root.drive[0].lower() + root.as_posix()[2:]

    done = _run("module", root, project=posix, cwd=tmp_path)

    assert done.returncode == 2, done.stderr


def test_an_msys_path_python_cannot_enter_refuses(tmp_path, monkeypatch, capsys):
    """Windows only in use: there a `/mount/...` folder can be one the wrapper's bash enters."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", "/no-such-mount/project")
    monkeypatch.setattr(_promote_gate, "WINDOWS", True)

    assert _promote_gate.wrapper_entry("{}") == 2

    assert "crew cannot enter the project folder" in capsys.readouterr().err


# --- no map in the checkout -------------------------------------------------


@needs_bash
def test_no_map_anywhere_is_an_opt_out(tmp_path):
    done = _both(_repo(tmp_path, None))

    assert (done.returncode, done.stderr) == (0, "")


@needs_bash
def test_a_folder_that_is_no_repository_is_an_opt_out(tmp_path):
    root = tmp_path / "plain"
    (root / ".crew").mkdir(parents=True)

    done = _both(root)

    assert (done.returncode, done.stderr) == (0, "")


@needs_bash
def test_a_repository_with_no_commit_is_an_opt_out(tmp_path):
    root = tmp_path / "unborn"
    root.mkdir()
    _git(root, "init", "-q")

    done = _both(root)

    assert (done.returncode, done.stderr) == (0, "")


@needs_bash
def test_a_map_deleted_but_committed_still_gates(tmp_path):
    root = _repo(tmp_path)
    (root / ".crew" / "verify.json").unlink()

    done = _both(root)

    assert done.returncode == 2, done.stderr
    assert done.stderr.startswith("PROMOTION BLOCKED (prod):")
    assert "deleted, and committed at HEAD" in done.stderr


@needs_bash
def test_a_map_deleted_but_committed_lets_an_unrelated_command_through(tmp_path):
    root = _repo(tmp_path)
    (root / ".crew" / "verify.json").unlink()

    done = _both(root, command="npm test")

    assert (done.returncode, done.stderr) == (0, "")


@pytest.mark.parametrize("rev", ["HEAD", "HEAD^{tree}", "HEAD:.crew"], ids=["commit", "tree", "subtree"])
def test_a_missing_object_in_a_checkout_refuses(tmp_path, rev):
    root = _repo(tmp_path)
    (root / ".crew" / "verify.json").unlink()
    sha = subprocess.run(["git", "rev-parse", rev], cwd=root, check=True, capture_output=True, text=True,
                         stdin=subprocess.DEVNULL).stdout.strip()
    loose = root / ".git" / "objects" / sha[:2] / sha[2:]
    loose.chmod(0o600)     # git writes objects read-only, which Windows will not unlink
    loose.unlink()

    done = _run("module", root)

    assert done.returncode == 2, done.stderr
    assert "git could not tell whether one is committed" in done.stderr


@pytest.mark.parametrize("status", [124, 127, 128, 2])
def test_git_that_cannot_answer_in_a_checkout_refuses(tmp_path, monkeypatch, capsys, status):
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(_promote_gate, "git", lambda *_a, **_k: (status, ""))

    assert _promote_gate.wrapper_entry("{}") == 2

    assert f"git rev-parse exit {status}" in capsys.readouterr().err


# --- a map that is not a plain file -----------------------------------------


@needs_bash
def test_a_directory_map_refuses(tmp_path):
    root = _repo(tmp_path, None)
    (root / ".crew" / "verify.json").mkdir()

    done = _both(root)

    assert done.returncode == 2, done.stderr
    assert "PROMOTION BLOCKED: .crew/verify.json could not be read as a deployment map (exit " in done.stderr
    assert done.stderr.endswith(_UNREADABLE_TAIL)


@needs_bash
def test_a_directory_where_the_committed_map_was_refuses(tmp_path):
    root = _repo(tmp_path)
    (root / ".crew" / "verify.json").unlink()
    (root / ".crew" / "verify.json").mkdir()

    done = _both(root)

    assert done.returncode == 2, done.stderr


@needs_bash
def test_a_map_that_is_a_link_to_the_map_gates_as_the_map(tmp_path):
    root = _repo(tmp_path, None)
    (root / "map.json").write_text(_MAP, encoding="utf-8")
    _link(root / "map.json", root / ".crew" / "verify.json")

    done = _both(root)

    assert done.returncode == 2, done.stderr
    assert "PROMOTION BLOCKED (prod):" in done.stderr


@needs_bash
def test_a_map_that_is_a_link_to_a_directory_refuses(tmp_path):
    root = _repo(tmp_path, None)
    (root / "maps").mkdir()
    _link(root / "maps", root / ".crew" / "verify.json")

    done = _both(root)

    assert done.returncode == 2, done.stderr


@needs_bash
def test_a_dangling_link_over_a_committed_map_still_gates(tmp_path):
    root = _repo(tmp_path)
    (root / ".crew" / "verify.json").unlink()
    _link(root / "gone.json", root / ".crew" / "verify.json")

    done = _both(root)

    assert done.returncode == 2, done.stderr


@needs_bash
def test_a_dangling_link_with_nothing_committed_is_the_wrappers_opt_out(tmp_path):
    root = _repo(tmp_path, None)
    _link(root / "gone.json", root / ".crew" / "verify.json")

    done = _both(root)

    assert (done.returncode, done.stderr) == (0, "")


@needs_bash
@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this host")
def test_a_fifo_map_refuses_without_opening_it(tmp_path):
    root = _repo(tmp_path, None)
    os.mkfifo(root / ".crew" / "verify.json")

    done = _both(root)

    assert (done.returncode, done.stderr) == (2, _IRREGULAR + "\n")


def test_a_map_that_is_no_file_and_no_directory_refuses(tmp_path, monkeypatch, capsys):
    """The FIFO case on a host that has none."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(_promote_gate.os.path, "exists", lambda path: path == _promote_gate.MAP)
    monkeypatch.setattr(_promote_gate.os.path, "isfile", lambda _path: False)
    monkeypatch.setattr(_promote_gate.os.path, "isdir", lambda _path: False)

    assert _promote_gate.wrapper_entry("{}") == 2

    assert capsys.readouterr().err == _IRREGULAR + "\n"


# --- the wrapper's framing round the gate's statuses ------------------------


@pytest.mark.parametrize("status,code,tail", [
    (0, 0, ""),
    (2, 2, ""),
    (11, 2, "PROMOTION BLOCKED: .crew/verify.json could not be read as a deployment map (exit 1).\n"
            + _UNREADABLE_TAIL),
    (25, 2, "    This is not a pass. Something in .crew/verify.json or a rollback\n"
            "    runbook could not be read - a malformed 'last verified' date does\n"
            "    exactly this. Fix the input and re-run; the traceback is above.\n"),
] + [(other, 2, "PROMOTION BLOCKED: the promote gate (_promote_gate.py) failed to run (exit "
                f"{other}), so crew cannot tell whether this command deploys. This is not a pass. "
                "Its reason is above.\n") for other in (1, 10, 20, 30, 124)])
def test_every_status_is_answered_as_the_wrapper_answers_it(capsys, status, code, tail):
    assert _promote_gate.wrapper_answer(status) == code
    assert capsys.readouterr().err == tail


def test_a_gate_that_crashes_refuses(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(_repo(tmp_path))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", ".")

    def crash(_self, _raw):
        raise RuntimeError("boom")
    monkeypatch.setattr(_promote_gate.Gate, "run", crash)

    assert _promote_gate.wrapper_entry("{}") == 2

    assert "failed to run (exit 1)" in capsys.readouterr().err


@needs_bash
def test_the_payload_ends_at_the_first_nul_as_the_wrapper_reads_it(tmp_path):
    root = _repo(tmp_path)
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": _DEPLOY}}) + "\0 not json"
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
    (root / ".crew" / "verify.json").unlink()

    done = {route: crew_fixtures.run_guard(SCRIPTS, "promote-gate", route, input=payload, env=env,
                                           cwd=str(root)) for route in ("wrapper", "module")}

    assert done["wrapper"].returncode == 2, done["wrapper"].stderr
    assert (done["module"].returncode, done["module"].stderr) == (2, done["wrapper"].stderr)


# --- what the mode does not read --------------------------------------------


def test_a_powershell_call_is_not_read_as_bash(tmp_path):
    done = _run("module", _repo(tmp_path), tool="PowerShell")

    assert done.returncode == 2, done.stderr
    assert "--as-wrapper reads a Bash command only" in done.stderr


@pytest.mark.parametrize("argv", [["--as-wrapper", "--language", "powershell"],
                                  ["--language", "bash", "--as-wrapper"], ["--as-wrapper", "x"]])
def test_the_flag_beside_anything_else_refuses(argv, capsys):
    assert _promote_gate.main(argv) == 2
    assert "PROMOTION BLOCKED" in capsys.readouterr().err


@needs_bash
def test_the_helper_refuses_a_route_it_does_not_know():
    with pytest.raises(ValueError):
        crew_fixtures.run_guard(SCRIPTS, "promote-gate", "neither")
