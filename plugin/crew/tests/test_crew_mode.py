"""R-M1 operating mode and the init-only machine default."""
import json

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_config
import crew_keys
import crew_mode


@pytest.fixture(name="machine")
def _machine(tmp_path, monkeypatch):
    path = tmp_path / "machine.json"
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(path))
    return path


def _put(path, value):
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(json.dumps({"mode": value}).encode("utf-8"))


def test_registry():
    assert crew_keys.values_of("mode") is crew_mode.MODES
    assert crew_keys.layer_of("mode") == "both, ratchet"
    assert crew_keys.blank_config("repo")["mode"] is None
    assert crew_keys.blank_config("machine")["mode"] == "guided"


def test_absent_and_null(tmp_path, machine):
    expected = {"mode": "guided", "source": "default", "machine": "absent", "ignored": []}
    assert crew_mode.resolve(tmp_path, global_path=machine) == expected
    _put(machine, None)
    assert crew_mode.resolve(tmp_path, global_path=machine) == expected


@pytest.mark.parametrize("value", ["Directive", "DIRECTIVE", True, 1, [], {}])
def test_junk(tmp_path, machine, value):
    _put(machine, value)
    result = crew_mode.resolve(tmp_path, global_path=machine)
    assert (result["mode"], result["source"], result["machine"]) == ("guided", "default", value)
    assert [i["source"] for i in result["ignored"]] == ["machine"]


@pytest.mark.parametrize("raw", [b"{", b"[]", None])
def test_unreadable(tmp_path, machine, raw):
    if raw is None:
        machine.mkdir()
    else:
        machine.write_bytes(raw)
    result = crew_mode.resolve(tmp_path, global_path=machine)
    assert (result["mode"], result["source"], result["machine"]) == (
        "guided", "default", "unreadable")
    assert [i["source"] for i in result["ignored"]] == ["machine"]


@pytest.mark.parametrize("layer", ["repo", "ticket", "run"])
@pytest.mark.parametrize("base", ["guided", "directive"])
@pytest.mark.parametrize("request_mode", ["directive", "guided", "other"])
def test_narrow_only(tmp_path, machine, layer, base, request_mode):
    _put(machine, base)
    if layer == "repo":
        _put(tmp_path / ".crew" / "config.json", request_mode)
    ticket = f"# T risk: low mode: {request_mode}" if layer == "ticket" else None
    flag = request_mode if layer == "run" else None
    result = crew_mode.resolve(tmp_path, ticket, flag, global_path=machine)
    narrowed = base == "directive" and request_mode == "guided"
    assert result["machine"] == base
    assert result["mode"] == ("guided" if narrowed else base)
    assert result["source"] == (layer if narrowed else "machine")
    if request_mode == "guided":
        assert result["ignored"] == []
    else:
        assert len(result["ignored"]) == 1
        item = result["ignored"][0]
        assert (item["source"], item["value"]) == (layer, request_mode)
        assert item["why"]


def test_first_narrower_and_bad_repo(tmp_path, machine):
    _put(machine, "directive")
    repo = tmp_path / ".crew" / "config.json"
    _put(repo, "guided")
    assert crew_mode.resolve(tmp_path, "# T mode: guided", "guided", machine)["source"] == "repo"
    repo.write_bytes(b"{")
    result = crew_mode.resolve(tmp_path, "# T mode: guided", "guided", machine)
    assert result["source"] == "ticket"
    assert [i["source"] for i in result["ignored"]] == ["repo"]


@pytest.mark.parametrize("base,repo,expected", [
    ("directive", None, "directive"), ("guided", "directive", "guided"),
    ("directive", "guided", "guided")])
def test_config_views(tmp_path, machine, base, repo, expected):
    _put(machine, base)
    _put(tmp_path / ".crew" / "config.json", repo)
    assert crew_config.resolve_config(str(tmp_path))["mode"] == expected
    rows = crew_config.explain_config(str(tmp_path), str(machine))
    row, = [r for r in rows if r["path"] == "mode"]
    assert row["value"] == expected
    assert row["source"] == ("repo" if repo == "guided" else "global")


def test_show_body_ignored(tmp_path, machine, capsys):
    _put(machine, "directive")
    ticket = tmp_path / "ticket.md"
    ticket.write_bytes(b"# T risk: low\nmode: directive\nmode: guided")
    assert crew_mode.main(["show", "--root", str(tmp_path), "--ticket", str(ticket),
                           "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "mode": "directive", "source": "machine", "machine": "directive", "ignored": []}


def test_show_bad_inputs(tmp_path, machine, capsys):
    _put(machine, "bad\nvalue")
    args = ["show", "--root", str(tmp_path), "--ticket", str(tmp_path / "missing"),
            "--run", "directive"]
    assert crew_mode.main(args) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 4
    assert "guided" in lines[0] and "default" in lines[0]
    for source in ("machine", "ticket", "run"):
        assert any(line.startswith(f"ignored {source} ") for line in lines)


def test_apply_requires_digest(machine):
    with pytest.raises(SystemExit) as error:
        crew_mode.main(["ensure-machine", "--apply"])
    assert error.value.code == 2
    assert not machine.exists()


@pytest.mark.parametrize("existing", [False, True])
def test_ensure(machine, capsys, existing):
    other = {"notify": {"chatId": "123"}} if existing else {}
    if existing:
        machine.write_bytes(json.dumps(other).encode("utf-8"))
    _, raw, digest = crew_config.global_snapshot()
    assert crew_mode.main(["ensure-machine"]) == 0
    plan = capsys.readouterr().out
    assert digest in plan and "guided" in plan
    assert crew_config.global_snapshot()[1] == raw
    assert crew_mode.main(["ensure-machine", "--apply", "--expect", digest]) == 0
    assert json.loads(machine.read_bytes()) == dict(other, mode="guided")


@pytest.mark.parametrize("existing", ["directive", "junk", None])
def test_preserve_existing(machine, capsys, existing):
    _put(machine, existing)
    _, raw, digest = crew_config.global_snapshot()
    for flags in ([], ["--apply", "--expect", digest]):
        assert crew_mode.main(["ensure-machine", *flags]) == 0
        assert "mode already set" in capsys.readouterr().out
        assert machine.read_bytes() == raw


@pytest.mark.parametrize("changed", [b"{}", b'{"mode":"directive"}'])
def test_stale(machine, changed):
    digest = crew_config.global_snapshot()[2]
    machine.write_bytes(changed)
    assert crew_mode.main(["ensure-machine", "--apply", "--expect", digest]) == 3
    assert machine.read_bytes() == changed


def test_changed_during_apply(machine, monkeypatch):
    digest = crew_config.global_snapshot()[2]
    write = crew_config.write_global_config

    def race(*args, **kwargs):
        _put(machine, "guided")
        return write(*args, **kwargs)

    monkeypatch.setattr(crew_config, "write_global_config", race)
    assert crew_mode.main(["ensure-machine", "--apply", "--expect", digest]) == 3
    assert json.loads(machine.read_bytes()) == {"mode": "guided"}
