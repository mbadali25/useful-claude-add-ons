"""CLDDEV-305: `((` and `$((` that bash runs as a subshell, not as arithmetic.

`echo "$((env); echo)"` prints the environment: the inner `(` does not close straight onto the outer
`)`, so bash reads a command substitution that starts with a subshell. The guard skipped everything
up to the matching `)` as arithmetic. A `)` inside a substitution (`$( (true); env)`, a `case`
pattern) also ended it early, and in double quotes the rest was taken for text.

CLDDEV-311: dash and ash have no `(( ))` command and run `((env))` as a subshell in a subshell, and a
plain `{` inside a `${ }` (`${x:-{}`) made the guard take the commands after it for text.

Nothing here runs a command the guard refuses. `test_bash_agrees` and `test_the_shells_agree` run
generated text in which every command is a function that only prints a marker.

CLDDEV-316: a shell without `&>` runs what follows it, posix mode takes a `'` in a quoted `${ }` for a
character, and busybox, flock, script and `sudo -s` hand their words on.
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
    "lone-backtick": "cat <<E\n`env`\n`\nE",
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


# --- CLDDEV-311: `((` in a shell without `(( ))`, and where a `${ }` ends ---------------------------

# dash and ash run `((env))` as a subshell in a subshell. `sh` is one of them on many systems, and the
# last four hand the text to a shell the command line does not name.
NO_ARITH_COMMAND = {
    "dash": "dash -c '((env))'", "sh": "sh -c '((env))'", "ash": "ash -c '((env))'",
    "path": "/bin/dash -c '((env))'", "exe": "dash.exe -c '((env))'", "behind-a-wrapper": "sudo -u x sh -c '((env))'",
    "option-cluster": "sh -ec '((env))'", "glued": "sh -c'((env))'", "from-a-variable": "s=dash; $s -c '((env))'",
    "here-document": "dash <<'E'\n((env))\nE", "here-string": "dash <<< '((env))'",
    "standard-input-by-name": "sh /dev/stdin <<'E'\n((env))\nE",
    "after-a-command": "sh -c 'true; ((env))'", "pipe": "sh -c '((env))|cat'", "newline": "sh -c '((env\n))'",
    "in-a-substitution": "sh -c 'echo $( ((env)) )'", "in-backticks": "sh -c 'echo `((env))`'",
    "in-braces": "sh -c 'echo ${x:-$( ((env)) )}'", "in-a-body": "sh <<'E'\ncat <<F\n$( ((env)) )\nF\nE",
    "eval": "sh -c 'eval \"((env))\"'", "trap": "sh -c 'trap \"((env))\" EXIT'",
    "sh-in-bash": "bash -c 'sh -c \"((env))\"'", "after-a-bash": "sh -c 'bash -c true; ((env))'",
    "after-a-shift": "sh -c '((x=1<<2))\n((env))'",
    "watch": "watch '((env))'", "unknown-shell": "$SHELL -c '((env))'", "ssh": "ssh h '((env))'",
    "su": "su x -c '((env))'", "wsl": "wsl '((env))'",
}

# Each runs `env` in bash.
BRACES = {
    "ticket": "{ : ${x:-{}; env; }", "one-brace-in-a-word": "{ : ${x:-a{b}; env; }", "pattern": "{ : ${x#{}; env; }",
    "replacement": "{ : ${x/{/a}; env; }", "nested": "{ : ${x:-${y:-{}}; env; }",
    "double-quoted": "{ : \"${x:-{}\"; env; }; : \"}\"", "brace-in-quotes": "{ : ${x:-\"{\"}; env; }",
    "closing-brace-in-quotes": "{ : ${x:-\"}\"}; env; : '\"' \\'; }",
    "apostrophe-in-quotes": "{ : ${x-\"'}\"}; env; : \"'\"; }",
    "in-a-substitution": "echo \"$(: ${x:-{}; env; : })\"", "in-backticks": "echo `: ${x:-{}; env; : }`",
    "process-substitution": "cat ${x:-<(env)}", "nested-script": "bash -c '{ : ${x:-{}; env; }'",
    "after-a-shift": "((y=1<<2))\n{ : ${x:-{}; env; }",
}

# bash --posix and dash take a `'` inside a double-quoted `${ }` for a character; bash pairs it.
POSIX_BRACES = {
    "default": "{ : \"${x:-'}\"; env; : \"'}\"; }", "alternative": "{ : \"${x+'}\"; env; : \"'}\"; }",
    "nested": "{ : \"${x-${y-'}}\"; env; : \"'}}\"; }", "special-parameter": "{ : \"${@-'}\"; env; : \"'}\"; }",
}

HARMLESS = (
    "bash -c '((env))'", "zsh -c '((env))'", "ksh -c '((env))'", "mksh -c '((env))'", "bash <<'E'\n((env))\nE",
    "sh -c 'bash -c \"((env))\"'", "sh -c 'x=1'; eval '((env))'", "eval '((env))'", "sh -c '((i++))'",
    "sh -c 'echo $((env))'", "sh -c 'echo $(( (1+2)*3 ))'", "ssh h '((x>1)) && ls'", "dash -c '((ls))'",
    "{ : ${x:-{}; date; }", "echo ${x:-{a,b}}", "echo ${x:-{}} env", "echo ${x#'}'} env",
    "echo \"${x#'}'}\" env", "echo \"${x%\\}}\" env", "x={}; echo ${x} env", "{ : \"${x:-'}\"; env; : \"'}\"; }",
    "echo \"${x:-'$(date '+%F')'}\"", "awk '{print $1}' f", "echo ${#x} ${#} ${!} ${x[1]} ${x:1:2}",
    "cat <<E\n${x:-'}'} it's {\nE", "echo ${x:-$(echo '}')} env", "find . -exec ls {} \\;", "sh -c 'echo \"${x:-it}\"'",
    "sh -c " + _quoted("{ : \"${x#'}\"; env; : \"'}\"; }"),
)


@pytest.mark.parametrize("name", sorted(NO_ARITH_COMMAND))
def test_two_parentheses_are_two_subshells_where_the_shell_may_lack_the_command(name):
    assert "env-dump:env" in env_guard.findings(NO_ARITH_COMMAND[name])


@pytest.mark.parametrize("name", sorted(BRACES))
def test_a_brace_expansion_ends_where_bash_ends_it(name):
    assert "env-dump:env" in env_guard.findings(BRACES[name])


@pytest.mark.parametrize("shell", ["sh", "dash"])
@pytest.mark.parametrize("name", sorted(POSIX_BRACES))
def test_an_apostrophe_in_quoted_braces_is_text_for_sh(name, shell):
    assert "env-dump:env" in env_guard.findings(f"{shell} -c {_quoted(POSIX_BRACES[name])}")


@pytest.mark.parametrize("command", HARMLESS)
def test_what_runs_no_dump_stays_allowed(command):
    assert env_guard.findings(command) == []


@pytest.mark.parametrize("command,refused", [
    ("sh -c '((env))'", True), ("bash -c '((env))'", False), ("bash -c '{ : ${x:-{}; env; }'", True)])
def test_powershell_hands_over_the_same_text(command, refused):
    assert bool(env_guard.findings(command, "powershell")) is refused


def _reading(command, shell, *flags):
    """The labels of one reading by itself."""
    ctx = env_guard._Ctx(*flags)  # pylint: disable=protected-access
    judge = env_guard._bash_text if shell == "bash" else env_guard._ps_text  # pylint: disable=protected-access
    judge(command, 0, ctx)
    return ctx.found


@pytest.mark.parametrize("name", sorted(SUBSHELLS))
def test_the_reading_of_clddev_305_still_refuses_by_itself(name):
    assert "env-dump:env" in _reading(SUBSHELLS[name], "bash", True)


@pytest.mark.parametrize("shell", ["bash", "powershell"])
def test_the_exact_reading_only_adds(shell):
    """The two readings made before CLDDEV-311 are still made, and each label of theirs is kept in
    its order: the first one names the refusal."""
    for command in _generated(700) + _braced_and_quoted(1500, 1):
        before = _reading(command, shell, True) if any(c in command for c in "(`\\") else []
        if "could-not-tell:nesting" not in before:
            before = list(dict.fromkeys(before + _reading(command, shell)))
        assert env_guard.findings(command, shell)[:len(before)] == before, command


# `P` stands for another piece, as above.
_BRACE_PIECES = (
    "env", "env", "true", "P; P", "(P)", "((P))", "((P))", "((P)); P", "{ P; }", ": ${x:-{}; P", ": ${x:-a{b}; P; : }",
    ": \"${x:-{}\"; P", ": ${x-\"}\"}; P", ": ${x-\"{\"}; P", ": \"${x-'}\"; P; : \"'}\"", ": \"${x#'}\"; P; : \"'}\"",
    ": ${x-\"'}\"}; P; : \"'\"", ": ${x#'}'}; P", ": \"${x%'{'}\"; P", ": ${x-\\}}; P", ": ${x-`P`}", ": ${x-$(P)}",
    ": \"${x-{$(P)}\"; P", ": ${x:-${y:-{}}; P", ": \"${x-\"${y-}}\"}\"; P", ": $'\\'}'; P", ": \"${x-$'}'}\"; P",
    "echo ')'; P", ": }; P", "cat <<E\n${x-{}$(P)\nE\n", "cat <<E\n${x-'}$(P)'}\nE\n", ": \"$(P)\"", "echo `P`",
    ": &>q P", ": &>>q P", "P &>q true", ": $'\\'; P; : '", ": ${x-$'\\'}; P; : '}",
)


def _braced_and_quoted(count, seed):
    rng = random.Random(3110 + seed)
    out = []
    while len(out) < count:
        text = "P"
        for left in range(6, -1, -1):
            text = re.sub("P", lambda _: rng.choice(_BRACE_PIECES if left else ("env", "true")), text)  # pylint: disable=cell-var-from-loop
        if rng.random() < 0.3:
            at = rng.randrange(len(text))
            text = text[:at] + text[at + 1:]
        if len(text) < 200:
            out.append(text)
    return out


def _which(*command):
    """`command` when bash can start it, else None."""
    if _BASH is None:
        return None
    probe = subprocess.run([_BASH, "-c", " ".join(command) + " -c :"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=30, check=False)
    return command if probe.returncode == 0 else None


# The shell that runs the text, and how the guard is told of it.
@pytest.mark.parametrize("shell,handed", [
    (("bash", "--norc"), ""), (("bash", "--norc", "--posix"), "sh -c "), (("dash",), "dash -c "),
    (("dash",), "sh -c "), (("bash", "--norc", "--posix"), "bash --posix -c "), (("zsh", "-f"), "zsh -c "),
    (("mksh",), "mksh -c "), (("ksh",), "ksh -c "), (("busybox", "sh"), "busybox sh -c ")])
def test_the_shells_agree(tmp_path, shell, handed):
    """Whatever the shell runs as a command, the guard has refused."""
    if _which(*shell) is None:
        pytest.skip(f"no {shell[0]}")
    commands = _braced_and_quoted(250, 2)
    # CLDDEV-325: without `&>`, `P &>q true` (e.g. `env &>q true`) runs P in a background job that could write
    # after the next case's marker. The pipe ends only when every job holding it has, so each case keeps its own.
    script = "exec 3>ran.txt\nenv() { echo RAN >&3; }\ncat() { while read -r _; do :; done; }\n" + "".join(
        f"echo CASE{number} >&3\n"
        f"{{ (eval {_quoted(command)}) >/dev/null 2>&1 </dev/null; }} 3>&1 | command cat >&3\n"
        for number, command in enumerate(commands))
    (tmp_path / "cases.sh").write_text(script, encoding="utf-8", newline="\n")
    subprocess.run([_BASH, "--norc", "-c", " ".join(shell) + " ./cases.sh"], cwd=tmp_path, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=90, check=False)
    ran = [part.split() for part in (tmp_path / "ran.txt").read_text().split("CASE")[1:]]
    assert [int(part[0]) for part in ran] == list(range(len(commands)))
    dumps = [commands[int(part[0])] for part in ran if "RAN" in part]
    assert len(dumps) >= 30, "the generator no longer makes cases that run"
    missed = [command for command in dumps
              if not env_guard.findings(handed + _quoted(command) if handed else command)]
    assert missed == []


# --- CLDDEV-316: what a shell but bash lacks, posix mode, and programs that hand text to a shell -----

# A shell without `&>` runs `:` in the background and then `env`; one without `$'...'` ends the quote at
# the `\'`. Measured with a marker in dash 0.5.12 and loksh 7.7.
NO_AMP = {
    "ticket": "dash -c ': &>q env'", "sh": "sh -c ': &>q env'", "ash": "ash -c ': &>q env'",
    "ksh": "ksh -c ': &>q env'",
    "append": "sh -c ': &>>q env'", "glued": "sh -c ':&>q env'", "cut-short": "sh -c 'env &>q -i true'",
    "in-a-substitution": "sh -c 'echo $(: &>q env)'", "in-backticks": "sh -c 'echo `: &>q env`'",
    "in-braces": "sh -c 'echo ${x:-$(: &>q env)}'", "eval": "sh -c 'eval \": &>q env\"'",
    "here-document": "sh <<'E'\n: &>q env\nE", "after-a-shift": "sh -c '((x=1<<E))\n: &>q env\nE'",
    "sh-in-bash": "bash -c 'sh -c \": &>q env\"'", "ssh": "ssh h ': &>q env'", "watch": "watch ': &>q env'",
    "su": "su x -c ': &>q env'", "wsl": "wsl ': &>q env'", "unknown-shell": "$SHELL -c ': &>q env'",
    "escaped-operator": "bash -c $'sh -c \": \\x26>q env\"'",
    "ansi-quote": "sh -c " + _quoted(": $'\\'; env #'"),
    "ansi-quote-in-braces": "sh -c " + _quoted(": ${x:-{$'\\'}; env #'} #'}"),
}

# Every shell here takes a `'` in a double-quoted `${ }` for a character, except bash outside posix mode.
APOSTROPHES = {
    "default": "{ : \"${x:-'}\"; env; : \"'}\"; }", "assign": "{ : \"${x='}\"; env; : \"'}\"; }",
    "element": "{ : \"${x[0]-'}\"; env; : \"'}\"; }", "in-a-pattern": "{ : \"${x#${y:-'}}\"; env; : \"'}}\"; }",
}
POSIX_MODE = {
    "option": "bash --posix -c %s", "named": "bash -o posix -c %s",
    "in-a-cluster": "bash -eo posix -c %s", "variable": "POSIXLY_CORRECT=1 bash -c %s",
    "env": "env POSIXLY_CORRECT=y bash -c %s", "exported": "export POSIXLY_CORRECT=1; bash -c %s",
    "shellopts": "env SHELLOPTS=posix bash -c %s", "quoted-option": "bash --po''six -c %s",
    "set": "set -o posix\neval %s", "zsh": "zsh -c %s", "ksh": "ksh -c %s", "mksh": "mksh -c %s",
    "one-dash-and-a-body": "bash -posix -c %s <<< :",
}

# Each runs `env`, or a shell that runs it.
HANDED_ON = {
    "busybox-sh": "busybox sh -c env", "busybox-ash": "/bin/busybox ash -c env", "busybox-env": "busybox env",
    "busybox-exe": "busybox64.exe sh -c env", "busybox-static": "busybox.static printenv", "toybox": "toybox env",
    "busybox-parens": "busybox sh -c '((env))'", "busybox-bash": "busybox bash -c '((env))'",
    "busybox-wrapper": "busybox timeout 5 env", "busybox-wrapped": "sudo busybox sh -c env",
    "busybox-in-a-container": "docker exec c busybox env", "busybox-body": "busybox sh <<'E'\nenv\nE",
    "sudo-s": "sudo -s '((env))'", "sudo-i": "sudo -iu x '((env))'", "sudo-shell": "sudo --shell -- 'true; env'",
    "sudo-body": "sudo -n -s <<'E'\n((env))\nE", "sudo-login-body": "sudo --login <<< env",
    "flock-c": "flock /l -c '((env))'", "flock-command": "flock -w 5 /l --command 'true; env'",
    "flock-argv": "flock -n /l env", "flock-variable": "x=env; flock /l -c \"true; $x\"",
    "script-c": "script -c '((env))'", "script-cluster": "script -qec '((env))' /dev/null",
    "script-last": "script -q /dev/null -c 'true; env'", "script-glued": "script -q '-c((env))' f",
    "script-long": "script --command='((env))' f", "script-abbreviated": "script --comm '((env))' f",
    "script-body": "script -q f <<< env",
    "set-option-name": "bash -eo pipefail -c env", "set-option-name-long": "bash -euxo pipefail -c 'true; env'",
    "after-s": "bash -s -c env <<< :",
}

STILL_ALLOWED = (
    "sh -c 'make &>log'", "sh -c 'make &>log; tail log'", "ssh h 'nohup ./run.sh &>/dev/null &'", "dash -c ': &>q ls'",
    ": &>q env", "bash -c ': &>q env'", "zsh -c ': &>q env'", "mksh -c ': &>q env'", "sh -c 'echo \"&>q env\"'",
    "sh -c \"printf $'a\\tb'\"", ": $'\\'; env #'", "bash -c " + _quoted(": $'\\'; env #'"),
    "bash -c " + _quoted(APOSTROPHES["default"]), "bash --posix -c ': &>q env'", "bash --posix -c '((env))'",
    "bash --posix -c 'echo \"${x:-it}\"'", "git commit -m \"posix: it's done\"", "echo posix \"${x:-'$(date '+%F')'}\"",
    "bash --posix -c " + _quoted("echo \"${x#'}'}\" env"),
    "busybox", "busybox --list", "busybox ls -l", "busybox sh -c 'ls | wc -l'", "busybox sh -c 'echo $((1+2))'",
    "busybox grep env f", "./busybox-build.sh env", "busybox sh f.sh",
    "sudo -s ls", "sudo -iu x ls -l", "sudo -iu x psql -c 'select count(*) from t'",
    "sudo -iu x bash -c 'cd $HOME && ls'",
    "sudo -S ls", "sudo -l", "sudo -v", "sudo -u svc ls",
    "flock /l make env", "flock -n 9", "flock -w 5 /l -c 'cd /srv && make'", "flock /l -c \"cd $d && make\"",
    "script -c 'make test' log", "script -q log", "script --version", "./script staging env", "script -a -Occ log",
    "bash -eo pipefail -c 'ls | wc -l'", "bash -eo pipefail f.sh", "bash -euo pipefail -c 'make &>log'",
    "bash -s -- -c env <<< ls", "bash -s x <<< ls",
)


@pytest.mark.parametrize("name", sorted(NO_AMP))
def test_text_is_read_as_a_shell_without_bashs_operators_reads_it(name):
    assert "env-dump:env" in env_guard.findings(NO_AMP[name])


@pytest.mark.parametrize("mode", sorted(POSIX_MODE))
@pytest.mark.parametrize("name", sorted(APOSTROPHES))
def test_an_apostrophe_in_quoted_braces_is_text_in_posix_mode(name, mode):
    assert "env-dump:env" in env_guard.findings(POSIX_MODE[mode] % _quoted(APOSTROPHES[name]))


def test_posix_mode_set_on_an_earlier_line():
    assert "env-dump:env" in env_guard.findings("set -o posix\n" + APOSTROPHES["default"])


@pytest.mark.parametrize("name", sorted(HANDED_ON))
def test_a_program_that_runs_its_words_or_hands_them_to_a_shell(name):
    assert {"env-dump:env", "env-dump:printenv"} & set(env_guard.findings(HANDED_ON[name]))


@pytest.mark.parametrize("command", [
    "echo env | sudo -s", "sudo -i", "sudo -u x --shell", "busybox sh", "flock /l bash",
    "flock /l -c \"$x\"", "script -c \"$(cat f)\"", "busybox cat /proc/self/environ"])
def test_code_that_is_not_in_the_text_is_refused(command):
    assert env_guard.findings(command)


@pytest.mark.parametrize("command", [
    "bash -c -s ls <<< ls", "bash -co -posix ls -x", "sh -co -cenv ls", "dash -eo -cenv ls", "bash -eo -co bash true",
    "bash -eo +o pipefail -c env", "bash -eo +o ls", "sh -co +o x env", "bash -eO +O pipefail -c env",
    "zsh -eo -posix x", "sh -eo /dev/stdin ls", "bash -eo <(ls) -c ls", "sh -co \"$x\" ls"])
def test_an_option_after_a_shells_option_is_judged_as_before(command):
    """Main refused each. A generated corpus found them allowed by a draft of CLDDEV-316."""
    assert env_guard.findings(command)


@pytest.mark.parametrize("command", STILL_ALLOWED)
def test_ordinary_use_of_these_programs_is_allowed(command):
    assert env_guard.findings(command) == []


@pytest.mark.parametrize("command,refused", [
    (NO_AMP["ticket"], True), (HANDED_ON["busybox-sh"], True), (HANDED_ON["sudo-s"], True),
    (HANDED_ON["flock-c"], True),
    (HANDED_ON["script-c"], True), ("bash --posix -c '{ : \"${x:-''}\"; env; : \"''}\"; }'", True),
    ("$env:POSIXLY_CORRECT = 1; bash -c '{ : \"${x:-''}\"; env; : \"''}\"; }'", True),
    ("bash -c '{ : \"${x:-''}\"; env; : \"''}\"; }'", False), ("busybox ls", False), ("sh -c 'make &>log'", False)])
def test_powershell_reaches_the_same_programs(command, refused):
    assert bool(env_guard.findings(command, "powershell")) is refused


def test_what_is_refused_already_is_not_read_again():
    """The readings of CLDDEV-316 are made only for text the others allow, and each at most once."""
    made = []
    real = env_guard._judge  # pylint: disable=protected-access

    def counted(text, shell, ctx):
        made.append(ctx.extra)
        return real(text, shell, ctx)

    env_guard._judge = counted  # pylint: disable=protected-access
    try:
        env_guard.findings("bash --posix -c 'sh -c \"((env))\"'")
        assert made == ["", "", ""]
        made.clear()
        env_guard.findings("bash --posix -c 'sh -c \"((ls))\"'")
        assert made == ["", "", "", "dash", "posix"]
        made.clear()
        env_guard.findings("ls -l")
        assert made == [""]
    finally:
        env_guard._judge = real  # pylint: disable=protected-access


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
    "for-sh": lambda n: "sh -c '" + "((a));" * n + "'",
    "open-for-sh": lambda n: "sh -c '" + "(" * n + "'",
    "plain-brace-in-braces": lambda n: ": ${x:-{};" * n,
    "quotes-in-braces": lambda n: ': "${x:-"{"\'a}" ;' * n,
    "lone-quote-in-braces": lambda n: ": ${x:-{};" * n + ": ${x:-'",
    "open-braces": lambda n: "${x:-" * n,
    "nested-braces": lambda n: 'echo "' + "${x:-$((a) )" * n + "}" * n + '"',
    "no-amp": lambda n: "sh -c '" + ": &>q a;" * n + "'",
    "quotes-in-posix-mode": lambda n: "bash --posix -c '" + ': "${x:-"{"}" ;' * n + "'",
    "options": lambda n: "bash " + "-eo x " * n + "-c a",
    "s-options": lambda n: "bash " + "-s " * n + "-c a <<< a",
    "script-options": lambda n: "script " + "-ca " * n,
    "sudo-options": lambda n: "sudo " + "-n " * n + "-s a",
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


@pytest.mark.wallclock
def test_five_readings_finish_inside_the_self_limit():
    """130 KB that every reading allows, so all five are made. Past the limit the guard ends without a
    decision, which `crew_hook.py` refuses."""
    text = "bash --posix -c 'x'; sh -c '" + '((a)); : "${x:-{}}" &>q b;' * 5_000 + "'"
    found, units = cpu_units(lambda: env_guard.findings(text), 35)
    assert found == [] and units < 35, units


def test_braces_nested_past_the_limit_are_could_not_tell():
    assert env_guard.findings('echo "' + "${x:-" * 30 + "$(a)" + "}" * 30 + '"') == []
    deep = 'echo "' + "${x:-" * 60 + "$(a)" + "}" * 60 + '"'
    assert env_guard.findings(deep) == ["could-not-tell:nesting"]
    assert _reading(deep, "bash", True) == ["could-not-tell:nesting"]


def test_open_braces_alone_are_nesting():
    """No parenthesis, so only the exact reading counts the nesting."""
    assert "could-not-tell:nesting" in env_guard.findings("echo " + "${x:-" * 60 + "a" + "}" * 60)


def test_many_subshells_side_by_side_are_not_refused():
    """The scan budget is for nesting; a long script of siblings stays inside it."""
    assert env_guard.findings("((ls) );" * 500 + "((echo ')') );" * 500) == []


def test_nested_scripts_are_read_three_times_not_once_more_per_level():
    """`_bash_text` runs three times for the whole text, however deep it nests."""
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
    assert len(calls) == 21


# --- the mutation table --------------------------------------------------------------------------

def test_every_mutation_anchor_is_present_exactly_once():
    import env_subshell_mutations  # pylint: disable=import-outside-toplevel
    for label, target, find, _replace, test in env_subshell_mutations.ENV_SUBSHELL_MUTATIONS:
        with open(target, encoding="utf-8", newline="") as fh:
            text = fh.read().replace("\r\n", "\n")
        assert text.count(find) == 1, label
        assert test.startswith("tests/test_env_guard_subshell.py::"), label
        assert test.split("::", 1)[1].split("[", 1)[0] in globals(), label
