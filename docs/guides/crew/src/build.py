#!/usr/bin/env python3
"""Build the crew 1.0 guides -- HTML, DOCX and PDF -- from the Markdown
sources here and in the plugin. Reproduces the commit-cbbdfca2 build (theme
`midnight`, brand `neutral`, LibreOffice on Linux), so a rebuild after any
guide edit is one command rather than a remembered ad hoc recipe.

Markdown -> HTML is python-markdown with `tables`, `fenced_code`, `sane_lists`
and `toc` -- doc-builder has no Markdown pipeline of its own (see
`skills/doc-builder/scripts/house_style.py`'s module docstring). The HTML is
then restyled by `house_style.apply_to_html` (`--profile guide`) exactly the
way a hand-authored page picks up the house stylesheet, and converted to
.docx/.pdf by `convert_for_os`: LibreOffice (`render_engine.to_soffice`) on
Linux only, Microsoft Word over COM (`build_report.to_word`) on Windows, never
the other way round (owner rule 2026-11-10, root CLAUDE.md). When that pass is
skipped (Word or pywin32 missing on Windows, or macOS) the build still writes
every HTML, prints a final SKIPPED summary and exits 3. Only HTML is committed.
The local DOCX/PDF outputs are untracked and published with GitHub releases.
`--html-only` is the deliberate HTML-only build and exits 0.

Three things this script adds to plain python-markdown:

1. **Fence dedent.** `FencedBlockPreprocessor.FENCED_BLOCK_RE`
   (`markdown/extensions/fenced_code.py`) anchors its opening/closing fence on
   `^` with no leading whitespace, so a fence indented under a list item --
   every guide source here writes one that way -- never matches. It falls
   through to the inline `` `code` `` span parser instead, which is the
   defect this build exists to fix: a fenced block rendered as a paragraph of
   body text with the fence's language word leaking into it (`bash cat
   ~/.claude/...`). `dedent_fences` strips the common leading whitespace from
   an indented fence and its body before conversion, which is a no-op for a
   fence that already starts at column 0.
2. **Appendix folding.** Three guides fold a second source in as a trailing
   section (see `README.md`'s "Built artifacts" table): the appendix's own
   headings are demoted one level first, so its top-level heading lands as an
   H2 (or H3, folded under an H2) rather than a second, competing H1.
3. **Links.** Relative links must resolve inside the repository and become
   GitHub URLs, in every guide: a downloaded DOCX or PDF has no neighbouring
   `.md` to open, and neither has the built HTML (CLDDEV-277).

The extra code-block CSS this script injects (`CODE_BLOCK_CSS`) uses only
BARE element selectors (`pre`, never `pre code`) on purpose: LibreOffice's
HTML importer applies only a bare `.class` or a bare element and drops every
compound or descendant selector silently (see `house_style.table_css`'s
docstring, and `references/word-traps.md`). A descendant selector here would
render in a browser and vanish from the .docx/.pdf with nothing to say so.

Usage:
    build.py                      # every guide, HTML + DOCX + PDF
    build.py --guide quickstart   # just one
    build.py --html-only          # skip the DOCX/PDF conversion pass
    build.py --check              # is every committed HTML current? writes nothing

`--check` (T-0048) rebuilds every guide's HTML in memory exactly as a build
does and compares it with the committed `crew-<name>.html`: exit 0 when
all match, 1 naming each stale guide, and 2 when the build cannot run at all
(no `markdown` module, or doc-builder fails to import) -- never 0, because a
check that compared nothing is not "current". DOCX and PDF are not compared:
LibreOffice's output is not byte-stable. `.crew/verify.json` runs it, and so
does CI's verify-gate.yml (its venv installs `markdown`); the other workflows
do not.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys

SRC = pathlib.Path(__file__).resolve().parent
GUIDES_DIR = SRC.parent
# Exit code of a build whose DOCX/PDF pass was skipped (no Word / not Linux):
# the HTML is fresh but local DOCX/PDF were skipped. 3 keeps it apart from
# --check's 1 (stale) and 2 (check did not run).
SKIPPED_RC = 3
REPO_ROOT = SRC.parents[3]
REPO_BLOB_URL = "https://github.com/mbadali25/useful-claude-add-ons/blob/main/"
DOC_BUILDER_SCRIPTS = REPO_ROOT / "skills" / "doc-builder" / "scripts"

sys.path.insert(0, str(DOC_BUILDER_SCRIPTS))
# Imported inside `main`, not here, so `--check` can report a missing module as
# "did not run" (exit 2) rather than crash before it has said anything.
house_style = resolve_brand = render_engine = None  # pylint: disable=invalid-name

MD_EXTENSIONS = ["tables", "fenced_code", "sane_lists", "toc"]

# name -> ordered list of source .md files folded into it (parent first).
# Bare names live in src/. Entries with / are repo-relative.
# Matches README.md's "Built artifacts" table exactly; keep the two in sync.
GUIDES = {
    "quickstart": ["quickstart.md"],
    "daily-workflow": ["daily-workflow.md", "daily-workflow-scope.md"],
    "memory-and-obsidian": ["memory-and-obsidian.md", "memory-recall-proof.md"],
    "working-with-codex": ["working-with-codex.md"],
    "troubleshooting": ["troubleshooting.md", "auto-cycle.md"],
    "guide": ["guide.md"],
    "configuration-guide": ["plugin/crew/docs/configuration/guide.md"],
    "configuration-reference": ["configuration-reference.md"],
    "autopilot": ["autopilot.md"],
}

# Built files carry no version: `crew-<name>.{html,docx,pdf}` (C-0006), so a
# new crew release never needs a rename. README.md's "Built artifacts" table
# lists the resulting names; keep the two in sync.
def html_name(name: str) -> str:
    """The committed HTML file name for guide `name`."""
    return f"crew-{name}.html"

_FRONTMATTER_RE = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)
_FENCE_OPEN_RE = re.compile(r"^([ \t]+)(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{1,6})(\s+.*)$")
_H1_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_TAG_RE = re.compile(r"<[^>]+>")

# Bare selectors only -- see the module docstring. Colours come from the
# resolved Palette so the block follows whatever theme/brand was asked for
# rather than a literal baked into this script.
_CODE_BLOCK_CSS = (
    "pre {{ background:{panel}; border:1px solid {grid}; border-radius:3px;\n"
    "      padding:8pt 10pt; margin:8pt 0; overflow-x:auto; white-space:pre; }}\n"
)


def strip_frontmatter(text: str) -> str:
    """Drop a leading `---\\n...\\n---\\n` YAML block, if present. Nothing here
    is rendered -- see the built HTML's own history, where `title`/`subtitle`/
    `status` never reached the page; only the body ever did."""
    return _FRONTMATTER_RE.sub("", text, count=1)


def dedent_fences(text: str) -> str:
    """Dedent every fenced code block (opening fence, body, closing fence) to
    column 0. See the module docstring for why this is necessary rather than
    cosmetic."""
    lines = text.split("\n")
    out = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        m = _FENCE_OPEN_RE.match(line)
        if m:
            indent, fence_char = m.group(1), m.group(2)[0]
            out.append(line[len(indent):])
            i += 1
            while i < n:
                cur = lines[i]
                if cur.startswith(indent):
                    cur = cur[len(indent):]
                out.append(cur)
                i += 1
                stripped = cur.strip()
                if stripped and set(stripped) == {fence_char} and len(stripped) >= 3:
                    break
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


def prose_lines(lines: list[str]):
    """Yield indices and lines outside dedented fences, excluding the fences."""
    in_fence = False
    fence_char = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped[:3] in ("```", "~~~"):
            marker = stripped[0]
            if not in_fence:
                in_fence, fence_char = True, marker
            elif marker == fence_char:
                in_fence = False
            continue
        if not in_fence:
            yield index, line


def demote_headings(text: str, by: int = 1) -> str:
    """Raise ATX heading levels by `by` (capped at ######) outside fences."""
    lines = text.split("\n")
    for index, line in prose_lines(lines):
        m = _HEADING_RE.match(line)
        if m:
            level = min(len(m.group(1)) + by, 6)
            lines[index] = ("#" * level) + m.group(2)
    return "\n".join(lines)


def source_path(entry: str) -> pathlib.Path:
    """Resolve a GUIDES entry without allowing rooted paths or parent hops."""
    path = pathlib.PureWindowsPath(entry)
    if path.anchor or ".." in path.parts:
        raise ValueError(f"invalid guide source: {entry}")
    base = REPO_ROOT if "/" in entry else SRC
    source = (base / entry).resolve()
    if not source.is_relative_to(REPO_ROOT):
        raise ValueError(f"guide source outside repository: {entry}")
    return source


# Match code spans first so a literal example is consumed as a unit. A link
# can itself have a code-formatted label, e.g. [`keys.json`](keys.json).
_CODE_OR_LINK = re.compile(
    r"(?P<ticks>`+)(?!`).*?(?<!`)(?P=ticks)(?!`)|"
    r"(?P<label>\[[^\]]*\]\()(?P<target>[^)]+)\)"
)


def rewrite_links(text: str, source: pathlib.Path) -> str:
    """Validate and rebase relative Markdown links outside code examples."""
    def replace(match: re.Match) -> str:
        target = match["target"]
        if (not target or target.lower().startswith(("http:", "https:", "mailto:", "#", "/"))
                or "${" in target or "<" in target):
            return match[0]
        name, sep, fragment = target.partition("#")
        path = (source.parent / name).resolve()
        location = f"{source}:{index + 1}: {target}"
        if not path.is_relative_to(REPO_ROOT):
            raise ValueError(f"{location} outside repository")
        if not path.exists():
            raise ValueError(f"{location} does not exist")
        relative = path.relative_to(REPO_ROOT).as_posix()
        return f"{match['label']}{REPO_BLOB_URL}{relative}{sep}{fragment})"

    lines = text.split("\n")
    for index, line in prose_lines(lines):
        lines[index] = _CODE_OR_LINK.sub(replace, line)
    return "\n".join(lines)


def build_source(names: list[str]) -> str:
    """The folded Markdown for one guide: the parent verbatim (minus
    frontmatter), then each appendix demoted one level and appended as a
    trailing section."""
    parts = []
    for i, name in enumerate(names):
        source = source_path(name)
        with source.open(encoding="utf-8", errors="strict", newline=None) as stream:
            raw = stream.read()
        text = rewrite_links(dedent_fences(strip_frontmatter(raw)), source)
        if i > 0:
            text = demote_headings(text, by=1)
        parts.append(text.strip("\n"))
    return "\n\n".join(parts) + "\n"


def title_of(md_text: str) -> str:
    """The document title: the first H1's text, tags-and-all stripped."""
    m = _H1_RE.search(md_text)
    raw = m.group(1).strip() if m else "crew 1.0 guide"
    return _TAG_RE.sub("", raw)


def to_html_document(md_text: str) -> str:
    import markdown  # pylint: disable=import-outside-toplevel
    body = markdown.markdown(md_text, extensions=MD_EXTENSIONS)
    title = title_of(md_text)
    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        f"<title>{title}</title>\n<style></style>\n</head>\n<body>\n"
        f"{body}\n</body>\n</html>\n"
    )


def apply_house_style(html_text: str, pal: "house_style.Palette") -> str:
    styled = house_style.apply_to_html(html_text, pal, profile="guide")
    extra = _CODE_BLOCK_CSS.format(panel=pal.panel, grid=pal.grid)
    styled = styled.replace("</style>", extra + "</style>", 1)
    return fix_narrow_columns(styled)


# Quickstart's ten-minute checklist has one narrow numeric column (originally
# "Minutes", shortened to "Min" in the source). Even so, LibreOffice's
# Writer/Web HTML->PDF path (the filter this build actually uses) sizes that
# column to the width of its single-digit body cells and wraps the three-letter
# header into "Mi"/"n" anyway -- measured directly: neither a CSS `width` nor
# `white-space:nowrap`, on the `<th>`, on `<col>`, nor with `table-layout:fixed`,
# changed the render at all. Only the legacy HTML `width` ATTRIBUTE (not a style
# property) on the header cell does. Same family as `house_style.mark_page`'s
# `bgcolor` attribute: a value CSS carries that this converter's importer does
# not honour, restated in the one form it does.
_NARROW_HEADERS = {"Min": "8%"}

# The configuration reference's tables (CLDDEV-277). Word does not wrap a key or
# a source path, so long ones pushed the last column off the printed page. The
# three columns get set shares, smaller text and a narrower page margin.
_REFERENCE_HEADERS = {"Setting": "32%", "Default and values": "36%", "Summary": "32%"}
_REFERENCE_CSS = (
    "body { margin:1cm; }\nth, td { font-size:9pt; }\ncode { font-size:8pt; }\n"
)


def fix_narrow_columns(html_text: str, headers: dict[str, str] | None = None) -> str:
    for header, width in (headers or _NARROW_HEADERS).items():
        html_text = html_text.replace(
            f"<th>{header}</th>", f'<th width="{width}">{header}</th>')
    return html_text


def fenced_block_count(md_text: str) -> int:
    """How many fenced blocks `dedent_fences` + python-markdown should see, for
    the pre-count vs. fenced-count check `build_all` prints."""
    dedented = dedent_fences(md_text)
    fences = re.findall(r"^(`{3,}|~{3,})", dedented, re.MULTILINE)
    return len(fences) // 2


def render_html(name: str, pal: "house_style.Palette") -> tuple[str, str]:
    """`(markdown, styled html)` for one guide, built in memory."""
    md_text = build_source(GUIDES[name])
    html_text = apply_house_style(to_html_document(md_text), pal)
    if name == "configuration-reference":
        html_text = fix_narrow_columns(html_text, _REFERENCE_HEADERS)
        html_text = html_text.replace("</style>", _REFERENCE_CSS + "</style>", 1)
    return md_text, html_text


def convert_for_os(html_path: str, platform: str | None = None) -> int:
    """HTML -> DOCX + PDF with the converter this OS is allowed to use.

    Owner rule 2026-11-10 (root CLAUDE.md, "Standing rule - LibreOffice runs on
    Linux only"): LibreOffice (`soffice`) runs on Linux and nowhere else; on
    Windows the DOCX/PDF come from Microsoft Word over COM. They are two
    separate processes, so this branches on the platform and never falls back
    from one to the other. Any other platform (macOS) writes no DOCX/PDF and
    says so. A skip returns SKIPPED_RC (not 0) and names the local outputs
    that were skipped on stderr.
    """
    plat = sys.platform if platform is None else platform
    if plat.startswith("linux"):
        return render_engine.to_soffice(html_path, want_docx=True, want_pdf=True)
    if plat == "win32":
        ok, reason = render_engine.word_com_status()
        if not ok:
            print(f"SKIPPED DOCX/PDF for {html_path}: Word over COM cannot run: "
                  f"{reason}. Only the HTML was built. "
                  "LibreOffice is not used off Linux (owner rule 2026-11-10).",
                  file=sys.stderr)
            return SKIPPED_RC
        import build_report  # pylint: disable=import-outside-toplevel
        print("renderer : word -- Windows; LibreOffice runs on Linux only", file=sys.stderr)
        return build_report.to_word(html_path, True, True)
    print(f"SKIPPED DOCX/PDF for {html_path}: {plat} has neither the Linux LibreOffice "
          "path nor the Windows Word path, so only the HTML was built.", file=sys.stderr)
    return SKIPPED_RC


def build_one(name: str, pal: "house_style.Palette", html_only: bool) -> int:
    """Build one guide; return SKIPPED_RC if its DOCX/PDF was skipped, else 0."""
    # The whole text exists before the file is opened (root CLAUDE.md,
    # Landmines: `open(p, "w")` truncates at open time).
    md_text, html_text = render_html(name, pal)

    out_html = GUIDES_DIR / html_name(name)
    out_html.write_text(html_text, encoding="utf-8", newline="\n")

    fenced = fenced_block_count(md_text)
    pre_count = len(re.findall(r"<pre>", html_text))
    match = "OK" if pre_count == fenced else "MISMATCH"
    print(f"{name}: {fenced} fenced block(s) in source, {pre_count} <pre> "
          f"in HTML -- {match}", file=sys.stderr)

    print(f"wrote {out_html}")
    if html_only:
        return 0
    rc = convert_for_os(str(out_html))
    if rc not in (0, SKIPPED_RC):
        raise SystemExit(rc)
    return rc


def check(pal: "house_style.Palette") -> list[str]:
    """The guide names whose committed HTML differs from a fresh in-memory build."""
    stale = []
    for name in sorted(GUIDES):
        _md, html_text = render_html(name, pal)
        out_html = GUIDES_DIR / html_name(name)
        try:
            committed = out_html.read_text(encoding="utf-8")
        except FileNotFoundError:
            committed = None
        if committed != html_text:
            stale.append(name)
    return stale


def _load_builders() -> None:
    global house_style, resolve_brand, render_engine  # pylint: disable=global-statement
    import house_style as _hs  # pylint: disable=import-outside-toplevel
    import resolve_brand as _rb  # pylint: disable=import-outside-toplevel
    import render_engine as _re  # pylint: disable=import-outside-toplevel
    import markdown  # noqa: F401  pylint: disable=import-outside-toplevel,unused-import
    house_style, resolve_brand, render_engine = _hs, _rb, _re


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--guide", choices=sorted(GUIDES), default=None,
                     help="build only this guide (default: every guide)")
    ap.add_argument("--brand", default="neutral")
    ap.add_argument("--theme", default="midnight")
    ap.add_argument("--html-only", action="store_true",
                     help="write the HTML only; skip the DOCX/PDF pass")
    ap.add_argument("--check", action="store_true",
                     help="compare every committed HTML with a fresh build; write nothing")
    args = ap.parse_args(argv)

    if args.check:
        try:
            _load_builders()
        except ImportError as exc:
            print(f"build.py --check: markdown not importable - the check DID NOT RUN "
                  f"({exc})", file=sys.stderr)
            return 2
        try:
            brand = resolve_brand.resolve(args.brand, theme=args.theme)
            stale = check(house_style.Palette(brand))
        except Exception as exc:  # pylint: disable=broad-except
            print(f"build.py --check: the check DID NOT RUN: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return 2
        for name in stale:
            print(f"stale: {html_name(name)} - rebuild with "
                  f"python3 docs/guides/crew/src/build.py --guide {name}")
        return 1 if stale else 0

    _load_builders()
    brand = resolve_brand.resolve(args.brand, theme=args.theme)
    pal = house_style.Palette(brand)

    names = [args.guide] if args.guide else sorted(GUIDES)
    skipped = [name for name in names
               if build_one(name, pal, args.html_only) == SKIPPED_RC]
    if skipped:
        print(f"SKIPPED: DOCX/PDF NOT rebuilt for {', '.join(skipped)} - build local "
              "DOCX/PDF on Linux (LibreOffice) or Windows "
              f"(Word); exiting {SKIPPED_RC}. Use --html-only for an HTML-only build.",
              file=sys.stderr)
        return SKIPPED_RC
    return 0


if __name__ == "__main__":
    sys.exit(main())
