"""The owner's working rules, installed into a repo by `/crew:upgrade`.

    python3 crew_owner_rules.py apply [--root R]   # write the block and the README
    python3 crew_owner_rules.py check [--root R]   # exit 1 on drift, write nothing
    python3 crew_owner_rules.py block              # print the block

Two outputs, both forward fixes every repo that upgrades receives:

1. A marked block in the repo's root `CLAUDE.md`, between BEGIN and END. On
   first write it is APPENDED (after a blank line), so the repo's own text
   keeps its place and wins nothing by position. Later runs replace only the
   lines from BEGIN to END. Every byte outside the markers, the BOM and the
   line endings (CRLF stays CRLF) are kept. A missing `CLAUDE.md` is created
   holding the block alone.
2. `docs/tickets/reviews/README.md`, the format rule 5's committed review
   evidence uses. Written when absent, refreshed when it still carries
   README_MARKER, and NEVER overwritten when hand-written (no marker): that is
   reported and is not drift.

A marker counts only at the start of a line, so a doc quoting it inline is not
read as one. Two BEGINs, two ENDs, one without the other, or END above BEGIN
is UNKNOWN (exit 4): nothing is written and nothing is repaired.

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
import sys

import crew_common

BLOCK_VERSION = "1"
BEGIN = "<!-- crew:owner-rules:begin"
END = "<!-- crew:owner-rules:end -->"
README_REL = "docs/tickets/reviews/README.md"
README_MARKER = "crew:owner-rules:generated"
CLI_APPROVAL_KEY = "scope.allowCliApproval"
RUN_APPROVAL_KEY = "approvals.run.classes"
EXIT_DRIFT, EXIT_UNKNOWN = 1, 4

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
    """The file's markers cannot be read safely; fix it by hand."""


def render_block(newline):
    return newline.join(BLOCK_LINES) + newline


def render_readme():
    return README_TEXT


def _newline(text):
    return "\r\n" if "\r\n" in text else "\n"


def block_span(lines):
    """(begin, end) indexes into `lines`, or None when there is no block."""
    begins = [i for i, line in enumerate(lines) if line.startswith(BEGIN)]
    ends = [i for i, line in enumerate(lines) if line.rstrip("\r\n").rstrip() == END]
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
    lines = text.splitlines(keepends=True)
    span = block_span(lines)
    if span is None:
        sep = "" if text.endswith(("\n", "\r")) else newline
        return text + sep + newline + block
    begin, end = span
    tail = lines[end + 1:]
    if not lines[end].endswith(("\n", "\r")) and not tail:
        block = block[:-len(newline)]
    return "".join(lines[:begin]) + block + "".join(tail)


def _read(path):
    """(bom, text) or (b"", None) when the file is missing."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return b"", None
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    return bom, raw[len(bom):].decode("utf-8")


def _write(path, payload):
    """Compute first, then a temp file beside it and os.replace: an open in
    "w" mode truncates before the payload exists."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "wb") as handle:
        handle.write(payload)
    os.replace(tmp, path)


def _claude_md(root, check):
    path = os.path.join(root, "CLAUDE.md")
    try:
        bom, text = _read(path)
    except (OSError, UnicodeDecodeError) as exc:
        return [f"unknown: CLAUDE.md could not be read ({exc.__class__.__name__})"], []
    try:
        new = apply_block(text)
    except Unknown as exc:
        return [f"unknown: CLAUDE.md - {exc}"], []
    if new == text:
        return [], []
    if check:
        has_block = text is not None and block_span(text.splitlines(keepends=True)) is not None
        return [("stale: " if has_block else "missing: ") + "CLAUDE.md owner-rules block"], []
    _write(path, bom + new.encode("utf-8"))
    return [], ["CLAUDE.md"]


def _readme(root, check):
    path = os.path.join(root, *README_REL.split("/"))
    current = crew_common.read_text(path)
    want = render_readme()
    if current == want:
        return [], []
    if current is not None and README_MARKER not in current.split("\n", 1)[0]:
        return ["hand-written, left alone: " + README_REL], []
    if check:
        return [("stale: " if current is not None else "missing: ") + README_REL], []
    _write(path, want.encode("utf-8"))
    return [], [README_REL]


def run(root, check=False):
    """(problems, written). `hand-written, left alone` is reported, never drift."""
    problems, written = _claude_md(root, check)
    more, wrote = _readme(root, check)
    return problems + more, written + wrote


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
