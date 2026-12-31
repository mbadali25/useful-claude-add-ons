"""PreToolUse plan-approval + scope guard on Write/Edit/MultiEdit/NotebookEdit,
and the approval-forgery check on Bash/PowerShell.

crew 1.0, lane T3 (docs/review/04-redesign.md, Hooks table). The decision
lives here; `scope-guard.sh` and `scope-guard.ps1` only find a python and pipe
the payload in, so the two shells cannot disagree.

## What it decides, in order

1. `scope.mode` resolves to `off` (the default, and what a repo that never set
   the key gets) -> exit 0 before anything else is read.
2. A target under `<git-common-dir>/crew/` -- approval receipts, the review
   ledger, the active-ticket pointer, the ramp count -- or crew bookkeeping
   that is not write-allowed (`crew_ticket.is_crew_write_refused`: the scope
   base `.crew/.scope-base`, the verify gate's record, marker, fingerprint,
   timings and lock, `metrics.jsonl`) is REFUSED in every mode but `off`,
   whether or not a ticket is active, whatever Touch says. Those files are
   what the guard, the Stop audit and the review gate trust, and the
   bookkeeping ones are left out of the review bundle and the audit (T-0068),
   so a write to them would be both a forgery and invisible; an Edit that
   could write them could approve its own plan or green its own gate.
3. A BROKEN active-ticket pointer (`crew_ticket.resolve_active`: it names a
   ticket with no directory, is not an id, or does not parse) is refused
   under `block` -- never read as "no active ticket".
4. No active ticket -> allowed: the guard enforces a ticket's contract and
   there is no contract to enforce.
5. Otherwise every target must be the ticket's own `.work/tickets/<id>/` files
   (always writable, so the spec and plan can be amended), or -- with an
   approval that is current AND came from the user's prompt
   (`crew_ticket.accepted`; a `cli` receipt only with
   `scope.allowCliApproval: true`) -- inside `spec.Touch`. The approval and
   the Touch it is judged against come from ONE read of spec.md
   (`crew_ticket.status`).
5b. The repo handoff note (`.work/HANDOFF.md`, `.work/HANDOFF-*.md`) is
   always writable, approval or not: session metadata, not ticket scope
   (`crew_ticket.is_handoff_path`). Real and named path must both match.
6. With that SAME approval -- current, from the user's prompt, a `cli`
   receipt only under `scope.allowCliApproval` -- the refresh-artifact paths
   are writable too: `crew_refresh_check.REFRESH_ARTIFACT_PATHS`, the code
   map (`.crew/codemap/`), the configured diagrams dir, `graph.out` and
   `.claude/rules/`. Why: `/crew:implement` step 6 runs `/crew:onboard
   --refresh`, `/crew:diagram` and graphify for every ticket whose changes
   reach them, and `/crew:done` refuses until they are current, yet no
   ticket's Touch names them -- without this, the refresh the lifecycle
   demands is the write the guard refuses (T-0008, review round 1). The
   match is whole path segments on the normalised path (`.crew/codemapX` is
   not the code map, `..` is collapsed first), and BOTH the real and the
   named path must be artifacts, so a link inside `.crew/codemap/` cannot
   carry a write anywhere else. A configured dir resolving to the repository
   root opens nothing. Config is already this guard's trust root --
   `scope.mode` lives there -- so a configured dir is not a new way round it.
5a. `crew_ticket.CREW_WRITE_ALLOWED_PATHS` -- only `.crew/metrics.md`, the
   row `/crew:review` step 6 appends with Edit -- is writable with or without
   an approval (T-0068): it is crew writing for itself, never a scope
   change, and nothing reads it as policy. BOTH the real and the named path
   must be on the list, whole segments from the root, so a link cannot carry
   a write out of `.crew/`. Nothing crew reads as a trust input is on it:
   `.crew/tfplan/`, `.crew/incident.json` and `.crew/.deploy-in-flight` are
   judged against Touch like any file, and the gate's files are refused by
   rule 2, which runs first.
   Nothing else is exempt: not the rest of `.crew/` (`config.json`,
   `verify.json`, the code map outside rule 6), not `TODO.md`, not the rest
   of `.claude/`, not crew's policy files. Put them in Touch if the ticket is
   meant to change them.

## Bash and PowerShell

A shell command is not judged against Touch (the Stop audit does that, from
the tree). It is refused, in every mode but `off`, when its text invokes
`crew_ticket.py approve`, names the approval hook script, or names
`<git-common-dir>/crew/` alongside a redirect or a writing command. Each check
reads the text as written and with its line continuations joined (bash's
backslash-newline deleted, PowerShell's backtick-newline a space), so a
continuation cannot split an approval across the newline a check stops at; a
bare newline still separates commands.

The Bash trust check treats literal Git and GitHub message arguments,
pytest test module names and quoted here-document bodies saved as ordinary
unrun Python probes as data, while still checking commands and destinations.

`crew_autopilot.py approve` (T-0010) is the one approval a session may run,
and only as the whole command `python3 [-B] <path>/crew_autopilot.py approve
[--root .] --ticket <ID>` -- nothing chained, piped, substituted or quoted --
and only while `crew_autopilot.approval_policy` says yes for that ticket in
this worktree (which needs `scope.allowCliApproval: true`). Any other command
naming it is refused; a policy that cannot be told refuses too.

A SUBAGENT (the payload carries a non-empty `agent_type`; T-0029 -- a
`/crew:autopilot wave` lane is one) is refused, besides, the never-list:
`review_ledger.py --accept|--reject` -- and every abbreviation argparse would
once have expanded to them, `--a` up to `--accept` and `--rej` up to
`--reject` -- and `gh pr merge ... --admin`. Accepting or rejecting a review
and an admin merge are the owner's, from the main session; with no
`agent_type` (the main thread, the owner's path) nothing here changes.

That is a
textual check, not a shell parser: it stops drift and accidental bypass, and
a session that sets out to forge local state -- a variable holding the path,
an encoded command -- still can. README "Scope and approval" states the
threat model; the Stop audit and review are the backstop.

`block` refuses (exit 2, <= 6 lines on stderr). `report` allows, logs the row
to `.crew/guard.log` (never creating `.crew/`), and prints a `systemMessage`
so the note is visible. `auto` is `report` for the first ten tickets, then
`block` (crew_ticket.effective_mode).

## Paths

Each target is judged twice, and both must pass. The REAL path follows every
symlink and junction the way the OS will when it opens the file
(`role_write_guard._resolve_real_target`, reused rather than re-derived; case
is folded on Windows by `os.path.normcase` / fnmatch). The NAMED path --
normalised lexically, `..` collapsed -- is checked too whenever it lies inside
the worktree, so a link whose name is outside Touch cannot be used to write
into Touch any more than a link inside Touch can write out of it. A real path
outside the worktree is not a repository path and is allowed, unless it is in
the common git directory, which is never in scope.

Shell-made writes are not this hook's to see; the Stop-time
`completion_audit.py` diffs the whole tree for those.

## Failure

A payload that does not parse, whenever the EFFECTIVE mode is `block`
(`auto` past its ramp included), or one that names no path under `block`, is
refused -- an unclassifiable write is not evidence the write is in scope. An
exception this file did not anticipate fails closed when the configured mode
is `block` or `auto`, and open (with a note) under `report`. A long shell
command is judged in a child stopped at a deadline (`_judge_in_child`).
"""
import bisect
import fnmatch
import functools
import json
import os
import re
import shlex
import subprocess
import sys
import time

import crew_runapproval
import crew_ticket
import role_write_guard
import scope_built
import scope_data
import scope_moves
import scope_spelled
import verify_trust

TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
SHELLS = ("Bash", "PowerShell")
_SPELL_IT = "  Write it as an ordinary path: a drive letter (or a named share of another machine), then its folders."
GUARD_LOG = os.path.join(".crew", "guard.log")
SCOPE_BASE = ".crew/.scope-base"


class _InOrder:  # pylint: disable=too-few-public-methods
    """`re.compile(A + "[^stops]*" + B ...)` (each list in `sequences` one alternative) with a
    one-pass `search` (True or None). As a regex it backtracks from every start: 4,000
    characters of `gh pr merge ` took 38 s (CLDDEV-215 review 6). The earliest match of each
    part is always a right one. A part never matches a stop and reads one as the text's end."""

    def __init__(self, sequences, flags=0, stops="\n;&|"):
        self.sequences = [[re.compile(part, flags) for part in parts] for parts in sequences]
        self.stretch = re.compile(f"[^{re.escape(stops)}]+") if stops else None

    def search(self, text, pos=0, endpos=None):
        end = len(text) if endpos is None else min(endpos, len(text))
        for start, stop in (hit.span() for hit in self.stretch.finditer(text, pos, end)) \
                if self.stretch else [(pos, end)]:
            for parts in self.sequences:
                at = start
                for part in parts:
                    hit = part.search(text, at, stop)
                    if not hit:
                        break
                    at = hit.end()
                else:
                    return True
        return None


class _Either:  # pylint: disable=too-few-public-methods
    """A regex alternation of `searchers` (patterns, `_InOrder`s)."""

    def __init__(self, *searchers):
        self.searchers = searchers

    def search(self, text, pos=0, endpos=None):
        end = len(text) if endpos is None else endpos
        return True if any(searcher.search(text, pos, end) for searcher in self.searchers) else None


# One simple command's worth of text: a separator ends the span, so
# `crew_ticket.py status ... && echo approve` is not an approval. Each
# `_InOrder` below stands for its parts joined by `[^\n;&|]*`.
_APPROVE_RE = _InOrder([[r"crew_ticket(?:\.py)?\b", r"\bapprove\b"]], re.IGNORECASE)
# T-0010: any mention of autopilot's approve, and the one bare form allowed.
_AUTOPILOT_APPROVE_RE = _InOrder([[r"crew_autopilot(?:\.py)?\b", r"\bapprove\b"]], re.IGNORECASE)
_AUTOPILOT_BARE_RE = re.compile(
    r"[ \t]*python3?(?:[ \t]+-B)?[ \t]+[\w./\\:~${}-]*crew_autopilot\.py[ \t]+approve"
    r"(?:[ \t]+--root[ \t]+\.)?[ \t]+--ticket[ \t]+([A-Z][A-Z0-9]*-[0-9]+)[ \t]*")
# T-0029: the never-list, refused only when the payload shows a subagent.
# L-0717: `--grant-round` is the owner's one extra review round, so it joins
# `--accept` and `--reject` here with every abbreviation back to `--g`.
_ACCEPT_RE = _InOrder([[r"review_ledger(?:\.py)?\b",
                        r"--(?:a(?:c(?:c(?:e(?:pt?)?)?)?)?"
                        r"|rej(?:e(?:ct?)?)?"
                        r"|g(?:r(?:a(?:n(?:t(?:-(?:r(?:o(?:u(?:nd?)?)?)?)?)?)?)?)?)?)(?![\w-])"]],
                      re.IGNORECASE)
_ADMIN_MERGE_RE = _InOrder([[r"\bgh\b", r"\bpr\b", r"\bmerge\b", r"--admin\b"]], re.IGNORECASE)
LANE_REFUSAL = ("a lane may not accept, reject, grant a review round or admin-merge; that is "
                "the owner's, from the main session")
_HOOK_RE = re.compile(r"approval[_-]hook(?:\.py|\.sh|\.ps1)?\b", re.IGNORECASE)
# L-0888: the verify trust store grows only by a person at a terminal. Any
# command naming verify_trust with a verb that grows or shrinks it is refused;
# `status` and `check` (read-only, bar the allowlist pin) pass.
# A verb standing as a path segment or an option value (`--root /tmp/approve`,
# `--root=approve`) is an argument, not the verb: argparse reads a positional
# only as its own word, so a verb glued to `/`, `\\`, `.`, `=`, `:` or `~` is not one.
_TRUST_RE = _InOrder([[r"verify[_-]trust(?:\.py)?\b", r"(?<![/\\.=:~])\b(?:approve|allow-owner|"
                       r"disallow-owner|revoke)\b(?![/\\])"]], re.IGNORECASE)
# The same verbs reached through the module instead of the script: an import, `-m`
# or runpy beside any of the verbs (or the writer itself) anywhere in the text.
# Read in one pass as `\b(?:import|from)\s+verify[_-]trust\b|-m\s+verify[_-]trust\b|\brunpy\b[^\n]*verify[_-]trust`.
_TRUST_IMPORT_RE = _Either(
    re.compile(r"\b(?:import|from)\s+verify[_-]trust\b|-m\s+verify[_-]trust\b", re.IGNORECASE),
    _InOrder([[r"\brunpy\b", r"verify[_-]trust"]], re.IGNORECASE, stops="\n"))
_TRUST_VERB_RE = re.compile(r"\b(?:approve|allow-owner|disallow-owner|revoke|update_store|"
                            r"cmd_approve|cmd_allow_owner|cmd_revoke)\b", re.IGNORECASE)
TRUST_STORE_NAME = "verify-trust.json"
# L-0888 (round 4, runtime-built verb): the literal-verb checks above cannot read
# a verb or a path that the command assembles as it runs. These refuse the
# assembly itself, beside the name: a variable or substitution where the verb
# stands, string pieces joined, a dynamic import, a call into the module's
# writers, the store override or a session-variable unset, and a store-named
# write. A tripwire, not a sandbox: the boundary is the OS user (README).
_TRUST_NAME_RE = re.compile(r"verify[_-]trust(?:\.py)?", re.IGNORECASE)
_TRUST_READ_VERB_RE = re.compile(r"\b(?:status|check)\b")
_DYNAMIC_RE = re.compile(r"[$`*?]")
_ASSEMBLY_RE = re.compile(r"[\"']\s*\+\s*[\"']|\.join\(|\bchr\(|__import__|\bimportlib\b|"
                          r"\bgetattr\(|\bexec\(|\beval\b|base64|fromhex|\\x[0-9a-f]{2}",
                          re.IGNORECASE)
_DYNAMIC_IMPORT_RE = re.compile(r"__import__|\bimportlib\b|\bexec\(|\beval\(|\bexecfile\(",
                                re.IGNORECASE)
# What points a run-time import at the plugin scripts directory or the trust module: the
# directory, the module's name or a piece of it (`verify_` of any length, `trust` of any
# length), or `sys.path`. A dynamic import beside any of them is refused. This is main's
# own list and it applies whenever anything but the file loader imports at run time
# (`__import__('verify_xtrust'.replace('x', ''))` is refused through `verify_`).
_SCRIPTS_DIR_BROAD_RE = re.compile(r"hooks[\\/]+scripts|\bsys\.path\b|verify_|trust", re.IGNORECASE)
# Only a command whose SOLE run-time import is the file loader reads these narrower hints
# (the field's false positives: `t.verify_files()` and `TRUSTED_SCRIPTS_FILE` beside a
# guard script loaded by path): the scripts directory, `verify_` outside a method call,
# a bare `trust` (not `trusted`).
_LOADER_HINT_RE = re.compile(
    r"hooks[\\/]+scripts|verify_|(?<![A-Za-z0-9])trust(?![A-Za-z])", re.IGNORECASE)
_VERIFY_METHOD_RE = re.compile(r"\.\s*verify_\w*\s*\(")
_SYS_PATH_RE = re.compile(r"\bsys\.path\b")
# The one `sys.path` edit read as harmless: a literal ABSOLUTE directory.
_SYS_PATH_LITERAL_RE = re.compile(
    r"\bsys\.path\.(?:insert\(\s*-?\d+\s*,|append\()\s*[rR]?([\"']?)"
    r"(?:[A-Za-z]:[\\/]|/(?![\\/]))[^\"'\n$`{}%,()]*\1\s*\)")
# A module loaded from a file path (`importlib.util.spec_from_file_location`) is the
# only dynamic import read as naming no module. Anything else (`import_module`,
# `__import__`, `exec`, `eval`, `importlib.reload`) keeps every `sys.path` use a hint.
_FILE_LOADER_RE = re.compile(
    r"\bimport\s+importlib\.util\b|\bimportlib\.util\b|\bspec_from_file_location\b|"
    r"\bmodule_from_spec\b|\bexec_module\b")


def _dynamic_import_near_scripts(text):
    """True when `text` imports at run time and points at the plugin scripts
    directory or the trust module (`_SCRIPTS_DIR_BROAD_RE`, `_LOADER_HINT_RE`).

    A module loaded from a literal file path is NOT read as harmless, whatever the
    path: a copy of the trust module under another name is the same code, and a verb
    handed to it later (`g.main(['approve'])`) is no word the guard can tell from any
    other argument."""
    if not _DYNAMIC_IMPORT_RE.search(text):
        return False
    if ("./" in text or ".\\" in text) and "hooks" in text.lower():
        folded = _fold_dotdot(text)
        if folded is None:
            return True
        text = text + "\n" + folded
    if _DYNAMIC_IMPORT_RE.search(_FILE_LOADER_RE.sub("", text)):
        return bool(_SCRIPTS_DIR_BROAD_RE.search(text))
    if _LOADER_HINT_RE.search(_VERIFY_METHOD_RE.sub("", text)):
        return True
    paths = _SYS_PATH_RE.findall(text)
    return bool(paths) and len(paths) != len(_SYS_PATH_LITERAL_RE.findall(text))


_TRUST_WRITER_CALL_RE = re.compile(r"\bmain\s*\(|\bcmd_\w+|\bupdate_store\b|\b_Lock\b|"
                                   r"\bsys\.argv\b|\bparse_args\b|\bbuild_parser\b")
_STORE_OVERRIDE_RE = re.compile(r"\bCREW_VERIFY_TRUST_FILE\b")
_SESSION_VAR_RE = re.compile(r"\bCLAUDECODE\b")
_STORE_DIR_RE = re.compile(r"[\\/]crew[\\/]+verify-", re.IGNORECASE)
# A file under a `crew/` directory whose name only begins `verify-` is the store only when
# it may become `verify-trust*` (`docs/crew/verify-rationale.md` is a repo document). The
# literal letters right after `verify-` decide: once they differ from `trust` nothing
# that follows (a glob, a variable, a quote, a `+`) can make the name the store's, and
# while they are empty, or a prefix of `trust` or start with it, anything may.
_VERIFY_WORD_RE = re.compile(r"[A-Za-z0-9._-]*")


# A path component followed by `/..`, and a `/./`: both fold away when the shell opens the
# file (`crew/verify-rationale/../verify-t*` is `crew/verify-t*`).
_DOTDOT_RE = re.compile(
    r"([^\\/\s\"'`;&|<>()]{1,255})[\\/]+\.\.(?=[\\/]|[\s\"'`;&|<>()]|$)[\\/]*")
_DOT_RE = re.compile(r"(?<=[\\/])\.[\\/]+")


def _fold_one(hit):
    """A component and the `..` after it cancel; a `.` or `..` component stays."""
    return hit.group() if hit.group(1) in (".", "..") else ""


_FOLD_PASSES = 16


def _fold_dotdot(text):
    """`text` with each `name/..` and `/./` collapsed, as a path is when it is opened, or
    None when it still changes after `_FOLD_PASSES` passes. A pass folds one level, so a
    deep `x/x/../..` would cost passes in proportion to the command; a caller reads None
    as a path that may name anything (CLDDEV-215 review 5)."""
    for _ in range(_FOLD_PASSES):
        folded = _DOT_RE.sub("", _DOTDOT_RE.sub(_fold_one, text))
        if folded == text:
            return text
        text = folded
    return None


_SHORT_STORE_RE = re.compile(
    r"""(?:^|[\s/\\'"=<>:])([a-z0-9]{1,6})~([0-9]+)(?:\.([a-z0-9]{0,3}))?(?=$|[\s/\\'";&|<>()])""",
    re.I | re.ASCII)


def _short_store(text):
    """A possible DOS alias, even when the destination does not exist yet. Windows fills an
    alias's base to eight characters from a long name (`VERIFY~1`, `VERIF~12`, `V~123456`),
    so a shorter one is not this file's: `git diff v~1 > p.diff` names a tag (CLDDEV-215
    review 6)."""
    return "~" in text and any(
        "verifytrust".startswith(hit[1].lower()) and "json".startswith((hit[3] or "").lower())
        and len(hit[1]) + len(hit[2]) >= 7
        for hit in _SHORT_STORE_RE.finditer(text))


def _store_dir_named(text):
    """True when `text` names a file under a `crew/` directory that may be the
    verify trust store or its lock (`_STORE_DIR_RE`, `_VERIFY_WORD_RE`). Every
    `crew/verify-` is judged, in the text as written and with `..` folded."""
    if not _STORE_DIR_RE.search(text) and "crew" not in text.lower():
        return False
    folded = _fold_dotdot(text)
    if folded is None:
        return True
    for reading in (text, folded):
        if reading != text and _short_store(reading):
            return True
        for hit in _STORE_DIR_RE.finditer(reading):
            word = _VERIFY_WORD_RE.match(reading, hit.end()).group().lower()
            if "trust".startswith(word) or word.startswith("trust"):
                return True
    return False
# A line continuation: bash's backslash-newline, which the shell deletes (so it
# can split a word), and PowerShell's backtick-newline, which reads as a space.
_BASH_CONTINUATION_RE = re.compile(r"\\\r?\n")
_PS_CONTINUATION_RE = re.compile(r"`\r?\n")
# Read in one pass as `\.git[\\/]+crew\b|git-common-dir\b.*\bcrew\b` (DOTALL).
_DOTGIT_CREW_RE = _Either(re.compile(r"\.git[\\/]+crew\b", re.IGNORECASE),
                          _InOrder([[r"git-common-dir\b", r"\bcrew\b"]], re.IGNORECASE, stops=""))
# The double-confirmation store (`crew_humanonly.store_dir`): the receipts that
# make a `humanOnly.*: false` count. A shell command naming `confirm-config/`
# beside a writing word is refused like one naming <git-common-dir>/crew/.
_CONFIRM_STORE_RE = re.compile(r"confirm-config[\\/]", re.IGNORECASE)
# A redirect (not into /dev/null, $null or another descriptor), or a word
# that writes files. Reading crew's state -- `cat`, `Get-Content` -- passes.
_WRITES_RE = re.compile(
    r"(?<!>)>>?(?!>)(?!\s*(?:&\d|/dev/null\b|\$null\b))|"
    r"\b(?:tee|cp|mv|rm|ln|touch|mkdir|rmdir|install|dd|rsync|truncate|sed|perl|"
    r"python[0-9.]*|py|node|chmod|echo|printf|set-content|add-content|out-file|"
    r"new-item|copy-item|move-item|remove-item|rename-item|clear-content|set-item|ni|"
    r"sc|ac)\b", re.IGNORECASE)

# Fail-closed exemption from the word list above. The list is a deny-list on
# purpose, so a command that merely NAMES `python3`/`echo` as an argument
# (`ls <state> | grep python3`) was refused. A command is read-only, and so
# exempt, ONLY when `_read_only` parses all of it and every simple command is
# one of these programs with plain literal words AND only options on that
# program's explicit allow-list (`_OPTION_RULES`, `_FIND_*`). Anything it cannot
# parse, any other program, or any option not on the list keeps the deny-list
# verdict. Shell builtins (`test`, `[`, `printf -v`, `declare`, `let`) are never
# listed: bash evaluates their arguments itself (`test -v 'a[$(cmd)]'` runs cmd).
_READ_ONLY_PROGRAMS = frozenset((
    "ls", "cat", "head", "tail", "wc", "stat", "grep", "egrep", "fgrep", "find"))
_PLAIN_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_./:=,@%+-")
_REDIRECT_WORDS = frozenset(("2>/dev/null", "2>&1"))
_NUMBER_RE = re.compile(r"^[+-]?[0-9]+$")
_GREP_RULE = ("rRinlLcvwxFEHhsqoaI", "e", ("--color=never",),
              ("--include", "--exclude", "--exclude-dir"), None, False)
# program -> (flag letters, letters taking a value, exact long flags, long options
# taking `=VALUE`, pattern a value must match, whether a bare `-NUM` is allowed).
# No option that names a file or program to write or run, pages, follows,
# decompresses or reads a config is listed; unknown options fall back to the old
# verdict (so `tail -f`, `grep --pager=...`, `grep -z` are not exempt).
_OPTION_RULES = {
    "ls": ("aAlhdR1trSFpisLnU", "", ("--all", "--almost-all", "--human-readable",
                                     "--recursive", "--directory", "--classify",
                                     "--color=never", "--reverse", "--size",
                                     "--inode", "--dereference"), (), None, False),
    "cat": ("nbsAETv", "", ("--number", "--number-nonblank", "--squeeze-blank",
                            "--show-all", "--show-ends", "--show-tabs",
                            "--show-nonprinting"), (), None, False),
    "head": ("qv", "nc", ("--quiet", "--verbose"), ("--lines", "--bytes"),
             _NUMBER_RE, True),
    "tail": ("qv", "nc", ("--quiet", "--verbose"), ("--lines", "--bytes"),
             _NUMBER_RE, True),
    "wc": ("lwcmL", "", ("--lines", "--words", "--bytes", "--chars",
                         "--max-line-length"), (), None, False),
    "stat": ("Lft", "c", ("--dereference", "--file-system", "--terse"),
             ("--format", "--printf"), None, False),
    "grep": _GREP_RULE, "egrep": _GREP_RULE, "fgrep": _GREP_RULE,
}
# find: a primary on these lists is read-only. Every other `-word` (-delete,
# -rm, -exec, -execdir, -ok, -okdir, -fprint*, -fls, -printf, -exclude, ...) is
# unknown, so find of GNU findutils, of bfs (Claude Code's own `find`) and of
# any other implementation falls back to the old verdict.
_FIND_FLAGS = frozenset((
    "-empty", "-print", "-print0", "-prune", "-o", "-a", "-and", "-or", "-not",
    "-depth", "-xdev", "-true", "-false", "-L", "-H", "-P"))
_FIND_VALUES = frozenset((
    "-name", "-iname", "-path", "-ipath", "-wholename", "-regex", "-iregex",
    "-type", "-maxdepth", "-mindepth", "-mtime", "-mmin", "-newer", "-size",
    "-perm", "-user", "-group"))


def _simple_commands(command):
    """`command` split into simple commands, each an (argv, redirects) pair, or
    None when any of it cannot be read here. `argv` is the list of (word, quoted)
    pairs bash hands the program; `redirects` is the list of the words
    `2>/dev/null` and `2>&1` that bash removes from the line BEFORE the program
    runs (a redirect is parsed out wherever it stands: before the program, between
    an option and its value, after `--`), so no option check may ever count one as
    an argument. Only an UNQUOTED word is a redirect; a quoted look-alike contains
    `>` and is refused below. Reads only plain words,
    plain '...' and "..." strings, the separators `;` `&&` `||` `|` and the
    words `2>/dev/null` and `2>&1`; everything else (a `$` or backtick anywhere,
    even inside single quotes, `\\`, glob, brace, paren, `#`, `~`, `!`, `<`, a
    lone `&`, a newline, an unterminated quote, an empty command) is None. A
    `$` in single quotes is inert to the shell, but a builtin may evaluate its
    argument (`test -v 'a[$(cmd)]'`), so it is refused here too."""
    commands, words, redirects, word = [], [], [], None
    quoted, i, n = False, 0, len(command)

    def end_word():
        nonlocal word, quoted
        if word is not None:
            if not quoted and word in _REDIRECT_WORDS:
                redirects.append(word)
            else:
                words.append((word, quoted))
        word, quoted = None, False

    def end_command():
        nonlocal words, redirects
        end_word()
        if not words:
            return False
        commands.append((words, redirects))
        words, redirects = [], []
        return True

    while i < n:
        ch = command[i]
        if ch in "\n\r\0":
            return None
        if ch in " \t":
            end_word()
            i += 1
        elif ch in "'\"":
            close = command.find(ch, i + 1)
            if close < 0:
                return None
            body = command[i + 1:close]
            if any(c in body for c in "\n\r\0$`") or (
                    ch == '"' and any(c in body for c in "\\!")):
                return None
            word = (word or "") + body
            quoted = True
            i = close + 1
        elif ch in ";|&":
            pair = command[i:i + 2]
            if ch == "&" and word is not None and word.endswith(">"):
                word += ch
                i += 1
                continue
            if pair in ("&&", "||"):
                step = 2
            elif ch in ";|" and pair not in ("|&", ";;", ";&"):
                step = 1
            else:
                return None
            if not end_command():
                return None
            i += step
        elif ch == ">" and not quoted and word == "2":
            word += ch
            i += 1
        elif ch in _PLAIN_CHARS:
            if quoted:
                word += ch
            else:
                word = (word or "") + ch
            i += 1
        else:
            return None
    if not end_command():
        return None
    # A redirect word never reaches argv (`end_word` moved it out), so any `<`, `>`
    # or `&` left in argv is something this reader does not know. The
    # `text not in _REDIRECT_WORDS` clause is a second line of defence: should
    # one ever be kept in argv, it is still refused as soon as it is quoted.
    for argv, _ in commands:
        for text, was_quoted in argv:
            if any(c in text for c in "<>&") and (was_quoted or text not in _REDIRECT_WORDS):
                return None
    return commands


def _options_ok(rule, args, plus_is_operand=True):
    """True when every option word in `args` is on `rule`'s allow-list (see
    `_OPTION_RULES`). A word that is not an option, or `-` alone, is an operand;
    `--` ends the options. With `plus_is_operand` False (`tail`), a word starting
    with `+` is refused wherever it stands: `tail +f` and `tail +1f` are the legacy
    `+N[bcl][f]` form and follow the file forever (GNU, uutils), though they look
    like operands. The value of an option (`-n +3`) is consumed as a value, not seen
    here."""
    flags, value_letters, longs, long_values, valid, numeric = rule
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        if word == "--":
            return plus_is_operand or not any(w.startswith("+") for w in args[i:])
        if word.startswith("+") and not plus_is_operand:
            return False
        if word == "-" or not word.startswith("-"):
            continue
        if word.startswith("--"):
            name, equals, value = word.partition("=")
            if word in longs:
                continue
            if name in long_values and equals and (valid is None or valid.match(value)):
                continue
            return False
        body = word[1:]
        if numeric and body.isdigit():
            continue
        for j, letter in enumerate(body):
            if letter in flags:
                continue
            if letter not in value_letters:
                return False
            value = body[j + 1:]
            if not value:
                if i >= len(args):
                    return False
                value, i = args[i], i + 1
            if valid is not None and not valid.match(value):
                return False
            break
    return True


def _find_ok(args):
    """True when every `-word` of a find command line is a primary on the
    read-only lists. A value primary consumes the next word whatever it looks
    like; a word not starting with `-` is a start path (or a quoted `!`/`(`)."""
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        if word in _FIND_VALUES:
            if i >= len(args):
                return False
            i += 1
        elif word in _FIND_FLAGS or word == "-" or not word.startswith("-"):
            continue
        else:
            return False
    return True


def _plain_args_ok(program, args):
    """No option of a listed program writes a file, runs another program,
    follows a file forever or is unknown to its allow-list. `uniq`, `sort`,
    `file`, `test` and the other programs that are shell builtins or whose
    operands or options can write are deliberately NOT listed."""
    if program == "find":
        return _find_ok(args)
    return _options_ok(_OPTION_RULES[program], args, program != "tail")


def _read_only(command):
    """True only when `command` is wholly a pipeline or list of the listed
    read-only programs with plain literal words (see `_READ_ONLY_PROGRAMS`)."""
    parsed = _simple_commands(command)
    if not parsed:
        return False
    for argv, _redirects in parsed:
        (program, was_quoted), args = argv[0], [t for t, _ in argv[1:]]
        if was_quoted or program not in _READ_ONLY_PROGRAMS:
            return False
        if not _plain_args_ok(program, args):
            return False
    return True


def _read_payload():
    try:
        raw = sys.stdin.buffer.read()
    except (OSError, ValueError):
        return None
    if raw[:3] == b"\xef\xbb\xbf":
        raw = raw[3:]
    try:
        data = json.loads(raw.decode("utf-8")) if raw.strip() else {}
    except (UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def targets(data):
    """Every path a Write/Edit/MultiEdit/NotebookEdit call names."""
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        return []
    found = [tool_input.get(key) for key in ("file_path", "notebook_path")]
    for edit in tool_input.get("edits") or []:
        if isinstance(edit, dict):
            found.append(edit.get("file_path"))
    return [p for p in dict.fromkeys(found) if isinstance(p, str) and p]


def _under(path, directory):
    path, directory = os.path.normcase(path), os.path.normcase(directory)
    return path == directory or path.startswith(directory.rstrip(os.sep) + os.sep)


def _rel(path, top):
    """`path` relative to `top` with `/` separators, or None when outside."""
    try:
        rel = os.path.relpath(path, top)
    except ValueError:
        return None
    rel = rel.replace(os.sep, "/")
    return None if rel == ".." or rel.startswith("../") else rel


def classify(top, common, ticket, touch, approval, target, base):
    """(ok, reason) for one target path."""
    absolute = target if os.path.isabs(target) else os.path.join(base, target)
    real = role_write_guard._resolve_real_target(absolute)  # pylint: disable=protected-access
    named = os.path.normpath(absolute)
    real_rel, named_rel = _rel(real, top), _rel(named, top)
    if common and (_under(real, common) or _under(named, common)):
        return False, f"{target} is inside the git directory; never in scope"
    own = f".work/tickets/{ticket}/"
    checks = [r for r in (real_rel, named_rel) if r is not None]
    if not checks:
        return True, "outside the worktree"
    if all(os.path.normcase(r).startswith(os.path.normcase(own)) for r in checks):
        return True, "the ticket's own files"
    if real_rel is not None and all(crew_ticket.is_crew_write_allowed(r) for r in checks):
        return True, "crew bookkeeping"
    if real_rel is not None and all(crew_ticket.is_handoff_path(r) for r in checks):
        return True, "the session handoff note"
    if _refresh_artifact(top, real_rel, checks, approval):
        return True, "a refresh artifact of an approved ticket"
    if approval["status"] != "approved":
        return False, (f"{ticket}: {approval['why']}"
                       if approval["status"] in ("stale", "unaccepted")
                       else f"{ticket} has no approved plan")
    outside = [r for r in checks if not crew_ticket.in_touch(r, touch)]
    if real_rel is None and named_rel is not None:
        outside.append(f"{named_rel} -> {real} (outside the worktree)")
    if outside:
        return False, f"{outside[0]} is outside {ticket}'s spec ## Touch"
    return True, "in Touch"


def _refresh_artifact(top, real_rel, checks, approval):
    """Every judged path is a refresh artifact
    (`crew_refresh_check.REFRESH_ARTIFACT_PATHS`) AND the approval is current
    and from the user's prompt (module docstring, rule 6). A real path
    outside the worktree is never one, whatever the name says."""
    if approval["status"] != "approved":
        return False
    if real_rel is None:
        return False
    import crew_refresh_check  # pylint: disable=import-outside-toplevel
    dirs = crew_refresh_check.refresh_artifact_paths(top)
    return all(crew_refresh_check.is_refresh_artifact(r, dirs) for r in checks)


def confirm_store():
    """The double-confirmation receipts store, beside the machine config
    (`crew_humanonly.store_dir()` for the default config path). Spelled here
    so this guard imports neither `crew_state` nor `crew_humanonly`."""
    return os.path.join(os.path.expanduser("~"), ".claude", "crew", "confirm-config")


def protected(top, state, target, base):
    """True when `target` names crew's approval/ledger state, or bookkeeping
    a Write/Edit may never touch (module docstring, rule 2)."""
    absolute = target if os.path.isabs(target) else os.path.join(base, target)
    real = role_write_guard._resolve_real_target(absolute)  # pylint: disable=protected-access
    named = os.path.normpath(absolute)
    for path in (real, named):
        if state and _under(path, state):
            return True
        if _under(path, confirm_store()):
            return True
        rel = _rel(path, top)
        if rel is not None and os.path.normcase(rel) == os.path.normcase(SCOPE_BASE):
            return True
        if rel is not None and crew_ticket.is_crew_write_refused(rel):
            return True
    return False


def _autopilot_refusal(command, top):
    """Why a command naming `crew_autopilot.py approve` is refused, or None
    for the bare form while `approval_policy` allows it (module docstring)."""
    bare = _AUTOPILOT_BARE_RE.fullmatch(command)
    if not bare:
        return ("autopilot approval must be the bare command `python3 <path>/"
                "crew_autopilot.py approve --root . --ticket <id>`, nothing chained")
    ticket = bare.group(1)
    try:
        import crew_autopilot  # pylint: disable=import-outside-toplevel
        decision = crew_autopilot.approval_policy(top, ticket) if top else None
    except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-except
        return (f"could not tell whether autopilot.approval allows {ticket} "
                f"({type(exc).__name__}); only the user's /crew:approve approves")
    if isinstance(decision, dict) and decision.get("allow") is True:
        return None
    reason = decision.get("reason") if isinstance(decision, dict) else "could not tell"
    return f"autopilot.approval does not allow {ticket}: {reason}"


def _joined(command):
    """`command` as written, as bash joins its continuations, as PowerShell does,
    and as a bash that keeps carriage returns does (Git Bash drops them): to it a backslash
    before CRLF ends the command (CLDDEV-298). Every check runs on all four, so a newline
    that only continues the line never ends the span a check reads."""
    bash = _BASH_CONTINUATION_RE.sub("", command)
    return command, bash, _PS_CONTINUATION_RE.sub(" ", command), command.replace("\\\n", "")


def _as_written(reading, written):
    """True when `reading` is the command as given and joining changes nothing in it. A joined reading may not be what
    the shell runs (after an escaped backslash the newline is text), so it can add a refusal but never an allowance."""
    return isinstance(written, str) and all(text == reading for text in (written, *_joined(written)))


_QUOTE_RE = re.compile(r"[\"'\\]")
# crew 1.3.208: a file merely named after the script (`verify-trust-explained.html`)
# is not the script when the WHOLE command, as written, is one literal read or copy
# command of the shell it is for, with only the options listed here. Python runs a
# file whatever its extension, so anywhere else the name stays the script. Each
# shell has its own list: a cmdlet is not read for Bash, nor an alias for PowerShell.
# A variable or wildcard operand of a Bash program may become an option, so a program
# is listed only when NONE of its options runs a program, and, `cp` apart, none
# writes a file. That leaves out `grep` (its pager, see `_OPTION_RULES`), `file`
# (it compiles a magic file) and everything that moves or deletes. A PowerShell
# variable is bound as a value and never becomes a parameter. Why each option is safe:
# - ls: `1AadhlRrSt` choose, sort and lay out the listing.
# - cat: `n` numbers the printed lines.
# - cp: `n` never overwrites, `p` keeps the source's mode and times, `v` prints names.
# - Get-ChildItem: `-File`, `-Name` and `-Recurse` choose what is listed.
# - Get-Content: `-Raw` reads the text as one string.
# The rest take no option. An alias, function or PATH entry that already exists can
# still change what a listed name runs. This reads text; it is not a sandbox.
_FILE_COMMAND_OPTIONS = {
    "Bash": {"ls": "1AadhlRrSt", "cat": "n", "head": "", "tail": "", "cp": "npv"},
    "PowerShell": {"get-childitem": ("-file", "-name", "-recurse"), "get-item": (),
                   "get-content": ("-raw",), "copy-item": ()},
}
# One operand: wholly bare, or wholly inside one pair of quotes. A variable is only
# `$NAME` at the start, alone or before a separator; a colon is only a drive's. A
# backslash is a separator in PowerShell alone (bash's is an escape). Everything else
# (a parenthesis, brace, backtick, redirect, comma, `~`, `@`, `[`, a control or
# non-ASCII character, quotes joined to other text) cannot be read here.
_OPERAND_START = r"(?:\$[A-Za-z_][A-Za-z0-9_]*(?=[/{sep}]|$)|[A-Za-z]:(?=[/{sep}]))?"
_OPERAND_RES = {
    tool: (re.compile(_OPERAND_START.format(sep=sep) + rf"[A-Za-z0-9_./*?{sep}-]*", re.ASCII),
           re.compile(_OPERAND_START.format(sep=sep) + rf"[A-Za-z0-9_./*? {sep}-]*", re.ASCII),
           re.compile(rf"(?:[A-Za-z]:(?=[/{sep}]))?[A-Za-z0-9_./*? {sep}-]*", re.ASCII))
    for tool, sep in (("Bash", ""), ("PowerShell", r"\\"))}
_COMMAND_WORDS_RE = re.compile(r"\"[^\"']*\"|'[^\"']*'|[^ \"']+")
_LITERAL_EXTENSION_RE = re.compile(r"[a-z0-9]+")
# What may run a file or a command string: an interpreter or shell by any version
# suffix, a runner, PowerShell's call and expression cmdlets. Read on every word of
# a command, not only the first, so `xargs python3`, `% { python ... }` and
# `iex "python ..."` count.
_RUNNER_RE = re.compile(r"^(?:python[\w.-]*|py|pypy[\w.-]*|(?:ba|z|da|k|a)?sh|pwsh|powershell|uvx?|"
                        r"pipx|xargs|exec|source|iex|invoke-expression|invoke-command|icm|"
                        r"start-process|saps|start|invoke-item|ii)(?:\.exe)?$", re.IGNORECASE)
# Shell words a command word may follow (`then $py ...`, `! ./x ...`).
_SHELL_KEYWORDS = frozenset({"if", "then", "elif", "else", "while", "until", "do", "!", "%"})
# The property shapes main's `.p` check misreads as a wildcard script: the `[`, `*`
# and `.p` are an index or Markdown bold around a property, not a file pattern.
# PowerShell's alone: Bash runs the bold "property" as a command and a substitution
# (fix round 3, the owner's "PowerShell only"). Each is one exact text from the
# start of the command (where the shape holds a quote, so no string opened earlier
# can end inside it): a tracer or runner in front, a nested command or a variable
# command word never matches. Group 1, the `foreach (...) {`, is kept and judged. A
# property starting with `py` is not one. The cast property passed to any `Add-*`
# command is not a shape: that command may be any function or cmdlet, so it is
# refused as main refuses it (fix round 3, the owner's "Remove exception").
_PROPERTY = r"\$[A-Za-z_]\w*{index}(?:\.(?![Pp][Yy])[A-Za-z_]\w*)+"
_PLAIN_PROPERTY = _PROPERTY.format(index="")
_FOREACH = r"foreach ?\([^\"'`{};&\r\n]*\) ?\{ "
_BOLD_PROPERTY_RE = re.compile(
    r"(\A)\$[A-Za-z_]\w* \| ForEach-Object \{ \"- \*\*\$\(" + _PLAIN_PROPERTY
    + r"\)\*\*(?= )", re.ASCII)
_INDEXED_PROPERTY_RE = re.compile(
    r"(\A" + _FOREACH + r")Add-Content [\w./-]+ \(\"[^\"'$`();&|\r\n]*\" -f "
    + _PROPERTY.format(index=r"\[[0-9]+\]") + r",(?= )", re.ASCII)
# A PowerShell type literal at the start of a word or after `(`, `=`, `,` (`[void][A.B.Parser]::
# ParseFile($f)`, `[ref]$e`): as a bracket wildcard it makes a word with `.P` beside a variable.
# Only a few type names and dotted `A.B` names count; a class (`[v]`, `[a-z]`) and any bracket
# that follows path text (`ver[int]fy`) stay a wildcard.
_TYPE_LITERAL_RE = re.compile(
    r"()(?<![\w./\\-])\[(?:void|ref|string|int|long|bool|object|xml|regex|datetime|"
    r"pscustomobject|[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)(?:\[\])?\]"
    r"(?=::|\[|\$)", re.IGNORECASE)
_PROPERTY_SHAPE_RES = {
    "Bash": (),
    "PowerShell": (_BOLD_PROPERTY_RE, _INDEXED_PROPERTY_RE, _TYPE_LITERAL_RE),
}
# What only prints or stores its words (fix round 3): a runner word among them is
# text, unless a substitution or block opens it (`_segment_kind`), or a later
# segment of the same pipeline runs what it prints (review 4: `_runs_by_segment`).
_TEXT_COMMANDS = frozenset({"echo", "printf", "write-output", "write-host", "write-information",
                            "write-verbose", "write-warning", "write-debug"})
# A PowerShell method that only builds text or a list (`$sb.AppendLine(...)`, also
# after a cast such as `[void]`). Any other method may run code, and counts as a run;
# so does every static call on a type held in a variable (`$t::Name(`), whatever its
# name (review 4). Group 1 is `.` or `::`, group 2 the method. The variable's name
# takes every `::name` that follows it directly, so the member chain starts with a
# `.name` or an index: one way to read each word, and no backtracking over a long
# run of `::name` (review 5). The words it matches are the same.
_TEXT_METHODS = frozenset({"add", "append", "appendformat", "appendline", "insert"})
_PS_METHOD_RE = re.compile(r"(?:\[[A-Za-z_][\w.]*\])?\$[A-Za-z_][\w:]*"
                           r"(?:(?:\.[A-Za-z_]\w*|\[[^\]]*\])(?:(?:\.|::)[A-Za-z_]\w*|\[[^\]]*\])*)?"
                           r"(\.|::)([A-Za-z_]\w*)\(", re.ASCII)
_PS_TARGET = r"\$[A-Za-z_][\w:]*(?:\.[A-Za-z_]\w*|\[[^\]]*\])*"
_PS_ASSIGNMENT_RE = re.compile(r"(" + _PS_TARGET + r")(?:[-+*/%]|\?\?)?=(?!=)(.*)",
                               re.ASCII | re.DOTALL)
_PS_ASSIGNMENT_OPS = frozenset({"=", "+=", "-=", "*=", "/=", "%=", "??="})
# A dot glued to what it sources or runs (`.$x`, `."path"`, `.(...)`): review 4.
_GLUED_DOT_RE = re.compile(r"\.[\"'$`(]")
# The option whose value is a whole command line (`env -S "prog args"`).
_SPLIT_OPTIONS = ("-S", "--split-string")
# How many words after an opener are read for its command (review 4, finding 6): a
# line of thousands of brackets is then read in a time that grows with its length,
# not with its square. A command word further off than this counts as a run.
_OPENED_WORDS = 32
# How much of one word is read after an opener that stands inside it (review 5,
# finding 1): a long word of data (a JSON body in quotes) holds thousands of
# openers, and reading the rest of the word once for each took the square of its
# length. A longer rest is not read: could not tell, so it counts as a run.
_OPENED_HEAD = 256
# How many characters of words the openers of one reading read between them
# (review 6, finding 2): thousands of openers glued into a few words all read the
# same following words, so one long word among those was read once for each. Past
# this no opener is read: could not tell, so its segment counts as a run. One
# count for the whole reading, since a line of many segments spends it in each.
_OPENED_CHARS = 500_000
# What one command does: runs a file or a command string, only prints or holds its
# words (which run when a later segment of the pipeline runs them), or neither.
_RUNS, _TEXT, _NOTHING = "runs", "text", "nothing"


def _pairs(raws):
    """Whitespace words as (the word without outer quotes and brackets, the
    word as written), empty ones dropped."""
    pairs = [(t.strip("()\"'`{}"), t) for t in raws]
    return [(t, raw) for t, raw in pairs if t]


def _words(text):
    """`_pairs` of `text`'s whitespace words."""
    return _pairs(text.split())


def _read_before(words):
    """For each k up to len(words), the characters a reading of the words before
    word k takes: a word that strips to nothing is not read."""
    before = [0]
    for token, raw in words:
        before.append(before[-1] + (len(raw) if token else 0))
    return before


_RUNNER_WORDS = {}


def _is_runner(token):
    """True when a word names a runner. Remembered (review 5, finding 1):
    every opener in a segment asks about the same following words."""
    known = _RUNNER_WORDS.get(token)
    if known is None:
        if len(_RUNNER_WORDS) >= 4096:
            _RUNNER_WORDS.clear()
        known = _RUNNER_WORDS[token] = bool(_RUNNER_RE.match(_basename(token)))
    return known


def _openers(text, tool):
    """Where a command starts inside `text`, one whole reading of a command:
    after `$(` (not in single quotes), after `(` or `{` outside quotes, and in
    Bash after a backtick (a substitution there; PowerShell's backtick is an
    escape). Bash escapes with a backslash, PowerShell with a backtick. Quotes
    are followed across the whole reading and never restart at a separator
    (review 4), and Bash's `$'...'` takes a backslash escape. A quote that never
    closes (an apostrophe in a comment) hides what follows it here, not from the
    guard: `_runs_in_either_reading` judges the reading again, all quotes deleted."""
    escape = "\\" if tool == "Bash" else "`"
    quote, dollar, index, found = None, None, 0, []
    while mark := scope_data.OPENER_MARK_RE.search(text, index):
        index = mark.start()
        char = text[index]
        if quote == "'":
            quote = None if char == "'" else quote
        elif quote == "$'":
            if char == "\\":
                index += 1
            elif char == "'":
                quote = None
        elif char == escape:
            index += 1
        elif text.startswith("$(", index):
            found.append(index + 2)
            index += 1
        elif char == "$":
            dollar = index
        elif char == "`" and tool == "Bash":
            found.append(index + 1)
        elif char in "({" and quote is None:
            found.append(index + 1)
        elif char == '"':
            quote = None if quote == '"' else '"'
        elif char == "'" and quote is None:
            quote = "$'" if tool == "Bash" and dollar == index - 1 else "'"
        index += 1
    return found


def _wrapper_carries_command(words):
    """True when a word in front of the command word (`_first_word_index`
    skips a wrapper, its options and their values) may itself be what runs
    (review 4): a runner name, alone or as an option's value (`-Sname`,
    `--option=name`), or a variable or path as the split-string option's
    value, which is a command line. The value of `-u` is a variable's or a
    user's name, never a command (`env -u PYTHONPATH`)."""
    split, named = False, False
    for token, _raw in words:
        if _ASSIGNMENT_RE.match(token) or named:
            named = False
            continue
        named = token == "-u"
        if token in _SPLIT_OPTIONS:
            split = True
            continue
        values = [token]
        if token.startswith("-"):
            _name, equals, value = token.partition("=")
            values = [value] if equals else [token[2:]] if token[1:2] != "-" else []
            split = split or token.startswith(_SPLIT_OPTIONS)
        values = [value.strip("\"'") for value in values if value]
        if any(_is_runner(value) for value in values):
            return True
        if split and any(value.startswith(("$", "`")) or re.search(r"[/\\]", value)
                         for value in values):
            return True
        split = False
    return False


def _command_kind(words, tool, called=False, beyond=False, cut=False):  # pylint: disable=too-many-return-statements
    """What one command (`_pairs`), read for `tool`, does: `_RUNS`, `_TEXT`
    or `_NOTHING`. `called` is a PowerShell command after the `&` call
    operator. `beyond` and `cut` are for a command read from a bounded number
    of words (`_OPENED_WORDS`): a runner word stands past them, and there are
    words past them. See `_runs_by_segment`."""
    skip = 0
    while skip < len(words) and words[skip][0].lower() in _SHELL_KEYWORDS:
        skip += 1
    words = words[skip:]
    first = _first_word_index([t for t, _ in words])
    if _wrapper_carries_command(words[:first]):
        return _RUNS
    if first is None:
        # No command word in the words read: with more past them, could not tell.
        return _RUNS if cut else _NOTHING
    (word, raw), rest = words[first], words[first + 1:]
    if word == "." or _GLUED_DOT_RE.match(word) or _is_runner(word):
        return _RUNS
    if tool == "PowerShell" and not called:
        glued = _PS_ASSIGNMENT_RE.fullmatch(raw)
        if glued:
            return _command_kind(_words(glued.group(2)) + rest, tool, beyond=beyond, cut=cut)
        if re.fullmatch(_PS_TARGET, raw, re.ASCII) and rest and rest[0][1] in _PS_ASSIGNMENT_OPS:
            return _command_kind(rest[1:], tool, beyond=beyond, cut=cut)
        method = _PS_METHOD_RE.match(raw)
        if method:
            builds_text = method.group(1) == "." and method.group(2).lower() in _TEXT_METHODS
            return _TEXT if builds_text else _RUNS
        if raw[0] in "\"'" or word.startswith("$"):
            # A string or a value is an expression: PowerShell runs no command word there.
            return _TEXT
    if word.lower() in _TEXT_COMMANDS:
        return _TEXT
    if beyond or any(_is_runner(t) for t, _ in rest):
        return _RUNS
    if word.startswith("$") or re.search(r"[/\\]", word):
        return _RUNS
    return _TEXT if tool == "PowerShell" and word[0] in "[_" else _NOTHING  # a cast is a value


def _segment_kind(segment, openers, tool, called, left):
    """`_command_kind` of one segment, or `_RUNS` when a command one of its
    `openers` (offsets into it, from `_openers`) starts may run something.
    Each opened command is read from its first `_OPENED_WORDS` words, with one
    lookup for a runner word past them. An opener inside a word is read with
    the rest of that word as its first word, up to `_OPENED_HEAD` characters;
    past that the command word cannot be told, and counts as a run. `left`
    is a one-item list, the characters of words the openers of this reading
    may still read (`_OPENED_CHARS` at its start): each opener takes its own
    off it, and once it is spent the segment of any opener counts as a run."""
    held = False  # an opened command holds text, so the segment does too (CLDDEV-294)
    spans = [match.span() for match in re.finditer(r"\S+", segment)]
    # Each word is stripped once, here, however many openers read it.
    words = [(segment[start:end].strip("()\"'`{}"), segment[start:end]) for start, end in spans]
    if openers:
        # runner_from[k]: a runner word stands at or after word k.
        runner_from = [False] * (len(words) + 1)
        for index in range(len(words) - 1, -1, -1):
            runner_from[index] = runner_from[index + 1] or _is_runner(words[index][0])
        starts = [start for start, _ in spans]
        read_to = _read_before(words)
        for opener in openers:
            index = bisect.bisect_right(starts, opener)
            # The opener may stand inside a word (`"$(tool`): its tail is the first word.
            end = spans[index - 1][1] if index else opener
            if end - opener > _OPENED_HEAD:
                return _RUNS
            head = _pairs([segment[opener:end]]) if end > opener else []
            stop = min(index + _OPENED_WORDS, len(words))
            left[0] -= sum(len(raw) for _, raw in head) + read_to[stop] - read_to[index]
            if left[0] < 0:
                return _RUNS
            kind = _command_kind(head + [pair for pair in words[index:stop] if pair[0]], tool,
                                 beyond=runner_from[stop], cut=stop < len(words))
            if kind == _RUNS:
                return _RUNS
            held = held or kind == _TEXT
    kind = _command_kind([pair for pair in words if pair[0]], tool, called)
    return _TEXT if held and kind == _NOTHING else kind


def _unknown_shell_runs(segment):
    """`_runs_by_segment` for one segment when the shell is not one the guard
    knows: a runner word anywhere, or a variable or path command word."""
    tokens = [t for t, _ in _words(segment)]
    if any(_is_runner(t) for t in tokens):
        return True
    skip = 0
    while skip < len(tokens) and tokens[skip].lower() in _SHELL_KEYWORDS:
        skip += 1
    tokens = tokens[skip:]
    first = _first_word_index(tokens)
    return first is not None and (tokens[first].startswith("$")
                                  or bool(re.search(r"[/\\]", tokens[first])))


def _runs_by_segment(text, tool):
    """Whether each segment of `text` (one reading, split at newlines, `;`,
    `&` and `|`) may run a file or a command string, in order. For a shell the
    guard knows, a segment runs when it holds: a runner word as the command
    word, in front of it (a wrapper's option value), or anywhere in a command
    that is not a text command (`echo`, `Write-Output`); a variable command
    word (Bash, or PowerShell after `&`) or a path run directly (`/tmp/p`,
    `C:\\x\\p.exe`); a dot-source, glued or not; a PowerShell method that is
    not a text method, or any static call on a variable type; what a
    PowerShell assignment assigns, when that is a command; or any command a
    substitution or block opens (`$(python ...)`, `{ python ...`). Review 4
    adds: a text command, or a PowerShell string or value, runs when a later
    segment of the same pipeline runs (`echo ... | sh`). Without a known
    shell, `_unknown_shell_runs`."""
    parts = re.split(r"([\n;&|])", text)
    segments, separators = parts[0::2], [""] + parts[1::2]
    if tool not in ("Bash", "PowerShell"):
        return [_unknown_shell_runs(segment) for segment in segments]
    openers = _openers(text, tool)
    kinds, start, taken, left = [], 0, 0, [_OPENED_CHARS]
    for segment, separator in zip(segments, separators):
        end = start + len(segment)
        mine = []
        while taken < len(openers) and openers[taken] <= end:
            mine.append(openers[taken] - start)
            taken += 1
        kinds.append(_segment_kind(segment, mine, tool, separator == "&", left))
        start = end + 1
    runs = [kind == _RUNS for kind in kinds]
    # Back to front: `downstream` is whether the next segment with words, or one it
    # pipes into, runs. A pipe is a `|` right after this segment; `||` and `|&` read
    # as one too, and a newline after `|` continues the pipeline in both shells.
    following, downstream = None, False
    for index in range(len(kinds) - 1, -1, -1):
        if not segments[index].strip():
            continue
        piped = following is not None and separators[index + 1] == "|"
        downstream = piped and (runs[following] or downstream)
        runs[index] = runs[index] or (kinds[index] == _TEXT and downstream)
        following = index
    return runs


def _runs_in_either_reading(written, bare, tool):
    """`_runs_by_segment` of a reading as written OR of the same reading with
    its quotes deleted (`bare`), segment by segment (review 4): a runner word
    a shell joins from quoted pieces is a runner, and nothing a quote hides
    from the first reading is hidden from the second. A quote is never a
    separator, so both split into the same segments; if they ever did not, the
    empty answer makes `_wildcard_script_refusal` read every segment as
    running."""
    first, second = _runs_by_segment(written, tool), _runs_by_segment(bare, tool)
    if len(first) != len(second):
        return []
    return [one or other for one, other in zip(first, second)]


# Python runs a .pyc/.pyo and a zipapp (.pyz) as a script; .pyd is read as Python
# too, as the guard did before 1.3.208 (review round 1).
_PY_EXTENSIONS = ("py", "pyw", "pyc", "pyo", "pyd", "pyz")


def _last_extension(base):
    """The extension of a path part: the text after its last dot OUTSIDE a
    glob bracket expression (`v*.p[!.]` -> `p[!.]`), or None when it has no
    such dot. An unclosed `[` reads the rest as literal, as a shell does."""
    depth, dot = False, None
    for index, char in enumerate(base):
        if char == "[" and not depth and "]" in base[index + 2:]:
            depth = True
        elif char == "]" and depth:
            depth = False
        elif char == "." and not depth:
            dot = index
    return None if dot is None else base[dot + 1:]


def _may_name_python(token):
    """True when a wildcard word may expand to a Python file. Only the last
    path part's extension decides, and it may: a pattern matching a Python
    extension (`.py`, `.p*`, `.[p]y`, `.p[!.]`, `.pyc`, `.pyz`, `.pyd`), or any
    variable or substitution in it (`.$E`, `.p$E`). A last part with no dot is
    read as main reads it (`.p` anywhere in the word: `/tmp/.py/v*`). This adds
    to main's `.p` check, and only where something runs: `cp *.* "$DST"` and
    `echo "**Done.** $X"` run nothing."""
    base = _QUOTE_RE.sub("", re.split(r"[\\/]", token)[-1]).lower()
    ext = _last_extension(base)
    if ext is None:
        return ".p" in token.lower()
    # A variable or substitution may expand to anything, so only the text before
    # it must be able to begin a Python extension (`.$E`, `.p$E`, not
    # `.AppendLine("`n`).
    expansion = re.search(r"[$`]", ext)
    if expansion:
        ext = ext[:expansion.start()] + "*"
    # A reversed range (`[z-a]`) is read differently by each Python and shell, and
    # fnmatch raises on some supported Pythons: either way it may be Python (fix
    # round 3).
    if any(low > high for body in re.findall(r"\[[!^]?(\]?[^\]]*)\]", ext)
           for low, high in re.findall(r"(.)-(.)", body, re.DOTALL)):
        return True
    try:
        return any(fnmatch.fnmatchcase(name, ext) for name in _PY_EXTENSIONS)
    except (re.error, ValueError, IndexError):
        return True


def _operand(word, tool):
    """The text of one operand with its quotes removed, or None when the word
    cannot be read for certain (`_OPERAND_RES`)."""
    bare, double, single = _OPERAND_RES[tool]
    if word[0] == '"':
        return word[1:-1] if double.fullmatch(word[1:-1]) else None
    if word[0] == "'":
        return word[1:-1] if single.fullmatch(word[1:-1]) else None
    return word if bare.fullmatch(word) else None


_STORE_NAMES = (TRUST_STORE_NAME, TRUST_STORE_NAME + ".lock")


def _may_name_store(part):
    """True when one path part, literal or a `*`/`?` pattern, may be the trust
    store or its lock, ignoring case (fix round 3). Read by hand, so no
    pattern raises; a bracket, brace or more than four `*` reads as may."""
    if re.search(r"[\[\]{}]", part) or part.count("*") > 4:
        return True
    if _short_store(part):
        return True
    pattern = "".join(".*" if char == "*" else "." if char == "?" else re.escape(char)
                      for char in part)
    return any(re.fullmatch(pattern, name, re.IGNORECASE | re.DOTALL) for name in _STORE_NAMES)


def _names_another_file(path, tool):
    """True when an operand holding the trust name or a wildcard can only be a
    file that is not Python and not the trust store: its last part has a
    literal extension that is not a Python one, it holds no `.py`, a trust
    name is nowhere but in that last part, and that part cannot match the
    store or its lock (`_may_name_store`), as a source or a destination. A bare
    name (`verify_trust`) has no extension, so it is not one."""
    parts = re.split(r"[/\\]" if tool == "PowerShell" else r"/", path.lower())
    _stem, dot, extension = parts[-1].rpartition(".")
    if not dot or not _LITERAL_EXTENSION_RE.fullmatch(extension):
        return False
    if extension in _PY_EXTENSIONS or ".py" in path.lower():
        return False
    if _may_name_store(parts[-1]):
        return False
    return not any(_TRUST_NAME_RE.search(part) for part in parts[:-1])


def _plain_file_command(written, tool):
    """True when `written`, the command exactly as given and never a joined or
    quote-stripped reading of it, is one read or copy command that
    `_FILE_COMMAND_OPTIONS` lists for `tool`: a literal bare first word, only
    the listed options, operands `_operand` can read, and each one holding the
    trust name or a wildcard naming another file (`_names_another_file`).
    Anything else, an unknown tool included, is False: no exemption."""
    commands = _FILE_COMMAND_OPTIONS.get(tool)
    words = _COMMAND_WORDS_RE.findall(written)
    # The words must be the whole text, one or more plain spaces between them.
    if not commands or not words or re.sub(r" +", " ", written.strip(" ")) != \
            re.sub(r" +", " ", " ".join(words)):
        return False
    name = words[0].lower() if tool == "PowerShell" else words[0]
    if name not in commands:
        return False
    options = commands[name]
    for word in words[1:]:
        path = _operand(word, tool)
        if path is None:
            return False
        if path.startswith("-"):
            allowed = (path.lower() in options if tool == "PowerShell" else
                       len(path) > 1 and all(letter in options for letter in path[1:]))
            if not allowed:
                return False
        elif (_TRUST_NAME_RE.search(path) or _GLOB_SCRIPT_RE.search(path)) \
                and not _names_another_file(path, tool):
            return False
    return True


def _without_property_shapes(text, tool):
    """`text` with each property shape of `tool` (`_PROPERTY_SHAPE_RES`)
    replaced by a plain word. Unchanged for an unknown tool, and when a runner
    word stands anywhere in the text."""
    if any(_RUNNER_RE.match(_basename(word.strip("()\"'`{}")))
           for word in re.split(r"[\s;&|]+", text)):
        return text
    for shape in _PROPERTY_SHAPE_RES.get(tool, ()):
        text = shape.sub(r"\g<1>_", text)
    return scope_data.without_plain_members(text, tool)


# CLDDEV-179/186: the words of ONE plain command from a short list of reading
# commands are text, so a grep pattern, a `git log --grep` or a `gh pr list --search` that
# names the store, the trust verbs or a run-time import changes nothing. `git commit` is
# not on the list (it writes and runs hooks). Only its literal message is data. Plain means the
# whole command is a single simple command: a listed program first, then only literal
# words (`_PLAIN_COMMAND_RE`). No pipe, chain, newline, redirect, bracket, comment, escape,
# variable, substitution or non-ASCII character can appear, and no wrapper or `cd` can come
# first. Anything else is read as code, as before.
_PLAIN_COMMAND_RE = re.compile(
    r"(?:[\w \t./:=,+@%~^-]"         # an unquoted word character (a glob is not one)
    r"|'[ -&(-~]*'"                  # '...': printable ASCII but '
    r"|\"[ !#%-\[\]-_a-~]*\")+",     # "...": printable ASCII but " $ \ `
    re.ASCII)
# Options that make a git command write a file or run a program.
_GIT_RUNNING_OPTIONS_RE = re.compile(r"--output|--ext-diff|--textconv|--open-files-in-pager|-O")
_GIT_TEXT_SUBCOMMANDS = scope_data.GIT_TEXT_SUBCOMMANDS
_TEXT_PROGRAMS = {
    **{name: lambda args: True for name in ("grep", "egrep", "fgrep", "cat", "head", "tail",
                                             "wc", "ls")},
    # Both options can launch programs.
    "rg": lambda args: not any(a.startswith(("--pre", "--hostname-bin")) for a in args),
    # A subcommand that only reads, first (`-c alias.x=!cmd` is not), and none of the
    # options above that write a file or run a program.
    "git": lambda args: bool(args) and args[0] in _GIT_TEXT_SUBCOMMANDS
    and not any(_GIT_RUNNING_OPTIONS_RE.match(a) for a in args),
    "gh": lambda args: len(args) >= 2 and args[0] in ("pr", "issue")
    and args[1] in ("view", "list", "diff", "checks"),
}


_TEXT_ONLY_LIMIT = scope_data.TEXT_ONLY_LIMIT


def _text_only_command(written, tool):
    """True when `written`, the whole Bash command as given, is one `_TEXT_PROGRAMS`
    command on literal words (`_PLAIN_COMMAND_RE`). PowerShell and an unknown shell are
    never text (their quoting is not read). Nor is a command past `_TEXT_ONLY_LIMIT`
    characters: `shlex` slows down faster than the command grows, and a hook that runs
    out of time allows (CLDDEV-215 review 5)."""
    if tool != "Bash" or not isinstance(written, str) or len(written) > _TEXT_ONLY_LIMIT \
            or not _PLAIN_COMMAND_RE.fullmatch(written):
        return False
    try:
        words = shlex.split(written)
    except ValueError:
        return False
    check = _TEXT_PROGRAMS.get(words[0]) if words else None
    return bool(check) and check(words[1:])


_PYTEST_RUN = re.compile(
    r"[ \t]*(?:[A-Za-z_]\w*=[^\s;&|({]*[ \t]+)*(?:timeout[ \t]+\d+[ \t]+)?"
    r"(?:py\.?test|python[0-9.]*(?:\.exe)?[ \t]+"
    r"(?:(?:-[IBuEsSOq]+[ \t]+)*-m[ \t]+pytest|plugin/crew/tests/pytest_rule\.py))(?=[ \t])")
_TEST_MODULE = re.compile(r"test_\w*\.py")


def _pytest_mentions(text):
    """Index only hits in test basenames. Scan each segment and word once."""
    positions = set()
    for segment in re.finditer(r"[^\n;&|({]+", text):
        runner = _PYTEST_RUN.match(text, *segment.span())
        if not runner:
            continue
        for word in re.finditer(r"[^\s<>)}]+", segment.group()):
            path = word.group()
            end = segment.start() + word.end()
            if len(path) >= 2 and path[0] in "'\"" and path[-1] == path[0]:
                path = path[1:-1]
                end -= 1
            base = path.rsplit("/", 1)[-1]
            if _TEST_MODULE.fullmatch(base):
                positions.update(hit.start() for hit in _TRUST_NAME_RE.finditer(text, end - len(base), end))
    return positions


_IMPORT_CALL_RE = re.compile(r"\b(?:import_module|__import__|run_module|run_path|importlib\.reload)\s*\(")
_LITERAL_ARG_RE = re.compile(r"""\s*(?:'[^'\\%\n]*'|"[^"\\%\n]*")\s*[,)]""")
_IMPORT_WRITER_RE = re.compile(r"\brun_name\s*=")
_IMPORT_ASSEMBLY_RE = re.compile(
    r"""(?:'[^'\n]*'|"[^"\n]*")\s*['"]|['"]\s*\[|\.(?:join|format|replace)\s*\("""
    r"""|\b[frbFRB]+['"][^'"\n]*\{|%|\b(?:bytes|chr)\s*\(""")
class _PathReadText:  # pylint: disable=too-few-public-methods
    """`\\bPath\\s*\\([^)]*\\)\\.read_text\\b` in one pass: as a regex each `Path(` scanned on
    to its `)`, and 60,000 took 17 s (review 6). The `Path(`s before one `)` share it."""
    _OPEN, _CLOSE = re.compile(r"\bPath\s*\("), re.compile(r"\)\.read_text\b")

    def search(self, text, pos=0, endpos=None):
        end, close = len(text) if endpos is None else min(endpos, len(text)), -1
        for hit in self._OPEN.finditer(text, pos, end):
            if close < hit.end():
                close = text.find(")", hit.end(), end)
                if close < 0:
                    return None
                if self._CLOSE.match(text, close, end):
                    return True
        return None


_IMPORT_READ_RE = _Either(
    re.compile(r"\b(?:input\s*\(|sys\.stdin|open\s*\(|os\.environ|getenv\s*\(|sys\.argv)"),
    _PathReadText())


# No leading word boundary: deleting quotes and backslashes can remove one, and a decoy call
# elsewhere in the command must not hide a spliced one.
_IMPORT_SPLICE_RE = re.compile(
    r"(?P<name>import_module|__import__|run_module|run_path|importlib\.reload)\s*\(")


_ANSI_PIECE_RE = re.compile(r"\\(?:x[0-9a-fA-F]{1,2}|u[0-9a-fA-F]{1,4}|U[0-9a-fA-F]{1,8}|[0-7]{1,3}|.)|.", re.DOTALL)


def _ansi_char(piece):
    """The character one `$'..'` piece stands for (an unknown escape is itself)."""
    if len(piece) < 2:
        return piece
    body = piece[1:]
    if body[0] in "xuU" and len(body) > 1:
        return chr(int(body[1:], 16)) if int(body[1:], 16) <= 0x10FFFF else "?"
    if body.isdigit() and body[0] in "01234567":
        return chr(int(body, 8) & 0xFF)
    return {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
            "e": "\x1b"}.get(body, body)


class _Reading:
    """One command as a shell reads it, built by a left-to-right scan (CLDDEV-215).
    `chars` are the characters the shell leaves, `origins` where each stood in the
    command, `literal` False for the ones that are still syntax (a word break, a
    brace). `quotes`, `slashes` and `escapes` hold the origins of what the shell
    removed or decoded: a quote mark, a backslash, an ANSI-C escape. `balanced` is False
    when the scan ended inside a quote or an expansion; `ambiguous` when bash and its
    POSIX mode read a quote in it differently."""

    def __init__(self):
        self.chars, self.origins, self.literal = [], [], []
        self.quotes, self.slashes, self.escapes = [], [], []
        self.balanced, self.ambiguous = True, False

    def put(self, char, at, literal=True):
        self.chars.append(char)
        self.origins.append(at)
        self.literal.append(literal)

    def extend(self, text, start, end):
        """Put `text[start:end]` as quoted characters in one step."""
        self.chars.extend(text[start:end])
        self.origins.extend(range(start, end))
        self.literal.extend([True] * (end - start))

    def word_start(self):
        return not self.chars or (self.chars[-1] == " " and not self.literal[-1])

    def break_word(self, at):
        if not self.word_start():
            self.put(" ", at, False)

    def text(self):
        return "".join(self.chars)


_BASH_BREAKS = frozenset(" \t\r\n;&|<>()")
_BASH_ESCAPABLE = frozenset("$`\"\\")
_PS_SINGLE = "'\u2018\u2019\u201a\u201b"
_PS_DOUBLE = "\"\u201c\u201d\u201e"
_BRACE_RANGE_RE = re.compile(r"(-?\d+|[A-Za-z])\.\.(-?\d+|[A-Za-z])(?:\.\.(-?\d+))?")
_BRACE_LIMIT = 64
_JOINABLE_RE = re.compile("[\\\\'\"{\u2018-\u201e]")  # what a shell can remove or expand
_HEREDOC_RE = re.compile(r"""<<(-?)[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|\\?([A-Za-z_][\w.-]*))""")
_BASH_DOUBLE_STOP_RE = re.compile(r'["\\$`]')
_PS_SINGLE_STOP_RE = re.compile(f"[{_PS_SINGLE}]")
_PS_DOUBLE_STOP_RE = re.compile(f"[{_PS_DOUBLE}`$]")
# Characters one command's readings, words and brace variants may scan in all (CLDDEV-215
# review 5): about a second here. Past it the command is refused, never allowed.
_SCAN_BUDGET = 3_000_000
_HEREDOC_COST = 200  # a here-document's closing pattern is compiled
_SCAN_OVER = "over budget"


class _OverBudget(Exception):
    pass


class _Budget:
    """One work budget shared by every reading, word and brace variant of a command."""

    def __init__(self, units):
        self.left = units

    def spend(self, units):
        self.left -= units
        if self.left < 0:
            raise _OverBudget


_PATTERN_EXPANSION_RE = re.compile(r"!?(?:\w+|[@*#?$!-])(?:\[[^\]\n]{0,80}\])?[#%/^,]")


def _heredoc_end(text, start, dash, word):
    """Where the body of a here-document that starts at `start` ends, and where the
    command goes on after its closing line. An unclosed one runs to the end."""
    tabs = r"\t*" if dash else ""
    closing = re.compile(rf"^{tabs}{re.escape(word)}\r?$", re.MULTILINE).search(text, start)
    return (closing.start(), closing.end()) if closing else (len(text), len(text))


def _bash_reading(text, budget, posix=False, _ANSI_PIECE_RE=_ANSI_PIECE_RE, _ansi_char=_ansi_char):  # pylint: disable=too-many-branches,too-many-statements
    """`text` as bash reads it. States: unquoted `u`, single `s`, double `d`, ANSI-C `a`.
    A backslash is removed where bash removes it: unquoted, and in double quotes only before
    `$`, a backtick, `"`, `\\` or a newline (a backslash-newline goes with its newline). A
    `$'` opens ANSI-C and a `$"` a locale string only unquoted. `$(..)`, `${..}` and backticks
    start a fresh unquoted reading; `#` at a word start comments out the line. A `${..}`
    closes at its first unquoted `}` (bash counts no inner `{`). In a double-quoted `${..}`
    with no pattern operator, bash pairs a `'` but keeps both marks; its POSIX mode (`sh`)
    reads the `'` as a plain character (`posix`). A here-document body is read on its own,
    so an apostrophe in it cannot change how the command after it is read. Quoted runs are
    copied in one step, so the scan costs one pass."""
    budget.spend(len(text))
    out, stack, state, index, kept = _Reading(), [], "u", 0, False
    heredocs, body = [], ()  # pending (dash, word); (end, resume, stack) inside a body
    while index < len(text) or body:
        if body and index >= body[0]:
            state, index, stack, body, kept = "u", body[1], body[2], (), False
            out.break_word(index)
            continue
        if state in ("s", "d"):
            limit = body[0] if body else len(text)
            if state == "s":
                stop = text.find("'", index, limit)
            else:
                found = _BASH_DOUBLE_STOP_RE.search(text, index, limit)
                stop = found.start() if found else -1
            stop = limit if stop < 0 else stop
            if stop > index:
                out.extend(text, index, stop)
                index = stop
                continue
        char, after, step = text[index], text[index + 1:index + 2], 1
        if state == "u" and char == "\n" and heredocs and not body:
            dash, word = heredocs.pop(0)
            budget.spend(_HEREDOC_COST)
            end, resume = _heredoc_end(text, index + 1, dash, word)
            out.break_word(index)
            body, stack = (end, resume, stack), []
            index += 1
            continue
        if state == "u" and char == "<" and not body and text[index - 1:index] != "<":
            opener = _HEREDOC_RE.match(text, index)  # never `<<<`: no word starts with `<`
            if opener:
                heredocs.append((opener.group(1), opener.group(2) or opener.group(3) or opener.group(4)))
        if state == "s":
            if char == "'" and kept:
                out.put(char, index)
                state, kept = "u", False
            elif char == "'":
                out.quotes.append(index)
                state = "u"
            else:
                out.put(char, index)
        elif state == "a":
            if char == "'":
                out.quotes.append(index)
                state = "u"
            elif char == "\\":
                piece = _ANSI_PIECE_RE.match(text, index).group()
                out.put(_ansi_char(piece), index)
                out.escapes.append(index)
                step = len(piece)
            else:
                out.put(char, index)
        elif char == "\\":
            newline = 2 if after == "\n" else 3 if text.startswith("\r\n", index + 1) else 0
            if newline:
                out.slashes.extend((index, index + 1))
                step = newline
            elif after and (state == "u" or after in _BASH_ESCAPABLE):
                out.slashes.append(index)
                out.put(after, index + 1)
                step = 2
            else:
                out.put(char, index)
        elif char == "'" and state == "u" and stack and stack[-1][3]:
            # A double-quoted `${x:-'..'}`: bash pairs the quote and keeps it, `sh` keeps it alone.
            out.ambiguous = True
            out.put(char, index, False)
            if not posix:
                state, kept = "s", True
        elif char == "'" and state == "u":
            out.quotes.append(index)
            state = "s"
        elif char == '"':
            out.quotes.append(index)
            state = "d" if state == "u" else "u"
        elif char == "$" and state == "u" and after in ("'", '"'):
            out.quotes.extend((index, index + 1))
            state = "a" if after == "'" else "d"
            step = 2
        elif char == "$" and after in ("(", "{"):
            plain = after == "{" and state == "d" and not _PATTERN_EXPANSION_RE.match(text, index + 2)
            stack.append([state, ")" if after == "(" else "}", 1, plain])
            out.put(char, index)
            out.put(after, index + 1)
            state = "u"
            step = 2
        elif char == "`":
            out.put(char, index)
            if stack and stack[-1][1] == "`" and state == "u":
                state = stack.pop()[0]
            else:
                stack.append([state, "`", 1, False])
                state = "u"
        elif state == "d":
            out.put(char, index)
        elif char == "#" and out.word_start() and not (stack and stack[-1][1] == "}"):
            end = text.find("\n", index)
            end = len(text) if end < 0 else end
            out.extend(text, index, end)
            step = end - index
        elif stack and stack[-1][1] == ")" and char in "()":
            top = stack[-1]
            out.put(char, index)
            top[2] += 1 if char == "(" else -1
            if not top[2]:
                state = stack.pop()[0]
        elif stack and stack[-1][1] == "}" and char == "}":
            out.put(char, index)
            state = stack.pop()[0]
        elif char in _BASH_BREAKS:
            out.break_word(index)
        else:
            out.put(char, index, False)
        index += step
    out.balanced = state == "u" and not stack
    return out


def _ps_braced_end(text, start):
    """Where a PowerShell `${name}` that opens at `start` ends (after its `}`), or -1. A
    backtick escapes the next character of the name."""
    index = start + 2
    while index < len(text):
        if text[index] == "`":
            index += 2
        elif text[index] == "}":
            return index + 1
        else:
            index += 1
    return -1


def _ps_reading(text, budget):  # pylint: disable=too-many-branches,too-many-statements
    """`text` as PowerShell reads it: a single quote doubles to one quote character, a double
    quote escapes with a backtick or a doubled quote, a here-string runs to a line that starts
    with its closing mark, `$(..)` starts a fresh reading, `${name}` is one variable name up
    to its `}` (quotes in it open nothing), and no ANSI-C. A string that starts inside a word
    (`a'b'`) joins it; one that starts a word is a word of its own, so what follows it is
    another. Only quotes are recorded: a backtick escape is CLDDEV-260."""
    budget.spend(len(text))
    out, stack, state, index, joins = _Reading(), [], "u", 0, False
    while index < len(text):
        if state != "u":
            stop = {"s": _PS_SINGLE_STOP_RE, "d": _PS_DOUBLE_STOP_RE}.get(state)
            found = stop.search(text, index) if stop else None
            end = (found.start() if found else len(text)) if stop else text.find("\n", index)
            end = len(text) if end < 0 else end
            if end > index:
                out.extend(text, index, end)
                index = end
                continue
        char, after, step = text[index], text[index + 1:index + 2], 1
        if char == "$" and after == "{" and state in ("u", "d"):
            end = _ps_braced_end(text, index)
            if end < 0:
                out.balanced, end = False, len(text)
            for at in range(index, end):
                out.put(text[at], at, state == "d")
            step = end - index
        elif state in ("s", "d"):
            marks = _PS_SINGLE if state == "s" else _PS_DOUBLE
            if char in marks:
                if after and after in marks:
                    out.put(char, index)
                    step = 2
                else:
                    state = "u"
                    if joins:
                        out.quotes.append(index)
                    else:
                        out.break_word(index)
            elif state == "d" and char == "`" and after:
                out.put(char, index)
                out.put(after, index + 1)
                step = 2
            elif state == "d" and char == "$" and after == "(":
                stack.append([state, 1, joins])
                out.put(char, index)
                out.put(after, index + 1)
                state, step = "u", 2
            else:
                out.put(char, index)
        elif state in ("hs", "hd"):
            closer = "'@" if state == "hs" else '"@'
            if char == "\n" and text.startswith(closer, index + 1):
                out.quotes.append(index + 1)
                state, step = "u", 3
            else:
                out.put(char, index)
        elif char == "`" and after:
            out.put(char, index)
            out.put(after, index + 1)
            step = 2
        elif char in _PS_SINGLE + _PS_DOUBLE:
            joins = not out.word_start()
            state = "s" if char in _PS_SINGLE else "d"
            if joins:
                out.quotes.append(index)
        elif char == "@" and re.match(r"""@['"][ \t]*\r?\n""", text[index:index + 40]):
            out.quotes.extend((index, index + 1))
            state = "hs" if after == "'" else "hd"
            step = 2
        elif char == "$" and after == "(":
            stack.append(["u", 1, joins])
            out.put(char, index)
            out.put(after, index + 1)
            step = 2
        elif char == "<" and after == "#":  # a block comment holds quotes that open nothing
            end = text.find("#>", index + 2)
            if end < 0:
                out.balanced = False
            end = len(text) if end < 0 else end + 2
            out.break_word(index)
            out.extend(text, index, end)
            out.break_word(end - 1)
            step = end - index
        elif char == "#" and out.word_start():
            end = text.find("\n", index)
            end = len(text) if end < 0 else end
            out.extend(text, index, end)
            step = end - index
        elif stack and char in "()":
            out.put(char, index)
            stack[-1][1] += 1 if char == "(" else -1
            if not stack[-1][1]:
                state, _, joins = stack.pop()
        elif char in " \t\r\n;|&()":
            out.break_word(index)
        else:
            out.put(char, index, False)
        index += step
    out.balanced = out.balanced and state == "u" and not stack
    return out


def _brace_group(cells):
    """The leftmost bash brace expansion in `cells` (`(char, origin, literal)`), as
    (open, close, alternatives, origins of its syntax), or None. A group needs an unquoted
    comma at its top level or is a short `a..b` range; `${` is not one (the scan made it
    literal). One pass over the cells."""
    opened, best = [], ()
    for index, (char, _, literal) in enumerate(cells):
        if literal:
            continue
        if char == "{":
            opened.append([index, []])
        elif char == "," and opened:
            opened[-1][1].append(index)
        elif char == "}" and opened:
            start, commas = opened.pop()
            if best and best[0] < start:
                continue
            if commas:
                edges = [start, *commas, index]
                parts = [cells[edges[i] + 1:edges[i + 1]] for i in range(len(edges) - 1)]
                best = (start, index, parts, [cells[at][1] for at in edges])
            elif index - start <= 40:
                words = _brace_range("".join(c[0] for c in cells[start + 1:index]))
                if words:
                    origin = cells[start][1]
                    best = (start, index, [[(c, origin, False) for c in w] for w in words],
                            [origin, cells[index][1]])
    return best or None


def _brace_range(spec):
    """The words of `{spec}` when it is a range (`1..3`, `a..e..2`), else None. Over the
    limit it gives a word list one longer than the limit, so the caller refuses it."""
    match = _BRACE_RANGE_RE.fullmatch(spec)
    if not match:
        return None
    left, right, step = match.groups()
    step = abs(int(step)) if step and int(step) else 1
    numeric = left.lstrip("-").isdigit()
    if numeric != right.lstrip("-").isdigit():
        return None
    low, high = (int(left), int(right)) if numeric else (ord(left), ord(right))
    if abs(high - low) // step > _BRACE_LIMIT:
        return ["x"] * (_BRACE_LIMIT + 1)
    values = range(low, high + 1, step) if low <= high else range(low, high - 1, -step)
    padded = any(len(s.lstrip("-")) > 1 and s.lstrip("-").startswith("0") for s in (left, right))
    width = max(len(left), len(right)) if numeric and padded else 0
    return [str(v).zfill(width) if numeric else chr(v) for v in values]


class _TooManyBraces(Exception):
    pass


def _brace_variants(cells, budget, syntax, words):
    """Every word bash makes of `cells` by brace expansion, in order. `syntax` collects the
    origins of the braces and commas it removed. Every cell scanned is spent from the
    command's `budget` (`_OverBudget`); past `words` (a one-item list) words it raises
    `_TooManyBraces`."""
    budget.spend(len(cells))
    found = _brace_group(cells)
    if found is None:
        words[0] -= 1
        if words[0] < 0:
            raise _TooManyBraces
        return [cells]
    start, end, alternatives, origins = found
    syntax.extend(origins)
    return [cells[:start] + rest for part in alternatives
            for rest in _brace_variants(part + cells[end + 1:], budget, syntax, words)]


def _between(points, low, high, inside=False):
    """True when a sorted list holds a point strictly between `low` and `high` (or on them)."""
    if inside:
        at = bisect.bisect_left(points, low)
        return at < len(points) and points[at] <= high
    at = bisect.bisect_right(points, low)
    return at < len(points) and points[at] < high


def _reading_words(reading, budget):
    """The cells of each word of a reading that holds a `(`, as lists of
    `(char, origin, literal)`. A word with no `(` cannot make a call (no expansion makes
    one), so its cells are never built: a long padded command costs one pass."""
    text, origins, literal = reading.text(), reading.origins, reading.literal
    budget.spend(len(text))
    start = 0
    for end in [hit.start() for hit in re.finditer(" ", text) if not literal[hit.start()]] + [len(text)]:
        if text.find("(", start, end) >= 0:
            budget.spend(end - start)
            yield [(text[at], origins[at], literal[at]) for at in range(start, end)]
        start = end + 1


def _reading_splices(reading, braces, budget):
    """True when a call name in `reading` exists only because the shell removed or decoded
    something inside it (a quote mark, a backslash between name characters, an ANSI-C escape),
    or (`braces`, bash only) when a word that holds an unquoted brace expansion makes a call.
    A backslash before the paren is not one: the name stands whole and `_opaque_call_shape`
    reads the call on the reading."""
    quotes, slashes = sorted(reading.quotes), sorted(reading.slashes)
    escapes, braces = sorted(reading.escapes), braces and "{" in reading.chars
    if not (quotes or slashes or escapes or braces):
        return False
    for word in _reading_words(reading, budget):
        syntax, variants = [], [word]
        opening = sum(1 for c in word if not c[2] and c[0] == "{") if braces else 0
        if opening:
            try:
                if opening > _BRACE_LIMIT:
                    raise _TooManyBraces
                variants = _brace_variants(word, budget, syntax, [_BRACE_LIMIT])
            except _TooManyBraces:
                return True  # the word holds a `(`
        syntax.sort()
        for cells in variants:
            origins = [c[1] for c in cells]
            for hit in _IMPORT_SPLICE_RE.finditer("".join(c[0] for c in cells)):
                first, name_end, last = origins[hit.start()], origins[hit.end("name") - 1], origins[hit.end() - 1]
                if (syntax or _between(quotes, first, last) or _between(slashes, first, name_end)
                        or _between(escapes, first, last, True)):
                    return True
    return False


def _native_reading(reading, budget):
    """`reading` as a native program gets it from Windows PowerShell 5.1: a double quote
    left inside an argument is not escaped, so the program's runtime drops it."""
    budget.spend(len(reading.chars))
    out = _Reading()
    out.quotes, out.slashes, out.escapes = list(reading.quotes), reading.slashes, reading.escapes
    out.balanced = reading.balanced
    for char, at, literal in zip(reading.chars, reading.origins, reading.literal):
        if char == '"':
            out.quotes.append(at)
        else:
            out.put(char, at, literal)
    return out


# A program that reads an argument (or its input) as shell text again.
_RESHELL_RE = re.compile(
    r"(?<![\w.-])(?:(?:ba|z|da|k|a)?sh|eval|wsl|su|ssh|pwsh|powershell|cmd|iex|invoke-expression)"
    r"(?:\.exe)?(?![\w.-])", re.IGNORECASE)
_RESHELL_DEPTH = 2


def _one_level(text, tool, budget):
    """`(reading, braces)` pairs for one level: bash's always (and its POSIX mode's where the
    two differ), PowerShell's two unless the tool is Bash."""
    bash = _bash_reading(text, budget)
    readings = [(bash, True)]
    if bash.ambiguous:
        readings.append((_bash_reading(text, budget, posix=True), True))
    if tool != "Bash":
        powershell = _ps_reading(text, budget)
        readings += [(powershell, False), (_native_reading(powershell, budget), False)]
    return readings


def _shell_readings(text, tool, budget):
    """Every `(reading, braces)` pair to judge. A PowerShell command can hand its text to
    bash (`bash -c`, `wsl`), so that tool, and an unknown one, is judged under both shells.
    Where a reading names a program that reads text as shell again (`bash -c '..'`,
    `eval`, a pipe into `sh`), that reading is read once more, to `_RESHELL_DEPTH`."""
    seen, level, readings = {text}, [text], []
    for depth in range(_RESHELL_DEPTH + 1):
        deeper = []
        for source in level:
            for reading, braces in _one_level(source, tool, budget):
                readings.append((reading, braces))
                again = reading.text()
                if depth < _RESHELL_DEPTH and again not in seen and _RESHELL_RE.search(again):
                    seen.add(again)
                    deeper.append(again)
        level = deeper
    return readings


_SQUEEZE_RE = re.compile("[\\s\\\\'\"{},$`\u2018-\u201e]+")


def _import_shape(text):
    """True when `text` holds an import call name once every quote, backslash, brace,
    comma, dollar, backtick and space is deleted."""
    return bool(_IMPORT_SPLICE_RE.search(_SQUEEZE_RE.sub("", text)))


@functools.lru_cache(maxsize=8)
def _opaque_dynamic_import(text, tool=None):
    """Keep literal first arguments and simple variable lookups harmless. True,
    False, or `_SCAN_OVER` (refused: the command's work budget ran out).

    A call name that a shell joins from pieces is opaque (`_reading_splices`, on a
    scan that knows which quote the shell is inside), and so is an import call
    shape in a command a bash reading ends inside a quote or an expansion of:
    bash would not run it as read, so the scan cannot say what it joins.
    Otherwise the call is judged on `text` as typed and on each shell reading of
    it (the quotes and backslashes the shell removes are gone there), where an
    escaped paren is a paren. Every reading, word and brace variant spends one
    budget (`_SCAN_BUDGET`); cached, so the trust and shell rules read a command
    once.
    """
    # No call without a paren, and only an ANSI-C escape decodes one.
    if "(" not in text and "$'" not in text:
        return False
    budget = _Budget(_SCAN_BUDGET)
    try:
        # With no quote, backslash or brace a shell joins nothing, so no reading is needed.
        readings = _shell_readings(text, tool, budget) if _JOINABLE_RE.search(text) else []
        if any(_reading_splices(reading, braces, budget) for reading, braces in readings):
            return True
        for reading, bash in readings:
            if bash and not reading.balanced:
                budget.spend(len(text) + len(reading.chars))
                if _import_shape(text) or _import_shape(reading.text()):
                    return True
        if "(" not in text:
            return False
        variants = list(dict.fromkeys([text, *(reading.text() for reading, _ in readings)]))
        budget.spend(sum(len(variant) for variant in variants))
        return any(_opaque_call_shape(variant) for variant in variants)
    except _OverBudget:
        return _SCAN_OVER


def _opaque_call_shape(text):
    """The part of `_opaque_dynamic_import` that reads one text for an opaque call."""
    calls = [hit.end() for hit in _IMPORT_CALL_RE.finditer(text)
             if not _LITERAL_ARG_RE.match(text, hit.end())]
    if not calls:
        return False
    if _TRUST_VERB_RE.search(text) or _TRUST_WRITER_CALL_RE.search(text) or _IMPORT_WRITER_RE.search(text):
        return True
    assembly = any(hit.group().lower() not in ("importlib", "__import__")
                   for hit in _ASSEMBLY_RE.finditer(text))
    if assembly or _IMPORT_ASSEMBLY_RE.search(text):
        return True
    end = 0
    for start in calls:
        if start < end:
            continue  # Nested calls were already searched with their parent.
        end = _argument_end(text, start)
        # An outside read must belong to this argument, not another statement.
        if _IMPORT_READ_RE.search(text, start, end):
            return True
    return False


def _argument_end(text, start):
    """Stop at the first top-level comma or close, allowing nested calls."""
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if not depth and char in ",)":
            return index
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
    return len(text)


# Was `\bgit(?:\.exe)?[ \t]+[^;&|\n]*?(?:(?<!\S)--output...|...-o|\bbundle[ \t]+create\b)`.
_GIT_WORD = r"\bgit(?:\.exe)?[ \t]+"
_GIT_FILE_WRITE_RE = _InOrder([[_GIT_WORD, r"(?<!\S)--output(?:-directory)?[= \t]"], [
    _GIT_WORD, r"\b(?:archive|format-patch)[ \t]+", r"(?<!\S)-o"], [_GIT_WORD, r"\bbundle[ \t]+create\b"]], re.I)


def _store_write(text):
    return _WRITES_RE.search(text) or _GIT_FILE_WRITE_RE.search(text)


def _assembled_trust_refusal(text, plain=False, tool=None):
    """Why `text` (one reading of a shell command) is refused for building a trust-store change at run time, or
    None. With `plain` (the command is one `_plain_file_command`, or only runs tests), a trust name is a file it
    lists, reads, copies or tests; every other check still runs."""
    names = list(_TRUST_NAME_RE.finditer(text))
    mentions = _pytest_mentions(text) if names and not plain and tool == "Bash" else set()
    for hit in [] if plain else names:
        if hit.start() in mentions:
            continue
        span = re.split(r"[\n;&|]", text[hit.end():], maxsplit=1)[0]
        dynamic = _DYNAMIC_RE.search(span)
        if dynamic:
            verb = _TRUST_READ_VERB_RE.search(span)
            if not verb or verb.start() > dynamic.start():
                return ("a variable, substitution or wildcard stands where the verify_trust verb "
                        "goes; only a literal `status` or `check` is run from a model")
    if names and _ASSEMBLY_RE.search(text):
        return "it builds a verify_trust call at run time; only a person at a terminal trusts a repo"
    if names and _TRUST_IMPORT_RE.search(text) and _TRUST_WRITER_CALL_RE.search(text):
        return "it calls the verify trust store's writers; only a person at a terminal trusts a repo"
    if _dynamic_import_near_scripts(text):
        return ("it imports from the plugin scripts directory at run time, which can reach the "
                "verify trust store; only a person at a terminal trusts a repo")
    if _STORE_OVERRIDE_RE.search(text):
        return "it names CREW_VERIFY_TRUST_FILE, the verify trust store's test seam"
    if names and _SESSION_VAR_RE.search(text):
        return "it names CLAUDECODE beside verify_trust; the session variable is not the model's"
    if _store_dir_named(text) and _store_write(text):
        return "it writes a verify-* file under crew's config directory, the verify trust store"
    return None


_TRUST_VERBS = frozenset({"approve", "allow-owner", "disallow-owner", "revoke"})
_INTERPRETER_RE = re.compile(r"(?:^|[/\\])(?:python[0-9.]*|py|pypy[0-9.]*|(?:ba|z|da|k|a)?sh)(?:\.exe)?$",
                             re.IGNORECASE)
_SCRIPT_TOKEN_RE = re.compile(r"\.pyw?$|[*?\[]", re.IGNORECASE)
_GLOB_SCRIPT_RE = re.compile(r"[*?\[]")
# A literal `sys.argv[N]` in a quoted Python program (CLDDEV-242). As a glob it can only
# name a file spelled `sys.argvN`, so the wildcard-script rule reads it as `sys.argv`;
# every other `[`, `*` and `?` in the word still counts.
_ARGV_INDEX_RE = re.compile(r"(?<![\w.])sys\.argv\[\d+\]")


_ASSIGNMENT_RE = scope_data.ASSIGNMENT_RE
_WRAPPERS = frozenset({"env", "sudo", "command", "exec", "nohup", "time", "nice", "builtin"})
# Scripts with a guard and an `approve` verb of their own (judged above, by
# `_autopilot_refusal` and the `crew_ticket` approve rule): not a trust verb.
_OWN_APPROVER_RE = re.compile(r"crew_(?:autopilot|ticket)(?:\.py)?$")
_WRAPPER_VALUE_OPTIONS = {
    "env": ("-u", "-C", "-S"),
    "sudo": ("-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U"),
    "nice": ("-n",),
    "time": ("-f", "-o"),
}
_PROGRAM_OPTIONS = frozenset({"-m"})
_MODULE_EXPANSION_RE = re.compile(r"[$`*?\[]")
_VALUE_OPTIONS = frozenset({"-W", "-X", "-Q"})


def _basename(token):
    return re.split(r"[\\/]", token)[-1].lower()


def _first_word_index(tokens):
    """Index of the command word of one segment: past leading `NAME=value`
    assignments, a wrapper such as `env` or `sudo` and the options it was given,
    or None. Only this word is the interpreter; a later token that merely looks
    like one (`git commit -m "python3 fix, now approve"`) is prose."""
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if _ASSIGNMENT_RE.match(token):
            index += 1
        elif token in _WRAPPERS:
            index += 1
            takes_value = _WRAPPER_VALUE_OPTIONS.get(token, ())
            while index < len(tokens) and (tokens[index].startswith("-")
                                           or _ASSIGNMENT_RE.match(tokens[index])):
                # `env -u CLAUDECODE python3 ...`: the option's value is not the command.
                index += 2 if tokens[index] in takes_value else 1
        else:
            return index
    return None


_TRUST_SCRIPT_RE = re.compile(r"verify[_-]trust|\bupdate_store\b|\bcmd_(?:approve|allow_owner|revoke)\b",
                              re.IGNORECASE)
_NON_FILE_RE = re.compile(r"^(?:[/\\]|[A-Za-z]:)?[/\\]*(?:dev|proc)[/\\]", re.IGNORECASE)
# Absolute only: a drive letter or a single leading slash (not UNC `//`, `\\`).
_ABSOLUTE_PATH_RE = re.compile(r"^(?:[A-Za-z]:[/\\]|/(?![/\\]))")
# Glob, variable, backtick, `~`, `%VAR%`, `!`, braces, shell operators or a `..`
# segment anywhere in the path: the word may become another file at run time.
_PATH_UNSAFE_RE = re.compile(r"[$`*?\[\]~%!{}<>|;&\s]|(?:^|[/\\])\.\.(?:[/\\]|$)")
# Ways a script reaches other code without spelling it out (a path joined at run
# time, a glob, a module imported by name): the text blacklist cannot follow
# them, so a body holding any of these is not judged clean.
_SCRIPT_REACH_RE = re.compile(
    r"\bsubprocess\b|\bos\s*\.\s*(?:system|popen|exec\w*|spawn\w*)\b|\brunpy\b|\bimportlib\b|"
    r"\bexec\b|\beval\s*\(|__import__|\bPopen\b|\bStart-Process\b|\bInvoke-Expression\b|"
    r"\biex\b|\bInvoke-Command\b|\bcompile\s*\(",
    re.IGNORECASE)
_WRITE_WORD_RE = re.compile(
    r"(?:^|[\s(\"'`])(?:tee|cp|copy|mv|move|ren|rename|ln|install|dd|sed|"
    r"copy-item|move-item|rename-item|set-content|add-content|out-file|new-item|"
    r"sc|ac|ni|cpi|mi)(?:\s|$)|\.write(?:_text|_bytes)?\b|\bopen\s*\(|\bshutil\b|"
    r"\bcopyfile\b|\bWriteAllText\b|\bWriteAllBytes\b", re.IGNORECASE)
_REDIRECT_RE = re.compile(r">>?\s*[\"']?([^\s;&|\"']*)")
_CODE_FILE_RE = re.compile(r"\.(?:py|ps1|pyw|psm1|bat|cmd|sh)\b", re.IGNORECASE)


def _command_writes_script(text, path):
    """True when the command text itself writes, overwrites, copies or moves the
    script (or any code file) it is about to run: the file on disk would then not
    be the file that runs, so its old body proves nothing. Fails closed: a
    redirect into a code file or the script, or a write or copy word in the same
    segment as a code file or the script's own name, refuses."""
    name = re.split(r"[\\/]", path)[-1].lower()
    for segment in re.split(r"[\n;&|]", text):
        if name and name in segment.lower() and _WRITE_WORD_RE.search(segment):
            return True
        if _CODE_FILE_RE.search(segment) and _WRITE_WORD_RE.search(segment):
            return True
        for target in _REDIRECT_RE.findall(segment):
            target = target.strip().lower()
            if target and (_CODE_FILE_RE.search(target) or (name and name in target)):
                return True
    return False


def _script_is_clean(token, text):
    """True only when `token` is an ABSOLUTE path (drive letter or `/` rooted; no
    glob, variable, backtick, `~` or `..`) naming an existing regular file under
    2 MB, the whole command never names the verify trust script, the same command
    does not write, copy or move that file or any code file, and the file's text
    neither mentions the trust script nor reaches other code at run time
    (`subprocess`, `exec`, `importlib`, `Start-Process`, ...). This is what lets
    `bb.py approve` (a pull-request approval) through: the verb is then a word for
    some other script. Anything the guard cannot read and judge (a relative path,
    a glob, a variable, `~`, `/dev/stdin`, a file that is not there yet, a copy of
    the trust script) stays refused. A literal relative helper path gets advice to name it
    absolutely. Known non-goals (see the tests): a module the script imports by a plain `import`
    is not followed, and a file changed after this check is not seen; the trust script itself
    refuses `approve` under CLAUDECODE and without a terminal, which is the second layer."""
    if _TRUST_SCRIPT_RE.search(text):
        return False
    path = token.strip("()\"'`{}")
    if not path or not _ABSOLUTE_PATH_RE.search(path) or _PATH_UNSAFE_RE.search(path) \
            or _NON_FILE_RE.search(path):
        return False
    if _command_writes_script(text, path):
        return False
    return scope_built.SCRIPTS.are_clean(path, (_TRUST_SCRIPT_RE, _SCRIPT_REACH_RE))


def _segment_verb(tokens, script=None):
    """True when one command segment hands a trust verb to a script. The command
    word (past assignments and a wrapper) is either an interpreter or shell,
    whose script operand is `-` (the script on stdin) or the first word that is
    not an option, with `-c` reading its program as a fresh command and `-m`
    ending the scan (a module named like the trust script is judged by the other
    checks); or it is itself a path, an executable copy run directly
    (`/tmp/x approve`). So `python3 -m pytest -k "approve and not revoke"` reads
    no verb."""
    first = _first_word_index(tokens)
    if first is None:
        return False
    command, rest = tokens[first], tokens[first + 1:]
    if _OWN_APPROVER_RE.search(_basename(command)):
        return False
    if not _INTERPRETER_RE.search(command):
        verb = bool(re.search(r"[/\\]", command)) and bool(rest) and rest[0].lower() in _TRUST_VERBS
        if verb and script is not None:
            script.append(command)
        return verb
    index = 0
    while index < len(rest):
        token = rest[index]
        if token == "-":
            return index + 1 < len(rest) and rest[index + 1].lower() in _TRUST_VERBS
        if token == "-c":
            return _segment_verb(rest[index + 1:])
        if token in _PROGRAM_OPTIONS:
            # A module word a shell will expand (`verify_tru${X}`, `$MOD`, a backtick,
            # a wildcard) may become verify_trust at run time (round 10): refused when a
            # trust verb follows. A literal module name is judged by the other checks.
            expanded = index + 1 < len(rest) and _MODULE_EXPANSION_RE.search(rest[index + 1])
            return bool(expanded) and any(t.lower() in _TRUST_VERBS for t in rest[index + 2:])
        if token in _VALUE_OPTIONS:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        if _OWN_APPROVER_RE.search(_basename(token)):
            return False
        verb = index + 1 < len(rest) and rest[index + 1].lower() in _TRUST_VERBS
        if verb and script is not None:
            script.append(token)
        return verb
    return False


def _script_refusal_reason(raw, text):
    """Choose the message only after refusal. Keep expansion syntax visible."""
    path = raw.strip("\"'")
    relative = (path and path != "-" and not path.startswith(("/", "\\"))
                and not _ABSOLUTE_PATH_RE.search(path))
    if (relative and not _NON_FILE_RE.search(path)
            and not _PATH_UNSAFE_RE.search(path) and not _TRUST_SCRIPT_RE.search(text)
            and _CODE_FILE_RE.fullmatch(os.path.splitext(path)[1])):
        return ("it hands a verify trust verb to a script named by a relative path; "
                "name it by its absolute path so the guard can read it, or run it from a terminal")
    return ("it hands a verify trust verb to a script read from stdin, a copy or a "
            "wildcard path; only a person at a terminal trusts a repo")


def _script_verb_refusal(text):
    """`_script_verb_reason`; out of time, or on any error, a refusal too (CLDDEV-287)."""
    try:
        return _script_verb_reason(text)
    except Exception as exc:  # pylint: disable=broad-except
        return scope_built.unjudged_scripts(exc)


def _script_verb_reason(text):
    """Why a reading is refused for a trust verb standing as the first word after a script, wherever
    that script is read from, or None. Independent of the script's name: the verb word is the signal.
    A verb after `-` (`python3 - approve < verify_trust.py`, `cat verify_trust.py | python3 -
    approve`), after a script token (a copy under another name, a glob such as `verify_t*st.py`) or
    after anything else an interpreter was handed, is refused; a verb after an option (`--root
    approve`, `-k approve`), glued to a path (`/tmp/approve`) or in a command with no interpreter or
    script token (`grep -n approve`, `echo approve`) is an argument, not the verb.
    A literal relative helper path changes only the reason for refusal."""
    for segment in re.split(r"[\n;&|]", text):
        pairs = [(t.strip("()\"'`{}"), t) for t in segment.split()]
        pairs = [(t, raw) for t, raw in pairs if t]
        tokens = [t for t, _ in pairs]
        script = []
        if _segment_verb(tokens, script) and not (script and _script_is_clean(script[0], text)):
            # _segment_verb retains the actual token object, even for repeated words.
            raw = next((raw for token, raw in pairs if token is script[0]), "") if script else ""
            return _script_refusal_reason(raw, text)
        for (before, raw), after in zip(pairs, tokens[1:]):
            verb = after.lower() in _TRUST_VERBS
            if verb and not before.startswith("-") and _SCRIPT_TOKEN_RE.search(before) \
                    and not _OWN_APPROVER_RE.search(_basename(before)) \
                    and not _script_is_clean(before, text):
                return _script_refusal_reason(raw, text)
    return None


# Programs whose operands are only ever files or text, never a program to run: none of
# these options or arguments starts a process. A wildcard operand of one of them
# (`wc -l $S/a/*.py $S/b/*.py`, `for f in "$d"/*.py $E`) is a list of files, not a
# script given a verb. Not listed: anything that runs, compiles or interprets its
# operands (`sed`, `awk`, `find`, `xargs`, `git`, `file`, `env`, `eval`, a shell), and
# not `echo` or `printf`: they print their operands, and bash has already expanded a
# wildcard into the script's real name, so `echo /p/verify_t*st.py $V | bash` hands a
# shell the script and its verb. Nor `for`: its body may run what it collects.
_DATA_COMMANDS = {
    "Bash": frozenset({"ls", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "cp", "mv",
                       "rm", "diff", "cmp", "stat", "uniq", "cut", "du", "sha256sum",
                       "sha1sum", "md5sum", "mkdir", "touch"}),
    "PowerShell": frozenset({"get-childitem", "gci", "ls", "dir", "copy-item", "cp", "copy",
                             "remove-item", "rm", "del", "select-string", "get-content", "cat",
                             "type", "test-path", "get-item", "measure-object", "get-filehash",
                             "write-output", "write-host", "echo"}),
}
_SUBSTITUTION_RE = re.compile(r"\$\(|`|<\(|>\(")
_WILDCARD_REFUSAL = ("a wildcard script path is given a variable where the verify trust verb "
                     "goes; only a person at a terminal trusts a repo")


# What may stand around a `for` header without running what the loop collects: the loop's
# own words, a print, and the file-only programs. Any other command in the same text (a
# program given `$A`, a pipe into `xargs`) may run the words the loop builds.
_LOOP_WORDS = frozenset({"for", "do", "done", "echo", "printf", "cd", "true", "false", ":",
                         "[", "test", "{", "}", "if", "fi", "then", "else"})
_QUOTED_RE = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'")


def _loop_is_data(text, tool):
    """True when every command of `text` is a loop word or file-only program, so a
    `for` header's words are only listed (`for f in "$d"/*.py $E; do echo $f; done`)."""
    names = _DATA_COMMANDS.get(tool, frozenset())
    for segment in re.split(r"[\n;&|]", _QUOTED_RE.sub('""', text)):
        tokens = [word for word, _ in _words(segment)]
        while tokens and (tokens[0] in ("do", "then", "else") or _ASSIGNMENT_RE.match(tokens[0])):
            tokens = tokens[1:]
        if tokens and tokens[0] not in _LOOP_WORDS and tokens[0] not in names:
            return False
    return True


def _data_command_index(segment, tokens, tool, loops_are_data=False):
    """The index of the command word of `segment` when that program only reads or
    moves files and the segment opens no substitution (one inside its arguments
    would run a command of its own), else None. `for` counts only when
    `loops_are_data` (`_loop_is_data`)."""
    names = _DATA_COMMANDS.get(tool)
    if not names or not tokens or _SUBSTITUTION_RE.search(segment):
        return None
    first = _first_word_index(tokens)
    if first is None:
        return None
    word = tokens[first]
    if re.search(r"[/\\$\"'*?\[{]", word):
        return None
    if word == "for" and tool == "Bash":
        return first if loops_are_data else None
    return first if (word.lower() if tool == "PowerShell" else word) in names else None


def _wildcard_script_refusal(text, runs_by_segment, tool=None, loops_are_data=False):
    """Why a reading is refused for a wildcard script path given a variable, or
    None. The first check is main's: a wildcard word with `.p` anywhere in it
    before a variable, whatever stands in front of it. The second adds to it
    only where something runs (`runs_by_segment`, from `_runs_in_either_reading`;
    an answer of another length reads every segment as running): a pattern or
    variable extension, and a substitution in backticks, which elsewhere may
    be a PowerShell escape (``Write-Output *.py `hello` ``)."""
    segments = re.split(r"[\n;&|]", text)
    if len(runs_by_segment) != len(segments):
        runs_by_segment = [True] * len(segments)
    for segment, runs in zip(segments, runs_by_segment):
        pairs = _words(segment)
        data_at = _data_command_index(segment, [word for word, _ in pairs], tool,
                                      loops_are_data)
        for position, ((before, _), (after, after_raw)) in enumerate(zip(pairs, pairs[1:])):
            before = _ARGV_INDEX_RE.sub("sys.argv", before)
            if not _GLOB_SCRIPT_RE.search(before):
                continue
            # A bracket is read as a wildcard whatever it was meant for (kept as before).
            if data_at is not None and position > data_at and "[" not in before:
                continue
            dotted = ".p" in before.lower()
            refused = dotted and after.startswith(("$", "`"))
            if runs and (dotted or _may_name_python(before)):
                refused = refused or after_raw.lstrip("(\"'{").startswith(("$", "`"))
            if refused:
                return _WILDCARD_REFUSAL
    return None


# Bash does not expand a quoted here-document body. The prose consumer drops data
# written to a literal prose file or an unrun Python probe. The interpreter consumer
# skips Python bodies only for the wildcard-script rule, since their words are not
# shell arguments. Python may read stdin or a literal, non-startup .py file named
# only in plain Python runs. Keep judging bodies that may launch code or import by
# name. The other trust checks still see the Python program in full.
_HEREDOC_OPEN_RE = re.compile(r"<<(-?)[ \t]*(['\"])([A-Za-z_][A-Za-z0-9_]*)\2([^\n]*)\n")
_AUTO_PYTHON = {"conftest.py", "sitecustomize.py", "usercustomize.py", "__init__.py", "__main__.py"}
_PROSE_EXTENSIONS = frozenset({"md", "txt", "json", "yml", "yaml", "log", "csv", "html",
                               "diff", "patch"})
_LITERAL_DEST_RE = re.compile(r"[^\s$`*?\[\]{}()<>|;&\\\"'~%!]+")
_CAT_DEST_RE = re.compile(r"cat\s+>>?\s*(?:\"([^\"\n]+)\"|'([^'\n]+)'|(\S+))\s*")
_PY_STDIN_RE = re.compile(
    r"(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*(?:python[0-9.]*|py|pypy[0-9.]*)(?:\.exe)?"
    r"(?:\s+-(?:I|B|u|E|s|S|3|IB|BI))*\s*(?:\s-)?\s*", re.IGNORECASE)
_STDIN_TAIL_RE = re.compile(r"\s*(?:2>&1\s*)?")
_ASSIGN_VALUE_RE = r"(?:\"([^\"\n$`]*)\"|'([^'\n]*)'|([^\s;&|\"'$`()<>]+))"


def _literal_dest(dest, before):
    """`dest` with a leading `$NAME` or `${NAME}` replaced by that name's one literal
    assignment in `before` (the command text ahead of the here-document), or None when
    it is not one plain literal path."""
    var = re.match(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))", dest)
    if var:
        name = var.group(1) or var.group(2)
        found = list(re.finditer(rf"(?:^|[\s;&|])(?:export\s+)?{name}={_ASSIGN_VALUE_RE}", before))
        if len(found) != 1:
            return None
        value = next((g for g in found[0].groups() if g is not None), None)
        if value is None:
            return None
        dest = value + dest[var.end():]
    return dest if _LITERAL_DEST_RE.fullmatch(dest) else None


# Programs that only read, list or hand a file to a service, and never run it: a prose
# file named beside one of them is still prose. Not `cp` or `mv` (a copy under a script
# name is then run), `tee`, `sed` or `awk`; not an interpreter, `source`, `eval`, `xargs`.
_PROSE_READERS = frozenset({"cat", "ls", "grep", "egrep", "fgrep", "head", "tail", "wc", "stat",
                            "diff", "cmp", "git", "gh", "du", "sha256sum", "sha1sum", "md5sum",
                            "rm", "echo", "printf", "test", "[", "cd"})
_STAGE_LEAD = frozenset({"do", "then", "else", "elif", "if", "while", "until", "{", "(", "!"})
_FD_REDIRECT_RE = re.compile(r"\d*>&\d+|&>|\d*>>?\s*/dev/null|\d*>>?\s*\$null")
_CAT_OF_NAME_RE = re.compile(r"\$\(\s*cat\s+[^\s)|;&<>`$]+\s*\)|`\s*cat\s+[^\s`|;&<>$]+\s*`")


def _mentions_prose_file(stage, names, base):
    """True when a pipeline stage names the prose file: its path or name as text, or a
    word that a wildcard, a brace list or a variable may expand into it (`bash *.md`,
    `. $F`)."""
    if any(name in stage for name in names):
        return True
    for word in stage.split():
        word = re.sub(r"\{[^}]*\}", "*", re.sub(r"\$\{?\w+\}?", "*", word.strip("\"'()`")))
        if word.startswith("./"):
            word = word[2:]
        if (any(mark in word for mark in "*?[") or word == "*") and any(
                fnmatch.fnmatchcase(name, word) for name in (*names, base)):
            return True
    return False


def _prose_file_is_run(rest, names, base):
    """True when the rest of the command (everything but the here-document's own head
    and body) may run, source, import, pipe or copy the prose file the body was written
    to: a stage that names it and is not a plain reader, a pipeline that feeds it to
    anything that is not a plain reader, a redirect to or from it, or a substitution
    around it that is not `$(cat FILE)`. A prose file only handed to `git`, `gh`,
    `cat`, `grep` and the like stays prose."""
    rest = _FD_REDIRECT_RE.sub(" ", rest)
    for pipeline in re.split(r"&&|\|\||[;&\n]", rest):
        stages = pipeline.split("|")
        named = [_mentions_prose_file(stage, names, base) for stage in stages]
        if not any(named):
            continue
        for stage, hit in zip(stages, named):
            words = [w.strip("\"'") for w in stage.split()]
            while words and (words[0] in _STAGE_LEAD or _ASSIGNMENT_RE.match(words[0])):
                words = words[1:]
            if words and words[0] not in _PROSE_READERS:
                return True
            if hit:
                plain = _CAT_OF_NAME_RE.sub(" ", stage)
                if _SUBSTITUTION_RE.search(plain) or re.search(r"[<>]", plain):
                    return True
    return False


def _destination_assignments(dest, raw):
    """Possible spellings of the one assignment already resolved by _literal_dest."""
    var = re.match(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))", raw)
    if not var:
        return set()
    name = var.group(1) or var.group(2)
    if name == "PATH":
        return set()
    value = dest.removesuffix(raw[var.end():])
    return {f"{name}={value}", f"{name}='{value}'", f'{name}="{value}"'}


def _only_python_runs_file(rest, dest, raw):
    """Check every stage, since shell syntax can hide the path or redefine Python."""
    if "|" in rest:
        return False
    base = dest.rsplit("/", 1)[-1]
    names = {dest, base, raw}
    paths = {f"'{dest}'", f'"{dest}"'}
    if not re.search(r"[#=]", dest):
        paths.add(dest)
    assignments = _destination_assignments(dest, raw)
    for part in re.split(r"[;&\n]", rest):
        stage = part.strip(" \t")
        if not stage:
            continue
        if stage.removeprefix("export ") in assignments:
            assignments.clear()
            continue
        words = re.split(r"[ \t]+", stage)
        if re.fullmatch(r"(?:python(?:3(?:\.[0-9]+)?)?|py|pypy)(?:\.exe)?", words[0]):
            if len(words) < 2 or words[-1] not in paths:
                return False
            if any(flag not in {"-I", "-B", "-u", "-E", "-s", "-S", "-IB", "-BI", "-3"}
                   for flag in words[1:-1]):
                return False
            continue
        if re.search(r"[$`\\'\"(){}<>*?\[\]~!=#]", stage):
            return False
        if not _UNRUN_STAGE_RE.match(stage):
            return False
        if _mentions_prose_file(stage, names, base):
            return False
    return not assignments


# Commands that may surround a saved script without running it. One list serves the saved
# probe and the saved .py edit script, so the second is never wider than the first.
_UNRUN_STAGE_RE = re.compile(r"(?:cat|ls|mkdir|grep|wc|echo|cd|git\s+(?:add|status))(?:\s|$)")


def _probe_stays_unrun(rest):
    """Collection and imports need no filename. Accept only simple surrounding
    commands, including Git operations that don't launch a runner."""
    if re.search(r"[<>|]", rest):
        return False
    return not re.search(r"[$`()]", rest) and all(
        _UNRUN_STAGE_RE.match(stage.strip())
        for stage in re.split(r"[;&|\n]", rest) if stage.strip())


def _strip_heredocs(command, tool, consumer):
    """`command` with the body of each quoted here-document that `consumer`
    (`"prose"` or `"interpreter"`, above) makes inert removed; the command line
    itself, redirect and path included, stays and is judged as before. Only Bash
    has here-documents; a text this cannot read for certain is returned whole.
    `command` is the command as given: a joined reading may not be what bash runs."""
    # Git Bash may drop a carriage return that another bash keeps, which moves comments and end lines.
    if tool != "Bash" or "<<" not in command or "\r" in command:
        return command
    out, pos = [], 0
    while True:
        opened = _HEREDOC_OPEN_RE.search(command, pos)
        # Bash glues any other character after the closing quote to the delimiter (`'EOF'2>&1`).
        if not opened or opened.group(4)[:1].strip(" \t;&|<>"):
            break
        # An opener in a comment, a quote or another body opens nothing, and the body starts on
        # the next line only when no quote, continuation or second here-document is left open.
        if not (scope_data.reaches(command, pos, opened.start(), True)
                and scope_data.reaches(command, opened.start(4), opened.end() - 1, False)):
            break
        dash, delimiter, tail = opened.group(1), opened.group(3), opened.group(4)
        body_start = opened.end()
        end = re.search(r"(?m)^" + ("\t*" if dash else "") + re.escape(delimiter) + r"$",
                        command[body_start:])
        if not end:
            break
        body = command[body_start:body_start + end.start()]
        raw_head = scope_data.stage_before(command, opened.start())
        head = scope_data.stage_head(raw_head)
        inert = False
        if consumer == "prose":
            if re.fullmatch(r"cat", head):
                redirect = re.fullmatch(r"\s*>>?\s*(?:\"([^\"\n]+)\"|'([^'\n]+)'|(\S+))\s*", tail)
            else:
                redirect = None
                found = _CAT_DEST_RE.fullmatch(head + " ")
                if found and not tail.strip():
                    redirect = found
            if redirect:
                dest = next(g for g in redirect.groups() if g is not None)
                dest = _literal_dest(dest, command[:opened.start()])
                inert = bool(dest) and dest.rsplit(".", 1)[-1].lower() in _PROSE_EXTENSIONS \
                    and "." in dest.rsplit("/", 1)[-1]
                parts = (dest or "").lower().split("/")
                # Keep a module import paired with a trust verb under review even
                # in a saved probe (the existing here-document refusal).
                probe = (parts[-1].endswith(".py") and parts[-1] not in _AUTO_PYTHON
                         and not {".git", "hooks"}.intersection(parts)
                         and not (_TRUST_IMPORT_RE.search(body) and _TRUST_VERB_RE.search(body)))
                if inert or probe:
                    # Written by the here-document, then run, sourced or piped to a shell:
                    # the body is a program, so it is judged.
                    rest = (command[:opened.start() - len(raw_head)] + "\n"
                            + command[body_start + end.end():])
                    rest = scope_data.raw_and_joined(rest)
                    base = dest.rsplit("/", 1)[-1]
                    raw = next(g for g in redirect.groups() if g is not None)
                    names = {dest, base, raw, raw.replace("$", "${", 1) + "}"
                             if raw.startswith("$") else raw}
                    if probe:
                        # Python can also run the file by its module name.
                        names.add(base[:-3])
                    inert = not _prose_file_is_run(rest, {n for n in names if n}, base) \
                        and (not probe or _probe_stays_unrun(rest))
        elif _PY_STDIN_RE.fullmatch(head + " ") and _STDIN_TAIL_RE.fullmatch(tail) \
                and not _SCRIPT_REACH_RE.search(body):
            inert = True
        elif consumer == "interpreter" and not _SCRIPT_REACH_RE.search(body):
            redirect = None
            if head == "cat" or not tail.strip():
                redirect = _CAT_DEST_RE.fullmatch(head + " " + tail)
            if redirect:
                raw = next(g for g in redirect.groups() if g is not None)
                dest = _literal_dest(raw, command[:opened.start()])
                if dest and dest.endswith(".py") and dest.rsplit("/", 1)[-1].lower() not in _AUTO_PYTHON:
                    rest = (command[:opened.start() - len(raw_head)] + "\n"
                            + command[body_start + end.end():])
                    inert = _only_python_runs_file(rest, dest, raw)
        out.append(command[pos:body_start])
        if not inert:
            out.append(body)
        pos = body_start + end.start()
    out.append(command[pos:])
    return "".join(out)


def _without_python_bodies(reading, written, tool):
    """`reading` without the here-document bodies only Python reads, found in the command as given
    and then joined: a joined copy may show an opener bash reads as quoted text (CLDDEV-248)."""
    if "<<" in reading and isinstance(written, str):
        stripped = _strip_heredocs(written, tool, "interpreter")
        for whole, part in zip(_joined(written), _joined(stripped)):
            if whole == reading:
                return part
    return reading


_AUTO_REFUSAL = ("it changes verifyTrust.autoOwners, the verify gate's trust root; "
                 "only the owner hand-edits it")


_TRUST_ENV = scope_data.TRUST_ENV
# Read in one pass (`_InOrder`) as `settings[^/\\'\";&|\r\n]*\.json(?![\w.-])`.
_SETTINGS_NAME = _InOrder([["settings", r"\.json(?![\w.-])"]], re.I, stops="/\\'\";&|\r\n")
_TRUST_ENV_NAME = re.compile(r"(?<![$/\\\w])(?:" + "|".join(sorted(_TRUST_ENV)) + r")\b", re.I)
_SETTINGS_REFUSAL = "it sets a project environment variable that redirects verify trust"


def _machine_edit_changes(tool, payload, path, settings=False):
    """Replay literal edits. Unknown before/after or ambiguous matches refuse."""
    try:
        raw = verify_trust.read_regular(path)
    except FileNotFoundError:
        raw = b"{}"
    except (verify_trust.TrustError, OSError):
        return True
    try:
        text = raw.decode("utf-8", "strict")
        before = verify_trust.parse_machine_config(text)
        if tool == "Write":
            text = payload.get("content")
        else:
            edits = [payload] if tool == "Edit" else payload.get("edits")
            if not isinstance(edits, list) or not edits:
                return True
            for edit in edits:
                if not isinstance(edit, dict) or (tool == "MultiEdit" and edit.get("file_path")):
                    return True
                old, new = edit.get("old_string"), edit.get("new_string")
                if not isinstance(old, str) or not old or not isinstance(new, str):
                    return True
                if old not in text or (text.count(old) != 1 and edit.get("replace_all") is not True):
                    return True
                text = text.replace(old, new)
        if not isinstance(text, str):
            return True
        after = verify_trust.parse_machine_config(text)
        if settings:
            env = after.get("env", {})
            return not isinstance(env, dict) or any(key.upper() in _TRUST_ENV for key in env)
        return "verifyTrust" in before or "verifyTrust" in after or "autoOwners" in after
    except (ValueError, RecursionError):
        return True


_CREW_DIRECTORY = re.compile(
    r"(?:\.claude/+|(?<![\w.-])claude~[0-9]+/+|\$[\w:{}]+/+|%\w+%/+)crew(?=/|[\s'\";&|)]|$)", re.I)
_COPY_COMMAND = re.compile(  # `/ci-speed` is a longer name, not `ci`; `/cp-9.1` and `/install-sh` do copy
    r"(?<![.\w-])(?!(?<=/)ci-[a-z])(?:cp|scp|install|ditto|copy|Copy-Item|cpi|ci|rsync|ln)\b", re.I)
_COPY_DIRECTORY = re.compile(r"""(?:\bcrew|(?<![^\s'"])\.)/*(?=[\s'";&|)]|$)""", re.I)
_COPY_VARIABLE = re.compile(r"""\$[\w:{}]+/*['"]?\s*(?=[;&|)]|$)""")
_EXTRACT = re.compile(
    r"(?<![.\w-])(?:tar|bsdtar|unzip|Expand-Archive|7z[ar]?(?=[ \t]+[xe]\b)|"
    r"jar(?=[ \t]+(?:-?x[vf]*|--extract)\b)|cpio(?=[ \t]+(?:-i[duvm]*|--extract)\b)|"
    r"pax(?=[ \t]+-r\b))\b", re.I)
_TREE_COPY = re.compile(rf"{_EXTRACT.pattern}|(?<![.\w-])(?:robocopy|xcopy)\b", re.I)
_TRANSFER = re.compile(
    rf"{_COPY_COMMAND.pattern}|{_TREE_COPY.pattern}|(?<![.\w-])(?:mv|mi|move|Move-Item)\b", re.I)
_transfer_in = functools.lru_cache(4)(lambda text: _TRANSFER.search(scope_data.without_ci_files(text)))  # asked twice
_MESSAGE_COMMAND = re.compile(
    r"[ \t]*(?:echo|git[ \t]+(?:commit|ci)|gh[ \t]+pr[ \t]+create|npm[ \t]+ci)(?=[ \t]|$)", re.I)
_FILE_TO_HOME = re.compile(r"[ \t]*cp[ \t]+(?!-)[\w./-]+[ \t]+(?:~|\$HOME)/*[ \t]*")
_ATTACHED_DEST = re.compile(r"^-(?:[A-Za-z]*?[Cdt]|o)(?=.)")
_DEST_OPTIONS = {
    "tar": ("-C", "--directory"), "bsdtar": ("-C", "--directory"),
    "jar": ("-C", "--directory"), "cpio": ("-D", "--directory"), "pax": (),
    "7z": ("-o",), "7za": ("-o",), "7zr": ("-o",),
    "unzip": ("-d",), "expand-archive": ("-destinationpath",)}
_EXTRACT_TOKEN = re.compile(
    rf"(?i:{_EXTRACT.pattern})|[;&|\n`()]|(?<!\S)"
    r"(?:(?i:-DestinationPath\b)|-o(?=\S)|-D|-[A-Za-z]*?(?P<dest>[Cd])|--directory\b)")
_HOME_NAME = scope_data.HOME_NAME
_COMMIT_HEAD = r"git[ \t]+commit"
_COMMIT_MESSAGE = re.compile(
    rf"""[ \t]*{_COMMIT_HEAD}[ \t]+-m[ \t]+"""
    rf"""(?:'[^'\r\n]*'|"(?:[^"\\$`\r\n]|\$(?:{_HOME_NAME}|\{{{_HOME_NAME}\}}))*")[ \t]*""")
_HOME_WORD = re.compile(rf"^(?:\$(?:{_HOME_NAME}|\{{{_HOME_NAME}\}})|%USERPROFILE%)(?=/|$)", re.I)
_CD_END = re.compile(r"[ \t\r]*(?:[;&|\n)]|$)")
_DIRECTORY_REMOVE = re.compile(
    r"(?<![.\w-])(?:mv|rm|rmdir|move|ren|"
    r"Move-Item|Remove-Item|Rename-Item)\b", re.I)
_DIRECTORY_OPERAND = re.compile(r"\bcrew/*(?=[\s'\";&|)]|$)", re.I)
_CONFIG_GLOB = re.compile(r"(?<![.\w])crew/+[$*`?\[]", re.I)
_LIST_CREW = re.compile(r"ls +(?:-[a-zA-Z]+ +)*~/\.claude/crew/\* *")
_CONFIG_PART = re.compile(r"""(?<![\w.-])(?P<name>c[a-z0-9_.-]*)
                            (?P<join>[$*`?\['"+])?""", re.I | re.X)
_PATH_WORD = re.compile(r""" "([^"]+)" | '([^']+)' | ([^\s'"`;&|<>()=,]+) """, re.X)
_LOCATION = re.compile(r"\b(?:cd|pushd|Set-Location|Push-Location)\b", re.I)
_LOCATION_ALIAS = re.compile(r"(?:^|[;&|\n({])[ \t]*(sl|chdir)(?=[\s;&|)}]|$)", re.I)


def _config_word(word, msys=True):
    return scope_data.drive_path(word, msys) or os.path.expanduser(_HOME_WORD.sub("~", word))


def _implicit_extracts(text):
    """Offsets of extractors without a destination in their own command."""
    options = None
    offset = 0
    for token in _EXTRACT_TOKEN.finditer(text):
        word = token.group()
        if word.startswith("-"):
            if token["dest"]:
                word = "-" + token["dest"]
            if len(word) > 2:
                word = word.lower()
            if options and word in options:
                options = None
            continue
        if options is not None:
            yield offset
        options = _DEST_OPTIONS.get(word.lower())
        offset = token.start()
    if options is not None:
        yield offset


def _config_words(text, transfer):
    """Keep the literal path as well as any attached destination."""
    for match in _PATH_WORD.finditer(text):
        word = match.group(match.lastindex)
        yield word, match.start()
        if transfer and match.start() >= transfer.end() and (prefix := _ATTACHED_DEST.match(word)):
            yield word[prefix.end():], match.start() + prefix.end()


def _cd_near_config(text, current, machine, transfer, msys=True):
    """Report proximity and direct transfers relative to an earlier cd."""
    extracting = set(_implicit_extracts(text)) if transfer and machine else set()
    # A script block can start with "{sl" in one path token.
    aliases = {match.end(1) for match in _LOCATION_ALIAS.finditer(text)}
    if not extracting and not aliases and not _LOCATION.search(text):
        return False, False
    target = os.path.dirname(machine).replace("\\", "/").split("/") if machine else []
    # Keep components so a long chain of relative cds never recopies or
    # resolves the entire growing prefix on each step.
    parts = current.replace("\\", "/").rstrip("/").split("/")
    changing = False
    moved = False
    nearby = False
    for word, position in _config_words(text, transfer):
        if (position + word.rfind("/") + 1 in extracting and len(parts) <= len(target)
                and parts == target[:len(parts)]):
            return True, True
        alias = position + len(word) in aliases
        if not changing and (_LOCATION.fullmatch(word) or alias):
            changing = True
            bare = alias or word.lower() in {"cd", "pushd"}
            if not bare or not _CD_END.match(text, position + len(word)):
                continue
            # Apply the implicit home now so the next command keeps its own offset.
            word = "~"
        if not changing and not moved:
            continue
        if changing and word.lower() in {"--", "-p", "-l", "-path", "-literalpath"}:
            continue
        path = os.path.normcase(os.path.normpath(_config_word(word, msys)))
        if changing and path == os.sep:
            parts = [os.path.splitdrive(current)[0]]
            moved = True
            changing = False
            continue
        # normpath leaves only leading '..' components. Inspect a relative
        # operand against that ancestor without changing the running cwd.
        steps = path.replace("\\", "/").split("/")
        up = 0
        while up < len(steps) and steps[up] == "..":
            up += 1
        depth = 0 if os.path.isabs(path) else max(0, len(parts) - up)
        if depth and up < len(steps) and steps[up].lower() == "crew":
            if (parts[depth - 1].lower() == ".claude"
                    or (depth == len(target) - 1 and parts[:depth] == target[:-1])):
                nearby = True
        if (not changing and transfer and position >= transfer.end()
                and 0 < depth <= len(target)):
            # Compare only prefixes bounded by the fixed config path.
            tail = [] if path == "." else steps[up:]
            if (parts[:depth] == target[:depth]
                    and tail == target[depth:depth + len(tail)]):
                return True, True
        if changing:
            del parts[depth:]
            if path != ".":
                parts.extend(steps[up:])
            moved = True
            changing = False
    return nearby, False


def _assembled_config_named(text, nearby):
    """A config directory and a possible config name can be separate shell words."""
    folded = _fold_dotdot(text) if "/." in text else text
    if folded is None:  # too deep to fold: any crew directory may be meant
        if nearby or "crew" in text.lower():
            return True
        folded = text
    nearby = nearby or _CREW_DIRECTORY.search(folded)
    if not nearby:
        return False
    if _CONFIG_GLOB.search(folded):
        return True
    # Extractors and tree copies can supply config.json from their input
    # even when the command names only the destination directory.
    if _TREE_COPY.search(folded):
        return True
    # A source glob or tree can supply the filename. A literal backup
    # operand such as crew/config.json.bak is not a directory destination.
    copy_command = _COPY_COMMAND.search(folded)
    if copy_command:
        if _COPY_DIRECTORY.search(folded, copy_command.end()):
            return True
        if (_DIRECTORY_OPERAND.search(folded, 0, copy_command.start())
                and _COPY_VARIABLE.search(folded, copy_command.end())):
            return True
    removal = _DIRECTORY_REMOVE.search(folded)
    if removal and _DIRECTORY_OPERAND.search(folded, removal.end()):
        return True
    if re.search(r"/[$`]", folded):
        return True
    for part in _CONFIG_PART.finditer(folded):
        name = part["name"].lower()
        if name == "config.json" or (part["join"] and "config.json".startswith(name)):
            return True
    return False


def _resolved_machine_config():
    path = verify_trust.optional_machine_config_path()
    return os.path.normcase(os.path.realpath(path)) if path else None


def _machine_config_named(text, cwd, message=False, dynamic=False, real=os.path.realpath, msys=True, note=False):
    """Check literal targets and directory + filename assembled separately.

    Keep the conventional crew directory even with a custom config home.
    Like the store check, a partial literal can grow into the protected
    name, but a longer literal such as config.json.bak cannot.
    """
    # Removing backslashes on the second reading joins a Windows directory
    # to the filename. Still recognise a literal backup suffix there.
    lower = text.lower()
    if not note and "verifytrust" in lower and not re.search(r"config\.json\.[\w.-]+", text, re.I):
        return True
    cwd = cwd or os.getcwd()
    current = os.path.normcase(os.path.realpath(cwd))
    crew_cwd = os.path.basename(current).lower() == "crew"
    copy = _transfer_in(text)
    # Only discount verbs known to be arguments of one literal command: any other text may transfer.
    if copy and (message or _MESSAGE_COMMAND.match(text) and _PLAIN_COMMAND_RE.fullmatch(text)):
        copy = None
    # Escaped JSON quotes alone do not make each field a Windows path.
    if (not (copy or crew_cwd) and "crew" not in lower and ".json" not in lower
            and "/" not in text and "\\" not in text.replace('\\"', '')):
        return False
    text = text.replace("\\", "/")
    machine = _resolved_machine_config()
    nearby = machine is None and crew_cwd
    cd_nearby, direct = _cd_near_config(text, current, machine, copy, msys)
    if direct:
        return True
    nearby = nearby or cd_nearby
    if machine is None:
        return _assembled_config_named(text, nearby=nearby)
    directory = os.path.dirname(machine)
    basename = os.path.basename(machine).lower()
    nearby = nearby or current == directory
    # A quoted script can contain a second level of quotes around the directory.
    nearby = nearby or directory.replace("\\", "/").lower() + "/" in text.lower()
    # Long commands may repeat thousands of shell fragments: resolve each distinct path once and leave bare non-path
    # words to the text checks. Keep the last position so a resolved directory alias used as a copy operand is
    # distinguishable from a preceding cd into that directory.
    words = dict(_config_words(text, copy))
    # A plain, nonrecursive file copy cannot populate a subtree under home. The file and its folder are still checked.
    file_to_home = _FILE_TO_HOME.fullmatch(text)
    for word, position in words.items():
        # An earlier ancestor can supply an unresolved destination.
        operand = copy and (position >= copy.end() or dynamic and (
            "/" in word or word in {"~", ".", ".."} or _HOME_WORD.match(word)))
        if word.startswith("//") or ("/" not in word and not nearby and not operand
                                     and word.lower() != basename):
            continue
        path = os.path.normcase(real(os.path.join(cwd, _config_word(word, msys))))
        if path == machine:
            return True
        if operand and path == directory:
            return True
        if operand and not file_to_home and directory.startswith(path.rstrip(os.sep) + os.sep):
            return True
        if path == directory or os.path.dirname(path) == directory:
            nearby = True
    return _assembled_config_named(text, nearby)


def _config_read_only(written, tool):
    # A literal home-directory listing has no writable operand. Its options meet the same allowlist as other reads.
    if tool == "Bash" and _LIST_CREW.fullmatch(written):
        written = written.replace("~", ".").replace("*", "x")
    return _read_only(written)


def _machine_config_refusal(command, written, tool, cwd):
    """`_AUTO_REFUSAL` when a reading, also unquoted or joined, may change the machine config, or None."""
    if tool == "PowerShell" and scope_data.ps_only_reads(command) and _as_written(command, written):  # CLDDEV-370
        return None
    note = tool == "Bash" and scope_data.only_writes_text(written, cwd)  # lifts the bare-key rule
    message =tool == "Bash" and isinstance(written, str) and _COMMIT_MESSAGE.fullmatch(written)
    if tool == "Bash" and _as_written(command, written):
        command = scope_data.without_shown_paths(scope_data.without_git_names(scope_data.without_reads(command)))
    # Check variable destinations before joining turns $HOME\out into $HOMEout.
    variable_dest = "$" in command and scope_data.variable_destination(command.replace("\\", "/"), _TRANSFER)
    if tool == "Bash" and _as_written(written, written):  # before quotes go: in them a separator is text
        command = scope_data.without_cmd_switches(command)
    msys = scope_data.reads_msys_paths((written or "", command, bare := _QUOTE_RE.sub("", command)), tool)
    given = (scope_data.without_find_groups(command, written if tool == "Bash" else None, _as_written), bare)
    for text in filter(None, dict.fromkeys((*given, *scope_data.joined_writes(command)))):
        message = message or text not in given  # joined readings come last and hold no copy command
        if variable_dest:
            if _machine_config_named(text, cwd, message, dynamic=True, msys=msys, note=note) and not (
                    written and _config_read_only(written, tool)):
                return _AUTO_REFUSAL
        elif _machine_config_named(text, cwd, message, msys=msys, note=note) and not (
                written and _config_read_only(written, tool)):
            return _AUTO_REFUSAL
        if msys and not message and scope_data.git_bash_transfer(text, cwd, bool(variable_dest), globals()) and not (
                written and _config_read_only(written, tool)):
            return _AUTO_REFUSAL
    return None


_MESSAGE_HEAD = scope_data.MESSAGE_HEAD
_blank_message_literals = scope_data.blank_message_literals
_MESSAGE_STAGE = re.compile(
    rf"{_MESSAGE_HEAD.pattern}|(?:git[ \t]+(?:add|(?P<push>push)|status)|cat|ls|grep|wc|echo|cd|mkdir)(?=[ \t]|$)")
_PUSH_REMOTE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
_PUSH_REF = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*(:[A-Za-z0-9_][A-Za-z0-9_./-]*)?")


def _plain_message_stage(stage):
    match = _MESSAGE_STAGE.match(stage)
    if not match or not match["push"]:
        return bool(match)
    # Only -u (record upstream) is allowed. Git accepts abbreviated command options.
    words = [word for word in re.findall(r"[^ \t]+", stage[match.end():]) if word != "-u"]
    return not words or bool(_PUSH_REMOTE.fullmatch(words[0]) and all(
        _PUSH_REF.fullmatch(word) for word in words[1:]))


def _without_message_arguments(command, tool):
    """Treat literal messages as data only in a chain of plain listed commands."""
    if tool != "Bash" or "-" not in command:
        return command
    stripped = _blank_message_literals(command)
    if stripped == command or re.search(r"[$`(){}|<>]", stripped):
        return command
    stages = (part.strip(" \t") for part in re.split(r"[;&\n]", stripped))
    if not all(_plain_message_stage(stage) for stage in stages if stage):
        return command
    return stripped


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def _trust_reading_refusal(command, written=None, tool=None, cwd=None, deep=None):
    """Why one reading of a shell command is refused for the verify trust
    store, or None. Judged on the reading as written AND with every quote and
    backslash deleted, so `ap''prove`, `"approve"` and `app\\rove` (which a
    shell joins into the verb) read as the verb. `written` is the whole command
    as given and `tool` its shell: only they can grant the file-command
    exemption, because a joined reading can make several lines look like one.
    Without both there is none. The property shapes are read on this reading.
    `deep` False runs only the cheap checks, True only `_trust_scan_refusal`, None both, and a
    budget only the check of paths held in variables."""
    if _text_only_command(written, tool):
        # Its words are text (CLDDEV-179): only the store override stays refused by name.
        if _STORE_OVERRIDE_RE.search(command):
            return "it names CREW_VERIFY_TRUST_FILE, the verify trust store's test seam"
        return None
    plain = isinstance(written, str) and _plain_file_command(written, tool)
    command = _without_message_arguments(command, tool)
    if isinstance(deep, scope_data.Budget):
        return deep.refusal(command, tool, _as_written(command, written), _AUTO_REFUSAL)
    if tool == "Bash" and "test_" in command and _as_written(command, written):
        plain = plain or scope_data.runs_only_tests(command)
    if deep:
        return _trust_scan_refusal(command, plain, tool, written)
    changed = _machine_config_refusal(command, written, tool, cwd)
    if changed:
        return changed
    for text in dict.fromkeys((command, _QUOTE_RE.sub("", command))):
        if ("settings" in text.lower() and _WRITES_RE.search(text)
                and _SETTINGS_NAME.search(text)
                and (_TRUST_ENV_NAME.search(text) or scope_data.slashed_trust_name(text, written))):
            return _SETTINGS_REFUSAL
        if _TRUST_RE.search(text):
            return ("it changes the verify trust store (`verify_trust.py approve`, `allow-owner`, "
                    "`disallow-owner` or `revoke`); only a person at a terminal trusts a repo")
        if _TRUST_IMPORT_RE.search(text) and _TRUST_VERB_RE.search(text):
            return ("it drives the verify trust store through the module; only a person at a "
                    "terminal trusts a repo")
        if ((TRUST_STORE_NAME in text.lower() or _short_store(text)) and _store_write(text)
                or any(TRUST_STORE_NAME in joined.lower() for joined in scope_data.joined_writes(command))):
            return "it writes the verify trust store, which only a person at a terminal may change"
        assembled = _assembled_trust_refusal(text, plain, tool)
        if assembled:
            return assembled
        scripted = _script_verb_refusal(text)
        if scripted:
            return scripted
    return None if deep is False else _trust_scan_refusal(command, plain, tool, written)


def _trust_scan_refusal(command, plain, tool, written=None):
    """`_trust_reading_refusal` past its cheap checks: the quote scan, the wildcard-script rule."""
    opaque = _opaque_dynamic_import(command, tool)
    if opaque == _SCAN_OVER:
        return ("the trust check ran out of its work limit reading this command, and a command "
                "it cannot judge is refused; split it into smaller commands")
    if opaque:
        return ("it imports a module whose name is built or read at run time beside a writer "
                "call; only a person at a terminal trusts a repo")
    if plain:
        return None
    if tool == "Bash" and _as_written(command, written) and scope_data.runs_no_script(command):
        return None
    shaped = _without_property_shapes(_without_python_bodies(command, written, tool), tool)
    bare = _QUOTE_RE.sub("", shaped)
    runs = _runs_in_either_reading(shaped, bare, tool)
    listing = _loop_is_data(shaped, tool)  # read where the quotes still show
    return (_wildcard_script_refusal(shaped, runs, tool, listing)
            or _wildcard_script_refusal(bare, runs, tool, listing)
            or (_WILDCARD_REFUSAL if tool == "PowerShell" and any(
                scope_data.calls_wildcard(text, _may_name_python) for text in (shaped, bare)) else None)
            or scope_data.parsed_text_refusal(command, tool))


def trust_refusal(data, began=None):
    """Why a tool payload is refused for the verify trust store ALONE, or None. Judged before the scope mode is
    read, in a git repo or not: `off` (a config key a session can write) must not switch off the one rule that keeps
    a model from trusting a repo for itself. `began`: the time limit of the command whose sed runs this one."""
    tool = data.get("tool_name")
    tool_input = data.get("tool_input")
    if tool in SHELLS:
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        if not isinstance(command, str):
            return None
        if began is None:
            scope_built.SCRIPTS.begin()  # for the whole decision: `shell_refusal` goes on with it
        # Only bodies written as data go, and their redirects stay.
        command = _strip_heredocs(scope_data.without_plain_notes(command, tool, data.get("cwd")), tool, "prose")
        # Each distinct reading once, as `shell_refusal` does; each check only for what those before allow.
        readings = dict.fromkeys(_joined(command))
        for deep in (False, True, first := began or scope_data.Budget(), scope_spelled.Added(first, globals())):
            for reading in readings:
                reason = _trust_reading_refusal(reading, command, tool, data.get("cwd"), deep)
                if reason:
                    return reason
        return scope_moves.refusal(readings, data, first, globals()) or (
            scope_moves.sed_refusal(data, first, globals()) if began is None else None)
    try:
        store = os.path.normcase(os.path.abspath(verify_trust.store_path()))
    except verify_trust.TrustError:
        # A store location a repo can author (relative, from settings env) is
        # UNKNOWN to the trust check; the guard still refuses the store's names.
        store = None
    for target in targets(data):
        absolute = os.path.abspath(target)
        real = role_write_guard._resolve_real_target(absolute)  # pylint: disable=protected-access
        if tool in ("Write", "Edit", "MultiEdit"):
            candidate = os.path.join(data.get("cwd") or os.getcwd(), target)
            resolved = os.path.realpath(candidate)
            names = [os.path.normpath(p).replace("\\", "/").lower() for p in (candidate, resolved)]
            if (any(re.search(r"(?:^|/)\.claude/settings[^/]*\.json$", p) for p in names)
                    and _machine_edit_changes(tool, tool_input, candidate, settings=True)):
                return _SETTINGS_REFUSAL
            if ((any(p.endswith("/crew/config.json") for p in names)
                 or os.path.normcase(resolved) == _resolved_machine_config())
                    and _machine_edit_changes(tool, tool_input, candidate)):
                return _AUTO_REFUSAL
        for path in (absolute, real):
            if os.path.basename(path).lower() in (TRUST_STORE_NAME, TRUST_STORE_NAME + ".lock") \
                    or _short_store(os.path.basename(path)) \
                    or (store and os.path.normcase(path) in (store, store + ".lock")):
                return ("it writes the verify trust store, which only a person at a terminal "
                        "may change")
    return None


def shell_refusal(command, common, top=None,  # pylint: disable=too-many-positional-arguments
                  agent_type=None, tool=None, cwd=None):
    """Why a Bash/PowerShell `command` is refused, or None (module docstring, "Bash and PowerShell"). Textual on
    purpose, and conservative: a benign command that names crew's state beside a writing word is refused too. `top`
    is the worktree whose autopilot policy judges `crew_autopilot.py approve`; without it that command is refused.
    `agent_type`, when a non-empty string, is a subagent: the never-list is refused too. `tool` is the shell
    (`SHELLS`); without it nothing gets a trust exemption. The trust rules skip a saved note only beside plain
    commands (`scope_data.without_plain_notes`, ANEWINF-3331; `cwd` is the call's folder), a narrower list than
    `trust_refusal` has; every other rule reads it. Each distinct reading `_joined` gives is judged once, in order
    (A-0013): an autopilot approve runs about fourteen git calls, and three of those outran crew_hook's limit."""
    if not isinstance(command, str):
        return None
    kept = scope_data.without_plain_notes(command, tool, cwd)
    for reading, judged in dict.fromkeys(zip(_joined(command), _joined(kept))):
        reason = _reading_refusal(reading, command, common, top, agent_type, tool, (judged, kept))
        if reason:
            return reason
    return None


def _reading_refusal(command, written, common, top,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                     agent_type=None, tool=None, judged=None):
    """Why one reading (`_joined`) of the shell command `written` is refused, or None. `judged` is that
    reading and command as the trust rules read them. The autopilot bare-command rule judges `written` as written, so
    a line continuation never makes an approve bare."""
    if isinstance(agent_type, str) and agent_type.strip() and (
            _ACCEPT_RE.search(command) or _ADMIN_MERGE_RE.search(command)):
        return LANE_REFUSAL
    if _APPROVE_RE.search(command):
        return "it runs `crew_ticket.py approve`; approval comes from the user's own prompt"
    if _AUTOPILOT_APPROVE_RE.search(command):
        return _autopilot_refusal(written, top)
    if _HOOK_RE.search(command):
        return "it names the approval hook, which only the user's prompt may drive"
    trust = _trust_reading_refusal(*(judged or (command, written)), tool)
    if trust:
        return trust
    state = os.path.join(common, "crew") if common else None
    folded = os.path.normcase(command).replace("\\", "/")
    names_state = bool(_DOTGIT_CREW_RE.search(command)) or bool(
        state and os.path.normcase(state).replace("\\", "/") in folded)
    if names_state and _WRITES_RE.search(command) and not _read_only(command):
        return "it writes under <git-common-dir>/crew/, crew's approval and ledger state"
    store = os.path.normcase(confirm_store()).replace("\\", "/")
    if ((_CONFIRM_STORE_RE.search(command) or store in folded)
            and _WRITES_RE.search(command) and not _read_only(command)):
        return ("it writes under the confirm-config store, the receipts of the owner's "
                "double confirmation")
    return None


def _log(top, mode, decision, ticket, path, reason):
    row = "\t".join(str(c).replace("\t", " ").replace("\n", " ") for c in (
        int(time.time()), "scope", mode, decision, ticket or "-", path or "-", reason))
    try:
        log = os.path.join(top, GUARD_LOG)
        if os.path.isdir(os.path.dirname(log)):
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(row + "\n")
    except OSError:
        pass


def _deny(lines):
    sys.stderr.write("".join(line + "\n" for line in lines[:6]))
    return 2


def _note(text):
    sys.stdout.write(json.dumps({"systemMessage": text}) + "\n")
    return 0


def _broken_pointer(top, root, source):
    """A broken active-ticket pointer: refused under `block`, noted under
    `report`. Never the same as no active ticket."""
    mode, why = crew_ticket.effective_mode(root, None)
    reason = f"the active-ticket pointer is broken ({source})"
    _log(top, mode, "block" if mode == "block" else "report", None, "-", reason)
    if mode == "block":
        return _deny([f"SCOPE GUARD: refused -- {reason}.",
                      "  Point it at a real ticket: `crew_ticket.py activate --ticket <id>`,",
                      f"  or clear it: `crew_ticket.py deactivate`. ({why})"])
    return _note(f"scope-guard (report, would block): {reason}. ({why})")


def _store_held(data):
    """Why the call is refused for the run-approval stores, or None. None
    whenever no approval class is on (`crew_runapproval.store_refusal` reads
    the machine setting before the call), so this adds no refusal to a
    machine that never turned the route on. With a class on, a check
    that RAISES is a refusal in every `scope.mode`, `off` included: `main`
    allows an unjudged call outside block/auto, and an unjudged call must not
    reach the stores. One relief, so a broken check still leaves a session
    able to look: a shell command every reading of which is read-only."""
    try:
        return crew_runapproval.store_refusal(data, _joined, _read_only,
                                              role_write_guard._resolve_real_target)  # pylint: disable=protected-access
    except Exception as exc:  # pylint: disable=broad-except
        unjudged = (f"the run-approval store check could not judge it ({type(exc).__name__}), "
                    "and a call it cannot judge is refused in every scope.mode")
    try:
        command = (data.get("tool_input") or {}).get("command")
        if data.get("tool_name") in SHELLS and all(_read_only(r) for r in _joined(command)):
            return None
    except Exception:  # pylint: disable=broad-except
        pass
    return unjudged


def decide(data):
    """The exit code for one payload. Writes its own stderr/stdout."""
    if data is None:
        return None
    tool = data.get("tool_name")
    if tool not in TOOLS and tool not in SHELLS:
        return 0
    root = data.get("cwd") if isinstance(data.get("cwd"), str) else None
    root = root or os.environ.get("CLAUDE_PROJECT_DIR") or "."
    # In every mode, and for the call's own folder too (CLDDEV-372).
    try:
        spelled = tool in TOOLS and scope_data.spelling_refusal([root, *targets(data)], os.path.abspath(root))
    except Exception as exc:  # pylint: disable=broad-except
        # Refused here: `main` allows what it could not judge outside block/auto.
        return _deny([f"SCOPE GUARD: refused this {tool} call -- the guard could not judge its paths "
                      f"({type(exc).__name__}), and that is refused in every scope.mode."])
    if spelled:
        return _deny([f"SCOPE GUARD: refused this {tool} call -- {spelled}.", _SPELL_IT])
    # The run-approval stores (only while a class is on), judged like the trust refusal,
    # before the mode.
    held = _store_held(data)
    if held:
        return _deny([f"SCOPE GUARD: refused this {tool} call -- {held}."])
    try:
        trust = trust_refusal(data)
    except Exception as exc:  # pylint: disable=broad-except
        # Before the mode, like the check itself: an unjudged call must not reach the
        # trust store in any scope.mode, `off` and `report` included (fix round 3).
        return _deny([f"SCOPE GUARD: refused this {tool} call -- the verify trust check could "
                      f"not judge it ({type(exc).__name__}), and a call it cannot judge is "
                      "refused in every scope.mode."])
    if trust:
        # The one release: the plain command re-run with the owner's typed receipt for this
        # exact text (`crew_runapproval.guard_trust`). With the class off `more` is empty.
        release, more = crew_runapproval.guard_trust(data, os.path.dirname(os.path.abspath(__file__)))
        if release:
            return 0
        how = "" if trust == scope_moves.FETCH_REFUSAL else (
            "  Trust is given by the owner in a terminal: `python3 verify_trust.py approve --root <repo>`.")
        return _deny([f"SCOPE GUARD: refused this {tool} call -- {trust}.", *filter(None, [how]), *more])
    top = crew_ticket.toplevel(root)
    if not top or not crew_ticket.common_dir(root):  # no answer is not "no repository" (CLDDEV-373)
        said = crew_ticket.without_git(data, root, shell_refusal)
        if said or not top:
            return _deny(said) if said else 0
    configured, why = crew_ticket.configured_mode(top)
    if configured == "off":
        return 0
    common = crew_ticket.common_dir(root)
    if tool in SHELLS:
        tool_input = data.get("tool_input")
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        reason = shell_refusal(command, common, top, data.get("agent_type"), tool, root)
        if reason is None:
            return 0
        if reason == LANE_REFUSAL:
            _log(top, configured, "block", None, "-", "lane-never-list")
            return _deny([f"SCOPE GUARD: refused this {tool} command -- {reason}.",
                          "  Write it as a question for the owner and stop the lane."])
        _log(top, configured, "block", None, "-", f"{tool}: {reason}")
        return _deny([f"SCOPE GUARD: refused this {tool} command -- {reason}.",
                      "  Approval is recorded when the USER types `/crew:approve <id>`;",
                      "  ask them to, rather than running it for them."])
    state = os.path.join(common, "crew") if common else None
    paths = targets(data)
    base = os.path.abspath(root)
    for path in paths:
        if protected(top, state, path, base):
            _log(top, configured, "block", None, path, "crew approval/ledger state")
            return _deny([f"SCOPE GUARD: {path} is crew's approval/ledger state (or a record "
                          "it trusts) and is never written by Write/Edit.",
                          "  Approval is recorded when the USER types `/crew:approve <id>`."])
    ticket, source, broken = crew_ticket.resolve_active(root)
    if broken:
        return _broken_pointer(top, root, source)
    if not ticket:
        return 0
    mode, why = crew_ticket.effective_mode(root, ticket)
    if not paths:
        reason = "the call names no file path, so its scope cannot be judged"
        verdicts = [("-", False, reason)]
    else:
        # ONE read of spec.md: the approval's hash check and the Touch judged
        # below come from the same bytes (crew_ticket.status).
        approval = crew_ticket.accepted(root, ticket)
        verdicts = [(p,) + classify(top, common, ticket, approval["touch"], approval, p, base)
                    for p in paths]
    bad = [(p, reason) for p, ok, reason in verdicts if not ok]
    if not bad:
        return 0
    path, reason = bad[0]
    _log(top, mode, "block" if mode == "block" else "report", ticket, path, reason)
    if mode == "block":
        return _deny([f"SCOPE GUARD: refused {data.get('tool_name')} on {path}.",
                       f"  Reason: {reason}.",
                       f"  To widen scope: amend .work/tickets/{ticket}/spec.md ## Touch "
                       "(and plan.md), then ask the user to type",
                       f"  `/crew:approve {ticket}`. ({why})"])
    return _note(f"scope-guard (report, would block): {path} - {reason}. ({why})")


# CLDDEV-215 review 6: a decision that outruns the hook is none (crew_hook kills it, and an
# unarmed repo then allows). A regex holds the GIL, so only another process can stop one: a
# shell command past `_INLINE_LIMIT` is judged by this file run with `_JUDGE_FLAG`, killed at
# `_JUDGE_SECONDS`, and a killed or undecided child is a refusal in every scope.mode. A shorter
# command is not stopped as a whole: its text is short, and the scripts it names and its
# variables are read within limits of their own (`scope_built.Scripts`, `scope_data.Budget`).
_INLINE_LIMIT, _JUDGE_SECONDS, _JUDGE_FLAG = 4_096, 9.0, "--judge"


def _long_command(data):
    tool_input = data.get("tool_input") if isinstance(data, dict) else None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return isinstance(command, str) and len(command) > _INLINE_LIMIT and data.get("tool_name") in SHELLS


def _judge_in_child(data, seconds=_JUDGE_SECONDS):
    """`decide(data)` in a child, its output relayed; refused when not done at `seconds`, not started, or not 0 or 2."""
    argv, tool = [sys.executable, "-E", "-s", "-X", "utf8", *(["-B"] if sys.dont_write_bytecode else []),
                  os.path.abspath(__file__), _JUDGE_FLAG], data.get("tool_name")  # flags are not inherited
    try:
        child = subprocess.run(argv, input=json.dumps(data).encode("utf-8"), capture_output=True,
                               timeout=seconds, check=False)
    except subprocess.TimeoutExpired:
        why = f"it was still being judged after {seconds:g} s"
    except Exception as exc:  # pylint: disable=broad-except
        why = f"the guard could not start the process that judges a command this long ({type(exc).__name__})"
    else:
        for stream, said in ((sys.stdout, child.stdout), (sys.stderr, child.stderr)):
            stream.buffer.write(said)
            stream.flush()
        if child.returncode in (0, 2):
            return child.returncode
        why = f"the process judging it exited {child.returncode} without a decision"
    return _deny([f"SCOPE GUARD: refused this {tool} command -- {why}, and a command the guard cannot "
                  "judge is refused in every scope.mode; split it into smaller commands."])


def main():
    # One process judges one call: remember git's answers for it (see
    # crew_ticket.memoize_git) instead of asking again at every step.
    crew_ticket.memoize_git()
    data = _read_payload()
    if _JUDGE_FLAG not in sys.argv[1:] and _long_command(data):
        return _judge_in_child(data) or scope_built.after(data)
    try:
        code = decide(data)
    except Exception as exc:  # pylint: disable=broad-except
        root = (data or {}).get("cwd") if isinstance((data or {}).get("cwd"), str) else "."
        try:
            configured = crew_ticket.mode_at(root)
        except Exception:  # pylint: disable=broad-except
            configured = "block"
        if configured in ("block", "auto"):
            return _deny([f"SCOPE GUARD: could not judge this write ({type(exc).__name__}: "
                          f"{exc}); failing closed under scope.mode {configured}."])
        sys.stderr.write(f"scope-guard: could not judge this write ({type(exc).__name__}); "
                         "allowed.\n")
        return 0
    if code is None:
        try:
            mode = unjudged_mode(os.environ.get("CLAUDE_PROJECT_DIR") or ".")
        except Exception:  # pylint: disable=broad-except
            mode = "block"
        if mode == "block":
            return _deny(["SCOPE GUARD: the hook payload did not parse; failing closed "
                          "because the effective scope mode is block."])
        sys.stderr.write("scope-guard: hook payload did not parse; allowed unjudged.\n")
        return 0
    return code or (0 if _JUDGE_FLAG in sys.argv[1:] else scope_built.after(data))  # only adds (CLDDEV-314)


def unjudged_mode(root):
    """The EFFECTIVE mode for a payload that could not be read: `auto` is
    resolved against the active ticket (a broken pointer is `block`), so an
    `auto` repo past its ramp fails closed exactly like a `block` one."""
    top = crew_ticket.toplevel(root)
    if not top:
        return "block" if crew_ticket.armed_without_git(root) else "off"
    configured, _ = crew_ticket.configured_mode(top)
    if configured != "auto":
        return configured
    ticket, _source, broken = crew_ticket.resolve_active(root)
    if broken:
        return "block"
    return crew_ticket.effective_mode(root, ticket)[0]


if __name__ == "__main__":
    sys.exit(main())
