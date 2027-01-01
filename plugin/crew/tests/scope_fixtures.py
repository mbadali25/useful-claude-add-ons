"""Throwaway repositories, tickets and hook runners for the crew 1.0 T3 suites
(test_crew_ticket.py, test_scope_guard.py, test_completion_audit.py).

Everything is built under pytest's tmp_path. Nothing here touches the real
repository, its git directory, or ~/.claude. Two flavours are offered, the
Python module and the `.sh`; the `.ps1` third went with L-0869, which deleted
the scope-guard, completion-audit and approval-hook twins.
"""
import json
import os
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import crew_ticket
import repo_template
from review_fixtures import git, init_repo

SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access
PWSH = crew_fixtures.resolve_pwsh()
# FLAVOURS runs both by default: the per-shell parity sample uses it.
# FLAVOUR_MATRIX runs the module by default and `sh` as `slow` (conftest.py) --
# every other flavoured test uses it. The ids are the same.
#
# There used to be a third flavour, `ps1`. The only hooks these fixtures drive
# are scope_guard, completion_audit and approval_hook, and L-0869 deleted all
# three `.ps1` twins: on Windows the dispatcher runs their `.sh` through a
# strictly resolved Git Bash, and has since L-0727 slice 2. A `ps1` entry here
# would now point `run_hook` at a file that does not exist.
FLAVOURS = ("module", "sh")
FLAVOUR_MATRIX = ("module", pytest.param("sh", marks=crew_fixtures.SLOW))

needs_pwsh = pytest.mark.skipif(PWSH is None, reason="pwsh not installed - the .ps1 "
                                "flavour was NOT run")

SPEC = """# {ticket}

## Intent
Change the widget.

## Exclusions
Nothing else.

## Evidence
- src/app.py:1

## Unknowns
None.

## Touch
{touch}

## Acceptance checks
- [ ] tests pass
"""

PLAN = """# Plan

### Step 1
Files: {files}
Test: pytest
Risk: low
"""


def _build_repo(root):
    """The committed part of `make_repo`; copied per test by `repo_template`."""
    init_repo(root)
    (root / ".gitignore").write_text(".work/\n.crew/\n", encoding="utf-8")
    for rel in ("src/app.py", "other/keep.py", "secret/x.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x = 1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")


def make_repo(tmp_path, mode="block", name="r"):
    """A git repo with `.crew/config.json` carrying `scope.mode`, a tracked
    `src/app.py` and `other/keep.py`, and `.work/` ignored."""
    root = repo_template.make("scope", _build_repo, tmp_path / name)
    (root / ".crew").mkdir()
    if mode is not None:
        (root / ".crew" / "config.json").write_text(
            json.dumps({"scope": {"mode": mode}}), encoding="utf-8")
    return root


def make_ticket(root, ticket="T-1", touch=("src/**",), files=None, activate=True):
    folder = root / ".work" / "tickets" / ticket
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "direction.md").write_text("go\n", encoding="utf-8")
    (folder / "spec.md").write_text(
        SPEC.format(ticket=ticket, touch="\n".join(f"- `{t}`" for t in touch)),
        encoding="utf-8")
    (folder / "plan.md").write_text(
        PLAN.format(files=", ".join(files or ["src/app.py"])), encoding="utf-8")
    if activate:
        crew_ticket.activate(str(root), ticket)
    return folder


def approve_as_user(root, ticket="T-1"):
    """Approve the way the user does: a `/crew:approve <id>` prompt through
    approval_hook.py's module entry point (the receipt says `user-prompt`)."""
    import approval_hook  # pylint: disable=import-outside-toplevel
    code = approval_hook.handle(prompt(root, f"/crew:approve {ticket}"))
    assert code == 0, f"approval_hook refused {ticket}"


def prompt(root, text, session="sess-1"):
    return {"hook_event_name": "UserPromptSubmit", "prompt": text, "cwd": str(root),
            "session_id": session, "prompt_id": "p-1"}


def ready(root, ticket="T-1", touch=("src/**",), record_base=True):
    """A ticket made, activated, approved and with its scope base recorded."""
    make_ticket(root, ticket, touch)
    approve_as_user(root, ticket)
    if record_base:
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "scope_base.py"),
                        "--root", str(root), "--record", ticket],
                       check=True, capture_output=True, stdin=subprocess.DEVNULL)


def env_for(root, **extra):
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    env.update(extra)
    return env


MODULE_PYTHON = sys.executable   # the `module` flavour; a suite that needs CREW_TEST_START_FILE sets the seam python


def run_hook(flavour, stem, payload, root):
    """Run one hook flavour. `stem` is `scope_guard` or `completion_audit`.
    Returns (code, stdout, stderr) as text."""
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    dashed = stem.replace("_", "-")
    if flavour == "module":
        cmd = [MODULE_PYTHON, os.path.join(SCRIPTS, stem + ".py")]
        env = env_for(root)
    elif flavour == "sh":
        cmd = [crew_fixtures.resolve_bash() or "bash", os.path.join(SCRIPTS, dashed + ".sh")]
        env = env_for(root)
        # As the dispatcher does: a slow PATH walk on a busy machine ends in "no usable python" (CLDDEV-429).
        env.setdefault("CREW_PYTHON", sys.executable)
    else:
        # Named rather than silently skipped: a `ps1` flavour used to land here
        # and L-0869 deleted the three `.ps1` these fixtures could run. A new
        # flavour that reaches this branch is a mistake in the parametrize list,
        # not a machine without a shell, and must not read as a pass.
        raise AssertionError(
            f"unknown hook flavour {flavour!r}; scope_fixtures runs 'module' and 'sh'. "
            "The '.ps1' flavour went with L-0869 - on Windows the dispatcher runs "
            "the '.sh' through Git Bash.")
    done = subprocess.run(cmd, input=data, cwd=str(root), capture_output=True, env=env,
                          check=False, timeout=120)
    return (done.returncode, done.stdout.decode("utf-8", "replace"),
            done.stderr.decode("utf-8", "replace"))


def edit(root, path, tool="Write"):
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    tool_input = {key: str(path)}
    if tool == "MultiEdit":
        tool_input["edits"] = [{"old_string": "x", "new_string": "y"}]
    return {"hook_event_name": "PreToolUse", "tool_name": tool,
            "tool_input": tool_input, "cwd": str(root)}


def stop(root, active=False):
    return {"hook_event_name": "Stop", "stop_hook_active": active, "cwd": str(root)}


def common_dir(root):
    return crew_ticket.common_dir(str(root))


def archive_ticket(root, ticket="T-1"):
    """Move `.work/tickets/<ticket>` into `.work/tickets/Complete/<ticket>` the
    way `crew_tracker.py archive` does (L-0509): one `os.rename`."""
    tickets = os.path.join(str(root), ".work", "tickets")
    os.makedirs(os.path.join(tickets, "Complete"), exist_ok=True)
    os.rename(os.path.join(tickets, ticket), os.path.join(tickets, "Complete", ticket))
    return os.path.join(tickets, "Complete", ticket)


def both_places(root, ticket="T-1"):
    """A half-finished archive: the ticket folder live AND under Complete/."""
    import shutil  # pylint: disable=import-outside-toplevel
    tickets = os.path.join(str(root), ".work", "tickets")
    os.makedirs(os.path.join(tickets, "Complete"), exist_ok=True)
    shutil.copytree(os.path.join(tickets, ticket), os.path.join(tickets, "Complete", ticket))
