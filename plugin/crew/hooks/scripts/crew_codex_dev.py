#!/usr/bin/env python3
"""Run crew's developer role on the Codex CLI, writing in ONE worktree (CLDDEV-198).

    python3 crew_codex_dev.py --root WORKTREE [--timeout SECONDS] < task.txt

`/crew:implement` used to dispatch a `codex` developer as prose. This is the
supported launch: one `codex exec` call, a write sandbox, a worktree, and a
contract the dispatcher can act on. It is NOT a hook and registers nothing.

THE CONTRACT. Line 1 of stdout is machine-readable; the exit code says which of
five things happened:

  0  `CODEX DEV OK: ran on codex <model>; changed <n> file(s)`, then one
     `changed: <path>` line per file, then Codex's final message (secrets
     redacted). Codex does NOT commit: its sandbox cannot write the shared
     `.git` directory a linked worktree commits into, and it is told not to
     try. The dispatcher reviews `git diff`, commits on the ticket's branch
     with crew's own trailers, and records the dispatch (`crew_state.py
     --record-dispatch dev --role developer --provider codex --model <model>`)
     so QA's family guard knows a `gpt` model wrote the diff.
  3  `CODEX DEV UNAVAILABLE: <state> - <reason>`. Codex wrote nothing the
     dispatcher can rely on; a `timed-out` or `failed` run may leave PARTIAL
     edits in the worktree (inspect `git status`, never assume clean). States:
     not-routed, not-installed, model-missing, model-unavailable, timed-out,
     failed, too-large. This is could-not-tell, and the dispatcher STOPS and
     reports it. It never falls back to Claude on its own: writing the code on
     Claude instead is the owner's decision (re-pin `dev.roles.developer`).
  4  `CODEX DEV REFUSED: <reason>`. The root is not a safe place to write: not
     a linked git worktree, not its own top level, the main checkout, a
     protected or detached branch. Nothing was launched.
  8  `CODEX DEV MOVED A REF OUTSIDE THE BRANCH: <refs>`,
     `CODEX DEV CHANGED THE MAIN CHECKOUT` or `CODEX DEV TREE UNKNOWN:
     <reason>`. Something other than this worktree's working files may have
     changed. The dispatcher stops and reports; never continues over it.
  2  usage: no task, an unreadable crew config.

THE LAUNCH (`build_command`): `codex exec --json --sandbox workspace-write
--skip-git-repo-check -C <worktree> [--model M] [-c model_reasoning_effort=E]
-c sandbox_workspace_write.network_access=false` and the prompt. `--sandbox
workspace-write` lets Codex write under `-C` and nowhere else; the network is
off; `/tmp` and `$TMPDIR` are not writable roots. Never passed:
`--dangerously-bypass-approvals-and-sandbox`, `--full-auto`, `danger-full-access`,
`--add-dir` and the hook-trust bypass. `command_problem` re-checks all of this
before every launch, and the tests hold it. Model and effort come from
`dev.codex.model` / `dev.codex.reasoningEffort` (or the `dev.roles.developer`
pin) through `crew_state.resolve_role`.

ENVIRONMENT is an allow-list (`codex_env`), not the caller's whole environment.

TIMEOUT AND REAPING: `review_run.launch` (own process group, or a job object on
Windows, ended on timeout) then `review_run.stop_survivors`; what still escapes
is the orphan sweep `crew_reaper.py` finds.

LIMITS, stated so nobody assumes more: the write sandbox is Codex's, not this
script's. On Windows Codex's sandbox support is its own; this script cannot
test it and reports nothing about it. A write outside the worktree is caught
only where this script looks: refs of other branches, and the main checkout's
tree. Flag spellings are those of `codex exec --help` (codex-cli 0.155.1,
docs/external-tool-formats.md); a live write run is unprobed.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import crew_common
import crew_config
import crew_state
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
TASK_CAP = 64000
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
    "verify.\n\nTASK\n\n")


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


def build_command(exe, root, prompt, model=None, effort=None):
    """The one `codex exec` argv for a dev run. Pure; no `--add-dir`, no bypass."""
    cmd = [exe, "exec", "--json", "--sandbox", "workspace-write", "--skip-git-repo-check",
           "-C", root, "-c", "sandbox_workspace_write.network_access=false",
           "-c", "sandbox_workspace_write.exclude_slash_tmp=true",
           "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true"]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["-c", f"model_reasoning_effort={effort}"]
    return cmd + [prompt]


def command_problem(cmd, root):
    """Why `cmd` must not be launched, or None. The must-block: a write sandbox
    that is exactly `workspace-write`, rooted at `root`, with nothing widening it."""
    if "exec" not in cmd:
        return "not a `codex exec` command"
    for flag in FORBIDDEN_FLAGS:
        if flag in cmd:
            return f"{flag} is never passed"
    if any(str(part).startswith("--dangerously") for part in cmd):
        return "a --dangerously-* flag is never passed"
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
    if any("sandbox_workspace_write.writable_roots" in str(part) for part in cmd):
        return "extra writable roots are never added"
    return None


def _git(root, *args):
    """stdout of `git -C root args` stripped, or None on any failure."""
    try:
        done = subprocess.run(("git", "-C", root) + args, capture_output=True, text=True,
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


def other_refs(root, branch):
    """{ref: sha} of every PROTECTED local branch (`refs/heads/<name>` for each
    of PROTECTED_BRANCHES) other than this one, or None when it cannot be
    listed. A change here means Codex (or something) moved main from inside the
    worktree. Other lanes' branches, tags and remote-tracking refs are not
    compared: on a shared .git they move all the time (a sibling lane, a
    fetch) and a run lasts up to 30 minutes, so comparing them made valid runs
    exit 8 (CLDDEV-198 review round 1)."""
    out = _git(root, "for-each-ref", "--format=%(refname) %(objectname)")
    if out is None:
        return None
    own = f"refs/heads/{branch}"
    refs = {}
    for line in out.splitlines():
        name, _, sha = line.partition(" ")
        if name and name != own and name.startswith("refs/heads/") \
                and name[len("refs/heads/"):].lower() in PROTECTED_BRANCHES:
            refs[name] = sha
    return refs


def main_checkout(root):
    """The main checkout's path (parent of the shared .git), or None."""
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common or os.path.basename(common.rstrip("/\\")) != ".git":
        return None
    return os.path.dirname(common.rstrip("/\\"))


def changed_files(root):
    """Paths git sees as changed or new in the worktree, or None when it cannot tell."""
    out = _git(root, "status", "--porcelain", "-z", "--untracked-files=all")
    if out is None:
        return None
    paths = []
    for entry in out.split("\0"):
        if len(entry) > 3:
            paths.append(entry[3:])
    return sorted(paths)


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
    return row, None


GENERATED_PREFIXES = ("graphify-out/",)


def _comparable(fingerprint):
    """The main checkout's fingerprint without what other sessions legitimately
    change: generated paths a background rebuild (graphify) rewrites, and every
    IGNORED entry (status `!!`: crew's own `.crew/` session state, logs, caches),
    so a hook or gate writing there during a long run is not a Codex write.
    When HEAD moved, a commit or pull happened in the main checkout; the
    tracked content then changed by that move, so only the HEAD key is kept
    (a protected branch moving is still caught by the ref comparison)."""
    if fingerprint is None:
        return None
    kept = {key: value for key, value in fingerprint.items()
            if not key.startswith(GENERATED_PREFIXES) and not str(value).startswith("!! ")}
    return kept


def _main_changed(before_fp, after_fp):
    if before_fp is None or after_fp is None:
        return True
    head = review_run.HEAD_KEY
    if before_fp.get(head) != after_fp.get(head):
        return False  # someone moved HEAD; protected refs are checked separately
    return _comparable(after_fp) != _comparable(before_fp)


def _tree_line(before, after_refs, main_after):
    """(line, exit) when something outside the branch changed or cannot be told."""
    if before["refs"] is None or after_refs is None:
        return "CODEX DEV TREE UNKNOWN: the repository's refs could not be listed", EXIT_TREE
    moved = sorted(name for name in set(before["refs"]) | set(after_refs)
                   if before["refs"].get(name) != after_refs.get(name))
    if moved:
        return ("CODEX DEV MOVED A REF OUTSIDE THE BRANCH: "
                + review_run._named(moved)), EXIT_TREE  # pylint: disable=protected-access
    if before["main"] is not None and (main_after is None or
                                       _main_changed(before["main_fp"], main_after)):
        return ("CODEX DEV CHANGED THE MAIN CHECKOUT" if main_after is not None else
                "CODEX DEV TREE UNKNOWN: the main checkout could not be fingerprinted"), EXIT_TREE
    return None


def _snapshot(root, branch):
    main = main_checkout(root)
    return {"branch": branch, "refs": other_refs(root, branch), "main": main,
            "main_fp": review_run.tree_fingerprint(main) if main else None,
            "head": _git(root, "rev-parse", "HEAD")}


def run(args, task):  # pylint: disable=too-many-return-statements,too-many-locals
    root = os.path.abspath(args.root)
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
    before = _snapshot(root, branch)
    if before["refs"] is None or before["head"] is None or (
            before["main"] and before["main_fp"] is None):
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
        cmd = build_command(exe, root, argument, row["model"], row.get("reasoningEffort"))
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
    tree = _tree_line(before, after_refs, main_after)
    if tree:
        _say(tree[0])
        return tree[1]
    if survivor_unknown:
        _say(f"CODEX DEV TREE UNKNOWN: {survivor_unknown}")
        return EXIT_TREE
    if timed_out:
        return unavailable("timed-out", f"no answer within {args.timeout}s; the worktree may "
                                        "hold partial edits")
    message, error = review_verdict.codex_final_message(stdout)
    if code != 0 or error or not (message or "").strip():
        detail = error or (stderr or "").strip()[-300:] or "no final message"
        state = "model-unavailable" if _MODEL_GONE.search(f"{error or ''} {stderr or ''}") \
            else "failed"
        return unavailable(state, f"exit {code}: {detail}; the worktree may hold partial edits")
    files = changed_files(root)
    if files is None:
        _say("CODEX DEV TREE UNKNOWN: the worktree's changes could not be listed")
        return EXIT_TREE
    head = _git(root, "rev-parse", "HEAD")
    note = "" if head == before["head"] else f"; HEAD MOVED {before['head'][:9]}..{(head or '?')[:9]}"
    lines = [f"changed: {path}" for path in files]
    _say(f"CODEX DEV OK: ran on codex {row['model']}; changed {len(files)} file(s){note}",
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
