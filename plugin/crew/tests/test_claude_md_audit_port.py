"""Compare the audit with tests/data/claude_md_audit_frozen.sh, byte for byte.

The frozen script is the original entry point. Never update it to make a
comparison pass. Install both entries in the SAME directory so even pwd's
spelling of the template path must match. The "awk is not on PATH" reason
cannot occur any more because Python reads both files itself.
"""
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time

import pytest

import context
import crew_fixtures

_ROOT = Path(context._ROOT)  # pylint: disable=protected-access
_SCRIPTS = _ROOT / "skills" / "crew-setup" / "scripts"
_TEMPLATE = (_SCRIPTS.parent / "repo-claude-template.md").read_bytes()
_OLD = _ROOT / "tests" / "data" / "claude_md_audit_frozen.sh"
_NEW = _SCRIPTS / "claude-md-audit.sh"
_PORT = _SCRIPTS / "claude_md_audit.py"
_BASH = crew_fixtures.resolve_bash()
_TIMEOUT = crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S


def _install(root, template=_TEMPLATE):
    scripts = root / "crew setup" / "scripts"
    scripts.mkdir(parents=True)
    for source in (_OLD, _NEW, _PORT):
        (scripts / source.name).write_bytes(source.read_bytes())
    if template is not None:
        (scripts.parent / "repo-claude-template.md").write_bytes(template)
    return scripts


def _env(root, **extra):
    keep = ("PATH", "SYSTEMROOT", "WINDIR", "PATHEXT", "TEMP", "TMP", "TMPDIR")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env.update(LC_ALL="C.UTF-8", PYTHONDONTWRITEBYTECODE="1")
    env.update(extra)
    if env["LC_ALL"] is None:
        del env["LC_ALL"]
    return crew_fixtures.isolated_home_env(root / "home", env)


def _run(root, argv, *, stdout=subprocess.PIPE, **env):
    assert argv[0], "the frozen audit requires a working bash"
    result = subprocess.run(argv, cwd=root, env=_env(root, **env),
                            stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.PIPE,
                            timeout=_TIMEOUT, check=False)
    return result.returncode, result.stdout, result.stderr


def _compare(root, data, *args, template=_TEMPLATE, **env):
    scripts = _install(root, template)
    if data is not None:
        path = root / (args[0] if args and args[0] else "CLAUDE.md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    old = _run(root, [_BASH, (scripts / _OLD.name).as_posix(), *args], **env)
    assert old[0] == (1 if data is None else 0) and old[1], old
    new = _run(root, [_BASH, (scripts / _NEW.name).as_posix(), *args], **env)
    assert new == old


def test_exact_concerns_and_labels():
    """Report parity alone cannot detect two aliases swapped in the same report."""
    audit = runpy.run_path(str(_PORT))
    source = _OLD.read_bytes()
    labels = dict(re.findall(rb'^    ([a-z-]+)\) +echo "(## [^"]+)"', source, re.M))
    arms = re.findall(rb'^    (.+?\*)\) +echo "([a-z-]+)"', source, re.M)
    assert labels and {key for _, key in arms} == set(labels)
    for patterns, key in arms:
        assert audit["label"](key) == labels[key]
        assert audit["canon"](labels[key][3:].lower()) == key
        for pattern in patterns.split(b"|"):
            prefix = pattern.removesuffix(b"*").replace(b"\\ ", b" ")
            assert audit["canon"](prefix) == key
            assert audit["canon"](prefix + b"suffix") == key


# One prefix per concern per run, so one accepted alias cannot mask another.
_CASES = {
    "missing": None,
    "empty": b"",
    "fresh": _TEMPLATE,
    "walkthrough": b"# legacy\n\n## Commands\nmake\n\n## Gotchas\ncron\n",
    "first": (b"## Commands: run\n## Where?\n## Scope!\n## Stop here\n## Promotion\n"
              b"## Documentation\n## Reporting\n## Memory\n"),
    "second": (b"## BUILDING\n## Layouts\n## Discipline\n## Ask!\n## Production\n"
               b"## Docs\n## Output\n## Context\n"),
    "third": (b"## Running!\n## Structure\n## Escalation\n## Deploying\n"
              b"## Doc formats\n## Communication\n## Notes\n"),
    "fourth": b"## How to run this\n## Code mapping\n## Releases\n",
    "fifth": b"## Environments\n",
    "near-misses": (b"# Commands\n### Where\n ## Docs\n##\tLayout\n##  Memory\n"
                    b"## Command\n## How  to run\n## Code-map\n## Environment\n## Doc\n"),
    "extras": (b"## \n##  \r\n## A\\B %s %02d\\n\\\n## OTHER:Thing\n## OTHER:Thing\n"
               b"## one\rtwo\r \t\n## \xc3\x89COLE \xce\x94\t\r\n## End"),
    "crlf": b"## Commands\r\n\r\n## Strange\r\n# <repo-name>\r\n",
    "no-final-lf": b"## Commands\n## Memory <path>",
    "non-utf8": b"\xff <path>\n## Docs\n## bad-\x80\n## Memory\n",
    "nul": b"## Docs\n## x\0y\n## Memory\n<path>\n",
    "nul-no-heading": b"\0abc\0def\n<path>\n\0",
    "ceiling": b" \r\t\f\v\n" + b"x\n" * 60,
    "over": b"x\n" * 60 + b"x",
    "spans": (b"`<path>`\n``  <path> \t``\n`cmd <path>`\n``cmd <path>``\n"
              b"`stray <path>\n`cmd` <path> <repo-name>\n<unknown>\n"),
    "fences": (b"  ```bash\r\n\t<path> \r\ncmd <path>\n```\n~~~\ncmd <path>\n~~~\n"
               b"```cmd <path>```\n# <repo-name>\n"),
    "unclosed": b"~~~\n<path>\n# <repo-name>\n`cmd <path>`\n`<path>`",
}


@pytest.mark.parametrize("case", _CASES)
def test_report(tmp_path, case):
    _compare(tmp_path, _CASES[case])


def test_single_byte_locale(tmp_path):
    _compare(tmp_path, _CASES["non-utf8"], LC_ALL="C")


@pytest.mark.parametrize("locale", [
    pytest.param({}, id="unset"),
    *(pytest.param({name: value}, id=f"{name}={value}")
      for name in ("LANG", "LC_CTYPE", "LC_ALL")
      for value in ("C", "POSIX", "C.UTF-8")),
    pytest.param({"LANG": "xx_XX.UTF-8"}, id="unknown-lang"),
    pytest.param({"LANG": "C.UTF-8", "LC_CTYPE": "C"}, id="ctype-c"),
    pytest.param({"LANG": "POSIX", "LC_CTYPE": "C.UTF-8"}, id="ctype-utf8"),
    pytest.param({"LANG": "C.UTF-8", "LC_CTYPE": "C.UTF-8", "LC_ALL": "POSIX"}, id="all-posix"),
    pytest.param({"LANG": "C", "LC_CTYPE": "POSIX", "LC_ALL": "C.UTF-8"}, id="all-utf8"),
])
def test_effective_locale(tmp_path, locale):
    # Drop _env's default so Bash and grep see exactly the requested variables.
    _compare(tmp_path, b"## Docs\n## bad-\x80\n", **{"LC_ALL": None, **locale})


# Send the real grep's binary-file notice to stdout (before 3.5) or stderr
# (3.5 and later), whichever form the installed grep has.
_ROUTED_GREP = r"""
grep() {
  local out rc line name=
  out=$(command grep "$@" 2>&1); rc=$?
  while IFS= read -r line; do
    case "$line" in
      "Binary file "*" matches") name=${line#Binary file }; name=${name% matches} ;;
      "grep: "*": binary file matches") name=${line#grep: }; name=${name%: binary file matches} ;;
      ?*) printf '%s\n' "$line" ;;
    esac
  done <<< "$out"
  if [ -n "$name" ]; then
    if [ "$NOTICE_TO" = stdout ]; then echo "Binary file $name matches"
    else echo "grep: $name: binary file matches" >&2; fi
  fi
  return "$rc"
}
source "$0"
"""


@pytest.mark.parametrize("notice", ["stdout", "stderr"])
@pytest.mark.parametrize("data", [b"## Docs\n## bad-\x80\n", b"## Docs\n## x\0y\n"],
                         ids=["bad-byte", "nul"])
def test_binary_notice_follows_grep(tmp_path, data, notice):
    """A plain parity run covers only the notice form of the host's own grep."""
    scripts = _install(tmp_path)
    (tmp_path / "CLAUDE.md").write_bytes(data)
    old, new = (_run(tmp_path, [_BASH, "-c", _ROUTED_GREP, (scripts / script.name).as_posix()],
                     NOTICE_TO=notice) for script in (_OLD, _NEW))
    heading = b"  extra    ## binary file claude.md matches\n"
    assert (heading in old[1]) == (notice == "stdout"), old
    assert old[2] == (b"" if notice == "stdout" else b"grep: CLAUDE.md: binary file matches\n")
    assert new == old


@pytest.mark.parametrize("name", [
    "", "env=prod/CLAUDE.md", "a=b", "space here/caf\u00e9.md", r"dir\notes.md",
])
def test_first_argument_only(tmp_path, name):
    _compare(tmp_path, b"## Commands\n<path>", name, "ignored.md")


@pytest.mark.parametrize("present", [True, False])
def test_shell_absolute_path_without_msys_conversion(tmp_path, present):
    scripts = _install(tmp_path)
    if present:
        (tmp_path / "notes here").write_bytes(b"# <repo-name>\n")
    # Expand PWD inside Bash, giving /c/... on Git Bash.
    def run(script):
        return _run(tmp_path, [_BASH, "-c", 'exec bash "$1" "$PWD/notes here"',
                              "test", (scripts / script.name).as_posix()],
                    MSYS_NO_PATHCONV="1", MSYS2_ARG_CONV_EXCL="*")

    old = run(_OLD)
    assert old[0] == (0 if present else 1) and old[1], old
    assert run(_NEW) == old


@pytest.mark.parametrize("suffix", [".", " ", "\\", "/", "/."])
@pytest.mark.parametrize("absolute", [False, True])
def test_file_as_directory(tmp_path, suffix, absolute):
    scripts = _install(tmp_path)
    (tmp_path / "CLAUDE.md").write_bytes(b"## Commands\n")
    command = 'exec bash "$0" "$PWD/$1"' if absolute else 'exec bash "$0" "$1"'

    def run(script):
        return _run(tmp_path, [_BASH, "-c", command, (scripts / script.name).as_posix(),
                               "CLAUDE.md" + suffix])

    old = run(_OLD)
    assert old[0] == 1 and old[1].startswith(b"MISSING "), old
    assert run(_NEW) == old


@pytest.mark.parametrize("present", [True, False])
@pytest.mark.parametrize("mode", ["closed", "broken", "ignored"])
def test_stdout_failure(tmp_path, present, mode):
    scripts = _install(tmp_path)
    if present:
        (tmp_path / "CLAUDE.md").write_bytes(b"## Docs\n")
    # Let Bash report the shell status even if SIGPIPE killed the entry.
    command = {
        "closed": 'bash "$0" >&-; echo "rc=$?" >&2',
        "broken": 'bash "$0"; echo "rc=$?" >&2',
        "ignored": 'trap "" PIPE; bash "$0"; echo "rc=$?" >&2',
    }[mode]

    def run(script):
        argv = [_BASH, "-c", command, (scripts / script.name).as_posix()]
        if mode == "closed":
            code, _, err = _run(tmp_path, argv)
        else:
            read_fd, write_fd = os.pipe()
            with os.fdopen(write_fd, "wb") as writer:
                os.close(read_fd)
                code, _, err = _run(tmp_path, argv, stdout=writer)
        match = re.search(rb"^rc=([0-9]+)\r?\n\Z", err, re.M)
        assert code == 0 and match, err
        return int(match[1]), err

    old_status, old_err = run(_OLD)
    assert old_status == (141 if mode == "broken" else int(not present)), old_err
    new_status, err = run(_NEW)
    assert new_status == old_status, err
    assert b"Traceback" not in err and b"Exception ignored" not in err
    if mode != "broken":
        assert err.count(b"claude-md-audit: cannot write the report: ") == 1, err


@pytest.mark.parametrize("template", [None, b"", b"<!-- note -->\n`deploy <env>`\n"])
def test_missing_or_blankless_template(tmp_path, template):
    _compare(tmp_path, b"## Commands\n", template=template)


def test_template_discovers_only_standalone_blanks(tmp_path):
    template = (b"<!-- note -->\r\n<!-- <repo> -->\r\n`` <multi word> ``\r\n"
                b"`deploy <env>`\r\n~~~\r\n  <new> \r\nrun <arg>\r\n~~~\r\n<last>")
    _compare(tmp_path, b"<!-- note -->\n<repo>\n<multi word>\n<env>\n<new>\n<arg>\n<last>",
             template=template)


def _fail_read(root, scripts, filename):
    # Insert the fault driver after the entry's -I, which ignores PYTHONPATH.
    driver = (
        b"import os, runpy, sys\n"
        b"from pathlib import Path\n"
        b"read = Path.read_bytes\n"
        b"def fail_read(path):\n"
        b"    if path.name == os.environ['FAIL_READ']:\n"
        b"        raise PermissionError(13, 'Permission denied')\n"
        b"    return read(path)\n"
        b"Path.read_bytes = fail_read\n"
        b"sys.argv.pop(0)\n"
        b"runpy.run_path(sys.argv[0], run_name='__main__')\n")
    (root / "fault.py").write_bytes(driver)
    command = ('exec() { [ "$2" = -I ] || exit 2; '
               'builtin exec "$1" "$2" fault.py "${@:3}"; }; source "$0"')
    return _run(root, [_BASH, "-c", command, (scripts / _NEW.name).as_posix()],
                FAIL_READ=filename)


def test_failed_placeholder_scan(tmp_path):
    # Force the old awk and the new template read to fail with a readable
    # template. chmod cannot simulate this reliably on Windows or as root.
    scripts = _install(tmp_path)
    (tmp_path / "CLAUDE.md").write_bytes(b"<path>\n")
    old = _run(tmp_path, [_BASH, "-c", 'awk() { return 2; }; source "$0"',
                          (scripts / _OLD.name).as_posix()])
    assert old[0] == 0 and b"NOT RUN" in old[1], old
    assert _fail_read(tmp_path, scripts, "repo-claude-template.md") == old


def test_unreadable_file(tmp_path):
    scripts = _install(tmp_path)
    (tmp_path / "CLAUDE.md").write_bytes(b"## Commands\n<path>\n")
    # Only the two file reads fail. The section checks grep stdin as usual.
    command = ('grep() { if [ "${3-}" = CLAUDE.md ]; then '
               'echo "grep: $3: Permission denied" >&2; return 2; fi; '
               'command grep "$@"; }; awk() { return 2; }; source "$0"')
    code, out, err = _run(tmp_path, [_BASH, "-c", command, (scripts / _OLD.name).as_posix()])
    assert code == 0 and b"NOT RUN: awk failed on CLAUDE.md" in out
    assert err.count(b"grep: CLAUDE.md: Permission denied\n") == 2
    assert b"claude_md_audit_frozen.sh: line 93: [: : integer " in err
    err = err.replace(b"claude_md_audit_frozen.sh: line 93:", b"claude-md-audit.sh: line 93:")
    assert _fail_read(tmp_path, scripts, "CLAUDE.md") == (code, out, err)


@pytest.mark.parametrize("name", ["python3", "python", "py"])
def test_one_interpreter_on_path(tmp_path, name):
    scripts = _install(tmp_path)
    (tmp_path / "CLAUDE.md").write_bytes(_TEMPLATE)
    old = _run(tmp_path, [_BASH, (scripts / _OLD.name).as_posix()])
    assert old[0] == 0 and old[1], old
    shim = tmp_path / name
    shim.write_bytes(b'#!/bin/sh\nexec "$INTERPRETER" "$@"\n')
    shim.chmod(0o755)
    new = _run(tmp_path, [_BASH, (scripts / _NEW.name).as_posix()],
               PATH=str(tmp_path), INTERPRETER=Path(sys.executable).as_posix())
    assert new == old


@pytest.mark.parametrize("missing", ["python", "port"])
def test_launcher_errors_are_loud(tmp_path, missing):
    entry = tmp_path / _NEW.name
    entry.write_bytes(_NEW.read_bytes())
    env = {}
    if missing == "python":
        (tmp_path / _PORT.name).write_bytes(_PORT.read_bytes())
        env["PATH"] = str(tmp_path)
    code, out, err = _run(tmp_path, [_BASH, entry.as_posix()], **env)
    assert code != 0 and not out
    assert (b"no python found" if missing == "python" else b"claude_md_audit.py") in err


def test_killing_shell_entry_leaves_no_python(tmp_path):
    """Kill the entry by its shell pid, including under MSYS exec emulation.

    A sleeping Python holds stdout open. If bash forks instead of execing,
    the pipe cannot reach EOF before the timeout. The release file lets a
    surviving interpreter leave even when the test fails.
    """
    assert _BASH, "requires a working bash"
    (tmp_path / _NEW.name).write_bytes(_NEW.read_bytes())
    (tmp_path / _PORT.name).write_bytes(
        b"import time, pathlib\n"
        b"pathlib.Path('ready').touch()\n"
        b"for _ in range(600):\n"
        b"    if pathlib.Path('release').exists(): break\n"
        b"    time.sleep(0.05)\n"
        b"print('survived')\n")
    # CLDDEV-400: a step marker on stderr after each step, so a failure names
    # the last one reached. stderr is only shown, never asserted.
    # On MSYS, Python can write ready before bash finishes exec, and a kill
    # during that handoff can be lost. Wait for exename to change, but still
    # kill after three seconds so a shell that forks will fail the test.
    driver = ('bash ./claude-md-audit.sh & pid=$!; echo "step: started $pid" >&2; '
              'read -r -t 20 || exit 2; echo "step: read" >&2; '
              'if [ -e "/proc/$pid/exename" ]; then '
              '  deadline=$((SECONDS + 3)); '
              '  while :; do '
              '    IFS= read -r name < "/proc/$pid/exename" || :; '
              '    case "$name" in */bash|*/bash.exe) ;; *) break ;; esac; '
              '    (( SECONDS < deadline )) || break; '
              '    sleep 0.05; '
              '  done; '
              '  echo "step: exename ${name:-unknown}" >&2; '
              'fi; '
              'kill -KILL "$pid" || exit 3; echo "step: killed" >&2; '
              'wait "$pid"; status=$?; echo "step: waited, status $status" >&2; '
              'test "$status" -ne 0')
    with subprocess.Popen([_BASH, "-c", driver], cwd=tmp_path, env=_env(tmp_path),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as proc:
        try:
            deadline = time.monotonic() + 15
            while not (tmp_path / "ready").exists():
                assert proc.poll() is None and time.monotonic() < deadline
                time.sleep(0.05)
            out, err = proc.communicate(b"kill\n", timeout=5)
        except BaseException:
            (tmp_path / "release").touch()
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=5)
            raise
        assert proc.returncode == 0 and not out, (out, err)
