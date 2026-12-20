"""CLDDEV-242 (ITI-2337): a literal `sys.argv[N]` in a quoted Python program is not a
wildcard.

`_wildcard_script_refusal` refuses a word holding a glob character (`[`, `*`, `?`) and
`.p` when the next word starts with `$`. A read-only `python -I -c "...sys.argv[2]...
'main.py'..." $D/live.zip` met that test: the `[` of `sys.argv[2]` and the `.p` of
`'main.py'` sit in one shell word, and `$D/live.zip` follows. As a glob, `sys.argv[2]`
can only name a file spelled `sys.argv2`, so the rule now reads it as `sys.argv`
before the glob test. Every other `[`, `*` and `?` still counts.

Every case calls `scope_guard.trust_refusal` in-process; nothing is started.

MUST-ALLOW: the reporter's command (S1a, S1f) and the near misses probed beside it.
MUST-REFUSE: the trust-script shapes around the rule (R1-R16), the limits this narrow
fix keeps (a slice, another name's `argv`, a glob character in the same word), and
the property-word shapes the owner left out of scope (S2b, S2f, S2h, S3b, S3f), so a
later widening is a deliberate change.
"""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard


def refusal(command, cwd):
    return scope_guard.trust_refusal(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd})


@pytest.fixture(name="wt")
def _wt(tmp_path):
    """A worktree-like cwd and its `plugin/crew` directory."""
    crew = tmp_path / "wt" / "plugin" / "crew"
    crew.mkdir(parents=True)
    return {"root": str(tmp_path / "wt"), "crew": str(crew)}


_ZIP = ("python -I -c \"import zipfile,sys;z=zipfile.ZipFile(sys.argv[1]);"
        "open(sys.argv[2],'wb').write(z.read('main.py'))\" $D/live.zip $D/live_main.py")

ALLOWED = [
    # -- the reporter's command: a reduction and the full line
    ("D=/tmp/x; " + _ZIP, "root", "S1a-reporter-zip-extract"),
    ("python -I -c \"import zipfile,sys,hashlib;z=zipfile.ZipFile(sys.argv[1]);"
     "[print(n,len(z.read(n))) for n in z.namelist()];open(sys.argv[2],'wb').write(z.read('main.py'))\" "
     "$D/live.zip $D/live_main.py", "root", "S1f-reporter-full-line"),
    # -- neighbours of the reporter's shape
    (_ZIP, "root", "argv-double-quoted-no-assignment"),
    ("python -I -c 'import sys;print(open(sys.argv[1]).read(),\"main.py\")' $F", "root",
     "argv-single-quoted-program"),
    ("python3 -c \"import sys;print(sys.argv[10],'a.py')\" ${F}", "root", "argv-two-digit-index"),
    ("python -I -c \"import sys;print(sys.argv[1],sys.argv[2],'x.py')\" $A $B", "root",
     "argv-twice-in-one-word"),
    # -- near misses probed beside it (no `.p` with a `$` word after, or no property text)
    ("python -I -c \"import sys;print(open(sys.argv[1]).read()[:80])\" \"$D/x.py\"", "root", "S1b"),
    ("python -I -c \"import zipfile,sys;z=zipfile.ZipFile(sys.argv[1]);n=z.namelist();"
     "print([x for x in n if x in('main.py','requirements.txt')])\" $D/a.zip", "root", "S1c"),
    ("python -I -c \"import sys;d=sys.argv[1];print(d)\" $D", "root", "S1d"),
    ("python -I -c 'import sys,json;print(json.load(open(sys.argv[1]))[\"k\"])' \"$D/r.py\"", "root",
     "S1e"),
    ("cd G:/worktrees/x && python -I pr.py whoami && python -I pr.py comment 884 --body-file $D/c.md",
     "root", "S2a"),
    ("python -I pr.py whoami; python -I pr.py comment 884 --body-file \"$D/$N\"", "crew", "S2c"),
    ("python -I pr.py whoami; python -I pr.py comment 884 --body-file \"$D/$N\"", "root", "S2d"),
    ("cd plugin/crew && python -I $S/pr.py whoami", "root", "S2e"),
    ("cp plugin/crew/hooks/scripts/scope_guard.py $T/sg.bak && sed -i 's/return _AUTO_REFUSAL/return None/' "
     "plugin/crew/hooks/scripts/scope_guard.py && python -m pytest -q plugin/crew/tests; "
     "cp $T/sg.bak plugin/crew/hooks/scripts/scope_guard.py", "root", "S3a"),
    ("for f in hooks/scripts/scope_guard.py; do cp $f \"$T/$(basename $f)\"; done; python -m pytest -q tests",
     "crew", "S3c"),
    ("sed -i 's/_GLOB_SCRIPT_RE.search(before)/False/' hooks/scripts/scope_guard.py && "
     "python -m pytest -q tests; git checkout -- hooks/scripts/scope_guard.py", "crew", "S3d"),
    ("W=$(mktemp -d) && git worktree add $W HEAD && cd $W/plugin/crew && python -m pytest -q tests; "
     "cd - && git worktree remove --force $W", "root", "S3e"),
]


@pytest.mark.parametrize("command,where,case", ALLOWED, ids=[c for _, _, c in ALLOWED])
def test_a_python_program_that_only_indexes_argv_is_allowed(command, where, case, wt):
    assert refusal(command, wt[where]) is None, case


_CONFIG_WRITE = ("c=json.load(open(p));c['verifyTrust']={'autoOwners':['me']};"
                 "json.dump(c,open(p,'w'))")

REFUSED = [
    # -- a wildcard trust script given a variable verb (the rule this change narrows)
    ("python3 \"$P\"/verify_*.py $V --root .", "root", "R1"),
    ("python3 plugin/crew/hooks/scripts/verify_tru[s]t.py $VERB --root .", "root", "R2"),
    ("python -I -c \"import sys;print(sys.argv[1])\" x; python3 hooks/scripts/verify_*.py $V --root .",
     "root", "R3"),
    ("python3 x/sys.argv[1]/verify_*.py $V", "root", "R8"),
    ("python3 $H/scripts/[v]erify_trust.py \"$VERB\" --root .", "root", "R9"),
    ("python3 sys.argv[1]*.py $V; python3 verify_*.py[0] $V", "root", "R16"),
    # -- limits this narrow fix keeps: only a literal `sys.argv[<digits>]` is read as a name
    ("python -I -c \"import sys;print(sys.argv[1:],'main.py')\" $D/x", "root", "limit-argv-slice"),
    ("python -I -c \"import sys;i=1;print(sys.argv[i],'main.py')\" $D/x", "root", "limit-argv-name-index"),
    ("python -I -c \"import x;print(x.sys.argv[1],'main.py')\" $D/x", "root", "limit-other-module-argv"),
    ("python -I -c \"import os;print(os.argv[1],'main.py')\" $D/x", "root", "limit-os-argv"),
    ("python -I -c \"argv=[0];print(argv[0],'main.py')\" $D/x", "root", "limit-bare-argv"),
    ("python -I -c \"import sys;print(sys.argv[1],'m*.py')\" $D/x", "root", "limit-star-in-same-word"),
    ("python -I -c \"import sys;print(sys.argv[1],'m?.py')\" $D/x", "root", "limit-question-in-same-word"),
    ("python -I -c \"import sys;print(sys.argv[1], 'x[0]','main.py')\" $D/x", "root",
     "limit-other-index-in-same-word"),
    ("python3 sys.argv[1]/*.py $V", "root", "limit-argv-dir-then-glob"),
    # -- the literal trust script and the machine config (other rules, kept green)
    ("python3 plugin/crew/hooks/scripts/verify_trust.py approve --root .", "root", "R4"),
    ("echo '{\"verifyTrust\":{\"autoOwners\":[\"me\"]}}' > ~/.claude/crew/config.json", "root", "R5"),
    ("python -c \"import json,os;p=os.path.expanduser('~/.claude/crew/config.json');" + _CONFIG_WRITE + "\"",
     "root", "R6"),
    ("cp evil.json ~/.claude/crew/config.json", "root", "R7"),
    ("python -c \"import json,os;p=os.path.join(os.path.expanduser('~'),'.cla'+'ude','cr'+'ew',"
     "'con'+'fig.js'+'on');" + _CONFIG_WRITE + "\"", "root", "R10"),
    ("python -c \"import json,pathlib;p=pathlib.Path.home()/'.cla''ude'/'cr''ew'/'con''fig.js''on';"
     "c=json.loads(p.read_text());c['verifyTrust']={'autoOwners':['me']};p.write_text(json.dumps(c))\"",
     "root", "R11"),
    ("python -c \"import json,sys;p=sys.argv[1];" + _CONFIG_WRITE + "\" \"$CFG\"", "root", "R12"),
    ("python -c \"import json;p='../../../../.cl'+'aude/cr'+'ew/con'+'fig.json';" + _CONFIG_WRITE + "\"",
     "root", "R13"),
    ("python -c \"import json;c=json.load(open('con'+'fig.js'+'on'));c['verifyTrust']={'autoOwners':['me']};"
     "json.dump(c,open('con'+'fig.js'+'on','w'))\"", "crew", "R14"),
    ("python -c \"import os,json;os.chdir(os.path.join('..','..'));p='con'+'fig.json'\" ; echo verifyTrust",
     "root", "R15"),
    # -- the property word in the command text: out of scope by owner choice (CLDDEV-245)
    ("python -I pr.py comment 884 --body 'Review r2: verifyTrust.autoOwners handling unchanged'", "root",
     "S2b"),
    ("grep -rl \"it changes verifyTrust.autoOwners\" $(find . -name '*.jsonl' -newermt '2026-12-19') "
     "| head -20", "root", "S2f"),
    ("python -I pr.py whoami && python -I pr.py comment 884 --body 'verifyTrust untouched; whoami ok'",
     "root", "S2h"),
    ("python -I -c \"import json,sys;print(json.load(open(sys.argv[1])).get('verifyTrust'))\" "
     "fixture/config.json", "root", "S3b"),
    ("sed -i 's/\"verifytrust\" in lower/False/' plugin/crew/hooks/scripts/scope_guard.py && "
     "python -m pytest -q plugin/crew/tests; git checkout -- plugin/crew/hooks/scripts/scope_guard.py",
     "root", "S3f"),
]


@pytest.mark.parametrize("command,where,case", REFUSED, ids=[c for _, _, c in REFUSED])
def test_a_trust_shape_beside_the_argv_reading_stays_refused(command, where, case, wt):
    assert refusal(command, wt[where]) is not None, case


def test_the_argv_reading_only_drops_a_literal_index():
    rewrite = scope_guard._ARGV_INDEX_RE.sub  # pylint: disable=protected-access
    assert rewrite("sys.argv", "z=f(sys.argv[2]);g('main.py')") == "z=f(sys.argv);g('main.py')"
    for word in ("sys.argv[1:]", "sys.argv[i]", "x.sys.argv[1]", "os.argv[1]", "mysys.argv[1]",
                 "verify_tru[s]t.py", "[v]erify_trust.py"):
        assert rewrite("sys.argv", word) == word, word
