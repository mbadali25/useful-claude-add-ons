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
