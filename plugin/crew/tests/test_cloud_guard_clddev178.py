"""CLDDEV-178: python that only mentions Terraform, or builds a string, and
starts no process was refused as `terraformApply`. The allowed rows are the
shapes in a real refusal log; the refused rows are the controls, each a way
the proof could be abused."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "hooks", "scripts"))
import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
import crew_pyinert  # noqa: E402  pylint: disable=wrong-import-position


def _py(*lines, head="python3 -I - <<'EOF'"):
    return "\n".join((head,) + lines + ("EOF",))


def _rules(line):
    return [f.rule for f in cloud_guard.scan("bash", line)]


ALLOWED = {
    # `re.compile` is not the builtin `compile`
    "re-compile-join": _py(
        "import re",
        "p = re.compile('x+')",
        "print(','.join(p.findall('Terraform')))"),
    "variable-nt": _py("nt = 'Terraform'", "print(f'{nt}')"),
    "word-in-comment": _py("# the build system", "print('Terraform Cloud')"),
    "exception-name": _py(
        "try:",
        "    open('x').read()",
        "except OSError as e:",
        "    print(f'{type(e).__name__}: terraform')"),
    "import-after-read": _py(
        "p = open('d.html', encoding='utf-8').read()",
        "import re",
        "print(re.search('Terraform', p))"),
    "import-after-str-replace": _py(
        "s = 'a'.replace('a', 'b')",
        "import json",
        "print(json.dumps({'terraform': s}))"),
    "page-edit": _py(
        "import re, json, time, sys, html",
        "h = open('p.html', encoding='utf-8').read()",
        "h = h.replace('old', '<li>%s</li>' % 'Terraform Cloud')",
        "open('p.html', 'w', encoding='utf-8').write(h)"),
    "dash-c": "python3 -I -c 'import re; print(re.compile(\"Terraform\"))'",
    "here-string": "python3 <<< 'nt = \"terraform\"; print(nt)'",
    "unquoted-plain-body": _py("nt = 1", "print(nt, 'terraform')",
                               head="python3 - <<EOF"),
}

_REVERSED = "t = 'mrofarret'[::-1]"
REFUSED = {
    "plain-apply": "terraform apply -auto-approve",
    "subprocess": _py("import subprocess",
                      "subprocess.run(['terraform', 'apply'])"),
    "os-system": _py("import os", "os.system('terraform apply')"),
    "os-alias": _py("import os as re", "re.system('terraform apply')"),
    "from-os": _py("from os import system", "system('terraform apply')"),
    "os-path-os": _py("import os", "os.path.os.system('terraform apply')"),
    "module-reexport": _py("import glob", "glob.os.system('terraform apply')"),
    "module-codecs": _py("import json",
                         "json.codecs.sys.modules['os'].system('terraform')"),
    "module-passed-on": _py("import os", "x = [os]",
                            "x[0].system('terraform apply')"),
    "os-path-passed-on": _py("import os", "p = os.path",
                             "p.os.system('terraform apply')"),
    "eval": _py(_REVERSED, "eval('__imp' 'ort__')", "print('terraform')"),
    "exec-aliased": _py("e = exec", "e('print(1)')", "print('terraform')"),
    "builtins-dunder": _py("__builtins__.exec('x')", "print('terraform')"),
    "class-walk": _py("c = ().__class__.__base__.__subclasses__()",
                      "print(c, 'terraform')"),
    "self-dunder": _py(
        "class A:",
        "    def f(self):",
        "        return self.__class__",
        "print(A, 'terraform')"),
    "frame-walk": _py("g = (x for x in [1])",
                      "print(g.gi_frame.f_builtins, 'terraform')"),
    "match-attribute": _py(
        "match ():",
        "    case object(__class__=c):",
        "        print(c, 'terraform')"),
    "importlib": _py("import importlib",
                     "importlib.import_module('os')", "print('terraform')"),
    "nested-import": _py("def f():", "    import json", "f()",
                         "print('terraform')"),
    "shadow-module": _py(
        "open('json.py', 'w').write('x = 1')",
        "import json",
        "print('terraform')"),
    "sys-modules": _py("import sys",
                       "sys.modules['os'].system('terraform apply')"),
    # a blank line ends a block in the REPL, so a string's text can run
    "interactive": _py("nt = 'terraform'", head="python3 -i - <<'EOF'"),
}


@pytest.mark.parametrize("name", sorted(ALLOWED))
def test_python_that_starts_nothing_is_allowed(name):
    assert "terraformApply" not in _rules(ALLOWED[name])


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_a_real_or_possible_apply_is_still_found(name):
    assert "terraformApply" in _rules(REFUSED[name])


@pytest.mark.parametrize("code", (
    # the word rule already misses these two (no change here); the proof must
    # not vouch for them either
    "from pathlib import Path\nPath('a.py').replace('json.py')\nimport json",
    "# coding: raw_unicode_escape\nprint(1)",
    "\n\n# coding: utf-7\nprint(1)",
    "open('re.py', mode='w')\nimport re",
    "import os\nos.replace('a', 'json.py')\nimport json",
    "from os import path\nprint(path.os)",
    "import os.path\nprint(os.system)",
    "def f(:",
))
def test_the_proof_refuses_what_it_cannot_vouch_for(code):
    assert not crew_pyinert.provably_inert(code, True)


@pytest.mark.parametrize("code", (
    # an ordinary object that hands out a module (python 3.13+ `Path.parser`)
    "from pathlib import Path\nPath('x').parser.os.system('terraform apply')",
    "from pathlib import Path\np = Path('x').parser",
    "x = y.os",
    "x = y.system",
    # `self` is only a name: it can hold a generator or a frame
    "g = (i for i in [])\nfor self in [g]:\n    self = self.gi_frame\n"
    "    self.f_builtins",
    # every way to put a module in place before importing it
    "o = open\no('json.py', 'w')\nimport json",
    "from os import rename\nrename('a', 'json.py')\nimport json",
    "from pathlib import Path\nPath('a').copy('json.py')\nimport json",
    "from pathlib import Path\nw = Path('a').rename\nw('json.py')\nimport json",
))
def test_the_proof_follows_no_side_door(code):
    assert not crew_pyinert.provably_inert(code, True)


@pytest.mark.parametrize("code", (
    "d = {}\ne = d.copy()\nimport json",
    "import copy\nx = copy.copy([1])\nimport json",
    "class A:\n    def f(self):\n        return self._x",
))
def test_the_proof_allows_the_plain_forms(code):
    assert crew_pyinert.provably_inert(code, True)


def test_one_name_for_two_modules_is_not_vouched_for():
    # uses between the two imports would be read against the wrong list
    assert not crew_pyinert.provably_inert(
        "import glob as m\nm.environ\nimport os as m", True)


# review round 1: without -I the working directory is on sys.path, so a module
# already there, or written by a shell redirect, runs on import
_PLAIN_HEAD = "python3 - <<'EOF'"


@pytest.mark.parametrize("line", (
    _py("import re", "print(re.compile('Terraform'))", head=_PLAIN_HEAD),
    "python3 -c 'import re; print(re.compile(\"Terraform\"))'",
    _py("# system", "print('import os', flush=True)", "import glob",
        "print(glob.glob('terraform'), f'{1}', ''.join(['a']))",
        head="python3 - > glob.py <<'EOF'") + "\n",
    _py("import re", "print(re.compile('Terraform'))",
        head="python3 - -I <<'EOF'"),
))
def test_an_import_without_isolated_mode_is_judged_as_before(line):
    assert "terraformApply" in _rules(line)


def test_the_proof_vouches_for_no_import_without_isolated_mode():
    assert not crew_pyinert.provably_inert("import json")
    assert crew_pyinert.provably_inert("nt = 1")


# the three gaps found on main during CLDDEV-178 (owner: "Fix in #834"); each
# only adds a refusal. The tool's name is split or escaped so that only the
# reading under test can find it.
def _hidden_cookie(codec):
    return _py(f"# coding: {codec}",
               r"# \u000aimport os\u000aos.system('terraform apply')",
               "print(1)")


GAPS = {
    "cookie-raw-unicode-escape": _hidden_cookie("raw_unicode_escape"),
    "cookie-on-line-two": _py(
        "#!/usr/bin/env python3",
        "# -*- coding: unicode_escape -*-",
        r"# \u000aimport os\u000aos.system('terraform apply')"),
    "path-replace-plants-a-module": _py(
        "from pathlib import Path",
        "Path('a.txt').replace('json.py')",
        "import json",
        "print('terraform')"),
    "path-rename-plants-a-module": _py(
        "from pathlib import Path",
        "Path('a.txt').rename('json.py')",
        "import json",
        "print('terraform')"),
    "path-method-passed-on": _py(
        "from pathlib import Path",
        "move = Path('a.txt').replace",
        "move('json.py')",
        "import json",
        "print('terraform')"),
    "path-replace-off-the-class": _py(
        "from pathlib import Path",
        "Path.replace(Path('a.txt'), 'json.py')",
        "import json",
        "print('terraform')"),
    # bash halves the backslashes, so what reads as string text is code; the
    # unresolved variable keeps the body from being expanded
    "unquoted-heredoc-backslashes": _py(
        "# $UNSET_ELSEWHERE",
        r"""x = '\\\'; import os; os.system('terra' 'form ' 'app' 'ly') #'""",
        head="python3 - <<EOF"),
}


@pytest.mark.parametrize("name", sorted(GAPS))
def test_a_gap_found_on_main_is_closed(name):
    assert "terraformApply" in _rules(GAPS[name])


@pytest.mark.parametrize("line", (
    _py("# -*- coding: utf-8 -*-", "print('Terraform Cloud')"),
    _py("from pathlib import Path",
        "s = 'a'.replace('a', 'b')",
        "import json",
        "Path('a.txt').replace('b.txt')",
        "print(json.dumps(s), 'terraform')"),
    _py("import json", "print(json.dumps(r'a\\\\b'), 'terraform')",
        head="python3 -I - <<EOF"),
))
def test_the_gap_fixes_add_no_refusal_to_these(line):
    assert "terraformApply" not in _rules(line)


# Codex round 2 on #834: a UTF-8 codec comment refused inert code. Only a codec
# outside UTF-8, ASCII, Latin-1 and cp1252 is refused, and the last three only
# over all-ASCII code (they read other bytes differently from the hook).
def test_a_utf8_codec_comment_is_not_refused():
    line = _py("# coding: utf-8", "import re", "print(re.compile('terraform'))")
    assert "terraformApply" not in _rules(line)


@pytest.mark.parametrize("cookie", (
    "# coding: utf-8", "# -*- coding: UTF-8 -*-", "# coding=utf8",
    "# vim: set fileencoding=UTF8 :", "# coding: utf_8", "# coding: utf-8-sig",
    "# coding: ascii", "# coding: US-ASCII", "# coding: latin-1",
    "# coding: ISO-8859-1", "# coding: cp1252", "# coding: Windows-1252",
))
def test_the_proof_allows_a_codec_it_reads_as_the_hook_does(cookie):
    code = cookie + "\nimport re\nprint(re.compile('terraform'))"
    assert crew_pyinert.provably_inert(code, True)
    assert crew_pyinert.provably_inert("#!/usr/bin/env python3\n" + code, True)


@pytest.mark.parametrize("code", (
    "# coding: cp437\nprint(1)",
    "# -*- coding: CP437 -*-\nprint(1)",
    "# coding: no_such_codec\nprint(1)",
    "# coding: \nprint(1)",
    "# coding: latin.1\nprint(1)",
    "# coding: utf-16\nprint(1)",
    "# coding: utf-8 coding: unicode_escape\nprint(1)",
    "# coding: latin-1\nprint('é')",
    "# coding: cp1252\nprint('é')",
    "#!/usr/bin/env python3\n# coding: cp437\nprint(1)",
))
def test_the_proof_refuses_a_codec_it_cannot_read_through(code):
    assert not crew_pyinert.provably_inert(code, True)


def test_a_utf8_codec_comment_over_non_ascii_code_is_vouched_for():
    assert crew_pyinert.provably_inert("# coding: utf-8\nprint('é')", True)


@pytest.mark.parametrize("name", (
    "utf-8", "UTF8", "utf_8", "U8", "cp65001", "ascii", "us-ascii", "646",
    "latin-1", "Latin1", "iso-8859-1", "ISO8859_1", "l1", "cp819", "8859",
    "cp1252", "windows-1252", "cp437", "utf-16", "utf-7", "unicode_escape",
    "raw_unicode_escape", "mbcs", "no_such_codec",
))
def test_the_codec_names_follow_codecs_lookup(name):
    import codecs  # pylint: disable=import-outside-toplevel
    try:
        real = codecs.lookup(name).name
    except LookupError:
        real = None
    allowed = {"utf-8": "utf_8", "ascii": "ascii", "iso8859-1": "latin_1",
               "cp1252": "cp1252"}
    got = crew_pyinert._codec(name)  # pylint: disable=protected-access
    if real in allowed:
        assert got == allowed[real]
    else:
        assert got not in ("utf_8", "ascii", "latin_1", "cp1252")


# Codex round 3 on #834 (owner granted one extra round, 2026-12-10): a
# pathlib class reached under another name, or a destination given as a
# keyword, moved a file into place before an import unseen.
_ROUND3_REPRO_ALIAS = ("from pathlib import Path as P\n"
                       "P.replace(P('payload'), '/w/site-packages/statistics.py')\n"
                       "import statistics\nprint('terraform')")
_ROUND3_REPRO_KEYWORD = ("from pathlib import Path\n"
                         "Path('a.txt').replace(target='json.py')\n"
                         "import json\nprint('terraform')")

ROUND3_PLANTS = {
    "alias-class-replace": _ROUND3_REPRO_ALIAS,
    "keyword-target": _ROUND3_REPRO_KEYWORD,
    "module-alias-class-replace": (
        "import pathlib as pl\n"
        "pl.Path.replace(pl.Path('a'), 'statistics.py')\nimport statistics"),
    "module-class-rename": (
        "import pathlib\n"
        "pathlib.Path.rename(pathlib.Path('a'), 'json.py')\nimport json"),
    "alias-class-copy": (
        "from pathlib import Path as P\nP.copy(P('a'), 'json.py')\nimport json"),
    "alias-class-symlink-to": (
        "from pathlib import Path as P\nP.symlink_to(P('json.py'), 'a')\n"
        "import json"),
    "alias-class-hardlink-to": (
        "from pathlib import Path as P\nP.hardlink_to(P('json.py'), 'a')\n"
        "import json"),
    "alias-class-write-text": (
        "from pathlib import Path as P\nP.write_text(P('json.py'), 'x = 1')\n"
        "import json"),
    "alias-class-write-bytes": (
        "from pathlib import Path as P\nP.write_bytes(P('json.py'), b'x = 1')\n"
        "import json"),
    "keyword-target-on-a-name": (
        "from pathlib import Path\np = Path('a.txt')\n"
        "p.replace(target='json.py')\nimport json"),
    "keyword-self-and-target": (
        "from pathlib import Path\n"
        "Path.replace(self=Path('a'), target='json.py')\nimport json"),
    "keyword-target-dir": (
        "from pathlib import Path\n"
        "Path('json.py').move_into(target_dir='lib')\nimport json"),
    "keywords-unpacked": (
        "from pathlib import Path\n"
        "Path('a').replace(**{'target': 'json.py'})\nimport json"),
    "class-assigned-on": (
        "from pathlib import Path as P\nQ = P\n"
        "Q.replace(Q('a'), 'json.py')\nimport json"),
    "class-passed-on": (
        "from pathlib import Path\ndef f(c):\n"
        "    c.replace(c('a'), 'json.py')\nf(Path)\nimport json"),
    "class-from-type": (
        "from pathlib import Path\np = Path('a')\n"
        "type(p).replace(p, 'json.py')\nimport json"),
    "type-assigned-on": (
        "from pathlib import Path\nt = type\np = Path('a')\n"
        "t(p).replace(p, 'json.py')\nimport json"),
}


@pytest.mark.parametrize("name", sorted(ROUND3_PLANTS))
def test_a_pathlib_move_under_another_name_is_not_vouched_for(name):
    assert not crew_pyinert.provably_inert(ROUND3_PLANTS[name], True)


# The word reading must refuse these too: the proof says no, so it decides.
ROUND3_GUARD = {
    "alias-class-replace": _py(*_ROUND3_REPRO_ALIAS.split("\n")),
    "keyword-target": _py(*_ROUND3_REPRO_KEYWORD.split("\n")),
    "module-alias-class-replace": _py(
        "import pathlib as pl",
        "pl.Path.replace(pl.Path('a'), 'statistics.py')",
        "import statistics", "print('terraform')"),
    "keyword-self-and-target": _py(
        "from pathlib import Path",
        "Path.replace(self=Path('a'), target='json.py')",
        "import json", "print('terraform')"),
    "keywords-unpacked": _py(
        "from pathlib import Path",
        "Path('a').replace(**{'target': 'json.py'})",
        "import json", "print('terraform')"),
    "class-assigned-on": _py(
        "from pathlib import Path as P", "Q = P",
        "Q.replace(Q('a'), 'json.py')", "import json", "print('terraform')"),
    "class-from-type": _py(
        "from pathlib import Path", "p = Path('a')",
        "type(p).replace(p, 'json.py')", "import json", "print('terraform')"),
}


@pytest.mark.parametrize("name", sorted(ROUND3_GUARD))
def test_a_pathlib_move_under_another_name_is_refused(name):
    assert "terraformApply" in _rules(ROUND3_GUARD[name])


@pytest.mark.parametrize("line", (
    _py("from datetime import datetime",
        "d = datetime(2020, 1, 1).replace(year=2021)",
        "import json", "print(json.dumps(str(d)), 'terraform')"),
    _py("s = 'a b'.replace('a', 'b', count=1)",
        "import json", "print(json.dumps(s), 'terraform')"),
    _py("from pathlib import Path as P", "import json",
        "print(json.dumps(str(P('a'))), 'terraform')"),
))
def test_the_round3_fix_adds_no_refusal_to_these(line):
    assert "terraformApply" not in _rules(line)


@pytest.mark.parametrize("code", (
    "from pathlib import Path as P\nimport json\nprint(json.dumps(str(P('a'))))",
    "import pathlib as pl\nimport json\nprint(json.dumps(pl.Path('a').name))",
    "s = 'ab'.replace('a', 'b')\nimport json\nprint(json.dumps(s))",
))
def test_the_proof_still_vouches_for_these(code):
    assert crew_pyinert.provably_inert(code, True)


# The rule is judged by the command run (the terraform binary with `apply`),
# not by the words on the line. A real apply is found however it is written;
# a read-only command that only carries the words as text is not.
REAL_APPLY = (
    "terraform apply",
    "terraform.exe apply",
    "terraform apply -auto-approve -var x=1",
    "terraform -chdir=infra apply -auto-approve",
    "/usr/bin/terraform apply",
    "C:/tools/terraform.exe apply -auto-approve",
    "env TF_LOG=1 terraform apply",
    "sudo terraform apply -auto-approve",
    "sh -c 'terraform apply'",
    "bash -c \"terraform apply -auto-approve\"",
)

TEXT_ONLY = (
    "grep -rn 'terraform apply' docs/",
    "rg \"terraform apply\" plugin",
    "cat notes/terraform-apply.md",
    "git log --oneline --grep 'terraform apply'",
    "jq '.terraform.apply' x.json",
    "python3 -c \"print(open('x.txt').read().count('terraform apply'))\"",
    "cat <<'EOF'\nterraform apply\nEOF",
    "echo 'run terraform apply later'",
    "pytest -k test_terraform_apply_refused",
    "python3 -m pytest plugin/crew/tests/test_cloud_guard.py"
    " -k 'terraform and apply'",
    _py("import re",
        "print(re.findall('terraform apply', open('a.md').read()))",
        head="python3 - <<'EOF'"),
)


@pytest.mark.parametrize("line", REAL_APPLY)
def test_a_real_terraform_apply_is_refused_however_written(line):
    assert "terraformApply" in _rules(line)


@pytest.mark.parametrize("line", TEXT_ONLY)
def test_a_read_only_command_naming_terraform_apply_is_allowed(line):
    assert "terraformApply" not in _rules(line)
