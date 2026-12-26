"""Which documents does this ticket's change owe, and were they written? Read-only.

    python3 crew_docs_check.py --root . --ticket <id> [--pending-bump] [--json] [--explain]

T-0022. `/crew:docs <id>` decides, per document, whether this ticket touches
it, and records each `not needed` reason and each deferral in
`.work/tickets/<id>/docs.json`. This check reads that record and the tree and
prints one line per document:

  updated                 the document changed in this ticket
  not needed (<reason>)   nothing triggers it, or docs.json says why not
  MISSING                 a trigger fired and neither an edit nor a reason
  pending at land         `--pending-bump` only: a changed plugin whose version is
                          known to be unchanged; its bump and line are owed at land
  not applicable          the repo has no such document
  unknown                 git could not read the document at the base, so what
                          this ticket added cannot be told (never `updated`)

plus `adr, runbooks: not measured` -- those stay `/crew:docs` judgement.
Exit 0 only when no line is MISSING and nothing was unknown; 1 otherwise; 2
usage. It never writes: git is asked through plumbing only (`diff-index`,
`ls-tree`, `cat-file`, `ls-files`), never `git diff`, which can rewrite `.git/index`.

## The changed set

`scope_base.resolve` then `crew_refresh_check.own_changes` (L-0753) -- the
ticket's OWN changes, the one set check 4 judges too: before it lands, the
completion audit's set (paths identical to merged main left out); after it
lands, the paths its landing merge brought to main; on could-not-tell, every
path since the base, said on the top line -- minus `.work/**` and minus T-0008's
`crew_refresh_check.RELEASE_BOOKKEEPING` (a version bump, a CHANGELOG or TODO
line, PLUGINS.md, the manifests, BUDGETS.md), imported, not restated. No scope
base, or one T-0008's check would not trust (a fallback equal to HEAD; any
other fallback on the default branch or with a commit behind it naming the
ticket; a recorded base with such a commit behind it), is `unknown`: nothing
here is confirmed, and `unknown` refuses like MISSING.

## CHANGELOG.md -- mechanical, never waived

For each `.claude-plugin/marketplace.json` entry whose `source` directory
holds a changed path, a line this ticket ADDED to CHANGELOG.md -- over its own
range (`own_changes`' old..new: merged main or the base to the working tree;
after landing, the landing merge's first parent to the merge), in Python --
inside `## [Unreleased]` or `## [<version>]` must name the entry at
`<version>`: `` `<name>` `` with the version anywhere on the line, or the bare
name directly before it (`crew 1.2.16`). `<version>` is the entry's at the
range's end, so a later release never moves it (L-0753). Else MISSING, whatever
docs.json says: a reason cannot waive it. No entry changed: `not needed`. No
marketplace.json: the repo is one unit and CHANGELOG is judgement -- edited,
or a recorded reason, or MISSING. No CHANGELOG.md: `not applicable`.

The version must also have moved up (owner decision 2026-12-01, "Pre-landing
mode"), compared with the entry's version at the range's start (`own_changes`'
old: merged main or the base; after landing, main just before the landing merge):
  * equal (and non-empty): MISSING -- no version bump -- whatever the CHANGELOG
    says, so a line naming the unchanged version cannot satisfy it;
  * either end not a plain semantic version (`X.Y.Z`, optional `-pre` and `+build`;
    no whitespace, no `v`): `unknown`, since whether it went up cannot be told;
  * not strictly higher (a downgrade, a pre-release below the start): MISSING;
  * higher, but the range is not the ticket's own -- `own_changes` fell back to
    every path since the base (`told` False: a detached HEAD, no integration ref,
    no or a mismatched review receipt, a landing that is not a merge), or HEAD is
    on the integration branch, where every commit since the base counts as the
    ticket's -- `unknown`: another landing's bump and line would read as this
    ticket's, so whose bump it is cannot be told (review 1). The same for an entry
    absent (or version-less) at the start on such a range. Strict by design (owner
    decisions 2026-12-02), each with its remedy in the row: on the integration branch
    a plugin-changing ticket cannot be closed, run `/crew:done` from the ticket or
    close branch; after a squash, rebase or fast-forward landing, or with no review
    receipt, the landing merge is not found, so run `/crew:done` BEFORE landing; with
    no integration ref set `tickets.baseBranch`; a detached HEAD needs a branch
    checked out; non-semver versions must be made plain semver. The integration
    branch is named first when the range is also untold; a cause outside these
    (a misconfigured tickets.baseBranch, no merge-base, an integration ref git
    cannot resolve to a branch, git failing) names what to check (review 3).
A forgotten bump cannot pass `/crew:done` where the range is told and the bump's
owner is known: it is MISSING, or `unknown`, which refuses too. Not covered: a
close branch one commit past main, or a kept ticket branch or stale
`origin/<branch>` after a squash landing, reads as before landing on the local
refs (L-0753; review 2 N3). An entry absent at the start of a told range is new,
not unchanged. marketplace.json unreadable or unparseable at the start is `unknown`.

`--pending-bump` is the pre-review call's mode (`/crew:implement` step 6,
`/crew:docs <id>`): the version bump is made at land, after review, so on a range
KNOWN to be before landing (`own_changes`' `landed` False with its range told) a
row whose version is KNOWN to be unchanged -- a non-empty version, read at both
ends, equal -- reads `pending at land` and does not fail. Nothing else moves: a
bumped version still needs its line, an unknown is still `unknown`, every other row
still blocks, and on any range not known to be before landing -- after landing, the
could-not-tell fallback, a detached HEAD -- the flag changes nothing. `/crew:done`
check 5 runs without it.

Like `scripts/check-marketplace.py --pending-bump`, the flag is ignored on the
integration branch (the top line says so), so it never shows `pending at land`.
That branch is `scope_base.base_branch`'s, as `merged_main` reads it, plus `main`,
and HEAD is on it when `git symbolic-ref -q HEAD` is `refs/heads/<branch>` -- the
full ref, so a tag of the same name cannot change the answer. When git cannot say
which branch HEAD is on, or the integration branch cannot be told, the flag is
ignored too: an unknown never collapses into the permissive mode.

The one exception to the missing bump: a lane that leaves the entry's version
alone may owe its line to the landing instead (CLDDEV-161), in both modes and
unless the range is known to have landed:
a `#### <Kind> - <name>: <title>` heading this ticket added to a
`changelog.d/<TICKET>.md` fragment is `updated` too. Once the range sets the
entry's version, a fragment no longer counts: the version owes its own line.

## A lane landed through a batch branch (CLDDEV-162)

When the landing merge brought in a batch branch that merged this ticket and other
lanes (`own_changes`' `batch`), a line naming the version may be another lane's. The row
is `updated` only for this lane's own part: an added `#### ` heading naming the ticket,
or every ticket the lane's own fragments for that entry are named after, whose `### `
entry names the plugin at the batch's version. Else MISSING. A lane may close before its
batch lands: from its own branch, on its fragment. A fragment a merge brought in never
counts. One in commits the lane was BUILT ON can, before landing and after, a false pass: git
does not show whose it is (docs/crew/pre-landing.md, "Batch lanes", has the cases). On the
batch branch itself, not landed, the row is `unknown`: what is there may be another lane's.

## README.md, SECURITY.md, TODO.md -- judgement with a recorded reason

- An entry's README when the entry's `README_TRIGGERS` changed; the root
  README when the set of marketplace entry names differs from the base's.
- SECURITY.md when a `SECURITY_PATHS` path changed; none changed is `not
  needed (no security-relevant path changed)` with no reason asked for.
- A triggered document is `updated` when it changed, `not needed (<reason>)`
  with a docs.json reason, else MISSING.
- TODO.md: every docs.json `deferred[]` item must appear in TODO.md's added
  lines as its own entry (a bullet or heading that opens with the key as a
  whole id, with its recorded `why` and `unblock`); nothing deferred is `not needed (nothing deferred)`.

Both glob lists are judgement (spec Unknowns) and `--explain` prints them.

## standards export (L-0718)

When the ticket's own changes touch a standards set or `.crew/standards.md`,
one more row runs `crew_standards.py export --check`: exit 0 is `updated`
(or `not applicable` when the repo never opted in), exit 1 is `MISSING` (the
generated review files are stale), and anything else -- 77 SKIP, 2, a timeout,
an interpreter that will not start -- is `unknown`, never `updated`. No
standards file changed: no row.

## docs.json

`{"reasons": {"<document>": "<why not>"}, "deferred": [{"key", "why",
"unblock"}]}`, written once by `/crew:docs <id>`. Absent is no reasons and no
deferrals. Present but unparseable, or of another shape, is `unknown` --
never read as "no reasons", which would turn a recorded decision into a
silent MISSING or, worse, into nothing at all.
"""
import argparse
import difflib
import json
import os
import re
import subprocess
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True

import crew_common
import crew_refresh_check
import crew_standards
import crew_ticket
import scope_base

OK = "ok"
MISSING_STATUS = "missing"
UNKNOWN = "unknown"
UPDATED = "updated"
NOT_NEEDED = "not needed"
MISSING = "MISSING"
NOT_APPLICABLE = "not applicable"
PENDING = "pending at land"
NOT_MEASURED = ["adr", "runbooks"]

CHANGELOG = "CHANGELOG.md"
SECURITY = "SECURITY.md"
TODO = "TODO.md"
README = "README.md"
MARKETPLACE = ".claude-plugin/marketplace.json"
UNRELEASED = "## [Unreleased]"
FRAGMENT_PATH = re.compile(rf"changelog\.d/{crew_common.TICKET_ID_CORE}\.md")
FRAGMENT_PART = re.compile(
    r"#### (?:Added|Changed|Fixed|Removed|Deprecated|Security)\s+[\u2014\u2013-]\s+"
    r"`?([A-Za-z0-9][\w.-]*)`?:\s+\S.*")

# T-0008's list, imported so the two can never drift apart.
RELEASE_PATHS = crew_refresh_check.RELEASE_BOOKKEEPING
# Under an entry's source: a change here is one its README shows.
README_TRIGGERS = ("commands/**", "agents/**", "skills/*/SKILL.md", "hooks/hooks.json",
                   "CONFIG.md")
# Repo-relative; a change here makes SECURITY.md a decision with a reason.
SECURITY_PATHS = ("**/hooks/scripts/*guard*", "**/approval_hook.py", "**/promote-gate.*",
                  "**/hooks.json", "scripts/install-prerequisites.*", ".github/workflows/**",
                  SECURITY)

# Under any repo: a change here makes the generated review files (L-0718) a
# question for `crew_standards.py export --check`.
STANDARDS_PATHS = (".crew/standards.md", "**/crew-standards/references/*.md")
EXPORT_DOC = "standards export"
EXPORT_TIMEOUT = 60
# What the export check's child gets from this process: nothing else, so a secret in the
# caller's environment never reaches it (PYTHON-08).
EXPORT_ENV = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG",
              "LC_ALL", "CLAUDE_PLUGIN_ROOT")

GIT_TIMEOUT = 30


def docs_json_path(top, ticket):
    return os.path.join(crew_ticket.ticket_dir(top, ticket), "docs.json")


# Every deferral names what it is, why it waits, and what unblocks it.
DEFERRED_FIELDS = ("key", "why", "unblock")


def read_docs_json(top, ticket):
    """`(record, problem)`. Absent -> ({"reasons": {}, "deferred": []}, None);
    unreadable, unparseable or misshapen -> (None, why). Never "no reasons"
    for a file that exists and cannot be read."""
    path = docs_json_path(top, ticket)
    if not os.path.lexists(path):
        return {"reasons": {}, "deferred": []}, None
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        return None, f"docs.json could not be read: {exc}"
    if not isinstance(data, dict):
        return None, "docs.json is not a JSON object"
    reasons = data.get("reasons", {})
    deferred = data.get("deferred", [])
    if not isinstance(reasons, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in reasons.items()):
        return None, "docs.json `reasons` is not an object of document -> reason strings"
    if not isinstance(deferred, list) or not all(
            isinstance(d, dict) and all(isinstance(d.get(field), str) and d[field].strip()
                                        for field in DEFERRED_FIELDS)
            for d in deferred):
        return None, ("docs.json `deferred` is not a list of objects with non-empty "
                      "`key`, `why` and `unblock` strings")
    return {"reasons": {k: v.strip() for k, v in reasons.items() if v.strip()},
            "deferred": deferred}, None


class GitFailed(RuntimeError):
    """git could not answer (error, timeout, not runnable): never "absent"."""


def _git_bytes(top, *args):
    """stdout bytes, or None when git fails for any reason."""
    try:
        done = subprocess.run([crew_common.require_tool("git"), "-C", top] + list(args),
                              capture_output=True,
                              env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"),
                              timeout=GIT_TIMEOUT, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _base_text(top, base, rel):
    """`rel`'s text at `base`, or None when `base` has no such file. Raises
    GitFailed when git cannot say which: a None there would read every line
    of the file as added (review round 1 FIX), so the row is `unknown`."""
    listing = _git_bytes(top, "ls-tree", "-z", base, "--", rel)
    if listing is None:
        raise GitFailed(f"git could not list {rel} at {base[:12]}")
    if not listing.strip(b"\0"):
        return None
    data = _git_bytes(top, "cat-file", "blob", f"{base}:{rel}")
    if data is None:
        raise GitFailed(f"git could not read {rel} at {base[:12]}")
    return data.decode("utf-8", errors="replace")


def _unknown_row(doc, exc):
    return _row(doc, UNKNOWN, f"{exc} - could not tell what this ticket added")


def _disk_text(top, rel):
    path = os.path.join(top, rel)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as handle:
        return handle.read().decode("utf-8-sig", errors="replace")


def added_lines(old, new):
    """`[(index, line)]` of the lines in `new` that `old` does not have, as a
    line diff sees them; `old` None means every line is added."""
    new_lines = (new or "").splitlines()
    if old is None:
        return list(enumerate(new_lines))
    matcher = difflib.SequenceMatcher(a=old.splitlines(), b=new_lines, autojunk=False)
    return [(j, new_lines[j]) for tag, _i1, _i2, j1, j2 in matcher.get_opcodes()
            if tag in ("insert", "replace") for j in range(j1, j2)]


def _entries(text):
    """`[{"name", "source", "version"}]` from marketplace.json text, or None."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    plugins = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(plugins, list):
        return None
    found = []
    for item in plugins:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        source = item.get("source")
        source = source if isinstance(source, str) else ""
        found.append({"name": item["name"], "version": str(item.get("version") or ""),
                      "source": source[2:] if source.startswith("./") else source.strip("/")})
    return found


def _under(path, prefix):
    prefix = prefix.strip("/")
    return bool(prefix) and (path == prefix or path.startswith(prefix + "/"))


def _matches(path, globs):
    return any(crew_ticket.glob_match(path, glob) for glob in globs)


def _row(doc, verdict, reason=""):
    return {"doc": doc, "verdict": verdict, "reason": reason}


def _judged(doc, changed_raw, reasons, why_triggered):
    """A judgement document whose trigger fired: edited, or a reason, or MISSING."""
    if doc in changed_raw:
        return _row(doc, UPDATED, why_triggered)
    if reasons.get(doc):
        return _row(doc, NOT_NEEDED, reasons[doc])
    return _row(doc, MISSING, f"{why_triggered}; no edit and no docs.json reason")


_VERSION_END = r"(?![.+_-]?[0-9A-Za-z])"


def _names_version(line, name, version):
    """The line names plugin `name` at `version`: `` `name` `` anywhere with
    the version, or the bare word directly before it (`crew 1.2.16`, the form
    this repo's entry headings use)."""
    if not version:
        return False
    if f"`{name}`" in line and re.search(r"(?<![0-9A-Za-z.])" + re.escape(version) + _VERSION_END,
                                          line) is not None:
        return True
    return re.search(r"(?<![0-9A-Za-z_./`-])" + re.escape(name) + r"\s+v?" + re.escape(version)
                     + _VERSION_END, line) is not None


def _section(lines, index):
    """The `## ` heading line the line at `index` sits under, or None."""
    for at in range(index, -1, -1):
        if re.match(r"^##\s", lines[at]):
            return lines[at].strip()
    return None


def _entry_section(heading, version):
    """True for `## [Unreleased]` and for `## [<version>]` (a date may follow)."""
    if not heading:
        return False
    if heading.lower().startswith(UNRELEASED.lower()):
        return True
    return re.match(r"^##\s+\[v?" + re.escape(version) + r"\](?:\s|$)", heading) is not None


def _range_text(top, rev, rel):
    """`rel` at `rev`, or on disk when `rev` is None (the working tree)."""
    return _disk_text(top, rel) if rev is None else _base_text(top, rev, rel)


def _range_entries(top, own, entries):
    """The marketplace entries at the end of the ticket's own range: disk
    before it lands, the landing merge's marketplace.json after, so a later
    release never moves the version it owes. Raises GitFailed."""
    if own["new"] is None:
        return entries
    text = _base_text(top, own["new"], MARKETPLACE)
    found = _entries(text) if text is not None else None
    if found is None:
        raise GitFailed(f"{MARKETPLACE} at {own['new'][:12]} is absent or does not parse")
    return found


def _fragment_parts(top, own):
    """`{entry name: [fragment path]}` for the part headings this ticket's own
    range added under changelog.d/, code fences aside. Raises GitFailed."""
    found = {}
    for rel in sorted(p for p in own["paths"] if FRAGMENT_PATH.fullmatch(p)):
        new = _range_text(top, own["new"], rel)
        if new is None:
            continue
        added = {index for index, _line in added_lines(_base_text(top, own["old"], rel), new)}
        fenced = False
        for index, text in enumerate(new.splitlines()):
            if text.lstrip().startswith("```"):
                fenced = not fenced
                continue
            part = None if fenced else FRAGMENT_PART.fullmatch(text.rstrip())
            if part and index in added and rel not in found.setdefault(part[1], []):
                found[part[1]].append(rel)
    return found


def _names_part(added, lines, name, version, ticket):
    """True when an added `#### ` heading names `ticket` as a whole id under a `### `
    entry naming plugin `name` at `version`, in [Unreleased] or that version's section."""
    named = re.compile(rf"(?<![\w-]){re.escape(ticket)}(?![\w-])")
    for index, text in added:
        if not text.startswith("#### ") or not named.search(text):
            continue
        entry = next((lines[at] for at in range(index, -1, -1)
                      if re.match(r"^#{2,3}\s", lines[at])), "")
        if (entry.startswith("### ") and _names_version(entry, name, version)
                and _entry_section(_section(lines, index), version)):
            return True
    return False


def _batch_row(doc, entry, version, own, stems, added, lines):
    """The row for a changed entry whose version a landed batch moved up: this lane's own
    part settles it, named by the ticket or by every fragment (`stems`) its commits added."""
    def named(ticket):
        return _names_part(added, lines, entry["name"], version, ticket)
    ids = ", ".join(dict.fromkeys([own["ticket"], *stems]))
    if named(own["ticket"]) or (stems and all(named(stem) for stem in stems)):
        return _row(doc, UPDATED, f"the batch it landed in holds its own part ({ids}) under "
                    f"`{entry['name']}` {version}")
    return _row(doc, MISSING, f"{entry['source']}/ changed and landed in a batch, but no added "
                f"`#### ` part naming {ids} sits under an entry naming `{entry['name']}` "
                f"{version}; another lane's line does not settle it")


def _unlanded_batch(own):
    """Why no version, line or fragment can be this ticket's with HEAD on a batch branch
    that has not landed, or None."""
    batch = own.get("batch")
    if not batch or own.get("landed") is True:
        return None
    if batch.get("why"):
        return f"could not tell whether HEAD is on a batch branch: {batch['why']}"
    return (f"HEAD is on a batch branch that merged this ticket at {batch['merge'][:12]} and has "
            "not landed, so a bump, line or fragment here may be another lane's; run /crew:done "
            "from the ticket's own branch, or from a close branch once the batch has landed")


def _start_versions(top, own):
    """`{name: version}` at the start of the ticket's own range (`own["old"]`);
    `{}` when marketplace.json is absent there. Raises GitFailed when git cannot
    read it or it does not parse: whether a version moved cannot be told."""
    text = _base_text(top, own["old"], MARKETPLACE)
    if text is None:
        return {}
    found = _entries(text)
    if found is None:
        raise GitFailed(f"{MARKETPLACE} at {own['old'][:12]} does not parse")
    return {e["name"]: e["version"] for e in found}


def _unbumped_row(doc, entry, version, start, pending):
    """The row for a changed entry whose version is known not to have moved."""
    said = (f"{entry['source']}/ changed and `{entry['name']}` {version} is unchanged since "
            f"{start[:12]}, the start of this ticket's range")
    if pending:
        return _row(doc, PENDING, f"{said}: the land-time version bump and a line naming the "
                    "new version are owed at land; /crew:done refuses without both")
    return _row(doc, MISSING, f"{said}: no version bump, so no CHANGELOG line settles it - bump "
                "it at land and add a line naming the new version")


# A plain semantic version (semver.org 2.0.0): no whitespace, no `v`.
_SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
                     r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
                     r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?")


def _semver_key(text):
    """A sort key in semver precedence order, or None when `text` is not a plain
    semantic version. A release outranks its pre-releases; build metadata is ignored."""
    match = _SEMVER.fullmatch(text)
    if match is None:
        return None
    core = tuple(int(part) for part in match.group(1, 2, 3))
    if match.group(4) is None:
        return core + (1, ())
    return core + (0, tuple((0, int(p), "") if p.isdigit() else (1, 0, p)
                            for p in match.group(4).split(".")))


def _moved_row(doc, entry, version, start, old, unattributed):
    """The row for a changed entry whose version differs from the range start's, or
    None when it moved up and is this ticket's to check against the CHANGELOG."""
    said = f"{entry['source']}/ changed and `{entry['name']}`"
    new_key, start_key = _semver_key(version), _semver_key(start)
    if new_key is None or start_key is None:
        return _row(doc, UNKNOWN, f"{said} {version!r} or its start {start!r} at {old[:12]} is "
                    "not a plain semantic version (X.Y.Z): could not tell whether it moved up; "
                    "this check compares only plain semver (X.Y.Z, optional -pre and +build, no "
                    "`v`, no spaces), so version the entry that way")
    if new_key <= start_key:
        return _row(doc, MISSING, f"{said} {version} is not higher than {start} at {old[:12]}, "
                    "the start of this ticket's range: no version bump")
    if unattributed:
        return _row(doc, UNKNOWN, f"{said} moved {start} -> {version} since {old[:12]}, but "
                    f"{unattributed}: could not tell whether this ticket made the bump")
    return None


def _changelog_rows(top, own, changed, changed_raw, entries, reasons, pending_bump=False,
                    unattributed=None):
    now = _disk_text(top, CHANGELOG)
    if now is None:
        return [_row(CHANGELOG, NOT_APPLICABLE, "no CHANGELOG.md in this repo")]
    if entries is None:
        if not changed:
            return [_row(CHANGELOG, NOT_NEEDED, "nothing outside .work/ and release "
                         "bookkeeping changed")]
        return [_judged(CHANGELOG, changed_raw, reasons,
                        "no marketplace.json: the repo is one unit")]
    touched = [e for e in entries if any(_under(p, e["source"]) for p in changed)]
    if not touched:
        return [_row(CHANGELOG, NOT_NEEDED, "no marketplace entry's source changed")]
    try:
        versions = {e["name"]: e["version"] for e in _range_entries(top, own, entries)}
        before = _start_versions(top, own)
        old = _base_text(top, own["old"], CHANGELOG)
        new = _range_text(top, own["new"], CHANGELOG) or ""
        parts = _fragment_parts(top, own)
        if parts and own["new"] is None:
            # A part a merge brought in is another lane's (CLDDEV-162).
            mine = crew_refresh_check.branch_paths(top, own["old"])
            parts = {name: kept for name, rels in parts.items()
                     if (kept := [rel for rel in rels if rel in mine])}
        batch = own.get("batch") if own.get("landed") is True else None
        batch_parts = _fragment_parts(top, {"paths": batch["credited"], "old": batch["before"],
                                            "new": batch["head"]}) if batch else {}
    except (GitFailed, RuntimeError) as exc:
        return [_unknown_row(f"{CHANGELOG} ({e['name']} {e['version']})", exc) for e in touched]
    lines = new.splitlines()
    added_at = added_lines(old, new)
    added = [(_section(lines, index), line) for index, line in added_at]
    unlanded = _unlanded_batch(own)
    rows = []
    # Pending only on a range KNOWN to be before landing: after landing the landing
    # merge is the range and the bump must be in it, and a range own_changes could not
    # tell (`new` None there too) is never read as "before landing" (review 1, F2).
    pending = (pending_bump and own.get("told") is True and own.get("landed") is False)
    for entry in touched:
        version = versions.get(entry["name"], "")
        doc = f"{CHANGELOG} ({entry['name']} {version or '(no version)'})"
        start = before.get(entry["name"])
        if unlanded:
            rows.append(_row(doc, UNKNOWN, f"{entry['source']}/ changed, but {unlanded}"))
            continue
        # CLDDEV-161: a fragment part says the landing owes this bump and line, so
        # not once the range is known to have landed. A versionless entry counts too.
        owed = entry["name"] in parts and own.get("landed") is not True
        if start == version and (version or owed):
            rows.append(_row(doc, UPDATED, f"{parts[entry['name']][0]} holds its part; the "
                             "landing that sets the version assembles it")
                        if owed
                        else _unbumped_row(doc, entry, version, own["old"], pending))
            continue
        if version and not start and unattributed:
            # Absent (or empty) at the start: new, not unchanged -- but on a range that is
            # not the ticket's own, another landing may have added it and its line (N1).
            rows.append(_row(doc, UNKNOWN, f"{entry['source']}/ changed and `{entry['name']}` "
                             f"{version} has no version in {MARKETPLACE} at {own['old'][:12]}, "
                             f"the start of this range, but {unattributed}: could not tell "
                             "whether this ticket added the entry"))
            continue
        moved = (_moved_row(doc, entry, version, start, own["old"], unattributed)
                 if version and start else None)
        if moved:
            rows.append(moved)
            continue
        if batch:
            stems = [os.path.basename(rel)[:-len(".md")]
                     for rel in batch_parts.get(entry["name"], [])]
            rows.append(_batch_row(doc, entry, version, own, stems, added_at, lines))
            continue
        hit = next((heading for heading, line in added
                    if _entry_section(heading, version)
                    and _names_version(line, entry["name"], version)), None)
        if hit:
            rows.append(_row(doc, UPDATED, f"a line this ticket added under {hit} names "
                             f"`{entry['name']}` {version}"))
        elif entry["name"] in parts and start != version:
            rows.append(_row(doc, MISSING, f"this ticket sets `{entry['name']}` {version}, so "
                             f"{parts[entry['name']][0]} must be assembled into {CHANGELOG}"))
        else:
            # Never waived by docs.json: a changed plugin owes its entry.
            rows.append(_row(doc, MISSING, f"{entry['source']}/ changed and no line this ticket "
                             f"added under {UNRELEASED} or ## [{version or '?'}] names "
                             f"`{entry['name']}` {version or '(no version)'}"))
    return rows


def _readme_rows(top, base, changed, changed_raw, entries, reasons):
    rows = []
    units = entries if entries is not None else [{"name": "(repo)", "source": ""}]
    for entry in units:
        source = entry["source"].strip("/")
        doc = f"{source}/{README}" if source else README
        hits = sorted(p for p in changed
                      if (not source or _under(p, source))
                      and _matches(p[len(source) + 1:] if source else p, README_TRIGGERS))
        if not hits:
            continue
        if not os.path.isfile(os.path.join(top, doc)):
            rows.append(_row(doc, NOT_APPLICABLE, f"no {doc}"))
            continue
        rows.append(_judged(doc, changed_raw, reasons, f"{hits[0]} changed"
                            + (f" (+{len(hits) - 1} more)" if len(hits) > 1 else "")))
    if entries is not None:
        try:
            old = _base_text(top, base, MARKETPLACE)
        except GitFailed as exc:
            return rows + [_unknown_row(README, exc)]
        old_entries = _entries(old) if old is not None else []
        if old_entries is None:
            # Present but unparseable is not "no entries": every current one
            # would read as added (review round 2 FIX).
            return rows + [_unknown_row(README, f"{MARKETPLACE} at {base[:12]} does not parse")]
        before = {e["name"] for e in old_entries}
        after = {e["name"] for e in entries}
        if before != after and not any(r["doc"] == README for r in rows):
            if not os.path.isfile(os.path.join(top, README)):
                rows.append(_row(README, NOT_APPLICABLE, "no README.md"))
            else:
                moved = sorted(before ^ after)
                rows.append(_judged(README, changed_raw, reasons,
                                    "marketplace entries added or removed: " + ", ".join(moved)))
    if not rows:
        rows.append(_row(README, NOT_NEEDED, "no README trigger changed"))
    return rows


def _security_rows(top, changed, changed_raw, reasons):
    if not os.path.isfile(os.path.join(top, SECURITY)) and SECURITY not in changed_raw:
        return [_row(SECURITY, NOT_APPLICABLE, "no SECURITY.md in this repo")]
    hits = sorted(p for p in changed_raw if _matches(p, SECURITY_PATHS))
    if not hits:
        return [_row(SECURITY, NOT_NEEDED, "no security-relevant path changed")]
    return [_judged(SECURITY, changed_raw, reasons, f"security-relevant {hits[0]} changed"
                    + (f" (+{len(hits) - 1} more)" if len(hits) > 1 else ""))]


def _words(text):
    return " ".join(str(text).split()).lower()


# What ends an entry's continuation: a blank line, any bullet (`-`, `*`, `+`,
# `1.`, `1)`) or a heading -- each is a new entry, never this one's text.
_ENTRY_START = re.compile(r"^\s*$|^\s*(?:[-*+]|\d+[.)]|#{1,6})(?:\s|$)")


def _todo_entries(added, key):
    """The added TODO.md entries whose subject is `key` as a whole id
    (`- T-0099: ...`, never `T-00990`, never `- T-1000: notes for T-0099`):
    each the added line opening with it plus the added lines straight after
    it up to the next bullet or blank line, joined."""
    # The entry's own subject: a bullet or heading whose text STARTS with the
    # key (bold or backticks allowed), never a key mentioned inside another
    # entry's text.
    named = re.compile(r"^\s*(?:[-*+]|#{1,6})\s+[*_`\[]*" + re.escape(key)
                       + r"(?![0-9A-Za-z])")
    entries = []
    for at, (index, line) in enumerate(added):
        if not named.match(line):
            continue
        body, last = [line], index
        for nxt, more in added[at + 1:]:
            if nxt != last + 1 or _ENTRY_START.match(more):
                break
            body.append(more)
            last = nxt
        entries.append(_words(" ".join(body)))
    return entries


def _todo_rows(top, base, deferred):
    """Each deferral must reach TODO.md's added lines as its own entry: the
    key as a whole id, with the recorded `why` and `unblock` in that entry
    (whitespace and case aside), so the TODO says why it waits and what
    unblocks it, not only that it exists."""
    if not deferred:
        return [_row(TODO, NOT_NEEDED, "nothing deferred")]
    now = _disk_text(top, TODO)
    try:
        old = _base_text(top, base, TODO)
    except GitFailed as exc:
        return [_unknown_row(TODO, exc)]
    added = added_lines(old, now) if now is not None else []
    absent, thin = [], []
    for item in deferred:
        key = item["key"].strip()
        entries = _todo_entries(added, key)
        if not entries:
            absent.append(key)
        elif not any(_words(item["why"]) in e and _words(item["unblock"]) in e for e in entries):
            thin.append(key)
    if absent or thin:
        return [_row(TODO, MISSING, "; ".join(
            ([f"deferred in docs.json but not added to TODO.md: {', '.join(absent)}"]
             if absent else [])
            + ([f"added to TODO.md without its recorded why and unblock: {', '.join(thin)}"]
               if thin else [])))]
    return [_row(TODO, UPDATED, f"{len(deferred)} deferred item(s) added")]


def _export_check(top):
    """`(exit code, first output line)` of `crew_standards.py export --check`; the code is
    None when it could not run or finish."""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "crew_standards.py")
    try:
        done = subprocess.run([sys.executable, "-B", script, "export", "--check", "--root", top],
                              capture_output=True, timeout=EXPORT_TIMEOUT,
                              check=False, stdin=subprocess.DEVNULL,
                              env={k: os.environ[k] for k in EXPORT_ENV if k in os.environ})
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"{exc.__class__.__name__}: {exc}"
    text = (done.stdout + done.stderr).decode("utf-8", errors="replace").strip()
    return done.returncode, text.split("\n", 1)[0].strip()


def _export_rows(top, changed_raw):
    hits = sorted(p for p in changed_raw if _matches(p, STANDARDS_PATHS))
    if not hits:
        return []
    code, first = _export_check(top)
    if code == 0 and first == crew_standards.NOT_OPTED_IN:
        return [_row(EXPORT_DOC, NOT_APPLICABLE, "this repo has not opted in")]
    if code == 0:
        return [_row(EXPORT_DOC, UPDATED, f"{hits[0]} changed and export --check is current")]
    if code == 1:
        return [_row(EXPORT_DOC, MISSING, f"{hits[0]} changed and export --check is stale: "
                     f"{first}")]
    return [_row(EXPORT_DOC, UNKNOWN, f"export --check could not tell (exit {code}): {first}")]


def _base_doubt(top, base, source, ticket):
    """Why `base` cannot be trusted to show this ticket's change, or None --
    T-0008's rules, called rather than restated: a fallback equal to HEAD
    hides every committed change; any other fallback is used only off the
    default branch with no commit behind it naming the ticket; a recorded
    base is doubted when a commit behind it names the ticket."""
    # pylint: disable=protected-access
    if source == scope_base.RECORDED:
        doubt = crew_refresh_check._named_behind(top, base, ticket)
        return f"recorded base {base[:12]} may hide {ticket}'s commits: {doubt}" if doubt else None
    head = _git_bytes(top, "rev-parse", "HEAD")
    if head is None or head.decode().strip() == base:
        return f"scope base {base[:12]} is a fallback that hides the change"
    doubt = crew_refresh_check._fallback_hides(top, base, ticket)
    return f"fallback base {base[:12]} may hide {ticket}'s commits: {doubt}" if doubt else None


def _result(status, reason, documents, base_source=None):
    return {"status": status, "reason": reason, "documents": documents,
            "not_measured": list(NOT_MEASURED), "base_source": base_source}


MAIN = "main"


def _head_ref(top):
    """HEAD's full ref (`refs/heads/<branch>`), "" when HEAD is detached, or None when
    git could not say. `symbolic-ref -q` exits 1, silently, only for a detached HEAD."""
    try:
        done = subprocess.run([crew_common.require_tool("git"), "-C", top, "symbolic-ref", "-q",
                               "HEAD"], capture_output=True,
                              env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"),
                              timeout=GIT_TIMEOUT, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode == 1 and not done.stdout.strip():
        return ""
    ref = done.stdout.decode("utf-8", errors="replace").strip()
    return ref if done.returncode == 0 and ref else None


def _on_integration_branch(top):
    """`(True|False|None, where)`: whether HEAD is on the integration branch --
    `scope_base.base_branch`'s, resolved to a branch by git
    (`crew_refresh_check.integration_branch_names`), or `main` -- compared as full refs,
    so a tag of the same name cannot change the answer. None when HEAD's branch or the
    integration branch cannot be told."""
    head = _head_ref(top)
    if head is None:
        return None, "could not tell which branch HEAD is on"
    if not head:
        return False, "HEAD is detached"
    ref, problem = scope_base.base_branch(top)
    if problem:
        return None, f"could not tell the integration branch: {problem}"
    if head == f"refs/heads/{MAIN}":
        return True, f"the integration branch {MAIN}"
    names = crew_refresh_check.integration_branch_names(top, ref)
    if names is None:
        return None, f"could not tell which branch the integration ref {ref!r} names"
    for name in names:
        if head == f"refs/heads/{name}":
            return True, f"the integration branch {name}"
    return False, ""


def _untold_fix(note):
    """The remedy for an untold range whose cause is none of D2-D4 (review 3, R4)."""
    if "tickets.baseBranch" in note:
        return ("fix tickets.baseBranch in the crew config so it names the branch tickets are "
                f"cut from: {note}")
    if "merge-base" in note and "--is-ancestor" not in note:
        return ("could not tell why git found no merge-base; check the clone is not shallow "
                "(git fetch --unshallow) and shares history with the integration branch: "
                f"{note}")
    return f"could not tell why; check that git runs in this work tree: {note or 'no reason given'}"


def _unattributed(own, on_ref, where):
    """Why a version that moved up since the range start may not be this ticket's bump,
    or None when the range is the ticket's own (review 1, F1). HEAD on the integration
    branch is reported first: there, closing from another branch is the fix whatever else
    is unknown (review 3, R3)."""
    if on_ref:
        return (f"HEAD is on {where}, where every commit since the base counts as this "
                "ticket's; a plugin-changing ticket cannot be closed on the integration branch, "
                "so run /crew:done from the ticket branch or the close branch")
    if own.get("told") is not True:
        note = str(own.get("note") or "")
        if "landed in a batch" in note:
            fix = _untold_fix(note)
        elif own.get("landed") is True:
            fix = ("its landing merge was not found: a squash, rebase or fast-forward landing "
                   "leaves none, and none is found without a review receipt for it; run "
                   "/crew:done BEFORE landing, from the ticket branch")
        elif "no integration ref" in note:
            fix = ("no integration branch ref exists here; set tickets.baseBranch in the crew "
                   "config to the branch tickets are cut from")
        elif "detached" in note:
            fix = "HEAD is detached; check out the ticket branch or the close branch"
        else:
            fix = _untold_fix(note)
        return ("this ticket's own range could not be told, so it is every commit since the "
                f"base ({fix})")
    if on_ref is None:
        if where.startswith("could not tell the integration branch"):
            fix = ("fix tickets.baseBranch in the crew config so it names the branch tickets "
                   "are cut from")
        elif "integration ref" in where:
            fix = ("spell tickets.baseBranch as refs/heads/<branch> or <remote>/<branch>, a "
                   "branch git resolves without ambiguity (a tag sharing its name is not one)")
        else:
            fix = "could not tell why; check that git runs in this work tree"
        return f"{where}; {fix}"
    return None


def ticket_docs(root, ticket, pending_bump=False):
    """`{"status": ok|missing|unknown, "reason", "documents": [{"doc",
    "verdict", "reason"}], "not_measured", "base_source"}` (module docstring).
    `pending_bump` is the pre-review call's `--pending-bump` (ignored on the integration
    branch, and waiving nothing on a range not known to be before landing).
    Writes nothing."""
    crew_ticket.check_ticket(ticket)
    top = crew_ticket.toplevel(root)
    if not top:
        return _result(UNKNOWN, f"{root} is not a git work tree", [])
    base, source, why = scope_base.resolve(top, ticket)
    if not base:
        return _result(UNKNOWN, f"no scope base for {ticket} ({why})", [], source)
    doubt = _base_doubt(top, base, source, ticket)
    if doubt:
        return _result(UNKNOWN, f"{doubt} ({why})", [], source)
    record, problem = read_docs_json(top, ticket)
    if record is None:
        return _result(UNKNOWN, problem, [], source)
    on_ref, where = _on_integration_branch(top)
    note = ""
    if pending_bump and on_ref is not False:
        pending_bump = False
        note = (f"--pending-bump is ignored on {where}" if on_ref
                else f"--pending-bump is ignored: {where}")
    try:
        own = dict(crew_refresh_check.own_changes(top, base, ticket), ticket=ticket)
    except RuntimeError as exc:
        return _result(UNKNOWN, f"could not list {ticket}'s changes: {exc}", [], source)
    unattributed = _unattributed(own, on_ref, where)
    changed_raw = {p for p in own["paths"] if not _under(p, ".work")}
    changed = {p for p in changed_raw if not _matches(p, RELEASE_PATHS)}
    market = _disk_text(top, MARKETPLACE)
    entries = _entries(market) if market is not None else None
    if market is not None and entries is None:
        return _result(UNKNOWN, f"{MARKETPLACE} could not be parsed", [], source)
    reasons = record["reasons"]
    documents = (_changelog_rows(top, own, changed, changed_raw, entries, reasons, pending_bump,
                                 unattributed)
                 + _readme_rows(top, base, changed, changed_raw, entries, reasons)
                 + _security_rows(top, changed, changed_raw, reasons)
                 + _todo_rows(top, base, record["deferred"])
                 + _export_rows(top, changed_raw))
    verdicts = {d["verdict"] for d in documents}
    status = (UNKNOWN if UNKNOWN in verdicts else MISSING_STATUS if MISSING in verdicts else OK)
    return _result(status, f"scope base {base[:12]} ({why}); changed set: {own['note']}"
                   + (f"; note: {note}" if note else ""), documents, source)


def missing_documents(result):
    """The documents a docs run still owes, as short names."""
    return [d["doc"] for d in result.get("documents") or [] if d.get("verdict") == MISSING]


def line(row):
    if row["verdict"] == NOT_NEEDED:
        return f"{row['doc']}: not needed ({row['reason']})"
    return f"{row['doc']}: {row['verdict']}" + (f" - {row['reason']}" if row["reason"] else "")


def render(ticket, result):
    lines = [f"docs-check {ticket}: {result['status']} - {result['reason']}"]
    lines += [line(row) for row in result["documents"]]
    lines.append(", ".join(result["not_measured"]) + ": not measured")
    return "\n".join(lines)


def explain():
    return "\n".join([
        "changed set: the ticket's own (crew_refresh_check.own_changes), minus .work/** and "
        "RELEASE_PATHS: " + ", ".join(RELEASE_PATHS),
        "CHANGELOG: each marketplace entry whose source changed needs a line the ticket "
        f"added under {UNRELEASED} or ## [<version>] naming `<name>` <version> (never waived), "
        "and <version> must be a plain semver strictly higher than the range start's (no bump "
        "is MISSING; a garbled version, or a bump on a range own_changes could not tell or on "
        "the integration branch, is unknown); while its version is unchanged, a "
        "changelog.d/<TICKET>.md part naming it counts instead; landed through a batch branch, "
        "only this lane's own `#### ` part under the batch's version counts",
        "--pending-bump (the pre-review call only): on a range known to be before landing, a "
        f"changed entry whose version is known to be unchanged reads `{PENDING}` and does not "
        "fail; unknowns and every other row still block, and /crew:done runs without it; "
        "ignored on the integration branch",
        "README triggers (under an entry's source): " + ", ".join(README_TRIGGERS)
        + "; root README.md when the entry names differ from the base's",
        "SECURITY_PATHS: " + ", ".join(SECURITY_PATHS),
        "TODO.md: every docs.json deferred[] item in TODO.md's added lines, with its why and unblock",
    ])


def exit_code(result):
    return 0 if result["status"] == OK else 1


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".")
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--pending-bump", action="store_true",
                        help="pre-review call: an unbumped changed plugin is `pending at land`; "
                             "ignored on the integration branch")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--explain", action="store_true")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        result = ticket_docs(args.root, args.ticket, pending_bump=args.pending_bump)
    except crew_ticket.TicketError as exc:
        sys.stderr.write(f"usage: {exc}\n")
        return 2
    except Exception as exc:  # pylint: disable=broad-except
        # A crash cannot tell: unknown, which refuses -- never silence.
        result = _result(UNKNOWN, f"the docs check raised {type(exc).__name__}: {exc}", [])
    text = json.dumps(result, indent=2) if args.json else render(args.ticket, result)
    if args.explain and not args.json:
        text += "\n" + explain()
    sys.stdout.write(text + "\n")
    return exit_code(result)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
