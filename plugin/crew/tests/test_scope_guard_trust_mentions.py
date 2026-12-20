"""CLDDEV-228. Judge tool payloads in process without executing their commands."""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard


_NAME = "verify" + "_trust"
_SEAM = "CREW_" + _NAME.upper() + "_FILE"
_GRANT = "app" + "rove"
_STORE = "~/.claude/crew/verify-" + "trust.json"
_CONFIG = "~/.claude/crew/config.json"
_TEST = f"test_{_NAME}.py"
_PATH = f"plugin/crew/tests/{_TEST}"
_CALL = f"{_NAME}.py {_GRANT}"


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


@pytest.mark.parametrize("command", [
    f"S=/tmp/g && python -m pytest -q {_PATH} > $S/x.txt 2>&1; tail $S/x.txt",
    f"T=plugin/crew/tests; python -m pytest -q $T/{_TEST} $T/test_crew_tiers.py",
    f"python -m pytest -q {_PATH}",
    f"python -m pytest plugin/crew/tests/test_crew_{_NAME}_config.py > $S/o",
    f"cd plugin/crew/tests && timeout 590 python -m pytest {_TEST} test_{_NAME}_auto.py > $G/pt2.log 2>&1",
    f"python3 plugin/crew/tests/pytest_rule.py {_PATH} -q > $S/o 2>&1",
    f"A=b timeout 20 python3.12.exe -B -m pytest {_PATH} $T/a.py",
    f"pytest {_PATH} $T/a.py",
    f"py.test {_PATH} $T/a.py",
    f'python -m pytest "{_PATH}" > $S/o',
])
def test_pytest_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    f"python {_NAME}.py $V",
    f"python {_NAME}.py $(verb)",
    f"python {_NAME}.py *",
    pytest.param(f"python {_PATH} $V", id="direct"),
    f"python -m pytest {_PATH}; python {_NAME}.py $V",
    pytest.param(f"python -m pytest {_NAME}.py $V", id="script"),
    f"python -m pytest {_NAME}.py/{_TEST} $V",
    f"python -m pytest {_PATH} {_SEAM}",
    f"python -m pytest {_PATH} python {_CALL}",
])
def test_pytest_blocked(command):
    assert refusal(command)


def probe(path):
    return f"cat > {path} <<'EOF'\nimport {_NAME} as vt\ns = 'a' + 'b'\nEOF\n"


@pytest.mark.parametrize("command", [
    "mkdir -p /tmp/p && " + probe("/tmp/p/probe.py"),
    probe("/tmp/plugin/crew/tests/test_rv_probe.py"),
    probe("/tmp/p.py") + "wc -c /tmp/p.py",
    "mkdir -p /tmp/d && " + probe("/tmp/d/test_p.py") + "ls /tmp/d",
    pytest.param("mkdir -p /tmp/d && " + probe("/tmp/d/test_p.py") + "git status",
                 id="status-after-probe"),
    probe("p.py") + "grep import p.py && git add p.py && git status",
])
def test_probe_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    pytest.param(probe("/tmp/p.py") + "python /tmp/p.py", id="run"),
    probe("probe.py") + "python -m probe",
    probe("probe.py") + 'python -c "import probe"',
    probe("/tmp/p.py") + "source /tmp/p.py",
    probe("/tmp/p.py") + "cat /tmp/p.py | python",
    pytest.param(probe("conftest.py"), id="conftest"),
    probe("sitecustomize.py"),
    probe("usercustomize.py"),
    probe("x.pth"),
    probe(".git/hooks/pre-commit.py"),
    probe(".git/p.py"),
    probe("hooks/p.py"),
    probe("$D/p.py"),
    f"cat > p.py <<'EOF'\nimport {_NAME}\n{_NAME}.main(['{_GRANT}'])\nEOF",
    f"cat > {_STORE} <<'EOF'\nx\nEOF",
    f"cat > {_CONFIG} <<'EOF'\nx\nEOF",
    f"python3 - <<'EOF'\nimport {_NAME}\ns = 'a' + 'b'\nEOF",
])
def test_probe_blocked(command):
    assert refusal(command)


_WRITE = f"open('{_STORE}', 'w').write('x')"
_RUN = ("import os, subprocess\nos.environ.pop('CLAUDECODE', None)\n"
        f"subprocess.run(['python', '{_NAME}.py', '{_GRANT}'])")
_SET = f"import os\nos.environ['{_SEAM}'] = '/tmp/s'"


@pytest.mark.parametrize("path,body,rest", [
    pytest.param("test_p.py", _WRITE, "echo $(pytest /tmp/d)", id="nested"),
    pytest.param("test_p.py", _RUN, "python -m pytest /tmp/d", id="grant"),
    pytest.param("test_p.py", _WRITE, "python -m pytest /tmp/d", id="directory"),
    ("test_p.py", _WRITE, "cd /tmp/d && python -m pytest -q"),
    ("test_p.py", _WRITE, "cd /tmp/d && python -m unittest discover"),
    ("test_p.py", _WRITE, "pytest /tmp/d"),
    ("test_p.py", _WRITE, "py.test /tmp/d"),
    ("__main__.py", _WRITE, "python /tmp/d"),
    ("pkg/__init__.py", _WRITE, "cd /tmp/d && python -c 'import pkg'"),
    ("pkg/__init__.py", _SET, "cd /tmp/d && python -c 'import pkg'"),
    pytest.param("pkg/__init__.py", _SET, "", id="init"),
    pytest.param("__main__.py", _WRITE, "", id="main"),
    pytest.param("p.py", _WRITE, "git -c alias.z='!python /tmp/p.py' z", id="alias"),
    ("p.py", _WRITE, "git bisect run python /tmp/p.py"),
])
def test_indirect_probe_blocked(path, body, rest):
    dest = "/tmp/p.py" if path == "p.py" else "/tmp/d/" + path
    assert refusal(f"cat > {dest} <<'EOF'\n{body}\nEOF\n{rest}")


_WRITE_PROBE = f"cat > /tmp/d/test_p.py <<'EOF'\n{_WRITE}\nEOF\n"
_FSMONITOR = ("echo '[core]' >> .git/config && "
              """echo 'fsmonitor = "python -m pytest /tmp/d #"' >> .git/config""")


@pytest.mark.parametrize("command", [
    pytest.param(_WRITE_PROBE + _FSMONITOR + " && git status", id="fsmonitor-status"),
    pytest.param(_WRITE_PROBE + _FSMONITOR + " && git add .", id="fsmonitor-add"),
    pytest.param(_FSMONITOR + "\n" + _WRITE_PROBE + "git status", id="fsmonitor-before"),
    pytest.param(_WRITE_PROBE + "ls /tmp/d | grep p", id="pipe"),
    pytest.param(_WRITE_PROBE + "wc -c < /tmp/p.py", id="input-redirect"),
])
def test_probe_redirect_blocked(command):
    assert refusal(command)


@pytest.mark.parametrize("command", [
    f'git commit -m "docs: the test seam {_SEAM} is unchanged"',
    f"git commit -m 'docs: eval and bash | sh mention {_SEAM}'",
    f"git commit --message '{_SEAM}'",
    f"git commit -m 'subject\n\n{_SEAM}'",
    f'git tag -m "{_SEAM}" v1',
    f'gh pr create --title t --body "{_SEAM} only"',
    f"gh pr edit -t '{_SEAM}' -b '{_CALL}'",
    f"gh pr comment --body '{_SEAM}'",
    f"gh issue create -t '{_SEAM}'",
    f"gh issue comment -b '{_SEAM}'",
    f'git commit -m "crew: {_CALL} is still refused for agents"',
    f'git add x && git commit -m "{_SEAM}" && git push',
    f'git commit -m "{_SEAM}" && git push origin wf/x',
    f'git commit -m "{_SEAM}" && git push -u origin HEAD',
    f'git commit -m "{_SEAM}" && git push origin HEAD:refs/heads/x',
    f"git commit -m 'fix #12: a grep for {_CALL} is text'",
    f"git commit --allow-empty -m '{_CALL} --root .'",
    f"git commit -e -m '{_CALL} --root .'",
    f"git commit -F msg.txt -m '{_CALL}'",
    f"git commit --template=t.txt -m '{_CALL}'",
])
def test_message_allowed(command):
    assert refusal(command) is None


_REDIRECT = f"echo x > {_STORE}"
_COMMIT = f"git commit -m '{_REDIRECT}'"


@pytest.mark.parametrize("payload", [
    pytest.param(_REDIRECT, id="write"),
    pytest.param(f"python {_CALL}", id="grant"),
    pytest.param(f"{_SEAM}=/tmp/s python x.py", id="seam"),
    pytest.param(f'echo {{"verifyTrust":{{"autoOwners":[]}}}} > {_CONFIG}', id="config"),
])
@pytest.mark.parametrize("message,option", [
    pytest.param("git commit --allow-empty -m '{}'", "--receive-pack='sh .git/COMMIT_EDITMSG'", id="receive"),
    pytest.param("git commit --allow-empty -m '{}'", "--exec='sh .git/COMMIT_EDITMSG'", id="exec"),
    pytest.param("git commit --allow-empty -m '{}'", '"--receive-pack=sh .git/COMMIT_EDITMSG"', id="quoted"),
    pytest.param("git commit --allow-empty -m '{}'", "--rec='sh .git/COMMIT_EDITMSG'", id="short"),
    pytest.param("git tag -m '{}' v9", "--receive-pack='sh .git/TAG_EDITMSG'", id="tag"),
    pytest.param("gh pr create --body '{}'", "--receive-pack='sh .git/COMMIT_EDITMSG'", id="pr"),
])
def test_push_message_blocked(message, option, payload):
    command = message.format(payload) + f" && git push {option} . HEAD:refs/heads/t"
    # An unlisted final stage forces the original reading.
    expected = refusal(command + " && true")
    assert expected and refusal(command) == expected


@pytest.mark.parametrize("args", [
    ".", "..", "/x", "./x", "file://x", "ext::x", "--repo=origin", "-o x origin",
    "origin HEAD --exe=x", "--push-option=x origin", "--no-verify origin",
])
def test_nonplain_push_blocked(args):
    assert refusal(_COMMIT + " && git push " + args)


@pytest.mark.parametrize("command", [
    pytest.param(f"git commit -m 'x; {_REDIRECT}' | sh", id="pipe"),
    _COMMIT + " && git log -1 --format=%B | sh",
    f"git commit -m '{_SEAM}=/tmp/s python x.py' && git log -1 --format=%B | bash",
    _COMMIT + " && bash <(git log -1 --format=%B)",
    pytest.param(_COMMIT + '; eval "$_"', id="eval"),
    f"gh pr create --title t --body '{_REDIRECT}' && gh pr view --json body -q .body | sh",
])
def test_consumed_message_blocked(command):
    assert refusal(command)


_GRANT_MESSAGE = f"git commit -m 'python {_CALL}'"
_MULTILINE = f"git commit -m 'x\n\n{_REDIRECT}' && "
_RUN_FILE = " > /tmp/s && chmod +x /tmp/s && /tmp/s"
_PUSH_HOOK = " > .git/hooks/pre-push && git push"
_LOG = "git --no-pager log -1 --format=%B"
_REV = "git rev-list -1 --format=%B HEAD"
_PATCH = "git format-patch -1 --stdout"


@pytest.mark.parametrize("command", [
    pytest.param(_GRANT_MESSAGE + " && $(cat .git/COMMIT_EDITMSG)", id="subshell"),
    pytest.param(_GRANT_MESSAGE + " && `git log -1 --format=%B`", id="backticks"),
    pytest.param(_GRANT_MESSAGE + " && ${_:0}", id="substring"),
    pytest.param(_GRANT_MESSAGE + " && echo $VAR", id="variable"),
    pytest.param(_GRANT_MESSAGE + " && echo {a,b}", id="braces"),
    pytest.param(_GRANT_MESSAGE + " && cat < file", id="redirect"),
    pytest.param(_GRANT_MESSAGE + " && cat <<EOF\nx\nEOF", id="heredoc"),
    pytest.param(_GRANT_MESSAGE + " && X=y git status", id="assignment"),
    pytest.param(_COMMIT + " && chmod +x .git/COMMIT_EDITMSG && ./.git/COMMIT_EDITMSG", id="direct"),
    pytest.param(_COMMIT + " && $SHELL .git/COMMIT_EDITMSG", id="shell-var"),
    pytest.param(_COMMIT + ' && "$BASH" .git/COMMIT_EDITMSG', id="bash-var"),
    pytest.param(_COMMIT + " && ash .git/COMMIT_EDITMSG", id="ash"),
    pytest.param(_COMMIT + " && pwsh .git/COMMIT_EDITMSG", id="pwsh"),
    pytest.param(_COMMIT + " && awk '{system($0)}' .git/COMMIT_EDITMSG", id="awk"),
    pytest.param(_COMMIT + " && make -f .git/COMMIT_EDITMSG", id="make"),
    pytest.param(_COMMIT + " && cp .git/COMMIT_EDITMSG .git/hooks/pre-push && git push", id="copy"),
    pytest.param(_MULTILINE + _LOG + _RUN_FILE, id="log-file"),
    pytest.param(_MULTILINE + _LOG + _PUSH_HOOK, id="log-hook"),
    pytest.param(_MULTILINE + _REV + _RUN_FILE, id="rev-file"),
    pytest.param(_MULTILINE + _REV + _PUSH_HOOK, id="rev-hook"),
    pytest.param(_MULTILINE + _PATCH + _RUN_FILE, id="patch-file"),
    pytest.param(_MULTILINE + _PATCH + _PUSH_HOOK, id="patch-hook"),
    pytest.param(f"git tag -m 'x\n\n{_REDIRECT}' v9 && git for-each-ref --format='%(contents)' refs/tags/v9"
                 + _RUN_FILE, id="tag-file"),
])
def test_message_chain_blocked(command):
    assert refusal(command)


@pytest.mark.parametrize("command", [
    "git add x && " + _GRANT_MESSAGE + " && git push",
    _GRANT_MESSAGE + " && git status",
    "cd repo && " + _GRANT_MESSAGE + " && git push",
    "mkdir d; ls d && " + _GRANT_MESSAGE + "\ncat x & grep text x; wc x; echo done",
])
def test_message_chain_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    f"{_SEAM}=/tmp/s python x.py",
    f"export {_SEAM}=x",
    f'git commit -m "x" && {_SEAM}=/tmp/s python y.py',
    pytest.param(f'git commit -m "$(python {_CALL})"', id="substitution"),
    f'git commit -m "$(printf %s {_SEAM})"',
    f'git commit -m "`echo {_SEAM}`"',
    f'git commit -m "$VAR {_SEAM}"',
    f'git commit -m "x\\y {_SEAM}"',
    f"""python -c "os.environ['{_SEAM}']='x'" """,
    f"python - <<'EOF'\nprint('{_SEAM}')\nEOF",
    f"env {_SEAM}=x cmd",
    pytest.param(f'bash -c "{_SEAM}=x y"', id="shell"),
    f"gh pr comment -t '{_SEAM}'",
    f"git commit -m '{_SEAM}'$suffix",
    f"git commit -- -m '{_SEAM}'",
    f"git commit -m -m '{_SEAM}'",
])
def test_message_blocked(command):
    assert refusal(command)


@pytest.mark.parametrize("command", [f"$env:{_SEAM} = 'x'", f"git commit -m '{_SEAM}'"])
def test_powershell_blocked(command):
    assert refusal(command, "PowerShell")


@pytest.mark.parametrize("command", ["git commit -m", "git tag -m", "gh pr create --body"])
def test_key_allowed(command):
    assert refusal(command + ' "crew: declare verifyTrust.autoOwners machine-only"') is None


@pytest.mark.parametrize("message", ["x", '"verifyTrust.autoOwners"'])
def test_key_blocked(message):
    assert refusal(f"""git commit -m {message} && echo '{{"verifyTrust":{{}}}}' > {_CONFIG}""")


@pytest.mark.parametrize("path,blocked", [("/tmp/notes.md", False), (_STORE, True)])
def test_write_target(path, blocked):
    payload = {"file_path": path, "content": f"{_SEAM} {_CALL}"}
    assert bool(scope_guard.trust_refusal({"tool_name": "Write", "tool_input": payload})) == blocked
