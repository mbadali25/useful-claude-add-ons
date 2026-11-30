"""The owner's working rules, installed into a repo by `/crew:upgrade`.

    python3 crew_owner_rules.py apply [--root R]   # write the block and the README
    python3 crew_owner_rules.py check [--root R]   # exit 1 on drift, write nothing
    python3 crew_owner_rules.py block              # print the block

Two outputs, both forward fixes every repo that upgrades receives:

1. A marked block in the repo's root `CLAUDE.md`, between BEGIN and END. On
   first write it is APPENDED (after a blank line), so the repo's own text
   keeps its place. Later runs replace only the lines from BEGIN to END. Every
   byte outside the markers, the BOM and the line endings (CRLF stays CRLF)
   are kept, and an existing file keeps its permission bits. A missing
   `CLAUDE.md` is created holding the block alone.
2. `docs/tickets/reviews/README.md`, the format rule 5's committed review
   evidence uses. Written when absent, refreshed while its FIRST LINE matches
   README_RE (the exact generated header), and NEVER overwritten when
   hand-written: that is reported and is not drift.

Markers. Lines are split on `\n` only (a Unicode line separator inside a line
is text, not a boundary). A marker is a whole line OUTSIDE a fenced code
block (``` or ~~~, CommonMark rules): BEGIN_RE or exactly END. Any other such
line starting with `<!-- crew-owner-rules:` (a misspelt or truncated marker),
two BEGINs, two ENDs, one without the other, or END above BEGIN is UNKNOWN.
Markers quoted inside a fence are example text and are never touched. A file
that ends inside an unclosed fence is UNKNOWN too: an appended block would
render as code.

UNKNOWN (exit 4) writes nothing, in either file. Every output is planned
before the first write, so a problem found while planning stops everything:
a target that is not a regular file (a directory, a FIFO, a device) or is a
symlink (replacing it would cut the link), or one that cannot be read or
decoded as UTF-8. Right before each replace the file is read again; if it
changed since it was planned (another editor saved it) the run stops. If a
later write fails, every earlier write of the run is rolled back to its
original bytes (a file the run created is removed); a rollback that itself
fails is reported by path. Accepted residual: an editor save landing between
that last re-read and the atomic `os.replace` is lost; closing it needs a
lock every editor honours, which no portable API offers.

Why not `.claude/rules/`: a rules file with no `paths:` loads in every
session, so it would put the same rules in context twice beside CLAUDE.md,
and `crew_instructions.py rules` deletes any `crew:generated` file there that
has no code-map note behind it.

Rule 3 names config keys; `test_rule_3_names_config_keys_that_exist` holds
CLI_APPROVAL_KEY to the key registry so a rename fails a test. The run
approval keys (`approvals.run.*`) are machine-file keys outside the registry
(configuration reference, "The owner-typed run approval").
"""

import argparse
import os
import re
import stat
import sys

BLOCK_VERSION = "1"
PREFIX = "<!-- crew-owner-rules:"
BEGIN = PREFIX + "begin"
END = PREFIX + "end -->"
BEGIN_RE = re.compile(r"^<!-- crew-owner-rules:begin(?: [^\n]*)? -->[ \t]*$")
README_REL = "docs/tickets/reviews/README.md"
README_MARKER = "crew-owner-rules:generated"
README_RE = re.compile(r"^<!-- crew-owner-rules:generated v\d+ - written by /crew:upgrade ")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
CLI_APPROVAL_KEY = "scope.allowCliApproval"
RUN_APPROVAL_KEY = "approvals.run.classes"
EXIT_DRIFT, EXIT_UNKNOWN = 1, 4
BOM = b"\xef\xbb\xbf"

BLOCK_LINES = (
    f"{BEGIN} v{BLOCK_VERSION} - written by /crew:upgrade (crew_owner_rules.py); "
    "text inside these markers is replaced on every upgrade, so put repo rules outside them -->",
    "## Owner working rules (crew-managed)",
    "",
    "1. **Every task starts a fresh agent.** Split a request into tasks and give each its own new "
    "subagent; never reuse a finished agent for a different task. Recommendations and decisions "
    "go to the owner in a selector (AskUserQuestion), grouped as **blocking on the owner**, "
    "**blocking the work** or **waiting**, with the recommended option first and its label "
    "ending \"(Recommended)\".",
    "2. **Approved means Claude may run it.** Once the owner approves a command, either in a "
    "selector or as an explicit standing approval, Claude may run it without asking again. "
    "crew's guards still apply.",
    "3. **Verify and approve are Claude's to run when CLI approval is on.** With "
    f"`{CLI_APPROVAL_KEY}: true` in the repo's `.crew/config.json` (a CLI-recorded "
    f"`/crew:approve` counts) and `{RUN_APPROVAL_KEY}` holding `\"verify-trust\"` in "
    "`~/.claude/crew/config.json` (Claude may run `verify_trust.py approve` with the owner's "
    "receipt), Claude runs the verify and approve commands itself and handles their output, "
    "without handing them to the owner. With either key off, that step stays the owner's.",
    "4. **Tidy up as you go.** Once a branch merges, close its Jira item and delete the branch, "
    "locally and on the remote, and its worktree.",
    "5. **Review evidence is committed.** Every Codex, Kimi or Claude review verdict and result "
    "is recorded twice: as a Jira comment on the ticket, and as a committed file under "
    "`docs/tickets/` (model, reviewed sha, findings, disposition; format in "
    f"`{README_REL}`). A verdict that lives only in a scratch file does not count.",
    END,
)

README_TEXT = f"""<!-- {README_MARKER} v{BLOCK_VERSION} - written by /crew:upgrade (crew_owner_rules.py); \
delete this line to keep your own version -->
# Review evidence

Owner rule 5 (the crew-managed block in `CLAUDE.md`): every Codex, Kimi or
Claude review verdict is recorded both as a Jira comment on the ticket and as
a committed file here. A verdict that lives only in a scratch file, a
transcript or a `.crew/` ledger does not count.

One file per change: `docs/tickets/reviews/<ticket-or-branch>.md`. Append one
section per review round; never rewrite an earlier round.

```markdown
## Round <n> - <reviewer> (<model id>)

- Reviewed sha: <full sha the reviewer read>
- Verdict: <CLEAN | FIX | BLOCK, as the reviewer gave it>
- Jira comment: <link or id>

| # | Finding (model) | Severity | Disposition |
|---|---|---|---|
| 1 | <finding, labelled with the model that raised it> | <...> | <fixed in sha / declined: why / parked: ticket> |
```

Label each finding with the model that raised it, and say which reviewers
were tried and did not answer.
"""


class Unknown(Exception):
    """A target cannot be read or changed safely; fix it by hand."""


def render_block(newline):
    return newline.join(BLOCK_LINES) + newline


def render_readme():
    return README_TEXT


def _newline(text):
    return "\r\n" if "\r\n" in text else "\n"


def split_lines(text):
    """`text` split after each `\\n` only, endings kept. str.splitlines would
    also break on U+2028, U+0085 and friends, which Markdown treats as text."""
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def _bare(line):
    return line.rstrip("\n").rstrip("\r")


def unfenced(lines):
    """[(index, bare_line)] for every line outside a fenced code block, and
    whether the text ends inside an unclosed fence. A fence opens on 3+
    backticks or tildes (up to 3 spaces of indent) and closes on a line of
    the same character, at least as long, with nothing after it."""
    out, fence = [], None
    for i, line in enumerate(lines):
        bare = _bare(line)
        match = FENCE_RE.match(bare)
        if fence is None:
            if match and not (match.group(1)[0] == "`" and "`" in match.group(2)):
                fence = match.group(1)
                continue
            out.append((i, bare))
        elif (match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence)
              and not match.group(2).strip()):
            fence = None
    return out, fence is not None


def block_span(lines):
    """(begin, end) indexes into `lines`, or None when there is no block.
    Lines inside a fenced code block are never markers."""
    begins, ends = [], []
    for i, bare in unfenced(lines)[0]:
        if not bare.startswith(PREFIX):
            continue
        if BEGIN_RE.match(bare):
            begins.append(i)
        elif bare.rstrip(" \t") == END:
            ends.append(i)
        else:
            raise Unknown(f"line {i + 1} looks like an owner-rules marker but is not one "
                          f"({bare[:60]!r}); fix CLAUDE.md by hand")
    if not begins and not ends:
        return None
    if len(begins) != 1 or len(ends) != 1:
        raise Unknown(f"the owner-rules block has {len(begins)} begin and {len(ends)} end "
                      "marker(s); fix CLAUDE.md by hand")
    if ends[0] < begins[0]:
        raise Unknown("the owner-rules end marker is above its begin; fix CLAUDE.md by hand")
    return begins[0], ends[0]


def apply_block(text):
    """`text` (None for a missing file) with the current block in it. Pure."""
    if text is None or text == "":
        return render_block("\n")
    newline = _newline(text)
    block = render_block(newline)
    lines = split_lines(text)
    span = block_span(lines)
    if span is None:
        if unfenced(lines)[1]:
            raise Unknown("CLAUDE.md ends inside an unclosed code fence, so an appended block "
                          "would render as code; close the fence by hand")
        sep = "" if text.endswith("\n") else newline
        return text + sep + newline + block
    begin, end = span
    tail = lines[end + 1:]
    if not lines[end].endswith("\n") and not tail:
        block = block[:-len(newline)]
    return "".join(lines[:begin]) + block + "".join(tail)


def _read_raw(path, rel):
    """The file's bytes, or None when it does not exist. Raises Unknown for a
    symlink, anything that is not a regular file, or an unreadable file; the
    type is checked with lstat BEFORE any open, so a FIFO never blocks."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Unknown(f"{rel} could not be inspected ({exc.__class__.__name__})") from exc
    if stat.S_ISLNK(info.st_mode):
        raise Unknown(f"{rel} is a symlink; replacing it would cut the link, so edit its "
                      "target by hand")
    if not stat.S_ISREG(info.st_mode):
        raise Unknown(f"{rel} exists but is not a regular file")
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError as exc:
        raise Unknown(f"{rel} could not be read ({exc.__class__.__name__})") from exc


def _decode(raw, rel):
    """(bom, text) from bytes."""
    bom = BOM if raw.startswith(BOM) else b""
    try:
        return bom, raw[len(bom):].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Unknown(f"{rel} is not UTF-8") from exc


def _plan_claude_md(root):
    """(status, payload, original_raw). status: None (current), 'missing' or 'stale'."""
    path = os.path.join(root, "CLAUDE.md")
    raw = _read_raw(path, "CLAUDE.md")
    bom, text = (b"", None) if raw is None else _decode(raw, "CLAUDE.md")
    new = apply_block(text)
    if new == text:
        return None, None, raw
    has_block = text is not None and block_span(split_lines(text)) is not None
    return ("stale" if has_block else "missing"), bom + new.encode("utf-8"), raw


def _plan_readme(root):
    """(status, payload, original_raw). status: None (current), 'missing',
    'stale' or 'hand-written'. CRLF and a BOM in a checkout are not drift."""
    path = os.path.join(root, *README_REL.split("/"))
    raw = _read_raw(path, README_REL)
    want = render_readme()
    if raw is None:
        return "missing", want.encode("utf-8"), None
    _, text = _decode(raw, README_REL)
    text = text.replace("\r\n", "\n")
    if text == want:
        return None, None, raw
    if not README_RE.match(text):
        return "hand-written", None, raw
    return "stale", want.encode("utf-8"), raw


def _write(path, rel, payload, original):
    """Temp file beside the target, then os.replace (an open in "w" mode
    truncates before the payload exists). Refuses when the target changed
    since it was planned; keeps an existing file's permission bits; removes
    the temp file on any failure."""
    if _read_raw(path, rel) != original:
        raise Unknown(f"{rel} changed while this ran; nothing was written to it, run again")
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(tmp, "wb") as handle:
            handle.write(payload)
        if original is not None:
            os.chmod(tmp, stat.S_IMODE(os.stat(path).st_mode))
        os.replace(tmp, path)
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise Unknown(f"{rel} could not be written ({exc.__class__.__name__})") from exc


def run(root, check=False):
    """(problems, written). `hand-written, left alone` is reported, never
    drift. With an `unknown:` problem `written` is empty: a write that fails
    rolls back the run's earlier writes, and a rollback that fails is its own
    `unknown: <path> - rollback failed` line."""
    targets = (("CLAUDE.md", "CLAUDE.md owner-rules block", _plan_claude_md),
               (README_REL, README_REL, _plan_readme))
    plans, problems = [], []
    for rel, label, plan in targets:
        try:
            status, payload, original = plan(root)
        except Unknown as exc:
            problems.append(f"unknown: {rel} - {exc}")
            continue
        if status == "hand-written":
            problems.append("hand-written, left alone: " + rel)
        elif status is not None:
            plans.append((rel, label, status, payload, original))
    if check or any(p.startswith("unknown:") for p in problems):
        return problems + ([] if not check else
                           [f"{status}: {label}" for _, label, status, _, _ in plans]), []
    done = []
    for rel, _, _, payload, original in plans:
        try:
            _write(os.path.join(root, *rel.split("/")), rel, payload, original)
        except Unknown as exc:
            problems.append(f"unknown: {rel} - {exc}")
            problems += _roll_back(root, done)
            return problems, []
        done.append((rel, payload, original))
    return problems, [rel for rel, _, _ in done]


def _roll_back(root, done):
    """Put every file in `done` back as it was before this run; the problems
    a failed rollback leaves, one per path."""
    problems = []
    for rel, payload, original in reversed(done):
        path = os.path.join(root, *rel.split("/"))
        try:
            if original is None:
                if _read_raw(path, rel) != payload:
                    raise Unknown("it changed after this run wrote it")
                os.unlink(path)
            else:
                _write(path, rel, original, payload)
            problems.append(f"rolled back: {rel}")
        except (Unknown, OSError) as exc:
            problems.append(f"unknown: {rel} - rollback failed, it holds this run's write ({exc})")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description="Install the owner's working rules.")
    parser.add_argument("what", choices=("apply", "check", "block"))
    parser.add_argument("--root", default="")
    args = parser.parse_args(argv)
    if args.what == "block":
        sys.stdout.write(render_block("\n"))
        return 0
    root = os.path.abspath(args.root or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    problems, written = run(root, check=args.what == "check")
    for item in written:
        print("wrote " + item)
    for item in problems:
        print(item)
    if any(p.startswith("unknown:") for p in problems):
        return EXIT_UNKNOWN
    drift = [p for p in problems if not p.startswith("hand-written, left alone")]
    if not drift and not written:
        print("owner rules: up to date")
    return EXIT_DRIFT if drift else 0


if __name__ == "__main__":
    sys.exit(main())
