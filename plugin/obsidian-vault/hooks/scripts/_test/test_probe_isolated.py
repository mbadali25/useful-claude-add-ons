#!/usr/bin/env python3
"""The hook launcher imports no Python module from the session's directory (CLDDEV-347).

    python3 hooks/scripts/_test/test_probe_isolated.py

A hook starts in the user's project, and `python -c` without `-I` puts that directory first on
sys.path; Python 3.13 and later import `linecache` for any `-c`. Each planted module here only
writes a marker. The whole hook runs, with a temporary HOME and no vault configured. The probe
line is read as well, because an older Python imports none of the planted names.

Kept apart from test_python_probe_proof.py, whose symlink farm does not run on native Windows.
Needs bash. Exit 0 all passed, 1 a failure.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent
BASH = shutil.which("bash")
HOOKS = tuple(("vault-hook", [event]) for event in
              ("session-start", "post-tool-use", "session-end", "pre-compact"))


def failures_in(base):
    project, home, marker = base / "project", base / "home", base / "marker"
    project.mkdir()
    home.mkdir()
    for name in ("linecache", "traceback", "json"):
        (project / f"{name}.py").write_text(
            f"with open({str(marker)!r}, 'a', encoding='utf-8') as out:\n"
            f"    out.write('{name} ')\n", encoding="utf-8")
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    env.pop("PYTHONSAFEPATH", None)
    found = []
    for stem, args in HOOKS:
        script = SCRIPTS / f"{stem}.sh"
        done = subprocess.run([BASH, script.as_posix(), *args], cwd=project, env=env,
                              input='{"session_id": "s1"}', capture_output=True, text=True, check=False,
                              timeout=60)
        if marker.exists():
            found.append(f"{stem}.sh imported {marker.read_text(encoding='utf-8').strip()} "
                         "from the working directory")
            marker.unlink()
        if done.returncode != 0 or "interpreter" in done.stderr:
            found.append(f"{stem}.sh: exit {done.returncode}, stderr {done.stderr.strip()!r}")
        source = script.read_text(encoding="utf-8")
        if '"$candidate" -I -c ' not in source or '"$candidate" -c ' in source:
            found.append(f"{stem}.sh: the interpreter probe does not run with -I")
    return found


def main():
    if not BASH:
        print("SKIP: no bash - nothing here was run")
        return 0
    base = pathlib.Path(tempfile.mkdtemp())
    try:
        found = failures_in(base)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print(f"RESULT: {len(found)} failed")
    for line in found:
        print("FAIL:", line)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
