"""Review evidence, committed with the branch (owner rule, 2026-11-30).

    python3 review_evidence.py show        --ticket <id> --round <n> [--root .]
    python3 review_evidence.py disposition --ticket <id> --round <n> --set "<text>" [--root .]

THE RULE. "Commit all Codex verdicts and results to tickets, where we have
documented evidence and we're not relying on Codex verdicts laying around the
file." Every round `review_run.finish` records (Codex, Kimi, Copilot or the
Claude reviewer) is also written, as one block, to
`docs/tickets/reviews/<ticket>.md` in the reviewed tree, so it is committed
with the branch it judged. The block names the ticket, round, reviewer
(provider, model, family), the reviewed sha (the manifest's head), the base,
the bundle hash, the verdict and counts, every finding line verbatim, and the
disposition. `review_ledger.py --accept/--auto-accept/--reject` rewrite the
disposition line of the round they act on.

WHY IT IS BOOKKEEPING. The record lands in the tree after the bundle was
built, and the next round (or `/crew:done`'s receipt check) rebuilds the
bundle. So `docs/tickets/reviews/*.md` is on
`crew_ticket.CREW_BOOKKEEPING_PATHS`: left out of the bundle, the completion
audit and the gate's changed paths, and refused to Write/Edit (scope_guard
rule 2), so the record is written by this script and never by hand.

JIRA. When the tracker is `jira`, the same block is posted as one comment by
`/crew:review` step 3.10 through `/crew:jira-sync`'s "Posting once" procedure
(event `review-round`, discriminator the round), since Jira is reached only
through MCP and a script cannot post. `jira_line` says which, and an
unreadable tracker config is `COULD NOT TELL`, never "not jira". When the post
fails the file stays the record and the event ledger keeps the post owed.

A failure here never changes the verdict: `finish` prints
`review: evidence NOT written - <why>` and returns the verdict's exit code.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import crew_common  # noqa: E402  pylint: disable=wrong-import-position

REL_DIR = "docs/tickets/reviews"
_TICKET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_DISPOSITION = "- disposition: "
EVENT = "review-round"


class EvidenceError(RuntimeError):
    """The record could not be written or read; the message says why."""


def start_marker(number):
    return f"<!-- crew-review-round: {int(number)} -->"


def end_marker(number):
    return f"<!-- /crew-review-round: {int(number)} -->"


def _ticket(ticket):
    if not isinstance(ticket, str) or not _TICKET_RE.match(ticket) or ".." in ticket:
        raise EvidenceError(f"ticket id {ticket!r} is not a plain id, so no evidence path "
                            "is derived from it")
    return ticket


def _top(root):
    """The worktree's top level: the record belongs to the tree being reviewed."""
    try:
        done = subprocess.run([crew_common.require_tool("git"), "-C", root, "rev-parse",
                               "--show-toplevel"], capture_output=True, text=True, timeout=30,
                              check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise EvidenceError(f"git rev-parse failed: {exc}") from exc
    if done.returncode != 0 or not done.stdout.strip():
        raise EvidenceError(f"{root} is not inside a git worktree: {done.stderr.strip()}")
    return os.path.normpath(done.stdout.strip())


def rel_path(ticket):
    return f"{REL_DIR}/{_ticket(ticket)}.md"


def evidence_path(root, ticket):
    return os.path.join(_top(root), *rel_path(ticket).split("/"))


def _fence(lines):
    """A backtick fence longer than any run inside `lines`, so no finding
    can close it and write lines the parser would read as fields."""
    longest = max((len(m) for line in lines for m in re.findall(r"`+", line)), default=0)
    return "`" * max(3, longest + 1)


def _one(value):
    return " ".join(str(value).split()) if value not in (None, "") else "unknown"


def initial_disposition(review):
    verdict = review.get("verdict")
    if verdict == "CLEAN":
        return "clean - the ledger wrote the receipt"
    if verdict == "FINDINGS":
        return "open - fix and review again, or the owner accepts or rejects (review_ledger.py)"
    return f"incomplete - not a verdict ({_one(review.get('failure_class'))})"


def render(review):
    """One round's block, start marker to end marker, ending in a newline."""
    number = int(review["round"])
    counts = review.get("counts") or {}
    findings = [str(line).replace("\r", " ").replace("\n", " ")
                for line in review.get("findings") or []]
    reasons = [_one(r) for r in review.get("reasons") or []]
    model = review.get("model_launched") or review.get("model")
    lines = [
        start_marker(number),
        f"## Round {number} - {_one(review.get('provider'))} - {_one(review.get('verdict'))}",
        "",
        f"- ticket: {_ticket(review.get('ticket'))}",
        f"- round: {number}",
        f"- reviewer: {_one(review.get('provider'))} / {_one(model)} "
        f"(family {_one(review.get('model_family'))})"
        + (" - SAME-FAMILY, not independent" if review.get("same_family") else ""),
        f"- reviewed sha: {_one(review.get('head'))}",
        f"- base: {_one(review.get('base'))}",
        f"- bundle sha256: {_one(review.get('bundle_sha256'))}",
        f"- verdict: {_one(review.get('verdict'))} ({counts.get('BLOCK', 0)} BLOCK, "
        f"{counts.get('FIX', 0)} FIX, {counts.get('NIT', 0)} NIT)",
        f"- recorded at: {_one(review.get('written_at'))}",
    ]
    lines += [f"- incomplete because: {r}" for r in reasons]
    lines.append(_DISPOSITION + initial_disposition(review))
    lines += ["", "Findings, verbatim:", ""]
    fence = _fence(findings)
    lines += [fence] + (findings or ["(none)"]) + [fence, "", end_marker(number)]
    return "\n".join(lines) + "\n"


def _header(ticket):
    return (f"# Review evidence - {ticket}\n\n"
            "Written by crew's `review_evidence.py` after every review round; the disposition "
            "line is rewritten by `review_ledger.py`. Do not edit by hand.\n\n")


def _read(path):
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise EvidenceError(f"cannot read {path}: {exc}") from exc


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise EvidenceError(f"cannot write {path}: {exc}") from exc


def _span(text, number):
    """(start, end) of round `number`'s block in `text`, or None."""
    start = text.find(start_marker(number))
    if start < 0:
        return None
    end = text.find(end_marker(number), start)
    if end < 0:
        raise EvidenceError(f"round {number}'s block has no end marker; the file was edited")
    end += len(end_marker(number))
    if text[end:end + 1] == "\n":
        end += 1
    return start, end


def write_round(root, review):
    """Write (or replace) the round's block. Returns the repo-relative path."""
    ticket = _ticket(review.get("ticket"))
    path = evidence_path(root, ticket)
    block = render(review)
    text = _read(path)
    if text is None:
        text = _header(ticket) + block
    else:
        span = _span(text, review["round"])
        if span:
            text = text[:span[0]] + block + text[span[1]:]
        else:
            text = text.rstrip("\n") + "\n\n" + block
    _write(path, text)
    return rel_path(ticket)


def block(root, ticket, number):
    path = evidence_path(root, ticket)
    text = _read(path)
    if text is None:
        raise EvidenceError(f"no review evidence at {rel_path(ticket)}")
    span = _span(text, number)
    if span is None:
        raise EvidenceError(f"{rel_path(ticket)} has no round {number}")
    return text[span[0]:span[1]]


def _disposition_index(lines, number):
    """Index of the disposition line: the first one after the start marker
    and before the findings fence, so a finding can never be read as it."""
    for index, line in enumerate(lines):
        if line.startswith("Findings, verbatim:") or line == end_marker(number):
            break
        if line.startswith(_DISPOSITION):
            return index
    raise EvidenceError(f"round {number}'s block has no disposition line")


def disposition(root, ticket, number):
    lines = block(root, ticket, number).splitlines()
    return lines[_disposition_index(lines, number)][len(_DISPOSITION):]


def set_disposition(root, ticket, number, value):
    """Rewrite round `number`'s disposition line. Returns the relative path."""
    value = _one(value)
    path = evidence_path(root, ticket)
    text = _read(path)
    if text is None:
        raise EvidenceError(f"no review evidence at {rel_path(ticket)}")
    span = _span(text, number)
    if span is None:
        raise EvidenceError(f"{rel_path(ticket)} has no round {number}")
    lines = text[span[0]:span[1]].split("\n")
    lines[_disposition_index(lines, number)] = _DISPOSITION + value
    _write(path, text[:span[0]] + "\n".join(lines) + text[span[1]:])
    return rel_path(ticket)


def jira_line(root, ticket, number):
    """What the command does about Jira for this round, as one line."""
    import crew_tracker  # pylint: disable=import-outside-toplevel
    try:
        info = crew_tracker.resolve(root)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        return (f"review: evidence jira: COULD NOT TELL the tracker ({exc}); the file is the "
                "record - post it once the tracker reads")
    kind = info.get("kind")
    if kind == crew_tracker.COULD_NOT_TELL:
        return ("review: evidence jira: COULD NOT TELL the tracker ("
                + "; ".join(info.get("problems") or []) + "); the file is the record - post "
                "it once the tracker reads")
    if kind != "jira":
        return f"review: evidence jira: not posted - tracker is {kind}, not jira; the file is the record"
    return (f"review: evidence jira: POST round {number} of {rel_path(ticket)} to {ticket} - "
            f"/crew:review step 3.10, Posting once with --event {EVENT} --disc {number}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=("show", "disposition"))
    parser.add_argument("--root", default=".")
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--round", type=int, required=True, dest="number")
    parser.add_argument("--set", dest="value", help="disposition only: the new line")
    args = parser.parse_args(argv)
    try:
        if args.action == "show":
            sys.stdout.write(block(args.root, args.ticket, args.number))
            return 0
        if not args.value:
            parser.error("disposition needs --set")
        rel = set_disposition(args.root, args.ticket, args.number, args.value)
        print(f"review-evidence: {rel} round {args.number} disposition: {_one(args.value)}")
        return 0
    except EvidenceError as exc:
        sys.stderr.write(f"review-evidence: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
