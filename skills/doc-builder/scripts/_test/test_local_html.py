"""Local HTML conversion preserves reader links and local resources."""

import html
import itertools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local_html import _Document, is_remote, local_css, localise  # noqa: E402

META = '<meta http-equiv="Content-Type" content="text/html; charset=utf-8">'


@pytest.mark.parametrize("value, expected", [
    ("", False), ("#here", False), ("../img", False), ("D:\\img", False),
    ("data:image/png,abc", False), ("file:///a", False), ("FILE://localhost/a", False),
    ("file://host/a", True), ("file:////host/a", True), ("file://localhost//a", True),
    ("//host", True), ("\\\\host", True), ("H T\tTPS:\n/a", True),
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
    ("url('//a') url(https://b) url(local)", "none none url(local)", 2),
    (r'u/**/rl("h\74 tps://a")', "none", 1),
    (r"@im\port '//a' print;@IMPORT url(//b);x", "x", 2),
    (r"url(//a) \3c /style>", "", 1),
    (r"\3c /STYLE>", "", 0),
])
def test_css(css, expected, count):
    assert local_css(css) == (expected, count)


def test_stylesheets():
    fragments = ("@import 'a';", "@import 'a'", "@import url(a);", "@import url(a)",
                 "p{a:url(b)}", '"url(a) (b)"', "/* url(c) */", r"u\72 l(d)", "'text", "url(")
    host = "resource.example.invalid"
    resources = [form.format(f"{scheme}//{host}/a")
                 for scheme in ("", "http:", "file:", "smb:")
                 for form in ("url({})", 'url("{}")', "@import '{}';")]
    for size in (2, 3):
        for parts in itertools.product(fragments, repeat=size):
            css = "".join(parts)
            assert local_css(css) == (css, 0)
            for pos in range(size + 1):
                left, right = "".join(parts[:pos]), "".join(parts[pos:])
                for resource in resources:
                    sheet = left + resource + right
                    result, count = local_css(sheet)
                    assert host not in result and count >= 1, sheet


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
