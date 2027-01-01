"""CLDDEV-381. Only pass templates to readers."""
import ast
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "hooks", "scripts"))
sys.path.insert(0, _HERE)

import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
import crew_guards  # noqa: E402  pylint: disable=wrong-import-position
import crew_phpinert as reader  # noqa: E402  pylint: disable=wrong-import-position
import test_cloud_guard as base  # noqa: E402  pylint: disable=wrong-import-position
from cloud_only_prints_rows import fill  # noqa: E402  pylint: disable=wrong-import-position
from cloud_php_inert_rows import LINE, PIPE, PY, ROWS, WRAP, php  # noqa: E402  pylint: disable=wrong-import-position
from cloud_php_inert_mutations import MUTATIONS, MARKS  # noqa: E402  pylint: disable=wrong-import-position


@pytest.mark.parametrize("name,shell,line,wanted", ROWS, ids=[r[0] for r in ROWS])
def test_row(name, shell, line, wanted):
    assert any(f.destructive for f in cloud_guard.scan(shell, fill(line))) is wanted, name


@pytest.mark.parametrize("line,want", [(LINE, "allow"), (PIPE, "allow"), (WRAP, "deny"),
                                       (LINE + " | sh", "deny"), (php("$f()"), "deny")])
def test_hook(tmp_path, line, want):
    base._fixture(tmp_path, base.ARMED)
    decision, _, code, err = base.run_hook("python", tmp_path, "Bash", line)
    assert code == 0, err
    assert decision == want


def test_calls():
    names = set("""strlen implode explode trim ltrim rtrim strtoupper strtolower ucfirst lcfirst ucwords
        str_repeat str_pad substr strpos stripos strrpos str_replace str_contains str_starts_with str_ends_with
        substr_count nl2br sprintf printf number_format basename dirname count in_array array_keys array_values
        array_merge array_slice array_sum array_unique array_reverse array_key_exists array_column array_search
        array_diff array_intersect array_flip array_combine array_key_first array_key_last range sort rsort ksort
        max min abs round floor ceil intdiv intval floatval strval boolval is_array is_string is_int is_null
        is_numeric is_bool gettype var_dump print_r var_export json_encode json_decode json_last_error
        json_last_error_msg date gmdate time microtime hrtime strtotime mktime checkdate hash md5 sha1 crc32
        base64_encode base64_decode bin2hex preg_match preg_match_all preg_quote phpversion php_sapi_name
        php_uname extension_loaded function_exists defined version_compare get_loaded_extensions memory_get_usage
        memory_get_peak_usage ini_get file_get_contents file file_exists is_file is_dir is_readable filesize
        filemtime parse_ini_file""".split())
    assert len(names) == 113
    for name in names:
        assert reader.inert(name + '("a")'), name
    for name in "strrev array_map usort preg_replace_callback getenv file_put_contents STRLEN".split():
        assert not reader.inert(name + '("a")')


def test_code():
    assert not reader._tokens("M_PI|>M_E")
    assert not reader._file_arg(("string", '"a://b"'), ")")
    for mark in MARKS:
        assert not reader.inert('echo "' + mark + '";'), mark
    for code in ('"x"()', '$a()', '1()', '()()', '[]()', '{}()', '$x->a()', '$x?->a()',
                 'M_PI()', '$x->', '"a""b"',
                 '$x->$a', '$x->1', 'false()', 'strlen', '1a', '1_', '1.', '.1', '1.2.3',
                 '1|M_PI', 'M_PI|1', 'M_PI|>M_PI', 'file("$a")', r'file("a\n")',
                 'file("a"."b")', 'file($a)', 'file(1)', 'file("x://y")', '"bad', '"é"', '"\'"',
                 '1' * 8193, '<<', '>>', '**', '...', '::', '\\', '&', '^', '~'):
        assert not reader.inert(code), code
    for code in ('file("php://stdin")', 'file("a",1)', '$a?->x', '(int)1.2', 'M_PI|M_E',
                 'echo "a\\"b";', '1' * 8192):
        assert reader.inert(code)


def test_line(monkeypatch):
    for char in "#(){}[]*?~!<&>$`\\\ré":
        assert not reader.proven(LINE + " a" + char + "b"), char
    for char in "$`\\\ré":
        assert not reader.proven(LINE + ' "a' + char + 'b"'), char
    for tail in (" -d", " ''", " '-d'", " '--'", " 2>/dev/nullx", " x>/dev/null", " >file",
                 " | \nhead", " &&\npwd", " ||\necho", ";;pwd", "; watch", "; " + php("foo()"),
                 " | head; ls", " | php", " | echo", " terraformA", " apply", " " * 8192,
                 " |", "; php -r foo"):
        assert not reader.proven(LINE + tail), tail
    assert not reader.proven("php '-r' '1'")
    assert not reader.proven("ls; " + PIPE)
    for tail in (" -- -d", " x -d", " 1> /dev/null", " >/dev/null", " 2>&1", " 'é'"):
        assert reader.proven(LINE + tail)
    monkeypatch.setattr(reader, "inert", lambda _: True)
    assert not reader.proven("php -r '1'''")


def test_offsets(monkeypatch):
    n = len(LINE)
    assert reader.proven(LINE + "; " + LINE) == ((7, n), (n + 9, 2*n + 2))
    assert not reader.proven(LINE + "; " + WRAP)
    seen = []
    monkeypatch.setattr(cloud_guard, "_literal_gate", lambda _, text: seen.append(text))
    monkeypatch.setattr(reader, "proven", lambda _: ((7, n),))
    cloud_guard.scan("bash", LINE + "; " + WRAP)
    assert seen == ["php -r ''; " + WRAP]
    hit = cloud_guard._gate_finding("bash", LINE, "sed", False)
    monkeypatch.setattr(cloud_guard, "_literal_gate", lambda _, text: hit._replace(text=text))
    assert cloud_guard.scan("bash", LINE)[0].text == LINE


def test_scope(monkeypatch):
    seen = []
    monkeypatch.setattr(reader, "proven", lambda text: seen.append(text) or ())
    cloud_guard.scan("bash", LINE, depth=1)
    cloud_guard.scan("powershell", LINE)
    assert not seen


def test_message():
    assert cloud_guard.scan("bash", php("require"))[0].what.endswith(
        "(crew stopped on 'php': code it could not show only reads and prints)")
    for name in ("php", "sed", "x"*50):
        hit = cloud_guard._gate_finding("bash", LINE, name, False)
        shown = name if len(name) <= 40 else name[:37] + "..."
        extra = ": code it could not show only reads and prints" if name == "php" else ""
        assert "not a plain literal" in hit.what
        assert hit.what.endswith(f"(crew stopped on {shown!r}{extra})")


def test_compile():
    assert crew_guards._code_verdict(PY, crew_guards._interp_family("python"), PY, whole=True)
    for statement in ("from x import re", "import x as re", "re", "re = x"):
        code = "import re; " + statement
        assert not crew_guards._re_imports(ast.parse(code), code)
    for prefix in ("", "# import re\n", "'import re'; ", "import re as re; "):
        code = prefix + PY[11:]
        assert crew_guards._blank_compile(code, code) == code
    for extra in ("# é", "#" * 65536, "(", "from x import *", "import re, x as y",
                  "import x as re", "from x import re", "from x import a, re", "import re.x",
                  "import a.b, re",
                  "re.compile = x", "del re.compile", "for re.compile in []: pass",
                  "with x as re.compile: pass", "re.bad", "re .match", "x.re.match",
                  "re.match.x", "re.match .x", "# re", "f'{re}'", "re = x"):
        code = PY + "\n" + extra
        scan = crew_guards._py_without_text(code)
        assert crew_guards._blank_compile(code, scan) == scan, extra
    code = "import a, re; re.compile ('re', re.I); re.search; re.compile"
    scan = crew_guards._py_without_text(code)
    assert crew_guards._blank_compile(code, scan) == scan.replace("re.compile", " "*10, 1)


def test_anchors():
    assert len({row[0] for row in MUTATIONS}) == len(MUTATIONS)
    for label, target, find, _, case in MUTATIONS:
        with open(target, encoding="utf8", errors="strict", newline=None) as stream:
            assert stream.read().count(find) == 1, label
        assert case.split("::")[1].split("[")[0] in globals()
