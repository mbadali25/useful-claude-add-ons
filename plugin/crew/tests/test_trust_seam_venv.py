"""CLDDEV-283: conftest's trust-seam venv puts its own python3 first on PATH, so
that python must see the packages of the interpreter running the suite, also
when that interpreter is itself a venv (the gate venv)."""
import os
import subprocess
import venv

import crew_fixtures
import pytest


def test_the_seam_python_imports_the_running_pytest(_trust_seam_python):
    python = os.path.join(str(_trust_seam_python), "python.exe" if os.name == "nt" else "python3")
    proc = subprocess.run([python, "-c", "import pytest; print(pytest.__file__)"],
                          capture_output=True, text=True, timeout=120, check=False,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stderr
    assert os.path.samefile(proc.stdout.strip(), pytest.__file__), proc.stdout


def test_a_suite_run_from_a_venv_is_seen_without_its_startup_code(tmp_path):
    """CI does not run from a venv, so build the condition: an outer venv's
    site-packages holding a module and a `.pth` with startup code."""
    outer = tmp_path / "outer"
    outer.mkdir()
    (outer / "crew_outer_marker.py").write_text("X = 1\n", encoding="utf-8")
    ran = tmp_path / "ran"
    (outer / "startup.pth").write_text(f"import pathlib; pathlib.Path({str(ran)!r}).touch()\n",
                                       encoding="utf-8")
    root = tmp_path / "seam"
    venv.create(str(root), with_pip=False, symlinks=os.name != "nt", system_site_packages=True)
    site_dir = (list(root.glob("lib/python*/site-packages")) + list(root.glob("Lib/site-packages")))[0]
    crew_fixtures.see_outer_venv(site_dir, "outer-prefix", "base-prefix", str(outer))
    python = root / ("Scripts/python.exe" if os.name == "nt" else "bin/python3")
    proc = subprocess.run([str(python), "-c", "import crew_outer_marker"], capture_output=True,
                          text=True, timeout=120, check=False, stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stderr
    assert not ran.exists(), "the outer venv's .pth startup code ran in the seam venv"
