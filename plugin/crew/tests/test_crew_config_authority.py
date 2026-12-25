"""A hand-typed bad pm.authority is reported, and the value in force is shown (CLDDEV-270 item 1)."""

import json

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_config
import crew_fixtures
import crew_state


def _global(tmp_path, monkeypatch, contents):
    """Point GLOBAL_CONFIG_PATH at a scratch file for this test only."""
    path = tmp_path / "global-config.json"
    path.write_text(json.dumps(contents), encoding="utf-8")
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(path))
    return path


def _authority_fixture(tmp_path, monkeypatch, repo=None, machine=None):
    """Scratch layers; `...` means the key is absent from that layer."""
    def layer(value):
        return {} if value is ... else {"pm": {"authority": value}}
    path = _global(tmp_path, monkeypatch, contents=layer(... if machine is None else machine[0]))
    root = crew_fixtures.make_repo(
        tmp_path, config={"schema": crew_state.SCHEMA_CURRENT,
                          **layer(... if repo is None else repo[0])}, git=False)
    return str(root), str(path)


def _run_config(capsys, root, path, *flags):
    assert crew_config.main(["--root", root, "--global-path", path, *flags]) == 0
    return capsys.readouterr().out


@pytest.mark.parametrize("layers", [("repo",), ("machine",), ("repo", "machine")])
def test_check_names_each_layer_holding_a_bad_authority(
        tmp_path, monkeypatch, capsys, layers):
    root, path = _authority_fixture(
        tmp_path, monkeypatch, **{name: ("bogus-tier",) for name in layers})
    out = _run_config(capsys, root, path, "--check")
    for name in ("repo", "machine"):
        assert (f"{name} pm.authority is not one of" in out) == (name in layers)
    for allowed in crew_state.AUTHORITIES:
        assert allowed in out
    assert "reads as report-only" in out
    assert "bogus-tier" not in out


@pytest.mark.parametrize("value", [True, 3, [], {}, ""])
def test_check_warns_on_a_non_string_authority(tmp_path, monkeypatch, capsys, value):
    root, path = _authority_fixture(tmp_path, monkeypatch, repo=(value,), machine=(value,))
    out = _run_config(capsys, root, path, "--check")
    assert "repo pm.authority is not one of" in out
    assert "machine pm.authority is not one of" in out


@pytest.mark.parametrize("value", ["report-only", "act", "autonomous", " Act ", None, ...])
def test_no_authority_warning_or_note_for_what_crew_accepts(
        tmp_path, monkeypatch, capsys, value):
    root, path = _authority_fixture(tmp_path, monkeypatch, repo=(value,), machine=(value,))
    assert "pm.authority" not in _run_config(capsys, root, path, "--check")
    row = next(r for r in crew_config.explain_config(root, path)
               if r["path"] == "pm.authority")
    assert row["value"] == crew_state.normalise_authority(None if value is ... else value)
    assert "invalidTyped" not in row


@pytest.mark.parametrize("flags", [("--explain",), ("--explain", "--all"), ("--check-global",)])
def test_bad_repo_authority_shows_the_value_in_force(tmp_path, monkeypatch, capsys, flags):
    root, path = _authority_fixture(
        tmp_path, monkeypatch, repo=("bogus-tier",), machine=("act",))
    out = _run_config(capsys, root, path, *flags)
    line = next(l for l in out.splitlines() if "pm.authority" in l and "report-only" in l)
    assert "typed value is not valid" in line
    assert "bogus-tier" not in out


def test_explain_json_keeps_its_fields_for_a_bad_authority(tmp_path, monkeypatch, capsys):
    root, path = _authority_fixture(tmp_path, monkeypatch, repo=("bogus-tier",))
    rows = json.loads(_run_config(capsys, root, path, "--explain", "--json"))
    row = next(r for r in rows if r["path"] == "pm.authority")
    assert row == {"path": "pm.authority", "value": "report-only",
                   "source": "repo", "invalidTyped": True}


@pytest.mark.parametrize("typed, in_force", [("act", "act"), (" Autonomous ", "autonomous")])
def test_bad_machine_authority_under_a_valid_repo_value_names_the_one_in_force(
        tmp_path, monkeypatch, capsys, typed, in_force):
    root, path = _authority_fixture(
        tmp_path, monkeypatch, repo=(typed,), machine=("bogus-tier",))
    out = _run_config(capsys, root, path, "--check")
    line = next(l for l in out.splitlines() if "machine pm.authority" in l)
    assert f"the repo value {in_force} is in force here" in line
    assert "reads as" not in line
