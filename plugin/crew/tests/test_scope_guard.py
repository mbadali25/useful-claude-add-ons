"""scope_guard.py and its .sh / .ps1 wrappers: the PreToolUse plan-approval +
scope guard. A BLOCKING hook, so every rule has a must-block and a must-allow
case, and each runs through the module, the bash wrapper and the PowerShell
wrapper (pwsh with OS=Windows_NT; skipped, and said so, without pwsh).

Each rule was sabotaged by hand -- see sabotage_scope.py for the mutations.
"""
import json
import os
import pathlib
import shutil

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_ticket
from review_fixtures import git
from scope_fixtures import (FLAVOUR_MATRIX, FLAVOURS, common_dir, edit, make_repo,
                            make_ticket, ready, run_hook)

# Every test runs the module flavour by default. Five run `sh` and `ps1` by
# default too -- the per-shell parity sample: a block, an allow, a malformed
# payload refused, mode off, and report mode's message on stdout. Every other
# test's shell flavours are `slow` (FLAVOUR_MATRIX; see conftest.py).


def _guard(flavour, root, payload):
    return run_hook(flavour, "scope_guard", payload, root)


@pytest.fixture(name="repo")
def _repo(tmp_path):
    return make_repo(tmp_path, mode="block")


# --- must-block -----------------------------------------------------------------

@pytest.mark.parametrize("flavour", FLAVOURS)
def test_edit_with_no_approved_plan_is_blocked(flavour, repo):
    make_ticket(repo)

    code, _, err = _guard(flavour, repo, edit(repo, repo / "src" / "app.py", "Edit"))

    assert (code, "no approved plan" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_edit_after_the_spec_changed_is_blocked_as_stale(flavour, repo):
    ready(repo)
    spec = repo / ".work" / "tickets" / "T-1" / "spec.md"
    spec.write_text(spec.read_text(encoding="utf-8") + "\n- `other/**`\n", encoding="utf-8")

    code, _, err = _guard(flavour, repo, edit(repo, repo / "src" / "app.py", "Edit"))

    assert (code, "spec.md changed since approval" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_edit_after_the_plan_changed_is_blocked_as_stale(flavour, repo):
    ready(repo)
    plan = repo / ".work" / "tickets" / "T-1" / "plan.md"
    plan.write_text(plan.read_text(encoding="utf-8") + "\nmore\n", encoding="utf-8")

    code, _, err = _guard(flavour, repo, edit(repo, repo / "src" / "app.py"))

    assert (code, "plan.md changed since approval" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
def test_a_path_outside_touch_is_blocked_for_every_editing_tool(flavour, repo, tool):
    ready(repo)

    code, _, err = _guard(flavour, repo, edit(repo, repo / "other" / "keep.py", tool))

    assert (code, "outside T-1's spec ## Touch" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_relative_path_outside_touch_is_blocked(flavour, repo):
    ready(repo)

    code, _, _ = _guard(flavour, repo, edit(repo, "other/keep.py"))

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_symlink_inside_touch_pointing_out_of_scope_is_blocked(flavour, repo):
    ready(repo)
    os.symlink(repo / "secret" / "x.py", repo / "src" / "link.py")

    code, _, err = _guard(flavour, repo, edit(repo, repo / "src" / "link.py"))

    assert (code, "secret/x.py" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_symlink_outside_touch_pointing_into_scope_is_blocked(flavour, repo):
    ready(repo)
    os.symlink(repo / "src" / "app.py", repo / "other" / "link.py")

    code, _, err = _guard(flavour, repo, edit(repo, repo / "other" / "link.py"))

    assert (code, "other/link.py" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_symlinked_directory_into_scope_does_not_launder_an_outside_name(flavour, repo):
    ready(repo)
    os.symlink(repo / "src", repo / "other" / "srcdir")

    code, _, _ = _guard(flavour, repo, edit(repo, repo / "other" / "srcdir" / "new.py"))

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_dotdot_traversal_out_of_touch_is_blocked(flavour, repo):
    ready(repo)

    code, _, err = _guard(flavour, repo,
                          edit(repo, str(repo / "src") + "/../secret/x.py", "Edit"))

    assert (code, "secret/x.py" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_dotdot_through_a_symlink_resolves_where_the_os_does(flavour, repo):
    # The title is literal, not just flavour text: `role_write_guard.
    # _resolve_real_target` (which this guard reuses) is DELIBERATELY
    # platform-dependent here, and its own module docstring plus
    # test_role_write_guard.py's `@needs_windows` cases
    # (test_resolve_real_target_windows_collapses_dotdot_before_symlink,
    # test_windows_link_pointing_out_of_scope_with_dotdot_still_allows_bash)
    # already establish the Windows answer for this exact shape. POSIX
    # resolves the symlink FIRST, so `src/hop/../x.py` (hop -> secret/deep)
    # pops against the RESOLVED secret/deep, landing in secret/x.py -- out
    # of the ticket's src/** scope, block. Windows collapses the literal
    # `..` LEXICALLY first, before the symlink is ever consulted, so
    # `hop/..` cancels back to `src` without following it at all, landing
    # in src/x.py -- still in scope, allow. A single cross-platform
    # `assert code == 2` was asserting the POSIX answer on both hosts.
    ready(repo)
    (repo / "secret" / "deep").mkdir()
    os.symlink(repo / "secret" / "deep", repo / "src" / "hop")

    code, _, _ = _guard(flavour, repo, edit(repo, str(repo / "src" / "hop") + "/../x.py"))

    assert code == (0 if os.name == "nt" else 2)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("rel", [
    ("crew", "tickets", "T-1", "approval.json"),
    ("crew", "review", "T-1.json"),
    ("crew", "active-ticket"),
    ("crew", "scope-tickets.json"),
])
def test_writes_to_approval_and_ledger_state_are_blocked(flavour, repo, rel):
    ready(repo)

    code, _, err = _guard(flavour, repo, edit(repo, os.path.join(common_dir(repo), *rel)))

    assert (code, "approval/ledger state" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_approval_state_is_blocked_even_in_report_mode(flavour, tmp_path):
    root = make_repo(tmp_path, mode="report")
    ready(root)
    target = os.path.join(common_dir(root), "crew", "tickets", "T-1", "approval.json")

    code, _, _ = _guard(flavour, root, edit(root, target, "Edit"))

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_approval_state_is_blocked_with_no_active_ticket(flavour, repo):
    target = os.path.join(common_dir(repo), "crew", "tickets", "T-9", "approval.json")

    code, _, _ = _guard(flavour, repo, edit(repo, target))

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_the_scope_base_record_is_blocked(flavour, repo):
    ready(repo, touch=(".crew/**", "src/**"))

    code, _, _ = _guard(flavour, repo, edit(repo, repo / ".crew" / ".scope-base"))

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("rel", [".crew/config.json", "TODO.md", ".claude/settings.json",
                                 ".work/INDEX.md", ".work/tickets/T-2/spec.md"])
def test_crew_policy_and_bookkeeping_files_have_no_blanket_exemption(flavour, repo, rel):
    ready(repo)

    code, _, _ = _guard(flavour, repo, edit(repo, repo / rel))

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_the_git_directory_is_never_in_scope(flavour, repo):
    ready(repo, touch=("**",))

    code, _, _ = _guard(flavour, repo, edit(repo, repo / ".git" / "hooks" / "pre-commit"))

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_payload_naming_no_path_is_blocked(flavour, repo):
    ready(repo)

    code, _, _ = _guard(flavour, repo, {"tool_name": "Write", "tool_input": {},
                                        "cwd": str(repo)})

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_an_unparseable_payload_under_block_is_refused(flavour, repo):
    ready(repo)

    code, _, _ = _guard(flavour, repo, b"{not json")

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_corrupt_config_fails_closed(flavour, repo):
    ready(repo)
    (repo / ".crew" / "config.json").write_text("{", encoding="utf-8")

    code, _, err = _guard(flavour, repo, edit(repo, repo / "other" / "keep.py"))

    assert (code, "does not parse" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_block_messages_stay_within_six_lines(flavour, repo):
    ready(repo)

    _, _, err = _guard(flavour, repo, edit(repo, repo / "other" / "keep.py"))

    assert 1 <= len(err.strip().splitlines()) <= 6


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_cli_approval_does_not_open_touch(flavour, repo):
    make_ticket(repo)
    crew_ticket.approve(str(repo), "T-1", by="session")

    code, _, err = _guard(flavour, repo, edit(repo, repo / "src" / "app.py", "Edit"))

    assert (code, "/crew:approve T-1" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("entry", ["T-404", 7])
def test_a_pointer_to_a_missing_ticket_is_refused_not_ignored(flavour, repo, entry):
    make_ticket(repo, "T-3", activate=False)
    (repo / ".work" / "INDEX.md").write_text("- T-3 in progress\n", encoding="utf-8")
    pointer = pathlib.Path(common_dir(repo), "crew", "active-ticket")
    pointer.parent.mkdir(parents=True, exist_ok=True)
    pointer.write_text(json.dumps({crew_ticket.toplevel(str(repo)): entry}), encoding="utf-8")

    code, _, err = _guard(flavour, repo, edit(repo, repo / "other" / "keep.py"))

    assert (code, "pointer is broken" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_an_unparseable_payload_under_auto_past_the_ramp_is_refused(flavour, tmp_path):
    root = make_repo(tmp_path, mode="auto")
    for number in range(1, 11):
        make_ticket(root, f"T-{number}", activate=False)
        crew_ticket.approve(str(root), f"T-{number}", by="tester")
    ready(root, "T-11")

    code, _, _ = _guard(flavour, root, b"{not json")

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool,command", [
    ("Bash", "python3 hooks/scripts/crew_ticket.py approve --ticket T-1"),
    ("Bash", "python3 -m crew_ticket --root . approve --ticket T-1"),
    ("Bash", "echo '{\"prompt\": \"/crew:approve T-1\"}' | python3 approval_hook.py"),
    ("Bash", "bash hooks/scripts/approval-hook.sh < forged.json"),
    ("Bash", "echo '{}' > \"$(git rev-parse --git-common-dir)/crew/active-ticket\""),
    ("Bash", "cp forged.json .git/crew/tickets/T-1/approval.json"),
    ("Bash", "rm -rf .git/crew/review"),
    ("PowerShell", "Set-Content -Path .git\\crew\\active-ticket -Value '{}'"),
    ("PowerShell", "& python crew_ticket.py approve --ticket T-1"),
])
def test_a_shell_command_forging_approval_state_is_refused(flavour, repo, tool, command):
    code, _, err = _guard(flavour, repo, {"tool_name": tool, "cwd": str(repo),
                                          "tool_input": {"command": command}})

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_shell_write_to_the_absolute_state_path_is_refused(flavour, repo):
    target = os.path.join(common_dir(repo), "crew", "scope-tickets.json")

    code, _, _ = _guard(flavour, repo, {"tool_name": "Bash", "cwd": str(repo),
                                        "tool_input": {"command": f"echo '{{}}' > {target}"}})

    assert code == 2


# --- T-0010: the autopilot approval route -----------------------------------------

_AUTOPILOT = "python3 hooks/scripts/crew_autopilot.py approve --root . --ticket T-1"


def _policy_repo(repo, approval="risk", risk="low", allow=True):
    """T-1 made and active, with a `risk:` header and the given policy."""
    (repo / ".crew" / "config.json").write_text(json.dumps(
        {"scope": {"mode": "block", "allowCliApproval": allow},
         "autopilot": {"mode": "plan", "approval": approval}}), encoding="utf-8")
    spec = make_ticket(repo) / "spec.md"
    first, rest = spec.read_text(encoding="utf-8").split("\n", 1)
    header = f"   risk: {risk}" if risk else ""
    spec.write_text(f"{first} title   status: spec{header}\n{rest}", encoding="utf-8")
    return repo


def _shell(flavour, repo, command, tool="Bash"):
    return _guard(flavour, repo, {"tool_name": tool, "cwd": str(repo),
                                  "tool_input": {"command": command}})


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("approval,risk,allow", [
    ("human", "low", True), ("risk", "med", True), ("risk", "high", True),
    ("risk", None, True), ("self", "low", False), ("risk", "low", "true")])
def test_autopilot_approve_is_refused_when_the_policy_says_no(flavour, repo, approval, risk,
                                                             allow):
    _policy_repo(repo, approval, risk, allow)

    code, _, err = _shell(flavour, repo, _AUTOPILOT)

    assert (code, "autopilot.approval" in err or "allowCliApproval" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("command", [
    _AUTOPILOT + "; rm x",
    _AUTOPILOT + " && echo done",
    _AUTOPILOT + " | tee log",
    _AUTOPILOT + "\nrm -rf src",
    "cd /tmp && " + _AUTOPILOT,
    "python3 hooks/scripts/crew_autopilot.py approve --root /elsewhere --ticket T-1",
    "python3 hooks/scripts/crew_autopilot.py approve --ticket T-1 --root .",
    "python3 $(touch x)crew_autopilot.py approve --ticket T-1",
    "python3 `touch x`crew_autopilot.py approve --ticket T-1",
    "python3 -m crew_autopilot approve --ticket T-1",
    "python3 hooks/scripts/crew_autopilot.py approve --ticket T-1 --ticket T-2",
    "python3 hooks/scripts/crew_autopilot.py approve --ticket 'T-1'",
    "bash -c 'python3 hooks/scripts/crew_autopilot.py approve --ticket T-1'",
])
def test_autopilot_approve_that_is_not_the_bare_command_is_refused(flavour, repo, command):
    _policy_repo(repo, "self")

    code, _, err = _shell(flavour, repo, command)

    assert (code, "bare command" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("approval", ["self", "human"])
@pytest.mark.parametrize("command", [
    pytest.param("python3 hooks/scripts/crew_autopilot.py \\\n  approve --root . --ticket T-1",
                 id="before-approve"),
    pytest.param("python3 hooks/scripts/crew_autopilot.py approve \\\n  --root . --ticket T-1",
                 id="after-approve"),
    pytest.param("python3 hooks/scripts/crew_auto\\\npilot.py approve --root . --ticket T-1",
                 id="inside-the-name"),
    pytest.param("python3 hooks/scripts/crew_autopilot.py \\\r\n  approve --root . --ticket T-1",
                 id="crlf"),
])
def test_autopilot_approve_across_a_line_continuation_is_refused(flavour, repo, approval,
                                                                command):
    _policy_repo(repo, approval)

    code, _, err = _shell(flavour, repo, command)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool,command", [
    pytest.param("Bash", "python3 hooks/scripts/crew_ticket.py \\\n  approve --ticket T-1",
                 id="bash-crew-ticket"),
    pytest.param("Bash", "python3 hooks/scripts/crew_tic\\\nket.py approve --ticket T-1",
                 id="bash-inside-the-name"),
    pytest.param("PowerShell", "& python crew_ticket.py `\n  approve --ticket T-1",
                 id="ps-crew-ticket"),
    pytest.param("PowerShell", "& python crew_autopilot.py `\n  approve --root . --ticket T-1",
                 id="ps-crew-autopilot"),
    pytest.param("Bash", "python3 hooks/scripts/approval_\\\nhook.py", id="bash-hook"),
])
def test_an_approval_split_across_a_line_continuation_is_refused(flavour, repo, tool, command):
    _policy_repo(repo, "self")

    code, _, err = _shell(flavour, repo, command, tool)

    assert (code, "SCOPE GUARD" in err) == (2, True)


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_crew_ticket_approve_stays_refused_under_every_policy(flavour, repo):
    _policy_repo(repo, "self")

    code, _, _ = _shell(flavour, repo, "python3 hooks/scripts/crew_ticket.py approve "
                                       "--ticket T-1")

    assert code == 2


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("approval,risk,command", [
    ("risk", "low", _AUTOPILOT),
    ("self", "high", _AUTOPILOT),
    ("self", None, ("python3 -B ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_autopilot.py "
                    "approve --root . --ticket T-1")),
    ("risk", "low", "python3 hooks/scripts/crew_autopilot.py approve --ticket T-1"),
])
def test_autopilot_approve_bare_command_is_allowed_when_the_policy_says_yes(
        flavour, repo, approval, risk, command):
    _policy_repo(repo, approval, risk)

    code, out, err = _shell(flavour, repo, command)

    assert (code, out, err) == (0, "", "")


def test_a_policy_that_cannot_be_told_is_refused(repo, monkeypatch):
    import crew_autopilot  # pylint: disable=import-outside-toplevel
    import scope_guard  # pylint: disable=import-outside-toplevel
    _policy_repo(repo, "self")

    def boom(_root, _ticket):
        raise OSError("disk")
    monkeypatch.setattr(crew_autopilot, "approval_policy", boom)

    reason = scope_guard.shell_refusal(_AUTOPILOT, common_dir(repo), str(repo))

    assert (reason is not None, "could not tell" in (reason or "")) == (True, True)


@pytest.mark.parametrize("answer", [{"allow": "yes"}, {"allow": 1}, None])
def test_a_policy_answer_that_is_not_a_plain_yes_is_refused(repo, monkeypatch, answer):
    import crew_autopilot  # pylint: disable=import-outside-toplevel
    import scope_guard  # pylint: disable=import-outside-toplevel
    _policy_repo(repo, "self")
    monkeypatch.setattr(crew_autopilot, "approval_policy", lambda _root, _ticket: answer)

    assert scope_guard.shell_refusal(_AUTOPILOT, common_dir(repo), str(repo)) is not None


class _GitSpawns:  # pylint: disable=too-few-public-methods
    """Counts every git process started through `subprocess` (A-0013)."""

    def __init__(self, monkeypatch):
        import subprocess  # pylint: disable=import-outside-toplevel
        self.calls = []
        real = subprocess.Popen
        spawns = self.calls

        class Counting(real):  # pylint: disable=too-few-public-methods
            def __init__(self, args, *rest, **kwargs):
                first = args[0] if isinstance(args, (list, tuple)) else str(args).split()[0]
                if os.path.basename(str(first)).lower().split(".")[0] == "git":
                    spawns.append(list(args))
                super().__init__(args, *rest, **kwargs)

        monkeypatch.setattr(subprocess, "Popen", Counting)


def _linked_lane(repo, tmp_path):
    """A linked worktree with no `.crew/` config of its own, so every config
    read goes to the main checkout's (T-0088) -- the shape a lane runs in."""
    _policy_repo(repo, "self")
    lane = tmp_path / "lane"
    git(repo, "worktree", "add", "-q", "-b", "lane", str(lane))
    make_ticket(lane)
    spec = lane / ".work" / "tickets" / "T-1" / "spec.md"
    first, rest = spec.read_text(encoding="utf-8").split("\n", 1)
    spec.write_text(f"{first} title   status: spec   risk: low\n{rest}", encoding="utf-8")
    return lane


def test_the_autopilot_approval_judgement_asks_the_policy_once(repo, tmp_path, monkeypatch):
    """A-0013: `_joined` gives three readings of one command (as written, as
    bash joins it, as PowerShell does). With no continuation they are the same
    string, and each was judged, so `approval_policy` ran three times: about
    48 git calls in a lane, over crew_hook's 15 s limit, and the guard failed
    closed on a command it allows."""
    import crew_autopilot  # pylint: disable=import-outside-toplevel
    import scope_guard  # pylint: disable=import-outside-toplevel
    lane = _linked_lane(repo, tmp_path)
    asked = []
    real = crew_autopilot.approval_policy

    def counted(root, ticket):
        asked.append(ticket)
        return real(root, ticket)
    monkeypatch.setattr(crew_autopilot, "approval_policy", counted)

    reason = scope_guard.shell_refusal(_AUTOPILOT, common_dir(lane), str(lane))

    assert (reason, asked) == (None, ["T-1"])


def test_the_autopilot_approval_judgement_spawns_one_policy_worth_of_git(repo, tmp_path,
                                                                         monkeypatch):
    """A-0013: the git processes one judgement starts in a lane are those of
    a single `approval_policy` call (plus the guard's own), not three of them."""
    import crew_autopilot  # pylint: disable=import-outside-toplevel
    import scope_guard  # pylint: disable=import-outside-toplevel
    lane = _linked_lane(repo, tmp_path)
    top = crew_ticket.toplevel(str(lane))
    spawns = _GitSpawns(monkeypatch)
    assert crew_autopilot.approval_policy(top, "T-1")["allow"] is True
    one_policy = len(spawns.calls)
    spawns.calls.clear()

    assert scope_guard.shell_refusal(_AUTOPILOT, common_dir(lane), top) is None

    # One policy call plus the guard's own lookups; three readings were 3x.
    assert one_policy <= len(spawns.calls) < 2 * one_policy, spawns.calls


# --- must-allow -------------------------------------------------------------------

@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("tool,command", [
    ("Bash", "ls -la"),
    ("Bash", "python3 hooks/scripts/crew_ticket.py status --ticket T-1"),
    ("Bash", "python3 hooks/scripts/crew_ticket.py activate --ticket T-1"),
    ("Bash", "python3 crew_ticket.py status --ticket T-1 && echo approve"),
    ("Bash", "python3 crew_ticket.py status --ticket T-1\necho approve"),
    ("Bash", "python3 crew_ticket.py status \\\n  --ticket T-1\necho approve"),
    ("Bash", "cat .git/crew/active-ticket 2>/dev/null"),
    ("PowerShell", "Get-Content .git\\crew\\active-ticket"),
])
def test_ordinary_shell_commands_are_allowed(flavour, repo, tool, command):
    ready(repo)

    code, out, err = _guard(flavour, repo, {"tool_name": tool, "cwd": str(repo),
                                            "tool_input": {"command": command}})

    assert (code, out, err) == (0, "", "")


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_forging_command_is_allowed_when_scope_is_off(flavour, tmp_path):
    root = make_repo(tmp_path, mode="off")

    code, _, _ = _guard(flavour, root, {"tool_name": "Bash", "cwd": str(root),
                                        "tool_input": {"command": "crew_ticket.py approve"}})

    assert code == 0


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_cli_approval_opens_touch_when_the_config_allows_it(flavour, repo):
    (repo / ".crew" / "config.json").write_text(
        json.dumps({"scope": {"mode": "block", "allowCliApproval": True}}), encoding="utf-8")
    make_ticket(repo)
    crew_ticket.approve(str(repo), "T-1", by="ci")

    code, _, _ = _guard(flavour, repo, edit(repo, repo / "src" / "app.py", "Edit"))

    assert code == 0


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_an_unparseable_payload_under_auto_within_the_ramp_is_allowed(flavour, tmp_path):
    root = make_repo(tmp_path, mode="auto")
    ready(root)

    code, _, _ = _guard(flavour, root, b"{not json")

    assert code == 0


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_an_in_scope_edit_with_an_approved_plan_is_allowed(flavour, repo):
    ready(repo)

    code, out, err = _guard(flavour, repo, edit(repo, repo / "src" / "app.py", "Edit"))

    assert (code, out, err) == (0, "", "")


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_new_file_inside_touch_is_allowed(flavour, repo):
    ready(repo)

    code, _, _ = _guard(flavour, repo, edit(repo, repo / "src" / "deep" / "new.py"))

    assert code == 0


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("name", ["spec.md", "plan.md", "notes.md"])
def test_the_tickets_own_files_are_allowed_even_unapproved(flavour, repo, name):
    make_ticket(repo)

    code, _, _ = _guard(flavour, repo,
                        edit(repo, repo / ".work" / "tickets" / "T-1" / name, "Edit"))

    assert code == 0


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_mode_off_allows_everything(flavour, tmp_path):
    root = make_repo(tmp_path, mode="off")
    make_ticket(root)

    code, out, err = _guard(flavour, root, edit(root, root / "other" / "keep.py"))

    assert (code, out, err) == (0, "", "")


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_no_scope_key_is_off(flavour, tmp_path):
    root = make_repo(tmp_path, mode=None)
    make_ticket(root)

    code, _, _ = _guard(flavour, root, edit(root, root / "other" / "keep.py"))

    assert code == 0


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_report_mode_allows_logs_and_says_so(flavour, tmp_path):
    root = make_repo(tmp_path, mode="report")
    ready(root)

    code, out, _ = _guard(flavour, root, edit(root, root / "other" / "keep.py"))
    log = (root / ".crew" / "guard.log").read_text(encoding="utf-8")

    assert code == 0
    assert "would block" in json.loads(out)["systemMessage"]
    assert "\tscope\treport\treport\tT-1\t" in log


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_no_active_ticket_is_allowed(flavour, repo):
    make_ticket(repo, activate=False)

    code, _, _ = _guard(flavour, repo, edit(repo, repo / "other" / "keep.py"))

    assert code == 0


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_tool_that_does_not_edit_is_not_judged(flavour, repo):
    make_ticket(repo)

    code, _, _ = _guard(flavour, repo, {"tool_name": "Bash",
                                        "tool_input": {"command": "ls"}, "cwd": str(repo)})

    assert code == 0


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_a_path_outside_the_worktree_is_not_a_repository_path(flavour, repo, tmp_path):
    ready(repo)

    code, _, _ = _guard(flavour, repo, edit(repo, tmp_path / "scratch" / "notes.md"))

    assert code == 0


# --- the ramp: report for the first ten tickets, then block --------------------------

@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_auto_reports_for_the_first_ten_tickets_then_blocks(flavour, tmp_path):
    root = make_repo(tmp_path, mode="auto")
    for number in range(1, 11):
        make_ticket(root, f"T-{number}", activate=False)
        crew_ticket.approve(str(root), f"T-{number}", by="tester")
    ready(root, "T-11")
    crew_ticket.activate(str(root), "T-10")
    tenth = _guard(flavour, root, edit(root, root / "other" / "keep.py"))[0]
    crew_ticket.activate(str(root), "T-11")

    eleventh = _guard(flavour, root, edit(root, root / "other" / "keep.py"))[0]

    assert (tenth, eleventh) == (0, 2)


# --- one read of spec.md: approval and Touch from the same bytes ------------------

@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
def test_touch_is_judged_from_the_bytes_the_approval_hashed(flavour, repo, monkeypatch):
    if flavour != "module":
        pytest.skip("in-process: the race is staged by replacing read_contract")
    import scope_guard  # pylint: disable=import-outside-toplevel
    ready(repo)
    folder = repo / ".work" / "tickets" / "T-1"
    approved = {n: (folder / n).read_bytes() for n in ("spec.md", "plan.md")}
    spec = folder / "spec.md"
    spec.write_text(spec.read_text(encoding="utf-8").replace("`src/**`", "`**`"),
                    encoding="utf-8")
    monkeypatch.setattr(crew_ticket, "read_contract", lambda top, ticket: dict(approved))

    code = scope_guard.decide(edit(repo, repo / "other" / "keep.py"))

    assert code == 2


# --- T-0068: crew's own bookkeeping is allowed outside Touch ------------------------

@pytest.mark.parametrize("approved", [True, False], ids=["approved", "no-approval"])
@pytest.mark.parametrize("rel", [".crew/metrics.md"])
def test_an_edit_to_bookkeeping_is_allowed_outside_touch(repo, rel, approved):
    """Must-allow: `/crew:review` step 6 appends `.crew/metrics.md` with Edit.
    Under `block`, with Touch `src/**` (or no approval at all), that append
    is crew's bookkeeping, not a scope change."""
    import scope_guard  # pylint: disable=import-outside-toplevel
    if approved:
        ready(repo)
    else:
        make_ticket(repo)
    target = repo.joinpath(*rel.split("/"))
    target.write_text("| row |\n", encoding="utf-8")

    code, _, err = _guard("module", repo, edit(repo, target, "Edit"))
    approval = crew_ticket.accepted(str(repo), "T-1")
    verdict = scope_guard.classify(str(repo), common_dir(repo), "T-1", approval["touch"],
                                   approval, str(target), str(repo))

    assert (code, err, verdict) == (0, "", (True, "crew bookkeeping"))


@pytest.mark.parametrize("mode", ["report", "block", "auto"])
@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_scope_base_stays_refused_though_it_is_bookkeeping(tmp_path, mode, tool):
    """Must-block: being bookkeeping for the audit and the bundle does not make
    the scope base writable -- it is what the audit trusts (rule 2)."""
    repo = make_repo(tmp_path, mode=mode)
    ready(repo)

    code, _, err = _guard("module", repo, edit(repo, repo / ".crew" / ".scope-base", tool))

    assert (code, "approval/ledger state" in err) == (2, True)


@pytest.mark.parametrize("approved", [True, False], ids=["approved", "no-approval"])
@pytest.mark.parametrize("mode", ["report", "block", "auto"])
@pytest.mark.parametrize("tool", ["Write", "Edit"])
@pytest.mark.parametrize("rel", [".crew/guard.log", ".crew/.autoclear.log",
                                 ".crew/.cloud-guard-unpinned-noted"])
def test_a_log_left_out_of_the_audit_is_refused_to_write(tmp_path, rel, mode, tool, approved):
    """Must-block (round-2 review of 1292b863): `.crew/guard.log` -- and the
    other pure log and notice marker -- are bookkeeping now, invisible to the
    audit and the bundle, so Write/Edit may never forge or erase a row: rule
    2 refuses them whatever Touch says, as it does the scope base."""
    repo = make_repo(tmp_path, mode=mode)
    if approved:
        ready(repo)
        spec = repo / ".work" / "tickets" / "T-1" / "spec.md"
        assert "`src/**`" in spec.read_text(encoding="utf-8")
    else:
        make_ticket(repo)
    target = repo.joinpath(*rel.split("/"))
    target.write_text("1\tscope\tblock\tblock\tT-1\tlib/b.py\twhy\n", encoding="utf-8")

    code, _, err = _guard("module", repo, edit(repo, target, tool))

    assert (code, "approval/ledger state" in err) == (2, True)


@pytest.mark.parametrize("rel", [".crew/metrics.md.bak", ".crew/metricsX.md",
                                 "docs/.crew/guard.log", ".crew/verify.json"])
def test_a_bookkeeping_lookalike_is_still_judged(repo, rel):
    ready(repo)
    target = repo.joinpath(*rel.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)

    code, _, err = _guard("module", repo, edit(repo, target))

    assert (code, "outside T-1's spec ## Touch" in err) == (2, True)


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privilege on Windows")
@pytest.mark.parametrize("link,points_to", [(".crew/metrics.md", "secret/x.py"),
                                            ("other/link.md", ".crew/metrics.md")])
def test_one_side_of_a_link_being_bookkeeping_does_not_decide(repo, link, points_to):
    """Must-block: BOTH the named and the real path must be bookkeeping, as for
    refresh artifacts -- a link cannot carry a write out of `.crew/`."""
    ready(repo)
    real = repo.joinpath(*points_to.split("/"))
    real.parent.mkdir(parents=True, exist_ok=True)
    real.write_text("x\n", encoding="utf-8")
    os.symlink(real, repo.joinpath(*link.split("/")))

    code, _, _ = _guard("module", repo, edit(repo, repo.joinpath(*link.split("/"))))

    assert code == 2


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privilege on Windows")
def test_a_bookkeeping_name_linked_outside_the_worktree_is_not_bookkeeping(repo, tmp_path):
    """Must-block: a real path outside the worktree is never bookkeeping,
    whatever the name says (refresh artifacts' rule)."""
    make_ticket(repo)
    outside = tmp_path / "outside.txt"
    outside.write_text("x\n", encoding="utf-8")
    os.symlink(outside, repo / ".crew" / "metrics.md")

    code, _, _ = _guard("module", repo, edit(repo, repo / ".crew" / "metrics.md"))

    assert code == 2


# --- review of 514ca132: rule 5a opens ONLY crew_ticket.CREW_WRITE_ALLOWED_PATHS ---

@pytest.mark.parametrize("approved", [True, False], ids=["approved", "no-approval"])
@pytest.mark.parametrize("rel", [".crew/tfplan/x.json", ".crew/incident.json",
                                 ".crew/.deploy-in-flight", ".crew/handoffs/x.md"])
def test_a_trust_input_crew_writes_is_judged_against_touch(repo, rel, approved):
    """Must-block (FIX 1): crew writes these, but crew also READS them -- a
    `tfplan` sidecar with `deletes: []` would let `terraform apply` run
    unattended, `incident.json` stands the Stop gate down -- so an Edit out
    of Touch is refused like any other file, never opened by rule 5a."""
    if approved:
        ready(repo)
    else:
        make_ticket(repo)
    target = repo.joinpath(*rel.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)

    code, _, _ = _guard("module", repo, edit(repo, target, "Write"))
    approval = crew_ticket.accepted(str(repo), "T-1")
    verdict = scope_guard_classify(repo, approval, target)

    assert (code, verdict[0]) == (2, False)


def scope_guard_classify(repo, approval, target):
    import scope_guard  # pylint: disable=import-outside-toplevel
    return scope_guard.classify(str(repo), common_dir(repo), "T-1", approval["touch"],
                                approval, str(target), str(repo))


@pytest.mark.parametrize("tool", ["Write", "Edit"])
@pytest.mark.parametrize("rel", [".crew/.verify-gate.record.json", ".crew/.verify-gate.fingerprint",
                                 ".crew/.verify-verified-at", ".crew/.verify-gate.timings.json",
                                 ".crew/.verify-gate.lock/owner", ".crew/metrics.jsonl"])
def test_the_gates_records_are_refused_even_inside_touch(tmp_path, rel, tool):
    """Must-block (FIX 2): the review gate reads VERIFIED from the marker and
    the (unkeyed) fingerprint, and the bundle and the audit leave them out,
    so a Write/Edit to one is a forged green gate nobody would see. Refused
    by rule 2 even when Touch names `.crew/**`, and with no ticket active."""
    repo = make_repo(tmp_path, mode="block")
    ready(repo, touch=("src/**", ".crew/**"))
    target = repo.joinpath(*rel.split("/"))

    code, _, err = _guard("module", repo, edit(repo, target, tool))

    assert (code, "approval/ledger state" in err) == (2, True)


@pytest.mark.parametrize("mode", ["report", "auto"])
def test_the_gates_marker_is_refused_with_no_ticket_in_every_mode(tmp_path, mode):
    repo = make_repo(tmp_path, mode=mode)

    code, _, err = _guard("module", repo, edit(repo, repo / ".crew" / ".verify-verified-at"))

    assert (code, "approval/ledger state" in err) == (2, True)


# --- targets spelled another way (CLDDEV-372) -------------------------------------

_EDIT_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")


def _spellings(path):
    """Other spellings of one absolute Windows path."""
    path = str(path)
    drive, rest = path[0], path[2:]
    share = drive + "$" + rest
    return {
        "prefix": "\\\\?\\" + path,
        "prefix-slashes": "//?/" + path.replace("\\", "/"),
        "prefix-single": "\\??\\" + path,
        "device": "\\\\.\\" + path,
        "device-slashes": "//./" + path[3:].replace("\\", "/"),
        "prefix-share": "\\\\?\\UNC\\localhost\\" + share,
        "share": "\\\\localhost\\" + share,
        "share-slashes": "//LOCALHOST/" + share.replace("\\", "/"),
        "share-address": "\\\\127.0.0.1\\" + share,
        "share-other-host": "\\\\some-host\\" + share,
        "share-dotted": "\\\\some-host\\.\\" + share,
        "share-named": "\\\\localhost\\Users" + rest,
        "leading-space": " \\\\?\\" + path,
        "suffix": path + "::$DATA",
        "suffix-named": path + ":x",
        "suffix-folder": path.replace("\\", "::$INDEX_ALLOCATION\\", 2).replace(
            "::$INDEX_ALLOCATION\\", "\\", 1),
    }


_SPELLED = tuple(_spellings("C:\\r\\x"))


@pytest.fixture(name="as_windows")
def _as_windows(monkeypatch):
    import scope_data  # pylint: disable=import-outside-toplevel
    monkeypatch.setattr(scope_data, "WINDOWS", True)


def _decide(payload):
    import scope_guard  # pylint: disable=import-outside-toplevel
    return scope_guard.decide(payload)


@pytest.mark.parametrize("tool", _EDIT_TOOLS)
@pytest.mark.parametrize("spelled", _SPELLED)
def test_an_alternative_spelling_of_a_protected_path_is_refused(
        tmp_path, as_windows, capsys, spelled, tool):  # pylint: disable=unused-argument
    """Must-block, on every host: the text alone decides."""
    repo = make_repo(tmp_path, mode="block")
    target = _spellings("C:\\r\\.git\\crew\\active")[spelled]

    code = _decide(edit(repo, target, tool))

    assert (code, "ordinary path" in capsys.readouterr().err) == (2, True)


@pytest.mark.parametrize("mode", ["off", "report", None])
@pytest.mark.parametrize("spelled", ["prefix", "share", "suffix"])
def test_an_alternative_spelling_is_refused_in_every_mode(
        tmp_path, as_windows, spelled, mode):  # pylint: disable=unused-argument
    """The trust check runs in every mode, so this check does too."""
    repo = make_repo(tmp_path, mode=mode)

    assert _decide(edit(repo, _spellings("C:\\r\\x.json")[spelled])) == 2


@pytest.mark.skipif(os.name != "nt", reason="needs Windows path rules")
@pytest.mark.parametrize("tool", _EDIT_TOOLS)
@pytest.mark.parametrize("spelled", _SPELLED)
@pytest.mark.parametrize("rel", [".git/crew/active", ".crew/.scope-base", "other/keep.py"])
def test_an_alternative_spelling_is_refused_through_the_hook(repo, rel, spelled, tool):
    ready(repo)

    code, _, _ = _guard("module", repo, edit(repo, _spellings(repo.joinpath(*rel.split("/")))[spelled], tool))

    assert code == 2


@pytest.mark.skipif(os.name != "nt", reason="needs Windows path rules")
@pytest.mark.parametrize("spelled", ["prefix", "share"])
@pytest.mark.parametrize("target", ["plain", "relative"])
def test_a_folder_spelled_another_way_does_not_clear_a_protected_path(repo, capsys, spelled, target):
    """The same comparison, with the call's folder spelled the other way."""
    payload = edit(repo, repo / ".crew" / ".scope-base" if target == "plain" else ".crew/.scope-base")
    payload["cwd"] = _spellings(repo)[spelled]

    code = _decide(payload)

    assert (code, "ordinary path" in capsys.readouterr().err) == (2, True)


def test_a_folder_spelled_another_way_is_refused(tmp_path, as_windows, capsys):  # pylint: disable=unused-argument
    """The same, on every host. The target is an ordinary path, so only the folder can refuse it."""
    payload = edit(tmp_path, "C:\\r\\x.py")
    payload["cwd"] = _spellings("C:\\r")["prefix"]

    code = _decide(payload)

    assert (code, "ordinary path" in capsys.readouterr().err) == (2, True)


@pytest.mark.parametrize("tool", _EDIT_TOOLS)
def test_an_ordinary_spelling_is_still_allowed(tmp_path, as_windows, tool):  # pylint: disable=unused-argument
    """Must-allow: in Touch, in Touch by a relative path, and outside the worktree."""
    repo = make_repo(tmp_path, mode="block")
    ready(repo)

    codes = [_decide(edit(repo, target, tool))
             for target in (repo / "src" / "app.py", "src/app.py", tmp_path / "elsewhere.txt")]

    assert codes == [0, 0, 0]


@pytest.mark.parametrize("path", [
    "C:\\r\\src\\app.py", "c:/r/src/app.py", "src/app.py", "..\\x.py", "C:x.py", "/r/x.py",
    "\\\\nas\\team\\r\\x.py", "\\\\nas\\team$\\r\\x.py", "//wsl.localhost/Ubuntu/home/u/x.py",
    "\\\\wsl$\\Ubuntu\\home\\u\\x.py", "C:\\r\\c$\\x.py", "C:\\r\\[id]\\a b\\\u00e9.py"])
def test_an_ordinary_path_has_no_spelling_refusal(as_windows, path):  # pylint: disable=unused-argument
    import scope_data  # pylint: disable=import-outside-toplevel

    assert scope_data.spelling_refusal([path], "C:\\r") is None


def test_a_colon_in_a_name_is_ordinary_off_windows(monkeypatch):
    import scope_data  # pylint: disable=import-outside-toplevel
    monkeypatch.setattr(scope_data, "WINDOWS", False)

    assert scope_data.spelling_refusal(["/r/a:b.txt"], "/r") is None


_MALFORMED = {
    "edits-number": {"edits": 5}, "edits-true": {"edits": True}, "edits-float": {"edits": 1.5},
    "path-list": {"file_path": ["x"]}, "path-object": {"file_path": {"a": 1}},
    "notebook-path-list": {"notebook_path": ["x"]}, "edit-path-list": {"edits": [{"file_path": ["x"]}]},
}


@pytest.mark.parametrize("mode", ["off", None, "report", "block"])
@pytest.mark.parametrize("shape", _MALFORMED)
@pytest.mark.parametrize("tool", _EDIT_TOOLS)
def test_an_edit_the_guard_cannot_read_is_refused_in_every_mode(tmp_path, tool, shape, mode):
    """Must-block, through the hook: a call no check could judge is never let through."""
    repo = make_repo(tmp_path, mode=mode)
    payload = edit(repo, repo / "src" / "app.py", tool)
    payload["tool_input"].update(_MALFORMED[shape])

    code, _, err = _guard("module", repo, payload)

    assert (code, "could not judge" in err) == (2, True)


@pytest.mark.parametrize("extra", [{"edits": None}, {"edits": []}, {"edits": 0}, {"edits": [5, None]},
                                   {"file_path": None}])
def test_an_edit_with_an_empty_field_is_judged_as_before(tmp_path, extra):
    """Must-allow, with the mode off: these shapes were always read."""
    repo = make_repo(tmp_path, mode="off")
    payload = edit(repo, repo / "src" / "app.py")
    payload["tool_input"].update(extra)

    assert _guard("module", repo, payload)[0] == 0


# --- git gives no answer (CLDDEV-373) -------------------------------------------


def _silence_git(monkeypatch, tmp_path):
    """Every `git rev-parse` in the hook fails, as for a timeout or a refused folder."""
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "no-such-git-dir"))


@pytest.mark.parametrize("flavour", FLAVOUR_MATRIX)
@pytest.mark.parametrize("rel", [".git/crew/x.json", "other/keep.py", "src/app.py"])
def test_a_git_failure_is_not_read_as_no_repository(flavour, repo, tmp_path, monkeypatch, rel):
    ready(repo)
    _silence_git(monkeypatch, tmp_path)

    code, _, err = _guard(flavour, repo, edit(repo, repo / rel))

    assert (code, "git could not tell" in err) == (2, True)


@pytest.mark.parametrize("mode", ["report", "block", "auto"])
@pytest.mark.parametrize("tool", _EDIT_TOOLS)
def test_a_git_failure_refuses_every_edit_tool_while_the_guard_is_on(tmp_path, monkeypatch, tool, mode):
    repo = make_repo(tmp_path, mode=mode)
    _silence_git(monkeypatch, tmp_path)

    code, _, err = _guard("module", repo, edit(repo, repo / "src" / "app.py", tool))

    assert (code, "git could not tell" in err) == (2, True)


@pytest.mark.parametrize("mode", ["off", None])
def test_a_git_failure_changes_nothing_while_the_guard_is_off(tmp_path, monkeypatch, mode):
    repo = make_repo(tmp_path, mode=mode)
    _silence_git(monkeypatch, tmp_path)

    assert _guard("module", repo, edit(repo, repo / "src" / "app.py"))[0] == 0


def test_a_folder_that_is_not_a_repository_is_allowed(tmp_path):
    plain = tmp_path / "plain"
    (plain / ".crew").mkdir(parents=True)
    (plain / ".crew" / "config.json").write_text('{"scope": {"mode": "block"}}', encoding="utf-8")

    assert _guard("module", plain, edit(plain, plain / "a.py"))[0] == 0


def test_a_git_failure_is_seen_from_a_folder_below_the_top(repo, tmp_path, monkeypatch):
    _silence_git(monkeypatch, tmp_path)

    code, _, err = _guard("module", repo / "src", edit(repo / "src", repo / "src" / "app.py"))

    assert (code, "git could not tell" in err) == (2, True)


@pytest.mark.parametrize("mode, expected", [("block", 2), ("off", 0)])
def test_a_git_failure_in_a_linked_worktree_reads_the_main_checkouts_mode(tmp_path, monkeypatch, mode, expected):
    repo = make_repo(tmp_path, mode=mode)
    lane = tmp_path / "lane"
    git(repo, "worktree", "add", "-q", "-b", "lane", str(lane))
    _silence_git(monkeypatch, tmp_path)

    assert _guard("module", lane, edit(lane, lane / "src" / "app.py"))[0] == expected


@pytest.mark.parametrize("command, expected", [
    ("ls src", 0), ("python3 -m pytest -q", 0), ("git status", 0),
    ("python3 crew_ticket.py approve --ticket T-1", 2), ("echo x > .git/crew/a.json", 2)])
def test_a_git_failure_leaves_shell_commands_judged(repo, tmp_path, monkeypatch, command, expected):
    _silence_git(monkeypatch, tmp_path)
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(repo)}

    assert _guard("module", repo, payload)[0] == expected


def test_a_git_failure_with_an_unreadable_payload_is_refused(repo, tmp_path, monkeypatch):
    _silence_git(monkeypatch, tmp_path)

    assert _guard("module", repo, b"{not json")[0] == 2


def test_an_error_while_git_gives_no_answer_is_refused_from_below_the_top(repo, monkeypatch):
    import scope_guard  # pylint: disable=import-outside-toplevel

    monkeypatch.setattr(crew_ticket, "toplevel", lambda _root: None)
    monkeypatch.setattr(crew_ticket, "without_git", lambda *_args: 1 / 0)
    payload = edit(repo / "src", repo / "src" / "app.py")
    monkeypatch.setattr(scope_guard, "_read_payload", lambda: payload)
    monkeypatch.setattr(crew_ticket, "memoize_git", lambda: None)

    assert scope_guard.main() == 2


# --- review round 2 (CLDDEV-373): a worktree record git cannot follow ------------


def _lane(tmp_path, mode="block"):
    repo = make_repo(tmp_path, mode=mode)
    lane = tmp_path / "lane"
    git(repo, "worktree", "add", "-q", "-b", "lane", str(lane))
    return repo, lane


def _break(repo, lane, how):
    record = repo / ".git" / "worktrees" / "lane"
    if how == "record-gone":
        shutil.rmtree(record)
    elif how == "commondir-gone":
        (record / "commondir").unlink()
    elif how == "commondir-empty":
        (record / "commondir").write_bytes(b"")
    else:
        (lane / ".git").unlink()  # Windows refuses to rewrite a hidden file in place
        (lane / ".git").write_bytes(b"" if how == "empty-git-file" else b"not a pointer\n")


@pytest.mark.parametrize("how", ["record-gone", "commondir-gone", "commondir-empty", "empty-git-file",
                                 "garbage-git-file"])
def test_a_worktree_git_cannot_follow_is_could_not_tell(tmp_path, how):
    repo, lane = _lane(tmp_path)
    _break(repo, lane, how)

    code, _, err = _guard("module", lane, edit(lane, repo / ".git" / "crew" / "approvals" / "T-1.json"))

    assert (code, "git could not tell" in err) == (2, True)


@pytest.mark.parametrize("how", ["record-gone", "commondir-gone"])
def test_a_lost_record_of_a_checkout_with_the_guard_off_changes_nothing(tmp_path, how):
    repo, lane = _lane(tmp_path, mode="off")
    _break(repo, lane, how)

    assert _guard("module", lane, edit(lane, lane / "src" / "app.py"))[0] == 0


@pytest.mark.parametrize("mode", ["report", "block"])
def test_a_session_inside_the_git_folder_keeps_its_verdict(tmp_path, mode):
    repo = make_repo(tmp_path, mode=mode)

    assert _guard("module", repo / ".git", edit(repo / ".git", repo / "src" / "app.py"))[0] == 0


def test_a_session_in_a_deleted_folder_keeps_its_verdict(repo):
    payload = edit(repo / "gone" / "deeper", repo / "src" / "app.py")

    assert _guard("module", repo, payload)[0] == 0


def test_a_deleted_folder_is_still_refused_when_git_gives_no_answer(repo, tmp_path, monkeypatch):
    _silence_git(monkeypatch, tmp_path)
    payload = edit(repo / "gone", repo / "src" / "app.py")

    assert _guard("module", repo, payload)[0] == 2


def test_the_top_of_a_bare_repository_container_keeps_its_verdict(tmp_path):
    top = tmp_path / "container"
    (top / ".crew").mkdir(parents=True)
    git(top, "init", "-q", "--bare", ".bare")
    (top / ".git").write_bytes(b"gitdir: ./.bare\n")
    (top / ".crew" / "config.json").write_text('{"scope": {"mode": "block"}}', encoding="utf-8")

    assert _guard("module", top, edit(top, top / "notes.md"))[0] == 0


def test_a_repository_with_its_git_dir_elsewhere_reads_its_own_config(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-q", "--separate-git-dir", str(tmp_path / "store"))
    _silence_git(monkeypatch, tmp_path)

    assert _guard("module", work, edit(work, work / "a.py"))[0] == 0
