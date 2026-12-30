#!/usr/bin/env python3
"""vault_guard.py run directly, with no shell wrapper around it (CLDDEV-360).

    python3 hooks/scripts/_test/test_vault_guard_entry.py

A launcher that is not vault-guard.sh runs `<python> -I vault_guard.py`, so the
wrapper's two policies that python can hold itself are asserted here: a check
that crashes stands down loudly with exit 0, never a bare exit 1, and the
violation text is UTF-8 whatever the console code page is. `-I` ignores the
wrapper's PYTHONUTF8=1, which is the point.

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


def run(scripts, home, path, content, raw=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OBSIDIAN", "PYTHON"))}
    env.update(HOME=str(home), USERPROFILE=str(home))
    payload = raw if raw is not None else json.dumps(
        {"tool_input": {"file_path": str(path), "content": content}}).encode("utf-8")
    done = subprocess.run(
        [sys.executable, "-I", "-X", "utf8=0", str(scripts / "vault_guard.py")],
        input=payload, env=env, capture_output=True, check=False, timeout=60)
    return done.returncode, done.stderr.decode("utf-8", errors="replace")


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
        planted = ('    nodes = data.get("nodes") or []\n',
                   '    raise RuntimeError("planted")\n')
        stood_down("a crash inside a check",
                   run(sandbox(base, "raises", planted), home, *good))
        broken = sandbox(base, "noimport")  # a copy; the sibling is what breaks
        (broken / "obsidian_common.py").write_text("raise ImportError('gone')\n", encoding="ascii")
        stood_down("a sibling module that cannot import", run(broken, home, *bad))

        copy = sandbox(base, "uncontained", planted, ("sys.exit(run())", "sys.exit(main())"))
        check("sabotage: without containment the crash is exit 1",
              run(copy, home, *good)[0] == 1)
        copy = sandbox(base, "swallow", ("        status = main()\n", "        status = 0\n"))
        check("sabotage: an entry that skips main() no longer blocks",
              run(copy, home, *bad)[0] == 0)
        copy = sandbox(base, "closed", planted, ("        status = 0  # stand down\n",
                                                 "        status = 2  # stand down\n"))
        check("sabotage: a fail-closed stand-down is visible", run(copy, home, *good)[0] == 2)
        copy = sandbox(base, "locale", ("    _utf8_output()\n", ""))
        rc, err = run(copy, home, *title)
        if os.name == "nt":
            check("sabotage: without the reconfigure the text is not UTF-8",
                  rc == 2 and "\u4e2d" not in err, (rc, err))
        else:
            print("NOTE: the reconfigure sabotage row needs a Windows code page; not run here")
    finally:
        shutil.rmtree(base, ignore_errors=True)


main()
print(f"RESULT: {CASES[0] - len(FAILURES)} passed, {len(FAILURES)} failed")
for failure in FAILURES:
    print("FAIL:", ascii(failure))
sys.exit(1 if FAILURES else 0)
