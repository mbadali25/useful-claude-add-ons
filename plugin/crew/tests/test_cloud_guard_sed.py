"""CLDDEV-385: what sed is told to run is judged as a command.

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
from cloud_sed_mutations import MUTATIONS  # noqa: E402  pylint: disable=wrong-import-position

TF = "terra" + "form"


def _rules(line, shell="bash"):
    return {f.rule for f in cloud_guard.scan(shell, line.replace("TF", TF)) if f.destructive}


MUST_REFUSE = [
    "sed '1e TF apply' f",
    "sed -n '$e TF apply' f",
    "sed -e '1e TF apply -auto-approve' f",
    "sed -ne '1e TF apply' f",
    "gsed '1e TF apply' f",
    "busybox sed '1e TF apply' f",
    "sudo sed '1e TF apply' f",
    "echo x | sed 's/.*/TF apply/e'",
    "echo x | sed 's|x|TF destroy|ep'",
    "echo 'TF apply' | sed e",
    "printf 'TF apply\\n' | sed 's/^//e'",
    "echo apply | sed 's/^/TF /e'",
    "bash -c \"sed '1e TF apply' f\"",
    "echo f | xargs sed '1e TF apply'",
    "find . -exec sed '1e TF apply' {} +",
    "sed '1{e TF apply\n}' f",
    "sed '1{e TF apply\\n}' f",
    "sed '1e $TF apply' TF.tf",
    "sed -e '1e TF \\' -e 'apply' f",
    "sed --expression='1e TF apply' f",
    "sed --expr='1e TF apply' f",
    "sed -s -e p -e '$e TF apply' f",
    "sed '1e true; TF apply' f",
    "sed '1e te\"\"rraform apply' f",
    "sed '/x/e TF destroy' f",
    "ls | sed 's/^/stat /e'",
    "sed e list.txt",
    "sed -e '1e TF apply' -f s.sed f",
    "find . -execdir sed '1e TF apply' {} \\;",
    "sed \"s/x/$(date)/e\" f",
    "sed \"$S\" TF apply",
    "sed -i .bak '1e TF apply' f",
    "sed \"1e echo ok\" -e '2e TF apply' f",
]

FAMILIES = [
    ("aws s3 rb s3://b --force", "cloudDestructive"),
    ("az group delete -n g", "cloudDestructive"),
    ("git push --force", "forcePush"),
    ("psql -c \"drop table x\"", "sqlDestructive"),
]

MUST_PASS = [
    "sed -n '1,20p' main.tf",
    "sed -n '5p;10,+3p' f",
    "sed '1~3d' f",
    "sed -i 's/a/b/' x.tfvars",
    "sed -i.bak -E 's#(a|b)#\\1#g' main.tf",
    "sed -i '' 's/a/b/' main.tf",
    "sed -i .bak 's/a/b/' main.tf",
    "sed 's/TF apply/x/' README.md",
    "sed -n '/TF apply/p' README.md",
    "sed '/e/d' f",
    "sed 's/e/E/g' f",
    "sed 'a e TF apply' f",
    "sed 's/x/y/w out.e' f",
    "sed \"s/$OLD/new/\" f",
    "sed -n \"${n}p\" f",
    "sed -n \"${START},${END}p\" main.tf",
    "sed -n \"$START,$((START+5))p\" main.tf",
    "sed \"s/HOST/$(cat /etc/hostname)/\" f",
    "sed \"s/V/`cat /srv/version`/\" f",
    "sed -n '/^$/q;$p' f",
    "sed ':a;N;$!ba;s/\\n/ /g' f",
    "sed -n '1!G;h;$p' f",
    "cat f | sed 's/^[ \\t]*//' | sort",
    "sed -e '/x/{s//y/;b}' -e 's/e$//' f",
    "sed '1e date' f",
    "sed -n '1e TF version' f",
    "sed -f s.sed f",
    "sed --version",
    "git commit -m \"doc: sed e runs TF apply\"",
    "grep -rn \"sed e\" .",
    "rg \"sed '1e TF apply'\" docs",
    "echo 'sed e'",
]


@pytest.mark.parametrize("line", MUST_REFUSE)
def test_must_refuse(line):
    assert _rules(line)


@pytest.mark.parametrize("command,rule", FAMILIES)
def test_every_family(command, rule):
    quoted = command.replace("'", "'\\''")
    assert rule in _rules(f"sed '1e {quoted}' f")


@pytest.mark.parametrize("line", [
    "sed '1e TF apply' f", "echo x | sed 's/.*/TF apply/e'", "sed e list.txt",
    "sed '1e aws s3 rb s3://b --force' f"])
def test_must_refuse_powershell(line):
    assert _rules(line, "powershell")


@pytest.mark.parametrize("line", MUST_PASS)
def test_must_pass(line):
    assert not _rules(line)


@pytest.mark.parametrize("line", [
    "sed -n '1,20p' main.tf", "sed -i 's/a/b/' x.tfvars", "sed 's/TF apply/x/' README.md"])
def test_must_pass_powershell(line):
    assert not _rules(line, "powershell")


def test_same_rule_as_typed():
    assert "terraformApply" in _rules("TF apply")
    assert "terraformApply" in _rules("sed '1e TF apply' f")


@pytest.mark.parametrize("line", [
    "sed '" + "1e date\n" * 12000 + "' f",
    "sed '" + "".join(f"1e date {i}\n" for i in range(8000)) + "' f",
    "sed '" + "s/a/b/;" * 14000 + "' f",
    "sed \"" + "$(a)" * 25000 + "\" f",
    "sed \"" + "$(" * 50000 + "\" f",
    "sed \"" + "${" * 50000 + "\" f",
    "sed '" + "`" * 100001 + "' f",
    "sed -" + "n" * 100000 + " p f",
    "sed '" + "".join(f"1e date {i} " + "a " * 1500 + "\n" for i in range(32)) + "' f",
], ids=["e-lines", "distinct-e", "s-flags", "subst", "open-subst", "open-brace", "backticks",
        "long-option", "big-commands"])
def test_long_input_is_quick(line):
    started = time.monotonic()
    cloud_guard.scan("bash", line)
    assert time.monotonic() - started < 10


_END = "; TF destroy"
_LONG_VALUE = "X=" + "a" * 14000 + "; "


@pytest.mark.parametrize("line", [
    "find . " + "-exec sed p " * 4000 + _END,
    "find . " + "-exec sed '1e date' " * 2500 + _END,
    "find . " + "-exec sed e " * 4000 + _END,
    _LONG_VALUE + "echo x | sed \"1e " + "$X " * 1500 + "\"" + _END,
    _LONG_VALUE + "sed \"$(echo 1e) " + "$X " * 1500 + "\" f" + _END,
    _LONG_VALUE + "sed \"s/" + "$X" * 1500 + "/b/\" f" + _END,
    _LONG_VALUE + "sed '1e date' f; " * 100 + "sed \"1e " + "$X " * 1500 + "\" f" + _END,
], ids=["find-many", "find-many-e", "find-many-opaque", "value-e", "value-run-time", "value-s", "value-after-many"])
def test_long_work_is_capped_and_the_rest_is_judged(line):
    started = time.monotonic()
    rules = _rules(line)
    assert time.monotonic() - started < 10
    assert "terraformApply" in rules


def test_more_command_text_than_crew_reads_is_refused():
    assert "cloudGuard" in _rules("sed '1e echo " + "a " * 9000 + "' f")


def test_the_cap_starts_again_for_each_line():
    for _ in range(3):
        assert not _rules("sed '1e echo " + "a " * 5000 + "' f")


@pytest.mark.parametrize("line", [
    "from=1; to=5; sed -n \"$from,$to p\" f",
    "sed -n \"$((from)),$((to))p\" f",
    "sed -n \"${from},${to}p\" f",
])
def test_a_range_that_reads_as_sed_passes(line):
    assert not _rules(line)


@pytest.mark.parametrize("shell", ["bash", "powershell"])
@pytest.mark.parametrize("line", [
    "sed -n \"$from,$to p\" FILE",
    "sed -n \"$lo,$hi p\" \"$f\"",
    "sed -n \"$from,$to{/text/p}\" main.tf",
])
def test_a_bare_variable_range_passes(line, shell):
    assert not _rules(line, shell)


def test_a_long_script_crew_does_not_read_is_refused():
    assert "cloudGuard" in _rules(_LONG_VALUE + "sed \"s/" + "$X" * 100 + "/b/\" f")


@pytest.mark.parametrize("name,target,find,_replace,_case", MUTATIONS)
def test_mutation_anchor_is_unique(name, target, find, _replace, _case):
    with open(target, encoding="utf-8") as handle:
        assert handle.read().count(find) == 1, name
