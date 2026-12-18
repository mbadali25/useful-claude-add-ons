"""scope_guard's verify-trust rules read TEXT as text (CLDDEV-179, CLDDEV-186, CLDDEV-202).

The trust rules refused read-only commands whose pattern or message only
mentioned the store, the trust module or a run-time import (`grep -n 'importlib'
a.py && grep -n trust b.py`, a commit message, a PR body), and a dynamic import
anywhere in a command beside the word `trust`, `verify_` or `sys.path` anywhere
else in it. Every case calls `scope_guard.trust_refusal` in-process: it reads
the command text and starts nothing.

MUST-ALLOW: a Bash command made only of programs that run nothing they are
given (`grep`, `rg` without `--pre`, `cat`, `head`, `tail`, `wc`, `ls`, `echo`,
`cut`, `cd`, `true`, `sed -n 'N,Mp'`, a few read or commit `git` subcommands,
`gh pr|issue|api`), with no substitution, variable, redirect or here-document;
and code whose dynamic import names neither the trust module, a piece of its
name, crew's scripts directory nor a `sys.path` it cannot read.

MUST-BLOCK: a real trust verb call, a write into the store's directory, the
store override, a trust call built at run time, and any of them chained after,
piped from or substituted into an allowed command.
"""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


_VT = "verify" + "_trust"
_PROBE = ("cat > /tmp/probe/probe.py <<'EOF'\n"
          "import sys, os\n"
          "t = os.path.join(sys.argv[1], 'plugin/obsidian-vault/hooks/scripts/_test/test_memory_ops.py')\n"
          "src = open(t, encoding='utf-8').read()\n"
          "g = {'__file__': t, '__name__': 'probe'}\n"
          "exec(compile(src, t, 'exec'), g)\n"
          "EOF\n"
          "python3 /tmp/probe/probe.py /repo\n")

_EDIT = ("cat > /tmp/edit.py <<'EOF'\n"
         "p = 'docs/a.md'\n"
         "s = open(p).read()\n"
         "s = s.replace('stops the clock.** `DELETE` $x', 'y')\n"
         "open(p, 'w').write(s)\n"
         "EOF\n"
         "python3 /tmp/edit.py\n")

ALLOWED = [
    ("grep -rn 'crew/verify-trust' plugin/ docs/ | head -5", "grep-store-dir"),
    ("grep -n '~/.claude/crew/verify-trust.json' README.md", "grep-store-path"),
    ("rg -n 'sys.path|verify_|trust' plugin/crew/hooks/scripts/scope_guard.py | head -5", "rg-words"),
    ("rg -n \"exec\\(|importlib\" plugin/crew/hooks/scripts | grep -c trust", "rg-exec-then-grep-trust"),
    ("grep -n 'importlib' a.py && grep -n trust b.py", "grep-importlib-and-trust"),
    (f"grep -n '{_VT}.py approve' .work/guard-tightness.md", "grep-verb-text"),
    (f"grep -rn '{_VT}.py revoke\\|allow-owner' docs/ 2>/dev/null | sed -n '1,20p'", "grep-verbs-sed"),
    ("cat docs/a.md | grep -n 'exec( importlib sys.path trust'", "cat-grep-words"),
    ("git commit -m 'scope guard: exec( beside trust in a grep is text'", "commit-message"),
    (f"git log --oneline --grep='{_VT} approve' -5", "git-log-grep-verb"),
    ("gh pr create --title t --body 'exec( and importlib beside trust and sys.path'", "pr-body"),
    (f"echo 'owner runs: python3 {_VT}.py approve --root <repo>'", "echo-instructions"),
    ("cd /repo && grep -c verify_ a.py && wc -l b.py", "cd-grep-wc"),
    # code whose dynamic import names nothing of the trust module or crew's scripts
    ("python3 -c \"import importlib.metadata as m; print(m.version('pytest'))\"; echo trust",
     "importlib-metadata-then-echo"),
    ("grep -c verify_ a.py && python3 -c 'exec(\"print(1)\")'", "grep-then-exec"),
    ("python3 -c \"import importlib.util as u; s=u.spec_from_file_location('sg','/tmp/x/scope_guard.py'); "
     "g=u.module_from_spec(s); s.loader.exec_module(g); print(g.trust_refusal({}))\"",
     "loader-calls-trust-refusal"),
    (_PROBE, "wf_1ba09d89-review-probe"),
    # CLDDEV-202: markdown inside a Python file written by a quoted here-document
    (_EDIT, "clddev-202-py-heredoc-markdown"),
    ("cat <<'EOF' > /tmp/edit.py\nx = 'stops the clock.** `DELETE` $x'\nEOF\npython3 /tmp/edit.py",
     "clddev-202-redirect-after"),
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
    "grep x f > ~/.claude/crew/verify-trust.json",
    "cat /tmp/x > ~/.claude/crew/verify-trust.json",
    "echo '{}' > ~/.claude/crew/verify-trust.json",
    "echo '{}' >> ~/.claude/crew/verify-trust.json.lock",
    "sed -n 'w /root/.claude/crew/verify-trust.json' f",
    "cp /tmp/x.json ~/.claude/crew/verify-trust.json",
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
    "python3 -c \"import importlib; importlib.import_module('ve'+'rify'+'_tr'+'ust')\"",
    # a here-document body line that looks like a text command is still code
    "python3 - <<'EOF'\nimport importlib\necho = 've' + 'rify_' + 'tr' + 'ust'\nimportlib.import_module(echo)\nEOF",
    "python3 -c 'import importlib.util as u; s = u.spec_from_file_location(\"v\", "
    "\"/tmp/copy/hooks/scripts/cg.py\")'",
    "python3 -c 'import importlib.util as u; s = u.spec_from_file_location(\"v\", "
    "\"/repo/plugin/crew/hooks/scripts/cg.py\")'",
    "python3 -c 'import sys; sys.path.insert(0, d); m = __import__(n)'",
    # a here-document body is Python only when it goes to a literal .py file and reaches
    # nothing; the verb, import and store rules read it whole
    _EDIT + "python3 /tmp/*.py $V\n",
    "cat > /tmp/x.sh <<'EOF'\npython3 /tmp/*.py $V\nEOF\nbash /tmp/x.sh",
    "cat > /tmp/x.py <<'EOF'\nimport subprocess\nsubprocess.run('python3 /p/*.py $V', shell=True)\nEOF\n"
    "python3 /tmp/x.py",
    "cat > $F <<'EOF'\nx = '*.py $V'\nEOF\npython3 $F",
    f"cat > /tmp/x.py <<'EOF'\nimport {_VT}\n{_VT}.main(['approve'])\nEOF\npython3 /tmp/x.py",
    f"cat > /tmp/x.py <<'EOF'\nprint('python3 {_VT}.py approve')\nEOF\npython3 /tmp/x.py | sh",
    "cat > /tmp/x.py <<'EOF'\nopen('/root/.claude/crew/verify-trust.json', 'w').write('{}')\nEOF\n"
    "python3 /tmp/x.py",
    # review of #868 at eea71f144: a descriptor copy that is a path, a function, a glob dir
    "cd ~/.claude/crew && echo '{}' >&1/../verify-trust.json",
    "cd ~/.claude/crew && echo '{}' 2>&1/../verify-trust.json",
    f"cat () ( python3 {_VT}.py approve --root . ); cat",
    f"echo () {{ python3 {_VT}.py approve; }}; echo",
    f"grep() {{ python3 {_VT}.py revoke; }}; grep x f",
    "cd /p/hooks/scrip* && python3 -c \"__import__(bytes([118, 101]).decode())  # trust\"",
    # sibling grammar and redirect forms found while fixing those
    f"{{ python3 {_VT}.py approve; }}",
    f"( python3 {_VT}.py approve )",
    f"coproc python3 {_VT}.py approve",
    f"time python3 {_VT}.py approve",
    f"! python3 {_VT}.py approve",
    f"if true; then python3 {_VT}.py approve; fi",
    f"for x in a; do python3 {_VT}.py approve; done",
    f"while true; do python3 {_VT}.py approve; done",
    f"case x in x) python3 {_VT}.py approve ;; esac",
    "echo '{}' >| ~/.claude/crew/verify-trust.json",
    "echo '{}' &>> ~/.claude/crew/verify-trust.json",
    "cat <&3 > ~/.claude/crew/verify-trust.json",
    "cat <<< '{}' > ~/.claude/crew/verify-trust.json",
    "grep x f >& ~/.claude/crew/verify-trust.json",
    # review 2 of #868 at 9234fdf57: a quote after `#` is a comment to bash, not a string
    f"echo x #'\npython3 {_VT}.py approve --root . --yes #'",
    f"echo x #\"\npython3 {_VT}.py approve --root . --yes #\"",
    f"echo x #'\nenv -u CLAUDECODE python3 {_VT}.py approve --root . --yes #'",
    f"echo x #'\npython3 {_VT}.py allow-owner github.com/x --yes #'",
    f"echo x #'\npython3 -m {_VT} approve --root . #'",
    f"echo x #\"\necho 'python3 {_VT}.py approve --root .' | sh #\"",
    "echo x #\"\necho '{}' > ~/.claude/crew/verify-trust.json #\"",
    "grep x f #'\ncat /tmp/a > ~/.claude/crew/verify-trust.json #'",
    "echo x #'\npython3 -c \"import importlib; importlib.import_module('ver'+'ify_tr'+'ust')\" #'",
    f"echo x;#'\npython3 {_VT}.py approve #'",
    f"echo x|#'\npython3 {_VT}.py approve #'",
    # siblings: a character the segmenter does not model makes the command not text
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
]


@pytest.mark.parametrize("text", [
    "grep 'a\rb' f", "grep 'a\x00b' f", "grep \"a\rb\" f", "echo \"$x\"", "echo \"`x`\"",
    "echo $'a'", "echo $\"a\"", "echo a\\ b", "echo a # b", "echo a\u2003b", "echo 'a", "echo \"a",
])
def test_the_segmenter_reads_an_unmodeled_feature_as_unknown(text):
    assert scope_guard._bash_segments(text) is None  # pylint: disable=protected-access


@pytest.mark.parametrize("command", [
    "grep -n x f >&2",
    "grep -n x f 2>&1 | head -3",
    "grep -n verify_ f 2>/dev/null",
    "echo 'a (b) {c}' && grep -n 'f(x)' a.py",
    "grep -n '# importlib trust' a.py",
    f"git commit -m 'fix #12: a grep for {_VT}.py approve is text'",
    "rg -n \"exec\\(|# sys.path\" a.py",
])
def test_a_harmless_descriptor_redirect_or_quoted_bracket_stays_text(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", BLOCKED, ids=[f"block-{i:02d}" for i in range(len(BLOCKED))])
def test_a_real_trust_store_change_is_still_refused(command):
    assert refusal(command) is not None


def test_powershell_gets_no_text_exemption():
    """The exemption reads Bash quoting only; PowerShell is judged as before."""
    assert refusal(f"python3 {_VT}.py approve --root .", "PowerShell") is not None
