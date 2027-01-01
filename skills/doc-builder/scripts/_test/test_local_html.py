"""Local HTML conversion preserves reader links and local resources."""

import html
import itertools
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local_html import _Document, _has_remote, is_remote, local_css, localise  # noqa: E402

META = '<meta http-equiv="Content-Type" content="text/html; charset=utf-8">'


@pytest.mark.parametrize("value, expected", [
    ("", False), ("#here", False), ("../img", False), ("D:\\img", False),
    ("data:image/png,abc", False), ("file:///a", False), ("FILE://localhost/a", False),
    ("file://host/a", True), ("file:////host/a", True), ("file://localhost//a", True),
    ("//host", True), ("\\\\host", True), ("H T\tTPS:\n/a", True),
    (r"\\host\share\x", True), (r"/\host/x", True), (r"\/host/x", True),
    (r"file:\\host\share\x", True), ("%5c%5Chost", True), ("%2F%2fhost", True),
    ("file:/%5chost/x", True), (r"img\a.png", False), (r"\a.png", False),
    (r"C:\a\b.png", False), ("a%2Fb.png", False), ("Fig%3A%20one.png", False),
    ("ab+1.-:x", True), ("http&#58;//host", True), ("12:34", False),
])
def test_remote(value, expected):
    assert is_remote(value) is expected


@pytest.mark.parametrize("css, expected, count", [
    ("/*local*/ url(logo.png)", "/*local*/ url(logo.png)", 0),
    ("@import 'a.css';", "@import 'a.css';", 0),
    ("url(//a", "none", 1),
    ("@import '//a", "", 1),
    ('url( "//a" extra )', "none", 1),
    ("/* url(//a) */", "/* none */", 1),
    (r"url(\6c ogo.png) /* keep */", r"url(\6c ogo.png) /* keep */", 0),
    (r' q{content:"\201C"}/*k*/p{a:url(img\\a.png)}',
     r' q{content:"\201C"}/*k*/p{a:url(img\\a.png)}', 0),
    (r'q{content:"\201C"}/*k*/p{a:url(\\h\s\x)}', r'q{content:"\201C"}/*k*/p{a:none}', 1),
    ("url('//a') url(https://b) url(local)", "none none url(local)", 2),
    (r'u/**/rl("h\74 tps://a")', "none", 1),
    (r"u\72l(\\host\x) u\72l(//example)", "", 2),
    (r"@im\port '//a' print;@IMPORT url(//b);x", "x", 2),
    (r"url(//a) \3c /style>", "", 1),
    (r"\3c /STYLE>", "", 0),
])
def test_css(css, expected, count):
    assert local_css(css) == (expected, count)


@pytest.mark.parametrize("raw_only", [False, True])
def test_overlapping_addresses(raw_only):
    assert _has_remote("url(a" * 100, raw_only=raw_only)


@pytest.mark.parametrize("css", [
    pytest.param("url(a" * 20000 + "/*" * 2000 + "\\" * 20000, id="mixed"),
    pytest.param("@import" * 20000, id="imports"),
    pytest.param("url(/*" * 20000, id="url-comments"),
    pytest.param("url (" * 20000, id="spaced"),
    pytest.param("@import '" * 20000, id="quoted"),
    pytest.param("/*" * 60000, id="comments"),
    pytest.param("url" + " " * 100000, id="spaces"),
])
def test_malformed_css_time(css):
    start = time.perf_counter()
    local_css(css)
    assert time.perf_counter() - start < 10


def test_large_local_css():
    css = "p{background:url(logo.png)}" * 5000
    start = time.perf_counter()
    assert local_css(css) == (css, 0)
    assert time.perf_counter() - start < 10


@pytest.mark.parametrize("address", ["//h/x#a", r"\\h\x#a", "http://h/x#a"])
@pytest.mark.parametrize("name", ["fill", "filter", "mask", "clip-path", "marker"])
@pytest.mark.parametrize("keyword", ["url", r"u\72l"])
def test_css_attribute(name, keyword, address):
    source = f'<rect {name}="{keyword}({address})">'
    assert localise(source.encode()) == ((META + "<rect>").encode(), 1)
    local = f'<rect {name}="{keyword}(#a)">'
    assert localise(local.encode()) == ((META + local).encode(), 0)


@pytest.mark.parametrize("address", ["//h/x", r"\\h\x", "http://h/x"])
@pytest.mark.parametrize("tag, name", [
    ("img", "srcset"), ("link", "imagesrcset"), ("object", "archive"), ("a", "ping"),
])
@pytest.mark.parametrize("separator", [",", " ", "\t"])
def test_list_attribute(tag, name, separator, address):
    source = f'<{tag} {name}="a.png{separator}{address}">'
    assert localise(source.encode()) == ((META + f"<{tag}>").encode(), 1)
    local = f'<{tag} {name}="a.png{separator}b.png">'
    assert localise(local.encode()) == ((META + local).encode(), 0)


@pytest.mark.parametrize("source", [
    '<img srcset="a.png 1x, b.png 2x">', '<img src="my file, part: 1.png">',
    '<img src="data:image/png;base64,AA==">', '<a href="url(//h/x)">',
    '<rect title="url(//h/x)">',
])
def test_preserved_attribute(source):
    assert localise(source.encode()) == ((META + source).encode(), 0)


def _shares():
    for scheme, sep, escaped, gap in itertools.product(
            ("", "file:"), ("//", "\\\\", "/\\", "\\/"), (False, True), ("", " /*k*/ ")):
        address = scheme + sep + r"resource.example.invalid\share\x"
        url, keyword = (r"u\72l", r"@im\port") if escaped else ("url", "@import")
        for quote in ("", "'", '"'):
            yield f"{url}({gap}{quote}{address}{quote})"
        yield f'{keyword} {gap}"{address}.css";'
        yield f"{keyword} {gap}{url}({gap}{address}.css);"


def test_style_locations():
    for css in _shares():
        for source in (f"<style>{css}</style>", f'<p style="{html.escape(css)}">'):
            result, count = localise(source.encode())
            assert b"resource.example.invalid" not in result and b"share" not in result, source
            assert count >= 1, source


def test_stylesheets():
    fragments = ("@import 'a';", "@import 'a'", "@import url(a);", "@import url(a)",
                 "p{a:url(b)}", '"url(a) (b)"', "/* url(c) */", r"u\72 l(d)", "'text", "url(")
    host = "resource.example.invalid"
    resources = [form.format(f"{scheme}//{host}/a")
                 for scheme in ("", "http:", "file:", "smb:")
                 for form in ("url({})", 'url("{}")', "@import '{}';")]
    for size in (2, 3):
        cases = resources + list(_shares()) if size == 2 else resources
        for parts in itertools.product(fragments, repeat=size):
            css = "".join(parts)
            assert local_css(css) == (css, 0)
            for pos in range(size + 1):
                left, right = "".join(parts[:pos]), "".join(parts[pos:])
                for resource in cases:
                    sheet = left + resource + right
                    result, count = local_css(sheet)
                    assert host not in result and "share" not in result and count >= 1, sheet


def test_element_boundaries():
    for tag in "style title textarea xmp iframe noembed noframes".split():
        name = "pre" if tag == "xmp" else tag
        source = f'<{tag} class="a"/><p>A &amp; B</p>'
        expected = f'{META}<{name} class="a"></{name}><p>A &amp; B</p>'
        result, count = localise(source.encode())
        assert (result, count) == (expected.encode(), 0)
        assert localise(result) == (result, 0)


def test_document_text():
    text = "<b>A & B &amp;</b>"
    for tag in "xmp textarea iframe noembed noframes".split():
        source = f'<{tag} class="a">{text}</{tag}>'
        result, count = localise(source.encode())
        assert count == 0
        if tag == "xmp":
            assert html.unescape(result.decode()) == f'{META}<pre class="a">{text}</pre>'
        else:
            assert b"<b>A &amp; B &amp;</b>" in result
        assert localise(result) == (result, 0)


@pytest.mark.parametrize("source, expected, count", [
    (b'<!doctype HTML><!--a--><?x?><head><meta charset=utf8></head>',
     '<!DOCTYPE html><head>' + META + '</head>', 0),
    (b'<meta http-equiv=refresh content="0; url=//a"><base href=//a><link href=//b>',
     META, 3),
    (b'<link href="//a"/><img src="logo.png"/>', META + '<img src="logo.png"/>', 1),
    (b'<style>url(//a)', META + '<style>none', 1),
    (b'<meta http-equiv="Content-Type" content="text/html; charset=cp1252">\x80',
     META + '\u20ac', 0),
    (b' ' * 4096 + b'<meta charset=cp1252>\xc3\xa9', META + ' ' * 4096 + '\xe9', 0),
    (b'<base href=docs/><link href="a.css"><img src=local disabled src=other>',
     META + '<base href="docs/"><link href="a.css"><img src="local" disabled>', 0),
    (b'<a href="//a" ping="//b">https://a</a><area href="//c">',
     META + '<a href="//a">https://a</a><area href="//c">', 1),
    (b'<img src="//a" srcset="a 1x, //b 2x" alt="//a" aria-label="//a" xmlns:x="//x">',
     META + '<img alt="//a" aria-label="//a" xmlns:x="//x">', 2),
    (b'<body background="//a"><video poster="//a"><object data="//b">',
     META + '<body><video><object>', 3),
    (b'<style>x{a:url(//a)}</style><p style="b:url(//b)">',
     META + '<style>x{a:none}</style><p style="b:none">', 2),
    (b'<script src="//a">a < b && c</script>after<script/>', META + 'after', 0),
    (b'<x!>text</x!><x:a-b.c_1 bad! 1bad ok>', META + 'text<x:a-b.c_1 ok>', 0),
    (b'<param value="//a"><param value="local">', META + '<param><param value="local">', 1),
    (b'<p data-label="//a">', META + '<p data-label="//a">', 0),
    (b'<meta charset=windows-1252>\x80\xc3\xa9', META + '\u20ac\xc3\xa9', 0),
    (b'<meta charset=unknown>\x80', META + '\u20ac', 0),
    (b'<meta charset=utf-16>\xc3\xa9', META + '\xe9', 0),
    ('<meta charset=cp1252>\u2603'.encode('utf-16'), META + '\u2603', 0),
    ('<meta charset=cp1252>\u2603'.encode('utf-8-sig'), META + '\u2603', 0),
])
def test_localise(source, expected, count):
    result, removed = localise(source)
    assert (result.decode("utf-8"), removed) == (expected, count)
    assert localise(result) == (result, 0)


@pytest.mark.parametrize("name", "alt title content value summary label name id class xmlns".split())
def test_text_attributes(name):
    source = f'<p {name}="//a&amp;&quot;">'
    assert localise(source.encode()) == ((META + source).encode(), 0)


@pytest.mark.parametrize("tag", ["p", "title"])
def test_text(tag):
    source = "AT&T R&D &amp; &copy; &nbsp; &#65; &unknown; a & b < c"
    expected = "AT&amp;T R&amp;D &amp; \xa9 \xa0 A &amp;unknown; a &amp; b &lt; c"
    assert localise(f"<{tag}>{source}</{tag}>".encode()) == (
        f"{META}<{tag}>{expected}</{tag}>".encode(), 0)


@pytest.mark.parametrize("ending", ["</style>", ""])
def test_style_chunks(ending):
    parser = _Document()
    parser.feed("<style>")
    parser.handle_data("x{a:ur")
    parser.handle_data("l(//a)}")
    parser.feed(ending)
    parser.close()
    assert "".join(parser.parts) == "<style>x{a:none}" + ending
    assert parser.removed == 1
