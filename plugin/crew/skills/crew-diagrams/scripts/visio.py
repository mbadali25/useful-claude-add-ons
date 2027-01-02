#!/usr/bin/env python3
"""Build a .vsdx grid of shapes and connectors for a human to arrange in Visio.

    python3 visio.py -Detect
    python3 visio.py -InputJson diagram.json [-Output diagram.vsdx]

    {"title":"Orders", "nodes":[{"id":"api","label":"API"},{"id":"db","label":"DB"}],
     "edges":[{"from":"api","to":"db","label":"writes"}]}

If this fails, visio.ps1 is still available because this port has not been run against real Visio.
"""
import ctypes as c
import json
import os
import sys
from contextlib import suppress
from pathlib import Path

Ptr, Long, UInt, Word = c.c_void_p, c.c_long, c.c_uint, c.c_ushort
ref = c.byref
IID = bytes.fromhex("00040200 0000 0000 c000 000000000046")
NULL_IID = bytes(16)
SCALARS = {2: c.c_short, 3: Long, 4: c.c_float, 5: c.c_double, 11: c.c_short, 16: c.c_byte,
           17: c.c_ubyte, 18: Word, 19: UInt, 20: c.c_longlong, 21: c.c_ulonglong, 22: Long, 23: UInt}


class ComError(Exception):
    """A failure to create or invoke an Automation object."""


class Variant(c.Structure):
    """Marshal Automation arguments and take ownership of returned objects."""
    # The largest union member holds two pointers (record and record info).
    _fields_ = [("vt", Word), ("reserved", Word * 3), ("ptr", Ptr), ("extra", Ptr)]

    def scalar(self):
        return SCALARS[self.vt].from_buffer(self, 8)

    def assign(self, api, value):
        if isinstance(value, Dispatch):
            self.vt, self.ptr = value.vt, value.ptr
        elif isinstance(value, str):
            data = value.encode("utf-16-le", "surrogatepass")
            self.vt, self.ptr = 8, api.alloc(data, len(data) // 2)
            if not self.ptr:
                raise ComError("SysAllocStringLen failed")
        elif value is not None:
            if isinstance(value, bool):  # Before int, because a bool is one.
                self.vt = 11
            elif isinstance(value, float):
                self.vt = 5
            elif isinstance(value, int) and -(2**63) <= value < 2**63:
                self.vt = 3 if -(2**31) <= value < 2**31 else 20
            else:
                raise ComError(f"unsupported argument {value!r}")
            self.scalar().value = -int(value) if self.vt == 11 else value

    def take(self, api):
        if self.vt in (0, 1):
            return None
        if self.vt == 8:
            return api.string(self.ptr)
        if self.vt in SCALARS:
            value = self.scalar().value
            return bool(value) if self.vt == 11 else value
        if self.vt in (9, 13):
            if not self.ptr:
                return None
            dispatch = Ptr()
            if self.vt == 13 and method(self.ptr, 0, Ptr, Ptr)(self.ptr, IID, ref(dispatch)) >= 0:
                return Dispatch(api, dispatch.value)
            obj = Dispatch(api, self.ptr, self.vt)
            self.vt = 0  # Transfer ownership before VariantClear.
            return obj
        raise ComError(f"unsupported VARIANT type {self.vt}")


class Params(c.Structure):
    """Represent the DISPPARAMS argument list for IDispatch.Invoke."""
    _fields_ = [("args", c.POINTER(Variant)), ("named", c.POINTER(Long)), ("count", UInt), ("names", UInt)]


class Info(c.Structure):
    """Receive EXCEPINFO details when an Automation call fails."""
    _fields_ = [("codes", UInt), ("source", Ptr), ("description", Ptr), ("help", Ptr),
                ("context", UInt), ("reserved", Ptr), ("fill", Ptr), ("scode", Long)]


def check(hr, name):
    """Raise ComError for a failing HRESULT."""
    if hr < 0:
        raise ComError(f"{name} failed (0x{hr & 0xffffffff:08X})")


def method(ptr, index, *types):
    """Bind a COM vtable slot to its Windows calling convention."""
    table = c.cast(ptr, c.POINTER(c.POINTER(Ptr)))[0]
    return c.WINFUNCTYPE(Long, Ptr, *types)(table[index])


def bind(func, result, *args):
    """Declare the return and argument types of a DLL function."""
    func.restype, func.argtypes = result, args
    return func


class Automation:
    """Keep the COM apartment alive until the last object releases its pointer."""

    def __init__(self):
        ole, auto = c.WinDLL("ole32"), c.WinDLL("oleaut32")
        self.clsid = bind(ole.CLSIDFromProgID, Long, c.c_wchar_p, Ptr)
        self.create = bind(ole.CoCreateInstance, Long, Ptr, Ptr, UInt, Ptr, Ptr)
        self.alloc = bind(auto.SysAllocStringLen, Ptr, Ptr, UInt)
        self.free = bind(auto.SysFreeString, None, Ptr)
        self.length = bind(auto.SysStringLen, UInt, Ptr)
        self.clear = bind(auto.VariantClear, Long, Ptr)
        hr = bind(ole.CoInitializeEx, Long, Ptr, UInt)(None, 2)
        if hr & 0xffffffff != 0x80010106:  # An existing apartment may use another model.
            check(hr, "CoInitializeEx")
            self.finish = bind(ole.CoUninitialize, None)

    def __del__(self, suppress=suppress):
        with suppress(AttributeError, OSError):
            self.finish()

    def string(self, ptr):
        return c.wstring_at(ptr, self.length(ptr)) if ptr else ""


def create_object(progid: str) -> "Dispatch":
    """Create an Automation object by its registered programmatic ID."""
    if sys.platform != "win32":
        raise ComError("COM requires Windows")
    api, clsid, ptr = Automation(), c.create_string_buffer(16), Ptr()
    check(api.clsid(progid, clsid), progid)
    app = None
    try:
        check(api.create(clsid, None, 5, IID, ref(ptr)), progid)
        app = Dispatch(api, ptr.value)
        return app
    except BaseException:  # Ctrl+C waits for the server to start, then lands here.
        if ptr.value:
            with suppress(Exception, KeyboardInterrupt):
                (app or Dispatch(api, ptr.value)).call("Quit")
        raise


class Dispatch:
    """Own a COM interface pointer and invoke members by name."""

    def __init__(self, api, ptr, vt=9):
        self.api, self.ptr, self.vt = api, ptr, vt
        self.release = method(ptr, 2)

    def __del__(self, suppress=suppress):
        with suppress(Exception):  # Construction may have failed before binding Release.
            self.release(self.ptr)

    def get(self, name):
        return self.invoke(name, 2, ())

    def call(self, name, *args):
        return self.invoke(name, 3, args)

    def put(self, name, value):
        self.invoke(name, 4, (value,))

    def invoke(self, name, flags, args):
        if self.vt != 9:
            raise ComError(f"{name} requires IDispatch")
        lookup = method(self.ptr, 5, Ptr, Ptr, UInt, UInt, Ptr)
        invoke = method(self.ptr, 6, Long, Ptr, UInt, Word, Ptr, Ptr, Ptr, Ptr)
        member, result, info = Long(), Variant(), Info()
        check(lookup(self.ptr, NULL_IID, ref(c.c_wchar_p(name)), 1, 0, ref(member)), name)
        values = (Variant * len(args))()
        params = Params(values, c.pointer(Long(-3)) if flags == 4 else None, len(args), flags == 4)
        try:
            for slot, value in zip(values, reversed(args)):
                slot.assign(self.api, value)
            hr = invoke(self.ptr, member, NULL_IID, 0, flags, ref(params), ref(result), ref(info), None)
            if hr & 0xffffffff == 0x80020009:
                if info.fill:
                    c.WINFUNCTYPE(Long, Ptr)(info.fill)(ref(info))
                raise ComError(f"{self.api.string(info.description)} (0x{info.scode & 0xffffffff:08X})")
            check(hr, "Invoke")
            return result.take(self.api)
        except ComError as exc:
            raise ComError(f"{name}: {exc}") from exc
        finally:
            self.api.clear(ref(result))
            for ptr in (info.source, info.description, info.help):
                self.api.free(ptr)
            for slot in values:
                if slot.vt == 8:  # Object arguments borrow the caller's reference.
                    self.api.free(slot.ptr)


def say(line, error=False):
    """Write a single UTF-8 line to stdout or stderr."""
    stream = (sys.stderr if error else sys.stdout).buffer
    stream.write((" ".join(line.splitlines()) + "\n").encode("utf-8", "backslashreplace"))
    stream.flush()


def parse(argv):
    """Accept PowerShell and long options as well as positional paths."""
    args, options = iter(argv), {}
    for arg in args:
        if arg.startswith("-"):
            long = arg.startswith("--")
            key, sep, value = arg[2:].partition("=") if long else arg[1:].partition(":")
            names = ("detect", "input-json", "output") if long else ("detect", "inputjson", "output")
            matches = [n[0] for n in names if (n == key.lower() if long else n.startswith(key.lower()))]
            key = matches[0] if len(matches) == 1 else None
            if not key or key in options or (key == "d" and sep):
                raise ValueError(f"invalid option {arg}")
            if not sep:
                value = "yes" if key == "d" else next(args, "")
            if not value or (not sep and value.startswith("-")):
                raise ValueError(f"missing value for {arg}")
        else:
            key, value = ("o" if "i" in options else "i"), arg
            if key in options:
                raise ValueError(f"extra path {arg}")
        options[key] = value
    return "d" in options, options.get("i"), options.get("o")


def fields(pairs):
    """Keep the last exact duplicate and reject conflicting key spellings."""
    result = {}
    for name, value in dict(pairs).items():
        if name.casefold() in result:
            raise ValueError(f"duplicate key {name}")
        result[name.casefold()] = value
    return result


def read_spec(path):
    """Validate the diagram and normalize singleton nodes and edges to lists."""
    spec = json.loads(path.read_bytes(), strict=False, object_pairs_hook=fields)
    if not isinstance(spec, dict) or isinstance(spec.get("title"), (dict, list)):
        raise ValueError("expected an object with an optional scalar title")
    for name, keys in (("nodes", ("id", "label")), ("edges", ("from", "to", "label"))):
        rows = spec.get(name)
        rows = [] if rows is None else [rows] if isinstance(rows, dict) else rows
        if not isinstance(rows, list):
            raise ValueError(f"expected objects in {name}")
        for row in rows:
            if not isinstance(row, dict) or any(isinstance(row.get(k), (dict, list)) for k in keys):
                raise ValueError(f"invalid {name} entry")
        spec[name] = rows
    return spec.get("title"), spec["nodes"], spec["edges"]


def identity(value):
    """Match string IDs without regard to case and keep scalar types distinct."""
    return type(value), value.casefold() if isinstance(value, str) else value


def draw(app, doc, title, nodes, edges):
    """Place nodes on a grid and connect known endpoints."""
    page = doc.get("Pages").call("Item", 1)
    if title:
        page.put("Name", title)
    stencil = app.get("Documents").call("OpenEx", "BASIC_U.VSSX", 4)
    rect = stencil.get("Masters").call("ItemU", "Rectangle")
    placed = {}
    for i, node in enumerate(nodes):
        shape = page.call("Drop", rect, 2.0 + 3 * (i % 3), 9.0 - 2 * (i // 3))
        shape.put("Text", "" if node.get("label") is None else node["label"])
        shape.call("Cells", "Width").put("FormulaU", "2.2 in")
        shape.call("Cells", "Height").put("FormulaU", "0.9 in")
        if node.get("id") is not None:
            placed[identity(node["id"])] = shape
    for edge in edges:
        start, end = edge.get("from"), edge.get("to")
        source, target = placed.get(identity(start)), placed.get(identity(end))
        if source is None or target is None:
            say(f"skipping unknown endpoint {start!r} -> {end!r}", True)
            continue
        conn = page.call("Drop", app.get("ConnectorToolDataObject"), 0, 0)
        conn.call("Cells", "BeginX").call("GlueTo", source.call("Cells", "PinX"))
        conn.call("Cells", "EndX").call("GlueTo", target.call("Cells", "PinX"))
        if edge.get("label"):
            conn.put("Text", edge["label"])


def build(create, dest, spec):
    """Save a new drawing and close Visio even if drawing fails."""
    doc = None
    app = create("Visio.Application")
    try:
        app.put("Visible", False)
        doc = app.get("Documents").call("Add", "")
        draw(app, doc, *spec)
        path = os.path.abspath(dest)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        doc.call("SaveAs", path)
        doc.call("Close")
    except BaseException:
        # Decline any save prompt before trying to close an invisible document.
        for action in (lambda: app.put("AlertResponse", 7),
                       lambda: doc.call("Close") if doc is not None else None, lambda: app.call("Quit")):
            with suppress(Exception, KeyboardInterrupt):
                action()
        raise
    app.call("Quit")


def probe(create):
    """Return the installed Visio version or None if the probe fails."""
    try:
        app = create("Visio.Application")
        try:
            return app.get("Version")
        finally:
            app.call("Quit")
    except (ComError, OSError):
        return None


def main(argv, create=None) -> int:
    """Run detection or diagram creation and return the process exit code."""
    create = create_object if create is None else create
    stage = "arguments"
    try:
        detect, src, dest = parse(argv)
        if detect:
            version = probe(create)
            say(f"visio: installed (version {version})" if version else
                "visio: NOT installed - use SVG import or draw.io vsdx export instead")
            return 0
        if not src or not Path(src).is_file():
            say("InputJson not found", True)
            return 1
        if not probe(create):
            say("Visio is not installed on this machine.", True)
            return 1
        stage = src
        spec = read_spec(Path(src))
        stage = dest = dest or os.path.splitext(src)[0] + ".vsdx"
        build(create, dest, spec)
        say(f"wrote {dest} ({len(spec[1])} nodes, {len(spec[2])} edges)")
        say("This is a grid layout starting point. Rearrange in Visio before sharing.")
        return 0
    except KeyboardInterrupt:
        say(f"{stage}: interrupted", True)
        return 130
    except (ValueError, RecursionError, ComError, OSError) as exc:
        say(f"{stage}: {exc}", True)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
