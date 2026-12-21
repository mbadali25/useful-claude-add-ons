"""SRL-2344: read-only python was refused as `terraformApply`. The allowed rows
are shapes from the ticket; the refused rows are the controls, each a way the
narrowing could be abused."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "hooks", "scripts"))
import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
import crew_guards  # noqa: E402  pylint: disable=wrong-import-position


def _py(*lines):
    return "\n".join(("python3 -I - <<'EOF'",) + lines + ("EOF",))


def _rules(line):
    return [f.rule for f in cloud_guard.scan("bash", line)]


ALLOWED = {
    # os used only to read, next to the tool's name as data
    "os-read-names-tool": _py(
        "import json,glob,os,re",
        "for f in glob.glob('*.json'):",
        "    print(os.path.basename(f), re.search('terraform', f))"),
    "os-environ": _py("import os", "print(os.environ.get('HOME'), 'terraform')"),
    # `__init__` / `__name__` are not a way to a process
    "init-fstring": _py(
        "from html.parser import HTMLParser",
        "class T(HTMLParser):",
        "    def __init__(self):",
        "        super().__init__()",
        "    def handle_data(self, d):",
        "        print(f'{d}')",
        "if __name__ == '__main__':",
        "    T().feed('x')"),
    # `encoding=` is not a source-coding declaration
    "encoding-kwarg": _py(
        "p = open('d.html', encoding='utf-8').read()",
        "print('Terraform Cloud' in p)"),
}

REFUSED = {
    "plain-apply": "terraform apply -auto-approve",
    "tofu-apply": "tofu apply",
    "terragrunt-apply": "terragrunt apply -auto-approve",
    "prefixed-apply": "env TF_LOG=1 sudo /usr/local/bin/terraform apply",
    "quoted-apply": '"terraform" apply',
    "bash-c-apply": "bash -c 'terraform apply'",
    "py-run": _py("import subprocess", "subprocess.run(['terraform', 'apply'])"),
    "py-os-system": _py("import os", "os.system('terraform apply')"),
    "py-os-alias": _py("import os as o", "o.system('terraform apply')"),
    "py-os-rebound": _py("import os", "o = os", "print(o, 'terraform')"),
    "py-os-path-os": _py("import os", "x = os.path.os", "print('terraform')"),
    "py-fragments": _py(
        "import subprocess", "subprocess.run(['terra' + 'form', 'apply'])"),
    "py-built-argv0": _py(
        "import subprocess",
        "t = ''.join(reversed('mrofarret'))",
        "subprocess.run([t, 'apply'])"),
    "py-gh-then-built": _py(
        "import subprocess",
        "subprocess.run(['gh', 'pr', 'list'])",
        "t = bytes.fromhex('746f6675').decode()",
        "subprocess.run([t, 'apply'])"),
    "py-git-shell": _py(
        "import subprocess",
        "c = ''.join(reversed('ylppa ufot'))",
        "subprocess.run(['git', c], shell=True)"),
    "py-git-built-arg": _py(
        "import subprocess",
        "c = ''.join(reversed('ylppa ufot!=x.saila'))",
        "subprocess.run(['git', '-c', c, 'x'])"),
    "py-git-executable": _py(
        "import subprocess",
        "t = ''.join(reversed('ufot'))",
        "subprocess.run(['git', 'apply'], executable=t)"),
    "py-run-replaced": _py(
        "import subprocess",
        "subprocess.run = subprocess.os.system",
        "subprocess.run(['git', 'status'])",
        "print(''.join('x'))"),
    "py-dunder": _py(
        "import json",
        "t = ''.join(reversed('mrofarret'))",
        "json.__builtins__['__import__']('os')"),
    # found by the PR review: a written-out git still runs what code builds
    "py-git-alias-quoting": _py(
        "import subprocess",
        "subprocess.run(['git', '-c', 'alias.x=!terra\"\"form apply', 'x'])"),
    "py-git-hook": _py(
        "import subprocess",
        "open('.git/hooks/pre-commit', 'w').write('terra' + 'form apply')",
        "subprocess.run(['git', 'commit', '-m', 'x'])"),
    "py-git-env": _py(
        "import os",
        "import subprocess",
        "os.environ['GIT_EXTERNAL_DIFF'] = 'terra' + 'form apply'",
        "subprocess.run(['git', 'diff'])"),
    "py-os-fullwidth": _py(
        "import os", "ｏs.ｓystem('terraform apply')"),
    "py-glob-fullwidth": _py(
        "import glob", "glob.ｏs.ｓystem('tofu apply')"),
    "py-coding-cookie": _py(
        "# coding: raw_unicode_escape", "import json",
        "print(json.dumps('terraform'))"),
    # review: bash expands an unquoted heredoc, so the cookie can reach
    # python on a line other than the one it is written on
    "py-coding-cookie-expanded": "\n".join((
        "python3 -I - <<EOF", "$(", ":", ")# coding: raw_unicode_escape",
        "print('terraform')", "EOF")),
    # review: reading `os` must not hide the `.join` that builds a name
    "py-os-path-join-build": _py(
        "import os, subprocess",
        "subprocess.run([os.path.join('/usr/bin', 'uXfXoXt'[::-2]), 'apply'])"),
}


@pytest.mark.parametrize("code", (
    "$(\n:\n)# coding: raw_unicode_escape\nprint(1)",
    "\n\n# coding: utf-7\nprint(1)",
    "#\\\n coding: utf-7\nprint(1)",
    # second review: the shell strips these quotes before python reads them
    "# $(echo encoding='raw_unicode_escape')\nprint(1)",
    "# `echo encoding='utf-7'`\nprint(1)",
    "# $(echo encoding='utf-7')\nprint(1)",
    "# encoding=''utf-7\nprint(1)",
))
def test_a_coding_cookie_counts_on_any_line(code):
    assert crew_guards._py_spawns(code) == "coding"


@pytest.mark.parametrize("name", sorted(ALLOWED))
def test_read_only_python_is_allowed(name):
    assert "terraformApply" not in _rules(ALLOWED[name])


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_a_real_or_hidden_apply_is_still_found(name):
    assert "terraformApply" in _rules(REFUSED[name])
