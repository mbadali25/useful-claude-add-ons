"""scope_guard and a program that builds a trust key or path from pieces, or writes by a further
writer (CLDDEV-314): what CLDDEV-254 (`test_scope_guard_trust_joined.py`) left out.

Every command here is text the guard judges: none is run, and no config is touched.
"""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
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
def _config_home(tmp_path, monkeypatch):
    """The conventional machine path, under a home that is not this machine's."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(tmp_path / ".claude" / "crew" / "config.json"))


def refusal(command, cwd, tool="Bash"):
    return scope_guard.trust_refusal(
        {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}) or ""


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
    "os-system-joined-verb": written("os.system('c' + 'p t ' + p)"),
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
    scope_guard.scope_data.built_writes(f"os.remove('\\ud800' + '\\x00' + chr({code}))", "Bash", [0])
    assert "could not" not in refusal(command, tmp_path, "PowerShell")


def test_the_further_reading_is_asked_only_about_what_every_other_rule_allows(monkeypatch, tmp_path):
    """It can only add a refusal: its answer is the last word on an allowed command and is not even
    asked about a refused one."""
    asked = []
    monkeypatch.setattr(scope_guard.scope_data, "built_refusal", lambda *_args: asked.append(1) or "further")
    assert "further" not in refusal("python3 verify_trust.py approve --root .", tmp_path) and not asked
    assert refusal("python3 build.py", tmp_path) == "further" and asked


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("piece", [
    "'a' + ", "' ", "'\\", "\\'", '"\\', "'''", '"""\\', "(", "[", "{", ")", "(a,", "a = 'b'\n", "a += a\n", "a+",
    "# '\n", "/*", "<#", "-c '", '-c "\\', "-e ", "'{}'.format(", "''.join([", "chr(1)+", "from os import ",
    "import os as a\n", ".replace(", "a.b", "`", "$a", "\\\n", " ", "1,", "[char]1+", "'%s' % "])
def test_a_long_program_is_folded_in_bounded_time(piece, tool):
    text = "node; os.remove('a' + 'b'); a = 'crew/config.json'\n" + piece * (100_000 // len(piece))
    units = cpu_units(lambda: scope_guard.scope_data.built_refusal(text, [text], tool, lambda _text: False), 12)[1]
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
    text = f"python3 - <<'EOF'\nos.remove(p)\nx \\\ny \\\r\nz `\nw\n{before}"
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
    units = cpu_units(lambda: refusal(command, tmp_path, tool), 40)[1]
    assert units < 40, units


def test_a_text_that_grows_and_many_ordinary_paths_are_allowed(tmp_path):
    options = "".join(f"out += '- option {n} is read from config.json in the app folder'\n" for n in range(40))
    assert refusal(stdin(f"out = ''\n{options}Path('README.md').write_text(out)"), tmp_path) == ""
    paths = "".join(f"open(os.path.join(root, 'services', 'service{n}', 'settings', 'config.json'), 'w').write(t)\n"
                    for n in range(250))
    assert refusal(stdin("root = 'repo'\n" + paths), tmp_path) == ""


# Each never returns: the first two inside one match, which nothing in its own process can interrupt.
_STUCK = "re.match(r'(a+)+$', 'a' * 80 + 'b')"
SLOW = {
    "a-scan": ("Bash", "scope_data.py", f"def built_writes(*_args):\n    return {_STUCK}\n"),
    "a-reading": ("PowerShell", "scope_guard.py", f"def _without_message_arguments(*_args):\n    return {_STUCK}\n"),
    "a-lookup": ("Bash", "scope_data.py", "def built_refusal(_written, _readings, _tool, names_config):\n"
                                          "    while True:\n        names_config('a/b')\n"),
}


@pytest.mark.wallclock
@pytest.mark.parametrize("step", SLOW)
def test_a_step_that_never_ends_is_a_refusal_through_the_dispatcher(step, tmp_path):
    """Whatever is slow in this pass, known or not, ends in a refusal: `crew_hook.py` runs a copy of the
    guard that hangs in one step, in a folder that no crew repo holds, on a command that is short."""
    plugin, folder = tmp_path / "crew", tmp_path / "work"
    folder.mkdir()
    shutil.copytree(os.path.dirname(os.path.dirname(os.path.dirname(scope_guard.__file__))), plugin,
                    ignore=shutil.ignore_patterns("tests", "_test", "__pycache__", "docs", "evals"))
    scripts = plugin / "hooks" / "scripts"
    tool, name, hang = SLOW[step]
    source = (scripts / name).read_text(encoding="utf-8")
    marker = '\n\nif __name__ == "__main__":\n'
    source = source.replace(marker, f"\n\n{hang}{marker}") if marker in source else f"{source}\n\n{hang}"
    (scripts / name).write_text(source, encoding="utf-8", newline="\n")
    data = {"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": str(folder), "session_id": "s",
            "tool_input": {"command": stdin("open('a' + 'b', 'w').write(t)")}}
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(folder), CLAUDE_PLUGIN_ROOT=str(plugin))
    started = time.monotonic()
    done = subprocess.run([sys.executable, str(scripts / "crew_hook.py"), "PreToolUse"],
                          input=json.dumps(data).encode(), capture_output=True, cwd=str(folder), timeout=60,
                          check=False, env=env)
    said = done.stderr.decode("utf-8", "replace")
    assert done.returncode == 2 and "it was still being judged after 9 s" in said, said
    assert time.monotonic() - started < 15


def test_a_text_given_to_started_programs_many_times_is_read_once(monkeypatch):
    read = []
    monkeypatch.setattr(scope_guard.scope_data, "_WRITING_COMMAND_RE",
                        type("Counted", (), {"search": staticmethod(read.append)}))
    scope_guard.scope_data.built_writes("a = 'x' + 'y'\nl = [a, a]\nrun(l, l, a)\nrun(l, a)\n", "Bash", [0])
    assert read == ["xy"]


def test_the_pass_works_nothing_out_for_a_command_that_the_hook_judges_itself(tmp_path):
    """`may_build` answers for both, so the pass cannot run where it could not be stopped."""
    def readings():
        raise AssertionError("a reading was worked out")
        yield  # pylint: disable=unreachable
    for command, tool in (("git status --short", "Bash"), ("Get-ChildItem 'a b'", "PowerShell")):
        assert not scope_guard._needs_child(  # pylint: disable=protected-access
            {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(tmp_path)})
        assert scope_guard.scope_data.built_refusal(command, readings(), tool, None) is None


@pytest.mark.parametrize("command, tool", [
    ("python3 -c \"open('a' + 'b', 'w')\"", "Bash"), ("python3 -c \"os.rem\\\nove(p)\"", "Bash"),
    ("node -e \"fs.rmSync('a' + 'b')\"", "Bash"), ("pwsh -c \"rm ('a' + 'b')\"", "Bash"),
    ("'x' > ('a' + 'b')", "PowerShell"), ("Set-Con`tent ('a' + 'b') x", "PowerShell"),
    ("Set-Con`\ntent ('a' + 'b') x", "PowerShell"), ("ri ('a' + 'b')", "PowerShell")])
def test_a_command_that_may_build_a_name_is_judged_where_it_can_be_stopped(command, tool):
    data = {"tool_name": tool, "tool_input": {"command": command}}
    assert scope_guard._needs_child(data)  # pylint: disable=protected-access


def test_text_built_past_the_work_limit_is_refused(tmp_path):
    grown = "os.remove(p)\na = 'x' * 1\na = '" + "x" * 500 + "'\n" + "q(a + '1')\n" * 12_000
    assert "ran out of its work limit" in refusal(stdin(grown), tmp_path)


def test_the_probe_home_is_not_this_machines(tmp_path):
    assert os.path.expanduser("~") == str(tmp_path)
