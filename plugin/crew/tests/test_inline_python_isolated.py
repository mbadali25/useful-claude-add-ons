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
import test_autoclear_binding as autoclear
import test_context_watch as watch

_ROOT = context._ROOT  # pylint: disable=protected-access
_REPO = os.path.dirname(os.path.dirname(_ROOT))
_SCRIPTS = os.path.join(_ROOT, "hooks", "scripts")
_RESOLVE = os.path.join(_ROOT, "skills", "crew-setup", "scripts", "resolve-tools.sh")
_INSTALLER = os.path.join(_REPO, "scripts", "install-prerequisites.sh")
_BASH = cf.resolve_bash()
needs_bash = pytest.mark.skipif(_BASH is None, reason="needs bash")

_NAMES = ("json", "re", "shlex", "time", "sysconfig")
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


# --- the list ----------------------------------------------------------------

# Always loaded before the program starts.
_PRELOADED = {"sys", "os"}

# Files this list does not cover, each with its reason.
_EXEMPT = {
    # The shared probe, held by test_ps1_python_probe.py.
    "plugin/crew/hooks/scripts/crew-hook.ps1",
    "plugin/crew/hooks/scripts/promote-gate.ps1",
    # Runs in this repo's own checkout, and looks for packages `-I` could hide.
    "scripts/cloud-env-setup.sh",
}

_CALL = re.compile(
    r"""(?:"?\$\{?(?:PY|py|candidate|python|PYTHON|CLAIM_PY|GOAL_PY)\}?"?|\bpython3?|\bpy|&\s*\$py)"""
    r"""(?P<flags>(?:\s+-(?:[A-Zbdqsuvx]+)(?:\s+utf8)?)*)\s+(?P<how>-c|-)(?=[\s'"\\)])""")
_IMPORT = re.compile(r"\bimport\s+([\w., ]+)|\bfrom\s+([\w.]+)\s+import")


def _imports(text):
    names = set()
    for found in _IMPORT.finditer(text):
        for part in (found.group(1) or found.group(2)).split(","):
            names.add(part.split()[0].split(".")[0] if part.split() else "")
    return names - {""}


def _sites(text):
    """(line, isolated, modules imported) for each inline python call."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.lstrip().startswith("#"):
            continue
        for call in _CALL.finditer(line):
            rest = [line[call.end():]]
            here = re.search(r"<<-?\s*'?\"?(\w+)", rest[0])
            if '"$CW_PY"' in rest[0]:
                rest.append("import json")
            for following in lines[index + 1:]:
                if here:
                    if following.strip() == here.group(1):
                        break
                elif "".join(rest).count("'") % 2 == 0 and not rest[-1].endswith("\\"):
                    break
                rest.append(following)
            yield index + 1, "-I" in call.group("flags").split(), _imports("\n".join(rest))


def _shipped():
    paths = (os.path.join(folder, name) for top in (_ROOT, os.path.join(_REPO, "scripts"))
             for folder, _, names in os.walk(top) for name in names)
    for rel in sorted(_posix(os.path.relpath(path, _REPO)) for path in paths):
        if rel in _EXEMPT or re.search(r"/(tests|_test|evals|docs|references)/", rel):
            continue
        if rel.endswith((".sh", ".ps1")) or (rel.endswith(".md") and
                                             re.search(r"/(commands|skills|agents)/", rel)):
            yield rel


def _open_sites():
    found = []
    for rel in _shipped():
        with open(os.path.join(_REPO, rel), encoding="utf-8") as handle:
            for line, isolated, modules in _sites(handle.read()):
                if not isolated and modules - _PRELOADED:
                    found.append(f"{rel}:{line} imports {', '.join(sorted(modules))}")
    return found


def test_every_inline_call_that_imports_a_module_is_isolated():
    assert not _open_sites()


@pytest.mark.parametrize("text, isolated, modules", [
    ("\"$PY\" -c 'import json,sys; print(1)'", False, {"json", "sys"}),
    ("X=$(\"$PY\" - <<'P'\nimport shlex\nP\n)", False, {"shlex"}),
    ("\"$py\" -c \\\n  'import re'", False, {"re"}),
    ("\"$PY\" -I -X utf8 - << 'P'\nfrom json import load\nP", True, {"json"}),
    ("python3 -c 'import sys\nimport time'", False, {"sys", "time"}),
])
def test_the_list_reads_each_shape(text, isolated, modules):
    assert [site[1:] for site in _sites(text)] == [(isolated, modules)]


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
