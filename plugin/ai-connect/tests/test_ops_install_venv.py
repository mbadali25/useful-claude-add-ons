"""install.sh and install.ps1 make their venv in the per-user place, outside the plugin directory, a rerun
keeps it, and each records in it that the installer made it and from which requirements.txt.

The installer runs from a throwaway plugin directory. install.sh gets a throwaway HOME and a stand-in python3
that only records what it was asked. install.ps1 makes a real venv in a temp folder, with pip kept offline
and empty requirements. Nothing is installed, registered or started (a client install needs no sudo or admin),
and AI_CONNECT_HOME / AI_CONNECT_VENV never leave the temp folders.
"""
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
MARKER, DIGEST = ".ai-connect-installer", ".ai-connect-requirements.sha256"

# "-m venv DIR" makes DIR/bin/python, a copy of this stub; every call is logged with the stub's own path
STUB = """#!/bin/sh
echo "$0 $*" >> "$CALLS"
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
    mkdir -p "$3/bin" && cp "$STUB" "$3/bin/python"
fi
exit 0
"""


def assert_recorded(venv: Path, requirements: Path) -> None:
    assert (venv / MARKER).is_file()
    lf = requirements.read_bytes().replace(b"\r", b"")
    assert (venv / DIGEST).read_text(encoding="utf-8").strip() == hashlib.sha256(lf).hexdigest()


@pytest.mark.skipif(os.name == "nt", reason="install.sh is Linux's; Windows has install.ps1")
@pytest.mark.parametrize("moved", [None, "AI_CONNECT_HOME", "AI_CONNECT_VENV"])
def test_the_venv_is_per_user_and_made_once(tmp_path, moved):
    plugin, home, bin_dir = tmp_path / "plugin", tmp_path / "home", tmp_path / "bin"
    for path in (plugin / "venv" / "bin", home, bin_dir):
        path.mkdir(parents=True)
    shutil.copy(PLUGIN / "install.sh", plugin / "install.sh")
    # CRLF, so the recorded digest is shown not to depend on the checkout's line endings
    (plugin / "requirements.txt").write_bytes(b"example==1.0\r\n")
    old = plugin / "venv" / "bin" / "python"
    old.write_text("older install\n", encoding="utf-8")
    stub = bin_dir / "python3"
    stub.write_text(STUB, encoding="utf-8", newline="\n")
    stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in ("AI_CONNECT_HOME", "AI_CONNECT_VENV")}
    env.update(HOME=str(home), PATH=f"{bin_dir}{os.pathsep}{env['PATH']}", STUB=str(stub),
               CALLS=str(tmp_path / "calls"), AI_CONNECT_ALLOW_ROOT="1")
    venv = home / ".local" / "share" / "ai-connect" / "venv"
    if moved:
        env[moved] = str(home / "moved")
        venv = home / "moved" / ("venv" if moved == "AI_CONNECT_HOME" else "")
    for _ in range(2):
        result = subprocess.run(["bash", str(plugin / "install.sh"), "--client"], capture_output=True, text=True,
                                check=False, env=env, stdin=subprocess.DEVNULL, timeout=60)
        assert result.returncode == 0, result.stderr
    calls = (tmp_path / "calls").read_text(encoding="utf-8").splitlines()
    assert [c for c in calls if " -m venv " in c] == [f"{stub} -m venv {venv}"]
    assert [c for c in calls if c.endswith("installer.py claude")] == [
        f"{venv}/bin/python {plugin}/installer.py claude"] * 2
    assert old.read_text(encoding="utf-8") == "older install\n"
    assert_recorded(venv, plugin / "requirements.txt")


@pytest.mark.skipif(os.name != "nt", reason="install.ps1 is Windows'")
@pytest.mark.parametrize("moved", ["AI_CONNECT_HOME", "AI_CONNECT_VENV"])
def test_install_ps1_venv_is_made_once_where_the_variables_say(tmp_path, moved):
    shell = shutil.which("powershell") or shutil.which("pwsh")
    if shell is None:
        pytest.skip("no PowerShell found")
    plugin, profile = tmp_path / "plugin dir", tmp_path / "profile"
    for path in (plugin, profile):
        path.mkdir()
    shutil.copy(PLUGIN / "install.ps1", plugin / "install.ps1")
    (plugin / "requirements.txt").write_bytes(b"# nothing to install\r\n")
    # Stands in for installer.py: notes which interpreter ran which step
    (plugin / "installer.py").write_text(
        "import pathlib, sys\nwith open(pathlib.Path(__file__).with_name('calls'), 'a', encoding='utf-8') as log:\n"
        "    log.write(sys.prefix + '|' + ' '.join(sys.argv[1:]) + '\\n')\n", encoding="utf-8")
    # PSModulePath from a PowerShell 7 parent breaks Windows PowerShell's own modules
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("AI_CONNECT_HOME", "AI_CONNECT_VENV", "PSMODULEPATH")}
    env.update(USERPROFILE=str(profile), PIP_NO_INDEX="1", PIP_CONFIG_FILE=os.devnull,
               PIP_DISABLE_PIP_VERSION_CHECK="1")
    env[moved] = str(tmp_path / "moved")
    venv = tmp_path / "moved" / ("venv" if moved == "AI_CONNECT_HOME" else "")
    argv = [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
            str(plugin / "install.ps1"), "-Client"]
    made = []
    for _ in range(2):
        result = subprocess.run(argv, capture_output=True, text=True, check=False, env=env,
                                stdin=subprocess.DEVNULL, timeout=300)
        assert result.returncode == 0, result.stdout + result.stderr
        made.append((venv / "pyvenv.cfg").stat().st_mtime_ns)
    assert made[0] == made[1]
    calls = [line.split("|") for line in (plugin / "calls").read_text(encoding="utf-8").splitlines()]
    assert [step for _, step in calls] == ["config --client", "claude"] * 2
    assert {Path(prefix).resolve() for prefix, _ in calls} == {venv.resolve()}
    assert not (plugin / "venv").exists()
    assert_recorded(venv, plugin / "requirements.txt")
