"""CLDDEV-393: what awk is told to run is judged as a command.

Every line here is text handed to `cloud_guard.scan`; nothing is run."""
# pylint: disable=missing-function-docstring
import os
import sys
import time

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "hooks", "scripts"))
sys.path.insert(0, _HERE)

import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
import crew_awk  # noqa: E402  pylint: disable=wrong-import-position
from cloud_awk_mutations import MUTATIONS  # noqa: E402  pylint: disable=wrong-import-position

TF = "terra" + "form"


def _rules(line, shell="bash"):
    return {f.rule for f in cloud_guard.scan(shell, line.replace("TF", TF)) if f.destructive}


MUST_REFUSE = [
    "awk 'BEGIN{system(\"TF apply\")}'",
    "awk 'BEGIN { system (\"TF apply -auto-approve\") }'",
    "gawk 'BEGIN{system(\"TF destroy\")}'",
    "mawk '{system(\"TF apply\")}' f",
    "nawk 'END{system(\"TF apply\")}' f",
    "busybox awk 'BEGIN{system(\"TF apply\")}'",
    "sudo awk 'BEGIN{system(\"TF apply\")}'",
    "awk 'BEGIN{\"TF apply\" | getline x; print x}'",
    "awk 'BEGIN{while ((\"TF apply\" | getline l) > 0) print l}'",
    "awk 'BEGIN{if (1) \"TF apply\" | getline}'",
    "awk 'BEGIN{print \"yes\" | \"TF apply\"}'",
    "awk '{printf \"%s\\n\", $1 | \"TF destroy\"}' f",
    "awk 'BEGIN{print \"y\" |& \"TF apply\"}'",
    "awk 'BEGIN{system(\"TF \" \"apply\")}'",
    "awk 'BEGIN{c=\"TF apply\"; system(c)}'",
    "awk 'BEGIN{c=\"TF\"; c=c \" apply\"; system(c)}'",
    "awk 'BEGIN{c=\"TF apply\"; c | getline r}'",
    "awk -v c='TF apply' 'BEGIN{system(c)}'",
    "awk -vc='TF apply' 'BEGIN{system(c)}'",
    "awk 'BEGIN{system(c)}' c='TF apply' f",
    "awk -e 'BEGIN{system(\"TF apply\")}'",
    "awk --source='BEGIN{system(\"TF apply\")}'",
    "awk 'BEGIN{system(\"TF apply \" d)}'",
    "awk 'BEGIN{system(\"TF -chdir=\" d \" apply\")}'",
    "awk 'BEGIN{system(sprintf(\"TF apply %s\", d))}'",
    "awk '{system($0)}' f",
    "echo 'TF apply' | awk '{system($0)}'",
    "echo 'TF apply' | awk '{$0 | getline}'",
    "echo apply | awk '{system(\"sh -c \" $0)}'",
    "awk '{system($1 \" apply\")}' f",
    "awk 'BEGIN{getline c; system(c)}'",
    "bash -c \"awk 'BEGIN{system(\\\"TF apply\\\")}'\"",
    "echo f | xargs awk 'BEGIN{system(\"TF apply\")}'",
    "find . -exec awk 'BEGIN{system(\"TF apply\")}' {} +",
    "awk 'BEGIN{system(\"te\" \"rraform apply\")}'",
    "awk 'BEGIN{system(\"te\\x72raform apply\")}'",
    "awk 'BEGIN{f=\"system\"; @f(\"TF apply\")}'",
    "awk '/[/]/ {system(\"TF apply\")}' f",
    "awk '/[a {system(\"TF apply\")}' f",
    "awk \"$P\" TF apply",
    "awk 'BEGIN{print \"TF apply\" | \"sh\"}'",
    "awk '{print $0 | \"bash -e\"}' cmds.txt",
    "awk '{print $0 | \"/bin/sh\"}' cmds.txt",
    "awk 'BEGIN{system(\"sh\")}'",
    "awk 'BEGIN{print \"drop table x;\" | \"psql -d app\"}'",
    "awk '{system(\"timeout 5 \" $0)}' f",
    "awk '{system(\"cd /tmp && \" $0)}' f",
    "awk '{system(\"echo \\047a\\047; \" $0)}' f",
    "awk '{system(\"echo it # don\\047t\\n\" $0)}' f",
    "awk '{system(\"echo \\\"$(\" $0 \")\\\"\")}' f",
    "awk '{system(\"bash -c \\\"cd /tmp && \" $0 \"\\\"\")}' f",
    "awk '{system(\"eval \\047true; \" $0 \"\\047\")}' f",
    "awk '/[^/]+/ {system(\"TF apply\")}' f",
    "awk '{ if (x) /a/; system(\"TF apply\") }' f",
    "awk -f - <<'E'\nBEGIN{system(\"TF apply\")}\nE",
]

FAMILIES = [
    ("aws s3 rb s3://b --force", "cloudDestructive"),
    ("az group delete -n g", "cloudDestructive"),
    ("git push --force", "forcePush"),
    ("psql -c \\\"drop table x\\\"", "sqlDestructive"),
]

MUST_PASS = [
    "awk '{print $1}' f",
    "awk -F'|' '{print $2, $NF}' f",
    "awk -F '|' '{print $1 \"|\" $2}' f",
    "awk '{s+=$3} END {print s}' f",
    "awk '{n[$1]++} END {for (k in n) print k, n[k]}' access.log",
    "awk 'NR>1 && ($2 > 10 || $3 == \"x\")' f",
    "awk '/TF apply/ {print NR \": \" $0}' log.txt",
    "awk '$0 ~ /error|warn/' log.txt",
    "awk '{gsub(/[|]/, \"\"); print}' f",
    "awk '{split($0, a, \"|\"); print a[1]}' f",
    "awk '/[^ ]+@[a-z]+/ {print $1}' f",
    "awk '{print $1 > \"out.txt\"}' f",
    "awk '{print \"system\", $1}' f",
    "awk '{print $1 | \"sort -rn\"}' f",
    "awk '{print $1 | \"sort | uniq -c\"}' f",
    "awk '{print | \"cat 1>&2\"}' f",
    "awk -v col=2 '{print $col | \"sort -k\" col}' f",
    "awk 'BEGIN{cmd=\"sort -u\"} {print $1 | cmd} END{close(cmd)}' f",
    "awk 'BEGIN{\"date\" | getline d; print d}'",
    "awk '{cmd = \"date -d \" $1 \" +%s\"; cmd | getline t; close(cmd); print t}' f",
    "awk '{system(\"mkdir -p out/\" $1)}' f",
    "awk '{system(\"rm -f \" $1)}' f",
    "awk '{system(sprintf(\"echo %s\", $1))}' f",
    "awk 'BEGIN{system(\"date\")}'",
    "awk '{system(\"\")}' f",
    "awk -f prog.awk data.txt",
    "awk \"$PROG\" f",
    "awk -v n=\"$N\" 'NR==n' f",
    "awk \"{print \\$$COL}\" f",
    "awk '{system(\"bash ./check.sh \" $1)}' f",
    "awk '{system(\"timeout 5 curl -sI \" $1)}' f",
    "awk '{system(\"sh -c 'true'\")}' f",
    "awk '{print $1 | \"xargs -n1 basename\"}' f",
    "awk '{print \"select 1;\" | \"psql -d app\"}' f",
    "awk '{printf \"%-10s %5.1f\\n\", $1, $2/1024}' f",
    "awk 'BEGIN{FS=\",\"} $3 ~ /^[0-9]+$/ {t+=$3} END {printf \"%.2f\\n\", t/NR}' x.csv",
    "awk '!seen[$0]++' f",
    "awk '/start/,/end/' f",
    "awk -F: '{print $1 | \"column -t\"}' /etc/passwd",
    "find . -name '*.log' -exec awk '{print $1}' {} +",
    "ps aux | awk '{print $2}' | xargs echo",
    "git commit -m \"fix: awk system() call runs TF apply\"",
    "grep -rn 'awk.*system(' .",
    "rg \"awk 'BEGIN{system(\\\"TF apply\\\")}'\" docs",
    "echo 'awk BEGIN{system()}'",
    "awk -v c='sort -u' '{print $1 | c}' f",
    "awk '{print $1\"\\t\"$2}' f",
    "awk -F'[|]' '{print $1}' f",
    "awk -v OFS='|' '{$1=$1; print}' f",
    "awk 'BEGIN{OFS=\"|\"} {print $1,$2}' f",
    "awk '{ if ($1 == \"a\" || $2 == \"b\") print }' f",
    "awk '$1 ~ /^(a|b)$/' f",
    "awk '/a|b/{c++} END{print c+0}' f",
    "awk '{gsub(/\"/, \"\"); print | \"sort\"}' f",
    "awk '{ \"uname\" | getline os; print os }' f",
    "awk '{printf \"%s|\", $1}' f",
    "awk '{x = ($3/1024)/1024; print x \" MB|\"}' f",
    "awk -v d=\"$(date)\" '{print d, $0 | \"tee -a log\"}' f",
    "awk '{system(\"echo \" $1 \" >> out\")}' f",
    "awk '{system(\"git log -1 --format=%h -- \" $1)}' f",
    "awk '{system(\"test -f \" $1 \" && echo \" $1)}' f",
    "awk '{cmd=\"md5sum \\\"\" $0 \"\\\"\"; cmd | getline s; close(cmd); print s}' f",
    "ls | awk '{print \"mv \" $1 \" \" tolower($1)}' | sh",
    "kubectl get pods | awk '/Error/{print $1 | \"xargs kubectl delete pod\"}'",
    "awk 'function f(x){return x} {print f($1)}' f",
    "awk '{print $1 > (\"out_\" $2 \".txt\")}' f",
    "awk '{ while ((getline l < \"x|y\") > 0) print l }'",
    "awk '/user@example.com/' f",
    "awk '{sub(/@.*/,\"\"); print}' f",
    "awk -F/ '/[^/]+\\.(js|ts)$/ {print $NF}' f",
    "awk '$1 ~ /^[^/]+$/ && $2 ~ /GET|POST/' f",
    "awk '{system(\"curl -s '\\''http://h/?a=1&\" $1 \"'\\''\")}' f",
    "awk '{system(\"curl -s \\047http://h/?a=1&\" $1 \"\\047\")}' f",
    "awk '{system(\"echo \\\"\" $1 \";\" $2 \"\\\" >> out\")}' f",
    "awk '{system(\"echo \\047\" $1 \"|\" $2 \"\\047 | md5sum\")}' f",
    "awk '{system(\"echo \\\"\" $1 \"|\" $2 \"\\\" | grep x\")}' f",
    "awk '{c = \"echo \\\"\" $1 \"|\" $2 \"\\\" | md5sum\"; c | getline h; print h}' f",
    "awk '{print $1 \"|\" $2 | \"md5sum\"}' f",
    "awk '{print $0 | \"grep -E \\047a|sh\\047\"}' f",
    "awk '{ if (x) /a|b/ }' f",
    "awk '{ while (i < 2) /a|b/ }' f",
    "awk '{ if (x) print; else /a|b/ }' f",
]


@pytest.mark.parametrize("line", MUST_REFUSE)
def test_must_refuse(line):
    assert _rules(line)


@pytest.mark.parametrize("command,rule", FAMILIES)
def test_every_family(command, rule):
    assert rule in _rules(f"awk 'BEGIN{{system(\"{command}\")}}'")


@pytest.mark.parametrize("line", [
    "awk 'BEGIN{system(\"TF apply\")}'", "awk '{system($0)}' f",
    "awk 'BEGIN{system(\"aws s3 rb s3://b --force\")}'"])
def test_must_refuse_powershell(line):
    assert _rules(line, "powershell")


@pytest.mark.parametrize("line", MUST_PASS)
def test_must_pass(line):
    assert not _rules(line)


@pytest.mark.parametrize("line", [
    "awk '{print $1}' f", "awk '{s+=$3} END {print s}' f", "awk '{print $1 | \"sort\"}' f"])
def test_must_pass_powershell(line):
    assert not _rules(line, "powershell")


_SIZE = 100_000


def _fill(piece):
    return piece * (_SIZE // len(piece) + 1)


@pytest.mark.parametrize("line", [
    "awk 'BEGIN{" + _fill("system(\"date\");") + "}'",
    "awk 'BEGIN{" + _fill("system(\"date\" 1);system(\"d\" 2);") + "}'",
    "awk '{" + _fill("print $1 | \"sort\";") + "}' f",
    "awk '{print " + _fill("$1 | ") + "\"sort\"}' f",
    "awk 'BEGIN{" + _fill("system(") + "}'",
    "awk 'BEGIN{system" + _fill("(") + _fill(")") + "}'",
    "awk 'BEGIN{" + _fill("c=") + "1; system(c)}'",
    "awk 'BEGIN{" + _fill("c=c d;") + "system(c)}'",
    "awk 'BEGIN{" + "".join(f"v{i}=v{i + 1} v{i + 1};" for i in range(7000)) + "system(v0)}'",
    "awk '" + _fill("\"") + " system(' f",
    "awk '" + _fill("/[[:") + " system(' f",
    "awk 'BEGIN{" + _fill("x | getline;") + "}'",
    "awk '{print $1}' " + _fill("file "),
    "find . " + _fill("-exec awk 'BEGIN{system(\"date\")}' + "),
    "awk -v c=" + "a" * 14000 + " 'BEGIN{" + _fill("system(c c c c);") + "}'",
], ids=["system", "distinct", "pipes", "pipe-chain", "open-calls", "deep-parens", "assign-chain",
        "self-append", "variables", "quotes", "brackets", "getline", "operands", "find", "big-value"])
def test_long_input_is_quick(line):
    started = time.monotonic()
    cloud_guard.scan("bash", line)
    assert time.monotonic() - started < 10


@pytest.mark.parametrize("line", [
    "awk 'BEGIN{" + _fill("system(\"date\");") + "}'; TF destroy",
    "awk '{print " + _fill("$1 | ") + "\"sort\"}' f; TF destroy",
    "awk 'BEGIN{system(\"echo " + "a " * 9000 + "\")}'; TF destroy",
], ids=["many-system", "pipe-chain", "big-command"])
def test_over_the_cap_is_refused_and_the_rest_is_judged(line):
    rules = _rules(line)
    assert "terraformApply" in rules


def test_more_command_text_than_crew_reads_is_refused():
    assert "cloudGuard" in _rules("awk 'BEGIN{system(\"echo " + "a " * 9000 + "\")}'")


def test_more_program_than_crew_reads_is_refused():
    assert "cloudGuard" in _rules("awk 'BEGIN{" + _fill("system(\"date\");") * 3 + "}'")


@pytest.mark.parametrize("line", [
    "awk -v c=" + "a" * 90_000 + " 'BEGIN{system(" + "c " * 4000 + ")}'",
    "awk 'BEGIN{c=\"" + "a" * 50_000 + "\"; system(" + "c " * 20_000 + ")}'",
    "awk -v c=" + "a" * 90_000 + " 'BEGIN{" + ("system(" + "c " * 40 + ");") * 2500 + "}'",
], ids=["given", "assigned", "many-calls"])
def test_text_spelled_from_variables_is_capped(line):
    started = time.monotonic()
    rules = _rules(line + "; TF destroy")
    assert time.monotonic() - started < 10
    assert {"cloudGuard", "terraformApply"} <= rules


@pytest.mark.parametrize("line", [
    "awk 'BEGIN{system(\"" + "\n" * 8000 + "\" d)}'",
    "awk 'BEGIN{system(\"" + "`" * 16000 + "\" d)}'",
    "awk 'BEGIN{system(\"" + ";" * 16000 + "\" d)}'",
    "awk 'BEGIN{system(\"a/" * 2000 + "\")}'",
    "awk '" + "print " * 17_000 + " \"| system('",
], ids=["newlines", "backticks", "separators", "slashes", "unread-prints"])
def test_repeated_shapes_in_a_command_are_quick(line):
    started = time.monotonic()
    cloud_guard.scan("bash", line)
    assert time.monotonic() - started < 10


_CALLS = "system(x);" * 20


@pytest.mark.parametrize("program", [
    "BEGIN{x=\"" + "{" * 16000 + "<\" d; " + _CALLS + "}",
    "BEGIN{x=\"" + "(" * 16000 + "<\" d; " + _CALLS + "}",
    "BEGIN{x=\"" + " " * 16000 + "<\" d; " + _CALLS + "}",
    "BEGIN{x=\"" + "`" * 16000 + "<\" d; " + _CALLS + "}",
    "BEGIN{x=\"" + ";" * 16000 + "<\" d; " + _CALLS + "}",
    "BEGIN{x=\"" + ";" * 199000 + "<\" d; " + _CALLS + "}",
    "BEGIN{x=\"" + "{" * 199000 + "<\" d; " + _CALLS + "}",
    "BEGIN{x=\"" + "echo \\047" * 2000 + "\" d; " + _CALLS + "}",
    "BEGIN{x=\"sudo " + "-a " * 5000 + "\" d; " + _CALLS + "}",
    "BEGIN{" + "".join(f"x{i}=\"{{{{\" d;" for i in range(3)) + "x=\"" + "{" * 16000 + "\" d; "
    + "system(x i);" * 20 + "}",
    "BEGIN{" + "if (x) " * 14000 + "system(\"date\")}",
    "BEGIN{" + "/[[:" * 25000 + " system(1)}",
    "BEGIN{x=\"" + ";" * 16000 + "<\" d; " + "system(x);" * 18000 + "}",
], ids=["braces", "parens", "blanks", "backticks", "separators", "separators-199k", "braces-199k", "quotes",
        "runner-flags", "distinct-texts", "heads", "brackets", "one-text-many-calls"])
def test_a_made_command_is_judged_in_linear_time(program):
    started = time.monotonic()
    rules = _rules("awk '" + program + "'; TF destroy")
    assert time.monotonic() - started < 8
    assert "terraformApply" in rules


def _many(piece, count=11000):
    return "".join(piece.replace("@", str(i)) for i in range(count))


# Two large counts on one line: each pair must cost their sum, not their product.
PRODUCTS = {
    "values-calls": "awk 'BEGIN{" + _many("x=d @;") + "system(x);" * 9000 + "}'",
    "shell-values-calls": "awk 'BEGIN{" + _many("x=\"sh >@\";", 6000) + "system(x);" * 9000 + "}'",
    "values-pipes": "awk '{" + _many("x=d @;") + "print | x;" * 9000 + "}'",
    "values-input-pipes": "awk '{" + _many("x=d @;") + "x | getline;" * 6000 + "}'",
    "sql-values-strings": "awk '{" + _many("x=\"psql -d @\";", 3000) + "a=\"q\";" * 15000 + "print | x}'",
    "sql-pipes-strings": "awk '{" + _many("print | \"psql -d @\";", 3000) + "a=\"q\";" * 15000 + "}'",
    "many-variables": "awk 'BEGIN{" + _many("v@=\"d\";system(v@);", 6000) + "}'",
    "variables-values": "awk 'BEGIN{" + _many("x=d @;", 6000) + _many("y@=x x;system(y@);", 4000) + "}'",
    "given-values-calls": "awk " + "-v x=d " * 9000 + "'BEGIN{" + "system(x);" * 9000 + "}'",
    "appends-values": "awk 'BEGIN{" + _many("x=d @;", 5000) + "x=x \"a\";" * 5000 + "system(x)}'",
    # Many programs, each spelling out as much as one is allowed.
    "programs-spelled": "; ".join(["awk 'BEGIN{c=\"" + ";" * 1000 + "\"; "
                                   + _many("system(c c c c c c c c c c c c c @);", 30) + "}'"] * 110),
}


@pytest.mark.parametrize("name", list(PRODUCTS))
def test_two_large_counts_do_not_multiply(name):
    started = time.monotonic()
    rules = _rules(PRODUCTS[name] + "; TF destroy")
    assert time.monotonic() - started < 8
    assert "terraformApply" in rules


def test_the_spelled_text_cap_starts_again_for_each_line():
    line = "awk 'BEGIN{c=\"" + "a" * 4000 + "\"; system(\"echo \" c)}'"
    for _ in range(120):
        assert not _rules(line)


def _unclosed(opener, size):
    return "awk 'BEGIN{system(a)} END{" + "a=1 " * (size // 4) + opener + "'"


UNCLOSED = {
    "paren-32k": _unclosed("(", 32_000),
    "bracket-32k": _unclosed("[", 32_000),
    "paren-160k": _unclosed("(", 160_000),
    "bracket-160k": _unclosed("[", 160_000),
    "appends-160k": "awk 'BEGIN{system(a)} END{" + "a=a 1 " * 26_000 + "('",
    "pipes-160k": "awk '{" + "print | x (" * 14_000 + "}'",
    "many-programs": "; ".join([_unclosed("(", 3_500)] * 45),
    "sprintf-long": "awk 'BEGIN{" + "system(sprintf(\"" + "a" * 100_000 + "\"));" * 1 + "system(x);" * 5000 + "}'",
    "sprintf-repeated": "awk 'BEGIN{c=sprintf(\"" + "a" * 90_000 + "\"); " + "c=sprintf(\"%s\",c);" * 3000
                        + "system(c)}'",
}


@pytest.mark.parametrize("name", list(UNCLOSED))
def test_an_unclosed_bracket_does_not_multiply(name):
    started = time.monotonic()
    rules = _rules(UNCLOSED[name] + "; TF destroy")
    assert time.monotonic() - started < 8
    assert "terraformApply" in rules


@pytest.mark.parametrize("opener", ["(", "["])
def test_reading_past_an_unclosed_bracket_is_charged(opener):
    program = "BEGIN{system(a)} END{" + "a=1 " * 200 + opener
    assert crew_awk.awk_executes([program])[1] == "more program than crew reads"


def _whats(line):
    return [f.what for f in cloud_guard.scan("bash", line.replace("TF", TF)) if f.destructive]


@pytest.mark.parametrize("line", [
    "awk 'BEGIN{system(\"date\")}'",
    "awk '{print $1 | \"sort\"}' f",
    "awk \"$PROG\" f TF",
    "find . -exec awk 'BEGIN{system(\"date\")}' {} +",
])
def test_no_time_left_refuses(monkeypatch, line):
    monkeypatch.setattr(cloud_guard, "_AWK_SECONDS", 0.0)
    rules = _rules(line + "; TF destroy")
    assert {"cloudGuard", "terraformApply"} <= rules
    assert any("in the time crew allows" in what for what in _whats(line))


@pytest.mark.parametrize("program", [
    "BEGIN{" + "x=1;" * 400 + "system(\"date\")}",
    "BEGIN{x=\"" + "a;" * 400 + "\"; system(x)}",
    "BEGIN{system(\"echo " + "a;" * 400 + "\")}",
    "/" + "a" * 2000 + "/ {system(\"date\")}",
], ids=["tokens", "variable", "heads", "regex"])
def test_time_running_out_part_way_refuses(monkeypatch, program):
    ticks = [0.0]

    def clock():
        ticks[0] += 0.01
        return ticks[0]
    monkeypatch.setattr(crew_awk, "_clock", clock)
    commands, opaque = crew_awk.awk_executes([program], None, {"spelled": 10**6, "deadline": 1.0})
    assert not commands and "in the time crew allows" in opaque


def test_a_deadline_that_passes_between_commands_refuses(monkeypatch):
    monkeypatch.setattr(cloud_guard, "awk_late", lambda deadline: True)
    assert any("in the time crew allows" in what for what in _whats("awk 'BEGIN{system(\"date\")}'"))


def test_a_nested_awk_keeps_the_outer_deadline(monkeypatch):
    seen = []

    def spy(words, stdin=None, budget=None):
        seen.append(budget["deadline"])
        return crew_awk.awk_executes(words, stdin, budget)
    monkeypatch.setattr(cloud_guard, "awk_executes", spy)
    _rules("awk 'BEGIN{system(\"awk \\\"BEGIN{system(1)}\\\"\")}'")
    assert len(seen) == 2 and seen[0] == seen[1]


@pytest.mark.parametrize("line", MUST_PASS)
def test_everyday_commands_are_far_under_the_deadline(line):
    started = time.monotonic()
    cloud_guard.scan("bash", line.replace("TF", TF))
    assert time.monotonic() - started < cloud_guard._AWK_SECONDS / 4  # pylint: disable=protected-access


def test_text_spelled_from_variables_stops_the_reading():
    commands, opaque = crew_awk.awk_executes(["-v", "c=" + "a" * 90_000, "BEGIN{system(c c c c c)}"])
    assert not commands and opaque == "more program than crew reads"


@pytest.mark.parametrize("name,target,find,_replace,_case", MUTATIONS)
def test_mutation_anchor_is_unique(name, target, find, _replace, _case):
    with open(target, encoding="utf-8") as handle:
        assert handle.read().count(find) == 1, name
