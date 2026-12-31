#!/usr/bin/env python3
"""vault_capture.py and bridge_status.py run directly, with no shell wrapper
(CLDDEV-360).

    python3 hooks/scripts/_test/test_bridge_capture_entry.py

A launcher that is not one of the wrappers runs `<python> -I <script>`, so the
input must be read as UTF-8 whatever the console code page is, and a failure
python can see (a payload of the wrong shape, a sibling module that cannot
import, a vault lookup that raises) must end in exit 0 and a message.

Sabotage rows mutate a throwaway COPY. HOME, the app-data folders, the temp
folder and the vault are all temporary; no real config or vault is read.
Exit 0 all passed, 1 a failure.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent
MODULES = ("vault_capture.py", "bridge_status.py", "obsidian_common.py")
FAILURES = []
CASES = [0]


def check(desc, ok, detail=""):
    CASES[0] += 1
    if not ok:
        FAILURES.append(f"{desc} {detail}")


class Box:
    """One temporary home, app-data, temp folder and vault."""

    def __init__(self, base, name, configured=True):
        root = base / name
        self.vault, self.home, self.tmp = root / "vault", root / "home", root / "tmp"
        config = self.home / ".claude" / "obsidian"
        for folder in (self.vault, config, self.tmp):
            folder.mkdir(parents=True)
        if configured:
            (config / "config.json").write_text(
                json.dumps({"vaultPath": str(self.vault)}), encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("OBSIDIAN", "PYTHON"))}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home),
                        APPDATA=str(self.home), LOCALAPPDATA=str(self.home),
                        XDG_CONFIG_HOME=str(self.home),
                        TEMP=str(self.tmp), TMP=str(self.tmp), TMPDIR=str(self.tmp))

    def run(self, args, raw=b""):
        done = subprocess.run(
            [sys.executable, "-I", "-X", "utf8=0", *args],
            input=raw, env=self.env, capture_output=True, check=False, timeout=60)
        return (done.returncode, done.stdout.decode("utf-8", errors="replace"),
                done.stderr.decode("utf-8", errors="replace"))

    def queue(self):
        return "".join(p.read_text(encoding="utf-8", errors="replace")
                       for p in sorted(self.vault.glob("inbox/pending-reflect*.md")))


def payload(**fields):
    return json.dumps(fields, ensure_ascii=False).encode("utf-8")


def sandbox(base, name, script, *edits):
    """A copy of the scripts with each (old, new) applied to one of them."""
    out = base / name
    out.mkdir()
    for module in MODULES:
        shutil.copy(SCRIPTS / module, out / module)
    text = (out / script).read_text(encoding="utf-8")
    for old, new in edits:
        check(f"{name}: the sabotage target exists", old in text, repr(old))
        text = text.replace(old, new)
    (out / script).write_text(text, encoding="utf-8", newline="\n")
    return out


# --- the rows; each returns (ok, detail) so a sabotaged copy can rerun it ---

NAME = "Jos\u00e9"


def row_capture_utf8(box, scripts):
    rc, _, err = box.run(
        [str(scripts / "vault_capture.py"), "session-end"],
        payload(session_id="s1", cwd=f"C:/Users/{NAME}/p",
                transcript_path=f"C:/Users/{NAME}/t.jsonl"))
    queued = box.queue()
    ok = rc == 0 and f"cwd=C:/Users/{NAME}/p" in queued and f"{NAME}/t.jsonl" in queued
    return ok, (rc, err, ascii(queued[-200:]))


def row_capture_bad_byte(box, scripts):
    rc, _, err = box.run([str(scripts / "vault_capture.py"), "session-end"],
                         b'{"session_id": "s2", "cwd": "a\xff"}')
    return rc == 0 and "session=s2 " in box.queue(), (rc, err)


def row_capture_trigger_argument(box, scripts):
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import vault_capture; "
            "vault_capture.main('pre-compact')")
    rc, _, err = box.run(["-c", code, str(scripts)], payload(session_id="s3"))
    return rc == 0 and "| pre-compact | session=s3 " in box.queue(), (rc, err)


def row_bridge_list(box, scripts):
    rc, out, err = box.run([str(scripts / "bridge_status.py")], b"[]")
    return rc == 0 and "Obsidian vault bridge (1 configured)" in out and not err, (rc, out, err)


def row_bridge_utf8(box, scripts):
    rc, _, err = box.run([str(scripts / "bridge_status.py")], payload(session_id=NAME))
    marks = [p.name for p in box.tmp.glob("obsidian-vault-bridge-status-*.claim")]
    ok = rc == 0 and f"obsidian-vault-bridge-status-{NAME}.claim" in marks
    return ok, (rc, err, ascii(marks))


def row_broken_module(script):
    def row(box, scripts):
        copy = sandbox(scripts.parent, f"broken-{script}-{box.vault.parent.name}", script)
        shutil.copy(scripts / script, copy / script)
        (copy / "obsidian_common.py").write_text("raise ImportError('gone')\n", encoding="ascii")
        rc, _, err = box.run([str(copy / script)], payload(session_id="s4"))
        return rc == 0 and "obsidian-vault" in err and "ImportError: gone" in err, (rc, err)
    return row


def row_lookup_raises(box, scripts):
    copy = sandbox(scripts.parent, f"lookup-{box.vault.parent.name}", "vault_capture.py")
    shutil.copy(scripts / "vault_capture.py", copy / "vault_capture.py")
    with (copy / "obsidian_common.py").open("a", encoding="utf-8") as fh:
        fh.write("\ndef writer_vault():\n    raise OSError('planted lookup')\n")
    rc, _, err = box.run([str(copy / "vault_capture.py"), "session-end"], payload(session_id="s5"))
    check_rc = box.run([str(copy / "vault_capture.py"), "--selftest"])[0]
    return rc == 0 and "not captured: OSError: planted lookup" in err and check_rc == 1, (rc, err)


ROWS = (
    ("a capture keeps non-ASCII paths", row_capture_utf8),
    ("a capture with an invalid byte is still queued", row_capture_bad_byte),
    ("main() takes the trigger as an argument", row_capture_trigger_argument),
    ("bridge status given a list still reports the vaults", row_bridge_list),
    ("bridge status reads its input as UTF-8", row_bridge_utf8),
    ("capture: a broken shared module is exit 0 and a message",
     row_broken_module("vault_capture.py")),
    ("bridge: a broken shared module is exit 0 and a message",
     row_broken_module("bridge_status.py")),
    ("capture: a vault lookup that raises is exit 0 and a message", row_lookup_raises),
)

# (row name, script, (old, new)...) - each removes one fix; the row must fail.
SABOTAGE = (
    ("a capture keeps non-ASCII paths", "vault_capture.py",
     ('sys.stdin.buffer.read().decode("utf-8", "replace")', "sys.stdin.read()")),
    ("a capture with an invalid byte is still queued", "vault_capture.py",
     ('decode("utf-8", "replace")', 'decode("utf-8")')),
    ("main() takes the trigger as an argument", "vault_capture.py",
     ("def main(trigger=None):", "def main():\n    trigger = None")),
    ("bridge status given a list still reports the vaults", "bridge_status.py",
     ("if not isinstance(payload, dict):", "if False:")),
    ("bridge status reads its input as UTF-8", "bridge_status.py",
     ('sys.stdin.buffer.read().decode("utf-8", "replace")', "sys.stdin.read()")),
    ("capture: a broken shared module is exit 0 and a message", "vault_capture.py",
     ("except Exception as _exc:  # reported by main()", "except ZeroDivisionError as _exc:")),
    ("bridge: a broken shared module is exit 0 and a message", "bridge_status.py",
     ("except Exception as _exc:  # reported by main()", "except ZeroDivisionError as _exc:")),
    ("capture: a vault lookup that raises is exit 0 and a message", "vault_capture.py",
     ("except Exception as e:  # the lookup", "except ZeroDivisionError as e:")),
)


def main():
    base = pathlib.Path(tempfile.mkdtemp())
    try:
        real = base / "real"
        real.mkdir()
        for module in MODULES:
            shutil.copy(SCRIPTS / module, real / module)
        rows = dict(ROWS)
        for number, (desc, row) in enumerate(ROWS):
            if row is row_capture_utf8 or row is row_bridge_utf8:
                if os.name != "nt":
                    print(f"NOTE: '{desc}' can only fail on a Windows code page")
            ok, detail = row(Box(base, f"row{number}"), real)
            check(desc, ok, detail)
        for number, (desc, script, edit) in enumerate(SABOTAGE):
            if os.name != "nt" and desc in ("a capture keeps non-ASCII paths",
                                            "bridge status reads its input as UTF-8"):
                continue
            copy = sandbox(base, f"sab{number}", script, edit)
            ok, detail = rows[desc](Box(base, f"sabbox{number}"), copy)
            check(f"sabotage must turn red: {desc}", not ok, detail)

        rc, _, err = Box(base, "novault", configured=False).run(
            [str(SCRIPTS / "vault_capture.py"), "--selftest"])
        check("selftest still exits 1 when no vault is found", rc == 1, (rc, err))
    finally:
        shutil.rmtree(base, ignore_errors=True)


main()
print(f"RESULT: {CASES[0] - len(FAILURES)} passed, {len(FAILURES)} failed")
for failure in FAILURES:
    print("FAIL:", ascii(failure))
sys.exit(1 if FAILURES else 0)
