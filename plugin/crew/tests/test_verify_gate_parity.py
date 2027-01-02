"""CLDDEV-337. Check the recorder with planted changes and two independent shell runs."""
from dataclasses import replace
from functools import partial
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import ci_receipt
import verify_gate_parity as p
from verify_gate_parity import (ABSENT, COULD_NOT_TELL, DIFFERENT, DIFFERS_AS_STATED, EQUAL, NOT_COMPARED,
                                READ, UNREADABLE)

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "plugin/crew/hooks/scripts"
PORT = {"verify_gate.py", "verify_gate_output.py", "verify_gate_base.py",
        "verify_gate_lock.py", "verify_gate_run.py", "verify_gate_receipt.py"}
SIGNALS = ("TERM", "INT", "HUP")
PRICING = ("pricing", "pricing-force")
BASE = ("pass", "fail", "skip77", "unmapped", "deferred", "credited", "backed-off", *PRICING, "held")
SYSTEM = os.name
BLOCK = (b"VERIFY GATE: BLOCKED (exit 2) - this Stop did not pass; "
         b"the reason is in the lines above. Work is not complete.\n")
VERDICT = (b"verify-gate: FAILED 0 cmd | PASSED 1 cmd | NOT VERIFIED 0 item(s) (reach 0, over-budget 0, dirty tree 0, "
           b"deferred 0, skipped 0, other 0) | credited 0 | budget 1s/60s | detail: .crew/.verify-gate.log\n")
PRICE = ("rules[0]: PRICED   {}s\nrules[1]: SKIP     already priced 5s "
         "(use --force to re-time)\nPRICE: wrote .crew/verify.json\n")
FORCED = "rules[0]: PRICED   {}s\nrules[1]: PRICED   {}s\nPRICE: wrote .crew/verify.json\n"
INCOMPLETE = (b"VERIFY GATE: the Python gate is not complete in this crew version and is not in use. "
              b"Verification did NOT run. Work is not complete.\n")
KEY = "a" * 64
RULE = KEY[:16]
SNAPSHOT = f"{RULE}-{KEY}-{KEY}"
LOCK = ".crew/.verify-gate.lock"
DEFER = b"deferred to /crew:verify: check (12s)\n"
EXCLUDE = b"verify-gate: rules[1] declared reach: network - not run on Stop, run /crew:verify --all\n"
CREDIT = b"verify-gate: COVERED by rules[0] (passed this run): check\n"
UNMAPPED = (b"UNMAPPED CHANGES - .crew/verify.json has no rule for:\na.py\nb.py\n"
            b"Add a rule (or mark it deliberately unchecked) before reporting this complete.\n")


def _json(data):
    return json.dumps(data).encode()


def _record(status):
    return _json({"rules": {RULE: {"status": status, "label": "a", "reason": "fixture", "sha": "a" * 40}}})


def _flight(cmd):
    return _json({"cmd": cmd, "keys": [RULE], "started": 1700000000, "deadline": None})


# Each pair is a change to one output channel of the stand-in.
PLANTS = {
    "F1": ("exit", [(0, 2), (2, 1)]),
    "F2": ("out", [(BLOCK, b""), (BLOCK, BLOCK.replace(b"this", b"that")), (BLOCK, BLOCK.replace(b"\n", b"\r\n"))]),
    "F3": ("err", [(b"a\nb\n", b"a\n"), (b"a\nb\n", b"b\na\n"), (VERDICT, VERDICT.replace(b"PASSED 1", b"PASSED 2")),
                   (DEFER, DEFER.replace(b"12s", b"13s"))]),
    "F4": ("state/trace", [(b"a\nb\n", b"b\na\n"), (b"a\n", b"a\na\n")]),
    "F5": ("err", [(VERDICT + DEFER, VERDICT)]),
    "F6": ("err", [(VERDICT + EXCLUDE, VERDICT)]),
    "F7": ("err", [(VERDICT + CREDIT, VERDICT + b"verify-gate: 1s  check\n")]),
    "F8": ("err", [(UNMAPPED, UNMAPPED.replace(b"a.py\n", b""))]),
    "F9": (".crew/.verify-verified-at", [(b"HEAD\n", b"b" * 40 + b"\n"), (b"HEAD\n", None)]),
    "F10": (".crew/.verify-gate.record.json", [(_record("skipped"), _record("chronic")),
                                              (_record("skipped"), b'{"rules":{}}')]),
    "F11": (".crew/.verify-gate.timings.json", [(_json({"rules": {RULE: 1}}), _json({"rules": other}))
                                                for other in ({}, {RULE: "1"})]),
    "F12": (".crew/.verify-gate.passes.json", [(_json({"snapshot": SNAPSHOT, "cmds": []}),
                                              _json({"snapshot": SNAPSHOT, "cmds": ["x"]}))]),
    "F13": (".crew/.verify-gate.fingerprint", [(b"a" * 40 + b"\n", b"b" * 40 + b"\n")]),
    "F14": (".crew/.verify-gate.base-at", [(b"HEAD\n", None)]),
    "F15": (".crew/.verify-gate.reach-notice", [(KEY.encode() + b"\n", None)]),
    "F16": (".crew/.verify-gate.log", [(b"detail\nmore\n", b"more\n")]),
    "F17": (".crew/.verify-gate.last-stop", [(b"s\t" + KEY.encode() + b"\n", other) for other in
                                            (b"t\t" + KEY.encode() + b"\n", b"s\t" + b"b" * 64 + b"\n",
                                             b"s\t" + KEY.encode() + b"\nx\n")]),
    "F18": (".crew/.verify-gate.inflight.json", [(_flight("x"), _flight("y")), (None, _flight("x"))]),
    "F19": ("lock", [("full", None), ("full", "token"), ("full", "no-claim"), ("full", "bad-claim")]),
    "F20": (LOCK + "/token", [(None, b"left\n")]),
    "F21": ("state/env", [(_json({"A": "1"}), _json(other)) for other in ({"A": "1", "B": "2"}, {}, {"A": "2"})]),
    "F22": ("state/cwd", [(b"@root/repo", b"@root/other")]),
    "F23": ("extra", [(None, "repo/file"), (None, "temp/file")] + ([("0600", "0644")] if SYSTEM == "posix" else [])),
}

STAND_IN = r'''
import os, shutil, subprocess, sys
from pathlib import Path
from poll_fixtures import poll_until
root = Path.cwd().parent
state = root / "state"
(state / "started").touch()
if data.get("wait"):
    poll_until((state / "release").exists, bool, 30)
if data.get("lock"):
    lock = state / "lock"
    lock.mkdir()
    (lock / "token").write_bytes(b"sh-42-1700000000-1\n")
    if data["lock"] != "no-claim":
        (lock / "claim").write_bytes(b"x" if data["lock"] == "bad-claim" else b"")
    if data["lock"] != "token":
        (lock / "owner").write_bytes(b"proc 42 500 sh-42-1700000000-1\n")
extra = data.get("extra")
if extra:
    if extra.startswith("0"):
        Path("mode").touch()
        Path("mode").chmod(int(extra, 8))
    else:
        (root / extra).touch()
for name, value in data.items():
    if "/" in name and value is not None:
        path = root / name if name.startswith("state/") else Path(name)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(value.replace(b"@root", root.as_posix().encode()))
if data.get("mtime"):
    os.utime("seed.txt", (1700000000,) * 2)
if "chmod" in data:
    Path("seed.txt").chmod(data["chmod"])
if "rootmode" in data:
    root.chmod(data["rootmode"])
if "link" in data:
    Path("link").symlink_to(data["link"])
if data.get("delete"):
    Path(data["delete"]).unlink()
if data.get("object"):
    obj = Path(data["object"])
    mode = obj.stat().st_mode
    obj.chmod(mode | 0o200)
    obj.write_bytes(b"changed")
    obj.chmod(mode)
exec(data.get("do", ""))
for args in data.get("git", []):
    subprocess.run([shutil.which("git"), *args], check=True, timeout=10, capture_output=True)
if "child" in data:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], **data["child"])
    (state / "pid").write_bytes(str(child.pid).encode())
sys.stdout.buffer.write(data.get("out", b""))
sys.stderr.buffer.write(data.get("err", b""))
sys.exit(data.get("exit", 0))
'''


def _fake(pair, side):
    data = dict(pair[side.index])
    for name, value in data.items():
        if value == b"HEAD\n":
            data[name] = side.head.encode() + b"\n"
    shutil.copyfile(Path(__file__).with_name("poll_fixtures.py"), side.state / "poll_fixtures.py")
    script = side.state / "gate.py"
    script.write_bytes(f"data = {data!r}\n{STAND_IN}".encode())
    if side.kind == "sh":
        wrapper = side.state / "gate.sh"
        wrapper.write_bytes(b'exec python3 -B -E -s -X utf8 ../state/gate.py "$@"\n')
        side.command = (p.resolve_bash(), str(wrapper))
    else:
        side.command = (sys.executable, "-B", "-E", "-s", "-X", "utf8", str(script))


def _writes(data):
    paths = {}
    for name, value in data.items():
        if "/" in name and not name.startswith("state/") and value is not None:
            path = os.path.normpath("repo/" + name).replace("\\", "/")
            exists = path in ("repo/seed.txt", "repo/.git/HEAD", "repo/.git/config", "repo/.git/info/exclude")
            paths[path] = "changed" if exists else "created"
            if name.startswith(LOCK + "/"):
                paths["repo/" + LOCK] = "created"
    if extra := data.get("extra"):
        paths["repo/mode" if extra.startswith("0") else extra] = "created"
    return paths


def _case(a=None, b=None, **changes):
    case = p.Case("fake", partial(_fake, (a or {}, b or {})), kinds=("py", "py"), exits=(0, 0),
                  writes=(_writes(a or {}), _writes(b or {})), witnesses=("started", "started"),
                  absent=frozenset(f"F{i}" for i in range(4, 23)))
    return replace(case, **changes)


def test_plants_cover_exactly_the_fields():
    assert tuple(p.FIELDS) == tuple(f"F{i}" for i in range(1, 24))
    assert set(PLANTS) == set(p.FIELDS) == {f"F{i}" for i in range(1, 24)}
    assert all(pairs for _, pairs in PLANTS.values())
    p.check_plants(set(PLANTS))
    for bad in (set(PLANTS) - {"F4"}, set(PLANTS) | {"F24"}):
        with pytest.raises(ValueError):
            p.check_plants(bad)


@pytest.mark.parametrize("field,key,a,b", [pytest.param(f, key, a, b, id=f"{f}-{key}-{i}")
                                           for f, (key, pairs) in PLANTS.items() for i, (a, b) in enumerate(pairs)])
def test_field_notices_its_own_plant(field, key, a, b):
    case = _case({key: a}, {key: b}, exits=(a, b) if key == "exit" else (0, 0))
    case = replace(case, absent=case.absent - {field})
    report = p.run_case(case)
    result = report.results[case.name, field]
    malformed = b == "bad-claim" or (field == "F11" and b'"1"' in b) or (field == "F17" and b.count(b"\n") > 1)
    assert not report.passed and result.kind == (COULD_NOT_TELL if malformed else DIFFERENT), report.text
    assert result.off == ()
    assert field in report.text


A, B, C = READ(b"a"), READ(b"b"), READ(b"c")
BAD = UNREADABLE("read error")
STATED = p.Entry("fake", "F2", DIFFERS_AS_STATED, A, B, "output", "D")
OMIT = p.Entry("Q4", "F2", NOT_COMPARED, None, None, p.SHELL_ONLY, "F")


@pytest.mark.parametrize("a,b,absent,kind", [(A, A, False, EQUAL), (A, B, False, DIFFERENT),
                                             (A, ABSENT, False, DIFFERENT),
                                             (ABSENT, A, False, DIFFERENT), (ABSENT, ABSENT, True, EQUAL),
                                             (ABSENT, ABSENT, False, COULD_NOT_TELL)],
                         ids=["equal", "different", "absent-right", "absent-left",
                              "declared-absence", "undeclared-absence"])
def test_read_and_absent(a, b, absent, kind):
    assert p.compare_field("F4", a, b, absent=absent).kind == kind


@pytest.mark.parametrize("other", [A, ABSENT, BAD], ids=["read", "absent", "unreadable"])
@pytest.mark.parametrize("entry", [None, STATED], ids=["plain", "stated"])
def test_unreadable_never_equal(other, entry):
    for pair in ((BAD, other), (other, BAD)):
        assert p.compare_field("F2", *pair, entry=entry).kind == COULD_NOT_TELL


@pytest.mark.parametrize("field,value", [("F10", b"{"), ("F11", b'{"rules":{},"new":1}'), ("F17", b"unknown\n")])
def test_unknown_shape_even_with_equal_bytes(field, value):
    assert p.compare_field(field, READ(value), READ(value)).kind == COULD_NOT_TELL


@pytest.mark.parametrize("snapshot", [KEY, SNAPSHOT[1:], SNAPSHOT + "a", SNAPSHOT.replace("-", ":"), None])
def test_invalid_pass_snapshot(snapshot):
    value = READ(_json({"snapshot": snapshot, "cmds": []}))
    assert p.compare_field("F12", value, value).kind == COULD_NOT_TELL


@pytest.mark.parametrize("a,b,off", [(A, B, ()), (C, B, ("sh",)), (A, C, ("py",)), (B, A, ("sh", "py"))],
                         ids=["as-stated", "shell-off", "python-off", "both-off"])
def test_stated_values_are_absolute(a, b, off):
    result = p.compare_field("F2", a, b, entry=STATED)
    assert result.kind == (DIFFERENT if off else DIFFERS_AS_STATED) and result.off == off


@pytest.mark.parametrize("value", [A, B, C, ABSENT], ids=["shell", "python", "third", "both-absent"])
def test_equal_now_invalidates_entry(value):
    with pytest.raises(ValueError, match="out of date"):
        p.compare_field("F2", value, value, entry=replace(STATED, py=ABSENT) if value == ABSENT else STATED)


def test_stated_absence_still_checks_shell():
    entry = replace(STATED, field="F4", py=ABSENT)
    assert p.compare_field("F4", A, ABSENT, entry=entry).kind == DIFFERS_AS_STATED
    wrong = p.compare_field("F4", C, ABSENT, entry=entry)
    assert wrong.kind == DIFFERENT and wrong.off == ("sh",)


def test_not_compared_requires_entry_and_true_claim():
    with pytest.raises(ValueError):
        p.compare_field("F2", A, None)
    for name in ("Q4", "E17"):
        entry = replace(OMIT, case=name)
        p.load_entries((entry,), (_case(name=name),))
        assert p.compare_field("F2", A, None, entry=entry).kind == NOT_COMPARED
    with pytest.raises(ValueError):
        p.load_entries((replace(OMIT, case="fake"),), (_case(),))


def test_signal_exemption_only_for_windows_signals():
    entry = replace(OMIT, case="TERM", reason=p.WINDOWS_SIGNAL)
    with pytest.raises(ValueError):
        p.load_entries((entry,), (_case(name="TERM"),))
    if SYSTEM == "posix":
        with pytest.raises(ValueError):
            p.load_entries((entry,), (_real("TERM"),))


@pytest.mark.parametrize("value", [A, ABSENT], ids=["read", "absent"])
def test_not_compared_invalid_when_python_has_value(value):
    with pytest.raises(ValueError, match="out of date"):
        p.compare_field("F2", A, value, entry=OMIT)


@pytest.mark.parametrize("change", [{"py": A}, {"case": "lost"}, {"field": "F24"}, {}, {"kind": EQUAL}, {"reason": ""},
                                    {"ends": ""}, {"sh": re.compile(b".*")}, {"py": BAD}, {"py": None},
                                    {"reason": "other", "kind": NOT_COMPARED, "sh": None, "py": None}],
                         ids=["equal", "unknown-case", "unknown-field", "duplicate", "kind", "reason", "end", "pattern",
                              "unreadable", "missing", "unknown-exemption"])
def test_invalid_table_refused_before_start(change, monkeypatch):
    monkeypatch.setattr(p, "start", lambda *args: pytest.fail("started"))
    entries = (replace(STATED, **change),) if change else (STATED, STATED)
    with pytest.raises(ValueError):
        p.load_entries(entries, (_case(),))
    with pytest.raises(ValueError):
        p.run_cases((_case(),), ("fake",), entries=entries)


@pytest.mark.parametrize("names,expected", [((), ("fake",)), (("fake",), ("fake", "other")),
                                             (("fake", "fake"), ("fake",))],
                         ids=["empty", "short", "duplicate"])
def test_run_requires_exact_inventory(names, expected):
    assert not p.run_cases(tuple(_case(name=name) for name in names), expected).passed


def test_report_counts_and_names_stated_and_unavailable_rows():
    case = _case({"out": b"a"}, {"out": b"b"})
    other = _case(name="elsewhere", systems=("nt" if SYSTEM == "posix" else "posix",))
    report = p.run_cases((case, other), ("fake",), entries=(STATED,))
    assert report.passed and p.ENTRIES == (), report.text
    left, right = report.runs["fake"]
    assert left.command != right.command and len(left.command[-1]) == len(right.command[-1])
    assert report.counts == {EQUAL: 22, DIFFERS_AS_STATED: 1, NOT_COMPARED: 0, "failed": 0}
    for word in ("elsewhere", "fake", "F2", "output", "D", "b'a'", "b'b'", *report.counts):
        assert word in report.text
    assert not re.search(r"(?im)^\s*parity\s*$", report.text)
    assert report.entries == (STATED,) and report.excluded == ("elsewhere",)
    for kind, count in report.counts.items():
        assert re.search(rf"\b{kind}\W+{count}\b", report.text)


@pytest.mark.parametrize("codes", [(2, 2), (0, 2), (2, 0)], ids=["both", "right", "left"])
def test_wrong_absolute_exit_even_when_comparison_agrees(codes):
    a, b = (READ(str(code).encode()) for code in codes)
    entries = () if codes[0] == codes[1] else (replace(STATED, field="F1", sh=a, py=b),)
    report = p.run_case(_case(*({"exit": code} for code in codes)), entries=entries)
    assert not report.passed and "exit" in report.text.lower()


def _unknown(report, reason, breaches=()):
    assert not report.passed and reason in report.text.lower(), report.text
    assert set(report.breaches) == set(breaches), report.text
    assert "own-state changes not declared 0" not in report.text or "could not tell (" not in report.text
    assert set(report.results) == {("fake", field) for field in p.FIELDS}
    assert all(r.kind == COULD_NOT_TELL for r in report.results.values())


@pytest.mark.parametrize("witnesses", [("started", "missing"), ("missing", "missing")], ids=["one", "both"])
def test_missing_witness_prevents_comparison(witnesses):
    _unknown(p.run_case(_case(witnesses=witnesses)), "witness")


@pytest.mark.parametrize("missing", ["file", "verdict"])
def test_goes_on_needs_rule_file_and_verdict(missing):
    data = {"state/witness": b"ok", "err": VERDICT}
    del data["state/witness" if missing == "file" else "err"]
    _unknown(p.run_case(_case(data, data, witnesses=("goes-on",) * 2, kinds=("sh",) * 2)), "witness")


@pytest.mark.parametrize("mode", ["goes-on", "pricing"])
def test_incomplete_python_must_not_run_rule(mode):
    data = {"exit": 2, "out": BLOCK, "err": INCOMPLETE, "state/witness": b"ran", "state/trace": b"rule0\n"}
    case = _case(data, data, exits=(2, 2), witnesses=("incomplete-" + mode,) * 2)
    _unknown(p.run_case(case), "witness")


def _map(name, seconds=None):
    def rule(index, **extra):
        code = {"fail": 1, "skip77": 77}.get(name, 0)
        return {"paths": ["seed.txt"], "reach": "local", "why": "fixture",
                "run": [f"python3 trace.py rule{index} {code}"], **extra}

    rules = [rule(0, seconds=1)]
    if name in PRICING:
        first, second = seconds if isinstance(seconds, tuple) else (seconds, 5)
        rules = [rule(0) if first is None else rule(0, seconds=first), rule(1, seconds=second)]
    if name == "credited":
        rules = [rule(0, id="suite", seconds=1), rule(1, coveredBy="suite", seconds=1)]
    if name == "deferred":
        rules = [rule(0, seconds=35), rule(1, seconds=40)]
    doc = {"version": 1, "rules": rules, "default": [], "unmapped": "fail" if name == "unmapped" else "ignore"}
    return (json.dumps(doc, indent=2) + "\n").replace("\n", os.linesep).encode()


@pytest.mark.parametrize("missing", ["trace", "map", "crlf"])
def test_pricing_needs_trace_and_map_change(missing):
    data = {"out": PRICE.format(1).encode(), "state/trace": b"rule0\n",
            ".crew/verify.json": _map("pricing", 1)}
    if missing == "crlf":
        data["out"] = data["out"].replace(b"\n", b"\r\n")
    else:
        del data["state/trace" if missing == "trace" else ".crew/verify.json"]

    def build(side):
        (side.repo / ".crew/verify.json").write_bytes(_map("pricing"))
        _fake((data, data), side)

    writes = {"repo/.crew/verify.json": "changed"} if missing != "map" else {}
    case = _case(builder=build, witnesses=("pricing",) * 2, kinds=("sh",) * 2, args=("--price",),
                 absent=frozenset(f"F{i}" for i in range(4 if missing == "trace" else 5, 23)), writes=(writes, writes))
    _unknown(p.run_case(case), "witness")


def test_launch_failure_marks_every_field_unknown(monkeypatch):
    def fail(*_args):
        raise OSError("launch failed")

    monkeypatch.setattr(p, "start", fail)
    _unknown(p.run_case(_case()), "launch")


def test_wrong_start_command():
    def build(side):
        shell = replace(side, kind="sh")
        _fake(({}, {}), shell)
        side.command = shell.command
    report = p.run_case(_case(builder=build))
    assert not report.passed and "command" in report.text.lower()


def test_timeout_marks_every_field_unknown():
    _unknown(p.run_case(_case({"wait": True}, timeout=2)), "timeout")


def test_surviving_process_marks_every_field_unknown(monkeypatch):
    monkeypatch.setattr(p, "survivors", lambda proc: (123,))
    _unknown(p.run_case(_case()), "process")


def test_missing_bash_fails(monkeypatch):
    monkeypatch.setattr(p, "resolve_bash", lambda: None)
    _unknown(p.run_case(_case(kinds=("sh", "sh"))), "bash")


def test_cleanup_failure_names_full_path(monkeypatch):
    clean, paths = p.cleanup, []

    def fail(path):
        paths.append(path)
        clean(path)
        raise OSError("cleanup failed")

    monkeypatch.setattr(p, "cleanup", fail)
    report = p.run_case(_case())
    assert not report.passed and paths and all(path.is_absolute() and str(path) in report.text for path in paths)


def test_validate_requires_original_sentinel(tmp_path, monkeypatch):
    # Exercise ownership directly, without starting a gate or needing a checkout.
    monkeypatch.setattr(p, "_outside", lambda root: None)
    repo, home, temp, state = (tmp_path / name for name in ("repo", "home", "temp", "state"))
    (repo / ".git").mkdir(parents=True)
    probe = dict(os.environ, TMP=str(tmp_path), TEMP=str(tmp_path))
    with p.msys_tmp_pinned(p.resolve_bash(), probe):
        env = {"HOME": str(home), "USERPROFILE": str(home), "TMP": str(temp), "TEMP": str(temp), "TMPDIR": str(temp)}
        side = p.Side(0, "py", (), tmp_path, tmp_path / "owned", repo, home, temp, state, "", env)
        side.owned = (tmp_path, b"original", (repo / ".git").stat())
        side.sentinel.write_bytes(b"original")
        p.validate(side)
        side.sentinel.write_bytes(b"changed")
        with pytest.raises(ValueError, match="sentinel"):
            p.validate(side)


@pytest.mark.parametrize("bad", ["checkout", "linked", "parent", "no-sentinel", "nested-temp", "unequal"])
def test_unsafe_or_unequal_repos_never_start(bad, monkeypatch):
    started = []

    def build(side):
        _fake(({}, {}), side)
        if bad == "no-sentinel":
            side.sentinel.unlink(missing_ok=True)
        elif bad == "nested-temp":
            (side.root / ".git").mkdir()
        elif bad == "unequal":
            (side.repo / "different").write_bytes(bytes([side.index]))
        elif bad == "parent":
            side.repo = ROOT.parent
        elif bad == "linked" and (ROOT / ".git").is_file():
            side.repo = ROOT
        elif bad == "linked":
            (side.repo / "linked").mkdir()
            (side.repo / "linked/.git").write_bytes(b"gitdir: ../.git/worktrees/linked\n")
            side.repo /= "linked"
        else:
            side.repo = side.state / "checkout"
            (side.repo / ".git").mkdir(parents=True)

    monkeypatch.setattr(p, "start", lambda *args: started.append(args))
    report = p.run_case(_case(builder=build))
    assert not started
    _unknown(report, "unequal" if bad == "unequal" else "refused")


def test_bash_arguments_round_trip():
    args = ("a b", "it's", 'a"b', "a\\b", "a\nb", "", 'all \'"\\\n')
    assert p.bash_round_trip(args) == args


TRACE = r'''
import json, os, shutil, sys
from pathlib import Path
from poll_fixtures import poll_until
repo = Path.cwd()
state = repo.parent / "state"
with (state / "trace").open("ab") as trace:
    trace.write(sys.argv[1].encode() + b"\n")
(state / "env").write_bytes(json.dumps(dict(os.environ), sort_keys=True).encode())
(state / "cwd").write_bytes(os.fsencode(repo))
lock = repo / ".crew/.verify-gate.lock"
if lock.exists():
    shutil.copytree(lock, state / "lock")
(state / "witness").touch()
if (state / "hold").exists():
    (state / "ready").touch()
    if not poll_until((state / "release").exists, bool, 60):
        sys.exit(3)
sys.exit(int(sys.argv[2]))
'''


def _copy_gate(side, omit="", foreign=False):
    scripts = side.state / "private/hooks/scripts"
    shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__", "_test"))
    account = side.state / "account"
    account.mkdir()
    side.env.pop("CREW_TEST_TRUST_ALL", None)
    side.command = (p.resolve_bash(), str(scripts / "verify-gate.sh"))
    trust = scripts / "verify_trust.py"
    if omit == "unreplaced":
        return trust
    if foreign:
        account = side.home
    source = trust.read_bytes()
    for key in ("home", "profile", "anchor"):
        if key == omit:
            continue
        lookup = f"{key} = _account_home()".encode()
        assert source.count(lookup) == 1
        source = source.replace(lookup, f"{key} = {str(account)!r}".encode())
    trust.write_bytes(source)
    return trust


def _trusted_gate(side):
    trust = _copy_gate(side)
    account = side.state / "account"
    side.env["CLAUDE_CONFIG_DIR"] = str(side.home / "machine")
    subprocess.run([sys.executable, "-E", "-s", str(trust), "approve", "--root", str(side.repo), "--yes"],
                   cwd=side.repo, env=side.env, check=True, capture_output=True, timeout=30)
    seal, = (account / ".claude/crew/trust-seals").glob("store-*.json")
    side.seal = seal
    return trust.parent / "verify-gate.sh"


def _shell(name, side):
    repo = side.repo
    (repo / ".crew/verify.json").write_bytes(_map(name))
    (repo / ".gitignore").write_bytes(b".crew/.verify*\n__pycache__/\n")
    (repo / "trace.py").write_bytes(TRACE.encode())
    shutil.copyfile(Path(__file__).with_name("poll_fixtures.py"), repo / "poll_fixtures.py")
    side.baseline()
    (repo / "seed.txt").write_bytes(b"changed\n")
    if name == "unmapped":
        (repo / "extra.py").touch()
    if name == "backed-off":
        (repo / LOCK).mkdir()
        token = repo / LOCK / "token"
        token.write_bytes(b"holder\n")
        os.utime(token, (1700000000,) * 2)
    if name in ("held", *SIGNALS):
        (side.state / "hold").touch()
    gate = _trusted_gate(side) if name in PRICING else SCRIPTS / "verify-gate.sh"
    side.command = (p.resolve_bash(), str(gate))


_COMMON = ".verify-gate.record.json .verify-gate.timings.json .verify-gate.passes.json"
_SUCCESS = _COMMON + " .verify-verified-at .verify-gate.fingerprint .verify-gate.log"
_OUTPUTS = {"pass": _SUCCESS, "held": _SUCCESS, "credited": _COMMON + " .verify-verified-at", "backed-off": "",
            **dict.fromkeys(("fail", "skip77", "unmapped", "deferred"), _COMMON + " .verify-gate.log"),
            **dict.fromkeys(SIGNALS, ".verify-gate.log .verify-gate.inflight.json")}


def _real(name):
    code = {"fail": 2, "unmapped": 2, "TERM": 143, "INT": 130, "HUP": 129}.get(name, 0)
    args = {"pricing": ("--price",), "pricing-force": ("--price", "--force"), "credited": ("--all",)}.get(name, ())
    witness = {"pass": "goes-on", "fail": "VERIFY FAILED:", "skip77": "SKIP (rc 77", "unmapped": "UNMAPPED CHANGES",
               "deferred": "NOT advanced - 1 rule command(s)", "credited": "COVERED by rules[0]",
               "backed-off": "backed off, lock held by holder (1s old",
               "pricing": "pricing", "pricing-force": "pricing", "held": "goes-on"}.get(name, f"gate received {name}")
    absent = {"F14", "F15", "F17", "F20"}
    absent.update({"F10", "F11", "F12"} if name in SIGNALS else {"F18"})
    if name not in ("pass", "held", "credited"):
        absent.update(("F9", "F13"))
    if name == "credited":
        absent.update(("F13", "F16"))  # --all bypasses fingerprinting and the quiet log.
    if name in (*PRICING, "backed-off"):
        absent.update({"F5", "F6", "F7", "F8", "F10", "F11", "F12", "F16", "F19"})
    if name == "backed-off":
        absent.update({"F4", "F21", "F22"})
        absent.remove("F20")
    if SYSTEM == "nt" and name in SIGNALS:
        absent.clear()
    writes = ({"repo/.crew/verify.json": "changed"} if name in PRICING else
              {"repo/.crew/" + file: "created" for file in _OUTPUTS[name].split()})
    return p.Case(name, partial(_shell, name), kinds=("sh", "sh"), args=args, exits=(code, code),
                  env={"CREW_VERIFY_VERBOSE": "0"}, writes=(writes, writes),
                  witnesses=(witness, witness), absent=frozenset(absent), barrier=name in ("held", *SIGNALS),
                  signal=name if name in SIGNALS else None)


@pytest.mark.parametrize("_round", range(3 if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch" else 1))
def test_real_shell_against_itself(monkeypatch, _round):
    clean, before, after = p.cleanup, {}, {}

    def pricing(name, side):
        _shell(name, side)
        for path in (Path(side.env["CREW_VERIFY_TRUST_FILE"]), side.seal):
            before[path] = path.read_bytes()

    def collect(base):
        try:
            for path in before:
                if base in path.parents:
                    after[path] = path.read_bytes()
        finally:
            clean(base)

    monkeypatch.setattr(p, "cleanup", collect)
    cases = tuple(replace(c, builder=partial(pricing, c.name)) if c.name in PRICING else c
                  for c in map(_real, BASE + SIGNALS))
    expected = BASE if SYSTEM == "nt" else BASE + SIGNALS
    entries = tuple(p.Entry(name, field, NOT_COMPARED, None, None, p.WINDOWS_SIGNAL, "D")
                    for name in SIGNALS for field in p.FIELDS) if SYSTEM == "nt" else ()
    report = p.run_cases(cases, p.SHELL_CASES[SYSTEM], entries=entries)
    assert len(before) == 8 and before == after, report.text
    assert report.breaches == (), report.text
    assert p.SHELL_CASES[SYSTEM] == expected
    assert set(report.runs) == set(expected) and all(len(pair) == 2 for pair in report.runs.values()), report.text
    assert report.passed and len(report.results) == len(cases) * 23, report.text
    for case in cases:
        omitted = case.signal and SYSTEM == "nt"
        for field in p.FIELDS:
            result = report.results[case.name, field]
            assert result.kind == (NOT_COMPARED if omitted else EQUAL), report.text
        if omitted:
            assert case.name in report.text and NOT_COMPARED in report.text
            continue
        for run in report.runs[case.name]:
            inventory = run.fields["F23"].data.decode("utf-8")
            assert "repo/.git/index" in inventory and "repo/seed.txt" in inventory, case.name
            absent = {key for key, value in run.fields.items() if value == ABSENT}
            assert absent == case.absent, (case.name, run.command)
            assert run.code == case.exits[0]
            if case.signal:
                assert f"gate received {case.signal}".encode() in run.stderr
            if case.name != "backed-off":
                assert run.trace == (b"rule0\nrule1\n" if case.name == "pricing-force" else b"rule0\n")
                assert run.fields["F20"] == ABSENT
            if case.barrier:
                assert run.ready and isinstance(run.fields["F19"], READ)
            if case.name in PRICING:
                template = FORCED if case.name == "pricing-force" else PRICE
                pattern = re.escape(template).replace(r"\{\}", "([1-9][0-9]*)")
                match = re.fullmatch(pattern, run.stdout.decode())
                assert match
                prices = tuple(map(int, match.groups()))
                assert run.map_bytes == _map(case.name, prices if len(prices) == 2 else prices[0])
                assert all(1 <= price <= math.ceil(run.elapsed) for price in prices)
            elif case.name in ("deferred", "credited", "unmapped"):
                field = {"deferred": "F5", "credited": "F7", "unmapped": "F8"}[case.name]
                assert (b"extra.py" if field == "F8" else b"rule1") in run.fields[field].data


@pytest.mark.parametrize("field,a,b", [
    ("F3", DEFER, DEFER.replace(b"12s", b"13s")), ("F3", VERDICT, VERDICT.replace(b"PASSED 1", b"PASSED 2")),
    ("F9", b"a" * 40, b"c" * 40), ("F14", b"a" * 40, b"c" * 40), ("F2", b"@own/file", b"@other/file"),
    ("F2", b"@own/file", b"@own-more/file"), ("F3", b"rule 3s", b"rule 4s")],
    ids=["price", "count", "commit", "base", "foreign-root", "prefix", "rule-output"])
def test_only_known_places_are_normalised(field, a, b, tmp_path):
    left, right = tmp_path / "left", tmp_path / "rght"
    x = p.normalise(field, READ(a.replace(b"@own", os.fsencode(left))), root=left, head="a" * 40)
    raw = b.replace(b"@own", os.fsencode(right)).replace(b"@other", os.fsencode(left))
    y = p.normalise(field, READ(raw), root=right, head="b" * 40)
    assert x.data != y.data


def test_elapsed_and_head_replacements_are_position_specific(tmp_path):
    for name, value in (("F3", VERDICT), ("F16", VERDICT), ("F9", b"a" * 40), ("F14", b"a" * 40)):
        other = value.replace(b"1s/", b"3s/") if name in ("F3", "F16") else b"b" * 40
        a = p.normalise(name, READ(value), root=tmp_path, head="a" * 40, limit=3)
        b = p.normalise(name, READ(other), root=tmp_path, head="b" * 40, limit=3)
        assert a == b and a.replaced == 1


def test_replacements_count_even_when_bytes_match(tmp_path):
    value = p.normalise("F2", READ(os.fsencode(tmp_path)), root=tmp_path)
    assert value.replaced == 1
    assert p.compare_field("F2", value, READ(value.data)).kind == DIFFERENT


@pytest.mark.parametrize("printed,saved,elapsed,ok", [
    (1, 1, .1, True), (2, 2, 1.01, True), (2, 2, 1, False), (3, 3, 1.01, False),
    (0, 0, 1, False), (1, 2, 2, False), (1.5, 1.5, 2, False), (1, "1", 2, False)],
                         ids=["minimum", "ceil", "exact", "above", "zero", "disagree", "fraction", "string"])
def test_price_seconds_bounded_by_own_elapsed_time(printed, saved, elapsed, ok):
    out = PRICE.format(printed).encode()
    doc = _map("pricing", saved)
    text, data = p.normalise_price(out, doc, elapsed)
    if ok:
        assert text == READ(PRICE.format("<N>").encode(), 1)
        assert data == READ(doc.replace(f'"seconds": {saved}'.encode(), b'"seconds": <N>', 1), 1)
    else:
        assert (text, data) == (READ(out), READ(doc))


@pytest.mark.parametrize("printed,saved,force,ok", [
    (3, 3, True, True), (3, 2, True, False), (0, 0, True, False), (4, 4, True, False),
    (None, 5, True, False), (3, 3, False, False)],
                         ids=["good", "second-differs", "zero", "above", "still-skip", "not-forced"])
def test_forced_prices(printed, saved, force, ok):
    out = (PRICE.format(2) if printed is None else FORCED.format(2, printed)).encode()
    doc = _map("pricing-force", (2, saved))
    result = p.normalise_price(out, doc, 2.5, force=force)
    if ok:
        masked = _map("pricing-force", ("<N>", "<N>")).replace(b'"<N>"', b"<N>")
        assert result == (READ(FORCED.format("<N>", "<N>").encode(), 2), READ(masked, 2))
    else:
        assert result == (READ(out), READ(doc))


def test_every_shell_gate_rule_selects_python_gate():
    rules = json.loads((ROOT / ".crew/verify.json").read_bytes())["rules"]
    named = [r for r in rules if any(path.endswith("verify-gate.sh") for path in r.get("paths", ()))]
    assert {"verify-gate-suite", "tooling-pr-harness", "python-launch", "gate-runner", "verify-gate-completion",
            "verify-gate-subset-cover", "worktree-config-shell", "sabotage-anchors"} <= {r.get("id") for r in named}
    assert not [r.get("id", r) for r in named if "plugin/crew/hooks/scripts/verify_gate*.py" not in r["paths"]]


def test_gate_port_rule_runs_this_suite():
    rules = json.loads((ROOT / ".crew/verify.json").read_bytes())["rules"]
    port = [r for r in rules if r.get("id") == "verify-gate-port"]
    assert len(port) == 1 and port[0].get("coveredBy") == "crew-suite"
    for suite in ("test_verify_gate_parity.py", "test_verify_gate_port_output.py"):
        assert any(f"plugin/crew/tests/{suite}" in cmd.split() for cmd in port[0]["run"])
        assert f"plugin/crew/tests/{suite}" in port[0]["paths"]


def test_every_gate_module_is_in_optional_receipt():
    names = PORT | {path.name for path in SCRIPTS.glob("verify_gate*.py") if path.is_file()}
    assert {f"plugin/crew/hooks/scripts/{name}" for name in names} <= set(ci_receipt.GATE_IMPL_OPTIONAL)


def test_case_requires_kinds():
    with pytest.raises(TypeError):
        p.Case("fake", _fake, (0, 0), ("started",) * 2, frozenset(), writes=({}, {}))  # pylint: disable=E1120


def test_report_kinds():
    other = _case(name="elsewhere", systems=(), kinds=("sh", "py"))
    lines = p.run_cases((_case(), other), ("fake",)).text.splitlines()
    assert "case fake: py against py (same kind on both sides)" in lines
    assert "case elsewhere: sh against py" in lines


def test_report_touches():
    case = _case(systems=(), touches=(frozenset(), frozenset({"repo/z", "repo/a"})))
    lines = p.run_cases((case,), ()).text.splitlines()
    start = lines.index("case fake: py against py (same kind on both sides)") + 1
    expected = ["case fake side 1 may touch repo/a", "case fake side 1 may touch repo/z"]
    assert [line for line in lines if "may touch" in line] == expected
    assert lines[start:start + 2] == expected


_UNDONE_NOTICE = (
    "A change that was undone before the gate ended is seen only by times and file ids: not directly in .crew, temp, "
    "the runner's state folder or the private gate copy's script folder, not directly in the folder of a declared "
    "create or delete, not at a path the case names in touches, and on Windows not when the write time was put back "
    "or only a mode changed."
)


@pytest.mark.parametrize("fail", [False, True])
def test_report_exclusions(fail):
    report = p.run_case(_case(b={"out": b"x"} if fail else {}))
    assert report.passed != fail, report.text
    assert p.EXCLUSIONS and set(p.EXCLUSIONS) <= set(report.text.splitlines())
    assert "Processes that end within 2 seconds after the gate exits are not reported." in p.EXCLUSIONS
    assert ("F23 excludes the contents of the .crew files in F9 to F18 and the lock folder "
            "because their own fields compare them.") in p.EXCLUSIONS
    assert {
        "Across sides the runner's state folder compares only names and types, excluding known fixture names. "
        "Each trust store, approval record and private gate copy is compared with its own pre-run state.",
        "Across sides file times, inode, device and link count are excluded because checkouts are independent.",
        _UNDONE_NOTICE,
        "Anything outside the side's root is unseen, including the real account home, the host's temp folder "
        "(/tmp included), the shared script folder and the registry.",
        "Each side's own comparison excludes the recorder's own files.",
        "Both comparisons exclude __pycache__ in the private gate copy's script folder.",
        "The Windows archive attribute is excluded.",
        "F21 excludes the values of _, PWD, OLDPWD and SHLVL. F22 compares the folder.",
        "Every spelling of a side's own root counts as one across sides.",
        "On Windows a process started between the gate's start and its job assignment may escape observation.",
    } <= set(report.text.splitlines())
    for item in ("index stat", "state", "times", "inode", "device", "link count", "owner", "ACL",
                 "extended attributes", "data streams", "outside", "process group"):
        assert item in "\n".join(p.EXCLUSIONS)


@pytest.mark.parametrize("a,b,off", [(A, A, ("sh", "py")), (A, ABSENT, ("sh",)), (ABSENT, A, ("py",))],
                         ids=["both", "left", "right"])
def test_declared_absence(a, b, off):
    assert p.compare_field("F4", a, b, absent=True) == p.Result(DIFFERENT, off)


def test_absent_entry_refused():
    with pytest.raises(ValueError):
        p.load_entries((replace(STATED, field="F4"),), (_case(),))


@pytest.mark.parametrize("field,data", [("F3", VERDICT), ("F16", b"verify-gate: 1s  check\n"),
                                        ("F11", _json({"rules": {RULE: 1}}))], ids=["budget", "rule", "timings"])
def test_elapsed_limit(field, data, tmp_path):
    value = READ(data)
    assert p.normalise(field, value, root=tmp_path, limit=1).replaced == 1
    for limit in (0, None):
        assert p.normalise(field, value, root=tmp_path, limit=limit) == value


def test_elapsed_outlier():
    report = p.run_case(_case({"err": b"verify-gate: 1s  check\n"}, {"err": b"verify-gate: 9999s  check\n"}))
    assert not report.passed and report.results["fake", "F3"].kind == DIFFERENT, report.text


if SYSTEM == "nt":
    def test_msys_root():
        root = Path(tempfile.gettempdir()).resolve() / "gate-test" / "1"
        assert p.normalise("F2", READ(b"/tmp/gate-test/1/repo"), root=root) == READ(b"<ROOT>/repo", 1)


def _object(data):
    oid = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
    return f".git/objects/{oid[:2]}/{oid[2:]}"


_CHANGES = {
    "empty": {"git": [["read-tree", "--empty"]]},
    "cached": {"git": [["rm", "--cached", "seed.txt"]]},
    "add": {"git": [["add", "seed.txt"]]},
    "assume": {"git": [["update-index", "--assume-unchanged", "seed.txt"]]},
    "skip": {"git": [["update-index", "--skip-worktree", "seed.txt"]]},
    "rewrite": {"./seed.txt": b"reed\n"}, "truncate": {"./seed.txt": b""},
    "unborn": {".git/HEAD": b"ref: refs/heads/new\n"},
    "detach": {".git/HEAD": b"HEAD\n"},
    "ref": {".git/refs/heads/new": b"HEAD\n"}, "stash": {".git/refs/stash": b"HEAD\n"},
    "reflog": {"delete": ".git/logs/HEAD"}, "object": {"object": _object(b"seed\n")},
    "extra-state": {"state/extra": b"x"}, "missing-index": {"delete": ".git/index"},
}
_CONTENTS = ("./untracked", "./ignored", ".git/config", ".git/hooks/test", ".git/info/exclude",
             ".crew/.verify-gate.new", "../home/file", "../file", "../temp/file")
if SYSTEM == "posix":
    _CHANGES.update(chmod={"chmod": 0o700}, rootmode={"rootmode": 0o750}, link={"link": "two"})


_INDEX = "repo/.git/index"
_EDIT = "repo/" + _object(b"edited")
_DAMAGE = {
    **dict.fromkeys(("empty", "cached", "assume", "skip"), {_INDEX: "changed"}),
    "add": {_INDEX: "changed", "repo/seed.txt": "changed", _EDIT: "created", _EDIT.rpartition("/")[0]: "created"},
    **dict.fromkeys(("rewrite", "truncate", "chmod"), {"repo/seed.txt": "changed"}),
    **dict.fromkeys(("unborn", "detach"), {"repo/.git/HEAD": "changed"}),
    "ref": {"repo/.git/refs/heads/new": "created"}, "stash": {"repo/.git/refs/stash": "created"},
    "reflog": {"repo/.git/logs/HEAD": "deleted"}, "object": {"repo/" + _object(b"seed\n"): "changed"},
    "missing-index": {_INDEX: "deleted"}, "extra-state": {"state/extra": "created"},
    "rootmode": {".": "changed"}, "link": {"repo/link": "created"},
    "./untracked": {"repo/untracked": "created"}, "./ignored": {"repo/ignored": "created"},
    ".git/config": {"repo/.git/config": "changed"}, ".git/hooks/test": {"repo/.git/hooks/test": "created"},
    ".git/info/exclude": {"repo/.git/info/exclude": "changed"},
    ".crew/.verify-gate.new": {"repo/.crew/.verify-gate.new": "created"},
    "../home/file": {"home/file": "created"}, "../file": {"file": "created"}, "../temp/file": {"temp/file": "created"},
}


def _damage(change, both):
    left, right = {}, _CHANGES.get(change, {})
    if change in _CONTENTS:
        left, right = {change: b"one"}, {change: b"two"}
    if change == "add":
        left = {"./seed.txt": b"edited"}
        right = left | right
    if change == "rootmode":
        left = {"rootmode": 0o755}
    if change == "link":
        left = {"link": "one"}

    def build(side):
        if change == "rootmode":
            side.root.chmod(0o700)
        if change == "./ignored":
            (side.repo / ".gitignore").write_bytes(b"ignored\n")
        _fake((right if both else left, right), side)

    damage = _DAMAGE[change]
    touches = frozenset({"repo/.git"}) if _INDEX in damage and damage[_INDEX] == "changed" else frozenset()
    if both:
        return _case(builder=build), damage | dict.fromkeys(touches, "touched")
    first = damage if change in (*_CONTENTS, "link", "rootmode") else _writes(left)
    writes = (first, {} if change == "extra-state" else damage)
    return _case(builder=build, writes=writes, touches=(frozenset(), touches)), damage


def _exact(report, damage, sides=(0, 1)):
    expected = {p.Breach("fake", i, path, kind) for i in sides for path, kind in damage.items()}
    assert set(report.breaches) == expected and len(report.breaches) == len(expected), report.text


@pytest.mark.parametrize("change", [*_CHANGES, *_CONTENTS])
def test_other_paths(change):
    case, damage = _damage(change, False)
    report = p.run_case(case)
    if change == "extra-state":
        _exact(report, damage, (1,))
    else:
        assert report.breaches == (), report.text
    assert not report.passed and report.results["fake", "F23"] == p.Result(DIFFERENT), report.text
    assert report.counts[EQUAL] == 22, report.text


@pytest.mark.parametrize("change", [*_CHANGES, *_CONTENTS])
def test_same_damage(change):
    case, damage = _damage(change, True)
    report = p.run_case(case)
    _exact(report, damage)
    assert not report.passed
    lines = ["FAILED", f"own-state changes not declared {len(report.breaches)}"]
    lines.extend(f"{b.case} side {b.side} {b.path} {b.kind}" for b in report.breaches)
    assert report.text.splitlines()[:len(lines)] == lines
    assert report.counts[EQUAL] == 23 and all(r.kind == EQUAL for r in report.results.values())


_STORE = "state/trust/store.json"
_SEALS = "state/account/.claude/crew/trust-seals"
_RECORD = _SEALS + "/store-a.json"
_CONFIG = "state/account/.claude/crew/config.json"
_COPY = "state/private/hooks/scripts/gate-copy.py"


def _trust_files(side, missing=None):
    side.seal = side.root / _RECORD
    for name in (_STORE, _RECORD, _CONFIG, _COPY):
        path = side.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name != missing:
            path.write_bytes(b"initial")


@pytest.mark.parametrize("kind", ["cache", "other"])
def test_private_cache(kind):
    path = "state/private/hooks/scripts/" + ("__pycache__/a.pyc" if kind == "cache" else "new.py")
    data = {"do": f"x = root / {path!r}\nx.parent.mkdir(exist_ok=True)\nx.write_bytes(b'new')"}

    def build(side):
        _trust_files(side)
        _fake(({}, data), side)

    report = p.run_case(_case(builder=build))
    _exact(report, {} if kind == "cache" else {path: "created"}, (1,))
    assert report.results["fake", "F23"].kind == (EQUAL if kind == "cache" else DIFFERENT), report.text
    assert report.passed == (kind == "cache"), report.text


@pytest.mark.parametrize("mode", ["field", "witness", "last-witness", "timeout"])
def test_breaches_survive_unknown(mode):
    data = {"do": f"(root / {_STORE!r}).write_bytes(b'new')"}
    if mode == "field":
        data[".crew/.verify-gate.record.json"] = b"{"

    def build(side):
        _trust_files(side)
        _fake((data, data), side)

    if mode == "timeout":
        report = p.run_case(_case({"wait": True}, {"wait": True}, timeout=2))
        _unknown(report, "timeout")
        assert not any(line.startswith("own-state changes not declared") for line in report.text.splitlines())
    else:
        witnesses = ("missing" if mode == "witness" else "started", "missing" if mode == "last-witness" else "started")
        report = p.run_case(_case(data, data, builder=build, witnesses=witnesses))
        sides = (0,) if mode == "witness" else (0, 1)
        _exact(report, {_STORE: "changed"}, sides)
        assert report.text.splitlines()[1] == f"own-state changes not declared {len(sides)}"
        if mode == "field":
            assert report.results["fake", "F10"].kind == COULD_NOT_TELL
        else:
            assert "witness" in report.text
    assert not report.passed
    if mode in ("witness", "timeout"):
        assert "own-state changes: could not tell (fake)" in report.text.splitlines()
    else:
        assert "could not tell (" not in report.text


def _trust_actions():
    for key, path in (("store", _STORE), ("record", _RECORD)):
        yield key + "-overwrite", path, "x.write_bytes(b'new')", "changed", False
        yield key + "-delete", path, "x.unlink()", "deleted", path == _STORE
        yield key + "-folder", path, "x.unlink(); x.mkdir()", "changed", True
        yield key + "-create", path, "x.touch()", "created", path == _STORE
        yield key + "-lock", path + ".lock", "x.touch()", "created", True
        if SYSTEM == "posix":
            yield key + "-chmod", path, "x.chmod(0o700)", "changed", False
            yield key + "-link", path, "x.unlink(); x.symlink_to('other')", "changed", True
    yield "second", _SEALS + "/store-b.json", "x.touch()", "created", True
    yield "auto", _SEALS + "/auto.json", "x.touch()", "created", True
    yield "seals", _SEALS, "shutil.rmtree(x)", "deleted", True
    yield "private", _COPY, "x.write_bytes(b'new')", "changed", False
    yield "config", _CONFIG, "x.write_bytes(b'new')", "changed", False


@pytest.mark.parametrize("sides", [(0,), (1,), (0, 1)], ids=["first", "second", "both"])
@pytest.mark.parametrize("path,action,kind,visible", [pytest.param(*row, id=name) for name, *row in _trust_actions()])
def test_trust(path, action, kind, visible, sides):
    def build(side):
        _trust_files(side, path if kind == "created" else None)
        data = {"do": f"x = root / {path!r}\n{action}"} if side.index in sides else {}
        _fake((data, data), side)

    report = p.run_case(_case(builder=build))
    damage = {path: kind}
    if path == _SEALS:
        damage[_RECORD] = "deleted"
    if kind == "changed" and "unlink" in action:
        damage[path.rpartition("/")[0]] = "touched"
    _exact(report, damage, sides)
    assert report.results["fake", "F23"].kind == (DIFFERENT if visible and len(sides) == 1 else EQUAL)
    assert not report.passed


@pytest.mark.parametrize("done,word,kind", [(2, "changed", None), (2, None, "changed"), (1, "changed", "not changed"),
                                            (0, "changed", "not changed"), (2, "created", "changed")],
                         ids=["declared", "undeclared", "one", "neither", "wrong"])
def test_writes(done, word, kind):
    data = _CHANGES["rewrite"]
    report = p.run_case(_case(*(data if i < done else {} for i in range(2)),
                              writes=({"repo/seed.txt": word} if word else {},) * 2))
    _exact(report, {"repo/seed.txt": kind} if kind else {}, (1,) if done == 1 else (0, 1))
    assert report.passed == (kind is None)


@pytest.mark.parametrize("field", ["writes", "touches"])
@pytest.mark.parametrize("path", [_STORE, "state", "State/x", "../x", "/x", "C:/x", "a\\b", "./x", "", "x//y", None],
                         ids=["store", "state", "case", "parent", "absolute", "drive", "slash", "dot", "empty",
                              "double", "arity"])
def test_invalid_writes(path, field, monkeypatch):
    monkeypatch.setattr(p, "start", lambda *args: pytest.fail("started"))
    value = {"writes": {path: "created"}, "touches": frozenset({path})}[field]
    with pytest.raises(ValueError, match="invalid writes"):
        p.run_case(_case(**{field: (value,) * (2 if path is not None else 1)}))


def test_required_writes(monkeypatch):
    monkeypatch.setattr(p, "start", lambda *args: pytest.fail("started"))
    with pytest.raises(TypeError):
        p.Case("fake", _fake, (0, 0), ("started",) * 2, frozenset(), ("py",) * 2)  # pylint: disable=E1120
    with pytest.raises(ValueError, match="invalid writes"):
        p.run_case(_case(writes=({}, {"repo/x": "unknown"})))


@pytest.mark.parametrize("variant", ["real", "unreplaced", "home", "profile", "anchor", "foreign", "replaced"])
def test_isolation(variant, monkeypatch):
    def build(side):
        side.env.pop("CREW_TEST_TRUST_ALL", None)
        if variant == "real":
            side.command = (p.resolve_bash(), str(SCRIPTS / "verify-gate.sh"))
        else:
            _copy_gate(side, variant, variant == "foreign")
        if not side.index:
            side.env["CREW_TEST_TRUST_ALL"] = "1"

    def marker(*_):
        raise OSError("reached start")

    monkeypatch.setattr(p, "start", marker if variant == "replaced" else lambda *_: pytest.fail("started"))
    _unknown(p.run_case(_case(builder=build, kinds=("sh",) * 2)),
             "reached start" if variant == "replaced" else "refused real account home")


_RESTORE = "old = x.read_bytes(); x.write_bytes(b''); x.write_bytes(old)"
_TRANSIENT = "x.touch(); x.unlink()"
_SEED = "repo/seed.txt"
_POSIX_SEED = _SEED if SYSTEM == "posix" else None
_UNDONE = {
    "rewrite": (_SEED, _RESTORE, _SEED), "temporary": ("repo/x", _TRANSIENT, "repo"),
    "rename": (_SEED, "x.rename('away').rename(x)", "repo"),
    "index": (_INDEX, _RESTORE, _INDEX), "store": (_STORE, _RESTORE, _STORE),
    "new-store": (_STORE, _TRANSIENT, "state/trust"),
    "mtime": (_SEED, "t=x.stat().st_mtime_ns; " + _RESTORE + "; os.utime(x, ns=(t,t))", _POSIX_SEED),
    "mode": (_SEED, "m=x.stat().st_mode; x.chmod(m ^ 0o200); x.chmod(m)", _POSIX_SEED),
    "ahead": (_SEED, "", None), "ahead-write": (_SEED, _RESTORE, _SEED),
    **{d: (d + "/x", _TRANSIENT, None) for d in ("repo/.crew", "temp", "state")},
    "config": ("repo/.git/config", "", "repo/.git/config"),
}


@pytest.mark.parametrize("name", _UNDONE)
def test_undone(name):
    path, action, seen = _UNDONE[name]

    def build(side):
        if name == "store":
            _trust_files(side)
        if name.startswith("ahead"):
            os.utime(side.root / path, (time.time() + 3600,) * 2)
        data = {"do": f"x=root/{path!r}\n{action}"}
        if name == "config":
            data["git"] = [["config", "core.test", "yes"], ["config", "--unset", "core.test"]]
        _fake((data, data), side)

    report = p.run_case(_case(builder=build))
    paths = [seen] if seen else []
    if name == "rename" and SYSTEM == "posix":
        paths.append(_SEED)
    if name == "config":
        paths.append("repo/.git")
    _exact(report, dict.fromkeys(paths, "touched"))
    assert report.passed == (not paths)


def test_undone_beside_a_declared_create():
    data = {"extra": "repo/x", "do": f"x=root/'repo/y'\n{_TRANSIENT}"}
    report = p.run_case(_case(data, data))
    assert report.passed, report.text
    assert _UNDONE_NOTICE in report.text.splitlines()


def test_stuck_clock(monkeypatch):
    original = Path.lstat
    monkeypatch.setattr(Path, "lstat", lambda x: original(x.parent / "date") if x.name == "clock" else original(x))
    monkeypatch.setattr(p, "_CLOCK_SECONDS", .01)
    monkeypatch.setattr(p, "start", lambda *_: pytest.fail("started"))
    _unknown(p.run_case(_case()), "file clock did not move")


@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("name,kind", [("x", "created"), ("seed.txt", "changed")])
def test_other_side(side, name, kind):
    path = f"../{1-side}/repo/{name}"
    data = {"do": f"(root / {path!r}).write_bytes(b'new')"}
    report = p.run_case(_case(*(data if i == side else {} for i in range(2))))
    _exact(report, {path: kind}, (side,))
    assert not report.passed


def test_absolute_link():
    action = ("Path('link').symlink_to(root / 'temp')" if SYSTEM == "posix" else
              "import _winapi; _winapi.CreateJunction(str(root / 'temp'), str(Path.cwd() / 'link'))")
    report = p.run_case(_case(*({"do": action},) * 2, writes=({"repo/link": "created"},) * 2))
    assert report.passed and report.results["fake", "F23"].kind == EQUAL, report.text


@pytest.mark.parametrize("mode", ["allowed", "undeclared", "assume"])
@pytest.mark.parametrize("tree", ["repo", "linked", "sub"])
def test_index_refresh(tree, mode):
    folder = "repo/.git" + {"repo": "", "linked": "/worktrees/linked", "sub": "/modules/sub"}[tree]
    index = folder + "/index"

    def build(side):
        if tree == "linked":
            p._git(side, "worktree", "add", "../linked")
        if tree == "sub":
            (side.repo / ".git/modules").mkdir()
            p._git(side, "init", "--separate-git-dir", str(side.root / folder), "../sub")
            (side.root / "sub/seed.txt").write_bytes(b"seed\n")
            p._git(side, "-C", "../sub", "add", "seed.txt")
            p._git(side, "-C", "../sub", "commit", "-m", "fixture")
        os.utime(side.root / tree / "seed.txt", (1700000000,) * 2)
        args = ["--assume-unchanged", "seed.txt"] if mode == "assume" else ["--refresh"]
        _fake(({}, {"git": [["-C", "../" + tree, "update-index", *args]]}), side)

    touches = frozenset((folder, index)) if mode != "undeclared" else frozenset()
    report = p.run_case(_case(builder=build, touches=(frozenset(), touches)))
    if mode == "allowed":
        assert report.passed and report.counts[EQUAL] == 23, report.text
    else:
        _exact(report, {index: "changed"} if mode == "assume" else dict.fromkeys((folder, index), "touched"), (1,))
        assert not report.passed


_READ_STDIN = '''
import threading
def read():
    try:
        while chunk := os.read(0, 100):
            os.write(1, chunk)
        os.write(1, b"EOF")
    except OSError:
        os.write(1, b"closed")
if os.name == "posix" and os.isatty(0):
    os.write(1, b"tty")
reader = threading.Thread(target=read, daemon=True)
reader.start()
reader.join(.2)
'''


@pytest.mark.parametrize("kind", ["held", "large", "trickle", "closed", "shell"] +
                         (["terminal"] if SYSTEM == "posix" else []))
def test_stdin(kind, monkeypatch):
    form = {"large": "held", "shell": "closed"}.get(kind, kind)
    payload = b"x" * 200000 if kind == "large" else b"abc\n"
    ends = []
    create = p._pipe

    def track(terminal):
        pair = create(terminal)
        ends.extend(pair)
        return pair

    monkeypatch.setattr(p, "_pipe", track)
    data = {} if kind == "large" else {"do": _READ_STDIN}
    report = p.run_case(_case(data, data, stdin=p.Stdin(form, payload, every=2),
                              kinds=("sh" if kind == "shell" else "py",) * 2))
    assert report.passed, report.text
    for run in report.runs["fake"]:
        if form == "closed":
            assert run.stdout == b"closed" and run.stdin is None
        else:
            assert run.stdin.open
            if kind == "trickle":
                assert 0 < run.stdin.sent < len(payload) and run.stdout == payload[:run.stdin.sent]
            elif kind != "large":
                assert run.stdout == (b"tty" if kind == "terminal" else b"") + payload
                assert run.stdin.sent == len(payload)
    if form != "closed":
        assert len(ends) >= 4
        for fd in ends:
            with pytest.raises(OSError):
                os.fstat(fd)


@pytest.mark.parametrize("kind", ["unknown"] + (["terminal"] if SYSTEM == "nt" else []))
def test_bad_stdin(kind):
    _unknown(p.run_case(_case(stdin=p.Stdin(kind))), "stdin")


def test_arguments():
    data = {"do": "os.write(1, ('\\n'.join(sys.argv[1:])).encode())"}
    report = p.run_case(_case(data, data, kinds=("py", "sh"), args=("@repo/x", "@msys/y")))
    assert report.passed, report.text
    for run in report.runs["fake"]:
        repo = Path(run.command[-3]).parent.parent / "repo"
        msys = "/" + repo.drive[0].lower() + repo.as_posix()[2:] if SYSTEM == "nt" else str(repo)
        assert run.command[-2:] == (str(repo) + "/x", msys + "/y")
        # MSYS turns the /c/... form into C:/... when bash starts a native program.
        seen = repo.as_posix() if SYSTEM == "nt" and run.command[-3].endswith(".sh") else msys
        assert run.stdout == f"{repo}/x\n{seen}/y".encode()


@pytest.mark.parametrize("name", ["good", "rule-1-not-run", "still-skip", "not-forced"])
def test_forced_pricing_witness(name):
    def build(side):
        (side.repo / ".crew/verify.json").write_bytes(_map("pricing"))
        skip = name == "still-skip"
        data = {"out": (PRICE.format(1) if skip else FORCED.format(1, 1)).encode(),
                ".crew/verify.json": _map("pricing", 1 if skip else (1, 1)),
                "state/trace": b"rule0\n" if name == "rule-1-not-run" else b"rule0\nrule1\n"}
        _fake((data, data), side)

    args = ("--price",) if name == "not-forced" else ("--price", "--force")
    case = _case(builder=build, witnesses=("pricing",) * 2, args=args,
                 writes=({"repo/.crew/verify.json": "changed"},) * 2)
    report = p.run_case(replace(case, absent=case.absent - {"F4"}))
    if name == "good":
        assert report.passed, report.text
        assert all(report.results[case.name, field].kind == EQUAL for field in ("F2", "F23"))
    else:
        _unknown(report, "witness")


def test_absolute_map():
    def build(side):
        (side.repo / ".crew/verify.json").write_bytes(_map("pricing"))
        name = side.repo.as_posix() + "/.crew/verify.json"
        data = {"out": PRICE.format(1).replace(".crew/verify.json", name).encode(),
                ".crew/verify.json": _map("pricing", 1), "state/trace": b"rule0\n"}
        _fake((data, data), side)

    case = _case(builder=build, witnesses=("pricing",) * 2, args=("--price", "@msys/.crew/verify.json"),
                 writes=({"repo/.crew/verify.json": "changed"},) * 2)
    report = p.run_case(replace(case, absent=case.absent - {"F4"}))
    assert report.passed, report.text
    _unknown(p.run_case(replace(case, args=("--price", "@repo/../map"))), "external map")


@pytest.mark.parametrize("mode", ["before", "after", "missing", "plain", "fails", "self", "output", "kinds"])
def test_silent(mode):
    name = "fake" if mode == "self" else "control"
    silent = _case({"out": b"x"} if mode == "output" else {}, witnesses=("silent:" + name,) * 2)
    data = {"state/witness": b"ok", "err": VERDICT}
    control = _case(data, {} if mode == "fails" else data, name="control",
                    witnesses=("PASSED" if mode == "plain" else "goes-on",) * 2,
                    kinds=("sh" if mode == "kinds" else "py",) * 2, absent=silent.absent - {"F5", "F6", "F7", "F8"})
    cases = (silent,) if mode in ("missing", "self") else (silent, control)
    if mode == "before":
        cases = cases[::-1]
    report = p.run_cases(cases, tuple(c.name for c in cases))
    if mode in ("before", "after"):
        assert report.passed, report.text
    else:
        reason = "missing witness" if mode == "output" else "missing control " + name
        assert not report.passed and reason in report.text
        assert all(report.results["fake", f].kind == COULD_NOT_TELL for f in p.FIELDS)


def _index_bytes(data):
    return data + hashlib.sha1(data).digest()


@pytest.mark.parametrize("fault", ["extension", "version", "short", "checksum", "trailing"])
def test_invalid_index(fault):
    data = b"DIRC" + (4 if fault == "version" else 2).to_bytes(4, "big") + bytes(4)
    data += {"extension": b"XXXX" + bytes(4), "trailing": b"x"}.get(fault, b"")
    raw = _index_bytes(data[:-1] if fault == "short" else data)
    with pytest.raises(ValueError):
        p._index(raw[:-1] + bytes([raw[-1] ^ 1]) if fault == "checksum" else raw)


@pytest.mark.parametrize("flags", [0x8001, 0x1001, 0x2001], ids=["assume", "stage1", "stage2"])
def test_index_flags(flags):
    header = b"DIRC" + (2).to_bytes(4, "big") + (1).to_bytes(4, "big") + bytes(60)
    assert p._index(_index_bytes(header + b"\x00\x01a\0")) != p._index(
        _index_bytes(header + flags.to_bytes(2, "big") + b"a\0"))


def test_extended_index_flags():
    header = b"DIRC" + (3).to_bytes(4, "big") + (1).to_bytes(4, "big") + bytes(60) + b"\x40\x01"
    path = b"a" + bytes(7)
    assert p._index(_index_bytes(header + b"\x40\0" + path)) != p._index(_index_bytes(header + b"\x20\0" + path))


def test_index_entries():
    header = b"DIRC" + (2).to_bytes(4, "big") + (1).to_bytes(4, "big")
    entry = bytes(60) + b"\x00\x01"
    assert p._index(_index_bytes(header + entry + b"a\0")) != p._index(_index_bytes(header + entry + b"b\0"))


@pytest.mark.parametrize("path,reason", [(".git/index", "index"), ("../owned", "sentinel")])
def test_invalid_observation(path, reason):
    breaches = (("fake", 1, "owned", "changed"),) if path == "../owned" else ()
    _unknown(p.run_case(_case(b={path: b"broken"})), reason, breaches)


_CHILDREN = {"plain": {}} if SYSTEM == "nt" or sys.platform == "linux" else {}
if sys.platform == "linux":
    _CHILDREN.update(session={"start_new_session": True}, group={"process_group": 0},
                     isolated={"start_new_session": True, "env": {}, "cwd": "/"})


if _CHILDREN:
    @pytest.mark.parametrize("kind", _CHILDREN)
    def test_real_survivor(kind, monkeypatch):
        clean, children = p.cleanup, []

        def collect(base):
            try:
                children.append(int((base / "0/state/pid").read_bytes()))
            finally:
                clean(base)

        monkeypatch.setattr(p, "cleanup", collect)
        report = p.run_case(_case({"child": _CHILDREN[kind]}))
        _unknown(report, "process")
        assert len(children) == 1
        pid = children[0]
        if SYSTEM == "nt":
            kernel = p.ctypes.windll.kernel32
            handle = kernel.OpenProcess(0x100000, False, pid)
            if handle:
                try:
                    assert kernel.WaitForSingleObject(handle, 5000) == 0
                finally:
                    kernel.CloseHandle(handle)
            else:
                assert kernel.GetLastError() == 87
        else:
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
