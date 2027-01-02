"""CLDDEV-425. Read quoted words as bash does and keep the earlier reading too."""
import functools
import os
import random
import subprocess
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "hooks", "scripts"))
sys.path.insert(0, _HERE)

# pylint: disable=wrong-import-position,protected-access
import cloud_guard as cloud  # noqa: E402
import crew_fixtures  # noqa: E402
import crew_dispatch as dispatch  # noqa: E402
import crew_guards as guards  # noqa: E402
import test_cloud_guard as base  # noqa: E402
from cloud_only_prints_rows import fill  # noqa: E402
from test_cloud_guard_deploy import DEPLOY_ENVS, DISPATCH  # noqa: E402
from cloud_clddev425_mutations import MUTATIONS  # noqa: E402


def _quote(*parts):
    return "$'" + "".join(parts) + "'"


def _esc(code):
    return chr(92) + code


def _word(code, tail=""):
    return _quote(_esc(code), tail)


def _rows():
    tool, verb = fill("@X@").split()
    first = _word("x{74}", tool[1:])
    plain = fill("@X@")
    line = first + " " + verb
    yield "s01", line, plain
    yield "s01b", _word("x{0074}", tool[1:]) + " " + verb, plain
    yield "s02", _word("x{174}", tool[1:]) + " " + verb, plain
    yield "s03", _quote(tool[0], _esc("x{65"), tool[2:]) + " " + verb, plain
    yield "s04", _word("564", tool[1:]) + " " + verb, plain
    for suffix, code in zip("abc", ("400", "x{}", "x{100}")):
        yield "s05" + suffix, _quote(fill("@L@"), _esc(code), "zz") + fill("@R@"), plain
    for suffix, wrap in zip("abcde", ('bash -c "{}"', "sudo {}", "env {}", "echo $({})", "/usr/bin/{}")):
        yield "s06" + suffix, wrap.format(line), wrap.format(plain)
    yield "s06f", "bash <<< " + _word("x{74}", plain[1:]), "bash <<< " + _quote(plain)
    for suffix, wrap in zip("abc", ("xargs {}", "eval {}", "x={}; $x")):
        yield "s07" + suffix, wrap.format(first) + " " + verb, wrap.format(tool) + " " + verb
    other = fill("@D@")
    for suffix, code in zip("de", ("x{74}", "564")):
        yield "s07" + suffix, tool + " " + _quote(other[:3], _esc(code), other[4:]), tool + " " + other
    for suffix, code in zip("abcd", ("x74", "164", "u0074", "U00000074")):
        yield "s08" + suffix, _word(code, tool[1:]) + " " + verb, plain
    for suffix, code in zip("efgh", ("x00", "000", "c@", "u0000")):
        yield "s08" + suffix, _quote(fill("@L@"), _esc(code), "zz") + fill("@R@"), plain
    program = fill('import os; os.@F@("@L@"+"@R@")')
    for suffix, code in zip("ab", ("x{73}", "563")):
        body = program.replace("." + fill("@F@"), "." + _esc(code) + fill("@F@")[1:])
        yield "s09" + suffix, "python3 -c " + _quote(body), "python3 -c " + _quote(program)

    aws, ec2, az, push = (fill("@" + name + "@") for name in ("AWS", "EC2", "AZ", "PUSH"))
    head, rest = aws.split(" ", 1)
    for suffix, code in zip("abcd", ("x61", "141", "u0061", "x{61}")):
        yield "s11" + suffix, _word(code, head[1:]) + " " + rest, aws
    for suffix, cmd, index, code in (("e", aws, 2, "x72"), ("f", ec2, 2, "x74"), ("g", az, 2, "x64")):
        args = cmd.split()
        args[index] = _word(code, args[index][1:])
        yield "s11" + suffix, " ".join(args), cmd
    yield "s11h", "bash -c " + _word("x61", aws[1:]), "bash -c " + _quote(aws)
    git, action, flag = push.split()
    git_word = _word("x67", git[1:])
    yield "s11i", git_word + push[len(git):], push
    yield "s12", _word("000", tool) + " " + verb, plain
    wrap = 'bash -c "{}"'
    for suffix, cmd, twin in (("a", line, plain), ("b", _word("x61", head[1:]) + " " + rest, aws),
                              ("c", git_word + push[len(git):], push)):
        yield "s13" + suffix, wrap.format(cmd), wrap.format(twin)
    prefix = git + " " + action + " "
    yield "s14a", git + " " + _word("x70", action[1:]) + " " + flag, push
    yield "s14b", prefix + _quote(_esc("x2d") * 2, flag[2:]), push
    yield "s14c", prefix + _word("x2d", "f"), prefix + "-f"
    yield "s14d", prefix + "origin " + _word("x2b", "main"), prefix + "origin +main"

    gh = "g" + "h"
    run = " workflow run deploy-prod.yml"
    full = gh + run
    short = _word("x{67}", gh[1])
    workflow = _word("x{77}", "orkflow")
    yield "s15a", short + run, full
    yield "s15b", _word("547", gh[1]) + run, full
    yield "s15c", _quote(gh[0], _esc("400"), "zz") + gh[1] + run, full
    yield "s15d", full.replace("workflow", workflow), full
    yield "s15e", wrap.format(short + run), wrap.format(full)
    yield "s15f", full.replace("run", _word("x{72}", "un")), full
    path = gh + " api -X POST " + DISPATCH + "/deploy-prod.yml/"
    yield "s15g", path + _word("x{64}", "ispatches"), path + "dispatches"
    variable = "x=" + gh + "; $x" + run
    yield "s15h", variable.replace("workflow", workflow), variable
    yield "s16", _word("x67", gh[1]) + run, full
    yield "h01a", "echo " + _quote("caf", _esc("x{e9}")), "echo café"
    yield "h01b", "printf " + _quote("a", _esc("t"), "b", _esc("n")), "printf 'a\tb\n'"
    yield "h02", first + " plan", tool + " plan"
    ls = _word("x61", head[1:]) + " s3 ls"
    yield "h03a", ls, head + " s3 ls"
    yield "h03b", wrap.format(ls), wrap.format(head + " s3 ls")
    yield "h04", git_word + " " + action + " origin topic", prefix + "origin topic"
    yield "h05", "Where-Object { $_.Name -match '^a$' }", "Where-Object { $_.Name -match '^a' }"
    yield "h06", short + " workflow list", gh + " workflow list"


ROWS = {key: (cmd, plain) for key, cmd, plain in _rows()}
HOOK = [key for key in ROWS if key[:3] in ("s01", "s04", "s05", "s11", "s12", "s13", "s14", "s15")]
CONFIG = dict(base.ARMED, environments=DEPLOY_ENVS)
ENV = {"CREW_UNATTENDED": "1"}


def _tool(key):
    return "PowerShell" if key.startswith("s13") or key in ("s15e", "h03b", "h05") else "Bash"


def _config(key):
    return CONFIG if key.startswith(("s15", "s16", "h06")) else base.ARMED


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


@pytest.fixture
def repo(tmp_path):
    return str(base._fixture(tmp_path, CONFIG))


def _judge(repo, cmd, tool="Bash"):
    return cloud.evaluate(repo, tool, cmd, {"cwd": repo})["decision"]


@pytest.mark.parametrize("key", ROWS)
def test_row(tmp_path, key):
    repo = str(base._fixture(tmp_path, _config(key)))
    for cmd in ROWS[key]:
        assert _judge(repo, cmd, _tool(key)) == ("deny" if key.startswith("s") else "allow")


@pytest.mark.parametrize("key", HOOK)
def test_hook(tmp_path, key):
    base._fixture(tmp_path, _config(key))
    for cmd in ROWS[key]:
        verdict, _, code, err = base.run_hook("python", tmp_path, _tool(key), cmd, extra_env=ENV)
        assert code == 0, err
        assert verdict == "deny"


@pytest.mark.parametrize("mode", ["block", "report"])
@pytest.mark.parametrize("service", ["s3", "ec2"])
def test_surrogate_hook(tmp_path, mode, service):
    root = base._fixture(tmp_path, {"guards": {"cloudGuard": mode}})
    if service == "s3":
        cmd = "aws s3 " + _word("ud800")
    else:
        cmd = fill("@EC2@").replace("ec2", _word("U0000dfff", "ec2"))
    verdict, reason, code, err = base.run_hook("python", tmp_path, "Bash", cmd, extra_env=ENV)
    assert code == 0, err
    assert cmd.encode("utf-8") in (root / ".crew" / "guard.log").read_bytes()
    if mode == "report":
        assert verdict == "allow"
    elif service == "ec2":
        assert verdict == "deny"
        assert "cloudDestructive" in reason


def test_surrogate_log(repo):
    cloud._log(repo, ("before", "\ud800", "after"))
    with open(os.path.join(repo, cloud.crew_state.GUARD_LOG_PATH), encoding="utf-8",
              errors="strict", newline=None) as stream:
        assert stream.read() == "before\t\\ud800\tafter\n"


def test_surrogate_decoder():
    body = "".join(_esc(code) for code in ("ud7ff", "ud800", "U0000dfff", "ue000"))
    assert guards._bash_ansi_c(body) == "\ud7ff\ufffd\ufffd\ue000"


@pytest.mark.parametrize("decision", ["allow", "ask", "deny", None])
def test_stricter_tie(decision):
    def row(target):
        return ("rule", "policy", decision or "report:allow", target)

    earlier = {"decision": decision, "rows": [row("both"), row("first")], "unpinned": ["both", "first"],
               "audit": ["first"], "reason": "reason one", "note": "note one"}
    later = {"decision": decision, "rows": [row("last"), row("both")], "unpinned": ["last", "both"],
             "audit": ["last"], "reason": "reason two", "note": "note two"}
    assert cloud._stricter(earlier, later) == {
        "decision": decision, "rows": [row("last"), row("both"), row("first")],
        "unpinned": ["last", "both", "first"], "audit": ["last", "first"],
        "reason": "reason two | reason one", "note": "note two | note one"}
    repeated = dict(earlier, rows=[row("first")] * 2)
    assert cloud._stricter(repeated, repeated.copy()) == repeated


# The words passed to bash are drawn only from this table.
WORDS = (
    ("plain", "plain"), ("x{41}", "A"), ("x{0000141}q", "Aq"), ("x{41q", "Aq"),
    ("x{}q", ""), ("x{", ""), ("x{100}q", ""), ("x7z", "\az"), ("x414", "A4"),
    ("xq", _esc("xq")), ("1z", "\1z"), ("41z", "!z"), ("5012", "A2"), ("400z", ""),
    ("u41q", "Aq"), ("u0100", "Ā"), ("U0001f310", "🌐"), ("U41q", "Aq"),
    ("u0000z", ""), ("000z", ""), ("x00z", ""), ("c@z", ""), ("c?z", "\x7fz"),
    ("ca", "\1"), ("c" + chr(92) * 2 + "z", "\x1cz"), ("q", _esc("q")),
    *zip("abeEfnrtv\\'\"?", "\a\b\x1b\x1b\f\n\r\t\v\\'\"?"),
)
BODIES = [("p" + (code if code == "plain" else _esc(code)) + "!", "p" + expected + ("!" if expected else ""))
          for code, expected in WORDS]


def test_words():
    for body, expected in BODIES:
        assert guards._bash_ansi_c(body) == expected, body
    assert guards._bash_ansi_c(_esc("x{") + "f" * 100000 + "41}") == "A"
    assert guards._bash_ansi_c(_esc("777")) == "ÿ"
    assert guards._bash_ansi_c(_esc("x{1e9}")) == "é"
    assert guards._bash_ansi_c(_esc("c")) == _esc("c")


def test_bash(tmp_path):
    bash = crew_fixtures.resolve_bash()
    if not bash:
        pytest.skip("bash version unavailable (no usable bash, need 5 or newer)")
    env = crew_fixtures.isolated_home_env(tmp_path, {
        k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ})
    env["LC_ALL"] = "C.UTF-8"

    def run(script):
        return subprocess.run([bash, "--noprofile", "--norc", "-c", script], env=env, cwd=tmp_path,
                              capture_output=True, check=True, timeout=20).stdout

    version = run('printf %s "$BASH_VERSION"').decode("ascii", "strict")
    if int(version.partition(".")[0]) < 5:
        pytest.skip(f"bash {version}, need 5 or newer")
    script = r"printf '%s\0' " + " ".join(_quote(body) for body, _ in BODIES)
    assert run(script) == b"".join(guards._bash_ansi_c(body).encode("utf-8") + b"\0" for body, _ in BODIES)


def test_word_end():
    for key in ("s05a", "s05b", "s05c"):
        cmd = ROWS[key][0]
        guards.set_ansi_reading(True)
        word, end = cloud._read_ansi_c(cmd, 0)
        assert word == fill("@L@")
        assert word + cmd[end:] == ROWS[key][1]


def test_earlier():
    body = _esc("x41") + _esc("q") + _esc("n") + _esc("'")
    assert guards._ansi_c_decode(body) == "A" + _esc("q") + "\n'"
    assert cloud._read_ansi_c(_quote(body), 0) == ("x41q\n'", len(body) + 3)


def _read(repo, cmd, tool="Bash"):
    cloud._ADDED.update(on=True, seen=False)
    args = (repo, tool, cmd, {"cwd": repo}, "block")
    full = cloud._evaluate_read(*args)
    if not cloud._ADDED["seen"]:
        return full
    cloud._ADDED["on"] = False
    try:
        return cloud._stricter(cloud._evaluate_read(*args), full)
    finally:
        cloud._ADDED["on"] = True


def test_seeded(repo):
    rng = random.Random(425)
    decisions = set()
    for _ in range(320):
        key = rng.choice(list(ROWS))
        cmd = rng.choice(ROWS[key])
        words = [_quote(rng.choice(("ok", "a", "", _esc("t"), _esc("x{41}"), _esc("000"), _esc("q"))))
                 for _ in range(rng.randrange(1, 5))]
        cmd = rng.choice((cmd + " " + " ".join(words), "echo " + " ".join(words) + "; " + cmd))
        tool = _tool(key)
        guards.set_ansi_reading(False)
        earlier = _read(repo, cmd, tool)
        guards.set_ansi_reading(True)
        both = cloud._stricter(earlier, _read(repo, cmd, tool))
        actual = _judge(repo, cmd, tool)
        decisions.add(earlier["decision"])
        if earlier["decision"] == "deny":
            assert actual == "deny"
        assert actual == both["decision"]
    assert {"allow", "deny"} <= decisions


def test_cache(repo):
    cmd = ROWS["s09a"][0]
    guards.set_ansi_reading(False)
    assert _read(repo, cmd)["decision"] == "allow"
    readers = [f for f in vars(guards).values() if hasattr(f, "cache_info")]
    assert any(f.cache_info().currsize for f in readers)
    guards.set_ansi_reading(True)
    assert not any(f.cache_info().currsize for f in readers)
    assert _read(repo, cmd)["decision"] == "deny"


def test_dispatch_cache(repo):
    cmd = ROWS["s15a"][0]
    guards.set_ansi_reading(False)
    assert _read(repo, cmd)["decision"] == "allow"
    assert dispatch.dispatch_read(cmd, "bash")[0] == "none"
    assert dispatch._dispatch_mentions(cmd, "bash")[0] is None
    guards.set_ansi_reading(True)
    assert dispatch._dispatch_mentions(cmd, "bash")[0] is not None
    assert _read(repo, cmd)["decision"] == "deny"
    assert dispatch.dispatch_read(cmd, "bash")[0] != "none"


def test_repeat(repo, monkeypatch):
    cmd = ROWS["s01"][0]
    reader = functools.lru_cache()(guards._ansi_c_decode)
    monkeypatch.setattr(guards, "_extra_reader", reader, raising=False)
    original = cloud._evaluate_read

    def checked(*args):
        assert not guards._ANSI["differs"]
        assert not reader.cache_info().currsize
        return original(*args)

    monkeypatch.setattr(cloud, "_evaluate_read", checked)
    for _ in range(2):
        reader(_esc("x{41}"))
        assert guards._ANSI["differs"]
        assert _judge(repo, cmd) == "deny"


@pytest.mark.parametrize("raises", [False, True])
def test_restore(repo, monkeypatch, raises):
    cmd = ROWS["s15a"][0]
    before = dispatch.dispatch_read(cmd, "bash")
    assert before[0] == "none"
    original = cloud._evaluate_read

    def checked(*args):
        result = original(*args)
        if raises and guards._ANSI["bash"]:
            raise RuntimeError("second reading")
        return result

    monkeypatch.setattr(cloud, "_evaluate_read", checked)
    if raises:
        with pytest.raises(RuntimeError, match="second reading"):
            _judge(repo, cmd)
    else:
        assert _judge(repo, cmd) == "deny"
    assert guards._ANSI == {"bash": False, "differs": False}
    assert dispatch.dispatch_read(cmd, "bash") == before


def test_trigger(repo, monkeypatch):
    calls = []
    original = cloud._evaluate_read

    def count(*args):
        calls.append(guards._ANSI["bash"])
        return original(*args)

    monkeypatch.setattr(cloud, "_evaluate_read", count)
    for key, wanted in (("h01b", [False]), ("h01a", [False, True]), ("s01", [False, True])):
        calls.clear()
        _judge(repo, ROWS[key][0], _tool(key))
        assert calls == wanted


@pytest.mark.parametrize("on", [False, True])
def test_additions(repo, monkeypatch, on):
    calls = []

    def judge(*_args):
        bash, added = guards._ANSI["bash"], cloud._ADDED["on"]
        calls.append((bash, added))
        guards._ansi_c_decode(_esc("x{41}"))
        if bash and added:
            cloud._ADDED["seen"] = True
        return {"decision": "deny" if bash and added == on else "allow"}

    monkeypatch.setattr(cloud, "_evaluate_read", judge)
    assert _judge(repo, ROWS["h01a"][0]) == "deny"
    assert calls == [(False, True), (True, True), (True, False)]


def test_open_word():
    text = "echo $'abc" + chr(92)
    unsure = []
    cloud._lex_bash(text, unsure)
    assert unsure == ["a $'...' that never closes"]
    assert cloud._read_ansi_c(text, 5) == (text[7:], len(text) + 1)


def test_anchors():
    assert len({row[0] for row in MUTATIONS}) == len(MUTATIONS)
    for label, target, find, _, case in MUTATIONS:
        with open(target, encoding="utf8", errors="strict", newline=None) as stream:
            assert stream.read().count(find) == 1, label
        assert case.split("::")[1].split("[")[0] in globals()
