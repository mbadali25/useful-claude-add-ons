"""R-71 model decisions, exclusive counter claims and controls for each guard."""
import contextlib
import io
import json
import os
from pathlib import Path
import types

import pytest

import context
import crew_orchestrate as orch

# pylint: disable=protected-access
ROOT = Path(context._ROOT)
KEY = "CLDDEV-98"
H, S, O, F = "claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6", "claude-fable-5-2"
S55, O55 = "claude-sonnet-5-5", "claude-opus-5-5"
NAMES = {H: "Haiku 5.5", S: "Sonnet 5.6", O: "Opus 5.6", F: "Fable 5.2",
         S55: "Sonnet 5.5", O55: "Opus 5.5", None: None}
ROWS = {
    H: (H, H, H, S, S, F, F, F, F, None),
    S: (S, S, S, O, O, F, F, F, F, None),
    O: (O, O, O, F, F, F, F, F, F, None),
    F: (F, F, F, F, F, F, F, F, F, None),
    # CLDDEV-281: a 5.5 pin still runs as given, then steps up from its 5.6 rung.
    S55: (S55, S55, S55, O, O, F, F, F, F, None),
    O55: (O55, O55, O55, F, F, F, F, F, F, None),
}
FIRST = '{"kind":"route","n":1}'
SECOND = '{"kind":"route","n":2}'


def _cli(*args, module=orch):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = module.main(list(args))
    if code:
        assert not out.getvalue()
        assert len(err.getvalue().splitlines()) == 1
    else:
        assert not err.getvalue()
    return code, out.getvalue() or err.getvalue()


def _row(module, start, number, expected):
    result = module.model_for_round(start, number)
    assert result["action"] == ("restart" if expected is None else "run")
    assert result["model"] == expected
    assert result["model_name"] == NAMES[expected]
    assert result["round"] == number and result["reason"]


@pytest.mark.parametrize("start,number,expected", [
    (start, number, expected) for start, row in ROWS.items() for number, expected in enumerate(row, 1)
])
def test_model_table(start, number, expected):
    _row(orch, start, number, expected)


@pytest.mark.parametrize("number", [0, 11, -1, True, "3", 3.0])
def test_bad_round(number):
    with pytest.raises(orch.UsageError):
        orch.model_for_round(H, number)


@pytest.mark.parametrize("start,number", [("unknown", "3"), ("", "4"), (H, "11"), (H, "x")])
def test_model_usage(start, number):
    assert _cli("model", "--start", start, "--round", number)[0] == 2


def test_reports():
    code, report = _cli("model", "--start", H, "--round", "4", "--json")
    assert code == 0 and json.loads(report) == orch.model_for_round(H, 4)
    code, table = _cli("tables")
    assert code == 0 and all(name in table for name in (H, S, O, F)) and "restart" in table
    # CLDDEV-281: the table lists the current ladder only, not the 5.5 pins it still accepts
    assert S55 not in table and O55 not in table


def _write(path, content):
    path.write_text(content, encoding="utf-8", errors="strict", newline="\n")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """Keep every claim in the fixture, independent of Git ownership rules."""
    common = tmp_path / ".git"
    common.mkdir()
    monkeypatch.setattr(orch, "_common_dir", lambda root: Path(root) / ".git")
    return tmp_path


def _ledger(root):
    return root / ".git" / "crew" / "tickets" / KEY / "counters"


def _counter(root, verb="record", kind="route", ticket=KEY, module=orch):
    extra = ["--note", "first\nline"] if verb == "record" else []
    return _cli(verb, "--root", str(root), "--ticket", ticket, "--kind", kind, *extra, module=module)


def _limit(root, kind="route", limit=2, module=orch):
    assert _counter(root, kind=kind, module=module) == (1, f"{kind} limit {limit} reached ({limit} recorded)\n")
    assert not (_ledger(root) / f"{kind}-{limit + 1}").exists()


def test_limits_and_isolation(repo):
    assert _counter(repo, "count") == (0, "route: 0 of 2\n")
    assert not _ledger(repo).exists()
    for kind, limit in [("route", 2), ("restart", 1)]:
        for n in range(1, limit + 1):
            assert _counter(repo, kind=kind) == (0, f"recorded: {kind} {n} of {limit}\n")
            assert _counter(repo, "count", kind) == (0, f"{kind}: {n} of {limit}\n")
            data = json.loads((_ledger(repo) / f"{kind}-{n}").read_bytes())
            assert data["kind"] == kind and data["n"] == n
            assert data["at"].endswith("Z") and data["note"] == "first\nline"
        _limit(repo, kind, limit)
    assert _counter(repo, "count", ticket="ABC-2") == (0, "route: 0 of 2\n")


@pytest.mark.parametrize("ticket", ["../x", "clddev-98", "", "ABC-2\n"])
def test_bad_ticket(repo, ticket):
    assert _counter(repo, ticket=ticket)[0] == 2


def test_no_repo(tmp_path):
    assert _counter(tmp_path, "count")[0] == 3


def test_git_environment_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "wrong"))
    assert Path(orch._common_dir(ROOT)).is_absolute()


def _unknown(root, kind="route", module=orch):
    for verb in ("record", "count"):
        code, reason = _counter(root, verb, kind, module=module)
        assert code == 3 and reason.startswith("could not tell:")


@pytest.mark.parametrize("name,content", [
    ("route-1", "{"), ("route-1", ""), ("route-2", SECOND), ("route-1", SECOND),
    ("route-1", '{"kind":"restart","n":1}'), ("route-1", '{"kind":"route","n":true}'),
    ("route-1", "[]"), ("route-x", FIRST), ("route-01", FIRST), ("route", FIRST),
])
def test_corrupt(repo, monkeypatch, name, content):
    monkeypatch.setattr(orch, "_EMPTY_RETRIES", 1)
    ledger = _ledger(repo)
    ledger.mkdir(parents=True)
    _write(ledger / name, content)
    _unknown(repo)
    assert list(ledger.iterdir()) == [ledger / name]
    assert (ledger / name).read_bytes() == content.encode()
    assert _counter(repo, "count", "restart") == (0, "restart: 0 of 1\n")


@pytest.mark.parametrize("case", ["file", "directory", "link", "linked-dir", "unreadable"])
def test_unsafe_paths(repo, case):
    ledger = _ledger(repo)
    ledger.parent.mkdir(parents=True)
    if case == "file":
        _write(ledger, "blocked")
    elif case in ("link", "linked-dir"):
        if os.name == "nt":
            pytest.skip("Windows symlinks require privileges or developer mode")
        try:
            if case == "link":
                ledger.mkdir()
                _write(repo / "target", FIRST)
                (ledger / "route-1").symlink_to(repo / "target")
            else:
                ledger.symlink_to(repo, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"cannot create symlink: {exc}")
    elif case == "directory":
        (ledger / "route-1").mkdir(parents=True)
    else:
        if os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0:
            pytest.skip("chmod 000 cannot deny directory reads on Windows or as root")
        ledger.mkdir()
        ledger.chmod(0)
    try:
        _unknown(repo)
        _unknown(repo, "restart")
    finally:
        if case == "unreadable":
            ledger.chmod(0o700)


def _race(repo, monkeypatch, module):
    ledger = _ledger(repo)
    ledger.mkdir(parents=True)
    _write(ledger / "route-1", FIRST)
    original = module.count

    def stale(*args):
        result = original(*args)
        monkeypatch.setattr(module, "count", original)
        _write(ledger / "route-2", SECOND)
        return result

    monkeypatch.setattr(module, "count", stale)
    result = _counter(repo, module=module)
    assert (ledger / "route-2").read_bytes() == SECOND.encode()
    assert result == (1, "route limit 2 reached (2 recorded)\n")


def test_race(repo, monkeypatch):
    _race(repo, monkeypatch, orch)


def test_repeated_collisions_are_bounded(repo, monkeypatch):
    attempts = []
    original = os.open

    def collide(path, flags, *args, **kwargs):
        if path == _ledger(repo) / "route-1":
            attempts.append(path)
            assert len(attempts) <= 3
            raise FileExistsError
        return original(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", collide)
    assert _counter(repo)[0] == 3
    assert len(attempts) == 3


def test_read_error_refuses_without_writing(repo, monkeypatch):
    ledger = _ledger(repo)
    ledger.mkdir(parents=True)
    _write(ledger / "route-1", FIRST)

    def unreadable(path):
        raise PermissionError(f"denied\n{path}")

    monkeypatch.setattr(orch, "_load", unreadable)
    _unknown(repo)
    assert list(ledger.iterdir()) == [ledger / "route-1"]


def test_nothing_wires_the_module():
    assert orch.REPORT_ONLY is True
    paths = set(ROOT.rglob("hooks.json"))
    for folder in ("hooks", "commands", "agents", "skills"):
        paths.update((ROOT / folder).rglob("*"))
    for path in paths:
        if path.is_file() and path != Path(orch.__file__) and path.suffix != ".pyc":
            assert b"crew_orchestrate" not in path.read_bytes(), path


def test_module_does_not_name_the_triage_module():
    forbidden = b"crew_" + b"triage"
    for path in (Path(orch.__file__), Path(__file__), ROOT / "README.md"):
        assert forbidden not in path.read_bytes()


def _mutant(old, new):
    source = Path(orch.__file__).read_bytes().decode("utf-8", "strict")
    assert source.count(old) == 1
    module = types.ModuleType("mutant")
    exec(compile(source.replace(old, new), orch.__file__, "exec"), vars(module))  # pylint: disable=exec-used
    module._common_dir = orch._common_dir
    return module


def test_mutant_counter_off_by_one(repo):
    mutant = _mutant("k >= limit", "k > limit")
    assert _counter(repo)[0] == _counter(repo)[0] == 0
    with pytest.raises(AssertionError):
        _limit(repo, module=mutant)
    assert (_ledger(repo) / "route-3").exists()


def test_mutant_corrupt_ledger_reads_as_zero(repo, monkeypatch):
    ledger = _ledger(repo)
    ledger.mkdir(parents=True)
    _write(ledger / "route-1", "{")
    original = orch.count

    def unsafe(*args):
        try:
            return original(*args)
        except (ValueError, OSError):
            return 0

    monkeypatch.setattr(orch, "count", unsafe)
    # O_EXCL still protects the corrupt first slot, so the false zero is
    # observable in count even when the writer exhausts its collision retries.
    with pytest.raises(AssertionError):
        _unknown(repo)
    assert _counter(repo, "count") == (0, "route: 0 of 2\n")
    (ledger / "route-1").rename(ledger / "route-2")
    with pytest.raises(AssertionError):
        _unknown(repo)
    assert (ledger / "route-1").exists()


def test_mutant_claim_without_o_excl(repo, monkeypatch):
    mutant = _mutant(" | os.O_EXCL", "")
    with pytest.raises(AssertionError):
        _race(repo, monkeypatch, mutant)
    assert (_ledger(repo) / "route-2").read_bytes() != SECOND.encode()


def test_mutant_round_ten_runs_a_model():
    mutant = _mutant("if round == 10:", "if round == 11:")
    with pytest.raises(AssertionError):
        _row(mutant, H, 10, None)
