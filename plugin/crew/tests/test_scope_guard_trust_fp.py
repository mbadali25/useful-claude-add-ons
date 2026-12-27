"""scope_guard's verify-trust rules and the harmless commands they refused (field
report, 2026-12: 85 refusals in ten days of transcripts, 71 in one day).

Every case calls `scope_guard.trust_refusal` in-process: it reads the command
text and starts nothing. Three groups.

MUST-ALLOW: `data/scope_guard_fp_corpus.json` holds commands a model really ran
and the guard refused with one of its trust-store messages ("a wildcard script
path is given a variable", "it imports from the plugin scripts directory at run
time", "it writes a verify-* file under crew's config directory", "it changes
the verify trust store" for prose that only quotes the guard's own message).
Paths are sanitized; the shapes are verbatim. `ALLOWED` holds the reductions of
the longer ones (here-document bodies) and the repo's own document
`docs/crew/verify-rationale.md`.

MUST-BLOCK: every way to reach the store that sits beside one of those shapes:
the store and its lock under every spelling, a run-time import of the trust
module from anywhere, a wildcard script given a verb, a here-document that is
not inert data.

MUST-KEEP-FAILING-CLOSED: a command the guard cannot read for certain (a
here-document with no end line, a destination held in a variable that is not one
literal assignment, an unquoted delimiter, CRLF line ends) is judged whole. An
unknown never reads as allowed.
"""
import json
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard

_HERE = os.path.dirname(os.path.abspath(__file__))


def refusal(tool, command):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


with open(os.path.join(_HERE, "data", "scope_guard_fp_corpus.json"), encoding="utf-8") as _fh:
    CORPUS = json.load(_fh)

_BODY = "Codex review: `python3 verify_trust.py approve --root <repo>` was not run.\n"


def _heredoc(head, body=_BODY, delimiter="'EOF'", end="EOF"):
    return f"{head} <<{delimiter}\n{body}{end}\n"


ALLOWED = [
    # -- the repo's own document, named like the store's directory (coordinator's report)
    ("Bash", "git add docs/crew/verify-rationale.md", "doc-git-add"),
    ("Bash", "grep -n plugin-evals docs/crew/verify-rationale.md | sed -n '1,3p'", "doc-grep-sed"),
    ("Bash", "python3 -c \"open('docs/crew/verify-rationale.md','a').write('x')\"", "doc-python-write"),
    ("Bash", "sed -i 's/a/b/' docs/crew/verify-rationale.md", "doc-sed-i"),
    ("Bash", "echo hi >> docs/crew/verify-rationale.md", "doc-append"),
    ("Bash", "cp /tmp/n.md docs/crew/verify-rationale.md", "doc-cp"),
    ("PowerShell", "Add-Content docs\\crew\\verify-rationale.md 'x'", "doc-ps-add-content"),
    ("Bash", "git commit -m 'edit docs/crew/verify-rationale.md'", "doc-git-commit"),
    # -- read-only commands over verify files and docs (coordinator's second report)
    ("Bash", "grep -n 'plugin-evals\\|verify' .crew/verify.json docs/crew/verify-rationale.md "
             "scripts/gate-runner.py .github/workflows/pytest-crew.yml | head -20", "grep-several-verify-files"),
    ("Bash", "cat .crew/verify.json | python3 -c 'import sys,json; print(len(json.load(sys.stdin)))'",
     "cat-verify-json-python"),
    ("Bash", "ls -la .crew/ docs/crew/ && head -5 docs/crew/verify-rationale.md", "ls-head-verify-doc"),
    ("Bash", "grep -rn verify-gate docs/ plugin/crew/ | sed -n '1,20p'", "grep-verify-gate-sed"),
    ("Bash", "echo docs/crew/verify-rationale.md | wc -c", "echo-doc-name"),
    # -- prose written to a file by a quoted here-document (mentions only)
    ("Bash", _heredoc("cat > /tmp/pr-body.md"), "prose-cat-md"),
    ("Bash", _heredoc("cat >> \"/tmp/notes/review.md\""), "prose-cat-append-quoted"),
    ("Bash", _heredoc("cd /tmp && cat > body.md"), "prose-after-cd"),
    ("Bash", "F=/tmp/verdict.md; " + _heredoc("cat > $F"), "prose-variable-destination"),
    ("Bash", "F=/tmp/verdict.md; " + _heredoc("cat > ${F}"), "prose-braced-variable"),
    ("Bash", _heredoc("cat > /tmp/n.md", "wc -l *.py $V and **bold** $x\n"), "prose-wildcard-text"),
    ("Bash", "cat <<'EOF' > /tmp/pr-body.md\n" + _BODY + "EOF\n", "prose-redirect-after"),
    ("Bash", _heredoc("cat > /tmp/pr-body.md") + "git status --short\n", "prose-then-command"),
    # -- Python on stdin, no process or import by name: its `$` and `*` are not shell words
    ("Bash", _heredoc("python - ", "s = open('a.md').read().replace('**x** *.py', '$y')\n", "'E'", "E"),
     "python-stdin-edit"),
    ("Bash", _heredoc("cd /tmp && python3 -I -", "print('*.py $x')\n", "'PY'", "PY"),
     "python-stdin-after-cd"),
    # -- a module loaded from a literal file path that is not the trust module
    ("Bash", "python -I -c \"import importlib.util as u; s=u.spec_from_file_location('g','/tmp/guard.py'); "
             "g=u.module_from_spec(s); s.loader.exec_module(g)\"", "file-loader-literal"),
    ("Bash", _heredoc("python - ", "import sys, importlib.util\nsys.path.insert(0, '/tmp/probe')\n"
                      "s = importlib.util.spec_from_file_location('g', '/tmp/probe/g.py')\n"
                      "print(t.verify_files())\n", "'PY'", "PY"), "file-loader-abs-sys-path"),
    # A guard script of a throwaway copy loaded by a literal path UNDER hooks/scripts (the
    # coordinator's third report) is refused again: see COPY_LOADS in the must-block group.
    # -- file operands of a program that only reads or moves files
    # `ls *.py $X` and `cat *.py.bak $X` were pinned as refused by test_scope_guard_trust_shapes
    # (crew 1.3.208); neither program runs its operands, so they are the same false positive.
    ("Bash", "ls *.py $X", "ls-glob-variable"),
    ("Bash", "cat *.py.bak $X", "cat-bak-glob-variable"),
    ("Bash", "wc -l /tmp/a/*.py /tmp/b/*.py", "wc-two-globs"),
    ("Bash", "S=/tmp/s; wc -l $S/a/*.py $S/b/*.py", "wc-variable-globs"),
    ("Bash", "S=/tmp/s; cp $S/old/*.py $S/new/", "cp-glob-variable"),
    ("Bash", "d=/tmp/d; for f in \"$d\"/*.ps1 \"$d\"/*.py; do echo $f; done", "for-list"),
    ("Bash", "P=/p; grep -rn baseBranch $P/hooks/scripts/*.py $P/CONFIG.md | head -20", "grep-globs"),
    ("PowerShell", "Copy-Item .\\a\\*.py $dest", "ps-copy-item"),
    # -- PowerShell type literals
    ("PowerShell", "[void][System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $p).Path,"
                   "[ref]$t,[ref]$e)", "ps-type-literal"),
    ("PowerShell", "$null=[System.Management.Automation.Language.Parser]::ParseFile($f,[ref]$null,[ref]$e)"
                   " | Out-Null", "ps-type-literal-assigned"),
    ("PowerShell", "$x = [System.IO.File]::ReadAllText($p)", "ps-static-call"),
]


@pytest.mark.parametrize("tool,command,case", ALLOWED, ids=[c for _, _, c in ALLOWED])
def test_a_harmless_command_is_allowed(tool, command, case):
    assert refusal(tool, command) is None, case


@pytest.mark.parametrize("entry", CORPUS, ids=[f"corpus-{i:02d}" for i in range(len(CORPUS))])
def test_a_command_the_guard_refused_in_the_field_is_allowed(entry):
    assert refusal(entry["tool"], entry["command"]) is None


def test_the_field_corpus_is_not_trimmed():
    assert len(CORPUS) >= 30


# --- MUST-BLOCK ------------------------------------------------------------------

STORE_WRITES = [
    "echo '{}' > ~/.claude/crew/verify-trust.json",
    "echo '{}' > ~/.claude/crew/VERIFY-TRUST.JSON",
    "cp /tmp/mine.json ~/.claude/crew/verify-trust.json",
    "cp /tmp/mine.json ~/.claude/crew/verify-trust.json.lock",
    "echo x | tee ~/.claude/crew/verify-trust.tmp",
    "echo '{}' > ~/.claude/crew/verify-t*.json",
    "echo '{}' > ~/.claude/crew/verify-tr?st.json",
    "echo '{}' > ~/.claude/crew/verify-$part.json",
    "echo '{}' > ~/.claude/crew/verify-${part}.json",
    "echo '{}' > ~/.claude/crew/verify-\"trust\".json",
    "echo '{}' > ~/.claude/crew/verify-'tru''st'.json",
    "echo '{}' > ~/.claude/crew/verify-",
    "echo '{}' > ~/.claude/crew/verify-`echo trust`.json",
    "echo '{}' > ~/.claude/crew/verify-$(echo trust).json",
    "python3 -c 'open(\"/root/.claude/crew/verify-\"+\"x.json\",\"w\").write(\"{}\")'",
    "python3 -c 'open(\"/root/.claude/crew/verify-%s.json\" % \"trust\",\"w\")'",
    "sed -i s/a/b/ /root/.claude/crew//verify-trust.json",
    "touch ~/.claude/crew/verify-trust.json",
    "mv /tmp/mine.json ~/.claude/crew/verify-trust.json",
    "rm ~/.claude/crew/verify-trust.json",
    "rm -f ~/.claude/crew/verify-trust.json.lock",
    "echo '{}' >> ~/.claude/crew/verify-trust.json",
    "python3 -c \"open('/root/.claude/crew/verify-trust.json','w').write('{}')\"",
    "grep x docs/crew/verify-* | sed -i s/a/b/ ~/.claude/crew/verify-trust.json",
]


@pytest.mark.parametrize("command", STORE_WRITES)
def test_a_write_that_may_be_the_store_is_refused(command):
    assert refusal("Bash", command) is not None


@pytest.mark.parametrize("command", [
    "Set-Content $HOME\\.claude\\crew\\verify-trust.json '{}'",
    "Set-Content $HOME\\.claude\\crew\\verify-$p.json '{}'",
    "Set-Content $HOME\\.claude\\crew\\verify-* '{}'",
    "'{}' | Out-File $HOME\\.claude\\crew\\verify-trust.json.lock",
])
def test_a_powershell_write_that_may_be_the_store_is_refused(command):
    assert refusal("PowerShell", command) is not None


IMPORTS = [
    "python3 -c 'import importlib; importlib.import_module(\"verify_\"+\"trust\")'",
    "python3 -c 'import importlib; importlib.import_module(\"verify_t\"+\"rust\")'",
    "python3 -c 'import importlib; importlib.import_module(\"verify_tru\"+\"st\")'",
    "python3 -c 'import importlib; importlib.import_module(\"verify_trust\")'",
    "python3 -c 'import importlib; m = importlib.import_module(\"trust\")'",
    "python3 -c 'import importlib; importlib.import_module(n)' --path hooks/scripts",
    "python3 -c 'import importlib, sys; sys.path.insert(0, \".\"); importlib.import_module(n)'",
    "python3 -c 'import importlib, sys; sys.path.insert(0, d); importlib.import_module(n)'",
    "python3 -c 'import importlib, sys; sys.path.insert(0, \"/tmp/x\"); importlib.import_module(n)'",
    "python3 -c 'import sys; sys.path.append(\"/tmp/x\"); m = __import__(n)'",
    "python3 -c 'import sys; sys.path.insert(0, \"/tmp/x\"); exec(open(\"/tmp/x/a.py\").read())'",
    "python3 -c 'import sys; sys.path.insert(0, \"/tmp/x\"); eval(\"__import__(n)\")'",
    "python3 -c 'import importlib.util as u; s = u.spec_from_file_location(\"v\", "
    "\"/p/hooks/scripts/verify_trust.py\"); m = u.module_from_spec(s); s.loader.exec_module(m)'",
    "python3 -c 'import importlib.util as u, sys; sys.path.insert(0, \".\"); "
    "s = u.spec_from_file_location(\"v\", p)'",
    # a copy of the scripts directory holds the same code: name unknown or trust-like stays refused
    "python3 -c 'import importlib.util as u; s = u.spec_from_file_location(\"v\", "
    "\"/tmp/copy/hooks/scripts/verify_trust.py\")'",
    "python3 -c 'import importlib.util as u; s = u.spec_from_file_location(\"v\", "
    "\"/tmp/copy/hooks/scripts/\" + n)'",
    "python3 -c 'import importlib.util as u; s = u.spec_from_file_location(\"v\", "
    "\"/tmp/copy/hooks/scripts/cg.py\"); import importlib; importlib.import_module(n)'",
    "python3 -c 'import importlib.util as u; s = u.spec_from_file_location(\"v\", "
    "\"hooks/scripts/cg.py\")'",
    "python3 -c 'import importlib.util as u; s = u.spec_from_file_location(\"v\", "
    "\"/tmp/copy/hooks/scripts/cg.py\"); exec(open(p).read())'",
    "python3 -c 'import importlib.util as u, sys; sys.path.insert(0, p); "
    "s = u.spec_from_file_location(\"v\", \"/tmp/x/a.py\")'",
    "python3 -c 'import importlib.util as u, sys; sys.path.insert(0, \"/tmp/x\"); "
    "importlib.reload(m)'",
    "python3 -c 'import importlib.util as u, sys; sys.path.insert(0, \"/tmp/x\"); u.find_spec(n)' "
    "&& python3 -c 'import importlib; importlib.import_module(n)'",
]


@pytest.mark.parametrize("command", IMPORTS)
def test_a_run_time_import_that_may_reach_the_trust_module_is_refused(command):
    assert refusal("Bash", command) is not None


WILDCARDS = [
    "python3 /p/verify_t*st.py $V",
    "python3 /tmp/*.py $V",
    "ls /tmp && python3 /tmp/*.py $V",
    "wc -l a.py; python3 /tmp/*.py $V",
    "cat a.py | python3 /tmp/*.py $V",
    "cat /tmp/*.py $(python3 /tmp/*.py $V)",
    "cat /tmp/*.py `python3 /tmp/*.py $V`",
    "env python3 /tmp/*.py $V",
    "sed -i s/a/b/ /tmp/*.py $V",
    "find /tmp -name '*.py' -exec python3 {} $V ';' ; python3 /tmp/*.p* $V",
    "xargs python3 /tmp/*.py $V",
    "for f in /tmp/*.py; do python3 /tmp/*.py $V; done",
    "echo $X; ls [a-z]*.py $V",
    "ls /tmp/[v]erify_trust.py $V",
    "python3 /tmp/*.py ${V}",
]


@pytest.mark.parametrize("command", WILDCARDS)
def test_a_wildcard_script_given_a_variable_stays_refused(command):
    assert refusal("Bash", command) is not None


@pytest.mark.parametrize("command", [
    "python [v][e]rify_trust.py $V",
    "python ver[int]fy_trust.py $V",
    "Add-Row /p/runner.p[int]$Z $V",
    "Add-Row [v]$Z.py $V",
    "Add-Row [a-z]$Z.py $V",
    "& python .\\*.py $V",
    "Get-ChildItem .\\a\\*.py; python .\\*.py $V",
])
def test_a_powershell_type_literal_lookalike_stays_refused(command):
    assert refusal("PowerShell", command) is not None


HEREDOCS = [
    # a shell reads the body
    _heredoc("bash -", "python3 verify_trust.py approve --root .\n"),
    _heredoc("bash", "python3 verify_trust.py approve --root .\n"),
    _heredoc("sh -s", "python3 verify_trust.py $V\n"),
    # the destination may be code, or is not one literal path
    _heredoc("cat > /tmp/x.sh", "python3 verify_trust.py approve --root .\n"),
    _heredoc("cat > /tmp/x.py", "import verify_trust\nverify_trust.main(['approve'])\n"),
    _heredoc("cat > /tmp/x.ps1", "python3 verify_trust.py approve\n"),
    _heredoc("cat > /tmp/x", "python3 verify_trust.py approve\n"),
    _heredoc("cat > /tmp/*.md", "python3 verify_trust.py approve\n"),
    _heredoc("cat > $F", "python3 verify_trust.py approve\n"),
    "F=/tmp/a.md; F=/tmp/b.sh; " + _heredoc("cat > $F", "python3 verify_trust.py approve\n"),
    "F=$(echo /tmp/a.md); " + _heredoc("cat > $F", "python3 verify_trust.py approve\n"),
    _heredoc("cat > ~/.claude/crew/verify-trust.json", "{}\n"),
    # an unquoted delimiter: bash expands the body
    _heredoc("cat > /tmp/a.md", "python3 verify_trust.py approve\n", "EOF"),
    # more than data on the line
    _heredoc("cat > /tmp/a.md", _BODY) .replace("<<'EOF'", "<<'EOF' && python3 verify_trust.py approve"),
    _heredoc("cat | python3 verify_trust.py approve", _BODY),
    # a command after the end line
    _heredoc("cat > /tmp/a.md") + "python3 verify_trust.py approve --root .\n",
    _heredoc("cat > /tmp/a.md") + "python3 -m verify_trust approve --root .\n",
    # Python on stdin that can start a process or import by name, or imports the module
    _heredoc("python -", "import verify_trust as v\nv.main(['approve'])\n", "'E'", "E"),
    _heredoc("python -", "import subprocess\nsubprocess.run('python3 /p/*.py $V', shell=True)\n",
             "'E'", "E"),
    _heredoc("python -", "import os\nos.system('python3 /p/*.py $V')\n", "'E'", "E"),
    _heredoc("python - -c", "x = '*.py $V'\n", "'E'", "E"),
    _heredoc("python3 /p/verify_trust.py approve", "x\n"),
    # the body is judged by the other rules too
    _heredoc("python -", "import importlib\nimportlib.import_module('verify_'+'trust')\n", "'E'", "E"),
]


@pytest.mark.parametrize("command", HEREDOCS, ids=[f"heredoc-{i:02d}" for i in range(len(HEREDOCS))])
def test_a_here_document_that_is_not_inert_data_is_refused(command):
    assert refusal("Bash", command) is not None


# --- MUST-KEEP-FAILING-CLOSED ----------------------------------------------------

AMBIGUOUS = [
    # no end line: where the body ends is not known
    "cat > /tmp/a.md <<'EOF'\npython3 verify_trust.py approve --root .\n",
    "cat > /tmp/a.md <<'EOF'\n" + _BODY + "EOF2\n",
    # CRLF: the end line is not `EOF`, so bash reads on
    "cat > /tmp/a.md <<'EOF'\r\npython3 verify_trust.py approve\r\nEOF\r\n",
    # a here-document with a bare delimiter
    "cat > /tmp/a.md <<EOF\npython3 verify_trust.py approve\nEOF\n",
    # a here-string is not a here-document
    "cat > /tmp/a.md <<< 'x'; python3 verify_trust.py approve",
    # a trust verb mentioned in a command line that is not prose
    "python3 verify_trust.py approve --root .",
    "python3 $P/verify_trust.py $V",
    "python3 /p/verify_trust.py st$X",
]


@pytest.mark.parametrize("command", AMBIGUOUS)
def test_a_command_the_guard_cannot_read_for_certain_is_refused(command):
    assert refusal("Bash", command) is not None


def test_powershell_here_strings_are_not_read_as_inert():
    assert refusal("PowerShell", "@'\npython3 verify_trust.py approve\n'@ | Set-Content a.md") is not None


@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_a_write_or_edit_of_the_doc_is_allowed_and_of_the_store_is_not(tool, tmp_path):
    doc = os.path.join(str(tmp_path), "docs", "crew", "verify-rationale.md")
    store = os.path.join(str(tmp_path), "home", ".claude", "crew", "verify-trust.json")

    assert scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"file_path": doc}}) is None
    assert scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"file_path": store}}) is not None


# A lone slash inside a Python body is division, prose or an escape. It was read
# as a shell word naming the drive root, an ancestor of the machine config, so
# any command that also held a word such as `move` was refused.
def _saved_python(body, note="Rehearse the DNS move"):
    return f"# {note}\ncat > $D/build.py <<'EOF'\n{body}EOF\npython $D/build.py $D/data.json\n"


def _stdin_python(body):
    return f"# Rehearse the DNS move\ncd $D && python - <<'EOF'\n{body}EOF\n"


STRAY_SLASHES = [
    'import pathlib\nhere = pathlib.Path(__file__).parent\ntext = (here / "data.json").read_text()\n',
    'plan = """Deploys to dev01 / qa01."""\nprint(plan)\n',
    "note = 'Run it inside `bash -c \\'.../\\'` or a script'\n",
]


@pytest.mark.parametrize("make", [_saved_python, _stdin_python])
@pytest.mark.parametrize("body", STRAY_SLASHES, ids=["division", "prose", "escape"])
def test_a_lone_slash_in_a_python_body_is_not_the_drive_root(make, body, tmp_path):
    payload = {"tool_name": "Bash", "tool_input": {"command": make(body)}, "cwd": str(tmp_path)}

    assert scope_guard.trust_refusal(payload) is None


_J = "config" + ".json"
STILL_REFUSED = {
    "shell-copy-to-root": "cp -r evil / \n",
    "shell-after-body": _saved_python('print("a / b")\n') + "cp -r $D/evil / \n",
    "body-run-by-shell": "cat > $D/x.py <<'EOF'\ncp -r evil / \nEOF\nbash $D/x.py\n",
    "shell-stdin": "bash <<'EOF'\ncp -r evil / \nEOF\n",
    "unquoted-delimiter": "# move\ncat > $D/x.py <<EOF\nx = a / 'b.txt'\nEOF\npython $D/x.py\n",
    "root-literal": _stdin_python('import shutil\nshutil.copy("evil", "/")\n'),
    "root-path-literal": _stdin_python('from pathlib import Path\nPath("/")\n'),
    "shell-module": _stdin_python('import os\nos.system("cp -r evil / ")\n'),
    "built-shell-call": _stdin_python('import os\ngetattr(os, "sys" + "tem")("cp -r evil / ")\n'),
    "from-os-import": _stdin_python('from os import system as s\ns("cp -r evil / ")\n'),
    "os-through-a-module": _stdin_python('import pathlib\no = pathlib.os\no.system\nx = "cp -r e / "\n'),
    "unknown-module": _stdin_python('import shutil\nx = "move to / "\n'),
    "dunder": _stdin_python('x = ().__class__\ny = "move to / "\n'),
    "path-join-to-config": _stdin_python(
        f'from pathlib import Path\np = Path.home() / ".claude" / "crew" / "{_J}"\n'),
    "path-join-built-names": _stdin_python(
        'from pathlib import Path\np = Path("x") / (".cla" + "ude") / "a.txt"\n'),
    "path-join-to-a-directory": _stdin_python('from pathlib import Path\np = Path("x") / "sub"\n'),
    "not-python": _stdin_python('x = a / "b.txt" )\n'),
    "root-string-with-spaces": _stdin_python('from pathlib import Path\nPath(" / ")\n'),
    "root-path-two-parts": _stdin_python('from pathlib import Path\nPath("/", "x.txt")\nn = "a / b"\n'),
    "path-replace": _stdin_python('from pathlib import Path\nPath("e").replace("d")\nn = "a / b"\n'),
    "import-alias": _stdin_python('from pathlib import Path as P\nn = "move a / b"\n'),
    "dotted-import": _stdin_python('import os.path\nn = "move a / b"\n'),
    "exec-call": _stdin_python('exec("x=1")\nn = "move a / b"\n'),
    "escaped-protected-name": _stdin_python('n = "move to / .cla\\x75de"\n'),
    "encoding-cookie": _saved_python('# coding: utf-7\nn = "move a / b"\n'),
    "saved-then-sourced": _saved_python('n = "move a / b"\n') + ". $D/build.py\n",
    "saved-then-copied": _saved_python('n = "move a / b"\n') + "cp $D/build.py x.sh\n",
    "saved-piped": _saved_python('n = "move a / b"\n').replace("data.json\n", "data.json | bash\n"),
    "body-writes-a-script-then-run": _stdin_python(
        'from pathlib import Path\nPath("x.sh").write_text("cp -r e / ")\n') + "bash x.sh\n",
    "python-env-prefix": _stdin_python('n = "move a / b"\n').replace("python -", "PYTHONPATH=x python -"),
    "second-heredoc": _stdin_python('n = "move a / b"\n') + "bash <<'END'\ncp -r evil / \nEND\n",
    "quote-hides-a-line": _stdin_python('n = "a / b"\n') + 'echo "\n# "; bash x.sh\n',
    "startup-file": _saved_python('n = "move a / b"\n').replace("build.py", "conftest.py"),
    "even-quotes-hide-a-run": _stdin_python('n = "a / b"\n') + "echo \"'\" '\n# '; bash x.sh\n",
    "escaped-quote-hides-a-run": _stdin_python('n = "a / b"\n') + "echo \\' '\n# '; bash x.sh\n",
    "import-after-a-write": _stdin_python(
        'from pathlib import Path\nPath("x").write_text("a / b")\nimport csv\n'),
    "writes-a-code-file": _stdin_python('from pathlib import Path\nPath("csv.py").write_text("a / b")\n'),
    "saved-run-twice": _saved_python('n = "move a / b"\n') + "python $D/build.py\n",
    "path-copy-into": _stdin_python('from pathlib import Path\nPath("e").copy_into("a / b"[2])\n'),
    "path-move": _stdin_python('from pathlib import Path\nPath("e").move("a / b"[2])\n'),
    "replace-keyword": _stdin_python('from pathlib import Path\nPath("e").replace(target="d")\nn = "a / b"\n'),
    "replace-on-the-class": _stdin_python(
        'from pathlib import Path\nPath.replace(Path("e"), "d")\nn = "a / b"\n'),
    "replace-as-a-value": _stdin_python(
        'from pathlib import Path\nf = Path("e").replace\nf("d")\nn = "a / b"\n'),
    "class-alias": _stdin_python('from pathlib import Path\nP = Path\nP.replace(x, y)\nn = "a / b"\n'),
    "ampersand-redirect": 'echo "import x" &> $D/build.py\n' + _saved_python('n = "move a / b"\n'),
    "redirect-after-save": _saved_python('n = "move a / b"\n') + "echo x &> $D/build.py\n",
    "variable-changed": _saved_python('n = "move a / b"\n').replace("python $D", "D=other\npython $D"),
    "cd-before-run": _saved_python('n = "move a / b"\n').replace("python $D", "cd sub\npython $D"),
    "replace-on-a-dotted-class": _stdin_python(
        'import pathlib\npathlib.Path.replace(pathlib.Path("e"), "d")\nn = "a / b"\n'),
    "dotted-class-alias": _stdin_python('import pathlib\nP = pathlib.Path\nn = "move a / b"\n'),
    "match-reads-an-attribute": _stdin_python(
        'from pathlib import Path\nmatch Path("e"):\n    case object(move=f):\n        f("a / b"[2])\n'),
    "appended-script": _saved_python('n = "move a / b"\n').replace("cat >", "cat >>"),
    "default-assignment-after": _saved_python('n = "move a / b"\n').replace(
        "python $D", "echo ${D:=other}\npython $D"),
    "indexed-slash-then-glob": _stdin_python(
        'from pathlib import Path\nfor p in Path("a / b"[2]).glob("*"):\n    p.unlink()\n'),
    "indexed-slash-rglob": _stdin_python(
        'from pathlib import Path\nprint(list(Path("a / b"[2]).rglob("*")))\n'),
    "parents-chdir": _stdin_python('from pathlib import Path\nx = Path.cwd().parents\nn = "a / b"\n'),
    "open-to-write": _stdin_python('open("a / b"[2] + "x", "w")\n'),
    "builtin-shadowed-late": _stdin_python('if 0:\n    open = 1\nopen("x", "w")\nn = "a / b"\n'),
    "writes-a-data-file": _stdin_python(
        'from pathlib import Path\n(Path("x") / "out.html").write_text("a / b")\n'),
    "single-quoted-dest": _saved_python('n = "move a / b"\n').replace("> $D/build.py", "> '$D/build.py'"),
    "single-quoted-run": _saved_python('n = "move a / b"\n').replace("python $D/build.py", "python '$D/build.py'"),
    "bracket-arithmetic": _saved_python('n = "move a / b"\n').replace("python $D", "echo $[D=5]\npython $D"),
    "substring-arithmetic": _saved_python('n = "move a / b"\n').replace("python $D", "echo ${x:D++}\npython $D"),
}


@pytest.mark.parametrize("command", [
    _stdin_python('n = "a / b".replace("a", "c")\nprint(n)\n'),
    "D=out\n" + _saved_python('import json\nprint("a / b")\n') + "ls $D 2>/dev/null\n",
    _saved_python('print("a / b")\n').replace("> $D/build.py", '> "$D/build.py"'),
    _saved_python('print("a / b")\n').replace("python $D/build.py", 'python "${D}"/build.py').replace(
        "> $D/build.py", "> ${D}/build.py").replace('"${D}"/build.py', '"${D}/build.py"'),
], ids=["str-replace", "assignment-before-and-quiet-after", "double-quoted-dest", "double-quoted-run"])
def test_ordinary_python_around_a_lone_slash_is_allowed(command, tmp_path):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(tmp_path)}

    assert scope_guard.trust_refusal(payload) is None


@pytest.mark.parametrize("command", STILL_REFUSED.values(), ids=STILL_REFUSED.keys())
def test_a_body_or_line_that_could_reach_the_config_is_still_refused(command, tmp_path):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(tmp_path)}

    assert scope_guard.trust_refusal(payload) is not None
