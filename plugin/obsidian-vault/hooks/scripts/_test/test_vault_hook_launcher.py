#!/usr/bin/env python3
"""vault-hook.sh and vault_hook.py, the one way in for all four vault hooks (CLDDEV-360).

    python3 hooks/scripts/_test/test_vault_hook_launcher.py

Runs the launcher the way hooks.json does, against stand-in Pythons on a PATH
that holds nothing else, so the machine's own never rescues a row. The stand-ins
are `#!/bin/sh` scripts, not links: a linked helper cannot load its libraries on
some Windows machines, which is why the shell suites this file replaces failed
there. The Windows Store stub is modelled from its documented behaviour.

Each sabotage row undoes one rule in a throwaway COPY and must turn its row red.
HOME, the temp folder and the vault are all temporary. Runs on Linux, macOS (bash
3.2) and Windows (Git Bash). Exit 0 all passed, 1 a failure.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent
MODULES = ("vault-hook.sh", "vault_hook.py", "vault_guard.py", "vault_capture.py",
           "bridge_status.py", "obsidian_common.py")
EVENTS = ("session-start", "post-tool-use", "session-end", "pre-compact")
WINDOWS = os.name == "nt"
PYTHON = pathlib.Path(os.path.realpath(sys.executable)).as_posix()
NAME = "Jos\u00e9"
FAILURES = []
CASES = [0]


def find_bash():
    """Git Bash on Windows: the `bash` on PATH there may be the WSL starter."""
    if not WINDOWS:
        return shutil.which("bash")
    git = shutil.which("git")
    for parent in pathlib.Path(git).resolve().parents if git else ():
        for tail in ("usr/bin/bash.exe", "bin/bash.exe"):
            if (parent / tail).is_file():
                return str(parent / tail)
    return None


BASH = find_bash()


def check(desc, ok, detail=""):
    CASES[0] += 1
    if not ok:
        FAILURES.append(f"{desc} {detail}")


# ------------------------------------------------------------ stand-in Pythons

REAL = f'exec "{PYTHON}" "$@"'
STORE = 'echo "Python was not found; run without arguments to install"\nexit 9009'
SILENT = "exit 0"
LIAR = "echo /opt/no-such-dir/python3"
SWALLOW = "/bin/cat > /dev/null\nexit 0"


def ghost(executable):
    """Answers the probe properly, but will not run the hook itself."""
    return ('case "$*" in *vault_hook.py*) exit 7 ;; esac\n'
            f"printf '%s' 'vault-hook-python:3:12:cpython:{executable}'")


class Box:
    """One temporary home, temp folder, vault and set of stand-in Pythons."""

    def __init__(self, base, configured=True, **guard):
        self.root = pathlib.Path(tempfile.mkdtemp(dir=base))
        self.vault, self.home, self.tmp, self.project = (
            self.root / name for name in ("vault", "home", "tmp", "project"))
        config = self.home / ".claude" / "obsidian"
        for folder in (self.vault, config, self.tmp, self.project):
            folder.mkdir(parents=True)
        if configured:
            (config / "config.json").write_text(json.dumps(
                {"vaultPath": str(self.vault), "guard": guard}), encoding="utf-8")
        self.count = 0
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("OBSIDIAN", "PYTHON", "MSYS")) and k != "BASH_ENV"}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home),
                        APPDATA=str(self.home), LOCALAPPDATA=str(self.home),
                        XDG_CONFIG_HOME=str(self.home),
                        TEMP=str(self.tmp), TMP=str(self.tmp), TMPDIR=str(self.tmp))

    def stub(self, body, name="python3", folder=None):
        self.count += 1
        out = self.root / f"bin{self.count}" / (folder or "")
        out.mkdir(parents=True)
        path = out / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="\n")
        path.chmod(0o755)
        return path

    def run(self, scripts, event, raw=b"{}", pythons=(REAL,), **env):
        """`pythons`: stand-in bodies for python3, or paths of stubs already made."""
        stubs = [p if isinstance(p, pathlib.Path) else self.stub(p) for p in pythons]
        folders = [str(p.parent) for p in stubs] or [str(self.root)]
        if WINDOWS:  # taskkill
            folders.append(os.path.join(os.environ["SYSTEMROOT"], "System32"))
        done = subprocess.run(
            [BASH, (scripts / "vault-hook.sh").as_posix(), event], input=raw,
            cwd=self.project, env=dict(self.env, PATH=os.pathsep.join(folders), **env),
            capture_output=True, check=False, timeout=60)
        return (done.returncode, done.stdout.decode("utf-8", errors="replace"),
                done.stderr.decode("utf-8", errors="replace"))

    def write(self, name, content):
        """A file in the vault, and the payload of the edit that wrote it."""
        path = self.vault / name
        path.write_text(content, encoding="utf-8")
        return json.dumps({"tool_input": {"file_path": str(path), "content": content}},
                          ensure_ascii=False).encode("utf-8")

    def bad(self):
        return self.write("bad.canvas", "{not json")

    def good(self):
        return self.write("good.md", "---\ntype: x\ntitle: good\ncreated: 2020-01-01\n"
                          "updated: 2020-01-01\nstatus: a\ntags: [a]\n---\nSee [[bad]].\n")

    def queue(self):
        return "".join(p.read_text(encoding="utf-8", errors="replace")
                       for p in sorted(self.vault.glob("inbox/pending-reflect*.md")))


def session(**fields):
    return json.dumps(fields, ensure_ascii=False).encode("utf-8")


def message(out):
    """The systemMessage of the one JSON object on stdout, or "" if not that."""
    try:
        return json.loads(out).get("systemMessage", "")
    except (ValueError, AttributeError):
        return ""


def blocked(result):
    return result[0] == 2 and "DOES NOT PARSE" in result[2]


def quiet(result):
    return result == (0, "", "")


def copy_scripts(base, script="vault-hook.sh", edits=(), folder="copy"):
    out = pathlib.Path(tempfile.mkdtemp(dir=base)) / folder
    out.mkdir()
    for module in MODULES:
        shutil.copy(SCRIPTS / module, out / module)
    text = (out / script).read_text(encoding="utf-8")
    for old, new in edits:
        check(f"the sabotage target exists once in {script}", text.count(old) == 1, repr(old))
        text = text.replace(old, new)
    (out / script).write_text(text, encoding="utf-8", newline="\n")
    return out


def all_of(results):
    """(every row ok, the ones that were not)."""
    wrong = [(name, detail) for name, ok, detail in results if not ok]
    return not wrong, wrong


# ------------------------------- the rows: each takes (base, scripts) -> (ok, detail)

def row_blocks(base, scripts):
    box = Box(base)
    got = box.run(scripts, "post-tool-use", box.bad())
    return blocked(got) and "vault-hook.sh" not in got[2], got


def row_allows(base, scripts):
    box = Box(base)
    got = box.run(scripts, "post-tool-use", box.good())
    return quiet(got), got


def row_no_pathconv(base, scripts):
    """P1: with MSYS path rewriting off every edit used to be a violation."""
    box = Box(base)
    off = {"MSYS_NO_PATHCONV": "1"}
    clean = box.run(scripts, "post-tool-use", box.good(), **off)
    bad = box.run(scripts, "post-tool-use", box.bad(), **off)
    compact = box.run(scripts, "pre-compact", session(session_id="s1"), **off)
    start = box.run(scripts, "session-start", session(session_id="s1"), **off)
    return all_of((("clean", quiet(clean), clean), ("bad", blocked(bad), bad),
                   ("pre-compact", quiet(compact) and "session=s1 " in box.queue(), compact),
                   ("session-start", start[0] == 0 and "1 configured" in start[1], start)))


def row_no_vault_is_silent(base, scripts):
    box = Box(base, configured=False)
    return all_of((event, quiet(got), got) for event, got in (
        (event, box.run(scripts, event, session(session_id="s1", tool_input={})))
        for event in EVENTS))


def row_captures(base, scripts):
    box = Box(base)
    results = []
    for event in ("session-end", "pre-compact"):
        got = box.run(scripts, event, session(session_id=event, cwd=f"/u/{NAME}/p"))
        results.append((event, quiet(got) and f"| {event} | session={event} | cwd=/u/{NAME}/p"
                        in box.queue(), (got, ascii(box.queue()))))
    return all_of(results)


def row_reports_bridge(base, scripts):
    box = Box(base)
    got = box.run(scripts, "session-start", session(session_id="s1"))
    return (got[0] == 0 and not got[2]
            and "Obsidian vault bridge (1 configured)" in json.loads(got[1] or "{}").get(
                "hookSpecificOutput", {}).get("additionalContext", "")), got


def row_any_exit_code(base, scripts):
    """The only python3 ends the same way whatever it is asked."""
    box = Box(base)
    results = []
    for body in ("exit 0", "exit 1", "exit 2", "exit 49", "exit 126", "exit 127", "kill -9 $$"):
        for event in EVENTS:
            got = box.run(scripts, event, box.bad(), (body,))
            results.append((f"{event}: {body}", got[0] == 0
                            and "no candidate is a usable interpreter" in got[2]
                            and "no python3/python/py" not in got[2], got))
    return all_of(results)


def row_proven_but_not_finished(base, scripts):
    """Passes the probe, then does not run the hook to its end."""
    box = Box(base)
    results = []
    for code in (0, 1, 2, 126):
        useless = box.stub(f"exit {code}", "not-an-interpreter")
        for event in EVENTS:
            got = box.run(scripts, event, box.bad(), (ghost(useless.as_posix()),))
            ok = got[0] == 0 and f"did not finish the hook (exit {code})" in got[2]
            if event == "post-tool-use":
                ok = ok and "NOT checked" in message(got[1])
            results.append((f"{event}: exit {code}", ok, got))
    return all_of(results)


def row_missing_entry(base, scripts):
    box = Box(base)
    gone = pathlib.Path(tempfile.mkdtemp(dir=base))
    shutil.copy(scripts / "vault-hook.sh", gone / "vault-hook.sh")
    return all_of((event, got[0] == 0 and "did not finish the hook" in got[2], got)
                  for event, got in ((event, box.run(gone, event, box.bad()))
                                     for event in EVENTS))


def row_only_the_guard_blocks(base, scripts):
    """An entry file answering 91 or 2 for every event."""
    box = Box(base)
    copy = pathlib.Path(tempfile.mkdtemp(dir=base))
    shutil.copy(scripts / "vault-hook.sh", copy / "vault-hook.sh")
    results = []
    for code in (91, 2):
        (copy / "vault_hook.py").write_text(f"import sys\nsys.exit({code})\n", encoding="ascii")
        for event in EVENTS:
            got = box.run(copy, event)
            want = 2 if (code, event) == (91, "post-tool-use") else 0
            results.append((f"{event}: {code}", got[0] == want
                            and (want == 2 or "did not finish" in got[2]), got))
    return all_of(results)


def row_stub_ahead(base, scripts):
    """The real Python behind a stub is used, further down PATH or by another name."""
    box = Box(base)
    results = []
    for label, stub in (("store", STORE), ("silent", SILENT), ("liar", LIAR)):
        for name in ("python3", "python", "py"):
            got = box.run(scripts, "post-tool-use", box.bad(), (stub, box.stub(REAL, name)))
            results.append((f"{label}, then {name}", blocked(got), got))
    hint = box.write("hint.canvas", '{"nodes":[{"id":"f","type":"file","file":"no.md"}]}')
    got = box.run(scripts, "post-tool-use", hint, (STORE, REAL))
    results.append(("what the stub printed is not mixed into the hook's JSON",
                    got[0] == 0 and "additionalContext" in got[1]
                    and got[1].startswith("{") and bool(json.loads(got[1])), got))
    return all_of(results)


def row_input_swallowed(base, scripts):
    """The first try used up the input: said to be unchecked, never clean."""
    box = Box(base)
    guard = box.run(scripts, "post-tool-use", box.bad(), (SWALLOW, REAL))
    capture = box.run(scripts, "session-end", session(session_id="s1"), (SWALLOW, REAL))
    return all_of((("guard", guard[0] == 0 and "NOT checked" in guard[2]
                    and "NOT checked" in message(guard[1]), guard),
                   ("capture", capture[0] == 0 and "not captured" in capture[2], capture)))


def row_windowsapps(base, scripts):
    """Where a working Python is installed never decides."""
    box = Box(base)
    store = "WindowsApps/PythonSoftwareFoundation.Python.3.x_hash"
    alias = box.stub(REAL, folder="WindowsApps")
    direct = box.run(scripts, "post-tool-use", box.bad(), (alias,))
    target = box.stub(REAL, "python.exe" if WINDOWS else "python3.12", store)
    if WINDOWS:  # a script cannot be named .exe there
        target = target.rename(target.with_name("python"))
    named = box.run(scripts, "post-tool-use", box.bad(),
                    (box.stub(ghost(target.as_posix()), folder="WindowsApps"),))
    return all_of((("alias", blocked(direct), direct), ("resolved", blocked(named), named)))


def row_no_python(base, scripts):
    box = Box(base)
    results = []
    for label, pythons, want, other in (
            ("none", (), "no python3/python/py interpreter found on PATH", "usable interpreter"),
            ("stub", (STORE,), "no candidate is a usable interpreter", "interpreter found on")):
        for event in EVENTS:
            got = box.run(scripts, event, box.bad(), pythons)
            ok = got[0] == 0 and want in got[2] and other not in got[2]
            if event == "session-start":
                ok = ok and want in message(got[1]) and "3.8 or later" in message(got[1])
            else:
                ok = ok and not got[1]
            results.append((f"{label}: {event}", ok, got))
    return all_of(results)


def row_isolated(base, scripts):
    """Neither the project folder nor PYTHONPATH supplies a module."""
    box = Box(base)
    marker = box.root / "marker"
    for name in ("json", "traceback", "linecache"):
        (box.project / f"{name}.py").write_text(
            f"open({str(marker)!r}, 'a').write('{name} ')\n", encoding="utf-8")
    results = []
    for event in EVENTS:
        got = box.run(scripts, event, session(session_id="s1"), PYTHONPATH=str(box.project))
        results.append((event, got[0] == 0 and not marker.exists(), got))
    return all_of(results)


def row_contained(base, scripts):
    """A module that cannot load is reported once and never blocks."""
    box = Box(base)
    results = []
    for event, module in zip(EVENTS, ("bridge_status", "vault_guard", "vault_capture",
                                      "vault_capture")):
        copy = pathlib.Path(tempfile.mkdtemp(dir=base))
        for name in MODULES:
            shutil.copy(scripts / name, copy / name)
        (copy / f"{module}.py").write_text("raise RuntimeError('planted')\n", encoding="ascii")
        got = box.run(copy, event, box.bad())
        ok = got[0] == 0 and "RuntimeError: planted" in got[2] and got[2].count("Traceback") == 1
        if event == "post-tool-use":
            ok = ok and "NOT checked" in message(got[1])
        results.append((event, ok, got))
    return all_of(results)


def row_utf8(base, scripts):
    """The right character is named under a hostile PYTHONIOENCODING."""
    box = Box(base, asciiOnly=True, checkCanvas=False)
    got = box.run(scripts, "post-tool-use", box.write("note.md", "a \u2014 b\n"),
                  PYTHONIOENCODING="cp1252")
    return got[0] == 2 and "U+2014" in got[2] and "U+00E2" not in got[2], got


# Sourced by the launcher's bash through BASH_ENV: records every kill, and can
# make a timed-out `read -t` answer 1, as bash 3.2 does.
KILL_SPY = ('kill() { printf "kill %s\\n" "$*" >> "$KILL_LOG"; builtin kill "$@"; }\n'
            'taskkill() { printf "taskkill %s\\n" "$*" >> "$KILL_LOG"; command taskkill "$@"; }\n')
READ_32 = 'read() { builtin read "$@"; local s=$?; [ "$s" -gt 128 ] && return 1; return "$s"; }\n'


def spied(box, prelude):
    spy, log = box.root / "spy.sh", box.root / "kill.log"
    spy.write_text(prelude, encoding="ascii", newline="\n")
    log.write_text("", encoding="ascii")
    return log, {"BASH_ENV": spy.as_posix(), "KILL_LOG": log.as_posix()}


def row_no_kill(base, scripts):
    """P8: nothing is signalled when every process finished by itself."""
    box = Box(base)
    log, env = spied(box, KILL_SPY)
    results = []
    for event in EVENTS:
        got = box.run(scripts, event, session(session_id="s1", tool_input={}), (STORE, REAL), **env)
        time.sleep(0.5)  # the watchdog may outlive the launcher by a moment
        sent = log.read_text(encoding="ascii")
        results.append((event, got[0] == 0 and not sent, (got, sent)))
    return all_of(results)


def hung(box, seconds):
    """A Python whose child would write a marker after `seconds`."""
    marker = box.root / "survived"
    code = f"import time; time.sleep({seconds}); open(r'{marker.as_posix()}', 'w').close()"
    return marker, f'"{PYTHON}" -c "{code}" &\nwait'


def row_hang(base, scripts, event="post-tool-use", limit=15, prelude=KILL_SPY + READ_32):
    """The next Python answers in time, and the hung one's child is ended."""
    box = Box(base)
    log, env = spied(box, prelude)
    marker, stub = hung(box, 11)
    raw = box.bad() if event == "post-tool-use" else session(session_id="s1")
    began = time.monotonic()
    got = box.run(scripts, event, raw, (stub, REAL), **env)
    took = time.monotonic() - began
    ok = blocked(got) if event == "post-tool-use" else "1 configured" in got[1]
    time.sleep(max(0.0, took + 12 - (time.monotonic() - began)))
    return (ok and took < limit and not marker.exists()
            and "kill" in log.read_text(encoding="ascii")), (got, took, marker.exists())


def row_hang_session_start(base, scripts):
    return row_hang(base, scripts, "session-start", 10, KILL_SPY)


def row_leftover_child(base, scripts):
    """A child left holding the output does not keep the hook waiting."""
    box = Box(base)
    stub = f'"{PYTHON}" -c "import time; time.sleep(12)" < /dev/null 2> /dev/null &\n' + REAL
    began = time.monotonic()
    got = box.run(scripts, "session-start", session(session_id="s1"), (stub,))
    took = time.monotonic() - began
    return "1 configured" in got[1] and took < 10, (got, took)


ROWS = {
    "a bad canvas blocks": row_blocks,
    "a clean edit is allowed, silently": row_allows,
    "P1: MSYS_NO_PATHCONV=1 changes nothing": row_no_pathconv,
    "no vault configured: silent": row_no_vault_is_silent,
    "both capture events queue under their own name": row_captures,
    "bridge status is reported": row_reports_bridge,
    "a Python that ends with any code never blocks": row_any_exit_code,
    "a proven Python that does not finish never blocks": row_proven_but_not_finished,
    "a missing vault_hook.py never blocks": row_missing_entry,
    "only a guard violation gives exit 2": row_only_the_guard_blocks,
    "a stub ahead of a real Python": row_stub_ahead,
    "a stub that swallows the input": row_input_swallowed,
    "a Python under WindowsApps": row_windowsapps,
    "no usable Python": row_no_python,
    "nothing is imported from the project": row_isolated,
    "a module that fails is contained": row_contained,
    "input and output are UTF-8": row_utf8,
    "P8: no kill after a normal finish": row_no_kill,
    "a hung Python, post-tool-use": row_hang,
    "a hung Python, session-start": row_hang_session_start,
    "a leftover child does not hold the hook": row_leftover_child,
}

# (rule undone, row that must turn red, old, new)
SABOTAGE = (
    ("plain 0 counts as proof", "a stub ahead of a real Python",
     'if [ "$status" -eq 90 ]; then', 'if [ "$status" -eq 90 ] || [ "$status" -eq 0 ]; then'),
    ("2 is passed through", "a missing vault_hook.py never blocks",
     '  if [ "$status" -eq 91 ]', '  [ "$status" -ne 2 ] || exit 2\n  if [ "$status" -eq 91 ]'),
    ("91 becomes 0", "a bad canvas blocks", "    exit 2\n", "    exit 0\n"),
    ("no second attempt", "a stub ahead of a real Python",
     'if ! _vault_hook_resolve_python "$SEARCH"; then', "if true; then"),
    ("no isolated mode", "nothing is imported from the project",
     '"$2" -I -X utf8', '"$2" -X utf8'),
    ("any event may block", "only a guard violation gives exit 2",
     '[ "$status" -eq 91 ] && [ "$EVENT" = post-tool-use ]', '[ "$status" -eq 91 ]'),
    ("the watchdog always kills", "P8: no kill after a normal finish",
     '      [ "$line" = "done" ] && exit 0\n', ""),
    ("no systemMessage without Python", "no usable Python",
     '  if [ "$EVENT" = session-start ]; then\n', "  if false; then\n"),
    ("a stub's output reaches the hook's", "a stub ahead of a real Python",
     '  return "$status"\n}\n\n# The fast', '  printf \'%s\\n\' "$out"\n  return "$status"\n}\n\n# The fast'),
)
WINDOWS_SABOTAGE = (
    ("the folder stays in MSYS form", "P1: MSYS_NO_PATHCONV=1 changes nothing",
     "{ pwd -W 2>/dev/null || pwd; }", "pwd"),
)


def registration():
    """hooks.json names files that exist, with the four events unchanged."""
    hooks = json.loads((SCRIPTS.parent / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    want = {"SessionStart": ("session-start", 10), "PostToolUse": ("post-tool-use", 15),
            "SessionEnd": ("session-end", 15), "PreCompact": ("pre-compact", 15)}
    check("hooks.json registers exactly the four events", set(hooks) == set(want), set(hooks))
    for event, (name, timeout) in want.items():
        groups = hooks.get(event) or [{}]
        entry = {"type": "command", "timeout": timeout,
                 "command": f'bash "${{CLAUDE_PLUGIN_ROOT}}/hooks/scripts/vault-hook.sh" {name}'}
        check(f"hooks.json: {event}",
              len(groups) == 1 and groups[0].get("hooks") == [entry], groups)
    check("hooks.json: the guard's matcher",
          hooks["PostToolUse"][0].get("matcher") == "Edit|Write|MultiEdit")
    check("the launcher is the only shell script",
          [p.name for p in SCRIPTS.glob("*.sh")] == ["vault-hook.sh"])


def unsupported():
    """An old Python is turned away before it reads the hook's input."""
    code = ("import sys, runpy; m = runpy.run_path(sys.argv[1])['main']; "
            "sys.version_info = (3, 7); r = m(['x', 'post-tool-use']); "
            "print(r, len(sys.stdin.read()))")
    done = subprocess.run([sys.executable, "-I", "-c", code, str(SCRIPTS / "vault_hook.py")],
                          input="abc", capture_output=True, text=True, check=False, timeout=60)
    check("Python 3.7 is turned away with its input unread", done.stdout.split() == ["92", "3"],
          (done.stdout, done.stderr))


def main():
    if not BASH:
        FAILURES.append("no bash found - the launcher was not tested")
        return
    base = pathlib.Path(tempfile.mkdtemp())
    try:
        # A folder with a space, as a user profile often has.
        scripts = copy_scripts(base, folder="with space")
        for desc, row in ROWS.items():
            check(desc, *row(base, scripts))
        for rule, desc, old, new in SABOTAGE + (WINDOWS_SABOTAGE if WINDOWS else ()):
            ok, _ = ROWS[desc](base, copy_scripts(base, edits=((old, new),)))
            check(f"sabotage must turn red: {rule}", not ok)
        registration()
        unsupported()
    finally:
        shutil.rmtree(base, ignore_errors=True)


main()
print(f"RESULT: {CASES[0] - len(FAILURES)} passed, {len(FAILURES)} failed")
for failure in FAILURES:
    print("FAIL:", ascii(failure))
sys.exit(1 if FAILURES else 0)
