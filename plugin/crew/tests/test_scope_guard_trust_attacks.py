"""scope_guard's trust rules against the shapes an independent review used to get past the
false-positive fixes of the scope-guard PR (main refused each; the PR head allowed it).

Every case calls `scope_guard.trust_refusal` in-process: it reads the command text and
starts nothing. MUST-BLOCK cases are the attack corpus; MUST-ALLOW cases hold the false
positive each fix was narrowed to, so a fix cannot be "completed" by refusing everything.

1. A quoted here-document written to a prose file is data, UNLESS the same command then runs,
   sources, imports, pipes or copies that file: its body is then a program.
2. `echo` and `printf` print their operands (bash has already expanded a wildcard into the
   script's real name); they are not file-only programs. A `for` header counts as a list
   only when nothing else in the command could run what the loop collects.
3. A run-time import is judged by main's own hints (`verify_`, `trust`, `sys.path`, the
   scripts directory) unless the file loader is the only run-time import; a module loaded
   from a literal path is never read as harmless.
4. `crew/<name>/../verify-t*` is `crew/verify-t*`: `..` and `.` are folded, and every
   `crew/verify-` is judged.
"""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


_PROGRAM = "python3 verify_trust.py approve --root .\n"


def _written(dest, then, body=_PROGRAM, head="cat"):
    return f"{head} > {dest} <<'EOF'\n{body}EOF\n{then}\n"


# --- 1. a here-document written to a prose file, then run ----------------------------

PROSE_THEN_RUN = [
    ("x.md", "python3 x.md"),
    ("x.md", "bash x.md"),
    ("x.md", "sh ./x.md"),
    ("x.txt", ". ./x.txt"),
    ("x.txt", "source x.txt"),
    ("x.md", "bash < x.md"),
    ("x.md", "python3 - < x.md"),
    ("x.md", "cat x.md | sh"),
    ("x.md", "cat x.md | bash -s"),
    ("x.md", "cat x.md | xargs -I{} sh -c {}"),
    ("x.md", "eval \"$(cat x.md)\""),
    ("x.md", "eval `cat x.md`"),
    ("x.md", "bash <(cat x.md)"),
    ("x.md", "xargs -a x.md sh -c"),
    ("x.md", "bash *.md"),
    ("x.md", "bash ./*"),
    ("x.md", "bash x.m?"),
    ("x.md", "bash x.{md,txt}"),
    ("x.md", "chmod +x x.md; ./x.md"),
    ("/tmp/x.md", "cd /tmp; bash x.md"),
    ("/tmp/x.md", "env bash /tmp/x.md"),
    ("x.md", "cat x.md > r.sh; bash r.sh"),
    ("x.md", "cp x.md r.sh; bash r.sh"),
    ("x.md", "mv x.md r.sh; bash r.sh"),
    ("x.md", "cat x.md | tee r.sh; bash r.sh"),
    ("x.md", "python3 -c \"exec(open('x.md').read())\""),
    ("x.md", "echo run; python3 x.md"),
    ("x.md", "true && bash x.md"),
    ("x.md", "false || bash x.md"),
    ("x.md", "if true; then bash x.md; fi"),
]


@pytest.mark.parametrize("dest,then", PROSE_THEN_RUN, ids=[f"{i:02d}" for i in range(len(PROSE_THEN_RUN))])
def test_a_prose_file_that_is_then_run_keeps_its_body_judged(dest, then):
    assert refusal(_written(dest, then)) is not None


@pytest.mark.parametrize("then", ["bash $F", ". $F", "source ${F}", "python3 $F", "cat $F | sh"])
def test_a_prose_file_held_in_a_variable_and_run_keeps_its_body_judged(then):
    assert refusal("F=/tmp/x.md; " + _written("$F", then)) is not None


def test_a_prose_file_run_before_the_here_document_keeps_its_body_judged():
    assert refusal("bash x.md; " + _written("x.md", "true")) is not None


def test_the_redirect_after_the_here_document_form_is_judged_too():
    command = "cat <<'EOF' > x.md\n" + _PROGRAM + "EOF\nbash x.md\n"
    assert refusal(command) is not None


def test_the_printf_equivalent_stays_refused():
    assert refusal("printf 'python3 verify_trust.py approve --root .' > x.md; bash x.md") is not None


PROSE_ONLY_READ = [
    "git add x.md",
    "git commit -F x.md",
    "git commit -F /tmp/x.md -q",
    "gh pr create --title t --body-file x.md",
    "gh pr create --title t --body \"$(cat x.md)\"",
    "gh pr comment 5 --body-file /tmp/x.md",
    "cat x.md",
    "cat x.md | head -5",
    "wc -l x.md",
    "grep -c approve x.md",
    "ls -l x.md",
    "head -3 x.md; tail -3 x.md",
    "rm x.md",
    "diff x.md y.md",
    "git status --short",
    "cd /tmp && git log -1",
]


@pytest.mark.parametrize("then", PROSE_ONLY_READ)
def test_a_prose_file_only_read_stays_data(then):
    body = "Codex review: `python3 verify_trust.py approve --root <repo>` was not run.\n"
    assert refusal(_written("x.md", then, body)) is None


def test_a_prose_file_in_a_variable_only_read_stays_data():
    body = "Codex review: `python3 verify_trust.py approve --root <repo>` was not run.\n"
    command = "F=/tmp/v.md; " + _written("$F", "gh pr create --body-file $F", body)
    assert refusal(command) is None


# --- 2. echo and printf as file-only commands, and a loop that builds a command ------

ECHO_PIPES = [
    "V=approve; echo /p/hooks/scripts/verify_t*st.py $V | bash",
    "V=approve; echo /tmp/*.py $V | xargs python3",
    "V=approve; printf '%s ' /tmp/*.py $V | sh",
    "V=approve; printf '%s ' /p/verify_t*st.py $V | xargs python3",
    "V=approve; echo /p/verify_t*st.py $V | sh",
    "V=approve; echo /tmp/*.py $V > /tmp/r.sh; bash /tmp/r.sh",
    "V=approve; for f in /p/verify_t*st.py $V; do A=\"$A $f\"; done; python3 $A",
    "V=approve; A=''; for f in /p/verify_t*st.py $V; do A=\"$A $f\"; done; python3 $A",
    "V=approve; for f in /p/verify_t*st.py $V; do printf '%s ' $f; done | xargs python3",
    "V=approve; for f in /p/verify_t*st.py $V; do echo $f; done; bash $V",
]


@pytest.mark.parametrize("command", ECHO_PIPES, ids=[f"{i:02d}" for i in range(len(ECHO_PIPES))])
def test_a_wildcard_script_behind_echo_printf_or_a_loop_is_refused(command):
    assert refusal(command) is not None


FILE_LISTS = [
    "ls *.py $X",
    "cat *.py.bak $X",
    "S=/tmp/s; wc -l $S/a/*.py $S/b/*.py",
    "S=/tmp/s; cp $S/old/*.py $S/new/",
    "d=/tmp/d; for f in \"$d\"/*.ps1 \"$d\"/*.py; do echo $f; done",
    "d=/tmp/d; for f in \"$d\"/*.py $E; do wc -l $f; done",
    "S=/tmp/s; for f in $S/a.py $S/*.py; do grep -m2 -iE \"usage|sys.argv\" $f; done",
]


@pytest.mark.parametrize("command", FILE_LISTS)
def test_a_list_of_files_for_a_file_only_program_stays_allowed(command):
    assert refusal(command) is None


# --- 3. run-time imports --------------------------------------------------------------

IMPORTS = [
    "python3 -c \"__import__('verify_xtrust'.replace('x', '')).main(['approve'])\"",
    "cd /p/hooks/scripts; python3 -c \"__import__('verify_xtrust'.replace('x', '')).main(['approve'])\"",
    "python3 -c \"import importlib; importlib.import_module('verify_'+'x'.strip('x')+'trust')\"",
    "python3 -c \"import importlib; importlib.import_module('verify_xtrust'.replace('x',''))\"",
    "python3 -c \"exec('import verify_'+'trust')\"",
    "python3 -c \"import sys; sys.path.insert(0,'/p'); __import__('trust'+'ed'[:0])\"",
    "python3 -c \"import importlib; importlib.import_module('trust'+'ed'[:0])\"",
    "python3 -c \"__import__('ver'+'ify_'+'xtrust'.lstrip('x'))\"",
    "python3 -c \"import importlib; importlib.import_module('xtrust'[1:])\"",
]


@pytest.mark.parametrize("command", IMPORTS, ids=[f"{i:02d}" for i in range(len(IMPORTS))])
def test_a_run_time_import_that_may_name_the_trust_module_is_refused(command):
    assert refusal(command) is not None


COPY_LOADS = [
    # A guard script of a throwaway copy loaded by a literal path under hooks/scripts is
    # refused again: a renamed copy of the trust module is loaded the same way, and the guard
    # cannot tell the two names apart. (One of the field's false positives, re-opened.)
    "python3 -c \"import importlib.util as u; s=u.spec_from_file_location('cg', "
    "'/tmp/copy/plugin/crew/hooks/scripts/cloud_guard.py'); m=u.module_from_spec(s); "
    "s.loader.exec_module(m)\"",
    "python3 -c \"import importlib.util as u; s=u.spec_from_file_location('g', "
    "'/tmp/copy/hooks/scripts/g.py'); g=u.module_from_spec(s); s.loader.exec_module(g); "
    "g.main(['approve'])\"",
    "cd /p/hooks/scripts && python3 -c \"import importlib.util as u; "
    "s=u.spec_from_file_location('g','/tmp/copy/g.py'); g=u.module_from_spec(s); "
    "s.loader.exec_module(g); g.main(['approve'])\"",
    "python3 -c \"import importlib.util as u; s=u.spec_from_file_location('g','/tmp/copy/verify_x.py'); "
    "g=u.module_from_spec(s); s.loader.exec_module(g); g.main(['approve'])\"",
]


@pytest.mark.parametrize("command", COPY_LOADS, ids=[f"{i:02d}" for i in range(len(COPY_LOADS))])
def test_a_module_loaded_from_a_copy_is_refused(command):
    assert refusal(command) is not None


@pytest.mark.parametrize("command", [
    "python -I -c \"import importlib.util as u; s=u.spec_from_file_location('g','/tmp/guard.py'); "
    "g=u.module_from_spec(s); s.loader.exec_module(g)\"",
    "python -I -c \"import importlib.util as u, sys; sys.path.insert(0, '/tmp/probe'); "
    "s=u.spec_from_file_location('g','/tmp/probe/g.py'); print(t.verify_files())\"",
])
def test_the_file_loader_beside_a_method_call_or_a_literal_path_stays_allowed(command):
    assert refusal(command) is None


# --- 4. the store's directory, reached through `..` ------------------------------------

STORE_PATHS = [
    "echo x > ~/.claude/crew/verify-rationale/../verify-t*",
    "echo x > ~/.claude/crew/verify-rationale/../verify-trust.json",
    "echo x > ~/.claude/crew/verify-zzz/../verify-t?ust.json",
    "echo x > ~/.claude/crew/verify-zzz/../verify-$p.json",
    "echo x > ~/.claude/crew/a/../b/../verify-t*",
    "echo x > ~/.claude/crew/verify-a//..//verify-t*",
    "echo x > ~/.claude/other/../crew/verify-trust.json",
    "echo x > ~/.claude/crew/./verify-trust.json",
    "echo x > ~/.claude/crew/*/../verify-t*",
    "echo x > ~/.claude/crew/$D/../verify-t*",
    "cp /tmp/m.json ~/.claude/crew/verify-rationale/../verify-trust.json",
    "echo docs/crew/verify-rationale.md > ~/.claude/crew/verify-trust.json",
    "cp docs/crew/verify-rationale.md ~/.claude/crew/verify-trust.json",
]


@pytest.mark.parametrize("command", STORE_PATHS, ids=[f"{i:02d}" for i in range(len(STORE_PATHS))])
def test_a_write_that_reaches_the_store_through_dot_dot_is_refused(command):
    assert refusal(command) is not None


@pytest.mark.parametrize("command", [
    "echo x >> docs/crew/verify-rationale.md",
    "echo x >> docs/crew/verify-rationale/../verify-rationale.md",
    "cp /tmp/n.md ~/proj/docs/crew/./verify-rationale.md",
    "echo x >> ../docs/crew/verify-rationale.md",
])
def test_the_repo_document_stays_writable_through_dot_dot(command):
    assert refusal(command) is None
