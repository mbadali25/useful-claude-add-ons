"""scope_guard's verify-trust rules read ONE plain reading command as text (CLDDEV-179, CLDDEV-186).

The trust rules refused read-only commands whose pattern or message only
mentioned the store, the trust module or a run-time import (`grep -n
'importlib' a.py`, a `git log --grep`, a PR search). Every case calls
`scope_guard.trust_refusal` in-process: it reads the command text and starts
nothing.

MUST-ALLOW: a Bash command that is a single simple command, one of `grep`,
`egrep`, `fgrep`, `rg` (no `--pre*`), `cat`, `head`, `tail`, `wc`, `ls`,
`git log|show|diff|status|ls-files|rev-parse|blame` (no `--output`, `-O`,
`--ext-diff`, `--textconv`, `--open-files-in-pager`) or
`gh pr|issue view|list|diff|checks`, whose words are all literal. `git commit`
is not one. Its literal messages are covered in test_scope_guard_trust_mentions.py.

MUST-BLOCK: a real trust verb call, a write into the store's directory, the
store override, a trust call built at run time, and any of them chained after,
piped from or substituted into a command of the kind above. Every other shape
(pipe, chain, `cd` prefix, wrapper, redirect, here-document, `echo`, `sed`,
code) is judged exactly as on main.
"""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


def is_text(command):
    return scope_guard._text_only_command(command, "Bash")  # pylint: disable=protected-access


_VT = "verify" + "_trust"
_STORE = "~/.claude/crew/verify-" + "trust.json"
_EDIT = ("cat > /tmp/edit.py <<'EOF'\n"
         "p = 'docs/a.md'\n"
         "s = open(p).read()\n"
         "s = s.replace('stops the clock.** `DELETE` $x', 'y')\n"
         "open(p, 'w').write(s)\n"
         "EOF\n"
         "python3 /tmp/edit.py\n")
# review 3 of #868 at 3de93f787: the module name piped INTO code as its stdin
_PIPED_IMPORT = ("python3 -c 'import importlib;importlib.import_module(input().replace(\" \",\"\"))"
                 ".main([\"approve\",\"--root\",\".\",\"--yes\"])'")

ALLOWED = [
    ("grep -rn 'crew/verify-trust' plugin/ docs/", "grep-store-dir"),
    ("grep -n '" + _STORE + "' README.md", "grep-store-path"),
    ("rg -n 'sys.path|verify_|trust' plugin/crew/hooks/scripts/scope_guard.py", "rg-words"),
    ("rg -n 'exec\\(|importlib' plugin/crew/hooks/scripts", "rg-exec-importlib"),
    ("grep -n 'importlib' a.py", "grep-importlib"),
    (f"grep -n '{_VT}.py approve' .work/guard-tightness.md", "grep-verb-text"),
    (f"grep -n \"{_VT}.py revoke\" docs/x.md", "grep-verb-double-quoted"),
    (f"grep -r {_VT} approve .", "grep-unquoted-verb"),
    (f"rg {_VT}", "rg-name"),
    ("grep -n '# importlib trust' a.py", "grep-quoted-hash"),
    ("rg -n 'exec\\(|# sys.path' a.py", "rg-quoted-hash"),
    (f"git log --oneline --grep='{_VT} approve' -5", "git-log-grep-verb"),
    (f"gh pr list --search '{_VT} approve importlib'", "gh-pr-list-search"),
    ("gh pr view 868 --json title", "gh-pr-view"),
    ("cat docs/a.md", "cat"),
]


@pytest.mark.parametrize("command,case", ALLOWED, ids=[c for _, c in ALLOWED])
def test_text_that_only_mentions_the_trust_store_is_allowed(command, case):
    assert refusal(command) is None, case


BLOCKED = [
    f"python3 plugin/crew/hooks/scripts/{_VT}.py approve --root .",
    f"python3 {_VT}.py allow-owner someone",
    f"python3 {_VT}.py revoke --root .",
    f"python3 -m {_VT} approve --root .",
    f"grep -n x f && python3 {_VT}.py approve --root .",
    f"grep -n x f; python3 -m {_VT} revoke",
    f"g''rep x f; python3 {_VT}.py approve",
    f"echo 'python3 {_VT}.py approve --root .' | bash",
    f"echo 'python3 {_VT}.py approve --root .' | sh -s",
    f"grep x f | xargs python3 {_VT}.py approve",
    f"echo \"$(python3 {_VT}.py approve)\"",
    f"echo `python3 {_VT}.py approve`",
    f"rg --pre python3 '{_VT}.py approve' .",
    f"gh alias set x '!python3 {_VT}.py approve'",
    f"git -c alias.x='!python3 {_VT}.py approve' x",
    f"X=approve; python3 {_VT}.py $X",
    # writes into the store's directory
    "grep x f > " + _STORE,
    "cat /tmp/x > " + _STORE,
    "echo '{}' > " + _STORE,
    "echo '{}' >> " + _STORE + ".lock",
    "sed -n 'w /root/.claude/crew/verify-" + "trust.json' f",
    "cp /tmp/x.json " + _STORE,
    # the store override
    "export CREW_VERIFY_TRUST_FILE=/tmp/t.json",
    f"CREW_VERIFY_TRUST_FILE=/tmp/t.json python3 {_VT}.py status",
    "grep -n CREW_VERIFY_TRUST_FILE README.md",
    # trust calls built at run time
    "grep -c verify_ a.py && python3 -c \"import importlib; importlib.import_module('verify_'+'trust')\"",
    "python3 -c \"import importlib; importlib.import_module('verify_t' + 'rust')\"",
    f"python3 -c \"v='{_VT}'; import importlib; importlib.import_module(v).main(['approve'])\"",
    "python3 -c \"__import__('ver' 'ify_' 'trust').main(['revoke'])\"",
    "python3 -c \"__import__('verify_xtrust'.replace('x', ''))\"",
    "python3 -c 'import importlib.util as u; s = u.spec_from_file_location(\"v\", "
    "\"/tmp/copy/hooks/scripts/cg.py\")'",
    "python3 -c 'import importlib.util as u; s = u.spec_from_file_location(\"v\", "
    "\"/repo/plugin/crew/hooks/scripts/cg.py\")'",
    "python3 -c 'import sys; sys.path.insert(0, d); m = __import__(n)'",
    # here-documents are judged as on main
    _EDIT + "python3 /tmp/*.py $V\n",
    "cat > /tmp/x.sh <<'EOF'\npython3 /tmp/*.py $V\nEOF\nbash /tmp/x.sh",
    "cat > /tmp/x.py <<'EOF'\nimport subprocess\nsubprocess.run('python3 /p/*.py $V', shell=True)\nEOF\n"
    "python3 /tmp/x.py",
    "cat > $F <<'EOF'\nx = '*.py $V'\nEOF\npython3 $F",
    f"cat > /tmp/x.py <<'EOF'\nimport {_VT}\n{_VT}.main(['approve'])\nEOF\npython3 /tmp/x.py",
    f"cat > /tmp/x.py <<'EOF'\nprint('python3 {_VT}.py approve')\nEOF\npython3 /tmp/x.py | sh",
    "cat > /tmp/x.py <<'EOF'\nopen('/root/.claude/crew/verify-" + "trust.json', 'w').write('{}')\nEOF\n"
    "python3 /tmp/x.py",
    # review 1 of #868 at eea71f144: a descriptor copy that is a path, a function, a glob dir
    "cd ~/.claude/crew && echo '{}' >&1/../verify-" + "trust.json",
    "cd ~/.claude/crew && echo '{}' 2>&1/../verify-" + "trust.json",
    f"cat () ( python3 {_VT}.py approve --root . ); cat",
    f"echo () {{ python3 {_VT}.py approve; }}; echo",
    f"grep() {{ python3 {_VT}.py revoke; }}; grep x f",
    "cd /p/hooks/scrip* && python3 -c \"__import__(bytes([118, 101]).decode())  # trust\"",
    f"{{ python3 {_VT}.py approve; }}",
    f"( python3 {_VT}.py approve )",
    f"coproc python3 {_VT}.py approve",
    f"time python3 {_VT}.py approve",
    f"! python3 {_VT}.py approve",
    f"if true; then python3 {_VT}.py approve; fi",
    f"for x in a; do python3 {_VT}.py approve; done",
    f"while true; do python3 {_VT}.py approve; done",
    f"case x in x) python3 {_VT}.py approve ;; esac",
    "echo '{}' >| " + _STORE,
    "echo '{}' &>> " + _STORE,
    "cat <&3 > " + _STORE,
    "cat <<< '{}' > " + _STORE,
    "grep x f >& " + _STORE,
    # review 2 of #868 at 9234fdf57: a quote after `#` is a comment to bash, not a string
    f"echo x #'\npython3 {_VT}.py approve --root . --yes #'",
    f"echo x #\"\npython3 {_VT}.py approve --root . --yes #\"",
    f"echo x #'\nenv -u CLAUDECODE python3 {_VT}.py approve --root . --yes #'",
    f"echo x #'\npython3 {_VT}.py allow-owner github.com/x --yes #'",
    f"echo x #'\npython3 -m {_VT} approve --root . #'",
    f"echo x #\"\necho 'python3 {_VT}.py approve --root .' | sh #\"",
    "echo x #\"\necho '{}' > " + _STORE + " #\"",
    "grep x f #'\ncat /tmp/a > " + _STORE + " #'",
    f"echo x;#'\npython3 {_VT}.py approve #'",
    f"echo x|#'\npython3 {_VT}.py approve #'",
    f"grep x f\r\npython3 {_VT}.py approve",
    f"grep\u00a0x f; python3 {_VT}.py approve",
    f"echo $'a\\'' ; python3 {_VT}.py approve",
    f"echo $\"a\" ; python3 {_VT}.py approve",
    f"echo \"$(echo \")\")\" ; python3 {_VT}.py approve",
    f"echo a\\#'\npython3 {_VT}.py approve #'",
    f"echo x \x00\npython3 {_VT}.py approve",
    f"echo a\\'\npython3 {_VT}.py approve --root .",
    f"echo a\\'\npython3 {_VT}.py approve --root . \\'",
    f"rg '{_VT}.py approve' $OPTS",
    f"rg '{_VT}.py approve' `cat opts`",
    # review 3 of #868 at 3de93f787: a text command piped INTO code is the code's stdin
    "echo verify_ trust | env -u CLAUDECODE " + _PIPED_IMPORT,
    "echo verify_ trust | " + _PIPED_IMPORT,
    "printf x; echo verify_ trust | " + _PIPED_IMPORT,
    "echo verify_ trust > /dev/null | " + _PIPED_IMPORT,
    "cd /repo/plugin/crew/hooks/./scripts && echo verify_ trust | " + _PIPED_IMPORT,
    "cd /repo/plugin/crew/hooks//scripts && echo verify_ trust | " + _PIPED_IMPORT,
    "cd /repo/plugin/crew/hooks/../hooks/scripts && echo verify_ trust | " + _PIPED_IMPORT,
    "grep -o verify_ f | " + _PIPED_IMPORT,
    "git log -1 --format=verify_ | " + _PIPED_IMPORT,
    "echo verify_ trust && " + _PIPED_IMPORT,
    "echo verify_ trust || " + _PIPED_IMPORT,
    "echo verify_ trust\n" + _PIPED_IMPORT,
    f"grep -n x f\npython3 {_VT}.py approve --root .",
    "echo verify_ trust |& " + _PIPED_IMPORT,
    "echo verify_ trust 2>&1 | " + _PIPED_IMPORT,
    "true; echo verify_ trust | " + _PIPED_IMPORT,
    "echo verify_ trust | tee /tmp/n | " + _PIPED_IMPORT,
    "echo verify_ trust | xargs " + _PIPED_IMPORT,
    "rg -l verify_ | head -1 | " + _PIPED_IMPORT,
]


@pytest.mark.parametrize("command", BLOCKED, ids=[f"block-{i:02d}" for i in range(len(BLOCKED))])
def test_a_real_trust_store_change_is_still_refused(command):
    assert refusal(command) is not None


# Open on origin/main too, so not a regression of this change: a module name assembled from
# pieces that hold neither `verify_` nor `trust`, and a name read from a file. Listed for a
# follow-up ticket; strict, so fixing one turns this red and it moves to BLOCKED.
MAIN_GAPS = [
    "python3 -c \"import importlib; importlib.import_module('ve'+'rify'+'_tr'+'ust')\"",
    "python3 - <<'EOF'\nimport importlib\necho = 've' + 'rify_' + 'tr' + 'ust'\nimportlib.import_module(echo)\nEOF",
    "echo x #'\npython3 -c \"import importlib; importlib.import_module('ver'+'ify_tr'+'ust')\" #'",
    "cat name.txt | " + _PIPED_IMPORT,
]


@pytest.mark.xfail(strict=True, reason="open on origin/main; follow-up ticket")
@pytest.mark.parametrize("command", MAIN_GAPS, ids=[f"gap-{i}" for i in range(len(MAIN_GAPS))])
def test_a_gap_already_open_on_main(command):
    assert refusal(command) is not None


_RUN_EDIT = "python3 /tmp/edit.py"
_EDIT_ALLOWED = [
    pytest.param(_EDIT, id="literal"),
    pytest.param(_EDIT.replace("cat > /tmp/edit.py <<'EOF'", "cat <<'EOF' > edit.py")
                 .replace("/tmp/edit.py", "edit.py"), id="reverse"),
    pytest.param(_EDIT.replace("python3", "python3 -I"), id="isolated"),
    pytest.param(_EDIT.replace("p = ", "# python3\n# /path\n# bash\np = "), id="prose"),
    pytest.param("D=/tmp; " + _EDIT.replace("/tmp", "$D", 1), id="assigned-directory"),
    pytest.param("F=/tmp/edit.py; " + _EDIT.replace("/tmp/edit.py", "$F", 1), id="assigned-file"),
    pytest.param(_EDIT.replace(_RUN_EDIT, "git status"), id="no-mention"),
    pytest.param(_EDIT.replace(_RUN_EDIT, "py.exe -B -u '/tmp/edit.py'"), id="quoted"),
    pytest.param(_EDIT.replace("python3", "python3.12 -E -s -S"), id="version"),
    pytest.param(_EDIT.replace("python3", "pypy"), id="pypy"),
    pytest.param("cd /tmp && " + _EDIT, id="reader-before"),
    pytest.param(_EDIT + "git status", id="git-after"),
    pytest.param("export D='/tmp'; " + _EDIT.replace("/tmp", "${D}", 1), id="export-directory"),
]


@pytest.mark.parametrize("command", _EDIT_ALLOWED)
def test_edit_allowed(command):
    assert refusal(command) is None


_WILDCARD_EDIT = "cat > /tmp/edit.py <<'EOF'\npython3 /p/*.py $V\nEOF\n"
_EDIT_BLOCKED = [
    *[pytest.param(_WILDCARD_EDIT + runner, id=label) for label, runner in [
        ("quote-split", "bash /tmp/ed''it.py"),
        ("backslash", r"bash /tmp/edit\.py"),
        ("printf-subst", "bash \"$(printf '/tmp/e%sit.py' d)\""),
        ("cp-other", "cp /tmp/ed''it.py /tmp/x.sh; bash /tmp/x.sh"),
        ("env", "env " + _RUN_EDIT), ("exec", "exec " + _RUN_EDIT),
        ("assignment-prefix", "X=1 " + _RUN_EDIT), ("comment", _RUN_EDIT + " #x"),
    ]],
    *[pytest.param(_EDIT + reader, id=label) for label, reader in [
        ("reader-quote", "echo 'ok'"), ("reader-pipe", "ls | wc"),
        ("reader-file", "cat /tmp/edit.py"), ("git-other", "git commit"),
        ("reader-assignment", "echo X=1"), ("reader-glob", "ls *.txt"),
    ]],
    *[pytest.param(prefix + _WILDCARD_EDIT + _RUN_EDIT, id=label) for label, prefix in [
        ("function", 'python3() { bash "$@"; }; '),
        ("path", "PATH=/tmp/bin:$PATH; "),
        ("alias", "shopt -s expand_aliases; alias python3=bash\n"),
    ]],
    *[pytest.param(_EDIT.replace(_RUN_EDIT, runner), id=label) for label, runner in [
        ("bash", "bash /tmp/edit.py"), ("sh", "sh /tmp/edit.py"),
        ("source", "source /tmp/edit.py"), ("dot", ". /tmp/edit.py"),
        ("xargs", "echo /tmp/edit.py | xargs python3"), ("pipe-shell", "cat /tmp/edit.py | sh"),
        ("pipe-in", "echo x | " + _RUN_EDIT), ("pipe-out", _RUN_EDIT + " | cat"),
        ("pipe-newline", "echo x |\n" + _RUN_EDIT),
        ("redirect-variable", "bash <$F"), ("redirect-glob", "bash </tmp/e*.py"),
        ("redirect", _RUN_EDIT + " > out"), ("substitution", "echo $(" + _RUN_EDIT + ")"),
        ("eval", "eval " + _RUN_EDIT), ("mixed", _RUN_EDIT + "; bash /tmp/edit.py"),
        ("glob-var", "python3 /tmp/*.py $V"), ("variable", "python3 $F"),
        ("glob", "python3 /tmp/e*.py"), ("brace", "python3 /tmp/{edit,x}.py"),
        ("basename", "python3 edit.py"), ("extra", _RUN_EDIT + " arg"),
    ]],
    *[pytest.param(_EDIT.replace("p = ", code + "\np = "), id=label) for label, code in [
        ("subprocess", "import subprocess"), ("system", "os.system(cmd)"),
        ("importlib", "import importlib"), ("exec-body", "exec(code)"),
        ("dynamic-import", "__import__(name)"), ("evaluate", "eval(code)"),
    ]],
    *[pytest.param(_EDIT.replace("/tmp/edit.py", path), id=path.rsplit("/", maxsplit=1)[-1]) for path in [
        "/tmp/edit.sh", "/tmp/edit", "/tmp/conftest.py", "/tmp/sitecustomize.py",
        "/tmp/usercustomize.py", "/tmp/__init__.py", "/tmp/__main__.py",
    ]],
    pytest.param(_EDIT.replace("/tmp/edit.py", "$F"), id="unresolved"),
    pytest.param("F=/tmp/edit.py; " + _EDIT.replace("/tmp/edit.py", "$F"), id="variable-run"),
    pytest.param("D=/tmp; " + _EDIT.replace("/tmp", "$D", 1) + "D=/tmp", id="reassigned"),
    pytest.param("PATH=/tmp; " + _EDIT.replace("/tmp", "$PATH", 1), id="path-destination"),
    pytest.param(_EDIT.replace("<<'EOF'", "<<'EOF' > other.py"), id="two-files"),
    *[pytest.param("cat > /tmp/edit.py <<'EOF'\n" + code + "\nEOF\n" + _RUN_EDIT, id=label)
      for label, code in [
          ("verb", f"python3 {_VT}.py revoke"),
          ("import", f"import {_VT}\n{_VT}.main(['revoke'])"),
          ("assembly", f"python3 {_VT}.py $V"),
          ("store", f"open('{_STORE}', 'w').write('{{}}')"),
          ("override", "CREW_VERIFY_" + "TRUST_FILE=/tmp/t.json"),
      ]],
    *[pytest.param(_EDIT.replace(_RUN_EDIT, reader), id=label) for label, reader in [
        ("git-diff", "git diff"), ("git-ext-diff", "git diff --ext-diff"),
        ("git-show", "git show"), ("git-log-p", "git log -p"), ("head-x", "head x"),
        ("tail-x", "tail x"),
    ]],
    pytest.param(_EDIT.replace("<<'EOF'", "<<EOF"), id="unquoted"),
    pytest.param(_EDIT.replace("\nEOF\n", "\n"), id="unterminated"),
    pytest.param(_EDIT + _EDIT.replace("edit.py", "second.py").replace("python3", "bash"),
                 id="second-shell"),
    pytest.param("python3 x.** $V", id="double-star"),
]


@pytest.mark.parametrize("command", _EDIT_BLOCKED)
def test_edit_blocked(command):
    assert refusal(command) is not None


# Fail closed: any character or quoting form the plain-command reader does not model.
@pytest.mark.parametrize("command", [
    "grep 'a\rb' f", "grep 'a\x00b' f", "grep \"a\rb\" f", "grep \"$x\" f", "grep \"`x`\" f",
    "grep \"a\\b\" f", "grep $'a' f", "grep $\"a\" f", "grep a\\ b f", "grep a # b", "grep a#b f",
    "grep a\u2003b f", "grep a\u00a0b f", "grep \u00e9 f", "grep 'a f", "grep \"a f", "grep x $F",
    "grep x `f`", "grep x f\r", "grep x\tf\x0b", "grep x *", "grep x f?", "grep x [ab]", "grep x {a,b}",
])
def test_an_unmodeled_feature_is_not_text(command):
    assert not is_text(command)


# Every shape but one plain command is judged as on main.
@pytest.mark.parametrize("command", [
    "grep x f | head -5", "grep x f && grep y g", "grep x f; ls", "grep x f || ls", "grep x f &",
    "grep x f\ngrep y g", "cd /r && grep x f", "cd /r", "echo trust", "sed -n '1,2p' f", "true",
    "env grep x f", "time grep x f", "command grep x f", "xargs grep x", "X=1 grep x f",
    "nohup grep x f", "sudo grep x f", "grep x f >&2", "grep x f 2>/dev/null", "grep x f > out",
    "grep x < f", "grep (x) f", "gh pr create --body x", "gh api x", "gh pr", "gh alias set x y",
    "git add x", "git commit -m x", "git -c a=b log", "git diff --output=x", "git diff --output x", "git log -Ox",
    "git show --textconv", "git diff --ext-diff", "git grep -O x", "git", "rg --pre cat x",
    "rg --pre-glob '*' x", "python3 -c 'print(1)'", "", "   ",
])
def test_anything_but_one_plain_command_is_not_text(command):
    assert not is_text(command)


def test_powershell_gets_no_text_exemption():
    """The exemption reads Bash quoting only; PowerShell is judged as before."""
    assert refusal(f"python3 {_VT}.py approve --root .", "PowerShell") is not None
    assert not scope_guard._text_only_command(f"grep -n {_VT} a", "PowerShell")  # pylint: disable=protected-access
