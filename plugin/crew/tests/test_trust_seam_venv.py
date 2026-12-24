"""CLDDEV-283: conftest's trust-seam venv puts its own python3 first on PATH, so
that python must see the packages of the interpreter running the suite, also
when that interpreter is itself a venv (the gate venv)."""
import os
import subprocess

import pytest


def test_the_seam_python_imports_the_running_pytest(_trust_seam_python):
    python = os.path.join(str(_trust_seam_python), "python.exe" if os.name == "nt" else "python3")
    proc = subprocess.run([python, "-c", "import pytest; print(pytest.__file__)"],
                          capture_output=True, text=True, timeout=120, check=False,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stderr
    assert os.path.samefile(proc.stdout.strip(), pytest.__file__), proc.stdout
