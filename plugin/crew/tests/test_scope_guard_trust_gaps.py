"""Trust guard regression cases for CLDDEV-215. Commands are data only."""
import time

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
    "python3 -c importlib.import_mod\"\"ule\\(n\\).main\\(\\)",
    "python3 -c 'importlib.import_mod''ule(\"json\")'",
])
def test_spliced_import_name(command, tool):
    assert refusal(command, tool)


def test_double_quotes_inside_single_quotes_splice_only_for_powershell():
    """Bash hands `""` to python as typed (a syntax error). Windows PowerShell 5.1
    drops it on the way to a native program, which joins the name."""
    command = "python3 -c 'importlib.import_mod\"\"ule(n).main([])'"
    assert refusal(command, "PowerShell")
    assert refusal(command) is None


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
    literal = "python3 -c 'importlib.import_mod''ule(\"json\")'"
    for spliced in (_JOIN, literal):
        assert refusal(spliced + "; " + decoy, tool)
        assert refusal(decoy + "; " + spliced, tool)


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


_RUN = "cat n.txt | python3 -c "
_END = "(input()).main(['" + _VERB + "'])\""


@pytest.mark.parametrize("command", [
    _RUN + "\"import importlib as i; i.import_\"$'mod'\"ule" + _END,
    _RUN + "\"__imp\"$'ort'__\"" + _END,
    _RUN + "\"i.import_\"$\"mod\"\"ule" + _END,
    _RUN + "\"i.import_\"$'" + _BS + "x6dodule'\"" + _END,
    _RUN + "\"i.import_mod\"$'" + _BS + "165'\"le" + _END,
    _RUN + "i.import_mod" + _BS + "ule" + _BS + "(input" + _BS + "(" + _BS + ")" + _BS + ")",
])
def test_dollar_quote_and_backslash_splices(command):
    assert refusal(command)


_SPLICE = _RUN + "\"i.import_mod''ule" + _END          # literal `''`: python syntax error
_CALL = _RUN + "i.import_mod''ule" + _BS + "(input" + _BS + "(" + _BS + ")" + _BS + ")"
_ARG = "input" + _BS + "(" + _BS + ")" + _BS + ")"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    # R1: a dollar-quote that opens nothing must not swallow the real splice after it.
    "echo \"a$'\"; " + _CALL,
    "echo 'a$'; " + _CALL,
    "echo " + _BS + "$'x'; " + _CALL,
    "echo \"$'\" 'b'; " + _CALL,
    "grep \"x$'\" f && " + _CALL,
    "echo \"cost: $'\"; " + _CALL + "; echo \"'\"",
    # A here-document body or a block comment with an apostrophe must not desync.
    "cat <<EOF\ndon't\nEOF\n" + _CALL,
    "echo \"${x:-'}\"; " + _RUN + "i.import_mod" + _BS + "ule" + _BS + "(" + _BS + "'json" + _BS + "'" + _BS + ")",
    "echo \"${x#'\"'}\"; " + _CALL,
    "cat <<-'EOF'\n\tit's\n\tEOF\n" + _CALL,
    "git commit -m \"$(cat <<'EOF'\nit's done\nEOF\n)\"; " + _CALL,
    "bash <<EOF\n" + _CALL + "\nEOF",
])
def test_splice_after_a_quote_that_opens_nothing(command, tool):
    assert refusal(command, tool)


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    # R2: a backslash bash removes before the paren, with the name whole.
    _RUN + "i.import_module" + _BS + "(" + _ARG,
    _RUN + "__import__" + _BS + "(" + _ARG,
    _RUN + "i.import_module" + _BS + " " + _BS + "(" + _ARG,
    _RUN + "runpy.run_path" + _BS + "(n" + _BS + ").main" + _BS + "(" + _BS + ")" + " run_name=x",
    _RUN + "i.import_module" + _BS + "(" + _BS + "'a" + _BS + "'" + _BS + "'b" + _BS + "'" + _BS + ")",
    # R3: a backslash-newline inside the name, unquoted and in double quotes.
    _RUN + "i.import_mod" + _BS + "\nule" + _BS + "(" + _ARG,
    _RUN + "\"i.import_mod" + _BS + "\nule" + _END,
    _RUN + "\"i.import_mod" + _BS + "\r\nule" + _END,
    _RUN + "i.import_mod" + _BS + "\nule" + _BS + "(" + _BS + "'json" + _BS + "'" + _BS + ")",
    _RUN + "\"i.import_mod" + _BS + "\nule('json')\"",
    # R4: brace expansion builds the name.
    _RUN + "i.import_mod{ule,}" + _BS + "(" + _ARG,
    _RUN + "i.import_{module,}" + _BS + "(" + _ARG,
    _RUN + "{i.import_module" + _BS + "(n" + _BS + "),x}",
    _RUN + "{i,x}mport_module" + _BS + "(" + _ARG,
    _RUN + "i.import_modul{e..e}" + _BS + "(" + _ARG,
    _RUN + "i.import_{m,{n,o}}odule" + _BS + "(" + _ARG,
    _RUN + "i.import_mod{ule,x}\"" + _END,
    _RUN + "i.import_mod" + "{a,a}" * 40 + _BS + "(" + _ARG,
])
def test_backslash_and_brace_splices(command, tool):
    assert refusal(command, tool)


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    "bash -c '" + _CALL + "'",
    "sh -c \"" + _RUN + "i.import_mod''ule" + _BS + "(" + _ARG + "\"",
    "eval '" + _RUN + "i.import_mod" + _BS + "ule" + _BS + "(" + _ARG + "'",
    "echo '" + _CALL + "' | bash",
])
def test_splice_in_text_a_shell_reads_again(command, tool):
    assert refusal(command, tool)


@pytest.mark.parametrize("command", [
    "<# don't #>\npython3 -c 'i.import_mod'\"ule(n)\"",
    "<# don't #>\npython3 -c i.import_mod\u2018\u2019ule'(\"json\")'",
    "python3 -c 'i.import_mod'\"ule(n)\"",
    "python3 -c i.import_mod\u2018\u2019ule'(n)'",
])
def test_powershell_splices(command):
    assert refusal(command, "PowerShell")


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    "grep -rn import_module" + _BS + "( plugin/",
    "grep -rn \"import_module" + _BS + "(x" + _BS + ")\" plugin/",
    "rg -n 'importlib|__import__|run_path|reload' plugin/",
    "rg -n \"(import_module|run_path)" + _BS + "(\" plugin/",
    "git log -S'import_module(' --oneline",
    "git log -S \"run_path(\" -- plugin/",
    "sed -n '/importlib.reload(/p' plugin/crew/loaders.py",
    "cat plugin/{a,b}/importlib.py; ls src/{x,y}/run_path",
    "find . -name '*importlib*' -exec grep -l '__import__(' {} " + _BS + ";",
    "ls plugin/; echo \"import_module(\"'x'\")\"",
    "echo \"${HOME}/x\" 'reload(' # don't splice import_mod''ule(",
    "cat <<EOF\nuse importlib.import_module(name) when it's needed\nEOF",
])
def test_everyday_searches_stay_allowed(command, tool):
    assert refusal(command, tool) is None


@pytest.mark.parametrize("command", [
    "echo \"a$'\"", "echo 'a$' 'b'", "python3 -c 'print(1)' \"i.import_mod''ule(\"",
    "echo \"import_mod" + _BS + "ule(x)\"",
])
def test_text_bash_leaves_alone_is_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("piece", [
    "a'b'", "\"$(", "${x", "$'" + _BS, _BS, "{a,b}", "{", "{,", "<<a\n", "<#", "`", "#\n", "'@\n",
    "import_module(", "__import__" + _BS + "(", "Path(", "f'", "(",
])
def test_long_adversarial_command_is_read_in_linear_time(piece, tool):
    """A generous cap: the hook has 15 s, and a quadratic reading takes minutes here."""
    command = "python3 -c " + piece * (100_000 // len(piece) + 1)
    started = time.monotonic()
    refusal(command, tool)
    assert time.monotonic() - started < 10


_SCRIPT = "verify_" + "trust.py"
_CAP = 6  # seconds for the trust rule and the shell rule together; the hook has 15


def decided(command, tool):
    """The refusal of the trust rule, or else the shell rule, and the CPU seconds both took.
    CPU time, not wall time: parallel test workers share the machine, the hook does not."""
    started = time.process_time()
    reason = refusal(command, tool) or scope_guard.shell_refusal(command, None, None, None, tool)
    return reason, time.process_time() - started


def _padding(word_tail):
    return " ; ".join("echo " + "{a,b}" * 6 + word_tail for _ in range(60))


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_padded_trust_command_is_refused_by_a_cheap_check(tool):
    """Review 5 B1: about 446 KB of brace words once ran the scan past the hook's limit
    before the quote-deleted reading reached its cheap check."""
    command = ("cd plugin/crew/hooks/scripts && python3 " + _SCRIPT + " ap''" + _VERB[2:] + " . ; "
               + _padding("(" + "x" * 7400))
    reason, seconds = decided(command, tool)
    assert "changes the verify trust store" in reason
    assert seconds < _CAP


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_padded_splice_is_found_past_words_without_a_paren(tool):
    reason, seconds = decided(_padding("x" * 7400) + " ; " + _CALL, tool)
    assert "imports a module" in reason
    assert seconds < _CAP


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_scan_past_its_work_limit_is_refused(tool):
    command = "".join("cat <<E\n(it's\nE\n" for _ in range(20000)) + "x("
    reason, seconds = decided(command, tool)
    assert "work limit" in reason
    assert seconds < _CAP


_LARGE = 450_000


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    " ".join("{a,b}{c,d}{e,f}x'y'(" for _ in range(_LARGE // 20)),
    "echo " + "{a," * 60 + "b(" + "}" * 60 + " '" + "x" * _LARGE + "'",
    "echo '" + "{" * (_LARGE // 3) + "'" + "{a,b}(" * (_LARGE // 6),
    "echo '" + "x" * _LARGE + "' \"(" + "y" * 40_000 + "\"",
    "".join("cat <<E" + str(i) + "\nit's (\nE" + str(i) + "\n" for i in range(_LARGE // 22)),
    "cat " + "<<E " * (_LARGE // 4) + "\n'x('",
    "bash -c '" * 3 + "echo {a,b}'x(" * (_LARGE // 14),
    "\"$(" * (_LARGE // 3) + "x(",
    "echo " + "a'('b" * (_LARGE // 5),
    "echo \"${x:-\"}\" " + "import_module(" * (_LARGE // 14),
    "echo " + "{a,b}{c,d}{e,f}{g,h}{i,j}{k,l}(" + "z" * 40 + " " * (_LARGE // 72),
], ids=["many-brace-words", "deep-brace-long-quote", "brace-in-quote", "long-quotes", "many-heredocs",
        "heredoc-markers", "reshell", "deep-substitution", "word-parens", "open-expansion",
        "wide-brace"])
def test_adversarial_input_is_decided_in_time(command, tool):
    """Many words, deep nesting, huge braces, long quotes, many here-documents, text a
    shell reads again: refused or allowed, the decision comes well inside the hook's time."""
    assert decided(command, tool)[1] < _CAP


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    "echo " + "{a,b}x " * (_LARGE // 7) + "; " + _CALL,
    "cat <<EOF\n" + "it's\n" * (_LARGE // 5) + "EOF\n" + _CALL,
    "echo '" + "x(" * (_LARGE // 2) + "'; " + _CALL,
], ids=["brace-words", "heredoc-body", "quoted-parens"])
def test_large_command_with_a_splice_is_refused_in_time(command, tool):
    reason, seconds = decided(command, tool)
    assert reason
    assert seconds < _CAP


def test_long_text_command_is_decided_in_time():
    """A text-only command is read with shlex, which slows down faster than it grows."""
    reason, seconds = decided("grep -n '" + "x" * 600_000 + "' docs/a.md", "Bash")
    assert reason is None
    assert seconds < _CAP


def test_deep_dotdot_is_decided_in_time():
    """Each folding pass removes one `x/..` level; past the pass limit the path may be anything."""
    reason, seconds = decided("cat a > " + _DIR + "x/" * 8000 + "../" * 8000 + "b", "Bash")
    assert reason
    assert seconds < _CAP


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("operator", [":-", "-", ":=", ":+", "+", ":?", "@", ":0:"])
def test_quote_nested_in_a_quoted_expansion(operator, tool):
    """Review 5 B2: bash never closes `"${x:-"}"`, so it would not run the command as the
    scan reads it; with an import call shape in it, it is refused."""
    assert refusal("echo \"${x" + operator + "\"}\"; " + _CALL, tool)


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_expansion_closes_at_its_first_brace(tool):
    """bash counts no inner `{` in `${..}`: `"${x:-{}"` is closed, and the call after it unquoted."""
    assert refusal("echo \"${x:-{}\"; " + _CALL + "; echo \"}\"", tool)


def test_bash_pairs_a_quote_in_a_quoted_expansion():
    """bash pairs (and keeps) the `'` of `"${x:-'}'..}"`, so the ANSI-C string after it is
    decoded; `sh` reads that `'` alone. Both readings are judged."""
    assert refusal("echo \"${x:-'}' ; python3 -c $'i.import_mod" + _BS + "x75le(n)' }\"")


def test_powershell_braced_variable_holds_its_quote():
    """In PowerShell `${a"}` is one variable name, so the string closes after it."""
    assert refusal("echo \"${a\"}\"; python3 -c i.import_mod''ule'(n)' }\"", "PowerShell")


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [
    "echo \"${HOME:-/tmp}\" 'it''s' \"$(date)\"",
    "x=\"${y:-'a'}\"; python3 -c \"import importlib; importlib.import_module('json')\"",
    "echo \"${x:-{a}\" \"${y#'p'}\" && git log --oneline",
    "python3 -c \"print('a(b)')\" # it's fine",
])
def test_quoted_expansions_stay_allowed(command, tool):
    assert refusal(command, tool) is None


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
