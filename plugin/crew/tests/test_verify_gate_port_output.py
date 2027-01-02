"""CLDDEV-337. Compare the output port with the live Stop functions."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import tempfile

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import verify_gate_output as out  # pylint: disable=import-error
import crew_fixtures
from test_verify_gate_fewer_processes import _function, _PAYLOADS, _random_payloads

ROOT = Path(__file__).resolve().parents[1]
LOG, STATE = Path(".crew/.verify-gate.log"), Path(".crew/.verify-gate.last-stop")
BLOCK = (b"VERIFY GATE: BLOCKED (exit 2) - this Stop did not pass; "
         b"the reason is in the lines above. Work is not complete.\n")
HINT = (b"verify-gate: Stop does not run reach-excluded, over-budget, dirty-tree or deferred rules; "
        b"/crew:verify --all runs every rule.\n")
PLAIN = b"head\nVERIFY FAILED: check\n"
FULL = b"private\n" + PLAIN
STEPS = (("detail", "private"), ("plain", PLAIN))
SID = b'{"session_id":"one"}'
EXTRA = {"matched_rules": [], "fallback_excluded": 0, "nv_digest": "ab", "budget": 60}
BASE = {"statuses": ["fail"], "covered": 0, "tree": 0, "tree_moved": False, "unmapped_failed": False,
        "deferred": 0, "deadline_deferred": 0, "skipped": 0, "elapsed": 3, "extras": json.dumps(EXTRA)}
VARS = "STATUS_AT COVERED_N TREE_N TREE_MOVED CREW_GATE_UNMAPPED_FAILED DEFERRED_COUNT DEADLINE_DEFER_N SKIP_N"
NAMES = dict(zip(BASE, (VARS + " TOTAL_ELAPSED EXTRAS").split()))
HELPERS = "owed_filter session_fast session_slow quiet_install counts verdict_line emit quiet_flush exit_line"
FUNCTIONS = ["gate_detail", "gate_notice_is_info", *["_crew_gate_" + name for name in HELPERS.split()]]
PAYLOADS = {name: data for name, data, _ in _PAYLOADS}
PAYLOADS.update({"I5b": b'{"a":"session_id","b":{"session_id":"nested"}}',
                 "two": b'{"session_id":"a","b":{"session_id":"nested"}}', "tab": b'{"session_id":"a\tb"}'})
RANDOM = {str(i): data for i, data in enumerate(_random_payloads(300))}


def _quote(value):
    if isinstance(value, bytes):
        value = value.decode("utf-8", "surrogateescape")
    return shlex.quote(str(value))


def _batch(root, programs):
    bash = crew_fixtures.resolve_bash()
    assert bash
    script = ["".join(_function(name) for name in FUNCTIONS)]
    for folder, body in programs.items():
        script.append(f"(\ncd {_quote(folder.name)} || exit 1\n{body}\n) || exit 1\n")
    # TMP and TEMP as they are: without them the first Git Bash on a host gives every other one a wrong /tmp (T-0110).
    env = {k: v for k, v in os.environ.items() if k.upper() in
           ("PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "TMP", "TEMP")}
    env.update(LC_ALL="C.UTF-8", HOME=str(root))
    (root / "cases.sh").write_bytes("\n".join(script).encode("utf-8", "surrogateescape"))
    subprocess.run([bash, "cases.sh"], cwd=root, env=env, check=True, timeout=600, stdin=subprocess.DEVNULL)


def _compare(diffs, name, got, expected):
    if got != expected:
        diffs[name] = got, expected


def _answers(root, programs):
    for folder in programs:
        folder.mkdir()
    _batch(root, programs)
    return {p.name: (p / "answer").read_bytes() for p in programs}


def sessions(root):
    payloads = {**PAYLOADS, **RANDOM}
    for name, data in list(payloads.items()):
        changed = re.sub(rb'"session_id"(?!\s*:)', b'"session_ix"', data)
        if changed != data:
            payloads[name + "-changed"] = changed
    body = (' CREW_GATE_SESSION=""\n_crew_gate_session_fast || { [ "$?" = 1 ] && _crew_gate_session_slow; } || exit 1\n'
            'printf %s "$CREW_GATE_SESSION" > answer')
    return _answers(root, {root / k: "INPUT=" + _quote(v) + body for k, v in payloads.items()})


def test_sessions(tmp_path):
    shell, diffs = sessions(tmp_path), {}
    strict = {"I5b", "wide space before the colon", "wide space after the colon", "invalid byte after",
              "invalid byte before", "latin-1", "split sequence", "stray continuation", "truncated sequence",
              "overlong", "surrogate"}
    # Git Bash sed cuts the emoji mid-character on Windows.
    _compare(diffs, "four bytes shell", b's1\x80"}' if os.name == "nt" else b"s1", shell["four bytes"])
    _compare(diffs, "I5b-changed", b"", shell["I5b-changed"])
    expected = dict.fromkeys(strict, b"")
    expected["four bytes"] = b"s1"
    for name, data in {**PAYLOADS, **RANDOM}.items():
        got = out.session_id(data)
        if name in RANDOM and got == b"" and shell[name]:
            if shell.get(name + "-changed") == b"":
                continue
            try:
                data.translate(None, b"\n\r").decode("utf-8", "strict")
            except UnicodeDecodeError:
                continue
        _compare(diffs, name, got, expected.get(name, shell[name]))
    assert not diffs, diffs


def test_nested_session():
    assert out.session_id(PAYLOADS["nested"]) == b""


def test_two_sessions():
    assert out.session_id(PAYLOADS["two"]) == b""


def test_nesting_at_the_taken_key():
    assert out.session_id(PAYLOADS["I5b"]) == b""


PREFIX = "verify-gate: "
RULE = PREFIX + "rules[3] "
COST = "has no `seconds` in verify.json - cost UNSTATED, ran anyway"
KNOWN = [RULE + "priced from a cached measurement x", RULE + "priced at 5s", RULE + COST,
         RULE + "it RAN past the budget; the cost is charged but cannot defer it", "deferred to /crew:verify: x",
         RULE + "is permanently over budget x", PREFIX + "stop budget 1", RULE + "declared reach: x",
         RULE + "requires a clean working tree x",
         PREFIX + "2 command(s) passed on this exact tree in an earlier run and are credited x"]
NOTICES = [s for n in KNOWN for s in (n, n.replace("verify", "check", 1), n.swapcase(), " " + n)]
NOTICES += [PREFIX + "unknown", PREFIX + COST, PREFIX.rstrip() + COST, RULE + COST + " extra"]
OWED = b"verify-gate: NOT VERIFIED ON THIS TREE - one"
KINDS = "normal reach_declared reach_wrapper reach_syntax reach_undeclared chronic clean_tree_required other"
COUNTS = {s: {"statuses": [s]} for s in "pass fail unknown skip77 covered deadline".split()}
COUNTS.update(unmapped={"unmapped_failed": True}, moved={"tree_moved": True, "tree": 3, "covered": 2},
              all={"tree": 2, "covered": 1, "deferred": 3, "deadline_deferred": 4, "skipped": 5,
                   "extras": json.dumps(dict(EXTRA, matched_rules=[{"kind": k} for k in KINDS.split()],
                                             fallback_excluded=6))},
              null={"extras": json.dumps(dict(EXTRA, budget=None))}, missing={"extras": json.dumps(
                  {k: v for k, v in EXTRA.items() if k != "budget"})}, absent={"extras": ""}, empty={"statuses": []})


def _assign(case):
    values = dict(BASE, **case.get("counts", {}))
    lines = ["STATUS_AT=(" + " ".join(map(_quote, values.pop("statuses"))) + ")"]
    lines.extend(f"{NAMES[k]}={_quote(int(v) if isinstance(v, bool) else v)}" for k, v in values.items())
    return "\n".join(lines)


def answers(root):
    programs = {root / str(i): f'gate_notice_is_info {_quote(s)}\nprintf %s "$?" > answer'
                for i, s in enumerate(NOTICES)}
    for name, values in COUNTS.items():
        programs[root / name] = _assign({"counts": values}) + (
            '\n_crew_gate_verdict_line 2 path\nprintf %s "$G_VERDICT" > answer')
    return _answers(root, programs)


def test_unknown_notice(project):
    assert out.is_info(b"verify-gate: unknown") is False
    _setup(project, {})
    assert b"verify-gate: unknown\n" in _run({"steps": (("notice", "verify-gate: unknown"),)})[2]


def _output(case, write):
    ci, every, verbose, flag = case.get("options", (False, False, False, ""))
    quiet = out.is_quiet(ci, every, verbose, {"CREW_VERIFY_VERBOSE": flag})
    gate = out.Output(write, quiet, out.session_id(case.get("input", SID)))
    for method, data in case.get("steps", STEPS):
        getattr(gate, method)(data)
    gate.ready, gate.may_log = case.get("ready", True), case.get("log", True)
    gate.backed_off = case.get("back", False)
    for key, value in dict(BASE, **case.get("counts", {})).items():
        setattr(gate.counters, key, value)
    return gate


def _line(**counts):
    return _output({"counts": counts, "steps": ()}, lambda *_: None).verdict_line(2, "path")


def test_notices_and_counts(tmp_path):
    shell, diffs = answers(tmp_path), {}
    for i, line in enumerate(NOTICES):
        _compare(diffs, line, b"0" if out.is_info(line.encode()) else b"1", shell[str(i)])
    for name, counts in COUNTS.items():
        _compare(diffs, name, _line(**counts), shell[name])
    assert not diffs, diffs


def test_unknown_is_failed():
    assert b"FAILED 1 cmd | PASSED 0 cmd" in _line(statuses=("unknown",))


def test_skipped_is_not_passed():
    assert b"FAILED 0 (exit 2, see below) cmd | PASSED 0 cmd" in _line(statuses=["skip77"])


BAD = ["!", "[]", *[json.dumps({k: v for k, v in EXTRA.items() if k != key}) for key in list(EXTRA)[:3]]]
BAD += [json.dumps(dict(EXTRA, **{key: v})) for key, values in
        (("matched_rules", ({}, [1], [{}], [{"kind": False}])), ("fallback_excluded", ("1", True, -1)),
         ("nv_digest", (1, "AB", "g")), ("budget", ("1", False, -1))) for v in values]


@pytest.mark.parametrize("extras", BAD)
def test_v8(extras):
    assert _line(extras=extras) == _line(extras=extras.encode()) == _line(extras="")


def _state(plain=PLAIN):
    return b"one\t" + hashlib.sha256(plain + b"\n--nv 0 0 0 0 0 0 1 ab\n").hexdigest().encode() + b"\n"


def _setup(folder, case):
    crew = folder / ".crew"
    kind = case.get("setup")
    if kind == "missing":
        return
    crew.mkdir()
    log, state = folder / LOG, folder / STATE
    if kind == "old" or case.get("back"):
        log.write_bytes(b"old log")
        state.write_bytes(b"old state")
    if kind in ("logdir", "statedir"):
        (log if kind == "logdir" else state).mkdir()
    if kind in ("link", "links"):
        for path in ([state, log] if kind == "links" else [state]):
            target = crew / (path.name + ".target")
            target.write_bytes(_state())
            path.symlink_to(target.name)
    seeds = {"empty": b"", "two": _state() * 2, "short": _state()[:-1], "damaged": b"bad\n",
             "readonly": _state(), "repeat": _state()}
    if kind in seeds:
        state.write_bytes(seeds[kind])
    if kind == "readonly":
        state.chmod(0o400)


def _snapshot(folder):
    crew = folder / ".crew"
    if not crew.exists():
        return None
    return {p.relative_to(crew).as_posix(): (None if os.name == "nt" else stat.S_IMODE(p.lstat().st_mode),
            ("link", os.readlink(p)) if p.is_symlink() else ("dir",) if p.is_dir() else ("file", p.read_bytes()))
            for p in crew.rglob("*")}


def _shell(folder, case):
    ci, every, verbose, flag = case.get("options", (0, 0, 0, ""))
    lines = [f"CI_MODE={int(ci)} CI_ALL_SEEN={int(every)} VERBOSE_ARG={int(verbose)}",
             f"CREW_VERIFY_VERBOSE={_quote(flag)}",
             f"INPUT={_quote(case.get('input', SID))} CREW_GATE_SESSION='' CREW_GATE_QUIET=0",
             "_crew_gate_quiet_install"]
    for i, (method, data) in enumerate(case.get("steps", STEPS)):
        if method == "detail":
            lines.append(f"gate_detail {_quote(data)}")
        elif method == "notice":
            lines.append(f"n={_quote(data)}; if gate_notice_is_info \"$n\"; then gate_detail \"$n\"; "
                         'else printf "%s\\n" "$n" >&2; fi')
        else:
            (folder / str(i)).write_bytes(data)
            lines.append(f"cat {i} >&2" if method == "plain" else
                         f"if [ $CREW_GATE_QUIET = 1 ]; then _crew_gate_owed_filter < {i}; else cat {i} >&2; fi")
    lines.extend([f"CREW_GATE_READY={int(case.get('ready', True))} CREW_GATE_MAY_LOG={int(case.get('log', True))}",
                  f"CREW_GATE_BACKED_OFF={int(case.get('back', False))}", _assign(case),
                  f"_crew_gate_exit_line {case.get('code', 2)}"])
    run = "(\n" + "\n".join(lines) + "\n)"
    return (run + " > first 2> errors || exit 1\n" if case.get("twice") else "") + run + " > stdout 2> stderr"


EARLY = {"ready": False, "setup": "old"}
SILENT = dict(EARLY, steps=())
BACK = dict(EARLY, back=True, log=False)
PASS = {"code": 0, "counts": {"statuses": ["pass"]}}
CASES = {
    "E1": dict(SILENT, code=0), "E2": SILENT, "E3": dict(BACK, steps=(), code=0),
    "E4": dict(EARLY, code=0), "E4-no-log": dict(EARLY, code=0, log=False),
    "E5": EARLY, "E5-no-log": dict(EARLY, log=False), "E6": BACK, "E6-zero": dict(BACK, code=0),
    "E7": PASS, "E7-nv": {"code": 0, "counts": {"statuses": ["pass"], "skipped": 1}},
    "E7c": dict(PASS, steps=()), "E7c-two": {"steps": ()}, "E8": {"input": b"{}"}, "E9": {},
    "E10": {"twice": True}, "E11-session": {"setup": "repeat", "input": b'{"session_id":"two"}'},
    "E11-failure": {"setup": "repeat", "steps": (("plain", b"VERIFY FAILED: new\n"),)},
    "E11-counts": {"setup": "repeat", "counts": {"skipped": 2}},
    "E11-digest": {"setup": "repeat", "counts": {"extras": json.dumps(dict(EXTRA, nv_digest="ff"))}},
    "E13": {"setup": "logdir"}, "E13-missing": {"setup": "missing"},
    "E15": {"twice": True, "steps": (("plain", b"first\nsecond\n"),)},
    "E15-none": {"twice": True, "counts": {"statuses": []}}, "E22": {"setup": "links"},
    "Q15": {"steps": (("plain", b"a\0b\n"), ("detail", b"more"))},
    "no-log": {"setup": "repeat", "log": False}, "rule": {"steps": (("plain", KNOWN[0].encode() + b"\n"),)},
    "classes": {"steps": (("detail", "a\nb"), ("detail", ""), ("notice", KNOWN[0]), ("notice", "unknown"))},
}
for _kind in ("empty", "two", "short", "link", "readonly", "damaged"):
    CASES["E12-" + _kind] = {"setup": _kind}
for _code in (1, 129, 130, 143):
    CASES[f"E23-{_code}"] = {"code": _code}
    CASES[f"E23-back-{_code}"] = dict(BACK, code=_code)
for _i, _data in enumerate((b"", OWED + b"\n", OWED + b"\nother\n" + OWED, b"other", b"a\0b\n" + OWED)):
    CASES[f"owed-{_i}"] = {"steps": (("owed", _data),)}
OPTIONS = [(i == 1, i == 2, i == 3, flag) for i in range(4) for flag in ("1", "0", "true", "")]
for _i, _opts in enumerate(OPTIONS):
    CASES[f"options-{_i}"] = {"options": _opts, "steps": STEPS + (("notice", KNOWN[1]), ("owed", OWED))}


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _run(case):
    pieces = {1: [], 2: []}
    gate = _output(case, lambda fd, data: pieces[fd].append(data))
    result = gate.flush(case.get("code", 2))
    return result, b"".join(pieces[1]), b"".join(pieces[2]), _snapshot(Path.cwd())


def reference(root, diffs):
    programs = {}
    for name, case in dict(CASES, T15={}).items():
        folder = root / name
        folder.mkdir()
        _setup(folder, case)
        if name == "T15":
            with pytest.MonkeyPatch.context() as patch:
                patch.chdir(folder)
                _compare(diffs, "T15 seed", _run(case)[0], out.Flushed(2, None))
        programs[folder] = _shell(folder, case)
    _batch(root, programs)
    warning = rb"(?m)^cases\.sh: line \d+: warning: command substitution: ignored null byte in input\n"
    return {p.name: ((p / "stdout").read_bytes(), re.sub(warning, b"", (p / "stderr").read_bytes()), _snapshot(p))
            for p in programs}


def test_flush(tmp_path, monkeypatch):
    diffs = {}
    shell = reference(tmp_path, diffs)
    for name, case in dict(CASES, T15={}).items():
        folder = tmp_path / ("py-" + name)
        folder.mkdir()
        monkeypatch.chdir(folder)
        _setup(folder, case)
        if name == "T15":
            STATE.write_bytes(shell["E9"][2][STATE.name][1][1])
            STATE.chmod(0o600)
        if case.get("twice"):
            first = _run(case)
            assert b"unchanged" not in first[2], name
            if name == "E10":
                _compare(diffs, "E10 first", first[1:], shell["E9"])
        got = _run(case)
        _compare(diffs, name, got, (out.Flushed(case.get("code", 2), None), *shell[name]))
        if case.get("twice"):
            assert b"unchanged since last Stop" in got[2], name
        if case.get("back"):
            assert LOG.read_bytes() == b"old log" and STATE.read_bytes() == b"old state", name
    _compare(diffs, "T15 repeat", shell["T15"], shell["E10"])
    _compare(diffs, "T15 unchanged", b"unchanged since last Stop" in shell["T15"][1], True)
    assert not diffs, diffs


@pytest.mark.parametrize("ci,every,verbose,flag", OPTIONS)
def test_quiet(ci, every, verbose, flag):
    expected = not (ci or every or verbose or flag == "1")
    assert out.is_quiet(ci, every, verbose, {"CREW_VERIFY_VERBOSE": flag}) is expected


def test_verbose():
    seen = []
    gate = out.Output(lambda fd, data: seen.append((fd, data)), False)
    for method, data, want in (("plain", "x\udcff", b"x\xff"), ("detail", "a\nb", b"a\nb\n"),
                               ("notice", KNOWN[0], KNOWN[0].encode() + b"\n"), ("owed", OWED, OWED)):
        getattr(gate, method)(data)
        assert seen == [(2, want)]
        seen.clear()


def test_rule_output_is_never_a_notice(project):
    _setup(project, {})
    assert KNOWN[0].encode() + b"\n" in _run(CASES["rule"])[2]


def test_unchanged_needs_the_log(project):
    _setup(project, CASES["no-log"])
    assert FULL in _run(CASES["no-log"])[2]


def test_unchanged_needs_the_session(project):
    _setup(project, {"setup": "repeat"})
    for payload in (b"{}", CASES["E11-session"]["input"], PAYLOADS["tab"], PAYLOADS["tab"]):
        assert PLAIN in _run({"input": payload})[2]


def test_backed_off_keeps_the_log(project):
    _setup(project, BACK)
    before = _snapshot(project)
    _run(dict(BACK, log=True, code=0))
    assert _snapshot(project) == before


def test_no_blocked_line_for_143(project):
    assert _run({"code": 143})[:2] == (out.Flushed(143, None), b"")


@pytest.mark.parametrize("word", ["odd", "", None])
@pytest.mark.parametrize("code", [0, 143])
def test_unknown_word_is_failed(project, word, code):
    _setup(project, {})
    result, stdout, stderr, _ = _run({"code": code, "counts": {"statuses": ["pass", word]}})
    assert result.code == max(code, 2) and isinstance(result.reason, out.BLOCKED)
    reason = result.reason.reason
    assert repr(word) in reason and re.search(r"\b2\b", reason)
    assert b"FAILED 1 cmd | PASSED 1 cmd" in stderr
    assert (PREFIX + "COULD NOT TELL - " + reason + "\n").encode() in stderr
    assert stdout == (BLOCK if not code else b"")


@pytest.mark.parametrize("key", list(BASE)[:-1])
@pytest.mark.parametrize("bad", [None, -1, "0", True])
def test_missing_counter(project, key, bad):
    if isinstance(BASE[key], bool) and bad is True:
        bad = 1
    _setup(project, EARLY)
    result, stdout, stderr, _ = _run({"code": 0, "counts": {key: bad}})
    assert result.code == 2 and isinstance(result.reason, out.FAULT) and key in result.reason.reason
    fault = (PREFIX + "COULD NOT TELL - " + result.reason.reason + "\n").encode()
    assert stderr == (b"verify-gate: the run could not be counted, so nothing in it counts as passed | detail: "
                      b".crew/.verify-gate.log\n" + FULL + fault)
    assert stdout == BLOCK and not STATE.exists()


def _verdict(failed=1, unknown=False, path=LOG.as_posix()):
    return (f"verify-gate: FAILED {failed} cmd | PASSED 0 cmd | NOT VERIFIED 0{'+' if unknown else ''} item(s) "
            f"(reach 0, over-budget 0, dirty tree 0, deferred 0, skipped 0, other {'unknown' if unknown else '0'}) "
            f"| credited 0 | budget 3s/{'?' if unknown else '60'}s | detail: {path}\n").encode()


def test_unknown_total_gives_the_hint(project):
    _setup(project, {})
    case = {"code": 0, "counts": {"statuses": [], "extras": None}}
    assert _run(case)[:3] == (out.Flushed(0, None), b"", _verdict(0, True) + PLAIN + HINT)


def test_unknown_extras_are_never_unchanged(project):
    _setup(project, {"setup": "repeat"})
    for _ in range(2):
        assert _run({"counts": {"extras": ""}})[:3] == (out.Flushed(2, None), BLOCK, _verdict(1, True) + PLAIN + HINT)
        assert not STATE.exists()


def test_e12b(project):
    _setup(project, {"setup": "statedir"})
    assert _run({})[:3] == (out.Flushed(2, None), BLOCK, _verdict() + PLAIN + HINT)
    assert not list(STATE.iterdir())


def test_q14(project):
    _setup(project, {})
    case = {"steps": (("plain", b"open"), ("detail", "hidden"))}
    assert _run(case)[:3] == (out.Flushed(2, None), BLOCK, _verdict() + b"open\n" + HINT)
    assert LOG.read_bytes() == b"open\nhidden\n"
    case = {"input": b"{}", "steps": (("plain", b"open"),)}
    assert _run(case)[2] == _verdict() + b"open\n" + HINT
    assert LOG.read_bytes() == b"open"
    assert _run(dict(case, log=False))[2] == _verdict(path="unavailable") + b"open\n" + HINT


@pytest.mark.parametrize("module,name", [(tempfile, "mkstemp"), (os, "replace")])
def test_write_failure(project, monkeypatch, module, name):
    def fail(*args, **kwargs):
        raise OSError

    _setup(project, {})
    monkeypatch.setattr(module, name, fail)
    assert _run({}) == (out.Flushed(2, None), BLOCK, _verdict(path="unavailable") + FULL + HINT, {})


@pytest.mark.parametrize("code", [None, True, -1, "0"])
def test_invalid_code(project, code):
    result, stdout, stderr, _ = _run({"code": code})
    assert result.code == 2 and isinstance(result.reason, out.FAULT)
    assert stdout == BLOCK and b"COULD NOT TELL" in stderr


def test_first_write_sees_the_old_state(project):
    _setup(project, EARLY)
    seen = []
    gate = _output({}, lambda fd, data: seen.append((fd, data, STATE.read_bytes())))
    assert gate.flush(2) == out.Flushed(2, None)
    assert seen[0][2] == b"old state" and seen[-1] == (1, BLOCK, _state())
    before = seen.copy()
    gate.flush(2)
    assert seen == before


def _writes():
    """Measure the writer boundaries at collection with both file writes disabled."""
    pieces = []
    _output({"log": False, "input": b"{}", "back": True}, lambda fd, data: pieces.append((fd, data))).flush(2)
    return pieces


@pytest.mark.parametrize("index", range(max(1, len(_writes()) - 1)))
@pytest.mark.parametrize("kept", [False, True])
@pytest.mark.parametrize("action", ["interrupt", "continue", "retry"])
def test_flush_inside_the_writer(project, index, kept, action):
    pieces = _writes()
    assert pieces.pop() == (1, BLOCK)
    assert all(fd == 2 for fd, _ in pieces)
    assert b"".join(data for _, data in pieces) == _verdict(path="unavailable") + FULL + HINT
    seen, inner = [], []

    def write(fd, data):
        if len(seen) != index or inner:
            seen.append((fd, data))
            return
        inner.append(True)
        if kept:
            seen.append((fd, data))
        if action == "retry":
            raise RuntimeError
        inner.append(gate.flush(143))
        if action == "interrupt":
            raise KeyboardInterrupt
        if not kept:
            seen.append((fd, data))

    gate = _output({"log": False, "input": b"{}", "back": True}, write)
    if action == "continue":
        assert gate.flush(2) == out.Flushed(2, None)
        assert seen.pop() == (1, BLOCK)
    else:
        with pytest.raises(KeyboardInterrupt if action == "interrupt" else RuntimeError):
            gate.flush(2)
    if action == "retry":
        assert gate.flush(2) == out.Flushed(2, None)
        assert seen.pop() == (1, BLOCK)
    else:
        assert inner[-1] == out.Flushed(143, None)
    if action == "continue" and not kept:
        assert seen.pop() == pieces[index]
    assert seen == pieces[:index] + ([pieces[index]] if kept else []) + pieces[index:]


def test_blocked_line_survives_a_failed_write(project):
    def write(fd, data):
        if fd == 1:
            raise RuntimeError

    gate = _output({}, write)
    with pytest.raises(RuntimeError):
        gate.flush(2)
    seen = []
    gate.write = lambda fd, data: seen.append((fd, data))
    assert gate.flush(2) == out.Flushed(2, None)
    assert seen == [(1, BLOCK)]


def test_late_plain(project):
    seen = []

    def write(fd, data):
        seen.append((fd, data))
        if len(seen) == 1:
            gate.plain(b"late\n")

    gate = _output({}, write)
    gate.flush(2)
    assert b"".join(data for fd, data in seen if fd == 2) == _verdict(path="unavailable") + FULL + HINT + b"late\n"


def test_nothing_live_uses_the_modules():
    hooks = ROOT / "hooks"
    scripts = hooks / "scripts"
    files = {hooks / "hooks.json", scripts / "crew_hook.py"}
    files.update(p for p in hooks.rglob("*") if p.suffix in (".sh", ".ps1", ".py"))
    files.update(p for p in (ROOT / "commands").rglob("*") if p.is_file())
    module = r"(?<!test_)verify_gate(_\w+)?\.py"
    pattern = re.compile((module + r"|(?:import|from|-m)\s+verify_gate").encode())
    assert (ROOT / "commands").is_dir()
    assert not [p for p in files if not (p.parent == scripts and
                (p.name == "ci_receipt.py" or re.fullmatch(module, p.name))) and pattern.search(p.read_bytes())]
