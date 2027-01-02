"""Every hook script compiles on the oldest Python this machine has.

A hook that does not parse is a guard that does not run. Newer syntax (a backslash inside an f-string expression
before 3.12) is invisible to the Python the suite runs on, so another interpreter compiles the files.
`ast.parse(feature_version=...)` does not see it."""
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "scripts"
MINORS = range(8, 12)  # crew says 3.8 or later; 3.12 is where f-strings changed
COMPILE = (
    "import pathlib, sys\n"
    "bad = []\n"
    "for path in sorted(pathlib.Path(sys.argv[1]).rglob('*.py')):\n"
    "    try:\n"
    "        compile(path.read_bytes(), str(path), 'exec', dont_inherit=True)\n"
    "    except SyntaxError as error:\n"
    "        bad.append('%s:%s: %s' % (path.name, error.lineno, error.msg))\n"
    "sys.exit('\\n'.join(bad) or 0)\n"
)


def _runs(path, minor):
    probe = f"import sys; sys.exit(sys.version_info[:2] != (3, {minor}))"
    return subprocess.run([path, "-I", "-c", probe], capture_output=True, check=False, timeout=30).returncode == 0


def _oldest():
    """The oldest interpreter below 3.12 found by name, or through `uv`; None when there is none."""
    uv = shutil.which("uv")
    for minor in MINORS:
        found = [shutil.which(f"python3.{minor}")]
        if uv:
            ask = subprocess.run([uv, "python", "find", "--no-project", f"3.{minor}"], capture_output=True,
                                 text=True, check=False, timeout=30, cwd=os.path.dirname(uv))
            found.append(ask.stdout.strip() if ask.returncode == 0 else None)
        for path in filter(None, found):
            if _runs(path, minor):
                return path
    return sys.executable if sys.version_info < (3, 12) else None


def test_hook_scripts_compile_on_the_oldest_python():
    python = _oldest()
    if python is None:
        pytest.skip("no Python older than 3.12 here: newer-only syntax is NOT checked")
    done = subprocess.run([python, "-I", "-c", COMPILE, str(SCRIPTS)], capture_output=True, text=True,
                          check=False, timeout=120)
    assert done.returncode == 0, f"{python}: {done.stderr}"
