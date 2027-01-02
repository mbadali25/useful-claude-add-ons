"""CLDDEV-423. A line neither reader can read is judged command by command."""
import json
import os
from pathlib import Path
import random
import sys

import pytest

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "hooks" / "scripts"))
sys.path.insert(0, str(_HERE))

# pylint: disable=wrong-import-position,protected-access
import cloud_guard as cloud  # noqa: E402
import crew_guards as guards  # noqa: E402
import test_cloud_guard as base  # noqa: E402
from cloud_clddev423_mutations import MUTATIONS  # noqa: E402

with (_HERE / "cloud_clddev423_rows.json").open(encoding="utf-8", errors="strict", newline=None) as stream:
    ROWS = {row["id"]: row for row in json.load(stream)}
PREFIX = "echo $((1+$((2))))\n"
ENV = {"CREW_UNATTENDED": "0"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    env = base._clean_env(tmp_path, ENV)
    for name in os.environ.keys() - env.keys():
        monkeypatch.delenv(name)
    for name in ("HOME", "USERPROFILE", "CLAUDE_PROJECT_DIR", *ENV):
        monkeypatch.setenv(name, env[name])
    for module in (cloud.crew_config, cloud.crew_state):
        monkeypatch.setattr(module, "GLOBAL_CONFIG_PATH", str(tmp_path / "home" / ".claude" / "crew" / "config.json"))
    yield
    guards.set_ansi_reading(False)


def _repo(tmp_path, policy):
    config = {"guards": {"cloudGuard": "block", "terraformApply": policy}}
    return str(base._fixture(tmp_path, config, config))


def _judge(repo, text, mode="block"):
    result = cloud.evaluate(repo, "Bash", text, {"cwd": repo}, mode)
    assert "before" not in result
    return result


def _rules(result):
    return {r for r, _, d, _ in result["rows"] if d.split(":")[-1] in ("ask", "deny")}


@pytest.mark.parametrize("key", ROWS)
def test_row(tmp_path, key):
    row = ROWS[key]
    result = _judge(_repo(tmp_path, row.get("policy", "block")), row["text"])
    assert result["decision"] == row["want"]
    assert set(row.get("rules", ())) <= _rules(result)


@pytest.mark.parametrize("key", ["U2", "N1", "F1", "F5", "RC6", "H1", "V1", "K4", "RD5"])
def test_hook(tmp_path, key):
    row = ROWS[key]
    _repo(tmp_path, row.get("policy", "block"))
    verdict, _, code, err = base.run_hook("python", tmp_path, "Bash", row["text"], extra_env=ENV)
    assert code == 0, err
    assert verdict == row["want"]


def test_attended(tmp_path):
    assert _judge(_repo(tmp_path, "ask"), ROWS["U2"]["text"])["decision"] == "ask"


@pytest.mark.parametrize("mode", ["block", "report"])
def test_tie(tmp_path, mode):
    result = _judge(_repo(tmp_path, "block"), ROWS["RC6"]["text"], mode)
    assert {"terraformApply", "forcePush"} <= _rules(result)


def test_line_state():
    assert guards.line_state("echo hi") == "first"
    assert guards.line_state("case a in a) echo b;; esac") == "second"
    assert guards.line_state(PREFIX) == "unread"
    assert guards.line_state("echo hi\r") == "unread"
    assert guards.line_state(ROWS["RA1"]["text"]) == "unread"
    guards.set_ansi_reading(True)
    assert guards.line_state.cache_info().currsize == 0


def _added(text):
    return [f for f in cloud.scan("bash", text) if (f.scope or {}).get("added")]


def test_state_error(monkeypatch):
    def fail(_text):
        raise ValueError("state")

    monkeypatch.setattr(guards, "line_state", fail)
    assert _added(ROWS["S3"]["text"])


@pytest.mark.parametrize("key", ["U16", "U19", "U21", "U24", "U31", "M6", "F1", "F5", "U7"])
def test_top(key):
    text = ROWS[key]["text"]
    found = _added(text)
    assert found
    assert all(f.text == text and f.rule == "terraformApply" and f.scope["op"] == cloud.OP_UNREADABLE_LINE
               and f.scope["unseen"] and f.scope["word"] is None for f in found)


def test_reader_error(tmp_path, monkeypatch):
    def fail(*_args):
        raise ValueError("code")

    text = PREFIX + "python3 -c 'print(1)'"
    assert not _added(text)
    monkeypatch.setattr(guards, "_interpreter_names", fail)
    assert any(f.scope["op"] == cloud.OP_UNREADABLE_LINE for f in _added(text))
    assert _judge(_repo(tmp_path, "block"), text)["decision"] == "deny"


def test_reader_deadline(monkeypatch):
    def late(*_args):
        raise cloud._OutOfTime()

    monkeypatch.setattr(guards, "_interpreter_names", late)
    with pytest.raises(cloud._OutOfTime):
        cloud.scan("bash", ROWS["U2"]["text"])


def test_code_readings(monkeypatch):
    seen = []

    def record(_spec, words, feeds, _line, _resolved):
        seen.append((words[-1], feeds["here"][0], feeds["bodies"][0]))

    monkeypatch.setattr(guards, "_interpreter_names", record)
    text = "python3 -c 'a\x01b' <<< 'c\x01d' <<'E'\ne\x01f\nE\n"
    assert not _added(text)
    for sep in ("\x01", "\n", ""):
        assert ("'a" + sep + "b'", "'c" + sep + "d'", ("e" + sep + "f", True)) in seen


def test_copy(monkeypatch):
    monkeypatch.setitem(cloud._EXTRA, "copy", True)
    for key in ("U2", "F1", "F5", "N1"):
        assert not _added(ROWS[key]["text"])


def test_php_once(monkeypatch):
    calls = []
    check = cloud.crew_phpinert.php_line

    def count(*args):
        calls.append(1)
        return check(*args)

    monkeypatch.setattr(cloud.crew_phpinert, "php_line", count)
    assert not _added(PREFIX + "php -r 'echo 1;'\n" * 20)
    assert len(calls) == 1


def test_php_nested():
    assert _added(PREFIX + "echo $(php -r 'echo 1;')")


def test_program_first(monkeypatch):
    monkeypatch.setattr(cloud, "_word_script", lambda *_args: pytest.fail("script reading"))
    assert _added(ROWS["U30"]["text"])


@pytest.mark.parametrize("line", ['{ echo "x apply y"; } | xargs $T', '( echo "x apply y" ) | xargs $T',
                                  'echo "x apply y"; $T'])
def test_program_group(line):
    assert _added(PREFIX + line)


@pytest.mark.parametrize("word", ["$x", "`x`", "$"])
def test_split_word(word):
    assert guards._expand_known(cloud._raw(word), {}) is None
    assert guards._HOLE in guards.gate_word(cloud._raw(word))


def test_feeds_and_words():
    text = "n=3; env A=1 timeout 5 perl -ne \"print if $n\" f <<'E' <<< '$n'\n$n\nE\n"
    cmds, _ = cloud._lex_bash(text)
    cmd = cmds[-1]
    assert cmd.feeds == {"bodies": [("$n", True)], "here": ["'$n'"]}
    words = cloud._unwrap([cloud._substitute(w, {"n": "3"}) for w in cmd.words], {})
    assert words == ["perl", "-ne", "print if 3", "f"]
    assert list(map(cloud._raw, words)) == ["perl", "-ne", '"print if $n"', "f"]


def _compare(repo, text, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(cloud, "_mark", lambda *_args: cloud._OFF)
        before = _judge(repo, text)
    after = _judge(repo, text)
    assert cloud._RANK[after["decision"]] >= cloud._RANK[before["decision"]], text
    assert _rules(before) <= _rules(after), text
    return before["decision"], after["decision"]


@pytest.mark.parametrize("policy", ["ask", "block"])
@pytest.mark.parametrize("key", ROWS)
def test_keeps_refusals(tmp_path, key, policy, monkeypatch):
    repo = _repo(tmp_path, policy)
    for prefix in ("", PREFIX):
        _compare(repo, prefix + ROWS[key]["text"], monkeypatch)


@pytest.mark.parametrize("policy", ["ask", "block"])
def test_mix(tmp_path, policy, monkeypatch):
    rng = random.Random(423)
    repo = _repo(tmp_path, policy)
    pieces = [ROWS[key]["text"].split(PREFIX)[-1] for key in
              ("U1", "U2", "V1", "V4", "K4", "S1", "S4", "H1", "F5", "F7", "N6", "N8", "W20", "V10")]
    for _ in range(48):
        text = "\n".join(rng.choices(pieces, k=rng.randint(1, 5)))
        assert guards.line_state(text) in ("first", "second")
        before, after = _compare(repo, text, monkeypatch)
        assert before == after, text
        assert guards.line_state(PREFIX + text) == "unread"
        _compare(repo, PREFIX + text, monkeypatch)


def test_anchors():
    assert len({row[0] for row in MUTATIONS}) == len(MUTATIONS)
    for label, target, find, _, case in MUTATIONS:
        with open(target, encoding="utf-8", errors="strict", newline=None) as source:
            assert source.read().count(find) == 1, label
        assert case.split("::")[1].split("[")[0] in globals()
