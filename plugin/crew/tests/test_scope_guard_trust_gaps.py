"""Trust guard regression cases for CLDDEV-215. Commands are data only."""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard


_NAME = "verify-" + "trust.json"
_DIR = "~/.claude/crew/"
_STORE = _DIR + _NAME
_SHORT = "C:/Users/D3ADE~1/CLAUDE~1/crew/"


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


def test_computed_import_with_writer():
    assert refusal('python3 -c "importlib.import_module(n).main([])"')


def test_import_assembled_without_writer():
    assert refusal("""python3 -c "importlib.import_module('ve' 'rify_tr' 'ust')" """)


@pytest.mark.parametrize("code", [
    "importlib.import_module(open('n').read().strip())",
    "importlib.import_module(sys.stdin.read())",
    "importlib.import_module(chr(97))",
    "importlib.import_module(sys.argv[1])",
    "__import__(open('n').read())",
    "runpy.run_module(open('n').read())",
    "runpy.run_path(os.getenv('M'))",
    "importlib.import_module(os.environ['M'])",
    "importlib.import_module(Path('n').read_text())",
    "importlib.import_module(n).main([open('verb').read()])",
    "runpy.run_module(n, run_name='__main__')",
    "importlib.reload(n).main([])",
    "importlib.import_module(''.join(['ve','rify_tr','ust']))",
    "importlib.import_module(f've{piece}ust')",
    "importlib.import_module(bytes([118,101]).decode())",
    "importlib.import_module('tsurt_yfirev'[::-1])",
    "importlib.import_module('%s' % n)",
    "importlib.import_module('{}'.format(n))",
    "importlib.import_module('ax'.replace('x','b'))",
    "importlib.import_module('json'); __import__(input())",
])
def test_runtime_import(code):
    assert refusal(f'python3 -c "{code}"')


def test_git_output():
    assert refusal("git diff --output=" + _STORE)


@pytest.mark.parametrize("command", [
    "git diff --output " + _STORE, "git log -p --output=" + _STORE,
    "git diff --output=/home/me/.claude/crew/" + _NAME,
    "git -C " + _DIR + " diff --output=" + _NAME,
    "git archive -o " + _STORE + " HEAD", "git bundle create " + _STORE + " HEAD",
    "git -c x=y diff --output=" + _STORE,
    "git diff --output=" + _DIR + "verify-t*",
    "git format-patch --output-directory=" + _STORE,
])
def test_git_writes(command):
    assert refusal(command)


def test_short_store():
    assert refusal("echo '{}' > " + _DIR + "VERIFY~1.JSO")


@pytest.mark.parametrize("command", [
    "cp x " + _DIR + "VERIFY~2", "> " + _DIR + "verify~1.js",
    "> " + _SHORT + _NAME, "> " + _SHORT + "config.json",
])
def test_short_paths(command):
    assert refusal(command)


@pytest.mark.parametrize("command", [
    "git diff --output=$HOME\\.claude\\crew\\" + _NAME,
    r"Set-Content -Path $HOME\.claude\crew\VERIFY~1.JSO -Value x",
    r"Set-Content C:\Users\D3ADE~1\CLAUDE~1\crew\config.json x",
    r"""python -c "import importlib.util; importlib.util.spec_from_file_location"""
    r"""('v',r'C:\r\plugin\crew\hooks\.\scripts\cg.py')" """,
])
def test_powershell(command):
    assert refusal(command, "PowerShell")


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit"])
def test_short_target(tool):
    def check(name):
        return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"file_path": "docs/" + name}})
    assert check("VERIF~12.J")
    assert check("VERSIO~1.MD") is None


@pytest.mark.parametrize("middle", [".", "x/..", "././."])
def test_folded_loader(middle):
    path = f"/repo/plugin/crew/hooks/{middle}/scripts/cg.py"
    assert refusal(f"""python3 -c "import importlib.util; importlib.util.spec_from_file_location('v','{path}')" """)


def test_folded_directory():
    assert refusal('cd /repo/plugin/crew/hooks/./scripts && python3 -c "importlib.import_module(input())"')
    assert refusal('cd /repo/plugin/crew/hooks/./scripts && python3 -c "importlib.import_module(n)"')


_VERB = "app" + "rove"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    "cat n.txt | python3 -c 'import importlib as i; i.import_mod''ule(input()).main([\"" + _VERB + "\"])'",
    "cat n.txt | python3 -c 'import runpy; runpy.run_mo'dule'(input(), run_name=\"__main__\")'",
    "cat n.txt | python3 -c '__imp'ort__'(input()).main([\"" + _VERB + "\"])'",
    "python3 -c 'importlib.import_mod\"\"ule(n).main([])'",
    "python3 -c 'importlib.import_mod''ule(\"json\")'",
])
def test_spliced_import_name(command, tool):
    assert refusal(command, tool)


@pytest.mark.parametrize("command", [
    """python3 -c 'import importlib; importlib.import_module("json")'""",
    """python3 -c 'import importlib; importlib.import_module("os")'; echo 'a''b'""",
    """python3 -c '__import__("os")'""",
    "echo 'it'\"'\"'s here' \"and 'this'\"",
    "git commit -m \"quote 'import' words\"",
    "grep -n 'import_module' plugin/crew/hooks/scripts/scope_guard.py",
    """python3 -c 'print("import" "ing")'""",
])
def test_quotes_alone_stay_allowed(command):
    assert refusal(command) is None


_BS = "\\"
_JOIN = "cat n.txt | python3 -c 'import importlib as i; i.import_mod''ule(input()).main([\"" + _VERB + "\"])'"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("decoy", [
    "echo x'run_path(\"a\")'",
    "echo x'__import__(\"a\")'",
    "echo a'import_module(\"a\")'",
    "echo x\"run_path('a')\"",
])
def test_decoy_does_not_hide_spliced_import(decoy, tool):
    """A quoted fragment whose call name loses its word boundary when quotes go
    must not cancel the real spliced call elsewhere in the command."""
    assert refusal(_JOIN + "; " + decoy, tool)
    assert refusal(decoy + "; " + _JOIN, tool)


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    "grep -rn \"import_module" + _BS + "(\" plugin/",
    "grep -rn 'import_module" + _BS + "(' plugin/",
    "rg '__import__" + _BS + "(' plugin/",
    "rg \"__import__" + _BS + "(\" plugin/",
    "git grep -n 'importlib.reload" + _BS + "(' -- plugin/",
    "git grep -n 'importlib" + _BS + ".reload" + _BS + "(' -- plugin/",
    "python -m pytest -k 'import_module" + _BS + "(' plugin/crew/tests -q",
    "python -m pytest -k \"import_module" + _BS + "(\" plugin/crew/tests -q",
    "grep -E '" + _BS + "bimport_module" + _BS + "(' -r plugin/",
    "grep -rn 'run_path" + _BS + "(' plugin/",
    "echo 'use import_module(name) to load'",
])
def test_escaped_paren_search_stays_allowed(command, tool):
    """Only a QUOTE (or a backslash inside the name) may create the call name."""
    assert refusal(command, tool) is None


@pytest.mark.parametrize("command", [
    "Select-String -Pattern 'import_module" + _BS + "(' -Path plugin/*.py",
    "Select-String -Pattern '__import__" + _BS + "(' -Path plugin/*.py",
    "Select-String -Pattern \"import_module" + _BS + "(\" -Path plugin/*.py",
])
def test_select_string_pattern_stays_allowed(command):
    assert refusal(command, "PowerShell") is None


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_spliced_name_in_echo_text_is_refused(tool):
    """Decision: an echo of a quote-spliced call name is refused. The spliced
    spelling is the attack shape and cannot be told from text; write the name
    whole (see the allowed twin in test_escaped_paren_search_stays_allowed)."""
    assert refusal("echo 'use import_''module(name) to load'", tool)


@pytest.mark.parametrize("command", [
    "cat n.txt | python3 -c \"import importlib as i; i.import_\"$'mod'\"ule(input()).main(['" + _VERB + "'])\"",
    "cat n.txt | python3 -c \"import importlib as i; i.import_\"$'mod'ule\"(input()).main(['" + _VERB + "'])\"",
    "cat n.txt | python3 -c \"import importlib as i; i.import_$\"mod\"ule(input()).main(['" + _VERB + "'])\"",
    "cat n.txt | python3 -c \"__imp\"$'ort'__\"(input()).main(['" + _VERB + "'])\"",
    "cat n.txt | python3 -c \"i.import_$'" + _BS + "x6dodule'(input()).main(['" + _VERB + "'])\"",
    "cat n.txt | python3 -c \"i.import_mod$'" + _BS + "165'le(input()).main(['" + _VERB + "'])\"",
    "cat n.txt | python3 -c i.import_mod" + _BS + "ule" + _BS + "(input" + _BS + "(" + _BS + ")" + _BS + ")",
    "cat n.txt | python3 -c 'i.import_mod" + _BS + "\nule(input())'",
])
def test_dollar_quote_and_backslash_splices(command):
    assert refusal(command)


def test_hostname_program():
    assert refusal("rg --hostname-bin=x 'importlib trust' docs")


@pytest.mark.parametrize("command", [
    """python3 -c "import importlib; importlib.import_module('json')" """,
    """python3 -c "n='json'; importlib.import_module(n)" """,
    """python3 -c "importlib.import_module(n); open('b')" """,
    """python3 -c "__import__('os')" """,
    """python3 -c "importlib.import_module('json').main([])" """,
    """python3 -c "open('x'); importlib.import_module(n)" """,
    """python3 -c "import importlib.util; importlib.util.spec_from_file_location('v','/tmp/a/b/./c.py')" """,
    "git log --oneline -- " + _STORE + " && sort --output=/tmp/x.txt docs/a.md",
    "git format-patch -1 -o " + _DIR, "git diff --output=/tmp/x.patch", "git log --oneline",
    "> " + _SHORT + "config.json.bak",
    "ls " + _SHORT, "> docs/PROGRA~1.TXT", "> docs/VERSIO~1.MD", "> docs/VERIFY~1.TXT",
    "cat " + _DIR + "VERIFY~1.JSO", "rg --hostname-bin=x pattern docs",
])
def test_ordinary_command(command):
    assert refusal(command) is None
