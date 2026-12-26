"""Read-only CLAUDE.md audit. The shell supplies both native and display paths.

Keep file contents as bytes. Only LF separates records, tr folds ASCII only,
and awk sees the original input even when grep classified it as binary.
"""
import errno
import os
from pathlib import Path
import re
import signal
import sys


# All the old case patterns end in '*', including the multi-word prefixes.
# The order here also defines the order of the report.
_SECTIONS = {
    b"commands": (
        (b"commands", b"build", b"running", b"how to run"),
        b"## Commands - build, test, verify, regression, promote"),
    b"where-things-are": (
        (b"where", b"layout", b"structure", b"code map"),
        b"## Where things are - entrypoints, logic, DO NOT TOUCH"),
    b"scope": (
        (b"scope", b"discipline"),
        b"## Scope discipline - fix the ticket, not what you notice nearby"),
    b"stop-and-ask": (
        (b"stop", b"ask", b"escalat"),
        b"## Stop and ask - the conditions that should halt work"),
    b"promotion": (
        (b"promotion", b"production", b"deploy", b"release", b"environments"),
        b"## Promotion: development -> qa -> production - smoke, regression, verify"),
    b"documentation": (
        (b"documentation", b"docs", b"doc format"),
        b"## Documentation - HTML/PDF/DOCX for humans, Markdown for the repo, all under docs/"),
    b"reporting": (
        (b"reporting", b"output", b"communicat"),
        b"## Reporting - errors verbatim, say what you did NOT verify"),
    b"memory": (
        (b"memory", b"context", b"notes"),
        b"## Memory - where the code map and runbooks live"),
}


def canon(heading):
    """Map a normalized heading to its concern, preserving unknown headings."""
    for key, (prefixes, _) in _SECTIONS.items():
        if heading.startswith(prefixes):
            return key
    return b"other:" + heading


def label(key):
    """The full heading to suggest for a missing section."""
    return _SECTIONS[key][1]


_FENCE = re.compile(rb"[ \t]*(?:`{3,}|~{3,})[^`]*")
_TICKS = re.compile(rb"`+")
_TOKEN = re.compile(rb"<[^<>]+>")


def _visible(line):
    # Runs of backticks delimit spans. An unmatched last delimiter leaves
    # the following text visible. Keep separators so words cannot run together.
    pieces = _TICKS.split(line)
    for i in range(1, len(pieces) - 1, 2):
        span = pieces[i].strip(b" \t")
        pieces[i] = span if _TOKEN.fullmatch(span) else b""
    return b"`".join(pieces)


def _fenced(line):
    token = line.strip(b" \t")
    return token if _TOKEN.fullmatch(token) else b""


def _tokens(template):
    tokens = set()
    inside = False
    for line in template.split(b"\n"):
        if _FENCE.fullmatch(line):
            inside = not inside
            continue
        line = line.removesuffix(b"\r")
        text = _fenced(line) if inside else _visible(line)
        tokens.update(t for t in _TOKEN.findall(text) if not t.startswith(b"<!"))
    return tokens


def _count_blanks(data, tokens):
    inside = False
    count = pending = 0
    for line in data.split(b"\n"):
        if _FENCE.fullmatch(line):
            inside = not inside
            pending = 0
            continue
        line = line.removesuffix(b"\r")
        if inside and _fenced(line) in tokens:
            count += 1
            continue
        visible = _visible(line)
        if any(token in visible for token in tokens):
            # Only an unclosed fence lets ordinary prose inside it count.
            if inside:
                pending += 1
            else:
                count += 1
    return count + pending


def _placeholder_report(data, target, template, display):
    unknown = b"  Placeholder check NOT RUN: "
    if not os.access(template, os.R_OK):
        return unknown + b"cannot read the template at " + display
    # Preserve the legacy failure message for a scan that failed despite
    # a readable template. A failed read must never give a clean count.
    if data is None or not template.is_file():
        return unknown + b"awk failed on " + target
    try:
        source = template.read_bytes()
    except OSError:
        return unknown + b"awk failed on " + target
    tokens = _tokens(source)
    if not tokens:
        return unknown + b"the template at " + display + b" has no placeholders to look for"
    count = _count_blanks(data, tokens)
    if count:
        return b"  %d line(s) still contain template placeholders." % count
    return None


def _headings(records, target, binary, utf8, notice_stdout):
    # GNU grep -E '^## ' suppresses binary matches. An encoding error
    # matters only on a selected line, whereas a NUL affects the input.
    bad_match = False
    for line in records:
        if not line.startswith(b"## "):
            continue
        if binary:
            bad_match = True
            break
        if utf8 and not line.isascii():
            try:
                line.decode(encoding="utf-8", errors="strict")
            except UnicodeDecodeError:
                bad_match = True
                continue
        heading = line[3:].lower().rstrip()
        if os.name == "nt":
            # Git Bash command substitution drops even mid-line CRs.
            heading = heading.replace(b"\r", b"")
        if heading:
            yield heading
    if bad_match:
        # The launcher measured where this host's grep sends the notice.
        # On stdout (before 3.5) it went through sed and tr, becoming an
        # extra heading.
        if notice_stdout:
            yield b"binary file " + target.lower() + b" matches"
        else:
            sys.stderr.buffer.write(b"grep: " + target + b": binary file matches\n")


def _sections(headings):
    have = set()
    extras = []
    for heading in headings:
        key = canon(heading)
        if key.startswith(b"other:"):
            extras.append(b"  extra    ## " + heading)
        else:
            have.add(key)
    lines = []
    for key in _SECTIONS:
        if key in have:
            lines.append(b"  present  " + label(key).partition(b" - ")[0])
        else:
            lines.append(b"  MISSING  " + label(key))
    return lines + extras, len(_SECTIONS) - len(have)


def audit(path, target, display, entry, integer_error, *, utf8, is_file, notice_stdout):
    """Return the exit status and report bytes, preserving the original path spelling."""
    if not is_file:
        return 1, (b"MISSING " + target +
                   b"\n  No CLAUDE.md in this repo. Create one from the template:\n    "
                   + display + b"\n")
    try:
        data = path.read_bytes()
    except OSError as exc:
        # Both greps diagnosed the failed open, then the budget comparison
        # on line 93 of the original entry received an empty count.
        sys.stderr.buffer.write((b"grep: " + target + b": " + os.fsencode(exc.strerror) + b"\n") * 2)
        sys.stderr.buffer.write(entry + b": line 93: [: : " + integer_error + b"\n")
        data = None

    content = data or b""
    # grep -cv keeps counting non-blank records, treating NUL as a separator.
    records = content.replace(b"\0", b"\n").split(b"\n")
    sections, missing = _sections(
        _headings(records, target, b"\0" in content, utf8, notice_stdout))
    lines = [b"CLAUDE.md audit: " + target, b"", b"Sections the template expects:", *sections]
    length = sum(bool(line.strip()) for line in records)
    shown = b"%d" % length if data is not None else b""
    lines.extend([b"", b"Length: %s non-blank lines (target 40, hard ceiling 60)" % shown])
    if length > 60:
        lines.append(b"  OVER BUDGET. This file loads into every subagent on every delegation.")

    template = Path(__file__).parent.parent / "repo-claude-template.md"
    report = _placeholder_report(data, target, template, display)
    if report:
        lines.append(report)
    lines.append(b"")
    if missing:
        lines.extend([
            b"RESULT: %d section(s) missing." % missing, b"",
            b"Add them by appending to the existing file - never regenerate it. The",
            b"repo's own sections are the valuable part; the template only supplies",
            b"the headings the repo has not thought about yet. Ask the user to fill",
            b"each one in; do not guess a repo's deploy path or its landmines.",
        ])
    else:
        lines.append(b"RESULT: all template sections present.")
    return 0, b"\n".join(lines) + b"\n"


def _write_report(output, pipe_ignored):
    # A closed fd 1 can leave sys.stdout unset. Bypass buffering so write
    # failures are handled here before interpreter shutdown.
    remaining = memoryview(output)
    while remaining:
        try:
            written = os.write(1, remaining)
        except OSError as exc:
            if exc.errno == errno.EBADF or pipe_ignored:
                print(f"claude-md-audit: cannot write the report: {exc.strerror}", file=sys.stderr)
                return
            sigpipe = getattr(signal, "SIGPIPE", None)
            if sigpipe is not None:
                signal.signal(sigpipe, signal.SIG_DFL)
                signal.raise_signal(sigpipe)
            raise SystemExit(141) from None
        remaining = remaining[written:]


def main(argv):
    (path, target, display, entry, integer_error, utf8, is_file, pipe_ignored,
     notice_stdout) = argv
    status, output = audit(Path(path), os.fsencode(target), os.fsencode(display),
                           os.fsencode(entry), os.fsencode(integer_error),
                           utf8=utf8 == "1", is_file=is_file == "1",
                           notice_stdout=notice_stdout == "1")
    _write_report(output, pipe_ignored == "1")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
