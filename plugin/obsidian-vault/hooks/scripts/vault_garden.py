"""Gardener queue, bounded runner, backlog drain and scheduler units.

    queue       [--json] [--max N]                     pending items across every host's queue
    ack         --id ID --wrote PATH [...]             acknowledge ONE item, only after proof of a write
    garden-run  [--max N] [--processor JSON] [--commit] [--force-host]
    drain       [--batches K] [--apply]                the backlog in bounded batches; dry run first
    reconcile   [--apply]                              ack items whose session page already exists
    schedule   --os cron|systemd|windows [--time HH:MM] [--designate] [--apply]

Queue files. Capture writes `inbox/pending-reflect.<host>.md`, one per host,
so no two machines append to one synced file. The legacy single queue
`inbox/pending-reflect.md` is still read, so an old backlog drains. An item is
acknowledged by a line in `inbox/reflected.<host>.md` written by the host that
gardened it - every file here therefore has exactly one writer. A `- [x]`
check-off in the legacy file (the old gardener's way) also counts as done.

Bounds, enforced here rather than asked of a model:
  * at most MAX_ITEMS (5) items per run - --max may lower it, never raise it;
  * at most RUN_SECONDS (600) per run - each item's processor gets only what is
    left, and no item starts once it is spent; a processor still running then is
    stopped together with every process it started;
  * an item whose processor has failed MAX_FAILURES (3) times on this host
    (`inbox/garden-failed.<host>.md`) is set aside: still pending, never run
    again, and named by every run and by `queue`. Deleting its lines retries it.
    A run exits non-zero while any item is set aside;
  * a run that stops only because it spent its own RUN_SECONDS is a success
    when it acked at least one item: exit 0, one plain line naming the limit
    and what is left (`stopped on the run limit after Ns; N item(s) left in
    the queue: ...`). The item the limit cut off, and any not yet started, stay
    queued and no failure is counted. A processor crash, an error exit, a
    timeout on an item that had the whole run, and a run that distilled
    nothing still exit non-zero;
  * an item after the first starts only with MIN_START_SECONDS left (the
    measured sessions took 2 to 3.5 minutes; below the floor one could only be
    cut off), so none is started that cannot fit;
  * items with recorded failures are tried after those with none, so one
    oversized session at the front cannot use every run: the rest of the
    queue drains and it is retried, and set aside after MAX_FAILURES;
  * with a `.cmd`/`.bat` processor, an item whose value on the command line
    holds a cmd.exe metacharacter is refused: not run, not counted as a
    failure, no slot used, and the run exits non-zero;
  * an item is acknowledged only after its processor exited 0 AND at least one
    file in the vault (outside dot-directories and inbox/) is new or changed in
    content between snapshots taken just before and just after it ran. What
    the processor REPORTS writing is logged as a hint and never decides the
    ack: a note can be moved by Obsidian before the processor exits. (A manual
    `ack` instead needs each named file modified after the session was
    captured.) Anything else leaves it queued, with the processor's bounded
    stdout and stderr in the reason;
  * an item whose session page already exists (`session_id:` in a page under
    wiki/sessions/) is acknowledged without running the processor again;
  * the default processor's prompt goes on STDIN (a `.cmd` launcher cuts an
    argument at its first newline), with no MCP servers, only the file tools and
    a pinned model;
  * the processor runs with every hook off (`--settings {"disableAllHooks":
    true}`) and CREW_HOOKS=off / OBSIDIAN_VAULT_GARDENER=1 in its environment;
  * one run at a time per vault (inbox/.garden.lock, stale after LOCK_STALE);
  * only on the designated host (config gardener.host), unless --force-host;
  * with --commit, only the files the run wrote and its own ack ledger are
    committed - `git commit -- <paths>`, never `git add -A` - and git, with
    the repository's own hooks, runs inside the same deadline.

An item whose transcript is not readable on this host is left queued and
reported as unresolved-here; it does not use up one of the five slots, or a
host that cannot read another host's transcripts would stall on them forever.
"""
import contextlib
import datetime
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import obsidian_common  # noqa: E402  pylint: disable=wrong-import-position
import vault_setup  # noqa: E402  pylint: disable=wrong-import-position

EXIT_OK = 0
EXIT_PROBLEMS = 1
EXIT_USAGE = 2

MAX_ITEMS = 5
RUN_SECONDS = 600
LOCK_STALE = 900
MAX_FAILURES = 3
# An item after the first is not started with less than this left in the run.
# Measured gardener sessions (9 to 37 MB transcripts) took 2 to 3.5 minutes each;
# 120 s is the shortest of those, so below it a start could only be cut off.
MIN_START_SECONDS = 120
# The default processor's whole toolbox (no Agent, no Bash), model and effort.
PROCESSOR_TOOLS = "Read,Write,Edit,Grep,Glob"
PROCESSOR_MODEL = "claude-sonnet-5-6"
PROCESSOR_EFFORT = "high"
WROTE_PREFIX = "GARDENER-WROTE:"
ITEM_RE = re.compile(r"^- \[( |x|X)\] (.*)$")
TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2})")
LEDGER_ID_RE = re.compile(r"^- (\S+) \|")


# --- queue model ----------------------------------------------------------------

def _field(text, key):
    match = re.search(rf"(?:^|\| ){key}=([^|]*?)\s*(?:\||$)", text)
    return match.group(1).strip() if match else None


def item_id(text):
    sid = _field(text, "session")
    if sid and sid != "?":
        return sid
    return "line-" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def queue_files(vault):
    inbox = os.path.join(vault, "inbox")
    files = sorted(glob.glob(os.path.join(inbox, "pending-reflect.*.md")))
    legacy = os.path.join(inbox, "pending-reflect.md")
    if os.path.isfile(legacy):
        files.append(legacy)
    return files


def ledger_path(vault):
    return os.path.join(vault, "inbox", f"reflected.{obsidian_common.host_id()}.md")


def acked_ids(vault):
    done = set()
    for path in glob.glob(os.path.join(vault, "inbox", "reflected.*.md")):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                for line in fh:
                    match = LEDGER_ID_RE.match(line)
                    if match:
                        done.add(match.group(1))
        except OSError:
            continue
    return done


def read_queue(vault):
    """Every pending item, oldest first, de-duplicated by id across files."""
    done = acked_ids(vault)
    items, seen = [], set()
    for path in queue_files(vault):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except OSError:
            continue
        for index, line in enumerate(lines):
            match = ITEM_RE.match(line)
            if not match:
                continue
            text = match.group(2)
            ident = item_id(text)
            if match.group(1) != " ":
                done.add(ident)
                continue
            if ident in seen:
                continue
            seen.add(ident)
            ts = TS_RE.match(text)
            items.append({"id": ident, "text": text, "file": os.path.relpath(path, vault),
                          "order": (ts.group(1) if ts else "9999", path, index),
                          "transcript": _field(text, "transcript"),
                          "cwd": _field(text, "cwd")})
    items = [i for i in items if i["id"] not in done]
    items.sort(key=lambda i: i["order"])
    for item in items:
        item.pop("order")
    return items


def transcript_readable(item):
    path = item.get("transcript")
    return bool(path and path != "?" and os.path.isfile(path) and os.access(path, os.R_OK))


# --- ack --------------------------------------------------------------------------

# Top-level directories a snapshot never enters, besides every dot-directory
# (.obsidian, .git, .trash, a stray .crew): `inbox/` is the queue and the ledger,
# which the runner writes itself.
SNAPSHOT_SKIP_TOP = ("inbox",)
# Bounds on one snapshot. A vault past MAX_SNAPSHOT_FILES is reported as
# incomplete and nothing is acknowledged on that partial picture. A file past
# HASH_MAX_BYTES is compared on mtime and size alone.
MAX_SNAPSHOT_FILES = 50000
HASH_MAX_BYTES = 4 * 1024 * 1024
# Where the vault contract files one page per session, carrying `session_id:`
# in its frontmatter. The dedupe guard and `reconcile` read these.
SESSIONS_DIR = "wiki/sessions"
SESSION_ID_RE = re.compile(r"""^session_id:\s*["']?([^"'\s]+)["']?\s*$""")


def _hash_file(full):
    digest = hashlib.sha1()
    with open(full, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot(vault, previous=None):
    """{"files": {relpath: (mtime_ns, size, sha1|None)}, "complete": bool, "detail": str|None}.

    Every file under the vault outside dot-directories and `inbox/`. Taken
    before and after an item's processor runs: what differs between the two is
    what that item wrote, whatever path the processor reported - a note it
    wrote may have been moved by Obsidian (auto-note-mover) before it exited.
    `previous` lets the second snapshot reuse a hash whose mtime and size did
    not move. Past MAX_SNAPSHOT_FILES the snapshot says it is incomplete rather
    than truncating quietly: an unknown must not read as "nothing changed".
    """
    files, prev = {}, (previous or {}).get("files", {})
    for root, dirs, names in os.walk(vault):
        rel_root = os.path.relpath(root, vault)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and not (rel_root == "." and d in SNAPSHOT_SKIP_TOP))
        for name in sorted(names):
            if len(files) >= MAX_SNAPSHOT_FILES:
                return {"files": files, "complete": False,
                        "detail": f"the vault holds more than {MAX_SNAPSHOT_FILES} files - "
                                  "too many to snapshot, so no write can be proven"}
            full = os.path.join(root, name)
            rel = os.path.normpath(os.path.join(rel_root, name)).replace(os.sep, "/")
            try:
                st = os.stat(full)
            except OSError:
                continue
            old = prev.get(rel)
            if old and old[0] == st.st_mtime_ns and old[1] == st.st_size:
                files[rel] = old
                continue
            digest = None
            if st.st_size <= HASH_MAX_BYTES:
                try:
                    digest = _hash_file(full)
                except OSError:
                    continue
            files[rel] = (st.st_mtime_ns, st.st_size, digest)
    return {"files": files, "complete": True, "detail": None}


def changed_files(before, after):
    """Vault-relative paths created, or whose content changed, between two snapshots.

    Touched-but-identical (same hash) is not a write, and neither is an empty
    file. A new path carrying exactly the content of a path that vanished is
    an existing note moved by someone else - not a write.
    """
    old, new = before["files"], after["files"]
    vanished = {key[2] for rel, key in old.items() if rel not in new and key[2]}
    out = []
    for rel, key in sorted(new.items()):
        if key[1] == 0:
            continue
        prior = old.get(rel)
        if prior is None:
            if key[2] is None or key[2] not in vanished:
                out.append(rel)
        elif prior[2] is not None and key[2] is not None:
            if prior[2] != key[2]:
                out.append(rel)
        elif prior[:2] != key[:2]:
            out.append(rel)
    return out


def _frontmatter_text(full):
    """The text between the opening and closing `---` markers, or None - no
    frontmatter, unreadable, or never closed. Best-effort: a decode error
    reads as no frontmatter rather than raising."""
    try:
        with open(full, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None
    if not lines or lines[0].strip() != "---":
        return None
    body = []
    for line in lines[1:]:
        if line.strip() == "---":
            return "\n".join(body)
        body.append(line)
    return None


def attributed_files(vault, written, ident):
    """The subset of `written` whose frontmatter carries `ident` - a
    `session_id:` field naming it, or `ident` appearing anywhere else in the
    frontmatter block (a `sources:` line naming its transcript, say).

    A changed file that never mentions the item proves nothing about it: an
    unrelated Obsidian sync, or another plugin, can touch a file in the same
    before/after window a processor ran in. Without this gate any such
    coincidence would ack (and, with --commit, commit) a file nobody wrote for
    this item. No frontmatter at all - a file with no opening `---`, or one
    never closed - counts as not attributed, the same as frontmatter that
    exists but never mentions `ident`.
    """
    out = []
    for rel in written:
        full = os.path.join(vault, *rel.split("/"))
        fm = _frontmatter_text(full)
        if fm and ident in fm:
            out.append(rel)
    return out


def session_notes(vault):
    """{session_id: [vault-relative session page, ...]} from wiki/sessions/, recursively.

    Reads frontmatter only. The gardener writes one session page per item it
    distils, so a page already carrying an item's id means the item was
    distilled - running the processor again would duplicate it.
    """
    index = {}
    base = os.path.join(vault, *SESSIONS_DIR.split("/"))
    for root, dirs, names in os.walk(base):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            if not name.endswith(".md"):
                continue
            full = os.path.join(root, name)
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as fh:
                    head = [fh.readline() for _ in range(80)]
            except OSError:
                continue
            if not head or head[0].strip() != "---":
                continue
            for line in head[1:]:
                if not line or line.strip() == "---":
                    break
                match = SESSION_ID_RE.match(line.rstrip("\r\n"))
                if match:
                    rel = os.path.relpath(full, vault).replace(os.sep, "/")
                    index.setdefault(match.group(1), []).append(rel)
                    break
    return index


def captured_at(item):
    """Epoch seconds of the item's capture stamp (local time, minute resolution), or None."""
    match = TS_RE.match(item.get("text") or "")
    if not match:
        return None
    try:
        return time.mktime(time.strptime(match.group(1), "%Y-%m-%d %H:%M"))
    except (ValueError, OverflowError):
        return None


def verify_writes(vault, wrote, since=None):
    """(ok, reason) for a MANUAL `ack`. Every path must be inside the vault,
    exist, be non-empty, and have been modified after `since` - the item's
    capture time: a file last modified before the session was even captured
    cannot have been distilled from it. Without `since` nothing proves the
    write, and the ack is refused rather than assumed.

    The runner does not use this. It acknowledges on a before/after snapshot
    of the vault (changed_files), never on the paths a processor reports.
    """
    if not wrote:
        return False, "no written file reported - nothing proves the item was distilled"
    if since is None:
        return False, "no capture time on the item - cannot tell whether anything was written"
    root = os.path.normcase(os.path.realpath(vault))
    for rel in wrote:
        full = os.path.realpath(os.path.join(vault, rel))
        if not (os.path.normcase(full) + os.sep).startswith(root + os.sep):
            return False, f"{rel} is outside the vault"
        if not os.path.isfile(full):
            return False, f"{rel} does not exist"
        if os.path.getsize(full) == 0:
            return False, f"{rel} is empty"
        if os.path.getmtime(full) < since:
            return False, (f"{rel} was last modified before this session was captured - "
                           "nothing proves it was written for this item")
    return True, None


def write_ledger(vault, ident, notes, how=None, today=None):
    """Append one ledger line for `ident`. The caller has already proven the write."""
    today = today or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")
    line = f"- {ident} | {today} | notes={', '.join(notes)}"
    line += f" | by={how}\n" if how else "\n"
    path = ledger_path(vault)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        line = ("# Reflected - gardener acknowledgements from this host\n\n"
                "One line per queue item distilled. Written only by vault_ops.py.\n\n"
                + line)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(line)


def ack(vault, ident, wrote, today=None):
    """Manual ack: one ledger line for `ident`, but only when verify_writes passes."""
    item = next((i for i in read_queue(vault) if i["id"] == ident), None)
    if item is None:
        return False, f"{ident} is not a pending item"
    ok, reason = verify_writes(vault, wrote, since=captured_at(item))
    if not ok:
        return False, reason
    write_ledger(vault, ident, wrote, today=today)
    return True, None


# --- failures -------------------------------------------------------------------------

def failures_path(vault):
    return os.path.join(vault, "inbox", f"garden-failed.{obsidian_common.host_id()}.md")


def failure_counts(vault):
    """{id: failed attempts on THIS host}. Another host's failures may be its own
    environment's, so they do not set an item aside here."""
    counts = {}
    try:
        with open(failures_path(vault), "r", encoding="utf-8") as fh:
            for line in fh:
                match = LEDGER_ID_RE.match(line)
                if match:
                    counts[match.group(1)] = counts.get(match.group(1), 0) + 1
    except FileNotFoundError:
        pass
    return counts


def set_aside_ids(vault):
    return {ident for ident, n in failure_counts(vault).items() if n >= MAX_FAILURES}


def record_failure(vault, ident):
    """Append one failed attempt and return the count. The reason stays in the
    run log: it holds processor output, which does not belong in a synced vault."""
    path = failures_path(vault)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")
    line = f"- {ident} | {today} | failed - see gardener.log\n"
    if not os.path.exists(path):
        line = ("# Gardener failures on this host\n\n"
                f"One line per failed attempt. {MAX_FAILURES} lines for one id set it aside: "
                "it is not run again. Delete its lines to retry.\n\n" + line)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(line)
    return failure_counts(vault).get(ident, 0)


# --- lock ----------------------------------------------------------------------------

def lock_path(vault):
    return os.path.join(vault, "inbox", ".garden.lock")


def take_lock(vault, now=None):
    now = now or time.time()
    path = lock_path(vault)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    body = json.dumps({"pid": os.getpid(), "host": obsidian_common.host_id(), "at": now})
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = now - os.path.getmtime(path)
            except OSError:
                continue
            if age > LOCK_STALE:
                os.remove(path)
                continue
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        return True
    return False


def release_lock(vault):
    try:
        os.remove(lock_path(vault))
    except OSError:
        pass


# --- processor -------------------------------------------------------------------------

PROMPT = """You are the obsidian-vault gardener, processing exactly ONE queued session.
Vault: {vault}
Queue item: {text}
Transcript: {transcript}

Follow the obsidian-vault:gardener agent's distillation rules and the vault's own
CLAUDE.md. Distil durable knowledge only; never invent a source, date or quote.
Always append a one-line digest for this session to today's daily note, so the
run leaves a written trace even when nothing else is worth keeping.
Every file this counts as YOUR work MUST carry this session's identity in its
frontmatter - at minimum the session page, with the literal line
`session_id: {ident}` in its frontmatter (quotes optional). A file that never
mentions {ident} in its frontmatter is not attributed to this item and will
never be acknowledged, however useful its content.
Do NOT edit anything under inbox/, and do NOT run git - the runner does both.
When done, print one line per file you created or modified, vault-relative:
{prefix} <path>
"""

# Every hook off for the processor's own session, by the documented mechanism:
# `--settings` JSON sits above user, project and local settings, and
# `disableAllHooks` there turns off user, project, local AND plugin hooks
# (managed hooks excepted). Without it, crew's SessionStart/Stop hooks ran
# inside the vault - one created `.crew/` there, the next session's
# platform-sync wrote a default `.crew/config.json` into it, a Stop hook
# injected a PM brief that replaced the processor's final GARDENER-WROTE lines
# and pushed another run past --max-turns - and this plugin's own capture hook
# queued each gardener session as new work.
HOOKS_OFF_SETTINGS = json.dumps({"disableAllHooks": True}, separators=(",", ":"))
# Set in the processor's environment whatever the processor is, so a hook that
# does run (a managed one, or a custom --processor) can recognise the
# gardener and stand down. `CREW_HOOKS=off` is for crew to honour; crew does
# not read it yet.
PROCESSOR_ENV = {"CREW_HOOKS": "off", "OBSIDIAN_VAULT_GARDENER": "1"}
# How much of each stream a failure reason and the run log keep.
STREAM_TAIL = 1500


def default_prompt(vault, item):
    return PROMPT.format(vault=vault, text=item["text"], ident=item["id"],
                         transcript=item.get("transcript"), prefix=WROTE_PREFIX)


def default_processor(vault, item):  # pylint: disable=unused-argument
    """argv only - the prompt goes on stdin (default_prompt). On Windows
    `claude` can resolve to claude.CMD, and cmd.exe ends a command line at the
    first newline: a prompt passed as an argument lost every line after its
    first, and every flag after it."""
    claude = shutil.which("claude") or "claude"
    argv = [claude, "-p",
            "--settings", HOOKS_OFF_SETTINGS,
            "--strict-mcp-config",
            "--model", PROCESSOR_MODEL,
            "--effort", PROCESSOR_EFFORT,
            "--permission-mode", "acceptEdits",
            "--tools", PROCESSOR_TOOLS,
            "--allowedTools", PROCESSOR_TOOLS,
            "--max-turns", "40"]
    if item.get("transcript") and item["transcript"] != "?":
        argv += ["--add-dir", os.path.dirname(item["transcript"])]
    return argv


def processor_argv(template, vault, item):
    if template is None:
        return default_processor(vault, item)
    return [part.replace("{item}", item["text"]).replace("{id}", item["id"])
            .replace("{vault}", vault).replace("{transcript}", item.get("transcript") or "")
            for part in template]


# What cmd.exe can act on in a batch launcher's command line. list2cmdline
# quotes only for whitespace, and no quoting stops %VAR% expansion.
CMD_META = frozenset('&|<>^%!()"\r\n')
BATCH_REFUSAL = ("a value for the .cmd/.bat processor's command line holds a character "
                 "cmd.exe would interpret (& | < > ^ % ! ( ) \") - not run")


def refused_for_batch(template, vault, item):
    """True when the processor is a batch file and a value taken from the item
    (or the vault path) on its command line holds a cmd.exe metacharacter."""
    argv = processor_argv(template, vault, item)
    if not argv[0].lower().endswith((".cmd", ".bat")):
        return False
    if template is None:
        values = argv[argv.index("--add-dir") + 1:] if "--add-dir" in argv else []
    else:
        values = [part for part, raw in zip(argv, template) if part != raw]
    return any(CMD_META.intersection(value) for value in values)


def processor_env():
    return dict(os.environ, **PROCESSOR_ENV)


def _tail(text):
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    text = (text or "").strip()
    return text if len(text) <= STREAM_TAIL else "..." + text[-STREAM_TAIL:]


def _streams(stdout, stderr):
    """Both streams, bounded, for a reason or a log line. `claude -p` prints its
    own errors (max turns, for one) on STDOUT, so stderr alone can be empty."""
    parts = []
    for name, text in (("stderr", stderr), ("stdout", stdout)):
        tail = _tail(text)
        parts.append(f"{name}: {tail}" if tail else f"{name}: (empty)")
    return " | ".join(parts)


# How much of a stream is ever kept in memory while the processor runs. Only
# the last STREAM_TAIL *characters* are ever shown, but a runaway processor
# can print far more than that before it is stopped, and buffering all of it
# (as subprocess.run's capture_output does) holds every byte until exit. This
# is bytes, not characters, and comfortably above STREAM_TAIL so trimming
# never lands mid multi-byte sequence in a way `_tail` would notice.
STREAM_CAP_BYTES = 64 * 1024


class _BoundedStreamReader:
    """Reads one pipe in a background thread, keeping only its last
    STREAM_CAP_BYTES. Memory use is bounded by the cap, not by how much the
    child prints - trimmed in chunks rather than on every read so the common
    case (well under the cap) costs one append per chunk."""

    def __init__(self, stream):
        self._buf = bytearray()
        self._thread = threading.Thread(target=self._run, args=(stream,), daemon=True)
        self._thread.start()

    def _run(self, stream):
        try:
            for chunk in iter(lambda: stream.read(65536), b""):
                self._buf.extend(chunk)
                if len(self._buf) > STREAM_CAP_BYTES * 2:
                    del self._buf[:-STREAM_CAP_BYTES]
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def join(self, timeout=None):
        self._thread.join(timeout)

    def text(self):
        return bytes(self._buf[-STREAM_CAP_BYTES:]).decode("utf-8", errors="replace")


def _kill_tree(proc):
    """Stop `proc` and everything it started. Killing only the child leaves a
    `.cmd` launcher's real process running. POSIX: the child leads its own
    session, so its process group is the tree. Returns None, or why the tree
    may still be running."""
    problem = None
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # pylint: disable=no-member
        except ProcessLookupError:
            pass
        except OSError as exc:
            problem = f"killpg failed: {exc}"
    else:
        taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                "System32", "taskkill.exe")
        try:
            code = subprocess.run([taskkill, "/T", "/F", "/PID", str(proc.pid)], check=False,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=15).returncode
            if code != 0:
                problem = f"taskkill exited {code}"
        except (OSError, subprocess.TimeoutExpired) as exc:
            problem = f"taskkill did not run: {exc}"
    proc.kill()
    return problem


@contextlib.contextmanager
def _stop_signals_raise():
    """The processor leads its own session on POSIX, so a SIGTERM or SIGHUP sent
    to the runner's group does not reach it. Turn them into an exception, which
    stops the tree. An ignored signal (nohup) stays ignored."""
    saved = {}
    if os.name == "posix" and threading.current_thread() is threading.main_thread():
        def _raise(signum, _frame):
            raise SystemExit(128 + signum)
        for sig in (signal.SIGTERM, signal.SIGHUP):  # pylint: disable=no-member
            if signal.getsignal(sig) == signal.SIG_DFL:
                saved[sig] = signal.signal(sig, _raise)
    try:
        yield
    finally:
        for sig, old in saved.items():
            signal.signal(sig, old)


def run_processor(argv, vault, timeout, prompt=None):
    """(ok, reported, detail). `reported` is what the processor SAID it wrote -
    a hint for the log only; the ack decision is made on a vault snapshot.

    stdout and stderr are read by background threads into bounded buffers
    (_BoundedStreamReader) rather than accumulated whole, the way
    subprocess.run's capture_output does - a processor that prints without
    bound must not be able to grow this process's memory without bound.
    """
    # stdin is a file, not a pipe: a child that never reads it cannot block us,
    # and with no prompt it is empty rather than the caller's own console.
    with tempfile.TemporaryFile() as stdin:
        stdin.write((prompt or "").encode("utf-8"))
        stdin.seek(0)
        try:
            proc = subprocess.Popen(argv, cwd=vault, stdin=stdin,  # pylint: disable=consider-using-with
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    env=processor_env(), start_new_session=os.name == "posix")
        except OSError as exc:
            return False, [], f"could not start: {exc}"
    out_reader = _BoundedStreamReader(proc.stdout)
    err_reader = _BoundedStreamReader(proc.stderr)
    try:
        with _stop_signals_raise():
            proc.wait(timeout=max(1, timeout))
    except (KeyboardInterrupt, SystemExit):
        _kill_tree(proc)
        raise
    except subprocess.TimeoutExpired:
        problem = _kill_tree(proc)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        out_reader.join(timeout=5)
        err_reader.join(timeout=5)
        left = f"its process tree may still be running ({problem}); " if problem else ""
        return False, [], (f"timed out after {int(timeout)}s; " + left
                           + _streams(out_reader.text(), err_reader.text()))
    out_reader.join(timeout=5)
    err_reader.join(timeout=5)
    stdout_text = out_reader.text()
    reported = []
    for line in stdout_text.splitlines():
        line = line.strip()
        if line.startswith(WROTE_PREFIX):
            rel = line[len(WROTE_PREFIX):].strip().strip("`")
            if rel and rel not in reported:
                reported.append(rel)
    if proc.returncode != 0:
        return False, reported, (f"processor exited {proc.returncode}; "
                                 + _streams(stdout_text, err_reader.text()))
    return True, reported, None


# What a CLI that predates --effort prints before doing anything, as the whole of
# run_processor's detail: exit 1, the option error as all of stderr (with the
# CLI's "Did you mean" line when it adds one) and nothing on stdout. The same
# words anywhere else in a failure are the program's output, not this error.
NO_EFFORT_ERROR = re.compile(
    r"processor exited 1; stderr: error: unknown option '--effort'"
    r"(?:\r?\n\(Did you mean [^\r\n]*\))? \| stdout: \(empty\)")


def rejects_effort(detail):
    return NO_EFFORT_ERROR.fullmatch(detail or "") is not None


def without_effort(argv):
    at = argv.index("--effort")
    return argv[:at] + argv[at + 2:]


# --- run -------------------------------------------------------------------------------

def log_path():
    return os.path.join(os.path.dirname(obsidian_common.config_path()), "gardener.log")


def _log(line):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = f"{stamp} {line}\n"
    try:
        os.makedirs(os.path.dirname(log_path()), exist_ok=True)
        with open(log_path(), "a", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    except OSError:
        pass
    print(line)


def designated_host():
    gardener = obsidian_common.read_config().get("gardener")
    return gardener.get("host") if isinstance(gardener, dict) else None


def _run_bounded(argv, timeout):
    """(returncode, stdout, stderr), or (None, "", reason) when it could not finish.

    git runs the repository's own hooks, and a hook can take any time at all.
    The child gets its own process group so a timeout stops the hook's
    children too, not just git; SIGTERM first, so git can remove its
    index.lock on the way out, then SIGKILL.
    """
    if timeout <= 0:
        return None, "", "the run's time budget was already spent"
    posix = os.name == "posix"
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE,  # pylint: disable=consider-using-with
                                stderr=subprocess.PIPE, text=True, start_new_session=posix)
    except OSError as exc:
        return None, "", f"could not start: {exc}"
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out or "", err or ""
    except subprocess.TimeoutExpired:
        for sig in ((signal.SIGTERM, signal.SIGKILL) if posix else (None,)):
            try:
                if posix:
                    os.killpg(proc.pid, sig)
                else:
                    proc.kill()
            except OSError:
                pass
            try:
                proc.communicate(timeout=5)
                break
            except subprocess.TimeoutExpired:
                continue
        return None, "", f"timed out after {int(timeout)}s (the run's time bound)"


def commit_owned(vault, paths, deadline=None, clock=time.monotonic):
    """git add + commit ONLY `paths`, inside the run's deadline. (ok, detail).

    No-op without a .git. Repository hooks are not skipped (no --no-verify);
    they are bounded - a hook still running at the deadline is stopped and the
    commit reported as not made.
    """
    if not os.path.isdir(os.path.join(vault, ".git")):
        return True, "no .git in the vault - nothing committed"
    if not paths:
        return True, "nothing written - nothing committed"
    if deadline is None:
        deadline = clock() + RUN_SECONDS

    rc, _, err = _run_bounded(["git", "-C", vault, "add", "--"] + paths, deadline - clock())
    if rc is None:
        return False, f"git add not completed: {err} - nothing committed"
    if rc != 0:
        return False, f"git add failed: {err.strip()}"
    rc, out, err = _run_bounded(["git", "-C", vault, "commit", "-q", "-m",
                                 f"gardener: {len(paths)} file(s)", "--"] + paths,
                                deadline - clock())
    if rc is None:
        return False, f"git commit not completed: {err} - files are staged, not committed"
    if rc != 0:
        return False, f"git commit failed: {(err or out).strip()}"
    return True, f"committed {len(paths)} path(s)"


def already_distilled(pending, index):
    """[(item, [session pages])] for pending items whose session page already exists."""
    return [(item, index[item["id"]]) for item in pending if item["id"] in index]


def _blames_item(detail, had_whole_run):
    """Whether a processor's failure counts toward setting the item aside. One
    that never started says nothing about the item, and neither does a timeout
    after earlier items used part of the run's budget."""
    if detail.startswith("could not start"):
        return False
    return had_whole_run or not detail.startswith("timed out")


def _limit_stop(detail, index):
    """Whether a failed item was only cut off by the run's own time limit: its
    processor timed out after earlier items used part of the run, or the budget
    was spent before it could start. The first item had the whole run, so its
    timeout, or a snapshot that alone spent the whole run, is a real failure."""
    return index > 0 and (detail.startswith("timed out")
                          or detail.startswith("the run's time budget was spent"))


def _process_item(vault, item, processor, clock, deadline, before_snapshot=None):
    """(acked, written, detail, snapshot_after, ran) for one item, decided on a
    before/after snapshot. `ran` is False when no verdict was reached about the
    processor's work, so the attempt is not counted.

    `before_snapshot` is the previous item's after-snapshot (or None for the
    first item in a batch): passing it lets `snapshot()` reuse a hash for
    every file whose mtime and size have not moved, instead of re-hashing up
    to MAX_SNAPSHOT_FILES files again for each item in the batch. Taking the
    snapshot itself counts against `deadline` like everything else - if it
    alone spends what is left, the processor for this item never starts, and
    the item is left for the next run rather than given a shortened timeout
    with no way to tell it apart from a shortened run.
    """
    before = snapshot(vault, previous=before_snapshot)
    if not before["complete"]:
        return False, [], before["detail"], before, False
    remaining = deadline - clock()
    if remaining <= 0:
        return False, [], ("the run's time budget was spent snapshotting the vault before "
                           "this item's processor could start"), before, False
    prompt = default_prompt(vault, item) if processor is None else None
    argv = processor_argv(processor, vault, item)
    ok, reported, detail = run_processor(argv, vault, remaining, prompt)
    if processor is None and not ok and rejects_effort(detail):
        remaining = deadline - clock()
        if remaining > 0:
            _log(f"note {item['id']}: this claude CLI rejects --effort; retrying once without it")
            ok, reported, detail = run_processor(without_effort(argv), vault, remaining, prompt)
    after = snapshot(vault, previous=before)
    if not after["complete"]:
        return False, [], after["detail"], after, False
    written = changed_files(before, after)
    unseen = [r for r in reported if r.replace("\\", "/") not in written]
    if unseen:
        _log(f"note {item['id']}: reported but not found changed: {', '.join(unseen)}")
    if not ok:
        if written:
            detail += f" (it changed {len(written)} file(s): {', '.join(written)})"
        return False, written, detail, after, True
    if not written:
        said = (f"; it reported {', '.join(reported)}, which is unchanged or absent"
                if reported else "; it reported nothing either")
        return False, [], ("no file in the vault was created or changed while it ran - "
                           "nothing proves the item was distilled" + said), after, True
    attributed = attributed_files(vault, written, item["id"])
    if not attributed:
        return False, [], (
            f"{len(written)} file(s) changed ({', '.join(written)}) but none carries this "
            f"item's identity ({item['id']!r} in frontmatter) - an unrelated vault change "
            "cannot acknowledge this item"), after, True
    write_ledger(vault, item["id"], written)
    return True, written, None, after, True


def _limit_line(stop):
    return (f"stopped on the run limit after {stop['after_seconds']}s; "
            f"{len(stop['left'])} item(s) left in the queue: {', '.join(stop['left'])}")


def garden_run(vault, max_items=MAX_ITEMS, processor=None, seconds=RUN_SECONDS,
               commit=False, clock=time.monotonic):
    """One bounded run. Returns a summary dict; never processes more than MAX_ITEMS.

    Before any processor starts, every pending item whose session page already
    exists is acknowledged instead of distilled again (`deduped`) - that costs
    no slot, since nothing runs for it.
    """
    max_items = max(0, min(int(max_items), MAX_ITEMS))
    began = clock()
    deadline = began + min(seconds, RUN_SECONDS)
    summary = {"acked": [], "deduped": [], "failed": [], "set_aside": [], "refused": [],
               "unresolved_here": [],
               "not_started": 0, "written": [], "commit": None}
    if not take_lock(vault):
        summary["locked"] = True
        return summary
    try:
        pending = read_queue(vault)
        done = set()
        for item, pages in already_distilled(pending, session_notes(vault)):
            write_ledger(vault, item["id"], pages, how="dedupe")
            summary["deduped"].append(item["id"])
            done.add(item["id"])
            _log(f"acked {item['id']} without re-distilling: session page exists "
                 f"({', '.join(pages)})")
        runnable = []
        aside = set_aside_ids(vault)
        for item in pending:
            if item["id"] in done:
                continue
            if item["id"] in aside:
                summary["set_aside"].append(item["id"])
                _log(f"set aside {item['id']}: failed {MAX_FAILURES} times, not run "
                     f"(delete its lines in {os.path.relpath(failures_path(vault), vault)} "
                     "to retry)")
            elif not transcript_readable(item):
                summary["unresolved_here"].append(item["id"])
            elif refused_for_batch(processor, vault, item):
                summary["refused"].append(item["id"])
                _log(f"left queued {item['id']}: {BATCH_REFUSAL}")
            else:
                runnable.append(item)
        # Items that already failed go last (stable), so a session too big for
        # one run cannot take the front of every run and starve the rest.
        counts = failure_counts(vault)
        runnable.sort(key=lambda i: counts.get(i["id"], 0))
        batch = runnable[:max_items]
        summary["not_started"] = len(runnable) - len(batch)
        limit_left = []
        carry_snapshot = None
        for index, item in enumerate(batch):
            remaining = deadline - clock()
            if remaining <= 0 or (index > 0 and remaining < MIN_START_SECONDS):
                rest = [i["id"] for i in batch[index:]]
                summary["not_started"] += len(rest)
                limit_left.extend(rest)
                if remaining > 0:
                    _log(f"not started: not enough time ({int(remaining)}s left, "
                         f"{MIN_START_SECONDS}s needed): {', '.join(rest)}")
                break
            ok, written, detail, carry_snapshot, ran = _process_item(
                vault, item, processor, clock, deadline, carry_snapshot)
            if ok:
                summary["acked"].append(item["id"])
                summary["written"].extend(w for w in written if w not in summary["written"])
                _log(f"acked {item['id']}: {', '.join(written)}")
            elif _limit_stop(detail, index):
                limit_left.append(item["id"])
                _log(f"left queued {item['id']}: the run limit stopped it: {detail}")
            else:
                summary["failed"].append({"id": item["id"], "reason": detail})
                _log(f"left queued {item['id']}: {detail}")
                if (ran and _blames_item(detail, index == 0)
                        and record_failure(vault, item["id"]) >= MAX_FAILURES):
                    summary["set_aside"].append(item["id"])
                    _log(f"set aside {item['id']} after {MAX_FAILURES} failures")
        if limit_left:
            summary["stopped_on_limit"] = {"after_seconds": int(clock() - began),
                                           "left": limit_left}
            _log(_limit_line(summary["stopped_on_limit"]))
        if commit and (summary["acked"] or summary["deduped"]):
            owned = summary["written"] + [os.path.relpath(ledger_path(vault), vault)]
            summary["commit"] = commit_owned(vault, owned, deadline, clock)
    finally:
        release_lock(vault)
    return summary


def _primary_or_fail():
    name, vault, problem = vault_setup.primary_vault()
    if not vault:
        print(problem or "no primary vault configured - run `adopt --role NAME=primary` first",
              file=sys.stderr)
    return name, vault


def cmd_queue(args, prober):  # pylint: disable=unused-argument
    _, vault = _primary_or_fail()
    if not vault:
        return EXIT_USAGE
    items = read_queue(vault)
    # Set-aside items are listed apart, so they never use up the --max the
    # gardener agent asks for.
    aside = set_aside_ids(vault)
    stuck = [i["id"] for i in items if i["id"] in aside]
    active = [i for i in items if i["id"] not in aside]
    shown = active[:args.max] if args.max else active
    if args.json:
        print(json.dumps({"vault": vault, "pending": len(items), "set_aside": stuck,
                          "items": shown}, indent=2))
    else:
        print(f"{len(items)} pending item(s) in {vault}")
        for ident in stuck:
            print(f"  {ident}   [set aside after {MAX_FAILURES} failures]")
        for item in shown:
            here = "" if transcript_readable(item) else "   [transcript not on this host]"
            print(f"  {item['id']}  {item['text'][:100]}{here}")
    return EXIT_OK


def cmd_ack(args, prober):  # pylint: disable=unused-argument
    _, vault = _primary_or_fail()
    if not vault:
        return EXIT_USAGE
    ok, reason = ack(vault, args.id, args.wrote or [])
    if not ok:
        print(f"not acknowledged, item stays queued: {reason}", file=sys.stderr)
        return EXIT_PROBLEMS
    print(f"acknowledged {args.id}")
    return EXIT_OK


def _host_ok(force):
    host = designated_host()
    here = obsidian_common.host_id()
    if force:
        return True
    if host is None:
        print("no gardener host designated (config gardener.host). Run "
              "`schedule --designate --apply` on the one host that should garden, "
              "or pass --force-host for an attended run.", file=sys.stderr)
        return False
    if host != here:
        print(f"this host is {here!r}; the designated gardener host is {host!r}. "
              "Nothing done.", file=sys.stderr)
        return False
    return True


def _print_summary(summary):
    if summary.get("locked"):
        print("another gardener run holds the lock - nothing done")
        return
    print(f"acked {len(summary['acked'])}, "
          f"acked without re-distilling {len(summary.get('deduped', []))}, "
          f"left queued {len(summary['failed'])}, "
          f"not started {summary['not_started']}, "
          f"set aside {len(summary.get('set_aside', []))}, "
          f"refused {len(summary.get('refused', []))}, "
          f"unresolved on this host {len(summary['unresolved_here'])}")
    if summary.get("stopped_on_limit"):
        print("  " + _limit_line(summary["stopped_on_limit"])
              + ("" if _distilled_something(summary) else "; nothing was distilled"))
    for fail in summary["failed"]:
        print(f"  left queued {fail['id']}: {fail['reason']}")
    for ident in summary.get("set_aside", []):
        print(f"  set aside {ident}: failed {MAX_FAILURES} times, not run again")
    for ident in summary.get("refused", []):
        print(f"  refused {ident}: {BATCH_REFUSAL}")
    if summary.get("commit"):
        print(f"  git: {summary['commit'][1]}")


def _distilled_something(summary):
    return bool(summary.get("acked") or summary.get("deduped"))


def _run_failed(summary):
    """Whether a run must exit non-zero: an item left unprocessed for a reason
    that will not clear by itself is not a success. Stopping on the run's own
    limit is one only when the run distilled nothing."""
    if any(summary.get(key) for key in ("locked", "failed", "set_aside", "refused")):
        return True
    return bool(summary.get("stopped_on_limit")) and not _distilled_something(summary)


def _processor_arg(raw):
    if raw is None:
        return None
    value = json.loads(raw)
    if not (isinstance(value, list) and value and all(isinstance(v, str) for v in value)):
        raise ValueError("--processor must be a JSON list of strings")
    return value


def cmd_garden_run(args, prober):  # pylint: disable=unused-argument
    if not _host_ok(args.force_host):
        return EXIT_PROBLEMS
    _, vault = _primary_or_fail()
    if not vault:
        return EXIT_USAGE
    try:
        processor = _processor_arg(args.processor)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE
    summary = garden_run(vault, args.max, processor, commit=args.commit)
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        _print_summary(summary)
    return EXIT_PROBLEMS if _run_failed(summary) else EXIT_OK


def cmd_drain(args, prober):  # pylint: disable=unused-argument
    _, vault = _primary_or_fail()
    if not vault:
        return EXIT_USAGE
    items = read_queue(vault)
    distilled = {item["id"] for item, _ in already_distilled(items, session_notes(vault))}
    aside = set_aside_ids(vault) - distilled
    stuck = sum(1 for i in items if i["id"] in aside)
    runnable = [i for i in items if transcript_readable(i) and i["id"] not in distilled | aside]
    batches_needed = -(-len(runnable) // MAX_ITEMS)
    print(f"backlog: {len(items)} pending, {len(runnable)} with a transcript readable here, "
          f"{len(distilled)} already distilled (session page exists), "
          f"{stuck} set aside after {MAX_FAILURES} failures, "
          f"{len(items) - len(runnable) - len(distilled) - stuck} unresolved on this host")
    print(f"at {MAX_ITEMS} per batch that is {batches_needed} batch(es); this run would "
          f"do {min(args.batches, batches_needed)}, each bounded to {MAX_ITEMS} items and "
          f"{RUN_SECONDS // 60} minutes")
    if distilled:
        print(f"  the {len(distilled)} already distilled are acknowledged without "
              "re-distilling at the start of the first batch (`reconcile` lists them)")
    for item in runnable[:MAX_ITEMS]:
        print(f"  first batch: {item['id']}  {item['text'][:80]}")
    if not args.apply:
        print("\nDry run - nothing processed. Re-run with --apply.")
        return EXIT_PROBLEMS if runnable or distilled or stuck else EXIT_OK
    if not _host_ok(args.force_host):
        return EXIT_PROBLEMS
    try:
        processor = _processor_arg(args.processor)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE
    failed = False
    for number in range(1, args.batches + 1):
        summary = garden_run(vault, MAX_ITEMS, processor, commit=args.commit)
        print(f"batch {number}:", end=" ")
        _print_summary(summary)
        failed = failed or _run_failed(summary)
        if not summary["acked"]:
            break
    return EXIT_PROBLEMS if failed else EXIT_OK


def cmd_reconcile(args, prober):  # pylint: disable=unused-argument
    """Acknowledge queued items whose session page already exists. Dry run by default.

    For items a processor distilled that were never acknowledged - the runner
    checked a path the note no longer had, or the processor's final output lost
    its GARDENER-WROTE lines. The dry run reads and prints, and writes nothing.
    """
    _, vault = _primary_or_fail()
    if not vault:
        return EXIT_USAGE
    items = read_queue(vault)
    found = already_distilled(items, session_notes(vault))
    print(f"reconcile: {len(items)} pending in {vault}; {len(found)} already have a "
          f"session page in {SESSIONS_DIR}/")
    for item, pages in found:
        verb = "acking" if args.apply else "would ack"
        print(f"  {verb} {item['id']}  <- {', '.join(pages)}")
    if not found:
        print("Nothing to reconcile.")
        return EXIT_OK
    if not args.apply:
        print("\nDry run - nothing written. Re-run with --apply to append these to "
              f"{os.path.relpath(ledger_path(vault), vault)}.")
        return EXIT_PROBLEMS
    if not take_lock(vault):
        print("another gardener run holds the lock - nothing written", file=sys.stderr)
        return EXIT_PROBLEMS
    try:
        still = {i["id"] for i in read_queue(vault)}
        for item, pages in found:
            if item["id"] in still:
                write_ledger(vault, item["id"], pages, how="reconcile")
                _log(f"acked {item['id']} by reconcile: {', '.join(pages)}")
    finally:
        release_lock(vault)
    return EXIT_OK


# --- schedule ---------------------------------------------------------------------------

def run_command(python, script):
    return [python, script, "garden-run"]


def scheduler_path():
    """A PATH for the unit that can find `claude`.

    cron runs with PATH=/usr/bin:/bin and a systemd user unit with the
    manager's PATH; neither usually includes ~/.local/bin, where `claude`
    lives, so the processor would fail to start on every item and the whole
    queue would stay queued, nightly, with only the log saying why.
    """
    found = shutil.which("claude")
    base = "/usr/local/bin:/usr/bin:/bin"
    return f"{os.path.dirname(found)}:{base}" if found else base


def systemd_quote(value):
    """One systemd unit-file word: double-quoted, with `\\` `"` escaped, `$`
    doubled (no variable expansion) and `%` doubled (no specifier expansion)."""
    value = value.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + value.replace("$", "$$").replace("%", "%%") + '"'


def ps_quote(value):
    """A PowerShell single-quoted literal: nothing inside is expanded; `'` doubles."""
    return "'" + value.replace("'", "''") + "'"


def unit_text(os_name, python, script, hhmm, log, path_env=None):
    """The unit, and the commands to install/verify/remove it, for one OS.

    Every path is quoted for the shell that will read it - shlex for cron's
    /bin/sh, systemd's own rules for a unit file, PowerShell literals (and
    Windows argv quoting inside -Argument) for Task Scheduler - so a path
    holding a quote, a space, `$(...)` or a backtick is passed through as
    text and never executed, neither at install time nor when the unit runs.
    """
    hour, minute = (int(x) for x in hhmm.split(":"))
    argv = run_command(python, script)
    path_env = path_env or scheduler_path()
    if os_name == "cron":
        command = (f"PATH={shlex.quote(path_env)} {shlex.join(argv)} "
                   f">> {shlex.quote(log)} 2>&1")
        # cron turns an unescaped % into a newline before the shell sees it.
        line = f"{minute} {hour} * * * " + command.replace("%", "\\%")
        return {"files": {}, "line": line,
                "install": [f"( crontab -l 2>/dev/null | grep -v 'vault_ops.py.*garden-run'; "
                            f"printf '%s\\n' {shlex.quote(line)} ) | crontab -"],
                "verify": ["crontab -l | grep garden-run", f"tail -n 20 {shlex.quote(log)}"],
                "remove": ["crontab -l | grep -v 'vault_ops.py.*garden-run' | crontab -"]}
    if os_name == "systemd":
        exec_start = " ".join(systemd_quote(a) for a in argv)
        service = ("[Unit]\nDescription=obsidian-vault gardener (bounded: 5 items / 10 min)\n\n"
                   f"[Service]\nType=oneshot\nEnvironment={systemd_quote('PATH=' + path_env)}\n"
                   f"ExecStart={exec_start}\n"
                   f"TimeoutStartSec={RUN_SECONDS + 120}\n")
        timer = ("[Unit]\nDescription=Daily obsidian-vault gardener\n\n"
                 f"[Timer]\nOnCalendar=*-*-* {hour:02d}:{minute:02d}:00\nPersistent=true\n\n"
                 "[Install]\nWantedBy=timers.target\n")
        unit_dir = "~/.config/systemd/user"
        return {"files": {f"{unit_dir}/obsidian-gardener.service": service,
                          f"{unit_dir}/obsidian-gardener.timer": timer},
                "install": ["systemctl --user daemon-reload",
                            "systemctl --user enable --now obsidian-gardener.timer"],
                "verify": ["systemctl --user list-timers obsidian-gardener.timer",
                           "journalctl --user -u obsidian-gardener.service -n 50"],
                "remove": ["systemctl --user disable --now obsidian-gardener.timer"]}
    exe, rest = argv[0], argv[1:]
    arg_text = subprocess.list2cmdline(rest)
    return {"files": {},
            "install": [
                f"$action = New-ScheduledTaskAction -Execute {ps_quote(exe)} "
                f"-Argument {ps_quote(arg_text)}",
                f"$trigger = New-ScheduledTaskTrigger -Daily -At '{hour:02d}:{minute:02d}'",
                "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable "
                f"-ExecutionTimeLimit (New-TimeSpan -Minutes {RUN_SECONDS // 60 + 5})",
                "Register-ScheduledTask -TaskName 'Obsidian Gardener' -Action $action "
                "-Trigger $trigger -Settings $settings"],
            "verify": ["Get-ScheduledTask 'Obsidian Gardener' | Get-ScheduledTaskInfo",
                       f"Get-Content -Tail 20 {ps_quote(log)}"],
            "remove": ["Unregister-ScheduledTask -TaskName 'Obsidian Gardener' -Confirm:$false"]}


def cmd_schedule(args, prober):  # pylint: disable=unused-argument
    if not re.match(r"^\d{1,2}:\d{2}$", args.time) or int(args.time.split(":")[0]) > 23 \
            or int(args.time.split(":")[1]) > 59:
        print("--time is HH:MM, 24-hour", file=sys.stderr)
        return EXIT_USAGE
    python = args.python or sys.executable
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vault_ops.py")
    unit = unit_text(args.os, python, script, args.time, log_path())
    here = obsidian_common.host_id()
    current = designated_host()
    print(f"Gardener schedule for {args.os}, daily at {args.time}, on host {here!r}.")
    print("NOTHING below is installed by this command. Run it yourself, once, on the "
          "designated host.\n")
    for path, text in unit.get("files", {}).items():
        print(f"--- write {path} ---\n{text}")
    if unit.get("line"):
        print(f"--- crontab line ---\n{unit['line']}\n")
    print("--- install ---")
    for cmd in unit["install"]:
        print(cmd)
    print("\n--- verify ---")
    for cmd in unit["verify"]:
        print(cmd)
    print("\n--- remove ---")
    for cmd in unit["remove"]:
        print(cmd)
    print(f"\nThe script path embeds the plugin version ({script}); re-run `schedule` "
          "after a plugin update.")
    if args.designate:
        if current == here:
            print(f"\ngardener.host is already {here!r}. Nothing to change.")
            return EXIT_OK
        print(f"\nPlanned config change: gardener.host {current!r} -> {here!r}")
        if not args.apply:
            print("Dry run. Re-run with --designate --apply to write it.")
            return EXIT_PROBLEMS
        config = obsidian_common.read_config()
        gardener = config.get("gardener") if isinstance(config.get("gardener"), dict) else {}
        gardener = dict(gardener, host=here)
        config["gardener"] = gardener
        obsidian_common.write_config(config)
        print(f"wrote gardener.host = {here!r}")
    elif current != here:
        print(f"\nThis host is not the designated gardener host (gardener.host = {current!r}); "
              "garden-run will refuse here until you pass --designate --apply.")
    return EXIT_OK


def add_parsers(sub):
    s = sub.add_parser("queue", help="pending gardener items across every host's queue")
    s.add_argument("--max", type=int)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_queue)

    s = sub.add_parser("ack", help="acknowledge one item, only once its written notes exist")
    s.add_argument("--id", required=True)
    s.add_argument("--wrote", action="append", metavar="PATH",
                   help="vault-relative path written for this item (repeatable, required)")
    s.set_defaults(func=cmd_ack)

    for name, helptext in (("garden-run", "one bounded gardener run: <=5 items, <=10 minutes"),
                           ("drain", "work the backlog in bounded batches (dry run first)")):
        s = sub.add_parser(name, help=helptext)
        if name == "garden-run":
            s.add_argument("--max", type=int, default=MAX_ITEMS)
            s.add_argument("--json", action="store_true")
            s.set_defaults(func=cmd_garden_run)
        else:
            s.add_argument("--batches", type=int, default=1)
            s.add_argument("--apply", action="store_true")
            s.set_defaults(func=cmd_drain)
        s.add_argument("--processor", help="JSON argv list run per item instead of `claude -p`;"
                                           " {item} {id} {vault} {transcript} are substituted")
        s.add_argument("--commit", action="store_true",
                       help="commit only the files this run wrote, plus its ack ledger")
        s.add_argument("--force-host", action="store_true",
                       help="run even on a host that is not gardener.host (attended use)")

    s = sub.add_parser("reconcile", help="acknowledge queued items whose session page already "
                                         "exists (dry run until --apply)")
    s.add_argument("--apply", action="store_true")
    s.set_defaults(func=cmd_reconcile)

    s = sub.add_parser("schedule", help="print (never install) a daily gardener unit")
    s.add_argument("--os", required=True, choices=("cron", "systemd", "windows"))
    s.add_argument("--time", default="02:23")
    s.add_argument("--python", help="interpreter to put in the unit (default: this one)")
    s.add_argument("--designate", action="store_true",
                   help="also make THIS host the one gardener host (config gardener.host)")
    s.add_argument("--apply", action="store_true")
    s.set_defaults(func=cmd_schedule)
