"""CLDDEV-338: tell owners when their generated Codex hooks need refreshing."""
import json
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_instructions
import crew_status


@pytest.mark.parametrize("state", ["current", "old", "both", "foreign", "unreadable"])
def test_hooks(tmp_path, state):
    path = tmp_path / ".codex/hooks.json"
    path.parent.mkdir()
    python = str(tmp_path / "absent.exe") if state == "both" else sys.executable
    doc = crew_instructions.codex_hooks(str(tmp_path), python)
    first = next(iter(doc["hooks"].values()))[0]["hooks"][0]
    if state != "current":
        first["commandWindows"] = ('powershell -NoProfile -ExecutionPolicy Bypass -File '
                                   '"C:\\crew\\hooks\\scripts\\crew-hook.ps1" PreToolUse -Harness codex')
    if state == "foreign":
        first["command"] = "my-script"
    if state == "unreadable":
        path.mkdir()
    else:
        path.write_bytes(json.dumps(doc).encode())
    line = crew_status._codex_line(tmp_path)
    if state in ("foreign", "current"):
        assert line is None
    elif state == "unreadable":
        assert "could not tell" in line
    else:
        assert line.startswith("codex    ") and "crew-hook.ps1" in line
        assert "crew_instructions.py codex" in line
        assert ("Python that is not there" in line) == (state == "both")
