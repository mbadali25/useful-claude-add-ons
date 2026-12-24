"""The one file layer under crew's config writers, delete and restore (T-0075).

Both config writers (`crew_config.write_global_config`,
`crew_config.write_repo_config`) and the menu's repo-config delete and restore
(`crew_config_menu.py`) stand on the constructions here, so each exists once:

  * `Lock` -- an `O_CREAT | O_EXCL` lock file beside the config, the
    `review_ledger._Lock` construction (portable: no `fcntl`, no `msvcrt`).
    It serialises crew's own writers against each other. A foreign writer (a
    hand edit, an editor's save) is not serialised by it.
  * `read_strict` -- the four-case read (absent, unparsable, empty or
    non-object, ok), never the `{}` collapse `crew_state.load_config` makes.
  * `restorable` -- the ONE predicate delete and restore share: a file delete
    backs up is a file restore takes back, by construction.
  * `read_restorable` -- `read_strict` on a REGULAR file only (never a
    symlink, FIFO or directory), the one read delete and restore share.
  * `digest` / `state_digest` -- sha256 of the bytes, what a compare-and-swap
    compares; `state_digest` names an absent file `ABSENT`, so a first write
    can be compared against absence too.
  * `replace_text` / `replace_bytes` -- sibling, fsync, `os.replace`, so an
    interrupted write leaves the original intact; `replace_text` keeps the
    file's CRLF and UTF-8 BOM.
  * `update_json` -- read, compare, merge and replace inside the lock, so two
    writers never merge against stale snapshots.
  * `move_aside` / `move_no_clobber` -- the backup IS the original inode,
    moved without ever replacing an existing destination and without ever
    removing a file that replaced the source mid-move (review round 3).
  * `create_bytes` -- a new file, atomically, refusing an existing one.
  * `repeated_key` -- whether the bytes repeat a key in ANY object, by the
    run-approval reader's own rule (CLDDEV-171 review 3).

Its crew imports (`_promote_match`, `crew_common`, `crew_runapproval`) import
neither `crew_config` nor `crew_config_menu` when loaded, so both can import
it. `crew_runapproval` is harness (scripts/check-tooling-pr.py): it is imported
only for its duplicate-key rule, the reader's own, and never edited from here.
"""
import copy
import hashlib
import json
import math
import os
import re
import secrets
import stat
import time

import _promote_match
import crew_common
import crew_runapproval

# How long `Lock` waits for another crew writer before refusing. A module
# attribute read at acquire time, so a test can shorten it.
LOCK_WAIT_SECONDS = 3.0

_BOM = b"\xef\xbb\xbf"

# The expected-digest token for "the file does not exist". A digest is 64
# lowercase hex, so the two cannot collide. Printed by every dry run whose
# file is absent, and accepted by every `--expect*` flag.
ABSENT = "absent"


class Unreadable(Exception):
    """The file is absent, unparsable, empty or not a JSON object.

    `kind` is one of `absent`, `unparsable`, `empty`, `notobject`, or
    (`read_strict(for_write=True)` only) `duplicate`."""

    def __init__(self, message, kind):
        super().__init__(message)
        self.kind = kind


class Busy(Exception):
    """Another crew writer holds the lock past the wait."""


class Conflict(Exception):
    """The file changed since the caller read it (its digest differs)."""


class Displaced(OSError):
    """A move found a foreign file at its source. `parked` is a name that
    holds it, KEPT: crew never removes it, since it may be that file's last
    name (review round 4). The message says whether the file is also back at
    the source."""

    def __init__(self, message, parked):
        super().__init__(message)
        self.parked = parked


def os_error_text(exc):
    """`str(exc)` for an OSError, with its paths as written rather than repr()'d.

    `str(OSError)` quotes the filename with repr(), which doubles every
    backslash in a Windows path, so a refusal would name a path the user
    cannot paste and a test cannot find."""
    if not isinstance(exc, OSError) or exc.filename is None:
        return str(exc)
    code = getattr(exc, "winerror", None)
    tag = f"[WinError {code}] " if code else (f"[Errno {exc.errno}] " if exc.errno else "")
    text = f"{tag}{exc.strerror or type(exc).__name__}: {exc.filename}"
    return text + (f" -> {exc.filename2}" if exc.filename2 is not None else "")


def _holder(lock_path):
    try:
        with open(lock_path, "rb") as handle:
            return handle.read(32).decode("ascii", "replace").strip() or "unknown"
    except OSError:
        return "unknown"


# How long `Lock` keeps retrying a create that is denied while no lock file
# is there to explain it: long enough to cover a delete-pending name vanishing
# between the create and the `stat`, short enough that an unwritable folder
# fails at once rather than after the whole wait.
_DENIED_GRACE = 0.25


# What `stat` says about a lock file whose create was denied.
_ABSENT, _PRESENT, _UNKNOWN, _NOT_A_LOCK = "absent", "present", "unknown", "not-a-lock"


def _lock_state(lock_path):
    """`_ABSENT`, `_PRESENT`, `_UNKNOWN` or `_NOT_A_LOCK` for `lock_path`.

    A `stat` denied access is `_UNKNOWN` (a delete-pending file can deny it,
    and so can a folder without search permission): it waits, but never
    counts as a lock seen held. Any other `stat` error (NotADirectoryError,
    ELOOP, ...) is `_NOT_A_LOCK`: nothing to wait for."""
    try:
        os.stat(lock_path)
    except FileNotFoundError:
        return _ABSENT
    except PermissionError:
        return _UNKNOWN
    except OSError:
        return _NOT_A_LOCK
    return _PRESENT


class Lock:
    """`<path>.lock`, created with `O_CREAT | O_EXCL`, the PID written inside.

    Waits `wait` seconds (default `LOCK_WAIT_SECONDS`) for a holder to finish,
    then raises `Busy` naming the lock file and the PID in it. A process that
    died holding it leaves the file; the message says to remove it by hand,
    the same rule as the review ledger's lock. A failed PID write never leaves
    one behind: the file is removed before the error is raised.
    """

    def __init__(self, path, wait=None):
        self.path = path + ".lock"
        self.wait = wait

    def _busy(self, wait, deleting=False):
        held = (f"{self.path} is held, or still being deleted by another "
                f"process (holder pid {_holder(self.path)})" if deleting
                else f"{self.path} is held by pid {_holder(self.path)}")
        return Busy(
            f"{held} (waited {wait:.1f}s); another crew command is "
            "writing this config. If no crew command is running, "
            "a process died holding it -- remove that file by "
            "hand")

    def __enter__(self):
        wait = LOCK_WAIT_SECONDS if self.wait is None else self.wait
        deadline = time.monotonic() + wait
        absent_since = None
        seen_held = False
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError as exc:
                if time.monotonic() >= deadline:
                    raise self._busy(wait) from exc
                time.sleep(0.02)
                continue
            except PermissionError as exc:
                # Windows: the previous holder's `os.remove` leaves the name
                # DELETE PENDING while any handle to it is still open (its
                # own, a scanner's, an indexer's), and creating that name
                # answers ERROR_ACCESS_DENIED, not ERROR_FILE_EXISTS. That
                # is a held lock, not a refusal: eight concurrent mints lost
                # one to it on the Windows runner. So a denied create waits
                # while the lock file is there or `stat` cannot tell. Only a
                # lock file SEEN present makes the deadline `Busy`; a wait
                # that never saw one ends in the PermissionError it got,
                # never in a "held by" with a remove-it-by-hand remedy. With
                # the file confirmed absent the denial is the real error
                # (an unwritable folder) once `_DENIED_GRACE` has passed.
                now = time.monotonic()
                state = _lock_state(self.path)
                if state == _NOT_A_LOCK:
                    raise
                if state == _ABSENT:
                    absent_since = now if absent_since is None else absent_since
                    if now - absent_since >= _DENIED_GRACE:
                        raise
                else:
                    absent_since = None
                    seen_held = seen_held or state == _PRESENT
                if now >= deadline:
                    if not seen_held:
                        raise
                    raise self._busy(wait, deleting=True) from exc
                time.sleep(0.02)
                continue
            try:
                os.write(fd, str(os.getpid()).encode("ascii"))
            except BaseException:
                os.close(fd)
                try:
                    os.remove(self.path)
                except OSError:
                    pass
                raise
            os.close(fd)
            return self

    def __exit__(self, *exc):
        try:
            os.remove(self.path)
        except OSError:
            pass


def _parse(data, allow_empty=False):
    """`(parsed, None, None)` or `(None, problem, kind)` for `data`."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return None, f"is not UTF-8 ({exc})", "unparsable"
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        return None, f"does not parse as JSON ({exc})", "unparsable"
    if not isinstance(parsed, dict):
        return None, (f"holds a JSON {type(parsed).__name__}, not an object"
                      ), "notobject"
    if not parsed and not allow_empty:
        return None, "is an empty object {}", "empty"
    return parsed, None, None


def restorable(data):
    """None when `data` is a config a restore may put back (a non-empty JSON
    object, UTF-8 with or without a BOM, any line ending); else why not.

    Delete refuses what this refuses, and restore accepts what this accepts,
    so every backup delete makes is one restore takes back."""
    _parsed, problem, _kind = _parse(data)
    return problem


def read_regular_bytes(path):
    """The bytes of `path` when it is a REGULAR file (symlinks followed), else
    OSError; a missing file raises FileNotFoundError. Never blocks: a plain
    `open` of a FIFO with no writer waits for ever, so a FIFO at a config path
    hung `crew_config --explain` through crew_mode (CLDDEV-39 CI). The open is
    non-blocking and the type is judged on the descriptor
    (`crew_common._open_regular`), so nothing swapped in is read."""
    with open(path, "rb", opener=crew_common._open_regular) as handle:  # pylint: disable=protected-access
        return handle.read()


def read_strict(path, allow_empty=False, for_write=False, regular=False):
    """`(parsed, raw_bytes)`, or raise `Unreadable` with its `kind`.

    `allow_empty` admits `{}` (the machine-global file may legitimately be
    one); the repo file never passes it. `for_write` also refuses a file a
    rewrite would change the meaning of (`tier_map_duplicates`, kind
    `duplicate`): the writers pass it, the diagnostic readers do not.
    `regular` reads through `read_regular_bytes`, so a FIFO, device or
    directory is `unparsable` at once instead of blocking the reader."""
    try:
        if regular:
            raw = read_regular_bytes(path)
        else:
            with open(path, "rb") as handle:
                raw = handle.read()
    except FileNotFoundError as exc:
        raise Unreadable(f"no {path}", "absent") from exc
    except OSError as exc:
        raise Unreadable(f"{path} cannot be read ({exc})", "unparsable") from exc
    parsed, problem, kind = _parse(raw, allow_empty)
    if problem:
        raise Unreadable(f"{path} {problem}", kind)
    if for_write:
        why = tier_map_duplicates(raw.decode("utf-8-sig"))
        if why:
            raise Unreadable(f"{path} {why}", "duplicate")
    return parsed, raw


class _Repeats(dict):
    """A JSON object that remembers which keys it saw more than once."""

    __slots__ = ("repeats",)

    def __init__(self):
        super().__init__()
        self.repeats = []


def _repeats_hook(pairs):
    obj = _Repeats()
    for key, value in pairs:
        if key in obj:
            obj.repeats.append(key)
        else:
            obj[key] = value
    return obj


def tier_map_duplicates(text):
    """Why a rewrite of this config would erase a tier conflict, or None.

    `json.loads` keeps one value of an exactly repeated key, so a writer that
    parses and re-serialises the file would silently turn a `conflicting`
    tier (crew_tiers, R-05) into whichever value survived (review round 3).
    The keys crew_tiers consults are the top-level `tiers`, the targets in
    its map and the fields of each entry; an exact repeat of any of them is
    reported. Case twins are distinct keys, survive a rewrite, and are not
    reported here. Unparsable text is None: `_parse` reports that.

    The answer is always ONE physical line (`crew_common.one_line`): the keys
    it names come from a file a repo wrote, and SessionStart prints the answer
    (`crew_platform.main`), so a newline in a key would otherwise add a line
    that reads as the hook's own (review round 6)."""
    why = _tier_map_duplicates(text)
    return None if why is None else crew_common.one_line(why)


def _tier_map_duplicates(text):
    """`tier_map_duplicates` before its answer is made one line."""
    try:
        top = json.loads(text, object_pairs_hook=_repeats_hook)
    except (ValueError, RecursionError):
        return None
    if not isinstance(top, _Repeats):
        return None
    # Any spelling crew_tiers folds onto `tiers` (`Tiers`, `TIERS`): it reads a
    # repeat of one as `conflicting` for every target, and a rewrite that kept
    # one copy would leave a file it reads as having no conflict (round 4).
    folded = _promote_match.fold("tiers")
    again = sorted({key for key in top.repeats if _promote_match.fold(key) == folded})
    if again:
        return (f"holds the key `{again[0]}` more than once; a rewrite would keep only "
                "one of them. Fix it by hand")
    tiers = top.get("tiers")
    if not isinstance(tiers, _Repeats):
        return None
    if tiers.repeats:
        return (f"repeats the tier target(s) {', '.join(sorted(set(tiers.repeats)))}; "
                "a rewrite would keep only one value and erase the conflict. Fix it by hand")
    for target, entry in tiers.items():
        if isinstance(entry, _Repeats) and entry.repeats:
            return (f"repeats {', '.join(sorted(set(entry.repeats)))} in the tier entry "
                    f"{target}; a rewrite would keep only one value. Fix it by hand")
    return None


class _ReaderRepeat(Exception):
    """The run-approval reader's duplicate-key error, re-raised by
    `_reader_rule` as its own type, so `repeated_key` never mistakes another
    `ValueError` json raises (the int-digit limit, say) for a repeated key."""


def _reader_rule(pairs):
    """`crew_runapproval._no_duplicate_keys`, the hook the reader parses the
    machine file with: the reader's own rule, called rather than copied. It
    raises a plain `ValueError`, re-raised here as `_ReaderRepeat`."""
    try:
        return crew_runapproval._no_duplicate_keys(pairs)  # pylint: disable=protected-access
    except ValueError as exc:
        raise _ReaderRepeat(str(exc)) from exc


def repeated_key(raw):
    """`duplicate key 'x'` when the bytes `raw` repeat a key in ANY object,
    else None (CLDDEV-171 review 3). Unparsable bytes are None: `_parse`
    reports those.

    The rule is `crew_runapproval`'s own (`_no_duplicate_keys`, the hook
    `crew_runapproval.settings` reads the machine file with), reused rather
    than copied so the two cannot drift. That reader reads a file that
    repeats a key as "off". `json.loads` keeps one value of a repeated key,
    so a writer that parses such a file and writes it back hands the reader a
    clean file it reads as ON: the owner's switch turned on by a crew writer.
    The machine writers refuse such a file, and `--rebuild`/`--restore` carry
    no `approvals.run` block out of one."""
    try:
        json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_reader_rule)
    except _ReaderRepeat as exc:  # the reader's rule, and only it
        return str(exc)
    except (ValueError, RecursionError):  # UnicodeDecodeError and JSONDecodeError too
        return None
    return None


def read_restorable(path):
    """`(parsed, raw_bytes)` of a REGULAR file holding a restorable config,
    or `Unreadable` (`absent`, `notregular`, or `restorable`'s kinds).

    The one read delete and restore share, so a file delete moves aside is a
    file restore takes back: a symlink is refused here rather than moved
    into a backup restore's location rule then rejects (review round 3), and
    a FIFO is refused before anything blocks reading it. Opened with
    `O_NOFOLLOW` and judged by `fstat`, so a swap between the check and the
    read cannot hand it another file's bytes."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(
        os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        if os.path.islink(path):
            raise OSError(f"{path} is a symlink")
        fd = os.open(path, flags)
    except FileNotFoundError as exc:
        raise Unreadable(f"no {path}", "absent") from exc
    except OSError as exc:
        raise Unreadable(f"{path} is not a regular file ({exc})",
                         "notregular") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Unreadable(f"{path} is not a regular file", "notregular")
        chunks = []
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    parsed, problem, kind = _parse(raw)
    if problem:
        raise Unreadable(f"{path} {problem}", kind)
    return parsed, raw


def digest(data):
    """sha256 hex of `data` (bytes)."""
    return hashlib.sha256(data).hexdigest()


def state_digest(raw):
    """`digest(raw)`, or `ABSENT` when `raw` is None (no file)."""
    return ABSENT if raw is None else digest(raw)


def is_expectation(value):
    """True for a value an `--expect*` flag may carry: 64 lowercase hex or
    `ABSENT`."""
    return value == ABSENT or (isinstance(value, str) and len(value) == 64
                               and all(c in "0123456789abcdef" for c in value))


def read_tolerant(path):
    """`(parsed, state_digest)` from ONE read, never raising: `path` parsed
    the way `crew_config.read_global_config` parses it (absent, broken or not
    an object is `{}`), and the digest that binds a plan to those bytes."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return {}, ABSENT
    except OSError:
        raw = b""
    try:
        parsed = json.loads(raw.decode("utf-8-sig", errors="replace"))
    except ValueError:
        parsed = {}
    return (parsed if isinstance(parsed, dict) else {}), digest(raw)


def machine_lock(path, wait=None):
    """`Lock(path)` on the machine-global file, creating its directory first
    (never the file): the lock is always taken, so a machine write cannot
    slip between a repo write's or a delete's read of it and their own write
    (review round 4). Take it before the repo lock -- crew's one order."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    return Lock(path, wait)


_DOTTED_RE = re.compile(r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$")


def is_dotted(path):
    """True for a dotted config path (`a.b.c`): no empty segment."""
    return isinstance(path, str) and bool(_DOTTED_RE.match(path))


def expectation_problem(flag, value):
    """Why `value` cannot be an `--expect*` flag's value, or None."""
    if value is None or is_expectation(value):
        return None
    return (f"{flag} must be a sha256 digest (64 lowercase hex) or "
            f"`{ABSENT}`, not {value!r}")


def parse_assignments(items):
    """`({PATH: value}, None)` from `PATH=JSON` strings, or `(None, why)`."""
    updates = {}
    for item in items:
        if "=" not in item:
            return None, f"--set expects PATH=JSON, got: {item}"
        key, raw = item.split("=", 1)
        key = key.strip()
        if not is_dotted(key):
            return None, f"--set: {key!r} is not a dotted path (a.b.c)"
        try:
            updates[key] = json.loads(raw, parse_constant=_not_json_constant,
                                      parse_float=_finite_float,
                                      object_pairs_hook=_no_repeated_keys)
        except ValueError as exc:
            if isinstance(exc, _NonFinite):
                return None, f"--set {key}: {exc}; JSON has no NaN or Infinity"
            if isinstance(exc, _Repeated):
                return None, f"--set {key}: {exc}"
            return None, (f"--set {key}: {raw!r} is not JSON; a string needs "
                          f"its quotes ({key}='\"{raw}\"')")
        except RecursionError:
            return None, f"--set {key}: the value is nested too deeply to read"
    return updates, None


class _NonFinite(ValueError):
    """A `--set` value holding NaN, Infinity or a float that overflows to it."""


class _Repeated(ValueError):
    """A `--set` value repeating a key in one object."""


def _no_repeated_keys(pairs):
    # `json.loads` would keep one value of a repeated key and drop the other,
    # so `--set tiers={"host:a": .., "host:a": ..}` would write a tier the
    # operator never chose instead of the conflict crew_tiers reports
    # (review round 3). Refuse it: the operator says which one they mean.
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise _Repeated(f"the value repeats the key {key!r}; JSON keeps only "
                            "one of them, so say which one you mean")
        obj[key] = value
    return obj


def _not_json_constant(name):
    # `json.loads` accepts NaN/Infinity by default and `json.dumps` writes them
    # back, which no strict reader (`crew_tiers` among them) accepts: one write
    # would turn the whole file unreadable.
    raise _NonFinite(f"{name} is not JSON")


def _finite_float(text):
    value = float(text)
    if math.isnan(value) or math.isinf(value):
        raise _NonFinite(f"{text} is not a finite number")
    return value


def _fsync_dir(path):
    if os.name == "nt":
        return
    try:
        fd = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def replace_bytes(path, data):
    """Write `data` to a PID-suffixed sibling, fsync it, `os.replace` it over
    `path`, then fsync the directory. The sibling is removed on any failure,
    so an interrupted write leaves the original intact."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass                # a stray temp is the lesser problem
        raise
    _fsync_dir(path)


def replace_text(path, text, raw_before):
    """`text` (LF line endings) written atomically, keeping `raw_before`'s
    CRLF and UTF-8 BOM, as platform-sync keeps them."""
    raw_before = raw_before or b""
    if b"\r\n" in raw_before:
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    data = text.encode("utf-8")
    if raw_before.startswith(_BOM):
        data = _BOM + data
    replace_bytes(path, data)


def update_json(path, mutate, *, expect=None, create=False, wait=None, after=None,
                check_raw=None):
    """Read, compare, merge and replace `path` inside its `Lock`.

    `mutate(parsed_copy)` returns the object to write, or None to write
    nothing. `expect` is the digest of the bytes the caller planned against;
    when the file's current `state_digest` differs, `Conflict` is raised and
    nothing is written -- a changed file is refused, never merged over.
    `expect=ABSENT` plans against a file that does not exist, so a first
    write refuses a file created since (review round 3). Without
    `expect` the merge is onto the bytes read under the lock. `create` lets
    an absent file be written from `{}` (the machine file's first write) and
    admits a `{}` file; the repo file never passes it.

    `after(path)`, when given, runs still inside the lock once the write is
    done (or skipped because `mutate` returned None), so it sees the file as
    this call left it (crew 1.3.125: `guards.git.allow`'s file binding).

    `check_raw(raw)`, when given, runs under the lock on the exact bytes
    `parsed` came from (None for an absent file), after the digest compare
    and before `mutate`; whatever it raises refuses the write with nothing
    written (CLDDEV-171 review 4: the repeated-key refusal).

    Returns `(result, raw_before)`, `result` being what `mutate` returned.
    Raises `Unreadable`, `Busy`, `Conflict`, or the OS error of the write.
    """
    parent = os.path.dirname(os.path.abspath(path))
    if create:
        os.makedirs(parent, exist_ok=True)
    elif not os.path.isdir(parent):
        raise Unreadable(f"no {path}", "absent")
    with Lock(path, wait):
        try:
            parsed, raw = read_strict(path, allow_empty=create, for_write=True)
        except Unreadable as exc:
            if not (create and exc.kind == "absent"):
                raise
            parsed, raw = {}, None
        current = state_digest(raw)
        if expect is not None and expect != current:
            raise Conflict(
                f"{path} changed since it was read (digest {current}, "
                f"expected {expect}); nothing written. Re-run to plan against "
                "the current file")
        if check_raw is not None:
            check_raw(raw)
        result = mutate(copy.deepcopy(parsed))
        if result is not None:
            text = json.dumps(result, indent=2) + "\n"
            replace_text(path, text, raw)
        if after is not None:
            after(path)
        return result, raw


def _reserve(near):
    """A fresh empty file beside `near`, created `O_EXCL`: a name nobody else
    holds, which only this process's own rename may then replace."""
    while True:
        name = f"{near}.{os.getpid()}.{secrets.token_hex(4)}.moving"
        try:
            os.close(os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return name
        except FileExistsError:
            continue


def _unlink_source(src, dest):
    """Remove the name `src` only if it still names `dest`'s inode (POSIX).

    There is no "unlink if this inode" call, so `src` is renamed onto a
    reserved name (replacing only this process's own placeholder) and
    compared there. The one unlink after that rename is of the reserved name
    when it IS the moved inode: `dest` names it too, so no bytes can go. A
    foreign file found there is put back with a no-clobber link and its
    reserved name is KEPT, never removed -- another writer may replace `src`
    again at any moment, making that name the file's last (review round 4).
    Once `src` is renamed, every failure is `Displaced`, so the caller never
    undoes its link to `dest`: the original may have no other name."""
    parked = _reserve(src)
    try:
        os.rename(src, parked)
    except FileNotFoundError:
        os.remove(parked)               # already gone: dest holds the inode
        return
    except BaseException:
        os.remove(parked)
        raise
    try:
        same = os.path.samestat(os.lstat(parked), os.lstat(dest))
    except OSError as exc:
        raise Displaced(
            f"{src} was moved to {parked} and could not be compared with "
            f"{dest} ({exc}); both are kept", parked) from exc
    if same:
        os.remove(parked)               # the second name of the moved inode
        return
    try:
        os.link(parked, src, follow_symlinks=False)
    except FileExistsError as exc:
        raise Displaced(
            f"a file replaced {src} during the move and another took its "
            f"place after; the first is kept at {parked}", parked) from exc
    except OSError as exc:
        raise Displaced(
            f"a file replaced {src} during the move and could not be put "
            f"back ({exc}); it is at {parked}, and the moved original is at "
            f"{dest}", parked) from exc
    raise Displaced(
        f"a file replaced {src} during the move; it is back at {src}, and a "
        f"second name for it is kept at {parked} (crew never removes a name "
        f"that may be another writer's last copy; delete it after checking "
        f"{src})", parked)


def move_no_clobber(src, dest):
    """Rename `src` to `dest` in one step that NEVER replaces `dest`.

    `FileExistsError` when `dest` exists, with `src` untouched -- by the
    rename itself, never by a check before it (review round 3: `lexists`
    then `os.replace` overwrote a file created in between). Windows'
    `os.rename` already refuses an existing destination. POSIX's replaces,
    so there it is `os.link` (which refuses) and then `_unlink_source`,
    which removes `src` only while it still names the linked inode. A
    filesystem without hard links refuses with its `OSError`; nothing moved.
    The link is undone only for a failure before `src` was renamed:
    `Displaced` (every failure after it) passes through with `dest` kept.
    """
    if os.name == "nt":
        os.rename(src, dest)
    else:
        os.link(src, dest, follow_symlinks=False)
        try:
            _unlink_source(src, dest)
        except Displaced:
            raise
        except BaseException:
            try:
                os.remove(dest)         # undo the link: src still names it
            except OSError:
                pass
            raise
    _fsync_dir(dest)


def _regular_bytes(path):
    """The bytes of `path` if it is a regular file, else None (a symlink, a
    FIFO or a directory is never read through)."""
    try:
        return read_restorable(path)[1]
    except Unreadable as exc:
        if exc.kind in ("absent", "notregular"):
            return None
        with open(path, "rb") as handle:
            return handle.read()


def move_aside(src, dest):
    """`move_no_clobber(src, dest)`, then `dest`'s bytes (None when what
    moved is not a regular file). The caller holds `src`'s `Lock`. The
    backup is the original inode: no copy, no moment in which the bytes are
    at neither name, and never a replaced destination."""
    move_no_clobber(src, dest)
    return _regular_bytes(dest)


def create_bytes(path, data):
    """Write `data` as a NEW file at `path`: a fsynced sibling, then
    `move_no_clobber`, so `path` never holds a partial file and a file that
    appeared at `path` meanwhile is never replaced (`FileExistsError`, the
    sibling removed). Restore's write (review round 3's neighbouring case:
    it replaced whatever platform-sync healed in between)."""
    tmp = f"{path}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    try:
        with open(tmp, "xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        move_no_clobber(tmp, path)
    finally:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass
        except OSError:
            pass                # a stray temp is the lesser problem
