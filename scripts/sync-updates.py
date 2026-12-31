#!/usr/bin/env python3
"""Regenerate the generated blocks in the README files.

Two kinds of block, one script, one ``--check``.

**The root README's "What's new".** ``CHANGELOG.md`` is the history. The root
``README.md`` shows only its newest two entries, one line each, between
``<!-- BEGIN CHANGELOG.md -->`` markers, then a link to the full changelog. A
line is the entry's heading -- ``<subject> <version>: <title>``, with a trailing
ticket reference dropped -- and one sentence: the entry's ``**Summary.**``
bullet when it has one, else the first sentence of its first bullet, else
nothing. Generated so it cannot go stale: the root README used to carry the
three UPDATE.md mirrors below, about 500 lines that sat on crew 0.17.0 while
crew shipped 1.0.344 (L-1518).

**The component READMEs' "What's new".**

Each component directory -- ``plugin/``, ``skills/``, ``mcp-servers/`` -- owns an
``UPDATE.md`` listing what is newly possible there, newest first. That file is the
single source. Everything above its first ``## `` heading is preamble and stays
local to it; the sections below are mirrored into the directory's own
``README.md`` (not the root one, since L-1518), between markers named after the
source path:

    <!-- BEGIN plugin/UPDATE.md -->
    <!-- END plugin/UPDATE.md -->

which is the same convention the existing ``README.md`` mirror blocks use.

Two rules fall out of mirroring one text into a README that is not its
directory's own file, and they stay although each source now has one host:

* **Headings are demoted one level.** A mirrored section always sits underneath a
  heading its host README supplies, so a source ``##`` renders as ``###``.
* **The mirrored sections carry no relative links.** ``../CHANGELOG.md`` is
  correct in at most one host depth, and a second host can come back. Keep links in the preamble, which is
  never mirrored, and write paths in the sections as inline code.

**The generated crew files (CLDDEV-217, CLDDEV-212).** More files are derived from the
tree and fail CI when left behind, and neither README rule above regenerates
them: crew's opt-in inventory, which moves whenever a PR adds a sabotage
mutation, crew's version-stamped standards exports, which move on every
crew version bump, and the ``.claude/rules`` files, which follow the code map
in ``.crew/codemap/``. The lander's regenerate step ran only this script, so both
reached CI stale (``test_inventory_matches_what_the_tree_generates`` and
"standards export STALE"), as did the rules. This script now runs their own generators too, so
one command after a bump or a ``scope_guard`` change leaves nothing stale. Each
generator keeps its own logic; this script only runs its ``--check`` and, when
that says stale, its write mode, then checks again.

**The landing's changelog entry (CLDDEV-161).** ``--assemble`` turns the
``changelog.d/<TICKET>.md`` fragments of the lanes being landed into one ``###``
entry per plugin under ``## [Unreleased]``, a ``####`` part per fragment part,
deletes the fragments, then does everything a plain run does. Run it in the
landing commit, after the new version is set in ``marketplace.json``. With no
fragment it is a plain run. It refuses, writing nothing, when a fragment is
malformed or when the plugin's current version already has a changelog line,
which means the new version was not set yet. ``check-changelog.py`` owns the
fragment format; this script loads it rather than restating it.

Run with no arguments to rewrite every block and regenerate every stale
generated file. Run with ``--check`` to verify all of it is current -- it writes
nothing, prints what is stale, and exits 1. Neither touches a fragment.

Exit codes: 0 everything current (or written), 1 something is stale under
``--check``, 2 a structural problem the script will not paper over (including a
generator that is missing, or still stale after its own write).
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import NoReturn

ROOT = Path(__file__).resolve().parents[1]

# Component directory -> the READMEs its UPDATE.md is mirrored into. The root
# README.md is not one: it shows the changelog's newest entries instead (L-1518).
SOURCES = {
    "plugin": ("plugin/README.md",),
    "skills": ("skills/README.md",),
    "mcp-servers": ("mcp-servers/README.md",),
}

# Generated files whose own generator owns the content (CLDDEV-217): a label for
# the messages, the generator's argv after the interpreter (run from ROOT), and
# the extra arguments for its check and write modes, and its stale marker.
#
# Each generator's --check exits 0 when current and 1 when stale -- but Python
# also exits 1 on an uncaught exception, so the exit code alone cannot tell
# "stale" from "crashed". The stale marker is each generator's own contract for
# a clean stale report: optin_inventory.py --check prints nothing at all (None:
# stderr must be empty), crew_standards.py export --check writes lines starting
# "standards export STALE" to stderr, and crew_instructions.py rules --check
# names each drifted file on stdout (a tuple: stderr empty and a stdout line
# starting with one of these). A check is stale only when it exits 1,
# its stderr carries no traceback, and the marker holds; anything else non-zero
# is a crashed generator, which is structural (exit 2), never "stale".
GENERATORS = (
    ("plugin/crew/tests/data/optin_inventory.json",
     ("plugin/crew/tests/optin_inventory.py",), ("--check",), ("--write",), None),
    ("crew standards exports",
     ("plugin/crew/hooks/scripts/crew_standards.py", "export"),
     ("--check", "--root", "."), ("--write", "--root", "."), "standards export STALE"),
    (".claude/rules files",
     ("plugin/crew/hooks/scripts/crew_instructions.py", "rules"),
     ("--check", "--root", "."), ("--root", "."),
     ("stale: ", "missing: ", "orphan: ", "hand-written file blocks generated output: ")),
)
TRACEBACK = "Traceback (most recent call last):"

CHANGELOG = "CHANGELOG.md"
WHATS_NEW_HOST = "README.md"
WHATS_NEW_COUNT = 2
# One line per entry, so a fallback first sentence is cut to this many characters.
SENTENCE_LIMIT = 240

# Every "### " heading under a release is an entry; the Keep-a-Changelog kind
# word is optional, so a heading in any other shape still renders rather than
# being skipped in silence. "#### " headings are a batch entry's parts.
KIND = r"(?:(?:Added|Changed|Fixed|Removed|Deprecated|Security)\b\s*(?:[\u2014\u2013-]\s*)?)?"
ENTRY_HEADING = re.compile(r"^### " + KIND + r"(.*)$")
PART_HEADING = re.compile(r"^#### " + KIND + r"(.*)$")
# "crew 1.0.345 — batch 5: T-0052, T-0057" (any dash, or none): the subject is
# what precedes the dash or the colon, without a trailing "batch <n>".
BATCH_SUBJECT = re.compile(r"^(.*?)(?:\s+[\u2014\u2013-]\s+|:\s|$)")
BATCH_WORD = re.compile(r"\bbatch\s+\d+\b", re.IGNORECASE)
BATCH_NUMBER = re.compile(r"\s+batch\s+\d+\s*$", re.IGNORECASE)
# A trailing "(T-0037, PR A)" or "(L-1518)": a ticket reference means nothing to
# a reader deciding whether to update.
TICKET_SUFFIX = re.compile(r"\s*\([^()]*\b[A-Z]+-\d+\b[^()]*\)\s*$")
BULLET_LABEL = re.compile(r"^\*\*([^*]+?)\*\*\s*")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write(path: Path, text: str) -> None:
    # newline="\n" so a run on Windows does not rewrite the whole file to CRLF.
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def sections(source: Path) -> str:
    """Return the mirrored part of an UPDATE.md: its first ``## `` heading onward."""
    lines = read(source).splitlines()
    for index, line in enumerate(lines):
        if line.startswith("## "):
            return "\n".join(lines[index:]).strip()
    fail(f"{source.relative_to(ROOT)} has no '## ' heading, so there is nothing to mirror")


def check_links(text: str, source: str) -> None:
    """Reject relative Markdown links in the mirrored body.

    A mirrored section is spliced into two READMEs at different directory
    depths, so any relative target is wrong in at least one of them:
    ``../CHANGELOG.md`` resolves from ``plugin/README.md`` and 404s from the
    root, and ``skills/foo`` does the reverse. The module docstring has always
    stated this rule; nothing enforced it, and the first UPDATE.md written
    against it shipped a ``../.claude-plugin/marketplace.json`` link that had to
    be caught by eye. A rule the generator states and does not check is worse
    than no rule, because it reads as guaranteed.

    Absolute URLs and pure ``#anchor`` targets are fine -- they mean the same
    thing from any depth. Keep relative links in the preamble above the first
    ``## `` heading, which is never mirrored.
    """
    offenders = []
    for label, target in re.findall(r"\[([^\]]*)\]\(([^)]+)\)", text):
        href = target.split()[0].strip("<>")
        if href.startswith(("http://", "https://", "mailto:", "#")):
            continue
        offenders.append(f"[{label}]({href})")
    if offenders:
        fail(
            f"{source} has relative link(s) in a mirrored section: "
            + ", ".join(offenders)
            + " -- a relative target cannot resolve from both the component "
            "README and the root README. Move the link above the first '## ' "
            "heading, or write the path as inline code."
        )


def demote(text: str) -> str:
    """Drop every heading one level, leaving fenced code untouched."""
    out = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and line.startswith("#"):
            line = "#" + line
        out.append(line)
    return "\n".join(out)


def splice(text: str, marker: str, body: str, where: str) -> str:
    """Replace the content between a BEGIN/END marker pair.

    A second pair for the same marker is a structural error, not a second
    mirror. ``find`` returns the FIRST of each, so a duplicate pair below the
    first is never rewritten, never compared, and never reported -- and because
    the first block does update correctly, the run prints "already current" and
    ``--check`` exits 0. That is how ``skills/README.md`` came to carry a second
    block still announcing 25 skills while its source said 34, through CI, for
    four days. Refuse instead: one source, one block per README.
    """
    begin = f"<!-- BEGIN {marker} -->"
    end = f"<!-- END {marker} -->"
    if text.count(begin) > 1 or text.count(end) > 1:
        fail(
            f"{where} has {text.count(begin)} {begin} and {text.count(end)} {end} "
            "markers -- only the first pair would be rewritten and the rest would "
            "silently keep stale content. Delete the duplicate block; the "
            "surviving one is regenerated from the source."
        )
    start = text.find(begin)
    stop = text.find(end)
    if start == -1 or stop == -1:
        fail(f"{where} is missing the {begin} / {end} marker pair -- add it first")
    if stop < start:
        fail(f"{where} has {end} before {begin}")
    return text[: start + len(begin)] + f"\n\n{body}\n\n" + text[stop:]


def changelog_entries(
    text: str, limit: int = WHATS_NEW_COUNT
) -> list[tuple[str, list[str], list[str]]]:
    """Return the newest ``limit`` entries as (heading text, bullet texts, part titles).

    An entry is any ``###`` heading below a ``## [`` release heading. Its bullets
    are the top-level ``- `` items up to the next heading, each with its
    continuation lines joined by spaces. Its parts are the titles of the ``####``
    headings under it (a batch PR's per-ticket entries). Fenced code is skipped
    so a ``###`` inside an example is not an entry.
    """
    entries: list[tuple[str, list[str], list[str]]] = []
    parts: list[str] | None = None
    in_release = False
    fenced = False
    current: list[str] | None = None
    joining = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        if line.startswith("## "):
            in_release = line.startswith("## [")
            current = parts = None
            continue
        if line.startswith("#"):
            current = None
            if line.startswith("#####"):
                # Deeper than a part: belongs to the part above, ends nothing.
                continue
            part = PART_HEADING.match(line) if in_release else None
            if part and parts is not None:
                title = part.group(1).strip() or line[5:].strip()
                if title:
                    parts.append(title)
                continue
            match = ENTRY_HEADING.match(line) if in_release else None
            parts = None
            if match:
                if len(entries) == limit:
                    break
                current, parts = [], []
                entries.append((match.group(1).strip() or line[4:].strip(), current, parts))
            continue
        if current is None:
            continue
        if line.startswith("- "):
            current.append(line[2:].strip())
            joining = True
        elif not line.strip() or line.lstrip().startswith(("- ", "* ")):
            # A blank line or a nested list ends the bullet's lead sentence.
            joining = False
        elif current and joining and line.startswith("  "):
            current[-1] += " " + line.strip()
    return entries


def first_sentence(text: str) -> str:
    """Return ``text`` up to its first full stop outside inline code."""
    in_code = False
    for index, char in enumerate(text):
        if char == "`":
            in_code = not in_code
        elif char in ".!?" and not in_code:
            after = text[index + 1 : index + 2]
            if after in ("", " ") and not text[: index + 1].endswith(("e.g.", "i.e.", "etc.")):
                return text[: index + 1]
    return text


def shorten(text: str, limit: int = SENTENCE_LIMIT) -> str:
    """Cut ``text`` to ``limit`` characters at a space outside inline code."""
    if len(text) <= limit:
        return text
    cut = -1
    in_code = False
    for index, char in enumerate(text[:limit]):
        if char == "`":
            in_code = not in_code
        elif char == " " and not in_code:
            cut = index
    return (text[:cut] if cut > 0 else text[:limit]).rstrip(" ,;:") + " ..."


def summary_bullet(bullets: list[str]) -> str:
    """The text of a ``**Summary.**`` bullet, or "" when there is none."""
    for bullet in bullets:
        label = BULLET_LABEL.match(bullet)
        if label and label.group(1).strip().rstrip(".").lower() == "summary":
            return bullet[label.end() :].strip()
    return ""


def summary(bullets: list[str]) -> str:
    """One plain sentence for a reader: a ``**Summary.**`` bullet, else the first bullet's."""
    own = summary_bullet(bullets)
    if own:
        return own
    if not bullets:
        return ""
    first = BULLET_LABEL.sub("", bullets[0], count=1).strip()
    return shorten(first_sentence(first))


def part_title(heading: str) -> str:
    """A batch part's title without its ticket reference or its ``subject:`` prefix."""
    subject, _, title = TICKET_SUFFIX.sub("", heading).partition(": ")
    return (title or subject).strip().rstrip(".")


def entry_line(heading: str, bullets: list[str], parts: list[str] | None = None) -> str:
    """``- **<subject> <version>**: <Title>. <sentence>`` -- one line per entry.

    A batch entry (``####`` parts, and either no bullets of its own or
    "batch <n>" in its heading) shows its ``**Summary.**`` bullet if it has one,
    else its parts' titles: ``- **crew 1.0.345**: <part>; <part>.``
    """
    if parts and (not bullets or BATCH_WORD.search(heading)):
        subject = BATCH_SUBJECT.match(heading).group(1)
        subject = BATCH_NUMBER.sub("", subject).replace("`", "").strip()
        own = summary_bullet(bullets)
        listed = own or shorten("; ".join(part_title(part) for part in parts))
        listed = listed[:1].upper() + listed[1:]
        if not listed.endswith((".", "!", "?")):
            listed += "."
        return f"- **{subject}**: {listed}" if subject else f"- {listed}"
    subject, _, title = TICKET_SUFFIX.sub("", heading).partition(": ")
    if not title:
        subject, title = "", subject
    subject = subject.replace("`", "")
    title = title.strip().rstrip(".")
    title = title[:1].upper() + title[1:]
    line = f"- **{subject.strip()}**: {title}." if subject.strip() else f"- {title}."
    sentence = summary(bullets)
    return f"{line} {sentence}" if sentence else line


def render_whats_new(changelog: str) -> str:
    """The root README's "What's new" block body, from the newest changelog entries."""
    entries = changelog_entries(changelog)
    if not entries:
        fail(f"{CHANGELOG} has no '###' entry under a '## [' heading")
    lines = [entry_line(heading, bullets, parts) for heading, bullets, parts in entries]
    return "\n".join(lines) + f"\n\nFull history: [{CHANGELOG}]({CHANGELOG})."


def run_generator(argv: tuple[str, ...], mode: tuple[str, ...]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *argv, *mode], cwd=ROOT, capture_output=True,
                          text=True, check=False)


def generator_output(result: subprocess.CompletedProcess) -> str:
    return "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())


def is_stale_report(result: subprocess.CompletedProcess,
                    marker: str | tuple[str, ...] | None) -> bool:
    """True when a non-zero check is the generator's clean "stale" report (see GENERATORS)."""
    if result.returncode != 1 or TRACEBACK in result.stderr:
        return False
    if isinstance(marker, str):
        return marker in result.stderr
    if result.stderr.strip():
        return False
    return marker is None or any(line.startswith(marker) for line in result.stdout.splitlines())


def generated(check: bool) -> list[str]:
    """Check, and unless ``check`` regenerate, every file in GENERATORS.

    Returns the labels still stale (``check`` only) and prints what it wrote.
    A missing generator is structural, never skipped: skipping would report a
    file "current" that nothing looked at. A check that crashed rather than
    reported stale is structural in both modes, and so is a write that leaves
    the file stale, so a broken generator is never mistaken for one that only
    had work to do.
    """
    stale = []
    for label, argv, check_args, write_args, marker in GENERATORS:
        script = ROOT / argv[0]
        if not script.is_file():
            fail(f"{argv[0]} does not exist, so {label} cannot be checked")
        result = run_generator(argv, check_args)
        if result.returncode == 0:
            continue
        if not is_stale_report(result, marker):
            fail(f"{' '.join(argv + check_args)} crashed (exit {result.returncode}) instead of "
                 f"reporting {label} current or stale:\n" + generator_output(result))
        if check:
            print(f"sync-updates: {label} is stale -- run scripts/sync-updates.py")
            detail = generator_output(result)
            if detail:
                print(detail)
            stale.append(label)
            continue
        wrote = run_generator(argv, write_args)
        again = run_generator(argv, check_args)
        if wrote.returncode != 0 or again.returncode != 0:
            fail(f"{label} is still stale after {' '.join(argv + write_args)} "
                 f"(write exit {wrote.returncode}, check exit {again.returncode}):\n"
                 + (generator_output(wrote) or generator_output(again)))
        print(f"sync-updates: wrote {label}")
    return stale


def changelog_rules() -> ModuleType:
    """scripts/check-changelog.py as a module: it owns the fragment format."""
    path = ROOT / "scripts" / "check-changelog.py"
    if not path.is_file():
        fail(f"{path.relative_to(ROOT)} does not exist, so no fragment can be read")
    spec = importlib.util.spec_from_file_location("check_changelog", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def insert_entries(text: str, entries: str) -> str:
    """Put ``entries`` above the first ``###`` under ``## [Unreleased]``."""
    # Not splitlines(): it also breaks on control bytes such as 0x1D, which the
    # history holds, and joining would rewrite them as newlines.
    lines = text.split("\n")
    fenced = inside = False
    at = None
    for index, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif fenced:
            continue
        elif inside and line.startswith(("## ", "### ")):
            at = index
            break
        elif line.lower().startswith("## [unreleased]"):
            inside = True
    if not inside:
        fail(f"{CHANGELOG} has no '## [Unreleased]' heading to assemble under")
    if at is None:
        return text.rstrip("\n") + f"\n\n{entries}\n"
    # Everything above the insert point stays byte for byte, extra blank lines
    # included; a blank line is added only where there is none.
    before = "\n".join(lines[:at]) + "\n"
    if not before.endswith("\n\n"):
        before += "\n"
    after = "\n".join(lines[at:])
    return f"{before}{entries}\n\n{after}"


def assemble() -> None:
    """Move every changelog.d/ fragment into CHANGELOG.md (see the module docstring)."""
    rules = changelog_rules()
    changelog = ROOT / CHANGELOG
    market = ROOT / rules.MARKETPLACE
    for path in (changelog, market):
        if not path.is_file():
            fail(f"{path.relative_to(ROOT)} does not exist")
    try:
        versions = rules.parse_versions(read(market), "on disk")
        parts, paths, problems = rules.fragments(str(ROOT), versions)
    except rules.Unknown as exc:
        fail(str(exc))
    if problems:
        fail("nothing assembled, malformed fragment(s):\n  " + "\n  ".join(problems))
    if not parts:
        print("sync-updates: no changelog fragments to assemble")
        return
    text = read(changelog)
    entries = []
    for name in sorted({part.name for part in parts}):
        version = versions[name]
        if rules.covered(text, name, version):
            fail(f"nothing assembled: {name} {version} already has a {CHANGELOG} line. Set the new "
                 f"{name} version first, then assemble")
        own = [part for part in parts if part.name == name]
        kinds = {part.kind for part in own}
        kind = kinds.pop() if len(kinds) == 1 else "Changed"
        tickets = ", ".join(dict.fromkeys(part.ticket for part in own))
        blocks = [f"### {kind} - {name} {version} - batch: {tickets}"]
        for part in own:
            named = re.search(rf"(?<![\w-]){re.escape(part.ticket)}(?!\w)", part.title)
            title = part.title if named else f"{part.title} ({part.ticket})"
            blocks.append(f"#### {part.kind} - {name}: {title}")
            if part.body:
                blocks.append(part.body)
        entries.append("\n\n".join(blocks))
    # The changelog is written before any fragment goes, so a failure loses no note.
    write(changelog, insert_entries(text, "\n\n".join(entries)))
    for rel in paths:
        (ROOT / rel).unlink()
    print(f"sync-updates: assembled {len(paths)} fragment(s) into {len(entries)} {CHANGELOG} "
          f"{'entry' if len(entries) == 1 else 'entries'}")


def fail(message: str) -> NoReturn:
    print(f"sync-updates: {message}", file=sys.stderr)
    raise SystemExit(2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="verify the blocks are current; write nothing and exit 1 if any is stale",
    )
    mode.add_argument(
        "--assemble",
        action="store_true",
        help="landing commit only: move the changelog.d/ fragments into CHANGELOG.md first",
    )
    args = parser.parse_args()
    if args.assemble:
        assemble()

    # One target README can host several blocks, so build each target's text once
    # and splice every source into it before comparing or writing.
    updated: dict[str, str] = {}
    for name, targets in SOURCES.items():
        source = ROOT / name / "UPDATE.md"
        if not source.is_file():
            fail(f"{name}/UPDATE.md does not exist")
        raw = sections(source)
        check_links(raw, f"{name}/UPDATE.md")
        body = demote(raw)
        for target in targets:
            path = ROOT / target
            if not path.is_file():
                fail(f"{target} does not exist")
            current = updated.get(target, read(path))
            updated[target] = splice(current, f"{name}/UPDATE.md", body, target)

    changelog = ROOT / CHANGELOG
    if not changelog.is_file():
        fail(f"{CHANGELOG} does not exist")
    host = ROOT / WHATS_NEW_HOST
    if not host.is_file():
        fail(f"{WHATS_NEW_HOST} does not exist")
    current = updated.get(WHATS_NEW_HOST, read(host))
    updated[WHATS_NEW_HOST] = splice(current, CHANGELOG, render_whats_new(read(changelog)), WHATS_NEW_HOST)

    stale = sorted(target for target, text in updated.items() if text != read(ROOT / target))

    if args.check:
        for target in stale:
            print(f"sync-updates: {target} is stale -- run scripts/sync-updates.py")
        stale_generated = generated(check=True)
        if stale or stale_generated:
            return 1
        print(f"sync-updates: {len(updated)} README files and {len(GENERATORS)} generated "
              "files current")
        return 0

    for target in stale:
        write(ROOT / target, updated[target])
        print(f"sync-updates: wrote {target}")
    if not stale:
        print(f"sync-updates: {len(updated)} README files already current")
    generated(check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
