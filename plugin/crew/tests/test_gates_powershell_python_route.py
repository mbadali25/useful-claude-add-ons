"""The Python route's successors to test_gates_powershell.py's incident cases
(CLDDEV-334). A module of its own: that one skips without Windows and pwsh."""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import test_gates_powershell as old


def _promote(root):
    env = dict(old.os.environ, CLAUDE_PROJECT_DIR=str(root), OS="Windows_NT")
    return old.subprocess.run(
        crew_fixtures.python_gate_argv(old.os.path.dirname(old._PROMOTE_PS1)),  # pylint: disable=protected-access
        input=old.json.dumps({"tool_name": "PowerShell",
                              "tool_input": {"command": "./deploy.sh prod"}}),
        cwd=str(root), env=env, capture_output=True, text=True, check=False, timeout=120)


def test_python_route_blocks_with_no_incident(tmp_path):
    result = _promote(old._repo(tmp_path))  # pylint: disable=protected-access
    assert result.returncode == 2, result.stderr
    assert "PROMOTION BLOCKED" in result.stderr


def test_python_route_stands_down_and_records_during_an_incident(tmp_path):
    root = old._repo(tmp_path)  # pylint: disable=protected-access
    old._incident(root, 3600)  # pylint: disable=protected-access
    result = _promote(root)
    assert result.returncode == 0, result.stderr
    rows = old._skips(root)  # pylint: disable=protected-access
    assert rows, "an ungated deploy must be recorded"
    joined = "\n".join(rows)
    assert "promote" in joined
    assert "rollback" in joined or "all-pass row" in joined


@pytest.mark.parametrize("seconds,config", [(-60, None), (3600, {"emergency": {"standDown": False}})],
                         ids=["expired", "stand-down-false"])
def test_python_route_blocks_an_incident_that_does_not_stand_down(tmp_path, seconds, config):
    root = old._repo(tmp_path, config=config)  # pylint: disable=protected-access
    old._incident(root, seconds)  # pylint: disable=protected-access
    result = _promote(root)
    assert result.returncode == 2, result.stderr


def test_python_route_fails_closed_on_an_unparseable_incident(tmp_path):
    root = old._repo(tmp_path)  # pylint: disable=protected-access
    (root / ".crew" / "incident.json").write_text("{ not json", encoding="utf-8")
    result = _promote(root)
    assert result.returncode == 2, result.stderr
