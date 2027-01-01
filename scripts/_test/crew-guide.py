#!/usr/bin/env python3
"""Checks for crew's full guide and the guides' built HTML (T-0048).

`docs/guides/crew/src/guide.md` is hand-written, so this checks the claims a
script can check:

(a) every backticked token that looks like a path in THIS repository (it holds
    a `/` and ends in a known extension or in `/`) exists at HEAD, tracked or
    as a directory. Tokens with a placeholder (`<id>`, `*`, `$`, `~`) are not
    paths, nor are the files crew or Claude Code writes in YOUR repository
    (`RUNTIME`, `RUNTIME_DIRS`), nor anything inside a fenced block marked
    `text`;
(b) every `/crew:<name>` has `plugin/crew/commands/<name>.md`, unless its line
    names a ticket (`T-0025` or `CLDDEV-171` style), which marks a command not
    landed yet;
(c) every ticket id the guide names is in `crew_keys.COMING` or in the
    guide's own "What is coming" table, so no promise goes unlisted;
(d) no line states a key count (`\\d+ keys` / `\\d+ settings`): counts belong to
    the generated reference, whose staleness check covers them;
(e) in "## Autopilot today", a sentence naming `scope.allowCliApproval` ties it
    to plan approval only: it says "approval" outside the key, and if it names
    an open question it says the question does not need it.
    `crew_autopilot.question_policy` has no `allowCliApproval` rule; only
    `approval_policy` checks it.

It also runs `docs/guides/crew/src/build.py --check`: exit 0 on the tree, 1 for
a temp copy whose guide changed by one character (naming `crew-guide.html`),
and 2 when `markdown` cannot be imported.
Each guide needs a `crew-<name>.html` with no versioned files left (C-0006).
Crew DOCX and PDF files must be untracked. The release workflow must run
the builder and upload the guides with `gh release upload`.
No built guide may hold a relative link, because a downloaded DOCX or PDF has no
neighbour to resolve it against: every link is a fragment or a GitHub URL of a
tracked file (CLDDEV-277). In the configuration reference no table may have more
than four columns, which is what a printed page holds, and the key tables set a
width on every column (CLDDEV-277).
In all other guides, each table's longest runs must fit across 480 points in Word.
The Configuration Guide checks cover source drift, unsafe paths, missing
targets, tracked GitHub links, fragments, and literal code examples.

Each rule has must-block and must-allow cases on temp copies of the guide.
Run: python3 scripts/_test/crew-guide.py
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from html import unescape
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SRC = os.path.join(REPO, "docs", "guides", "crew", "src")
GUIDE = os.path.join(SRC, "guide.md")
COMMANDS = os.path.join(REPO, "plugin", "crew", "commands")
BUILD = os.path.join(SRC, "build.py")
CONFIG_GUIDE = "plugin/crew/docs/configuration/guide.md"
BLOB_URL = "https://github.com/mbadali25/useful-claude-add-ons/blob/main/"

EXTENSIONS = (".md", ".py", ".sh", ".ps1", ".json", ".jsonl", ".html", ".docx", ".pdf",
              ".yml", ".yaml", ".txt", ".log", ".toml")
# Files crew creates in the repository it manages; this repository need not
# hold them, so they are not checked against HEAD.
RUNTIME = (".crew/config.json", ".crew/crew.json", ".crew/guard.log", ".crew/metrics.md",
           ".crew/metrics.jsonl", ".work/INDEX.md", ".work/HANDOFF.md")
# `.claude/worktrees/` is where Claude Code itself puts its agent worktrees
# (`claude --worktree`, an Agent with `isolation: worktree`) in that repository.
RUNTIME_DIRS = (".work/", ".claude/worktrees/")
PLACEHOLDER = re.compile(r"[<>*$~{}\s]")
# Local `T-NNNN` ids and the Jira `CLDDEV-N` keys the repository moved to.
TICKET = re.compile(r"\b(?:T-\d{4}|CLDDEV-\d+)\b")
COMMAND = re.compile(r"/crew:([a-z][a-z-]*)")
COUNT = re.compile(r"\b\d+ (keys|settings)\b")
FENCE = re.compile(r"^\s*(```|~~~)(\S*)")


def tracked():
    out = subprocess.run(["git", "-C", REPO, "ls-files"], capture_output=True, text=True,
                         check=True).stdout.split("\n")
    return {p for p in out if p}


def coming_tickets():
    sys.dont_write_bytecode = True
    path = os.path.join(REPO, "plugin", "crew", "hooks", "scripts")
    if path not in sys.path:
        sys.path.insert(0, path)
    import crew_keys  # pylint: disable=import-outside-toplevel
    return {row["ticket"] for row in crew_keys.COMING}


def lines_outside_text_fences(text):
    """`(lineno, line, in_fence, fence_lang)` for every line."""
    out, fence, lang = [], None, ""
    for n, line in enumerate(text.split("\n"), 1):
        m = FENCE.match(line)
        if m:
            if fence is None:
                fence, lang = m.group(1), m.group(2)
                out.append((n, line, True, lang))
                continue
            if m.group(1) == fence:
                out.append((n, line, True, lang))
                fence, lang = None, ""
                continue
        out.append((n, line, fence is not None, lang))
    return out


def coming_table(text):
    """Ticket ids in the table rows of the guide's own "What is coming"
    section; prose there lists nothing."""
    m = re.search(r"^## What is coming\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    rows = [line for line in (m.group(1) if m else "").split("\n") if line.startswith("|")]
    return set(TICKET.findall("\n".join(rows)))


def cli_approval_claims(text):
    """Rule (e): sentences in "## Autopilot today" that tie
    `scope.allowCliApproval` to anything but plan approval."""
    m = re.search(r"^## Autopilot today\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    body = " ".join((m.group(1) if m else "").split())
    found = []
    for sentence in re.split(r"(?<=[.;])\s+", body):
        if "allowCliApproval" not in sentence:
            continue
        rest = re.sub(r"`[^`]*allowCliApproval[^`]*`", "", sentence).lower()
        if "approval" not in rest or ("question" in rest and "does not" not in rest):
            found.append(f"Autopilot today: '{sentence}' ties scope.allowCliApproval to "
                         "more than plan approval (question_policy has no such rule)")
    return found


def problems(text, files, coming, commands_dir=COMMANDS):
    found = []
    listed = coming | coming_table(text)
    for n, line, in_fence, lang in lines_outside_text_fences(text):
        for name in COMMAND.findall(line):
            if not os.path.isfile(os.path.join(commands_dir, f"{name}.md")) \
                    and not TICKET.search(line):
                found.append(f"line {n}: /crew:{name} has no command file and names no ticket")
        for ticket in TICKET.findall(line):
            if ticket not in listed:
                found.append(f"line {n}: {ticket} is in neither crew_keys.COMING nor "
                             "the guide's What is coming table")
        if COUNT.search(line):
            found.append(f"line {n}: states a key count ({COUNT.search(line).group(0)})")
        if in_fence and lang == "text":
            continue
        for token in re.findall(r"`([^`\n]+)`", line):
            if "/" not in token or PLACEHOLDER.search(token) or token.startswith("/"):
                continue
            if not (token.endswith("/") or token.endswith(EXTENSIONS)):
                continue
            if token in RUNTIME or token.startswith(RUNTIME_DIRS):
                continue
            path = token.rstrip("/")
            if path in files or any(f.startswith(path + "/") for f in files):
                continue
            found.append(f"line {n}: `{token}` is not a path at HEAD")
    return found + cli_approval_claims(text)


def run_build_check(src_dir, extra=None):
    cmd = [sys.executable, "-I", os.path.join(src_dir, "build.py"), "--check"]
    if extra is not None:
        cmd = [sys.executable, "-I", "-c", extra, os.path.join(src_dir, "build.py")]
    done = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return done.returncode, done.stdout + done.stderr


# Runs build.py --check with every `markdown` import refused.
_HIDE_MARKDOWN = (
    "import builtins, runpy, sys\n"
    "real = builtins.__import__\n"
    "def refuse(name, *a, **k):\n"
    "    if name == 'markdown' or name.startswith('markdown.'):\n"
    "        raise ImportError('markdown hidden by the test')\n"
    "    return real(name, *a, **k)\n"
    "builtins.__import__ = refuse\n"
    "sys.argv = [sys.argv[1], '--check']\n"
    "runpy.run_path(sys.argv[0], run_name='__main__')\n"
)


_LOAD_BUILD = (
    "import importlib.util, sys\n"
    "spec = importlib.util.spec_from_file_location('build_under_test', sys.argv[1])\n"
    "mod = importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(mod)\n"
)

_BAD_SOURCES = _LOAD_BUILD + """
for entry in ('../guide.md', 'docs/../guide.md', str(mod.SRC / 'guide.md')):
    try:
        mod.source_path(entry)
    except ValueError:
        continue
    raise AssertionError(entry)
"""

_LINKS = _LOAD_BUILD + f"""
source = mod.source_path({CONFIG_GUIDE!r})
text = source.read_bytes().decode('utf-8')
result = mod.rewrite_links(mod.dedent_fences(text), source)
assert '[r]({BLOB_URL}plugin/crew/docs/configuration/reference.md#git-commands)' in result
assert '```text\\n[x](keys.json)\\n```' in result
assert '`[x](keys.json)`' in result
"""

_FULL_GUIDE = _LOAD_BUILD + """
mod._load_builders()
pal = mod.house_style.Palette(mod.resolve_brand.resolve('neutral', theme='midnight'))
_, html = mod.render_html('guide', pal)
assert html == (mod.GUIDES_DIR / 'crew-guide.html').read_text(encoding='utf-8')
"""


# Swap render_engine for a recorder and check which platforms reach soffice.
# Word is first reported absent so win32 takes the skip branch (SKIPPED_RC,
# not 0), then present with a fake build_report.to_word.
_OS_GATE = _LOAD_BUILD + (
    "import contextlib, io\n"
    "import_error = 'pywin32 cannot be imported by X (boom); install it with ...'\n"
    "missing_word = r'Microsoft Word is not installed (no Word.Application\\CurVer key under HKLM or HKCU)'\n"
    "g = mod.__dict__\n"
    "calls = []\n"
    "class Fake:\n"
    "    @staticmethod\n"
    "    def to_soffice(*a, **k):\n"
    "        calls.append((a, k)); return 0\n"
    "    word_com_status = staticmethod(lambda: (False, import_error))\n"
    "g['render_engine'] = Fake\n"
    "S = g['SKIPPED_RC']\n"
    "rc = {p: g['convert_for_os']('x.html', platform=p) for p in ('linux', 'darwin')}\n"
    "with contextlib.redirect_stderr(io.StringIO()) as err:\n"
    "    rc['win32'] = g['convert_for_os']('x.html', platform='win32')\n"
    "assert 'pywin32' in err.getvalue() and import_error in err.getvalue(), err.getvalue()\n"
    "assert 'is not available on this Windows machine' not in err.getvalue()\n"
    "Fake.word_com_status = staticmethod(lambda: (False, missing_word))\n"
    "with contextlib.redirect_stderr(io.StringIO()) as err:\n"
    "    assert g['convert_for_os']('x.html', platform='win32') == S\n"
    "assert missing_word in err.getvalue() and 'pywin32' not in err.getvalue(), err.getvalue()\n"
    "assert 'is not available on this Windows machine' not in err.getvalue()\n"
    "assert S not in (0, 1, 2), S\n"
    "assert rc == {'linux': 0, 'win32': S, 'darwin': S}, rc\n"
    "assert calls == [(('x.html',), {'want_docx': True, 'want_pdf': True})], calls\n"
    # win32 WITH Word: a fake build_report.to_word must be reached, once, with
    # (html, True, True), its return code passed through, and soffice untouched.
    "import types\n"
    "word_calls = []\n"
    "fake_report = types.ModuleType('build_report')\n"
    "fake_report.to_word = lambda *a: (word_calls.append(a), 0)[1]\n"
    "sys.modules['build_report'] = fake_report\n"
    "Fake.word_com_status = staticmethod(lambda: (True, None))\n"
    "assert g['convert_for_os']('x.html', platform='win32') == 0\n"
    "assert word_calls == [('x.html', True, True)], word_calls\n"
    "assert len(calls) == 1, calls\n"
    "fake_report.to_word = lambda *a: 7\n"
    "assert g['convert_for_os']('x.html', platform='win32') == 7\n"
    "print('OS-GATE-OK')\n"
)


def guide_names():
    """The guide names build.py builds, read from its GUIDES table."""
    with open(BUILD, encoding="utf-8") as fh:
        text = fh.read()
    block = text[text.index("GUIDES = {"):]
    block = block[:block.index("}")]
    return re.findall(r'^\s+"([a-z-]+)":', block, re.MULTILINE)


def copy_guides(tmp):
    """Guides, plugin configuration docs and doc-builder, at the
    same relative paths, so the copy's build.py resolves its own tree."""
    shutil.copytree(os.path.join(REPO, "docs", "guides", "crew"),
                    os.path.join(tmp, "docs", "guides", "crew"),
                    ignore=shutil.ignore_patterns("*.docx", "*.pdf", "archive", "__pycache__"))
    shutil.copytree(os.path.join(REPO, "skills", "doc-builder"),
                    os.path.join(tmp, "skills", "doc-builder"),
                    ignore=shutil.ignore_patterns("__pycache__", "_test"))
    config = Path(CONFIG_GUIDE).parent
    shutil.copytree(Path(REPO) / config, Path(tmp) / config)
    shutil.copy2(Path(REPO) / "plugin/crew/CONFIG.md", Path(tmp) / "plugin/crew")
    return os.path.join(tmp, "docs", "guides", "crew", "src")


def check_sources(report):
    with tempfile.TemporaryDirectory() as tmp:
        src = copy_guides(tmp)
        guide = Path(tmp) / CONFIG_GUIDE
        original = guide.read_bytes()
        # House style title-cases headings, so a case-only edit can disappear.
        changed = original.replace(b"# Configuring crew", b"# Configuring crew!", 1)
        guide.write_bytes(changed)
        code, out = run_build_check(src)
        report(len(changed) == len(original) + 1 and code == 1
               and "crew-configuration-guide.html" in out,
               "one changed byte makes the Configuration Guide stale", out)

        line = original.count(b"\n") + 2
        for target, reason in (("nosuch.md", "does not exist"),
                               ("../../../../../../outside.md", "outside repository")):
            guide.write_bytes(original + f"\n[x]({target})\n".encode("utf-8"))
            code, out = run_build_check(src)
            report(code == 2 and "DID NOT RUN" in out and target in out
                   and f"guide.md:{line}:" in out and reason in out,
                   f"reject invalid link to {target}", out)

        guide.write_bytes(original + b"\n[r](reference.md#git-commands)\n"
                          b"```text\n[x](keys.json)\n```\n`[x](keys.json)`\n")
        for probe, label in ((_BAD_SOURCES, "reject parent and absolute source paths"),
                             (_LINKS, "keep fragments and leave code examples alone"),
                             (_FULL_GUIDE, "the in-src full guide still matches its HTML")):
            code, out = run_build_check(src, extra=probe)
            report(code == 0, label, out)


def check_links(report, files):
    for name in guide_names():
        path = Path(SRC).parent / f"crew-{name}.html"
        if not path.is_file():
            report(False, f"missing {path.name}")
            continue
        hrefs = re.findall(r'href="([^"]*)"', path.read_bytes().decode("utf-8"))
        relative = [h for h in hrefs if not h.startswith(("http:", "https:", "mailto:", "#"))]
        report(not relative, f"{path.name} has no relative links", repr(relative))
        targets = {h.removeprefix(BLOB_URL).partition("#")[0]
                   for h in hrefs if h.startswith(BLOB_URL)}
        report(targets <= files, f"{path.name} links to tracked files on main",
               repr(targets - files))
        if name == "configuration-guide":
            report("plugin/crew/CONFIG.md" in targets,
                   "Configuration Guide links to CONFIG.md", repr(targets))


def table_problems(html):
    """Tables too wide for a printed page, and key tables (first header
    `Setting`) with a column that has no width."""
    found = []
    for number, head in enumerate(re.findall(r"<thead>(.*?)</thead>", html, re.S), 1):
        cells = re.findall(r"<th\b([^>]*)>([^<]*)", head)
        if len(cells) > 4:
            found.append(f"table {number}: {len(cells)} columns")
        if cells and cells[0][1] == "Setting" and not all("width=" in c[0] for c in cells):
            found.append(f"table {number}: a column has no width")
    return found


def cell_runs(cell):
    """Accumulate widths across code spans until whitespace, a hyphen or <br>."""
    width, run = 0.0, ""
    for index, part in enumerate(re.split(r"</?code\b[^>]*>", cell)):
        unit = 9.5 * 0.6 if index % 2 else 10.5 * 0.55
        part = re.sub(r"<br\b[^>]*>", " ", part)
        text = unescape(re.sub(r"<[^>]+>", "", part))
        for piece in re.findall(r"\s+|[^\s-]+|-", text):
            if not piece.isspace():
                width += len(piece) * unit
                run += piece
            if piece.isspace() or piece == "-":
                yield width, run
                width, run = 0.0, ""
    yield width, run


def table_widths(html):
    """Yield minimum width in points and the widest run in each column."""
    for table in re.findall(r"<table\b[^>]*>(.*?)</table>", html, re.S):
        columns = []
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S):
            cells = re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", row, re.S)
            for index, cell in enumerate(cells):
                if index == len(columns):
                    columns.append((0, ""))
                columns[index] = max(columns[index], *cell_runs(cell))
        yield sum(width + 15 for width, _ in columns), [run for _, run in columns]


def width_problems(html):
    return [f"table {number} needs {width:.1f}pt (longest runs: {runs})"
            for number, (width, runs) in enumerate(table_widths(html), 1)
            if width > 480]


def check_tables(report):
    def table(*cells):
        return f"<table><thead><tr>{''.join(cells)}</tr></thead></table>"
    sized, plain = '<th width="32%">Setting</th>', "<th>Summary</th>"
    report(table_problems(table(*[plain] * 5)), "must-block: a five-column table")
    report(table_problems(table(sized, plain)), "must-block: a key table column with no width")
    report(not table_problems(table(*[plain] * 4)), "must-allow: a four-column table")
    report(not table_problems(table(sized, sized)), "must-allow: a key table with every width")
    name = "crew-configuration-reference.html"
    found = table_problems((Path(SRC).parent / name).read_bytes().decode("utf-8"))
    report(not found, f"{name} tables fit a page", "; ".join(found))

    word = "x" * 40
    wide = f"<table><tr><th>{word}</th><th>B</th></tr><tr><td>A</td><td>{word}</td></tr></table>"
    expected = f"table 2 needs 492.0pt (longest runs: {[word, word]})"
    report(width_problems(table(plain) + wide) == [expected],
           "must-block: widest runs in different rows together exceed 480pt")
    joined = f"<b>{word}</b><code>{word}</code>{word}"
    report(width_problems(table(f"<th>{joined}</th>")),
           "must-block: a run continues across code boundaries")
    split = f"{word}-{word} <code>{word}</code><br>{word}"
    report(not width_problems(table(f"<th>{split}</th>")),
           "must-allow: breaks after hyphens, at spaces and at line breaks")
    report(not width_problems(table(f"<th><code>{'&amp;' * 81}</code></th>")),
           "must-allow: 81 decoded code characters fit")
    report(width_problems(table(f"<th>{'x' * 81}</th>")),
           "must-block: 81 ordinary characters overflow")
    for guide in guide_names():
        path = Path(SRC).parent / f"crew-{guide}.html"
        if path.name != name:
            found = width_problems(path.read_bytes().decode("utf-8"))
            report(not found, f"{path.name} tables fit 480pt", "; ".join(found))


def check_release_guides(report, files):
    binaries = sorted(path for path in files
                      if re.fullmatch(r"docs/guides/crew/crew-[^/]*\.(docx|pdf)", path))
    report(not binaries, "crew guide DOCX and PDF files are untracked", ", ".join(binaries))

    workflow = Path(REPO) / ".github/workflows/publish-guides.yml"
    if not workflow.is_file():
        report(False, f"missing {workflow.name}")
        return
    lines = [line.strip().removeprefix("run: ") for line in
             workflow.read_bytes().decode("utf-8").split("\n")]
    report("python3 docs/guides/crew/src/build.py" in lines, "release workflow builds guides")
    report(any(line.startswith("gh release upload ") for line in lines),
           "release workflow uploads guides")


def main():
    failures = []

    def report(ok, label, detail=""):
        print(f"  {'ok  ' if ok else 'FAIL'} {label}")
        if not ok:
            failures.append(f"{label}: {detail}")

    files = tracked()
    coming = coming_tickets()
    with open(GUIDE, encoding="utf-8") as fh:
        guide = fh.read()

    found = problems(guide, files, coming)
    report(not found, "guide.md passes every rule", "; ".join(found))
    for heading in ("## What crew is", "## Install and update", "## Init and migrate",
                    "## The lifecycle", "## Review, the ledger and acceptance",
                    "## Refresh artifacts", "## The guards", "## Autopilot today",
                    "## Trackers", "## Multi-session work", "## Windows",
                    "## Troubleshooting", "## What is coming", "## Where the settings are"):
        report(heading in guide, f"guide.md has '{heading}'")

    base = "# Guide\n\n## What is coming\n\n| Ticket | What |\n|---|---|\n| T-0011 | x |\n"
    blocks = [
        ("a missing path", base + "\nSee `plugin/crew/commands/nosuch.md`.\n"),
        ("/crew:nosuch", base + "\nRun /crew:nosuch now.\n"),
        ("an orphan ticket id", base + "\nThis arrives with T-9998.\n"),
        ("a key count", base + "\ncrew has 129 keys.\n"),
        ("a missing directory", base + "\nLook in `docs/guides/nosuch/`.\n"),
        ("questions tied to allowCliApproval (Both)", base
         + "\n## Autopilot today\n\nPlan approval and open questions stop too, unless\n"
           "`autopilot.approval` and `autopilot.questions` allow otherwise. Both also need\n"
           "`scope.allowCliApproval: true`. Autopilot never merges.\n"),
        ("an orphan CLDDEV ticket id", base + "\nThis arrives with CLDDEV-99998.\n"),
        ("/crew:nosuch naming an orphan CLDDEV ticket", base
         + "\nRun /crew:nosuch (CLDDEV-99998).\n"),
        ("a Claude Code path that is not runtime", base + "\nSee `.claude/nosuch/`.\n"),
        ("questions tied to allowCliApproval (named)", base
         + "\n## Autopilot today\n\nPlan approval and open questions also need\n"
           "`scope.allowCliApproval: true`.\n"),
    ]
    for label, text in blocks:
        got = problems(text, files, set())
        report(bool(got), f"must-block: {label}", "no problem reported")
    allows = [
        ("/crew:help (T-0011)", base + "\n`/crew:help` (T-0011) lists commands.\n"),
        ("a path in a text fence", base + "\n```text\n`plugin/crew/nosuch.md`\n```\n"),
        ("a real path and command", base + "\n`plugin/crew/CONFIG.md` and /crew:review.\n"),
        ("a runtime path", base + "\nIt writes `.crew/config.json` and `.work/tickets/`.\n"),
        ("a placeholder path", base + "\nUnder `.crew/codemap/<subsystem>.md`.\n"),
        ("Claude Code's agent worktrees", base + "\nThey stay under `.claude/worktrees/`.\n"),
        ("/crew:nosuch (CLDDEV-171) in the What is coming table",
         base + "| CLDDEV-171 | y |\n\n`/crew:nosuch` (CLDDEV-171) is not landed.\n"),
        ("a ticket in COMING", base + "\nShipping arrives with T-0011.\n"),
        ("allowCliApproval for plan approval only", base
         + "\n## Autopilot today\n\nPlan approval also needs\n"
           "`scope.allowCliApproval: true`; an open question does not. Autopilot never.\n"),
    ]
    for label, text in allows:
        got = problems(text, files, coming)
        report(not got, f"must-allow: {label}", "; ".join(got))

    code, out = run_build_check(SRC)
    report(code == 0, "build.py --check exits 0 on the tree", f"exit {code}: {out}")
    check_sources(report)
    check_links(report, files)
    check_tables(report)
    check_release_guides(report, files)
    # C-0006: built guides carry no version in their names.
    guides_dir = os.path.dirname(SRC)
    for name in guide_names():
        html = f"crew-{name}.html"
        report(os.path.isfile(os.path.join(guides_dir, html)), f"{html} is present")
    versioned = sorted(f for f in os.listdir(guides_dir)
                       if re.match(r"crew-\d+\.\d+-", f))
    report(not versioned, "no versioned crew-<major>.<minor>-* guide file remains",
           ", ".join(versioned))
    with tempfile.TemporaryDirectory() as tmp:
        src = copy_guides(tmp)
        path = os.path.join(src, "guide.md")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text.replace("crew is a workflow", "crew is a workfloW", 1))
        code, out = run_build_check(src)
        report(code == 1 and "crew-guide.html" in out,
               "build.py --check exits 1 naming a changed guide", f"exit {code}: {out}")
    code, out = run_build_check(SRC, extra=_HIDE_MARKDOWN)
    report(code == 2 and "DID NOT RUN" in out,
           "build.py --check exits 2 when markdown cannot be imported", f"exit {code}: {out}")

    # Owner rule 2026-11-10: LibreOffice runs on Linux only. convert_for_os must
    # reach soffice on linux and never on win32/darwin.
    code, out = run_build_check(SRC, extra=_OS_GATE)
    report(code == 0 and "OS-GATE-OK" in out,
           "build.py convert_for_os runs soffice on linux only", f"exit {code}: {out}")

    if failures:
        print("\ncrew-guide suite FAILED:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("crew-guide suite: all cases passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
