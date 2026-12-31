#!/usr/bin/env python3
"""vault_guard.py run directly, with no shell wrapper around it (CLDDEV-360).

    python3 hooks/scripts/_test/test_vault_guard_entry.py

The policies python can hold without the launcher are asserted here: a check that
crashes stands down loudly with exit 0, never a bare exit 1; the violation text is
UTF-8 whatever the console code page is; and the payload is decoded as UTF-8
whatever PYTHONIOENCODING says. UTF-8 mode is off in every run, so the launcher's
`-X utf8` cannot be what makes a row pass.

Sabotage rows mutate a throwaway COPY. HOME, USERPROFILE and the vault are all
temporary; no real config or vault is read. Exit 0 all passed, 1 a failure.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent
FAILURES = []
CASES = [0]


def check(desc, ok, detail=""):
    CASES[0] += 1
    if not ok:
        FAILURES.append(f"{desc} {detail}")


def run_full(scripts, home, path, content, raw=None, also=()):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OBSIDIAN", "PYTHON"))}
    env.update(HOME=str(home), USERPROFILE=str(home))
    tool_input = {"file_path": str(path), "content": content}
    if also:
        tool_input["edits"] = [{"file_path": str(p)} for p in also]
    payload = raw if raw is not None else json.dumps(
        {"tool_input": tool_input}).encode("utf-8")
    done = subprocess.run(
        [sys.executable, "-I", "-X", "utf8=0", str(scripts / "vault_guard.py")],
        input=payload, env=env, capture_output=True, check=False, timeout=60)
    return (done.returncode, done.stdout.decode("utf-8", errors="replace"),
            done.stderr.decode("utf-8", errors="replace"))


def run(scripts, home, path, content, raw=None):
    rc, _, err = run_full(scripts, home, path, content, raw)
    return rc, err


def encoding_rows(base, vault):
    """The payload is decoded as UTF-8, and a byte that is not UTF-8 still blocks."""
    home = base / "ascii-home"
    config = home / ".claude" / "obsidian"
    config.mkdir(parents=True)
    (config / "config.json").write_text(json.dumps(
        {"vaultPath": str(vault), "guard": {"asciiOnly": True, "checkCanvas": False}}),
        encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OBSIDIAN", "PYTHON"))}
    # The wrong decoding a Windows console code page gives, made on any system.
    env.update(HOME=str(home), USERPROFILE=str(home), PYTHONIOENCODING="cp1252")

    def guard(scripts, name, content):
        path = vault / "wiki" / name
        path.write_bytes(content)
        payload = (b'{"tool_input": {"file_path": ' + json.dumps(str(path)).encode("utf-8")
                   + b', "content": "' + content + b'"}}')
        done = subprocess.run(
            [sys.executable, "-X", "utf8=0", str(scripts / "vault_guard.py")],
            input=payload, env=env, capture_output=True, check=False, timeout=60)
        return done.returncode, done.stderr.decode("utf-8", errors="replace")

    dash, invalid = b"a \xe2\x80\x94 b", b"bad \xff\xe2\x80\x94 x"
    rc, err = guard(SCRIPTS, "dash.md", dash)
    check("must block: an em dash, named correctly under a wrong PYTHONIOENCODING",
          rc == 2 and "U+2014" in err and "U+00E2" not in err, (rc, err))
    rc, err = guard(SCRIPTS, "invalid.md", invalid)
    check("must block: a byte that is not UTF-8, named with the em dash beside it",
          rc == 2 and "U+DCFF" in err and "U+2014" in err, (rc, err))

    decode = 'json.loads(raw.decode("utf-8", errors="surrogateescape"))'
    copy = sandbox(base, "sab-stdin", ("raw = sys.stdin.buffer.read()", "pass"),
                   (decode, "json.load(sys.stdin)"))
    rc, err = guard(copy, "dash.md", dash)
    check("sabotage: a decode by locale names the wrong character", "U+2014" not in err, (rc, err))
    copy = sandbox(base, "sab-strict", (decode, 'json.loads(raw.decode("utf-8"))'))
    rc, err = guard(copy, "invalid.md", invalid)
    check("sabotage: a strict decode allows the byte, and says NOT checked",
          rc == 0 and "NOT checked" in err, (rc, err))


def warning(out):
    """The systemMessage of the one JSON object on stdout, or "" if not that."""
    try:
        return json.loads(out).get("systemMessage", "")
    except (ValueError, AttributeError):
        return ""


# Valid JSON, wrong shape for a canvas: each crashed the check before D7.
WRONG_SHAPES = (
    "[]", '"x"', '{"nodes":5}', '{"nodes":[1]}', '{"edges":[1]}', '{"edges":{"a":1}}',
    '{"nodes":[{"id":["a"]}]}', '{"nodes":[{"id":{}}]}',
    '{"nodes":[{"id":"a"}],"edges":[{"id":"e","fromNode":["a"]}]}',
    '{"nodes":[{"id":"a","type":"file","file":7}]}',
)

SHAPE = "CANVAS HAS THE WRONG SHAPE"


def new_rows(base, home, note):
    """D6 and D7: wrong-shape canvases, one crash per file, systemMessage."""
    good = note("good2.canvas", '{"nodes":[],"edges":[]}')
    bad = note("bad2.canvas", "{not json")
    boom = note("boom.canvas", '{"nodes":[],"edges":[],"x":"boom"}')
    hint = note("hint.canvas", '{"nodes":[{"id":"f","type":"file","file":"no.md"}]}')
    for number, text in enumerate(WRONG_SHAPES):
        rc, err = run(SCRIPTS, home, *note(f"shape{number}.canvas", text))
        check(f"must block: wrong shape {text}",
              rc == 2 and SHAPE in err and "NOT checked" not in err, (rc, err))
    rc, err = run(SCRIPTS, home, *note("num.canvas", '{"nodes":[{"id":1},{"id":1}]}'))
    check("must block: duplicate numeric ids", rc == 2 and "duplicate node ids: 1" in err, (rc, err))
    rc, out, err = run_full(SCRIPTS, home, *note("empty.canvas", "{}"))
    check("must allow: an empty object", rc == 0 and SHAPE not in err, (rc, out, err))
    rc, out, err = run_full(SCRIPTS, home, *note("quiet.base", "x: 1"))
    check("nothing to say prints nothing", rc == 0 and not out and not err, (rc, out, err))

    boom_at = ('    nodes = _objects(data, "nodes", issues)\n',
               '    if "boom" in text:\n        raise RuntimeError("planted")\n'
               '    nodes = _objects(data, "nodes", issues)\n')
    crashing = sandbox(base, "onecrash", boom_at)

    def two(scripts):
        rc, _, err = run_full(scripts, home, *boom, also=[bad[0]])
        return (rc == 2 and "DOES NOT PARSE" in err and "NOT checked" in err
                and "boom.canvas" in err), (rc, err)

    def one(scripts):
        rc, out, err = run_full(scripts, home, *boom)
        return (rc == 0 and "NOT checked" in warning(out) and "boom.canvas" in warning(out)
                and "NOT checked" in err), (rc, out, err)

    def both_outputs(scripts):
        rc, out, _ = run_full(scripts, home, *boom, also=[hint[0]])
        return (rc == 0 and "NOT checked" in warning(out)
                and "additionalContext" in out), (rc, out)

    def shape(scripts):
        rc, err = run(scripts, home, *note("list.canvas", "[]"))
        return rc == 2 and SHAPE in err, (rc, err)

    def unparsed(scripts):
        rc, out, _ = run_full(scripts, home, good[0], "", raw=b"")
        return rc == 0 and "NOT checked" in warning(out), (rc, out)

    for desc, row in (("a crashing file does not hide a bad one", two),
                      ("a crashing file is reported in systemMessage", one),
                      ("systemMessage and advice are one JSON object", both_outputs)):
        check(desc, *row(crashing))
    check("an empty payload says so in systemMessage", *unparsed(SCRIPTS))

    for name, row, edits in (
            ("sab-perfile", two, (boom_at, ("except Exception:  # one file",
                                            "except ZeroDivisionError:"))),
            ("sab-message", one, (boom_at, ('out["systemMessage"] = warning', "pass"))),
            ("sab-shape", shape, (("if not isinstance(data, dict):", "if False:"),)),
            ("sab-standdown", unparsed,
             (('print(json.dumps({"systemMessage": message}))', "pass"),))):
        ok, detail = row(sandbox(base, name, *edits))
        check(f"{name}: the row turns red", not ok, detail)

    outer = ("    added = written_text(payload)\n", '    raise RuntimeError("outer")\n')
    rc, out, _ = run_full(sandbox(base, "outer", outer), home, *good)
    check("a crash outside a file says so in systemMessage",
          rc == 0 and "NOT checked" in warning(out), (rc, out))


def sandbox(base, name, *edits):
    """A copy of the scripts with each (old, new) applied to vault_guard.py."""
    out = base / name
    out.mkdir()
    for module in ("vault_guard.py", "obsidian_common.py"):
        shutil.copy(SCRIPTS / module, out / module)
    text = (out / "vault_guard.py").read_text(encoding="utf-8")
    for old, new in edits:
        check(f"{name}: the sabotage target exists", old in text, repr(old))
        text = text.replace(old, new)
    (out / "vault_guard.py").write_text(text, encoding="utf-8", newline="\n")
    return out


def main():
    base = pathlib.Path(tempfile.mkdtemp())
    try:
        vault, home = base / "vault", base / "home"
        (vault / "wiki").mkdir(parents=True)
        config = home / ".claude" / "obsidian"
        config.mkdir(parents=True)
        (config / "config.json").write_text(json.dumps(
            {"vaultPath": str(vault),
             "guard": {"asciiOnly": False, "requireFrontmatter": True}}), encoding="utf-8")

        def note(name, text):
            path = vault / "wiki" / name
            path.write_text(text, encoding="utf-8")
            return path, text

        bad = note("bad.canvas", "{not json")
        good = note("good.canvas", '{"nodes":[],"edges":[]}')
        # A title naming a character outside every Windows ANSI code page.
        title = note("t.md", "---\ntype: x\ntitle: \u4e2d\ncreated: 2020-01-01\n"
                             "updated: 2020-01-01\nstatus: a\ntags: [a]\n---\nbody\n")

        rc, err = run(SCRIPTS, home, *bad)
        check("must block: a canvas that does not parse", rc == 2 and "DOES NOT PARSE" in err,
              (rc, err))
        rc, err = run(SCRIPTS, home, *title)
        check("must block: a title mismatch", rc == 2, (rc, err))
        check("the violation text is UTF-8 without PYTHONUTF8", "\u4e2d" in err, repr(err))
        rc, err = run(SCRIPTS, home, *good)
        check("must allow: a well-formed canvas, silently", rc == 0 and not err, (rc, err))
        rc, err = run(SCRIPTS, home, base / "outside.canvas", "{")
        check("must allow: a path outside the vault", rc == 0 and not err, (rc, err))

        def stood_down(desc, result):
            rc, err = result
            check(f"{desc}: exit 0, not a bare crash status", rc == 0, (rc, err))
            check(f"{desc}: says the write went unchecked",
                  "did not complete the check" in err and "NOT checked" in err, repr(err))
            check(f"{desc}: keeps the traceback", "Traceback" in err, repr(err))

        # A copy whose canvas check raises, run on an otherwise clean canvas.
        planted = ('    nodes = _objects(data, "nodes", issues)\n',
                   '    raise RuntimeError("planted")\n')
        stood_down("a crash inside a check",
                   run(sandbox(base, "raises", planted), home, *good))
        broken = sandbox(base, "noimport")  # a copy; the sibling is what breaks
        (broken / "obsidian_common.py").write_text("raise ImportError('gone')\n", encoding="ascii")
        stood_down("a sibling module that cannot import", run(broken, home, *bad))

        # A crash inside one file is now contained there, so the two rows about
        # the outer stand-down plant theirs outside the per-file checks.
        outer = ("    added = written_text(payload)\n", '    raise RuntimeError("planted")\n')
        stood_down("a crash outside the per-file checks",
                   run(sandbox(base, "raises-outer", outer), home, *good))
        copy = sandbox(base, "uncontained", outer, ("sys.exit(run())", "sys.exit(main())"))
        check("sabotage: without containment the crash is exit 1",
              run(copy, home, *good)[0] == 1)
        copy = sandbox(base, "swallow", ("        status = main()\n", "        status = 0\n"))
        check("sabotage: an entry that skips main() no longer blocks",
              run(copy, home, *bad)[0] == 0)
        copy = sandbox(base, "closed", outer, ("        status = 0  # stand down\n",
                                               "        status = 2  # stand down\n"))
        check("sabotage: a fail-closed stand-down is visible", run(copy, home, *good)[0] == 2)
        copy = sandbox(base, "locale", ("    _utf8_output()\n", ""))
        rc, err = run(copy, home, *title)
        if os.name == "nt":
            check("sabotage: without the reconfigure the text is not UTF-8",
                  rc == 2 and "\u4e2d" not in err, (rc, err))
        else:
            print("NOTE: the reconfigure sabotage row needs a Windows code page; not run here")
        new_rows(base, home, note)
        encoding_rows(base, vault)
    finally:
        shutil.rmtree(base, ignore_errors=True)


main()
print(f"RESULT: {CASES[0] - len(FAILURES)} passed, {len(FAILURES)} failed")
for failure in FAILURES:
    print("FAIL:", ascii(failure))
sys.exit(1 if FAILURES else 0)
