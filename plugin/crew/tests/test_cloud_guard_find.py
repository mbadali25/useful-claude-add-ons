"""CLDDEV-396: what `find` is told to run is judged as a command.

Every line here is text handed to `cloud_guard.scan`; nothing is run."""
# pylint: disable=missing-function-docstring
import json
import os
import subprocess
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
    "fd -x " * 20000 + "ls",
    "fd " + "-x aws s3 ls \\; " * 10000,
    "find . " + "".join(f"-name a{n}* " for n in range(5000)) + "-exec {} x \\; " * 2000,
]


def test_fd_inside_fd_is_refused_not_read_for_ever():
    assert cloud_guard.UNREADABLE_RULE in {f.rule for f in cloud_guard.scan("bash", "fd -x " * 30 + "ls")}
    assert not _destructive("fd -x fd -x ls")


@pytest.mark.wallclock
@pytest.mark.parametrize("line", LARGE, ids=[str(n) for n in range(len(LARGE))])
def test_large_lines_are_read_quickly(line):
    started = time.monotonic()
    cloud_guard.scan("bash", line)
    assert time.monotonic() - started < 10


FD_SHAPES = [
    "fd -x CMD",
    "fd -e x -X CMD",
    "fdfind . --exec CMD",
    "fd --exec-batch CMD",
    "fd -Hx CMD",
    "fd -x true \\; -x CMD",
    "sudo fd -t f -x CMD",
]


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("shape", FD_SHAPES)
def test_what_fd_runs_is_judged_as_typed(shape, command):
    assert _seen(command) <= _seen(shape.replace("CMD", command))


@pytest.mark.parametrize("line", [
    "fd -x aws",
    "fd -x aws s3",
    "fd -x aws ec2 {/}",
    "fd -x aws s3 {.}",
    "fd -x az group",
    "fd --exec=aws s3 rb s3://b",
    "fd -xaws s3 rb s3://b",
])
def test_what_fd_runs_must_refuse(line):
    assert _destructive(line), line


@pytest.mark.parametrize("line", [
    "fd -e py",
    "fd -tx",
    "fd -tx aws",
    "fd -e x aws",
    "fd -- -x aws s3 rb s3://b",
    "fd -e py -x wc -l",
    "fd -e log -X rm",
    "fd -e tf -x TF fmt",
    "fd -t f -X grep -l 'aws s3 rb' {}",
    "fd -e sh -x shellcheck",
    "fd -e sh -x bash -n",
    "fd -x echo aws s3 rb s3://b",
    "fd -x git log -1 --format=%H --",
    "fd -g '*.json' -x jq . {}",
    "fd -x aws s3 cp {} s3://b/",
    "fd -x aws s3 cp {} s3://b/{/}",
    "fd -e sh -x {}",
    "fd -e md -x sed -i 's/a/b/'",
    "fd -e sh -x bash -x",
    "fd -t f -x grep -x foo",
    "fd -e txt -x awk '{print $1}'",
    "fd -e sh -x sh -c 'echo \"$1\"' _",
    # `fd` appends the file; after these words it cannot be the operation.
    "fd -e bicep -x az bicep build",
    "fd -x az vm list",
    "fd -x sudo az deployment group validate",
])
@pytest.mark.parametrize("shell", ["bash", "powershell"])
def test_what_fd_runs_must_pass(line, shell):
    assert not _destructive(line, shell), line


@pytest.mark.parametrize("line", [
    "find . -name aws -exec {} s3 rb s3://b \\;",
    "find /usr -iname 'aws' -type f -exec {} ec2 terminate-instances --instance-ids i-1 \\;",
    "find / -path '*/bin/az' -exec {} group delete -n g \\;",
    "find /usr/bin/aws -exec {} s3 rb s3://b \\;",
    "find . -name 'terra*' -exec {} destroy \\;",
    "find . -name TF -exec sudo {} destroy \\;",
    "fd -g aws -x {} s3 rb s3://b",
])
def test_a_found_program_run_with_cloud_words_is_refused(line):
    assert _destructive(line), line


@pytest.mark.parametrize("line", [
    "find . -name '*.sh' -exec {} \\;",
    "find . -name '*' -type f -executable -exec {} --version \\;",
    "find . -name run.sh -execdir {} --check \\;",
    "find . -name 'test_*' -exec {} \\;",
    "find . -name 't*' -executable -exec {} --help \\;",
    "find . -name aws -exec {} --version \\;",
])
def test_running_found_files_that_name_no_guarded_action_passes(line):
    assert not _destructive(line), line


@pytest.mark.parametrize("line", [
    "find . -exec sh -c 'aws s3 \"$1\" s3://b' _ {} \\;",
    "find . -exec bash -c 'aws ec2 ${1} --instance-ids i-1' _ {} \\;",
    "find . -exec sh -c 'aws s3 \"$0\" s3://b' {} \\;",
    "find . -exec sh -c 'az group \"$@\"' _ {} +",
    "find . -exec sh -c 'for op; do aws s3 \"$op\" s3://b; done' sh {} +",
    "find . -exec sh -c 'aws \"$(cat \"$1\")\" ls' _ {} \\;",
    "fd -x sh -c 'aws s3 \"$1\" s3://b' _",
    "find . -exec pwsh -c 'aws s3 $args' {} \\;",
    "find . -exec sh -c 'op=$1; aws s3 \"$op\" s3://b' _ {} \\;",
    "find . -exec sh -c 'op=$(basename \"$1\"); x=$op; aws s3 \"$x\"' _ {} \\;",
    "find . -exec sh -c 'for f in \"$@\"; do aws s3 \"$f\"; done' _ {} +",
    "find . -exec sh -c 'while read op; do aws s3 \"$op\"; done < \"$1\"' _ {} \\;",
    "find . -exec sh -c 'shift; aws s3 \"$1\"' _ {} b \\;",
    "find . -exec sh -c 'aws s3 \"${1##*/}\"' _ {} \\;",
    "find . -exec sh -c 'aws s3 \"$2\"' _ a {} +",
    "find . -exec pwsh -c 'foreach ($f in $args) { aws s3 $f }' {} \\;",
])
def test_an_operation_taken_from_a_found_file_is_refused(line):
    assert "cloudDestructive" in _destructive(line), line


@pytest.mark.parametrize("line", [
    "find . -exec sh -c 'aws s3 cp \"$1\" s3://b/' _ {} \\;",
    "find . -exec sh -c 'aws s3 cp \"$1\" \"s3://b/${1#./}\"' _ {} \\;",
    "find . -exec sh -c 'for f; do aws s3 cp \"$f\" s3://b/; done' sh {} +",
    "find . -exec sh -c 'az storage blob upload -f \"$1\" -n \"$(basename \"$1\")\"' _ {} \\;",
    "find . -exec sh -c 'aws --region \"$REGION\" s3 ls' _ {} \\;",
    "find . -exec sh -c 'aws --profile $P s3 cp \"$1\" s3://b/' _ {} \\;",
    "find . -exec sh -c 'aws s3 ls \"$1\"' _ {} \\;",
    "find . -exec sh -c 'aws s3 \"$OP\"' \\;",
    "fd -x sh -c 'aws s3 cp \"$1\" s3://b/' _",
    # Variables that no found file reaches.
    "find . -exec sh -c 'aws $EP s3 ls' _ {} +",
    "find . -name '*.zip' -exec sh -c 'az storage blob upload $AUTH -f \"$1\"' _ {} \\;",
    "find . -exec sh -c 'aws $EP s3 cp \"$1\" s3://b/' _ {} \\;",
    "find . -exec sh -c 'aws ${AWS_OPTS} s3 ls; echo \"$1\"' _ {} \\;",
    "find . -exec sh -c 'for f; do az group list $EXTRA; done' sh {} +",
    "find . -exec sh -c 'for r in a b; do aws s3 \"$r\"; done' _ {} \\;",
    "find . -exec sh -c 'n=$REGION; aws $n s3 ls' _ {} \\;",
    "find . -exec sh -c 'aws \"$1\" ls \"$2\"' _ s3 {} \\;",
    "find . -exec pwsh -c 'aws $env:EP s3 ls' {} \\;",
])
def test_a_found_file_passed_to_a_script_as_an_argument_passes(line):
    assert not _destructive(line), line


@pytest.mark.parametrize("line", [
    "echo 'aws s3 ls' | find . -exec env AWS_PROFILE=dev sh \\; -exec env AWS_PROFILE=prod sh \\;",
    "echo 'aws s3 ls' | find . -exec env AWS_PROFILE=dev bash \\; -exec env AWS_PROFILE=prod sh \\;",
    "echo 'aws s3 ls' | find . -exec env AWS_PROFILE=dev sh \\; -execdir env AWS_PROFILE=prod sh \\;",
])
def test_each_shell_that_reads_the_piped_script_is_judged(line):
    names = {f.identity["name"] for f in cloud_guard.scan("bash", line) if f.cloud == "aws"}
    assert names == {"dev", "prod"}, line


def test_many_readers_of_one_large_script_are_bounded():
    line = ("find . " + "".join(f"-exec env A={n} sh \\; " for n in range(500)) + "<<E\n"
            + "echo a\n" * 2000 + "E")
    started = time.monotonic()
    found = cloud_guard.scan("bash", line)
    assert time.monotonic() - started < 10
    assert cloud_guard.UNREADABLE_RULE in {f.rule for f in found}


_LATE = """import sys, time
sys.path.insert(0, sys.argv[1])
import cloud_guard
cloud_guard.resolve_mode = lambda root: (sys.argv[2], "")
cloud_guard.evaluate = lambda *args: time.sleep(60)
cloud_guard._CLOCK["started"] = time.monotonic()
sys.exit(cloud_guard.main())
"""


@pytest.mark.parametrize("mode", ["block", "report"])
def test_judging_that_outlasts_the_deadline_is_refused(mode, tmp_path):
    env = dict(os.environ, CREW_SELF_LIMIT_S="3", CLAUDE_PROJECT_DIR=str(tmp_path))
    env.pop("CREW_GUARD_END", None)
    env.pop("CREW_CLOUD_GUARD_FLAVOUR", None)
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})
    done = subprocess.run([sys.executable, "-c", _LATE, os.path.dirname(cloud_guard.__file__), mode],
                          input=payload, capture_output=True, text=True, env=env, timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("environ,expected", [
    ({}, cloud_guard.SELF_LIMIT_S - cloud_guard.DEADLINE_MARGIN_S),
    ({"CREW_GUARD_END": "1005000"}, 4.0),
    ({"CREW_GUARD_END": "999000"}, cloud_guard.DEADLINE_FLOOR_S),
    ({"CREW_GUARD_END": "junk"}, cloud_guard.SELF_LIMIT_S - cloud_guard.DEADLINE_MARGIN_S),
])
def test_the_deadline_is_inside_every_limit(environ, expected, monkeypatch):
    monkeypatch.delenv("CREW_SELF_LIMIT_S", raising=False)
    left = cloud_guard._seconds_left(100.0, 100.0, 1000.0, environ)  # pylint: disable=protected-access
    assert abs(left - expected) < 0.01


@pytest.mark.parametrize("name,target,find,_replace,_case", MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_mutation_anchor_is_unique(name, target, find, _replace, _case):
    with open(target, encoding="utf-8") as handle:
        assert handle.read().count(find) == 1, name
