"""CLDDEV-381. Judge interpreter text without running it.

cloud_only_prints_main.json records what main at 8bda6fe10 answered.
Rebuild it with the guard from that commit, never the guard under test.
"""
# pylint: disable=missing-function-docstring,protected-access
import json
import os
import shlex
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "hooks", "scripts"))
sys.path.insert(0, _HERE)

import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
import crew_guards  # noqa: E402  pylint: disable=wrong-import-position
import test_cloud_guard as base  # noqa: E402  pylint: disable=wrong-import-position
from cloud_only_prints_rows import PLAIN, ROWS, fill  # noqa: E402  pylint: disable=wrong-import-position

from cloud_only_prints_mutations import MUTATIONS  # noqa: E402  pylint: disable=wrong-import-position

_BASELINE = os.path.join(_HERE, "cloud_only_prints_main.json")
with open(_BASELINE, encoding="utf-8", errors="strict", newline=None) as handle:
    MAIN = json.load(handle)


def test_inventory():
    assert len(ROWS) == len(MAIN)
    assert {row[0] for row in ROWS} == set(MAIN)
    assert all(isinstance(value, bool) for value in MAIN.values())


@pytest.mark.parametrize("name,shell,template,wanted", ROWS, ids=[row[0] for row in ROWS])
def test_row(name, shell, template, wanted):
    refused = any(f.destructive for f in cloud_guard.scan(shell, fill(template)))
    assert refused or not MAIN[name], name
    assert refused is wanted, name


@pytest.mark.parametrize("name", PLAIN)
def test_hook(tmp_path, name):
    base._fixture(tmp_path, base.ARMED)
    decision, _, code, err = base.run_hook("python", tmp_path, "Bash", fill(PLAIN[name]))
    assert code == 0, err
    assert decision == "deny", name


def test_shortcut_gone():
    for name in ("_code_is_inert", "_INERT_NAMES", "_INERT_PUNCT"):
        assert not hasattr(crew_guards, name)


@pytest.mark.parametrize("mark", ["/", "<!--", "-->", "#!", "<a", "<>"])
def test_mark(mark):
    assert crew_guards._NODE_MARK_RE.search(mark)


@pytest.mark.parametrize("part", ["+", r"\x", r"\u", r"\0", r"\7"])
def test_assembly(part):
    assert crew_guards._node_ambiguous("/ [" + part)
    assert not crew_guards._node_ambiguous('"/" [' + part)
    assert not crew_guards._node_ambiguous("/ " + part)


@pytest.mark.parametrize("name", ["A4.1", "C2b.1", "O1.1", "A5.1", "C6.1"])
@pytest.mark.parametrize("path", ["plain", "xargs"])
def test_each_reader(monkeypatch, name, path):
    """Either reader can mask a missing check in the other."""
    line = fill(PLAIN[name])
    if path == "plain":
        monkeypatch.setattr(crew_guards._TF_TOOL, "interpreted",
                            lambda _head, _args, top: crew_guards.interpreted_on_line(top, False))
    else:
        monkeypatch.setattr(crew_guards, "_interpreter_names", lambda *_: None)
        line = "xargs " + line
    for module in (crew_guards, cloud_guard):
        for value in vars(module).values():
            if hasattr(value, "cache_clear"):
                value.cache_clear()
    assert any(f.destructive for f in cloud_guard.scan("bash", line))


@pytest.mark.parametrize("name", ["A6.1", "A6.2"])
def test_exact_join(monkeypatch, name):
    line = fill(PLAIN[name])
    head, *words = shlex.split(line)
    spec = crew_guards._interp_family(head)
    codes, stdin = crew_guards._interp_codes(spec, words)
    seen = []
    monkeypatch.setattr(crew_guards, "_judge_code", lambda code, *_: seen.append(code))
    crew_guards._extra_readings(spec, words, codes, set(), line, stdin)
    assert "\n".join(words[-5::2]) in seen


@pytest.mark.parametrize("family,bundle,letters", [
    ("perl", "-0xFFl077CSIOEioADaLnE", "0lCnE"),
    ("perl", "-077C123pe", "0Cpe"),
    ("ruby", "-W2aT1b07e", "WaTb0e"),
])
def test_bundle(family, bundle, letters):
    assert crew_guards._exact_options(family, [bundle, "K", "--", "-e", "f"], set()) == (
        [(1, "K")], set(letters), range(3, 5))


@pytest.mark.parametrize("name,target,find,_replace,_case", MUTATIONS)
def test_mutation_anchor_is_unique(name, target, find, _replace, _case):
    with open(target, encoding="utf-8", errors="strict", newline=None) as source:
        assert source.read().count(find) == 1, name
