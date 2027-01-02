"""The Rust hook crate is in one place, and everything that names it names that place (CLDDEV-404).

`scripts/check-tooling-pr.py` accepts the crate's files at both places while the move can still be rolled
back, so a half-done move, or an old branch that brings one file back, passes it. These tests do not. They
read which place git tracks and hold the verify map, the workflow and the parity suite to it, so they also
hold after a rollback.
"""
import fnmatch
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

import context

REPO = os.path.dirname(os.path.dirname(context._ROOT))  # pylint: disable=protected-access
PLACES = ("rust/crew-hook/", "plugin/crew/hooks/native/crew-hook/")
WORKFLOW = os.path.join(REPO, ".github", "workflows", "rust-hook.yml")
PARITY = os.path.join(REPO, "scripts", "_test", "rust-hook-parity.py")
CRATE_FILES = {".cargo/config.toml", ".gitattributes", "Cargo.lock", "Cargo.toml", "report.py",
               "rust-toolchain.toml", "rustfmt.toml", "src/main.rs", "src/payload.rs", "src/table.rs"}

pytestmark = pytest.mark.skipif(
    not (os.path.isfile(WORKFLOW) and os.path.exists(os.path.join(REPO, ".git"))),
    reason="the crew dir is not inside a checkout of the marketplace repo (an installed copy)")


def _read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


def _tracked():
    """{place: its tracked files, relative to it}, for the places that have any."""
    listed = subprocess.run(["git", "ls-files", "-z", "--", *PLACES], cwd=REPO, check=True, capture_output=True,
                            text=True, encoding="utf-8", stdin=subprocess.DEVNULL).stdout.split("\0")
    found = {place: {p[len(place):] for p in listed if p.startswith(place)} for place in PLACES}
    return {place: files for place, files in found.items() if files}


def _place():
    return next(iter(_tracked()))


def _rules_for(path):
    """The ids of the verify rules that match `path`, by verify_match.py's own `matches`."""
    gate = _read("plugin", "crew", "hooks", "scripts", "verify_match.py")
    source = re.search(r"^def matches\(path, pat\):\n(?:[ ].*\n)+", gate, re.M).group(0)
    names = {"fnmatch": fnmatch}
    exec(source, names)  # pylint: disable=exec-used
    rules = json.loads(_read(".crew", "verify.json"))["rules"]
    return {r["id"] for r in rules if "id" in r and any(names["matches"](path, p) for p in r["paths"])}


def test_the_crate_is_tracked_whole_in_exactly_one_place():
    tracked = _tracked()

    assert len(tracked) == 1, {place: sorted(files) for place, files in tracked.items()}
    assert CRATE_FILES <= next(iter(tracked.values()))


@pytest.mark.parametrize("name", sorted(CRATE_FILES))
def test_each_crate_file_runs_the_parity_and_harness_rules(name):
    assert {"rust-hook", "tooling-pr-harness"} <= _rules_for(_place() + name)


def test_the_python_side_and_the_toolchain_file_still_run_their_rules():
    assert "rust-hook" in _rules_for("plugin/crew/hooks/scripts/crew_hook.py")
    assert "rust-hook" in _rules_for("scripts/_test/rust-hook-parity.py")
    assert "installer-requirements" in _rules_for(_place() + "rust-toolchain.toml")


def test_the_workflow_builds_and_watches_the_tracked_place():
    text = _read(".github", "workflows", "rust-hook.yml")
    place = _place()
    push, pull = re.findall(r"^    paths:\n((?:      - .*\n)+)", text, re.M)
    filters = re.findall(r'"(.+)"', push)

    assert filters == re.findall(r'"(.+)"', pull)
    for path in (place + "src/main.rs", place + ".cargo/config.toml", "plugin/crew/hooks/scripts/crew_hook.py",
                 "scripts/_test/rust-hook-parity.py", ".github/workflows/rust-hook.yml"):
        assert any(fnmatch.fnmatch(path, pattern) for pattern in filters), path
    assert set(re.findall(r"working-directory: (\S+)", text)) == {place.rstrip("/")}
    other = next(p for p in PLACES if p != place)
    assert other.rstrip("/") not in text


@pytest.fixture(name="parity")
def _parity(monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "dont_write_bytecode", sys.dont_write_bytecode)
    spec = importlib.util.spec_from_file_location("rust_hook_parity", PARITY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.delenv("CREW_HOOK_BIN", raising=False)
    monkeypatch.delenv("CARGO_TARGET_DIR", raising=False)
    return module


def test_the_parity_suite_reads_the_tracked_place(parity):
    assert os.path.relpath(parity.CRATE, REPO).replace(os.sep, "/") + "/" == _place()


@pytest.mark.parametrize("value", [None, "", "out", "absolute"])
def test_the_parity_build_stays_out_of_the_plugin_unless_told(parity, monkeypatch, tmp_path, value):
    """A `target/` inside the plugin is read by every test that copies the plugin tree."""
    default = os.path.join(REPO, "target", "crew-hook")
    if value == "absolute":
        value = str(tmp_path / "t")
    if value is not None:
        monkeypatch.setenv("CARGO_TARGET_DIR", value)
    want = {None: default, "": default, "out": os.path.join(parity.CRATE, "out")}.get(value, value)
    ran = []
    monkeypatch.setattr(shutil, "which", lambda *_a, **_k: os.path.join(str(tmp_path), "cargo"))
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: ran.append((argv, kw)))

    binary = parity.find_binary()

    assert os.path.dirname(binary) == os.path.join(want, "release")
    assert [argv[1:] for argv, _ in ran] == [["build", "--release", "--locked"]]
    kw = ran[0][1]
    # What cargo itself does with the value it is handed: relative means under its working folder.
    assert os.path.abspath(os.path.join(kw["cwd"], kw["env"]["CARGO_TARGET_DIR"])) == want


def test_the_parity_suite_takes_a_named_binary_and_reports_a_missing_cargo(parity, monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda *_a, **_k: None)
    assert parity.find_binary() == ""
    monkeypatch.setenv("CREW_HOOK_BIN", str(tmp_path / "crew-hook"))
    assert parity.find_binary() == str(tmp_path / "crew-hook")
