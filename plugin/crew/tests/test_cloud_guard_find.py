"""CLDDEV-396: what `find` is told to run is judged as a command.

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
from cloud_find_mutations import MUTATIONS  # noqa: E402  pylint: disable=wrong-import-position

TF = "terra" + "form"


def _seen(line, shell="bash"):
    return {(f.rule, f.cloud, f.destructive) for f in cloud_guard.scan(shell, line.replace("TF", TF))}


def _destructive(line, shell="bash"):
    return {f.rule for f in cloud_guard.scan(shell, line.replace("TF", TF)) if f.destructive}


# Each is judged behind `find` as it is when typed on its own.
COMMANDS = [
    "aws s3 rb s3://b --force",
    "aws ec2 terminate-instances --instance-ids i-1",
    "aws --profile p cloudformation delete-stack --stack-name s",
    "aws s3 ls",
    "aws s3 cp f s3://b/",
    "az group delete -n g",
    "az vm list",
    "sudo aws s3 rb s3://b",
    "env AWS_PROFILE=p aws s3 rm s3://b/k",
    "bash -c 'aws s3 rb s3://b'",
    "sh -c 'az group delete -n g'",
    "/usr/local/bin/aws s3 rb s3://b",
    "git push --force",
    "gh pr merge 1 --admin",
    "ssh host true",
]

SHAPES = [
    "find . -exec CMD \\;",
    "find . -name '*.x' -exec CMD ';'",
    "find . -execdir CMD \\;",
    "find . -ok CMD \\;",
    "find . -okdir CMD \\;",
    "find . -exec true \\; -exec CMD \\;",
    "find . -exec CMD \\; -print",
    "gfind . -exec CMD \\;",
    "busybox find . -exec CMD \\;",
    "sudo find . -exec CMD \\;",
    "echo x && find . -type f -exec CMD \\;",
]


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("shape", SHAPES)
def test_judged_as_typed(shape, command):
    typed = _seen(command)
    assert typed, command
    assert typed <= _seen(shape.replace("CMD", command))


MUST_REFUSE = [
    "find . -exec aws s3 rm s3://b/{} \\;",
    "find . -exec aws s3 rm s3://b --recursive {} +",
    "find . -name delete -exec aws ec2 {} \\;",
    "find . -exec aws {} ls \\;",
    "find . -exec az group {} -n g \\;",
    "find . -exec aws --region r s3 {} s3://b \\;",
    "find . -exec aws s3 rm s3://b/k",
    "find . -name -exec -exec aws s3 rb s3://b \\;",
    "find . -exec xargs aws s3 rm \\;",
    "echo 'aws s3 rb s3://b' | find . -exec sh \\;",
    "bash -c 'find . -exec aws s3 rb s3://b \\;'",
    "ls | xargs -I{} find {} -exec aws s3 rb s3://b \\;",
]


@pytest.mark.parametrize("line", MUST_REFUSE)
def test_must_refuse(line):
    assert _destructive(line), line


MUST_PASS = [
    "find .",
    "find . -name '*.py' -type f -print0",
    "find . -name '*.tf' -exec TF fmt {} \\;",
    "find . -name '*.tf' -exec TF validate \\;",
    "find . -type f -exec grep -l 'aws s3 rb' {} +",
    "find . -type f -exec grep -n -- -exec {} \\;",
    "find . -exec echo aws s3 rb s3://b \\;",
    "find . -exec rm -f {} +",
    "find . -exec chmod +x {} \\;",
    "find . -name '*.sh' -exec bash -n {} \\;",
    "find . -name '*.sh' -exec shellcheck {} +",
    "find . -name '*.sh' -executable -exec {} \\;",
    "find . -exec ./run.sh {} \\;",
    "find . -exec sh -c 'echo \"$1\"' _ {} \\;",
    "find . -exec sh -c 'for f; do wc -l \"$f\"; done' sh {} +",
    "find . -name .git -execdir git -C {} status \\;",
    "find . -exec git log -1 --format=%H -- {} \\;",
    "find . -exec sed -n '1,5p' {} +",
    "find . -exec awk '{print $1}' {} +",
    "find . -exec env LC_ALL=C sort -o {} {} \\;",
    "find . -exec xargs -a {} echo \\;",
    "find . -name aws -exec ls -l {} +",
    "find /usr -name az -exec file {} \\;",
    "find . -exec python3 -m json.tool {} /dev/null \\;",
]


@pytest.mark.parametrize("line", MUST_PASS)
@pytest.mark.parametrize("shell", ["bash", "powershell"])
def test_must_pass(line, shell):
    assert not _destructive(line, shell), line


@pytest.mark.parametrize("line", [
    "find . -exec az group --debug {} -n g \\;",
    "find . -exec az --debug group {} -n g \\;",
    "find . -exec az group --only-show-errors {} \\;",
    "find . -exec az group --verb {} \\;",
    "find . -exec az group --subscription s {} \\;",
    "find . -exec az -o table group {} \\;",
    "find . -exec az group --query=x {} \\;",
    "find . -exec sudo az group --debug {} \\;",
    "find . -exec aws --debug s3 {} \\;",
    "find . -exec aws s3 --region r {} \\;",
    "find . -exec aws s3 --reg r {} \\;",
    "find . -exec aws s3 --cli-error-format x {} \\;",
    "find . -exec sh -c 'aws s3 {} s3://b' \\;",
    "find . -exec bash -c 'az group --debug {}' \\;",
    "find . -exec pwsh -c 'aws ec2 {}' \\;",
])
def test_an_operation_written_as_braces_is_refused(line):
    assert "cloudDestructive" in _destructive(line), line


# A script on the line's stdin is judged whatever `find` ran before the command that reads it.
@pytest.mark.parametrize("earlier", [
    "aws s3 ls", "bash -n {}", "sh -c 'aws s3 ls'", "psql -c 'select 1'", "az vm list", "ssh host true",
    "git push --force",
])
@pytest.mark.parametrize("reader", ["sh", "bash", "busybox sh", "sudo sh"])
def test_a_piped_script_is_judged_after_an_earlier_command(earlier, reader):
    line = f"echo 'aws s3 rb s3://b' | find . -exec {earlier} \\; -exec {reader} \\;"
    assert any(f.what.startswith("aws s3 rb") or f.text.startswith("aws s3 rb")
               for f in cloud_guard.scan("bash", line)), line


def test_piped_sql_is_judged_after_an_earlier_client():
    line = "echo 'drop table t' | find . -exec mysql -e 'select 1' \\; -exec psql db \\;"
    assert "sqlDestructive" in _destructive(line)


def test_a_long_command_is_not_repeated_into_every_log_row(tmp_path):
    (tmp_path / ".crew").mkdir()
    command = "find . " + "".join(f"-exec aws s3 rm s3://b/k{n} \\; " for n in range(5000))
    rows = [("cloudDestructive", "-", "deny", "aws s3 rm")] * 5000
    cloud_guard._log_rows(str(tmp_path), "1", rows, command)  # pylint: disable=protected-access
    log = (tmp_path / ".crew" / "guard.log").read_text(encoding="utf-8")
    assert len(log.splitlines()) == 5000 and command in log.splitlines()[0]
    assert len(log) < 2 * cloud_guard.LOG_COMMAND_CHARS


def test_an_ordinary_command_is_in_every_log_row(tmp_path):
    (tmp_path / ".crew").mkdir()
    rows = [("cloudDestructive", "-", "deny", "aws s3 rm")] * 3
    cloud_guard._log_rows(str(tmp_path), "1", rows, "aws s3 rm x")  # pylint: disable=protected-access
    assert (tmp_path / ".crew" / "guard.log").read_text(encoding="utf-8").count("aws s3 rm x") == 3


@pytest.mark.parametrize("line", [
    "find . -exec az storage blob upload --debug -f {} -n {} \\;",
    "find . -exec az deployment group create --verbose -f {} \\;",
    "find . -exec az vm list -o table --query {} \\;",
    "find . -exec aws s3 cp --debug {} s3://b/ \\;",
    "find . -exec aws s3 cp --region r {} s3://b/ \\;",
    "find . -exec sh -c 'aws s3 cp {} s3://b/' \\;",
    "find . -exec aws s3 cp {} s3://b/{} \\;",
    "find . -exec aws s3 cp {} s3://b/ \\;",
    "find . -exec az storage blob upload -f {} -n {} \\;",
    "find . -exec aws s3 ls help \\;",
])
def test_found_files_as_arguments_are_not_destructive(line):
    assert not _destructive(line)


@pytest.mark.parametrize("command,moved", [("cat {}", False), ("aws s3 ls", True)])
def test_execdir_marks_the_folder_as_moved_only_for_what_is_judged(command, moved):
    ctx = {"cd": False, "switch": False, "engaged": False, "dispatch": {}}
    cloud_guard.scan("bash", f"find . -execdir {command} \\;", ctx=ctx)
    assert ctx["cd"] is moved


def test_a_repeated_command_is_judged_once():
    found = cloud_guard.scan("bash", "find . " + "-exec aws s3 ls \\; " * 500)
    assert len(found) == 1


LARGE = [
    "find . -exec aws s3 ls \\;\n" * 3000,
    "find . " + "-exec aws s3 ls \\; " * 10000,
    "find . " + "".join(f"-exec aws s3 ls s3://b{n} \\; " for n in range(5000)),
    "find . " + "-exec " * 3000,
    "find . -exec aws s3 ls " + "x " * 100000 + "\\;",
    "find . -exec " + "env " * 3000 + "aws s3 ls \\;",
    "find . " + "-exec sh -c 'aws s3 ls' \\; " * 1000,
    "find . " + "-exec psql \\; -exec sh \\; " * 2000 + "<<E\n" + "select 1;\n" * 5000 + "E",
    "find . -exec aws s3 ls '" + "x " * 100000,
    "find . -exec aws \"" * 5000,
]


@pytest.mark.parametrize("line", LARGE, ids=[str(n) for n in range(len(LARGE))])
def test_large_lines_are_read_quickly(line):
    started = time.monotonic()
    cloud_guard.scan("bash", line)
    assert time.monotonic() - started < 10


@pytest.mark.parametrize("name,target,find,_replace,_case", MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_mutation_anchor_is_unique(name, target, find, _replace, _case):
    with open(target, encoding="utf-8") as handle:
        assert handle.read().count(find) == 1, name
