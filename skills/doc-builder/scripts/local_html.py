"""Rebuild HTML for LibreOffice, keeping reader links.

Remove remote addresses, including network shares, in element attributes
and in url() and @import in style sheets and style attributes. Linked local
style sheets and other local files are not rewritten. This excludes addresses
elsewhere in CSS (such as image functions taking plain strings), content
inside data: addresses and non-HTML input such as .docx. Local reads are
unrestricted. HTTP and HTTPS requests go to an unreachable proxy, without
the caller's proxy variables; measured with HTML input on LibreOffice
26.2.7.3 on Linux. Network shares do not use the proxy.
Windows, macOS and other input formats are untested.
Word is outside these protections.
"""

from __future__ import annotations

import codecs
import html
from html.parser import HTMLParser
import re

_META = '<meta http-equiv="Content-Type" content="text/html; charset=utf-8">'
_NAME = re.compile(r"[a-z][a-z0-9:_.-]*")
_TEXT = set("alt title content summary label name id class xmlns".split())
_ADDRESS_LISTS = {"srcset", "imagesrcset", "archive", "ping"}
_BOMS = ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"),
         (codecs.BOM_UTF16_BE, "utf-16"))


def is_remote(value):
    """Classify a resource address, allowing local drives and inline data."""
    value = re.sub(r"[\x00- ]", "", html.unescape(value)).lower()
    value = re.sub(r"\\|%5c|%2f", "/", value)
    if value.startswith("//"):
        return True
    scheme = re.match(r"([a-z][a-z0-9+.-]*):", value)
    if not scheme or len(scheme[1]) == 1 or scheme[1] == "data":
        return False
    if scheme[1] != "file":
        return True
    path = value[5:]
    if not path.startswith("//"):
        return False
    host, _, tail = re.split(r"[?#]", path[2:], maxsplit=1)[0].partition("/")
    return host not in ("", "localhost") or tail.startswith("/")


_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})(?:\r\n|[ \t\r\n\f])?|\r\n|[\r\n\f]|(.))")
_STRING = r"""(?:"([^"]*)(?:"|\Z)|'([^']*)(?:'|\Z))"""
_URL = rf"url\s*\(\s*(?:{_STRING}|([^)]*))\s*(?:\)|\Z)"
_TARGET = re.compile(rf"(?P<import>@import\s*(?:{_STRING}|{_URL})[^;{{}}]*;?)|{_URL}", re.I)
_KEYWORD = re.compile(r"url\s*\(|@import", re.I)
_SPACE = re.compile(r"\s*")
_ADDRESS = re.compile(r"""['"]?([^'");]*)""")
_COMMENT = re.compile(r"/\*.*?(?:\*/|\Z)", re.S)


def _escape(match):
    if not match[1]:
        return match[2] or ""
    code = int(match[1], 16)
    return chr(code) if 0 < code <= 0x10ffff and not 0xd800 <= code <= 0xdfff else "\ufffd"


def _remote_css(address):
    address = address.strip(" \t\r\n\f'\"")
    return is_remote(address) or is_remote(_ESCAPE.sub(_escape, address))


def _has_remote(css, *, raw_only=False):
    offsets = []
    start = 0

    def decode(match):
        nonlocal start
        offsets.extend(range(start, match.start()))
        start = match.end()
        char = _escape(match)
        if char:
            offsets.append(match.start())
        return char

    decoded = _ESCAPE.sub(decode, css)
    offsets.extend(range(start, len(css) + 1))
    # Unclosed addresses and comments can overlap. Omit the sheet if checking both
    # readings costs too much, since a prefix can hide a remote address.
    remaining = 8 * len(css) + 10000
    for keyword in _KEYWORD.finditer(decoded):
        pos = keyword.end()
        while True:
            pos = _SPACE.match(decoded, pos).end()
            comment = _COMMENT.match(decoded, pos)
            if not comment:
                break
            remaining -= comment.end() - pos
            if remaining < 0:
                return True
            pos = comment.end()
        address = _ADDRESS.match(decoded, pos)
        raw = _ADDRESS.match(css, offsets[address.start(1)])
        remaining -= address.end(1) - address.start(1) + raw.end(1) - raw.start(1)
        if remaining < 0:
            return True
        if _remote_css(address[1]):
            if not raw_only:
                return True
        elif _remote_css(raw[1]):
            return True
    return False


def local_css(css):
    """Preserve original CSS unless a resource or style boundary needs removal."""
    removed = 0

    def replace(match):
        nonlocal removed
        address = next(part for part in match.groups()[1:] if part is not None)
        if not _remote_css(address):
            return match[0]
        removed += 1
        return "" if match["import"] else "none"

    result = _TARGET.sub(replace, css)
    normal = _ESCAPE.sub(_escape, _COMMENT.sub("", result))
    before = removed
    cleaned = _TARGET.sub(replace, normal)
    if any("</style" in text.lower() for text in (css, result, normal, cleaned,
                                                  _ESCAPE.sub(_escape, result))):
        return "", removed
    if removed > before:
        # Decoding one reference can erase separators in another.
        if any(_has_remote(view, raw_only=True) for view in (result, _COMMENT.sub("", result))):
            return "", removed + 1
        result = cleaned
    # Check every address independently in both readings of the final sheet.
    for view in (result, _COMMENT.sub("", result)):
        if _has_remote(view):
            return "", removed + 1
    return result, removed


def _charset(attrs):
    if "charset" in attrs:
        return attrs["charset"] or ""
    match = re.search(r"""charset\s*=\s*['"]?([\w.-]+)""", attrs.get("content") or "", re.I)
    return match[1] if match else None


def _first(attrs):
    first = {}
    for name, value in attrs:
        first.setdefault(name, value)
    return first


class _Encoding(HTMLParser):
    encoding = None

    def handle_starttag(self, tag, attrs):
        if tag != "meta" or self.encoding:
            return
        name = _charset(_first(attrs))
        if not name or not re.fullmatch(r"[\w.-]+", name, re.ASCII):
            return
        try:
            if bytes(range(128)).decode(name, errors="strict") == "".join(map(chr, range(128))):
                self.encoding = name
        except (LookupError, UnicodeError):
            pass


def _decode(data):
    for mark, encoding in _BOMS:
        if data.startswith(mark):
            return data.decode(encoding, errors="replace")
    probe = _Encoding()
    probe.feed(data[:4096].decode("latin1", errors="replace"))
    probe.close()
    if probe.encoding:
        return data.decode(probe.encoding, errors="replace")
    try:
        return data.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _attribute(tag, name, value):
    if value is None or name in _TEXT or name.startswith(("aria-", "xmlns:", "data-")):
        return value, 0
    if name == "value" and tag != "param":
        return value, 0
    if tag in ("a", "area") and name == "href":
        return value, 0
    if name == "style":
        return local_css(value)
    addresses = re.split(r"[,\s]+", value) if name in _ADDRESS_LISTS else (value,)
    if any(is_remote(item) for item in addresses):
        return None, 1
    if ("(" in value or "\\" in value) and local_css(value)[1]:
        return None, 1
    return value, 0


class _Document(HTMLParser):
    CDATA_CONTENT_ELEMENTS = ("script", "style", "xmp")
    RCDATA_CONTENT_ELEMENTS = ("title",)

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.style = []
        self.removed = 0
        self.doctype = ""
        self.head = False

    def handle_decl(self, decl):
        if decl.lower().startswith("doctype"):
            self.doctype = "<!DOCTYPE html>"

    def handle_startendtag(self, tag, attrs):
        if tag in ("style", "title", "textarea", "xmp", "iframe", "noembed", "noframes"):
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)
        else:
            self._start(tag, attrs, "/>")

    def handle_starttag(self, tag, attrs):
        self._start("pre" if tag == "xmp" else tag, attrs, ">")

    def _start(self, tag, attrs, ending):
        if tag == "script" or not _NAME.fullmatch(tag):
            return
        attrs = _first(attrs)
        if tag == "meta":
            equiv = (attrs.get("http-equiv") or "").strip().lower()
            if equiv == "refresh":
                self.removed += 1
                return
            if _charset(attrs) is not None or equiv == "content-type":
                return
        if tag in ("link", "base") and is_remote(attrs.get("href") or ""):
            self.removed += 1
            return
        fields = []
        for name, value in attrs.items():
            if not _NAME.fullmatch(name):
                continue
            clean, count = _attribute(tag, name, value)
            self.removed += count
            if clean is not None:
                fields.append(f' {name}="{html.escape(clean)}"')
            elif value is None:
                fields.append(" " + name)
        self.parts.append(f"<{tag}{''.join(fields)}{ending}")
        if tag == "head" and not self.head:
            self.parts.append(_META)
            self.head = True

    def handle_endtag(self, tag):
        if tag == "script" or not _NAME.fullmatch(tag):
            return
        if tag == "style":
            self._flush_style()
        self.parts.append("</pre>" if tag == "xmp" else f"</{tag}>")

    def handle_data(self, data):
        if self.cdata_elem == "style":
            self.style.append(data)
        elif self.cdata_elem != "script":
            self.parts.append(html.escape(data, quote=False))

    def _flush_style(self):
        if self.style:
            css, count = local_css("".join(self.style))
            self.parts.append(css)
            self.removed += count
            self.style.clear()

    def close(self):
        super().close()
        if self.rawdata:
            self.handle_data(self.rawdata)
            self.rawdata = ""
        self._flush_style()


def localise(data: bytes) -> tuple[bytes, int]:
    """Return rebuilt UTF-8 HTML and the number of remote references removed."""
    parser = _Document()
    parser.feed(_decode(data))
    parser.close()
    prefix = parser.doctype + ("" if parser.head else _META)
    return (prefix + "".join(parser.parts)).encode("utf-8"), parser.removed
