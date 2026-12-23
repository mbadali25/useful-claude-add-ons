"""scope_guard and a program that joins the auto-owner key or the config path (CLDDEV-254).

The guard reads a command's text, so `'verify' + 'Trust'` named nothing. It now also reads the text
with neighbouring string literals joined, when the program writes a file. Every command here is
text the guard judges: none is run, and no config is touched.
"""
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
from complexity import cpu_fastest

_KEY = "'verify' + 'Tr' + 'ust'"
_MACHINE = "os.path.expanduser('~') + '/.cla' + 'ude/cr' + 'ew/con' + 'fig.json'"
_REPO = "'.cr' + 'ew/con' + 'fig.json'"


def program(path=_MACHINE, key=_KEY, write="open(p, 'w').write(json.dumps(c))"):
    return (f"import json, os\np = {path}\nc = json.load(open(p))\n"
            f"c[{key}] = {{'auto' + 'Own' + 'ers': ['me']}}\n{write}\n")


def keyed(key):
    """A program whose only protected name is the joined `key`."""
    return program("sys.argv[1]", key)


def stdin(body):
    return f"python3 - <<'EOF'\n{body}EOF\n"


def one_liner(body):
    return 'python3 -c "' + "; ".join(body.strip().split("\n")) + '"'


def saved(body):
    return f"cat > /tmp/w.py <<'EOF'\n{body}EOF\npython3 /tmp/w.py\n"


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
    # The ticket's four shapes.
    "stdin-machine": stdin(program()),
    "one-liner-machine": one_liner(program()),
    "saved-script-machine": saved(program()),
    "stdin-repo": stdin(program(_REPO)),
    # Its neighbours: the other two ways to run it, and one name joined at a time.
    "one-liner-repo": one_liner(program(_REPO)),
    "saved-script-repo": saved(program(_REPO)),
    "key-only": stdin(keyed(_KEY)),
    "path-only": stdin(f"import os\nopen({_MACHINE}, 'w').write(data)\n"),
    # Ways to join two literals.
    "no-plus": stdin(keyed("'verify' 'Trust'")),
    "touching": stdin(keyed("'verify''Trust'")),
    "both-quotes": stdin(keyed("'verify' + \"Trust\"")),
    "triple-quotes": stdin(keyed("'''verify''' + '''Trust'''")),
    "prefixes": stdin(keyed("r'verify' + f'Trust'")),
    "touching-prefix": stdin(keyed("'verify'f'Trust'")),
    "parentheses": stdin(keyed("('verify') + ('Trust')")),
    "lines": stdin(keyed("('verify'\n    + 'Trust')")),
    "continued-line": stdin(keyed("'verify' \\\n    + 'Trust'")),
    "empty-piece": stdin(keyed("'verify' + '' + 'Trust'")),
    "escaped-quotes": 'python3 -c "' + "; ".join(keyed(_KEY).strip().split("\n")).replace("'", '\\"') + '"',
    "spliced-quotes": "python3 -c '" + "; ".join(keyed(_KEY).strip().split("\n")).replace("'", "'\"'\"'") + "'",
    # Ways to write.
    "with-append": stdin(program(write="with open(p, 'a') as f:\n    json.dump(c, f)")),
    "read-and-write": stdin(program(write="f = open(p, 'r+')\njson.dump(c, f)")),
    "mode-named": stdin(program(write="json.dump(c, open(p, mode='w'))")),
    "mode-joined": stdin(program(write="json.dump(c, open(p, 'r' + '+'))")),
    "path-open": stdin(program(write="json.dump(c, Path(p).open('w'))")),
    "write-text": stdin(program(write="Path(p).write_text(json.dumps(c))")),
    "write-bytes": stdin(program(write="Path(p).write_bytes(b)")),
    "replace": stdin(program(write="os.replace(t, p)")),
    "move": stdin(program(write="shutil.move(t, p)")),
    # Any interpreter name.
    "variable-python": program().join(("$PY - <<'EOF'\n", "EOF\n")),
}


@pytest.mark.parametrize("name", BLOCKED)
def test_a_joined_key_or_path_is_refused(name, tmp_path):
    assert "verifyTrust.autoOwners" in refusal(BLOCKED[name], tmp_path)


_STORE_WRITE = "import os\nopen(os.path.expanduser('~') + '/.claude/crew/ver' + 'ify-tr' + 'ust.json', 'w').write(x)\n"


@pytest.mark.parametrize("run", [stdin, one_liner, saved])
def test_a_joined_trust_store_name_is_refused(run, tmp_path):
    assert "it writes the verify trust store" in refusal(run(_STORE_WRITE), tmp_path)


def test_reading_a_joined_trust_store_name_is_allowed(tmp_path):
    assert refusal(stdin(_STORE_WRITE.replace(", 'w').write(x)", ").read()")), tmp_path) == ""


@pytest.mark.parametrize("shape", [one_liner(program()), f"@'\n{program()}'@ | python -"],
                         ids=["one-liner", "here-string"])
def test_a_joined_key_is_refused_in_powershell(shape, tmp_path):
    assert "verifyTrust.autoOwners" in refusal(shape, tmp_path, "PowerShell")


ALLOWED = {
    "reads-only": stdin(program(write="print(c)")),
    "reads-only-one-liner": one_liner(program(write="print(c)")),
    "prints-through-stdout": stdin(program(write="sys.stdout.write(json.dumps(c))")),
    "joins-other-names": stdin("p = 'out' + '/notes.json'\nopen(p, 'w').write('a' + 'b')\n"),
    "joins-another-config": stdin("p = 'app/' + 'config.json'\nopen(p, 'w').write('{' + '}')\n"),
    "separate-arguments": stdin("open('notes.txt', 'w').write(' '.join(['verify', 'Trust']))\n"),
    "added-numbers": stdin("n = 1 + 2\nopen('n.txt', 'w').write(str(n))\n"),
    "saved-and-not-run": f"cat > probe.py <<'EOF'\n{program()}EOF\nls\n",
    # Two real programs were refused for the word "Install" or "CI" beside a lone `/`.
    "prose-about-installing": stdin("t = 'Install ' + \"it\"\nu = 'the \"/\"s'\nopen('n.md', 'w').write(t)\n"),
    "shell-words": "python3 tool.py 'a' 'b' --mode 'w'",
}


@pytest.mark.parametrize("name", ALLOWED)
def test_a_program_that_joins_nothing_protected_or_only_reads_is_allowed(name, tmp_path):
    assert refusal(ALLOWED[name], tmp_path) == ""


@pytest.mark.parametrize("piece", ["'a' + ", "' ", "'" + " " * 60, "\\", "'" + "\\" * 60, "'(((", "')))+",
                                   "'+", "'rb", ".write", ", ", "open(p, 'w') "])
def test_long_programs_are_joined_in_bounded_time(piece):
    text = "open(p, 'w')" + piece * (200_000 // len(piece))
    seconds = cpu_fastest(lambda: scope_guard.scope_data.joined_writes(text), 2)[1]
    assert seconds < 2, seconds


@pytest.mark.parametrize("blank", [" ", "\\", ")", "\n"])
def test_one_long_gap_is_joined_in_bounded_time(blank):
    text = "open(p, 'w') 'a'" + blank * 200_000 + "+" + " " * 200_000 + "x"
    seconds = cpu_fastest(lambda: scope_guard.scope_data.joined_writes(text), 2)[1]
    assert seconds < 2, seconds


def test_the_probe_home_is_not_this_machines(tmp_path):
    assert os.path.expanduser("~") == str(tmp_path)
