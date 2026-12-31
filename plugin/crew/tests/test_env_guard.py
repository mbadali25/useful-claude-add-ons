"""The environment-dump guard (L-0772): must-block, must-allow, could-not-tell.

CLAUDE.md requires a hook that can block to carry a committed regression suite
with must-block and must-allow cases, sabotage-tested. This is that suite for
`hooks/scripts/env_guard.py` and its wrapper.

Three drivers:

    python   `env_guard.main()` in-process for every case (fast), and
             `python3 env_guard.py` as a subprocess for a parity sample
    bash     the module as the dispatcher starts it for a Bash hook, with the
             bash flavour named: a parity sample (CLDDEV-338)
    wrapper  `bash env-guard.sh`, for what only the shell does: no python

SAFETY. Nothing here runs a command the guard judges: every case is a
synthetic hook-input JSON handed to the guard on stdin. Every subprocess gets
a SCRUBBED environment built from an allowlist (`_scrubbed_env`), never a
copy of the real one, plus one fake marker variable (`FAKE_TOKEN`), and
`test_no_value_reaches_output_or_log` asserts the marker's value appears in
no stdout, stderr or `guard.log`. Variable names in the cases are synthetic
or well-known non-secret ones.
"""
import io
import json
import os
import shlex
import subprocess
import sys
import time

import pytest

from complexity import cpu_budget, cpu_growth, wall_seconds
import context  # noqa: F401  pylint: disable=unused-import
import crew_config
import crew_fixtures
import crew_state

import env_guard  # noqa: E402  pylint: disable=wrong-import-position

_ROOT = context._ROOT  # pylint: disable=protected-access
_SCRIPTS = os.path.join(_ROOT, "hooks", "scripts")
_PY = os.path.join(_SCRIPTS, "env_guard.py")

_BASH = crew_fixtures.resolve_bash()
needs_bash = pytest.mark.skipif(_BASH is None, reason="no MSYS/POSIX bash")

MARKER = "xxxx-marker"
ARMED = {"guards": {"envGuard": "block"}}
REPORT = {"guards": {"envGuard": "report"}}


# --- the cases ------------------------------------------------------------------

# Bash forms that print the whole environment, or a credential-named variable.
BLOCK_BASH = [
    # review round 1: attached code flags (`-cCODE`, `-eCODE`, `-neCODE`)
    "python3 -c'print(os.environ)'", "node -e'console.log(process.env)'",
    "perl -ne'print %ENV'", "ruby -e'p ENV'", "bash -c'env'",
    "perl -I/x/e -e 'print %ENV'",
    # review round 2 prep: a run of code letters (`-pe`) read every way
    "node -pe 'process.env'", "node -pe'process.env'", "node -ep 'process.env'",
    # security pass (L-0772-fix): ANSI-C unicode names, options that take an
    # argument before the code, powershell.exe's positional -Command, pwsh
    # -cwa, folded /proc spellings, env -i handed a secret
    "$'\\u0065nv'", "$'\\u0070rintenv'", "$'\\U00000065nv'",
    "node -r dotenv/config -e 'console.log(process.env)'",
    "node --require dotenv/config -p process.env",
    "python3 -W ignore -c 'import os;print(os.environ)'",
    "perl -I lib -e 'print %ENV'", "ruby -I lib -e 'p ENV'",
    "php -d x=1 -r 'print_r($_ENV);'",
    "powershell 'Get-ChildItem env:'", "powershell -NoProfile \"gci env:\"",
    "pwsh -cwa 'gci env:'",
    "cat /proc/self//environ", "cat /proc/./self/environ",
    "cat /proc/1/../self/environ", "env -i T=\"$FAKE_GITHUB_TOKEN\"",
    "bash --rcfile /dev/null -c env", "bash -s -- a <<< env", "bash - <<< env",
    # review round 2: a credential handed on under another name
    "env -i T=\"$FAKE_TOKEN\" printenv T", "env T=\"$FAKE_TOKEN\" printenv T",
    "T=$FAKE_GITHUB_TOKEN; echo $T",
    # pre-round-3 self-review: code that runs later or as another user
    "trap env EXIT", "su -c env", "su - bob -c 'printenv'",
    "bash /dev/stdin <<< env",
    # security pass 2 (owner decision 2026-10-11): -Command after an option
    # that takes a value; a code flag before another code flag; sudo clusters
    # and value options; Git Bash's `cmd //c`
    "powershell -NoProfile -ExecutionPolicy Bypass -Command \"Get-Variable\"",
    "powershell -NoProfile -ExecutionPolicy Bypass -Command '$env:FAKE_TOKEN'",
    "powershell -NoProfile -ExecutionPolicy Bypass -Command 'cmd /c set'",
    "powershell -Version 5.1 -Command 'gci env:'",
    "powershell -Version 2 \"gci env:\"", "pwsh <<< 'gci env:'",
    "node -p -e process.env", "node -p --eval 'console.log(process.env)'",
    "node --print -e process.env", "bun -p -e process.env",
    "node --disable-warning X -p process.env",
    "sudo -iu x env", "sudo -Hu x printenv", "sudo -Eu x env",
    "sudo -T 5 env", "sudo --chdir /tmp env", "ssh -tp 22 h env",
    "cmd //c set", "cmd.exe //c \"set\"",
    "$'\\x{65}nv'", "bash +x -c env", "eval -- env", "su -lc env",
    "T=$FAKE_TOKEN; T+=x; echo $T", "bash /dev/./stdin <<< env",
    "T=\"$FAKE_TOKEN\" python3 -c 'import os; print(os.environ[\"T\"])'",
    "env", "env -0", "env --null", "env -u FAKE_X", "env FAKE_A=1",
    "printenv", "printenv -0", "set", "export", "export -p",
    "declare", "declare -p", "declare -x", "typeset -p", "typeset -x",
    "readonly", "readonly -p",
    "systemctl show-environment", "tmux show-environment", "ps e", "ps eww",
    "ps auxe",
    "cat /proc/1/environ", "cat /proc/self/environ", "xxd /proc/$$/environ",
    "tr '\\0' '\\n' < /proc/self/environ", "cat /proc/*/env*",
    "strings /proc/self/e?viron", "cat /proc/1/task/1/environ",
    "echo $(< /proc/self/environ)",
    "python3 -c 'import os; print(os.environ)'",
    "python -c 'print(dict(os.environ))'",
    "node -e 'console.log(process.env)'",
    "deno eval 'console.log(Deno.env.toObject())'",
    "perl -e 'print %ENV'", "perl -le 'print for keys %ENV'",
    "ruby -e 'p ENV'", "php -r 'print_r(getenv());'", "php -r 'print_r($_ENV);'",
    "awk 'BEGIN{for (k in ENVIRON) print k}'", "jq -n env", "jq -n '$ENV'",
    "\"$PY\" -c 'import os; print(os.environ)'",
    "printenv FAKE_GITHUB_TOKEN", "echo \"$FAKE_SECRET_ACCESS_KEY\"",
    "printf %s \"${FAKE_API_KEY:0:4}\"", "declare -p FAKE_TOKEN",
    "python3 -c 'import os; print(os.environ[\"FAKE_TOKEN\"])'",
    "echo \"$FAKE_GITHUB_TOKEN\" | gh auth login --with-token",
    "cmd /c set", "cmd.exe /c set P", "cmd /c echo %FAKE_API_KEY%",
    "alias x='env'", "f() { env; }", "`env`", "cat <(env)",
    "bash <<'EOF'\nenv\nEOF",
    "python3 - <<'EOF'\nimport os\nprint(os.environ)\nEOF",
    "ssh host env", "docker exec box env", "podman exec box printenv",
    "kubectl exec pod -- env", "wsl env", "find . -exec printenv \\;",
    "xargs printenv", "watch env", "timeout 5 env", "nice -n 5 env",
    "nohup env", "stdbuf -oL env", "setsid env", "command env", "exec env",
    "builtin set", "doas env", "time env", "pwsh -c 'Get-ChildItem env:'",
]

# The wrappers check 1 asks for, applied to every Bash form above.
WRAPS = {
    "bash-c": lambda c: "bash -c " + shlex.quote(c),
    "eval": lambda c: "eval " + shlex.quote(c),
    "pipe": lambda c: c + " | grep X" if "\n" not in c else c,
    "for": lambda c: "for i in 1; do " + c + "; done" if "\n" not in c else c,
    "subst": lambda c: "x=$(" + c + ")" if "\n" not in c else c,
    "sudo": lambda c: "sudo " + c,
}

BLOCK_PS = [
    "Get-ChildItem env:", "gci env:", "dir env:", "ls env:", "Get-Item env:*",
    "gci -Path Env:\\", "Get-ChildItem -LiteralPath 'env:'", "Set-Location env:",
    "Get-ChildItem Environment::", "gci -Path:env:",
    "[Environment]::GetEnvironmentVariables()",
    "[System.Environment]::GetEnvironmentVariables('Machine')",
    "(Get-Process)[0].StartInfo.EnvironmentVariables",
    "Get-Variable", "gv", "Get-ChildItem variable:",
    "cmd /c set", "cmd /c echo %FAKE_GITHUB_TOKEN%",
    "$env:FAKE_GITHUB_TOKEN", "${env:FAKE_GITHUB_TOKEN}",
    "Write-Output $env:FAKE_API_KEY", "Write-Host \"t=$env:FAKE_API_KEY\"",
    "$env:FAKE_GITHUB_TOKEN | docker login --password-stdin",
    "Get-Item env:FAKE_GITHUB_TOKEN", "Get-Content env:FAKE_API_KEY",
    "[Environment]::GetEnvironmentVariable('FAKE_API_KEY')",
    "Invoke-Expression 'gci env:'", "& { gci env: }", "pwsh -c 'gci env:'",
    "bash -c env", "cat /proc/self/environ", "env",
]

ALLOW_BASH = [
    "echo $HOME", "printenv PATH", "printenv HOME USER", "env FOO=bar cmd",
    "env -u NAME cmd", "env -i", "env -i FOO=bar", "env -i PATH=/bin cmd",
    "set -euo pipefail", "set -x", "set +e", "set -o", "set -- a b",
    "export FOO=bar", "export FOO", "declare -a arr=()", "declare -A m",
    "declare -f", "ps aux", "ps -ef", "ps -o user,pid", "cat /proc/cpuinfo",
    "cat /proc/self/status", "git commit -m \"fix env handling\"",
    "grep -r printenv docs/",
    "python -c 'import os; print(os.environ[\"HOME\"])'",
    "curl -H \"Authorization: Bearer $FAKE_GITHUB_TOKEN\" https://x",
    "\"$PY\" -c 'print(1)'", "git commit -m \"read /proc/self/environ\"",
    "grep -rn /proc/self/environ docs/", "echo $GIT_AUTHOR_NAME",
    "gh auth login --with-token < file",
    "docker login --password-stdin <<< \"$FAKE_PW\"",
    "compgen -v", "compgen -e", "awk -F: '{print $1}' /etc/passwd",
    "jq '.env' f.json", "command -v env", "ls -la | head -n 2 2>&1",
    "cd /x && make test", "git log --oneline -5", "echo \"$(date)\"",
    "python3 x.py", "[[ -n $X ]] && echo ok",
    "cat > f <<EOF\nhello $HOME\nEOF", "case $x in a) echo a;; esac",
    "node -e 'console.log(process.env.HOME)'",
    "ruby -e 'puts ENV[\"HOME\"]'", "$EDITOR f", "\"$PY\" script.py",
    "PY=python3; \"$PY\" -c 'print(1)'", "echo $SSH_AUTH_SOCK",
    "echo $XDG_SESSION_TYPE",
    # review round 1: help is not a dump; globs elsewhere are not program names
    "printenv --help", "env --help", "env --version", "ls *.txt", "[ -f x ]",
    "echo {a,b}", "python3 -Bc 'print(1)'", "python3 -W ignore -c 'print(1)'",
    "python3 -c 'import os; print(os.getenv(\"HOME\"))'",
    "perl -e 'print $ENV{HOME}'",
    # security pass: what the new could-not-tell rules must leave alone
    "cat $f", "cat $dir/*.txt", "cat $dir/environ.bak", "echo $((1+2))",
    "(( x = 1 ))", "ls | bash x.sh", "cat f | python3 script.py",
    "echo 1 | jq .", "env -i PATH=$PATH", "powershell -File x.ps1",
    "powershell -NoProfile -Command Get-Date", "\"$PY\" -W ignore script.py",
    # review round 2: a name assigned from a non-credential, or reassigned
    "T=$HOME; echo $T", "T=$FAKE_TOKEN; T=x; echo $T", "env T=1 printenv T",
    "trap \"rm -f $tmp\" EXIT", "trap - EXIT", "trap 'echo done' INT TERM",
    "su -c ls bob", "source ./x.sh", "bash script.sh",
    # security pass 2: the neighbours of each new must-block
    "powershell -NoProfile -ExecutionPolicy Bypass -Command \"Get-Date\"",
    "powershell -ExecutionPolicy Bypass Get-Date",
    "pwsh -ExecutionPolicy Bypass -File x.ps1", "pwsh ./x.ps1",
    "node -p -e '1+1'", "node -p '1+1'", "node script.js -e foo",
    "sudo -iu x ls", "sudo --chdir /tmp ls", "sudo -T 5 ls", "ssh -tp 22 h ls",
    "cmd //c \"echo hi\"", "cmd //c \"set X=1\"", "cmd /c dir",
    "T=a; T+=b; echo $T", "bash +x script.sh", "su - bob",
    "$'\\x{6c}s'", "eval -- ls", "ls [ab]",
]

ALLOW_PS = [
    "$env:PATH", "Remove-Item env:FOO", "$env:FOO = 'x'", "Get-ChildItem C:\\",
    "$t = $env:FAKE_GITHUB_TOKEN", "Write-Output $env:PATH", "Get-Item env:PATH",
    "git commit -m 'fix env: handling'", "Get-Process | Select-Object -First 3",
    "$x = 1; $x", "Set-Item env:FOO 'bar'", "gh pr list",
    "curl -H \"Authorization: Bearer $env:FAKE_GITHUB_TOKEN\" https://x",
    "Get-Variable -Name PSVersionTable",
]

CNT_BASH = [
    "env '", "eval \"$(ssh-agent -s)\"", "eval \"$X\"", "bash -c \"$CMD\"",
    "X=$(echo env); $X", "echo \"${!n}\"", "echo $(env", "cat <<EOF\nno end",
    # review round 1: a globbed or brace-expanded program name, a non-literal
    # name read in inline code
    "/usr/bin/en?", "e{n,}v", "sudo /usr/bin/e*",
    "python3 -c 'import os; print(os.environ[name])'",
    "node -e 'console.log(process.env[k])'", "perl -e 'print $ENV{$k}'",
    # security pass: a default-supplying expansion as the program, a
    # command substitution inside arithmetic, code fed through a pipe, a
    # non-literal path to an environ file, an over-long code-letter run
    "${UNSET_X:-env}", "${UNSET_X-printenv}", "sudo ${UNSET_X:-env}",
    "(( $(env >&2; echo 1) ))", "echo $(( $(env >&2; echo 1) ))",
    "echo env | bash", "printf printenv | sh",
    "echo 'import os;print(os.environ)' | python3",
    # review round 2: the same shell with no pipe in sight of it
    "echo env | bash -c bash", "echo env | ( bash )", "echo env | { :; bash; }",
    "bash < f.sh", "python3 < f.py", "echo env | sudo bash",
    # pre-round-3 self-review: a script that is a stream, a `-c` with no code
    "bash <(echo env)", "source <(echo env)", ". <(echo env)",
    "python3 /dev/stdin", "echo env | xargs bash -c",
    # security pass 2
    "powershell -ExecutionPolicy Bypass -enc AAAA", "pwsh -enco AAAA",
    "echo 'gci env:' | pwsh", "powershell -", "/usr/bin/[e]nv",
    "trap \"$X\" EXIT", "su --command=\"$X\"", "source -- /dev/stdin",
    "echo env | bash +x",
    "d=/proc/self; cat $d/environ", "cat \"$P\"/environ",
    "python3 -" + "c" * 4000 + " 0",
]
CNT_PS = ["iex $s", "& $cmd", "Invoke-Expression $code", "Write-Output 'x",
          "gci env: | Out-String )", "[Environment]::GetEnvironmentVariable($n)"]


def _ids(cases):
    return [c.replace("\n", "\\n")[:60] for c in cases]


def _nested(depth):
    command = "env"
    for _ in range(depth):
        command = "bash -c " + shlex.quote(command)
    return command


# --- harness ---------------------------------------------------------------------


def _scrubbed_env(tmp_path, extra=None):
    """An ALLOWLIST environment, never a copy of the real one: what the
    interpreters need to start, the fixture's HOME and project dir, and the
    fake marker."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    # The running python's directory first: the drivers are tested with a
    # python they can find. On Windows, Git Bash's PATH can hold only the
    # WindowsApps Store stubs, which crew_py_strict probes and skips, so the
    # driver would (correctly) fail closed and the parity cases would test
    # the no-python path instead (win-repo-2, a7f25e1f9).
    path = os.environ.get("PATH", "/usr/bin:/bin")
    env = {"PATH": os.path.dirname(sys.executable) + os.pathsep + path,
           "HOME": str(home), "USERPROFILE": str(home),
           "CLAUDE_PROJECT_DIR": str(tmp_path / "repo"),
           "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8",
           "FAKE_TOKEN": MARKER}
    for key in ("SYSTEMROOT", "SystemRoot", "WINDIR", "TMPDIR", "TEMP", "TMP",
                "XDG_CACHE_HOME", "PATHEXT", "COMSPEC", "MSYSTEM"):
        if key in os.environ:
            env[key] = os.environ[key]
    env.update(extra or {})
    return env


def _fixture(tmp_path, repo_cfg=None, global_cfg=None, raw_repo=None):
    repo = tmp_path / "repo"
    (repo / ".crew").mkdir(parents=True, exist_ok=True)
    if raw_repo is not None:
        (repo / ".crew" / "config.json").write_text(raw_repo, encoding="utf-8")
    elif repo_cfg is not None:
        (repo / ".crew" / "config.json").write_text(json.dumps(repo_cfg),
                                                    encoding="utf-8")
    if global_cfg is not None:
        glob = tmp_path / "home" / ".claude" / "crew"
        glob.mkdir(parents=True, exist_ok=True)
        (glob / "config.json").write_text(json.dumps(global_cfg),
                                          encoding="utf-8")
    return repo


def _log_text(tmp_path):
    path = tmp_path / "repo" / ".crew" / "guard.log"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _parse(out):
    out = out.strip()
    if not out:
        return "allow", ""
    lines = [ln for ln in out.splitlines() if ln.startswith("{")]
    assert len(lines) == 1, f"want ONE JSON object: {out!r}"
    spec = json.loads(lines[0])["hookSpecificOutput"]
    assert spec["hookEventName"] == "PreToolUse"
    assert spec["permissionDecision"] == "deny", spec
    return "deny", spec["permissionDecisionReason"]


def run_main(monkeypatch, capsys, tmp_path, tool, command, raw=None,
             flavour=None):
    """`env_guard.main()` in-process: (decision, reason)."""
    body = raw if raw is not None else json.dumps(
        {"tool_name": tool, "tool_input": {"command": command},
         "cwd": str(tmp_path / "repo")}).encode("utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path / "repo"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    if flavour is None:
        monkeypatch.delenv(env_guard.FLAVOUR_VAR, raising=False)
    else:
        monkeypatch.setenv(env_guard.FLAVOUR_VAR, flavour)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(body)))
    capsys.readouterr()
    assert env_guard.main() == 0
    return _parse(capsys.readouterr().out)


def _command(driver, env):
    """(argv, env) of one driver."""
    if driver == "python":
        return [sys.executable, _PY], env
    return crew_fixtures.guard_command(
        _SCRIPTS, "env-guard", {"bash": "module", "wrapper": "wrapper"}[driver], env=env)


def run_hook(driver, tmp_path, tool, command, extra=None, raw=None):
    """One subprocess hook call: (decision, reason, exit code, stdout+stderr)."""
    body = raw if raw is not None else json.dumps(
        {"tool_name": tool, "tool_input": {"command": command},
         "cwd": str(tmp_path / "repo")}).encode("utf-8")
    argv, env = _command(driver, _scrubbed_env(tmp_path, extra))
    proc = subprocess.run(argv, input=body, capture_output=True, env=env,
                          cwd=str(tmp_path), timeout=180, check=False)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    decision, reason = _parse(out)
    return decision, reason, proc.returncode, out + err


@pytest.fixture
def global_layer(tmp_path, monkeypatch):
    """Write the in-process machine-global layer (conftest points both
    readers at a per-test path that does not exist)."""
    path = tmp_path / "global-config.json"
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(path))
    monkeypatch.setattr(crew_state, "GLOBAL_CONFIG_PATH", str(path))

    def write(cfg):
        path.write_text(json.dumps(cfg), encoding="utf-8")
    return write


def _kind(labels):
    return {label.split(":", 1)[0] for label in labels}


# --- 1-3: the reader, every case ----------------------------------------------------


@pytest.mark.parametrize("command", BLOCK_BASH, ids=_ids(BLOCK_BASH))
def test_must_block_bash_findings(command):
    labels = env_guard.findings(command, "bash")
    assert labels and _kind(labels) & {"env-dump", "secret-read"}, labels


@pytest.mark.parametrize("wrap", sorted(WRAPS))
@pytest.mark.parametrize("command", BLOCK_BASH, ids=_ids(BLOCK_BASH))
def test_must_block_bash_wrapped(command, wrap):
    wrapped = WRAPS[wrap](command)
    labels = env_guard.findings(wrapped, "bash")
    assert labels and _kind(labels) & {"env-dump", "secret-read"}, (wrapped, labels)


@pytest.mark.parametrize("command", BLOCK_PS, ids=_ids(BLOCK_PS))
def test_must_block_powershell_findings(command):
    labels = env_guard.findings(command, "powershell")
    assert labels and _kind(labels) & {"env-dump", "secret-read"}, labels


@pytest.mark.parametrize("command", ALLOW_BASH, ids=_ids(ALLOW_BASH))
def test_must_allow_bash_findings(command):
    assert env_guard.findings(command, "bash") == []


@pytest.mark.parametrize("command", ALLOW_PS, ids=_ids(ALLOW_PS))
def test_must_allow_powershell_findings(command):
    assert env_guard.findings(command, "powershell") == []


@pytest.mark.parametrize("command", CNT_BASH + [_nested(9)],
                         ids=_ids(CNT_BASH) + ["bash-c-nested-9"])
def test_could_not_tell_bash(command):
    assert "could-not-tell" in _kind(env_guard.findings(command, "bash"))


@pytest.mark.parametrize("command", CNT_PS, ids=_ids(CNT_PS))
def test_could_not_tell_powershell(command):
    assert "could-not-tell" in _kind(env_guard.findings(command, "powershell"))


PS_CONTROL_ALLOW = [
    "if (Test-Path a.txt) { 'yes' }",
    "if ($LASTEXITCODE -ne 0) { exit 1 }",
    "if($a){ 'b' }else{ 'c' }",
    "if ($a) { 1 } elseif ($b) { 2 } else { 3 }",
    "if ($a) { 1 }\nelseif($b) { 2 }\nelse { 3 }",
    "$x = if ($a) { 1 } else { 2 }",
    "while ($i -lt 3) { $i++ }",
    "while($i -lt 3){ $i++ }",
    "do { $i++ } while ($i -lt 3)",
    "do{ $i++ }until($i -ge 3)",
    "param($a, $b = 1)",
    "param(\n  [string]$Path\n)\nWrite-Output $Path",
    "function Get-Foo { 'a' }; Get-Foo",
    "function Get-Foo($x) { $x }",
    "function Get-Foo{ param($x); $x }",
]
PS_CONTROL_BLOCK = [
    "if (gci env:) { 1 }",
    "if ($a) { gci env: }",
    "if($a){1}else{gci env:}",
    "if ($a) { 1 } elseif (gci env:) { 2 }",
    "while (gci env:) { 1 }",
    "while ($a) { Get-ChildItem env: }",
    "do { gci env: } while ($a)",
    "do { 1 } while (gci env:)",
    "param($a = (gci env:))",
    "function f { gci env: }",
    "function f($x = (gci env:)) { 1 }",
    "if ($a) { $env:FAKE_API_TOKEN }",
]
# Only a whole control statement, read to its end, is read as one (keywords in
# any case). Anything glued to it, left over or unknown is could-not-tell.
PS_CONTROL_WHOLE = [
    "if($a){1}", "if($a){1}else{2}", "if($a){1}elseif($b){2}else{3}",
    "elseif($b){2}", "else{1}", "while($a){1}", "do{1}while($a)",
    "do{1}until($a)", "param()", "function f{1}", "function f($x){1}",
    "$x = if ($a) { 1 }",
]
PS_GLUED_TAILS = [
    "$env:FAKE_API_TOKEN", "& gc env:FAKE_API_TOKEN", "gci env:", "$x",
    ".Count", "'x'", "$(1)", "@()", "()", "{}",
]
PS_CONTROL_UNREAD = [s + t for s in PS_CONTROL_WHOLE for t in PS_GLUED_TAILS] + [
    "param()$env:FAKE_API_TOKEN", "param()& gc env:FAKE_API_TOKEN",
    "If($true){1}$env:FAKE_API_TOKEN", "If($true){1}& gc env:FAKE_API_TOKEN",
    "PARAM()$env:FAKE_API_TOKEN",
    "if ($a) $x", "if ($a) { 1 } & $cmd", "function $n { 1 }",
    "if ($a) { 1 } gci env:", "if ($a) { 1 } $env:FAKE_API_TOKEN",
    "if ($a) { 1 } & gc env:FAKE_API_TOKEN", "param() $env:FAKE_API_TOKEN",
    "else { 2 } Get-ChildItem env:", "do { 1 } ($a)", "while ($a) ($b)",
    "if { 1 }", "if ($a) ($b)", "($a) | if ($b) { 1 }",
    "if ($a) { 1 } | Out-Null",
]


@pytest.mark.parametrize("command", PS_CONTROL_ALLOW,
                         ids=_ids(PS_CONTROL_ALLOW))
def test_powershell_control_words_are_read(command):
    assert env_guard.findings(command, "powershell") == []


@pytest.mark.parametrize("command", PS_CONTROL_BLOCK,
                         ids=_ids(PS_CONTROL_BLOCK))
def test_powershell_control_words_still_judge_their_parts(command):
    labels = env_guard.findings(command, "powershell")
    assert labels and "could-not-tell" not in _kind(labels)


@pytest.mark.parametrize("command", PS_CONTROL_UNREAD,
                         ids=_ids(PS_CONTROL_UNREAD))
def test_powershell_control_words_out_of_shape_are_refused(command):
    assert "could-not-tell" in _kind(env_guard.findings(command, "powershell"))


@pytest.mark.parametrize("command", PS_CONTROL_WHOLE,
                         ids=_ids(PS_CONTROL_WHOLE))
def test_powershell_whole_control_statements_are_read(command):
    assert env_guard.findings(command, "powershell") == []


def test_powershell_control_reading_is_what_allows_them(monkeypatch):
    monkeypatch.setattr(env_guard, "_ps_is_control", lambda words: False)
    assert "could-not-tell" in _kind(env_guard.findings(
        "if (Test-Path a.txt) { 'yes' }", "powershell"))


# CLDDEV-379.
PS_KEYWORD_FORMS = [
    ("if", "($a) {1}"), ("elseif", "($a) {1}"), ("else", "{1}"),
    ("while", "($a) {1}"), ("do", "{1} while ($a)"), ("param", "($a)"),
    ("function", "f {1}"),
]
PS_LEFTOVERS = ["$env:FAKE_API_TOKEN", "gci env:", "& $cmd"]


def _cases_of(word):
    return [word, word.capitalize(), word.upper(),
            word[:-1] + word[-1].upper()]


PS_LEFTOVER_CASES = [f"{case} {rest} {tail}"
                     for keyword, rest in PS_KEYWORD_FORMS
                     for case in _cases_of(keyword) for tail in PS_LEFTOVERS]
PS_ANYCASE_ALLOW = [f"{case} {rest}" for keyword, rest in PS_KEYWORD_FORMS
                    for case in _cases_of(keyword)] + [
    "If ($a) { 'b' } Else { 'c' }", "IF ($a) { 1 } ELSEIF ($b) { 2 }",
    "Do { $i++ } Until ($i -ge 3)", "Function Get-Foo($x) { $x }",
    "$x = If ($a) { 1 }", "@{ If = 1; While = 2; param = 3 }",
    "if ($a) { return }", "return", "Return $env:PATH",
    "function f($x) { return $x }", "return ,$list", "return Get-Item a.txt",
    "Start-Sleep 1 &", "Get-Date 2>&1", "if ($a) { Get-Date 2>&1 }",
    "Write-Output 'a & gci env:'", "Get-Date 2>&1 | Out-Null",
]
PS_AMP_AND_RETURN = [
    "Get-Date & gci env:", "Get-Date &gci env:", "Get-Date& gci env:",
    "Get-Date&gci env:", "Get-Date & $env:FAKE_API_TOKEN",
    "Get-Date|Get-Date & gci env:", "$x = 1 & gci env:",
    "Get-Date & Get-Date & gci env:", "Get-Date & GCI ENV:",
    "return $env:FAKE_API_TOKEN", "Return $env:FAKE_API_TOKEN",
    "RETURN  $env:FAKE_API_TOKEN", "return \"$env:FAKE_API_TOKEN\"",
    "return ,$env:FAKE_API_TOKEN", "return gci env:",
    "return $env:FAKE_API_TOKEN | Out-String", "Get-Date | return $env:FAKE_API_TOKEN",
    "return & gc env:FAKE_API_TOKEN",
    "return [Environment]::GetEnvironmentVariable($n)",
]
PS_AMP_AND_RETURN = PS_AMP_AND_RETURN + [
    wrap.format(command) for command in (
        "Get-Date & gci env:", "Get-Date&gci env:",
        "return $env:FAKE_API_TOKEN")
    for wrap in ("if ($a) {{ {} }}", "If ($a) {{ {} }}", "if($a){{{}}}",
                 "function f {{ {} }}", "do {{ {} }} while ($a)")
]


@pytest.mark.parametrize("command", PS_LEFTOVER_CASES,
                         ids=_ids(PS_LEFTOVER_CASES))
def test_powershell_keyword_in_any_case_is_read_to_its_end(command):
    assert env_guard.findings(command, "powershell")


@pytest.mark.parametrize("command", PS_ANYCASE_ALLOW,
                         ids=_ids(PS_ANYCASE_ALLOW))
def test_powershell_ordinary_statements_in_any_case_are_allowed(command):
    assert env_guard.findings(command, "powershell") == []


@pytest.mark.parametrize("command", PS_AMP_AND_RETURN,
                         ids=_ids(PS_AMP_AND_RETURN))
def test_powershell_ampersand_and_return_are_judged(command):
    assert env_guard.findings(command, "powershell")


def test_powershell_keyword_list_is_what_refuses(monkeypatch):
    monkeypatch.setattr(env_guard, "_PS_KEYWORDS", frozenset())
    assert env_guard.findings("If ($a) $env:FAKE_API_TOKEN",
                              "powershell") == []


class _TooMuchWork(BaseException):
    """Past the guard's broad `except Exception`, so a runaway fails fast."""


def _count_stmts(monkeypatch, limit):
    real, calls = env_guard._ps_stmts, []

    def counted(stmts, depth, ctx):
        calls.append(depth)
        if len(calls) > limit:
            raise _TooMuchWork(len(calls))
        real(stmts, depth, ctx)

    monkeypatch.setattr(env_guard, "_ps_stmts", counted)
    return calls


def _nest(shape, levels, inner="x"):
    for _ in range(levels):
        inner = shape.replace("@", inner)
    return inner


_RETURNS = "return " * 5
PS_NESTED_SHAPES = [_RETURNS + shape for shape in (
    "b {@}", "if ($a) {@}", "if ($a) {1} elseif ($b) {@}",
    "if ($a) {1} else {@}", "else {@}", "elseif ($a) {@}", "while ($a) {@}",
    "do {@} while ($a)", "param (@)", "function f {@}", "& {@}", "@{k={@}}",
    "$(@)",
)] + ["b {@}", "If ($a) {@}", "Do {@} While ($a)", "x & b {@}"]
# Each group is one `_ps_stmts` call per reading, and there are at most three
# readings of a text and two ways to read its `&`.
_CALLS_PER_GROUP = 6


@pytest.mark.parametrize("shape", PS_NESTED_SHAPES,
                         ids=_ids(PS_NESTED_SHAPES))
def test_powershell_each_group_is_judged_once(monkeypatch, shape):
    command = "gci env:; " + _nest(shape, 7)
    groups = command.count("{") + command.count("(") + 1
    _count_stmts(monkeypatch, _CALLS_PER_GROUP * groups)
    assert env_guard.findings(command, "powershell")


PS_SLOW_REPROS = [
    "gci env:; " + _nest(_RETURNS + "b {@}", 7),
    "gci env:; " + "return " * 16000,
    "return " * 16000 + "$env:FAKE_API_TOKEN",
    "gci env:; " + "x & " * 4000 + _nest(_RETURNS + "b {@}", 7),
]


@pytest.mark.parametrize("command", PS_SLOW_REPROS,
                         ids=["nested", "chain", "chain-value", "nested-amp"])
def test_powershell_return_chains_finish_in_time(monkeypatch, command):
    _count_stmts(monkeypatch, 1000)
    started = time.monotonic()
    assert env_guard.findings(command, "powershell")
    assert time.monotonic() - started < 8


def test_powershell_nested_expression_text_is_not_read_twice_over(monkeypatch):
    command = "1 & 2"
    for _ in range(7):
        command = "iex '" + command.replace("'", "''") + "'"
    calls = _count_stmts(monkeypatch, 10000)
    assert env_guard.findings(command, "powershell") == []
    assert len(calls) <= _CALLS_PER_GROUP * 8


# What an extra judgement assigns stays in it: the text after it is read as
# main reads it.
PS_SET_THEN_USE = [
    f"{wrap.format(first + ' bash -c ' + chr(39) + name + '=true' + chr(39))}"
    f"; bash -c '${name} -c env'"
    for name in ("SHELL", "X", "P")
    for first, wrap in (("return", "{}"), ("Return return", "{}"),
                        ("return", "if ($a) {{ {} }}"),
                        ("return", "function f {{ {} }}"), ("x &", "{}"))
] + ["return export SHELL=true; bash -c '$SHELL -c env'"]


@pytest.mark.parametrize("command", PS_SET_THEN_USE,
                         ids=_ids(PS_SET_THEN_USE))
def test_powershell_an_extra_judgement_keeps_its_assignments(command):
    assert env_guard.findings(command, "powershell")


def test_powershell_return_still_sees_what_was_assigned_before_it():
    command = ("bash -c 'T=$API_TOKEN'; "
               "return bash -c 'printenv T'")
    assert env_guard.findings(command, "powershell")


def test_powershell_many_returns_after_many_assignments_stay_linear():
    command = "; ".join(f"env V{i}=1 a" for i in range(4000)) + "; "
    command += "return Get-Date; " * 4000
    started = time.monotonic()
    assert env_guard.findings(command, "powershell") == []
    assert time.monotonic() - started < 8


def _wrapped_in_iex(command, levels):
    for _ in range(levels):
        command = "return iex '" + command.replace("'", "''") + "'"
    return command


# Shapes the added checks can make nothing of keep main's verdict.
PS_KEPT_ALLOWED = [
    "param\n($a)", "Param\n(\n  $a\n)", "param\n\n($a)", "param\n# c\n($a)",
    "Get-X | param", "Get-X | Param", "else", "do", "if", "param", "while",
    "function", "Else", "PARAM", "While ($a) {1} Else", "If ($a) {1} else",
    "If ($a) {1} Write-Output ok", "If ($a) {1} $x",
    "return iex 'return iex ''gc a'''", _wrapped_in_iex("gc a", 10),
    "$x = & { 1 }", "$x=&{1}", "return & { 1 }", "a | & { 1 }",
    "Get-Date & { 1 }", "x & $y", "return $x = 1", "return $x = $env:PATH",
    "$r = & git status", "return ,$list", "x & if ($a) { 1 }",
    "return {1}", "return { gc a }", "If iex", "do iex", "else iex", "while x",
    "If ,$x", "Do & $x", "if = ($a) x", "iex&", "iex &", "$x &={1}",
    "return iex &",
]


@pytest.mark.parametrize("command", PS_KEPT_ALLOWED,
                         ids=_ids(PS_KEPT_ALLOWED))
def test_powershell_a_shape_the_added_checks_cannot_read_is_kept(command):
    assert env_guard.findings(command, "powershell") == []


PS_RETURNED = [
    ". $path", "& $sb", "& $this.Action", "& $sb -Force", ". ./a.ps1",
    "& git status", "Get-Item a", "$x", "$env:PATH", "$env:FAKE_API_TOKEN",
    "gci env:", "& { 1 }", "iex 'gci env:'", "iex $code", "bash -c env",
    "$x = $env:FAKE_API_TOKEN", "iex 'return iex ''gc a'''",
    _wrapped_in_iex("gc a", 9)[len("return "):],
]


@pytest.mark.parametrize("command", PS_RETURNED, ids=_ids(PS_RETURNED))
def test_powershell_return_of_a_command_gets_that_commands_verdict(command):
    assert bool(env_guard.findings("return " + command, "powershell")) \
        == bool(env_guard.findings(command, "powershell"))


PS_KEYWORD_THEN_LISTING = [
    "If ($a) {1} $env:FAKE_API_TOKEN", "If ($a){1}$env:FAKE_API_TOKEN",
    "If ($a) {1}& gc env:FAKE_API_TOKEN", "If ($a) {1} Else gci env:",
    "If ($a) {1} & $cmd", "Function f($x){1}gci env:",
    "Do {1} While ($a) gci env:", "Param ($a) $env:FAKE_API_TOKEN",
    "param () $env:FAKE_API_TOKEN", "While ($a) {1} return $env:FAKE_API_TOKEN",
    "If ($a) {1} " * 3000 + "gci env:",
    "If ($a) $env:FAKE_API_TOKEN", "trap { 1 }printenv",
]


@pytest.mark.parametrize("command", PS_KEYWORD_THEN_LISTING,
                         ids=_ids(PS_KEYWORD_THEN_LISTING))
def test_powershell_what_follows_a_keyword_is_judged(command):
    started = time.monotonic()
    assert env_guard.findings(command, "powershell")
    assert time.monotonic() - started < 8


PS_ASSIGNED_CONTROL = [
    "$x = if ($a) { 1 }", "$x = if ($a) { 1 } else { 2 }",
    "$x = do { 1 } while ($a)", "$x = do { 1 } until ($a)",
    "$x = while ($a) { 1 }",
]
# What goes before the assignment whose value is a whole control statement.
PS_BEFORE_CONTROL = ["return ", "return return ", "If ($z) { 1 } ",
                     "While ($z) { 1 } ", "Do { 1 } While ($z) ",
                     "Param () "]


@pytest.mark.parametrize("before", PS_BEFORE_CONTROL,
                         ids=_ids(PS_BEFORE_CONTROL))
@pytest.mark.parametrize("command", PS_ASSIGNED_CONTROL,
                         ids=_ids(PS_ASSIGNED_CONTROL))
def test_powershell_an_assigned_control_statement_is_kept(before, command):
    assert env_guard.findings(command, "powershell") == []
    assert env_guard.findings(before + command, "powershell") == []


@pytest.mark.parametrize("before", PS_BEFORE_CONTROL,
                         ids=_ids(PS_BEFORE_CONTROL))
def test_powershell_a_piped_control_statement_gets_no_allowance(before):
    command = "$x = if ($a) { 1 }"
    for text in ("Get-X | " + command, command + " | Out-Null"):
        assert bool(env_guard.findings(before + text, "powershell")) \
            == bool(env_guard.findings(text, "powershell"))


# No space between a control keyword and its group.
PS_NOSPACE_HEADS = [
    ("if", "($a){1}"), ("elseif", "($a){1}"), ("else", "{1}"),
    ("while", "($a){1}"), ("do", "{1}while($a)"), ("param", "($a)"),
    ("function", " f{1}"), ("for", "(;;){1}"), ("foreach", "($x in $y){1}"),
    ("switch", "($a){1{2}}"), ("try", "{1}catch{2}"), ("catch", "{1}"),
    ("finally", "{1}"), ("trap", "{1}"),
]
PS_NOSPACE_CASES = [
    case + rest + gap + tail
    for keyword, rest in PS_NOSPACE_HEADS
    for case in (keyword, keyword.capitalize())
    for gap in ("", " ") for tail in PS_LEFTOVERS
] + [
    head + tail
    for until in ("until", "Until") for head in ("do{1}" + until + "($a)",)
    for tail in PS_LEFTOVERS
] + [
    case + value
    for keyword in ("return", "throw", "exit", "break", "continue")
    for case in (keyword, keyword.capitalize())
    for value in ("($env:FAKE_API_TOKEN)", "(gci env:)")
]


@pytest.mark.parametrize("command", PS_NOSPACE_CASES,
                         ids=_ids(PS_NOSPACE_CASES))
def test_powershell_keyword_with_no_space_is_refused(command):
    assert env_guard.findings(command, "powershell")


PS_LATER_KEYWORD = [
    "If ($a) {1} Else {2} $env:FAKE_API_TOKEN",
    "If ($a) {1} ElseIf ($b) {2} $env:FAKE_API_TOKEN",
    "Do {1} Until ($a) $env:FAKE_API_TOKEN",
]


@pytest.mark.parametrize("command", PS_LATER_KEYWORD,
                         ids=_ids(PS_LATER_KEYWORD))
def test_powershell_a_later_keyword_in_any_case_is_stepped_over(command):
    assert "secret-read:env-var" in env_guard.findings(command, "powershell")


PS_BLOCKS = [
    "foreach ($a in $b) { $a }", "ForEach ($a in $b) { $a }",
    "for ($i = 0; $i -lt 2; $i++) { $i }", "switch ($x) { 1 { 'a' } default { 'b' } }",
    "switch -regex ($x) { 'a' { 1 } }", "try { 1 } catch { 2 }", "try{1}catch{2}",
    "Try { 1 } Catch [System.IO.IOException], [System.Exception] { 2 } Finally { 3 }",
    "filter f { $_ }", "Filter f{$_}", ":outer foreach ($a in $b) { $a }",
    "$r = foreach ($a in $b) { $a }", "$r=switch($x){1{'a'}}", "[int[]]$r = try { 1 } catch { 2 }",
    "if ($a) { 1 } foreach ($a in $b) { $a }", "catch { 2 }",
]
PS_AFTER_BLOCK = ["printenv", "gci env:", "$env:FAKE_API_TOKEN",
                  "iex 'printenv'", "& printenv"]


@pytest.mark.parametrize("block", PS_BLOCKS, ids=_ids(PS_BLOCKS))
def test_powershell_what_follows_a_block_is_judged(block):
    for tail in PS_AFTER_BLOCK:
        for gap in (" ", ""):
            assert env_guard.findings(block + gap + tail, "powershell"), (tail, gap)


@pytest.mark.parametrize("block", PS_BLOCKS, ids=_ids(PS_BLOCKS))
def test_powershell_harmless_text_after_a_block_gets_no_new_refusal(block):
    for tail in ("Get-Date", "# printenv", "<# printenv #>", "$x = 1"):
        assert env_guard.findings(block + " " + tail, "powershell") == env_guard.findings(
            block, "powershell"), tail


PS_CAPITAL_CONTROL = [
    "If($a){1}", "IF($a){1}ELSE{2}", "if($a){1}Else{2}", "If($a){1}ElseIf($b){2}Else{3}",
    "Else{1}", "While($a){1}", "Do{1}While($a)", "do{1}While($a)", "Do{1}Until($a)",
    "Param()", "Param($a)",
    "Param(\n  [Parameter(Mandatory)]\n  [string]$Name\n)\ntry {\n  switch ($Name) {\n"
    "    'a' { Get-Date }\n    default { 'no' }\n  }\n}\ncatch {\n  Write-Error $_\n}\n"
    "finally {\n  'x'\n}",
    "@{ for = 1; switch = $env:PATH; try = { 'x' } }",
]


@pytest.mark.parametrize("command", PS_CAPITAL_CONTROL,
                         ids=_ids(PS_CAPITAL_CONTROL))
def test_powershell_control_blocks_in_any_case_are_allowed(command):
    assert env_guard.findings(command, "powershell") == []
    assert env_guard.findings(command.lower(), "powershell") == []


@pytest.mark.parametrize("command", [
    "try{} " * 3000 + "gci env:", "$a=" * 5000 + "1",
    "if(1){} " + 'iex "try{} ' * 16 + "1" + '"' * 16,
    "try { " * 30 + "printenv" + " } catch {} 'a'" * 30,
], ids=["chain", "assignments", "nested-iex", "nested-try"])
def test_powershell_blocks_are_judged_in_bounded_time(command):
    started = time.monotonic()
    env_guard.findings(command, "powershell")
    assert time.monotonic() - started < 8


PS_UNICODE_NAMES = [
    "function Get-\u00dcbersicht { 1 }", "function h\u00e9llo($a) { $a }",
    "Function Get-\u00dcbersicht{1}", "filter \u00fcber { $_ }",
    "for\u00fcm { 1 } printenvx", "if\u00e9 { 1 }",
    "if ($a) { 1 }; function \u65e5\u672c { 1 }",
]


@pytest.mark.parametrize("command", PS_UNICODE_NAMES,
                         ids=_ids(PS_UNICODE_NAMES))
def test_powershell_names_outside_ascii_are_allowed(command):
    assert env_guard.findings(command, "powershell") == []


PS_GLUED_COMMENTS = [
    "foreach ($a in $b) { $a }<# end #>", "try { 1 } catch {}<# c #>",
    "try { 1 }<# c #> catch { 2 }", "switch ($x) { 1 { 'a' } }<##>",
    "foreach ($a in $b)<# c #> { $a }",
    "filter f { $_ }#c", "try { 1 } catch {}<# two\nlines #>",
    "if (1) {\n  try { 1 } catch {}<# c #>\n}\n",
    "$r = switch ($x) { 1 { 'a' } }<# c #>",
    "try { 1 } catch {}<# never closed",
]


@pytest.mark.parametrize("command", PS_GLUED_COMMENTS,
                         ids=_ids(PS_GLUED_COMMENTS))
def test_powershell_a_comment_against_a_block_is_allowed(command):
    assert env_guard.findings(command, "powershell") == []


@pytest.mark.parametrize("command", [
    "try { 1 } catch {}<# c #> printenv",
    "try { 1 }<# c #> catch { 2 } printenv",
    "foreach ($a in $b)<# c #> { $a } printenv",
    "try {} catch {}<# two\nlines #> printenv",
    "foreach ($a in $b) {}<# c #>printenv\n'x'",
])
def test_powershell_what_follows_a_block_and_a_comment_is_judged(command):
    assert env_guard.findings(command, "powershell")


PS_CALLED_WITH_MARKS = [
    "& git commit -m 'fix (x)#12'", "& .\\build.ps1 -Tag 'v(1)#2'",
    ". .\\build.ps1 -Tag 'v(1)#2'", "&git commit -m 'a}#b'", "& x '}<# c #>'",
    "& x (1)<# c #>", "& x {1}#c", ". x {1}<# c #>",
    "& {\nforeach ($a in $b) { $a }<# end #>\n}",
    ". {\n  try { 1 } catch {}<# c #>\n}",
    "if ($a) { & git commit -m 'fix (x)#12'\n}", "$r = & x 'v(1)#2'",
]


@pytest.mark.parametrize("command", PS_CALLED_WITH_MARKS,
                         ids=_ids(PS_CALLED_WITH_MARKS))
def test_powershell_called_commands_holding_a_mark_are_allowed(command):
    assert env_guard.findings(command, "powershell") == []


@pytest.mark.parametrize("command", [
    "& { try {} catch {}<# c #> printenv }", ". { foreach ($a in $b) {} printenv }",
    "& {\nforeach ($a in $b) {}<# c #> gci env:\n}",
])
def test_powershell_what_follows_a_block_in_a_called_block_is_judged(command):
    labels = env_guard.findings(command, "powershell")
    assert labels and "internal-error" not in " ".join(labels)


PS_CONTINUED = [
    "try { 1 }`\ncatch { 2 }", "try { 1 }`\r\ncatch { 2 }", "try { 1 } `\r\ncatch { 2 }",
    "try { 1 } catch { 2 }`\nfinally { 3 }",
    "foreach ($a in $b) { $a } `\r\n", "switch ($x) { 1 {'a'} }`\r\n",
]


@pytest.mark.parametrize("command", PS_CONTINUED, ids=_ids(PS_CONTINUED))
def test_powershell_a_block_continued_with_a_backtick_is_allowed(command):
    assert env_guard.findings(command, "powershell") == []


def test_eight_deep_nesting_is_still_judged_not_could_not_tell():
    assert env_guard.findings(_nested(8), "bash") == ["env-dump:env"]


def test_labels_are_fixed_strings_never_names_or_values():
    labels = env_guard.findings("printenv FAKE_GITHUB_TOKEN; echo $FAKE_API_KEY",
                                "bash")
    assert labels == ["secret-read:printenv", "secret-read:echo"]


def test_secret_name_pattern_and_exemptions():
    for name in ("GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "DB_PASSWORD",
                 "FAKE_API_KEY", "FOO_PAT", "OAUTH_X", "SENTRY_DSN",
                 "DATABASE_URL", "SLACK_WEBHOOK", "env:FAKE_TOKEN"):
        assert env_guard.is_secret_name(name), name
    for name in ("HOME", "PATH", "USER", "SSH_AUTH_SOCK", "XAUTHORITY",
                 "GPG_AGENT_INFO", "GIT_AUTHOR_NAME", "GIT_COMMITTER_EMAIL",
                 "XDG_SESSION_TYPE", "DBUS_SESSION_BUS_ADDRESS", ""):
        assert not env_guard.is_secret_name(name), name


def test_module_imports_nothing_from_crew_at_top_level():
    """crew_guards imports env_guard lazily; a crew import at the top here
    would make that a cycle."""
    import ast  # pylint: disable=import-outside-toplevel
    with open(_PY, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    names = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    assert not [n for n in names if n.startswith("crew")], names


@pytest.mark.wallclock
def test_latency_bound():
    """U2: a pure-python reader with no subprocess, well inside the 15 s hook
    timeout. Bound per call, over every case. Elapsed time, so a guard that waits
    is seen too; this test runs serially."""
    cases = [(c, "bash") for c in BLOCK_BASH + ALLOW_BASH + CNT_BASH] + \
        [(c, "powershell") for c in BLOCK_PS + ALLOW_PS + CNT_PS]

    def judge_all():
        for command, shell in cases:
            env_guard.findings(command, shell)

    per_call = wall_seconds(judge_all) / len(cases)
    assert per_call < 0.150, per_call


@pytest.mark.wallclock
@pytest.mark.parametrize("piece", ["[a", "[", "{a"],
                         ids=["open-brackets-with-text", "open-brackets", "open-braces"])
def test_latency_bound_on_a_huge_program_word(piece):
    """Security pass 2: the glob test on the program word was one regular
    expression, quadratic on repeated `[` (13 s for 200 KB)."""
    def run(size):
        return env_guard.findings("x" + piece * (25_000 * size), "bash")

    growth = cpu_growth(run)
    budget = cpu_budget(lambda: run(4))
    # Windows 2026-12-19 maxima: growth 4.80, budget 0.33.
    assert growth <= 8.0, growth
    assert budget <= 6.0, budget


@pytest.mark.wallclock
def test_latency_bound_on_a_huge_code_cluster():
    """Security pass: reading every split of a code-letter run was quadratic,
    24 s for a 28,000-letter cluster, past the 15 s hook timeout."""
    def run(size):
        return env_guard.findings("python3 -" + "c" * (7000 * size) + " 0; env", "bash")

    growth = cpu_growth(run)
    budget = cpu_budget(lambda: run(4))
    # Windows 2026-12-19 measured growth 3.33, budget 0.12.
    assert growth <= 8.0, growth
    assert budget <= 6.0, budget
    labels = run(4)
    assert "could-not-tell:code-cluster" in labels


# --- the python driver: main(), every case -------------------------------------------


@pytest.mark.parametrize("tool,command",
                         [("Bash", c) for c in BLOCK_BASH]
                         + [("PowerShell", c) for c in BLOCK_PS],
                         ids=_ids(BLOCK_BASH) + _ids(BLOCK_PS))
def test_must_block_python(monkeypatch, capsys, tmp_path, tool, command):
    _fixture(tmp_path, ARMED)
    decision, reason = run_main(monkeypatch, capsys, tmp_path, tool, command)
    assert decision == "deny"
    assert reason.startswith("crew env guard: refused (")


@pytest.mark.parametrize("tool,command",
                         [("Bash", c) for c in ALLOW_BASH]
                         + [("PowerShell", c) for c in ALLOW_PS],
                         ids=_ids(ALLOW_BASH) + _ids(ALLOW_PS))
def test_must_allow_python(monkeypatch, capsys, tmp_path, tool, command):
    _fixture(tmp_path, ARMED)
    assert run_main(monkeypatch, capsys, tmp_path, tool, command) == ("allow", "")
    assert _log_text(tmp_path) == ""


@pytest.mark.parametrize("tool,command",
                         [("Bash", c) for c in CNT_BASH]
                         + [("PowerShell", c) for c in CNT_PS],
                         ids=_ids(CNT_BASH) + _ids(CNT_PS))
def test_could_not_tell_denies_in_block_and_logs_in_report(
        monkeypatch, capsys, tmp_path, tool, command):
    _fixture(tmp_path, ARMED)
    decision, reason = run_main(monkeypatch, capsys, tmp_path, tool, command)
    assert decision == "deny" and "could-not-tell:" in reason
    _fixture(tmp_path, REPORT)
    (tmp_path / "repo" / ".crew" / "guard.log").unlink(missing_ok=True)
    assert run_main(monkeypatch, capsys, tmp_path, tool, command) == ("allow", "")
    assert "\treport:deny\tcould-not-tell:" in _log_text(tmp_path)


@pytest.mark.parametrize("raw", [b"", b"not json", b"[1]",
                                 b'{"tool_name":"Bash","tool_input":{}}',
                                 b"{}", b'{"tool_name":123}'],
                         ids=["empty", "not-json", "not-object", "no-command",
                              "no-tool-name", "non-string-tool-name"])
def test_malformed_input_is_could_not_tell(monkeypatch, capsys, tmp_path, raw):
    _fixture(tmp_path, ARMED)
    decision, reason = run_main(monkeypatch, capsys, tmp_path, "Bash", "",
                                raw=raw)
    assert decision == "deny" and "could-not-tell:malformed-input" in reason


def test_malformed_input_unarmed_is_left_alone(monkeypatch, capsys, tmp_path):
    _fixture(tmp_path)
    assert run_main(monkeypatch, capsys, tmp_path, "Bash", "",
                    raw=b"not json") == ("allow", "")


def test_corrupt_config_layer_blocks(monkeypatch, capsys, tmp_path):
    _fixture(tmp_path, raw_repo="{ this is not json")
    decision, reason = run_main(monkeypatch, capsys, tmp_path, "Bash", "env")
    assert decision == "deny" and "failing closed" in reason


def _reader_fails(monkeypatch):
    def boom(_root):
        raise RuntimeError("reader down")
    monkeypatch.setattr(env_guard, "resolve_mode", boom)


def test_failed_reader_reads_the_resolved_repo_layer(monkeypatch, capsys,
                                                     tmp_path):
    import crew_common  # pylint: disable=import-outside-toplevel
    main_crew = tmp_path / "main" / ".crew"
    main_crew.mkdir(parents=True)
    (main_crew / "config.json").write_text(json.dumps(ARMED), encoding="utf-8")
    _fixture(tmp_path)
    _reader_fails(monkeypatch)
    monkeypatch.setattr(crew_common, "repo_config_dir", lambda _root: (
        str(main_crew), crew_common.SOURCE_MAIN, ""))
    decision, reason = run_main(monkeypatch, capsys, tmp_path, "Bash", "env")
    assert decision == "deny" and "failing closed" in reason


@pytest.mark.parametrize("failure", ["raises", "unknown"])
def test_failed_reader_with_no_resolved_layer_is_armed(monkeypatch, capsys,
                                                       tmp_path, failure):
    import crew_common  # pylint: disable=import-outside-toplevel
    _fixture(tmp_path)
    _reader_fails(monkeypatch)

    def resolver(_root):
        if failure == "raises":
            raise OSError("git down")
        return str(tmp_path / "repo" / ".crew"), crew_common.SOURCE_UNKNOWN, "x"
    monkeypatch.setattr(crew_common, "repo_config_dir", resolver)
    assert run_main(monkeypatch, capsys, tmp_path, "Bash", "env")[0] == "deny"


def test_failed_reader_with_no_armed_layer_allows(monkeypatch, capsys, tmp_path):
    _fixture(tmp_path, {"guards": {"envGuard": "off"}})
    _reader_fails(monkeypatch)
    assert run_main(monkeypatch, capsys, tmp_path, "Bash", "env") == \
        ("allow", "")


_CRUDE_ARMED = {
    "profile-strict-no-envguard": '{"guards":{"profile":"strict"}}',
    "profile-standard": '{"guards":{"profile":"standard"}}',
    "profile-malformed": '{"guards":{"profile":"loud"}}',
    "profile-null": '{"guards":{"profile":null}}',
    "profile-off-envguard-block": '{"guards":{"profile":"off","envGuard":"block"}}',
    "override-block-alone": '{"guards":{"overrides":{"envGuard":"block"}}}',
    "override-block-under-profile-off":
        '{"guards":{"profile":"off","overrides":{"envGuard":"block"}}}',
    "overrides-not-an-object": '{"guards":{"profile":"off","overrides":42}}',
    "legacy-envguard-report": '{"guards":{"envGuard":"report"}}',
    "guards-null": '{"guards":null}',
    "guards-42": '{"guards":42}',
    "newline-between-key-and-colon": '{"guards":{"profile"\n:"strict"}}',
    "value-off-comma-block": '{"guards":{"profile":"off,block"}}',
    "value-upper-off": '{"guards":{"profile":"OFF"}}',
    "value-off-trailing-space": '{"guards":{"profile":"off "}}',
    "value-unquoted-off": '{"guards":{"profile":off}}',
    "value-number": '{"guards":{"profile":0}}',
    "trailing-comma": '{"guards":{"profile":"off"},}',
    "garbage-before-close": '{"guards":{"profile":"off"} garbage }',
    "missing-comma": '{"guards":{"profile":"off"} "x":1}',
    "unbalanced-braces": '{"guards":{{"profile":"off"}}',
    "not-an-object": '[{"guards":{"profile":"off"}}]',
    "text-before-object": 'x{"guards":{"profile":"off"}}',
    "empty-file": "",
    "nul-byte": '{"guards":{"profile":"off"}}\x00',
    "over-the-size-cap": '{"guards":{"profile":"off"}}' + " " * 262144,
}
_CRUDE_UNARMED = {
    "empty-object": "{}",
    "no-guards": '{"scope":{"mode":"off"}}',
    "profile-off": '{"guards":{"profile":"off"}}',
    "profile-off-envguard-off":
        '{"guards":{"profile":"off","envGuard":"off","overrides":{"envGuard":"off"}}}',
    "only-other-guards-armed": '{"guards":{"cloudGuard":"block"}}',
    "newline-before-colon-off": '{"guards":{"profile"\n:\n"off"}}',
    "pretty-printed-off": '{\n  "guards": {\n    "profile": "off"\n  }\n}\n',
}


def _failed_reader_verdict(monkeypatch, capsys, tmp_path, raw_repo=None, global_raw=None):
    _fixture(tmp_path, raw_repo=raw_repo)
    if global_raw is not None:
        glob = tmp_path / "home" / ".claude" / "crew"
        glob.mkdir(parents=True, exist_ok=True)
        (glob / "config.json").write_bytes(global_raw.encode("utf-8"))
    _reader_fails(monkeypatch)
    return run_main(monkeypatch, capsys, tmp_path, "Bash", "env")[0]


@pytest.mark.parametrize("name", sorted(_CRUDE_ARMED))
def test_failed_reader_is_armed_by_a_layer_that_is_not_proved_off(monkeypatch, capsys,
                                                                tmp_path, name):
    (tmp_path / "repo" / ".crew").mkdir(parents=True)
    (tmp_path / "repo" / ".crew" / "config.json").write_bytes(
        _CRUDE_ARMED[name].encode("utf-8"))

    verdict = _failed_reader_verdict(monkeypatch, capsys, tmp_path)

    assert verdict == "deny"


@pytest.mark.parametrize("name", sorted(_CRUDE_ARMED))
def test_failed_reader_is_armed_by_the_machine_layer_too(monkeypatch, capsys, tmp_path, name):
    verdict = _failed_reader_verdict(monkeypatch, capsys, tmp_path,
                                     raw_repo='{"guards":{"profile":"off"}}',
                                     global_raw=_CRUDE_ARMED[name])

    assert verdict == "deny"


@pytest.mark.parametrize("name", sorted(_CRUDE_UNARMED))
def test_failed_reader_allows_when_every_layer_is_proved_off(monkeypatch, capsys, tmp_path, name):
    verdict = _failed_reader_verdict(monkeypatch, capsys, tmp_path,
                                     raw_repo=_CRUDE_UNARMED[name])

    assert verdict == "allow"


def test_failed_reader_with_no_config_file_allows(monkeypatch, capsys, tmp_path):
    verdict = _failed_reader_verdict(monkeypatch, capsys, tmp_path)

    assert verdict == "allow"


def test_failed_reader_is_armed_when_the_config_path_is_a_directory(monkeypatch, capsys,
                                                                  tmp_path):
    (tmp_path / "repo" / ".crew" / "config.json").mkdir(parents=True)

    verdict = _failed_reader_verdict(monkeypatch, capsys, tmp_path)

    assert verdict == "deny"


def test_other_tools_are_not_judged(monkeypatch, capsys, tmp_path):
    _fixture(tmp_path, ARMED)
    raw = json.dumps({"tool_name": "Write", "tool_input": {
        "file_path": "x", "content": "env"}}).encode("utf-8")
    assert run_main(monkeypatch, capsys, tmp_path, "Write", "", raw=raw) == \
        ("allow", "")


# --- 4: the switch ------------------------------------------------------------------

_SWITCH_SAMPLE = [("Bash", "env"), ("Bash", "printenv"), ("Bash", "set"),
                  ("Bash", "cat /proc/self/environ"),
                  ("Bash", "echo $FAKE_GITHUB_TOKEN"),
                  ("PowerShell", "gci env:"),
                  ("PowerShell", "[Environment]::GetEnvironmentVariables()"),
                  ("Bash", "eval \"$X\"")]


# An explicit `null` is not here: since the round-1 review it is malformed,
# the floor (`test_malformed_value_blocks[explicit-null]`).
@pytest.mark.parametrize("cfg", [None, {"guards": {}}, {"guards": {"envGuard": "off"}}],
                         ids=["no-config", "absent-key", "off"])
@pytest.mark.parametrize("tool,command", _SWITCH_SAMPLE)
def test_off_and_absent_allow_everything_silently(monkeypatch, capsys, tmp_path,
                                                  cfg, tool, command):
    _fixture(tmp_path, cfg)
    assert run_main(monkeypatch, capsys, tmp_path, tool, command) == ("allow", "")
    assert _log_text(tmp_path) == ""


@pytest.mark.parametrize("tool,command", _SWITCH_SAMPLE)
def test_report_allows_and_logs(monkeypatch, capsys, tmp_path, tool, command):
    _fixture(tmp_path, REPORT)
    assert run_main(monkeypatch, capsys, tmp_path, tool, command) == ("allow", "")
    rows = _log_text(tmp_path).splitlines()
    assert rows and all(r.split("\t")[1:4] == ["envGuard", "report", "report:deny"]
                        for r in rows), rows


@pytest.mark.parametrize("value", ["blok", 1, True, ["block"], None],
                         ids=["typo", "int", "bool", "list", "explicit-null"])
def test_malformed_value_blocks(monkeypatch, capsys, tmp_path, value):
    _fixture(tmp_path, {"guards": {"envGuard": value}})
    assert run_main(monkeypatch, capsys, tmp_path, "Bash", "env")[0] == "deny"


@pytest.mark.parametrize("repo,glob,want", [
    ("off", "block", "deny"), ("block", "off", "deny"),
    ("off", "report", "report"), ("report", "off", "report"),
    ("report", "block", "deny"), ("off", "off", "allow")])
def test_ratchet_takes_the_narrower_layer(monkeypatch, capsys, tmp_path,
                                          global_layer, repo, glob, want):
    _fixture(tmp_path, {"guards": {"envGuard": repo}})
    global_layer({"guards": {"envGuard": glob}})
    decision, _ = run_main(monkeypatch, capsys, tmp_path, "Bash", "env")
    logged = "report:deny" in _log_text(tmp_path)
    got = "deny" if decision == "deny" else ("report" if logged else "allow")
    assert got == want


def test_default_config_and_templates_read_off():
    assert crew_config.default_config()["guards"]["profile"] == "off"
    assert crew_config.default_global_config()["guards"]["profile"] == "off"
    for name in ("config.template.json", "global.template.json"):
        with open(os.path.join(_ROOT, "templates", name), encoding="utf-8") as fh:
            assert json.load(fh)["guards"]["profile"] == "off"


# --- 5: flavour by tool, not OS -----------------------------------------------------


def _with_twin(monkeypatch, tmp_path, present):
    twin = tmp_path / "env-guard.ps1"
    if present:
        twin.write_text("", encoding="utf-8")
    monkeypatch.setattr(env_guard, "_PS1_TWIN", str(twin))


def test_stands_down_by_tool(monkeypatch, tmp_path):
    _with_twin(monkeypatch, tmp_path, True)
    sd = env_guard.stands_down
    assert sd("Bash", {env_guard.FLAVOUR_VAR: "powershell"})
    assert not sd("PowerShell", {env_guard.FLAVOUR_VAR: "powershell"})
    assert not sd("Bash", {env_guard.FLAVOUR_VAR: "bash", "OS": "Windows_NT"})
    assert sd("PowerShell", {env_guard.FLAVOUR_VAR: "bash", "OS": "Windows_NT"})
    assert not sd("PowerShell", {env_guard.FLAVOUR_VAR: "bash"})
    assert not sd("PowerShell", {})


def test_bash_flavour_judges_a_powershell_call_off_windows(monkeypatch, capsys,
                                                           tmp_path):
    _fixture(tmp_path, ARMED)
    monkeypatch.delenv("OS", raising=False)
    assert run_main(monkeypatch, capsys, tmp_path, "PowerShell", "gci env:",
                    flavour="bash")[0] == "deny"


def test_bash_flavour_stands_down_for_powershell_on_windows(monkeypatch, capsys,
                                                            tmp_path):
    _fixture(tmp_path, ARMED)
    _with_twin(monkeypatch, tmp_path, True)
    monkeypatch.setenv("OS", "Windows_NT")
    assert run_main(monkeypatch, capsys, tmp_path, "PowerShell", "gci env:",
                    flavour="bash") == ("allow", "")
    assert run_main(monkeypatch, capsys, tmp_path, "Bash", "env",
                    flavour="bash")[0] == "deny"


def test_bash_flavour_judges_a_powershell_call_on_windows_with_no_twin(
        monkeypatch, capsys, tmp_path):
    _fixture(tmp_path, ARMED)
    _with_twin(monkeypatch, tmp_path, False)
    monkeypatch.setenv("OS", "Windows_NT")
    assert run_main(monkeypatch, capsys, tmp_path, "PowerShell", "gci env:",
                    flavour="bash")[0] == "deny"


# --- 6: no value reaches any output --------------------------------------------------

_NO_VALUE = [("Bash", "printenv FAKE_TOKEN"), ("Bash", "env"),
             ("Bash", "echo \"$FAKE_TOKEN\""), ("Bash", "eval \"$FAKE_TOKEN\""),
             ("PowerShell", "$env:FAKE_TOKEN"), ("PowerShell", "gci env:")]


@pytest.mark.parametrize("tool,command", _NO_VALUE)
def test_no_value_reaches_output_or_log(tmp_path, tool, command):
    """The marker is in the subprocess's (scrubbed) environment. Whatever the
    guard says, neither the value nor the command text reaches stdout,
    stderr or guard.log."""
    _fixture(tmp_path, ARMED)
    decision, reason, code, output = run_hook("python", tmp_path, tool, command)
    assert decision == "deny" and code == 0
    log = _log_text(tmp_path)
    assert MARKER not in output and MARKER not in log
    assert "FAKE_TOKEN" not in log
    rows = [row.split("\t") for row in log.splitlines()]
    assert rows and all(len(r) == 6 and r[5] == "-" for r in rows), rows
    assert "FAKE_TOKEN" not in reason


# --- the subprocess drivers: a parity sample -----------------------------------------

_PARITY = [("Bash", "env", "deny"), ("Bash", "printenv HOME", "allow"),
           ("Bash", "bash -c 'cat /proc/self/environ'", "deny"),
           ("Bash", "set -euo pipefail", "allow"),
           ("Bash", "eval \"$X\"", "deny"),
           ("PowerShell", "gci env:", "deny"),
           ("PowerShell", "$env:PATH", "allow"),
           ("PowerShell", "Write-Output $env:FAKE_API_KEY", "deny"),
           ("PowerShell", "[Environment]::GetEnvironmentVariables()", "deny")]


@pytest.mark.parametrize("tool,command,want", _PARITY)
def test_python_subprocess_parity(tmp_path, tool, command, want):
    _fixture(tmp_path, ARMED)
    decision, _, code, _ = run_hook("python", tmp_path, tool, command)
    assert (decision, code) == (want, 0)


@pytest.mark.parametrize("tool,command,want", _PARITY)
def test_bash_driver_parity(tmp_path, tool, command, want):
    _fixture(tmp_path, ARMED)
    decision, _, code, out = run_hook("bash", tmp_path, tool, command)
    assert (decision, code) == (want, 0), out


def _hooks_farm(tmp_path, with_twin):
    """Symlinks to every file beside env-guard.sh, plus, when asked, an empty
    `env-guard.ps1`: env_guard.py looks for a twin where it was started
    from, and the real directory holds none."""
    farm = tmp_path / ("hooks-twin" if with_twin else "hooks")
    farm.mkdir()
    for entry in os.listdir(_SCRIPTS):
        os.symlink(os.path.join(_SCRIPTS, entry), farm / entry)
    if with_twin:
        (farm / "env-guard.ps1").write_text("", encoding="utf-8")
    return str(farm / "env-guard.sh")


@needs_bash
@pytest.mark.skipif(os.name == "nt", reason="symlinks a POSIX hooks farm")
def test_bash_driver_stands_down_for_powershell_on_windows(tmp_path):
    _fixture(tmp_path, ARMED)
    script = _hooks_farm(tmp_path, True)
    ps_body = json.dumps({"tool_name": "PowerShell",
                          "tool_input": {"command": "gci env:"},
                          "cwd": str(tmp_path / "repo")}).encode("utf-8")
    bash_body = json.dumps({"tool_name": "Bash",
                            "tool_input": {"command": "env"},
                            "cwd": str(tmp_path / "repo")}).encode("utf-8")
    env = _scrubbed_env(tmp_path, {"OS": "Windows_NT"})
    ps = subprocess.run([_BASH, script], input=ps_body, capture_output=True,
                        env=env, cwd=str(tmp_path), timeout=180, check=False)
    sh = subprocess.run([_BASH, script], input=bash_body, capture_output=True,
                        env=env, cwd=str(tmp_path), timeout=180, check=False)
    assert (ps.returncode, _parse(ps.stdout.decode("utf-8"))[0]) == (0, "allow"), ps.stderr
    assert (sh.returncode, _parse(sh.stdout.decode("utf-8"))[0]) == (0, "deny"), sh.stderr


def test_bash_driver_judges_powershell_on_windows_with_no_twin(tmp_path):
    _fixture(tmp_path, ARMED)
    decision, _, code, out = run_hook("bash", tmp_path, "PowerShell", "gci env:",
                                      extra={"OS": "Windows_NT"})
    assert (decision, code) == ("deny", 0), out


def test_bash_driver_off_is_silent(tmp_path):
    _fixture(tmp_path, {"guards": {"envGuard": "off"}})
    assert run_hook("bash", tmp_path, "Bash", "env")[:3] == ("allow", "", 0)


_NO_PYTHON = {"PYTHONHOME": "/nonexistent-python-home"}


@needs_bash
@pytest.mark.parametrize("armed", [True, False], ids=["armed", "not-armed"])
def test_bash_wrapper_without_python(tmp_path, armed):
    """No usable python: armed fails closed (exit 2), unarmed stays out of the
    way."""
    _fixture(tmp_path, ARMED if armed else {"guards": {"envGuard": "off"}})
    _, _, code, out = run_hook("wrapper", tmp_path, "Bash", "env", extra=_NO_PYTHON)
    assert code == (2 if armed else 0), out
    assert MARKER not in out


# Review round 1: the crude readers judge every layer the way python would --
# an unrelated `envGuard` key cannot hide the guard's, a value on the next line
# is still read, and a file that exists but is not a JSON object is armed.
_FALLBACK_LAYERS = [
    ("decoy-off-before-block",
     '{"metadata": {"envGuard": "off"}, "guards": {"envGuard": "block"}}', True),
    ("value-on-next-line", '{"guards": {"envGuard":\n  "block"}}', True),
    ("malformed-json", "{ this is not json", True),
    ("not-an-object", '["envGuard", "off"]', True),
    ("explicit-null", '{"guards": {"envGuard": null}}', True),
    ("escaped-key", '{"guards": {"env\\u0047uard": "block"}}', True),
    ("guards-not-object", '{"guards": "off"}', True),
    ("empty-file", "", True),
    ("case-variant-decoy",
     '{"guards": {"EnvGuard": "off", "envGuard": "block"}}', True),
    ("decoy-off-only", '{"metadata": {"envGuard": "off"}}', False),
    ("malformed-object-without-the-key", '{"guards":{bad}}', True),
    ("value-with-a-comma", '{"guards": {"envGuard": "off,block"}}', True),
    ("nul-byte", '{"guards": {"envGuard": "off"}, "x": "a\x00b"}', True),
    ("bare-word-value", '{"x": nope, "guards": {"envGuard": "off"}}', True),
    ("trailing-comma", '{"guards": {"envGuard": "off"},}', True),
    ("comment", '{"guards": {"envGuard": "off"} /* x */}', True),
    ("url-is-not-a-comment",
     '{"notify": {"url": "https://example.invalid/x"}, "guards": {"envGuard": "off"}}',
     False),
    ("guards-off", '{"guards": {"envGuard": "off"}}', False),
    ("no-envGuard", '{"guards": {"forcePush": "block"}}', False),
]


def _raw_fixture(tmp_path, text):
    repo = _fixture(tmp_path)
    (repo / ".crew" / "config.json").write_text(text, encoding="utf-8")


@pytest.mark.parametrize("text, armed", [c[1:] for c in _FALLBACK_LAYERS],
                         ids=[c[0] for c in _FALLBACK_LAYERS])
def test_python_crude_reader_judges_the_layer(tmp_path, text, armed):
    path = tmp_path / "config.json"
    path.write_text(text, encoding="utf-8")
    assert env_guard._layer_text_armed(text) is armed  # pylint: disable=protected-access


_IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
needs_mode_bits = pytest.mark.skipif(
    _IS_ROOT or os.name == "nt",
    reason="mode bits do not refuse root, and are not Windows ACLs: the "
           "unsearchable-directory case cannot be built here")


def _unsearchable_layer(tmp_path):
    crew = _fixture(tmp_path) / ".crew"
    (crew / "config.json").write_text(json.dumps(ARMED), encoding="utf-8")
    crew.chmod(0)
    return crew


@needs_bash
@needs_mode_bits
def test_bash_wrapper_without_python_a_layer_it_cannot_look_at_is_armed(tmp_path):
    crew = _unsearchable_layer(tmp_path)
    try:
        _, _, code, out = run_hook("wrapper", tmp_path, "Bash", "env",
                                   extra=_NO_PYTHON)
    finally:
        crew.chmod(0o755)
    assert code == 2, out


@needs_bash
@pytest.mark.parametrize("text, armed", [c[1:] for c in _FALLBACK_LAYERS],
                         ids=[c[0] for c in _FALLBACK_LAYERS])
def test_bash_wrapper_without_python_judges_the_layer(tmp_path, text, armed):
    _raw_fixture(tmp_path, text)
    _, _, code, out = run_hook("wrapper", tmp_path, "Bash", "env", extra=_NO_PYTHON)
    assert code == (2 if armed else 0), out


@needs_bash
@pytest.mark.skipif(os.name == "nt", reason="builds a PATH of symlinks")
def test_bash_wrapper_without_python_or_grep_is_armed(tmp_path):
    """Security pass 2: with no grep the fallback's reads all fail, and a
    failed read must not be the answer "off"."""
    import shutil  # pylint: disable=import-outside-toplevel
    _fixture(tmp_path, ARMED)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("bash", "sh", "awk", "sed", "tr", "wc", "git", "dirname",
                 "basename", "cat", "head", "tail", "uname", "readlink",
                 "timeout", "sleep", "rm", "mktemp", "date"):
        found = shutil.which(tool)
        if found:
            (bindir / tool).symlink_to(found)
    _, _, code, out = run_hook("wrapper", tmp_path, "Bash", "env",
                               extra={"PATH": str(bindir)})
    assert code == 2, out


@needs_bash
def test_bash_wrapper_without_python_a_directory_is_armed(tmp_path):
    (_fixture(tmp_path) / ".crew" / "config.json").mkdir()
    _, _, code, out = run_hook("wrapper", tmp_path, "Bash", "env", extra=_NO_PYTHON)
    assert code == 2, out


# --- 9: registration -----------------------------------------------------------------


def test_registered_once_in_the_dispatcher_table_with_no_powershell_twin():
    """L-0727: hooks.json registers the PreToolUse launcher (bash, once) for Bash and
    PowerShell calls; crew_hook.TABLE holds the one env-guard row, with no twin (CLDDEV-334)."""
    import crew_hook  # pylint: disable=import-outside-toplevel
    with open(os.path.join(_ROOT, "hooks", "hooks.json"), encoding="utf-8") as fh:
        pre = json.load(fh)["hooks"]["PreToolUse"]
    launchers = [h for e in pre for h in e["hooks"]]
    assert len(launchers) == 1 and all("crew-hook" in h["command"] for h in launchers)  # one bash launcher since 1.3.60
    assert {e["matcher"] for e in pre} == {crew_hook.REGISTERED_MATCHER["PreToolUse"]}
    rows = [r for r in crew_hook.TABLE if r.script == "env-guard.sh"]
    assert len(rows) == 1
    assert (rows[0].event, rows[0].matcher, rows[0].twin, rows[0].timeout, rows[0].guard) == (
        "PreToolUse", "Bash|PowerShell", "", 15, True)


def test_a_deeply_nested_config_arms_instead_of_crashing():
    deep = "[" * 100000 + "]" * 100000

    assert env_guard._layer_text_armed('{"x":' + deep + "}") is True
