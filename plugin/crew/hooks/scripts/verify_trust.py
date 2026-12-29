#!/usr/bin/env python3
"""The verify gate's trust store (L-0888): does this machine trust THIS repo's
verify map enough to run the commands it names?

    python3 verify_trust.py check   [--root DIR]
    python3 verify_trust.py approve [--root DIR] [--yes]
    python3 verify_trust.py revoke  [--root DIR]
    python3 verify_trust.py status  [--root DIR]
    python3 verify_trust.py allow-owner HOST/OWNER [--under DIR ...] [--yes]
    python3 verify_trust.py disallow-owner HOST/OWNER [--yes]
    ... approve|revoke|allow-owner|disallow-owner ... --receipt ID   (crew 1.3.161)
    python3 verify_trust.py accept-grants [--root DIR] [--yes]

Approval record (CLDDEV-390, report only): the commands that grow trust also
note each grant under `<account home>/.claude/crew/trust-seals/`, one record
per store, and existing grants are noted once at upgrade. `check` and `status`
name a grant that no record holds. It is still honoured: no verdict, exit code
or message of a verdict depends on the record, and a record that is missing,
damaged or unreadable only adds one line. It detects; it does not prevent.

`.crew/verify.json` is repo-authored text and its `run` strings reach `eval`;
`_verify/smoke.sh` / `scripts/smoke.sh` reach `bash`. A clone of a hostile repo
would run both on its first Stop. `verify-gate.sh` therefore calls `check`
before it runs either, and runs nothing unless the answer is exit 0.

A repo is trusted three ways:

1. By HASH. `approve` records the sha256 of exactly what the gate would run
   (the verify.json bytes when that file exists, otherwise the bytes of the
   smoke script the gate would pick) under the repo's identity. Any byte
   change is CHANGED until approved again. The identity is the real path of
   the parent of `git rev-parse --git-common-dir`, so linked worktrees of one
   repo share an entry; each worktree's own bytes still need their own hash.
2. By MACHINE ALLOWLIST and exact blob at origin's tip or its merge base with HEAD.
   Read-only ls-remote runs outside the repo. Offline means could not tell.
   Fetch and clone records only corroborate. Ignore grafts, replace objects and
   the commit-graph. A same-user edit of global Git config or OS TLS trust
   can still redirect or intercept the query. Git does not re-hash every
   object it reads, so the commits from the tip to the matched commit, and its
   trees down to the gate path, are hashed here (`_proven`): a forged object, or
   a check that runs out of time, is could not tell.
3. By REMOTE OWNER. `allow-owner github.com/someone` trusts a repo whose every
   remote URL in its LOCAL git config parses strictly to that host/owner. The
   first allowlisted run writes a pin (the sorted remote URL set); a later run
   whose set differs is REMOTE CHANGED until `approve` re-pins it. This is the
   owner's own pick and a weaker guard than a hash: a fresh directory with a
   forged `.git/config` naming an allowlisted owner passes on first sight.
   `--under DIR` narrows an entry to repos below DIR, and the mitigations
   below narrow it further: strict URL grammar (https, ssh://git@, scp-style
   git@host:owner/repo; no userinfo, port, `file:`, `ext::`, local path or
   `..`), `insteadOf` rewrites refused, the raw and the resolved remote lists
   must agree, and the repo must be owned by the running user (POSIX).

Exit codes of `check` (stdout carries one human line; the gate echoes it):
0 trusted; 10 UNTRUSTED; 11 CHANGED; 12 REMOTE CHANGED; 13 UNKNOWN (the store
or the repo could not be read). Anything but 0 means "run nothing": an unknown
is never read as trusted.

The store is machine-local: `$CREW_VERIFY_TRUST_FILE` else
`${CLAUDE_CONFIG_DIR:-~/.claude}/crew/verify-trust.json`, written through a
temp file and `os.replace` under a lock, mode 0600. It is not a crew config
key: the allowlist is never read from a repo file, so a hostile repo cannot
widen it. `scope_guard.py` refuses a model-run command that approves, allows,
disallows or revokes, and refuses a Write/Edit of the store, so only a person
at a terminal grows trust -- or, with `approvals.run.classes` naming
`verify-trust` in the machine config (default off), the owner's typed
`/crew:allow-run <id>`: `--receipt ID` spends that one-use receipt here
(`crew_runapproval.spend`), bound to this verb, its arguments, the worktree
and, for `approve`, the digest being approved. With `--receipt` nothing else
confirms: a receipt that does not match changes nothing.

Not covered, by design: scripts a `run` string calls (the hash binds the map,
not `python3 scripts/foo.py`); `--ci`, which is a CI job's own pipeline.
Accepted residuals (owner decision 2026-10-25): `--price` opens its map, and
bash reopens the smoke script, after the only trust check, so a process
running as the user that swaps the file in that interval runs the swapped
bytes (the same user can edit the store); and the scope guard is a textual
tripwire, not a sandbox -- the boundary is the OS user.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import uuid

import crew_common

EXIT_TRUSTED = 0
EXIT_UNTRUSTED = 10
EXIT_CHANGED = 11
EXIT_REMOTE_CHANGED = 12
EXIT_UNKNOWN = 13

STORE_VERSION = 1
ENV_STORE = "CREW_VERIFY_TRUST_FILE"
SMOKE_CANDIDATES = ("_verify/smoke.sh", "scripts/smoke.sh")
GIT_TIMEOUT = 15
KILL_WAIT = 2
LOCK_WAIT = 5.0
LOCK_STALE = 30.0
REPLACE_TRIES = 5

_SEG = re.compile(r"[A-Za-z0-9_.-]+")
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?")
_HTTPS = re.compile(r"https://([^/@:\s]+)/([^/@:\s]+)/([^/@:\s]+)")
_SSH_URL = re.compile(r"ssh://git@([^/@:\s]+)/([^/@:\s]+)/([^/@:\s]+)")
_SCP = re.compile(r"git@([^/@:\s]+):([^/@:\s]+)/([^/@:\s]+)")
_OWNER_ARG = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?/[a-z0-9_][a-z0-9_.-]*")


class TrustError(Exception):
    """The store or the repo could not be read: an UNKNOWN, never a pass."""


class GitNotFound(TrustError):
    """No git on PATH: not "not a repo" and not "untrusted", a could-not-tell.
    A repo this machine approved BY HASH needs no git to be recognised, so a
    caller that can answer without git catches this one; every other caller
    lets it surface as an UNKNOWN that names git."""


class Verdict:
    """What `evaluate` decided: an exit code, the line to print, the facts."""

    def __init__(self, code, message, **facts):
        self.code = code
        self.message = message
        self.facts = facts


# --------------------------------------------------------------------- store

def _repo_bounds(root):
    """The real paths that make up the repo at `root`: the directory itself, its
    top level and, for a linked worktree, the main checkout its `.git` file
    points at. A store inside any of them is repo-authored. Reads the `.git`
    file instead of asking git for the common dir: the gate asks git that
    exact question once, after the first digest, and a fixture keys on it."""
    bounds = {os.path.realpath(root)}
    try:
        top = _git(root, "rev-parse", "--show-toplevel")
    except GitNotFound:
        # No git: the directory itself stands in for the top level, which is
        # right for the gate (it runs at the repo's top) and reads the same
        # `.git` file. A subdirectory then yields only its own path, as it did
        # before git was required here.
        top = root
    if top:
        top = os.path.realpath(top.strip())
        bounds.add(top)
        try:
            with open(os.path.join(top, ".git"), encoding="utf-8", errors="replace") as handle:
                head = handle.readline().strip()
        except OSError:
            head = ""
        if head.startswith("gitdir:"):
            gitdir = os.path.realpath(os.path.join(top, head[len("gitdir:"):].strip()))
            main = os.path.dirname(os.path.dirname(gitdir))
            if os.path.basename(os.path.dirname(gitdir)) == "worktrees" \
                    and os.path.basename(main) == ".git":
                bounds.add(os.path.dirname(main))
            # A submodule's gitdir is <superproject>/.git/modules/<name>: the
            # superproject checkout is repo-authored too, and the gate strips it
            # from the interpreter PATH, so a store there is refused alike.
            parts = gitdir.split(os.sep)
            for index in range(len(parts) - 1):
                if parts[index] == ".git" and parts[index + 1] == "modules":
                    sup = os.sep.join(parts[:index])
                    if sup:
                        bounds.add(os.path.realpath(sup))
                    break
    return bounds


def _check_store_location(path, source, root):
    """Refuse a store location a repo can author. A project's
    `.claude/settings.json` `env` block reaches the hook processes (measured
    2026-10-25, claude 2.1.304), so `CREW_VERIFY_TRUST_FILE`, `CLAUDE_CONFIG_DIR`
    and `HOME` are repo-controllable inputs: a relative path, or one that
    resolves inside the repo being checked, would let the repo ship its own
    trust. Raises TrustError (an UNKNOWN, never trusted)."""
    if not os.path.isabs(path):
        raise TrustError(f"{source} names a relative store path; the trust store must be an "
                         "absolute path outside the repo")
    if root is None:
        return
    real = os.path.realpath(path)
    for bound in _repo_bounds(root):
        try:
            # Folded: on a case-insensitive file system the same directory is
            # spelled two ways and realpath does not unify them. Refusing more
            # is the safe direction for a location check.
            inside = (os.path.commonpath([os.path.normcase(real).casefold(),
                                          os.path.normcase(bound).casefold()])
                      == os.path.normcase(bound).casefold())
        except ValueError:
            inside = False
        if inside:
            raise TrustError(f"the trust store ({source}) resolves inside the repo being "
                             "checked; a repo cannot ship its own trust")


def store_path(root=None):
    """The store file. With `root`, a location inside that repo is refused too."""
    explicit = os.environ.get(ENV_STORE)
    if explicit:
        path, source = explicit, ENV_STORE
    else:
        config = os.environ.get("CLAUDE_CONFIG_DIR")
        base = config or os.path.join(os.path.expanduser("~"), ".claude")
        path = os.path.join(base, "crew", "verify-trust.json")
        source = "CLAUDE_CONFIG_DIR" if config else "HOME"
    _check_store_location(path, source, root)
    return path


def _empty_store():
    return {"version": STORE_VERSION, "repos": {}, "owners": {}}


def read_regular(path):
    """The bytes of a regular file. O_NONBLOCK so a FIFO with no writer cannot
    hang the Stop gate (or `--price`); the fstat refuses anything that is not a
    regular file. FileNotFoundError passes; anything else is a TrustError."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise TrustError(f"cannot read {path}: {exc.__class__.__name__}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise TrustError(f"{path} is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read()
    except OSError as exc:
        raise TrustError(f"cannot read {path}: {exc.__class__.__name__}") from exc
    finally:
        os.close(fd)


def _text_ok(value):
    """A str that can be written as UTF-8 (a JSON-escaped lone surrogate cannot)."""
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def load_store(path):
    """The store at `path`. A missing file is an empty store (nothing trusted
    yet); a file that exists but cannot be read or understood raises
    TrustError, so a corrupt store never reads as an empty one that trusts
    nothing silently, nor as one that trusts everything."""
    try:
        raw = read_regular(path)
    except FileNotFoundError:
        return _empty_store()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise TrustError(f"{path} is not valid JSON") from exc
    if not isinstance(data, dict) or data.get("version") != STORE_VERSION:
        raise TrustError(f"{path} has no recognised version")
    repos, owners = data.get("repos"), data.get("owners")
    if not isinstance(repos, dict) or not isinstance(owners, dict):
        raise TrustError(f"{path} has a malformed repos/owners table")
    for entry in repos.values():
        if not isinstance(entry, dict) or not isinstance(entry.get("hashes", []), list) \
                or not all(_text_ok(h) for h in entry.get("hashes", [])):
            raise TrustError(f"{path} has a malformed repo entry")
        pin = entry.get("pin")
        if pin is not None and (not isinstance(pin, list)
                                or not all(_text_ok(u) for u in pin)):
            raise TrustError(f"{path} has a malformed repo pin")
    for entry in owners.values():
        under = entry.get("under", []) if isinstance(entry, dict) else None
        if not isinstance(under, list) or not all(_text_ok(d) for d in under):
            raise TrustError(f"{path} has a malformed owner entry")
    return data


def _pid_alive(pid):
    """True when process `pid` on this machine exists. Unknown reads as alive:
    a lock whose holder cannot be shown dead is not broken. (Never os.kill on
    Windows: any signal there terminates the process.) A process id is a 32-bit
    number, so a larger one names nothing and is never handed to the system."""
    if pid <= 0 or pid >= 2 ** 32:
        return False
    if os.name != "nt" and 2 ** 31 <= pid < 2 ** 32:
        # POSIX's pid_t is a signed 32-bit integer: os.kill raises OverflowError for
        # this pid, and no process has it.
        return False
    if os.name == "nt":
        try:
            import ctypes  # pylint: disable=import-outside-toplevel
            kernel = ctypes.windll.kernel32
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                return kernel.GetLastError() == 5
            code = ctypes.c_ulong()
            ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel.CloseHandle(handle)
            return (not ok) or code.value == 259
        except (OSError, AttributeError, ValueError, OverflowError):
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _holder_alive(lock_dir):
    """True when the lock directory names a holder on THIS host that is still
    running. A lock with no readable holder note, or one from another host, is
    judged by its age alone."""
    try:
        with open(os.path.join(lock_dir, "holder"), encoding="utf-8") as handle:
            host, _, pid = handle.read().strip().rpartition(" ")
        if host != socket.gethostname():
            return False
        return _pid_alive(int(pid))
    except (OSError, ValueError):
        return False


class _Lock:
    """A directory lock beside the store: portable, bounded, self-expiring.
    The holder writes a random token inside the directory and releases only a
    directory still carrying it; a stale lock is claimed by an atomic rename to
    a name of the claimer's own, so two waiters cannot both break it and a
    waiter never removes a lock that was re-taken after it looked."""

    def __init__(self, path):
        self.path = path + ".lock"
        self.token = uuid.uuid4().hex

    def _stale(self):
        # Old AND its holder not running: a writer paused past LOCK_STALE still
        # owns the lock, and breaking it would let that writer later restore a
        # snapshot taken before a revocation.
        try:
            return (time.time() - os.stat(self.path).st_mtime > LOCK_STALE
                    and not _holder_alive(self.path))
        except OSError:
            return False

    def _break(self):
        claimed = f"{self.path}.stale.{self.token}"
        try:
            os.rename(self.path, claimed)
        except OSError:
            return
        try:
            if time.time() - os.stat(claimed).st_mtime <= LOCK_STALE or _holder_alive(claimed):
                try:
                    os.rename(claimed, self.path)
                except OSError:
                    pass
                return
            shutil.rmtree(claimed, ignore_errors=True)
        except OSError:
            pass

    def _publish(self):
        """Take the lock with its token and holder note ALREADY inside: both are
        written into a private directory that is then renamed onto the lock
        path. A rename onto an existing non-empty directory fails, so only one
        taker wins, and no other process can ever see a lock that has no
        holder note yet (a writer paused between a bare mkdir and its note
        write used to look dead to a stale-lock breaker). True when taken,
        False when the lock exists, TrustError for anything else."""
        mine = f"{self.path}.new.{self.token}"
        try:
            os.mkdir(mine)
            with open(os.path.join(mine, "token"), "w", encoding="utf-8") as handle:
                handle.write(self.token)
            with open(os.path.join(mine, "holder"), "w", encoding="utf-8") as handle:
                handle.write(f"{socket.gethostname()} {os.getpid()}")
        except OSError as exc:
            shutil.rmtree(mine, ignore_errors=True)
            raise TrustError(f"cannot take the store lock: {exc.__class__.__name__}") from exc
        failure = None
        for _attempt in range(3):
            try:
                os.rename(mine, self.path)
                return True
            except OSError as exc:
                failure = exc
                # ENOTEMPTY/EEXIST say the lock was there at that instant. Looking
                # again afterwards is not the same question: its holder may have
                # released in between, which is "taken, retry", not a failure.
                if exc.errno in (errno.ENOTEMPTY, errno.EEXIST) or os.path.lexists(self.path):
                    shutil.rmtree(mine, ignore_errors=True)
                    return False
        shutil.rmtree(mine, ignore_errors=True)
        raise TrustError(f"cannot take the store lock: {failure.__class__.__name__}") from failure

    def __enter__(self):
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            if time.monotonic() > deadline:
                raise TrustError(f"the store lock {self.path} is held")
            if self._publish():
                return self
            if self._stale():
                self._break()
            else:
                time.sleep(0.05)

    def __exit__(self, *exc):
        """Release by claiming the directory with an atomic rename to a private
        name, then reading the token in the claimed copy: a holder that took
        the path after ours was broken is never deleted between a read and a
        remove. A foreign directory is put back; if that fails too, the lock
        is lost, which can lose a concurrent update but never widens trust
        (every update loads the store fresh under the lock)."""
        released = f"{self.path}.released.{self.token}"
        try:
            os.rename(self.path, released)
        except OSError:
            return False
        try:
            with open(os.path.join(released, "token"), encoding="utf-8") as handle:
                mine = handle.read() == self.token
        except OSError:
            mine = False
        if mine:
            shutil.rmtree(released, ignore_errors=True)
            return False
        try:
            os.rename(released, self.path)
        except OSError:
            pass
        return False


def _replace(src, dst):
    """os.replace, retried briefly: on Windows a concurrent reader holding the
    store open makes it raise PermissionError until the reader lets go."""
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                raise
            time.sleep(0.05 * (attempt + 1))


def update_store(path, mutate):
    """Load the store fresh under the lock, apply `mutate(store)`, and write
    the result atomically. The full text is computed BEFORE anything is
    opened (CLAUDE.md, the `open(p, "w")` landmine). Raises TrustError."""
    directory = os.path.dirname(path) or "."
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    except OSError as exc:
        raise TrustError(f"cannot create {directory}: {exc.__class__.__name__}") from exc
    with _Lock(path):
        store = load_store(path)
        mutate(store)
        _write_json(path, directory, store)
    return store


def _write_json(path, directory, data):
    """`data` written to `path` atomically, mode 0600. Raises TrustError."""
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".verify-trust.", dir=directory)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        _replace(tmp, path)
        tmp = None
    except OSError as exc:
        raise TrustError(f"cannot write {path}: {exc.__class__.__name__}") from exc
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


# ----------------------------------------------------------------------- git

def _git_binary():
    try:
        return crew_common.require_tool("git")
    except crew_common.ToolNotFound as exc:
        # No git on PATH is not "not a repo" and not "untrusted": trust cannot
        # be decided, so it is an UNKNOWN that names git.
        raise GitNotFound("git was not found on PATH (the gate does not use your PATH, only a "
                          "fixed list: /mingw64/bin, /ucrt64/bin and /clangarm64/bin on Windows, "
                          "/usr/local/bin, /usr/bin, /bin and /opt/homebrew/bin elsewhere)") from exc


def _git(root, *args, inherit_config=False):
    """`_git_bytes` as text, or None."""
    out = _git_bytes(root, *args, inherit_config=inherit_config)
    return None if out is None else out.decode("utf-8", "backslashreplace")


def _git_bytes(root, *args, inherit_config=False, data=b"", timeout=None):
    """Run git without the inherited GIT_* environment. `inherit_config` keeps
    GIT_CONFIG*, only for a check that can refuse and never grant. `data` is
    git's standard input. None when git fails or outlives `timeout`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")
           or (inherit_config and k.startswith("GIT_CONFIG"))}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE=os.devnull)
    git = _git_binary()
    try:
        proc = subprocess.run([git, "-c", "core.commitGraph=false",
                               "-c", "core.fsmonitor=false", "-c",
                               f"core.hooksPath={os.devnull}", *args], cwd=root,
                              capture_output=True, env=env, input=data,
                              timeout=GIT_TIMEOUT if timeout is None else timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def _inside_git_dir(root):
    """True when `root` or any parent holds a `.git` (directory or file)."""
    here = os.path.realpath(root)
    while True:
        if os.path.lexists(os.path.join(here, ".git")):
            return True
        parent = os.path.dirname(here)
        if parent == here:
            return False
        here = parent


def repo_identity(root):
    """`(identity, toplevel)`. A directory that is not a git repo has its own
    real path as identity and no toplevel (so no owner trust)."""
    out = _git(root, "rev-parse", "--git-common-dir")
    top = _git(root, "rev-parse", "--show-toplevel")
    if out is None or top is None:
        # Git did not answer. That is a standalone directory only when no `.git`
        # exists here or above; otherwise it is a probe that failed, and a failed
        # probe must not become a path identity (a linked worktree would then
        # miss its shared approval, and revoke would report "no entry").
        if _inside_git_dir(root):
            raise TrustError("git could not identify the repository this directory belongs to")
        return os.path.realpath(root), None
    top = os.path.realpath(top.strip())
    common = out.strip()
    if not os.path.isabs(common):
        common = os.path.join(root, common)
    if not _identity_confirmed(root, top, common):
        # A `.git` that names an identity this directory cannot confirm from a record
        # it does not write (round 11) is hand-written: git would report the NAMED
        # repository's identity, and a hash approval keyed by it would cover this directory's
        # own, different bytes. Such a directory is judged by its own path alone.
        return os.path.realpath(root), None
    common = os.path.realpath(common)
    identity = os.path.dirname(common) if os.path.basename(common) == ".git" else common
    return identity, top


def local_remote_config(root):
    """`(urls, pushurls, rewrites)` from the repo's LOCAL config alone, as
    `{name: [values]}` for the first two and a list of rewrite keys. None when
    git cannot say."""
    out = _git(root, "config", "--local", "-z", "--list")
    if out is None:
        return None
    urls, pushes, rewrites = {}, {}, []
    for record in out.split("\0"):
        if not record:
            continue
        key, _, value = record.partition("\n")
        low = key.lower()
        if low.startswith("url."):
            rewrites.append(key)
        elif low.startswith("remote.") and low.endswith(".url"):
            urls.setdefault(key[len("remote."):-len(".url")], []).append(value)
        elif low.startswith("remote.") and low.endswith(".pushurl"):
            pushes.setdefault(key[len("remote."):-len(".pushurl")], []).append(value)
    return urls, pushes, rewrites


def remote_set(root):
    """The sorted remote URL set (pushurls prefixed `push:`), or None."""
    cfg = local_remote_config(root)
    if cfg is None:
        return None
    urls, pushes, _ = cfg
    out = [u for vals in urls.values() for u in vals]
    out += ["push:" + u for vals in pushes.values() for u in vals]
    return sorted(out)


def parse_remote(url):
    """`host/owner` (lower-cased) for a remote URL in the strict grammar, else
    None. Anything not spelled exactly as one of the three forms is None."""
    if not isinstance(url, str) or url != url.strip() or not url.isascii() \
            or any(ord(c) < 33 or c in "\\%" for c in url):
        return None
    match = _HTTPS.fullmatch(url) or _SSH_URL.fullmatch(url) or _SCP.fullmatch(url)
    if not match:
        return None
    host, owner, repo = match.groups()
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not _HOST.fullmatch(host) or ".." in host:
        return None
    for seg in (owner, repo):
        if not _SEG.fullmatch(seg) or seg in (".", "..") or ".." in seg:
            return None
    return f"{host.lower()}/{owner.lower()}"


def _under(path, parents):
    for parent in parents:
        parent = os.path.realpath(parent)
        try:
            if os.path.commonpath([path, parent]) == parent:
                return True
        except ValueError:
            continue
    return False


def _same(a, b):
    """True when two paths are the very same filesystem object (`samefile`
    reads the inode, so case, Unicode form, `..`, dot segments and a trailing
    slash cannot make two spellings differ or a forged one match)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


_IS_WINDOWS = os.name == "nt"
_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT


def _attrs(path):
    """The Windows `st_file_attributes` of `path` itself (not what it points at),
    0 where there are none (POSIX) or `path` cannot be read."""
    try:
        return getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return 0


def _reparse(path):
    """True when `path` itself is a symlink, an NTFS junction or any other
    reparse point. `os.path.islink` is False for a junction, and `samefile`
    follows one, so a junction to an approved repository's `.git` would pass every
    inode test; the reparse attribute is read from `lstat` as well."""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    # os.path.isjunction exists on 3.12+ only; pylint on 3.11 infers None and
    # cannot see the guard (same disable as crew_migrate._is_link).
    if isjunction is not None and isjunction(path):  # pylint: disable=not-callable
        return True
    return bool(_attrs(path) & _REPARSE_POINT)


def _reparse_in_path(path):
    """True when `path` or any directory above it is a reparse point."""
    path = os.path.normpath(path)
    while True:
        if _reparse(path):
            return True
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent


def _single_link(path):
    """True when `path` is a regular file that no other name points at. `samefile`
    compares inodes, so a HARDLINK of a recorded file (`ln W/.git B/.git`, same
    filesystem, same user) is "the very same file" and would let an unrelated
    directory borrow the repository the file names (round 12). A genuine gitfile or
    admin record has exactly one name."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not _reparse(path)


def _first_line(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.readline().strip()
    except OSError:
        return None


def _spelled(path):
    """`path` normalised for a string comparison (dot segments, doubled
    separators, case on a case-insensitive system)."""
    return os.path.normcase(os.path.normpath(path))


def _identity_confirmed(root, top, common):
    """True when the repository identity git reports for `top` is confirmed
    from a record the directory itself cannot write. Git resolves the identity
    (`common`) from whatever the directory's own `.git` says, and a hostile
    directory writes that freely: a `.git` directory or symlink, or a gitfile
    to its own admin directory, each naming a trusted repo as `commondir`. So
    the identity is accepted only in these three layouts:
      1. a plain repository: `<top>/.git` is a real directory (never a symlink),
         it is git's own git dir, and it names no `commondir`;
      2. a linked worktree: `<top>/.git` is a gitfile naming `<common>/worktrees/
         <name>` and that admin directory's own
         `gitdir` record (written by the main repository, not by this directory)
         names `<top>/.git`;
      3. a submodule: `<top>/.git` is a gitfile naming a git dir under a
         `.git/modules/` tree, whose config names `top` as
         `core.worktree` and which names no `commondir`.
    Anything else, a `commondir` or `core.worktree` the directory wrote itself
    included, is judged by its own path alone (the caller). A directory that
    controls the process launching the gate is out of scope (documented)."""
    dot_git = os.path.join(top, ".git")
    own = _git(root, "rev-parse", "--absolute-git-dir")
    if own is None:
        return False
    gitdir = os.path.realpath(own.strip())
    common = os.path.realpath(common)
    if _reparse(dot_git):
        return False
    if os.path.isdir(dot_git):
        return (_same(gitdir, dot_git) and _same(common, dot_git)
                and not os.path.lexists(os.path.join(dot_git, "commondir")))
    head = _first_line(dot_git) if _single_link(dot_git) else None
    if head is None or not head.startswith("gitdir:"):
        return False
    named = os.path.join(top, head[len("gitdir:"):].strip())
    if not _same(named, gitdir):
        return False
    if gitdir != common:
        admin = os.path.dirname(gitdir)
        if os.path.basename(admin) != "worktrees" or not _same(os.path.dirname(admin), common):
            return False
        # The admin directory's own records must each have one name (git itself already
        # refuses an admin directory with no `HEAD`).
        record_file = os.path.join(gitdir, "gitdir")
        commondir_file = os.path.join(gitdir, "commondir")
        if _reparse(gitdir):
            return False
        if not _single_link(record_file) \
                or (os.path.lexists(commondir_file) and not _single_link(commondir_file)):
            return False
        record = _first_line(record_file)
        if not record or not _same(os.path.join(gitdir, record), dot_git):
            return False
        # The record is a PATH, and the inode test alone cannot tell a removed worktree's
        # directory, replaced by another at the same place, from the original. The recorded
        # spelling must be the very path this directory stands at, which refuses every
        # other spelling of it (a symlink alias, a moved or copied tree). On Windows the
        # recorded 8.3 or other long-path spelling may differ, so its real path is compared.
        recorded = os.path.join(gitdir, record)
        here = os.path.join(top, ".git")
        if _spelled(recorded) == _spelled(here):
            return True
        # That fallback is for a spelling difference only, never for a redirect: it is
        # refused when the recorded path, or any directory above it, is a reparse point
        # (a symlink or junction left where the removed worktree stood).
        return (_IS_WINDOWS and not _reparse_in_path(recorded)
                and _spelled(os.path.realpath(recorded)) == _spelled(here))
    if os.path.lexists(os.path.join(gitdir, "commondir")) \
            or os.sep + ".git" + os.sep + "modules" + os.sep not in gitdir + os.sep:
        return False
    try:
        with open(os.path.join(gitdir, "config"), encoding="utf-8", errors="replace") as handle:
            for line in handle:
                key, _, value = line.partition("=")
                if key.strip().lower() == "worktree" and value.strip():
                    return _same(os.path.join(gitdir, value.strip()), top)
    except OSError:
        pass
    return False


def _inherited_config_error(root, urls, pushes):
    """Refuse when the inherited git config changes where a remote points: the
    user's own fetches follow it, so the local config does not name the source."""
    if not any(k.startswith("GIT_CONFIG") for k in os.environ):
        return ""
    listed = _git(root, "remote", inherit_config=True)
    if listed is None or set(listed.split()) != set(urls):
        return "the inherited git config changes the remotes"
    for name, raw in urls.items():
        for flags, want in (((), raw), (("--push",), pushes.get(name, raw))):
            got = _git(root, "remote", "get-url", *flags, "--all", name, inherit_config=True)
            if got is None or sorted(got.split("\n")[:-1]) != sorted(want):
                return f"the inherited git config changes remote {name}"
    return ""


def owner_trust(root, identity, toplevel, owners, euid=None):
    """`(ok, reason, (remotes, origin URLs))`: whether the allowlist trusts this repo now."""
    if not owners:
        return False, "no remote owner is allowlisted", None
    if toplevel is None:
        return False, "not a git repository", None
    if os.path.realpath(root) != toplevel:
        # The gate runs the map of the directory it stands in. A directory
        # below a trusted repo's top level is not that repo.
        return False, "the directory is not the repository's top level", None
    cfg = local_remote_config(root)
    if cfg is None:
        return False, "git could not read the local config", None
    urls, pushes, rewrites = cfg
    if rewrites:
        return False, "the local config rewrites URLs (insteadOf)", None
    if not urls:
        return False, "the repo has no remote", None
    listed = _git(root, "remote")
    if listed is None or set(listed.split()) != set(urls):
        return False, "the remotes git resolves differ from the local config", None
    inherited = _inherited_config_error(root, urls, pushes)
    if inherited:
        return False, inherited, None
    matched = set()
    for name, raw in urls.items():
        resolved = _git(root, "remote", "get-url", "--all", name)
        pushed = _git(root, "remote", "get-url", "--push", "--all", name)
        if resolved is None or pushed is None:
            return False, f"git could not resolve remote {name}", None
        if sorted(resolved.split("\n")[:-1]) != sorted(raw) \
                or sorted(pushed.split("\n")[:-1]) != sorted(pushes.get(name, raw)):
            return False, f"remote {name} resolves to a different URL than the config names", None
        for url in raw + pushes.get(name, []):
            owner = parse_remote(url)
            if owner is None or owner not in owners:
                return False, f"remote {name} ({url}) is not an allowlisted host/owner", None
            matched.add(owner)
    for owner in matched:
        under = (owners.get(owner) or {}).get("under") or []
        if under and not _under(toplevel, under):
            return False, f"{owner} is allowlisted only under {', '.join(under)}", None
    if os.name == "posix":
        uid = os.geteuid() if euid is None else euid  # pylint: disable=no-member
        for path in (toplevel, identity):
            try:
                if os.stat(path).st_uid != uid:
                    return False, f"{path} is not owned by the current user", None
            except OSError:
                return False, f"cannot stat {path}", None
    remotes = sorted([u for vals in urls.values() for u in vals]
                     + ["push:" + u for vals in pushes.values() for u in vals])
    return True, "", (remotes, urls.get("origin", []))



def _account_home():
    """Ask the OS for the account profile. Project settings can supply any env var."""
    if os.name == "nt":
        import ctypes  # pylint: disable=import-outside-toplevel
        # GetCurrentProcessToken pseudo-handle, borrowed for this call.
        profile = ctypes.create_unicode_buffer(32768)
        size = ctypes.c_ulong(len(profile))
        if not ctypes.windll.userenv.GetUserProfileDirectoryW(
                ctypes.c_void_p(-4), profile, ctypes.byref(size)):
            raise TrustError("cannot determine Windows account profile")
        return profile.value
    import pwd  # pylint: disable=import-outside-toplevel,import-error
    return pwd.getpwuid(os.geteuid()).pw_dir  # pylint: disable=no-member


def machine_config_path():
    """Automatic trust always uses the account's default Claude directory."""
    try:
        home = _account_home()
    except (ImportError, KeyError, OSError, AttributeError) as exc:
        raise TrustError("cannot determine account home for machine config") from exc
    if not os.path.isabs(home):
        raise TrustError("machine config needs an absolute account home")
    return os.path.join(home, ".claude", "crew", "config.json")


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate config key")
    return result


def _invalid_constant(value):
    raise ValueError(value)


def parse_machine_config(text):
    """Shared with the guard so an ambiguous edit cannot grant trust."""
    data = json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
    if not isinstance(data, dict) or not isinstance(data.get("verifyTrust", {}), dict):
        raise ValueError("invalid machine config")
    return data


def optional_machine_config_path():
    """Without an account home there is no source of automatic grants."""
    try:
        return machine_config_path()
    except TrustError:
        return None


def _auto_owners(root):
    path = optional_machine_config_path()
    if path is None:
        return {}
    _check_store_location(path, "machine config", root)
    try:
        raw = read_regular(path)
    except FileNotFoundError:
        return {}
    try:
        data = parse_machine_config(raw.decode("utf-8", "strict"))
    except (ValueError, RecursionError) as exc:
        raise TrustError("invalid machine config JSON") from exc
    entries = data.get("verifyTrust", {}).get("autoOwners", [])
    if not isinstance(entries, list):
        raise TrustError("machine config verifyTrust.autoOwners must be a list")
    owners = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() - {"owner", "branch", "under"}:
            raise TrustError("bad machine config autoOwners entry")
        owner = entry.get("owner")
        branch = entry.get("branch", "main")
        under = entry.get("under", [])
        if not _text_ok(owner) or not _OWNER_ARG.fullmatch(owner) or ".." in owner or owner in owners:
            raise TrustError("bad or duplicate machine config autoOwners owner")
        if (not _text_ok(branch) or not _SEG.fullmatch(branch) or ".." in branch
                or branch.startswith(".") or branch.endswith((".", ".lock"))):
            raise TrustError("bad machine config autoOwners branch")
        if not isinstance(under, list) or not all(
                _text_ok(d) and "\0" not in d and os.path.isabs(d) for d in under):
            raise TrustError("bad machine config autoOwners under")
        owners[owner] = entry
    return owners


def _fetch_owner(url):
    """Restore Git's omitted SSH user only for anonymised FETCH_HEAD URLs."""
    if url.startswith("ssh://"):
        return parse_remote("ssh://git@" + url[len("ssh://"):])
    if url.startswith("https://"):
        return parse_remote(url)
    # A drive-relative Windows path must not become an scp remote.
    if url[1:2] == ":":
        return None
    return parse_remote("git@" + url)


def _parse_tip(output, branch):
    """Accept only a single exact head, including its final LF."""
    sha, _, tail = output.partition(b"\t")
    if tail != f"refs/heads/{branch}\n".encode() or not re.fullmatch(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha):
        return None
    return sha.decode("ascii", "strict")


def _run_bounded(argv, cwd, env, deadline):
    """The stdout bytes of `argv`, which must exit 0 before `deadline`
    (monotonic). Output goes to a file, never a pipe: git's transport child
    inherits a pipe and holds it open after git is killed, so a stalled server
    would decide when the read ends. At the deadline the whole tree is ended,
    by job object on Windows and by process group elsewhere. Raises on any
    failure, a tree that cannot be contained included."""
    job = proc = None
    group = {"start_new_session": True}
    if os.name == "nt":
        import review_checks  # pylint: disable=import-outside-toplevel
        job = review_checks.new_job(kill_on_close=True)
        # 0x4 is CREATE_SUSPENDED: adopt() resumes it once it is in the job.
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | 0x4}
    try:
        with tempfile.TemporaryFile() as out:
            proc = subprocess.Popen(  # pylint: disable=consider-using-with
                argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.DEVNULL, **group)
            if job is not None:
                job.adopt(proc)
            code = proc.wait(timeout=max(0, deadline - time.monotonic()))
            if code != 0:
                raise subprocess.CalledProcessError(code, argv)
            out.seek(0)
            return out.read()
    finally:
        if job is not None:
            job.close()  # the last handle: Windows ends everything in the job
        if proc is not None and proc.returncode is None:
            if job is None:
                os.killpg(proc.pid, signal.SIGKILL)  # pylint: disable=no-member
            else:
                proc.kill()
            proc.wait(timeout=KILL_WAIT)


def _query_origin(git, directory, url, branch, failure, deadline):
    profile = _account_home()
    env = {key: os.environ[key] for key in (
        "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP",
        "SSH_AUTH_SOCK", "LANG") if key in os.environ}
    if os.name == "nt":
        env["APPDATA"] = os.path.join(profile, "AppData", "Roaming")
        env["LOCALAPPDATA"] = os.path.join(profile, "AppData", "Local")
    env.update(HOME=profile, USERPROFILE=profile, GIT_TERMINAL_PROMPT="0",
               GCM_INTERACTIVE="never", GIT_CEILING_DIRECTORIES=os.path.dirname(directory))

    def query(*args):
        return _run_bounded(
            [git, "-c", "http.sslVerify=true", "-c", "protocol.allow=never",
             "-c", "protocol.https.allow=always", "-c", "protocol.ssh.allow=always",
             "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
             "-c", "core.askPass=", *args], directory, env, deadline)

    if query("ls-remote", "--get-url", "--", url) != (url + "\n").encode():
        return None, "the global git config rewrites origin's URL"
    if not url.startswith("https://"):
        # Never prompt. The command is the account's own or plain ssh: the
        # caller's GIT_SSH_COMMAND was dropped with the rest of its environment.
        ssh = query("config", "--default", "ssh", "--get", "core.sshCommand")
        env["GIT_SSH_COMMAND"] = ssh.decode("utf-8", "strict").rstrip("\r\n") + " -oBatchMode=yes"
    tip = _parse_tip(query("ls-remote", "--", url, f"refs/heads/{branch}"), branch)
    return (tip, "") if tip else failure


def _remote_tip(url, branch, deadline=None):
    """Keep repository config and refs out of both URL resolution and transport.
    `deadline` is shared by every origin URL of one decision: the repo writes
    that list, so a bound per URL would be no bound."""
    if deadline is None:
        deadline = time.monotonic() + GIT_TIMEOUT
    git = _git_binary()
    failure = None, f"could not tell: could not read origin/{branch} from {url}"
    directory = None
    try:
        directory = tempfile.mkdtemp()
        cwd = os.path.realpath(directory)
        if _inside_git_dir(cwd):
            return None, ("could not tell: the temp directory is inside a git repository, "
                          f"so origin/{branch} was not read")
        return _query_origin(git, cwd, url, branch, failure, deadline)
    except Exception:  # pylint: disable=broad-exception-caught
        return failure
    finally:
        if directory:
            shutil.rmtree(directory, ignore_errors=True)


def _evidence_error(root, ref, owners):
    for name in ("FETCH_HEAD", "logs/" + ref):
        location = _git(root, "rev-parse", "--git-path", name)
        if not location:
            return "could not tell where git keeps " + name
        try:
            content = read_regular(os.path.join(root, location.rstrip("\r\n")))
        except FileNotFoundError:
            continue
        except TrustError:
            return "could not read " + name
        for line in content.decode("utf-8", "backslashreplace").split("\n"):
            if not line:
                continue
            if name == "FETCH_HEAD":
                url = line.split("\t", 2)[-1].rsplit(" of ", 1)[-1]
                owner = _fetch_owner(url.rstrip("\r"))
            else:
                _, marker, url = line.partition("\tclone: from ")
                if not marker:
                    continue
                owner = parse_remote(url.rstrip("\r"))
            if owner not in owners:
                return name + " disagrees with the allowlist (fetch or clone)"
    return None


def _objects(root, fmt, names, deadline):
    """`{(kind, id): body}` for the objects git stores under `names`, where each
    id is the hash computed here from the bytes git returned, never the id git
    reports. A forged object is therefore filed under some other id. Empty when
    git fails, runs out of time or answers in a form this does not know."""
    out = _git_bytes(root, "cat-file", "--batch", data="".join(n + "\n" for n in names).encode(),
                     timeout=max(0, deadline - time.monotonic()))
    found, at = {}, 0
    while out and at < len(out):
        end = out.find(b"\n", at)
        head = re.fullmatch(rb"[0-9a-f]+ (commit|tree) ([0-9]+)", out[at:max(end, at)])
        if not head:
            return {}
        kind, size = head[1], int(head[2])
        body = out[end + 1:end + 1 + size]
        at = end + 1 + size + 1
        if len(body) != size or out[at - 1:at] != b"\n":
            return {}
        found[kind, hashlib.new(fmt, b"%s %d\0" % (kind, size) + body).hexdigest()] = body
    return found


def _tree_entry(body, name, id_size):
    """`(mode, id)` of `name` in a raw tree object, or None."""
    at = 0
    while at < len(body):
        end = body.find(b"\0", at)
        if end < 0:
            return None
        mode, _, entry = body[at:end].partition(b" ")
        at = end + 1 + id_size
        if entry == name:
            return mode, body[end + 1:at].hex()
    return None


def _proven(root, fmt, tip, commit, relative, blob):
    """True when hashes alone lead from `tip`, the id origin gave, to `commit`
    and on to `blob` as a 100644 file at `relative`. Git reads commits and trees
    without re-hashing all of them, so its merge-base and ls-tree answers are
    only hints here. HEAD's own side of the merge base is not walked: whoever
    can forge it can equally check out the same published commit."""
    deadline = time.monotonic() + GIT_TIMEOUT
    between = b""
    if commit != tip:
        between = _git_bytes(root, "rev-list", "--ancestry-path", f"{commit}..{tip}",
                             timeout=GIT_TIMEOUT)
        if not between:
            return False
    *folders, name = relative.split("/")
    names = [tip, commit, *between.decode("ascii", "replace").split(), commit + "^{tree}"]
    names += [f"{commit}:{'/'.join(folders[:depth])}" for depth in range(1, len(folders) + 1)]
    objects = _objects(root, fmt, names, deadline)
    parents = re.compile(rb"tree ([0-9a-f]+)\n((?:parent [0-9a-f]+\n)*)")
    tree, queue, seen = None, [tip], {tip}
    while queue and tree is None:
        sha = queue.pop()
        head = parents.match(objects.get((b"commit", sha), b""))
        if head and sha == commit:
            tree = head[1].decode()
        elif head:
            fresh = {p.decode() for p in head[2].split()[1::2]} - seen
            seen |= fresh
            queue += fresh
    for part in folders:
        entry = _tree_entry(objects.get((b"tree", tree), b""), part.encode(), len(blob) // 2)
        if entry is None or entry[0] != b"40000":
            return False
        tree = entry[1]
    entry = _tree_entry(objects.get((b"tree", tree), b""), name.encode(), len(blob) // 2)
    return entry == (b"100644", blob) and time.monotonic() <= deadline


def _main_match(root, target, owners, origins, hashes):
    """Return (exit code, reason). Never ask git to filter or open working bytes."""
    if not origins:
        return EXIT_UNTRUSTED, "no origin remote"
    owner = parse_remote(origins[0])
    branch = owners[owner].get("branch", "main")
    if any(owners[parse_remote(url)].get("branch", "main") != branch for url in origins):
        return EXIT_UNTRUSTED, "origin owners disagree on branch"
    label, path, data = target
    if _reparse_in_path(path) or not _single_link(path):
        return EXIT_UNTRUSTED, "gate path contains a link or reparse point"
    relative = ".crew/verify.json" if label == "verify.json" else label.removeprefix("smoke:")
    fmt = _git(root, "rev-parse", "--show-object-format")
    if fmt not in ("sha1\n", "sha256\n"):
        return EXIT_UNTRUSTED, "could not tell: object format not understood"
    blob = hashlib.new(fmt.strip(), b"blob %d\0" % len(data) + data).hexdigest()
    ref = f"refs/remotes/origin/{branch}"
    tip = None
    deadline = time.monotonic() + GIT_TIMEOUT
    for url in origins:
        sha, reason = _remote_tip(url, branch, deadline)
        if not sha:
            return EXIT_UNTRUSTED, reason
        if len(sha) != len(blob):
            return EXIT_UNTRUSTED, f"could not tell: could not read origin/{branch} from {url}"
        if tip and tip != sha:
            return EXIT_UNTRUSTED, f"origin URLs disagree on {branch}"
        tip = sha
    local = _git(root, "rev-parse", "--verify", "--quiet", "--end-of-options", tip + "^{commit}")
    if local != tip + "\n":
        return EXIT_UNTRUSTED, (f"could not tell: origin's {branch} tip {tip[:12]} "
                                "is not in this repository; fetch origin")
    base = _git(root, "merge-base", "HEAD", tip.strip())
    if not base:
        return EXIT_UNTRUSTED, "could not tell the merge base"
    error = _evidence_error(root, ref, owners)
    if error:
        return EXIT_UNTRUSTED, error
    matched, regular = None, False
    for commit in dict.fromkeys((tip.strip(), base.strip())):
        row = _git(root, "ls-tree", "-z", commit, "--", relative)
        if row is None:
            return EXIT_UNTRUSTED, "could not tell the tree entry"
        regular |= row.startswith("100644 blob ")
        if matched is None and row == f"100644 blob {blob}\t{relative}\0":
            matched = commit
    if matched is None:
        if not regular:
            return EXIT_UNTRUSTED, "no 100644 blob at the gate path"
        code = EXIT_CHANGED if hashes else EXIT_UNTRUSTED
        return code, f"target differs from origin/{branch} and its merge base"
    if not _proven(root, fmt.strip(), tip, matched, relative, blob):
        return EXIT_UNTRUSTED, (f"could not tell: this repository's Git objects do not prove the "
                                f"match with origin/{branch} (forged, damaged or too slow to check)")
    return EXIT_TRUSTED, f"matches origin/{branch} ({blob[:12]}) of allowlisted {owner}"


# -------------------------------------------------------------------- digest

def gate_target(root):
    """`[(label, path)]` for exactly what the gate would run: verify.json when
    it exists, else the smoke script it would pick, else nothing."""
    verify = os.path.join(root, ".crew", "verify.json")
    if os.path.isfile(verify):
        return [("verify.json", verify)]
    for cand in SMOKE_CANDIDATES:
        path = os.path.join(root, *cand.split("/"))
        if os.path.isfile(path):
            return [("smoke:" + cand, path)]
    return []


def digest(root, verify_file=None):
    """`(hex, targets)` over length-prefixed (label, bytes) records; `(None,
    [])` when the gate would run nothing. Raises TrustError when a file the
    gate would run cannot be read. `verify_file` stands in for the repo's own
    verify.json (a map the operator named, as `--price` can)."""
    current, records = _digest_records(root, verify_file)
    return current, [(label, path) for label, path, _ in records]


def _digest_records(root, verify_file):
    records = []
    targets = [("verify.json", verify_file)] if verify_file else gate_target(root)
    if not targets:
        return None, []
    sha = hashlib.sha256()
    for label, path in targets:
        try:
            data = read_regular(path)
        except OSError as exc:
            raise TrustError(f"cannot read {path}: {exc.__class__.__name__}") from exc
        records.append((label, path, data))
        name = label.encode("utf-8")
        sha.update(len(name).to_bytes(8, "big") + name + len(data).to_bytes(8, "big") + data)
    return sha.hexdigest(), records


# ------------------------------------------------------------------- verdict

def _approve_hint(root):
    script = os.path.abspath(__file__)
    return f"python3 {script} approve --root {root}"


def evaluate(root, path=None, write_pin=True, euid=None, verify_file=None):
    """The trust verdict for the repo at `root`. Never raises. With
    `verify_file`, the bytes of that file are judged as the verify map and only
    a hash approval of exactly those bytes trusts them: the remote owner says
    nothing about a file that is not the repo's own."""
    try:
        path = path or store_path(root)
        return _evaluate(root, path, write_pin, euid, verify_file)
    except TrustError as exc:
        return Verdict(EXIT_UNKNOWN, f"VERIFY GATE: UNKNOWN, not run - nothing was verified. "
                       f"Trust could not be decided: {exc}. Fix or remove it, then re-run.")


def _evaluate(root, path, write_pin, euid, verify_file=None):
    store = load_store(path)
    current, records = _digest_records(root, verify_file)
    if current is None:
        return Verdict(EXIT_TRUSTED, "verify trust: nothing to run here")
    git_missing = None
    try:
        identity, toplevel = repo_identity(root)
    except GitNotFound as exc:
        # A hash approval is recognised without git; anything else needs it.
        identity, toplevel, git_missing = os.path.realpath(root), None, exc
    entry = store["repos"].get(identity) or {}
    hashes = entry.get("hashes") or []
    # A hash approval is for the map at the repo's top level: the gate runs a
    # map's commands from the directory it stands in, so a subdirectory with
    # byte-identical content is a different place and inherits nothing.
    if toplevel is not None and os.path.realpath(root) != toplevel:
        return Verdict(EXIT_UNTRUSTED,
                       "VERIFY GATE: UNTRUSTED, not run - nothing was verified. This directory "
                       "is below the repository's top level; an approval covers the top level's "
                       "map only. Run the gate from the top level.", identity=identity)
    if current in hashes:
        return Verdict(EXIT_TRUSTED, f"verify trust: trusted (approved bytes {current[:12]})",
                       digest=current, identity=identity)
    auto = {} if verify_file else _auto_owners(root)
    if git_missing is not None and (store["owners"] or auto):
        # The allowlist cannot be consulted without git. With no owner allowlisted
        # there is nothing to consult, and the verdict below needs no git.
        raise git_missing
    if auto:
        ok, reason, details = owner_trust(root, identity, toplevel, auto, euid)
        code = EXIT_UNTRUSTED
        if ok:
            code, reason = _main_match(root, records[0], auto, details[1], hashes)
        if code == EXIT_TRUSTED:
            return Verdict(EXIT_TRUSTED, "verify trust: trusted - " + reason,
                           digest=current, identity=identity)
        if not store["owners"]:
            status = "CHANGED" if code == EXIT_CHANGED else "UNTRUSTED"
            return Verdict(code,
                           f"VERIFY GATE: {status}, not run - nothing was verified. "
                           + ascii(reason)[1:-1], identity=identity, owner_reason=reason)
    ok, why, details = owner_trust(root, identity, toplevel, store["owners"], euid)
    if ok and verify_file:
        ok, why = False, "a named verify map is trusted by its approved bytes only"
    if ok:
        remotes = details[0]
        pin = entry.get("pin")
        pinned = {}
        if pin is not None and pin != remotes:
            return Verdict(EXIT_REMOTE_CHANGED,
                           "VERIFY GATE: REMOTE CHANGED, not run - nothing was verified. The "
                           "remotes of this repo differ from the set pinned when it was first "
                           f"trusted by owner. Review them, then run: {_approve_hint(root)}",
                           identity=identity)
        if pin is None:
            if not write_pin:
                return Verdict(EXIT_TRUSTED, "verify trust: trusted by remote owner (no pin yet)",
                               digest=current, identity=identity)

            def pin_it(st):
                st["repos"].setdefault(identity, {}).setdefault("hashes", [])
                st["repos"][identity]["pin"] = remotes
            try:
                update_store(path, pin_it)
            except TrustError as exc:
                return Verdict(EXIT_UNTRUSTED,
                               "VERIFY GATE: UNTRUSTED, not run - nothing was verified. This repo "
                               f"is trusted by remote owner but its pin could not be written ({exc}).",
                               identity=identity)
            pinned = {"first_pin": (identity, remotes)}
        return Verdict(EXIT_TRUSTED, "verify trust: trusted by remote owner",
                       digest=current, identity=identity, **pinned)
    if hashes:
        return Verdict(EXIT_CHANGED,
                       "VERIFY GATE: CHANGED, not run - nothing was verified. What the gate would "
                       "run differs from every version approved on this machine. Review the "
                       f"change, then run: {_approve_hint(root)}",
                       identity=identity, owner_reason=why)
    return Verdict(EXIT_UNTRUSTED,
                   "VERIFY GATE: UNTRUSTED, not run - nothing was verified. This repo's verify "
                   "map (or smoke script) is repo-authored and has not been approved on this "
                   f"machine. Read it, then run: {_approve_hint(root)}",
                   identity=identity, owner_reason=why)


# ------------------------------------------------------------ approval record
# CLDDEV-390, REPORT ONLY. The commands that grow trust also note each grant in
# a second file under the account home; `check` and `status` name a grant the
# store or the machine config holds and that note does not. Nothing here decides
# a verdict: it runs after `evaluate`, it honours an unrecorded grant as before,
# and every failure of it is at most one printed line.

RECORD_VERSION = 1
STORE_MARK = "sealed"
NAMES_SHOWN = 5


class RecordDamaged(TrustError):
    """The record was read and is not one: a writer may start it again."""


def record_dir():
    """Where the records live: under the account home the OS names, never a
    place an environment variable chooses."""
    try:
        anchor = _account_home()
    except (ImportError, KeyError, OSError, AttributeError) as exc:
        raise TrustError("cannot determine the account home") from exc
    if not os.path.isabs(anchor):
        raise TrustError("the account home is not an absolute path")
    return os.path.join(anchor, ".claude", "crew", "trust-seals")


def _store_record(path):
    """The record of the store at `path`: each store has its own."""
    real = os.path.normcase(os.path.realpath(path)).encode("utf-8", "surrogatepass")
    return os.path.join(record_dir(), f"store-{hashlib.sha256(real).hexdigest()}.json")


def _auto_record():
    return os.path.join(record_dir(), "auto.json")


def _empty_record():
    return {"version": RECORD_VERSION, "hashes": [], "owners": [], "pins": {}, "auto": []}


def _read_record(path, root):
    """The record at `path`, None when there is none. Raises RecordDamaged when
    it is not a record, TrustError when it cannot be read or is newer."""
    _check_store_location(path, "approval record", root)
    try:
        raw = read_regular(path)
    except FileNotFoundError:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        version = data["version"]
        if isinstance(version, int) and version > RECORD_VERSION:
            raise TrustError(f"{path} was written by a newer version")
        lists = [data["hashes"], data["owners"], data["auto"]]
        if version != RECORD_VERSION or not all(isinstance(x, list) for x in lists) \
                or not isinstance(data["pins"], dict):
            raise ValueError("shape")
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise RecordDamaged(f"{path} is not a readable record") from exc
    return data


def _change_record(path, root, mutate, only_new=False):
    """Read, `mutate` and write one record under its lock. `only_new` leaves a
    record that exists alone. A damaged record starts again from empty."""
    directory = os.path.dirname(path)
    _check_store_location(path, "approval record", root)
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    except OSError as exc:
        raise TrustError(f"cannot create {directory}: {exc.__class__.__name__}") from exc
    with _Lock(path):
        if only_new and os.path.lexists(path):
            return
        try:
            record = _read_record(path, root) or _empty_record()
        except RecordDamaged:
            record = _empty_record()
        mutate(record)
        _write_json(path, directory, record)


def _mark_store(path):
    """Note in an existing store that its record was started, so a record that
    goes missing is reported and never quietly rebuilt from the store."""
    if os.path.exists(path) and load_store(path).get(STORE_MARK) is not True:
        update_store(path, lambda st: st.__setitem__(STORE_MARK, True))


def _store_grants(store):
    repos, owners = store["repos"], store["owners"]
    return {"hashes": [[ident, h] for ident, entry in repos.items() for h in entry.get("hashes") or []],
            "owners": [[owner, sorted(entry.get("under") or [])] for owner, entry in owners.items()],
            "pins": {ident: entry["pin"] for ident, entry in repos.items() if entry.get("pin") is not None}}


def _auto_grants(root):
    return [[owner, entry.get("branch", "main"), sorted(entry.get("under", []))]
            for owner, entry in _auto_owners(root).items()]


def adopt_existing(path, root):
    """Record, once and with no person, the grants that were there before the
    record was: the store's, when it has neither a record nor the mark, and the
    machine config's, on this account's first run. A store named by
    CREW_VERIFY_TRUST_FILE is never adopted and writes nothing. Returns how
    many grants were recorded."""
    if os.environ.get(ENV_STORE):
        return 0
    store = load_store(path)
    record = _store_record(path)
    first = not os.path.lexists(record_dir())
    count = 0
    if store.get(STORE_MARK) is not True and not os.path.lexists(record):
        grants = _store_grants(store)
        _change_record(record, root, lambda new: new.update(grants), only_new=True)
        _mark_store(path)
        count += len(grants["hashes"]) + len(grants["owners"])
    if first:
        auto = _auto_grants(root)
        _change_record(_auto_record(), root, lambda new: new.update(auto=auto), only_new=True)
        count += len(auto)
    return count


def _unrecorded(path, root):
    """`(names, trouble, snapshot)`: each grant in force that no record holds,
    why a record could not be checked, and the grants as they were read."""
    names, trouble, snapshot = [], [], {}
    store = load_store(path)
    grants = _store_grants(store)
    auto = []
    try:
        auto = _auto_grants(root)
    except TrustError:
        pass  # `evaluate` answers for a machine config that cannot be read.
    if grants["hashes"] or grants["owners"]:
        try:
            record = _store_record(path)
            snapshot["store"] = (record, grants)
            noted = _read_record(record, root) or _empty_record()
            names += [f"hash {h[:12]} of {ident}" for ident, h in grants["hashes"]
                      if [ident, h] not in noted["hashes"]]
            names += [f"owner {owner}" + (f" under {', '.join(under)}" if under else " (unrestricted)")
                      for owner, under in grants["owners"] if [owner, under] not in noted["owners"]]
            if grants["owners"] or auto:
                # A pin narrows owner trust, so a changed or removed one counts too.
                names += [f"remote pin of {ident}" for ident in sorted(store["repos"])
                          if grants["pins"].get(ident) != noted["pins"].get(ident)]
        except TrustError as exc:
            trouble.append(str(exc))
    if auto:
        try:
            record = _auto_record()
            snapshot["auto"] = (record, {"auto": auto})
            noted = _read_record(record, root) or _empty_record()
            names += [f"autoOwners {owner} (branch {branch})" for owner, branch, under in auto
                      if [owner, branch, under] not in noted["auto"]]
        except TrustError as exc:
            trouble.append(str(exc))
    return names, trouble, snapshot


def _shown(text):
    """One line of printable ASCII: names come from files anyone may have edited."""
    return ascii(str(text))[1:-1]


def _accept_hint():
    """The command to type, in ASCII: the install path may not fit the console's code page."""
    path = "".join(c if " " <= c <= "~" else _shown(c) for c in os.path.abspath(__file__))
    return f"python3 {path} accept-grants"


def _record_line(path, root):
    """The one line `check` adds about the record, or None."""
    try:
        count = adopt_existing(path, root)
    except TrustError:
        count = 0  # What could not be recorded is named below as unrecorded.
    names, trouble, _snapshot = _unrecorded(path, root)
    if names:
        more = f" (+{len(names) - NAMES_SHOWN} more)" if len(names) > NAMES_SHOWN else ""
        return (f"verify trust: warning - not recorded by an approval command, still honoured: "
                f"{_shown('; '.join(names[:NAMES_SHOWN]))}{more}. Review them; "
                f"`{_accept_hint()}` in your own terminal records them.")
    if trouble:
        return (f"verify trust: warning - the approval record could not be checked "
                f"({_shown(trouble[0])}); grants are honoured as before.")
    if count:
        return f"verify trust: recorded {count} existing grant(s), once, as already approved."
    return None


def _record_first_pin(path, root, identity, remotes):
    """The pin the gate just wrote for a recorded owner. A recorded pin is
    never replaced, so a pin removed and written again stays reported."""
    record = _store_record(path)
    noted = _read_record(record, root)
    if noted is None or identity in noted["pins"]:
        return
    auto = _read_record(_auto_record(), root) or _empty_record()
    known = {row[0] for row in noted["owners"]} | {row[0] for row in auto["auto"]}
    if {parse_remote(u[5:] if u.startswith("push:") else u) for u in remotes} <= known:
        _change_record(record, root, lambda new: new["pins"].setdefault(identity, remotes))


def _report_record(root, first_pin):
    """`check`'s word on the record, printed after the verdict. Never raises."""
    try:
        path = store_path(root)
        if first_pin:
            try:
                _record_first_pin(path, root, *first_pin)
            except TrustError:
                pass  # The line below reports the pin, or why it could not be checked.
        line = _record_line(path, root)
    except TrustError:
        return  # The store itself is unknown, and the verdict already says so.
    except Exception:  # noqa: BLE001  pylint: disable=broad-exception-caught
        line = "verify trust: warning - the approval record could not be checked."
    if line:
        try:
            print(line, flush=True)
        except Exception:  # noqa: BLE001  pylint: disable=broad-exception-caught
            pass  # The verdict is already printed, and its exit code stands.


def _adopt_before_writing(path, root):
    """Existing grants are recorded before a writer adds or removes one."""
    try:
        adopt_existing(path, root)
    except Exception:  # noqa: BLE001  pylint: disable=broad-exception-caught
        pass  # The next check names what is unrecorded.


def _note_grant(path, root, mutate):
    """Record what a writer did. Never raises and never changes its exit code."""
    try:
        _change_record(_store_record(path), root, mutate)
        _mark_store(path)
    except Exception as exc:  # noqa: BLE001  pylint: disable=broad-exception-caught
        print(f"verify_trust: note - the approval record was not updated ({_shown(exc)}).",
              file=sys.stderr)


# ------------------------------------------------------------------- commands

def _rule_count(root):
    try:
        with open(os.path.join(root, ".crew", "verify.json"), "rb") as handle:
            rules = json.loads(handle.read().decode("utf-8")).get("rules")
        return len(rules) if isinstance(rules, list) else None
    except (OSError, ValueError, AttributeError):
        return None


def _grant(args, verb, **what):
    """`(receipt id, action)` when the command carries `--receipt`, else None."""
    if not getattr(args, "receipt", None):
        return None
    import crew_runapproval  # pylint: disable=import-outside-toplevel
    return args.receipt, crew_runapproval.trust_action(verb, **what)


def _spend_receipt(grant, pin):
    """True only when the owner's typed receipt (`/crew:allow-run <id>`, crew
    1.3.161) covers exactly this action here and now. The receipt is spent by
    this call whatever it answers, so a second run finds nothing. Anything
    this cannot read, match or import is a refusal: nothing was changed."""
    ident, action = grant
    try:
        import crew_runapproval  # pylint: disable=import-outside-toplevel
        crew_runapproval.spend(ident, crew_runapproval.CLASS_TRUST, action,
                               crew_runapproval.worktree_of(os.getcwd()), pin=pin,
                               root=os.getcwd())
    except Exception as exc:  # noqa: BLE001  pylint: disable=broad-exception-caught
        print(f"verify_trust: refused - the receipt does not allow this ({exc}). Nothing was "
              "changed.", file=sys.stderr)
        return False
    return True


def _confirm(prompt, yes, grant=None, pin=None):
    if grant is not None:
        # `--receipt` is the whole answer: it never falls through to --yes or a terminal.
        return _spend_receipt(grant, pin)
    if "CLAUDECODE" in os.environ:
        print("verify_trust: refused - this is running inside a Claude Code session, and trust is "
              "the owner's, given in their own terminal. Nothing was changed.", file=sys.stderr)
        return False
    if yes:
        return True
    if not sys.stdin.isatty():
        print("verify_trust: refused - this needs a person at a terminal (or --yes in your own "
              "shell). Nothing was changed.", file=sys.stderr)
        return False
    try:
        answer = input(prompt + " Type 'yes' to continue: ")
    except EOFError:
        return False
    return answer.strip().lower() == "yes"


def _parsed_bytes_verdict(root, expect):
    """None when verify.json's bytes now are the bytes the matcher parsed
    (`expect`, a sha256), else the CHANGED verdict. Trust that held for the
    bytes at the first check and again at the second is not trust for the
    bytes in between: A, swapped to B for the matcher, swapped back to A."""
    try:
        now = hashlib.sha256(read_regular(os.path.join(root, ".crew", "verify.json"))).hexdigest()
    except (OSError, TrustError):
        now = None
    if now == expect:
        return None
    return Verdict(EXIT_CHANGED,
                   "VERIFY GATE: CHANGED, not run - nothing was verified. verify.json is not "
                   "the file the gate parsed a moment ago. Review the change, then run: "
                   f"{_approve_hint(root)}")


def cmd_check(args):
    root = os.path.abspath(args.root)
    verify_file = os.path.abspath(args.verify_file) if args.verify_file else None
    verdict = evaluate(root, verify_file=verify_file)
    first_pin = verdict.facts.get("first_pin")
    if verdict.code == EXIT_TRUSTED and args.expect_verify_sha:
        verdict = _parsed_bytes_verdict(root, args.expect_verify_sha) or verdict
    if verdict.code == EXIT_TRUSTED and args.expect_target and "digest" not in verdict.facts:
        # The caller has something to run and none of it was found, so nothing was judged.
        verdict = Verdict(EXIT_UNKNOWN, "VERIFY GATE: UNKNOWN, not run - nothing was verified. The "
                          f"trust check found nothing to run at {root}, but the gate did. Start the "
                          "gate with the repo's own path.")
    print(verdict.message)
    _report_record(root, first_pin)
    return verdict.code


def _status_record(path, root):
    """`status` lists every unrecorded grant; it writes nothing."""
    try:
        record = _store_record(path)
        store = load_store(path)
        if not os.environ.get(ENV_STORE) and store.get(STORE_MARK) is not True \
                and not os.path.lexists(record):
            print("record: not started; the next check records the existing grants")
            return
        names, trouble, _snapshot = _unrecorded(path, root)
    except Exception as exc:  # noqa: BLE001  pylint: disable=broad-exception-caught
        print(f"record: could not be checked ({_shown(exc)})")
        return
    for name in names:
        print(f"unrecorded: {_shown(name)} (still honoured)")
    for why in trouble:
        print(f"record: could not be checked ({_shown(why)})")


def cmd_accept_grants(args):
    """Record, after a person confirms, the grants no approval command noted.
    Exactly what was listed is recorded; the store's grants are not changed."""
    root = os.path.abspath(args.root)
    try:
        path = store_path(root)
        names, trouble, snapshot = _unrecorded(path, root)
    except TrustError as exc:
        print(f"verify_trust: {exc}. Nothing was recorded.", file=sys.stderr)
        return 1
    if not names and not trouble:
        print("nothing to record.")
        return 0
    for name in names:
        print(f"unrecorded: {_shown(name)}")
    for why in trouble:
        print(f"record: could not be checked ({_shown(why)})")
    if not _confirm("Record every grant now in force as approved by you.", args.yes):
        return 1
    try:
        for record, grants in snapshot.values():
            _change_record(record, root, lambda new, grants=grants: new.update(grants))
        _mark_store(path)
    except TrustError as exc:
        print(f"verify_trust: {exc}", file=sys.stderr)
        return 1
    print("recorded.")
    return 0


def cmd_status(args):
    root = os.path.abspath(args.root)
    try:
        path = store_path(root)
    except TrustError as exc:
        print(f"store: unknown ({exc})")
        print(f"verdict: exit {EXIT_UNKNOWN} - UNKNOWN: trust could not be decided")
        return 0
    print(f"store: {path}")
    verdict = evaluate(root, path, write_pin=False)
    try:
        print(f"repo: {repo_identity(root)[0]}")
    except TrustError as exc:
        print(f"repo: unknown ({exc})")
    print(f"verdict: exit {verdict.code} - {verdict.message}")
    try:
        store = load_store(path)
    except TrustError as exc:
        print(f"owners: unknown ({exc})")
        return 0
    for owner, entry in sorted(store["owners"].items()):
        under = entry.get("under") or []
        print(f"owner: {owner}" + (f" (under {', '.join(under)})" if under else " (unrestricted)"))
    _status_record(path, root)
    return 0


def cmd_approve(args):
    root = os.path.abspath(args.root)
    try:
        current, targets = digest(root)
    except TrustError as exc:
        print(f"verify_trust: {exc}", file=sys.stderr)
        return 1
    if current is None:
        print("verify_trust: nothing to approve - no .crew/verify.json and no smoke script.",
              file=sys.stderr)
        return 1
    try:
        identity, top = repo_identity(root)
        remotes = remote_set(root)
    except TrustError as exc:
        print(f"verify_trust: {exc}. Nothing was approved.", file=sys.stderr)
        return 1
    if top is not None and os.path.realpath(root) != top:
        print("verify_trust: this directory is below the repository's top level; approve from "
              f"{top}. Nothing was approved.", file=sys.stderr)
        return 1
    if top is not None and remotes is None:
        # Unknown is not "no remotes": a null pin would later let the owner
        # allowlist pin a changed remote without a REMOTE CHANGED.
        print("verify_trust: git could not read this repo's remotes. Nothing was approved.",
              file=sys.stderr)
        return 1
    rules = _rule_count(root)
    print(f"repo:    {identity}")
    print(f"runs:    {', '.join(label for label, _ in targets)}"
          + (f" ({rules} rules)" if rules is not None else ""))
    print(f"sha256:  {current}")
    # The remotes come from the repo's own config: shown escaped, so a hostile
    # URL cannot carry terminal control sequences into the confirmation prompt.
    print("remotes: " + (", ".join(json.dumps(url) for url in remotes)
                         if remotes else "(none readable)"))
    if not _confirm("The gate will run the commands in this file on every Stop.", args.yes,
                    _grant(args, "approve", root=args.root), current):
        return 1

    def add(st):
        entry = st["repos"].setdefault(identity, {})
        hashes = entry.setdefault("hashes", [])
        if current not in hashes:
            hashes.append(current)
        entry["remotes"] = remotes
        entry["pin"] = remotes
        entry["approved_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def note(record):
        if [identity, current] not in record["hashes"]:
            record["hashes"].append([identity, current])
        record["pins"].pop(identity, None)
        if remotes is not None:
            record["pins"][identity] = remotes
    try:
        path = store_path(root)
        _adopt_before_writing(path, root)
        update_store(path, add)
    except TrustError as exc:
        print(f"verify_trust: {exc}", file=sys.stderr)
        return 1
    _note_grant(path, root, note)
    print("approved.")
    return 0


def cmd_revoke(args):
    root = os.path.abspath(args.root)
    try:
        identity, _top = repo_identity(root)
    except TrustError as exc:
        print(f"verify_trust: {exc}. Nothing was revoked.", file=sys.stderr)
        return 1
    grant = _grant(args, "revoke", root=args.root)
    if grant is not None and not _spend_receipt(grant, None):
        return 1
    found = []

    def drop(st):
        if st["repos"].pop(identity, None) is not None:
            found.append(1)

    def unnote(record):
        record["hashes"] = [row for row in record["hashes"] if row[:1] != [identity]]
        record["pins"].pop(identity, None)
    try:
        path = store_path(root)
        _adopt_before_writing(path, root)
        _note_grant(path, root, unnote)
        update_store(path, drop)
    except TrustError as exc:
        print(f"verify_trust: {exc}", file=sys.stderr)
        return 1
    print("revoked." if found else "no entry for this repo.")
    return 0


def cmd_allow_owner(args):
    owner = args.owner.strip().lower()
    if not _OWNER_ARG.fullmatch(owner):
        print("verify_trust: the owner must be host/owner, e.g. github.com/someone",
              file=sys.stderr)
        return 2
    under = [os.path.realpath(d) for d in (args.under or [])]
    for directory in under:
        if not os.path.isdir(directory):
            print(f"verify_trust: --under {directory} is not a directory", file=sys.stderr)
            return 2
    where = f"only under {', '.join(under)}" if under else "ANYWHERE on this machine"
    if not under:
        print("warning: without --under, any directory whose git config names this owner is "
              "trusted on first sight.")
    if not _confirm(f"Trust every repo whose remotes are {owner}, {where}.", args.yes,
                    _grant(args, "allow-owner", owner=owner, under=args.under or [])):
        return 1

    def add(st):
        st["owners"][owner] = {"under": under}

    def note(record):
        record["owners"] = [row for row in record["owners"] if row[:1] != [owner]]
        record["owners"].append([owner, sorted(under)])
    try:
        path = store_path()
        _adopt_before_writing(path, None)
        update_store(path, add)
    except TrustError as exc:
        print(f"verify_trust: {exc}", file=sys.stderr)
        return 1
    _note_grant(path, None, note)
    print(f"allowed {owner}.")
    return 0


def cmd_disallow_owner(args):
    owner = args.owner.strip().lower()
    found, unpinned = [], []
    if not _confirm(f"Stop trusting every repo whose remotes are {owner}.", args.yes,
                    _grant(args, "disallow-owner", owner=owner)):
        return 1

    def drop(st):
        if st["owners"].pop(owner, None) is not None:
            found.append(1)
        for identity, entry in st["repos"].items():
            # Only a pin this owner's trust made: a hashless repo trusted
            # through another owner keeps its pin.
            pinned = {parse_remote(u[5:] if u.startswith("push:") else u)
                      for u in (entry.get("pin") or []) if isinstance(u, str)}
            if not entry.get("hashes") and owner in pinned:
                entry["pin"] = None
                unpinned.append(identity)

    def unnote(record):
        record["owners"] = [row for row in record["owners"] if row[:1] != [owner]]
        for identity in unpinned:
            record["pins"].pop(identity, None)
    try:
        path = store_path()
        _adopt_before_writing(path, None)
        update_store(path, drop)
    except TrustError as exc:
        print(f"verify_trust: {exc}", file=sys.stderr)
        return 1
    _note_grant(path, None, unnote)
    print(f"disallowed {owner}." if found else f"{owner} was not allowlisted.")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="verify_trust.py", description=__doc__.split("\n", maxsplit=1)[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, func in (("check", cmd_check), ("status", cmd_status), ("approve", cmd_approve),
                       ("revoke", cmd_revoke)):
        p = sub.add_parser(name)
        p.add_argument("--root", default=".")
        if name == "approve":
            p.add_argument("--yes", action="store_true")
        if name in ("approve", "revoke"):
            p.add_argument("--receipt")
        if name == "check":
            p.add_argument("--verify-file")
            p.add_argument("--expect-verify-sha")
            p.add_argument("--expect-target", action="store_true")
        p.set_defaults(func=func)
    allow = sub.add_parser("allow-owner")
    allow.add_argument("owner")
    allow.add_argument("--under", action="append")
    allow.add_argument("--yes", action="store_true")
    allow.add_argument("--receipt")
    allow.set_defaults(func=cmd_allow_owner)
    deny = sub.add_parser("disallow-owner")
    deny.add_argument("owner")
    deny.add_argument("--yes", action="store_true")
    deny.add_argument("--receipt")
    deny.set_defaults(func=cmd_disallow_owner)
    accept = sub.add_parser("accept-grants")
    accept.add_argument("--root", default=".")
    accept.add_argument("--yes", action="store_true")
    accept.set_defaults(func=cmd_accept_grants)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    # Paths and remotes outside the machine's code page are printed, not a crash (CLDDEV-364).
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
