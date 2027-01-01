#!/usr/bin/env python3
"""Run crew's developer role on the Codex CLI, writing in ONE worktree (CLDDEV-198).

    python3 crew_codex_dev.py --root WORKTREE [--timeout SECONDS] < task.txt

`/crew:implement` used to dispatch a `codex` developer as prose. This is the
supported launch: one `codex exec` call, a write sandbox, a worktree, and a
contract the dispatcher can act on. It is NOT a hook and registers nothing.

THE CONTRACT. The active ticket's Touch list is fixed before the Stop gate
lock. Control paths keep their own checks. Line 1 of stdout is machine-readable.
The exit code says which of five things happened:

  0  `CODEX DEV OK: ran on codex <model>; changed <n> file(s)` plus each
     nonzero count: `; <j> ignored file(s) added, changed or removed` and
     `; <k> ignored file(s) too large to compare`. Then one `changed: <path>`
     line per file, `ignored-changed: <path>` for each gitignored change,
     then `ignored-unchecked: <path>` for each file over 64 MiB with matching
     size and modification time. The dispatcher inspects or deletes both
     kinds of ignored files before running anything in the worktree because
     a later gate may execute them. An optional `speed:` line when fast mode
     was requested or declined precedes Codex's final message (secrets
     redacted). Codex does NOT commit: its sandbox cannot write the shared
     `.git` directory a linked worktree commits into, and it is told not to
     try. The dispatcher reviews every `changed:` file (`git diff` alone
     misses untracked ones), commits on the ticket's branch
     with crew's own trailers, and records the dispatch (`crew_state.py
     --record-dispatch dev --role developer --provider codex --model <model>`)
     so QA's family guard knows a `gpt` model wrote the diff.
  3  `CODEX DEV UNAVAILABLE: <state> - <reason>`. Codex wrote nothing the
     dispatcher can rely on; a `timed-out` or `failed` run may leave PARTIAL
     edits in the worktree (inspect `git status`, never assume clean). After
     launch the reason ends with the same speed note when present. States:
     not-routed, not-installed, model-missing, model-unavailable, timed-out,
     failed, too-large, gate-busy (the Stop gate's lock stayed held, see
     THE STOP GATE below; nothing launched). This is could-not-tell, and the dispatcher STOPS and
     reports it. It never falls back to Claude on its own: writing the code on
     Claude instead is the owner's decision (re-pin `dev.roles.developer`).
  4  `CODEX DEV REFUSED: <reason>`. The root is not a safe place to write: not
     a linked git worktree, not its own top level, the main checkout, a
     protected or detached branch, a `.crew` that is not a plain directory.
     A missing or broken ticket, unreadable spec, or empty or invalid Touch
     list also refuses the run. Nothing was launched.
  8  `CODEX DEV MOVED A REF OUTSIDE THE BRANCH: <refs>` (a protected local or
     remote-tracking branch), `CODEX DEV MOVED HEAD OFF THE BRANCH: <why>`
     (the worktree is no longer on its starting branch: a switch to main at
     the same sha, or a detach), `CODEX DEV CHANGED CONTROL FILES: <paths>`
     (a `.crew/`, `.claude/`, `.githooks/`, `.gitattributes`, `.mcp.json`,
     `CLAUDE.local.md`, `.envrc`, `.vscode/`, `.codex/` or `.git` file in the
     worktree,
     ignored ones included, but not crew's own session state: `.crew/guard.log`
     and `.crew/.autoclear.log` may only grow (an edit or truncation counts),
     and the Stop gate's `.crew/.verify-gate.log` and `.last-stop`, their
     temp files are set aside (`.crew/STATUS.md` is not), a symlink at any of
     those paths still counts; context-watch's `.handoff-requested*` and
     `.autoclear-sent*` markers are NOT; or a `gitcommon:` (the shared git dir's
     `hooks/`, `info/`, or any config key but `branch.*` and
     `remote.*.fetch`) or `gitdir:` (this worktree's own
     git dir apart from HEAD, index and logs) file, was added, changed or
     removed), `CODEX DEV WROTE THE SHARED .git: committed <old>..<new>` (HEAD
     moved: Codex cannot commit inside its sandbox, so the sandbox did not
     hold), `CODEX DEV CHANGED A SIBLING WORKTREE: <what>` (another linked
     worktree's HEAD now names a protected branch or was detached, or its
     `config.worktree` changed), `CODEX DEV CHANGED THE MAIN CHECKOUT: <paths>`
     (a file tracked there at launch changed), `CODEX DEV CHANGED FILES
     OUTSIDE TOUCH: <paths>`, `CODEX DEV CHANGED TICKET: <files>` (spec or
     plan), `CODEX DEV CHANGED FLAGGED FILES: <paths>` (assume-unchanged or
     skip-worktree flags or content changed), or `CODEX DEV TREE UNKNOWN:
     <reason>` (including: the main checkout's HEAD moved AND its tracked
     files changed; a protected remote-tracking ref moved and `git
     ls-remote` could not confirm the remote holds the new tip). These checks
     run even on failure or timeout. The dispatcher stops and reports.
  2  usage: no task, an unreadable crew config, invalid or misplaced fastMode.

THE LAUNCH (`build_command`): `codex exec --json --sandbox workspace-write
--skip-git-repo-check -C <worktree> -c sandbox_workspace_write.network_access=false
-c sandbox_workspace_write.exclude_slash_tmp=true -c sandbox_workspace_write.exclude_tmpdir_env_var=true
[--model M] [-c model_reasoning_effort=E] [-c service_tier=fast]` and the prompt. `--sandbox
workspace-write` lets Codex write under `-C` and nowhere else; the network is
off; `/tmp` and `$TMPDIR` are not writable roots. Never passed:
`--dangerously-bypass-approvals-and-sandbox`, `--full-auto`, `danger-full-access`,
`--add-dir` and the hook-trust bypass. Before every launch, `command_problem`
accepts only the options crew builds. Codex's sandbox controls writes.
The flag check cannot enforce that boundary. Model and effort come from
`dev.codex.model` / `dev.codex.reasoningEffort` (or the `dev.roles.developer`
pin) through `crew_state.resolve_role`.

Only machine `dev.codex.fastMode: true` requests fast mode. A repo false
vetoes it. Crew checks `codex features list` first and builds at standard
speed if support is unclear. "Requested" is all crew can know. A service_tier
set in the user's own Codex config still applies to builds and reviews
whatever this key says.

ENVIRONMENT is an allow-list (`codex_env`), not the caller's whole environment.

THE STOP GATE: the dispatcher's Stop gate fires mid-run (a run outlasts one
Bash call) and, once a rule matches Codex's files, rewrites its records in
`.crew/`. So the run holds the gate's own lock, `.crew/.verify-gate.lock`, from
before the first snapshot to after the last check (`hold_gate`): a Stop in
between backs off with exit 0 and "NOTHING WAS VERIFIED this turn". A lock
another run holds is waited for up to LOCK_WAIT_S, then `gate-busy`.

TIMEOUT AND REAPING: `review_run.launch` (own process group, or a job object on
Windows, ended on timeout) then `review_run.stop_survivors`; what still escapes
is the orphan sweep `crew_reaper.py` finds.

LIMITS. Codex enforces the sandbox. Exit 8 is a best-effort tripwire.
Touch compares Git-visible changes at launch and finish, including files
already dirty at launch. Writes undone between snapshots can escape detection.
Ordinary ignored changes are reported only. Control files and the active
spec and plan stay protected even when ignored. Ignored hashes have a 64 MiB
per-file cap. Larger files are compared by size and modification time only.
A context-watch marker can trip the control check.
Outside the worktree we check protected refs, sibling HEADs and config.worktree,
and files tracked in main at launch. New untracked files in main are missed.
Tests use a fake CLI and cannot verify the Windows sandbox. Flag spellings are
those of `codex exec --help` (codex-cli 0.155.1,
docs/external-tool-formats.md). Probed live once on Windows (codex-cli 0.179.0,
2026-12-24): an edit inside Touch was exit 0, one outside was exit 8. Sandbox
enforcement was not probed.

GIT is resolved on PATH (`crew_common.require_tool`), never run by bare name.
No git on PATH is `CODEX DEV UNAVAILABLE: not-installed` (exit 3), checked
before anything else: without git the root's safety cannot be told.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

import crew_common
import crew_config
import crew_state
import crew_ticket
import crew_value
import kimi_probe
import review_checks
import review_run
import review_verdict

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_UNAVAILABLE = 3
EXIT_REFUSED = 4
EXIT_TREE = 8

DEFAULT_TIMEOUT = 1800
FAST_CHECK_S = 15
TASK_CAP = 64000
IGNORED_HASH_CAP = 64 * 1024 * 1024
_LARGE = "large "
STDIN_LIMIT = 4 * TASK_CAP + 4
SETTLE_S = 2.0
# A branch Codex may never be launched on: the integration branches, and
# detached HEAD (no branch to keep its work on).
PROTECTED_BRANCHES = ("main", "master", "develop", "development", "trunk")

# Flags that widen what Codex may do. `command_problem` refuses a command
# carrying any of them, whoever built it.
FORBIDDEN_FLAGS = ("--dangerously-bypass-approvals-and-sandbox", "--yolo", "--full-auto",
                   "--add-dir", "--dangerously-bypass-hook-trust")
FORBIDDEN_SANDBOXES = ("danger-full-access", "read-only")
_FIXED_SETTINGS = ("sandbox_workspace_write.network_access=false",
                   "sandbox_workspace_write.exclude_slash_tmp=true",
                   "sandbox_workspace_write.exclude_tmpdir_env_var=true")

ENV_ALLOW = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP",
    "TMPDIR", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
    "PROGRAMDATA", "PROGRAMFILES", "USER", "USERNAME", "LOGNAME", "SHELL", "TERM", "LANG",
    "CODEX_HOME", "OPENAI_API_KEY", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE",
    "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS"})
_ENV_PREFIXES = ("LC_",)

_MODEL_GONE = re.compile(
    r"(?:model[^\n]{0,80}(?:not found|does not exist|not supported|unknown|unavailable|"
    r"not available|invalid)|(?:unknown|invalid|unsupported) model)", re.IGNORECASE)

INSTRUCTIONS = (
    "You are crew's developer. Do exactly the task below by editing files in the current "
    "directory, which is a git worktree on the ticket's own branch.\n"
    "Rules, all of them binding:\n"
    "- Edit files only inside this directory. Never touch anything outside it, "
    "`.crew/config.json`, `.claude/`, hooks, settings or any secret.\n"
    "- Do not run `git commit`, `git push`, `git checkout`, `git switch`, `git branch`, "
    "`git reset`, `git stash` or `git worktree`. Leave your edits uncommitted: crew commits.\n"
    "- Add no `Co-Authored-By` trailer and no 'Generated with' line anywhere.\n"
    "- Write the test first when the task names one, run what the task tells you to run, "
    "and finish with a short report: what you changed, what you ran, what you did NOT "
    "verify.\n"
    f"- {crew_value.CORE}\n"
    f"- {crew_value.DELETE}\n"
    "\nTASK\n\n")


def _one_line(text):
    """Fold line breaks to ` / `: line 1 is the contract, so no reason or path
    may print a second, forged one."""
    return " / ".join(part for part in str(text).splitlines() if part) or ""


def _say(line, body=None):
    sys.stdout.write(_one_line(line) + "\n")
    if body:
        sys.stdout.write(body.rstrip("\n") + "\n")
    sys.stdout.flush()


def unavailable(state, reason):
    _say(f"CODEX DEV UNAVAILABLE: {state} - {kimi_probe.redact(reason)}")
    return EXIT_UNAVAILABLE


def refused(reason):
    _say(f"CODEX DEV REFUSED: {reason}")
    return EXIT_REFUSED


def codex_env(base=None):
    """The environment the Codex child gets: an allow-list of the caller's, never
    all of it. OPENAI_API_KEY is passed when set (Codex needs it); it is never
    printed or logged here."""
    source = os.environ if base is None else base
    return {k: v for k, v in source.items()
            if k.upper() in ENV_ALLOW or k.upper().startswith(_ENV_PREFIXES)}


def build_command(exe, root, prompt, model=None, effort=None, *, fast=False):
    """The one `codex exec` argv for a dev run. Pure; no `--add-dir`, no bypass."""
    cmd = [exe, "exec", "--json", "--sandbox", "workspace-write", "--skip-git-repo-check",
           "-C", root]
    for setting in _FIXED_SETTINGS:
        cmd += ["-c", setting]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["-c", f"model_reasoning_effort={effort}"]
    if fast:
        cmd += ["-c", "service_tier=fast"]
    return cmd + [prompt]


def command_problem(cmd, root):
    """Why `cmd` must not be launched, or None. The must-block: a write sandbox
    that is exactly `workspace-write`, rooted at `root`, with nothing widening it."""
    if not isinstance(cmd, (list, tuple)) or "exec" not in cmd:
        return "not a `codex exec` command"
    if any(not isinstance(part, str) or "\0" in part for part in cmd):
        return "invalid command argument"
    for flag in FORBIDDEN_FLAGS:
        if flag in cmd:
            return f"{flag} is never passed"
    if any(str(part).startswith("--dangerously") for part in cmd):
        return "a --dangerously-* flag is never passed"
    flags = cmd[:-1]  # the last element is the prompt, free text
    for part in flags:
        text = str(part)
        if text.startswith("--sandbox="):
            return "--sandbox=<mode> is never passed; use `--sandbox workspace-write`"
        if text.startswith("-s") and not text.startswith("--"):
            return "-s is never passed; use `--sandbox workspace-write`"
        if text.startswith("--config="):
            text = text[len("--config="):]
        if text.startswith(("sandbox_mode", "approval_policy")):
            return "a sandbox_mode or approval_policy override is never passed"
    if flags.count("--sandbox") != 1:
        return "exactly one --sandbox is required"
    if "--sandbox" not in cmd or cmd.index("--sandbox") + 1 >= len(cmd):
        return "no --sandbox is set"
    sandbox = cmd[cmd.index("--sandbox") + 1]
    if sandbox != "workspace-write" or sandbox in FORBIDDEN_SANDBOXES:
        return f"--sandbox {sandbox} is not workspace-write"
    if "-C" not in cmd or cmd.index("-C") + 1 >= len(cmd):
        return "no -C <worktree> is set"
    given = cmd[cmd.index("-C") + 1]
    if os.path.realpath(given) != os.path.realpath(root):
        return f"-C {given} is not the worktree {root}"
    # Flags only: the prompt (cmd[-1]) is free text and may name this key.
    if any("sandbox_workspace_write.writable_roots" in str(part) for part in flags):
        return "extra writable roots are never added"
    return _option_problem(cmd)


def _option_problem(cmd):
    """Accept only the options and settings build_command emits."""
    if not cmd[0] or cmd[1] != "exec":
        return "not a `codex exec` command"
    if not cmd[-1] or cmd[-1].startswith("-"):
        return "invalid prompt"
    switches = ("--json", "--skip-git-repo-check")
    seen = set()
    settings = {}
    args = iter(cmd[2:-1])
    for option in args:
        if option not in switches and option not in ("--sandbox", "-C", "--model", "-c"):
            name = re.match(r"--[a-zA-Z0-9-]+|-[a-zA-Z]", option)
            return f"unexpected option {name.group()}" if name else "unexpected command argument"
        if option != "-c" and option in seen:
            return f"duplicate {option}"
        seen.add(option)
        if option in switches:
            continue
        value = next(args, None)
        if not value or value.startswith("-"):
            return f"invalid {option} argument"
        if option == "-c":
            key = value.partition("=")[0]
            if key in settings:
                return "duplicate -c setting"
            if (value not in _FIXED_SETTINGS and value != "service_tier=fast"
                    and not re.fullmatch(r"model_reasoning_effort=[a-zA-Z0-9_-]+", value)):
                return "invalid -c setting"
            settings[key] = value
    for required in (*switches, "--sandbox", "-C"):
        if required not in seen:
            return f"missing {required}"
    if not all(setting in settings.values() for setting in _FIXED_SETTINGS):
        return "missing required -c setting"
    return None


def _git(root, *args):
    """stdout of `git -C root args` stripped, or None on any failure (git not
    on PATH included: `ToolNotFound` is an OSError)."""
    try:
        done = subprocess.run((crew_common.require_tool("git"), "-C", root) + args,
                              capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, check=False, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def check_root(root):
    """(problem, branch). `problem` is why `root` is not a safe place for a
    write run, or None. Safe means: its own git top level, a LINKED worktree
    (never the main checkout), on a named branch outside PROTECTED_BRANCHES."""
    if not os.path.isdir(root):
        return f"{root} is not a directory", None
    top = _git(root, "rev-parse", "--show-toplevel")
    if top is None:
        return f"{root} is not inside a git work tree", None
    if os.path.realpath(top) != os.path.realpath(root):
        return f"{root} is not the top of its work tree ({top}); pass the worktree root", None
    git_dir = _git(root, "rev-parse", "--absolute-git-dir")
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if git_dir is None or common is None:
        return "the git directory could not be determined", None
    if os.path.realpath(git_dir) == os.path.realpath(common):
        return f"{root} is the main checkout, not a linked worktree", None
    branch = _git(root, "symbolic-ref", "--short", "-q", "HEAD")
    if not branch:
        return "HEAD is detached: there is no branch to keep the work on", None
    if branch.lower() in PROTECTED_BRANCHES:
        return f"the branch is `{branch}`, a protected integration branch", None
    return None, branch


def _protected_ref(name):
    """True for `refs/heads/<p>` and `refs/remotes/<remote>/<p>`, p in
    PROTECTED_BRANCHES (case-insensitive)."""
    if name.startswith("refs/heads/"):
        return name[len("refs/heads/"):].lower() in PROTECTED_BRANCHES
    if name.startswith("refs/remotes/"):
        _remote, _, tail = name[len("refs/remotes/"):].partition("/")
        return tail.lower() in PROTECTED_BRANCHES
    return False


def other_refs(root, branch):
    """{ref: sha} of every PROTECTED branch ref other than this one: the local
    `refs/heads/<p>` and the remote-tracking `refs/remotes/<remote>/<p>` for
    each p in PROTECTED_BRANCHES, or None when they cannot be listed. A change
    here means Codex (or something) moved main from inside the worktree.
    Other lanes' branches and tags are not compared: on a shared .git they move
    all the time and a run lasts up to 30 minutes, so comparing them made valid
    runs exit 8 (CLDDEV-198 review round 1). A remote-tracking ref that moves
    during the run is not an alarm only when it now equals the live remote
    tip (`remote_move`, via `git ls-remote`): another session's fetch."""
    out = _git(root, "for-each-ref", "--format=%(refname) %(objectname)")
    if out is None:
        return None
    own = f"refs/heads/{branch}"
    return {name: sha for name, _, sha in (line.partition(" ") for line in out.splitlines())
            if name and name != own and _protected_ref(name)}


def main_checkout(root):
    """The main checkout's path (parent of the shared .git), or None."""
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common or os.path.basename(common.rstrip("/\\")) != ".git":
        return None
    return os.path.dirname(common.rstrip("/\\"))


def changed_files(root):
    """Paths git sees as changed or new in the worktree, or None when it cannot tell.
    `--no-renames` keeps each `-z` entry one `XY path` (a rename would add a
    second, bare original-path entry), and the output is NOT stripped: the
    first entry's leading space (` M path`) is part of its status code."""
    try:
        done = subprocess.run(
            (crew_common.require_tool("git"), "-C", root, "status", "--porcelain=v1", "-z",
             "--no-renames",
             "--untracked-files=all"), capture_output=True,
            stdin=subprocess.DEVNULL, check=False, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return sorted({entry[3:].decode("utf-8", errors="surrogateescape")
                   for entry in done.stdout.split(b"\0") if len(entry) > 3})


def _digest(path):
    return _file_digest(path, None)


def _file_digest(path, cap):
    if os.path.islink(path):
        return "link " + os.readlink(path)
    digest = hashlib.sha256()
    with open(path, "rb", buffering=0) as fh:
        if cap is not None:
            info = os.fstat(fh.fileno())
            if info.st_size > cap:
                return f"{_LARGE}{info.st_size} {info.st_mtime_ns}"
        total = 0
        while True:
            size = 128 * 1024
            chunk = fh.read(size if cap is None else min(size, cap - total + 1))
            if not chunk:
                return digest.hexdigest()
            total += len(chunk)
            if cap is not None and total > cap:
                info = os.fstat(fh.fileno())
                return f"{_LARGE}{info.st_size} {info.st_mtime_ns}"
            digest.update(chunk)


def _ticket_scope(root):
    """Freeze Touch and the contract digests from the same read before taking the gate."""
    ticket, source, broken = crew_ticket.resolve_active(root)
    if broken or not ticket:
        raise ValueError(source)
    top = os.path.realpath(root)
    contract = crew_ticket.read_contract(top, ticket)
    if contract["spec.md"] is None:
        raise ValueError(f"cannot read {ticket}/spec.md")
    touch, problems = crew_ticket.parse_touch(contract["spec.md"].decode("utf-8-sig", errors="strict"))
    if problems or not touch:
        raise ValueError(", ".join(problems) or "empty Touch")
    folder = crew_ticket.ticket_dir(top, ticket)
    states = {}
    for name, data in contract.items():
        path = os.path.join(folder, name)
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            if data is not None:
                raise
            states[path] = None
            continue
        if data is None or not stat.S_ISREG(mode):
            raise ValueError(f"cannot fingerprint {path}")
        states[path] = (mode, hashlib.sha256(data).hexdigest())
    return touch, states


def _path_state(path, *, missing_ok=True):
    """Only a missing top-level entry counts as absent. Propagate walk and read errors."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if missing_ok:
            return None
        raise
    mode = info.st_mode
    if stat.S_ISREG(mode) or stat.S_ISLNK(mode):
        return mode, _digest(path)
    if not stat.S_ISDIR(mode) or getattr(info, "st_reparse_tag", 0):
        raise OSError(f"unsupported file type: {path}")
    with os.scandir(path) as entries:
        return mode, {entry.name: _path_state(entry.path, missing_ok=False) for entry in entries}


def _flagged(root):
    """Keep the tag too, so changing one flag into another counts."""
    done = subprocess.run(
        (crew_common.require_tool("git"), "-C", root, "ls-files", "-v", "-z"),
        capture_output=True, stdin=subprocess.DEVNULL, check=True, timeout=60)
    states = {}
    for record in done.stdout.split(b"\0"):
        if not record:
            continue
        tag, _, raw = record.partition(b" ")
        if len(tag) != 1 or not raw:
            raise ValueError("malformed ls-files entry")
        if tag.islower() or tag == b"S":
            path = raw.decode("utf-8", errors="surrogateescape")
            states[path] = tag, _path_state(os.path.join(root, path))
    return states


def _touch_snapshot(root, files, previous=()):
    if files is None:
        raise OSError("cannot list changes")
    # A reverted edit or removed untracked file drops out of status.
    paths = set(files).union(previous)
    return {path: _path_state(os.path.join(root, path.rstrip("/"))) for path in paths
            if path.partition("/")[0] not in CONTROL_PATHS}, _flagged(root)


def _touch_line(root, scope, snapshot, files):
    touch, contract = scope
    before, flags = snapshot
    try:
        changed = [os.path.basename(path) for path, state in contract.items() if _path_state(path) != state]
        after, current = _touch_snapshot(root, files, before)
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError) as exc:
        return f"CODEX DEV TREE UNKNOWN: {exc}", EXIT_TREE
    if changed:
        return "CODEX DEV CHANGED TICKET: " + ", ".join(changed), EXIT_TREE
    flagged = sorted(p for p in flags.keys() | current.keys() if flags.get(p) != current.get(p))
    if flagged:
        return "CODEX DEV CHANGED FLAGGED FILES: " + ", ".join(flagged), EXIT_TREE
    # A newly listed deletion has state None, distinct from a clean launch path.
    outside = sorted(p for p, state in after.items() if (p not in before or before[p] != state)
                     and not crew_ticket.in_touch(p, touch))
    if outside:
        return "CODEX DEV CHANGED FILES OUTSIDE TOUCH: " + ", ".join(outside), EXIT_TREE
    return None


def ignored_fingerprint(root):
    """Map paths to hashes or large-file metadata for gitignored files outside
    CONTROL_PATHS (those are fingerprinted, and fail closed, on their own), or
    None when git cannot list them or a file cannot be read. `git status`
    without `--ignored` hides these, so `changed:` never names them, yet an
    ignored file can be code a later gate runs outside the sandbox: a
    `__pycache__/*.pyc` Python loads instead of its source, `node_modules/.bin/`,
    a `.venv` interpreter (CLDDEV-198 fix round 7). `--ignored=traditional` with
    `--untracked-files=all` names each file inside an ignored directory."""
    try:
        done = subprocess.run(
            (crew_common.require_tool("git"), "-C", root, "status", "--porcelain=v1", "-z",
             "--no-renames", "--ignored=traditional", "--untracked-files=all"),
            capture_output=True, text=True, encoding="utf-8", errors="surrogateescape",
            stdin=subprocess.DEVNULL, check=False, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    out = {}
    try:
        for entry in done.stdout.split("\0"):
            if not entry.startswith("!! "):
                continue
            rel = entry[3:]
            if rel.split("/", 1)[0] in CONTROL_PATHS:
                continue
            full = os.path.join(root, rel.rstrip("/"))
            if os.path.isdir(full) and not os.path.islink(full):
                for here, dirs, files in os.walk(full):
                    dirs.sort()
                    for name in sorted(files + [d for d in dirs
                                                if os.path.islink(os.path.join(here, d))]):
                        path = os.path.join(here, name)
                        key = os.path.relpath(path, root).replace(os.sep, "/")
                        out[key] = _file_digest(path, IGNORED_HASH_CAP)
            elif os.path.lexists(full):
                out[rel] = _file_digest(full, IGNORED_HASH_CAP)
    except OSError:
        return None
    return out


def ignored_changes(before, after):
    """Sorted ignored paths added, changed or removed during the run."""
    return sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))


def ignored_unchecked(before, after):
    """Large ignored files with matching size and time but unknown contents."""
    return sorted(path for path, value in after.items()
                  if value.startswith(_LARGE) and before.get(path) == value)


def _config_problem(root):
    for path in (crew_common.repo_config_file(root, "config.json"),
                 crew_config.GLOBAL_CONFIG_PATH):
        try:
            os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            return f"{path}: could not be checked ({type(exc).__name__})"
        why = crew_config._unreadable_config(path)  # pylint: disable=protected-access
        if why:
            return f"{path}: {why}"
    return None


def fast_mode(root):
    """Return (wanted, reason). A merged layer can hide an invalid value."""
    def read(cfg, source):
        dev = crew_state.dict_or_empty(cfg.get("dev"))
        roles = crew_state.dict_or_empty(dev.get("roles"))
        if "fastMode" in crew_state.dict_or_empty(roles.get("developer")):
            raise ValueError(f"{source}: use dev.codex.fastMode instead of dev.roles.developer.fastMode")
        value = crew_state.dict_or_empty(dev.get("codex")).get("fastMode")
        if value is not None and value is not True and value is not False:
            raise ValueError(f"{source}: dev.codex.fastMode must be null, true or false")
        return value

    repo = read(crew_state.load_config(root), "repo .crew/config.json")
    machine = read(crew_config.read_global_config(), "machine ~/.claude/crew/config.json")
    if repo is True and machine is not True:
        return False, "only the machine config (~/.claude/crew/config.json) can turn it on"
    return machine is True and repo is not False, None


def route(root):
    """(row, problem). `row` is `resolve_role` for dev/developer; `problem` is
    (state, reason) when Codex must not run. Raises ValueError on a broken config."""
    broken = _config_problem(root)
    if broken:
        raise ValueError(f"the crew config could not be read: {broken}")
    cfg = crew_config.resolve_config(root)
    problems = crew_config.provider_problems(cfg)
    if problems:
        raise ValueError(f"the crew config could not be read: {'; '.join(problems)}")
    row = crew_state.resolve_role(cfg, "dev", "developer")
    if row["provider"] != "codex":
        return row, ("not-routed", f"dev.roles.developer resolves to `{row['provider']}`, "
                                   "not codex")
    if not row.get("model"):
        return row, ("model-missing", "no model is pinned: set dev.codex.model (or "
                                      "dev.roles.developer.model); an unpinned Codex is not run "
                                      "for writing")
    row["fast"], row["speed_reason"] = fast_mode(root)
    return row, None


def fast_problem(stdout, stderr, code, timed_out):
    """Why the CLI did not confirm support, or None for one enabled row."""
    if timed_out:
        return f"could not tell: `codex features list` gave no answer within {FAST_CHECK_S}s"
    if code is None:
        return "could not tell: " + stderr
    if code != 0:
        return next((line.strip() for stream in (stderr, stdout)
                     for line in stream.splitlines() if line.strip()), f"exit {code}")
    rows = [fields for line in stdout.splitlines()
            if (fields := line.split()) and fields[0] == "fast_mode"]
    if not rows:
        return "this Codex does not list fast mode"
    if len(rows) != 1 or len(rows[0]) < 3 or rows[0][-1] not in ("true", "false"):
        return "could not tell: unexpected fast_mode rows in `codex features list`"
    if rows[0][-1] == "false":
        return "fast mode is switched off in Codex"
    return None


GENERATED_PREFIXES = ("graphify-out/",)


def _tracked(fingerprint):
    """{path: content digest} of the main checkout's TRACKED, non-generated
    files, from a `review_run.tree_fingerprint` (`{path: "<XY> <digest>"}`).
    Left out: HEAD and the index (staging by another session is not a write),
    untracked (`??`) and ignored (`!!`) entries -- other sessions' scratch
    files, crew's `.crew/` state, logs and caches appear there all hour -- and
    GENERATED_PREFIXES, which a background rebuild (graphify) rewrites. The
    status code is dropped, so only CONTENT counts, not staged-or-not."""
    meta = (review_run.HEAD_KEY, review_run.INDEX_KEY)
    return {key: str(value)[3:] for key, value in fingerprint.items()
            if key not in meta and not key.startswith(GENERATED_PREFIXES)
            and str(value)[:2] not in ("??", "!!")}


def main_changes(before_fp, after_fp):
    """Sorted paths tracked in the main checkout AT LAUNCH whose content differs
    after the run (changed, deleted or no longer tracked), or None when either
    fingerprint is missing (could not tell). The baseline is the fingerprint
    taken before launch, so a file another session had already edited and
    left alone during the run compares equal; one edited DURING the run does
    not, whoever edited it, and fails closed. Not compared: a path that was
    untracked or absent at launch (an untracked file in main is another
    session's as often as not; the run could only have created it, and the
    review of the worktree diff is where a stray file shows)."""
    if before_fp is None or after_fp is None:
        return None
    base, now = _tracked(before_fp), _tracked(after_fp)
    return sorted(path for path, digest in base.items() if now.get(path) != digest)


LS_REMOTE_TIMEOUT = 60


def live_remote_tip(root, name):
    """The sha the REMOTE itself holds for the remote-tracking ref `name`
    (`refs/remotes/<remote>/<p>`), or None when it cannot be told: `git
    ls-remote` failed, timed out, or did not list the branch. Run by the
    dispatcher, which has network; Codex does not. No prompt is shown: a
    credential prompt would hang an unattended run."""
    remote, _, branch = name[len("refs/remotes/"):].partition("/")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    try:
        done = subprocess.run(
            (crew_common.require_tool("git"), "-C", root, "ls-remote", "--", remote,
             f"refs/heads/{branch}"), capture_output=True, text=True, env=env,
            stdin=subprocess.DEVNULL, check=False, timeout=LS_REMOTE_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    for line in done.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.strip() == f"refs/heads/{branch}" and sha.strip():
            return sha.strip()
    return None


def remote_move(root, name, new):
    """How a MOVED protected ref is judged: "moved" (this run could have done
    it), "fetched" (a remote-tracking ref that now equals the live remote tip:
    another session's fetch) or "unknown" (the remote could not be asked).
    A local `refs/heads/<p>`, or a deleted remote-tracking ref, is always
    "moved". A remote-tracking move is never inferred to be a fetch from the
    local history: a commit forged locally, or a rewind to an older sha, looks
    the same there, so only the remote itself can say (CLDDEV-198 fix round 6)."""
    if not name.startswith("refs/remotes/") or new is None:
        return "moved"
    live = live_remote_tip(root, name)
    if live is None:
        return "unknown"
    return "fetched" if live == new else "moved"


def _tree_line(root, before, after_refs, main_after):
    """(line, exit) when something outside the branch changed or cannot be told."""
    if before["refs"] is None or after_refs is None:
        return "CODEX DEV TREE UNKNOWN: the repository's refs could not be listed", EXIT_TREE
    changed_refs = sorted(name for name in set(before["refs"]) | set(after_refs)
                          if before["refs"].get(name) != after_refs.get(name))
    judged = {name: remote_move(root, name, after_refs.get(name)) for name in changed_refs}
    moved = [name for name in changed_refs if judged[name] == "moved"]
    if moved:
        return ("CODEX DEV MOVED A REF OUTSIDE THE BRANCH: "
                + review_run._named(moved)), EXIT_TREE  # pylint: disable=protected-access
    unknown = [name for name in changed_refs if judged[name] == "unknown"]
    if unknown:
        named = review_run._named(unknown)  # pylint: disable=protected-access
        return ("CODEX DEV TREE UNKNOWN: a protected remote-tracking ref moved during the run "
                f"and the remote could not be asked whether it holds the new tip ({named}); "
                "could not tell a fetch from a forged ref"), EXIT_TREE
    if before["main"] is None:
        return None
    changed = main_changes(before["main_fp"], main_after)
    if changed is None:
        return "CODEX DEV TREE UNKNOWN: the main checkout could not be fingerprinted", EXIT_TREE
    if not changed:
        # Decision (CLDDEV-198 round 2): a main-checkout HEAD that moved while
        # every file tracked at launch is byte-identical is NOT an alarm. The
        # must-block is "codex never writes main, a protected ref or the main
        # checkout's tracked files"; protected refs (local and remote-tracking)
        # were compared above, and an unchanged tracked tree means no such file
        # was written. Another session committing or switching to a branch
        # with the same content is that case, and must not stop a valid run.
        return None
    named = review_run._named(changed)  # pylint: disable=protected-access
    if before["main_fp"].get(review_run.HEAD_KEY) != main_after.get(review_run.HEAD_KEY):
        # HEAD moved too: a checkout or pull by another session changes tracked
        # files on its own, so who wrote them cannot be told. Fail closed.
        return ("CODEX DEV TREE UNKNOWN: the main checkout's HEAD moved during the run and "
                f"files tracked at launch changed ({named}); could not tell whether Codex "
                "wrote them"), EXIT_TREE
    return f"CODEX DEV CHANGED THE MAIN CHECKOUT: {named}", EXIT_TREE


# `.mcp.json`, `CLAUDE.local.md`, `.envrc` and `.vscode` are files other tools
# load with no prompt (a project MCP server, session instructions, a direnv
# script, editor tasks) and are usually gitignored, so `git status` hides them
# (CLDDEV-198 fix round 4). `.codex` is Codex's own project config layer
# (`config.toml` with `[mcp_servers.*]`), loaded by the next codex launch in
# this worktree, so a planted server would start outside the sandbox (round 8).
CONTROL_PATHS = (".crew", ".claude", ".githooks", ".gitattributes", ".git",
                 ".mcp.json", "CLAUDE.local.md", ".envrc", ".vscode", ".codex")
# In the shared git dir (CLDDEV-198 fix round 2): hooks/ run at commit, info/
# holds exclude and attributes. The shared `config` is NOT hashed whole: other
# lanes rewrite it all the time (`worktree add -b X origin/main`, `push -u`
# write `branch.X.remote/merge`), which made valid runs exit 8 (round 3). Only
# every key except `branch.*` and `remote.*.fetch` is compared, see `config_fingerprint`.
COMMON_CONTROL = ("config.worktree", "hooks", "info")


def _watched_config_key(key):
    """True for every shared-config key EXCEPT the ones sibling lanes write
    all the time: `branch.*` and `remote.<n>.fetch` (`worktree add -b`,
    `push -u`, `branch X origin/main`). An allow-list of what may change, so a
    key git grows later (`trailer.*.cmd`, `submodule.*.update`,
    `interactive.diffFilter`, ...) fails closed (CLDDEV-198 fix round 4)."""
    section, _, rest = key.lower().partition(".")
    if section == "branch":
        return False
    return not (section == "remote" and "." in rest and rest.rpartition(".")[2] == "fetch")


def config_fingerprint(common):
    """{`gitcommon:config:<key>`: digest} of every key but the sibling-lane ones of the shared git
    config. Raises ValueError when git cannot read an existing file, so the
    caller reports could-not-tell, never a clean."""
    path = os.path.join(common, "config")
    if not os.path.isfile(path):
        return {}
    out = _git(common, "config", "--file", path, "--list", "-z")
    if out is None:
        raise ValueError("git config --list failed")
    groups = {}
    for entry in out.split("\0"):
        key, _, value = entry.partition("\n")
        if key and _watched_config_key(key):
            groups.setdefault(key, []).append(value)
    return {"gitcommon:config:" + key: hashlib.sha256("\0".join(vals).encode("utf-8")).hexdigest()
            for key, vals in groups.items()}
# crew's own session state in the WORKTREE's `.crew/` (CLDDEV-198 fix round
# 9). The dispatcher's CLAUDE_PROJECT_DIR is the worktree, and a run longer
# than one Bash call goes on while its Stop and PreToolUse hooks fire, so these
# are written mid-run by crew itself and made every valid run exit 8. Fixed
# tuples, never config. Everything else under `.crew/` (config.json, crew.json,
# verify.json, incident.json, `.approved-*`, the verified marker, ...) stays
# watched; a symlink at one of these paths is never set aside, since the
# hooks would then write through it outside the sandbox.
#   CREW_APPEND_LOGS  appended by the guards (crew_guards.py GUARD_LOG_PATH,
#                     crew_config._log_guard, cloud_guard._log) and auto-clear:
#                     only an append passes, an edit or truncation of what was
#                     there at launch is exit 8.
#   CREW_SESSION_STATE  rewritten whole: the quiet Stop gate's log and dedupe
#                     state (verify-gate.sh, `_log` / `_state`), read by no
#                     guard or gate. Not /crew:init's phase table (STATUS.md):
#                     no crew script writes it mid-run, so a write there is
#                     exit 8 (fails safe).
#   CREW_SESSION_PREFIXES  their mktemp siblings.
# NOT set aside (round 10): context-watch's `.handoff-requested*` and
# `.autoclear-sent*` markers. A hook READS them to decide (crew_ticket
# CREW_STATE_PATHS: crew_autocycle.read_marker allows the /clear send,
# auto-clear.sh stands it down), so one Codex plants is exit 8. Nor the Stop
# gate's records (fingerprint, passes, timings, the verified marker): the run
# holds the gate off instead (`hold_gate`), so the gate writes none of them.
CREW_APPEND_LOGS = (".crew/guard.log", ".crew/.autoclear.log")
CREW_SESSION_STATE = (".crew/.verify-gate.log", ".crew/.verify-gate.last-stop")
CREW_SESSION_PREFIXES = (".crew/.verify-gate.log.tmp", ".crew/.verify-gate.last-stop.tmp")
_APPEND = "append"


def _set_aside_crew_state(root, out):
    """Drop crew's rewritten session state from `out` and turn each append-only
    log into (`append`, size, digest, path); symlinks keep their link entry."""
    for rel in list(out):
        full = os.path.join(root, rel)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        if rel in CREW_APPEND_LOGS:
            with open(full, "rb") as fh:
                data = fh.read()
            out[rel] = (_APPEND, len(data), hashlib.sha256(data).hexdigest(), full)
        elif rel in CREW_SESSION_STATE or rel.startswith(CREW_SESSION_PREFIXES):
            del out[rel]


def _appended_only(old, new):
    """True when `new` is the same log as `old` with bytes added at the end."""
    if not (isinstance(old, tuple) and isinstance(new, tuple)) or new[1] < old[1]:
        return False
    try:
        with open(new[3], "rb") as fh:
            head = fh.read(old[1])
    except OSError:
        return False
    return len(head) == old[1] and hashlib.sha256(head).hexdigest() == old[2]


def _control_changed(old, new):
    """False when a control entry is unchanged, or an append-only log only grew."""
    if old == new:
        return False
    if isinstance(new, tuple) and old is None:
        return False  # a guard's first row created the log during the run
    return not _appended_only(old, new)


# Files of this worktree's own git dir that git rewrites by itself.
OWN_GITDIR_SKIP =("HEAD", "index", "logs", "ORIG_HEAD", "FETCH_HEAD", "MERGE_HEAD",
                   "COMMIT_EDITMSG", "AUTO_MERGE")


def control_fingerprint(root):
    """{path: digest} of the worktree's crew/Claude/git control paths, tracked
    or ignored alike (`git status` hides the ignored ones: `.crew/*` and
    `.claude/settings.local.json` are gitignored in most repos), or None when
    it cannot be read. The worktree root is writable by design, so this is the
    only place a write to the crew config (qa routing, family-guard inputs) or
    a Claude settings file would show (CLDDEV-198 fix round 1)."""
    out = {}
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    own = _git(root, "rev-parse", "--absolute-git-dir")
    if not common or not own:
        return None

    def add_tree(top, base, prefix="", skip=()):
        if os.path.islink(top) or os.path.isfile(top):
            out[prefix + os.path.relpath(top, base).replace(os.sep, "/")] = _digest(top)
            return
        for here, dirs, files in os.walk(top):
            dirs.sort()
            for entry in sorted(files + [d for d in dirs
                                         if os.path.islink(os.path.join(here, d))]):
                full = os.path.join(here, entry)
                rel = os.path.relpath(full, base).replace(os.sep, "/")
                if not rel.startswith(skip):
                    out[prefix + rel] = _digest(full)

    try:
        for name in CONTROL_PATHS:
            top = os.path.join(root, name)
            if os.path.lexists(top):
                add_tree(top, root)
        _set_aside_crew_state(root, out)
        # A linked worktree's `.git` is only a pointer file: the config, the
        # hooks and `info/` live in the shared common dir, and a hook there runs
        # at the dispatcher's next `git commit`, outside the sandbox.
        for name in COMMON_CONTROL:
            top = os.path.join(common, name)
            if os.path.lexists(top):
                add_tree(top, common, "gitcommon:")
        out.update(config_fingerprint(common))
        # This worktree's own git dir: everything but what git moves by itself.
        add_tree(own, own, "gitdir:", skip=OWN_GITDIR_SKIP)
    except (OSError, ValueError):
        return None
    return out


def _control_line(before, after):
    """(line, exit) when a control path was added, changed or removed, or cannot be told."""
    if before is None or after is None:
        return ("CODEX DEV TREE UNKNOWN: the worktree's crew/Claude control files could not "
                "be fingerprinted"), EXIT_TREE
    changed = sorted(p for p in set(before) | set(after)
                     if _control_changed(before.get(p), after.get(p)))
    if changed:
        return ("CODEX DEV CHANGED CONTROL FILES: "
                + review_run._named(changed)), EXIT_TREE  # pylint: disable=protected-access
    return None


def sibling_heads(root):
    """{worktree name: (HEAD text, config.worktree digest or None)} for every
    OTHER linked worktree of the shared git dir (`<common>/worktrees/*`), or
    None when they cannot be read. HEADs are not hashed whole and compared:
    siblings switch branches legitimately; `_sibling_line` judges them
    (CLDDEV-198 fix round 6)."""
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    own = _git(root, "rev-parse", "--absolute-git-dir")
    if not common or not own:
        return None
    top = os.path.join(common, "worktrees")
    out = {}
    try:
        if not os.path.isdir(top):
            return out
        for name in sorted(os.listdir(top)):
            here = os.path.join(top, name)
            if os.path.realpath(here) == os.path.realpath(own) or not os.path.isdir(here):
                continue
            head_path = os.path.join(here, "HEAD")
            head = None
            if os.path.lexists(head_path):
                with open(head_path, "rb") as fh:
                    head = fh.read().decode("utf-8", errors="replace").strip()
            cfg_path = os.path.join(here, "config.worktree")
            cfg = None
            if os.path.lexists(cfg_path):
                with open(cfg_path, "rb") as fh:
                    cfg = hashlib.sha256(fh.read()).hexdigest()
            out[name] = (head, cfg)
    except OSError:
        return None
    return out


def _protected_head(head):
    return bool(head) and head.startswith("ref: ") and _protected_ref(head[len("ref: "):].strip())


def _sibling_line(before, after):
    """(line, exit) when a sibling worktree's HEAD now names a protected branch
    it did not name at launch, was detached from a branch, or its
    `config.worktree` changed; or when they cannot be read."""
    if before is None or after is None:
        return ("CODEX DEV TREE UNKNOWN: the sibling worktrees' HEADs could not be read"), EXIT_TREE
    bad = []
    for name, (head, cfg) in sorted(after.items()):
        old_head, old_cfg = before.get(name, (None, None))
        if _protected_head(head) and head != old_head:
            bad.append(f"{name} HEAD now {head[len('ref: '):].strip()}")
        elif head is not None and not head.startswith("ref: ") and (old_head or "").startswith(
                "ref: "):
            bad.append(f"{name} HEAD detached")
        if cfg != old_cfg:
            bad.append(f"{name} config.worktree")
    if bad:
        return ("CODEX DEV CHANGED A SIBLING WORKTREE: "
                + review_run._named(bad)), EXIT_TREE  # pylint: disable=protected-access
    return None


def _head_line(root, branch):
    """(line, exit) when the worktree is no longer on the branch it started on
    (a switch to main at the same sha moves no ref and no HEAD sha), or None."""
    problem, now = check_root(root)
    if problem or now != branch:
        return (f"CODEX DEV MOVED HEAD OFF THE BRANCH: started on `{branch}`, now "
                f"{problem or '`' + str(now) + '`'}"), EXIT_TREE
    return None


def _commit_line(root, before_head):
    """(line, exit) when HEAD moved on the branch. Codex's sandbox cannot write
    the shared `.git`, so a new commit proves objects, refs and logs were
    written outside it: the sandbox did not hold, and the diff is not what
    the dispatcher would review."""
    head = _git(root, "rev-parse", "HEAD")
    if head is None:
        return "CODEX DEV TREE UNKNOWN: HEAD could not be read after the run", EXIT_TREE
    if head != before_head:
        return (f"CODEX DEV WROTE THE SHARED .git: committed {before_head[:9]}..{head[:9]}; "
                "the sandbox did not hold"), EXIT_TREE
    return None


# HOLDING THE STOP GATE OFF (CLDDEV-198 fix round 10). A run outlasts one Bash
# call, so the dispatcher's turn ends and its Stop gate (verify-gate.sh, cwd
# the worktree) fires mid-run. Once Codex has written a file a rule matches,
# the gate runs it and rewrites `.crew/.verify-gate.fingerprint`,
# `.passes.json`, `.record.json`, `.timings.json` and `.verify-verified-at`,
# and every valid run was exit 8. Those files cannot be set aside: the
# verified marker steers the gate. So the run takes the gate's OWN lock, the
# way a second gate would: `mkdir .crew/.verify-gate.lock`, an exclusive-create
# `claim` inside it (CLDDEV-348: not every host's `mkdir` is atomic, so the
# claim decides who holds it - verify-gate.sh lock_take), then a `deadline`
# past the run's timeout, a `token`, and an `owner` line the gate can ask the
# liveness of. A Stop that finds it backs off with exit 0 and says "NOTHING
# WAS VERIFIED this turn" (verify-gate.sh lock_back_off); a dead holder is
# reclaimed (lock_owner_state). The lock is part of the control fingerprint,
# so Codex removing or editing it is exit 8. Released only while the token is
# ours, after the post-run checks.
GATE_LOCK = ".crew/.verify-gate.lock"
LOCK_MARGIN_S = 900   # settle, ls-remote per moved ref, ignored-file hashing
LOCK_WAIT_S = 120     # how long a run waits for a gate that holds the lock
LOCK_POLL_S = 1.0


def _owner_line(token):
    """`win <pid> <epoch> <token>` or `proc <pid> <start ticks> <token>`, the
    forms verify_record.owner_state asks the liveness of, or None."""
    if os.name == "nt":
        return f"win {os.getpid()} {int(time.time())} {token}"
    try:
        with open(f"/proc/{os.getpid()}/stat", encoding="ascii", errors="replace") as fh:
            start = int(fh.read().rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return None
    return f"proc {os.getpid()} {start} {token}"


def _write_lock_file(path, text):
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text + "\n")
    os.replace(tmp, path)


def _take_lock(lock):
    """verify-gate.sh `lock_take`, step for step. "ours": this call made the
    directory and created `claim` in it. "held": the directory is there, or a
    rival claimed it. "unclaimable": nothing can be written inside it and no
    holder was seen. An unclaimed directory is removed before anything else
    (`rmdir`, so one with something in it is left), then the take is retried,
    at most three times. An OSError from `mkdir` other than EEXIST is raised."""
    claim = os.path.join(lock, "claim")
    for _ in range(3):
        try:
            os.mkdir(lock)
        except FileExistsError:
            return "held"
        try:
            with open(claim, "x", encoding="ascii"):
                pass
            return "ours"
        except OSError:
            if os.path.lexists(claim):
                return "held"
        try:
            os.rmdir(lock)
            continue
        except OSError:
            if os.path.lexists(claim):
                return "held"
            if os.path.isdir(lock):
                return "unclaimable"
    return "unclaimable"


def _drop_made(made):
    if made:
        try:
            os.rmdir(made)
        except OSError:
            pass


def hold_gate(root, timeout):
    """Take the Stop gate's lock for this run. Returns (held, problem): `held`
    is (lock path, token, crew dir if this created it) to pass to
    `release_gate`; `problem`, when the run must not start, says so and
    returns its exit code."""
    crew = os.path.join(root, ".crew")
    made = None
    if os.path.islink(crew) or (os.path.lexists(crew) and not os.path.isdir(crew)):
        return None, lambda: refused("`.crew` in the worktree is not a plain directory: the "
                                     "Stop gate cannot be held off it")
    lock = os.path.join(root, GATE_LOCK)
    took = False
    try:
        if not os.path.lexists(crew):
            os.mkdir(crew)
            made = crew
        waited = time.monotonic() + LOCK_WAIT_S
        while True:
            state = _take_lock(lock)
            if state == "ours":
                took = True
                break
            if state == "unclaimable":
                # The gate runs its checks unlocked here. A run cannot: with no
                # lock held, its Stop gate would rewrite the records mid-run.
                _drop_made(made)
                return None, lambda: unavailable(
                    "failed", f"the Stop gate's lock {GATE_LOCK} could not be claimed (nothing "
                              "can be written inside it) and no holder was seen; nothing was "
                              "launched")
            if time.monotonic() >= waited:
                _drop_made(made)
                return None, lambda: unavailable(
                    "gate-busy", f"the Stop gate's lock {GATE_LOCK} is still held (a gate "
                                 f"run, or another Codex run) after {LOCK_WAIT_S}s; nothing "
                                 "was launched")
            time.sleep(LOCK_POLL_S)
        token = f"codex-dev-{os.getpid()}-{int(time.time())}-{os.urandom(4).hex()}"
        _write_lock_file(os.path.join(lock, "deadline"),
                         str(int(time.time()) + int(timeout) + LOCK_MARGIN_S))
        _write_lock_file(os.path.join(lock, "token"), token)
        owner = _owner_line(token)
        if owner:
            _write_lock_file(os.path.join(lock, "owner"), owner)
    except OSError as exc:
        if took:
            shutil.rmtree(lock, ignore_errors=True)
        _drop_made(made)
        why = f"the Stop gate's lock could not be taken: {exc}"
        return None, lambda: unavailable("failed", why)
    return (lock, token, made), None


def release_gate(held):
    """Remove the lock only while its token is still ours, then a `.crew` this
    run made, if it is empty. Never raises."""
    if not held:
        return
    lock, token, made = held
    try:
        with open(os.path.join(lock, "token"), encoding="utf-8") as fh:
            mine = fh.read().strip() == token
    except OSError:
        mine = False
    if mine and not os.path.islink(lock):
        shutil.rmtree(lock, ignore_errors=True)
    _drop_made(made)


def _snapshot(root, branch):
    main = main_checkout(root)
    return {"branch": branch, "control": control_fingerprint(root),
            "siblings": sibling_heads(root), "ignored": ignored_fingerprint(root),
            "refs": other_refs(root, branch), "main": main,
            "main_fp": review_run.tree_fingerprint(main) if main else None,
            "head": _git(root, "rev-parse", "HEAD")}


def run(args, task):  # pylint: disable=too-many-return-statements
    root = os.path.abspath(args.root)
    if crew_common.resolve_tool("git") is None:
        # Before check_root: without git every probe there returns None, and
        # "not inside a git work tree" would be a guess, not a finding.
        return unavailable("not-installed", "`git` is not on PATH; could not tell whether "
                                            f"{root} is a safe worktree")
    problem, branch = check_root(root)
    if problem:
        return refused(problem)
    try:
        row, blocked = route(root)
    except (OSError, ValueError) as exc:
        _say(f"crew-codex-dev: {exc}")
        return EXIT_USAGE
    if blocked:
        return unavailable(*blocked)
    if len(task) > TASK_CAP:
        return unavailable("too-large", f"the task is {len(task)} characters, over the "
                                        f"{TASK_CAP} cap")
    exe = review_checks.resolve_executable("codex")
    if not exe:
        return unavailable("not-installed", "the `codex` CLI is not on PATH")
    try:
        scope = _ticket_scope(root)
    except (OSError, ValueError, crew_ticket.TicketError) as exc:
        return refused(exc)
    reason = row["speed_reason"]
    if row["fast"]:
        started = []
        result = review_run.launch([exe, "-c", "service_tier=fast", "features", "list"],
                                   root, FAST_CHECK_S, env=codex_env(), started=started)
        _, unknown = review_run.stop_survivors(started)
        if unknown:
            return unavailable("failed", "the fast mode check may have left a process running "
                               f"({unknown}); nothing was launched")
        reason = fast_problem(*result)
        row["fast"] = reason is None
    row["speed"] = "fast requested" if row["fast"] else None
    if reason:
        row["speed"] = "standard, fast mode not used: " + _one_line(kimi_probe.redact(reason))[:200]
    held, busy = hold_gate(root, args.timeout)
    if busy:
        return busy()
    try:
        return _launch_and_judge(args, task, root, branch, row, exe, scope)
    finally:
        release_gate(held)


def _launch_and_judge(args, task, root, branch, row, exe, scope):
    """The run itself, with the Stop gate held off (`hold_gate`): snapshot,
    launch, and judge the tree before the lock is released."""
    before = _snapshot(root, branch)
    try:
        before["touch"] = _touch_snapshot(root, changed_files(root))
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError) as exc:
        _say(f"CODEX DEV TREE UNKNOWN: {exc}")
        return EXIT_TREE
    unread = [key for key in ("refs", "head", "control", "siblings", "ignored")
              if before[key] is None]
    if unread or (before["main"] and before["main_fp"] is None):
        _say("CODEX DEV TREE UNKNOWN: the repository could not be fingerprinted before launch")
        return EXIT_TREE
    try:
        scratch = tempfile.mkdtemp(prefix="crew-codex-dev-")
    except OSError as exc:
        return unavailable("failed", f"no scratch directory: {exc}")
    stdout, stderr, code, timed_out, survivor_unknown = "", "", None, False, None
    try:
        prompt_path = os.path.join(scratch, "prompt.txt")
        try:
            review_run._write_atomic(prompt_path, INSTRUCTIONS + task)  # pylint: disable=protected-access
        except OSError as exc:
            return unavailable("failed", f"the prompt could not be written: {exc}")
        argument = review_run.prompt_argument(prompt_path, exe)
        cmd = build_command(exe, root, argument, row["model"], row.get("reasoningEffort"), fast=row["fast"])
        why = command_problem(cmd, root)
        if why:
            _say(f"crew-codex-dev: refusing to launch: {why}")
            return EXIT_USAGE
        started = []
        stdout, stderr, code, timed_out = review_run.launch(
            cmd, root, args.timeout, env=codex_env(), started=started)
        _killed, survivor_unknown = review_run.stop_survivors(started)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    time.sleep(SETTLE_S)
    after_refs = other_refs(root, branch)
    main_after = review_run.tree_fingerprint(before["main"]) if before["main"] else None
    # Control files first: `_tree_line` may run `git ls-remote`, which must use
    # the git config as it was at launch, not one Codex rewrote.
    tree = (_head_line(root, branch)
            or _control_line(before["control"], control_fingerprint(root))
            or _sibling_line(before["siblings"], sibling_heads(root))
            or _tree_line(root, before, after_refs, main_after)
            or _commit_line(root, before["head"])
            or _touch_line(root, scope, before["touch"], files := changed_files(root)))
    if tree:
        _say(tree[0])
        return tree[1]
    if survivor_unknown:
        _say(f"CODEX DEV TREE UNKNOWN: {survivor_unknown}")
        return EXIT_TREE
    speed = row["speed"]
    suffix = f"; speed: {speed}" if speed else ""
    if timed_out:
        return unavailable("timed-out", f"no answer within {args.timeout}s; the worktree may "
                                        f"hold partial edits{suffix}")
    message, error = review_verdict.codex_final_message(stdout)
    if code != 0 or error or not (message or "").strip():
        detail = error or (stderr or "").strip()[-300:] or "no final message"
        state = "model-unavailable" if _MODEL_GONE.search(f"{error or ''} {stderr or ''}") \
            else "failed"
        return unavailable(state, f"exit {code}: {detail}; the worktree may hold partial edits{suffix}")
    if files is not None:
        files = [path for path in files if not path.startswith(GATE_LOCK + "/")]
    ignored_after = ignored_fingerprint(root)
    if files is None or ignored_after is None:
        _say("CODEX DEV TREE UNKNOWN: the worktree's changes could not be listed")
        return EXIT_TREE
    ignored = ignored_changes(before["ignored"], ignored_after)
    unchecked = ignored_unchecked(before["ignored"], ignored_after)
    lines = ([f"changed: {path}" for path in files]
             + [f"ignored-changed: {path}" for path in ignored]
             + [f"ignored-unchecked: {path}" for path in unchecked])
    if speed:
        lines.append(f"speed: {speed}")
    tail = f"; {len(ignored)} ignored file(s) added, changed or removed" if ignored else ""
    if unchecked:
        tail += f"; {len(unchecked)} ignored file(s) too large to compare"
    _say(f"CODEX DEV OK: ran on codex {row['model']}; changed {len(files)} file(s){tail}",
         "\n".join(lines + ["", kimi_probe.redact(message)]))
    return EXIT_OK


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--root", required=True, help="the ticket's linked worktree")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        raw = b"" if sys.stdin.isatty() else sys.stdin.buffer.read(STDIN_LIMIT + 1)
        if len(raw) > STDIN_LIMIT:
            return unavailable("too-large", f"the task on stdin is over {STDIN_LIMIT} bytes")
        task = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        _say(f"crew-codex-dev: the task on stdin is not UTF-8: {exc.reason} at byte {exc.start}")
        return EXIT_USAGE
    if not task.strip():
        _say("crew-codex-dev: no task on stdin")
        return EXIT_USAGE
    return run(args, task)


if __name__ == "__main__":
    sys.exit(main())
