"""The renderer is a deliberate, labelled choice - and Gate 2 has three outcomes.

Four properties, and the second is the one that earns this file:

1. `render_engine.choose_engine` never substitutes one engine for another. The
   answer comes from `--renderer` or from an explicit platform branch, and it
   always carries the reason it was reached.
2. `verify_borders.py` reports a PDF that Word did not render as UNAVAILABLE and
   exits non-zero. Never PASS, never silently skipped. Gate 2 asks whether WORD
   clips a screenshot border; a LibreOffice render cannot answer that in either
   direction, and a gate that skips itself while reporting green is the exact
   bug this repository keeps paying for.
3. A conversion that exits 0 produced a file - on BOTH engines. `to_soffice`
   and `build_report.to_word` run the same three checks through the same
   function, `render_engine.conversion_problem`.
4. HTML localisation and the LibreOffice profile protect remote resources.
   Real conversions check both layers together and the profile alone.

Sabotage check for (2): delete the `kind != WORD` branch in verify_borders.main
and `test_libreoffice_pdf_is_unavailable_not_pass` goes red - the LibreOffice
PDF prints `PASS` and the run exits 0.

WHAT THE pymupdf STUB DOES AND DOES NOT COVER
---------------------------------------------
PyMuPDF is NOT installed on every machine that runs this suite (it is a wheel,
and a PEP 668 host cannot pip-install it), so `pymupdf` is stubbed. The stub is
deliberate rather than a shortcut, and it has two shapes:

* `_StubDoc` with NO pages, used wherever the test is about provenance. With
  empty metadata `render_source` must fall back to `render_engine.pdf_producer`,
  the stdlib byte scan, so the path exercised is the one that runs on a machine
  with no third-party PDF library at all.
* `_PixelPage`, which returns a real 600x500 RGB raster and a real image bbox.
  `_ink_mask`, `_coverage` and a NON-ZERO `missing` all run for real against the
  installed numpy and Pillow - so `test_a_clipped_top_edge_is_a_real_fail`
  measures pixels and asserts the FAIL path returns 1. Until 2026-09-22 every
  PASS/FAIL assertion here was about a PDF with zero images and nothing reached
  those three functions at all.

Still NOT covered, and no test here should be read as covering it: the bridge
from a real PDF to those pixels. `pymupdf.open`, `page.get_pixmap(dpi=300)` and
`page.get_image_info()` are stubbed, so their argument handling, the 72->300 dpi
SCALE against a real renderer's coordinate space, and PyMuPDF's own bbox
convention are unverified here. `_PixelPage` renders what this suite believes
PyMuPDF returns. Proving that belief needs PyMuPDF installed and a real
Word-rendered PDF, which is Gate 2 itself, on Windows.
"""

import contextlib
import io
import itertools
import os
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

SCRIPTS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import render_engine  # noqa: E402


# -- a PDF's Producer, read with the stdlib alone ------------------------------

def _minimal_pdf(producer_literal=None, producer_hex=None):
    """A syntactically valid one-page PDF carrying the given /Producer.

    Hand-built rather than rendered: this suite is about reading the Producer,
    and building one by hand is the only way to assert on a Word-produced PDF
    from a host that has no Word.
    """
    if producer_hex is not None:
        producer = b"/Producer<" + producer_hex + b">"
    elif producer_literal is not None:
        producer = b"/Producer (" + producer_literal + b")"
    else:
        producer = b""
    body = (b"%PDF-1.4\n"
            b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n"
            b"3 0 obj<<" + producer + b">>endobj\n"
            b"trailer<</Root 1 0 R/Info 3 0 R>>\n%%EOF\n")
    return body


def _write(tmp_path, name, blob):
    path = tmp_path / name
    path.write_bytes(blob)
    return str(path)


@pytest.mark.parametrize("producer,expected", [
    ("Microsoft® Word for Microsoft 365", "word"),
    ("Microsoft Word 2016", "word"),
    ("LibreOffice 26.2.5.2 (X86_64)", "libreoffice"),
    ("OpenOffice 4.1.14", "libreoffice"),
    ("Skia/PDF m120", "other"),
    ("", "unknown"),
    ("   ", "unknown"),
    (None, "unknown"),
])
def test_classify_producer_has_four_answers_and_unknown_is_not_word(producer, expected):
    assert render_engine.classify_producer(producer) == expected


def test_pdf_producer_reads_a_literal_string(tmp_path):
    path = _write(tmp_path, "word.pdf",
                  _minimal_pdf(producer_literal=b"Microsoft\xae Word for Microsoft 365"))
    assert render_engine.classify_producer(render_engine.pdf_producer(path)) == "word"


def test_pdf_producer_reads_a_utf16_hex_string(tmp_path):
    """LibreOffice writes /Producer<FEFF...> - hex, UTF-16BE, BOM first."""
    text = "LibreOffice 26.2.5.2 (X86_64)"
    blob = _minimal_pdf(producer_hex=(b"FEFF" + text.encode("utf-16-be").hex().upper().encode()))
    path = _write(tmp_path, "lo.pdf", blob)
    assert render_engine.pdf_producer(path) == text
    assert render_engine.classify_producer(render_engine.pdf_producer(path)) == "libreoffice"


def test_a_pdf_with_no_producer_is_unknown_not_word(tmp_path):
    path = _write(tmp_path, "bare.pdf", _minimal_pdf())
    assert render_engine.pdf_producer(path) is None
    assert render_engine.classify_producer(render_engine.pdf_producer(path)) == "unknown"


def test_an_unreadable_file_is_unknown_not_word(tmp_path):
    assert render_engine.pdf_producer(str(tmp_path / "absent.pdf")) is None


# -- the engine is chosen, never fallen back into ------------------------------

def test_explicit_renderer_always_wins_and_says_so():
    for name in render_engine.ENGINES:
        engine, why = render_engine.choose_engine(name)
        assert engine == name
        assert "explicit" in why


def test_unknown_renderer_is_refused_rather_than_guessed():
    with pytest.raises(ValueError):
        render_engine.choose_engine("pandoc")


def test_default_engine_is_a_platform_branch_with_its_reason(monkeypatch):
    monkeypatch.setattr(render_engine.sys, "platform", "linux")
    engine, why = render_engine.choose_engine(None)
    assert engine == render_engine.LIBREOFFICE
    assert "only renderer" in why
    monkeypatch.setattr(render_engine.sys, "platform", "win32")
    engine, why = render_engine.choose_engine(None)
    assert engine == render_engine.WORD
    assert "reference renderer" in why


def test_word_com_off_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setitem(sys.modules, "win32com", None)
    ok, reason = render_engine.word_com_status()
    assert ok is False and "not Windows" in reason
    assert render_engine._word_com_available() is False  # pylint: disable=protected-access


def _without_pywin32(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delitem(sys.modules, "win32com.client", raising=False)
    monkeypatch.setitem(sys.modules, "win32com", None)
    monkeypatch.setitem(sys.modules, "winreg", None)


def test_word_com_import_error_names_interpreter_and_install_command(monkeypatch):
    _without_pywin32(monkeypatch)
    ok, reason = render_engine.word_com_status()
    assert ok is False
    assert f"pywin32 cannot be imported by {sys.executable}" in reason
    assert "win32com" in reason
    assert f'"{sys.executable}" -m pip install --user pywin32' in reason
    assert "Word is not installed" not in reason
    assert "is not available on this Windows machine" not in reason


@pytest.mark.parametrize("registered", [False, True])
def test_word_com_checks_both_hives(monkeypatch, registered):
    monkeypatch.setattr(sys, "platform", "win32")
    _with_fake_word(monkeypatch, None)
    fake = types.ModuleType("winreg")
    fake.HKEY_LOCAL_MACHINE = "HKLM"
    fake.HKEY_CURRENT_USER = "HKCU"
    checked = []

    def open_key(hive, key):
        assert key == r"SOFTWARE\Classes\Word.Application\CurVer"
        checked.append(hive)
        if registered and hive == "HKCU":
            return contextlib.nullcontext()
        raise OSError

    fake.OpenKey = open_key
    monkeypatch.setitem(sys.modules, "winreg", fake)
    ok, reason = render_engine.word_com_status()
    assert checked == ["HKLM", "HKCU"]
    assert ok is registered
    if registered:
        assert reason is None
        assert render_engine._word_com_available() is True  # pylint: disable=protected-access
    else:
        assert "Word is not installed" in reason and "CurVer" in reason
        assert "pywin32" not in reason
        assert "is not available on this Windows machine" not in reason


def test_word_capability_reports_import_error(monkeypatch, capsys):
    _without_pywin32(monkeypatch)
    monkeypatch.setattr(render_engine, "soffice_version", lambda: None)
    assert render_engine.main([]) == 0
    assert "word     : ABSENT - pywin32" in capsys.readouterr().out


def test_every_converted_file_is_labelled_with_its_engine():
    assert "Microsoft Word" in render_engine.engine_label(render_engine.WORD)
    label = render_engine.engine_label(render_engine.LIBREOFFICE, "LibreOffice 26.2.5.2")
    assert "NOT Microsoft Word" in label
    assert "fidelity is reduced" in label


def test_word_renderer_on_a_non_windows_host_refuses_instead_of_substituting(tmp_path):
    """--renderer word off Windows must stop, not quietly use LibreOffice."""
    src = tmp_path / "doc.html"
    src.write_text("<html><body>x</body></html>", encoding="utf-8")
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "build_report.py"), "--help"],
                       capture_output=True, text=True, check=False, cwd=SCRIPTS)
    assert "--renderer" in r.stdout
    if sys.platform == "win32":
        pytest.skip("this host has Word as its reference renderer")
    sys.path.insert(0, SCRIPTS)
    import build_report  # pylint: disable=import-outside-toplevel
    assert build_report.convert(str(src), want_pdf=True, renderer="word") != 0
    assert not (tmp_path / "doc.pdf").exists()


# -- Gate 2's third value ------------------------------------------------------

# A page raster big enough to hold the bbox below with room for BAND either side.
CANVAS_W, CANVAS_H = 600, 500
BBOX = (10.0, 10.0, 110.0, 90.0)          # PDF points, as page.get_image_info reports
EDGES = ("top", "bottom", "left", "right")

# Basename -> list of edge-tuples, one per page. Set per test; the fixture clears
# it. A basename absent from here means a document with no pages at all, which is
# the provenance-only stub.
PAGES = {}


class _PixelPage:
    """One page carrying one image, rastered for real.

    `_ink_mask` runs `Image.frombytes` and numpy over `samples`, and `_coverage`
    measures the result, so both run against the installed Pillow and numpy
    rather than being skipped. The stroke colour is read from
    `verify_borders.IMAGE_BORDER_RED` at call time, which `main` has already set
    from the brand pack - so this keeps working if a pack changes its colour.
    """

    def __init__(self, edges):
        self.edges = tuple(edges)

    def get_image_info(self):
        return [{"bbox": BBOX}]

    def get_pixmap(self, dpi=None):          # noqa: ARG002 - matches PyMuPDF's signature
        import numpy as np                   # pylint: disable=import-outside-toplevel
        import verify_borders as vb          # pylint: disable=import-outside-toplevel
        a = np.full((CANVAS_H, CANVAS_W, 3), 255, dtype=np.uint8)
        ink = vb._target_rgb()               # pylint: disable=protected-access
        s = vb.SCALE
        x0, y0 = int(BBOX[0] * s), int(BBOX[1] * s)
        x1, y1 = int(BBOX[2] * s), int(BBOX[3] * s)
        for name in self.edges:
            if name == "top":
                a[y0 - 1:y0 + 2, x0:x1 + 1] = ink
            elif name == "bottom":
                a[y1 - 1:y1 + 2, x0:x1 + 1] = ink
            elif name == "left":
                a[y0:y1 + 1, x0 - 1:x0 + 2] = ink
            elif name == "right":
                a[y0:y1 + 1, x1 - 1:x1 + 2] = ink
        return types.SimpleNamespace(width=CANVAS_W, height=CANVAS_H, samples=a.tobytes())


class _StubDoc:
    """The stand-in for `pymupdf.open`.

    Metadata is empty on purpose, so `render_source` must fall back to the stdlib
    Producer scan of the real file on disk. Pages come from PAGES; with no entry
    the document has none, which is the shape every provenance test wants. A
    basename containing "broken" raises, because "this PDF could not be read" is
    its own outcome and the verdict block has to keep reporting it alongside the
    others.
    """
    metadata = {}

    def __init__(self, path):
        name = os.path.basename(path)
        if "broken" in name:
            raise RuntimeError("not a PDF: cannot open broken file")
        self._pages = [_PixelPage(e) for e in PAGES.get(name, [])]
        self.page_count = len(self._pages)

    def __getitem__(self, i):
        return self._pages[i]


# -- a matching .docx, hand-built so no writer library is needed ---------------

_DOCX_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')
_DOCX_CT = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
    'officedocument.wordprocessingml.document.main+xml"/></Types>')
_DOCX_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/officeDocument" Target="word/document.xml"/></Relationships>')


def _write_docx(path, bordered=0, plain=0):
    """A .docx declaring `bordered` outlined inline pictures. Zip-built by hand.

    `_expected_bordered_count` only needs `wp:inline` elements whose XML contains
    `<a:ln`, so this is the smallest package python-docx will open. Building it
    by hand keeps the WRITE side free of python-docx; reading it still needs it,
    which is what the cross-check needs anyway.
    """
    def inline(has_border):
        ln = ('<a:ln w="9525"><a:solidFill><a:srgbClr val="FF0000"/></a:solidFill></a:ln>'
              if has_border else "")
        return ('<w:p><w:r><w:drawing><wp:inline><a:graphic><a:graphicData>'
                f'<pic:pic><pic:spPr>{ln}</pic:spPr></pic:pic>'
                '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')

    body = "".join(inline(True) for _ in range(bordered)) + \
           "".join(inline(False) for _ in range(plain))
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<w:document {_DOCX_NS}><w:body>{body}<w:p/></w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _DOCX_CT)
        z.writestr("_rels/.rels", _DOCX_RELS)
        z.writestr("word/document.xml", document)
    return str(path)


def _sibling_docx(pdf_path, bordered=0, plain=0):
    return _write_docx(os.path.splitext(pdf_path)[0] + ".docx", bordered, plain)


@pytest.fixture(name="verify_borders")
def _verify_borders(monkeypatch):
    # pymupdf is STUBBED below, so it is not required. numpy and Pillow are
    # not stubbed and must not be: `_StubDoc.get_pixmap` builds a real array
    # and `verify_borders._ink_mask` runs `Image.frombytes` over it, which is
    # the whole point -- the pixel sweep is measured against the installed
    # libraries rather than modelled. `verify_borders` imports both at module
    # top, so without them the 12 tests using this fixture raised
    # ModuleNotFoundError as fixture ERRORS.
    #
    # Those errors were INVISIBLE on CI until 2026-09-22, and not because they
    # were passing: test_cross_os_paths.py aborted collection, and a collection
    # interrupt means no test in the job runs at all. Fixing that one import
    # is what surfaced these. The pytest workflow installs numpy and pillow so
    # they run; this skip is what keeps a machine without them honest instead
    # of red.
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    stub = types.ModuleType("pymupdf")
    stub.open = _StubDoc
    monkeypatch.setitem(sys.modules, "pymupdf", stub)
    sys.modules.pop("verify_borders", None)
    PAGES.clear()
    import verify_borders as vb  # pylint: disable=import-outside-toplevel
    yield vb
    PAGES.clear()
    sys.modules.pop("verify_borders", None)


def _run_gate2(verify_borders, monkeypatch, capsys, path):
    monkeypatch.setattr(sys, "argv", ["verify_borders.py", path, "--brand", "neutral"])
    code = verify_borders.main()
    return code, capsys.readouterr().out


def test_libreoffice_pdf_is_unavailable_not_pass(verify_borders, monkeypatch, capsys, tmp_path):
    text = "LibreOffice 26.2.5.2 (X86_64)"
    path = _write(tmp_path, "sop.pdf",
                  _minimal_pdf(producer_hex=b"FEFF" + text.encode("utf-16-be").hex().upper().encode()))
    code, out = _run_gate2(verify_borders, monkeypatch, capsys, path)
    assert code == 3, out
    assert "UNAVL" in out
    assert "Gate 2 DID NOT RUN" in out
    assert "Gate 2 result: UNAVAILABLE" in out
    assert "not a pass" in out.lower()
    assert "Gate 2 result: PASS" not in out
    assert "ADVISORY" in out


def test_a_producerless_pdf_is_unavailable_not_pass(verify_borders, monkeypatch, capsys, tmp_path):
    """Could-not-tell survives as its own value. It must not read as Word."""
    path = _write(tmp_path, "mystery.pdf", _minimal_pdf())
    code, out = _run_gate2(verify_borders, monkeypatch, capsys, path)
    assert code == 3, out
    assert "could not be determined" in out
    assert "Gate 2 result: PASS" not in out


def _word_pdf(tmp_path, name="word.pdf"):
    return _write(tmp_path, name,
                  _minimal_pdf(producer_literal=b"Microsoft\xae Word for Microsoft 365"))


def test_a_word_rendered_pdf_runs_the_gate_and_passes(verify_borders, monkeypatch, capsys, tmp_path):
    pytest.importorskip("docx")
    path = _word_pdf(tmp_path)
    _sibling_docx(path, bordered=0)
    code, out = _run_gate2(verify_borders, monkeypatch, capsys, path)
    assert code == 0, out
    assert "Gate 2 result: PASS" in out
    assert "UNAVL" not in out


def test_one_unavailable_among_passes_still_fails_the_run(verify_borders, monkeypatch, capsys, tmp_path):
    """A mixed run must not round up to green - the third value survives."""
    pytest.importorskip("docx")
    good = _word_pdf(tmp_path)
    _sibling_docx(good, bordered=0)
    bad = _write(tmp_path, "lo.pdf", _minimal_pdf(producer_literal=b"LibreOffice 26.2.5.2"))
    _sibling_docx(bad, bordered=0)
    monkeypatch.setattr(sys, "argv", ["verify_borders.py", good, bad, "--brand", "neutral"])
    code = verify_borders.main()
    out = capsys.readouterr().out
    assert code == 3, out
    assert "Gate 2 result: UNAVAILABLE for 1 of 2" in out


# -- Gate 2's OTHER way of not running: the .docx cross-check ------------------
#
# BLOCK found by QA 2026-09-22. `_expected_bordered_count` swallowed every
# exception and returned None, so "the cross-check did not run" and "the
# cross-check found nothing wrong" were one value, and a PDF with no sibling
# .docx printed `Gate 2 result: PASS` and exited 0 on a measurement that never
# happened.

def test_a_pdf_with_no_sibling_docx_is_unavailable_not_pass(verify_borders, monkeypatch,
                                                            capsys, tmp_path):
    path = _word_pdf(tmp_path)
    code, out = _run_gate2(verify_borders, monkeypatch, capsys, path)
    assert code == 3, out
    assert "Gate 2 DID NOT RUN - no .docx cross-check" in out
    assert "there is no word.docx beside the PDF" in out
    assert "Gate 2 result: PASS" not in out
    assert "ADVISORY" in out


def test_python_docx_absent_makes_the_crosscheck_unavailable(verify_borders, monkeypatch,
                                                             capsys, tmp_path):
    """The package that reads the .docx is one of the things that can be missing."""
    pytest.importorskip("docx")
    path = _word_pdf(tmp_path)
    _sibling_docx(path, bordered=0)
    monkeypatch.setitem(sys.modules, "docx", None)      # `import docx` now raises
    code, out = _run_gate2(verify_borders, monkeypatch, capsys, path)
    assert code == 3, out
    assert "python-docx is not installed" in out
    assert "Gate 2 result: PASS" not in out


def test_a_corrupt_sibling_docx_is_unavailable_not_pass(verify_borders, monkeypatch,
                                                        capsys, tmp_path):
    pytest.importorskip("docx")
    path = _word_pdf(tmp_path)
    (tmp_path / "word.docx").write_bytes(b"this is not a zip")
    code, out = _run_gate2(verify_borders, monkeypatch, capsys, path)
    assert code == 3, out
    assert "could not be read" in out
    assert "Gate 2 result: PASS" not in out


# -- the pixel half, measured rather than skipped ------------------------------

def test_a_fully_bordered_screenshot_passes_on_a_real_pixel_sweep(verify_borders, monkeypatch,
                                                                  capsys, tmp_path):
    """_ink_mask and _coverage run for real here; `missing` is genuinely 0."""
    pytest.importorskip("docx")
    path = _word_pdf(tmp_path)
    _sibling_docx(path, bordered=1)
    PAGES["word.pdf"] = [EDGES]
    code, out = _run_gate2(verify_borders, monkeypatch, capsys, path)
    assert code == 0, out
    assert "PASS " in out
    assert "1 bordered screenshot(s), 0 edge(s) clipped" in out


def test_a_clipped_top_edge_is_a_real_fail(verify_borders, monkeypatch, capsys, tmp_path):
    """The defect Gate 2 exists for: three edges painted, the top one gone.

    Non-zero `missing` from a real measurement, and the FAIL path returns 1 -
    neither of which any test here reached before 2026-09-22.
    """
    pytest.importorskip("docx")
    path = _word_pdf(tmp_path)
    _sibling_docx(path, bordered=1)
    PAGES["word.pdf"] = [("bottom", "left", "right")]
    code, out = _run_gate2(verify_borders, monkeypatch, capsys, path)
    assert code == 1, out
    assert "FAIL " in out
    assert "1 edge(s) clipped" in out
    assert "top CLIPPED" in out
    assert "Gate 2 result: FAIL" in out


def test_a_screenshot_that_lost_all_four_edges_is_caught_by_the_docx_count(
        verify_borders, monkeypatch, capsys, tmp_path):
    """No ink at all reads as `unbordered`. Only the .docx knows better."""
    pytest.importorskip("docx")
    path = _word_pdf(tmp_path)
    _sibling_docx(path, bordered=1)
    PAGES["word.pdf"] = [()]
    code, out = _run_gate2(verify_borders, monkeypatch, capsys, path)
    assert code == 1, out
    assert "docx declares 1 bordered screenshot(s), 0 found in the PDF" in out


# -- the verdict reports every outcome, and the code carries the sharpest ------
#
# `if errored: return 2` used to be evaluated before `if failed: return 1`, so a
# real border failure alongside one unreadable PDF said ERROR and exited 2, and
# any run that errored at all suppressed the UNAVAILABLE line entirely.

def test_a_real_failure_and_an_unreadable_pdf_report_both_and_exit_1(
        verify_borders, monkeypatch, capsys, tmp_path):
    pytest.importorskip("docx")
    bad = _word_pdf(tmp_path)
    _sibling_docx(bad, bordered=1)
    PAGES["word.pdf"] = [("bottom", "left", "right")]
    broken = _write(tmp_path, "broken.pdf", b"not a pdf at all")
    monkeypatch.setattr(sys, "argv", ["verify_borders.py", bad, broken, "--brand", "neutral"])
    code = verify_borders.main()
    out = capsys.readouterr().out
    assert code == 1, out
    assert "Gate 2 result: FAIL" in out
    assert "Gate 2 result: ERROR" in out


def test_an_unreadable_pdf_does_not_suppress_the_unavailable_verdict(
        verify_borders, monkeypatch, capsys, tmp_path):
    lo = _write(tmp_path, "lo.pdf", _minimal_pdf(producer_literal=b"LibreOffice 26.2.5.2"))
    broken = _write(tmp_path, "broken.pdf", b"not a pdf at all")
    monkeypatch.setattr(sys, "argv", ["verify_borders.py", lo, broken, "--brand", "neutral"])
    code = verify_borders.main()
    out = capsys.readouterr().out
    assert code == 2, out
    assert "Gate 2 result: ERROR" in out
    assert "Gate 2 result: UNAVAILABLE" in out


# -- soffice that is absent, or that exits 0 having written nothing ------------

def test_absent_soffice_is_reported_not_worked_around(monkeypatch, capsys, tmp_path):
    src = tmp_path / "doc.html"
    src.write_text("<html><body>x</body></html>", encoding="utf-8")
    monkeypatch.setattr(render_engine, "soffice_exe", lambda: None)
    assert render_engine.to_soffice(str(src), want_pdf=True) == 1
    err = capsys.readouterr().err
    assert "not installed or not on PATH" in err
    assert "apt install libreoffice-writer" in err
    assert not (tmp_path / "doc.pdf").exists()


def test_a_converter_that_exits_zero_having_written_nothing_is_a_failure(tmp_path):
    """soffice exits 0 on a locked profile. The exit code alone is not the check."""
    target = str(tmp_path / "out.pdf")
    assert render_engine._conversion_problem(target, -1.0) == "no output file was written"
    with open(target, "wb"):
        pass
    assert render_engine._conversion_problem(target, -1.0) == "the output file is zero bytes"
    with open(target, "wb") as fh:
        fh.write(b"%PDF-1.4\n")
    stale = os.path.getmtime(target)
    assert render_engine._conversion_problem(target, stale) == "the existing output file was not replaced"
    assert render_engine._conversion_problem(target, stale - 1) is None
# -- both engines honour "a conversion that exits 0 produced a file" -----------
#
# SKILL.md states that rule flatly. Until 2026-09-22 `build_report.to_word`
# returned 0 without looking at the file, so the rule held on the LibreOffice
# side only - and a rule that holds on one engine is not a rule. Word is driven
# through a fake COM layer here because the real one exists only on Windows;
# what is under test is to_word's own bookkeeping, not Word.

def _fake_win32com(save_impl):
    """A `win32com.client` whose Word saves whatever `save_impl` decides to."""
    package = types.ModuleType("win32com")
    client = types.ModuleType("win32com.client")

    class _Doc:
        @staticmethod
        def SaveAs2(path, fmt):
            save_impl(path, fmt)

        @staticmethod
        def Close(_save_changes):
            return None

    class _Documents:
        @staticmethod
        def Open(_path, *_a):
            return _Doc()

    class _App:
        Visible = True
        DisplayAlerts = 1
        Documents = _Documents()

        @staticmethod
        def Quit():
            return None

    client.Dispatch = lambda _progid: _App()
    package.client = client
    return package, client


@pytest.fixture(name="build_report")
def _build_report():
    sys.path.insert(0, SCRIPTS)
    import build_report as br  # pylint: disable=import-outside-toplevel
    return br


def _with_fake_word(monkeypatch, save_impl):
    package, client = _fake_win32com(save_impl)
    monkeypatch.setitem(sys.modules, "win32com", package)
    monkeypatch.setitem(sys.modules, "win32com.client", client)


def test_word_saving_nothing_is_a_failed_conversion(build_report, monkeypatch, capsys, tmp_path):
    """SaveAs2 returning without writing must not come back as exit 0."""
    _with_fake_word(monkeypatch, lambda path, fmt: None)
    src = tmp_path / "doc.html"
    src.write_text("<html><body>x</body></html>", encoding="utf-8")
    rc = build_report.to_word(str(src), want_docx=False, want_pdf=True)
    err = capsys.readouterr().err
    assert rc == 1
    assert "no output file was written" in err
    assert "not a success" in err


def test_word_leaving_yesterdays_file_in_place_is_a_failed_conversion(
        build_report, monkeypatch, capsys, tmp_path):
    """The neighbouring case: the target exists and SaveAs2 does not replace it."""
    _with_fake_word(monkeypatch, lambda path, fmt: None)
    src = tmp_path / "doc.html"
    src.write_text("<html><body>x</body></html>", encoding="utf-8")
    stale = tmp_path / "doc.pdf"
    stale.write_bytes(b"%PDF-1.4 yesterday\n")
    os.utime(stale, (1_000_000, 1_000_000))
    rc = build_report.to_word(str(src), want_docx=False, want_pdf=True)
    err = capsys.readouterr().err
    assert rc == 1
    assert "the existing output file was not replaced" in err


def test_word_that_really_writes_reports_success_and_names_the_engine(
        build_report, monkeypatch, capsys, tmp_path):
    def _really_write(path, _fmt):
        with open(path, "wb") as fh:
            fh.write(b"%PDF-1.4\n")

    _with_fake_word(monkeypatch, _really_write)
    src = tmp_path / "doc.html"
    src.write_text("<html><body>x</body></html>", encoding="utf-8")
    rc = build_report.to_word(str(src), want_docx=False, want_pdf=True)
    out = capsys.readouterr().out
    assert rc == 0
    assert "wrote " in out
    assert "Microsoft Word (COM)" in out


# -- render_engine.py's own CLI says could-not-tell in its exit code -----------
#
# toolchain-usage.md advertises `python3 render_engine.py some.pdf` as "what
# actually rendered an existing PDF". It returned 0 unconditionally, so
# `render_engine.py /nonexistent.pdf && ...` ran the right-hand side.

def test_render_engine_cli_exits_2_on_a_pdf_it_cannot_read(capsys, tmp_path):
    rc = render_engine.main([str(tmp_path / "absent.pdf")])
    err = capsys.readouterr().err
    assert rc == 2
    assert "CANNOT READ" in err


def test_render_engine_cli_exits_3_when_the_producer_is_unknown(capsys, tmp_path):
    path = _write(tmp_path, "bare.pdf", _minimal_pdf())
    rc = render_engine.main([path])
    captured = capsys.readouterr()
    assert rc == 3
    assert "could not be determined" in captured.err
    assert "unknown" in captured.out


def test_render_engine_cli_exits_0_when_the_producer_is_determined(capsys, tmp_path):
    path = _write(tmp_path, "lo.pdf", _minimal_pdf(producer_literal=b"LibreOffice 26.2.5.2"))
    assert render_engine.main([path]) == 0
    assert "libreoffice" in capsys.readouterr().out


def test_render_engine_cli_with_no_pdfs_is_a_capability_report(capsys):
    assert render_engine.main([]) == 0
    assert "engine   :" in capsys.readouterr().out


# -- LibreOffice is handed documents this skill did not generate ---------------

def test_the_soffice_profile_is_seeded_with_the_restrictions(tmp_path):
    written = render_engine.harden_profile(str(tmp_path))
    assert written.endswith(os.path.join("user", "registrymodifications.xcu"))
    with open(written, encoding="utf-8") as fh:
        text = fh.read()
    assert os.path.getsize(written) > 0
    for _, name, _ in render_engine._HARDENING:  # pylint: disable=protected-access
        assert f'oor:name="{name}"' in text
    assert "BlockUntrustedRefererLinks" in text
    assert "<value>3</value>" in text          # macro security: Very High
    with open(written, newline="", encoding="utf-8") as fh:
        assert "\r\n" not in fh.read()

    for key, value in {"ProxyType": "2", "NoProxy": "", "HTTPProxyName": "127.0.0.1",
                       "HTTPProxyPort": "9", "HTTPSProxyName": "127.0.0.1",
                       "HTTPSProxyPort": "9"}.items():
        name = "ooInet" + key
        assert (f'<item oor:path="/org.openoffice.Inet/Settings"><prop oor:name="{name}" '
                f'oor:op="fuse"><value>{value}</value>') in text


def test_conversion_environment(monkeypatch, tmp_path):
    parent = dict.fromkeys("http_proxy HTTPS_PROXY all_proxy ftp_proxy no_proxy NO_PROXY".split(), "*")
    parent["LANG"] = "C"
    monkeypatch.setattr(os, "environ", parent)
    src = tmp_path / "report.html"
    target = src.with_suffix(".pdf")

    def run(cmd, **kwargs):
        assert kwargs.get("env") == {"LANG": "C"}
        assert kwargs["env"] is not parent
        target.write_bytes(b"pdf")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert render_engine._convert_one(["soffice", str(src)], src, target, target) == 0
    assert len(parent) == 7


def test_html_element_names():
    tags = """
        html head body title base link meta style script img table div p span a br
        h1 h2 h3 h4 h5 h6 ul ol font center frameset iframe object embed form
        frame applet video audio source track picture input textarea select option button label
        fieldset td th tr tbody thead tfoot caption col colgroup li dl dt dd dir menu pre xmp
        listing plaintext b i u s em strong small big sub sup strike tt code kbd samp var cite q
        hr address blockquote area map bgsound marquee multicol spacer noembed noframes noscript
        section article header footer nav main aside figure figcaption details summary svg basefont
    """.split()
    source = Path("report.txt")
    for tag in tags:
        assert render_engine._is_html(source, f"<{tag.upper()}>".encode("ascii"))
        assert not render_engine._is_html(source, f"<{tag}:node/>".encode("ascii"))


def test_html_inputs(tmp_path):
    extensions = ".html .HTM .xHtml .XHT .shtml .Shtm .txt .bin".split()
    prefixes = [("", "utf-8"), ("<!--" + "a" * 8192 + "-->", "utf-8"),
                ("\n\n", "utf-8"), ('<?xml version="1.0"?>', "utf-8"),
                ("", "utf-8-sig"), ("\ufeff", "utf-16-le"), ("\ufeff", "utf-16-be")]
    tags = ("html head body title base link meta style script img table div p span a br "
            "h1 h2 h3 h4 h5 h6 ul ol font center frameset iframe object embed form").split()
    starts = ["<!DOCTYPE html>"] + [f"<{tag.upper()}>" for tag in tags]
    for ext, (prefix, encoding), start in itertools.product(extensions, prefixes, starts):
        src = tmp_path / ("report" + ext)
        src.write_bytes((prefix + start).encode(encoding))
        with contextlib.ExitStack() as cleanup:
            copy = render_engine._conversion_input(src, cleanup)
            assert copy != src and b"charset=utf-8" in copy.read_bytes()
    for ext in extensions[:6]:
        assert render_engine._is_html(Path("report" + ext), b"%PDF")


def test_native_inputs(tmp_path):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("content.xml", "<html>")
    for data in (archive.getvalue(), bytes.fromhex("D0CF11E0A1B11AE1") + b"<p>",
                 br"{\rtf <html>}", b"%PDF<html>", b"<office:text><text:p/></office:text>"):
        src = tmp_path / "report.bin"
        src.write_bytes(data)
        with contextlib.ExitStack() as cleanup:
            assert render_engine._conversion_input(src, cleanup) == src
            assert src.read_bytes() == data


@pytest.mark.parametrize("case", ["ok", "exit", "missing", "timeout", "exception", "replace"])
@pytest.mark.parametrize("suffix", [".html", ".HTM", ".xhtml", ".txt", ".bin", ".docx"])
def test_soffice_input(tmp_path, monkeypatch, capsys, case, suffix):
    src = tmp_path / ("report" + suffix)
    target = src.with_suffix(".pdf")
    html = suffix != ".docx"
    prefix = {".txt": b'\xef\xbb\xbf<?xml version="1.0"?> <HTML>'}
    data = prefix.get(suffix, b"") + (b'<img src="//remote">' if html else b"document")
    if suffix == ".bin":
        data = '<?xml version="1.0"?><!DOCTYPE html><img src="//remote">'.encode("utf-16")
    src.write_bytes(data)
    target.write_bytes(b"old")
    os.utime(target, (1000000000, 1000000000))
    calls = []

    def run(cmd, **_kwargs):
        path = Path(cmd[-1])
        calls.append(path)
        if html:
            assert path != src and path.parent == src.parent
            assert path.name.startswith("doc-builder-") and path.suffix == ".html"
            assert b"remote" not in path.read_bytes()
            assert b"<img>" in path.read_bytes()
        else:
            assert path == src
        if case != "missing" and (html or case in ("ok", "replace")):
            path.with_suffix(".pdf").write_bytes(b"new")
        stdout = f"reading {path}\n"
        stderr = f"input {path.name} output {path.with_suffix('.pdf').name}"
        if case == "timeout":
            raise subprocess.TimeoutExpired(cmd, 600, output=stdout.encode(), stderr=stderr.encode())
        if case == "exception":
            raise OSError
        return subprocess.CompletedProcess(cmd, int(case == "exit"), stdout, stderr)

    def fail_replace(*_args):
        raise OSError

    monkeypatch.setattr(render_engine, "soffice_exe", lambda: "soffice")
    monkeypatch.setattr(render_engine, "soffice_version", lambda _: "LibreOffice")
    monkeypatch.setattr(subprocess, "run", run)
    if case == "replace":
        monkeypatch.setattr(os, "replace", fail_replace)
    success = case == "ok" or (case == "replace" and not html)
    assert render_engine.to_soffice(src, want_pdf=True, quiet=True) == int(not success)
    assert len(calls) == 1
    assert src.read_bytes() == data
    assert target.read_bytes() == (b"new" if success else b"old")
    assert set(tmp_path.iterdir()) == {src, target}
    out, err = capsys.readouterr()
    if html:
        assert calls[0].stem not in out + err
    if case in ("exit", "missing", "timeout"):
        assert "$ soffice " in err and f" {src}\n" in err
        assert f"reading {src}\n" in err
        assert f"input {src.name} output {target.name}" in err
    warning = "removed 1 remote reference(s) before converting; they are not in the output"
    assert err.splitlines().count(warning) == int(html)


def test_private_profile_cleanup(tmp_path, monkeypatch):
    profiles = []

    def seed(profile):
        profiles.append(Path(profile))
        assert profiles[-1].is_dir()
        raise OSError

    monkeypatch.delattr(render_engine.tempfile, "TemporaryDirectory")
    monkeypatch.setattr(render_engine, "harden_profile", seed)
    with pytest.raises(OSError):
        render_engine._convert_targets("soffice", "version", tmp_path / "report.html", [])
    assert len(profiles) == 1 and not profiles[0].exists()


@pytest.fixture
def remote_document(tmp_path):
    """Confirm the bare profile requests the stylesheet before checking restrictions."""
    import http.server            # pylint: disable=import-outside-toplevel
    import threading              # pylint: disable=import-outside-toplevel

    hits = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):        # noqa: N802 - the name BaseHTTPRequestHandler dispatches to
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        # soffice probes with OPTIONS and HEAD too; any of them is a leak.
        do_HEAD = do_OPTIONS = do_GET

        def log_message(self, *_a):
            return None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        src = tmp_path / "remote.html"
        src.write_text(f'<html><head><link rel="stylesheet" href="http://127.0.0.1:{port}/a.css">'
                       f'</head><body background="http://127.0.0.1:{port}/background.png"><p>hello</p>'
                       f'<img src="http://127.0.0.1:{port}/beacon.png" width="50" height="50">'
                       f'</body></html>', encoding="utf-8")

        control_profile = tmp_path / "bare-profile"
        control_out = tmp_path / "control"
        control_out.mkdir()
        _direct_conversion(src, control_profile, control_out)
        assert "/a.css" in hits, "bare profile did not request the stylesheet"
        hits.clear()
        yield src, hits
    finally:
        server.shutdown()
        server.server_close()


def _direct_conversion(src, profile, out):
    subprocess.run([render_engine.soffice_exe(), "-env:UserInstallation=" + profile.as_uri(),
                    "--headless", "--norestore", "--convert-to", "pdf",
                    "--outdir", str(out), str(src)],
                   capture_output=True, timeout=600, check=True, env=render_engine.soffice_env())
    assert (out / "remote.pdf").stat().st_size > 0


@pytest.mark.skipif(render_engine.soffice_exe() is None, reason="LibreOffice is not installed")
@pytest.mark.parametrize("suffix", [".html", ".txt"])
def test_a_remote_reference_is_not_fetched_during_conversion(remote_document, monkeypatch, suffix):
    """Images, backgrounds and stylesheets stay offline during HTML conversion."""
    src, hits = remote_document
    if src.suffix != suffix:
        src = src.rename(src.with_suffix(suffix))
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.setenv(name, "*")
    assert render_engine.to_soffice(str(src), want_pdf=True, quiet=True) == 0
    assert src.with_suffix(".pdf").stat().st_size > 0
    assert hits == []


@pytest.mark.skipif(render_engine.soffice_exe() is None, reason="LibreOffice is not installed")
def test_profile_alone_blocks_stylesheet(remote_document, tmp_path):
    src, hits = remote_document
    profile = tmp_path / "restricted"
    render_engine.harden_profile(profile)
    _direct_conversion(src, profile, tmp_path)
    assert hits == []


# -- preflight reports Gate 2 on everything Gate 2 needs ----------------------
#
# BLOCK found by QA 2026-09-22: Gate 2 was reported AVAILABLE on the strength of
# Word alone, while the section six lines above printed `MISSING PyMuPDF`.
# verify_borders.py would have died at `import pymupdf` and exited 1, which its
# own exit table defines as "at least one FAILed".

@pytest.fixture(name="preflight")
def _preflight():
    sys.path.insert(0, SCRIPTS)
    import preflight as pf  # pylint: disable=import-outside-toplevel
    return pf


def _gate2_section(out):
    assert "== Gate 2" in out, out
    return out.split("== Gate 2", 1)[1]


def _all_packages_ok(_python, _import_name, pip_name):
    return True, f"{pip_name} 9.9.9"


def test_preflight_reports_gate2_unavailable_when_pymupdf_is_missing(
        preflight, monkeypatch, capsys):
    monkeypatch.setattr(preflight, "word_installed", lambda: (True, "Word 16.0 (sim)"))
    monkeypatch.setattr(render_engine, "soffice_version", lambda exe=None: "LibreOffice 26.2.5.2")
    monkeypatch.setattr(preflight, "probe",
                        lambda py, imp, pip: (False, "ModuleNotFoundError: pymupdf")
                        if pip == "PyMuPDF" else _all_packages_ok(py, imp, pip))
    rc = preflight.main([])
    gate2 = _gate2_section(capsys.readouterr().out)
    assert "UNAVAILABLE" in gate2
    assert "PyMuPDF" in gate2
    assert "Word can render the PDF this gate measures" not in gate2
    assert rc != 0


def test_preflight_reports_gate2_available_only_with_word_and_every_package(
        preflight, monkeypatch, capsys):
    monkeypatch.setattr(preflight, "word_installed", lambda: (True, "Word 16.0 (sim)"))
    monkeypatch.setattr(render_engine, "soffice_version", lambda exe=None: "LibreOffice 26.2.5.2")
    monkeypatch.setattr(preflight, "probe", _all_packages_ok)
    rc = preflight.main([])
    out = capsys.readouterr().out
    assert "AVAILABLE    Word can render the PDF this gate measures" in _gate2_section(out)
    assert rc == 0
    assert "Ready." in out


def test_a_provisioned_non_windows_host_is_ready_and_still_says_gate2_cannot_run(
        preflight, monkeypatch, capsys):
    """Exit 0 has to be REACHABLE where Word cannot exist.

    On Linux `word_installed()` is always False, so the Gate 2 branch set rc=1
    unconditionally: a host with LibreOffice and every package installed printed
    "Not ready" and exited 1, and "exit 0 = ready" was unreachable on the one
    platform this change was written to support. The unknown still has to
    survive - into the closing line, which says in words what the 0 does not.
    """
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(preflight, "word_installed", lambda: (False, "not Windows"))
    monkeypatch.setattr(render_engine, "soffice_version", lambda exe=None: "LibreOffice 26.2.5.2")
    monkeypatch.setattr(preflight, "probe", _all_packages_ok)
    rc = preflight.main([])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "Not ready" not in out
    assert "UNAVAILABLE" in _gate2_section(out)
    assert "is PERMANENT" in out
    assert "it does not mean Gate 2 passed" in out


def test_windows_without_word_is_still_not_ready(preflight, monkeypatch, capsys):
    """The neighbouring case. Absent Word IS fixable on Windows, so it is a fault."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(preflight, "word_installed",
                        lambda: (False, "Word.Application is not registered for COM"))
    monkeypatch.setattr(render_engine, "soffice_version", lambda exe=None: "LibreOffice 26.2.5.2")
    monkeypatch.setattr(preflight, "probe", _all_packages_ok)
    rc = preflight.main([])
    out = capsys.readouterr().out
    assert rc == 1, out
    assert "Not ready" in out
    assert "is PERMANENT" not in out
