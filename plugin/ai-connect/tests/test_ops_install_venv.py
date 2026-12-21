"""install.sh makes its venv in the per-user place, outside the plugin directory, and a rerun keeps it.

install.sh runs from a throwaway plugin directory with a throwaway HOME and a stand-in python3 that only
records what it was asked: nothing is installed, registered or started (--client needs no sudo).
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(os.name == "nt", reason="install.sh is Linux's; Windows has install.ps1")

# "-m venv DIR" makes DIR/bin/python, a copy of this stub; every call is logged with the stub's own path
STUB = """#!/bin/sh
echo "$0 $*" >> "$CALLS"
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
    mkdir -p "$3/bin" && cp "$STUB" "$3/bin/python"
fi
exit 0
"""


@pytest.mark.parametrize("moved", [None, "AI_CONNECT_HOME", "AI_CONNECT_VENV"])
def test_the_venv_is_per_user_and_made_once(tmp_path, moved):
    plugin, home, bin_dir = tmp_path / "plugin", tmp_path / "home", tmp_path / "bin"
    for path in (plugin / "venv" / "bin", home, bin_dir):
        path.mkdir(parents=True)
    shutil.copy(PLUGIN / "install.sh", plugin / "install.sh")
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
