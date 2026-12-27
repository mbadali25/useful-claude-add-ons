#!/usr/bin/env python3
"""Write the sha256 digests that the localgpu and gizmoduck bootstraps check before they run.

bootstrap.sh and bootstrap.ps1 run the bootstrap.py they find only if it has the digest written
in them, so that a launcher that takes another folder for its own runs nothing from there.
bootstrap.py does the same for what it installs or runs from its folder (`RELEASED`).

Run this after a change to any of those files: python3 scripts/bootstrap-digests.py
With --check it writes nothing and exits 1 when a digest is out of date; the suite
scripts/_test/bootstrap-port.py runs that. A new version number alone changes no digest.
"""
import hashlib
import pathlib
import re
import sys

PLUGINS = pathlib.Path(__file__).resolve().parents[1] / "plugin"
HEX = "[0-9a-f]{64}"


def digest(data):
    """As the launchers and both bootstrap.py files compute it: with LF line endings, whatever
    the checkout has."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def localgpu_files():
    """{name: digest} of what pip installs from the plugin's folder."""
    root = PLUGINS / "localgpu"
    files = [root / "pyproject.toml", root / "mcp/requirements.txt",
             *root.glob("cli/*.py"), *root.glob("mcp/*.py")]
    found = {}
    for path in files:
        data = path.read_bytes().replace(b"\r\n", b"\n")
        if path.name == "pyproject.toml":   # as in localgpu's bootstrap.py
            data = re.sub(rb'(?m)^version = "[\w.+-]*"$', b'version = ""', data, count=1)
        found[path.relative_to(root).as_posix()] = digest(data)
    return found


def updated(text, pattern, value, name):
    text, count = re.subn(pattern, lambda _match: value, text, flags=re.DOTALL)
    if count != 1:
        raise SystemExit(f"bootstrap-digests: {name} has {count} places for a digest, not 1")
    return text


def main():
    checking = sys.argv[1:] == ["--check"]
    if sys.argv[1:] and not checking:
        raise SystemExit("usage: bootstrap-digests.py [--check]")
    rows = "".join(f'    "{name}":\n        "{value}",\n'
                   for name, value in sorted(localgpu_files().items()))
    script = (PLUGINS / "gizmoduck/scripts/defender-exclusions.ps1").read_bytes()
    stale = []
    for plugin, pattern, value in (
            ("localgpu", r"(?<=\n)RELEASED = \{\n.*?\n\}\n", f"RELEASED = {{\n{rows}}}\n"),
            ("gizmoduck", f'(?<=\n)RELEASED_DEFENDER = "{HEX}"', f'RELEASED_DEFENDER = "{digest(script)}"')):
        steps = PLUGINS / plugin / "bootstrap.py"
        text = updated(steps.read_text(encoding="utf-8"), pattern, value, steps)
        texts = {steps: text}
        for name in ("bootstrap.sh", "bootstrap.ps1"):
            launcher = steps.with_name(name)
            texts[launcher] = updated(launcher.read_text(encoding="utf-8"), rf"\b{HEX}\b",
                                      digest(text.encode("utf-8")), launcher)
        for path, new in texts.items():
            if new != path.read_text(encoding="utf-8"):
                stale.append(path.relative_to(PLUGINS.parent).as_posix())
                if not checking:
                    path.write_bytes(new.encode("utf-8"))
    if stale and checking:
        print("bootstrap-digests: out of date in " + ", ".join(stale)
              + "\n  run: python3 scripts/bootstrap-digests.py", file=sys.stderr)
        return 1
    print("bootstrap-digests: " + ("wrote " + ", ".join(stale) if stale else "up to date"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
