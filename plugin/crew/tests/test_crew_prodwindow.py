"""R-40 clock tables, layer isolation and report-only contract."""
import ast
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_config
import crew_keys
import crew_prodwindow as pw

MON = "2026-01-05T"
NOW = datetime.fromisoformat(MON + "10:00Z")


def hours(days="mon tue wed thu fri", start="09:00", end="17:00", zone="UTC"):
    return {"timezone": zone, "ranges": [
        {"days": days.split(), "start": start, "end": end}]}


def answer(instant=NOW, schedule=None, windows=()):
    return pw.decide(instant, {"state": "ok", "hours": hours() if schedule is None else schedule,
                               "windows": list(windows)})


@pytest.mark.parametrize("stamp,expected", [
    ("05T08:59:59Z", "eligible"), ("05T09:00Z", "queued"),
    ("05T16:59:59Z", "queued"), ("05T17:00Z", "eligible"),
    ("10T12:00Z", "eligible"), ("05T14:30+05:30", "queued"),
    ("05T14:29+05:30", "eligible")])
def test_hours(stamp, expected):
    assert answer(datetime.fromisoformat("2026-01-" + stamp)).outcome == expected


@pytest.mark.parametrize("stamp,expected", [
    ("09T21:59:59Z", "eligible"), ("09T22:00Z", "queued"),
    ("10T01:59:59Z", "queued"), ("10T02:00Z", "eligible"), ("08T23:00Z", "eligible")])
def test_overnight(stamp, expected):
    assert answer(datetime.fromisoformat("2026-01-" + stamp),
                  hours("fri", "22:00", "02:00")).outcome == expected


@pytest.mark.parametrize("stamp,expected", [
    ("11-01T06:30Z", "queued"), ("11-01T07:30Z", "queued"),
    ("03-08T07:59:59Z", "eligible"), ("03-08T08:00Z", "queued"),
    ("03-08T08:29:59Z", "queued"), ("03-08T08:30Z", "eligible"),
    ("03-08T09:00Z", "eligible")])
def test_dst(stamp, expected):
    zone = "America/Chicago"
    try:
        ZoneInfo(zone)
    except ZoneInfoNotFoundError:
        pytest.skip("America/Chicago zone missing")
    span = ("01:00", "02:00") if stamp.startswith("11") else ("02:30", "03:30")
    assert answer(datetime.fromisoformat("2026-" + stamp),
                  hours("sun", *span, zone)).outcome == expected


def window(name="first", start="10:00Z"):
    record = {"id": name, "start": MON + start, "end": MON + "11:00Z"}
    raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    record["confirmed"] = {"by": "owner", "at": MON + "08:00Z",
                           "digest": "sha256:" + hashlib.sha256(raw).hexdigest()}
    return record


@pytest.mark.parametrize("stamp,expected", [
    ("09:59:59Z", "queued"), ("10:00Z", "eligible"),
    ("10:59:59Z", "eligible"), ("11:00Z", "queued")])
def test_window_edges(stamp, expected):
    result = answer(datetime.fromisoformat(MON + stamp), windows=[window()])
    assert result.outcome == expected
    assert result.window_id == ("first" if expected == "eligible" else None)


def test_overlap():
    records = [window("aaa"), window("xyz", "09:30Z"), window("bbb", "10:30+01:00"),
               dict(window("pending"), confirmed=None)]
    result = answer(windows=records)
    assert (result.outcome, result.window_id) == ("eligible", "bbb")
    for record in records:
        assert record["id"] in " ".join(result.reasons)


@pytest.mark.parametrize("change", ["missing", "digest", "end", "by", "at"])
def test_unconfirmed(change):
    record = window()
    if change == "missing":
        del record["confirmed"]
    elif change == "end":
        record["end"] = MON + "12:00Z"
    else:
        record["confirmed"][change] = " "
    for schedule in (hours(), hours("fri")):
        result = answer(schedule=schedule, windows=[record])
        assert result.outcome == "ask"
        assert "window first is not owner-confirmed" in result.reasons


@pytest.mark.parametrize("bad", [None, {}, [window(), window()], [1], [
    dict(window(), start=MON + "09:00")], [window(start="11:00Z")],
    [window(start="12:00Z")], [window("")], [dict(window(), end=None)]])
def test_invalid_windows(bad):
    assert pw.decide(NOW, {"state": "ok", "hours": hours(), "windows": bad}).outcome == "ask"


@pytest.mark.parametrize("bad", [{}, [], dict(hours(), ranges=[]), hours(""),
    hours("bad"), hours("mon mon"), hours(start="25:00"), hours(end="09:00"),
    hours(start="9:00"), dict(hours(), extra=True), hours(zone="Missing/Zone"),
    hours(zone="../UTC"), dict(hours(), ranges=[dict(hours()["ranges"][0], extra=1)])])
def test_invalid_hours(bad):
    assert answer(schedule=bad, windows=[window()]).outcome == "ask"


@pytest.mark.parametrize("raw,state", [(None, "absent"), (b"{}", "ok"),
    (b'{"production":{"hours":null}}', "ok"), (b"bad", "unknown"),
    (b"\xff", "unknown"), (b"[]", "unknown"), (b'{"x":{"a":0,"a":1}}', "unknown"),
    (b"\xef\xbb\xbf{}", "ok"), (b"directory", "unknown")])
def test_machine(tmp_path, raw, state):
    path = tmp_path / "machine"
    if raw == b"directory":
        path.mkdir()
    elif raw is not None:
        path.write_bytes(raw)
    policy = pw.read_policy(path)
    assert policy["state"] == state
    assert pw.decide(NOW, policy).outcome == "ask"


def test_layers(tmp_path, monkeypatch):
    machine = tmp_path / "machine"
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(machine))
    repo = tmp_path / ".crew" / "config.json"
    repo.parent.mkdir()
    copied = {"hours": hours("fri"), "windows": [window()]}
    repo.write_bytes(json.dumps({"production": copied}).encode("utf-8"))
    for schedule, outcome in [(None, "ask"), (hours(), "queued")]:
        machine.write_bytes(json.dumps({"production": {"hours": schedule}}).encode("utf-8-sig"))
        result = pw.decide(NOW, pw.read_policy(machine, str(tmp_path)))
        assert result.outcome == outcome
        resolved = crew_config.resolve_config(str(tmp_path))["production"]
        assert resolved.get("hours") == schedule and not resolved.get("windows")
        rows = {r["path"]: r for r in crew_config.explain_config(str(tmp_path))}
        for key, value in copied.items():
            assert f"repo-layer production.{key} ignored" in result.reasons
            assert rows["production." + key]["repoIgnored"] == value


def test_null_repo_copy_is_still_reported(tmp_path):
    machine = tmp_path / "machine"
    machine.write_bytes(json.dumps({"production": {"hours": hours()}}).encode("utf-8"))
    repo = tmp_path / ".crew" / "config.json"
    repo.parent.mkdir()
    repo.write_bytes(b'{"production":{"hours":null}}')
    rows = crew_config.explain_config(str(tmp_path), str(machine))
    row = next(r for r in rows if r["path"] == "production.hours")
    assert row["repoIgnored"] is None
    assert row["source"] == "global" and row["value"] == hours()


def test_registry():
    for key in ("production.hours", "production.windows"):
        assert crew_keys.layer_of(key) == "machine-only"
        assert crew_config.is_global_path(key)
    assert crew_keys.layer_of("production.hosts") == "repo"
    assert not crew_config.is_global_path("production.hosts")
    kept, ignored = crew_config.filter_global({"production": {"hosts": ["x"], "windows": []}})
    assert kept == {"production": {"windows": []}}
    assert "production.hosts" in ignored


def test_naive():
    with pytest.raises(TypeError):
        answer(NOW.replace(tzinfo=None))


def test_report_only(tmp_path):
    source = Path(pw.__file__).resolve()
    assert pw.REPORT_ONLY is True
    assert b"crew_protected" not in source.read_bytes()
    run = subprocess.run([sys.executable, "-B", "-c", "import crew_prodwindow"],
                         cwd=source.parent, capture_output=True, check=True, timeout=30,
                         env={"HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
                              "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")})
    assert not run.stdout and not run.stderr
    for path in source.parents[3].rglob("*.py"):
        if {"tests", "_test"}.intersection(path.parts):
            continue
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [alias.name for alias in node.names]
                if isinstance(node, ast.ImportFrom):
                    names.append(node.module or "")
                assert all("crew_prodwindow" not in n.split(".") for n in names), path
