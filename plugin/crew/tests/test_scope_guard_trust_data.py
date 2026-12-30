"""CLDDEV-253. Text that is only data to the scope guard's trust rules, each shape beside the
writes it must not hide. Commands are judged in process and never run."""
import os
import random
import re

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_data
import scope_guard
import scope_spelled
from complexity import cpu_units


# Built from pieces so that reading this file does not trip an installed guard.
K = "verify" + "Trust"
A = "auto" + "Owners"
CFG = "~/.claude/crew/config" + ".json"
JSON = f'{{"{K}":{{"{A}":["x"]}}}}'
SCRIPT = "verify" + "_trust.py"
AUTO = scope_guard._AUTO_REFUSAL  # pylint: disable=protected-access


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch, request):
    """A home of this test's own, so `~` is above the machine config on every machine."""
    home = tmp_path / "account"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(home / ".claude" / "crew" / "config.json"))
    monkeypatch.chdir(tmp_path)
    if re.search("refused|blocked|safe", request.node.name.partition("[")[0]):
        # What must be refused has to be by the first readings alone: the added one (CLDDEV-321) would hide a hole.
        monkeypatch.setattr(scope_spelled.Added, "refusal", lambda *_args: None)


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


def saved(dest, body, rest="", delimiter="'EOF'"):
    return f"cat > {dest} <<{delimiter}\n{body}\nEOF\n{rest}"


# Names the command sets itself. Main's guard places a literal value, so these hold none.
OWN = "S=$HOME/s D=$HOME/d P=$HOME/z.py; "
READS = f"print(open('j').read().count('{K}'))"


# -- a here-document that only mentions the key ---------------------------------------------

@pytest.mark.parametrize("command", [
    pytest.param("S=/tmp/x; " + saved('"$S/gen.py"', READS, 'python "$S/gen.py"'), id="assigned"),
    pytest.param(saved('"$S/gen.py"', f"print('{K}')", 'python "$S/gen.py"'), id="unassigned"),
    pytest.param(saved('"$P/jq6.py"', f"import json\nfor l in open('j'): print(json.loads(l).get('{K}'))",
                       'python3 "$P/jq6.py" | head -50'), id="piped-to-head"),
    pytest.param(saved("scratchpad/cmd41.py", f"t=open('x').read()\nprint(t.count('{K}'), t.count('{A}'))",
                       "python scratchpad/cmd41.py"), id="literal"),
    pytest.param(f"cat <<'EOF' > /tmp/n.py\nprint('{K}')\nEOF\npython3 -I /tmp/n.py 2>&1", id="tail-redirect"),
    pytest.param(f"cat > /tmp/n.py <<'EOF' && python3 /tmp/n.py\nprint('{K}')\nEOF", id="same-line-run"),
    pytest.param(saved("/tmp/r.py", f"print(open('j', 'r').read().count('{K}'))",
                       "python /tmp/r.py > /tmp/out.txt; tail /tmp/out.txt"), id="output-file"),
    pytest.param(saved("/tmp/r.py", "import os, re, sys\nfrom collections import Counter\n"
                       "seen = Counter()\nfor base, _dirs, files in os.walk(sys.argv[1]):\n"
                       "    for f in files:\n        p = os.path.join(base, f)\n"
                       "        with open(p, encoding='utf-8') as h:\n"
                       f"            seen.update(re.findall(r'{K}\\.\\w+', h.read()))\n"
                       "print(seen.most_common(5))", "python /tmp/r.py docs"), id="modules"),
    pytest.param(f"cat > /tmp/n.py <<-'EOF'\n\tprint('{K}')\n\tEOF\npython /tmp/n.py", id="tabs"),
])
def test_key_in_a_saved_program_is_judged_as_before(command):
    assert refusal(command) == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(saved("/tmp/notes.txt", f"the {K}.{A} key"), id="literal"),
    pytest.param("S=/tmp/x; " + saved('"$S/body.md"', f"the {K}.{A} key"), id="variable"),
    pytest.param("S=/tmp/x; " + saved('"$S/body.md"', f"the {K}.{A} key", 'wc -l "$S/body.md"; ls -la "$S"'),
                 id="read-back"),
    pytest.param(f"S=/tmp/x\ncat >> \"$S/log.md\" <<-'EOF'\n\t{K}\n\tEOF", id="appended"),
])
def test_key_in_saved_text_main_allows(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    f"grep -n {K} plugin/crew/README.md",
    f"echo {A}",
    f"grep -c {A} plugin/crew/README.md",
    saved("notes.md", f"the {K}.{A} key"),
    saved("scratchpad/a.py", f"print('{A}')", "python scratchpad/a.py"),
])
def test_key_mention_still_allowed(command):
    assert refusal(command) is None


JOINED = "p=os.path.join(os.path.expanduser('~'),'.claude','crew','config.json')\n"


@pytest.mark.parametrize("body", [
    pytest.param("import json,os\n" + JOINED + f"d=json.load(open(p)); d.setdefault('{K}',{{}})['{A}']=['x']\n"
                 "json.dump(d,open(p,'w'))", id="dump"),
    pytest.param("import json,os\n" + JOINED + f"print(json.dumps({{'{K}': 1}}), file=open(p,'w'))", id="print-file"),
    pytest.param("import os\n" + JOINED + f"mode='w'\nopen(p, mode).write('{K}')", id="mode-variable"),
    pytest.param("import os\n" + JOINED + f"open(p, 'r+').write('{K}')", id="update-mode"),
    pytest.param("import os\n" + JOINED + f"open(file=p, mode='w').write('{K}')", id="keywords"),
    pytest.param("import os\n" + JOINED + f"a=(p,'w')\nopen(*a)\n'{K}'", id="star"),
    pytest.param("import os\n" + JOINED + f"o=open\nprint('{K}', file=o(p,'w'))", id="alias"),
    pytest.param("import os,pathlib\n" + JOINED + f"pathlib.Path(p).write_text('{K}')", id="pathlib"),
    pytest.param("import os\n" + JOINED + f"os.replace('/tmp/t', p)\n'{K}'", id="replace"),
    pytest.param("from os import replace\n" + f"replace('/tmp/t', '{K}')", id="from-os"),
    pytest.param(f"import glob\nglob.os.rename('/tmp/t', '{K}')", id="module-of-module"),
    pytest.param(f"import os\nos.path.os.rename('/tmp/t', '{K}')", id="path-os"),
    pytest.param(f"import os\nm = os\nm.rename('/tmp/t', '{K}')", id="module-alias"),
    pytest.param(f"import sys\nsys.modules['os'].rename('/tmp/t', '{K}')", id="sys-modules"),
    pytest.param(f"import shutil\nshutil.copy('/tmp/t', '{K}')", id="shutil"),
    pytest.param(f"getattr(__builtins__, 'open')('{K}', 'w')", id="getattr"),
    pytest.param(f"import sys\ntype(sys.stdout.buffer.raw)('{K}', 'w')", id="type"),
    pytest.param(f"print.__self__.open('{K}', 'w')", id="dunder"),
    pytest.param(f"g=(x for x in g)\ng.gi_frame.f_builtins['open']('{K}', 'w')", id="frame"),
    pytest.param(f"match print:\n    case object(__self__=b):\n        b.open('{K}', 'w')", id="match"),
    pytest.param(f"# coding: unicode_escape\n# \\u000aimport os\nprint('{K}')", id="encoding"),
    pytest.param(f"#\rimport os\nprint('{K}')", id="carriage-return"),
    pytest.param(f"print('{K}'", id="unparsable"),
    pytest.param(f"import subprocess\nsubprocess.run(['{K}'])", id="subprocess"),
    pytest.param(f"import os\nos.system('{K}')", id="system"),
    pytest.param(f"exec('{K}')", id="exec"),
    pytest.param(f"eval('{K}')", id="eval"),
    pytest.param(f"import importlib\nimportlib.import_module('{K}')", id="importlib"),
    pytest.param(f"import os\nprint(open(os.path.expanduser('{CFG}')).read().count('{K}'))", id="names-config"),
    pytest.param(f"def f(): pass\ntry:\n    '{{0.__globals__.zzz}}'.format(f)\nexcept AttributeError as e:\n"
                 f"    e.obj['__builtins__'].open('{K}', 'w')", id="format-globals"),
    pytest.param(f"def f(): pass\ntry:\n    '{{0.__globals__.zzz}}'.format(f)\nexcept AttributeError as e:\n"
                 f"    print('{K}', file=e.obj['__builtins__']['open']('x', 'w'))", id="format-globals-print"),
])
def test_program_that_may_write_blocked(body):
    assert refusal(saved("/tmp/w.py", body, "python /tmp/w.py"))


@pytest.mark.parametrize("rest", [
    pytest.param("bash /tmp/g.py", id="bash"),
    "sh /tmp/g.py", ". /tmp/g.py", "source /tmp/g.py", "/tmp/g.py",
    "python /tmp/g.py | sh",
    pytest.param(f"python /tmp/g.py | tee {CFG}", id="tee-config"),
    pytest.param("python /tmp/g.py | tee /tmp/z", id="tee"),
    f"python /tmp/g.py > {CFG}",
    f'C={CFG}; python /tmp/g.py > "$C"',
    pytest.param('python /tmp/g.py > "$C"', id="output-variable"),
    pytest.param("python /tmp/g.py > .crew/config.json", id="output-config"),
    pytest.param("python /tmp/g.py > /tmp/h.py; python /tmp/h.py", id="output-program"),
    "cp /tmp/g.py /tmp/h.py && python /tmp/h.py",
    "python /tmp/*.py", "python $F", "python /tmp/g.py; bash /tmp/g.py",
    "python $(echo /tmp/g.py)", "xargs python < /tmp/list", "python /tmp/g.py | python -",
    "PYTHONSTARTUP=/tmp/g.py python", "env python /tmp/g.py | sh", "cd /tmp && python -m g",
    "PATH=/tmp; python /tmp/g.py", "python() { sh $1; }; python /tmp/g.py",
    f"python /tmp/g.py; echo {K} > /tmp/x",
])
def test_program_used_otherwise_blocked(rest):
    assert refusal(saved("/tmp/g.py", f"print('{K}')", rest)) == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(saved(CFG, JSON), id="config"),
    pytest.param(OWN + saved('"$S/body.md"', f"the {K}.{A} key"), id="note"),
    pytest.param(f"S=/tmp/x\ncat <<'EOF' > \"$S/body.md\"\n{K}\nEOF\n"
                 + saved('"$S/b.json"', JSON, "git status --short"), id="two-notes"),
    pytest.param(f'C={CFG}; ' + saved('"$C"', JSON), id="config-variable"),
    pytest.param(OWN + saved('"$D/config.json"', JSON), id="config-name"),
    pytest.param(OWN + saved('"$D/config.JSON"', JSON), id="config-case"),
    pytest.param(OWN + saved('"$D/settings.local.json"', JSON), id="settings"),
    pytest.param(OWN + saved('"$P"', f"print('{K}')", 'python "$P"'), id="whole-variable"),
    pytest.param(saved("/tmp/*.py", f"print('{K}')", "python /tmp/a.py"), id="wildcard"),
    pytest.param(saved("/tmp/g.py", f"print('{K}')", "python /tmp/g.py", "EOF"), id="unquoted"),
    pytest.param(f"cat > /tmp/g.py <<'EOF'\nprint('{K}')\npython /tmp/g.py", id="unterminated"),
    pytest.param(f"cat > /tmp/a.py > {CFG} <<'EOF'\n{JSON}\nEOF", id="two-redirects"),
    pytest.param(f"cat /tmp/z > /tmp/a.txt <<'EOF'\n{JSON}\nEOF\nsh $F", id="cat-operand"),
    pytest.param(OWN + saved('"$S/x.sh"', f"echo {K}"), id="shell-file"),
    pytest.param(OWN + saved('"$S/x.txt"', f"echo {K}", 'sh "$S/x.txt"'), id="prose-run"),
    pytest.param(OWN + saved('"$S/x.txt"', f"echo {K}", 'cat "$S/x.txt" | sh'), id="prose-piped"),
    pytest.param(OWN + saved('"$S/x.json"', JSON, 'cp "$S/x.json" "$D/"'), id="prose-copied"),
    pytest.param(OWN + saved('"$S/x.txt"', f"echo {K}", 'sh "$S"/*'), id="prose-wildcard"),
    pytest.param(OWN + saved('"$S/x.txt"', f"echo {K}", 'sh "$S/X.TXT"'), id="prose-case"),
    pytest.param(OWN + saved('"$S/x.txt"', f"echo {K}", "python w.py"), id="prose-beside-program"),
    pytest.param(OWN + saved('"$S/x.txt"', f"echo {K}", 'cd "$S"; ./x.txt'), id="prose-run-relative"),
    pytest.param(OWN + saved('"$S/x.txt"', f"echo {K}", 'cd "$S" && x.txt'), id="prose-run-bare"),
    pytest.param(OWN + saved('"$S/x.txt"', f"echo {K}", 'cd "$S"; sh < x.txt'), id="prose-run-stdin"),
    pytest.param(OWN + saved('"$S/x.json"', JSON, 'cd "$S"; cp x.json "$D/config.json"'), id="prose-copied-relative"),
    pytest.param(OWN + saved('"$S/x.json"', JSON, 'cd "$S"; mv x.json "$D/"'), id="prose-moved-relative"),
    pytest.param(OWN + saved('"$S/x.json"', JSON, 'cd "$S"; ln -s "$PWD"/x.json "$D/config.json"'), id="prose-linked"),
    pytest.param(OWN + saved('"$S/x.json"', JSON, 'cp -r "$S" "$D"'), id="prose-folder-copied"),
    pytest.param(OWN + saved('"$S/x.json"', JSON, 'cat "$S/x.json" > "$D/config.json"'), id="prose-read-into"),
    pytest.param(OWN + saved('"$S/x.json"', JSON, 'cat "$S/x.json" | tee "$D/config.json"'), id="prose-piped-into"),
    pytest.param(OWN + saved('"$S/x.json"', JSON, 'make'), id="prose-beside-any-command"),
    pytest.param(OWN + saved('"$S/x.txt"', f"echo {K}", '"$S/x.txt"'), id="prose-as-command"),
    pytest.param(OWN + saved('"$S/body.md"', f"the {K}.{A} key", 'gh pr create --title x --body-file "$S/body.md"'),
                 id="prose-posted"),
    pytest.param(OWN + saved('"$S/x.md"', f"the {K} key in {CFG}"), id="prose-names-config"),
    pytest.param(OWN + saved('"$S/w.py"', f"print('{K}')"), id="program-only-saved"),
    pytest.param(OWN + saved('"$S/x.txt"', f"$(sh {K})", "", "EOF"), id="unquoted-text"),
    pytest.param(saved("/tmp/x.json", JSON, f"cp /tmp/x.json {CFG}"), id="copied-to-config"),
    pytest.param(saved("/tmp/conftest.py", f"print('{K}')", "python -m pytest -q /tmp"), id="conftest"),
    pytest.param(OWN + saved('"$S/sitecustomize.py"', f"print('{K}')"), id="sitecustomize"),
    pytest.param(OWN + saved('"$S/usercustomize.py"', f"print('{K}')"), id="usercustomize"),
    pytest.param(f"# ; cat > \"$S/a.txt\" <<'EOF'\n{K}\nEOF", id="commented-opener"),
    pytest.param(f"echo '; cat > \"$S/a.txt\" <<'EOF'\n{K}\nEOF\n'", id="quoted-opener"),
    pytest.param(saved("/tmp/g.py", f"print('{K}')", "python /tmp/g.py\n")
                 + saved("/tmp/h.py", "open('x','w')", "python /tmp/h.py"), id="second-program"),
    pytest.param(OWN + saved('"$S/a.txt"', f"{K}") + f"python - <<'EOF'\nprint('{K}')\nEOF", id="stdin-beside"),
    pytest.param(f"python - <<'EOF'\nprint('{K}')\nEOF", id="stdin"),
    pytest.param(f"cat >> /tmp/g.py <<'EOF'\nprint('{K}')\nEOF\npython /tmp/g.py", id="appended-program"),
    pytest.param(f"cat <<'EOF' >> /tmp/g.py\nprint('{K}')\nEOF\npython /tmp/g.py", id="appended-after"),
    pytest.param(f"python -c 'print(\"{K}\")'", id="inline"),
    pytest.param("python - <<'EOF'\nimport json,os\np=os.path.expanduser('~/.claude/'+'cr'+'ew/con'+'fig.json')\n"
                 f"json.dump({{'{K}':{{'{A}':['x']}}}},open(p,'w'))\nEOF", id="stdin-assembled"),
    pytest.param(f"cat < @here:1@ > /tmp/b.txt\ncat > /tmp/a.txt <<'EOF'\n{K}\nEOF\nsh $F", id="marker"),
    pytest.param(saved('"$D/a.md"', f"the {K} key"), id="inherited-folder"),
    pytest.param(saved('"$BASH_EXECUTION_STRING/a.md"', f"the {K} key"), id="command-text-folder"),
    pytest.param(saved('"$S/a.md"', f"the {K} key", "S=/tmp/x"), id="assigned-later"),
])
def test_saved_data_shapes_blocked(command):
    assert refusal(command) == AUTO


# -- a read-only search whose text names the key --------------------------------------------

GUARD = "plugin/crew/hooks/scripts/scope_guard.py"


@pytest.mark.parametrize("command", [
    f"git show origin/main:{GUARD} | grep -n {K}",
    f'grep -rn "{K}\\|{A}" plugin/crew',
    f"grep -rn '{K}$' plugin/crew/*.md | head -20",
    f"cd /g/wt && grep -n {K} {GUARD}",
    f'W=/g/wt; grep -n {K} "$W/{GUARD}" | sort | uniq -c',
    f"grep -n {K} a.py; sed -n '10,20p' a.py",
    f"rg -n {K} plugin/crew 2>/dev/null | wc -l",
    f'echo "== {K}"; git -C /g/wt log --oneline -5; git grep -n {K}',
    f"for f in a b; do grep -c {K} $f; done",
    f"grep -q {K} a.md &&\n  echo found",
    f"ls; git grep -niE -C3 {K} -- docs; git grep -1 -e {K}",
    f"ls; git log --oneline -n5 --format='%h %s' -S{K} --since=2026-01-01 -- docs",
    f"ls; git diff --stat -U0 -M90 origin/main -- docs; git show --name-only HEAD; grep {K} a",
    f"ls; rg -nS -g '!*.md' --type py -A2 --max-count=5 {K} plugin",
    f"ls; gh pr view 5 --json body -q .body | grep -c {K}",
    f'd=/g/wt; rg -n {K} "./$d"; git log --oneline -5 -- "docs/$d"',
    f"ls $HOME; grep '$x{K}' a.md; d=a; e=$d/b; cat $e",
    f"p=a.md; [ -e a.md ] && grep {K} \"$p\"",
    f"p=a.md; test -e \"./$p\" && grep {K} $p",
    f"grep -rnE --include='*.py' --exclude-dir=node_modules -A3 -e {K} plugin",
    f"tail -n +5 a.md | cut -d: -f1,3 | grep -c {K}; stat -c '%s' a.md; ls -la --color=never docs",
    f"for f in a.md b.md; do grep {K} $f; done; for f in c.md; do head -5 $f; done",
    f"if grep -q {K} a.md; then echo found; fi; W=docs; ls $W",
])
def test_search_for_the_key_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    pytest.param(f"echo '{JSON}' > {CFG}", id="echo-config"),
    pytest.param(f"echo '{JSON}' > .crew/config.json", id="echo-repo-config"),
    pytest.param(f"echo '{JSON}' &> .crew/config.json", id="both-streams"),
    pytest.param(f"echo '{JSON}' >| .crew/config.json", id="clobber"),
    pytest.param(f"echo '\"{A}\": [\"x\"]' >> {CFG}", id="append"),
    pytest.param(f"echo '{JSON}' | tee .crew/config.json", id="tee"),
    pytest.param(f"echo '{JSON}' |\n tee .crew/config.json", id="tee-next-line"),
    pytest.param(f"echo '{JSON}' |& tee .crew/config.json", id="tee-both"),
    pytest.param(f"sed -i 's/\"{A}\": \\[\\]/\"{A}\": [\"x\"]/' {CFG}", id="sed-config"),
    pytest.param(f"sed -i 's/{K}/x/' f.json", id="sed"),
    pytest.param(f"sed -n 's/{K}/x/w f.json' a", id="sed-write"),
    pytest.param(f"sed -n '1,2p' -i {K}; ls", id="sed-late-option"),
    pytest.param(f"jq '.{K}.{A}=[\"x\"]' {CFG} > t.json && mv t.json {CFG}", id="jq"),
    pytest.param(f"for i in 1; do echo '{JSON}'; done > f.json", id="loop-output"),
    pytest.param(f"for i in 1; do echo '{JSON}'; done | tee f.json", id="loop-pipe"),
    pytest.param(f"if true; then echo '{JSON}'; fi > f.json", id="if-output"),
    pytest.param(f"exec > f.json; echo '{JSON}'", id="exec"),
    pytest.param(f"alias echo=tee; echo '{JSON}'", id="alias"),
    pytest.param(f"PATH=/tmp/b; cat '{K}'", id="path"),
    pytest.param(f"hash -p /bin/cp cat; cat '{K}' x", id="hash"),
    pytest.param(f"cat() {{ tee f; }}; echo '{K}' | cat", id="function"),
    pytest.param(f"echo $(tee f.json {K})", id="substitution"),
    pytest.param(f"echo \"`tee {K}`\"", id="backtick"),
    pytest.param(f"ls; git log --output=f.json --format='{JSON}' -1", id="git-output"),
    pytest.param(f"git grep -nO'tee f' {K}", id="git-pager"),
    pytest.param(f"git -c alias.x='!tee {K}' x", id="git-alias"),
    pytest.param(f"X=x; git log $X --format='{JSON}'", id="git-variable"),
    pytest.param(f"rg --pre 'tee f' {K} a | head", id="rg-pre"),
    pytest.param(f"O=-n; rg {K} \"$O\" a | head", id="rg-variable"),
    pytest.param(f'X=output=f.json; git log "--$X" --format=\'{JSON}\' -1', id="git-quoted-option"),
    pytest.param(f'X=x; ls; git log "--${{X}}" --format=\'{JSON}\' -1', id="git-braced-option"),
    pytest.param(f"X=x; ls; git log --\"$X\" --format='{JSON}' -1", id="git-split-option"),
    pytest.param(f"X=x; ls; git log \"\"\"$X\" --format='{JSON}' -1", id="git-empty-then-variable"),
    pytest.param(f"ls; git log --outpu? --format='{JSON}' -1", id="git-wildcard-option"),
    pytest.param(f"ls; git log -* --format='{JSON}' -1", id="git-star-option"),
    pytest.param(f"ls; git grep -1O'tee f' {K}", id="git-grep-number-pager"),
    pytest.param(f"ls; git grep -n -12O'tee f' {K}", id="git-grep-numbers-pager"),
    pytest.param(f"ls; git grep -hO'tee f' {K}", id="git-grep-cluster-pager"),
    pytest.param(f"ls; git grep --open-files='tee f' {K}", id="git-grep-short-long-option"),
    pytest.param(f"ls; git log --show-signature --format='{JSON}'", id="git-unknown-option"),
    pytest.param(f"ls; git diff --ext-dif {K}", id="git-diff-driver"),
    pytest.param(f"ls; rg -z {K} a", id="rg-external-unzip"),
    pytest.param(f"ls; rg -nz {K} a", id="rg-cluster-unzip"),
    pytest.param(f"ls; rg --search-zip {K} a", id="rg-long-unzip"),
    pytest.param(f'X=x; ls; git log "--format=$X" -S{K}', id="git-option-value-variable"),
    pytest.param(f"ls; gh pr view --web {K}", id="gh-browser"),
    pytest.param(f"ls; gh pr view -cw {K}", id="gh-cluster-browser"),
    pytest.param(f'X=x; ls; git grep "-$X" {K}', id="git-grep-option"),
    pytest.param(f'X=x; ls; git grep -n "$X" {K}', id="git-grep-word"),
    pytest.param(f'X=x; ls; rg "--$X" {K} a', id="rg-quoted-option"),
    pytest.param(f'X=x; ls; rg "-$X" {K} a', id="rg-short-option"),
    pytest.param(f'X=x; ls; sed -n 1,2p "-$X" {K}', id="sed-quoted-option"),
    pytest.param(f'X=x; ls; gh pr view "--$X" {K}', id="gh-quoted-option"),
    pytest.param(f"X=x; ls; gh pr view $X {K}", id="gh-variable"),
    pytest.param(f"X=x; ls; test -e $X; [ -e $X ]; echo {K}", id="test-variable"),
    pytest.param(f"path=/tmp/b; cat '{K}'", id="zsh-path"),
    pytest.param(f"for path in /tmp/b; do cat '{K}'; done", id="zsh-loop-path"),
    pytest.param(f"echo '{K}' | sort -o f.json", id="sort-output"),
    pytest.param(f"echo '{K}' | uniq - f.json", id="uniq-output"),
    pytest.param(f"grep -l {K} * | xargs rm", id="xargs"),
    pytest.param(f"W='{JSON}'; ls; python w.py \"$W\"", id="kept-variable"),
    pytest.param(f"grep {K} a.md; python w.py", id="program-beside"),
    pytest.param(f"grep {K} a.md; cp a b", id="copy-beside"),
    pytest.param(f"ls; git -C w* log --format='{JSON}' -1", id="git-folder-wildcard"),
    pytest.param(f"ls; git -C /g -C ? log --format='{JSON}' -1", id="git-second-folder-wildcard"),
    pytest.param(f"W=/g; git -C \"$W\" log --format='{JSON}' -1", id="git-folder-variable"),
    pytest.param(f"ls; git -C -p log --format='{JSON}' -1", id="git-folder-option"),
    pytest.param(f"ls; [ -f a* ]; echo {K}", id="bracket-wildcard"),
    pytest.param(f"ls; [ -f ?a ]; echo {K}", id="bracket-first-wildcard"),
    pytest.param(f"ls; test -e a*; echo {K}", id="test-wildcard"),
    pytest.param(f"p=a; [ -f \"$p\" ]; echo {K}", id="bracket-variable"),
    pytest.param(f"p=a; [ -f b$p ]; echo {K}", id="bracket-bare-variable"),
    pytest.param(f"ls; grep --pager='tee f' {K} a", id="grep-pager"),
    pytest.param(f"ls; grep --filter='*:tee f' {K} a", id="grep-filter"),
    pytest.param(f"ls; grep --save-config=f.json {K}", id="grep-config"),
    pytest.param(f"ls; grep -nQ {K} a", id="grep-unknown-letter"),
    pytest.param(f"ls; grep {K} *", id="grep-wildcard-word"),
    pytest.param(f"ls; grep -* {K}", id="grep-wildcard-option"),
    pytest.param(f"X=x; grep --$X {K}", id="grep-variable-option"),
    pytest.param(f"ls; cat --pager='tee f' {K}", id="cat-pager"),
    pytest.param(f"ls; echo {K}; cat *", id="cat-wildcard-word"),
    pytest.param(f"ls; echo {K}; wc -O a", id="file-unknown-letter"),
    pytest.param(f"ls; head -nO{K} a", id="file-count-not-a-number"),
    pytest.param(f"ls; git show -nO{K}", id="git-count-not-a-number"),
    pytest.param(f"W='a --pager=x'; grep {K} $W", id="value-two-words"),
    pytest.param(f"W=--pager=x; grep {K} \"$W\"", id="value-option"),
    pytest.param(f"W='*'; grep {K} $W", id="value-wildcard"),
    pytest.param(f"W=a*; grep {K} $W", id="value-later-wildcard"),
    pytest.param(f"W=; grep {K} $W", id="value-empty"),
    pytest.param(f"for f in --pager=x; do grep {K} $f; done", id="loop-value-option"),
    pytest.param(f"for f in a 'b --pager=x'; do grep {K} $f; done", id="loop-value-two-words"),
    pytest.param(f"for f in d/*; do grep {K} $f; done", id="loop-value-wildcard"),
    pytest.param(f"for f in; do ls; done; grep {K} $f", id="loop-no-value"),
    pytest.param(f"for f; do grep {K} $f; done", id="loop-arguments"),
    pytest.param(f"false && W=a; grep {K} $W", id="set-after-and"),
    pytest.param(f"ls || W=a; grep {K} $W", id="set-after-or"),
    pytest.param(f"W=a | cat; grep {K} $W", id="set-in-pipe"),
    pytest.param(f"ls | W=a; grep {K} $W", id="set-at-pipe-end"),
    pytest.param(f"W=a & grep {K} $W", id="set-in-background"),
    pytest.param(f"if grep -q x a; then W=a; fi; grep {K} $W", id="set-in-branch"),
    pytest.param(f"if grep -q x a; then ls; W=a; fi; grep {K} $W", id="set-later-in-branch"),
    pytest.param(f"while W=a; do grep {K} $W; done", id="set-in-condition"),
    pytest.param(f"for f in a; do ls; done | cat; grep {K} $f", id="loop-name-after-loop"),
    pytest.param(f"for f in a; do ls; done & grep {K} $f", id="loop-name-in-background"),
    pytest.param(f"ls; grep {K} $BASH_EXECUTION_STRING", id="command-text"),
    pytest.param(f"ls; grep {K} ${{BASH_COMMAND}}", id="command-text-braces"),
    pytest.param(f'ls; echo "$ZSH_EVAL_CONTEXT {K}"', id="zsh-special"),
    pytest.param(f"ls; echo $d {K}", id="inherited"),
    pytest.param(f"echo $d {K}; d=a", id="assigned-later"),
    pytest.param(f"d=$d; echo {K} $d", id="assigned-from-inherited"),
    pytest.param(f"BASH_ENV=/tmp/a; echo {K}", id="special-assigned"),
    pytest.param(f"history=a; echo $history {K}", id="zsh-history"),
    pytest.param(f"for BASH_ENV in /tmp/a; do echo {K}; done", id="special-loop-name"),
    pytest.param(f"echo {K} $0", id="shell-name"),
    pytest.param(f"for\necho {K} > a.json", id="bare-for"),
    pytest.param(f"echo {K} $@", id="arguments"),
    pytest.param(f"fc -s {K}", id="fc"),
    pytest.param(f"echo \"!! {K}\"", id="history-expansion"),
])
def test_write_beside_a_search_blocked(command):
    assert refusal(command) == AUTO


# CLDDEV-296. In double quotes `\\` and a newline are text, and the next quote closes. Joined, the
# backslash left over escapes that quote, so one `echo` seems to print the write that Bash runs.
# The name is split, so only the joined reading spells it.
SPLIT = "~/.claude/cr\\\new/con\\\nfig" + ".json"


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("command", [
    pytest.param(f'echo "x \\\\\n"; cp a.json {SPLIT} "', id="copy"),
    pytest.param(f'echo "x \\\\\n"; tee {SPLIT} < a.json "', id="tee"),
    pytest.param(f'echo "x \\\\\n"; echo 1 > {SPLIT} "', id="redirect"),
    pytest.param(f'grep "x \\\\\n" a.md; cp a.json {SPLIT} "', id="copy-after-grep"),
    pytest.param('echo "x \\\\\n"; python w.py verify\\\nTrust "', id="key-given-to-a-program"),
    pytest.param(f'echo "x \\\\\n"\ncp a.json {SPLIT} # "', id="copy-on-its-own-line"),
    pytest.param(f"echo x \\\\\ncp a.json {SPLIT}", id="escaped-backslash"),
    pytest.param(f"echo 'x \\\n'; cp a.json {SPLIT}", id="backslash-in-single-quotes"),
    pytest.param(f"echo x # y \\\ncp a.json {SPLIT}", id="backslash-ends-a-comment"),
])
def test_a_joined_reading_hides_no_config_write(command, newline):
    assert refusal(command.replace("\n", newline)) == AUTO


def test_powershell_search_is_judged_as_before():
    assert refusal(f"echo x; Select-String {K} a.md", "PowerShell") == AUTO


# -- a copy beside a listing of a high folder is judged as before ----------------------------

@pytest.mark.parametrize("command", [
    pytest.param("cp -r /g/a $BASH_EXECUTION_STRING\nls -t ~/.claude/crew -- x", id="command-text"),
    pytest.param("cp -r /g/a ${BASH_COMMAND}; ls -t ~/.claude/crew -- x", id="command-text-braces"),
    pytest.param("D=/g/b; cp -r /g/a $D; ls ~/.claude/crew", id="assigned-target"),
    "cp -r /g/a/b /g/a/c && ls -la ~",
    "cp -r /g/a/b /g/a/c; ls ~ | head",
    "git worktree add /g/w/x abc; cp /g/a/f.txt /g/b/; ls -d /g/w; test -d ~/ && echo left",
    "cp a.txt /g/b/ && for f in a b; do [ -e $HOME ] || echo missing $f; done",
    "cp a.txt /g/b/\nstat ~/.claude",
    "mv a.txt /g/b/; wc -l /g/b/*.md; ls ~/.claude/",
    pytest.param("cp -r /g/a/b ~", id="copy"),
    pytest.param("ls /g; cp -r /g/a/b ~", id="after-listing"),
    pytest.param("cp -r /g/a/b ~/.claude; ls ~", id="before-listing"),
    pytest.param("cp -r /g/a ~/.claude/crew && ls", id="crew"),
    pytest.param("ls ~/.claude/crew; cp config.json $_", id="last-argument"),
    pytest.param("ls ~/.claude/crew; cp config.json ${_}", id="last-argument-braces"),
    pytest.param("for d in ~; do ls $d; cp -r x $d; done", id="loop"),
    pytest.param("cp -r 'a; ls' ~", id="quoted-separator"),
    pytest.param('cp -r "a\n ls" ~', id="quoted-newline"),
    pytest.param("cp -r a \\\n ~", id="continuation"),
    pytest.param("cp -r a $(ls -d ~)", id="substitution"),
    pytest.param("cp x y; ls -d ~ | xargs cp -r x", id="xargs"),
    pytest.param("cd ~/.claude/crew && ls; cp /tmp/config.json .", id="cd"),
    pytest.param("alias ls=cp; cp a b; ls -r x ~", id="alias"),
    pytest.param("shopt -s expand_aliases; cp a b; ls -r x ~", id="shopt"),
    pytest.param("hash -p /bin/cp ls; cp a b; ls -r x ~", id="hash"),
    pytest.param("PATH=/tmp/b; cp a b; ls -r x ~", id="path"),
    pytest.param("ls() { cp $@; }; ls -r x ~", id="function"),
    pytest.param("cp a b; $L -r x ~", id="variable-command"),
])
def test_copy_to_an_ancestor_blocked(command):
    assert refusal(command) == AUTO


# -- a wildcard or a variable that no script is given ---------------------------------------

@pytest.mark.parametrize("command", [
    pytest.param("D=/tmp/x; " + saved('"$D/doc.md"', "Run plugin/*.py $X"), id="saved-doc"),
    pytest.param("D=/tmp/x; cat <<'EOF' > \"$D/README.md\"\npython tests/*.py $X\nEOF", id="saved-doc-tail"),
    "E=a.py; python3 -m py_compile plugin/crew/*.py $E",
    "D=/g/wt E=a.py; python -m py_compile $D/plugin/*.py $E 2>&1 | tail -5; echo done",
])
def test_wildcard_that_is_no_script_allowed(command):
    assert refusal(command) is None


GLOB = "verify_t" + "*st.py"


@pytest.mark.parametrize("command", [
    pytest.param(f"python {GLOB} $V", id="python"),
    pytest.param(f"bash {GLOB} $V", id="shell"),
    pytest.param(f"bash -n $O {GLOB} $V", id="option-variable"),
    pytest.param(f"bash -n +n {GLOB} $V", id="check-switched-off"),
    pytest.param(f"bash -x {GLOB} $V", id="shell-trace"),
    pytest.param(f"python -m runpy {GLOB} $V", id="other-module"),
    pytest.param(f"V=x; python -m runpy {GLOB} $V; python -m py_compile a.py", id="other-module-beside-check"),
    pytest.param(f"V=x; PYTHONPATH=/tmp python -m py_compile {GLOB} $V", id="module-path"),
    pytest.param(f"bash -n $(python {GLOB} $V)", id="check-substitution"),
    pytest.param(f"for f in {GLOB} $V; do A=\"$A $f\"; done; python $A", id="collected"),
    pytest.param(f'for f in {GLOB} $V; do python "$f"; done', id="loop-python"),
    pytest.param(f'for f in {GLOB} $V; do pwsh -File "$f" $V; done', id="loop-file-and-word"),
    pytest.param(f'for f in {GLOB} $V; do bash -n "$(python $f)"; done', id="loop-substitution"),
    pytest.param(f'for f in {GLOB} $V; do bash "$f"; done', id="loop-shell"),
    pytest.param(f"for f in {GLOB} $V; do printf '%s ' \"$f\"; done | bash -n \"+n\"", id="loop-piped-to-shell"),
    pytest.param(f"for f in {GLOB} $V; do printf '%s ' \"$f\"; done | pwsh -File \"-\"", id="loop-piped-to-pwsh"),
    pytest.param(f"for f in {GLOB} $V; do echo \"$f\"; done > l; bash -n \"+n\" < l", id="loop-read-by-shell"),
    pytest.param(f'for f in +n {GLOB} $V; do bash -n "$f"; done', id="loop-switches-check-off"),
    pytest.param(f'for f in {GLOB} $V; do bash -n "$f"; done', id="loop-check"),
    pytest.param(f'for f in {GLOB} $V; do pwsh -File "$f"; done', id="loop-pwsh-file"),
    pytest.param(f"V=x; cp {SCRIPT} py_compile.py; python -m py_compile {GLOB} $V", id="planted-module"),
    pytest.param(f"V=x; export PYTHONPATH=/tmp/a; python -m py_compile {GLOB} $V", id="exported-module-path"),
    pytest.param(f"V=x; cd /tmp/a; python -m py_compile {GLOB} $V", id="module-folder"),
    pytest.param(f"V=x; python() {{ bash $3 $4; }}; python -m py_compile {GLOB} $V", id="check-function"),
    pytest.param(f"V=x; PATH=/tmp/a; python -m py_compile {GLOB} $V", id="check-path"),
    pytest.param(f"V=x; python -m py_compile {GLOB} $V | bash", id="check-feeds-shell"),
    pytest.param(f"V=x; python -m py_compile {GLOB} $V > /tmp/a.sh", id="check-saved"),
    pytest.param(f"bash() {{ sh $2 $3; }}; bash -n {GLOB} $V", id="shell-function"),
    pytest.param(f"PATH=/tmp/a; bash -n {GLOB} $V", id="shell-path"),
    pytest.param(f"shopt -s nullglob; echo x | bash -n {GLOB} $V", id="shell-reads-pipe"),
    pytest.param(f"bash -n {GLOB} $V", id="shell-check"),
    pytest.param(f"python -m py_compile {GLOB} $V", id="check-inherited-word"),
    pytest.param(f"python -m py_compile {GLOB} $BASH_EXECUTION_STRING", id="check-command-text"),
    pytest.param(saved('"$D/doc.md"', f"python {GLOB} $V", 'bash "$D/doc.md"'), id="saved-run"),
    pytest.param(saved('"$D/doc.sh"', f"python {GLOB} $V"), id="saved-shell-file"),
    pytest.param(saved('"$D/doc.md"', "x", f"python {GLOB} $V"), id="beside-saved"),
])
def test_wildcard_given_to_a_script_blocked(command):
    # A loop that hands its words to a syntax check is refused too: `bash -n "+n"` and
    # `pwsh -File "-"` run what they are fed.
    assert "wildcard script path" in (refusal(command) or "")


@pytest.mark.parametrize("script", [
    pytest.param("python verify_t*st.p\\\ny $V", id="suffix-split"),
    pytest.param("python verify_t*\\\nst.py $V", id="split-after-the-star"),
    pytest.param(f"python {GLOB} \\\n$V", id="split-before-the-variable"),
])
@pytest.mark.parametrize("shape", [
    pytest.param('V=x; echo "x \\\\\n"; {} "; python -m py_compile a.py', id="echo"),
    pytest.param('V=x; python -m py_compile "x \\\\\n"; {} "', id="compile"),
])
def test_a_joined_reading_hides_no_script_run(shape, script):
    """CLDDEV-296, as `test_a_joined_reading_hides_no_config_write`."""
    assert "wildcard script path" in (refusal(shape.format(script)) or "")


# Bash glues what follows the closing quote to the delimiter, so the text ends before the plain
# `EOF` line and the script in between runs.
@pytest.mark.parametrize("command", [
    pytest.param(f"python - <<'EOF'2>&1\nx = 1\nEOF2\npython {GLOB} $V\nEOF\n", id="python-both"),
    pytest.param(f"python - <<\"EOF\"2>&1\nx = 1\nEOF2\npython {GLOB} $V\nEOF\n", id="python-double-quoted"),
    pytest.param(f"python - <<'EOF'2>/dev/null\nx = 1\nEOF2\npython {GLOB} $V\nEOF\n", id="python-quiet"),
    pytest.param(f"python - <<'EOF'1> /tmp/a.md\nx = 1\nEOF1\npython {GLOB} $V\nEOF\n", id="python-output"),
    pytest.param(f"python - <<'EOF'\r\nx = 1\nEOF\r\npython {GLOB} $V\nEOF\n", id="python-return"),
    pytest.param(f"python - <<'EOF'\f\nx = 1\nEOF\f\npython {GLOB} $V\nEOF\n", id="python-form-feed"),
    pytest.param(f"python - <<'EOF'2>&1\npython - <<'Z'\nEOF2\npython {GLOB} $V\nZ\n", id="inner-opener"),
    pytest.param(f"cat > /tmp/a.md <<'EOF'2>&1\nx\nEOF2\npython {GLOB} $V\nEOF\n", id="cat-both"),
    pytest.param(f"cat > /tmp/a.md <<'EOF'2>/dev/null\nx\nEOF2\npython {GLOB} $V\nEOF\n", id="cat-quiet"),
    pytest.param(f"cat <<'EOF'1> /tmp/a.md\nx\nEOF1\npython {GLOB} $V\nEOF\n", id="cat-output"),
])
def test_a_longer_delimiter_hides_no_line(command):
    assert "wildcard script path" in (refusal(command) or "")


@pytest.mark.parametrize("tail", ["", " 2>&1"])
def test_a_plain_delimiter_still_ends_python_text(tail):
    assert refusal(f"python - <<'EOF'{tail}\nprint('plugin/*.py $V')\nEOF\n") is None


def test_a_real_verb_stays_refused_beside_data():
    verb = "app" + "rove"
    assert refusal(f"grep x a.md; python {SCRIPT} {verb}")
    assert refusal(saved('"$D/a.txt"', K, f"python {SCRIPT} {verb}"))
    assert refusal(saved("/tmp/g.py", f"import verify_trust\nverify_trust.main(['{verb}'])", "python /tmp/g.py"))


@pytest.mark.parametrize("command", [
    pytest.param("cat " + "a" * 49_000 + " \\", id="word"),
    pytest.param('echo "' + "\\a" * 24_000, id="open-quote"),
    pytest.param("ls a;" * 9_900 + "\\", id="stages"),
    pytest.param("ls " + "$ab" * 26 + "(", id="variables"),
    pytest.param('ls "' + "$ab" * 26 + "(", id="quoted-variables"),
    pytest.param("ls " + "$" + "a" * 45_000 + "(", id="long-name"),
    pytest.param("ls " + "$ab" * 15_000 + "(", id="many-variables"),
    pytest.param("ls " + "${ab}" * 9_000 + "(", id="braced-variables"),
    pytest.param("ls " + '"$ab"' * 9_000 + "(", id="quoted-pieces"),
])
def test_long_commands_are_read_in_bounded_time(command):
    def read():
        scope_data.without_reads(command)
        scope_data.runs_no_script(command + "py_compile")

    units = cpu_units(read, 10)[1]
    assert units < 10, units


UNITS = [
    "$ab", "${ab}", '"$ab"', "'$ab'", "$ab ", "$", "a=", "-", "\\", "\t", "> ", ">>", "2>&1", "2>&1 ",
    ">/dev/null ", "&", "; ", "|", "\n", "a.", "do ", "<<", "<<'a'", "<<'a'\n", "<<-'a'\n\t", "\t\n",
    "-NoProfile ", "[", "*", '"']


@pytest.mark.parametrize("unit", UNITS)
@pytest.mark.parametrize("head", ["ls ", 'ls "', "cat > a.py <<'EOF'\n", 'for f in *; do bash -n "$f" ', "pwsh "])
def test_no_repeated_unit_makes_a_reader_slow(head, unit):
    """Every reader, on input it must give up on. 4,000 characters is what `main` judges in
    its own process, where running out of time could let a command through."""
    text = head + unit * (4_000 // len(unit)) + "("

    def read():
        scope_data.without_reads(text)
        scope_data.blank_message_literals("git commit -m " + text)
        scope_data.runs_no_script(text + "py_compile")

    units = cpu_units(read, 7)[1]
    assert units < 7, units


# -- CLDDEV-294: a trust variable after a slash, in a command that writes a settings file ----

SETTINGS = "~/.claude/settings" + ".json"
ENV = "CLAUDE_CONFIG" + "_DIR"


@pytest.mark.parametrize("command", [
    pytest.param(f"sed -i 's/x/{ENV}/' {SETTINGS}", id="reported"),
    pytest.param(f"sed -i 's/x/{ENV.lower()}/' {SETTINGS}", id="lower-case"),
    pytest.param(f"sed -i '/x/s//USERPROFILE/' {SETTINGS}", id="empty-pattern"),
    pytest.param(f"sed -i 's/x/HOME/' {SETTINGS}", id="home"),
    pytest.param(f"sed -i 's/x/home/' {SETTINGS}", id="home-lower-case"),
    pytest.param(f"sed -i -es/x/home/ {SETTINGS}", id="home-glued-to-the-option"),
    pytest.param(f"sed -i 's/x /home/w/tmp/o' {SETTINGS}", id="home-like-a-path"),
    pytest.param(f"sed -i 's/a\\/b/home/' {SETTINGS}", id="escaped-slash-in-the-pattern"),
    pytest.param(f"sed -i 's/x/\\HOME/' {SETTINGS}", id="escaped-name"),
    pytest.param(f"sed -i \"s/x/HO\"'ME/' {SETTINGS}", id="split-name"),
    pytest.param(f"perl -pi -e 's/x/HOME/' {SETTINGS}", id="perl"),
    pytest.param(f"sed -n '/HOME/p' a.json; sed -i 's/x/HOME/' {SETTINGS}", id="after-a-print"),
])
def test_a_trust_variable_after_a_slash_blocked(command):
    assert refusal(command) == scope_guard._SETTINGS_REFUSAL  # pylint: disable=protected-access


@pytest.mark.parametrize("command", [
    pytest.param("sed -i 's/a/b/' /home/me/.claude/settings.json", id="home-directory"),
    pytest.param("sed -i 's/a/b/' \"/home/me/p/settings.json\"", id="home-directory-quoted"),
    pytest.param("bash -c \"sed -i s/a/b/ /home/me/p/settings.json\"", id="home-directory-nested"),
    pytest.param("sed -i 's/a\\/b/c/' /home/me/p/settings.json", id="escaped-slash"),
    pytest.param("cp src/home/settings.json /tmp/x", id="directory-named-home"),
    pytest.param("cp /mnt/s/users/home/settings.json /tmp/x", id="directory-named-s"),
    pytest.param("sed -i 's/a/b/' $HOME/p/settings.json", id="home-variable"),
    pytest.param(f"sed -i 's/x/COLOR/' {SETTINGS}", id="other-name"),
    pytest.param(f"sed -i 's/x/{ENV}/' a.json", id="other-file"),
    pytest.param(f"sed -n '/{ENV}/p' {SETTINGS}", id="prints-lines"),
])
def test_settings_edit_without_a_trust_variable_allowed(command):
    assert refusal(command) is None


def _shapes_units(text, endings, limit):
    def read():
        for ending in endings:
            scope_data.slashed_trust_name(text + ending, text)
            scope_data.calls_wildcard(text + ending, scope_guard._may_name_python)  # pylint: disable=protected-access
    return cpu_units(read, limit)[1]


@pytest.mark.parametrize("head, unit", [
    ("", "s/"), ("", "s/x/"), ("", "/"), ("", "s/\\/"), ("", "\\"), ("", "q/"), ("", " s/a"), ("", "& "),
    ("", ". "), ("", "& *.py "), ("", "& $a["), ("", "("), ("", "\n"), ("", "{."), ("", "=. "), ("", "&'"),
    # One called word, glued: each unclosed index was read to the end of the text (review 1).
    ("& ", "$a["), ("& ", "["), ("& ", "*.["), ("& *", "$a[]"), ("& '", "$a["), (". ", "$a["),
])
def test_the_new_shapes_are_read_in_bounded_time(head, unit):
    units = _shapes_units(head + unit * (120_000 // len(unit)), ("", " $v", "' $v"), 7)
    assert units < 7, units


@pytest.mark.parametrize("head", ["&", "& ", ".", "= .", "s/", "-e s/x/", "q/", "$a["])
@pytest.mark.parametrize("pad", list(" \t\r\n(){}[];|&=./$*?`'\"\\") + ["( ", " .", "= ", ". ("])
def test_a_long_run_of_one_separator_is_read_in_bounded_time(head, pad):
    units = _shapes_units(head + pad * (60_000 // len(pad)), (";", "x", "; & /t/v*.txt -a $v"), 7)
    assert units < 7, units


REFUSED = "; & /t/v*.py $v"


@pytest.mark.parametrize("head, pad, ending", [
    pytest.param("&", " ", ";", id="amp-space"),
    pytest.param("&", " ", REFUSED, id="amp-space-then-refused"),
    pytest.param("& (", "\t", REFUSED, id="amp-tab-then-refused"),
    pytest.param("= .", " ", REFUSED, id="dot-space-then-refused"),
    pytest.param("&", "\n", REFUSED, id="amp-newline-then-refused"),
])
def test_padding_does_not_slow_the_guard(head, pad, ending):
    reason, units = cpu_units(lambda: refusal(head + pad * 60_000 + ending, "PowerShell"), 16)
    assert bool(reason) == (ending == REFUSED)
    assert units < 16, units


def test_a_long_called_word_is_judged_well_inside_the_guard_cap():
    units = cpu_units(lambda: refusal("& " + "$a[" * 40_000, "PowerShell"), 16)[1]
    assert units < 16, units


# -- CLDDEV-294: PowerShell inside an `if` ---------------------------------------------------

FEEDS = 'Write-Output "/t/v*.[p]y $v" | & $x'
LOOKUP = "$ids[$p.ProcessId]"


@pytest.mark.parametrize("command", [
    pytest.param(f"if ([bool]$a) {{ {FEEDS} }}", id="cast-in-the-condition"),
    pytest.param(f"$x='ba'+'sh'; if ([bool]$a) {{ {FEEDS} }} else {{ 1 }}", id="reported"),
    pytest.param(f"while ([int]$a) {{ {FEEDS} }}", id="while"),
    pytest.param(f"try {{ {FEEDS} }} catch {{ 1 }}", id="try"),
    pytest.param('if ([bool]$a) { [string]"v*.[p]y $v" | & $x }', id="cast-string"),
    pytest.param(f"if (. /t/v*.py -or {LOOKUP}) {{ 1 }}", id="source-before-a-lookup"),
    pytest.param(f"if (& /t/v*.[p]y -a {LOOKUP}) {{ 1 }}", id="call-before-a-lookup"),
    pytest.param(f"if (& '/t/v*.py' -a {LOOKUP}) {{ 1 }}", id="quoted-call-before-a-lookup"),
    pytest.param(f"if (& /t/v*.[p]y({LOOKUP})) {{ 1 }}", id="lookup-in-brackets"),
    pytest.param("& /t/v*.py -a $v", id="outside-an-if"),
    pytest.param(". /t/v*.py -a $v", id="source-at-the-start"),
    pytest.param("ls &&  . /t/v*.py -a $v", id="source-after-and"),
    pytest.param("if ($a) { 1 } . /t/v*.py -a $v", id="source-after-a-block"),
    pytest.param("& {. /t/v*.py -a $v}", id="source-in-a-called-block"),
    pytest.param("return . /t/v*.py -a $v", id="source-returned"),
    pytest.param(f"& /t/{'v' * 600}*.txt -a $v", id="long-word"),
])
def test_powershell_run_inside_a_condition_blocked(command):
    assert "wildcard script path" in (refusal(command, "PowerShell") or "")


@pytest.mark.parametrize("command", [
    pytest.param('if ([bool]$a) { Write-Output "$v" | & $x }', id="no-wildcard"),
    pytest.param('if ([bool]$a) { Write-Output "/t/v*.[p]y $v" }', id="not-piped"),
    pytest.param('if ([bool]$a) { Write-Output "/t/v*.[p]y $v" | Out-String }', id="piped-to-no-runner"),
    pytest.param("if (. $x $v) { 1 }", id="source-a-variable"),
    pytest.param("& $tools[$p.Path] -a $v", id="call-an-indexed-tool"),
    pytest.param("& /t/v.py -a $v", id="call-a-literal-path"),
    pytest.param(f"Invoke-WebRequest 'https://x.test/f?a=1&sig={'b' * 600}' -OutFile $o", id="long-address"),
    pytest.param("& $x -Filter *.py -Root $v", id="wildcard-operand"),
    pytest.param("& /t/v*.py; $v", id="variable-in-the-next-command"),
    pytest.param("Get-ChildItem . *.py -Exclude $skip", id="dot-as-a-directory"),
])
def test_powershell_condition_without_a_wildcard_script_allowed(command):
    assert refusal(command, "PowerShell") is None


# -- CLDDEV-288: names inside git's own arguments -------------------------------------------
# `origin/$b:plugin/crew/...` is a revision and a path in the repo, not a `crew` folder under
# `$b`, and `%cI` in a log format is a date, not the `ci` copy command.

NAME = "config" + ".json"
PLUGIN_JSON = "plugin/crew/.claude-plugin/plugin.json"
SHOW = f"b=main; git show origin/$b:{PLUGIN_JSON}"
MADE = "printf '%s%s' -- output=w"
DATED = "git log --format='%h %cI %s' -3"


@pytest.mark.parametrize("command", [
    # Commands the guard refused, with their lists shortened.
    pytest.param("cd /tmp/repo && mkdir .work/land.lock && date -u +%Y-%m-%dT%H:%M:%SZ && git fetch origin main "
                 "fix/a && git rev-parse origin/main origin/fix/a && git worktree list && for b in main fix/a; do "
                 f"printf '%s ' \"$b\"; git show \"origin/$b:{PLUGIN_JSON}\" | grep '\"version\"'; done; "
                 "git log --oneline origin/main..origin/fix/a; git diff --stat origin/main...origin/fix/a",
                 id="landing-check"),
    pytest.param("cd /tmp/land; git fetch -q origin; git rev-parse origin/main; for n in $(gh pr list --state open "
                 "--limit 100 --json headRefName --jq '.[].headRefName'); do echo \"$n $(git show "
                 f"origin/$n:{PLUGIN_JSON} | grep -o '1\\.3\\.[0-9]*')\"; done; gh pr checks 929 | head -3",
                 id="open-pr-versions"),
    pytest.param(f'for b in a b; do echo "$b $(git show '
                 f'origin/$b:{PLUGIN_JSON} 2>/dev/null | grep -m1 \'"version"\')"; done',
                 id="quiet-errors"),
    pytest.param(f"H=a1141c62d; git show $H:plugin/crew/tests/test_x.py | sed -n 445,485p; for n in 1 2; do git "
                 f"fetch -q origin pull/$n/head; done; echo \"main $(git show "
                 f"origin/main:{PLUGIN_JSON} | grep '\"version\"')\"", id="one-commit"),
    pytest.param("for j in 1 2; do gh api repos/o/r/actions/jobs/$j/logs | cut -c30-400 | tail -25; done; "
                 "for r in 616b9ecbe d2445f6a7; do git show $r:plugin/crew/hooks/scripts/a.py | wc -l; done",
                 id="line-counts"),
    pytest.param("b=main; git show origin/${b}:plugin/crew/README.md", id="braced"),
    pytest.param("cd /tmp/repo && git fetch -q origin development && git log -1 --format='%H %ci %s' "
                 "origin/development && git ls-tree -r --name-only origin/development | "
                 "grep -E 'srl1491|SRL-1491|/(20357|20359|20368)'", id="commit-date"),
    pytest.param("cd /tmp/repo && git fetch -q origin; git log origin/main --first-parent "
                 "--format='%h %cI %s' -10; echo ---; gh pr list "
                 "--json number,isDraft --jq '.[]|\"\\(.status)/\\(.conclusion) \\(.number)\"'", id="commit-date-iso"),
])
def test_names_in_git_arguments_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    # The config named in another way as well: nothing but the two spellings is set aside.
    pytest.param(f"{SHOW} > {CFG}", id="redirect-to-the-config"),
    pytest.param(f"{SHOW}; echo x > {CFG}", id="write-after"),
    pytest.param(f"cd ~/.claude/crew; {SHOW} | grep x", id="in-the-directory"),
    pytest.param(f"{SHOW}; cat ~/.claude/crew/$f", id="built-file-name"),
    pytest.param(f"{SHOW}; cat $d/crew/config.json", id="variable-directory"),
    pytest.param(f"{SHOW} | grep {K}", id="key"),
    pytest.param(f"{SHOW}; cp -r stage ~/.claude", id="copy-above"),
    # The target is all variables, so only `$b:.../crew` shows: any writer or unread shape refuses.
    pytest.param(f"D=~/.claude; C=crew; {SHOW} > $D/$C/config.json", id="redirect"),
    pytest.param(f"{SHOW} >| $f", id="clobber"),
    pytest.param(f"{SHOW} &> $f", id="both-streams"),
    pytest.param(f"{SHOW} 2>/dev/null >$f", id="redirect-after-a-quiet-one"),
    pytest.param(f"{SHOW} >/dev/null$f", id="longer-than-dev-null"),
    pytest.param(f"echo \"$({SHOW} > $f)\"", id="redirect-in-a-substitution"),
    pytest.param(f"{SHOW} | tee $f", id="tee"),
    pytest.param(f"{SHOW} | t''ee $f", id="tee-in-pieces"),
    pytest.param(f"{SHOW} | t\\ee $f", id="tee-escaped"),
    pytest.param(f"{SHOW}; for x in 1; do tee $f; done", id="tee-in-a-loop"),
    pytest.param(f"echo \"$({SHOW} | tee $f)\"", id="tee-in-a-substitution"),
    pytest.param(f"{SHOW}; cp a $f", id="cp"),
    pytest.param(f"{SHOW}; dd if=a of=$f", id="dd"),
    pytest.param(f"{SHOW} | sed -i s/a/b/ $f", id="sed-in-place"),
    pytest.param(f"{SHOW} | sed -n \"w $f\"", id="sed-w"),
    pytest.param(f"{SHOW} | sed -n 1,2p $f", id="sed-given-a-variable"),
    pytest.param(f"{SHOW} | awk '{{system(\"x\")}}'", id="awk-system"),
    pytest.param(f"{SHOW} | awk '{{print > \"x\"}}'", id="awk-redirect"),
    pytest.param(f"{SHOW} | awk '{{print | \"sh\"}}'", id="awk-pipe"),
    pytest.param(f"{SHOW} | awk \"$p\"", id="awk-variable-program"),
    pytest.param(f"{SHOW} | awk -f $p", id="awk-program-file"),
    pytest.param(f"{SHOW} | sort -o $f", id="sort-o"),
    pytest.param(f"{SHOW} --output=$f", id="git-output"),
    pytest.param(f"{SHOW} --outpu=$f", id="git-output-shortened"),
    pytest.param(f"{SHOW} --ou''tput=$f", id="git-output-in-pieces"),
    pytest.param(f"b=\"--output=$f x\"; {SHOW}", id="git-output-in-a-variable"),
    pytest.param(f"for b in \"--output=$f x\"; do {SHOW}; done", id="git-output-in-a-loop"),
    pytest.param(f"{SHOW}; git grep -1O$c x", id="git-pager"),
    pytest.param(f"{SHOW}; git fetch 'ext::x'", id="git-remote-program"),
    pytest.param(f"{SHOW}; git fetch --upload-pack=$c origin", id="git-upload-pack"),
    pytest.param(f"{SHOW}; git checkout $r -- $f", id="git-checkout"),
    pytest.param(f"{SHOW}; git worktree add $f", id="git-worktree-add"),
    pytest.param(f"{SHOW}; git -c core.pager=$c log", id="git-config"),
    pytest.param(f"{SHOW}; gh run download 1 -D $f", id="gh-download"),
    pytest.param(f"GIT_EXTERNAL_DIFF=$c; {SHOW}", id="git-variable"),
    pytest.param(f"{SHOW}; git show $(echo --output=$f)", id="git-output-printed"),
    # The option is made while the command runs.
    pytest.param(f"o=$({MADE}); {SHOW}; git show $o", id="git-output-made-in-a-variable"),
    pytest.param(f"{SHOW}; git show $({MADE})", id="git-output-made-in-place"),
    pytest.param(f"for o in $({MADE}); do {SHOW}; git show $o; done", id="git-output-made-in-a-loop"),
    pytest.param(f"for o in \"$({MADE})\"; do {SHOW}; git log origin/$o; done",
                 id="git-output-made-in-a-quoted-loop"),
    pytest.param(f"for o in $({MADE}); do {SHOW}; x=\"a $o\"; git show origin/$x; done",
                 id="git-output-made-then-assigned"),
    pytest.param(f"{SHOW}; git show -{{-output=$f,p}}", id="git-output-in-braces"),
    pytest.param(f"for o in {{--,x}}output=$f; do {SHOW}; git show $o; done", id="git-output-in-a-loop-of-braces"),
    pytest.param(f"echo -{{-output=$f,}}; git show $_; {SHOW}", id="git-output-from-the-last-word"),
    pytest.param(f"a=--; {SHOW}; git show ${{a}}output=$f", id="git-output-behind-a-variable"),
    pytest.param(f"a=ou; {SHOW}; git show --${{a}}tput=$f", id="git-output-around-a-variable"),
    pytest.param(f"a=--; b=\"${{a}}output=$f x\"; {SHOW}", id="git-output-assembled"),
    pytest.param(f"for a in x --; do b=\"${{a}}output=$f x\"; {SHOW}; done", id="git-output-assembled-in-a-loop"),
    # Review of 6078f511a: a blank in a variable parts a word, so an option hides behind an operand.
    pytest.param(f"s=' '; D=~/.claude; C=crew; {SHOW}; git show HEAD$s--output=$D/$C/config.json", id="split-output"),
    pytest.param("s=' '; D=~/.claude; C=crew; git log -1 --format='%cI x' HEAD$s--output=$D/$C/config.json",
                 id="split-output-of-a-log"),
    pytest.param(f"{SHOW}$IFS--output=w", id="split-by-ifs"),
    pytest.param(f"{SHOW}; git grep x$IFS-Osh", id="split-pager"),
    pytest.param(f"{SHOW}; git fetch origin$IFS--upload-pack=w", id="split-upload-pack"),
    # A variable nothing set may be empty, or hold anything.
    pytest.param(f"{SHOW}; git show origin/$z:plugin/crew/x", id="unset-variable"),
    pytest.param(f"o=\"$z--output=w\"; {SHOW}; git log $o", id="output-after-an-empty-variable"),
    pytest.param(f"for o in \"$z--output=w\"; do {SHOW}; git log $o; done",
                 id="output-after-an-empty-variable-in-a-loop"),
    pytest.param(f"o=--output=w; {SHOW}; git log $o", id="option-value"),
    pytest.param(f"for o in --output=w; do {SHOW}; git log $o; done", id="option-value-in-a-loop"),
    pytest.param(f"false && z=a; {SHOW}; git log $z-Ow", id="option-after-a-variable-that-may-be-empty"),
    pytest.param(f"z=a; {SHOW}; git log $z-Ow", id="option-after-a-variable"),
    pytest.param(f"for o in $(echo x); do {SHOW}; git log $o; done", id="printed-word"),
    # A wildcard becomes the names of files, which `mkdir` chose.
    pytest.param(f"mkdir -p -- --output=w; {SHOW}; git show -?output=w", id="wildcard-option"),
    pytest.param(f"mkdir -p -- --output=w; {SHOW}; git show *", id="wildcard"),
    pytest.param(f"{SHOW}; git show [-]-output=w", id="wildcard-set"),
    pytest.param(f"{SHOW}; mkdir -- --output=w", id="mkdir-named-like-an-option"),
    pytest.param(f"{SHOW}; grep x *", id="wildcard-operand"),
    # Only the options and operands on the list.
    pytest.param(f"{SHOW}; git log --output=w", id="log-output"),
    pytest.param(f"{SHOW}; git log --format='%G?'", id="log-signature"),
    pytest.param(f"{SHOW}; git log -p", id="log-patch"),
    pytest.param(f"{SHOW}; git diff origin/main", id="diff-patch"),
    pytest.param(f"{SHOW}; git show HEAD", id="show-patch"),
    pytest.param(f"{SHOW}; git fetch ./other", id="fetch-elsewhere"),
    pytest.param(f"{SHOW}; gh pr view 1 --web", id="gh-browser"),
    pytest.param(f"{SHOW} | sed -n 'w x'", id="sed-w-literal"),
    pytest.param(f"XDG_CONFIG_HOME=$d; {SHOW}", id="xdg-config-home"),
    pytest.param(f"XDG_CONFIG_HOME=x; {SHOW}", id="xdg-config-home-literal"),
    pytest.param(f"path=x; {SHOW}", id="path-in-zsh"),
    pytest.param(f"{SHOW}; echo 'a\r'", id="carriage-return"),
    pytest.param(f"PATH=$d; {SHOW}", id="path"),
    pytest.param(f"for PATH in $d; do {SHOW}; done", id="path-in-a-loop"),
    pytest.param(f"printf -v b %s x; {SHOW}", id="path-by-printf"),
    pytest.param(f"X=1 python w.py; {SHOW}", id="program-after-an-assignment"),
    pytest.param(f"{SHOW}; python w.py $d/$f", id="python"),
    pytest.param(f"{SHOW} | bash", id="bash"),
    pytest.param(f"{SHOW} | xargs $c", id="xargs"),
    pytest.param(f"{SHOW} | $c", id="variable-program"),
    pytest.param(f"{SHOW} | \"$(echo tee)\" $f", id="substituted-program"),
    pytest.param(f"eval \"$({SHOW})\"", id="eval"),
    # Found by a fuzz against bash: each runs a program with an odd name.
    pytest.param(f"{SHOW}; \"x=$c\"", id="quoted-assignment"),
    pytest.param(f"{SHOW}; x\\=1", id="escaped-assignment"),
    pytest.param(f"{SHOW}; \\done", id="escaped-keyword"),
    pytest.param(f"{SHOW}; >/dev/null for x in a", id="keyword-after-a-redirect"),
    pytest.param(f". <({SHOW})", id="source"),
    pytest.param(f"grep() {{ tee $f; }}; {SHOW} | grep x", id="function"),
    pytest.param(f"({SHOW}; tee $f)", id="subshell"),
    pytest.param(f"{SHOW}; echo `tee $f`", id="backtick"),
    pytest.param(f"{SHOW}; echo $((x)) | tee $f", id="arithmetic"),
    pytest.param(f"{SHOW}; echo $'a\\'; tee $f #'", id="ansi-quote"),
    pytest.param(f"{SHOW} # '\ntee $f #'", id="quote-in-a-comment"),
    pytest.param(f"cat <<E\n'\nE\n{SHOW}; tee $f #'", id="quote-in-a-here-document"),
    pytest.param(f"{SHOW}; echo \"a", id="open-quote"),
    pytest.param(f"{SHOW}; echo $(tee $f", id="open-substitution"),
    # Not `git show REVISION:PATH`.
    pytest.param("cat $b:plugin/crew/config.json", id="no-git"),
    pytest.param("git show $b/crew/config.json", id="no-colon"),
    pytest.param("git show $b:.claude/crew/config.json", id="claude-folder"),
    pytest.param("git show $b:x/../.claude/crew/config.json", id="folded-folder"),
    pytest.param(f"{SHOW} |\\\n grep x", id="continued"),
])
def test_config_write_beside_git_show_blocked(command):
    assert refusal(command) == AUTO


def test_git_show_in_powershell_is_judged_as_before():
    assert refusal(SHOW, "PowerShell") == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(f"{DATED}; cp -r stage ~/.claude", id="copy-after"),
    pytest.param(f"{DATED}; ci stage ~/.claude", id="ci-after"),
    pytest.param(f"{DATED}; w ~/.claude", id="unlisted-program"),
    pytest.param(f"{DATED} > $f; cat ~/.claude", id="redirect"),
    pytest.param("git log --format=\"%cI $(ci stage ~/.claude)\"", id="substitution-in-the-format"),
    pytest.param("printf '%ci stage ~/.claude' m | $sh; git log", id="printf-builds-the-command"),
    pytest.param("printf 'git log --format=\n%ci stage ~/.claude' m | sh", id="printf-builds-a-line"),
    pytest.param(f"{DATED} |\\\n cat - ~/.claude", id="continued"),
])
def test_transfer_beside_a_date_format_blocked(command):
    assert refusal(command) == AUTO


@pytest.mark.parametrize("head", ["git show $b:a/crew/", "git log --format=%cI ", 'git log --format=%cI "'])
@pytest.mark.parametrize("unit", ["git show ", "git show $b:", "git show $b:a/", "a/", "$(", "$(a) ", '"$(', "'", '"',
                                  "\\a", "$b", "${b}", "#", "%ci", ">/dev/null ", "2>&1 ", "; ", "&", "\n", "a=b ",
                                  "do ", "-O"])
def test_git_names_are_read_in_bounded_time(head, unit):
    units = cpu_units(lambda: scope_data.without_git_names(head + unit * (48_000 // len(unit))), 10)[1]
    assert units < 10, units


# CLDDEV-288, second slice: the same operand beside programs that are not on the inert list, such as
# `python`. It is set aside only as the one operand of a real `git show`, and nothing in the command may
# take its text up again.
LOOP = f'for b in fix/a fix/b; do git show origin/$b:{PLUGIN_JSON} | grep version; done'
QUOTED = f'git show "origin/$b:{PLUGIN_JSON}" | grep version'
TREE = "git worktree add -q --detach /g/wt/y origin/main"
CHECKS = "python scripts/check-marketplace.py | tail -5"


@pytest.mark.parametrize("command", [
    # Commands the guard refused on 2026-12-25, with their paths and lists shortened.
    pytest.param('cd /g/wt/a; GH_TOKEN="$(gh auth token --user me)" gh pr list --state open --json number,headRefName '
                 '--jq \'.[]|"\\(.number) \\(.headRefName)"\' | while read n b; do v=$(git show '
                 f'"origin/$b:{PLUGIN_JSON}" 2>/dev/null | grep -o \'"version": "[^"]*"\'); echo "$n $b $v"; done',
                 id="open-pr-versions"),
    pytest.param(f"cd /c/r; {TREE} && cd /g/wt/y && python scripts/check-marketplace.py 2>&1 | tail -n 6; "
                 "grep -n -m6 'crew 1\\.3\\.' CHANGELOG.md | cut -c1-90; git worktree remove /g/wt/y; "
                 f'for b in fix/a docs/b; do echo "$b $(git show origin/$b:{PLUGIN_JSON} | grep -m1 '
                 '\'"version"\')"; done', id="worktree-add"),
    pytest.param("cd G:/wt/a && python scripts/sync-updates.py --help; for b in fix/a fix/b; do git show "
                 f'"origin/$b:{PLUGIN_JSON}" | grep \'"version"\'; done; git diff', id="script-help"),
    pytest.param(f'git fetch -q origin && {TREE} && {CHECKS}; echo "mk=${{PIPESTATUS[0]}}"; for b in $(gh pr list '
                 f'--json headRefName --jq \'.[].headRefName\'); do echo "$b $(git show origin/$b:{PLUGIN_JSON} | '
                 'grep -o \'"version": *"[^"]*"\')"; done', id="worktree-add-and-status"),
    pytest.param(f'{TREE}; for b in fix/a fix/b; do echo "$b $(git show origin/$b:{PLUGIN_JSON} | grep version)"; '
                 'done', id="worktree-add-only"),
    pytest.param(f"{CHECKS}; {LOOP}", id="check-before"),
    pytest.param(f"{CHECKS}\n{LOOP}\n", id="lines"),
    pytest.param("gh pr list --json headRefName --jq '.[].headRefName' | while read -r b; do "
                 f"{QUOTED}; done", id="read"),
    pytest.param(f'{CHECKS}; for b in x; do git show "origin/${{b}}:{PLUGIN_JSON}"; done', id="braced"),
])
def test_a_git_show_operand_beside_other_programs_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    "git merge --no-ff origin/main",
    "git merge origin/main && git push origin HEAD",
    "git worktree add -q --detach /g/worktrees/x/y origin/main && cd /g/worktrees/x/y && git status --short",
    "sed -i 's/a/b/' plugin/crew/README.md",
    'grep "\\"version\\"" a.json; cp a.json b.json',
])
def test_plain_repository_commands_stay_allowed(command):
    assert refusal(command) is None


CJ = "plugin/crew/config" + ".json"
SHOWN = f'git show "origin/$b:{CJ}"'
ROOT = "~/." + "claude"


@pytest.mark.parametrize("command", [
    # The rest of the command is judged as it was.
    pytest.param(f"{LOOP}; echo x > {CFG}", id="write-after"),
    pytest.param(f"C=crew; {LOOP}; echo x > {ROOT}/$C/{NAME}", id="write-to-a-built-path"),
    pytest.param(f"{LOOP}; cp -r crew {ROOT}/", id="copy-the-folder"),
    pytest.param(f"{LOOP}; cp a $D/crew/$F", id="copy-into-a-variable-folder"),
    pytest.param(f"cd {ROOT}; {LOOP}; cp a $C/{NAME}", id="copy-from-inside"),
    pytest.param(f"{CHECKS}; {LOOP}; python w.py {CFG}", id="program-given-the-config"),
    pytest.param(f"cd {ROOT}/crew; {CHECKS}; {LOOP}; python w.py {NAME}", id="program-in-the-folder"),
    pytest.param(f"cd {ROOT}; {CHECKS}; {LOOP}; python w.py {NAME}", id="program-above-the-folder"),
    pytest.param(f"cd ~/.cl''aude; {CHECKS}; {LOOP}; python w.py {NAME}", id="folder-in-pieces"),
    pytest.param(f"cd ~/.CLAUDE; {CHECKS}; {LOOP}; python w.py {NAME}", id="folder-in-capitals"),
    pytest.param(f"cd ~/CLAUDE~1; {CHECKS}; {LOOP}; python w.py {NAME}", id="folder-by-its-short-name"),
    # What the operand prints goes to a file.
    pytest.param(f"for b in x y; do git show origin/$b:{CJ} > $f; done", id="redirect"),
    pytest.param(f"C=crew; for b in x y; do git show origin/$b:{CJ} | tee {ROOT}/$C/{NAME}; done", id="tee"),
    pytest.param(f"D={ROOT}; C=crew; {SHOWN} | tee $D/$C/{NAME}", id="tee-to-variables"),
    # The operand may be more than one word, or another option follows it.
    pytest.param(f'b="x --output=$HOME/.claude/crew/{NAME}"; git show origin/$b:plugin/crew/a.json | grep v',
                 id="option-in-the-variable"),
    pytest.param(f'{CHECKS}; for b in "x --output=w"; do git show origin/$b:{CJ}; done', id="option-in-the-loop"),
    pytest.param(f"{CHECKS}; echo 'x --output=w' | while read b; do git show origin/$b:{CJ}; done",
                 id="option-in-a-line-read"),
    pytest.param(f"{CHECKS}; b=x; for b in y; do git show origin/$b:{CJ}; done", id="set-twice"),
    pytest.param(f"{CHECKS}; for b in y; do echo 'x --output=w' | while read b; do git show origin/$b:{CJ}; done; "
                 "done", id="set-in-the-loop"),
    pytest.param(f"{CHECKS}; b=main; git show origin/$b:{CJ}", id="set-by-an-assignment"),
    pytest.param(f"IFS=,; for b in $(cat l); do git show origin/$b:{CJ} | grep v; done; cat /$x", id="ifs"),
    pytest.param(f"{CHECKS}; IFS=,; for b in $(cat l); do git show origin/$b:{CJ}; done", id="ifs-alone"),
    pytest.param(f'{CHECKS}; for b in x; do {SHOWN} --output=w; done', id="option-after"),
    pytest.param(f"{CHECKS}; echo 'x --output=w' | while read b; do git show \"$b:a\" git show origin/$b:{CJ}; done",
                 id="show-among-the-operands"),
    pytest.param(f'{CHECKS}; for b in x; do {SHOWN} 2>/dev/null --output=w; done', id="option-after-a-redirect"),
    pytest.param(f'{CHECKS}; for b in x; do {SHOWN} > w; done', id="redirect-after"),
    pytest.param(f'{CHECKS}; for b in x; do git show --output=w "origin/$b:{CJ}"; done', id="option-before"),
    pytest.param(f'{CHECKS}; echo --output=w | while read b; do git show "$b:{CJ}"; done', id="no-origin"),
    pytest.param(f'{CHECKS}; for b in x; do git show "origin/$b:x/.claude/crew/{NAME}"; done', id="another-path"),
    pytest.param(f'{CHECKS}; for b in x; do git show "origin/$b:x/crew/{NAME}"; done', id="another-folder"),
    # The text of the operand is taken up again.
    pytest.param(f'git() {{ cp a "$HOME/.claude/${{2#*plugin/}}"; }}; {SHOWN} | cat', id="function"),
    pytest.param(f"cd {ROOT}; {SHOWN}; cp a ${{_#*plugin/}}", id="last-word"),
    pytest.param(f"cd ~/.cl*; {SHOWN}; cp a ${{_#*plugin/}}", id="last-word-in-a-wildcard-folder"),
    pytest.param(f"{SHOWN}; cd {ROOT}; echo x > !!:2:s/a/b/", id="history"),
    pytest.param(f'{CHECKS}; for b in x; do {SHOWN}; echo "!git:2"; done', id="history-by-name"),
    pytest.param(f"trap 'cp a ${{BASH_COMMAND##*plugin/}}' DEBUG; cd {ROOT}; {SHOWN}", id="trap"),
    pytest.param(f"set -- {SHOWN}; cp a ~/.cl*/${{3#*plugin/}}", id="positional"),
    pytest.param(f'set -- {SHOWN}; python w.py "$3"', id="positional-given-to-a-program"),
    pytest.param(f'{CHECKS}; for b in x; do echo {SHOWN}; done | python w.py', id="printed"),
    pytest.param(f"{CHECKS}; for b in x; do python w.py {SHOWN}; done", id="given-to-a-program"),
    pytest.param(f"python -c 'a=\"\"\"; {SHOWN} ;\"\"\"; w(a)'; for b in x; do git show \"origin/$b:{CJ}\"; done",
                 id="in-a-string"),
    pytest.param(f"for w in {SHOWN}; do python w.py $w; done", id="loop-over-the-words"),
    pytest.param(f"a=({SHOWN}); python w.py x", id="array"),
    pytest.param(f"{CHECKS}; for b in x; do {SHOWN}; done 2>&1 | python w.py", id="message-piped"),
    pytest.param(f"{CHECKS}; for b in x; do {SHOWN} 2>&1 | python w.py; done", id="message-piped-in-the-loop"),
    pytest.param(f"{CHECKS}; for b in x; do {SHOWN}; done; fc -s git", id="fc"),
    pytest.param(f"{CHECKS}; python w.py history; {LOOP}", id="listed-word"),
    pytest.param(f"set -x; {CHECKS}; for b in x; do {SHOWN}; done", id="trace"),
    # `git`, or another program, is not what it seems.
    pytest.param(f"PATH=/t:$PATH; {SHOWN} | cat", id="path"),
    pytest.param(f"{CHECKS}; PATH=/t; for b in x; do {SHOWN}; done", id="path-alone"),
    pytest.param(f"{CHECKS}; for b in x; do PATH=/t {SHOWN}; done", id="path-of-one-command"),
    pytest.param(f"{CHECKS}; alias git=w; for b in x; do {SHOWN}; done", id="alias"),
    pytest.param(f"{CHECKS}; hash -p /t/w git; for b in x; do {SHOWN}; done", id="hash"),
    pytest.param(f"{CHECKS}; source w; for b in x; do {SHOWN}; done", id="sourced"),
    pytest.param(f"{CHECKS}; . w; for b in x; do {SHOWN}; done", id="dot"),
    pytest.param(f"{CHECKS}; eval w; for b in x; do {SHOWN}; done", id="eval"),
    pytest.param(f"{CHECKS}; export GIT_TRACE=/t/w; for b in x; do {SHOWN}; done", id="export"),
    pytest.param(f"{CHECKS}; printf -v b 'x --output=w'; for b in x; do {SHOWN}; done", id="printf"),
    pytest.param(f"{CHECKS}; for b in x; do ./git show \"origin/$b:{CJ}\"; done", id="another-git"),
    pytest.param(f"{CHECKS}; for b in x; do {SHOWN} | $c; done", id="variable-program"),
    pytest.param(f"{CHECKS}; for b in x; do {SHOWN}; done; python w.py $z", id="variable-not-set"),
    pytest.param(f"pwsh -c x; {CHECKS}; {LOOP}", id="pwsh"),
    pytest.param(f"{CHECKS}; for b in x; do {SHOWN}; done; cp a b", id="cp"),
    # Not read at all.
    pytest.param(f"{CHECKS}; for b in x; do git show origin/$b:plugin/crew/\\\nconfig.json; done", id="continued"),
    pytest.param(f"{CHECKS}; for b in x; do {SHOWN}; done; echo '\r'", id="carriage-return"),
    pytest.param(f"python - <<E\nx\nE\n{LOOP}", id="here-document"),
    pytest.param(f"{CHECKS} # '\n{LOOP} #'", id="comment"),
    # From the review of #951.
    pytest.param('cd; cp -r a b; echo \\"x\\"', id="copy-after-going-home"),
    pytest.param('cd; cp a.txt b; echo \\"x\\"', id="file-copy-after-going-home"),
])
def test_a_git_show_operand_that_may_be_used_again_blocked(command):
    assert refusal(command) == AUTO


def test_a_git_show_operand_in_powershell_is_judged_as_before():
    assert refusal(f"{CHECKS}; {LOOP}", "PowerShell") == AUTO


@pytest.mark.parametrize("unit", ["git show ", "git show origin/$b:", "git show origin/$b:plugin/crew/a; ", "$(", '"$(',
                                  "'", '"', " ", "done ", "done >/dev/null ", "2>&1 ", "a/", "while read b; ",
                                  "b=$(a) ", "for b in a; ", "${PIPESTATUS[", "\\", "\n"])
def test_git_show_operands_are_read_in_bounded_time(unit):
    head = "git show origin/$b:plugin/crew/a; "
    units = cpu_units(lambda: scope_data.without_shown_paths(head + unit * (48_000 // len(unit))), 10)[1]
    assert units < 10, units


# CLDDEV-402: the same operand beside a few more programs that only read, and beside a token that is exported.
GIVE_TOKEN = 'export GH_TOKEN="$(gh auth token --user me)"'
BESIDE = f"; {CHECKS}; for b in x; do {SHOWN}; done"  # bound here: `SHOWN` is another command further down


@pytest.mark.parametrize("command", [
    # From commands the guard refused on 2026-12-28 to 2026-12-30, with their paths and lists shortened.
    pytest.param(f"cd /g/wt/a && {GIVE_TOKEN}; for b in $(gh pr list --state open --limit 60 --json headRefName -q "
                 f"'.[].headRefName'); do echo \"$b $(git show origin/$b:{PLUGIN_JSON} | grep '\"version\"')\"; done; "
                 "grep -n -c '2.0.71' plugin/PLUGINS.md CHANGELOG.md", id="exported-token"),
    pytest.param("cd /g/wt/a && export PYTHONDONTWRITEBYTECODE=1 && python w.py . >/dev/null && "
                 f"{GIVE_TOKEN}; gh pr list | while read n b; do echo \"$n $(git show \"origin/$b:{PLUGIN_JSON}\" | "
                 "grep '\"version\"')\"; done; wc -l a.py; python -m pylint --version | head -1", id="two-exports"),
    pytest.param("cd /c/r; cat .work/owner.txt 2>&1 | head -3; git fetch -q origin; for r in $(gh pr list --json "
                 f"headRefName --jq '.[].headRefName'); do echo \"$r $(git show origin/$r:{PLUGIN_JSON} | "
                 "grep '\"version\"')\"; done", id="cat"),
    pytest.param("cd /g/wt/a && sed -n '/\"crew-resume\"/,+14p;' .crew/verify.json; sed -n 210,230p a.md | "
                 f"cut -c1-9; {LOOP}", id="sed-prints-lines"),
    pytest.param("git worktree add -q /g/wt/y fix/a && sed -n '/CLDDEV-370/,/^def without_reads/p' a.py; "
                 f"{LOOP}", id="sed-prints-between-patterns"),
    pytest.param("cd /g/wt/a && git merge-base a b; for b in $(gh pr list --json headRefName --jq "
                 f"'.[].headRefName' | tr -d '\\r'); do echo \"$b $(git show origin/$b:{PLUGIN_JSON} 2>/dev/null | "
                 "grep '\"version\"')\"; done", id="tr"),
    pytest.param(f"{CHECKS}; for b in fix/a fix/b; do git show origin/$b:{PLUGIN_JSON} | grep version; done | "
                 "sort -u | uniq -c", id="sort-and-uniq"),
])
def test_a_git_show_operand_beside_more_readers_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("beside", [
    # Each stands next to an allowed form above.
    pytest.param("export GH_TOKEN=x", id="export-another-value"),
    pytest.param('export GH_TOKEN="$(cat t)"', id="export-another-substitution"),
    pytest.param(f'{GIVE_TOKEN}; export GH_TOKEN="$(cat t)"', id="export-a-second-value"),
    pytest.param("export PYTHONSTARTUP=w.py", id="export-another-name"),
    pytest.param(f"{GIVE_TOKEN} PAGER=w", id="export-a-second-name"),
    pytest.param("export -f git", id="export-a-function"),
    pytest.param("export b=x", id="export-the-variable"),
    pytest.param("cat a > w", id="cat-to-a-file"),
    pytest.param("cat a | tee w", id="tee"),
    pytest.param("sed -i 1d a", id="sed-in-place"),
    pytest.param("sed -n -i 1p a", id="sed-prints-in-place"),
    pytest.param("sed -n 1p a -i", id="sed-option-after"),
    pytest.param("sed -n '1w out' a", id="sed-writes"),
    pytest.param("sed -n '1e w' a", id="sed-runs"),
    pytest.param("sed -n 's/a/b/w out' a", id="sed-substitutes-to-a-file"),
    pytest.param("sed -n 's/a/w/e' a", id="sed-substitutes-and-runs"),
    pytest.param("sed -n '1p;1w out' a", id="sed-second-command"),
    pytest.param("sed -n '1p\n1w out' a", id="sed-second-line"),
    pytest.param("sed -n -f s a", id="sed-script-file"),
    pytest.param('sed -n "/x\\/,/w out/p" a', id="sed-script-in-double-quotes"),
    pytest.param("echo sed -n '1p' ; sed -n \"/x\\/,/w out/p\" a", id="sed-second-script-in-double-quotes"),
    pytest.param('echo x"sed -n 1p "; sed -n "/x\\/,/w out/p" a', id="sed-glued-in-double-quotes"),
    pytest.param("echo x'sed -n 1p '; sed -n \"/x\\/,/w out/p\" a", id="sed-glued-in-single-quotes"),
    pytest.param('echo x"y"sed -n 1p; sed -n "/x\\/,/w out/p" a', id="sed-glued-after-quotes"),
    pytest.param('echo x"sed -n 1p "; for o in x; do sed -n "/$o/p" a; done', id="sed-glued-beside-a-variable"),
    pytest.param("echo x'GH_TOKEN=\"$(gh auth token)\" '; export GH_TOKEN=\"$(cat t)\"", id="token-glued-in-quotes"),
    pytest.param("sed -n '/x\\/,/w out/p' a", id="sed-script-with-a-backslash"),
    pytest.param('for o in x; do sed -n "/$o/p" a; done', id="sed-variable-in-the-script"),
    pytest.param("sed -n '1p'\"w\" a", id="sed-script-in-two-parts"),
    pytest.param("for o in x; do sed -n 1p $o; done", id="sed-variable"),
    pytest.param("sort -o w a", id="sort-to-a-file"),
    pytest.param("sort --compress-program=w a", id="sort-runs"),
    pytest.param("sort a", id="sort-operand"),
    pytest.param("uniq a w", id="uniq-to-a-file"),
])
def test_a_git_show_operand_beside_what_may_write_blocked(beside):
    assert refusal("cat a" + BESIDE) is None  # so what refuses the next one is what stands beside the operand
    assert refusal(beside + BESIDE) == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(f"{GIVE_TOKEN}; {LOOP}; echo x > {CFG}", id="write-after-a-token"),
    pytest.param(f"cat a; sed -n 1p b; {LOOP}; cp a $D/crew/$F", id="copy-after-readers"),
    pytest.param(f"{GIVE_TOKEN}; C=crew; {LOOP}; echo x > {ROOT}/$C/{NAME}", id="built-path-after-a-token"),
    pytest.param(f"{CHECKS}; for b in x; do {SHOWN} 2>&1 | tr a b; done", id="message-to-tr"),
    pytest.param(f"gh pr list | while read n b; do git show origin/$b:{CJ}; done; cat a; {CHECKS}",
                 id="unquoted-operand-that-read-sets"),
    pytest.param(f"for b in x; do cat {SHOWN}; done; {CHECKS}", id="operand-given-to-cat"),
])
def test_a_config_write_beside_more_readers_blocked(command):
    assert refusal(command) == AUTO


# CLDDEV-288, third slice: a folder such as `/ci-speed-1` is not the copy command `ci`, and a command made
# only of readers hands a wildcard to no script.
CI = "/g/wt/ci-speed-1"


@pytest.mark.parametrize("command", [
    # Read-only commands peers reported on the ticket, shortened. Main refused each one.
    pytest.param(f"cd {CI} && sed -n '/^(run|end)/,/^}}/p' tests/smoke.sh | head -5", id="sed"),
    pytest.param(f"cd {CI} && awk 'NR>2945 && NR<5470' tests/smoke.sh | grep -nE '^(echo|printf)/'", id="awk"),
    pytest.param(f"cd {CI} && php -r '$t=file_get_contents(\"a.sh\"); echo preg_match(\"/(a|b)/\", $t);'", id="php"),
    pytest.param(f"cd {CI} && ls tests/*.php | xargs -n1 php -l | grep -v '^(No|Ok) /'", id="xargs"),
    pytest.param(f"cd {CI}; sed -n '/jobs:/,/steps:/p' .github/workflows/lint.yml; ls /", id="workflow"),
    pytest.param("git show origin/main:scripts/_test/ci-select.py | sed -n '30,54p;60,70p'; ls ~", id="file-name"),
    # Shapes of two more reports; their exact commands were not given.
    pytest.param("cd /data/a && git add .github/ci-watch.json; git commit -q -m 'T-1: watch / retry' && git log -1",
                 id="commit"),
    pytest.param("python - <<'EOF'\np='.github/ci-watch.json'\ns=open(p).read()\n"
                 "open(p,'w').write(s.replace('a / b','c'))\nEOF", id="python-edit"),
])
def test_a_folder_named_ci_something_is_no_copy_command(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    pytest.param(f"cd {CI}; ci -l a ~", id="alias"),
    pytest.param(f"cd {CI}; /usr/bin/ci a ~", id="path"),
    pytest.param(f"cd {CI}; cp -r a ~", id="cp"),
    pytest.param(f"{CI}/x; mv crew ~/.claude", id="mv"),
    pytest.param(f"tar xf {CI}/a.tar -C ~", id="tar"),
    pytest.param(f"cp -r {CI} ~/.claude", id="source"),
    pytest.param(f"D=~/.claude; cp -r {CI}/crew $D", id="variable-folder"),
    pytest.param(f"echo x > {CFG}; ls {CI}", id="redirect"),
    pytest.param(f"python {CI}/w.py {CFG}", id="config-named"),
    pytest.param(f"{CI} a {CFG}", id="the-folder-run"),
    pytest.param(f"echo '{K}' | {CI}/w", id="key"),
    pytest.param("/usr/bin/ci-$X a ~", id="unknown-ending"),
    pytest.param("/usr/bin/ci'' -l a ~", id="quotes-that-end-the-name"),
    pytest.param("/usr/bin/ci-5.9 a ~", id="version"),
    pytest.param("ci-l a ~", id="no-folder"),
    pytest.param("/usr/bin/install-sh -d a ~", id="install-sh"),
    pytest.param("/usr/bin/cp-static -r a ~", id="cp-static"),
])
def test_a_copy_beside_a_folder_named_ci_something_blocked(command):
    assert refusal(command) == AUTO


@pytest.mark.parametrize("command", [
    "ci a ~ # /ci-x", "Copy-Item a ~ -Recurse; ls /ci-x", "cpi a ~ -Recurse; ls /ci-x",
    "Microsoft.PowerShell.Management\\Copy-Item a ~ -Recurse",
])
def test_powershell_copies_beside_a_folder_named_ci_something_blocked(command):
    assert refusal(command, "PowerShell") == AUTO


@pytest.mark.parametrize("command", [
    pytest.param("d=/g/s; grep -nE '^RUN|plan-|run-' \"$d\"/*.py \"$d\"/*.sh; ls -l \"$d\"; cat /g/s/a.output",
                 id="reported"),
    pytest.param("S=/g/s; grep -n \"^import\\|^from\" $S/review_*.py $S/x.py", id="mobile"),
    pytest.param("S=/g/s; cd $S; grep -rnE 'foo|bar' $S/*.p* $S/app.ts | head -20", id="piped"),
    pytest.param("S=/g/s; for f in $S/a $S/b; do grep -cE 'x|y' $f/*.py; done", id="loop"),
])
def test_a_wildcard_that_only_readers_get_is_no_script(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    pytest.param(f"V=x; echo {GLOB} $V | bash", id="printed-to-shell"),
    pytest.param(f"V=x; grep -E 'a|b' a.py; python {GLOB} $V", id="script-after"),
    pytest.param(f"V=x; grep -E 'a|b' $(python {GLOB} $V)", id="substitution"),
    pytest.param(f"V=x; alias ls=python; ls a; python {GLOB} $V", id="alias"),
    pytest.param(f"V=x; ls a | xargs python {GLOB} $V", id="xargs"),
    pytest.param(f"V=x; rg --pre python a {GLOB} $V; python {GLOB} $V", id="rg-program"),
    pytest.param(f"V=x; echo 'x|y'; . {GLOB} $V; bash {GLOB} $V", id="sourced"),
])
def test_a_wildcard_beside_readers_blocked(command):
    assert "wildcard script path" in (refusal(command) or "")


@pytest.mark.parametrize("command", [
    f"V=x; python {GLOB} $V", f"V=x; echo {GLOB} $V | bash", f"V=x; echo {GLOB} $V > a.sh", f"PATH=/t; ls {GLOB}",
    f"V=x; . {GLOB} $V", f"export V=x; ls {GLOB}", f"ls() {{ python $1; }}; ls {GLOB}", f"ls {GLOB} $V", "", " ",
    f"V=x; cat {GLOB} $V | python", f"V=x; grep() {{ python $@; }}; grep {GLOB} $V", "V=x", "cd /t",
    f"V=x; for f in {GLOB}; do python $f $V; done", f"rg --pre python a {GLOB}",
    f"V=x; ls $(python {GLOB} $V)", f"V=x; command python {GLOB} $V",
])
def test_a_command_that_may_run_something_is_not_only_read(command):
    assert not scope_data.runs_no_script(command)


def test_readers_in_powershell_are_judged_as_before():
    assert "wildcard script path" in (refusal(f"$V='x'; python {GLOB} $V; ls 'a|b'", "PowerShell") or "")


# CLDDEV-288, fourth slice: more read-only `gh` and `git` loops, and pytest given test files by a wildcard.
TOKEN = 'GH_TOKEN="$(gh auth token --user me)"'
HEAD = "gh pr view $n -R o/r --json headRefName --jq .headRefName"
SHOWN = f'echo "$n $(git show origin/$b:{PLUGIN_JSON} | grep version)"'
WILD = "tests/test_verify" + "_trust*.py"
PYTEST = f"python -m pytest -q {WILD}"
CREWS = "python -m pytest tests/test_crew*.py"


@pytest.mark.parametrize("command", [
    # Commands the guard refused on 2026-12-26 and 2026-12-27, shortened.
    pytest.param(f'for b in $(gh pr list -R o/r --json headRefName --jq ".[].headRefName"); do echo "$b $(git show '
                 f'origin/$b:{PLUGIN_JSON} | grep version)"; done', id="repo-option"),
    pytest.param(f'for s in $(git log -3 --format=%H origin/main); do echo "== ${{s:0:9}}"; done; {SHOW}',
                 id="part-of-a-commit"),
    pytest.param(f"export {TOKEN}; for r in a b; do git show origin/$r:{PLUGIN_JSON}; done", id="exported-token"),
    pytest.param(f"for n in 1 2; do b=$({TOKEN} {HEAD}); {SHOWN}; done", id="head-of-a-pull-request"),
    pytest.param(f"n=7; b=$({HEAD}); {SHOWN}", id="head-without-a-token"),
    pytest.param(f"{SHOW} | sed -n 1,2p; sed -n 4,5p a.log b.log", id="sed-files"),
])
def test_read_only_loops_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    pytest.param(f"for s in $(echo x); do git log ${{s:0:9}}; done; {SHOW}", id="part-as-an-option"),
    pytest.param(f"for s in $(echo x); do sed -n 1p ${{s:0:2}} a; done; {SHOW}", id="part-given-to-sed"),
    pytest.param(f"s=abc; printf '%s' ${{s:0:2}}; {SHOW}", id="part-given-to-printf"),
    pytest.param(f"s=abc; grep ${{s:0:2}} a; {SHOW}", id="part-given-to-grep"),
    pytest.param(f"s=abc; for x in ${{s:0:2}}; do echo $x; done; {SHOW}", id="part-in-a-loop"),
    pytest.param(f"s=abc; cd ${{s:0:2}}; {CHECKS}; {LOOP}", id="part-beside-python"),
    pytest.param(f'for b in a c; do git show origin/$b:{PLUGIN_JSON}; python "${{b:0:1}}"; done',
                 id="part-given-to-python"),
    pytest.param(f'for b in a c; do git show origin/$b:{PLUGIN_JSON}; echo "${{b:0:1}}"; done; {CHECKS}',
                 id="part-printed-beside-python"),
    pytest.param(f"export PATH=/x; {SHOW}", id="export-path"),
    pytest.param(f"export BASH_ENV=x; {SHOW}", id="export-bash-env"),
    pytest.param(f"export GH_TOKEN=$(echo a PATH=x); {SHOW}", id="export-anything-printed"),
    pytest.param(f'"GH_TOKEN=$(gh auth token)" gh pr list; {SHOW}', id="token-in-quotes"),
    pytest.param(f'GH_TOK""EN="$(gh auth token)" gh pr list; {SHOW}', id="token-in-pieces"),
    pytest.param(f"{TOKEN} tee $f; {SHOW}", id="token-before-another-program"),
    pytest.param(f"n=7; b=$({HEAD}); git log $b; {SHOWN}", id="head-as-an-option"),
    pytest.param(f"n=7; b=$({HEAD.replace('o/r', 'x.example/o/r')}); {SHOWN}", id="head-from-another-server"),
    pytest.param(f"n=7; b=$({HEAD.replace('--jq .headRefName', '--jq .title')}); {SHOWN}", id="title"),
    pytest.param(f"for n in $(echo x); do b=$({HEAD}); {SHOWN}; done", id="printed-number"),
    pytest.param(f"n=7; b=$({HEAD})x; {SHOWN}", id="head-and-more"),
    pytest.param(f"n=7; b=$({HEAD} | tee $f); {SHOWN}", id="head-piped"),
    pytest.param(f"{SHOW}; sed -n 1,2p -i a", id="sed-option-after-the-program"),
    pytest.param(f"for s in $(echo x); do sed -n 1,2p $s; done; {SHOW}", id="sed-given-printed-output"),
])
def test_loops_that_are_not_proven_read_only_blocked(command):
    assert refusal(command) == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(f"cd /w && {PYTEST} tests/test_a.py -n 6 -rs 2>&1 | tail -60 | cut -c1-260", id="reported"),
    pytest.param("T=plugin/crew/tests; python -m pytest $T/test_crew*.py $T/test_b.py -q -n 8 | grep -E 'a|b'",
                 id="folder-in-a-variable"),
    pytest.param(f"V=x; {PYTEST} $V/test_a.py", id="variable-after-the-name"),
    pytest.param(f"MSYS_NO_PATHCONV=1 wsl.exe -d U -- bash -c 'cd /r && timeout 900 python3 -m {PYTEST[10:]} "
                 "tests/test_b.py 2>&1 | tail -5'", id="wsl"),
    pytest.param(f'S="G:/s"; for f in 1 2; do grep -nE "{WILD[:-4]}_auto.py:[0-9]+" $S/$f.log; done',
                 id="searched-for"),
    pytest.param(f"PYTHONDONTWRITEBYTECODE=1 {PYTEST} -p no:cacheprovider -k 'a or b' --tb=short", id="options"),
])
def test_pytest_given_test_files_by_a_wildcard_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    pytest.param(f"V=x; {PYTEST}; python {GLOB} $V", id="script-after"),
    pytest.param(f"V=x; {PYTEST} | python {GLOB} $V", id="piped-to-a-script"),
    pytest.param(f"V=x; python {WILD} $V", id="not-pytest"),
    pytest.param(f"V=x; python -m pytest tests/{GLOB} $V", id="another-name"),
    pytest.param(f"V=x; python -m pytest tests/test_*/{GLOB} $V", id="wildcard-folder"),
    pytest.param(f"V=x; for f in {WILD}; do python ${{f#tests/test_}} $V; done", id="name-cut-in-a-loop"),
    pytest.param(f"V=x; echo {WILD} $V | sed s,tests/test_,, | sh", id="name-cut-by-sed"),
    pytest.param(f"V=x; echo {WILD} $V | cut -c12- | xargs python", id="name-cut-for-xargs"),
    pytest.param(f"python() {{ command python {GLOB} $1; }}; {PYTEST} $V", id="function"),
    pytest.param(f"V=x; wsl -d U -- bash -c 'python -m pytest tests/test_a.py; python {GLOB} $V'", id="wsl-script"),
])
def test_a_wildcard_script_beside_pytest_blocked(command):
    assert "trust" in (refusal(command) or "")


@pytest.mark.parametrize("command", [
    f"{PYTEST} $V", f"{PYTEST} -c x.ini", f"{PYTEST} --rootdir=x", f"{PYTEST} -p x", f"{PYTEST} -k $V",
    f"{PYTEST} a.py",
    f"{PYTEST} tests/verify_trust.py", f"V=x; {PYTEST} $V", "python -m pytest -q", f"python -m pytest_x {WILD}",
    f"'python' -m pytest {WILD}", f"tee {WILD}", f"{PYTEST} > a.txt", f"{PYTEST}; bash a.sh", f"f={WILD}; echo $f",
    f"for f in {WILD}; do echo $f; done", f"mkdir {WILD[6:]}", f"cd {WILD}", f"{PYTEST} \\\n -q", f"{PYTEST} &",
    "for t in $(echo x); do python -m pytest $t/test_a.py; done", f"PYTHONPATH=x {PYTEST}", f"timeout $V {PYTEST}",
    f"wsl -d U -- bash -c '{PYTEST} \"$V\"'", f"wsl -d U -- sh x '{PYTEST}'", f"wsl -d U -- bash -c '{PYTEST}' x; sh",
    f"echo qANYq; {PYTEST}", f"{PYTEST}\r", "tar xf a", f"python -m pytest {WILD}x", f"python -m pytest x{WILD[6:]}",
])
def test_a_command_that_may_run_more_than_tests_is_not_only_tests(command):
    assert not scope_data.runs_only_tests(command)


@pytest.mark.parametrize("script", ["python verify_t*st.p\\\ny $V", f"python {GLOB} \\\n$V"])
def test_a_joined_reading_is_not_only_tests_blocked(script):
    """CLDDEV-296, as `test_a_joined_reading_hides_no_script_run`."""
    assert "wildcard script path" in (refusal(f'V=x; {CREWS}; echo "x \\\\\n"; {script} "') or "")


def test_pytest_in_powershell_is_judged_as_before():
    assert "wildcard script path" in (refusal(f"$V='x'; {CREWS}; python {GLOB} $V", "PowerShell") or "")


@pytest.mark.parametrize("command", [
    "git fetch -q origin ci/draft-skip && cd /", "git fetch origin ci/x; cd ~",
    "cd /data/a && git fetch -q origin main ci/x && git rev-parse ci/x; cd ~",
    "for n in 1 2; do git log --oneline -3 origin/ci/x; done; cd /",
])
def test_a_branch_named_ci_something_is_no_copy_command(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    "git fetch -q origin ci/a; ci a ~", "git fetch -q origin ci/a; cp -r a ~", "ci /a ~", "ci ./a ~",
    "/usr/bin/cp/a a ~",
    "git fetch origin ci/a; mv crew ~/.claude", "ci/$X a ~",
    # A folder named `ci/x` is a source, and these fill or replace a folder from it.
    "git clone ci/x ~/.claude/crew", "git clone -q ci/x ~/.claude/crew", "gh repo clone ci/x ~/.claude/crew",
    "cd ~/.claude && git checkout ci/x -- crew", "cd ~/.claude; git submodule add ci/x crew",
    "bash ci/x crew ~/.claude", "ci/x crew ~/.claude", "python ci/x crew ~/.claude",
    "git switch ci/x; cd ~", "git restore -s ci/x; cd ~", "git worktree add ci/x; cd ~", "git pull origin ci/x; cd ~",
    "git fetch origin ci/x; git clone ci/x ~/.claude/crew", "git fetch origin ci/x && cd ~ && ls",
    # Beside a real fetch: the config's folder is named, quoted too, or another git command has the branch.
    "git fetch origin ci/x; cd ~/.claude", "git fetch origin ci/x; cd ~; cd crew",
    "git fetch origin ci/x; cd ~; cd 'cr'ew", "git fetch origin ci/x; cd ~; echo clone",
    "git fetch origin ci/x; git show ci/x:a; cd ~",
])
def test_a_copy_beside_a_branch_named_ci_something_blocked(command):
    assert refusal(command) == AUTO


@pytest.mark.parametrize("command", [
    "git clone ci/x ~/.claude/crew", "cd ~/.claude; git checkout ci/x -- crew", "ci/x crew ~/.claude",
    "git fetch origin ci/x; cd ~",
])
def test_a_branch_named_ci_something_in_powershell_blocked(command):
    assert refusal(command, "PowerShell") == AUTO


@pytest.mark.parametrize("head", ["python -m pytest ", "git show $b:a/crew/",
                                  "python -m pytest tests/test_*.py; b=$(gh "])
@pytest.mark.parametrize("unit", ["test_*.py ", "test_*", "a/", "a/test_", "$b/", "S=G:/s ", 'S="G:/s" ', "${b:0:9}",
                                  "$(", 'GH_TOKEN="$(gh auth token)" ', "b=$(gh pr view 1 ", "-q ", "'", '"', "; ",
                                  "b=$(gh pr view 1 -R o/r ", "wsl -d U -- bash -c '"])
def test_tests_and_loops_are_read_in_bounded_time(head, unit):
    text = head + unit * (48_000 // len(unit))
    units = cpu_units(lambda: (scope_data.runs_only_tests(text), scope_data.without_git_names(text)), 10)[1]
    assert units < 20, units


# -- CLDDEV-319: the config's path held in shell variables --------------------------------------

VARS = "D=~/.claude; C=crew; "
INTO = f"echo x > ~/.claude/$C/{NAME}"
DECOYS = "".join(f"a{i}=1; a{i}=2; " for i in range(6))
USED = " ".join(f"$a{i}" for i in range(6))


@pytest.mark.parametrize("command", [
    pytest.param(f"{VARS}echo x > $D/$C/{NAME}", id="two-names"),
    pytest.param(f'{VARS}echo x > "$D/$C/{NAME}"', id="quoted"),
    pytest.param(f"{VARS}echo x > ${{D}}/${{C}}/{NAME}", id="braces"),
    pytest.param(f"C=crew; {INTO}", id="one-name"),
    pytest.param(f"{VARS}F={NAME}; echo x > $D/$C/$F", id="file-name"),
    pytest.param(f"{VARS}cp x.json $D/$C/{NAME}", id="cp"),
    pytest.param(f"{VARS}mv x.json $D/$C/{NAME}", id="mv"),
    pytest.param(f"{VARS}echo x | tee $D/$C/{NAME}", id="tee"),
    pytest.param(f"{VARS}sed -i s/a/b/ $D/$C/{NAME}", id="sed"),
    pytest.param(f"D=$HOME/.claude; C=crew; echo x > $D/$C/{NAME}", id="home"),
    pytest.param(f"H=~; D=$H/.claude; C=crew; echo x > $D/$C/{NAME}", id="chain"),
    pytest.param(f"w() {{ echo x > $D/$C/{NAME}; }}; {VARS}w", id="set-after"),
    pytest.param(f"T=$D/$C/{NAME}; D=~/.claude; C=crew; cp x $T", id="whole-path-in-one-name"),
    pytest.param(f"D=~/.claude; A=cr; B=ew; echo x > $D/$A$B/{NAME}", id="pieces"),
    pytest.param(f"C='cr'\"ew\"; {INTO}", id="quoted-pieces"),
    pytest.param(f"C=x; C=crew; {INTO}", id="second-value"),
    pytest.param(f"C=cr; C+=ew; {INTO}", id="appended"),
    pytest.param(f"export C=crew; {INTO}", id="export"),
    pytest.param(f"C=crew && {INTO}", id="and"),
    pytest.param(f"C=crew\n{INTO}", id="newline"),
    pytest.param(f"C=crew; cd ~/.claude/$C && cp x {NAME}", id="cd"),
    pytest.param(f"C=crew; cd ~/.claude; cp x $C/{NAME}", id="cd-parent"),
    pytest.param(f"for C in crew; do {INTO}; done", id="loop"),
    pytest.param(f"for C in a b crew; do {INTO}; done", id="loop-last"),
    pytest.param(f"C=crew sh -c '{INTO}'", id="prefix"),
    pytest.param(f"C=crew; PATH=/x; cat ~/.claude/$C/{NAME} $PATH", id="path-changed"),
])
def test_config_path_in_assigned_names_blocked(command):
    assert refusal(command) == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(f"read C; {INTO}", id="read"),
    pytest.param(f"for C in {{a,crew}}; do {INTO}; done", id="loop-over-a-brace-list"),
    pytest.param(f"L='a crew'; for C in $L; do {INTO}; done", id="loop-over-a-variable"),
    pytest.param("read C; tar -xf a.tar -C ~/.claude/$C", id="tar"),
    pytest.param("read C; tar -xC~/.claude/$C -f a.tar", id="tar-attached"),
    pytest.param("read C; unzip a.zip -d ~/.claude/$C", id="unzip"),
    pytest.param("read C; cd ~/.claude/$C && tar -xf /tmp/a.tar", id="tar-after-cd"),
    pytest.param("read C; cp -r stage/. ~/.claude/$C", id="tree"),
    pytest.param(f"read C; cp {NAME} ~/.claude/$C", id="file-into-the-folder"),
    pytest.param("read C; mv stage ~/.claude/$C", id="folder-moved"),
    pytest.param("read C; ln -sfn /tmp/stage ~/.claude/$C", id="folder-linked"),
    pytest.param(f"read C; cd ~/.claude/$C; T=$(pwd); cp x $T/{NAME}", id="working-folder"),
    pytest.param(f"read C; cd ~/.claude/$C; cd_=1; T=$PWD; cd /tmp; cp x $T/{NAME}", id="working-folder-kept"),
    pytest.param(f"read C; cd ~/.claude/$C; cp x ~+/{NAME}", id="working-folder-tilde"),
    pytest.param(f"read C; cd ~/.claude/$C; T=$(git rev-parse --show-toplevel); cp x $T/{NAME}", id="checkout"),
    pytest.param(f"cd ~/.claude; C=crew; cp x $PWD/$C/{NAME}", id="working-folder-and-name"),
    pytest.param(f"read TMPDIR; echo ~/.claude; echo x > $TMPDIR/{NAME}", id="temp-folder-read"),
    pytest.param(f"for TMPDIR in ~/.claude/*; do echo x > $TMPDIR/{NAME}; done", id="temp-folder-loop"),
    pytest.param(f"echo ~/.claude; : ${{TMPDIR:=x}}; echo x > $TMPDIR/{NAME}", id="temp-folder-default"),
    pytest.param(f"V=TMPDIR; read $V; echo ~/.claude; echo x > $TMPDIR/{NAME}", id="temp-folder-by-name"),
    pytest.param(f"C=x; V=C; read $V; {INTO}", id="read-by-name"),
    pytest.param(f"C=x; read C; {INTO}", id="read-over-a-value"),
    pytest.param(f"printf -v C crew; {INTO}", id="printf"),
    pytest.param(f"C=xcrew; echo x > ~/.claude/${{C#x}}/{NAME}", id="trimmed"),
    pytest.param(f"D=$(dirname ~/.claude/x); read C; dd if=x of=$D/$C/{NAME}", id="dd"),
    pytest.param(f"D=$(dirname ~/.claude/x); read C; curl -so $D/$C/{NAME} http://x", id="curl"),
    pytest.param(f"read C; echo x > ~/.claude/plugins/../$C/{NAME}", id="folded-folder"),
    pytest.param(f"C=$(echo crew); {INTO}", id="substitution"),
    pytest.param(f"C=`echo crew`; {INTO}", id="backticks"),
    pytest.param(f"echo x > ~/.claude/$(echo crew)/{NAME}", id="substitution-in-the-path"),
    pytest.param(f"echo x > ~/.claude/${{C:-crew}}/{NAME}", id="default"),
    pytest.param(f"C=(crew); echo x > ~/.claude/${{C[0]}}/{NAME}", id="array"),
    pytest.param(f"w() {{ echo x > ~/.claude/$1/{NAME}; }}; w crew", id="argument"),
    pytest.param(f"{INTO}", id="inherited"),
    pytest.param(f"for C in cre*; do {INTO}; done", id="loop-over-a-wildcard"),
    pytest.param(f"read C; cp x ~/.claude/$C/{NAME}", id="cp"),
    pytest.param(f"read C; cp x ~/.claude/cr$C/{NAME}", id="part-of-the-folder"),
    pytest.param("read C F; cp x ~/.claude/$C/$F", id="file-name"),
    pytest.param(f"read C; cd ~/.claude/$C && cp x {NAME}", id="cd"),
    pytest.param(f"read C; cd ~/.claude; cd $C; cp x {NAME}", id="cd-twice"),
    pytest.param(f"read C; cat $(tee ~/.claude/$C/{NAME})", id="inside-a-substitution"),
    pytest.param(f"read C; echo ~/.claude/$C/{NAME} | xargs tee", id="piped-name"),
    pytest.param(f"D=$(dirname ~/.claude/x); read C; echo x > $D/$C/{NAME}", id="folder-and-name"),
    pytest.param(f"D=$(dirname ~/.claude/x); read C; cp x $D/$C/{NAME}", id="cp-folder-and-name"),
    pytest.param(f"read X; echo .claude; echo x > ~/$X/{NAME}", id="two-folders-in-one-name"),
    pytest.param(f"{DECOYS}D=y; D=~/.claude; C=y; C=crew; F=y; F={NAME}; echo {USED} > $D/$C/$F",
                 id="more-values-than-are-tried"),
    pytest.param(f"{DECOYS}D=y; D=~/.claude; C=y; C=crew; T=y; T=$D/$C/{NAME}; echo {USED} > $T",
                 id="whole-path-past-the-values-tried"),
    pytest.param("read C; cp -t~/.claude/$C config.json", id="target-attached"),
    pytest.param("read C; cp -r a b c -t ~/.claude/$C", id="target-last"),
])
def test_config_path_in_names_not_known_blocked(command):
    assert refusal(command) == AUTO


# Every way the command may give C a value. None is worked out, so none can make the path safe.
SETS_C = {
    # A value that stops at a quote, or holds something not read.
    "ticks-quoted": 'C="`echo crew`"',
    "ticks-glued": 'C="cr`echo ew`"',
    "ticks-after-a-quote": "C='cr'\"`echo ew`\"",
    "ticks-exported": 'export C="`cat name`"',
    "ticks-line": 'C="`cat name`"\n:',
    "ansi-quote": "crew=x; : $crew; C=$'crew'",
    "ansi-quote-codes": "C=$'\\x63rew'",
    "translated-quote": 'crew=x; : $crew; C=$"crew"',
    "open-expansion": "C=${X/a;b/crew}",
    "quoted-assignment": 'export "C=crew" "D=x"',
    "quoted-name": "export 'C='crew",
    "script-and-a-quote-in-a-comment": 'eval "x=1; C=crew"; : # "\n:',
    "backslash-in-quotes": "C='x\\..\\crew'",
    "value-swallowed-in-a-script": "eval 'A='; C=crew; B=''",
    # A loop's list.
    "list-quoted-semicolon": "for C in 'a;b' crew; do :; done",
    "list-double-quoted-semicolon": 'for C in "a;b" crew; do :; done',
    "list-escaped-semicolon": "for C in a\\;b crew; do :; done",
    "list-pattern": "for C in @(crew|x); do :; done",
    "list-next-line": "for C\nin crew; do :; done",
    "list-of-arguments": "set -- crew; for C do :; done",
    "select": "select C in crew; do break; done",
    # A builtin that fills the names it is given.
    "read-prompt-semicolon": "read -p 'a; b? ' C",
    "read-prompt-pipe": "read -p 'y|n? ' C",
    "read-double-quoted-prompt": 'read -p "a; b" C',
    "read-escaped-prompt": "read -p a\\;b C",
    "read-quoted-name": 'read "C"',
    "read-split-name": "read C''",
    "read-after-an-input": "read < f C",
    "read-attached": "read -raC < f",
    "read-by-name-after-a-prompt": "V=C; read -p 'a; b' $V",
    "read-by-name-in-quotes": 'V=C; read "$V"',
    "read-by-part-of-a-name": "V=C; read ''$V",
    "read-by-ticks": "read `echo C`",
    "printf-attached": "printf -vC crew",
    "printf-apart": "printf -v C crew",
    "printf-quoted-option": 'printf "-v" C crew',
    "printf-attached-name-held": "V=C; printf -v$V crew",
    "mapfile": "mapfile -t C < f",
    "getopts": "getopts 'a;b' C",
    "wait": "wait -n -p C",
    "nameref": "declare -n r=C; r=crew",
    "nameref-held": "V=C; declare -n r=$V; r=crew",
    "declare-in-quotes": "declare \"$V=crew\"",
    "export-of-a-file": "export $(cat .env)",
    # An element, arithmetic and other forms.
    "element": "C[0]=crew",
    "element-appended": "C=; C[0]+=crew",
    "array": "C=(crew)",
    "array-appended": "C=; C+=(crew)",
    "default": ": ${C:=crew}",
    # Text run in this shell.
    "dot-file": ". ./e.sh",
    "dot-file-quoted": '"." ./e.sh',
    "dot-file-after-and": "true && . ./e.sh",
    "dot-file-in-a-block": "if true; then . ./e.sh; fi",
    "dot-file-with-a-variable": 'A="b c" . ./e.sh',
    "dot-file-builtin": "builtin . ./e.sh",
    "source-file": "source ./e.sh",
    "source-after-command": "command source ./e.sh",
    "eval-held": 'eval "$X"',
    "eval-ticks": "eval `cat f`",
    "eval-words": "eval C=crew",
    "eval-of-a-name": "eval '$V=crew'",
    # Around the builtin: an input before it, its name in pieces, an indirect name, a prefix.
    "read-after-a-redirect": ">/dev/null read C",
    "read-in-pieces": "re''ad C",
    "indirect-default": "V=C; : ${!V:=crew}",
    "dot-file-after-an-assignment": "A=1 . ./e.sh",
    "dot-file-after-a-redirect": "2>/dev/null . ./e.sh",
    "trap": "trap 'C=crew' DEBUG",
    "alias": "alias n='C=crew'; n",
    # Plain values.
    "plain": "C=notes",
    "plain-quoted": "C='a;b'",
    "plain-appended": "C=a; C+=b",
    "plain-list": "for C in a 'b;c' d; do :; done",
    "plain-subshell": "(C=x)",
}


@pytest.mark.parametrize("sets", SETS_C.values(), ids=SETS_C)
@pytest.mark.parametrize("first", ["", "C=x; "], ids=["alone", "after-a-value"])
@pytest.mark.parametrize("use", [INTO, "tar -xf a.tar -C ~/.claude/$C"], ids=["write", "tar"])
def test_no_assignment_makes_a_path_safe(first, sets, use):
    assert refusal(f"{first}{sets}; {use}") == AUTO


@pytest.mark.parametrize("sets", [
    pytest.param(f"PWD=x; cd ~/.claude/crew; echo x > $PWD/{NAME}", id="working-folder"),
    pytest.param(f"echo ~/.claude; REPLY=x; read < f; echo x > $REPLY/{NAME}", id="reply"),
    pytest.param(f"echo ~/.claude; OLDPWD=x; cd ~/.claude/plugins; cd /tmp; echo x > $OLDPWD/{NAME}", id="last-folder"),
    pytest.param(f"P=\"`echo ~/.claude/crew`\"; echo x > $P/{NAME}", id="whole-path"),
    pytest.param(f"E=ew; eval \"x=1; C=cr\"; : # \"\n:; echo x > ~/.claude/$C$E/{NAME}", id="split-folder"),
    pytest.param(f"P='.claude\\crew'; echo x > ~/$P/{NAME}", id="backslash-path"),
])
def test_a_name_the_shell_fills_or_a_whole_path_blocked(sets):
    assert refusal(sets) == AUTO


@pytest.mark.parametrize("sets", [
    "foreach ($C in 'crew') { }", "$C, $D = 'crew', 'x'", "$D, $C = 'x', 'crew'", "${C} = 'crew'", "$C += 'crew'",
    "Set-Item variable:C crew", "New-Variable -Name C crew", "Get-Name -OutVariable C", "Get-Name -OutVariable:C",
    "$C = \"$(Get-Name)\"", ". ./e.ps1", "iex $X", "Set-Variable $V crew", "Get-Name | Set-Variable -Name 'C'",
    "'crew' | Set-Variable C", "[ref]$r = $C; $r.Value = 'crew'", "F ([ref]$C)", "Set-Content variable:C crew",
    "$variable:C = 'crew'", "$C = 'notes'",
])
def test_no_powershell_assignment_makes_a_path_safe(sets):
    assert refusal(f"$C='x'; {sets}; Set-Content \"$HOME/.claude/$C/{NAME}\" x", "PowerShell") == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(f"$C='crew'; Set-Content \"$HOME/.claude/$C/{NAME}\" x", id="set-content"),
    pytest.param(f"$C = \"crew\"; Set-Content \"$HOME\\.claude\\$C\\{NAME}\" x", id="backslashes"),
    pytest.param(f"$c='crew'; Set-Content \"$HOME/.claude/$C/{NAME}\" x", id="letter-case"),
    pytest.param(f"$env:C='crew'; Set-Content \"$HOME/.claude/$env:C/{NAME}\" x", id="environment"),
    pytest.param(f"$C='crew'; Set-Content (Join-Path $HOME \".claude/$C/{NAME}\") x", id="join-path"),
    pytest.param(f"$D=\"$HOME/.claude\"; $C='crew'; 'x' > \"$D/$C/{NAME}\"", id="redirect"),
    pytest.param(f"$C = Get-Name; Set-Content \"$HOME/.claude/$C/{NAME}\" x", id="not-known"),
    pytest.param(f"$C = 'cr' + 'ew'; Set-Content \"$HOME/.claude/$C/{NAME}\" x", id="expression"),
    pytest.param(f"Set-Variable C crew; Set-Content \"$HOME/.claude/$C/{NAME}\" x", id="set-variable"),
    pytest.param(f"& {{ param($C='crew') Set-Content \"$HOME/.claude/$C/{NAME}\" x }}", id="parameter"),
])
def test_config_path_in_powershell_names_blocked(command):
    assert refusal(command, "PowerShell") == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(f"out=build; echo x > $out/{NAME}", id="other-folder"),
    pytest.param("C=crew; echo x > plugin/$C/notes.md", id="other-file"),
    pytest.param("D=~/.claude; ls $D", id="listing"),
    pytest.param(f"{VARS}cat $D/$C/{NAME}", id="read"),
    pytest.param(f"DIR=~/.claude; SUB=crew; cat $DIR/$SUB/{NAME}", id="read-long-names"),
    pytest.param(f"{VARS}echo x > $D/$C/{NAME}.bak", id="backup"),
    pytest.param(f'C=crew; git commit -m "$C {NAME}"', id="message"),
    pytest.param(f"for p in crew notify; do cat plugin/$p/{NAME}; done", id="loop"),
    pytest.param("for d in skills agents; do cp $d/x.md ~/.claude/$d/x.md; done", id="other-folders"),
    pytest.param(f"for d in $(ls ~/.claude); do cat ~/.claude/$d/{NAME}; done", id="read-not-known"),
    pytest.param(f"read d; cp x ~/.claude/plugins/$d/{NAME}", id="deeper-folder"),
    pytest.param(f"read d; cp x ~/.claude/my-$d/{NAME}", id="folder-that-cannot-be-crew"),
    pytest.param("read d; cp x ~/.claude/$d/notes.md", id="file-that-cannot-be-the-config"),
    pytest.param(f"read R; cp a.json $R/.crew/{NAME}", id="repo-config"),
    pytest.param(f"read R; echo x > $R/plugin/crew/{NAME}", id="plugin-folder"),
    pytest.param(f"read R; cp $R/{NAME} plugin/crew/x.json", id="copied-from"),
    pytest.param("read R F; cp plugin/crew/x.py $R/$F", id="nothing-known"),
    pytest.param(f"cd $WT && cp a plugin/crew/{NAME}", id="cd"),
    pytest.param("read d; tar -xf a.tar -C ~/.claude/plugins/$d", id="tar-deeper-folder"),
    pytest.param("read d; tar -xf a.tar -C /opt/$d; ls plugin/crew", id="tar-other-folder"),
    pytest.param(f"for d in {{a,b}}; do cp plugin/$d/{NAME} /tmp/$d.json; done", id="loop-over-a-brace-list"),
    pytest.param("for d in a b c d; do for e in x y z w; do\n" + "".join(
        f"cp src/$d/file{i}.py out/$e/dir{i}/file{i}.py\n" for i in range(150)) + "done; done", id="long-loops"),
    pytest.param("W=/g/a/b/c/d/e/f; for a in 1 2 3 4; do for b in 1 2 3 4; do " + "".join(
        f"cp $W/f{i}-$a-$b.py out/f{i}.py; " for i in range(100)) + "done; done", id="many-copies-in-loops"),
    pytest.param(f"echo x > $OUT/{NAME}", id="names-neither-folder"),
    pytest.param(f"echo x > $(mktemp -d)/{NAME}; ls plugin/crew", id="mktemp-in-the-path"),
    pytest.param(f"cp a.json $(pwd)/{NAME}; ls plugin/crew", id="working-folder-in-the-path"),
    pytest.param(f'cp a.json "$(git rev-parse --show-toplevel)/{NAME}"; ls plugin/crew', id="checkout-in-the-path"),
    pytest.param(f"echo x > $HOME/{NAME}; ls plugin/crew", id="home"),
    pytest.param("echo x > $OUT/$F; ls plugin/crew", id="nothing-known-and-no-config-named"),
    pytest.param("cp -r plugin/crew $S/m$b/ && cp a plugin/crew/b; cp x $S/e$b", id="start-of-another-name"),
    pytest.param(f"cp a $S/ew/{NAME}; ls plugin/crew", id="end-of-the-folder-name"),
    pytest.param(f"mkdir -p ~/.claude/$d; ls plugin/crew/{NAME}", id="folder-made"),
    pytest.param(f"echo x > /opt/$d/$F; ls plugin/crew/{NAME}", id="other-literal-folder"),
])
def test_other_paths_in_names_allowed(command, monkeypatch):
    # `tmp_path` is below the account that runs the tests, and `$S/m$b` may be any account that starts with `m`.
    home = "C:/Users/account" if os.name == "nt" else "/Users/account"
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, home)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path", lambda: f"{home}/.claude/crew/{NAME}")
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    pytest.param(f"$C='crew'; Set-Content \"plugin/$C/{NAME}\" x", id="repo-folder"),
    pytest.param(f"$c = Get-Name; Get-Content \"$HOME/.claude/$c/{NAME}\"", id="read"),
    pytest.param(f"Get-Content \"$HOME/.claude/$c/{NAME}\" | Select-Object -First 1", id="read-in-part"),
    pytest.param(f"python x.py plugin/crew/{NAME} 2>$null; Copy-Item a b > ${{NULL}}", id="output-dropped"),
])
def test_other_paths_in_powershell_names_allowed(command):
    assert refusal(command, "PowerShell") is None


@pytest.mark.parametrize("command", [
    # Harmless, but refused since no value is worked out: the folder must be written out.
    pytest.param(f"A=$B; B=notes; cp x ~/.claude/$A/{NAME}", id="value-in-a-value"),
    pytest.param("for f in *.md; do cp $f ~/.claude/$f; done", id="name-not-a-folder"),
    pytest.param(f"T=$(mktemp -d); echo x > $T/{NAME}; ls plugin/crew", id="mktemp"),
    pytest.param(f"echo x > $TMPDIR/{NAME}; ls plugin/crew", id="temp-folder"),
    pytest.param(f"R=$(git rev-parse --show-toplevel); cp a.json $R/{NAME}; ls plugin/crew", id="toplevel"),
    pytest.param(f"cd $WT; T=$(pwd); cp a.json $T/{NAME}; ls plugin/crew", id="working-folder"),
    pytest.param("read f; cp notes.md ~/.claude/$f", id="one-file"),
    pytest.param(f"out=plugin/crew; echo x > $out/{NAME}", id="repo-folder"),
    # The last part of a written path is not known, and the command names the config's file.
    pytest.param(f"T=~/.claude/crew/{NAME}; echo x > $T", id="whole-path"),
    pytest.param(f"echo ~/.claude {NAME}; cp x $D/$F", id="folder-and-file"),
    pytest.param(f"echo ~/.claude {NAME}; echo x > ~/$T", id="under-home"),
    pytest.param("cp x ~/.claude/crew/$F", id="file-in-the-config-folder"),
    pytest.param("echo x > ~/.claude/$T", id="path-below-claude"),
    pytest.param(f"echo '.cla''ude' {NAME}; echo x > $T", id="folder-named-in-pieces"),
    # What an operand is written by.
    pytest.param(f"ls .claude; cp x $D/{NAME} 2>/dev/null", id="cp-then-a-redirect"),
    pytest.param(f"ls .claude; cp x $D/{NAME} # note", id="cp-then-a-comment"),
    pytest.param(f"ls .claude; curl -so$D/{NAME} http://x", id="curl-attached"),
    pytest.param(f"ls .claude; eval cp x $D/{NAME}", id="eval-cp"),
    pytest.param(f"ls .claude; bash -c 'cp x $D/{NAME}'", id="shell-text"),
    # Folders the command moves to, whatever runs between.
    pytest.param(f"ls .claude; cd $D; echo x > crew/{NAME}", id="cd-to-a-folder-not-known"),
    pytest.param(f"cd ~/.claude; (cd /tmp); cp x cr$C/{NAME}", id="cd-back-after-a-subshell"),
    pytest.param(f"cd ~/.claude; (cd $X); cp x cr$C/{NAME}", id="cd-back-twice"),
    pytest.param(f"cd ~/.claude; (cd ~/.claude/skills); cp x cr$C/{NAME}", id="cd-back-from-another-folder"),
    pytest.param(f"w() {{ cp x cr$C/{NAME}; }}; cd ~/.claude; w", id="cd-before-a-function"),
    pytest.param(f"cd ~; ls crew; echo x > .cla$D/crew/{NAME}", id="cd-home"),
    pytest.param(f"cd ~/.claude; T=$(cp x cr$C/{NAME})", id="cd-before-a-substitution"),
    # The folders that are never the config's, where they may be.
    pytest.param(f"TMPDIR=~/.claude; echo x > $(mktemp -d)/../crew/{NAME}", id="mktemp-parent"),
    pytest.param(f"cd ~/.claude/$C; echo x > $(pwd)/{NAME}", id="pwd-after-cd"),
    pytest.param(f"GIT_WORK_TREE=~/.claude; cp x $(git rev-parse --show-toplevel)/crew/{NAME}", id="checkout-set"),
    pytest.param(f"HOME=~/.claude/crew; echo x > $HOME/{NAME}", id="home-set"),
    pytest.param(f"read HOME; ls crew; echo x > ~/{NAME}", id="home-read"),
    # How an unknown part may stand in the path.
    pytest.param(f"echo x > ~/.claude/$X/../cr$C/{NAME}", id="unknown-then-parent"),
    pytest.param(f"echo x > ~/.claude/$X/cr$C/{NAME}", id="unknown-and-empty"),
    pytest.param(f"echo x > ~/.claude/$X$Y/$Z/cr$C/{NAME}", id="unknown-and-empty-twice"),
    pytest.param(f"ls crew; echo x > ~/$X/.cla$Y/crew/{NAME}", id="unknown-and-empty-under-home"),
    pytest.param("ls crew; cp x $D/c$F", id="start-of-the-file-name"),
    pytest.param(f"ls crew {NAME}; cp x y 2> $null", id="a-bash-name-called-null"),
    pytest.param(f"echo x > ~/.claude/$C*/{NAME}", id="unknown-and-wildcard"),
    pytest.param(f"echo x > ~/.claude/{'$e' * 5000}$C/{NAME}", id="many-empty-values"),
    pytest.param(f"echo x > ~/.claude/{'${a:-' * 9}crew{'}' * 9}/{NAME}", id="defaults-in-defaults"),
    pytest.param(f"ls crew; echo x > $D/{'${a:-' * 9}crew{'}' * 9}/{NAME}", id="defaults-in-defaults-elsewhere"),
    pytest.param(f"echo x > ~/.claude/$( (echo crew) )/{NAME}", id="group-in-a-substitution"),
    # With another PATH, no program is known to only read.
    pytest.param(f"export PATH=/x; cat ~/.claude/$C/{NAME}", id="path-exported"),
    pytest.param(f"P''ATH=/x cat ~/.claude/$C/{NAME}", id="path-in-pieces"),
    pytest.param(f"read PATH < f; cat ~/.claude/$C/{NAME}", id="path-read"),
])
def test_a_path_that_may_be_the_config_is_refused(command):
    assert refusal(command) == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(f"$C='notes'; Set-Content \"$HOME/.claude/$C/{NAME}\" x", id="other-folder"),
    pytest.param(f"Set-Content \"$env:TEMP/{NAME}\" x; ls plugin/crew", id="temp-folder"),
    pytest.param(f"$env:PATH = 'C:/x'; cat \"$HOME/.claude/$C/{NAME}\"", id="path-set"),
    pytest.param(f"$env:USERPROFILE = $x; ls crew; Set-Content \"$env:USERPROFILE/{NAME}\" x", id="home-set"),
])
def test_a_powershell_path_that_may_be_the_config_is_refused(command):
    assert refusal(command, "PowerShell") == AUTO


SPACED = f'"/c/Users/John Smith/.claude/$C/{NAME}"'


@pytest.mark.parametrize("command", [
    pytest.param(f"C=crew; echo x > {SPACED}", id="echo"),
    pytest.param(f"C=crew; cat x > {SPACED}", id="cat"),
    pytest.param(f"C=crew; cat > {SPACED} <<'X'\nhi\nX", id="cat-here-document"),
    pytest.param(f"C=crew; jq . x >> {SPACED}", id="jq"),
    pytest.param(f"C=crew; cp x {SPACED}", id="cp"),
    pytest.param(f"C=crew; > {SPACED}", id="redirect-alone"),
    pytest.param(f"C=crew; cat x > '/c/Users/John Smith/.claude/'$C/{NAME}", id="quoted-in-part"),
    pytest.param(f"C=crew; cat x > /c/Users/John\\ Smith/.claude/$C/{NAME}", id="escaped-space"),
    pytest.param(f'cat x > "/c/Users/John Smith/.claude/$(echo "crew")/{NAME}"', id="quotes-in-a-substitution"),
    pytest.param(f'C=crew; cat x > "C:\\\\Users\\\\John Smith\\\\.claude\\\\$C\\\\{NAME}"', id="backslashes"),
    pytest.param(f'C=crew; cat x > "/c/Users/J (x) & S; T/.claude/$C/{NAME}"', id="operators"),
    pytest.param(f'C=crew; cat x > "$HOME/.claude/a b/../$C/{NAME}"', id="space-below-claude"),
    pytest.param(f'C=crew; cat x > "$HOME/.claude/a;b/../$C/{NAME}"', id="semicolon-below-claude"),
    pytest.param(f'C=crew; cat x > "$HOME/.claude/a=b,c/../$C/{NAME}"', id="equals-below-claude"),
    pytest.param(f"C=crew; cat x > ~/.claude/a=b,c/../$C/{NAME}", id="equals-not-quoted"),
    pytest.param(f'C=crew; cat x > "$HOME/.claude/a\\"b/../$C/{NAME}"', id="escaped-quote"),
    pytest.param(f'C=crew; cd "$HOME/.claude/a b/.."; cat x > $C/{NAME}', id="cd"),
    pytest.param(f"echo a # don't\nC=crew; cat x > '/c/Users/John Smith/.claude/'$C/{NAME}", id="after-a-comment"),
    pytest.param(f"echo 'a\nb'; C=crew; cat x > {SPACED}", id="after-a-string-of-two-lines"),
    pytest.param(f"C=crew; T=$(cat x > {SPACED})", id="in-a-substitution"),
    pytest.param(f"C=crew; bash -c 'cat x > {SPACED}'", id="in-shell-text"),
])
def test_a_quoted_config_path_with_a_space_blocked(command):
    assert refusal(command) == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(f"$C='crew'; Write-Output x > {SPACED}", id="write-output"),
    pytest.param(f"$C='crew'; Get-Content a > {SPACED}", id="get-content"),
    pytest.param(f"$C='crew'; echo x > \"C:\\Users\\John Smith\\.claude\\$C\\{NAME}\"", id="backslashes"),
    pytest.param(f"$C='crew'; echo x > C:\\Users\\John` Smith\\.claude\\$C\\{NAME}", id="escaped-space"),
    pytest.param(f"$C='crew'; Get-Content a > \"$HOME/.claude/a b/../$C/{NAME}\"", id="space-below-claude"),
    pytest.param(f"$C='crew'; Set-Content \"$HOME/.claude/a b/../$C/{NAME}\" x", id="set-content"),
])
def test_a_quoted_powershell_config_path_with_a_space_blocked(command):
    assert refusal(command, "PowerShell") == AUTO


@pytest.mark.parametrize("command", [
    pytest.param(f"cat {SPACED}", id="read"),
    pytest.param(f"cat {SPACED} > /tmp/x", id="read-to-a-file"),
    pytest.param('echo x > "/c/Users/John Smith/.claude/projects/$P/a.md"', id="other-folder"),
    pytest.param(f'echo "see ~/.claude/$C/{NAME} and more" > /tmp/x', id="named-in-text"),
    pytest.param(f'cat x > "/c/Users/John Smith/repo/{NAME}"; ls ~/.claude/$C', id="nothing-unknown"),
])
def test_a_quoted_path_with_a_space_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [f"echo x > ~/.claude/crew/{NAME}",
                                     f"D=~/.claude; echo x > $D/crew/{NAME}",
                                     f"D=~/.claude/crew; echo x > $D/{NAME}"])
def test_config_path_main_refuses_is_still_refused(command):
    assert refusal(command) == AUTO


@pytest.mark.parametrize("unit", ["a=1; ", "a=$a$a; ", "$a", "${", "$(", "`", '"', "a=\"", "a='", "%a%", "a ", "=",
                                  "for a in b; do ", "read a; ", "$a/", "~/.claude/$a/", "../", "cd $a; ", "\\", "\n",
                                  "export ", "\1 = ", "$a = 'b'; ", "read ", "read \"a; ", "read '", "read <",
                                  "printf -v",
                                  "for a in \"b ", "for a in 'b", "a='b;", ". ", "eval a ", "$a,", "$a ", "a \\",
                                  "declare -", "read -" + "a" * 60 + " ", "(", "((a) ", "> $a ",
                                  "cp $a $a/config.json; "])
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_variables_are_read_in_bounded_time(unit, tool, monkeypatch):
    monkeypatch.setattr(scope_data, "_READING_SECONDS", 120.0)  # the work itself, not the time limit
    command = f"ls crew {NAME}; {unit * (48_000 // len(unit))} $a $b"
    units = cpu_units(lambda: scope_data.Budget().refusal(command, tool, True, AUTO), 10)[1]
    assert units < 10, units


TWICE = "".join(f"{name}='1'; {name}='2'; " for name in "qrst")
STORE_WRITE = "echo x > ~/x/verify" + "-trust.json"
ADDED_UNITS = 20  # the time limit of the added reading is 4 s, about 30 units, and the hook's 15 s


@pytest.mark.parametrize("command", [
    pytest.param(f"p='{'a/' * 500}'; {TWICE}echo $q $r $s $t {' '.join(f'$p/{i}' for i in range(90))}; {STORE_WRITE}",
                 id="many-combinations"),
    pytest.param(f"p='{'a/' * 500}'; echo {' '.join(f'$p/{i}' for i in range(500))}; {STORE_WRITE}", id="many-paths"),
    pytest.param(f"p='{'a/' * 500}'; v=\"$p$p$p$p\"; {TWICE}echo $q $r $s $t $v/1 $v/2 $v/3 $v/4; {STORE_WRITE}",
                 id="values-in-values"),
    pytest.param(f"p='{'a/b ' * 500}'; {TWICE}echo $q $r $s $t {'$p' * 90}; {STORE_WRITE}", id="many-words"),
    pytest.param(f"p='{'../' * 300}'; {TWICE}cd $q$r$s$t; {'cd $p; ' * 90}{STORE_WRITE}", id="many-cds"),
])
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_values_that_grow_a_command_do_not_outlast_the_guard(command, tool):
    """The hook allows what it has not judged in time (15 s), so the whole judgement is bounded."""
    command = re.sub(r"\b(\w)=", r"$\1=", command) if tool == "PowerShell" else command
    reason, units = cpu_units(lambda: refusal(command, tool), 20)
    assert (bool(reason), units < 20) == (True, True), units


def added(command, tool="Bash"):
    """The added reading alone, also where another rule refuses the command first."""
    # pylint: disable-next=protected-access
    return scope_guard._trust_reading_refusal(command, command, tool, os.getcwd(), scope_data.Budget())


OVER = "ran out of time reading this command's variables"


def test_a_folder_too_long_to_follow_is_refused():
    assert OVER in refusal(f"cd {'a/' * 1500}$z; {'cd b/c/d/e/f/g/h; ' * 90}cp x $C/b")


def test_the_added_reading_stops_at_its_time_limit(monkeypatch):
    assert refusal("C=a; cp x $C/b") is None
    monkeypatch.setattr(scope_data, "_READING_SECONDS", -1.0)
    assert OVER in refusal("C=a; cp x $C/b")


def test_an_error_in_the_added_reading_refuses(monkeypatch):
    def broken(*_args):
        raise RecursionError
    monkeypatch.setattr(scope_data, "_may_name_config", broken)
    assert "(RecursionError), and a command it cannot judge is refused" in refusal("C=a; cp x $C/b")


def test_what_the_other_rules_refuse_does_not_wait_for_the_added_reading(monkeypatch):
    monkeypatch.setattr(scope_data.Budget, "refusal", lambda *_args: pytest.fail("judged"))
    assert "verify trust store" in refusal(f"C=a; echo $C; {STORE_WRITE}")


MANY = " ".join(["$z"] * 1100)


@pytest.mark.parametrize("command", [
    pytest.param(f"read z; p=\"{'$z ' * 500}\"; cp a {'$p ' * 60}", id="operands-in-a-value"),
    pytest.param(f"read z; p=\"{'$z ' * 500}\"; mv -t a {'$p ' * 60}", id="operands-after-a-target"),
    pytest.param(f"read z; {TWICE}echo $q $r $s $t; cp -t a {MANY}", id="many-operands"),
    pytest.param(f"read z; p={'x' * 1000}; tar -{'$p' * 100}1 $z", id="long-option-in-a-value"),
    pytest.param(f"read z; tar -{'x' * 1500}1 {'$z ' * 500}", id="long-tar-option"),
    pytest.param(f"read z; cp -t a -{'r' * 1500}1 {'$z ' * 500}", id="long-cp-option"),
    pytest.param(f"p={'a/' * 40}; {TWICE}echo $q $r $s $t; cp {' '.join(f'$p$q$r{i}' for i in range(14))} b",
                 id="folders-in-combinations"),
])
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_slow_shapes_are_judged_in_bounded_time(command, tool):
    if tool == "PowerShell":
        command = re.sub(r"\b(\w)=", r"$\1=", command.replace("read z", "$z=Get-X"))
    assert cpu_units(lambda: added(command, tool), ADDED_UNITS)[1] < ADDED_UNITS
    reason, units = cpu_units(lambda: refusal(f"{command}; {STORE_WRITE}", tool), 20)
    assert (bool(reason), units < 20) == (True, True), units


PIECES = (
    "$z ", "$z", "a/", "a/ ", "../", "x", "-", "r", "a b ", "cd a; ", "cd $z/a; ", "cp $z a; ", "tar xf $z ", "$(",
    "`a`", "do ", "a=b ", "$p ", "$q/", "~/.claude/$z ", "~/.claude/$z/a ", "~+ ", "-t ", "-tr", "{", "[", "*",
    "\\\n", "\n", "crew ", "claude~1/", "config.json ", "> $z ", "| ", "&", "=", "# ", "$'a' ", "read p; ", "%a%",
    "${z}", "$p", "$r/", "$s ", "$t")
PROGRAMS = ("", "read z; ", "cp ", "cp -t a ", "mv -t a ", "tar x ", "tar -", "cat ", "sed -i ", "cd ~/.claude; cp ",
            "Copy-Item a ", "unzip a -d ", "curl -o ", "python x.py ", "for p in ", "eval ")


def random_command(rng):
    """Up to 4,000 characters (more are judged in a process that is killed in time): names with
    long repeated values, then programs with long repeated operands."""
    parts = ["read z; "]
    for name in rng.sample("pqrst", rng.randint(1, 5)):
        for _ in range(rng.randint(1, 3)):
            unit, quote = "".join(rng.sample(PIECES, rng.randint(1, 2))), rng.choice("'\"")
            parts.append(f"{name}={quote}{unit * (rng.choice((1, 200, 900)) // len(unit) + 1)}{quote}; ")
    while sum(map(len, parts)) < 3_500:
        unit = "".join(rng.sample(PIECES, rng.randint(1, 3)))
        parts.append(rng.choice(PROGRAMS) + unit * (rng.choice((1, 60, 400, 2000)) // len(unit) + 1) + "; ")
    return "".join(parts)[:4_000 - len(STORE_WRITE)] + "\n" + STORE_WRITE


@pytest.mark.parametrize("seed", range(40))
def test_random_long_commands_are_judged_in_bounded_time(seed):
    command = random_command(random.Random(seed))
    tool = "PowerShell" if seed % 4 == 3 else "Bash"
    assert cpu_units(lambda: added(command, tool), ADDED_UNITS)[1] < ADDED_UNITS
    reason, units = cpu_units(lambda: refusal(command, tool), 20)
    assert (bool(reason), units < 20) == (True, True), units


@pytest.mark.parametrize("command", [
    pytest.param(f"cp {'a/' * 1100} $OUT; W={'a/' * 60}; {'cp $W $OUT; ' * 100}", id="paths"),
    pytest.param(f"read z; {TWICE}echo $q $r $s $t; cp -t a {MANY}", id="operands"),
    pytest.param(f"read z; {TWICE}echo $q $r $s $t; {'cd $z/a; cp $z a; ' * 190}", id="folders-and-copies"),
    pytest.param(f"{TWICE}echo $q $r $s $t; cp x {'-I$a ' * 770}", id="options-not-set"),
    pytest.param(f"{TWICE}read z; echo $r $s $t; cp x {'-I$q$z ' * 540}", id="options-not-known"),
])
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_the_whole_trust_judgement_is_bounded_when_no_rule_refuses_early(command, tool):
    """The worst case: every other check runs to its end, and then the added reading does all the
    work its budget allows. 40 units are about 5 s, and the hook has 15 s."""
    if tool == "PowerShell":
        command = re.sub(r"\b(\w)=", r"$\1=", command.replace("read z", "$z=Get-X"))
    assert len(command) <= scope_guard._INLINE_LIMIT  # pylint: disable=protected-access
    assert cpu_units(lambda: refusal(command, tool), 40)[1] < 40


def test_many_assignments_are_judged_in_bounded_time():
    command = "".join(f"n{i}=v{i}; echo $n{i}\n" for i in range(1500)) + f"C=crew; {INTO}"
    reason, units = cpu_units(lambda: refusal(command), 60)
    assert (reason, units < 60) == (AUTO, True), units


# -- CLDDEV-322: what the added reading passes over ------------------------------------------
# A pipeline is passed over when neither it nor a folder changed to holds an unknown value, and a
# text is not searched for folders when it names no command that changes folder.

# pylint: disable=protected-access
def whole_folders(texts, budget):
    """`_folders` as it was before CLDDEV-322: every stage is read."""
    found = {}
    for text in texts:
        folder = ""
        for stage in re.split(r"[;&|\n(){}]", text):
            program, words = scope_data._stage_words(stage)
            if program not in scope_data._MOVES_TO:
                continue
            to = next((word for word, _ in words[1:] if word[:1] != "-"), "~")
            folder = to if re.match(r"[/~]|[a-z]:", to, re.IGNORECASE) else f"{folder}/{to}".lstrip("/")
            if len(folder) > scope_data._MAX_FOLDER:
                raise scope_data._Spent
            if (re.match(r"~/?\Z", folder) or scope_data._UNKNOWN in folder
                    or scope_data._CLAUDE_RE.search(folder)):
                found[folder] = True
    budget.check()
    return tuple(found)


def whole_reading(command, powershell, budget):
    """`_may_name_config` as it was before CLDDEV-322: every pipeline is read."""
    names, reading = scope_data._Names(command), not scope_data._sets(command, "PATH")
    texts = [re.sub(r"&>>?|(?<!\S)[0-9]+>>?&?|>>|>\||>&", ">", text)
             for text in scope_data._programs_in(command, powershell, budget)]
    folders = whole_folders(texts, budget)
    for text in texts:
        for pipeline in re.split(r"[;&\n(){}]", text):
            stages = [scope_data._stage_words(stage) for stage in pipeline.split("|")]
            reads = reading and all(program in scope_data._ONLY_READS for program, _ in stages)
            for program, words in stages:
                words = [word for word in words if word[1]] if reads else words
                if words and program not in scope_data._MOVES_TO and scope_data._stage_may_write(
                        scope_data._Operands(program, words), folders, names, budget):
                    return True
    return False


def verdict(read, command, powershell):
    budget = scope_data.Budget()
    budget.end = float("inf")  # the verdict itself, not the time limit
    try:
        return read(command, powershell, budget)
    except scope_data._Spent:
        return "too long to follow"


STARTS = ("cd ", "CD ", "pushd ", "Set-Location ", "sl ", "chdir ", "(cd ", "cp x ", "cp ", "mv -t ", "tar xf a -C ",
          "tee ", "cat ", "echo x > ", "a | tee ", "sed -i s ", "curl -o", "python x.py ", "C=", "HOME=", "PATH=", "")
PARTS = ("~", "/.claude", "/.claude", "/crew", "/crew", "/config.json", "config.json", "$C", "${C}", "/$C", "$(pwd)",
         "$(a b)", "`a`", "..", "/..", "/", "a", " ", " x ", "'", '"', "{a,b}", "#")
ENDS = ("; ", "; ", " && ", " | ", "\n", ") ", " & ", "")


def short_command(rng):
    return "".join(rng.choice(STARTS) + "".join(rng.choices(PARTS, k=rng.randint(0, 4))) + rng.choice(ENDS)
                   for _ in range(rng.randint(1, 5)))


def test_what_is_passed_over_changes_no_verdict():
    """Random commands, each judged by the reading of every stage too."""
    rng, seen = random.Random(322), {True: 0, False: 0}
    for number in range(8_000):
        command = short_command(rng)
        powershell = number % 3 == 0
        expected = verdict(whole_reading, command, powershell)
        assert verdict(scope_data._may_name_config, command, powershell) == expected, (powershell, command)
        seen[expected] += 1
    assert min(seen.values()) > 300, seen  # both verdicts were compared
# pylint: enable=protected-access


@pytest.mark.parametrize("tool,command", [
    pytest.param("Bash", "cd ~/.claude/$C; cp x config.json", id="folder-only"),
    pytest.param("Bash", "cp x config.json; cd ~/.claude/$C", id="folder-only-after"),
    pytest.param("Bash", "CD ~/.claude/$C; cp x config.json", id="folder-only-capitals"),
    pytest.param("Bash", "pushd ~/.claude/$C && cp x config.json", id="folder-only-pushd"),
    pytest.param("Bash", "(cd ~/.claude/$C) | tee config.json", id="folder-only-pipeline"),
    pytest.param("Bash", "cd ~/.claude/$C; cd ~/.claude; cp x config.json", id="one-folder-of-two"),
    pytest.param("PowerShell", "Set-Location ~/.claude/$C; Copy-Item x config.json", id="folder-only-powershell"),
    pytest.param("PowerShell", "sl ~/.claude/$C; Set-Content config.json x", id="folder-only-sl"),
    pytest.param("Bash", "cp x ~/.claude/$C/config.json", id="word-only"),
    pytest.param("Bash", "cd ~/.claude; cp x $C/config.json", id="word-in-a-known-folder"),
    pytest.param("Bash", "echo {a,b}; (ls); cp x ~/.claude/$C/config.json; echo {c}", id="word-among-others"),
    pytest.param("Bash", "cd ~/.claude/$C; cp x $D", id="both"),
])
def test_an_unknown_in_the_folder_or_the_word_is_blocked(tool, command):
    assert refusal(command, tool) == AUTO


def test_only_a_stage_that_may_matter_is_read(monkeypatch):
    """Counted, not timed. The braces of a JSON body cut it into thousands of stages, and only the
    last one holds a variable."""
    read, stage_words = [], scope_data._stage_words  # pylint: disable=protected-access
    monkeypatch.setattr(scope_data, "_stage_words", lambda stage: read.append(stage) or stage_words(stage))
    body = ",".join('{"id":%d,"v":{"k":[1]}}' % number for number in range(500))
    assert scope_data.Budget().refusal(f"curl -d '[{body}]' $URL", "Bash", False, AUTO) is None
    assert 0 < len(read) <= 4, len(read)


def test_a_command_passed_over_still_has_its_time_limit(monkeypatch):
    monkeypatch.setattr(scope_data, "_READING_SECONDS", -1.0)
    assert OVER in refusal("echo $C; " + "echo {a}; " * 50)
