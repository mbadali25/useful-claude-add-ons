"""CLDDEV-299: an arithmetic `<<` is not a here-document.

`cloud_guard`, `env_guard`, `crew_guards` and `crew_trailers` each read the `<<` of `((x=1<<2))` as a
here-document opener, so the lines bash runs next were data to them. The refused rows fail without
the fix; the allowed rows keep a real here-document's body data. Nothing here is run: every case is
text handed to a reader.
"""
import os
import sys

import pytest

from complexity import cpu_growth, line_events

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "scripts"))
import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
import crew_arith  # noqa: E402  pylint: disable=wrong-import-position
import crew_dispatch  # noqa: E402  pylint: disable=wrong-import-position
import crew_guards  # noqa: E402  pylint: disable=wrong-import-position
import crew_trailers  # noqa: E402  pylint: disable=wrong-import-position
import env_guard  # noqa: E402  pylint: disable=wrong-import-position

# Each opener was run in bash 5.3, which ran the line after it, and the line that would end the
# here-document the guards saw.
SHIFTS = {
    "command": ("((x=1<<2))", "2))"),
    "command-spaced": ("(( x = 1 << 2 ))", "2"),
    "if": ("if (( 1 << 2 )); then :; fi", "2"),
    "for": ("for ((i=1<<2;i<5;i++)); do :; done", "2"),
    "continued": ("(\\\n( 1 << 2 ))", "2"),
    "subscript": ("a[1<<2]=5", "2]=5"),
    "subscript-spaced": ("a[1 << 2]=5", "2]=5"),
    "array": ("a=([1<<2]=5)", "2]=5"),
    "array-spaced": ("a=( [1 << 2]=5 )", "2]=5"),
    "old-arithmetic": ("echo $[1 << 2]", "2]"),
    "hash-is-no-comment": ("(( 1 << 2 # ))", "2"),
    "two-shifts": ("(( x = 1 << 2 | 1 << 3 ))", "2\n3"),
    "over-two-lines": ("(( x = 1 << 2 |\n 1 << 3 ))", "2\n3"),
    "after-an-open-bracket": ("echo a[\n# it's\n(( 1 << 2 ))", "2"),
    "after-a-real-body": ("cat <<E\n))\nE\n(( 1 << 2 ))", "2"),
}
ENDS = ("end-line", "no-end-line")
CASES = [(name, end) for name in SHIFTS for end in ENDS]


def _line(name, end, command):
    opener, last = SHIFTS[name]
    return f"{opener}\n{command}" + (f"\n{last}" if end == "end-line" else "")


def _cloud(text):
    return [f.rule for f in cloud_guard.scan("bash", text)]


def _runs_terraform(text):
    return crew_guards.command_trigger(text, cloud_guard.GATE_HELPERS) is not None


@pytest.mark.parametrize("name,end", CASES)
def test_cloud_guard_judges_the_line_after_a_shift(name, end):
    assert "forcePush" in _cloud(_line(name, end, "git push --force origin main"))


@pytest.mark.parametrize("name,end", CASES)
def test_cloud_guard_judges_sql_after_a_shift(name, end):
    assert "sqlDestructive" in _cloud(_line(name, end, "psql -c 'DROP TABLE t'"))


@pytest.mark.parametrize("name,end", CASES)
def test_the_terraform_trigger_reads_the_line_after_a_shift(name, end):
    assert _runs_terraform(_line(name, end, "terraform destroy"))


@pytest.mark.parametrize("name,end", CASES)
def test_env_guard_judges_the_line_after_a_shift(name, end):
    assert "env-dump:env" in env_guard.findings(_line(name, end, "env"))


@pytest.mark.parametrize("name,end", CASES)
def test_env_guard_sees_a_secret_after_a_shift(name, end):
    assert any(label.startswith("secret-read:")
               for label in env_guard.findings(_line(name, end, 'echo "$FAKE_API_TOKEN"')))


@pytest.mark.parametrize("name,end", CASES)
def test_the_dispatch_trigger_reads_the_line_after_a_shift(name, end):
    line = _line(name, end, "gh workflow run deploy.yml")
    assert crew_dispatch.dispatch_trigger(line, cloud_guard.GATE_HELPERS) is not None


def test_every_guard_reads_a_shift_inside_a_nested_script():
    def nested(command):
        return "bash -c '" + _line("command-spaced", "end-line", command) + "'"
    assert "forcePush" in _cloud(nested("git push --force origin main"))
    assert _runs_terraform(nested("terraform destroy"))
    assert "env-dump:env" in env_guard.findings(nested("env"))


@pytest.mark.parametrize("wrap", ['"$({})"', "$({})", "`{}`", "cat <<E\nit's $({})\nE"],
                         ids=["quoted", "bare", "backtick", "here-document"])
def test_every_guard_reads_a_shift_inside_a_substitution(wrap):
    def inside(command):
        return "echo " + wrap.format("\n" + _line("command-spaced", "end-line", command) + "\n")
    assert "forcePush" in _cloud(inside("git push --force origin main"))
    assert _runs_terraform(inside("terraform destroy"))
    assert "env-dump:env" in env_guard.findings(inside("env"))


def test_cloud_guard_judges_what_follows_a_here_document_with_no_end_line():
    assert "forcePush" in _cloud("cat <<EOF\ngit push --force origin main\n")


@pytest.mark.parametrize("end", ["\nn", ""], ids=ENDS)
def test_a_commit_after_a_shift_is_still_a_commit(end, tmp_path):
    line = "((x=1<<n))\ngit commit -F msg.txt" + end
    (tmp_path / "msg.txt").write_text("x\n\nBad-Trailer: y\n", encoding="utf-8")
    assert crew_trailers.writes_commit(line)
    assert "Bad-Trailer" in (crew_trailers.commit_refusal(line, ("Bad-Trailer",), str(tmp_path)) or "")
    after_a_good_one = "git commit -m ok\n" + line
    assert crew_trailers.commit_refusal(after_a_good_one, ("Bad-Trailer",), str(tmp_path))


# A backslash before CRLF ends the command in a bash that keeps carriage returns (CLDDEV-298). These
# two readers already judge the next line; the rows hold them to it.
def test_a_command_after_a_backslash_and_crlf_is_judged():
    assert _runs_terraform("echo a \\\r\nterraform destroy")
    assert crew_trailers.writes_commit("echo a \\\r\ngit commit -m x")
    assert crew_trailers.writes_commit("echo a \\\r\ngit \\\ncommit -m x")


BODY = "\ngit push --force origin main\nenv\nEOF\n"
ALLOWED = {
    "plain": "cat <<'EOF'" + BODY,
    "after-arithmetic-on-the-line": "(( x = 1 << 2 )); cat <<'EOF'" + BODY,
    "after-arithmetic-on-its-own-line": "(( x = 1 << 2 ))\ncat <<'EOF'" + BODY,
    "after-dollar-arithmetic": "echo $((1<<2)) $[1<<2]\ncat <<'EOF'" + BODY,
    "after-a-subscript": "a[1<<2]=5\ncat <<'EOF'" + BODY,
    "opener-text-in-double-quotes": 'echo "(( a["\ncat <<\'EOF\'' + BODY,
    "opener-text-in-single-quotes": "echo '(( a['\ncat <<'EOF'" + BODY,
    "opener-text-in-a-comment": "ls # (( a[\ncat <<'EOF'" + BODY,
    "opener-text-in-a-body": "cat <<'E'\n(( a[ $((\nE\ncat <<'EOF'" + BODY,
    "opener-text-in-an-open-body": "cat <<E\n(( a[ it's\nE\ncat <<'EOF'" + BODY,
    "arithmetic-in-the-body": "cat <<'EOF'\n(( x = 1 << 2 ))" + BODY,
    "test-bracket": "[ -f x ] && cat <<'EOF'" + BODY,
    "glob": "ls x[0-9]; cat <<'EOF'" + BODY,
    "tabbed-end": "(( 1 << 2 ))\ncat <<-'EOF'" + BODY.replace("\nEOF", "\n\tEOF"),
    "only-arithmetic": "(( x = 1 << 2 ))\necho $((x<<1))\ngit status",
}


# The reader as it stood already refuses these as text it cannot read: `$[1<<2]` and `a[1<<2]=5` open a
# here-document to it. The fix only adds refusals, so they stay.
UNREADABLE_TO_ENV = ("after-dollar-arithmetic", "after-a-subscript")


@pytest.mark.parametrize("name", sorted(ALLOWED))
def test_a_real_here_document_is_still_data(name):
    assert _cloud(ALLOWED[name]) == []
    assert not _runs_terraform(ALLOWED[name])
    assert env_guard.findings(ALLOWED[name]) == (
        ["could-not-tell:unterminated-heredoc"] if name in UNREADABLE_TO_ENV else [])


@pytest.mark.parametrize("name", sorted(n for n in ALLOWED if n.startswith(("opener-", "plain", "glob"))))
def test_terraform_in_a_real_here_document_is_still_data(name):
    text = ALLOWED[name].replace("env\n", "terraform destroy\n")
    assert _cloud(text) == [] and not _runs_terraform(text)


def test_a_commit_message_cut_short_at_a_bracket_is_still_data():
    """The `$( )` reader stops at the `)` of `1)`, so the end line is out of its sight."""
    line = "git commit -m \"$(cat <<'EOF'\nfix the guard\ngit push --force is refused\n1) more\nEOF\n)\""
    assert _cloud(line) == []


def test_text_with_no_shift_comes_back_as_the_same_text():
    for text in ("", "ls", "cat <<EOF\nx\nEOF\n", "((x=1))", "cat <<< x", "a[1]=2; cat <<E\n((\nE",
                 'echo "((1<<2))"', "echo '((1<<2))'", "cat <<'E'\n((1<<2))\nE\n", "ls # ((1<<2))"):
        assert crew_arith.shifts_as_words(text) == text


def test_every_shift_becomes_a_word_and_nothing_else_moves():
    text = "(( 1<<2 | x<<=3 )); a[1<<2]=5; cat <<E; echo $((1<<4))\n$((1<<5)) <<\nE\n((1<<6"
    assert crew_arith.shifts_as_words(text) == (
        "(( 1__2 | x__=3 )); a[1__2]=5; cat <<E; echo $((1__4))\n$((1__5)) <<\nE\n((1__6")


# --- cost: a guard that times out exits 0 in a repo that has not armed it -----------------------

PADDED = {
    "blanks-in-arithmetic": lambda n: "((" + " " * n + "1<<2))\nls",
    "blanks-after-an-opener": lambda n: "((1<<2))\ncat <<" + " " * n + ")\nls",
    "continuations": lambda n: "(" + "\\\n" * n + "(1<<2))\nls",
    "continuations-after-a-dollar": lambda n: "((1<<2)) $" + "\\\n" * n + "x",
    "shifts": lambda n: "((" + "1<<2|" * n + "1))\nls",
    "open-parens": lambda n: "(" * n + "1<<2",
    "open-parens-then-backticks": lambda n: "a=(" * n + "``" * n + "((1<<2))",
    "open-subscripts": lambda n: "a[" * n + "1<<2",
    "openers-with-no-end": lambda n: "((1<<2))\n" + "cat <<A\n" * n,
    "many-openers-on-a-line": lambda n: "((1<<2))\ncat" + " <<A" * n + "\nx\n" * n,
    "bodies": lambda n: "((1<<2))\n" + "cat <<A\n$(x)\nA\n" * n,
    "open-quotes": lambda n: "((1<<2))\n" + "cat <<'" * n,
    "nested-bodies": lambda n: "((1<<2))\n" + "".join(f"cat <<A{i}\n$(\n" for i in range(n))
                               + "".join(f"A{i}\n" for i in reversed(range(n))),
}


@pytest.mark.parametrize("name", sorted(PADDED))
def test_the_reader_does_linear_work(name):
    """Four times the text is at most about four times the lines run."""
    files = {crew_arith.__file__}
    small, large = (line_events(lambda n=n: crew_arith.shifts_as_words(PADDED[name](n)), files)
                    for n in (500, 2000))
    assert large <= 6 * small + 200, (small, large)


def _smaller_size(name):
    """Past about 16,000 characters the match stack of a run of continuations moves to slower memory:
    12 ns a character below that and 75 above, flat on either side. 10,000 repeats against 40,000 had
    one size on each side, and read 6.65 on CI (limit 8) for a reader that is linear."""
    return 40_000 if name.startswith("continuations") else 10_000


@pytest.mark.wallclock
@pytest.mark.parametrize("name", sorted(PADDED))
def test_the_reader_takes_linear_time(name):
    """The same for the time spent inside its regular expressions, which no line count sees."""
    start = _smaller_size(name)
    growth = cpu_growth(lambda size: crew_arith.shifts_as_words(PADDED[name](start * size)))
    assert growth <= 8.0, growth


@pytest.mark.wallclock
@pytest.mark.parametrize("name", ["blanks-in-arithmetic", "blanks-after-an-opener", "continuations"])
@pytest.mark.parametrize("judge", [_cloud, _runs_terraform, env_guard.findings, crew_trailers.writes_commit],
                         ids=["cloud", "terraform", "env", "trailers"])
def test_a_padded_shift_is_judged_in_linear_time(judge, name):
    start = _smaller_size(name)
    growth = cpu_growth(lambda size: judge(PADDED[name](start * size)))
    assert growth <= 8.0, growth


# --- the mutation table --------------------------------------------------------------------------

def test_every_mutation_anchor_is_present_exactly_once():
    import arith_shift_mutations  # pylint: disable=import-outside-toplevel
    for label, target, find, _replace, test in arith_shift_mutations.ARITH_SHIFT_MUTATIONS:
        with open(target, encoding="utf-8", newline="") as fh:
            text = fh.read().replace("\r\n", "\n")
        assert text.count(find) == 1, label
        assert test.startswith("tests/test_guard_arith_shift.py::"), label
        assert test.split("::", 1)[1].split("[", 1)[0] in globals(), label
