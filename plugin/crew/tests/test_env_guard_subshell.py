"""CLDDEV-305: `((` and `$((` that bash runs as a subshell, not as arithmetic.

`echo "$((env); echo)"` prints the environment: the inner `(` does not close straight onto the outer
`)`, so bash reads a command substitution that starts with a subshell. The guard skipped everything
up to the matching `)` as arithmetic. A `)` inside a substitution (`$( (true); env)`, a `case`
pattern) also ended it early, and in double quotes the rest was taken for text.

Nothing here runs a command the guard refuses. `test_bash_agrees` runs bash on generated text in
which every command is a function that only prints a marker.
"""
import random
import re
import subprocess

import pytest

from complexity import cpu_units, cpu_growth, line_events
import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures

import env_guard  # noqa: E402  pylint: disable=wrong-import-position

_BASH = crew_fixtures.resolve_bash()

# Every one runs `env`. Double-quoted, the text around the substitution is only a string.
SUBSHELLS = {
    "ticket": 'echo "$((env); echo)"',
    "unquoted": "echo $((env); echo)",
    "blank-before-the-close": 'echo "$((env) )"',
    "pipe": 'echo "$((env)|cat)"',
    "newline": 'echo "$((env)\n)"',
    "second-command": 'echo "$((true); env)"',
    "third-level": 'echo "$(((env); echo) )"',
    "assignment": "x=$((env); echo)",
    "command": "((env); echo)",
    "command-blank": "((env) )",
    "command-after-another": "true && ((env) | cat)",
    "quoted-parenthesis": '((echo ")" ; env) )',
    "single-quoted-parenthesis": "((echo ')' ; env) )",
    "escaped-parenthesis": "((echo \\) ; env) )",
    "parenthesis-in-braces": 'echo "$((echo ${x:-)}; env) )"',
    "in-braces": 'echo "${x:-$((env); echo)}"',
    "in-backticks": "echo `((env); echo)`",
    "in-a-here-document": "cat <<E\n$((env); echo)\nE",
    "nested-script": "bash -c 'echo \"$((env); echo)\"'",
    "escaped-opener": "bash -c $'\\x28\\x28env); echo)'",
    "eval": "eval '((env); echo)'",
    "after-a-shift": '((x=1<<2))\necho "$((env); echo)"',
    "after-a-hidden-shift": "if ((x=1<<E)); then :; fi\n((env); echo)\nE",
    "after-arithmetic": 'echo "$((1+2)) $((env); echo)"',
    "early-close": 'echo "$( (true); env)"',
    "early-close-function": 'echo "$(f(){ :; }; env)"',
    "early-close-case": 'echo "$(case a in a) env;; esac)"',
    "early-close-case-parenthesis": 'echo "$(case a in (b) :;; (a) env;; esac)"',
    "early-close-case-twice": 'echo "$(if case a in a) :;; esac; then case b in b) env;; esac; fi)"',
    "case-in-a-subshell": 'echo "$( (case a in a) :;; esac); env)"',
    "arithmetic-shape-case": 'echo "$((case a in a) env;; esac) )"',
    "comment": 'echo "$((env # ))\n) )"',
    "comment-first": 'echo "$((true # ))\n); env)"',
    "comment-command": "((env;# ))\n) )",
    "comment-in-braces": 'echo "${x:-$((env # ))\n) )}"',
    "quotes-in-a-here-document": 'cat <<E\n$((echo "))"; env); echo)\nE',
    "after-a-quote-in-a-here-document": 'cat <<E\nsay "hi\n$((env); echo)\nE',
    "quotes-in-braces":'echo "${x:-$((echo "))"; env); echo)}"',
    "quotes-in-unquoted-braces": 'echo ${x:-$((echo "))"; env); echo)}',
    "quotes-in-braces-in-a-here-document": 'cat <<E\n${x:-$((echo "))"; env); echo)}\nE',
    "early-close-in-a-here-document": 'cat <<E\n$(echo ")"; env)\nE',
    "early-close-in-braces": 'echo "${x:-$(echo ")"; env)}"',
}

# The shell runs `env` here before the text the guard cannot read.
_LOST = "cat <<E\n$((env); echo)\n%s\nE"
UNREAD_BODIES = {
    "nested-past-the-limit": _LOST % ("$(" * 41 + "true" + ")" * 41),
    "past-the-scan-budget": _LOST % ("$(" + "(" * 200 + "true" + ") " * 200 + ")"),
    "unterminated": _LOST % "$(true",
    "backticks-only": "cat <<E\n`env`\n${}\nE",
}

# None runs a command that prints anything secret.
ALLOWED = (
    'echo "$((1+2))"', "echo $(( (1+2)*3 ))", "echo $(((1+2)*3))", "echo $((env))", "((env))",
    "((i++))", "((x = (a+b)*2, y = 3))", "if ((x>1)); then echo; fi", "((1<<2))\necho hi",
    "for ((i=0;i<3;i++)); do echo $i; done", 'echo "$(( ${#a[@]} + ${x:-${y:-0}} ))"',
    "echo $(( 16#ff ))", "echo $((a[(1+2)*3]))", "echo $(( 'a' + \"1\" ))", "echo $((\n1 +\n2\n))",
    'echo "$( (cd a && ls) )"', 'echo "$((cd a && ls); echo done)"', 'echo "$(f(){ :; }; f)"',
    'echo "$(case $x in a) echo 1;; (b) echo 2;; esac) env"', 'echo "$(echo case) env"',
    'echo "$((1+2)) env); echo"', "((ls) | wc -l)", 'case "$x" in a) echo "$(date)";; esac',
    'echo $(( $# + ${#x} ))', '((ls # ))\n) )',
    # Here-documents: quotes in the body are text, and quotes in its substitutions are quotes.
    "cat <<E\nit's \"$(date)\" and $((1+2))\nE", 'cat <<E\n$(echo "it\'s" | tr a b)\nE',
    'cat <<E\n$(echo ")") env)\nE', "cat <<'E'\n$((env); echo) $(\nE",
    'git commit -m "$(cat <<\'E\'\nfix(x): don\'t (y) env\nE\n)"', 'echo "${x:-"$(date)"}"',
    'cat <<E\n${x:-"it"} $(date)\nE',
)


@pytest.mark.parametrize("name", sorted(UNREAD_BODIES))
def test_a_here_document_the_guard_cannot_read_is_refused(name):
    labels = env_guard.findings(UNREAD_BODIES[name])
    assert any(label.startswith("could-not-tell:") for label in labels), labels


@pytest.mark.parametrize("name", sorted(SUBSHELLS))
def test_an_env_dump_in_a_subshell_is_refused(name):
    assert "env-dump:env" in env_guard.findings(SUBSHELLS[name])


@pytest.mark.parametrize("command", [
    'echo "$((echo $FAKE_API_TOKEN); echo)"', "((printenv) )", 'echo "$((cat /proc/self/environ); echo)"'])
def test_every_other_form_is_judged_there_too(command):
    assert env_guard.findings(command)


@pytest.mark.parametrize("command", ALLOWED)
def test_arithmetic_and_harmless_subshells_are_allowed(command):
    assert env_guard.findings(command) == []


@pytest.mark.parametrize("command,refused", [
    ('"$((gci env:); 1)"', True), ("((gci env:); 1)", True),
    ("bash -c 'echo \"$((env); echo)\"'", True), ("bash -c '((env) )'", True),
    ("$((1+2)*3)", False), ("bash -c 'echo $((1+2))'", False)])
def test_powershell(command, refused):
    assert bool(env_guard.findings(command, "powershell")) is refused


def test_a_miscount_is_read_as_commands():
    """With a parenthesis in quotes the count may differ from bash's, so nothing is skipped."""
    assert "env-dump:env" in env_guard.findings("((echo ')'; env))")


def test_what_was_could_not_tell_stays_could_not_tell():
    """The old reading is still made, so nothing it refused is allowed."""
    for command in ("echo $((echo $(date)) )", "((echo `date`) )", "echo $((1+$((2))))", "echo $((1"):
        assert any(label.startswith("could-not-tell:") for label in env_guard.findings(command)), command


@pytest.mark.parametrize("shell", ["bash", "powershell"])
def test_the_second_reading_only_adds(shell):
    """Every label of the reading made before CLDDEV-305 is still there."""
    judge = env_guard._bash_text if shell == "bash" else env_guard._ps_text  # pylint: disable=protected-access
    for command in _generated(1500):
        before = env_guard._Ctx()  # pylint: disable=protected-access
        judge(command, 0, before)
        assert set(before.found) <= set(env_guard.findings(command, shell)), command


# --- bash itself ---------------------------------------------------------------------------------

# `P` stands for another piece. The parentheses in quotes, braces and patterns are the hard part.
_PIECES = ("env", "env", "true", "(P)", "(P); P", "P; P", "P | cat", "echo ')'; P", "echo \"(\"; P",
           "echo \\); P", "echo ${x:-)}; P", "case a in a) P;; esac", "case a in (a) P;; esac; P",
           "f() { P; }; f", "if true; then P; fi", "x=$(P)", ": \"$(P)\"", "echo $((1+(2)))", "P # )\n",
           "P # ))\n", "echo \"))\"; P")
_AROUND = ("echo \"$((P)S)\"", "echo $((P)S)", "((P)S)", "echo \"$(P)\"", "x=\"${y:-$((P)S)}\"", "echo `((P)S)`",
           "cat <<E\n$((P)S)\nE", "cat <<E\n${y:-$((P)S)} $(P)\nE")
_AFTER = ("", " ", "; P", "\n", "|cat", "+(1)")


def _generated(count):
    rng = random.Random(305)
    out = []
    while len(out) < count:
        text = rng.choice(_AROUND).replace("S", rng.choice(_AFTER))
        for left in range(8, -1, -1):
            text = re.sub("P", lambda _: rng.choice(_PIECES if left else ("env", "true")), text)  # pylint: disable=cell-var-from-loop
        if rng.random() < 0.3:  # and some that are out of balance
            at = rng.randrange(len(text))
            text = text[:at] + text[at + 1:]
        if len(text) < 200:
            out.append(text)
    return out


@pytest.mark.skipif(_BASH is None, reason="no MSYS/POSIX bash")
def test_bash_agrees(tmp_path):
    """Whatever bash runs as a command, the guard has refused."""
    commands = _generated(400)
    script = "env() { echo RAN >&3; }\ncat() { while read -r _; do :; done; }\n" + "".join(
        f"echo CASE{number} >&3\n(eval {_quoted(command)}) >/dev/null 2>&1 </dev/null\n"
        for number, command in enumerate(commands))
    path = tmp_path / "cases.sh"
    path.write_text("exec 3>ran.txt\n" + script, encoding="utf-8", newline="\n")
    subprocess.run([_BASH, "--noprofile", "--norc", path.name], cwd=tmp_path,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=False)
    ran = [part.split() for part in (tmp_path / "ran.txt").read_text().split("CASE")[1:]]
    assert [int(part[0]) for part in ran] == list(range(len(commands)))
    dumps = [commands[int(part[0])] for part in ran if "RAN" in part]
    assert len(dumps) >= 20, "the generator no longer makes cases that run"
    assert [command for command in dumps if not env_guard.findings(command)] == []


def _quoted(text):
    return "'" + text.replace("'", "'\\''") + "'"


# --- cost ----------------------------------------------------------------------------------------

PADDED = {
    "open": lambda n: "(" * n,
    "open-dollar": lambda n: "$((" * n,
    "nested-subshells": lambda n: "(" * n + "a" + ") " * n,
    "siblings": lambda n: "((a) );" * n,
    "siblings-quoted": lambda n: "((echo ')') );" * n,
    "lone-quote": lambda n: "((a) );" * n + "'",
    "quotes-out-of-step": lambda n: "((a # '\n" * n + ") )" * n,
    "in-a-string": lambda n: 'echo "' + "$((a) )" * n + '"',
    "cases": lambda n: 'echo "$(' + "case a in a) :;; esac;" * n + ')"',
    "arithmetic": lambda n: "((" + "(1)+" * n + "1))",
    "comments": lambda n: "((a # ))\n) );" * n,
    "in-a-here-document": lambda n: "cat <<E\n" + '$((a "))") )\n' * n + "E",
    "in-braces": lambda n: 'echo "' + "${x:-$((a) )}" * n + '"',
    "nested-braces": lambda n: 'echo "' + "${x:-$((a) )" * n + "}" * n + '"',
}


@pytest.mark.parametrize("name", sorted(PADDED))
def test_the_work_is_linear(name):
    files = {env_guard.__file__}
    small, large = (line_events(lambda n=n: env_guard.findings(PADDED[name](n)), files)
                    for n in (300, 1200))
    assert large <= 6 * small + 2000, (small, large)


@pytest.mark.wallclock
@pytest.mark.parametrize("name", sorted(PADDED))
def test_the_time_is_linear(name):
    growth = cpu_growth(lambda size: env_guard.findings(PADDED[name](2_000 * size)))
    assert growth <= 8.0, growth


@pytest.mark.wallclock
def test_deep_braces_finish_inside_the_self_limit():
    """320 KB of nested `${x:-`: the older reading alone took over half of the 13 s limit.
    CI 2026-12-23: 13.6 units at most."""
    text = PADDED["nested-braces"](25_000)
    assert len(text) > 320_000
    found, units = cpu_units(lambda: env_guard.findings(text), 35)
    assert found and units < 35, units


def test_braces_nested_past_the_limit_are_could_not_tell():
    assert env_guard.findings('echo "' + "${x:-" * 30 + "$(a)" + "}" * 30 + '"') == []
    assert env_guard.findings('echo "' + "${x:-" * 60 + "$(a)" + "}" * 60 + '"') == ["could-not-tell:nesting"]


def test_many_subshells_side_by_side_are_not_refused():
    """The scan budget is for nesting; a long script of siblings stays inside it."""
    assert env_guard.findings("((ls) );" * 500 + "((echo ')') );" * 500) == []


def test_nested_scripts_are_read_twice_not_twice_per_level():
    """`_bash_text` runs once more for the whole text, however deep it nests."""
    calls = []
    real = env_guard._bash_text  # pylint: disable=protected-access

    def counted(*args):
        calls.append(1)
        return real(*args)

    env_guard._bash_text = counted  # pylint: disable=protected-access
    try:
        env_guard.findings("eval " * 6 + "'((ls) )'")
    finally:
        env_guard._bash_text = real  # pylint: disable=protected-access
    assert len(calls) == 14


# --- the mutation table --------------------------------------------------------------------------

def test_every_mutation_anchor_is_present_exactly_once():
    import env_subshell_mutations  # pylint: disable=import-outside-toplevel
    for label, target, find, _replace, test in env_subshell_mutations.ENV_SUBSHELL_MUTATIONS:
        with open(target, encoding="utf-8", newline="") as fh:
            text = fh.read().replace("\r\n", "\n")
        assert text.count(find) == 1, label
        assert test.startswith("tests/test_env_guard_subshell.py::"), label
        assert test.split("::", 1)[1].split("[", 1)[0] in globals(), label
