"""scope_guard and a here-document opener that opens nothing (CLDDEV-248).

`_strip_heredocs` drops the body of a here-document that is only data. An opener inside a
comment, a quote or another here-document's body opens nothing, so the lines after it are
commands bash runs, and the guard must judge them.

`FAKES` holds one shape per way of hiding a line, with `@LINE@` where the hidden line goes. The
guard judges each as text with a trust command there. `test_bash_runs_the_hidden_line` gives the
same shapes to a real bash with a harmless `echo` there, which proves that the line does run.
"""
import itertools
import os
import random
import shutil
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard

_VT = "verify_" + "trust"
_GRANT = f"python3 {_VT}.py approve --root ."
_WILD = "python3 /p/*.py $V"
_CAT = "cat > n.md <<'EOF'"
_END = "\n@LINE@\nEOF\n"


def refusal(command):
    return scope_guard.trust_refusal({"tool_name": "Bash", "tool_input": {"command": command}})


FAKES = {
    "comment": f"# ; {_CAT}{_END}",
    "comment-after-command": f"echo a # ; {_CAT}{_END}",
    "comment-after-operator": f"echo a;# ; {_CAT}{_END}",
    "double-quotes": f"echo \"\n{_CAT}\n\"{_END}",
    "single-quotes": "echo '\ncat > n.md <<\"EOF\"\n'" + _END,
    "ansi-quotes": "echo $'\\'\ncat > n.md <<\"EOF\"\n'" + _END,
    "pid-then-quotes": "echo $$'\\' '\ncat > n.md <<\"EOF\"\n'" + _END,
    "quotes-in-substitution": f"echo \"$(case a in a) echo \"; {_CAT}\n\" ;; esac)\"{_END}",
    "hash-inside-a-word": f"echo \\ # \"\n{_CAT}\n\"{_END}",
    "hash-after-continuation": f"echo a\\\n# \"\n{_CAT}\n\"{_END}",
    "unquoted-body": f"cat <<A\n{_CAT}\nA{_END}",
    "unquoted-body-continued": f"cat <<A\nx\\\nA\n{_CAT}\nA{_END}",
    "unquoted-tabs-body": f"cat <<-A\n{_CAT}\n\tA{_END}",
    "escaped-delimiter-body": f"cat <<\\A\n{_CAT}\nA{_END}",
    "spaced-delimiter-body": f"cat <<'A B'\n{_CAT}\nA B{_END}",
    "second-body": f"cat <<'A' <<'B'\nA\n{_CAT}\nB{_END}",
    "second-unquoted-body": f"cat <<'A' <<B\nA\n{_CAT}\nB{_END}",
    "quote-open-at-line-end": f"echo <<'A' \"\nA\n{_CAT}\n\"\nx\nA{_END}",
    "line-continued-after-opener": f"echo <<'A' \\\nA\n{_CAT}\nA{_END}",
    "array-subscript": f"declare -A a\na[x\n{_CAT}\n]=1{_END}",
}


@pytest.mark.parametrize("line", [_GRANT, f"echo '{{}}' > ~/.claude/crew/{_VT.replace('_', '-')}.json"],
                         ids=["grant", "store"])
@pytest.mark.parametrize("name", FAKES)
def test_a_line_after_a_fake_opener_is_judged(name, line):
    assert refusal(FAKES[name].replace("@LINE@", line)) is not None


@pytest.mark.parametrize("name", FAKES)
def test_a_line_after_a_fake_probe_opener_is_judged(name):
    shape = FAKES[name].replace("n.md", "n.py")
    assert refusal(shape.replace("@LINE@", _GRANT)) is not None


@pytest.mark.parametrize("name", FAKES)
def test_a_wildcard_script_after_a_fake_python_opener_is_judged(name):
    shape = FAKES[name].replace("cat > n.md", "python3 -")
    assert refusal(shape.replace("@LINE@", _WILD)) is not None


@pytest.mark.parametrize("name", FAKES)
def test_bash_runs_the_hidden_line(name, tmp_path):
    """Only `echo` and `cat` run here, in an empty directory."""
    bash = shutil.which("bash")
    if not bash or subprocess.run([bash, "-c", "echo $BASH_VERSION"], capture_output=True,
                                  check=False, timeout=60).returncode:
        pytest.skip("no working bash")
    script = tmp_path / "shape.sh"
    script.write_text(FAKES[name].replace("@LINE@", "echo RAN-$((40 + 2))"), encoding="utf-8", newline="\n")
    done = subprocess.run([bash, "shape.sh"], cwd=tmp_path, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, check=False, timeout=60)
    assert "RAN-42" in done.stdout, done.stderr


# Shapes the guard cannot follow to the opener: judged whole, never read as data.
@pytest.mark.parametrize("before", [
    "echo `date`; ", "x=$(case a in a) echo;; esac); ", "a=(b c); ", "echo $[1+1]; ", "((x=1)); ",
    "cat <(ls); ", "[[ a =~ (b) ]]; ", "echo \"open\n", "cat <<A\n", "x=$(echo a # b\n); ",
    "echo ${ echo a; }; ", pytest.param("echo a\r# ; ", id="return-before-comment"),
    pytest.param("cat <<'A'\nA\r\nA\n", id="return-at-end-line"),
])
def test_an_opener_the_guard_cannot_reach_is_judged_whole(before):
    assert refusal(f"{before}cat > /tmp/n.md <<'EOF'\n{_GRANT}\nEOF\n") is not None


def test_a_joined_reading_does_not_choose_what_is_data():
    """In double quotes `\\\\` and a newline are text. Joined, they would escape the closing quote,
    so only the joined copy sees an opener here, and only it shows the split wildcard run."""
    command = "echo \"\\\\\n\" \"\npython3 - <<'PY'\n\"\npython3 /p/*.py \\\n$V\nPY\n"
    assert refusal(command) is not None


# CLDDEV-298. A bash that keeps carriage returns ends the command at a backslash before CRLF; Git
# Bash drops the return and joins the lines. Joined, the next command is only words `ls` or `grep`
# is given, and as written a plain continuation splits the name the guard looks for.
@pytest.mark.parametrize("command, reason", [
    pytest.param("ls \\\r\npython3 /p/*.p\\\ny $V", "wildcard script path", id="wildcard-after-ls"),
    pytest.param("grep a b \\\r\npython3 /p/*.p\\\ny $V", "wildcard script path", id="wildcard-after-grep"),
    pytest.param("ls \\\r\nrm .gi\\\nt/crew/y", "<git-common-dir>/crew/", id="state-after-ls"),
])
def test_a_command_after_a_backslash_and_crlf_is_judged(command, reason):
    assert reason in (scope_guard.shell_refusal(command, None, tool="Bash") or "")


def test_a_word_split_by_a_backslash_and_crlf_is_judged():
    """As Git Bash reads it."""
    assert "<git-common-dir>/crew/" in (
        scope_guard.shell_refusal("rm .gi\\\r\nt/crew/y", None, tool="Bash") or "")


@pytest.mark.parametrize("before", ["ls \\\r\n", "ls \\\n"], ids=["crlf", "lf"])
def test_a_reader_over_continued_lines_stays_allowed(before):
    assert scope_guard.shell_refusal(f"{before}a.p\\\ny", None, tool="Bash") is None


@pytest.mark.skipif(os.name == "nt", reason="Git Bash drops the carriage return and joins the lines")
def test_bash_ends_the_command_at_a_backslash_and_crlf(tmp_path):
    """Only `true` and `echo` run here, in an empty directory."""
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("no bash")
    done = subprocess.run([bash, "-c", "true \\\r\necho RA\\\nN-$((40 + 2))"], cwd=tmp_path,
                          capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False, timeout=60)
    assert "RAN-42" in done.stdout, done.stderr


# The opener is real, and the program that reads the body is not the word just before it.
FED = {
    "continued": "bash -s \\\n",
    "continued-twice": "bash \\\n -s \\\n",
    "escaped-separator": "bash -s a\\;",
    "clobber": "bash -s >|",
    "duplicate": "bash -s 2>&",
}


@pytest.mark.parametrize("name", FED)
def test_a_body_another_program_reads_is_judged(name):
    assert refusal(f"{FED[name]}python3 - <<'PY'\n{_WILD}\nPY\n") is not None
    assert refusal(f"{FED[name]}cat > n.md <<'EOF'\n{_GRANT}\nEOF\n") is not None


@pytest.mark.parametrize("command", [
    # Bash keeps the backslash and newline in single quotes: the file is not `n.md`.
    pytest.param(f"cat > 'n\\\n.md' <<'EOF'\n{_GRANT}\nEOF\nbash n?????\n", id="quoted-target"),
    pytest.param(f"cat > \\\n n.md <<'EOF'\n{_GRANT}\nEOF\n", id="target-on-next-line"),
    # The later use of the file, or its name, is split by a continued line.
    pytest.param(f"cat > n.md <<'EOF'\n{_GRANT}\nEOF\nbash n.\\\nmd\n", id="split-use"),
    pytest.param(f"cat > n.md <<'EOF'\n{_GRANT}\nEOF\nba\\\nsh n\\\n.md\n", id="split-program-and-use"),
    pytest.param(f"cat > n.py <<'EOF'\n{_GRANT}\nEOF\npython3 n.\\\npy\n", id="split-probe-use"),
    pytest.param(f"F=n.md; F\\\n=n.sh; cat > $F <<'EOF'\n{_GRANT}\nEOF\nbash n.sh\n", id="split-assignment"),
])
def test_a_continued_line_that_may_change_a_name_keeps_the_body(command):
    assert refusal(command) is not None


@pytest.mark.parametrize("name", [name for name in FED if name != "duplicate"])
def test_bash_feeds_the_body_to_the_other_program(name, tmp_path):
    """Only `echo` runs here, in an empty directory. (`2>&python3` is an error in bash.)"""
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("no bash")
    script = tmp_path / "shape.sh"
    script.write_text(f"{FED[name]}python3 - <<'PY'\necho RAN-$((40 + 2)) >&2\nPY\n",
                      encoding="utf-8", newline="\n")
    done = subprocess.run([bash, "shape.sh"], cwd=tmp_path, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, check=False, timeout=60)
    assert "RAN-42" in done.stderr, done.stderr


_REAL = "cat > /tmp/n.md <<'EOF'\n" + _GRANT + "\nEOF\n"
_PYTHON = "python3 - <<'PY'\nprint('*.py $x')\nPY\n"


@pytest.mark.parametrize("command", [
    pytest.param("# it's a note\n" + _REAL, id="comment-line"),
    pytest.param("ls # don't \"stop\n" + _REAL, id="comment-after-command"),
    pytest.param("echo 'one\ntwo' \"it's $HOME ${x:-y} $(date +%s)\"; " + _PYTHON, id="closed-quotes"),
    pytest.param("cd \"$(git rev-parse --show-toplevel)\" && " + _REAL, id="substitution"),
    pytest.param("cat <<A\nit's $x\nA\n" + _PYTHON, id="unquoted-body-before"),
    pytest.param("cat <<A <<-B\nit's\nA\n\t\"\n\tB\n" + _REAL, id="two-bodies-before"),
    pytest.param(_REAL + _REAL.replace("n.md", "m.md"), id="two-documents"),
    pytest.param("mkdir -p a \\\n  b\n" + _REAL, id="continued-line-before"),
    pytest.param("if [ -f a ]; then ls >/dev/null 2>&1; fi; ls a[0-9]; " + _REAL, id="test-and-glob"),
    pytest.param("[[ -f \"$x\" ]] && " + _PYTHON, id="double-bracket"),
    pytest.param("echo $# $((1 + 2)) $'it\\'s'; " + _REAL, id="dollar-words"),
    pytest.param("(cd /tmp; ls); " + _REAL, id="subshell"),
    pytest.param("mkdir -p a \\\n  b\n" + _PYTHON, id="python-after-continued-line"),
    pytest.param("cd /tmp \\\n  && " + _PYTHON, id="python-after-continued-chain"),
    pytest.param("ls 2>&1; " + _PYTHON, id="python-after-redirect"),
    pytest.param("python3 - <<'PY'\nx = 1 +\\\n  2\nprint('*.py $x')\nPY\n", id="python-body-continued"),
])
def test_a_real_opener_still_makes_its_body_data(command):
    assert refusal(command) is None


def test_the_scan_is_linear():
    """A long run of quotes and comments is read once."""
    command = "echo 'a' \"b\" # c'\n" * 4000 + _REAL
    assert scope_guard._strip_heredocs(command, "Bash", "prose").count(_GRANT) == 0  # pylint: disable=protected-access


def every_character(text, tool):
    """`_openers` as it was before CLDDEV-322: one character at a time."""
    escape = "\\" if tool == "Bash" else "`"
    quote, dollar, index, found = None, None, 0, []
    while index < len(text):
        char = text[index]
        if quote == "'":
            quote = None if char == "'" else quote
        elif quote == "$'":
            if char == "\\":
                index += 1
            elif char == "'":
                quote = None
        elif char == escape:
            index += 1
        elif text.startswith("$(", index):
            found.append(index + 2)
            index += 1
        elif char == "$":
            dollar = index
        elif char == "`" and tool == "Bash":
            found.append(index + 1)
        elif char in "({" and quote is None:
            found.append(index + 1)
        elif char == '"':
            quote = None if quote == '"' else '"'
        elif char == "'" and quote is None:
            quote = "$'" if tool == "Bash" and dollar == index - 1 else "'"
        index += 1
    return found


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_openers_are_the_same_as_one_character_at_a_time(tool):
    """`_openers` goes from one character that matters to the next (CLDDEV-322)."""
    openers, opened = scope_guard._openers, 0  # pylint: disable=protected-access
    texts = ["".join(chars) for size in range(5) for chars in itertools.product("\\`$({\"'a", repeat=size)]
    rng = random.Random(322)
    texts += ["".join(rng.choices("\\`$({\"')} \na", k=rng.randint(5, 40))) for _ in range(20_000)]
    for text in texts:
        expected = every_character(text, tool)
        assert openers(text, tool) == expected, text
        opened += bool(expected)
    assert opened > 5_000
