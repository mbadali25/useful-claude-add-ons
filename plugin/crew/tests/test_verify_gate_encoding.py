"""The gate reads and writes UTF-8 whatever the machine's own code page is (CLDDEV-364).

On Windows python writes to a pipe in the ANSI code page (cp1252 on most
machines), and isolated mode (`-I`) and `-E` ignore PYTHONUTF8. One tracked file
with a name outside that page stopped the matcher, so no rule ran; a declared
`env` value outside it was dropped; a name the page can hold, but differently,
was fingerprinted as a file that is not there.

MUST-BLOCK: a failing rule whose command holds such a character, a command or a
declared environment that cannot be read back, and an edit to a file with such a
name after a clean run. MUST-ALLOW: the same shapes with nothing wrong.

Most cases can only fail on Windows: a Linux locale is UTF-8 already. The cases
that take `other_locale` build one that is not, and run in it.
"""
import json
import os
import re
import subprocess
import sys

import pytest

import crew_fixtures

import context  # noqa: F401  pylint: disable=unused-import

import review_gate
import verify_fingerprint

_SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access
_SH = os.path.join(_SCRIPTS, "verify-gate.sh")
_BASH = crew_fixtures.resolve_bash()
_TIMEOUT = crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S
needs_bash = pytest.mark.skipif(_BASH is None, reason="needs bash")

_CJK = "\u4e2d"
_E_ACUTE = "\u00e9"
# Outside cp1252; private use; a UTF-8 byte cp1252 leaves undefined (0x81); inside cp1252.
_CHARS = [pytest.param(_CJK, id="cjk"), pytest.param("\uf022", id="private-use"),
          pytest.param("\u00c1", id="a-acute"), pytest.param(_E_ACUTE, id="e-acute")]


def _env(**extra):
    env = dict(os.environ, **extra)
    for name in ("PYTHONUTF8", "PYTHONIOENCODING"):
        env.pop(name, None)
    return env


@pytest.fixture(name="other_locale")
def _other_locale(tmp_path):
    """The environment of a Linux machine whose locale is ISO-8859-1. Empty on Windows,
    where the code page already is not UTF-8, and on macOS, where names always are."""
    if not sys.platform.startswith("linux"):
        return {}
    folder = tmp_path / "locales"
    folder.mkdir()
    name = "en_US.ISO-8859-1"
    try:
        subprocess.run(["localedef", "-i", "en_US", "-f", "ISO-8859-1", str(folder / name)],
                       capture_output=True, check=False, timeout=_TIMEOUT)
    except FileNotFoundError:
        pytest.skip("needs localedef")
    env = {"LOCPATH": str(folder), "LC_ALL": name, "LANG": name}
    seen = subprocess.run([sys.executable, "-c", "import sys; print(sys.getfilesystemencoding())"],
                          env=_env(**env), capture_output=True, check=True, timeout=_TIMEOUT)
    if seen.stdout.strip() != b"iso8859-1":
        pytest.skip("could not build an ISO-8859-1 locale (needs the `locales` package)")
    return env


def _git(root, *args):
    subprocess.run(("git",) + args, cwd=root, check=True, capture_output=True, timeout=_TIMEOUT)


def _repo(tmp_path, *rules, files=()):
    """A repo with a committed `a.py`, the rules, and each of `files`."""
    root = tmp_path / "repo"
    (root / ".crew").mkdir(parents=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    (root / "a.py").write_text("x = 1", encoding="utf-8")
    for name, text in files:
        (root / name).write_bytes(text.encode("utf-8"))
    (root / ".crew" / "verify.json").write_text(json.dumps(
        {"version": 1, "rules": list(rules), "default": [], "unmapped": "warn"}), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture")
    return root


def _rule(run, **extra):
    return dict({"paths": ["a.py"], "seconds": 1, "run": [run], "reach": "local"}, **extra)


def _run(root, *args, script=_SH, **extra):
    """(exit code, stderr) of the gate, read as UTF-8."""
    done = crew_fixtures.run_gate([_BASH, str(script), *args], input=b"{}", cwd=str(root),
                                  env=_env(CLAUDE_PROJECT_DIR=str(root), **extra),
                                  capture_output=True, timeout=_TIMEOUT)
    return done.returncode, done.stderr.decode("utf-8", "backslashreplace")


# --- the matcher ---------------------------------------------------------------

@needs_bash
@pytest.mark.parametrize("char", _CHARS)
def test_an_unmatched_file_name_does_not_stop_the_matcher(tmp_path, char):
    root = _repo(tmp_path, _rule("echo ran > ../ran.txt"), files=[(f"x{char}.txt", "1")])

    code, err = _run(root, "--ci")

    assert code == 0, err
    assert (tmp_path / "ran.txt").is_file(), err
    assert "could not RUN the matcher" not in err


@needs_bash
@pytest.mark.parametrize("char", _CHARS)
def test_an_unmapped_file_is_named_intact(tmp_path, char):
    root = _repo(tmp_path, _rule("true"), files=[(f"x{char}.txt", "1")])
    path = root / ".crew" / "verify.json"
    path.write_text(path.read_text(encoding="utf-8").replace('"warn"', '"fail"'), encoding="utf-8")

    code, err = _run(root, "--ci")

    assert code == 2, err
    assert "UNMAPPED CHANGES" in err
    assert f"x{char}.txt" in err


@needs_bash
def test_a_name_that_is_not_utf_8_does_not_stop_the_matcher(tmp_path):
    """Put straight into the index, which holds any bytes on every platform."""
    root = _repo(tmp_path, _rule("true"))
    blob = subprocess.run(["git", "hash-object", "a.py"], cwd=root, check=True,
                          capture_output=True, timeout=_TIMEOUT).stdout.strip()
    subprocess.run(["git", "update-index", "--index-info"], cwd=root, check=True,
                   capture_output=True, input=b"100644 " + blob + b"\tx\xff.txt\n", timeout=_TIMEOUT)

    code, err = _run(root, "--ci")

    assert code == 0, err


# --- the command and its environment ---------------------------------------------

@needs_bash
@pytest.mark.parametrize("char", _CHARS)
def test_a_failing_command_still_fails(tmp_path, char):
    root = _repo(tmp_path, _rule(f"exit 1 # {char}"))

    code, err = _run(root, "--ci")

    assert code == 2, err
    assert f"VERIFY FAILED: exit 1 # {char}" in err


@needs_bash
@pytest.mark.parametrize("char", _CHARS)
def test_a_command_reaches_the_shell_byte_for_byte(tmp_path, char):
    root = _repo(tmp_path, _rule(f'test "{char}" = "$(cat k)"'), files=[("k", char)])

    code, err = _run(root, "--ci")

    assert code == 0, err


@needs_bash
@pytest.mark.parametrize("char", _CHARS)
def test_a_declared_value_reaches_the_rule(tmp_path, char):
    root = _repo(tmp_path, _rule('test "$ENV" = "$(cat k)"', env={"ENV": char}),
                 files=[("k", char)])

    code, err = _run(root, "--ci", ENV="other")

    assert code == 0, err


@needs_bash
@pytest.mark.parametrize("half", ["\udc80", "\ud800"], ids=["low", "high"])
def test_a_declared_value_that_cannot_be_written_fails_the_rule(tmp_path, half):
    """Half of a surrogate pair is legal in JSON and has no UTF-8 form."""
    root = _repo(tmp_path, _rule("echo ran > ../ran.txt", env={"ENV": "x", "KUBECONFIG": half}))

    code, err = _run(root, "--ci", ENV="other")

    assert code == 2, err
    assert "VERIFY FAILED: echo ran" in err
    assert "its declared environment could not be read back" in err
    assert not (tmp_path / "ran.txt").exists(), "the rule ran without the values it declares"


@needs_bash
def test_an_empty_command_with_an_environment_fails(tmp_path):
    root = _repo(tmp_path, _rule("", env={"ENV": "x"}))
    (root / "a.py").write_text("x = 2", encoding="utf-8")

    code, err = _run(root)

    assert code == 2, err
    assert "its command is empty" in err


@needs_bash
@pytest.mark.parametrize("half", ["\udc80", "\ud800"], ids=["low", "high"])
@pytest.mark.parametrize("where", ["run", "always", "default"])
def test_a_command_holding_half_a_surrogate_pair_is_refused(tmp_path, half, where):
    """It has no UTF-8 form, and python writes the low half as one raw byte."""
    command = "echo ran > ../ran.txt # " + half
    root = _repo(tmp_path, _rule(command if where == "run" else "true"))
    path = root / ".crew" / "verify.json"
    spec = json.loads(path.read_text(encoding="utf-8"))
    if where != "run":
        spec[where] = [command]
    path.write_text(json.dumps(spec), encoding="utf-8")

    code, err = _run(root, "--ci")

    assert code == 2, err
    assert "half of a surrogate pair" in err
    assert not (tmp_path / "ran.txt").exists()


# --- the fingerprint -----------------------------------------------------------------

def _digest(root, *names, **extra):
    """The digest the gate's own call gives for a list of UTF-8 names."""
    done = subprocess.run(
        [sys.executable, "-E", "-s", os.path.join(_SCRIPTS, "verify_fingerprint.py"), str(root)],
        input="".join(n + "\n" for n in names).encode("utf-8"), capture_output=True, check=True,
        env=_env(**extra), timeout=_TIMEOUT)
    return done.stdout.decode("ascii").strip()


def test_a_name_is_opened_by_its_utf_8_bytes_on_posix(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(os, "name", "posix")
        got = verify_fingerprint.on_disk("r", "x\u00e9.txt")

    assert got == os.path.join(b"r", b"x\xc3\xa9.txt")


@pytest.mark.parametrize("char", _CHARS)
def test_an_edit_moves_the_fingerprint_in_another_locale(tmp_path, other_locale, char):
    name = f"x{char}.txt"
    root = _repo(tmp_path)
    (root / name).write_text("one", encoding="utf-8")
    before = _digest(root, name, **other_locale)
    (root / name).write_text("two", encoding="utf-8")

    after = _digest(root, name, **other_locale)

    assert before and after and before != after


def test_an_edit_in_a_submodule_moves_the_fingerprint_in_another_locale(tmp_path, other_locale):
    root = _repo(tmp_path)
    sub = root / f"s{_E_ACUTE}"
    sub.mkdir()
    _git(sub, "init", "-q")
    (sub / "a.txt").write_text("one", encoding="utf-8")
    _git(sub, "add", "-A")
    _git(sub, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "-m", "s")
    _git(root, "add", "-A")
    (sub / "a.txt").write_text("two", encoding="utf-8")
    before = _digest(root, sub.name, **other_locale)
    (sub / "a.txt").write_text("three", encoding="utf-8")

    after = _digest(root, sub.name, **other_locale)

    assert before and after and before != after


@needs_bash
@pytest.mark.parametrize("char", _CHARS)
def test_stop_runs_again_after_an_edit_in_another_locale(tmp_path, other_locale, char):
    name = f"x{char}.txt"
    root = _repo(tmp_path, _rule("grep -q good x*.txt", paths=["x*.txt"]))
    (root / name).write_text("good", encoding="utf-8")
    code, err = _run(root, **other_locale)
    assert code == 0, err
    (root / name).write_text("bad", encoding="utf-8")

    code, err = _run(root, **other_locale)

    assert code == 2, err


def test_a_mode_change_moves_the_tree_snapshot_in_another_locale(tmp_path, other_locale):
    """The tree-pass cache reads types and modes by name, apart from the fingerprint."""
    root = _repo(tmp_path, files=[(f"x{_E_ACUTE}.txt", "one")])
    _git(root, "config", "core.fileMode", "false")
    path = root / f"x{_E_ACUTE}.txt"

    def snapshot():
        done = subprocess.run(
            [sys.executable, os.path.join(_SCRIPTS, "verify_record.py"), "tree-snapshot",
             "--stable"], cwd=str(root), env=_env(**other_locale), capture_output=True,
            check=False, stdin=subprocess.DEVNULL, timeout=_TIMEOUT)
        return done.stdout.strip()

    path.chmod(0o644)
    before = snapshot()
    path.chmod(0o444)
    after = snapshot()
    path.chmod(0o644)

    assert before and after and before != after


@pytest.mark.parametrize("char", _CHARS)
def test_an_untracked_edit_moves_the_fingerprint(tmp_path, char):
    name = f"x{char}.txt"
    root = _repo(tmp_path)
    (root / name).write_text("one", encoding="utf-8")
    before = _digest(root, name)
    (root / name).write_text("two", encoding="utf-8")

    after = _digest(root, name)

    assert before and after and before != after


@pytest.mark.parametrize("char", _CHARS)
def test_a_staged_edit_moves_the_fingerprint(tmp_path, char):
    """The index half: the file on disk is put back, the staged copy is not."""
    name = f"x{char}.txt"
    root = _repo(tmp_path, files=[(name, "one")])
    before = _digest(root, name)
    (root / name).write_text("two", encoding="utf-8")
    _git(root, "add", "-A")
    (root / name).write_text("one", encoding="utf-8")

    after = _digest(root, name)

    assert before and after and before != after


@pytest.mark.parametrize("char", _CHARS)
def test_a_submodules_listing_keeps_the_name(tmp_path, char):
    root = _repo(tmp_path)
    (root / f"x{char}.txt").write_text("one", encoding="utf-8")

    assert f"x{char}.txt" in verify_fingerprint._sub_changed(str(root))  # pylint: disable=protected-access


@needs_bash
@pytest.mark.parametrize("char", _CHARS)
def test_stop_runs_again_after_an_edit(tmp_path, char):
    name = f"x{char}.txt"
    root = _repo(tmp_path, _rule("grep -q good x*.txt", paths=["x*.txt"]))
    (root / name).write_text("good", encoding="utf-8")
    code, err = _run(root)
    assert code == 0, err
    code, err = _run(root)
    assert code == 0 and "SKIPPED, not re-run" in err, err
    (root / name).write_text("bad", encoding="utf-8")

    code, err = _run(root)

    assert code == 2, err
    assert "VERIFY FAILED" in err


@needs_bash
@pytest.mark.parametrize("char", _CHARS)
def test_the_review_reads_the_same_tree_as_the_gate(tmp_path, char):
    """`/crew:review` recomputes the gate's digest from a listing of its own."""
    root = _repo(tmp_path, _rule("true", paths=["x*.txt"]))
    (root / f"x{char}.txt").write_text("one", encoding="utf-8")
    code, err = _run(root)
    assert code == 0, err

    assert review_gate.gate_state(str(root))[0] == review_gate.VERIFIED
    (root / f"x{char}.txt").write_text("two", encoding="utf-8")
    assert review_gate.gate_state(str(root))[0] == review_gate.UNVERIFIED


def test_a_name_git_cannot_spell_never_matches_a_fingerprint(tmp_path):
    """Git for Windows lists `x\\ud800.txt` as `x\\ufffd.txt`, which names no file."""
    root = _repo(tmp_path)

    assert _digest(root, "x\ufffd.txt") != _digest(root, "x\ufffd.txt")
    (root / "x\ufffd.txt").write_text("a file really called that", encoding="utf-8")
    assert _digest(root, "x\ufffd.txt") == _digest(root, "x\ufffd.txt")


@pytest.mark.parametrize("name", ['"x\\t.txt"', '"x\\"y.txt"', "x" * 300],
                         ids=["quoted-tab", "quoted-quote", "too-long"])
def test_a_name_that_cannot_be_opened_never_matches_a_fingerprint(tmp_path, name):
    """Git quotes a name holding a control character, a quote or a backslash."""
    root = _repo(tmp_path)

    assert _digest(root, name) != _digest(root, name)


def test_a_path_past_the_windows_limit_never_matches_there(tmp_path):
    """Windows says "not found" for it, there or not; elsewhere not found is an answer."""
    root = _repo(tmp_path)
    name = "/".join(["d" * 100] * 3 + ["x.txt"])

    assert (_digest(root, name) != _digest(root, name)) == (os.name == "nt")


def test_a_file_that_is_there_but_cannot_be_read_never_matches(tmp_path, monkeypatch):
    path = tmp_path / "x.txt"
    path.write_text("one", encoding="utf-8")

    def refuse(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied")

    digest = verify_fingerprint._file_digest  # pylint: disable=protected-access
    monkeypatch.setattr(verify_fingerprint, "open", refuse, raising=False)

    assert digest(str(path)) != digest(str(path))


def test_a_deleted_file_and_a_folder_still_match(tmp_path):
    """MUST-ALLOW: these are known states, so an unchanged tree is still skipped."""
    root = _repo(tmp_path)
    (root / "folder").mkdir()

    assert _digest(root, "gone.txt", "folder/", "a.py/child") == \
        _digest(root, "gone.txt", "folder/", "a.py/child")


@needs_bash
@pytest.mark.parametrize("raw", [b"x\xe9.txt", b"x\x81.txt"], ids=["e9", "81"])
def test_stop_runs_again_after_an_edit_to_an_ignored_raw_name(tmp_path, raw):
    """Git for Windows checks such a name out under another one. An ignore rule hides
    that file, so the tracked name, which opens nothing, is all git lists."""
    if sys.platform == "darwin":
        pytest.skip("macOS cannot hold a name that is not UTF-8")
    root = _repo(tmp_path, _rule("grep -q good x*.txt", paths=["x*"]))
    blob = subprocess.run(["git", "hash-object", "-w", "a.py"], cwd=root, check=True,
                          capture_output=True, timeout=_TIMEOUT).stdout.strip()
    subprocess.run(["git", "update-index", "--index-info"], cwd=root, check=True,
                   capture_output=True, input=b"100644 " + blob + b"\t" + raw + b"\n",
                   timeout=_TIMEOUT)
    _git(root, "commit", "-q", "-m", "raw")
    _git(root, "checkout-index", "-a", "-f")
    (root / ".git" / "info" / "exclude").write_text("*.txt\n", encoding="utf-8")
    folder = os.fsencode(str(root))
    path = os.path.join(folder, [n for n in os.listdir(folder) if n.startswith(b"x")][0])
    with open(path, "wb") as handle:
        handle.write(b"good")
    code, err = _run(root)
    assert code == 0, err
    with open(path, "wb") as handle:
        handle.write(b"bad!")

    code, err = _run(root)

    assert code == 2, err


# --- the helpers' own output ----------------------------------------------------------

@needs_bash
def test_the_scope_report_is_given_the_names_intact(tmp_path):
    """Through a stand-in for the report that prints what it read."""
    root = _repo(tmp_path, _rule("true"), files=[(f"x{_CJK}.txt", "1")])
    probe = tmp_path / "scripts"
    probe.mkdir()
    gate = _gate_copy(probe)
    (probe / "scope_report.py").write_text(
        "import sys\nsys.stderr.write('scope: ' + ascii(sys.stdin.read()) + '\\n')\n",
        encoding="utf-8")

    _, err = _run(root, "--ci", script=gate)

    assert "x\\u4e2d.txt" in err, err


def _gate_copy(folder, change=None):
    """The gate and its helpers in `folder`, with `change` made to the script."""
    for name in os.listdir(_SCRIPTS):
        path = os.path.join(_SCRIPTS, name)
        if os.path.isfile(path):
            with open(path, "rb") as source:
                (folder / name).write_bytes(source.read())
    gate = folder / "verify-gate.sh"
    if change:
        text = gate.read_text(encoding="utf-8")
        assert text.count(change[0]) == 1, change[0]
        gate.write_text(text.replace(*change), encoding="utf-8", newline="\n")
    return gate


def test_a_not_verified_reminder_is_still_printed(tmp_path):
    root = _repo(tmp_path, _rule(f"deploy {_CJK}", reach="network"))
    env = _env()
    helper = [sys.executable, "-E", "-s", os.path.join(_SCRIPTS, "verify_record.py")]
    with open(root / ".crew" / "verify.json", encoding="utf-8") as handle:
        key = _record().rule_key(json.load(handle)["rules"][0])
    payload = {"sha": "", "all": False, "cmd_log": [], "matched_rules": [
        {"key": key, "ri": 0, "label": f"rules[0]: deploy {_CJK}", "kind": "reach_declared",
         "reason": "declared reach: network", "cmds": [], "unknown": False}]}
    subprocess.run([*helper, "sync"], input=json.dumps(payload).encode("ascii"), cwd=str(root),
                   env=env, capture_output=True, check=True, timeout=_TIMEOUT)

    done = subprocess.run([*helper, "report"], cwd=str(root), env=env, capture_output=True,
                          check=False, stdin=subprocess.DEVNULL, timeout=_TIMEOUT)

    assert done.returncode == 0, done.stderr
    assert f"deploy {_CJK}" in done.stdout.decode("utf-8")


def _record():
    import verify_record  # pylint: disable=import-outside-toplevel
    return verify_record


def test_pricing_prints_a_path_outside_the_code_page(tmp_path):
    folder = tmp_path / _CJK
    folder.mkdir()
    target = folder / "verify.json"
    target.write_text(json.dumps({"rules": [{"run": ["true"], "reach": "local"}]}),
                      encoding="utf-8")

    done = subprocess.run([sys.executable, "-E", "-s", os.path.join(_SCRIPTS, "verify_price.py"),
                           str(target)], cwd=str(tmp_path), env=_env(), capture_output=True,
                          check=False, stdin=subprocess.DEVNULL, timeout=_TIMEOUT)

    assert done.returncode == 0, done.stderr
    assert f"{_CJK}{os.sep}verify.json" in done.stdout.decode("utf-8")


def test_the_trust_status_prints_a_path_outside_the_code_page(tmp_path):
    root = tmp_path / _CJK
    root.mkdir()
    home = tmp_path / "home"
    home.mkdir()

    done = subprocess.run(
        [sys.executable, "-E", "-s", os.path.join(_SCRIPTS, "verify_trust.py"), "status",
         "--root", str(root)], env=_env(HOME=str(home), USERPROFILE=str(home)),
        cwd=str(tmp_path), capture_output=True, check=False, stdin=subprocess.DEVNULL,
        timeout=_TIMEOUT)

    assert done.returncode == 0, done.stderr
    assert _CJK in done.stdout.decode("utf-8")


# --- every step, not only the ones above ------------------------------------------------

def test_every_inline_step_of_the_gate_is_in_utf_8_mode():
    """`-X utf8` holds under `-I`, and covers argv as well as the streams."""
    with open(_SH, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    calls = [line for line in lines
             if not line.lstrip().startswith("#") and re.search(r'"\$PY" .*-I\b', line)]

    assert len(calls) >= 6
    assert [line.strip() for line in calls if '"$PY" -X utf8 -I ' not in line] == []


@needs_bash
def test_an_environment_step_that_dies_fails_the_rule(tmp_path):
    """MUST-BLOCK whatever the reason: no answer is not `nothing declared`."""
    root = _repo(tmp_path, _rule("echo ran > ../ran.txt", env={"ENV": "declared"}))
    folder = tmp_path / "scripts"
    folder.mkdir()
    gate = _gate_copy(folder, ('    spec = json.loads(sys.stdin.read())\n', "    sys.exit(1)\n"))

    code, err = _run(root, "--ci", script=gate, ENV="other")

    assert code == 2, err
    assert "its declared environment could not be read back" in err
    assert not (tmp_path / "ran.txt").exists()
