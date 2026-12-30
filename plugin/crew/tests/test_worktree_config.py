"""A linked git worktree with no crew config of its own reads the main
checkout's repo config (T-0088).

Measured on T-0072's gate, 2026-09-28: in a lane worktree (no
`.crew/config.json`, since `.crew/*` is ignored) `cli_approval_allowed` was
False while the owner's main checkout set `scope.allowCliApproval: true`.
The worktree's own files always win, whole, and are never merged with the
main checkout's; when git cannot say where the main checkout is, the source
is `unknown` and nothing is inherited.

Every case builds a throwaway repository under tmp_path and adds a linked
worktree to it with `git worktree add`; nothing here reads the real
repository's config.
"""
import ast
import json
import os
import subprocess
import sys

import pytest

# isort: split
import cloud_guard
import context  # pylint: disable=unused-import
import crew_common
import crew_config
import crew_platform
import crew_state
import crew_status
import crew_ticket
import review_run
from review_fixtures import git, init_repo
from scope_fixtures import edit, make_repo, ready, run_hook

SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access


def _lane(tmp_path, main_cfg):
    """A main checkout whose `.crew/config.json` is `main_cfg` (not written
    when None), and a linked worktree of it with no `.crew/` config."""
    main = make_repo(tmp_path, mode=None, name="main")
    if main_cfg is not None:
        (main / ".crew" / "config.json").write_text(json.dumps(main_cfg), encoding="utf-8")
    git(main, "worktree", "add", "-q", "-b", "lane", str(tmp_path / "wt"))
    return main, tmp_path / "wt"


def _own(wt, name, data):
    (wt / ".crew").mkdir(exist_ok=True)
    (wt / ".crew" / name).write_text(json.dumps(data) if not isinstance(data, str) else data,
                                     encoding="utf-8")


# --- the resolver -----------------------------------------------------------------------

def test_linked_worktree_reads_main_checkout_config(tmp_path):
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})

    assert crew_ticket.cli_approval_allowed(str(wt)) is True


def test_linked_worktree_resolve_config_is_the_main_checkouts(tmp_path):
    _main, wt = _lane(tmp_path, {"qa": {"provider": "copilot",
                                        "copilot": {"model": "gemini-3.7-flash"}}})

    assert crew_config.resolve_config(str(wt))["qa"]["provider"] == "copilot"


def test_worktree_own_config_wins_and_is_never_merged(tmp_path):
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}, "tracker": "local"})
    _own(wt, "config.json", {"scope": {"mode": "off"}})

    assert crew_ticket.cli_approval_allowed(str(wt)) is False
    assert "tracker" not in crew_state.load_config(str(wt))


def test_worktree_with_only_crew_json_does_not_inherit_config_json(tmp_path):
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    _own(wt, "crew.json", {"schema": 1})

    assert crew_common.repo_config_dir(str(wt))[1] == crew_common.SOURCE_OWN
    assert crew_state.load_config(str(wt)) == {}


def test_main_checkout_without_config_stays_absent(tmp_path):
    repo = init_repo(tmp_path / "r")

    assert crew_common.repo_config_dir(str(repo))[1] == crew_common.SOURCE_OWN
    assert crew_state.load_config(str(repo)) == {}


def test_plain_clone_is_own_with_no_git_call(tmp_path, monkeypatch):
    main, _wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    (main / ".crew" / "config.json").unlink()

    def _no_git(*_args):
        raise AssertionError("a plain checkout must not run git to resolve its config")

    monkeypatch.setattr(crew_common, "git_out", _no_git)

    assert crew_common.repo_config_dir(str(main))[1] == crew_common.SOURCE_OWN


def test_submodule_is_own(tmp_path):
    other = init_repo(tmp_path / "other")
    main = make_repo(tmp_path, mode=None, name="main")
    (main / ".crew" / "config.json").write_text(
        json.dumps({"scope": {"allowCliApproval": True}}), encoding="utf-8")
    git(main, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(other), "sub")

    assert crew_common.repo_config_dir(str(main / "sub"))[1] == crew_common.SOURCE_OWN


def test_git_failure_in_a_linked_worktree_is_unknown_not_own(tmp_path, monkeypatch):
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    monkeypatch.setattr(crew_common, "git_out", lambda *a: None)

    _crew_dir, source, detail = crew_common.repo_config_dir(str(wt))

    assert (source, bool(detail)) == (crew_common.SOURCE_UNKNOWN, True)
    assert crew_ticket.cli_approval_allowed(str(wt)) is False



def _counting_git_out(monkeypatch):
    """Patch `crew_common.git_out` to record each call's args (A-0013)."""
    calls = []
    real = crew_common.git_out

    def counted(root, *args):
        calls.append(args)
        return real(root, *args)

    monkeypatch.setattr(crew_common, "git_out", counted)
    return calls


def test_repeated_config_reads_in_a_lane_ask_git_once(tmp_path, monkeypatch):
    """A-0013: every config read in a lane with no `.crew/` config of its own
    asked git for the main checkout again (`_main_checkout`), and one
    autopilot approval judgement reads the config eight times: eight of its
    git calls were this one question."""
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    calls = _counting_git_out(monkeypatch)

    answers = {crew_common.repo_config_dir(str(wt)) for _ in range(5)}
    allowed = [crew_ticket.cli_approval_allowed(str(wt)) for _ in range(3)]

    assert len(answers) == 1, answers
    _dir, source, detail = answers.pop()
    assert (source, os.path.realpath(detail)) == (crew_common.SOURCE_MAIN,
                                                  os.path.realpath(str(main)))
    assert allowed == [True, True, True]
    assert calls.count(("rev-parse", "--git-dir", "--git-common-dir")) == 1, calls


def test_a_lane_whose_git_pointer_changes_is_asked_again(tmp_path, monkeypatch):
    """The memo is keyed on the `.git` file's bytes: a lane re-pointed at
    another repository is never answered from the old one."""
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    other, other_wt = _lane(tmp_path / "second", {"scope": {"allowCliApproval": False}})
    assert crew_common.repo_config_dir(str(wt))[2] == crew_common.repo_config_dir(str(wt))[2]
    first = crew_common.repo_config_dir(str(wt))[2]
    # Rewritten in place: Git for Windows marks the file hidden, and opening a
    # hidden file with "w" is refused there.
    with open(wt / ".git", "r+b") as handle:
        handle.write((other_wt / ".git").read_bytes())
        handle.truncate()
    calls = _counting_git_out(monkeypatch)

    second = crew_common.repo_config_dir(str(wt))[2]

    assert os.path.realpath(first) == os.path.realpath(str(main))
    assert os.path.realpath(second) == os.path.realpath(str(other))
    assert calls.count(("rev-parse", "--git-dir", "--git-common-dir")) == 1, calls


def test_a_lane_whose_commondir_changes_is_asked_again(tmp_path, monkeypatch):
    """A-0014 review r1: git reads the common dir from the git dir's
    `commondir` file, so a change there (the `.git` file unchanged) is asked
    again rather than answered with the first repository."""
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    other, _other_wt = _lane(tmp_path / "second", {"scope": {"allowCliApproval": False}})
    assert crew_ticket.cli_approval_allowed(str(wt)) is True
    pointer = (wt / ".git").read_text(encoding="utf-8").strip()
    git_dir = (wt / pointer[len("gitdir:"):].strip()).resolve()
    (git_dir / "commondir").write_text(str(other / ".git") + "\n", encoding="utf-8")
    calls = _counting_git_out(monkeypatch)

    detail = crew_common.repo_config_dir(str(wt))[2]

    assert os.path.realpath(detail) == os.path.realpath(str(other)), (detail, main)
    assert crew_ticket.cli_approval_allowed(str(wt)) is False
    assert calls.count(("rev-parse", "--git-dir", "--git-common-dir")) == 1, calls


def _lane_git_dir(wt):
    """The git dir a lane's `.git` pointer names, resolved."""
    pointer = (wt / ".git").read_text(encoding="utf-8").strip()
    return (wt / pointer[len("gitdir:"):].strip()).resolve()


def _rewrite(path, data):
    """Replace `path`'s bytes in place: Git for Windows marks `.git` hidden,
    and opening a hidden file with "w" is refused there."""
    with open(path, "r+b") as handle:
        handle.write(data)
        handle.truncate()


MAIN_CHECKOUT_QUESTION = ("rev-parse", "--git-dir", "--git-common-dir")


def test_a_nul_byte_in_the_git_pointer_raises_nothing(tmp_path, monkeypatch):
    """A-0014 review r2: a NUL inside the `.git` pointer's gitdir path made
    `os.path.join`/`open` raise ValueError out of the memo key. It keys as
    None instead: git is asked on every read and its answer decides."""
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    git_dir = _lane_git_dir(wt)
    _rewrite(wt / ".git", b"gitdir: " + str(git_dir).encode("utf-8") + b"\x00junk\n")
    calls = _counting_git_out(monkeypatch)

    answers = [crew_common.repo_config_dir(str(wt)) for _ in range(2)]

    assert answers[0] == answers[1], answers
    assert calls.count(MAIN_CHECKOUT_QUESTION) == 2, calls


def test_a_nul_byte_in_the_git_pointer_raises_nothing_for_metrics(tmp_path, monkeypatch):
    """The neighbour reader of the same memo: `metrics_crew_dir` must not
    raise on that pointer either."""
    _main, wt = _lane(tmp_path, None)
    git_dir = _lane_git_dir(wt)
    _rewrite(wt / ".git", b"gitdir: " + str(git_dir).encode("utf-8") + b"\x00junk\n")
    _counting_git_out(monkeypatch)

    crew_dir, problem = crew_common.metrics_crew_dir(str(wt))

    assert isinstance(problem, str) and (crew_dir is None) == bool(problem), (crew_dir, problem)


def test_a_nul_byte_in_commondir_raises_nothing_and_is_not_remembered(tmp_path, monkeypatch):
    """The neighbour file: the key resolves the path `commondir` names (A-0014
    review r3), so a NUL there is a path crew cannot form. It raises nothing
    and keeps nothing: git is asked on every read."""
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    commondir = _lane_git_dir(wt) / "commondir"
    _rewrite(commondir, commondir.read_bytes().rstrip(b"\r\n") + b"\x00junk\n")
    calls = _counting_git_out(monkeypatch)

    answers = [crew_common.repo_config_dir(str(wt)) for _ in range(2)]

    assert answers[0] == answers[1], answers
    assert calls.count(MAIN_CHECKOUT_QUESTION) == 2, (answers, calls)


def _symlink_dir_or_skip(target, link):
    """A directory link at `link` to `target`: a junction on Windows (Git for
    Windows does not follow a symlinked gitdir, and a junction needs no
    privilege), a symlink elsewhere."""
    try:
        if os.name == "nt":
            import _winapi  # pylint: disable=import-outside-toplevel
            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError, ImportError, AttributeError) as exc:
        pytest.skip(f"cannot create a directory link here: {exc}")


def test_a_lane_whose_git_dir_symlink_is_retargeted_is_asked_again(tmp_path, monkeypatch):
    """A-0014 review r3: a `.git` pointer naming a symlink to a git dir keeps
    its bytes when the symlink is retargeted, and both git dirs' `commondir`
    hold the same relative bytes, so a key of bytes alone answered with the
    first repository. The key carries the resolved git dir and common dir."""
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    other, other_wt = _lane(tmp_path / "second", {"scope": {"allowCliApproval": False}})
    git_dir, other_git_dir = _lane_git_dir(wt), _lane_git_dir(other_wt)
    assert (git_dir / "commondir").read_bytes() == (other_git_dir / "commondir").read_bytes()
    link = tmp_path / "gitdir-link"
    _symlink_dir_or_skip(git_dir, link)
    _rewrite(wt / ".git", b"gitdir: " + str(link).encode("utf-8") + b"\n")
    _crew_dir, source, first = crew_common.repo_config_dir(str(wt))
    if source == crew_common.SOURCE_UNKNOWN:
        # Git for Windows resolves `commondir`'s `../..` lexically from the
        # link, so it finds no repository there; POSIX git resolves it through
        # the link. Measured 2026-10-29: "fatal: gitfile does not point to a
        # valid repository".
        pytest.skip(f"git here cannot use a linked gitdir: {first}")
    # A directory symlink is removed with rmdir on Windows, unlink on POSIX.
    (os.rmdir if os.name == "nt" else os.remove)(link)
    _symlink_dir_or_skip(other_git_dir, link)
    calls = _counting_git_out(monkeypatch)

    again = crew_common.repo_config_dir(str(wt))[2]

    assert os.path.realpath(first) == os.path.realpath(str(main)), first
    assert os.path.realpath(again) == os.path.realpath(str(other)), again
    assert calls.count(MAIN_CHECKOUT_QUESTION) == 1, calls


def test_an_answer_git_read_from_another_pointer_is_not_kept(tmp_path, monkeypatch):
    """A-0014 review r3: the key is read before git runs, so a pointer swapped
    to repository B for the length of the git call (and swapped back) stored
    B's answer under A's key. An answer is kept only when the git dir and
    common dir git reports are the ones the key was built from."""
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    _other, other_wt = _lane(tmp_path / "second", {"scope": {"allowCliApproval": False}})
    pointer_a, pointer_b = (wt / ".git").read_bytes(), (other_wt / ".git").read_bytes()
    real = crew_common.git_out

    def swapped(root, *args):
        _rewrite(wt / ".git", pointer_b)
        try:
            return real(root, *args)
        finally:
            _rewrite(wt / ".git", pointer_a)

    monkeypatch.setattr(crew_common, "git_out", swapped)
    crew_common.repo_config_dir(str(wt))
    monkeypatch.setattr(crew_common, "git_out", real)

    again = crew_common.repo_config_dir(str(wt))[2]

    assert os.path.realpath(again) == os.path.realpath(str(main)), again


def test_an_answer_git_read_from_another_commondir_is_not_kept(tmp_path, monkeypatch):
    """Neighbour: the same swap on the git dir's `commondir` (the pointer
    untouched) keeps nothing either."""
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    other, _other_wt = _lane(tmp_path / "second", {"scope": {"allowCliApproval": False}})
    commondir = _lane_git_dir(wt) / "commondir"
    original = commondir.read_bytes()
    real = crew_common.git_out

    def swapped(root, *args):
        _rewrite(commondir, str(other / ".git").encode("utf-8") + b"\n")
        try:
            return real(root, *args)
        finally:
            _rewrite(commondir, original)

    monkeypatch.setattr(crew_common, "git_out", swapped)
    crew_common.repo_config_dir(str(wt))
    monkeypatch.setattr(crew_common, "git_out", real)

    again = crew_common.repo_config_dir(str(wt))[2]

    assert os.path.realpath(again) == os.path.realpath(str(main)), again


def _finishes_within(seconds, call):
    """(finished, result) of `call()` run in a daemon thread for `seconds`.
    An unfinished call's result is `()`, not None, so the callers' `answer[1]`
    is a lint-clean subscript (pylint does not narrow away None after an
    assert) and still fails loudly if it is ever reached."""
    import threading  # pylint: disable=import-outside-toplevel
    box = []
    worker = threading.Thread(target=lambda: box.append(call()), daemon=True)
    worker.start()
    worker.join(seconds)
    return (not worker.is_alive()), (box[0] if box else ())


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo (POSIX)")
def test_a_fifo_commondir_does_not_block(tmp_path, monkeypatch):
    """A-0014 review r2: the memo key opened `<git dir>/commondir` with a plain
    `open`, which blocks forever on a FIFO with no writer, outside git_out's
    timeout. A file that is not regular is never read and keys as None. git is
    stubbed out so that only crew's own read is what is timed."""
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    commondir = _lane_git_dir(wt) / "commondir"
    commondir.unlink()
    os.mkfifo(commondir)  # pylint: disable=no-member
    monkeypatch.setattr(crew_common, "git_out", lambda *a: None)

    finished, answer = _finishes_within(5, lambda: crew_common.repo_config_dir(str(wt)))

    assert finished, "repo_config_dir blocked on a FIFO commondir"
    assert answer[1] == crew_common.SOURCE_UNKNOWN, answer


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo (POSIX)")
def test_a_fifo_git_pointer_does_not_block(tmp_path):
    """The neighbour file: a `.git` that is a FIFO is not a linked worktree's
    pointer, and is never opened."""
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    (wt / ".git").unlink()
    os.mkfifo(wt / ".git")  # pylint: disable=no-member

    finished, answer = _finishes_within(5, lambda: crew_common.repo_config_dir(str(wt)))

    assert finished, "repo_config_dir blocked on a FIFO .git"
    assert answer[1] == crew_common.SOURCE_OWN, answer


def test_a_commondir_that_is_a_directory_is_not_remembered(tmp_path, monkeypatch):
    """Neighbour of the FIFO case: a `commondir` that is a directory raises
    nothing and keeps nothing, so git is asked on every read."""
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    commondir = _lane_git_dir(wt) / "commondir"
    commondir.unlink()
    commondir.mkdir()
    calls = _counting_git_out(monkeypatch)

    answers = [crew_common.repo_config_dir(str(wt)) for _ in range(2)]

    assert answers[0] == answers[1], answers
    assert calls.count(MAIN_CHECKOUT_QUESTION) == 2, calls


def test_read_regular_reads_only_a_regular_file(tmp_path):
    """`_read_regular`, the one reader of both key files: a regular file's
    bytes, None for anything else, and a missing file raises
    FileNotFoundError (a git dir with no `commondir` keys as b"")."""
    (tmp_path / "f").write_bytes(b"x\x00y")
    (tmp_path / "d").mkdir()

    assert crew_common._read_regular(str(tmp_path / "f")) == b"x\x00y"  # pylint: disable=protected-access
    assert crew_common._read_regular(str(tmp_path / "d")) is None  # pylint: disable=protected-access
    with pytest.raises(FileNotFoundError):
        crew_common._read_regular(str(tmp_path / "missing"))  # pylint: disable=protected-access


def test_git_dir_in_the_environment_is_asked_every_time(tmp_path, monkeypatch):
    """A-0014 review r2: with GIT_DIR set git reads neither the lane's `.git`
    file nor its git dir's `commondir`, so a key built from them watched the
    wrong files and kept answering with a repository git had moved off.
    Nothing is remembered while GIT_DIR is set."""
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    second, second_wt = _lane(tmp_path / "second", {"scope": {"allowCliApproval": False}})
    third, _third_wt = _lane(tmp_path / "third", {"scope": {"allowCliApproval": True}})
    second_git_dir = _lane_git_dir(second_wt)
    monkeypatch.setenv("GIT_DIR", str(second_git_dir))
    calls = _counting_git_out(monkeypatch)

    first = crew_common.repo_config_dir(str(wt))[2]
    _rewrite(second_git_dir / "commondir", str(third / ".git").encode("utf-8") + b"\n")
    again = crew_common.repo_config_dir(str(wt))[2]

    assert os.path.realpath(first) == os.path.realpath(str(second)), first
    assert os.path.realpath(again) == os.path.realpath(str(third)), again
    assert calls.count(MAIN_CHECKOUT_QUESTION) == 2, calls


def test_git_common_dir_in_the_environment_is_asked_every_time(tmp_path, monkeypatch):
    """Neighbour: GIT_COMMON_DIR overrides `commondir` the same way, so it
    keeps nothing either."""
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    monkeypatch.setenv("GIT_COMMON_DIR", str((main / ".git").resolve()))
    calls = _counting_git_out(monkeypatch)

    answers = [crew_common.repo_config_dir(str(wt)) for _ in range(2)]

    assert answers[0] == answers[1], answers
    assert answers[0][1] == crew_common.SOURCE_MAIN, answers
    assert calls.count(MAIN_CHECKOUT_QUESTION) == 2, calls


def test_git_work_tree_alone_keeps_the_memo(tmp_path, monkeypatch):
    """Neighbour: GIT_WORK_TREE alone leaves git discovering the git dir from
    the lane's `.git` file, so the memo still applies (it is in the key)."""
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    monkeypatch.setenv("GIT_WORK_TREE", str(wt))
    calls = _counting_git_out(monkeypatch)

    answers = {crew_common.repo_config_dir(str(wt)) for _ in range(5)}

    assert len(answers) == 1 and next(iter(answers))[1] == crew_common.SOURCE_MAIN, answers
    assert calls.count(MAIN_CHECKOUT_QUESTION) == 1, calls


def test_could_not_tell_is_not_remembered(tmp_path, monkeypatch):
    """Only an answer is kept: git failing once must not make every later
    read in the process `unknown`."""
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    real = crew_common.git_out
    monkeypatch.setattr(crew_common, "git_out", lambda *a: None)
    assert crew_common.repo_config_dir(str(wt))[1] == crew_common.SOURCE_UNKNOWN
    monkeypatch.setattr(crew_common, "git_out", real)

    assert crew_common.repo_config_dir(str(wt))[1] == crew_common.SOURCE_MAIN


def test_resolver_works_on_a_git_without_path_format(tmp_path, monkeypatch):
    """git before 2.31 has no `--path-format`, and rev-parse echoes an
    argument it does not know as a line of its own."""
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    real = crew_common.git_out

    def old_git(root, *args):
        known = [a for a in args if not a.startswith("--path-format")]
        out = real(root, *known)
        if len(known) != len(args) and out is not None:
            return "--path-format=absolute\n" + out
        return out

    monkeypatch.setattr(crew_common, "git_out", old_git)

    assert crew_common.repo_config_dir(str(wt))[1] == crew_common.SOURCE_MAIN

# --- guard input, must-block and must-allow ---------------------------------------------
# The scope guard judges a write only for an active ticket, so each case has one
# (approved, Touch `src/**`) and writes `other/keep.py`, outside it.

def test_scope_mode_block_in_main_checkout_blocks_in_worktree(tmp_path):
    _main, wt = _lane(tmp_path, {"scope": {"mode": "block"}})
    ready(wt)

    assert crew_ticket.configured_mode(str(wt))[0] == "block"
    assert run_hook("module", "scope_guard", edit(wt, wt / "other" / "keep.py"), wt)[0] == 2


def test_worktree_own_scope_off_is_not_overridden_by_main_block(tmp_path):
    _main, wt = _lane(tmp_path, {"scope": {"mode": "block"}})
    ready(wt)
    _own(wt, "config.json", {"scope": {"mode": "off"}})

    assert crew_ticket.configured_mode(str(wt))[0] == "off"
    assert run_hook("module", "scope_guard", edit(wt, wt / "other" / "keep.py"), wt)[0] == 0


def _role_write(tmp_path, wt):
    home = tmp_path / "home"
    (home / ".claude" / "crew").mkdir(parents=True, exist_ok=True)
    payload = {"tool_name": "Write", "cwd": str(wt), "agent_type": "pm",
               "tool_input": {"file_path": str(wt / "src" / "app.py")}}
    return subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, "role_write_guard.py")],
        input=json.dumps(payload), capture_output=True, text=True, check=False, cwd=str(wt),
        env=dict(os.environ, CLAUDE_PROJECT_DIR=str(wt), HOME=str(home),
                 USERPROFILE=str(home)), timeout=120)


def test_role_write_guard_reads_the_inherited_layer(tmp_path):
    main, wt = _lane(tmp_path, None)
    (main / ".crew" / "config.json").write_text("{", encoding="utf-8")

    assert _role_write(tmp_path, wt).returncode == 2


def test_cloud_guard_reads_the_inherited_layer(tmp_path, monkeypatch):
    _main, wt = _lane(tmp_path, {"guards": {"cloudGuard": "block"}})
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(tmp_path / "absent.json"))

    assert cloud_guard.resolve_mode(str(wt))[0] == "block"


# --- every reader is routed -------------------------------------------------------------

CONFIG_NAMES = {"config.json", "crew.json"}
LABELS = {".crew/config.json", ".crew/crew.json"}

# The files allowed to name a repo config path outside the resolver, with the
# exact count of occurrences and why. A reader added beside an allowed label
# changes the count, so it is still caught. A join of `.crew` with a variable
# is counted too (a loop over config names reads that way), so the three
# variable joins that are not config reads are listed here by name.
ALLOWED = {
    "crew_platform.py": (1, "the writer: CONFIG_PATH, which never follows the main checkout"),
    # crew_autoclear_setup.py: the writer's own two files, plus the T-0106
    # --scan-root walk, which reads (never writes) each candidate's two files.
    "crew_autoclear_setup.py": (3, "the writer's own two files, the read-only scan"),
    "crew_migrate.py": (10, "the writer and its labels, plus the PM journal archive join; T-0038 "
                        "adds CONFIG_REL, the upgrade stage's own in-place target, and the "
                        "re-run's read of the crew.json it wrote; L-0725 adds the "
                        "`_refuse_dropped` label naming that same in-place target in its "
                        "refusal message (a string passed for display, never opened)"),
    "webtest_rules.py": (1, "a secret-file glob, not a read of the config"),
    "crew_route.py": (1, "a message label naming the repo layer"),
    "role_write_guard.py": (1, "a message label naming the corrupt layer"),
    "crew_autocycle.py": (1, "the wrap-up marker `.crew/<prefix><key>`, not the config"),
    # crew_config.py, one reason per site:
    # - the guard approval marker `.crew/<prefix><name>-<digest>`, not the config;
    # - repo_config_path: the repo writer's own ./.crew/config.json target and label;
    # - the `.crew/crew.json` legacy-file notice after a repo write, not a config read.
    "crew_config.py": (3, "approval marker, the repo writer's own path, crew.json notice"),
    # crew_config_menu.py, one reason per site:
    # - `crewJson`: whether the legacy `.crew/crew.json` exists, shown as a label;
    # - the same crew.json notice after a menu Save, not a config read;
    # - the delete path's backup file name `.crew/<BACKUP_PREFIX><stamp>`, own path;
    # - the scratch repo's config.json written to preview the post-heal rows.
    "crew_config_menu.py": (4, "crew.json label and notice, own backup path, scratch heal"),
    "crew_wave.py": (1, ("lane-init's copy of the main checkout's own .crew/config.json "
                         "into the lane, own paths")),
    # T-0068: CREW_CONTENT_PATHS names the two config files as content that is
    # never crew bookkeeping (always reviewed and judged); a list entry, not a read.
    # CLDDEV-373 adds two: the check for an own config and the mode read used only when
    # git gave no answer, where the resolver (which asks git) cannot be used.
    "crew_ticket.py": (4, "CREW_CONTENT_PATHS, and the files-only read for when git gives no answer"),
    "review_run.py": (2, "CREW_CONFIG_PATHS: the fingerprint's two config path constants, "
                         "never a config read"),
    # R-32: judge_change's `_materialise` writes each side's repo layer into its own
    # throwaway root before the readers run; the real repo config is never read there.
    "crew_protected.py": (1, "judge_change's throwaway-root copy, own path, never the real config"),
    # R-04: `explain` reads the repo layer's raw worktrees.root only to report that
    # crew_paths ignores it; no location is ever resolved from that read.
    "crew_paths.py": (1, "_repo_layer_root: report-only read of the ignored repo worktrees.root"),
    # CLDDEV-180: the config doctor's LABELS table, the display name of the repo layer
    # in its report; a message label like role_write_guard's, never opened. Its reads
    # go through crew_common.repo_config_dir.
    "crew_config_doctor.py": (1, "LABELS: the repo layer's display name in the report, never opened"),
    # CLDDEV-190: load_config's decode-failure label, the layer name passed to
    # record_config_error for the could-not-tell message; never opened. The read
    # itself goes through crew_common.repo_config_file.
    "crew_state.py": (1, "record_config_error label naming the repo layer, never opened"),
    # CLDDEV-335: SessionStart's per-session markers under this checkout's own
    # `.crew/`, never the config and never the main checkout's.
    "crew_handoff_read.py": (3, "the per-session markers, not the config"),
    # CLDDEV-335: config_file() asks the resolver first; for own or unknown it
    # keeps handoff-write.sh's literal gate on ./.crew, the same directory.
    "crew_handoff_write.py": (2, "the gate on this checkout's own two files, after the resolver"),
}


def _docstring_ids(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(
                    getattr(body[0], "value", None), ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _const(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _repo_config_sites(tree):
    """Each `os.path.join(..., ".crew", <config name or any expression>)` and
    each whole-string `.crew/config.json`/`.crew/crew.json` constant."""
    docstrings = _docstring_ids(tree)
    sites, in_join = [], set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "join":
            args = node.args
            for index, arg in enumerate(args[:-1]):
                if _const(arg) == ".crew":
                    nxt = args[index + 1]
                    if _const(nxt) is None or _const(nxt) in CONFIG_NAMES:
                        sites.append(node.lineno)
                        in_join.update(id(a) for a in args)
    for node in ast.walk(tree):
        if _const(node) in LABELS and id(node) not in docstrings and id(node) not in in_join:
            sites.append(node.lineno)
    return sites


def test_no_module_reads_repo_config_outside_the_resolver():
    found = {}
    for name in sorted(os.listdir(SCRIPTS)):
        if not name.endswith(".py"):
            continue
        with open(os.path.join(SCRIPTS, name), encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        sites = _repo_config_sites(tree)
        if sites or name in ALLOWED:
            found[name] = sites

    unrouted = {name: lines for name, lines in found.items()
                if len(lines) != ALLOWED.get(name, (0, ""))[0]}

    assert unrouted == {}


# --- heal never shadows, and the source is shown ----------------------------------------

def test_heal_config_creates_nothing_in_an_inheriting_worktree(tmp_path):
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    (wt / ".crew").mkdir()

    cfg, message = crew_platform.heal_config(str(wt))

    assert cfg is None and str(main / ".crew" / "config.json") in message
    assert not (wt / ".crew" / "config.json").exists()



def test_heal_config_creates_nothing_when_git_could_not_tell(tmp_path, monkeypatch):
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    (wt / ".crew").mkdir()
    monkeypatch.setattr(crew_common, "git_out", lambda *a: None)

    cfg, message = crew_platform.heal_config(str(wt))

    assert cfg is None and "could not tell" in message
    assert not (wt / ".crew" / "config.json").exists()


def test_heal_config_still_heals_a_worktree_whose_main_checkout_has_none(tmp_path):
    _main, wt = _lane(tmp_path, None)
    (wt / ".crew").mkdir()

    cfg, _message = crew_platform.heal_config(str(wt))

    assert cfg is not None and (wt / ".crew" / "config.json").exists()

def test_heal_config_still_heals_a_main_checkout(tmp_path):
    main = make_repo(tmp_path, mode=None, name="main")

    cfg, _message = crew_platform.heal_config(str(main))

    assert cfg is not None and (main / ".crew" / "config.json").exists()


def test_status_config_line_names_the_main_checkout_source(tmp_path):
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})

    text = "\n".join(crew_status._config_lines(str(wt))[0])  # pylint: disable=protected-access

    assert "inherited from the main checkout" in text
    assert str(main / ".crew" / "config.json") in text


def test_status_config_line_says_when_git_could_not_tell(tmp_path, monkeypatch):
    _main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    monkeypatch.setattr(crew_common, "git_out", lambda *a: None)

    text = "\n".join(crew_status._config_lines(str(wt))[0])  # pylint: disable=protected-access

    assert "could not tell" in text



def test_status_names_the_main_config_a_worktree_own_config_shadows(tmp_path):
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    _own(wt, "config.json", {"scope": {"mode": "off"}})

    text = "\n".join(crew_status._config_lines(str(wt))[0])  # pylint: disable=protected-access

    assert "not read" in text and str(main / ".crew") in text


@pytest.mark.parametrize("case", ["main-checkout", "worktree-main-has-none"])
def test_status_has_no_shadow_line_when_nothing_is_shadowed(tmp_path, case):
    main, wt = _lane(tmp_path, None if case == "worktree-main-has-none"
                     else {"scope": {"allowCliApproval": True}})
    _own(wt, "config.json", {"scope": {"mode": "off"}})

    root = main if case == "main-checkout" else wt
    text = "\n".join(crew_status._config_lines(str(root))[0])  # pylint: disable=protected-access

    assert "not read" not in text

def _explain(root, *extra):
    home = root.parent / "home"
    home.mkdir(exist_ok=True)
    return subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, "crew_config.py"), "--root", str(root)]
        + list(extra), capture_output=True, text=True, check=False, timeout=120,
        env=dict(os.environ, HOME=str(home), USERPROFILE=str(home)))


def test_explain_prints_the_repo_layer_path_and_source(tmp_path):
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})

    in_wt = _explain(wt, "--explain").stdout
    in_main = _explain(main, "--explain").stdout
    as_json = _explain(wt, "--json").stdout

    assert "repo layer:" in in_wt and str(main / ".crew" / "config.json") in in_wt
    assert "(own)" in in_main
    assert isinstance(json.loads(as_json), list)


def test_explain_names_the_main_config_a_worktree_own_config_shadows(tmp_path):
    main, wt = _lane(tmp_path, {"scope": {"allowCliApproval": True}})
    _own(wt, "config.json", {"scope": {"mode": "off"}})

    in_wt = _explain(wt, "--explain").stdout

    assert "not read" in in_wt and str(main / ".crew") in in_wt


# --- review_run.graph_out reads the resolved config (T-0028, owner 2026-09-30) ---------

def test_graph_out_in_a_lane_reads_the_main_checkouts_config(tmp_path):
    """Must-block: a linked worktree with no `.crew/` config of its own
    resolves graph.out from the main checkout, as crew_freshness does."""
    _main, wt = _lane(tmp_path, {"graph": {"out": "build/graph"}})

    assert review_run.graph_out(str(wt)) == "build/graph"


def test_graph_out_in_a_lane_with_its_own_config_reads_its_own(tmp_path):
    _main, wt = _lane(tmp_path, {"graph": {"out": "build/graph"}})
    _own(wt, "config.json", {"graph": {"out": "own/graph"}})

    assert review_run.graph_out(str(wt)) == "own/graph"


def test_graph_out_is_none_when_git_could_not_tell_whose_config(tmp_path, monkeypatch):
    """`unknown` sets nothing aside: an excused directory is never guessed."""
    _main, wt = _lane(tmp_path, {"graph": {"out": "build/graph"}})
    monkeypatch.setattr(crew_common, "git_out", lambda *a: None)

    assert review_run.graph_out(str(wt)) is None
