"""Compare the Visio port with Windows PowerShell's actual dispatch sequence."""
import ast
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import random
import shutil
import signal
import subprocess
import sys

import pytest

import context
import crew_fixtures

_SCRIPTS = Path(context._ROOT) / "skills/crew-diagrams/scripts"  # pylint: disable=protected-access
_PORT = _SCRIPTS / "visio.py"
_OLD = _SCRIPTS / "visio.ps1"
_RECORDER = Path(__file__).parent / "data/visio_recorder.ps1"
_WINDOWS = pytest.mark.skipif(os.name != "nt", reason="NOT RUN: needs Windows PowerShell 5.1 to run the old visio.ps1")
_FOUND = "visio: installed (version 16.0)"
_ABSENT = "visio: NOT installed - use SVG import or draw.io vsdx export instead"
_MISSING = "InputJson not found"
_UNAVAILABLE = "Visio is not installed on this machine."
_HINT = "This is a grid layout starting point. Rearrange in Visio before sharing."
_CREATE = ["create", "Visio.Application"]
_PROBE = [_CREATE, ["get", "app1", "Version"], ["call", "app1", "Quit", []]]
_QUIT = ["call", "app2", "Quit", []]
_FILE, _OUT = "in.json", "out/x.vsdx"
_GOOD = {"title": "Grid", "nodes": [{"id": i, "label": str(i)} for i in range(7)],
         "edges": [{"from": 0, "to": 1}, {"from": 2, "to": 3, "label": "reads"}]}
_UTF = {"nodes": [{"id": 1, "label": "Café 東京"}]}
_FAILURES = "Add Item OpenEx ItemU Drop Cells GlueTo SaveAs Close SaveAs+Close SaveAs+AlertResponse".split()
_SEED = 433


def _case(spec=..., *, src=_FILE, dest=_OUT, args=None, visio=True, fail="", encoding="utf-8"):
    if args is None:
        args = ["-InputJson", src] + (["-Output", dest] if dest else [])
    return {"spec": _GOOD if spec is ... else spec, "src": src, "args": args, "visio": visio,
            "dest": dest or os.path.splitext(src)[0] + ".vsdx", "encoding": encoding,
            "fail": fail.split("+") if fail else []}


def _cases():
    cases = {
        "detect": _case(args=["-Detect"]), "absent": _case(args=["-Detect"], visio=False),
        "empty_args": _case(args=[]), "missing": _case(args=["-InputJson", "missing.json"]),
        "unavailable": _case(visio=False), "first": _case("{", visio=False), "good": _case(),
        "missing_keys": _case({}), "null": _case({"nodes": None, "edges": None}),
        "empty": _case({"title": "", "nodes": [], "edges": []}), "utf16": _case(_UTF, encoding="utf-16"),
        "bom": _case(_UTF, encoding="utf-8-sig"), "number": _case({"nodes": [{"id": 1, "label": 23}]}),
        "slashes": _case(src="docs/d.v1/x.json", dest=None),
        "duplicate": _case('{"nodes":[{"id":1,"id":2,"label":"x"}],"edges":[{"from":2,"to":2}]}'),
        "mixed": _case({"Nodes": [{"ID": "a", "Label": "A"}], "Edges": [{"From": "A", "To": "a"}]})}
    # A bare filename also triggers the independent SaveAs bug.
    for src in ("x.json", "a.b.json", "noext", "dir.v1/noext"):
        cases[src] = _case(src=str(Path("inputs") / src), dest=None)
    for key, node, target in (("unknown", "api", "db"), ("text", 1, "1"), ("int", 1, 1), ("bool", True, 1),
                              ("last", "api", "API")):
        nodes = [{"id": node, "label": "first"}]
        if key == "last":
            nodes.append({"id": "API", "label": "last"})
        cases[key] = _case({"nodes": nodes, "edges": [{"from": node, "to": target, "label": ""}]})
    rng = random.Random(_SEED)
    pool = ["A", "a", "B", "b", "c"]
    for i in range(25):
        nodes = [{"id": rng.choice(pool), "label": str(j)} for j in range(rng.randrange(13))]
        edges = [{"from": rng.choice(pool), "to": rng.choice(pool + ["?"])} for _ in range(rng.randrange(16))]
        spec = {"nodes": nodes, "edges": edges}
        if rng.randrange(2):
            spec["title"] = "Random"
        cases[f"seed{_SEED}-{i}"] = _case(spec)
    return cases


_SAME = _cases()
_DIFF = {
    "leaf": _case(dest="x.vsdx"), "invalid": _case("{"), "version": _case(args=["-Detect"], fail="Version"),
    "utf8": _case(_UTF), "brackets": _case(src="a[1].json"), "no_id": _case({"nodes": [{"label": "x"}]}),
    "no_label": _case({"nodes": [{"id": 1}]}), "single_node": _case({"nodes": {"id": 1, "label": "x"}}),
    "null_label": _case({"nodes": [{"id": 1, "label": None}]}),
    "single_edge": _case({"nodes": _GOOD["nodes"], "edges": _GOOD["edges"][0]}),
    "blocked": _case(dest="in.json/sub/x.vsdx")}
_DIFF.update({k: _case({"nodes": _GOOD["nodes"], "edges": [{k: 1}]}) for k in ("from", "to")})
_DIFF.update({k: _case(fail=k) for k in _FAILURES + ["Quit"]})
_CASES = {**_SAME, **_DIFF}


def _prepare(root, case):
    path = root / case["src"]
    path.parent.mkdir(parents=True, exist_ok=True)
    spec = case["spec"]
    data = spec if isinstance(spec, str) else json.dumps(spec, ensure_ascii=False)
    path.write_bytes(data.encode(case["encoding"]))


def _run(root, *args):
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP") if k in os.environ}
    env.update(PYTHONIOENCODING="cp1252", PYTHONDONTWRITEBYTECODE="1", XDG_CACHE_HOME=os.environ["XDG_CACHE_HOME"])
    return subprocess.run(args, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, check=False,
                          env=crew_fixtures.isolated_home_env(root / "home", env), timeout=60)


def _ps():
    exe = shutil.which("powershell.exe")
    assert exe, "missing powershell.exe"
    return [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File"]


@pytest.fixture(scope="module")
def recorded(tmp_path_factory):
    root = tmp_path_factory.mktemp("visio")
    batch = []
    for key, case in _CASES.items():
        _prepare(root / key, case)
        batch.append({"cwd": str(root / key), **{k: case[k] for k in ("args", "visio", "fail")}})
    src, dst = root / "cases.json", root / "results.json"
    src.write_bytes(json.dumps(batch).encode())
    done = _run(root, *_ps(), _RECORDER, "-Script", _OLD, "-Cases", src, "-Results", dst)
    assert (done.returncode, done.stderr) == (0, b""), done
    rows = json.loads(dst.read_bytes().decode("utf-8"))
    assert len(rows) == len(batch)
    return root, dict(zip(_CASES, rows))


@_WINDOWS
@pytest.mark.parametrize("key", _CASES)
def test_reference(recorded, key):
    root, rows = recorded
    row = rows[key]
    calls, out, errors = row["calls"], row["out"], row["err"]
    if key in ("detect", "absent", "version"):
        expected = {"detect": _PROBE, "absent": [], "version": _PROBE[:2]}
        assert row == {"code": 0, "out": [_FOUND if key == "detect" else _ABSENT], "err": [], "calls": expected[key]}
    elif key in ("missing", "empty_args", "brackets", "first", "unavailable", "Quit"):
        msg = _MISSING if key in ("missing", "empty_args", "brackets") else _UNAVAILABLE
        assert (row["code"], out, calls) == (1, [], _PROBE if key == "Quit" else [])
        assert msg in "\n".join(errors)
    else:
        assert row["code"] == 0 and calls[:4] == _PROBE + [_CREATE] and calls[-1] == _QUIT
        assert out == _lines(key, old=True)
        assert bool(errors) == (key in {*_FAILURES, "leaf", "invalid", "from", "to", "no_id", "blocked"})
        if key in _FAILURES:
            assert "failed " + key.split("+")[0] in errors
        if key == "leaf":
            assert _values(calls, "SaveAs") in ([], [["\\x.vsdx"]])
        if key == "invalid":
            assert not _values(calls, "Drop") and _values(calls, "SaveAs")
        if key in ("from", "to"):
            assert len(_values(calls, "GlueTo")) == 1
        if key in ("no_id", "no_label", "null_label"):
            assert _values(calls, "Text") == (["x"] if key == "no_id" else [None])
        if key == "utf8":
            assert len(_values(calls, "Text")) == 1 and _values(calls, "Text") != ["Café 東京"]
        if key == "good":
            assert (root / key / "out").is_dir()


def _lines(key, old=False):
    case = _CASES[key]
    spec = case["spec"]
    if isinstance(spec, str) and key != "invalid":
        spec = json.loads(spec)
    fields = {k.lower(): v for k, v in spec.items()} if isinstance(spec, dict) else {}

    def count(name):
        value = fields.get(name)
        if isinstance(value, dict):
            return "" if old else 1
        return len(value or [])

    return [f"wrote {case['dest']} ({count('nodes')} nodes, {count('edges')} edges)", _HINT]


def _values(calls, member):
    return [c[3] for c in calls if len(c) == 4 and c[2] == member]


def _load():
    assert _PORT.is_file(), f"missing {_PORT}"
    spec = importlib.util.spec_from_file_location("visio", _PORT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _factory(module, case, calls):
    apps = objects = 0

    class Dispatch:
        def __init__(self, path):
            self.path = path

        def _record(self, op, name, *tail):
            nonlocal objects
            calls.append([op, self.path, name, *tail])
            if "interrupt" in case["fail"] and (name == "Drop" or name in case["fail"]):
                raise KeyboardInterrupt
            if name in case["fail"] or (name == "Quit" and self.path == "app2" and "buildQuit" in case["fail"]):
                raise module.ComError("failed " + name)
            if name == "Version":
                return "16.0"
            if op != "put":
                objects += 1
                return Dispatch(f"o{objects}")
            return None

        def get(self, name):
            return self._record("get", name)

        def call(self, name, *args):
            return self._record("call", name, [value(arg) for arg in args])

        def put(self, name, arg):
            self._record("put", name, value(arg))

    def value(arg):
        return {"object": arg.path} if isinstance(arg, Dispatch) else arg

    def create(progid):
        nonlocal apps
        if not case["visio"]:
            raise module.ComError("Visio unavailable")
        calls.append(["create", progid])
        apps += 1
        return Dispatch(f"app{apps}")

    return create


@pytest.fixture
def invoke(monkeypatch, capsysbinary, request):
    def run(root, case, native=False):
        request.node.add_report_section("call", "spec", f"seed={_SEED} {case['spec']!r}")
        monkeypatch.chdir(root)
        module, calls = _load(), []
        code = module.main(case["args"].copy(), create=None if native else _factory(module, case, calls))
        out, err = capsysbinary.readouterr()
        for stream in (out, err):
            assert b"\r" not in stream and (not stream or stream.endswith(b"\n"))
        return code, out.decode("utf-8").splitlines(), err.decode("utf-8"), calls
    return run


@_WINDOWS
@pytest.mark.parametrize("key", _SAME)
def test_parity(recorded, invoke, key):
    root, rows = recorded
    case, row = _SAME[key], rows[key]
    code, out, _, calls = invoke(root / key, case)
    for trace in (calls, row["calls"]):
        for args in _values(trace, "Drop"):
            _, x, y = args
            assert type(x) in (float, int) and type(y) in (float, int)
            args[1:] = [float(x), float(y)]
    assert (code, out, calls) == (row["code"], row["out"], row["calls"]), (_SEED, case["spec"])


@pytest.mark.parametrize("key", [*_CASES, "interrupt", "buildQuit"])
def test_port(tmp_path, invoke, key):
    case = _CASES.get(key, _case(fail=key))
    _prepare(tmp_path, case)
    code, out, err, calls = invoke(tmp_path, case)
    if key in ("detect", "absent", "version"):
        assert (code, out, err) == (0, [_FOUND if key == "detect" else _ABSENT], "")
        assert calls == ([] if key == "absent" else _PROBE)
    elif key in ("missing", "empty_args", "first", "unavailable"):
        message = _MISSING if key in ("missing", "empty_args") else _UNAVAILABLE
        assert (code, out, err, calls) == (1, [], message + "\n", [])
    elif key == "invalid":
        assert (code, out, calls) == (1, [], _PROBE) and _FILE in err
    elif key == "Quit":
        assert (code, out, calls) == (1, [], _PROBE) and err
    elif key in {*_FAILURES, "buildQuit", "interrupt", "blocked"}:
        assert code == (130 if key == "interrupt" else 1) and not out
        assert calls[:4] == _PROBE + [_CREATE] and calls[-1] == _QUIT
        member = "Quit" if key == "buildQuit" else key.split("+")[0]
        if key not in ("blocked", "interrupt"):
            assert member in err and _values(calls, member)
        if key == "blocked":
            assert err and not _values(calls, "SaveAs")
        if key == "interrupt":
            assert _values(calls, "Drop")
        if key != "Add":
            assert calls[-2] == ["call", "o3", "Close", []]
        if key not in ("Close", "buildQuit"):
            failed = "Drop" if key == "interrupt" else member
            if key != "blocked":
                assert calls[-3 if key == "Add" else -4][2] == failed
            assert calls[-2 if key == "Add" else -3] == ["put", "app2", "AlertResponse", 7]
        else:
            assert _values(calls, "SaveAs")
    else:
        assert (code, out) == (0, _lines(key)), (_SEED, case["spec"])
        assert calls[:4] == _PROBE + [_CREATE] and calls[-1] == _QUIT
        dest = tmp_path / case["dest"]
        assert dest.parent.is_dir() and _values(calls, "SaveAs") == [[str(dest)]]
        if key in ("unknown", "text", "bool", "from", "to"):
            assert not _values(calls, "GlueTo") and not any(c[2:] == ["ConnectorToolDataObject"] for c in calls)
            assert err.strip() and err.count("\n") == 1
            if key == "unknown":
                assert "api" in err and "db" in err
        elif not key.startswith("seed"):
            assert not err
        if key in ("last", "int", "mixed", "single_edge", "duplicate"):
            assert len(_values(calls, "GlueTo")) == 2
        if key == "last":
            assert calls.count(["call", "o13", "Cells", ["PinX"]]) == 2
            assert _values(calls, "Text") == ["first", "last"]
        if key in ("utf8", "utf16", "bom", "no_label", "null_label", "no_id", "number", "single_node"):
            labels = {"no_label": "", "null_label": "", "no_id": "x", "number": 23, "single_node": "x"}
            label = labels.get(key, "Café 東京")
            assert _values(calls, "Text") == [label]
        if key in ("missing_keys", "null", "empty"):
            assert not _values(calls, "Name") and not _values(calls, "Drop")


@pytest.mark.parametrize("member", ["AlertResponse", "Close"])
def test_interrupted_cleanup(tmp_path, invoke, member):
    case = _case(fail="interrupt+" + member)
    _prepare(tmp_path, case)
    code, out, _, calls = invoke(tmp_path, case)
    assert (code, out) == (130, [])
    assert calls[-4][2] == "Drop"
    assert calls[-3:] == [["put", "app2", "AlertResponse", 7], ["call", "o3", "Close", []], _QUIT]


@pytest.mark.parametrize("args", [[], [""], ["missing.json"]])
def test_input_is_checked_before_visio(tmp_path, invoke, args):
    assert invoke(tmp_path, _case(args=args)) == (1, [], _MISSING + "\n", [])


@pytest.mark.parametrize("args", [["--detect"], ["--detect", "missing.json"]])
def test_detect_needs_no_input(tmp_path, invoke, args):
    assert invoke(tmp_path, _case(args=args)) == (0, [_FOUND], "", _PROBE)


def test_linked_output(tmp_path, invoke):
    target, link = tmp_path / "target", tmp_path / "out"
    target.mkdir()
    if os.name == "nt":
        import _winapi  # pylint: disable=import-outside-toplevel,import-error
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link)
    case = _SAME["good"]
    _prepare(tmp_path, case)
    code, _, err, calls = invoke(tmp_path, case)
    assert (code, err) == (0, "")
    assert _values(calls, "SaveAs") == [[str(tmp_path / _OUT)]]


def test_windows_1252(tmp_path, invoke):
    # visio.ps1 read such files using the machine's ANSI code page.
    case = _case({"nodes": [{"id": 1, "label": "Café"}]}, encoding="cp1252")
    _prepare(tmp_path, case)
    code, out, err, calls = invoke(tmp_path, case)
    assert (code, out, calls) == (1, [], _PROBE) and _FILE in err


@pytest.mark.parametrize("spec", [[], None, {"nodes": [1]}, {"edges": [False]}, {"nodes": [{"label": []}]},
                                  {"edges": [{"label": {}}]}, {"title": {}}, {"title": []}, {"id": 1, "ID": 2}, "dir"])
def test_invalid(tmp_path, invoke, spec):
    case = _case(spec)
    if spec == "dir":
        (tmp_path / _FILE).mkdir()
    else:
        _prepare(tmp_path, case)
    code, out, err, calls = invoke(tmp_path, case)
    if spec == "dir":
        assert (code, out, err, calls) == (1, [], _MISSING + "\n", [])
    else:
        assert (code, out, calls) == (1, [], _PROBE) and _FILE in err


@pytest.mark.parametrize("args", ["--input-json in.json --output out/x.vsdx", "-inputjson in.json -OUTPUT out/x.vsdx",
                                  "--input-json=in.json -Output:out/x.vsdx", "-In in.json -Out out/x.vsdx",
                                  "in.json out/x.vsdx", "--unknown", "-Output", "a b c"])
def test_options(tmp_path, invoke, args):
    _prepare(tmp_path, _SAME["good"])
    result = invoke(tmp_path, _case(args=args.split()))
    if args in ("--unknown", "-Output", "a b c"):
        code, out, err, calls = result
        assert (code, out, calls) == (1, [], []) and err.strip() and err.count("\n") == 1
    else:
        assert result[0] == 0 and result == invoke(tmp_path, _SAME["good"])


@pytest.mark.skipif(os.name != "nt", reason="needs Windows COM")
@pytest.mark.parametrize("vt", [9, 13])
def test_null_interface(vt):
    assert _load().Variant(vt=vt).take(None) is None


@pytest.mark.skipif(os.name != "nt", reason="needs Windows COM")
@pytest.mark.parametrize("start", (1, 2))
def test_interrupted_start(tmp_path, monkeypatch, capsysbinary, start):
    module = _load()
    started, quits = 0, []
    real_invoke = module.Dispatch.invoke

    class Automation(module.Automation):
        def __init__(self):
            super().__init__()
            real_create = self.create  # pylint: disable=access-member-before-definition

            def create(*args):
                nonlocal started
                hr = real_create(*args)
                module.check(hr, "CoCreateInstance")
                started += 1
                if started == start:
                    signal.raise_signal(signal.SIGINT)
                return hr

            self.create = create

    def dispatch(self, name, flags, args):
        if name == "Version":
            return "16.0"
        if name == "Quit":
            quits.append(self.ptr)
            return None
        return real_invoke(self, name, flags, args)

    monkeypatch.setattr(module, "Automation", Automation)
    monkeypatch.setattr(module.Dispatch, "invoke", dispatch)
    monkeypatch.chdir(tmp_path)
    _prepare(tmp_path, _SAME["good"])
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        code = module.main([_FILE, _OUT], create=lambda _: module.create_object("Scripting.Dictionary"))
    finally:
        signal.signal(signal.SIGINT, previous)
    stage = "arguments" if start == 1 else _OUT
    assert capsysbinary.readouterr() == (b"", f"{stage}: interrupted\n".encode())
    assert code == 130 and started == start
    assert len(quits) == started


@pytest.mark.skipif(os.name != "nt", reason="needs Windows COM")
def test_reference_counts():
    module = _load()
    book = module.create_object("Scripting.Dictionary")
    child = module.create_object("Scripting.Dictionary")

    def count():
        module.method(child.ptr, 1)(child.ptr)
        return module.method(child.ptr, 2)(child.ptr)

    assert count() == 1
    book.call("Add", "child", child)
    assert count() == 2
    held = book.call("Item", "child")
    assert held.ptr == child.ptr and count() == 3
    del held
    assert count() == 2
    for _ in range(50):
        book.call("Item", "child")
    assert count() == 2
    book.call("Remove", "child")
    assert count() == 1


@pytest.mark.skipif(os.name != "nt", reason="needs Windows COM")
def test_cleanup_calls():
    module = _load()
    book = module.create_object("Scripting.Dictionary")
    allocated, freed, cleared, events = [], [], [], []
    alloc, free, clear = book.api.alloc, book.api.free, book.api.clear
    release, finish = book.release, book.api.finish

    def record_alloc(*args):
        ptr = alloc(*args)
        allocated.append(ptr)
        return ptr

    def record_free(ptr):
        if ptr:
            freed.append(ptr)
        return free(ptr)

    def record_clear(ptr):
        variant = ctypes.cast(ptr, ctypes.POINTER(module.Variant)).contents
        before = variant.vt
        hr = clear(ptr)
        cleared.append((before, variant.vt))
        return hr

    def record_release(ptr):
        count = release(ptr)
        events.append(("release", count))
        return count

    def record_finish():
        finish()
        events.append("finish")

    book.api.alloc, book.api.free, book.api.clear = record_alloc, record_free, record_clear
    book.release, book.api.finish = record_release, record_finish
    book.call("Add", "key", "value")
    assert len(allocated) == 2 and sorted(freed) == sorted(allocated)
    assert book.call("Item", "key") == "value"
    assert len(allocated) == 3 and sorted(freed) == sorted(allocated)
    assert cleared[-1] == (8, 0)
    assert not events
    del book
    assert events == [("release", 0), "finish"]


@pytest.mark.skipif(os.name != "nt", reason="needs Windows COM")
def test_dispatch(tmp_path):
    module = _load()
    create = module.create_object
    book = create("Scripting.Dictionary")
    book.put("CompareMode", 1)
    assert book.get("CompareMode") == 1
    for i, value in enumerate(["é東京\U0001f600\0end", 3, -17, 2**45 + 1, 2.25, True, False, None]):
        book.call("Add", f"K{i}", value)
        read = book.call("Item", f"k{i}")
        assert read == value and type(read) is type(value)
    child = create("Scripting.Dictionary")
    book.call("Add", "nested", child)
    child.call("Add", "key", 42)
    assert book.call("Item", "nested").call("Item", "key") == 42
    with pytest.raises(module.ComError, match="NoSuchMember"):
        book.call("NoSuchMember")
    with pytest.raises(module.ComError, match=r"^Add: .*\(0x800A01C9\)$"):
        book.call("Add", "K0", 2)
    with pytest.raises(module.ComError, match=r"^RegRead: \S.* \(0x80070002\)$"):
        create("WScript.Shell").call("RegRead", r"HKCU\nope\nope")
    fs = create("Scripting.FileSystemObject")
    assert fs.call("GetFolder", str(tmp_path)).get("Name") == tmp_path.name
    with pytest.raises(module.ComError, match="NoSuchServer"):
        create("NoSuchServer.Application")


@pytest.mark.skipif(os.name != "nt", reason="needs Windows COM")
def test_dispatch_repeated():
    module = _load()
    for _ in range(300):
        assert module.create_object("Scripting.Dictionary").call("Exists", "x") is False


def test_linux(tmp_path, monkeypatch, invoke):
    def forbidden(name):
        if name in ("windll", "WinDLL"):
            pytest.fail(f"ctypes.{name} accessed")
        raise AttributeError(name)

    monkeypatch.setattr(sys, "platform", "linux")
    for name in ("windll", "WinDLL"):
        monkeypatch.delattr(ctypes, name, raising=False)
    monkeypatch.setattr(ctypes, "__getattr__", forbidden, raising=False)
    _prepare(tmp_path, _SAME["good"])
    assert invoke(tmp_path, _SAME["detect"], True) == (0, [_ABSENT], "", [])
    assert invoke(tmp_path, _SAME["good"], True) == (1, [], _UNAVAILABLE + "\n", [])


def test_source():
    tree = ast.parse(_PORT.read_bytes(), feature_version=(3, 8))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            assert not {"win32com", "pythoncom", "comtypes"} & {n.split(".")[0] for n in names}


def test_utf8_output(tmp_path):
    _prepare(tmp_path, _SAME["good"])
    script = """import runpy, sys
class Stub:
    def get(self, name): return "16.0" if name == "Version" else self
    def call(self, *args): return self
    def put(self, *args): pass
sys.exit(runpy.run_path(sys.argv[1])["main"](sys.argv[2:], create=lambda _: Stub()))
"""
    dest = "out/東京.vsdx"
    done = _run(tmp_path, sys.executable, "-c", script, _PORT, _FILE, dest)
    assert (done.returncode, done.stderr) == (0, b""), done
    assert done.stdout == f"wrote {dest} (7 nodes, 2 edges)\n{_HINT}\n".encode()


@_WINDOWS
@pytest.mark.parametrize("key", ["detect", "good"])
def test_real_unregistered(tmp_path, key):
    import winreg  # pylint: disable=import-outside-toplevel,import-error
    try:
        registration = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Visio.Application")
    except FileNotFoundError:
        pass
    else:
        registration.Close()
        pytest.skip("Visio.Application is registered, would start real Visio")
    case = _SAME[key]
    _prepare(tmp_path, case)
    old = _run(tmp_path, *_ps(), _OLD, *case["args"])
    new = _run(tmp_path, sys.executable, _PORT, *case["args"])
    assert old.returncode == new.returncode == int(key == "good")
    assert old.stdout.splitlines() == new.stdout.splitlines() == ([_ABSENT.encode()] if key == "detect" else [])
    if key == "good":
        assert _UNAVAILABLE.encode() in b" ".join(old.stderr.split()) and new.stderr == (_UNAVAILABLE + "\n").encode()
    else:
        assert old.stderr == new.stderr == b""
