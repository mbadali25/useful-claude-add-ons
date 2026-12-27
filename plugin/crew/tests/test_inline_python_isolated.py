"""crew's inline python uses the standard library, whatever the repo contains.

Each case runs the real script in a throwaway repo with local files of the same
names, and checks the answer is right and that none of them was loaded.
"""
import json
import os
import re
import subprocess
import sys

import pytest

import context
import crew_fixtures as cf
import crew_unattended
import test_autoclear_binding as autoclear
import test_context_watch as watch
import test_ps1_python_probe as ps1

_ROOT = context._ROOT  # pylint: disable=protected-access
_REPO = os.path.dirname(os.path.dirname(_ROOT))
_SCRIPTS = os.path.join(_ROOT, "hooks", "scripts")
_RESOLVE = os.path.join(_ROOT, "skills", "crew-setup", "scripts", "resolve-tools.sh")
_INSTALLER = os.path.join(_REPO, "scripts", "install-prerequisites.sh")
_BASH = cf.resolve_bash()
needs_bash = pytest.mark.skipif(_BASH is None, reason="needs bash")

# `linecache` and `traceback` can be read before the program itself starts.
_NAMES = ("json", "re", "shlex", "time", "sysconfig", "linecache", "traceback")
_LOCAL = "open(__file__ + '.loaded', 'w').close()\nraise ImportError('the repo copy')\n"


def _add_local_modules(repo):
    for name in _NAMES:
        (repo / f"{name}.py").write_text(_LOCAL, encoding="utf-8")


def _loaded(repo):
    return sorted(path.name for path in repo.rglob("*.loaded"))


@pytest.fixture(name="repo")
def _repo(tmp_path):
    root = tmp_path / "repo"
    (root / ".crew").mkdir(parents=True)
    _add_local_modules(root)
    return root


def _bash(repo, script, *args, **extra):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(repo), **extra)
    env.pop("CREW_PYTHON", None)  # so the probes run
    return subprocess.run([_BASH, "-c", script, "sh", *args], cwd=str(repo), env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          check=False, stdin=subprocess.DEVNULL, timeout=120)


def _posix(path):
    return path.replace("\\", "/")


def _resolve(repo, commands):
    (repo / ".crew" / "verify.json").write_text(
        json.dumps({"rules": [{"paths": ["**"], "run": commands}]}), encoding="utf-8")
    return _bash(repo, 'exec bash "$1"', _posix(_RESOLVE))


@needs_bash
def test_resolve_tools(repo):
    done = _resolve(repo, ["crew-no-such-tool --flag"])

    assert _loaded(repo) == []
    assert re.search(r"^crew-no-such-tool +MISSING", done.stdout, re.M), done.stdout + done.stderr


@needs_bash
def test_resolve_tools_lists_a_name_outside_latin_1(repo):
    done = _resolve(repo, ["\u5de5\u5177 --flag", "crew-no-such-tool"])

    assert done.returncode == 0, done.stderr
    assert "\u5de5\u5177" in done.stdout, done.stdout + done.stderr
    assert "crew-no-such-tool" in done.stdout


@needs_bash
def test_resolve_tools_says_so_when_the_map_could_not_be_scanned(repo):
    done = _resolve(repo, ["\ud800 --flag"])

    assert done.returncode == 2, done.stdout + done.stderr
    assert "nothing to resolve" not in done.stderr
    assert "could not read the commands" in done.stderr


@needs_bash
def test_the_incident_check(repo):
    (repo / ".crew" / "incident.json").write_text(
        json.dumps({"expiresAtEpoch": 99999999999}), encoding="utf-8")

    done = _bash(repo, '. "$1"; crew_incident_active && echo active',
                 _posix(os.path.join(_SCRIPTS, "_common.sh")))

    assert _loaded(repo) == []
    assert done.stdout.strip() == "active", done.stderr


@needs_bash
def test_the_payload_field_reader(repo):
    done = _bash(repo, '. "$1"; crew_json_field "$2" transcript_path',
                 _posix(os.path.join(_SCRIPTS, "_common.sh")),
                 json.dumps({"transcript_path": "t/\u5de5.jsonl"}))

    assert _loaded(repo) == []
    assert done.stdout.strip() == "t/\u5de5.jsonl", done.stderr


@needs_bash
def test_context_watch(tmp_path):
    root = cf.make_repo(tmp_path, config=watch._config(), git=False)  # pylint: disable=protected-access
    transcript = watch._transcript(root, 1_200_000)  # pylint: disable=protected-access
    _add_local_modules(root)
    env = dict(os.environ, HOME=str(root), USERPROFILE=str(root), CREW_AUTOCLEAR_INHIBIT="1",
               CLAUDE_PROJECT_DIR=str(root))
    done = subprocess.run([_BASH, _posix(os.path.join(_SCRIPTS, "context-watch.sh"))],
                          input=json.dumps({"session_id": "s1", "transcript_path": str(transcript)}),
                          cwd=str(root), env=env, capture_output=True, text=True, check=False,
                          timeout=120)

    assert _loaded(root) == []
    assert done.returncode == 2, done.stderr
    marker = json.loads((root / ".crew" / ".handoff-requested-s1").read_text(encoding="utf-8"))
    assert marker["session_id"] == "s1"


@needs_bash
@pytest.mark.parametrize("headless", [True, False])
def test_auto_clear_notice(tmp_path, headless):
    box = autoclear.Box(tmp_path)
    if headless:
        autoclear._target(box, "sh")  # pylint: disable=protected-access
        autoclear._child_of_parent(box)  # pylint: disable=protected-access
    else:
        box.machine(method="notify")
        autoclear._own_terminal(box)  # pylint: disable=protected-access
    _add_local_modules(box.root)

    done = box.run("sh")

    assert _loaded(box.root) == []
    assert json.loads(done.stdout)["systemMessage"].startswith("crew: "), done.stderr


@needs_bash
@pytest.mark.parametrize("name, call, expected", [
    ("json_query", 'have() { [ "$1" != jq ]; }; '
     'printf %s "$2" | json_query . "import json,sys; print(json.load(sys.stdin)[0])"', ("7",)),
    ("pep668_enforced", 'have() { command -v "$1" >/dev/null; }; pep668_enforced; echo $?',
     ("0", "1")),
])
def test_the_installer(repo, name, call, expected):
    with open(_INSTALLER, encoding="utf-8") as handle:
        body = re.search(rf"^{name}\(\) \{{.*?^\}}", handle.read(), re.M | re.S).group(0)

    done = _bash(repo, body + "\n" + call, "unused", "[7]")

    assert _loaded(repo) == []
    assert done.stdout.strip() in expected, done.stderr


@needs_bash
@pytest.mark.parametrize("script, name", [
    ("_common.sh", "crew_py"),
    ("_common.sh", "crew_py_strict"),
    ("role-write-guard.sh", "_resolve_role_write_python"),
])
def test_the_interpreter_probes(repo, script, name):
    with open(os.path.join(_SCRIPTS, script), encoding="utf-8") as handle:
        body = re.search(rf"^{name}\(\) \{{.*?^\}}", handle.read(), re.M | re.S).group(0)
    probe = repo.parent / "probe.sh"
    probe.write_text(f"{body}\n{name}\n", encoding="utf-8", newline="\n")

    done = _bash(repo, ". \"$1\"", _posix(str(probe)))

    assert _loaded(repo) == []
    assert "py" in done.stdout.lower(), done.stderr


@ps1.needs_pwsh
def test_the_promotion_gate_probe(repo):
    probe = repo.parent / "probe.ps1"
    resolver = ps1._resolver("promote-gate")  # pylint: disable=protected-access
    probe.write_text(resolver + "\nResolve-CrewPython\n", encoding="utf-8")

    done = subprocess.run([ps1.PWSH, "-NoProfile", "-NonInteractive", "-File", str(probe)],
                          cwd=str(repo), capture_output=True, text=True, check=False,
                          stdin=subprocess.DEVNULL, timeout=120)

    assert _loaded(repo) == []
    assert "py" in done.stdout.lower(), done.stderr


@pytest.mark.parametrize("shell", [
    pytest.param(ps1.PWSH, marks=ps1.needs_pwsh, id="pwsh"),
    pytest.param(cf.resolve_windows_powershell(), id="powershell-5.1", marks=pytest.mark.skipif(
        cf.resolve_windows_powershell() is None, reason="needs Windows PowerShell 5.1")),
])
def test_the_hook_launcher_probe(repo, shell):
    env = dict(os.environ, OS="Windows_NT")  # the launcher stands down elsewhere
    done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-File", os.path.join(_SCRIPTS, "crew-hook.ps1"), "-PrintPython"],
                          cwd=str(repo), env=env, capture_output=True, text=True, check=False,
                          stdin=subprocess.DEVNULL, timeout=120)

    assert _loaded(repo) == []
    assert "py" in done.stdout.lower(), done.stderr


@needs_bash
def test_find_polluter(repo):
    done = _bash(repo, 'exec bash "$1" MARK "none/*.test.ts"', _posix(os.path.join(
        _ROOT, "skills", "crew-debugging", "find-polluter.sh")))

    assert _loaded(repo) == []
    assert "no working python" not in done.stderr


# --- the list ----------------------------------------------------------------

# Files this list does not cover, each with its reason.
_EXEMPT = {
    # Both look for installed packages, which `-I` hides when they are the user's own.
    "scripts/cloud-env-setup.sh",
    "plugin/crew/skills/stack-python/SKILL.md",
}

# A variable holding an interpreter, or its name where a command can start.
# `GATE_PY` in promote-gate.sh is a script path.
_START = r"""(?:^|[|;&({!`'"=]|\b(?:if|then|else|elif|do|while|until|exec|env|time|command)\s|\w=\S*\s)\s*"""
_CALL = re.compile(
    r"""(?:"?\$\{?(?!GATE_PY\b)\w*(?:PY|py|PYTHON|[Pp]ython|candidate)\w*\}?"?"""
    rf"""|{_START}"?(?:[\w./~-]*/)?(?:python(?:\d(?:\.\d+)?)?|py)(?:\.exe)?"?)"""
    r"""(?P<flags>(?:\s+(?:-[WX]\s*[\w:=.]+|-[A-Zbdqsuvx]+|-\d[\d.]*))*)"""
    r"""(?:\s+(?P<cluster>-[A-Zbdqsuvx]*[cm]|-)(?=$|[\s'"\\)$])|(?=\s*(?:\d?>\s*\S+\s*)*<))""")

# PowerShell hands a process its arguments as one string.
_ARGS = re.compile(r"\$\w*[Aa]rg\w*\s*=\s*['\"](?P<flags>(?:-\w+\s+)*)(?P<cluster>-\w*[cm])\s")


def _sites(text):
    """(line, isolated) for each python call whose program is not a file."""
    for index, line in enumerate(text.splitlines()):
        if line.lstrip().startswith(("#", "preflight_warn ", "Write-WarnErr ")):
            continue  # a comment, or advice printed to the user
        for call in [*_CALL.finditer(line), *_ARGS.finditer(line)]:
            options = re.sub(r"-[WX]\s*\S+", "", call.group("flags")).split()
            yield index + 1, any("I" in part for part in options + [call.group("cluster") or ""])


def _shell_text(rel, text):
    """`text` with everything outside a Markdown file's code blocks blanked."""
    if not rel.endswith(".md"):
        return text
    lines, inside = [], False
    for line in text.splitlines():
        fence = line.lstrip().startswith("```")
        lines.append(line if inside and not fence else "")
        inside = inside != fence
    return "\n".join(lines)


def _shipped():
    paths = (os.path.join(folder, name) for top in (_ROOT, os.path.join(_REPO, "scripts"))
             for folder, _, names in os.walk(top) for name in names)
    for rel in sorted(_posix(os.path.relpath(path, _REPO)) for path in paths):
        if rel in _EXEMPT or re.search(r"/(tests|_test|evals|docs)/", rel):
            continue
        if rel.endswith((".sh", ".ps1")) or (rel.endswith(".md") and
                                             re.search(r"/(commands|skills|agents)/", rel)):
            yield rel


def _all_sites():
    for rel in _shipped():
        with open(os.path.join(_REPO, rel), encoding="utf-8") as handle:
            for line, isolated in _sites(_shell_text(rel, handle.read())):
                yield rel, line, isolated


def test_every_inline_call_is_isolated():
    assert not [f"{rel}:{line}" for rel, line, isolated in _all_sites() if not isolated]


def test_the_unattended_probe_is_isolated():
    assert [isolated for _, isolated in _sites(crew_unattended.probe_script(["x"], "n"))] == [True]


def test_the_list_sees_the_known_calls():
    """A reader that matched nothing would pass the test above."""
    seen = {}
    for rel, _, _ in _all_sites():
        seen[rel] = seen.get(rel, 0) + 1

    assert {rel: seen.get(rel, 0) for rel in _KNOWN} == _KNOWN


_KNOWN = {
    "plugin/crew/commands/done.md": 1,
    "plugin/crew/hooks/scripts/_common.sh": 4,
    "plugin/crew/hooks/scripts/auto-clear.sh": 4,
    "plugin/crew/hooks/scripts/context-watch.sh": 2,
    "plugin/crew/hooks/scripts/crew-hook.ps1": 1,
    "plugin/crew/hooks/scripts/promote-gate.ps1": 1,
    "plugin/crew/hooks/scripts/role-write-guard.sh": 1,
    "plugin/crew/skills/crew-debugging/find-polluter.sh": 1,
    "plugin/crew/skills/crew-notify/SKILL.md": 1,
    "plugin/crew/skills/crew-setup/scripts/resolve-tools.sh": 1,
    "scripts/install-prerequisites.sh": 3,
}


@pytest.mark.parametrize("text", [
    "\"$PY\" -c 'import json,sys; print(1)'",
    "\"$candidate\" -c pass </dev/null",
    "\"${PYTHON3}\" -c pass",
    "\"$_fp_candidate\" -c 'import os'",
    "X=$(\"$PY\" - <<'P'\nimport shlex\nP\n)",
    "X=$(python3 <<'P'\nimport shlex\nP\n)",
    "python3 2>/dev/null << P\npass\nP",
    "\"$py\" -c \\\n  'pass'",
    "python3 -c \"$2\"",
    "python3.13 -c pass",
    "if /usr/bin/python3.9 -c pass; then",
    "x | python3 -c 'pass'",
    "LC_ALL=C python3 -c pass",
    "\"$PY\" -W ignore -c pass",
    "\"$PY\" -Wignore -X utf8 -c pass",
    "\"$PY\" -W Ignore -c pass",
    "\"$PY\" -Bc pass",
    "py -3 -c pass",
    "python3 -m json.tool",
    "\"$PY\" -m venv x",
    "    & $py -c 'pass'",
    "  $probeArgs = '-c \"pass\"'",
])
def test_the_list_reads_each_shape(text):
    assert [isolated for _, isolated in _sites(text)] == [False]


@pytest.mark.parametrize("text, isolated", [
    ("\"$PY\" -I -X utf8 - << 'P'\npass\nP", [True]),
    ("\"$PY\" -W ignore -I -c pass", [True]),
    ("\"$PY\" -Ic pass", [True]),
    ("\"$PY\" \"$DIR/x.py\" --root - <<< \"$1\"", []),
    ("python3 tool.py -c x", []),
    ("echo \"no usable python - not judged\"", []),
    ("[ \"$PY_STATUS\" -ne 0 ]", []),
    ("# python3 -c pass", []),
])
def test_the_list_leaves_other_lines_alone(text, isolated):
    assert [site for _, site in _sites(text)] == isolated


def test_the_done_command_line(repo):
    """The one-liner `/crew:done` runs, taken from the command file."""
    with open(os.path.join(_ROOT, "commands", "done.md"), encoding="utf-8") as handle:
        found = re.search(r"^python3 (.*)-c '([^']*review_gate[^']*)'", handle.read(), re.M)
    lib = repo.parent / "lib"
    lib.mkdir()
    (lib / "review_gate.py").write_text(
        "import shlex\ndef gate_state(root):\n    return ('VERIFIED', root)\n", encoding="utf-8")

    done = subprocess.run([sys.executable, *found.group(1).split(), "-c", found.group(2), str(lib)],
                          cwd=str(repo), capture_output=True, text=True, check=False)

    assert _loaded(repo) == []
    assert done.stdout.strip() == "GATE VERIFIED .", done.stderr
