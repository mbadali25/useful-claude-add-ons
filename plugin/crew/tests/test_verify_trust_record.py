"""The approval record (CLDDEV-390): report only.

THE RULE: in every state of the record, `check` answers with the same exit code
and the same first line as it does with the record code switched off, which is
what `evaluate` says on its own. The record adds at most one line after it.

Then: the line names a grant no approval command noted; nothing is named for a
grant one did; existing grants are noted once with no person; `status` writes
nothing; `accept-grants` notes exactly what it listed, after a person confirms.
"""
import io
import json
import os
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
import verify_trust

_VERIFY = json.dumps({"version": 1, "rules": [{"paths": ["a.py"], "run": ["true"]}]})
_OWNER = "github.com/mbadali25"
_URL = "https://github.com/mbadali25/useful.git"
_WARN = "not recorded by an approval command, still honoured"


@pytest.fixture(name="home", autouse=True)
def _home(tmp_path, monkeypatch):
    """The account home and the store are this test's own. The store is named
    by HOME, not by CREW_VERIFY_TRUST_FILE, which is never adopted."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(verify_trust, "_account_home", lambda: str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv(verify_trust.ENV_STORE, raising=False)
    monkeypatch.delenv("CREW_TEST_TRUST_ALL", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    return home


def _store_file(home):
    return home / ".claude" / "crew" / "verify-trust.json"


def _records(home):
    return home / ".claude" / "crew" / "trust-seals"


def _record_file(home):
    return verify_trust._store_record(str(_store_file(home)))  # pylint: disable=protected-access


def _git(root, *args):
    subprocess.run(("git",) + args, cwd=root, check=True, capture_output=True, timeout=60)


def _repo(tmp_path, name="repo", remote=None):
    root = tmp_path / name
    (root / ".crew").mkdir(parents=True)
    _git(root, "init", "-q")
    if remote:
        _git(root, "remote", "add", "origin", remote)
    (root / ".crew" / "verify.json").write_text(_VERIFY, encoding="utf-8")
    return root


def _identity(root):
    return verify_trust.repo_identity(str(root))[0]


def _sha(root):
    return verify_trust.digest(str(root))[0]


def _write_store(home, repos=None, owners=None, **extra):
    path = _store_file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "repos": repos or {}, "owners": owners or {}, **extra}),
                    encoding="utf-8")


def _stored(home):
    return json.loads(_store_file(home).read_text(encoding="utf-8"))


def _approve(root):
    assert verify_trust.main(["approve", "--root", str(root), "--yes"]) == 0


def _allow():
    assert verify_trust.main(["allow-owner", _OWNER, "--yes"]) == 0


def _check(root, capsys):
    capsys.readouterr()
    code = verify_trust.main(["check", "--root", str(root)])
    return code, capsys.readouterr().out.splitlines()


def _plant_hash(home, root):
    """A grant written straight into the store, keeping what is there."""
    data = _stored(home) if _store_file(home).exists() else {"version": 1, "repos": {}, "owners": {}}
    data["repos"].setdefault(_identity(root), {}).setdefault("hashes", []).append(_sha(root))
    _write_store(home, **{k: v for k, v in data.items() if k != "version"})


# ------------------------------------------------ the verdict is main's verdict


def _scene(tmp_path, home, grant):
    """A repo whose verdict is decided by `grant`, with other grants recorded."""
    other = _repo(tmp_path, "other")
    _approve(other)
    root = _repo(tmp_path, remote=_URL)
    if grant == "approved":
        _approve(root)
    elif grant == "planted":
        _plant_hash(home, root)
    elif grant == "owner":
        _allow()
    elif grant == "changed":
        _approve(root)
        (root / ".crew" / "verify.json").write_text(_VERIFY + " ", encoding="utf-8")
    elif grant == "remote-changed":
        _allow()
        assert verify_trust.main(["check", "--root", str(root)]) == 0
        _git(root, "remote", "set-url", "origin", "https://github.com/mbadali25/elsewhere.git")
    return root


def _damage(kind, home, monkeypatch):
    record = _record_file(home)
    if kind == "intact":
        return
    if kind == "missing":
        os.remove(record)
    elif kind == "no-directory":
        for name in os.listdir(_records(home)):
            os.remove(_records(home) / name)
        os.rmdir(_records(home))
    elif kind == "parent-is-a-file":
        _damage("no-directory", home, monkeypatch)
        _records(home).write_text("x", encoding="utf-8")
    elif kind == "directory":
        os.remove(record)
        os.mkdir(record)
    elif kind == "fifo":
        os.remove(record)
        os.mkfifo(record)  # pylint: disable=no-member
    elif kind == "unreadable":
        real = verify_trust.read_regular

        def refuse(path):
            if "trust-seals" in path:
                raise verify_trust.TrustError("cannot read it")
            return real(path)
        monkeypatch.setattr(verify_trust, "read_regular", refuse)
    elif kind == "no-home":
        monkeypatch.setattr(verify_trust, "_account_home", _no_home)
    elif kind == "relative-home":
        monkeypatch.setattr(verify_trust, "_account_home", lambda: "relative")
    elif kind == "crash":
        monkeypatch.setattr(verify_trust, "_unrecorded", _boom)
    else:
        content = {"empty": b"", "not-json": b"{", "a-list": b"[]", "bad-shape": b'{"version": 1}',
                   "newer": b'{"version": 9}', "binary": b"\xff\xfe", "deep": b"[" * 100_000}[kind]
        with open(record, "wb") as handle:
            handle.write(content)


def _no_home():
    raise KeyError("no passwd entry")


def _boom(*_args):
    raise RuntimeError("anything at all")


# A FIFO state exists only where a FIFO can be made.
_STATES = ["intact", "missing", "no-directory", "parent-is-a-file", "directory", "unreadable",
           "no-home", "relative-home", "crash", "empty", "not-json", "a-list", "bad-shape", "newer",
           "binary", "deep"] + (["fifo"] if hasattr(os, "mkfifo") else [])
_EXPECTED = {"approved": 0, "planted": 0, "owner": 0, "changed": 11, "remote-changed": 12, "nothing": 10}


@pytest.mark.parametrize("grant", list(_EXPECTED))
@pytest.mark.parametrize("state", _STATES)
def test_the_verdict_is_the_same_as_without_the_record(tmp_path, home, monkeypatch, capsys, state, grant):
    root = _scene(tmp_path, home, grant)
    _damage(state, home, monkeypatch)

    code, lines = _check(root, capsys)
    monkeypatch.setattr(verify_trust, "_report_record", lambda *_args: None)
    alone, only = _check(root, capsys)

    assert (code, lines[0]) == (alone, only[0])
    assert code == _EXPECTED[grant]
    assert len(lines) <= 2, lines


@pytest.mark.parametrize("state", _STATES)
def test_a_writer_keeps_its_exit_code_in_every_record_state(tmp_path, home, monkeypatch, state):
    root = _scene(tmp_path, home, "approved")
    _damage(state, home, monkeypatch)

    _approve(root)
    _allow()
    codes = [verify_trust.main(["disallow-owner", _OWNER, "--yes"]),
             verify_trust.main(["revoke", "--root", str(root)])]

    assert codes == [0, 0]
    assert _identity(root) not in _stored(home)["repos"] and not _stored(home)["owners"]


@pytest.mark.parametrize("state", _STATES)
def test_status_answers_in_every_record_state(tmp_path, home, monkeypatch, capsys, state):
    root = _scene(tmp_path, home, "approved")
    _damage(state, home, monkeypatch)
    capsys.readouterr()

    assert verify_trust.main(["status", "--root", str(root)]) == 0

    assert "verdict: exit 0" in capsys.readouterr().out


@pytest.mark.parametrize("state", ["directory", "unreadable", "no-home", "crash", "not-json", "newer"])
def test_a_record_that_cannot_be_checked_is_one_line_that_says_so(tmp_path, home, monkeypatch, capsys, state):
    root = _scene(tmp_path, home, "approved")
    _damage(state, home, monkeypatch)

    _code, lines = _check(root, capsys)

    assert len(lines) == 2 and "approval record could not be checked" in lines[1], lines


def test_no_grants_and_no_home_adds_nothing(tmp_path, monkeypatch, capsys):
    root = _repo(tmp_path)
    monkeypatch.setattr(verify_trust, "_account_home", _no_home)

    code, lines = _check(root, capsys)

    assert (code, len(lines)) == (10, 1)


# ------------------------------------------------------------------ the warning


def test_a_recorded_grant_adds_no_line(tmp_path, capsys):
    root = _repo(tmp_path, remote=_URL)
    _approve(root)
    _allow()

    code, lines = _check(root, capsys)

    assert (code, len(lines)) == (0, 1), lines


def test_a_hash_written_into_the_store_is_honoured_and_named(tmp_path, home, capsys):
    _approve(_repo(tmp_path, "other"))
    root = _repo(tmp_path)
    _plant_hash(home, root)

    code, lines = _check(root, capsys)

    assert code == 0 and _WARN in lines[1] and f"hash {_sha(root)[:12]} of" in lines[1], lines


def test_an_owner_written_into_the_store_is_named(tmp_path, home, capsys):
    root = _repo(tmp_path, remote=_URL)
    _approve(root)
    data = _stored(home)
    _write_store(home, data["repos"], {_OWNER: {"under": []}}, sealed=True)

    code, lines = _check(root, capsys)

    assert code == 0 and f"owner {_OWNER} (unrestricted)" in lines[1], lines


def test_an_owner_restriction_widened_by_hand_is_named(tmp_path, home, capsys):
    root = _repo(tmp_path, remote=_URL)
    assert verify_trust.main(["allow-owner", _OWNER, "--under", str(tmp_path), "--yes"]) == 0
    data = _stored(home)
    _write_store(home, data["repos"], {_OWNER: {"under": []}}, sealed=True)

    _code, lines = _check(root, capsys)

    assert f"owner {_OWNER} (unrestricted)" in lines[1], lines


@pytest.mark.parametrize("pin", [None, "rewritten"])
def test_a_pin_removed_or_rewritten_by_hand_stays_named(tmp_path, home, capsys, pin):
    root = _repo(tmp_path, remote=_URL)
    _allow()
    assert _check(root, capsys)[1][1:] == []
    moved = "https://github.com/mbadali25/elsewhere.git"
    _git(root, "remote", "set-url", "origin", moved)
    data = _stored(home)
    data["repos"][_identity(root)]["pin"] = None if pin is None else [moved]
    _write_store(home, data["repos"], data["owners"], sealed=True)

    for _run in range(2):
        code, lines = _check(root, capsys)
        assert code == 0 and "remote pin of" in lines[1], lines


def test_the_first_pin_of_a_recorded_owner_is_recorded(tmp_path, home, capsys):
    root = _repo(tmp_path, remote=_URL)
    _allow()

    _check(root, capsys)

    with open(_record_file(home), encoding="utf-8") as handle:
        record = json.load(handle)
    assert record["pins"] == {_identity(root): [_URL]}


def test_an_auto_owner_added_by_hand_is_named(tmp_path, home, capsys):
    root = _repo(tmp_path)
    _approve(root)
    config = home / ".claude" / "crew" / "config.json"
    config.write_text(json.dumps({"verifyTrust": {"autoOwners": [{"owner": _OWNER}]}}), encoding="utf-8")

    code, lines = _check(root, capsys)

    assert code == 0 and f"autoOwners {_OWNER} (branch main)" in lines[1], lines


def test_a_planted_name_cannot_add_a_line(tmp_path, home, capsys):
    root = _repo(tmp_path)
    _approve(root)
    data = _stored(home)
    _write_store(home, data["repos"], {"a\nverify trust: ok": {}}, sealed=True)

    _code, lines = _check(root, capsys)

    assert len(lines) == 2 and _WARN in lines[1], lines


def test_many_unrecorded_grants_stay_on_one_line(tmp_path, home, capsys):
    root = _repo(tmp_path)
    _approve(root)
    data = _stored(home)
    _write_store(home, data["repos"], {f"github.com/o{n}": {} for n in range(9)}, sealed=True)

    _code, lines = _check(root, capsys)

    assert len(lines) == 2 and "(+4 more)" in lines[1], lines


def test_each_store_has_its_own_record(tmp_path, monkeypatch, capsys):
    first = _repo(tmp_path, "first")
    _approve(first)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "profile"))
    second = _repo(tmp_path, "second")
    _approve(second)

    assert len(_check(second, capsys)[1]) == 1
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert len(_check(first, capsys)[1]) == 1


# --------------------------------------------------------------------- adoption


def test_existing_grants_are_recorded_once_with_no_person(tmp_path, home, capsys):
    root = _repo(tmp_path)
    _write_store(home, {_identity(root): {"hashes": [_sha(root)]}})

    first = _check(root, capsys)
    second = _check(root, capsys)

    assert first[0] == 0 and "recorded 1 existing grant(s), once" in first[1][1], first
    assert second == (0, first[1][:1])
    assert _stored(home)["sealed"] is True


def test_a_record_that_goes_missing_is_reported_and_not_rebuilt(tmp_path, home, capsys):
    root = _repo(tmp_path)
    _approve(root)
    os.remove(_record_file(home))

    for _run in range(2):
        code, lines = _check(root, capsys)
        assert code == 0 and _WARN in lines[1], lines
    assert not os.path.exists(_record_file(home))


def test_a_store_that_appears_after_the_first_check_is_not_adopted(tmp_path, home, capsys):
    root = _repo(tmp_path)
    assert _check(root, capsys)[0] == 10
    _plant_hash(home, root)

    code, lines = _check(root, capsys)

    assert code == 0 and _WARN in lines[1], lines


def test_a_writer_records_the_existing_grants_before_its_own(tmp_path, home, capsys):
    old = _repo(tmp_path, "old")
    _write_store(home, {_identity(old): {"hashes": [_sha(old)]}})

    _approve(_repo(tmp_path))

    assert len(_check(old, capsys)[1]) == 1


def test_a_named_store_is_never_adopted_and_writes_nothing(tmp_path, home, monkeypatch, capsys):
    root = _repo(tmp_path)
    store = tmp_path / "named.json"
    store.write_text(json.dumps({"version": 1, "owners": {},
                                 "repos": {_identity(root): {"hashes": [_sha(root)]}}}), encoding="utf-8")
    before = store.read_bytes()
    monkeypatch.setenv(verify_trust.ENV_STORE, str(store))

    code, lines = _check(root, capsys)

    assert code == 0 and _WARN in lines[1], lines
    assert store.read_bytes() == before and not _records(home).exists()


def test_an_adoption_that_cannot_be_written_still_verifies_and_says_so(tmp_path, home, capsys):
    root = _repo(tmp_path)
    _write_store(home, {_identity(root): {"hashes": [_sha(root)]}})
    _records(home).write_text("in the way", encoding="utf-8")

    code, lines = _check(root, capsys)

    assert code == 0 and len(lines) == 2 and "verify trust: warning" in lines[1], lines
    assert "sealed" not in _stored(home)


def test_status_writes_nothing(tmp_path, home, capsys):
    root = _repo(tmp_path)
    _write_store(home, {_identity(root): {"hashes": [_sha(root)]}})
    before = _store_file(home).read_bytes()

    assert verify_trust.main(["status", "--root", str(root)]) == 0

    assert "record: not started" in capsys.readouterr().out
    assert _store_file(home).read_bytes() == before and not _records(home).exists()


def test_status_lists_every_unrecorded_grant(tmp_path, home, capsys):
    root = _repo(tmp_path)
    _approve(root)
    data = _stored(home)
    _write_store(home, data["repos"], {f"github.com/o{n}": {} for n in range(7)}, sealed=True)
    capsys.readouterr()

    verify_trust.main(["status", "--root", str(root)])

    assert capsys.readouterr().out.count("unrecorded: owner") == 7


# ---------------------------------------------------------------- accept-grants


def _planted(tmp_path, home):
    _approve(_repo(tmp_path, "other"))
    root = _repo(tmp_path)
    _plant_hash(home, root)
    return root


def test_accept_grants_records_what_it_listed(tmp_path, home, capsys):
    root = _planted(tmp_path, home)

    assert verify_trust.main(["accept-grants", "--root", str(root), "--yes"]) == 0

    assert len(_check(root, capsys)[1]) == 1


@pytest.mark.parametrize("session, args", [(True, ["--yes"]), (False, [])])
def test_accept_grants_needs_the_same_person_as_approve(tmp_path, home, monkeypatch, capsys, session, args):
    root = _planted(tmp_path, home)
    if session:
        monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)

    assert verify_trust.main(["accept-grants", "--root", str(root), *args]) == 1

    assert _WARN in _check(root, capsys)[1][1]


def test_accept_grants_does_not_record_what_arrives_after_the_listing(tmp_path, home, monkeypatch, capsys):
    root = _planted(tmp_path, home)
    late = _repo(tmp_path, "late")

    def confirm(*_args, **_kwargs):
        _plant_hash(home, late)
        return True
    monkeypatch.setattr(verify_trust, "_confirm", confirm)

    assert verify_trust.main(["accept-grants", "--root", str(root)]) == 0

    assert _WARN in _check(late, capsys)[1][1]


def test_an_older_approve_is_honoured_and_a_newer_one_clears_the_line(tmp_path, home, capsys):
    _approve(_repo(tmp_path, "other"))
    root = _repo(tmp_path)
    _plant_hash(home, root)  # what an older version's `approve` leaves
    assert _check(root, capsys)[0] == 0

    _approve(root)

    assert len(_check(root, capsys)[1]) == 1


# ------------------------------------------------------------------------ guard


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    "python3 hooks/scripts/verify_trust.py accept-grants",
    "python3 hooks/scripts/verify_trust.py accept-grants --yes",
    "python3 hooks/scripts/verify_trust.py accept''-grants",
    "python3 -m verify_trust accept-grants",
    'python3 -c "import verify_trust; verify_trust.cmd_accept_grants(None)"',
])
def test_the_guard_refuses_a_model_recording_grants(tmp_path, tool, command):
    reason = scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command},
                                        "cwd": str(tmp_path)})

    assert reason


def test_the_guard_refuses_the_new_verb_handed_to_a_copy_of_the_script(tmp_path):
    command = f"python3 {tmp_path.as_posix()}/copied_tool.py accept-grants"

    reason = scope_guard.trust_refusal({"tool_name": "Bash", "tool_input": {"command": command},
                                        "cwd": str(tmp_path)})

    assert reason


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    "sed -n '1,20p' ~/.claude/crew/trust-seals/auto.json",
    "rm old.json && grep -rn trust-seals docs",
    "git mv docs/trust-seals.md docs/trust-record.md",
    "python -m pytest plugin/crew/tests -k trust-seals",
    "cat ~/.claude/crew/trust-seals/auto.json",
    "grep -n accept-grants hooks/scripts/verify_trust.py",
])
def test_the_guard_allows_ordinary_commands_about_the_record(tmp_path, tool, command):
    reason = scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command},
                                        "cwd": str(tmp_path)})

    assert reason is None


@pytest.mark.parametrize("failure", ["cp1252", "print-raises"])
def test_the_warning_never_raises_or_changes_the_exit_code(tmp_path, home, monkeypatch, failure):
    root = _planted(tmp_path, home)
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="cp1252", errors="strict", newline="\n")
    monkeypatch.setattr(verify_trust, "__file__", os.path.join(str(tmp_path), "\u0141ukasz", "verify_trust.py"))
    if failure == "print-raises":
        real = out.write

        def write(value):
            if "warning" in value:
                raise OSError("no room")
            return real(value)
        monkeypatch.setattr(out, "write", write)
    monkeypatch.setattr(sys, "stdout", out)

    code = verify_trust.main(["check", "--root", str(root)])
    out.flush()

    assert code == 0
    assert raw.getvalue().startswith(b"verify trust: trusted")
    if failure == "cp1252":
        assert _WARN.encode("ascii") in raw.getvalue()
        assert b"\\u0141ukasz" in raw.getvalue()
