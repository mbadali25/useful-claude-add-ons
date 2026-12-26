"""scope_guard and a program that builds a trust key or path from pieces, or writes by a further
writer (CLDDEV-314): what CLDDEV-254 (`test_scope_guard_trust_joined.py`) left out.

Every command here is text the guard judges: none is run, and no config is touched.
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import types

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_built
import scope_data
import scope_fold
import scope_guard
from complexity import cpu_units

CONFIG = "verifyTrust.autoOwners"
STORE = "it writes the verify trust store"
_PATH = "os.path.expanduser('~') + '/.cla' + 'ude/cr' + 'ew/con' + 'fig.json'"
_STORE_PATH = "h + '/.claude/crew/ver' + 'ify-tr' + 'ust.json'"
_DUMP = "json.dump(c, open(sys.argv[1], 'w'))"


def stdin(body, program="python3 -"):
    return f"{program} <<'EOF'\n{body}\nEOF\n"


def keyed(key, before=""):
    """A Python program that sets the setting `key` spells and writes the file."""
    return stdin(f"import json, sys\n{before}c[{key}] = {{'x': 1}}\n{_DUMP}")


def written(line, path=_PATH):
    """A Python program that writes the machine config with `line`."""
    return stdin(f"import os\np = {path}\n{line}")


def node(body):
    return f'node -e "{body}"'


@pytest.fixture(autouse=True)
def _config_home(tmp_path, monkeypatch, request):
    """The conventional machine path, under a home that is not this machine's."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(tmp_path / ".claude" / "crew" / "config.json"))
    if re.search("refused|blocked|safe", request.node.name.partition("[")[0]):
        # What must be refused has to be by the first readings alone: the added one (CLDDEV-321) would hide a hole.
        monkeypatch.setattr(scope_fold, "further_refusal", lambda *_args: None)


def refusal(command, cwd, tool="Bash"):
    """What the guard says of the trust names: its own rules, then the further reading if it is asked."""
    data = {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}
    return (scope_guard.trust_refusal(data)
            or scope_built.may_build(command, tool) and scope_fold.refusal(data) or "")


BLOCKED = {
    # A comment between the pieces.
    "comment": keyed("('verify'  # one\n   'Trust')"),
    "comment-and-plus": keyed("('verify' +  # it's one\n   'Trust')"),
    "comment-lines": keyed("('verify'\n   # one\n   # two\n   + 'Trust')"),
    # Further writers of a path that is joined.
    "path-replace": written("Path(t).replace(p)"),
    "path-replace-direct": stdin(f"Path(t).replace({_PATH})"),
    "path-rename": written("Path(t).rename(p)"),
    "path-touch": written("Path(p).touch()"),
    "path-unlink": written("Path(p).unlink()"),
    "os-remove": written("os.remove(p)"),
    "os-unlink": written("os.unlink(p)"),
    "os-truncate": written("os.truncate(p, 0)"),
    "shutil-rmtree": written("shutil.rmtree(p)"),
    "from-import": written("from os import replace\nreplace(t, p)"),
    "from-import-as": written("from shutil import copyfile as c\nc(t, p)"),
    "from-import-lines": written("from os import (\n    path,\n    rename)\nrename(t, p)"),
    "from-import-star": written("from os import *\nreplace(t, p)"),
    "import-as": written("import os as o\no.replace(t, p)"),
    "subprocess-cp": written("subprocess.run(['cp', t, p])"),
    "subprocess-cp-path": written("subprocess.check_call(['/bin/cp', t, p])"),
    "subprocess-shell": written("subprocess.run('cat t > ' + p, shell=True)"),
    "from-subprocess": written("from subprocess import run\nrun(['cp', t, p])"),
    "os-system": written("os.system('cp t ' + p)"),
    "os-system-in-one-word": stdin("os.system('cp t ~/.claude/cr' + 'ew/config.json')"),
    # Names built from variables.
    "variables": keyed("a + b", "a = 'verify'\nb = 'Trust'\n"),
    "variables-on-one-line": keyed("a + b", "a = 'verify'; b = 'Trust'\n"),
    "variable-and-literal": keyed("a + 'Trust'", "a = 'verify'\n"),
    "variable-grown": keyed("a", "a = 'verify'\na += 'Trust'\n"),
    "variable-of-a-variable": keyed("d", "a = 'verify'\nd = a + 'Trust'\n"),
    "variable-annotated": keyed("a + b", "a: str = 'verify'\nb: str = 'Trust'\n"),
    "f-string": keyed("f'{a}{b}'", "a = 'verify'\nb = 'Trust'\n"),
    "format": keyed("'{}{}'.format('verify', 'Trust')"),
    "format-numbered": keyed("'{1}{0}'.format('Trust', 'verify')"),
    "percent": keyed("'%s%s' % ('verify', 'Trust')"),
    "variable-mode": stdin("m = 'w'\nk = 'verify' + 'Trust'\njson.dump({k: 1}, open(f, m))"),
    # `join()` and paths by their parts.
    "join": keyed("''.join(['verify', 'Trust'])"),
    "join-tuple": keyed("''.join(('verify', 'Trust'))"),
    "join-of-a-variable": keyed("''.join(a)", "a = ['verify', 'Trust']\n"),
    "join-by-a-variable": keyed("s.join(['verify', 'Trust'])", "s = ''\n"),
    "join-over-lines": keyed("''.join([\n    'verify',\n    'Trust',\n])"),
    "path-join": written("open(p, 'w').write(x)", "os.path.join(h, '.claude', 'crew', 'config.json')"),
    "path-join-pieces": written("open(p, 'w').write(x)",
                                "os.path.join(os.path.expanduser('~'), '.cla' + 'ude', 'crew', 'con' + 'fig.json')"),
    "path-join-variables": stdin("d = os.path.join(h, '.claude', 'crew')\np = os.path.join(d, 'config.json')\n"
                                 "open(p, 'w').write(x)"),
    "path-join-imported": written("open(p, 'w').write(x)", "join(h, '.claude', 'crew', 'config.json')"),
    "path-slashes": written("p.write_text(x)", "Path.home() / '.claude' / 'crew' / 'config.json'"),
    "path-arguments": written("p.write_text(x)", "Path(h, '.claude', 'crew', 'config.json')"),
    "path-joinpath": written("p.write_text(x)", "Path.home().joinpath('.claude', 'crew', 'config.json')"),
    # Character codes.
    "chr": keyed("'verif' + chr(121) + chr(0x54) + 'rust'"),
    "chr-map": keyed("''.join(map(chr, [118, 101, 114, 105, 102, 121, 84, 114, 117, 115, 116]))"),
    "chr-loop": keyed("''.join(chr(n) for n in [118, 101, 114, 105, 102, 121, 84, 114, 117, 115, 116])"),
    "bytes": keyed("bytes([118, 101, 114, 105, 102, 121, 84, 114, 117, 115, 116]).decode()"),
    "hex-escapes": keyed(r"'\x76erify\u0054rust'"),
    # The store.
    "store-remove": written("os.remove(p)", _STORE_PATH),
    "store-path-join": written("open(p, 'w').write(x)",
                               "os.path.join(h, '.claude', 'crew', 'verify-' + 'trust.json')"),
    # Other ways to hand Python the program.
    "one-liner": "python3 -c \"import os; os.remove(h + '/.claude/cr' + 'ew/config.json')\"",
    "one-liner-single-quotes": "python3 -c 'import os; os.remove(h + \"/.claude/cr\" + \"ew/config.json\")'",
    "one-liner-escaped": 'python3 -c "import os; os.remove(h + \\"/.claude/cr\\" + \\"ew/config.json\\")"',
    "one-liner-lines": "python3 -c '\nimport os\na = \"verify\"\nb = \"Trust\"\nc[a + b] = 1\nos.replace(t, f)\n'",
    "one-liner-in-bash":
        "bash -c \"python3 -c 'import os; os.remove(h + \\\"/.claude/cr\\\" + \\\"ew/config.json\\\")'\"",
    "saved-script": f"cat > /tmp/w.py <<'EOF'\np = {_PATH}\nos.remove(p)\nEOF\npython3 /tmp/w.py\n",
    "after-an-apostrophe": "# don't stop\n" + written("os.remove(p)"),
    "after-a-cd": "cd ~/.claude/crew && python3 -c \"import os; os.remove('con' + 'fig.json')\"",
    # Node.
    "node-plus": node("fs.writeFileSync(h + '/.claude/cr' + 'ew/config.json', x)"),
    "node-key": node("c['verify' + 'Trust'] = 1; fs.writeFileSync(f, JSON.stringify(c))"),
    "node-array-join": node("c[['verify', 'Trust'].join('')] = 1; fs.writeFileSync(f, x)"),
    "node-concat": node("c['verify'.concat('Trust')] = 1; fs.writeFileSync(f, x)"),
    "node-path-join": node("fs.writeFileSync(path.join(os.homedir(), '.claude', 'crew', 'config.json'), x)"),
    "node-char-codes": node("c['verif' + String.fromCharCode(121, 84) + 'rust'] = 1; fs.writeFileSync(f, x)"),
    "node-template": stdin("const a = 'verify', b = 'Trust';\nc[`${a}${b}`] = 1;\nfs.writeFileSync(f, x)", "node -"),
    "node-comment": stdin("c['verify' + // it's one\n  'Trust'] = 1;\nfs.writeFileSync(f, x)", "node -"),
    "node-block-comment": stdin("c['verify' /* one */ + 'Trust'] = 1;\nfs.writeFileSync(f, x)", "node -"),
    "node-next-line": stdin("const k = 'verify'\n  + 'Trust'\nfs.renameSync(f, k)", "node -"),
    "node-exec": node("child_process.execSync('cp t ' + h + '/.claude/cr' + 'ew/config.json')"),
    # PowerShell, started from Bash.
    "pwsh-from-bash": "pwsh -c 'Set-Content ($HOME + \"/.claude/cr\" + \"ew/config.json\") $x'",
}


@pytest.mark.parametrize("name", BLOCKED)
def test_a_built_key_or_path_is_refused(name, tmp_path):
    assert (STORE if name.startswith("store-") else CONFIG) in refusal(BLOCKED[name], tmp_path)


POWERSHELL = {
    "plus": "Set-Content -Path ($HOME + '/.claude/cr' + 'ew/config.json') -Value $x",
    "key": "$c | Add-Member ('verify' + 'Trust') $v; $c | ConvertTo-Json | Set-Content $f",
    "variables": "$a = 'verify'; $b = 'Trust'; $c.($a + $b) = 1; $c | ConvertTo-Json | Out-File $f",
    "expanded-string": "$a = 'verify'\n$b = 'Trust'\n$k = \"$a$b\"\n[IO.File]::WriteAllText($f, $k)",
    "join-operator": "$k = 'verify', 'Trust' -join ''; Set-Content $f $k",
    "join-prefix": "$k = -join ('verify', 'Trust'); Set-Content $f $k",
    "join-array": "$k = @('verify', 'Trust') -join ''; Set-Content $f $k",
    "format-operator": "$k = '{0}{1}' -f 'verify', 'Trust'; Set-Content $f $k",
    "char": "$k = 'verif' + [char]121 + [char]0x54 + 'rust'; Set-Content $f $k",
    "char-array": "$k = [char[]](118,101,114,105,102,121,84,114,117,115,116) -join ''; Set-Content $f $k",
    "join-path": "Remove-Item (Join-Path $HOME '.claude' 'crew' 'config.json')",
    "join-path-nested": "Copy-Item $t (Join-Path (Join-Path $HOME '.claude') 'crew/config.json')",
    "path-combine": "[IO.File]::Delete([IO.Path]::Combine($HOME, '.claude', 'crew', 'config.json'))",
    "alias": "del ($HOME + '/.claude/cr' + 'ew/config.json')",
    "redirect": "$x > ($HOME + '/.claude/cr' + 'ew/config.json')",
    "continued": "$k = 'verify' + `\n  'Trust'; Set-Content $f $k",
    "windows-separators": "Remove-Item ($HOME + '\\.claude\\' + 'crew\\config.json')",
    "block-comment": "$k = 'verify' <# it's one #> + 'Trust'; Set-Content $f $k",
    "python": "python -c \"import os; os.remove(h + '/.claude/cr' + 'ew/config.json')\"",
    "python-doubled-quotes": "python -c 'import os; os.remove(h + ''/.claude/cr'' + ''ew/config.json'')'",
}


@pytest.mark.parametrize("name", POWERSHELL)
def test_a_name_built_in_powershell_is_refused(name, tmp_path):
    assert CONFIG in refusal(POWERSHELL[name], tmp_path, "PowerShell")


_REAL = "os.path.join(h, '.claude', 'crew', 'config.json')"
ALLOWED = {
    # It builds the path or the key and only reads.
    "reads-path-join": stdin(f"c = json.load(open({_REAL}))\nprint(c.get('a'), c.get('w'))"),
    "reads-path-slashes": stdin("p = Path.home() / '.claude' / 'crew' / 'config.json'\nprint(p.read_text())"),
    "reads-key": stdin("print(json.load(open(f))['verify' + 'Trust'])"),
    "reads-and-replaces-text": stdin(f"t = open({_REAL}).read()\nprint(t.replace('a', 'b').strip())"),
    "reads-by-a-subprocess": stdin(f"p = {_REAL}\nsubprocess.run(['cat', p])"),
    "reads-through-stdout": stdin(f"sys.stdout.write(open({_REAL}).read())"),
    "node-reads": node(f"console.log(fs.readFileSync({_REAL.replace('os.path', 'path')}, 'utf8'))"),
    # It writes and builds something else.
    "another-config": stdin("p = os.path.join(root, 'app', 'config.json')\nopen(p, 'w').write('{' + '}')"),
    "another-config-by-parts": stdin("(Path(root) / 'conf' / 'config.json').write_text(json.dumps(c))"),
    "repo-config": stdin("p = Path(root) / '.crew' / 'config.json'\np.write_text(json.dumps(c))"),
    "backup": stdin("os.replace(t, os.path.join(h, '.claude', 'crew', 'config.json.bak'))"),
    "verify-map": stdin("d = json.load(open('.crew/verify.json'))\nopen('.crew/' + 'verify.json', 'w').write(s)"),
    "separate-words": stdin("open('n.txt', 'w').write(' '.join(['verify', 'Trust']))"),
    "separate-statements": stdin("a = 'verify'\n'Trust'\nos.remove(t)"),
    "separate-arguments": stdin("f('verify', 'Trust')\nos.remove(t)"),
    "separate-items": stdin("x = ['verify', 'Trust']\nos.remove(t)"),
    "a-variable-set-again": stdin("a = 'verify'\na = other()\nprint(a + 'Trust')\nos.remove(t)"),
    "a-variable-not-set": stdin("print(a + 'Trust', 'verify' + b)\nos.remove(t)"),
    "division": stdin("n = total / 2\nopen('n.txt', 'w').write(str(n))"),
    "numbers": stdin("x = [118, 101, 114]\nopen('n.txt', 'w').write(str(sum(x)))"),
    "commented-out": stdin("# os.remove('verify' + 'Trust')\nprint(1)"),
    "saved-and-not-run": "cat > probe.py <<'EOF'\nk = 'verify' + 'Trust'\nos.remove(k)\nEOF\nls\n",
    # Everyday commands.
    "commit": "git add -A && git commit -m \"fix: don't join 'a' + 'b'\" && git push -u origin fix/x",
    "pytest": "python3 -m pytest plugin/crew/tests/test_scope_guard.py -q -k 'a or b'",
    "loop": "for f in *.md; do sed -i 's/a/b/' \"$f\"; done; rm -rf build && cp -r out/ dist/",
    "sed-script": "sed -e 's/config.json/x/' -e \"s/crew/y/\" a.txt",
    "curl": "curl -s https://example.com/a//b -o out.json && jq '.a + .b' out.json",
    "node-build": node("const p = require('path').join('dist', 'config.json'); fs.writeFileSync(p, '{' + '}')"),
}


@pytest.mark.parametrize("name", ALLOWED)
def test_a_program_that_builds_nothing_protected_or_only_reads_is_allowed(name, tmp_path):
    assert refusal(ALLOWED[name], tmp_path) == ""
    data = {"tool_name": "Bash", "tool_input": {"command": ALLOWED[name]}, "cwd": str(tmp_path)}
    assert scope_fold.refusal(data) is None     # also where it is not asked


POWERSHELL_ALLOWED = {
    "reads": "Get-Content (Join-Path $HOME '.claude' 'crew' 'config.json') | ConvertFrom-Json",
    "reads-with-errors-hidden": "Get-Content (Join-Path $HOME '.claude' 'crew' 'config.json') 2>$null",
    "another-file": "Set-Content (Join-Path $PWD 'out' 'config.json') ('{' + '}')",
    "separate-words": "Set-Content $f ('verify', 'Trust' -join ' ')",
}


@pytest.mark.parametrize("name", POWERSHELL_ALLOWED)
def test_powershell_that_builds_nothing_protected_or_only_reads_is_allowed(name, tmp_path):
    assert refusal(POWERSHELL_ALLOWED[name], tmp_path, "PowerShell") == ""


@pytest.mark.parametrize("code", ["007", "0", "0x110000", "0xD800", "9" * 5000],
                         ids=["octal", "nul", "past", "half", "long"])
def test_a_code_that_is_no_character_raises_nothing(code, tmp_path):
    command = f"Set-Content $f ([char]{code} + 'crew/config.json')"
    scope_fold.built_writes(f"os.remove('\\ud800' + '\\x00' + chr({code}))", "Bash", [0])
    assert "could not" not in refusal(command, tmp_path, "PowerShell")


def judged(monkeypatch, command, cwd, tool="Bash", flags=()):
    """`scope_guard.main()` as the hook runs it."""
    raw = json.dumps({"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}).encode()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    monkeypatch.setattr(sys, "argv", ["scope_guard.py", *flags])
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(cwd))
    return scope_guard.main()


_BUILDS = "python3 -c \"open('con' + 'fig.json', 'w')\""


@pytest.mark.parametrize("command", [
    "python3 verify_trust.py approve --root .", "echo x > ~/.claude/crew/verify-trust.json",
    "cp t ~/.claude/crew/config.json", "python3 -c \"c['verify' 'Trust'] = 1; open('f', 'w').write(c)\""])
def test_what_the_guards_own_rules_refuse_never_starts_the_further_reading(command, monkeypatch, tmp_path):
    monkeypatch.setattr(scope_built.subprocess, "run", lambda *_a, **_k: pytest.fail("a process was started"))
    assert scope_built.may_build(f"{command} && {_BUILDS}", "Bash")
    assert judged(monkeypatch, f"{command} && {_BUILDS}", tmp_path) == 2


def test_an_allowed_command_is_asked_about_once_and_not_by_the_judge_of_a_long_one(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(scope_built, "after", lambda data: asked.append(data) or 2)
    assert judged(monkeypatch, _BUILDS, tmp_path) == 2 and len(asked) == 1
    flag = scope_guard._JUDGE_FLAG  # pylint: disable=protected-access
    assert judged(monkeypatch, _BUILDS, tmp_path, flags=[flag]) == 0
    monkeypatch.setattr(scope_guard, "_judge_in_child", lambda data: 0)
    assert judged(monkeypatch, "#" * 5_000 + "\n" + _BUILDS, tmp_path) == 2 and len(asked) == 2


@pytest.mark.parametrize("outcome", [subprocess.CompletedProcess([], 1, b"", b""), OSError("no"),
                                     subprocess.CompletedProcess([], 2, b"", b"can't open file"),
                                     subprocess.TimeoutExpired("x", 1)])
def test_a_further_reading_without_a_decision_is_a_refusal(outcome, monkeypatch, tmp_path, capsys):
    def run(*_args, **_kwargs):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    monkeypatch.setattr(scope_built.subprocess, "run", run)
    assert judged(monkeypatch, _BUILDS, tmp_path) == 2
    assert "a command the guard cannot judge is refused" in capsys.readouterr().err


def test_any_error_around_the_further_reading_is_a_refusal(monkeypatch, tmp_path, capsys):
    def run(*_args, **_kwargs):
        raise ValueError("no")
    monkeypatch.setattr(scope_built, "subprocess", types.SimpleNamespace(
        run=run, TimeoutExpired=subprocess.TimeoutExpired))
    now = time.time()   # stopped, so the time left never runs out before the process is started
    monkeypatch.setattr(scope_built, "time", types.SimpleNamespace(monotonic=lambda: 0.0, time=lambda: now))
    monkeypatch.setattr(scope_built, "_STARTED", now)
    monkeypatch.delenv(scope_built.END_VARIABLE, raising=False)
    assert judged(monkeypatch, _BUILDS, tmp_path) == 2
    assert "did not start (ValueError)" in capsys.readouterr().err


def test_the_time_left_is_counted_from_the_hooks_start(monkeypatch, tmp_path, capsys):
    now = time.time()
    monkeypatch.setattr(scope_built, "_STARTED", now)
    for end, least, most in ((8, 3, 4), (3, -2, 0), (10_000, 8, 9), (None, 8, 9)):
        monkeypatch.delenv(scope_built.END_VARIABLE, raising=False)
        if end is not None:
            monkeypatch.setenv(scope_built.END_VARIABLE, str(int((now + end) * 1000)))
        assert least < scope_built.seconds_left() <= most, end
    monkeypatch.setenv(scope_built.END_VARIABLE, str(int(now * 1000)))
    assert judged(monkeypatch, _BUILDS, tmp_path) == 2 and "no time left" in capsys.readouterr().err


@pytest.mark.parametrize("command, tool", [
    ("git commit -m \"fix(crew): run the config.json check (run(1)) and 'a' + 'b'\"", "Bash"),
    ("python3 -c \"print(open('a.txt').read())\"", "Bash"),
    ("python3 -c \"print(open('.crew/verify.json').read())\"", "Bash"),
    ("python3 -c \"import subprocess; subprocess.run(['git', 'status', 'crew'])\"", "Bash"),
    ("python3 plugin/crew/tests/sabotage.py --only x | tail -3", "Bash"),
    ("python3 -c \"open('n.txt', 'w').write('a' + 'b')\"", "Bash"),
    ("gh pr view 1 --json title -q '.title' && rm -r crew/out", "Bash"),
    ("Get-Content plugin/crew/README.md | Select-Object -First 3", "PowerShell")])
def test_an_ordinary_command_starts_no_process(command, tool):
    assert not scope_built.may_build(command, tool)


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("piece", [
    "'a' + ", "' ", "'\\", "\\'", '"\\', "'''", '"""\\', "(", "[", "{", ")", "(a,", "a = 'b'\n", "a += a\n", "a+",
    "# '\n", "/*", "<#", "-c '", '-c "\\', "-e ", "'{}'.format(", "''.join([", "chr(1)+", "from os import ",
    "import os as a\n", ".replace(", "a.b", "`", "$a", "\\\n", " ", "1,", "[char]1+", "'%s' % "])
def test_a_long_program_is_folded_in_bounded_time(piece, tool):
    text = "node; os.remove('a' + 'b'); a = 'crew/config.json'\n" + piece * (100_000 // len(piece))
    units = cpu_units(lambda: scope_fold.built_refusal([text], tool, lambda _text: False), 12)[1]
    assert units < 12, units


_ONE_CHAR = [chr(0x4E00 + n) for n in range(200)]
_ROOTS = " ".join("/" + char for char in _ONE_CHAR[:160]) + " config.json5 "
# What stands before, and what is repeated up to the limit: each builds long names that hold many paths.
COSTLY = {
    "words": (f"a='{_ROOTS}'\n", "b=a+'/%d'\n"),
    "deep": (f"a='/{'/'.join(_ONE_CHAR)}/config.json5'\n", "b=a+'/%d'\n"),
    "many-roots": (f"a='{' '.join('/a/b/c/d/' + char for char in _ONE_CHAR[:45])} config.json5'\n", "b=a+'%d'\n"),
    "changes-of-directory": (f"a='{'cd /a;' * 60}/config.json5'\n", "b=a+'/%d'\n"),
    "parents": (f"a='{'../' * 150}config.json5'\n", "b=a+'/%d'\n"),
    "list": (f"a='{_ROOTS}'\nl=[{'a,' * 256}]\n", "q(''.join(l)+'%d')\n"),
    "f-string": (f"a='{_ROOTS}'\n", "q(f'{a}{a}{a}{a}%d')\n"),
    "format": (f"a='{_ROOTS}'\n", "q('{}{}{}'.format(a,a,'%d'))\n"),
    "grown": ("a='/a config.json5 '\n", "a+=a+'%d'\n"),
    "paths": ("", "q(h+'/%d/config.json5')\n"),
    "programs": ("", "python -c 'q(\"/%d/config.\"+\"json5\")'\n"),
    # One long list given to a call many times (review 2).
    "started": (f"a='p'+'{'x' * 500}'\nl=[{'a,' * 256}]\nrun(", "l,"),
    "started-blank": (f"a='p'+'{' ' * 500}'\nl=[{'a,' * 256}]\nrun(", "l,"),
}


def costly(name, size):
    """A command of `size` characters that reads four ways (`scope_guard._joined`)."""
    before, piece = COSTLY[name]
    text = f"python3 - <<'EOF'\nos.remove(p)\n'crew'\nx \\\ny \\\r\nz `\nw\n{before}"
    number = 0
    while len(text) + len(piece) + 8 < size:
        text += piece.replace("%d", str(number))
        number += 1
    return text + "EOF\n"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("name", COSTLY)
def test_the_whole_trust_check_takes_a_part_of_the_time_its_process_has(name, tool, tmp_path):
    """What bounds it is `_JUDGE_SECONDS`; this keeps a harmless command clear of that refusal."""
    command = costly(name, scope_guard._INLINE_LIMIT)  # pylint: disable=protected-access
    assert len(dict.fromkeys(scope_guard._joined(command))) == 4  # pylint: disable=protected-access
    assert scope_built.may_build(command, tool)
    units = cpu_units(lambda: refusal(command, tmp_path, tool), 40)[1]
    assert units < 40, units


def test_a_text_that_grows_and_many_ordinary_paths_are_allowed(tmp_path):
    options = "".join(f"out += '- option {n} is read from config.json in the app folder'\n" for n in range(40))
    assert refusal(stdin(f"out = ''\n{options}Path('README.md').write_text(out)"), tmp_path) == ""
    paths = "".join(f"open(os.path.join(root, 'services', 'service{n}', 'settings', 'config.json'), 'w').write(t)\n"
                    for n in range(250))
    assert refusal(stdin("root = 'repo'\n" + paths), tmp_path) == ""


# Each never returns: the first two inside one match, which nothing in its own process can interrupt.
# Then the seconds that every start of the guard takes, as on a busy machine.
_STUCK = "re.match(r'(a+)+$', 'a' * 80 + 'b')"
SLOW = {
    "a-scan": ("Bash", 0, "scope_fold.py", f"def built_writes(*_args):\n    return {_STUCK}\n"),
    "a-reading": ("PowerShell", 0, "scope_fold.py", f"def refusal(_data):\n    return {_STUCK}\n"),
    "a-lookup": ("Bash", 0, "scope_fold.py", "def built_refusal(_readings, _tool, names_config):\n"
                                             "    while True:\n        names_config('a/b')\n"),
    "a-slow-start": ("Bash", 7, "scope_fold.py", f"def built_writes(*_args):\n    return {_STUCK}\n"),
}


def through_the_dispatcher(tmp_path, command, tool, starts, name, added):
    """`crew_hook.py` of a copied plugin, in a folder that no crew repo holds. `added` ends the script
    `name`, and each start of the guard takes `starts` seconds more. Gives the exit code and stderr."""
    plugin, folder = tmp_path / "crew", tmp_path / "work"
    folder.mkdir()
    shutil.copytree(os.path.dirname(os.path.dirname(os.path.dirname(scope_guard.__file__))), plugin,
                    ignore=shutil.ignore_patterns("tests", "_test", "__pycache__", "docs", "evals"))
    scripts = plugin / "hooks" / "scripts"
    marker = '\n\nif __name__ == "__main__":\n'
    source = (scripts / name).read_text(encoding="utf-8")
    assert marker in source
    (scripts / name).write_text(source.replace(marker, f"\n\n{added}{marker}"), encoding="utf-8", newline="\n")
    guard = (scripts / "scope_guard.py").read_text(encoding="utf-8")
    (scripts / "scope_guard.py").write_text(f"import time\ntime.sleep({starts})\n{guard}", encoding="utf-8",
                                            newline="\n")
    data = {"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": str(folder), "session_id": "s",
            "tool_input": {"command": command}}
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(folder), CLAUDE_PLUGIN_ROOT=str(plugin))
    done = subprocess.run([sys.executable, str(scripts / "crew_hook.py"), "PreToolUse"],
                          input=json.dumps(data).encode(), capture_output=True, cwd=str(folder), timeout=60,
                          check=False, env=env)
    return done.returncode, done.stderr.decode("utf-8", "replace")


@pytest.mark.wallclock
@pytest.mark.parametrize("step", SLOW)
def test_a_step_that_never_ends_is_a_refusal_through_the_dispatcher(step, tmp_path):
    """Whatever is slow in this pass, known or not, ends in a refusal while the hook still has time,
    also when the guard was slow to start."""
    code, said = through_the_dispatcher(tmp_path, stdin("open('crew' + 'b', 'w').write(t)"), *SLOW[step])
    assert code == 2 and "were still being read after" in said, said


@pytest.mark.wallclock
def test_a_refusal_of_the_guards_own_waits_for_no_other_process(tmp_path):
    """The guard starts 9 s late, so a second start would not fit the hook's 15 s."""
    code, said = through_the_dispatcher(tmp_path, f"python3 verify_trust.py approve --root . && {_BUILDS}", "Bash", 9,
                                        "scope_fold.py", "raise SystemExit(0)\n")
    assert code == 2 and "Trust is given by the owner in a terminal" in said, said


@pytest.mark.parametrize("command, tool", [
    ("python3 -c \"open('crew' + 'b', 'w')\"", "Bash"), ("python3 -c \"os.rem\\\nove('crew' + p)\"", "Bash"),
    ("node -e \"fs.rmSync('crew' + 'b')\"", "Bash"), ("pwsh -c \"rm ('crew' + 'b')\"", "Bash"),
    ("'x' > ('crew' + 'b')", "PowerShell"), ("Set-Con`tent ('crew' + 'b') x", "PowerShell"),
    ("Set-Con`\ntent ('crew' + 'b') x", "PowerShell"), ("ri ('crew' + 'b')", "PowerShell")])
def test_a_command_that_may_build_a_name_is_asked_about(command, tool):
    assert scope_built.may_build(command, tool)


def test_a_text_given_to_started_programs_many_times_is_read_once(monkeypatch):
    read = []
    monkeypatch.setattr(scope_fold, "_WRITING_COMMAND_RE",
                        type("Counted", (), {"search": staticmethod(read.append)}))
    scope_fold.built_writes("a = 'x' + 'y'\nl = [a, a]\nrun(l, l, a)\nrun(l, a)\n", "Bash", [0])
    assert read == ["xy"]


@pytest.mark.parametrize("piece", ["a", " ", "'", "python -c ", ".replace(", "Path(", "from os ", "'w", "open(",
                                   "run (", "crew cp ", "<<", "> ", ";  ", "-", "\\\n", "`\n", ",", "exec", "copy"])
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_the_question_asked_of_every_command_is_quick(piece, tool):
    text = "python - <<x crew " + piece * (200_000 // len(piece))
    units = cpu_units(lambda: scope_built.may_build(text, tool), 4)[1]
    assert units < 4, units


def test_text_built_past_the_work_limit_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(scope_data, "_READING_SECONDS", 120.0)  # the work limit itself, not the time limit
    grown = "os.remove('crew')\na = 'x' * 1\na = '" + "x" * 500 + "'\n" + "q(a + '1')\n" * 12_000
    assert "ran out of its work limit" in refusal(stdin(grown), tmp_path)


def test_the_probe_home_is_not_this_machines(tmp_path):
    assert os.path.expanduser("~") == str(tmp_path)
