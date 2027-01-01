"""Read-only recall over configured vaults - the contract crew's context hook calls.

    recall --query TEXT [--vaults A,B] [--project NAME[,NAME]] [--min-terms N]
           [--include-excluded] [--max-chars N] [--timeout-ms MS] [--json]

Pure read: no network, no REST bridge, no writes, no cache. Plain-text scoring
over each note's title (frontmatter `title`, else filename), its headings and
its body, per query term:

    title hit  6      heading hit  3 per heading (max 3)      body hit  1 per line (max 5)

Relevance (T-0083). Query terms are the words of three or more characters that
are not in STOP_WORDS, first MAX_TERMS kept. Terms match whole words only
(`port` is not found in `support`); a note's words are each word and its parts
split on `-`, `.` and `_` (`crew-context.sh` holds `crew`, `context`, `sh` and
the whole word), so `context` finds `crew-context.sh`. A joined query word
(`t-0083`, `vault_recall.py`) is ONE term: it matches the whole joined word or
its parts as one contiguous in-order run on one line (`port-collision` finds `port
collision` and `port-collisions`; never `port ... collision` apart, and
`t-0083` never finds `l-0083`). Plurals: a consonant + `y` pairs with `ies`
(`entries` / `entry`); `es` is added or stripped only after s, x, z, ch or sh;
otherwise a plain `s`, which is also stripped from an `es` word (`releases` /
`release`, `caches` / `cache`). No form is shorter than three letters (`uses`
is never `us`), a word in S_EXCEPTIONS (`news`) never gains or loses a plain
`s`, and no form is a stop word (`notes` never finds `not`). CamelCase is not split: `PortCollision` holds no
`port`. A note is a hit only when it holds at least `need` distinct terms: 1
for a query of one or two terms, 2 for three to five, 3 for six or more;
`--min-terms N` sets it (capped at the term count).
`wiki/sessions/archive/` (any letter case) is never read, and a symlinked note
whose real path lies inside it is skipped too; `--include-excluded` turns that
off. A symlinked note whose real path lies outside the vault, or inside a
skipped or dot folder (`.trash`, `.git`, `node_modules`), is always skipped.
Hard links cannot be told from ordinary files, so a hard link into the archive
is read like any other note; Windows junctions are unverified (directory links
are not followed by the walk, but no junction case was run on Windows).
The vault's `.obsidian/app.json` `userIgnoreFilters` are NOT read: their shape
was never checked against a real app.json (spec Unknowns #3, review FIX6).

Ordering is vault priority first: `--vaults a,b` means every hit in `a` ranks
above every hit in `b`, so when the budget runs out it is the lower-priority
vault that loses. Without --vaults the order is the primary vault, then every
`recall`-role vault in config order; when no roles are set at all, the default
vault alone. Within each vault, concepts and decisions come first, then
other notes, then sessions. Sort each tier by descending score, then path.
Multiply each term's gain by log(1 + N/df), where N counts notes read in
this vault and df counts exact matching notes even below the floor. A
case-insensitive --project match in frontmatter or a path folder multiplies
the total by 1.2 before rounding to two decimals.

Snippets join soft wraps in the block matching the most distinct terms.
Long blocks start at the first matching sentence and keep whole sentences
within 240 characters, allowing one long sentence up to 600 characters.
The sum of len(line) + 1 for '[vault] path: snippet' stays within --max-chars.
Drop trailing sentences to fit. Only the first result may shorten its first
sentence at a word boundary with an ellipsis to meet the output budget.

The walk reads all eligible notes subject to --timeout-ms (default 2500)
and MAX_FILES per vault. Hitting a bound or trimming results for the output
budget sets truncated. Every vault that
was asked for and could not be read is named in `errors` - an unknown or
ignored vault is never silently skipped.
"""
from collections import Counter
import json
import math
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import obsidian_common  # noqa: E402  pylint: disable=wrong-import-position

EXIT_OK = 0
EXIT_PROBLEMS = 1
EXIT_USAGE = 2

SKIP_DIRS = {".obsidian", ".git", ".trash", "node_modules", ".claude"}
MAX_FILES = 20000
MAX_BYTES = 256 * 1024
MAX_TERMS = 12
SNIPPET_CHARS = 240
MIN_CUT = 40
TERM_RE = re.compile(r"[\w][\w\-.]*", re.UNICODE)
TITLE_RE = re.compile(r"^title:\s*[\"']?(.*?)[\"']?\s*$", re.MULTILINE)
PROJECT_RE = re.compile(r"^project:[ \t]*[\"']?(.*?)[\"']?[ \t]*$", re.MULTILINE)
MIN_TERM_CHARS = 3
STOP_WORDS = frozenset("""
    about after all also and any are because been before both but can could did does each
    for from had has have here how into its just more most not now only other our out over
    should some such than that the their them then there these they this those was were what
    when where which while who why will with would you your
""".split())
ARCHIVE_PREFIX = "wiki/sessions/archive/"
KIND_PREFIXES = (("wiki/concepts/", "concept"), ("wiki/decisions/", "decision"),
                 ("wiki/sessions/", "session"))
KIND_RANK = {"concept": 0, "decision": 0, "other": 1, "session": 2}
BLOCK_START = re.compile(r"(?:[-+*]\s|\d+[.)]\s|[>|]|\x60{3}|~~~)")
# The lookbehind lets a match start only at the head of a run of . ! ?; without it a long run that no
# space follows is rescanned from every character, which is quadratic.
SENTENCE_END = re.compile(r"""(?<![.!?])[.!?]+['"\u201d\u2019)\]]*(?=\s|$)""")


PART_RE = re.compile(r"[-._]+")


ES_ENDINGS = ("s", "x", "z", "ch", "sh")
MIN_STEM = 3
S_EXCEPTIONS = frozenset({"news"})  # never singular <-> plural by a plain s (news / new)


def parts_of(word):
    return [p for p in PART_RE.split(word) if p]


def terms_of(query):
    """Query terms, in order, first MAX_TERMS kept. A plain word counts when it has
    MIN_TERM_CHARS or more and is not a stop word. A joined word (`t-0083`,
    `vault_recall.py`) stays ONE term, kept when any of its parts would count."""
    seen = []
    for word in TERM_RE.findall(query.lower()):
        word = word.strip(".-")
        if any(len(p) >= MIN_TERM_CHARS and p not in STOP_WORDS for p in parts_of(word)) \
                and word not in seen:
            seen.append(word)
    return seen[:MAX_TERMS]


def variants(term):
    """The words a term matches: itself, its plural and, for a plural, its
    singular. Plural: +ies for a consonant + y (`entry` / `entries`), +es after s,
    x, z, ch or sh, else +s. Singular: -ies -> y; -es after s, x, z, ch or sh; and
    a plain -s (also for an -es word: `releases` -> `release`, `caches` ->
    `cache`). No stem is shorter than MIN_STEM (`uses` never becomes `us`), a
    word in S_EXCEPTIONS never gains or loses a plain s (`news` / `new`), and no
    form is a stop word (`notes` never matches `not`)."""
    if term.endswith("y") and len(term) > 1 and term[-2] not in "aeiou":
        forms = {term[:-1] + "ies"}
    elif term.endswith(ES_ENDINGS):
        forms = {term + "es"}
    else:
        forms = set() if term + "s" in S_EXCEPTIONS else {term + "s"}
    if term.endswith("ies"):
        forms.add(term[:-3] + "y")
    if term.endswith("es") and term[:-2].endswith(ES_ENDINGS):
        forms.add(term[:-2])
    if term.endswith("s") and not term.endswith("ss") and term not in S_EXCEPTIONS:
        forms.add(term[:-1])
    return frozenset({term} | {f for f in forms
                               if len(f) >= MIN_STEM and f not in STOP_WORDS})


def matcher(term, single_line=False):
    """(needles, pattern) for one term, both used on lowercased text. A word part
    is a maximal run of letters and digits, so `support` does not hold `port` and
    `crew-context.sh` holds `crew`, `context` and `sh`; CamelCase is not split.
    A plain term matches any part in one of its variants. A joined term matches
    its parts as one contiguous in-order run (`port-collision` matches `port
    collision` prose and `port-collisions`, never `port ... collision` apart);
    the last part takes plural variants. A text holding none of the needles
    (plain substrings) cannot match, so the pattern is not run on it."""
    parts = parts_of(term)
    last = variants(parts[-1])
    fixed = max(parts[:-1], key=len, default="")
    needles = (fixed,) if len(fixed) >= len(parts[-1]) else tuple(sorted(last))
    head = parts[0] if len(parts) > 1 else os.path.commonprefix(tuple(last))
    offset = 0 if len(parts) > 1 else len(head)
    steps = [re.escape(p) for p in parts[1:-1]]
    endings = (re.escape(f[offset:]) for f in sorted(last, key=len, reverse=True))
    steps.append("(?:" + "|".join(endings) + ")")
    # Whole-body searches must respect the same LF boundaries as split_note.
    separator = r"(?:[^\w\n]|_)+" if single_line else r"[\W_]+"
    # Check the boundary after the literal so the engine can skip to the prefix.
    literal = re.escape(head)
    start = literal + r"(?<![^\W_]" + literal + ")"
    pattern = start + (separator if len(parts) > 1 else "") + separator.join(steps) + r"(?![^\W_])"
    return needles, re.compile(pattern)


def need_for(terms, min_terms=None):
    """Distinct terms a note must hold: 1 for 1-2 terms, 2 for 3-5, 3 for 6+."""
    if not terms:
        return 0
    if min_terms is not None:
        return max(1, min(min_terms, len(terms)))
    return 1 if len(terms) <= 2 else 2 if len(terms) <= 5 else 3


def frontmatter(text):
    """Return the title, project and remaining text."""
    title, project = None, ""
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            found = TITLE_RE.search(text[4:end])
            if found:
                title = found.group(1).strip() or None
            found = PROJECT_RE.search(text[4:end])
            if found:
                project = found.group(1).strip()
            text = text[end + 4:]
    return title, project, text


def is_heading(stripped):
    return stripped.startswith("#") and stripped.lstrip("#").startswith(" ")


def split_blocks(text):
    headings, blocks, prose = [], [], None
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            prose = None
        elif is_heading(stripped):
            headings.append(stripped.lstrip("#").strip())
            prose = None
        elif prose and stripped.startswith(">") and blocks[-1][0].startswith(">"):  # prose is blocks[-1]
            prose.append(stripped.lstrip("> "))  # a quote wrapped over several lines
        elif BLOCK_START.match(stripped) or stripped.endswith("|"):
            blocks.append([stripped])
            # A list item or quote may wrap onto the next line; a table row or fence never does.
            prose = None if stripped.startswith(("|", "```", "~~~")) or stripped.endswith("|") \
                else blocks[-1]
        else:
            if prose is None:
                prose = []
                blocks.append(prose)
            prose.append(stripped)
    return headings, blocks


def matching_terms(tests, text):
    """The terms of `tests` (term -> matcher(term)) that `text` holds."""
    return matching_lower(tests, text.lower())


def matching_lower(tests, low):
    found = []
    for term, (needles, pattern) in tests.items():
        for needle in needles:
            if needle in low:  # cheap first: most lines hold none of them
                if pattern.search(low):
                    found.append(term)
                break
    return found


def score_note(tests, titles, in_body, low):
    """Count each matching line once per term, in query order."""
    gains = {}
    for term, (_, pattern) in tests.items():
        heads = body = pos = 0
        if term in in_body:
            while match := pattern.search(low, pos):
                start = low.rfind("\n", 0, match.start()) + 1
                end = low.find("\n", match.end())
                if is_heading(low[start:end if end >= 0 else None].strip()):
                    heads += 1
                else:
                    body += 1
                if end < 0 or (heads >= 3 and body >= 5):
                    break
                pos = end + 1
        gain = 6 * (term in titles) + 3 * min(3, heads) + min(5, body)
        if gain:
            gains[term] = gain
    return gains


def best_block(tests, text, title):
    headings, blocks = split_blocks(text)
    best, best_hits = headings[0] if headings else title, 0
    for block in blocks:
        hits = {term for line in block for term in matching_terms(tests, line)}
        if len(hits) > best_hits:
            best, best_hits = " ".join(block), len(hits)
    return best


def word_cut(text, room):
    """Leave space for the ellipsis and cut between words. A single unbroken run
    longer than the room is cut inside, so one such note never empties the answer."""
    if room <= 3:
        return ""
    boundary = 0
    for i, char in enumerate(text[:room - 2]):
        if char.isspace():
            boundary = i
    return text[:boundary or room - 3].rstrip() + "..."


def sentences(text):
    start = 0
    for end in SENTENCE_END.finditer(text):
        yield text[start:end.end()].strip()
        start = end.end()
    if text[start:].strip():
        yield text[start:].strip()


def fit_sentences(text, room, cut_limit, tests=None):
    """Skip sentences before the first hit in a long block, then keep a prefix."""
    if tests:
        start = 0
        for end in SENTENCE_END.finditer(text):
            if matching_terms(tests, text[start:end.end()]):
                text = text[start:].lstrip()
                break
            start = end.end()
        else:
            if matching_terms(tests, text[start:]):
                text = text[start:].lstrip()
    kept = ""
    for sentence in sentences(text):
        if len(kept) + bool(kept) + len(sentence) > room:
            if kept or not cut_limit:
                return kept
            return sentence if len(sentence) <= cut_limit else word_cut(sentence, cut_limit)
        kept = f"{kept} {sentence}" if kept else sentence
    return kept


def snippet_for(tests, text):
    if len(text) <= SNIPPET_CHARS:
        return text
    return fit_sentences(text, SNIPPET_CHARS, 600, tests)


def is_excluded(rel, prefixes):
    """True when a vault-relative path lies under one of the (lowercase) prefixes."""
    low = rel.lower()
    return any(low.startswith(p) for p in prefixes)


def iter_notes(vault_path, prefixes=(), pruned=None):
    """Every .md note, sorted. A directory whose vault-relative path (with a
    trailing /) starts with one of the lowercase `prefixes`, in any letter case,
    is not entered; it is appended to `pruned` when that is a list. Directory
    symlinks are not followed (os.walk's default)."""
    for root, dirs, files in os.walk(vault_path):
        rel_root = os.path.relpath(root, vault_path).replace(os.sep, "/")
        rel_root = "" if rel_root == "." else rel_root + "/"
        keep = []
        for d in sorted(dirs):
            if d in SKIP_DIRS or d.startswith("."):
                continue
            if is_excluded(rel_root + d + "/", prefixes):
                if pruned is not None:
                    pruned.append(rel_root + d)
                continue
            keep.append(d)
        dirs[:] = keep
        for name in sorted(files):
            if name.lower().endswith(".md"):
                yield os.path.join(root, name)


def kind_of(rel):
    low = rel.lower()
    for prefix, kind in KIND_PREFIXES:
        if low.startswith(prefix):
            return kind
    return "other"


def project_of(rel, fm_project, projects):
    """match / none / other for one note against the --project names (lowercased)."""
    if not projects:
        return "none"
    value = fm_project.strip().lower()
    if value in projects:
        return "match"
    if any(part.lower() in projects for part in rel.split("/")[:-1]):
        return "match"
    return "other" if value else "none"


def link_target(full, vault_real):
    """For a symlinked note: its real path relative to the vault, or None when it
    resolves outside the vault, into a SKIP_DIRS or dot folder, or cannot be
    resolved. "" for a plain file."""
    if not os.path.islink(full):
        return ""
    try:
        rel = os.path.relpath(os.path.realpath(full), vault_real).replace(os.sep, "/")
    except (OSError, ValueError):  # ValueError: another drive on Windows
        return None
    if rel == ".." or rel.startswith("../") or os.path.isabs(rel):
        return None
    if any(d in SKIP_DIRS or (d.startswith(".") and d != "..") for d in rel.split("/")[:-1]):
        return None
    return rel


def _read_note(full):
    """Read up to MAX_BYTES characters with universal newlines."""
    chunk = 64 * 1024
    with open(full, "rb") as fh:
        data = fh.read(chunk)
        # Each output character consumes at most four bytes, including CRLF.
        if len(data) == chunk and 4 * MAX_BYTES > chunk:
            data += fh.read(4 * MAX_BYTES - chunk)
    text = data.decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")[:MAX_BYTES]


def search_vault(name, vault_path, terms, deadline, opts=None):  # pylint: disable=too-many-locals
    """Return ranked hits, truncation and stats. Each snippet holds (body, title)
    until recall selects a block for output."""
    opts = opts or {}
    need = opts.get("need", 1)
    projects = opts.get("projects") or []
    stats = {"below_floor": 0, "excluded_dirs": 0, "skipped_links": 0}
    prefixes = () if opts.get("include_excluded") else (ARCHIVE_PREFIX,)
    pruned, vault_real = [], os.path.realpath(vault_path)
    tests = {term: matcher(term, single_line=True) for term in terms}
    needles = {needle for forms, _ in tests.values() for needle in forms}
    frequencies = Counter()
    hits, truncated, seen, read = [], False, 0, 0
    for full in iter_notes(vault_path, prefixes, pruned):
        if time.monotonic() >= deadline or seen >= MAX_FILES:
            truncated = True
            break
        seen += 1
        target = link_target(full, vault_real)
        if target is None or (target and is_excluded(target, prefixes)):
            stats["skipped_links"] += 1
            continue
        try:
            text = _read_note(full)
        except OSError:
            continue
        read += 1
        stem = os.path.splitext(os.path.basename(full))[0]
        low = text.lower()
        filename = stem.lower()
        if not any(form in low or form in filename for form in needles):
            continue
        fm_title, fm_project, body = frontmatter(text)
        title = fm_title or stem
        title_tests = {term: matcher(term) for term in terms} if "\n" in title else tests
        titles = matching_lower(title_tests, title.lower() if fm_title else filename)
        if body is not text:
            # Lowercasing can expand characters before the closing delimiter.
            low = low[low.index("\n---", 4) + 4:]
        in_body = matching_lower(tests, low)
        held = set(titles).union(in_body)
        frequencies.update(held)
        if not held:
            continue
        if len(held) < need:
            stats["below_floor"] += 1
            continue
        rel = os.path.relpath(full, vault_path).replace(os.sep, "/")
        hits.append({"vault": name, "path": rel, "title": title,
                     "gains": score_note(tests, titles, in_body, low), "snippet": (body, title),
                     "kind": kind_of(rel), "project": project_of(rel, fm_project, projects),
                     "matched": len(held)})
    weights = {term: math.log1p(read / df) for term, df in frequencies.items()}
    for hit in hits:
        score = sum(gain * weights[term] for term, gain in hit.pop("gains").items())
        hit["score"] = round(score * (1.2 if hit["project"] == "match" else 1), 2)
    hits.sort(key=lambda h: (KIND_RANK[h["kind"]], -h["score"], h["path"]))
    stats["excluded_dirs"] = len(pruned)
    return hits, truncated, stats


def default_order(vaults):
    """Primary first, then recall-role vaults in config order; default alone if no roles."""
    if not any(e.get("role") for e in vaults.values()):
        name = obsidian_common.default_vault_name()
        return [name] if name else []
    order = [n for n, e in vaults.items() if e.get("role") == "primary"]
    order += [n for n, e in vaults.items() if e.get("role") == "recall"]
    return order


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def recall(query, names=None, max_chars=4000, timeout_ms=2500,  # pylint: disable=too-many-locals
           projects=None, min_terms=None, include_excluded=False):
    """The recall result as a dict. Never writes, never raises on a bad vault."""
    vaults = obsidian_common.list_vaults()
    terms = terms_of(query)
    projects = list(projects or [])
    opts = {"need": need_for(terms, min_terms), "include_excluded": include_excluded,
            "projects": [p.lower() for p in projects]}
    totals = {"below_floor": 0, "excluded_dirs": 0, "skipped_links": 0}
    errors = []
    order = list(names) if names else default_order(vaults)
    deadline = time.monotonic() + max(timeout_ms, 1) / 1000.0
    ranked, truncated, searched = [], False, []
    for name in order:
        entry = vaults.get(name)
        if entry is None:
            errors.append({"vault": name, "error": "not a configured vault (or its path is "
                                                   "not on disk)"})
            continue
        if entry.get("role") == "ignore":
            errors.append({"vault": name, "error": "role is ignore - not read"})
            continue
        if not terms:
            searched.append(name)
            continue
        hits, cut, stats = search_vault(name, entry["path"], terms, deadline, opts)
        for key, value in stats.items():
            totals[key] += value
        searched.append(name)
        truncated = truncated or cut
        ranked.extend(hits)
    results, used = [], 0
    tests = {term: matcher(term) for term in terms} if ranked else {}
    for hit in ranked:
        prefix = f"[{hit['vault']}] {hit['path']}: "
        room = max_chars - used - 1
        available = room - len(prefix)
        if available <= 0:
            truncated = True
            break
        snippet = hit["snippet"] = snippet_for(tests, best_block(tests, *hit["snippet"]))
        if len(snippet) > available:
            truncated = True
            if room < MIN_CUT:
                break
            snippet = fit_sentences(snippet, available, 0 if results else available)
        if not snippet:
            truncated = True
            break
        line = prefix + snippet
        results.append(dict(hit, snippet=snippet, line=line))
        used += len(line) + 1
        if snippet != hit["snippet"]:
            break
    return {"query": query, "terms": terms, "vaults": searched, "results": results,
            "chars": used, "max_chars": max_chars, "truncated": truncated,
            "errors": errors, "project": projects, "need": opts["need"], **totals}


def cmd_recall(args, prober):  # pylint: disable=unused-argument
    if args.max_chars < 1:
        print("--max-chars must be positive", file=sys.stderr)
        return EXIT_USAGE
    names = []
    for chunk in args.vaults or []:
        names.extend(n.strip() for n in chunk.split(",") if n.strip())
    if args.min_terms is not None and args.min_terms < 1:
        print("--min-terms must be positive", file=sys.stderr)
        return EXIT_USAGE
    projects = []
    for chunk in args.project or []:
        projects.extend(n.strip() for n in chunk.split(",") if n.strip())
    result = recall(args.query, names or None, args.max_chars, args.timeout_ms,
                    projects=projects, min_terms=args.min_terms,
                    include_excluded=args.include_excluded)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for hit in result["results"]:
            print(hit["line"])
        for err in result["errors"]:
            print(f"[{err['vault']}] ERROR {err['error']}", file=sys.stderr)
        if result["truncated"]:
            print("(truncated)", file=sys.stderr)
    return EXIT_PROBLEMS if result["errors"] else EXIT_OK


def add_parsers(sub):
    s = sub.add_parser("recall", help="read-only ranked snippets from configured vaults "
                                      "(the context-hook contract)")
    s.add_argument("--query", required=True)
    s.add_argument("--vaults", action="append", metavar="A,B",
                   help="vault names in priority order (comma-separated, repeatable)")
    s.add_argument("--project", action="append", metavar="NAME[,NAME]",
                   help="boost scores by 20%% for this project (frontmatter project: or a path "
                        "folder; case-insensitive; comma-separated, repeatable)")
    s.add_argument("--min-terms", type=int, default=None, metavar="N",
                   help="distinct query terms a note must hold (default 1/2/3 for "
                        "1-2/3-5/6+ terms; 1 restores the pre-T-0083 floor)")
    s.add_argument("--include-excluded", action="store_true",
                   help="also read wiki/sessions/archive/ (a link out of the vault is "
                        "still skipped)")
    s.add_argument("--max-chars", type=int, default=4000)
    s.add_argument("--timeout-ms", type=int, default=2500)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_recall)
