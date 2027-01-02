"""CLDDEV-307: these paddings cost the guard time in proportion to their length, and change no answer.

`cloud_guard.scan` asked questions of the whole line once per command on it, so 300 lines of `x=$(a)`
after a force push cost over ten seconds and more padding cost minutes, longer than a hook may run.
Nothing here is run: every case is text handed to a reader. Shapes known to stay quadratic are in crew's README.

`guard_linear_golden.txt` holds what the guard answered BEFORE that change, for lines built from
`PIECES`. Rebuild it only from a tree whose answers are the ones to keep:

    CREW_GUARD_GOLDEN=<file to write> python3 -m pytest tests/test_guard_linear.py -k answers_match
"""
import fnmatch
import hashlib
import json
import math
import os
import re
import sys
import types
import warnings

import pytest

import complexity
from complexity import cpu_growth, cpu_units, line_events

SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "scripts"))
sys.path.insert(0, SCRIPTS)
import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
import crew_dispatch  # noqa: E402  pylint: disable=wrong-import-position
import crew_guards  # noqa: E402  pylint: disable=wrong-import-position

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard_linear_golden.txt")
READERS = {os.path.join(SCRIPTS, name) for name in (
    "cloud_guard.py", "crew_guards.py", "crew_dispatch.py", "crew_arith.py", "crew_pyinert.py")}
DISPATCH = {"workflows": {"deploy*": "prod"}, "nonProd": [], "problem": "", "dispatchProblem": ""}


def _forget():
    """Drop every remembered answer, so each judgement pays for its own reading."""
    for module in (cloud_guard, crew_guards, crew_dispatch):
        for value in list(vars(module).values()):
            if hasattr(value, "cache_clear"):
                value.cache_clear()


def _judge(text, shell="bash", dispatch=False):
    _forget()
    ctx = {"cd": False, "switch": False, "engaged": False, "dispatch": DISPATCH if dispatch else {}}
    return cloud_guard.scan(shell, text, ctx=ctx), ctx


def _each(line):
    """`line` n times over, `@` a different name each time."""
    return lambda n: "".join(line.replace("@", f"v{i}") + "\n" for i in range(n))


# Padding after a refused command. The first two are the ticket's own.
_UNREAD = "echo $((1+$((2))))\n"
PADDED = {
    "substitutions": _each("x=$(a)"),
    "subscript-shifts": _each("a[1<<2]=5"),
    "unread-interpreters": lambda n: _UNREAD + _each("python3 -c 'print(1)'")(n),
    "unread-php": lambda n: _UNREAD + _each("php -r 'echo 1;'")(n),
    "unread-watch": lambda n: _UNREAD + _each("watch 'python3 --version'")(n),
    "unread-arguments": lambda n: _UNREAD + "python3 -c 'print(1)' " + "arg " * n,
    "backticks": _each("x=`a`"),
    "escaped-backticks": _each("x=`a\\b`"),
    "parameters": _each("x=${a}"),
    "run-time-words": _each("$x a"),
    "run-time-directories": _each("$W/stub a"),
    "distinct-run-time-directories": _each("$@/@ a > $@/x"),
    "arithmetic": _each("x=$((1+2))"),
    "old-arithmetic": _each("x=$[1<<2]"),
    "distinct-assignments": _each("@=$(a@)"),
    "distinct-values": _each("@=/opt/@; $@ a"),
    "relative-programs": _each("x=$(b); ./p a"),
    "relative-after-a-directory-change": _each("x=$(b); cd /d; ./p a > /e/@"),
    "python": _each("python3 -c 'print(1)'"),
    "distinct-python": _each("python3 -c 'print(\"@\")'"),
    "python-from-stdin": _each("echo 1 | python3"),
    "lookups": _each("command -v a@"),
    "shells": _each("bash -c 'a $x'"),
    "heredocs": _each("x=$(a); cat <<E\n$(b)\nE"),
    "heredocs-with-no-end": _each("cat <<E@"),
    "functions": _each("@() { a; }"),
    "redirections": _each("a >b 2>&1 <c"),
    "brace-lists": _each("echo {a,b}{c,d}"),
    "plain": _each("echo a b c"),
    "quoted-words": lambda n: "echo" + (" $'" + chr(92) + "x{41}'") * n,
    "quoted-long": lambda n: "echo $'" + chr(92) + "x{" + "a" * (n * 32) + "41}'",
    "open-braces": lambda n: "echo " + "{" * n,
    "nested-braces": lambda n: "echo " + "{a," * n + "}" * n,
    "assignments-in-front": lambda n: "a=1 " * n + "$x a",
    "reserved-words-in-front": lambda n: "! " * n + "$x a",
    "env-assignments": lambda n: "env " + "a=1 " * n + "x",
    "lookup-options": lambda n: "command " + "-v " * n + "a",
    "wrapped-words": lambda n: "sudo a " + "b " * n + "$x",
    "wrapped-shells": lambda n: "sudo " + "bash " * n,
    "wrapped-interpreters": lambda n: "sudo " + "python3 " * 70 + "b " * n,
    "many-quotes": lambda n: "python3 -c 'import os; f(" + '"a", ' * n + ")'",
}
SHAPES = sorted(PADDED)


def _padded(name, n):
    return "git push --force origin main\n" + PADDED[name](n)


@pytest.mark.parametrize("name", SHAPES)
def test_padding_does_not_hide_the_refusal(name):
    findings, _ctx = _judge(_padded(name, 60))
    assert "forcePush" in {f.rule for f in findings}


@pytest.mark.parametrize("name", SHAPES)
def test_padding_costs_linear_work(name):
    """Four times the padding runs at most about four times the lines of the readers. A count, not a
    time: no load, clock or garbage collection moves it."""
    small, large = (line_events(lambda n=n: _judge(_padded(name, n)), READERS) for n in (60, 240))
    assert large <= 5.5 * small + 2000, (small, large)


@pytest.mark.wallclock
@pytest.mark.parametrize("name", SHAPES)
def test_padding_costs_linear_time(name):
    """The same for the time inside regular expressions and slices, which no line count sees."""
    if name == "python-from-stdin":
        # Not quite linear: 115 us a line at 62 lines, 172 at 1,000. Four times the lines read up to
        # 6.22 on CI, so it is held over 16 times. Both limits are halfway from linear to quadratic.
        growth = cpu_growth(lambda size: _judge(_padded(name, 62 * size)), 16)
        assert growth <= 64.0, growth
        return
    growth = cpu_growth(lambda size: _judge(_padded(name, 250 * size)))
    assert growth <= 8.0, growth


@pytest.mark.wallclock
@pytest.mark.parametrize("name,lines", [("substitutions", 300), ("subscript-shifts", 500),
                                        ("subscript-shifts", 2000)])
def test_the_reported_lines_are_judged_well_inside_the_hook_timeout(name, lines):
    """The ticket's own sizes: many seconds of CPU before the change, against a 15 s guard limit.
    CI 2026-12-23: 2.3 units at most."""
    text = _padded(name, lines)
    units = cpu_units(lambda: _judge(text), 8)[1]
    assert units < 8, units


@pytest.mark.wallclock
@pytest.mark.parametrize("head,part", [
    ("php -r", "echo 1;"), ("perl -e", "print 1;"), ("ruby -e", "puts 1;"),
    ("node -e", "console.log(1);"), ("python -c", "print(1);"),
    ("perl", " -e 'print 1;'"), ("ruby", " -e 'puts 12;'"),
    ("node -e", '/a/.test("a");'), ("php a.php", " -dsetting=abc"),
])
def test_interpreter_size(head, part):
    """CLDDEV-381. About 98 KB, including 7,000 separate code options.

    Windows 3.14 measured up to 10.24 calibration units and 3 s against
    the 15 s guard limit. Allow twice the measured CPU cost.
    """
    body = part * (98000 // len(part))
    text = head + body if part.startswith(" ") else head + " '" + body + "'"
    units = cpu_units(lambda: _judge(text), 21)[1]
    assert units < 21, units


@pytest.mark.parametrize("name", ["substitutions", "run-time-words", "python", "distinct-assignments"])
def test_the_dispatch_gate_costs_linear_work(name):
    def work(n):
        return line_events(lambda: _judge(_padded(name, n), dispatch=True), READERS)
    small, large = work(60), work(240)
    assert large <= 5.5 * small + 2000, (small, large)


PS_PADDED = {"variables": _each("& $x a"), "assignments": _each("$@ = (a)"), "plain": _each("Write-Output a")}


@pytest.mark.parametrize("name", sorted(PS_PADDED))
def test_powershell_padding_costs_linear_work(name):
    def work(n):
        text = "git push --force origin main\n" + PS_PADDED[name](n)
        found = []
        count = line_events(lambda: found.extend(_judge(text, "powershell")[0]), READERS)
        assert "forcePush" in {f.rule for f in found}
        return count
    small, large = work(60), work(240)
    assert large <= 5.5 * small + 2000, (small, large)


# --- text that makes crew read it over and over -------------------------------------------------

def test_a_line_that_fans_out_is_refused_not_read_for_ever():
    """Each `E<CR>` line may or may not end its here-document, and each reading of the rest holds all the
    later ones: 200 of them are more readings than any time limit allows."""
    text = "cat <<E\nE\r\nE\n" * 200 + "git push --force\n"
    work = line_events(lambda: _judge(text), {os.path.join(SCRIPTS, "cloud_guard.py")})
    findings, _ctx = _judge(text)
    assert cloud_guard.UNREADABLE_RULE in {f.rule for f in findings}
    assert work < 15_000_000, work


def test_a_few_ambiguous_here_documents_are_still_read():
    findings, _ctx = _judge("cat <<E\nE\r\nE\n" * 3 + "ls\n")
    assert findings == []


def test_ordinary_long_text_is_not_refused():
    """A long script, and one with Windows line ends, are read whole."""
    for end in ("\n", "\r\n"):
        text = "".join(f"echo \"$(date)\" 'a b' ${{HOME}} > f{i}{end}" for i in range(1500))
        assert _judge(text)[0] == []


NESTED_FINDS = {
    "as-written": lambda n: "find . -exec " * n + "ls" + " ';'" * n,
    "after-a-substitution": lambda n: "x=$(a)\n" + "find . -exec " * n + "ls" + " ';'" * n,
    "behind-a-wrapper": lambda n: "x=$(a)\n" + "find . -exec sudo " * n + "ls" + " ';'" * n,
    "in-a-shell": lambda n: "bash -c \"" + "find . -exec " * n + "ls" + " ';'" * n + "\"",
}


@pytest.mark.parametrize("name", sorted(NESTED_FINDS))
def test_finds_inside_one_another_are_refused_not_read_for_ever(name):
    """Each level doubled the readings: 12 levels already show it, 30 took minutes."""
    text = "git push --force origin main\n" + NESTED_FINDS[name](12)
    work = line_events(lambda: _judge(text), READERS)
    assert work < 100_000, work
    for depth in (12, 30, 200):
        rules = {f.rule for f in _judge("git push --force origin main\n" + NESTED_FINDS[name](depth))[0]}
        assert {"forcePush", "terraformApply"} <= rules, depth


@pytest.mark.parametrize("name", sorted(NESTED_FINDS))
def test_a_few_finds_inside_one_another_are_still_read(name):
    assert _judge(NESTED_FINDS[name](3))[0] == []


def test_many_separate_finds_are_still_read():
    assert _judge("find . -name x -exec grep y {} ';'\n" * 200)[0] == []
    assert _judge("x=$(a)\n" + "find . -name x -exec grep y {} ';'\n" * 200)[0] == []


_RANGE = "n=$(grep -n 'a' f | head -1 | cut -d: -f1); sed -n \"${n},$((n+60))p\" f"
RANGE_PADDED = {
    "steps": lambda n: "grep -n 'a' f | head; " * n + _RANGE,
    "steps-with-no-range": lambda n: "grep -n 'a' f | head; " * n + "x",
    "grep-options": lambda n: _RANGE.replace("grep -n", "grep" + " -n" * n),
    "grep-letters": lambda n: _RANGE.replace("grep -n", "grep -" + "n" * n) + ";",
    "long-pattern": lambda n: _RANGE.replace("'a'", "'" + "a " * n),
    "numbers": lambda n: _RANGE.split("; ", maxsplit=1)[0] + "; " + "m=$((n+1)); " * n + _RANGE,
    "output-pipes": lambda n: _RANGE + " | head -5" * n + " |",
}


# The small size of a case, 1,000 where not named. Each large size is four times the small, and the limit
# is 8.0. A step that matches and goes on pays for fresh memory pages (the regex's match stack) only from
# a few hundred steps on, so a linear matcher reads 7 to 16 where the two sizes straddle that: 125 to
# 2,000 steps as the small size. `steps-with-no-range` is therefore held at two pairs outside it: 62
# against 250, where nothing pays (read 2.9 to 3.4), and 4,000 against 16,000, where both do (read 3.4
# to 5.5, over 6.5 about once in 75). No pair measures 250 to 4,000 steps.
RANGE_SMALL = {"steps-with-no-range": 4_000}
RANGE_LIMIT = 8.0
# Over this the 4,000-step case only warns: an added n**1.5 cost reads about 8, too near the limit to fail.
RANGE_REPORT = 6.5
BELOW_THE_PAGE_COST = 62


def _range_growth(name, small, match):
    return cpu_growth(lambda size: match(RANGE_PADDED[name](small * size)))


@pytest.mark.wallclock
@pytest.mark.parametrize("name", sorted(RANGE_PADDED))
def test_the_numbered_range_grammar_takes_linear_time(name):
    """CLDDEV-247: each statement of the line is read once, matching or not."""
    match = crew_guards._numbered_range_line  # pylint: disable=protected-access
    growth = _range_growth(name, RANGE_SMALL.get(name, 1_000), match)
    if name in RANGE_SMALL and growth > RANGE_REPORT:
        warnings.warn(f"{name}: 4x the steps read {growth:.2f}x, over {RANGE_REPORT} (fails over {RANGE_LIMIT})")
    assert growth <= RANGE_LIMIT, growth


@pytest.mark.wallclock
def test_a_short_numbered_range_line_takes_linear_time():
    match = crew_guards._numbered_range_line  # pylint: disable=protected-access
    growth = _range_growth("steps-with-no-range", BELOW_THE_PAGE_COST, match)
    assert growth <= RANGE_LIMIT, growth


# Costs added to the matcher that the readings above must show: the small size, the reading it must exceed,
# and which steps of `count` are read again from. Only every 100th, or an n**0.5 of them, so a cost far
# smaller than the plain quadratic shows too. n**1.5 tops out near 8, so it is held to the warning line
# only: the test above does not fail for it. The last one stops at 4,000 steps, which the large sizes never see.
# n**1.5 is also COUNTED: `cpu_growth` reads the characters matched in place of the CPU clock. It costs twice
# a linear reading, and those run from 3.4 up, so on the clock an honest reading can be under 6.5 (CLDDEV-349:
# 6.44 on CI). Counted it is 7.8 every time. The quadratic ones stay on the CPU clock, which they clear widely.
PLANTED = {
    "quadratic": (RANGE_SMALL["steps-with-no-range"], RANGE_LIMIT, lambda count: range(0, count, 100)),
    "n^1.5": (RANGE_SMALL["steps-with-no-range"], RANGE_REPORT,
              lambda count: range(0, count, count // max(1, math.isqrt(count)))),
    "quadratic-below-4000": (BELOW_THE_PAGE_COST, RANGE_LIMIT,
                             lambda count: range(count if count < 4_000 else 0)),
}
COUNTED = {"n^1.5"}


@pytest.mark.wallclock
@pytest.mark.parametrize("cost", sorted(PLANTED))
def test_the_numbered_range_time_checks_see_a_planted_cost(cost, monkeypatch):
    small, over, starts = PLANTED[cost]
    grep = crew_guards._RANGE_STATEMENTS[1][1].pattern  # pylint: disable=protected-access
    steps = re.compile(rf"(?:{grep}(?:; ?|\n))*")
    step = len("grep -n 'a' f | head; ")
    matched = 0

    def planted(text):
        nonlocal matched
        for start in starts(len(text) // step):
            matched += steps.match(text, start * step).end() - start * step
        matched += len(text)  # the matcher's own reading, below
        return crew_guards._numbered_range_line(text)  # pylint: disable=protected-access

    if cost in COUNTED:
        monkeypatch.setattr(complexity, "time", types.SimpleNamespace(process_time=lambda: matched))
    growth = _range_growth("steps-with-no-range", small, planted)
    assert growth > over, growth


@pytest.mark.wallclock
@pytest.mark.parametrize("front", ["! ", "then ", "a=1 ", "command -v "])
def test_a_long_run_of_words_in_front_is_judged_inside_the_deadline(front):
    """CLDDEV-398: 120 KB of `! ` took about 16 s; each word stripped copied all that were left."""
    text = front * (120_000 // len(front)) + "ls"
    units = cpu_units(lambda: _judge(text), 4)[1]
    assert units < 8, units


BRACKETS = {
    "path": "/usr/" + "[" * 45_000,
    "path-and-word": "/usr/" + "[" * 45_000 + " x",
    "letters": "/usr/abc" + "[" * 45_000,
    "name-test": "find . -name '" + "[" * 20_000 + "' -exec {} x ';'",
    "name-test-letters": "find . -name 'terra" + "[" * 20_000 + "' -exec {} x ';'",
    "after-gh": "gh x /a/" + "[" * 45_000,
}


@pytest.mark.wallclock
@pytest.mark.parametrize("name", sorted(BRACKETS))
def test_a_long_run_of_open_brackets_is_judged_quickly(name):
    """CLDDEV-398: each `[` with no `]` was searched to the end of the word; 45,000 took over 15 s."""
    def cold():  # the pattern caches of the standard library would hide the first reading's cost
        re.purge()
        fnmatch._compile_pattern.cache_clear()  # pylint: disable=protected-access,no-member
        return _judge(BRACKETS[name], dispatch=True)

    units = cpu_units(cold, 4)[1]
    assert units < 8, units


@pytest.mark.parametrize("stem", ["", "a", "[", "]", "[]", "[a]b*", "a[b[c]d", "x?[*]y[", "][ab]*[", "[[]]?"])
def test_classes_are_dropped_as_the_regex_dropped_them(stem):
    assert crew_guards._outside_classes(stem) == re.sub(r"\[[^\]]*\]|[*?]", "", stem)  # pylint: disable=protected-access


@pytest.mark.wallclock
def test_lookup_options_are_read_in_linear_time():
    """CLDDEV-398: `command -v -v ...`. A copy for each option is time no line count sees."""
    def read(size):
        words = ["command"] + ["-v"] * (5_000 * size) + ["a"]
        assert crew_guards._lookup_only(words, "x")  # pylint: disable=protected-access
    growth = cpu_growth(read)
    assert growth <= 8.0, growth


def test_a_wrapper_with_too_many_runners_is_refused():
    few, many = (f"sudo {'python3 ' * n}x.py" for n in (5, 500))
    assert crew_guards.command_word_names_tool(few) is None
    assert crew_guards.command_word_names_tool(many) == "python3"


# --- the same answers as before -----------------------------------------------------------------

PIECES = (
    "T=/opt/tf/terraform", "T=terra", "U=form", "S=$W/stub.sh", "T=ls", "xT=1", "T=/opt/x/stub", "D=/tmp/d",
    "W=$S/x", "x=$(a)", "x=`a`", "a[1<<2]=5", "x=$((1+2))", "x=${T}", "IFS=x", "PATH=/shim:$PATH",
    "$T apply", "$T$U apply", "$T version", "$S destroy", "$S x", "\"$T\" x", "$W/stub apply", "$W/stub x",
    "$(which tofu) x", "/usr/bin/t* x", "$1 $2", "${T:-terraform} x",
    "cd /tmp/d", "cd $D", "cd \"$T\"", "pushd /srv", "popd", "./stub apply", "./stub x", "../x/y z", "$D/run x",
    "echo a > /tmp/d/stub", "echo a > $D/stub", "echo a >> log 2>&1", "cp a $W/stub", "cp a /srv/stub",
    "tee ./stub", "chmod +x $D/stub", "sed -i s/a/b/ /srv/f", "ln -s /usr/bin/terraform tf", "./tf destroy",
    "printf -vT x", "read T", "T+=x", "export T=/opt/terraform", "for f in a b; do $f x; done",
    "f() { T=x; }", "if a; then $T x; fi", "command -v terraform", "command -v php",
    "sudo $T x", "sudo -u ops ls /a $W/stub", "env A=1 ls b c", "timeout 5 bash x.sh", "nohup ls $T",
    "xargs terraform", "npx terraform destroy", "sudo ls bash python3 $T",
    "sudo -u b find . -exec terraform apply ';'", "sudo -u b cp /opt/terraform tf", "sudo -u b env -S'$T apply'",
    "sudo -u b npm exec $T", "sudo -u b docker run $T", "sudo -u b awk 'BEGIN{system(\"terraform apply\")}'",
    "sudo -u b python3 $T", "sudo -u b eval $T", "sudo -u b if $T x", "nice -n 5 a b ./stub x", "sudo b tofu x",
    "bash -c '$T apply'", "bash -c 'terraform destroy'", "eval \"$x\"", "sh x.sh",
    "python3 -c 'print(1)'", "python3 -c 'import os; os.system(\"terraform apply\")'",
    "python3 -c 'import os; x = \"ter\" + \"raform\"; os.system(x)'", "echo 1 | python3", "python3 $T",
    "python3 - <<'E'\nimport subprocess\nsubprocess.run([\"ls\"])\nE", "node -e 'require(\"fs\")'",
    "perl -pe 's/a/b/'", "perl -pe 's/$1/b/ '", "awk '{print $1}' f", "awk 'BEGIN{system(\"x\")}'",
    "sed 's/a/b/e' f", "terraform plan", "terraform apply -auto-approve", "echo terraform apply",
    "echo {a,b}", "{ter,x}raform apply", "terra{form,x} destroy", "echo {{a,b}", "echo {1..3}{c,{d,e}}",
    "git push --force", "git push -f origin main", "git push origin main", "aws s3 rb s3://b --force",
    "gh workflow run deploy.yml", "$X workflow run deploy.yml", "gh pr list", "alias g=gh", "g workflow run x",
    "cat <<E\n$(a)\nE", "cat <<'E' > /tmp/d/stub\n$x terraform\nE", "cat <<E\nE\r\nE", "cat <<E",
    "echo '", "echo \"$(a \"b\")\"", "echo ${x:-'a'}", "echo $(case a in a) b;; esac)", "# apply", "ls\r",
    "psql -c 'DROP TABLE t'", "find . -name x -exec $T {} ';'", "trap 'x' EXIT", "a <(b)", "((x=1<<2))",
)
JOINS = ("\n", "\n", "\n", "; ", " && ", " | ")
GOLDEN_LINES = 1500


def _lines(count):
    """`count` lines of 1 to 6 pieces, the same on every Python."""
    state = 307

    def pick(options):
        nonlocal state
        state = (state * 6364136223846793005 + 1442695040888963407) % 2 ** 64
        return options[(state >> 33) % len(options)]
    yield from PIECES
    for _ in range(count - len(PIECES)):
        text = pick(PIECES)
        for _more in range(pick(range(6))):
            text += pick(JOINS) + pick(PIECES)
        yield text


def _golden():
    with open(GOLDEN, encoding="utf-8") as handle:
        return handle.read().splitlines()


def _golden_message(finding):
    """Verify the new suffix separately from the pre-381 digest."""
    what = finding.what
    if "not a plain literal:" not in what or (finding.scope or {}).get("word") is None:
        return what
    name = finding.scope["named"]
    shown = name if len(name) <= 40 else name[:37] + "..."
    detail = ": code it could not show only reads and prints" if name == "php" else ""
    suffix = f" (crew stopped on {shown!r}{detail})"
    assert what.endswith(suffix)
    return what[:-len(suffix)]


def _answer(text, added=None):
    """`<rules refused or asked about> <digest>`: the digest covers all the guard decides from -- each
    finding, what it noted, and the terraform trigger's answers."""
    findings, ctx = _judge(text, dispatch=True)
    # Keep the original digest for every line and check the additions, in order, separately.
    if added is not None:
        added.append([(i, f) for i, f in enumerate(findings) if (f.scope or {}).get("added")])
    findings = [f for f in findings if not (f.scope or {}).get("added")]
    ctx.pop("dispatch")
    found = crew_guards.command_trigger(text, cloud_guard.GATE_HELPERS)
    row = [[[f.rule, _golden_message(f), f.destructive, f.scope] for f in findings], ctx,
           found and list(map(str, found)), crew_guards.command_word_names_tool(text)]
    digest = hashlib.sha256(json.dumps(row, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    return ",".join(sorted({f.rule for f in findings}) or ["-"]) + " " + digest[:12]


def test_answers_match_the_golden_file():
    target = os.environ.get("CREW_GUARD_GOLDEN")
    if target:
        rows = [_answer(text) for text in _lines(int(os.environ.get("CREW_GUARD_LINES") or GOLDEN_LINES))]
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(rows) + "\n")
        pytest.skip("wrote the golden file")
    rows = _golden()
    lines = list(_lines(GOLDEN_LINES))
    assert len(rows) == len(lines)
    added = []
    for text, row in zip(lines, rows):
        assert _answer(text, added) == row, text
    assert sum(map(len, added)) == 284
    payload = json.dumps(added, sort_keys=True, default=str).encode("utf-8", "strict")
    assert hashlib.sha256(payload).hexdigest() == "aa612c9a4173bca1c4cea1fe4a2ab9f8f660bd8a5796e88476bab7f0d23a56f5"


@pytest.mark.parametrize("text,named", [
    ("T=/opt/x/stub; $T y; echo apply", None),
    ("$T y; T=/opt/x/stub; echo apply", "apply"),
    ("T=/opt/x/stub; printf -vT x; $T y; echo apply", "apply"),
    ("T=/opt/x/stub; cd /d; ./p a > /e/f; echo apply", None),
    ("cd /d; $T/a > $T/f; ./p a > /e/f; T=/d; ./p a; echo apply", "apply"),
], ids=["known", "used-before-it-is-set", "set-inside-a-longer-word", "written-elsewhere", "written-unseen"])
def test_a_variable_counts_only_where_the_line_has_set_it(text, named):
    assert crew_guards.command_word_names_tool(text) == named


def test_the_golden_lines_are_refused_and_allowed():
    allowed = sum(row.startswith("- ") for row in _golden())
    assert 100 < allowed < GOLDEN_LINES - 200, allowed


def test_every_mutation_anchor_is_present_exactly_once():
    import guard_linear_mutations  # pylint: disable=import-outside-toplevel
    for label, target, find, _replace, test in guard_linear_mutations.GUARD_LINEAR_MUTATIONS:
        with open(target, encoding="utf-8", newline="") as fh:
            text = fh.read().replace("\r\n", "\n")
        assert text.count(find) == 1, label
        assert test.split("::", 1)[1].split("[", 1)[0] in globals(), label


def test_php_and_compile_sizes():
    import crew_phpinert
    for size in (2048, 4096, 8191):
        assert crew_phpinert.inert("1;" * (size // 2))
        assert crew_phpinert.proven("php -r '1;'" + " " * (size - 11))
        code = "import re\n" + "re.compile()\n" * (size // 2)
        assert "compile" not in crew_guards._blank_compile(code, code)
