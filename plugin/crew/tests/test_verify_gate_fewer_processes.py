"""`verify-gate.sh`'s two process-free shortcuts answer as the forms they replace (CLDDEV-337).

`gate_safe_path` resolves each PATH entry without a subshell, and
`_crew_gate_session_fast` reads the session id without grep, sed, tr and wc. Both
decide something the gate leans on: which directories may supply the interpreter
that decides trust, and whether a repeated failure may be shortened. So each is
compared here with the form it replaced, on the inputs where the two could part:
the ORACLES below are main's code at 667f44385, not a description of it.
CLDDEV-351 made the walk stricter than that oracle on purpose: `stricter` names the
entries only the oracle keeps, and nothing may be kept that the oracle does not keep.
"""
import json
import os
import random
import re
import subprocess

import pytest

import crew_fixtures

import context  # noqa: F401  pylint: disable=unused-import

_ROOT = context._ROOT  # pylint: disable=protected-access
_SH = os.path.join(_ROOT, "hooks", "scripts", "verify-gate.sh")
_BASH = crew_fixtures.resolve_bash()
_T = crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S

pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")

# One PATH entry's real directory, and how it was compared, as main worked it out.
_OLD_ENTRY = (
    "    _tpd=$(CDPATH='' cd -- \"$_tentry\" 2>/dev/null && pwd -P) || continue\n"
    '    case "$_tpd/" in "$_tpr"/*) continue ;; esac\n'
    '    [ -n "$_tmain" ] && case "$_tpd/" in "$_tmain"/*) continue ;; esac\n')


def _function(name):
    with open(_SH, encoding="utf-8") as handle:
        text = handle.read()
    start = text.index(f"\n{name}() {{\n") + 1
    return text[start:text.index("\n}\n", start) + 3]


def _old_safe_path():
    """gate_safe_path with main's one-subshell-per-entry loop put back."""
    body = _function("gate_safe_path")
    start, end = body.index('  _tback="$_tpr"\n'), body.index('  _tsafe="" _tentry=""\n')
    body = body[:start] + body[end:]
    start = body.index('    _tpd=""\n')
    end = body.index('    _tsafe="${_tsafe:+$_tsafe:}$_tentry"\n')
    return (body[:start] + _OLD_ENTRY + body[end:]).replace("gate_safe_path()", "old_safe_path()", 1)


def _new_safe_path():
    return _function("gate_dir_outside") + _function("gate_safe_path")


def _bash(tmp_path, program, cwd, *args, env=None, stdin=b""):
    script = tmp_path / "probe.sh"
    script.write_bytes(program.encode("utf-8"))
    return subprocess.run([_BASH, script.as_posix(), *args], cwd=str(cwd), check=False, input=stdin,
                          env=dict(os.environ, **(env or {})), capture_output=True, timeout=_T)


def _git(root, *args):
    subprocess.run(("git",) + args, cwd=root, check=True, capture_output=True, timeout=_T)


def _repo(root):
    (root / "bin").mkdir(parents=True)
    _git(root, "init", "-q")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "commit", "-q", "--allow-empty", "-m", "fixture")
    return root


# $1 is the fixture directory. Links are made by the shell: MSYS=winsymlinks:lnk gives
# Git Bash a real link without the Windows symlink privilege. A link that could not be
# made is reported, and the test fails on it, so a case never drops out unseen.
_ENTRIES = r'''
export MSYS=winsymlinks:lnk CYGWIN=winsymlinks:lnk
here=$(pwd -P)
base=$(cd "$1" && pwd -P)
mkdir -p "$base/out/bin" "$base/out/deep/bin" "$base/repo-sibling/bin" "$base/with space/bin" \
  "$base/repo/bin" "$base/repo/sub/deep" "$base/repo/bin/bin"
printf 'x' > "$base/a-file"
link() { ln -s "$1" "$2" 2>/dev/null; [ -L "$2" ] || echo "NO-LINK $2"; }
link "$here/bin" "$base/out/into-repo"
link "$base/repo/bin" "$base/out/into-main"
link "$base/out/bin" "$here/out-of-repo"
link "$here/sub/deep" "$base/out/deep-link"
link "$base/out/deep/bin" "$here/hop"
link "$base/nowhere" "$base/out/dangling"
link /proc/self/cwd "$base/out/cwd-link"
entries=(
  "$base/out/bin" "$base/out/bin/" "$base//out///bin" "/" "//"
  "bin" "./bin" "../out/bin" "." "" "~" "-" "C"
  "$base/missing" "$base/a-file" "$base/out/dangling"
  "$here" "$here/" "$here/bin" "$here/bin/../bin" "$here/missing" "$here-sibling/bin"
  "$base/repo" "$base/repo/bin" "$base/repo-sibling/bin"
  "$base/out/into-repo" "$base/out/into-main" "$here/out-of-repo"
  "$base/out/deep-link/../../bin" "$here/hop/.." "$here/hop/../bin"
  "$here/../out/bin" "$base/out/../repo/bin" "$base/with space/bin" "$base/out/bin"$'\n'
  "$here"$'\n' "$base/*" "$base/out/[b]in" "$base/out\\bin"
  "/usr/bin" "/proc/self/cwd" "/proc/self/cwd/bin" "$base/out/cwd-link" "$base/out/cwd-link/bin"
  "/proc/self/cwd/../out/bin" "/dev/fd" "/usr/bin"
)
stricter=("$base/out/deep-link/.." "$base/out/deep-link/../bin")
'''

_COMPARE = r'''
bad=0 kept=0
check() {
  local want got want_rc=0 got_rc=0
  GATE_USER_PATH="${2-$1}"
  want=$(old_safe_path x 2>&1) || want_rc=$?
  GATE_USER_PATH="$1"
  got=$(gate_safe_path x 2>&1) || got_rc=$?
  [ -z "$want" ] || kept=$((kept + 1))
  if [ "$want" != "$got" ] || [ "$want_rc" -ne "$got_rc" ]; then
    bad=$((bad + 1)); printf 'DIFFERS for [%q]: main rc=%s [%q], now rc=%s [%q]\n' "$1" "$want_rc" "$want" "$got_rc" "$got"
  fi
}
# Alone, then after an entry elsewhere: an answer must not depend on the entry before it.
for e in "${entries[@]}"; do check "$e"; check "$base/out/deep:$e:/usr/bin"; done
all=""
for e in "${entries[@]}"; do all="$all:$e"; done
check "$all"
check ""
for e in "${stricter[@]}"; do
  GATE_USER_PATH="$e"
  [ -n "$(old_safe_path x 2>&1)" ] || echo "DIFFERS: main does not keep $e"
  check "$e" ""; check "$base/out/deep:$e:/usr/bin" "$base/out/deep:/usr/bin"
done
echo "bad=$bad kept=$kept"
'''


@pytest.mark.parametrize("where", ["checkout", "linked worktree", "through a link"])
def test_the_path_the_interpreter_is_searched_on_is_the_one_main_worked_out(tmp_path, where):
    main = _repo(tmp_path / "repo")
    cwd = main
    enter = ""
    if where == "linked worktree":
        cwd = tmp_path / "lane"
        _git(main, "worktree", "add", "-q", str(cwd), "-b", "lane")
        (cwd / "bin").mkdir()
        (cwd / "sub" / "deep").mkdir(parents=True)
    elif where == "through a link":
        enter = ('export MSYS=winsymlinks:lnk CYGWIN=winsymlinks:lnk\nln -s "$PWD" "$1/entry" && cd "$1/entry" '
                 '&& [ "$PWD" != "$(pwd -P)" ] || echo NO-LINK entry\n')
    program = enter + _old_safe_path() + _new_safe_path() + _ENTRIES + _COMPARE

    done = _bash(tmp_path, program, cwd, tmp_path.as_posix())

    out = done.stdout.decode("utf-8", "replace")
    assert "NO-LINK" not in out, out
    assert "DIFFERS" not in out, out
    kept = re.search(r"^bad=0 kept=(\d+)$", out, re.M)
    assert kept and int(kept.group(1)) > 40, out + done.stderr.decode("utf-8", "replace")


@pytest.mark.parametrize("entry", ["/proc/self/cwd/bin", "$base/out/cwd-link/bin", "$base/out/into-repo",
                                   "$base/repo/bin", "$base/out/../repo/bin",
                                   "$base/out/deep-link/..", "$base/out/deep-link/../bin"])
def test_an_entry_that_reaches_the_repo_is_stripped_wherever_it_stands(tmp_path, entry):
    """Must-refuse, with no oracle: a repo directory on this PATH could answer the
    trust question for the repo. /proc/self/cwd names whatever directory the walk
    is standing in, so it is stripped only if the walk stands in the repo."""
    main = _repo(tmp_path / "repo")
    program = (_new_safe_path() + _ENTRIES
               + f'GATE_USER_PATH="$base/out/deep:{entry}:/usr/bin"\ngate_safe_path x\n'
               + 'echo "$base/out/deep:/usr/bin"\n')

    done = _bash(tmp_path, program, main, tmp_path.as_posix())

    out = done.stdout.decode("utf-8", "replace")
    assert "NO-LINK" not in out, out
    got, want = out.splitlines()
    assert got == want, done


# How the walk's directory is entered: each leaves $PWD naming it in another way.
_ENTERED = {
    "process link": "cd /proc/self/cwd",
    "link to it": 'ln -s /proc/self/cwd "$1/self"; [ -L "$1/self" ] || echo NO-LINK self\ncd "$1/self"',
    "below it": "cd /proc/self/cwd/bin",
    "below it, same name inside": "mkdir -p bin/bin; cd /proc/self/cwd/bin",
    "newline at the end": 'mkdir -p "$1/twin/bin" "$1/twin"$\'\\n\'/bin; cd "$1/twin"$\'\\n\'',
}


@pytest.mark.parametrize("entered", list(_ENTERED))
def test_the_walk_does_not_depend_on_how_its_directory_was_entered(tmp_path, entered):
    """Every entry is resolved from the directory the walk stands in, whatever $PWD calls
    it. Each is tried after an entry elsewhere: one inside the checkout is dropped, one
    outside is kept, and nothing is kept that main did not keep."""
    main = _repo(tmp_path / "repo")
    program = ("export MSYS=winsymlinks:lnk CYGWIN=winsymlinks:lnk\n" + _ENTERED[entered]
               + ' || echo "NOT ENTERED"\n' + _old_safe_path() + _new_safe_path() + _ENTRIES + r'''
# The real path with a newline at its end kept, which `$(pwd -P)` drops.
real=$(cd -P . && printf "%s." "$PWD"); real="${real%.}"
inside=(/proc/self/cwd /proc/self/cwd/bin "$base/out/cwd-link/bin" "$here/bin" "$real/bin")
outside=(/usr/bin "$base/out/bin")
either=("$base/repo/bin" "$base/twin/bin" /proc/self/cwd/../out/bin)
kept() {
  GATE_USER_PATH="$base/out/deep:$2:/usr/bin"
  case "$("$1" x 2>&1)" in "$GATE_USER_PATH") echo yes ;; "$base/out/deep:/usr/bin") echo no ;; *) echo WRONG ;; esac
}
for e in "${inside[@]}"; do echo "inside $(kept gate_safe_path "$e") $e"; done
for e in "${outside[@]}"; do echo "outside $(kept gate_safe_path "$e") $e"; done
for e in "${inside[@]}" "${outside[@]}" "${either[@]}"; do
  echo "main $(kept old_safe_path "$e") now $(kept gate_safe_path "$e") $e"
done
''')

    done = _bash(tmp_path, program, main, tmp_path.as_posix())

    out = done.stdout.decode("utf-8", "replace")
    assert "NO-LINK" not in out and "NOT ENTERED" not in out and "WRONG" not in out, out
    assert (out.count("inside no "), out.count("outside yes ")) == (5, 2), out
    assert out.count("main ") == 10 and "main no now yes" not in out, out


@pytest.mark.parametrize("project", ["/proc/self/cwd", "link"])
def test_the_whole_gate_strips_the_repo_however_its_directory_is_named(tmp_path, project):
    """End to end, with no oracle: the PATH the gate itself settles on."""
    main = _repo(tmp_path / "repo")
    with open(_SH, encoding="utf-8") as handle:
        text = handle.read()
    # The gate up to where it has set its PATH, then what it chose.
    marker = "# The resolved repo config (T-0096's crew_repo_config_dir"
    assert text.count(marker) == 1
    scripts = os.path.dirname(_SH).replace("\\", "/")
    head = text[:text.index(marker)].replace("${BASH_SOURCE[0]}", scripts + "/verify-gate.sh")
    assert scripts in head
    setup = ('export MSYS=winsymlinks:lnk CYGWIN=winsymlinks:lnk\nln -s /proc/self/cwd "$1/link"\n'
             '[ -L "$1/link" ] || echo NO-LINK link\n'
             f'export CLAUDE_PROJECT_DIR={"/proc/self/cwd" if project != "link" else chr(34) + "$1/link" + chr(34)}\n'
             'set --\nPATH="$PATH:/usr:/proc/self/cwd/bin:/usr/bin"\n')

    done = _bash(tmp_path, setup + head + '\nprintf "%s\\n" "$GATE_PATH_RC" "$GATE_SAFE_PATH"\n', main,
                 tmp_path.as_posix(), stdin=b"{}")

    lines = done.stdout.decode("utf-8", "replace").splitlines()
    assert len(lines) == 2 and lines[0] == "0", done
    assert lines[1].endswith(":/usr:/usr/bin"), lines[1]


def test_a_walk_that_cannot_return_to_the_repo_is_unknown(tmp_path):
    """The one new way to fail: it must refuse, never go on from another directory."""
    main = _repo(tmp_path / "repo")
    # `cd` works until the walk has left the repo, then cannot go back.
    shim = ('cd() { if [ "$1" = -P ] && [ "$2" = -- ] && [ "$_left" = 1 ]; then return 1; fi\n'
            '  case "$*" in "-- /usr/bin") _left=1 ;; esac; builtin cd "$@"; }\n_left=0\n')
    program = shim + _new_safe_path() + 'GATE_USER_PATH=/usr/bin\ngate_safe_path x\necho "rc=$?"\n'

    done = _bash(tmp_path, program, main)

    assert b"rc=13" in done.stdout, done
    assert b"UNKNOWN, not run - nothing was verified" in done.stderr, done


def test_a_walk_that_never_could_return_uses_the_subshell_form(tmp_path):
    main = _repo(tmp_path / "repo")
    shim = 'cd() { [ "$1" = -P ] && return 1; builtin cd "$@"; }\n'
    program = (shim + _new_safe_path()
               + 'GATE_USER_PATH="/usr/bin:$PWD/bin:/nowhere:/usr"\ngate_safe_path x\necho "rc=$?"\n')

    done = _bash(tmp_path, program, main)

    assert done.stdout.decode().splitlines() == ["/usr/bin:/usr", "rc=0"], done


_LONG = "word \\\"quoted\\\" {brace} [list] \\\\ caf\u00e9 \u2014 " * 200
# (label, payload, whether the fast form must decide it itself)
_PAYLOADS = [
    ("plain", b'{"session_id":"s1"}', True),
    ("spaced", b'{ "session_id" \t:  "s1" , "x": 1}', True),
    ("vertical space", b'{"session_id"\x0b:\x0c"s1"}', True),
    ("real shape", json.dumps({"session_id": "0b1c-22", "transcript_path": "C:\\Users\\x\\t.jsonl", "cwd": "C:\\r",
                               "hook_event_name": "Stop", "stop_hook_active": False,
                               "last_assistant_message": "Done. {\"a\": [1]}\n"}).encode(), True),
    ("last message not ASCII", ('{"session_id":"s1","last_assistant_message":"' + _LONG + '"}').encode(), True),
    ("not first", b'{"a":"}{][","b":[1,{"c":2}],"d":{"e":"\\"{"},"session_id":"s1"}', True),
    ("escaped quote before", b'{"a":"\\\\","b":"\\"","session_id":"s1"}', True),
    ("newlines", b'{\r\n  "session_id":\n "s1"\r\n}\n', True),
    ("newline inside the key", b'{"sess\nion_id":"s1"}', True),
    ("empty id", b'{"session_id":""}', True),
    ("id with an escape", b'{"session_id":"a\\"b"}', True),
    ("id not ASCII", '{"session_id":"\u00e9\u2014"}'.encode(), True),
    ("empty", b"", True),
    ("no key", b"{}", True),
    ("nested", b'{"meta":{"session_id":"s1"}}', True),
    ("in a list", b'{"list":[{"session_id":"s1"}]}', True),
    ("open list", b'{"list":["session_id":"s1"', True),
    ("bare", b'"session_id":"s1"', True),
    ("object value", b'{"session_id":{"x":1}}', True),
    ("number value", b'{"session_id":12,"x":"y"}', True),
    ("null value", b'{"session_id":null}', True),
    ("unterminated value", b'{"session_id":"s1', True),
    ("nothing after the key", b'{"session_id"', True),
    ("as a value", b'{"a":"session_id"}', True),
    ("unpaired quote before", b'{"a"","session_id":"s1"}', True),
    ("trailing backslash before", b'{\\"session_id":"s1"}', True),
    ("two keys", b'{"session_id":"s1","meta":{"session_id":"s2"}}', False),
    ("a value, then the key", b'{"a":"session_id","session_id":"s1"}', False),
    ("overlapping keys", b'{"session_id"session_id":"s1"}', False),
    ("long prefix", b'{"a":"' + b"x" * 5000 + b'","session_id":"s1"}', False),
    ("very long", b'{"session_id":"s1","a":"' + b"x" * 70000 + b'"}', False),
    ("wide space before the colon", '{"session_id"\u2003:"s1"}'.encode(), False),
    ("wide space after the colon", '{"session_id":\u3000"s1"}'.encode(), False),
    ("invalid byte after", b'{"session_id":"s1","m":"\xff"}', False),
    ("invalid byte before", b'{"m":"\xff{","session_id":"s1"}', False),
    ("latin-1", b'{"session_id":"s1","m":"caf\xe9"}', False),
    ("split sequence", b'{"session_id":"s1","m":"\xc3a\xa9"}', False),
    ("stray continuation", b'{"session_id":"s1","m":"\xc3\xa9\xa9"}', False),
    ("truncated sequence", b'{"session_id":"s1","m":"\xe2\x80"}', False),
    ("overlong", b'{"session_id":"s1","m":"\xc0\xaf\xe0\x80\xaf"}', False),
    ("surrogate", b'{"session_id":"s1","m":"\xed\xa0\x80"}', False),
    ("four bytes", '{"session_id":"s1","m":"\U0001f600"}'.encode(), False),
]


def _random_payloads(count):
    """Seeded garbage from the pieces the two readers look at."""
    rng = random.Random(337)
    pieces = [b'"session_id"', b'"session_id":"s1"', b'"', b'"', b"{", b"}", b"[", b"]", b":", b" ", b"\\", b"\\\\",
              b'\\"', b",", b"a", b"\n", b"\r", b"\t", "\u00e9".encode(), "\u2014".encode(), b"\xff", b"'", b"*", b"?",
              b"\x01", b"\x7f"]
    return [b"{" + b"".join(rng.choice(pieces) for _ in range(rng.randint(1, 14))) for _ in range(count)]


# One bash for every payload: $1 is the directory holding them. Prints, per payload,
# the slow answer, then the fast one with its status, each as %q.
_SESSION = r'''
i=0
while [ -f "$1/$i" ]; do
  INPUT=""; IFS= read -r -d '' INPUT < "$1/$i"
  CREW_GATE_SESSION=""; _crew_gate_session_slow; slow="$CREW_GATE_SESSION"
  CREW_GATE_SESSION=""; rc=0; _crew_gate_session_fast || rc=$?
  same=0; [ "$slow" = "$CREW_GATE_SESSION" ] && same=1
  printf '%s %s %s %q %q\n' "$i" "$rc" "$same" "$slow" "$CREW_GATE_SESSION"
  i=$((i + 1))
done
e=$'\xc3\xa9'; echo "after ${#e} [${LC_ALL-unset}]"
'''


def _answers(tmp_path, payloads, env):
    folder = tmp_path / "payloads"
    folder.mkdir()
    for index, payload in enumerate(payloads):
        (folder / str(index)).write_bytes(payload)
    program = _function("_crew_gate_session_slow") + _function("_crew_gate_session_fast") + _SESSION
    done = _bash(tmp_path, program, tmp_path, folder.as_posix(), env=env)
    lines = done.stdout.decode("utf-8", "surrogateescape").splitlines()
    rows = [line.split(" ", 4) for line in lines[:-1]]
    assert [row[0] for row in rows] == [str(i) for i in range(len(payloads))], done.stderr
    return rows, lines[-1]


@pytest.mark.parametrize("locale", ["C.UTF-8", "C"])
def test_the_session_id_is_the_one_the_tools_read(tmp_path, locale):
    rows, after = _answers(tmp_path, [p for _, p, _ in _PAYLOADS], {"LC_ALL": locale})

    for (label, _, decides), (_, rc, same, slow, fast) in zip(_PAYLOADS, rows):
        assert rc == ("0" if decides else "1"), f"{label}: fast form returned {rc}"
        if rc == "0":
            assert same == "1", f"{label}: tools read {slow}, fast form read {fast}"
        else:
            assert fast == "''", f"{label}: undecided, yet a session was set: {fast}"
    assert [r[3] for r in rows[:2]] == ["s1", "s1"], "the oracle itself reads nothing"
    # The byte locale the fast form works in must end with it.
    assert after == f"after {1 if locale == 'C.UTF-8' else 2} [{locale}]"


def test_the_session_id_agrees_on_generated_payloads(tmp_path):
    payloads = _random_payloads(120)

    rows, _ = _answers(tmp_path, payloads, {"LC_ALL": "C.UTF-8"})

    wrong = [(payloads[int(i)], slow, fast) for i, rc, same, slow, fast in rows if rc == "0" and same != "1"]
    assert not wrong, wrong[:3]
    assert sum(rc == "0" for _, rc, *_ in rows) > 20
    assert any(slow != "''" for *_, slow, _ in rows)


def test_another_locale_leaves_text_outside_ascii_to_the_tools(tmp_path):
    """`fast` reads the locale's NAME, so this needs no such locale installed."""
    rows, _ = _answers(tmp_path, ['{"session_id":"s1","m":"\u00e9"}'.encode(), b'{"session_id":"s1"}'],
                       {"LC_ALL": "zh_CN.GBK"})

    assert [row[1] for row in rows] == ["1", "0"]


def test_neither_shortcut_starts_a_process_on_the_ordinary_input(tmp_path):
    """The reason for both: counted as subshells and commands, which do not depend on
    machine load. An xtrace line is deeper than the first level only inside a `$(...)`."""
    main = _repo(tmp_path / "repo")
    program = (_new_safe_path() + _function("_crew_gate_session_fast")
               + 'GATE_USER_PATH="/usr/bin:/bin:/usr:/nowhere:$PWD/bin"\n'
               "INPUT='{\"session_id\":\"s1\",\"last_assistant_message\":\"Done \u2014 ok\"}'\n"
               "PS4='+${BASH_SUBSHELL}|'\nset -x\ngate_safe_path x\n_crew_gate_session_fast\nset +x\n"
               'echo "[$CREW_GATE_SESSION]"\n')

    done = _bash(tmp_path, program, main, env={"LC_ALL": "C.UTF-8"})

    trace = done.stderr.decode("utf-8", "replace")
    assert done.stdout.decode().splitlines()[-1] == "[s1]", trace
    nested = re.findall(r"^\++[1-9]\d*\|(.*)$", trace, re.M)
    # Two before the walk (this directory, the main checkout), none for its entries.
    assert len(nested) <= 4, nested
    assert not re.search(r"^\+0\|(grep|sed|tr|wc|head) ", trace, re.M), trace
