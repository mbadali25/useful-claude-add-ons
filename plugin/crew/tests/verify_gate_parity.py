"""CLDDEV-337. Compare two gate runs in isolated, runner-owned repositories."""
from collections import namedtuple
from collections.abc import Callable
from contextlib import contextmanager, suppress
import ctypes
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
from stat import S_IFMT, S_ISDIR, S_ISLNK, S_ISREG, S_IREAD, S_IWRITE
import struct
import subprocess
import sys
import tempfile
import time

from crew_fixtures import kill_process_group, msys_tmp_pinned, popen_gate, resolve_bash
from poll_fixtures import poll_until


_NAMES = ("exit stdout stderr commands deferred excluded credited unmapped verified record timings passes "
          "fingerprint base reach log last-stop inflight lock-during lock-after environment cwd other-paths")
FIELDS = {f"F{i}": name for i, name in enumerate(_NAMES.split(), 1)}
EQUAL, DIFFERS_AS_STATED, NOT_COMPARED = "EQUAL", "DIFFERS_AS_STATED", "NOT_COMPARED"
DIFFERENT, COULD_NOT_TELL = "DIFFERENT", "COULD_NOT_TELL"
WINDOWS_SIGNAL, SHELL_ONLY = "signal case on Windows", "shell-only state"
_BASE = ("pass", "fail", "skip77", "unmapped", "deferred", "credited", "backed-off", "pricing", "held")
_SIGNALS = ("TERM", "INT", "HUP")
SHELL_CASES = {"nt": _BASE, "posix": _BASE + _SIGNALS}
ENTRIES = ()  # Shell-against-Python entries arrive with the Python gate.


@dataclass(frozen=True)
class READ:
    """Bytes read successfully and the number of spans replaced."""

    data: bytes
    replaced: int = 0


UNREADABLE = namedtuple("UNREADABLE", "why")
UNREADABLE.__doc__ = """A failed observation with its reason, distinct from confirmed absence."""


@dataclass(frozen=True)
class Absent:
    """A successful check found nothing."""


ABSENT = Absent()
Value = READ | Absent | UNREADABLE


@dataclass(frozen=True)
class Entry:
    """One field exception, its justification and when it expires."""

    case: str
    field: str
    kind: str
    sh: READ | Absent | None
    py: READ | Absent | None
    reason: str
    ends: str


Result = namedtuple("Result", "kind off", defaults=[()])
Result.__doc__ = """Field verdict and the sides that missed their stated values."""

Run = namedtuple("Run", "command code stdout stderr trace map_bytes fields ready elapsed")
Run.__doc__ = """Raw observations and normalised fields from one side."""

Report = namedtuple("Report", "passed results counts runs entries excluded text")
Report.__doc__ = """Case results, counts and diagnostics for the whole comparison."""


@dataclass
class Side:
    """One isolated checkout and the command and environment used there."""

    index: int
    kind: str
    command: tuple[str, ...]
    root: Path
    sentinel: Path
    repo: Path
    home: Path
    temp: Path
    state: Path
    head: str
    env: dict[str, str]
    owned: tuple = field(init=False, repr=False)
    seal: Path | None = None

    def baseline(self):
        """Record identical fixture inputs at HEAD before making the test edit."""
        validate(self)
        _git(self, "add", "-A")
        tree = _git(self, "write-tree").strip().decode("ascii")
        self.head = _git(self, "commit-tree", tree, "-m", "fixture").strip().decode("ascii")
        _git(self, "update-ref", "HEAD", self.head)


@dataclass(frozen=True)
class Case:
    """Fixture builder, inputs and expected outcomes for both sides."""

    name: str
    builder: Callable[[Side], None]
    exits: tuple[int, int]
    witnesses: tuple[str, str]
    absent: frozenset[str]
    kinds: tuple[str, str]
    args: tuple[str, ...] = ()
    stdin: bytes = b"{}"
    env: dict[str, str] = field(default_factory=dict)
    systems: tuple[str, ...] = ("nt", "posix")
    timeout: float = 120
    barrier: bool = False
    signal: str | None = None


def _require(condition, message, error=ValueError):
    if not condition:
        raise error(message)


def check_plants(fields):
    """Require a plant for every field and no others."""
    _require(set(fields) == set(FIELDS), "incomplete field coverage")


def _known(name, value):
    if value == ABSENT:
        return True
    if (not isinstance(value, READ) or not isinstance(value.data, bytes)
            or not isinstance(value.replaced, int) or isinstance(value.replaced, bool) or value.replaced < 0):
        return False
    data = value.data
    if name in ("F9", "F14") and data.rstrip(b"\n") == b"<HEAD>":
        return value.replaced == 1 and data in (b"<HEAD>", b"<HEAD>\n")
    if name not in ("F10", "F11", "F12", "F18", "F21"):
        return name not in _LINES or bool(re.fullmatch(_LINES[name], data))
    if (doc := _document(data)) is None:
        return False
    if name == "F21":
        return all(isinstance(v, str) for v in doc.values())
    if name == "F12":
        snap = doc.get("snapshot")
        return (doc.keys() == {"snapshot", "cmds"} and isinstance(snap, str) and _strings(doc["cmds"])
                and bool(re.fullmatch("[a-f0-9]{16}-[a-f0-9]{64}-[a-f0-9]{64}", snap)))
    if name == "F18":
        return (doc.keys() in ({"cmd", "keys", "started", "deadline"}, {"cmd", "keys", "started", "deadline", "pid"})
                and isinstance(doc["cmd"], str) and _strings(doc["keys"], 16)
                and _positive(doc["started"]) and _positive(doc.get("pid", 1))
                and (doc["deadline"] is None or _positive(doc["deadline"])))
    return (doc.keys() == {"rules"} and isinstance(doc["rules"], dict)
            and all(_hex(k, 16) and (_record(v) if name == "F10" else _positive(v)) for k, v in doc["rules"].items()))


_LINES = {"F1": rb"-?\d+", "F9": rb"[a-f0-9]{40}\n?", "F14": rb"[a-f0-9]{40}\n?",
          "F13": rb"(?:[a-f0-9]{16}|[a-f0-9]{40})\n?", "F15": rb"[a-f0-9]{64}\r?\n?",
          "F17": rb"[^\t\r\n]+\t[a-f0-9]{64}\n"}


def _document(data):
    def unique(pairs):
        doc = dict(pairs)
        _require(len(doc) == len(pairs), "duplicate JSON key")
        return doc
    try:
        doc = json.loads(data, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    return doc if isinstance(doc, dict) else None


def _hex(value, size):
    return isinstance(value, str) and len(value) == size and re.fullmatch("[a-f0-9]+", value)


def _strings(items, size=None):
    return isinstance(items, list) and all(_hex(v, size) if size else isinstance(v, str) for v in items)


def _positive(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 2**63 - 1


def _record(row):
    keys = {"status", "label", "reason", "sha"}
    return (isinstance(row, dict) and keys <= row.keys() <= keys | {"pathsKey", "peers", "orphaned"}
            and all(isinstance(row[k], str) for k in keys) and _hex(row["sha"], 40)
            and row["status"] in ("skipped", "chronic", "reach_declared", "reach_undeclared", "reach_wrapper",
                                  "reach_syntax", "clean_tree_required")
            and ("pathsKey" not in row or _hex(row["pathsKey"], 16)) and isinstance(row.get("orphaned", False), bool)
            and _strings(row.get("peers", []), 16))


def load_entries(entries, cases):
    """Validate exceptions before either side starts."""
    by_name, table = {c.name: c for c in cases}, {}
    for e in entries:
        _require(isinstance(e, Entry) and isinstance(e.case, str) and isinstance(e.field, str), "invalid entry")
        key, case = (e.case, e.field), by_name.get(e.case)
        _require(case and e.field in FIELDS and key not in table and
                 all(isinstance(s, str) and s.strip() for s in (e.reason, e.ends)), f"invalid entry {key}")
        _require(e.field not in case.absent, f"entry for declared absence {key}")
        if e.kind == NOT_COMPARED:
            valid = (e.reason == SHELL_ONLY and e.case in ("Q4", "E17") or e.reason == WINDOWS_SIGNAL
                     and os.name == "nt" and case.signal in _SIGNALS and case.signal == e.case)
            _require(valid and e.sh is None and e.py is None, f"out of date exemption {key}")
        elif (e.kind != DIFFERS_AS_STATED or e.sh == e.py or not _known(e.field, e.sh) or not _known(e.field, e.py)
              or os.name not in case.systems):
            raise ValueError(f"invalid stated values {key}")
        table[key] = e
    return table


def compare_field(name, sh, py, *, absent=False, entry=None) -> Result:
    """Compare one field against its stated contract."""
    if name not in FIELDS or (entry and (entry.field != name or entry.kind not in (NOT_COMPARED, DIFFERS_AS_STATED))):
        raise ValueError("invalid field or entry")
    _require(None not in (sh, py) or (entry and entry.kind == NOT_COMPARED), f"missing value {name}")
    if any(v is not None and not _known(name, v) for v in (sh, py)):
        return Result(COULD_NOT_TELL)
    if entry:
        if entry.kind == NOT_COMPARED:
            _require(None in (sh, py), "out of date exemption")
            return Result(NOT_COMPARED)
        _require(sh != py, "out of date entry")
        off = tuple(k for k, v in (("sh", sh), ("py", py)) if v != getattr(entry, k))
        return Result(DIFFERENT if off else DIFFERS_AS_STATED, off)
    if absent:
        off = tuple(k for k, v in (("sh", sh), ("py", py)) if v != ABSENT)
        return Result(DIFFERENT if off else EQUAL, off)
    return Result(COULD_NOT_TELL if sh == py == ABSENT and not absent else EQUAL if sh == py else DIFFERENT)


def _roots(root):
    paths = {root, root.resolve()}
    if os.name == "nt":
        for path in tuple(paths):
            buf = ctypes.create_unicode_buffer(32768)
            if ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf)):
                paths.add(Path(buf.value))
    names = {s for path in paths for s in (str(path), path.as_posix(), json.dumps(str(path))[1:-1])}
    if os.name == "nt":
        host = Path(tempfile.gettempdir()).resolve()
        if root.resolve().is_relative_to(host):
            names.add("/tmp/" + root.resolve().relative_to(host).as_posix())
        names.update("/" + p.drive[0].lower() + p.as_posix()[2:] for p in paths if p.drive.endswith(":"))
    spellings = b"|".join(re.escape(os.fsencode(s)) for s in sorted(names, key=len, reverse=True))
    return rb"(?<![\w./\\-])(?:" + spellings + rb")(?=$|[/\\\s'\";,:\)\]])"


_VERDICT = (rb"^verify-gate: FAILED \d+(?: \(exit 2, see below\))? cmd \| PASSED \d+ cmd \| NOT VERIFIED \d+\+? "
            rb"item\(s\) \(reach \d+, over-budget \d+, dirty tree \d+, deferred \d+, skipped \d+, "
            rb"other (?:\d+|unknown)\)"
            rb" \| credited \d+ \| budget (\d+)s/(?:\d+|none|\?)s \| detail: [^\n]+$")
_TIMES = (_VERDICT, rb"^verify-gate: (\d+)s (?: [^\n]+|total across \d+ rule command\(s\))$",
          rb"^verify-gate: backed off, lock held by sh-(\d+)-\d+-\d+ \(")
_DATE = rb"^verify-gate: RUN NOT FINISHED when this was written \((\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\) - "


_PATTERNS = {"F3": _TIMES, "F16": (*_TIMES, _DATE), "F11": (rb'"[a-f0-9]{16}"\s*:\s*(\d+)',),
             "F18": (rb'"(?:started|pid)"\s*:\s*(\d+)',),
             # Bash sets _, PWD, OLDPWD and SHLVL itself. F22 checks the working directory.
             "F21": (rb'"(?:_|PWD|OLDPWD)"\s*:\s*"((?:[^"\\]|\\.)*)"', rb'"SHLVL"\s*:\s*"(\d+)"')}


def normalise(name, value, *, root, head=None, limit=None) -> Value:
    """Replace known variable spans and count the replacements."""
    if not isinstance(value, READ) or not _known(name, value):
        return value
    data, count = value.data, value.replaced
    if name in ("F2", "F3", "F16", "F21", "F22"):
        data, n = re.subn(_roots(root), b"<ROOT>", data, flags=re.I if os.name == "nt" else 0)
        count += n
    if name in ("F9", "F14") and head and data.rstrip(b"\n") == head.encode():
        return READ(data.replace(head.encode(), b"<HEAD>"), count + 1)
    for pattern in _PATTERNS.get(name, ()):
        for m in reversed(list(re.finditer(pattern, data, re.M))):
            if (name == "F11" or pattern in _TIMES[:2]) and (limit is None or int(m[1]) > limit):
                continue
            data = data[:m.start(1)] + (b"1" if name in ("F11", "F18") else b"<N>") + data[m.end(1):]
            count += 1
    return READ(data, count)


_PRICE = "rules[0]: PRICED   {}s\nrules[1]: SKIP     already priced 5s (use --force to re-time)\nPRICE: wrote {}\n"


def _dump(doc):
    return (json.dumps(doc, indent=2) + "\n").replace("\n", os.linesep).encode()


def _price_rules(doc):
    rules = doc and doc.get("rules")
    return rules if isinstance(rules, list) and len(rules) == 2 and all(isinstance(r, dict) for r in rules) else None


def normalise_price(stdout, map_bytes, elapsed) -> tuple[READ, READ]:
    """Mask only a plausible price shared by stdout and the rewritten map."""
    raw, doc = (READ(stdout), READ(map_bytes)), _document(map_bytes)
    rules = _price_rules(doc)
    price = rules and rules[0].get("seconds")
    if not _positive(price) or not math.isfinite(elapsed) or price > math.ceil(elapsed):
        return raw
    pattern = re.escape(_PRICE.format(price, "@").encode()).replace(b"@", rb"[^\r\n]+")
    if rules[1].get("seconds") != 5 or _dump(doc) != map_bytes or not re.fullmatch(pattern, stdout):
        return raw
    rules[0]["seconds"] = None
    pos = next(i for i, (a, b) in enumerate(zip(map_bytes, _dump(doc))) if a != b)
    return (READ(stdout.replace(f"PRICED   {price}s".encode(), b"PRICED   <N>s", 1), 1),
            READ(map_bytes[:pos] + b"<N>" + map_bytes[pos + len(str(price)):], 1))


def _base():
    names = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE")
    env = {k: os.environ[k] for k in names if k in os.environ}
    return dict(env, CREW_TEST_TRUST_ALL="1") if os.environ.get("CREW_TEST_TRUST_ALL") == "1" else env


def _bash(argv):
    # Force CRT quoting even for an argument containing just an apostrophe.
    return " ".join('"' + subprocess.list2cmdline([" " + a])[2:] for a in argv) if os.name == "nt" else argv


def bash_round_trip(args, *, env=None, cwd=None):
    """Check that Bash receives every argument byte for byte."""
    _require(bash := resolve_bash(), "bash unavailable")
    cmd = _bash((bash, "-c", r"""for a; do printf '%s\0' "$a"; done""", "_", *args))
    data = subprocess.run(cmd, capture_output=True, check=True, timeout=10, env=env or _base(), cwd=cwd).stdout
    _require(data == b"".join(os.fsencode(a) + b"\0" for a in args), "bash changed arguments")
    return tuple(args)


def _git(side, *args):
    identity = {"NAME": "Gate", "EMAIL": "gate@example.invalid", "DATE": "1700000000 +0000"}
    env = side.env | {f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER") for k, v in identity.items()}
    _require(git := shutil.which("git"), "git missing", OSError)
    return subprocess.run([git, *args], cwd=side.repo, env=env, timeout=15, capture_output=True, check=True).stdout


def _stat(path):
    with suppress(FileNotFoundError):
        return path.lstat()
    return None


def _outside(path):
    for parent in (path, *path.parents):
        if _stat(parent / ".git") or (_stat(parent / "HEAD") and _stat(parent / "objects")):
            raise ValueError("refused temp inside repository")


def _side(case, base, index, temps):
    root = base / str(index)
    root.mkdir()
    _outside(root)
    repo, home, temp, state = (root / name for name in ("repo", "home", "temp", "state"))
    for path in (repo, home, temp, state, repo / ".crew"):
        path.mkdir()
    env = dict(_base(), HOME=str(home), USERPROFILE=str(home), XDG_CACHE_HOME=str(home / "cache"),
               APPDATA=str(home / "app"), LOCALAPPDATA=str(home / "local"),
               **temps, CREW_VERIFY_TRUST_FILE=str(state / "trust.json"), GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, PYTHONDONTWRITEBYTECODE="1") | case.env
    side = Side(index, case.kinds[index], (), root, root / "owned", repo, home, temp, state, "", env)
    side.sentinel.write_bytes(os.urandom(32))
    _git(side, "init", "-q", "-b", "main")
    side.owned = (root, side.sentinel.read_bytes(), (repo / ".git").stat())
    (repo / "seed.txt").write_bytes(b"seed\n")
    side.baseline()
    # Fix the clock because the lock deadline is compared byte for byte.
    clock = state / "date"
    clock.write_bytes(b'#!/bin/sh\n[ "$1" = +%s ] || exec /bin/date "$@"\necho 1700000001\n')
    clock.chmod(0o700)
    if os.name == "nt":
        # Git Bash prepends /usr/bin before reading BASH_ENV.
        init = state / "init"
        init.write_bytes(b'PATH="$(cd "${BASH_ENV%/*}" && pwd):$PATH"\nunset BASH_ENV\n')
        env["BASH_ENV"] = init.as_posix()
    else:
        env["PATH"] = str(state) + os.pathsep + env["PATH"]
    case.builder(side)
    validate(side)
    return side


def validate(side):
    """Refuse foreign or redirected fixture paths."""
    _require(hasattr(side, "owned"), "refused unowned side")
    root, marker, identity = side.owned
    _outside(root)
    paths = (side.repo, side.home, side.temp, side.state, side.sentinel, side.repo / ".git")
    for path, name in zip(paths, ("repo", "home", "temp", "state", "owned", "repo/.git")):
        _require(path == root / name == path.resolve(), "refused foreign path")
    current = _stat(side.repo / ".git")
    _require(_read(side.sentinel) == READ(marker) and current and os.path.samestat(identity, current),
             "refused missing sentinel or replaced checkout")
    _require((side.repo / ".crew").resolve() == side.repo / ".crew", "refused redirected state")
    for target, keys in ((side.home, ("HOME", "USERPROFILE")), (side.temp, ("TMP", "TEMP", "TMPDIR"))):
        _require(all(Path(side.env[k]).resolve() == target for k in keys), "refused external home or temp")
    _require(Path(side.env.get("CLAUDE_PROJECT_DIR", side.repo)).resolve() == side.repo, "refused external project")
    for path, _ in _walk(side.repo, skip={side.repo / ".git"}):
        _require(path.name.lower() != ".git", "refused parent of checkout")


def _walk(folder, skip=()):
    for path in sorted(folder.iterdir()):
        if path in skip:
            continue
        info = path.lstat()
        yield path, info
        if S_ISDIR(info.st_mode) and not getattr(info, "st_reparse_tag", 0):
            yield from _walk(path, skip)


_PROCESS_GRACE_SECONDS = 2
EXCLUSIONS = (
    "F23 excludes the contents of the .crew files in F9 to F18 and the lock folder "
    "because their own fields compare them.",
    "Excluded index stat data because Git caches checkout-specific values and may zero size.",
    "Excluded runner state contents and known fixture names because scripts and witnesses vary by side.",
    "Excluded file times, inode, device and link count because each checkout is independent.",
    "Excluded owner, ACL, extended attributes and data streams because the walker reads ordinary files and modes.",
    "Excluded anything outside the side's root because only the fixture tree is inventoried.",
    "Excluded processes that left the process group off Linux and Windows because only the group is observable.",
    f"Processes that end within {_PROCESS_GRACE_SECONDS} seconds after the gate exits are not reported.",
)
_STATE = frozenset(("date init trust.json stdin out err ready release trace env cwd witness started hold "
                    "gate.py gate.sh poll_fixtures.py lock lock/token lock/claim lock/owner lock/deadline "
                    "account private").split())


def _index(raw):
    _require(len(raw) >= 32 and raw[:4] == b"DIRC", "invalid index header")
    data = raw[:-20]
    _require(hashlib.sha1(data).digest() == raw[-20:], "invalid index checksum")
    version, count = struct.unpack_from(">II", data, 4)
    _require(version in (2, 3), "unsupported index version")
    pos, entries = 12, []
    for _ in range(count):
        start = pos
        _require(pos + 62 <= len(data), "short index entry")
        mode, oid, flags = struct.unpack_from(">24xI12x20sH", data, pos)
        pos += 62
        extended = b""
        if flags & 0x4000:
            _require(version == 3 and pos + 2 <= len(data), "invalid extended index flags")
            extended = data[pos:pos + 2]
            pos += 2
        end = data.find(b"\0", pos)
        _require(end > pos and min(end - pos, 0xfff) == flags & 0xfff, "invalid index path")
        entries.append((mode, oid, flags, extended, data[pos:end]))
        pos = start + ((end - start) // 8 + 1) * 8
        _require(pos <= len(data) and not any(data[end:pos]), "invalid index padding")
    extensions = data[pos:]
    while pos < len(data):
        _require(pos + 8 <= len(data), "short index extension")
        tag, length = struct.unpack_from(">4sI", data, pos)
        _require(tag in (b"TREE", b"REUC", b"EOIE", b"IEOT"), "unknown index extension")
        pos += 8 + length
        _require(pos <= len(data), "truncated index extension")
    return version, tuple(entries), extensions


def _mode(info):
    if os.name == "posix":
        return info.st_mode
    return S_IFMT(info.st_mode) | (info.st_file_attributes & 7)


def _tree(side, initial=False, target=None):
    crew = side.repo / ".crew"
    covered = {crew / file for file in _FILES.values()} | {target}
    omitted = {side.state / name for name in _STATE} | {side.seal}
    _require(_read(side.sentinel) == READ(side.owned[1]), "changed sentinel")
    yield ".", _mode(side.root.lstat()), b""
    for path, info in _walk(side.root):
        name = path.relative_to(side.root).as_posix()
        mode = _mode(info)
        extra = b""
        if path.is_relative_to(side.state):
            if path not in omitted:
                yield name, S_IFMT(mode), extra
            continue
        if S_ISLNK(mode) or getattr(info, "st_reparse_tag", 0):
            extra = os.fsencode(os.readlink(path))
        elif S_ISREG(mode) and path != side.sentinel:
            if path == side.repo / ".git/index":
                extra = _index(path.read_bytes())
            elif initial or (path not in covered and path.parent != crew / ".verify-gate.lock"):
                extra = normalise("F2", READ(path.read_bytes()), root=side.root)
        yield name, mode, extra


def _inputs(side):
    validate(side)
    return (side.head, _git(side, "rev-parse", "HEAD", "HEAD^{tree}"), _git(side, "ls-files", "--stage", "-z"),
            tuple(_tree(side, True)))


def start(side, case):
    """Launch the declared interpreter with isolated streams."""
    validate(side)
    command, bash, state = (*side.command, *case.args), side.kind == "sh", side.state
    interpreter = resolve_bash() if bash else sys.executable
    if (side.kind not in ("sh", "py") or not side.command or side.command[0] != interpreter
            or not side.command[-1].endswith(".sh" if bash else ".py")):
        raise ValueError("wrong start command")
    if bash:
        bash_round_trip(command[1:], env=side.env, cwd=side.repo)
    (state / "stdin").write_bytes(case.stdin)
    with (state / "stdin").open("rb") as src, (state / "out").open("wb") as out, (state / "err").open("wb") as err:
        validate(side)
        return popen_gate(_bash(command) if bash else command, cwd=side.repo, env=side.env,
                          stdin=src, stdout=out, stderr=err)


def survivors(proc):
    """Check the process job or group for remaining members."""
    if os.name == "nt":
        # JobObjectBasicProcessIdList. A failed query must not look like an empty job.
        buf = (ctypes.c_size_t * 1026)()
        query = ctypes.windll.kernel32.QueryInformationJobObject
        if not proc.job or not query(ctypes.c_void_p(proc.job), 3, buf, ctypes.sizeof(buf), None):
            raise OSError("could not query process job")
        count = ctypes.c_uint32.from_buffer(buf, 4).value
        offset = 8 // ctypes.sizeof(ctypes.c_size_t)
        return tuple(buf[offset:offset + count])
    with suppress(ProcessLookupError):
        os.killpg(proc.pgid, 0)  # pylint: disable=no-member
        return (proc.pgid,)
    return ()


def _children():
    children = set()
    for folder in Path("/proc").iterdir():
        if not folder.name.isdecimal():
            continue
        try:
            stat = (folder / "stat").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            continue
        _, sep, rest = stat.rpartition(b")")
        fields = rest.split()
        _require(sep and len(fields) >= 2 and fields[1].isdigit(), "invalid process stat", OSError)
        if int(fields[1]) == os.getpid():
            children.add(int(folder.name))
    return children


def _adopted(ignore, kill=False):
    live = set()
    for pid in _children() - ignore:
        with suppress(ChildProcessError):
            if not os.waitpid(pid, os.WNOHANG)[0]:
                live.add(pid)
                if kill:
                    with suppress(ProcessLookupError):
                        os.kill(pid, signal.SIGKILL)
    # An exiting child can hand us another descendant during the scan.
    return live or (_children() - ignore)


@contextmanager
def _subreaper():
    if sys.platform != "linux":
        yield None
        return

    libc = ctypes.CDLL(None, use_errno=True)

    def prctl(option, arg):
        if libc.prctl(option, arg, 0, 0, 0) < 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))

    previous = ctypes.c_int()
    prctl(37, ctypes.byref(previous))
    ignore = _children()
    prctl(36, 1)
    try:
        yield ignore
    finally:
        try:
            remaining = poll_until(lambda: _adopted(ignore, kill=True), lambda p: not p, 5)
            _require(not remaining, "adopted process did not stop", OSError)
        finally:
            prctl(36, previous.value)


def _execute(side, case):
    with _subreaper() as ignore:
        return _wait_gate(side, case, ignore)


def _wait_gate(side, case, ignore):
    ready, start_time, proc = False, time.monotonic(), start(side, case)
    if ignore is not None:
        ignore.add(proc.pid)

    def remaining():
        adopted = _adopted(ignore) if ignore is not None else ()
        return survivors(proc) or adopted

    try:
        _require(os.name != "nt" or proc.job, "process job unavailable", OSError)
        if case.barrier:
            ready = poll_until((side.state / "ready").exists, lambda v: v or proc.poll() is not None, case.timeout)
            _require(ready, "timeout before ready", TimeoutError)
            if case.signal:
                proc.send_signal(getattr(signal, "SIG" + case.signal))
            (side.state / "release").touch()
        code = poll_until(proc.poll, lambda v: v is not None, case.timeout - (time.monotonic() - start_time))
        _require(code is not None, "timeout waiting for gate", TimeoutError)
        elapsed = time.monotonic() - start_time
        _require(not poll_until(remaining, lambda p: not p, _PROCESS_GRACE_SECONDS),
                 "process survived gate exit", OSError)
        return code, ready, elapsed
    finally:
        if os.name == "nt" or proc.returncode is None:
            kill_process_group(proc)
        elif survivors(proc):
            with suppress(ProcessLookupError):
                os.killpg(proc.pgid, signal.SIGKILL)  # pylint: disable=no-member
        _require(poll_until(proc.poll, lambda v: v is not None, 5) is not None, "process did not stop", OSError)


def cleanup(path):
    """Remove a fixture tree or report its absolute path."""
    def retry(func, name, _error):
        os.chmod(name, S_IWRITE | S_IREAD)
        func(name)
    try:
        shutil.rmtree(path, **{"onexc" if sys.version_info >= (3, 12) else "onerror": retry})
    except OSError as exc:
        raise OSError(f"cleanup failed {path.absolute()}") from exc


_FILES = dict(zip(("F" + str(i) for i in range(9, 19)), (
    ".verify-verified-at", ".verify-gate.record.json", ".verify-gate.timings.json", ".verify-gate.passes.json",
    ".verify-gate.fingerprint", ".verify-gate.base-at", ".verify-gate.reach-notice", ".verify-gate.log",
    ".verify-gate.last-stop", ".verify-gate.inflight.json"), strict=True))


def _read(path, *, during=None):
    if not (info := _stat(path)):
        return ABSENT
    if during is None:
        return READ(path.read_bytes()) if S_ISREG(info.st_mode) else UNREADABLE(f"unexpected file type {path.name}")
    if not S_ISDIR(info.st_mode) or path.resolve() != path:
        return UNREADABLE("unexpected lock type")
    members = {item.name: _read(item) for item in sorted(path.iterdir())}
    if not all(isinstance(v, READ) for v in members.values()):
        return UNREADABLE("unreadable lock member")
    parts = {k: v.data for k, v in members.items()}
    if during:
        token = parts.get("token", b"")
        if not re.fullmatch(rb"sh-[1-9]\d*-\d+-\d+\n", token) or parts.keys() - {"token", "owner", "deadline", "claim"}:
            return UNREADABLE("unknown token or lock member")
        if parts.get("claim"):
            return UNREADABLE("nonempty claim")
        if "deadline" in parts and not re.fullmatch(rb"\d+\n", parts["deadline"]):
            return UNREADABLE("unknown deadline")
        if "owner" in parts:
            match = re.fullmatch(rb"(win|proc) ([1-9]\d*) \d+ " + re.escape(token), parts["owner"])
            if not match or (match[1] == b"proc" and match[2] != token.split(b"-")[1]):
                return UNREADABLE("unknown owner")
            parts["owner"] = match[1] + b" <OWNER>\n"
        parts["token"] = b"<TOKEN>\n"
    return READ(repr(parts).encode(), 1 + ("owner" in parts) if during else 0)


def _lists(err, log, trace):
    if isinstance(log, UNREADABLE):
        return dict.fromkeys(("F5", "F6", "F7", "F8"), log)
    data = err + (log.data if isinstance(log, READ) else b"")
    groups = (b"deferred to /crew:verify: ",
              rb"verify-gate: rules\[\d+\] (?:declared reach: |requires a clean working tree|"
              rb"is permanently over budget)",
              rb"verify-gate: (?:COVERED by rules\[|PASSED on this exact tree)")
    values = [b"".join(line + b"\n" for line in data.split(b"\n") if re.match(prefix, line)) for prefix in groups]
    values.append(b"".join(re.findall(rb"^UNMAPPED CHANGES [^\n]*\n.*?(?=^Add a rule |\Z)", data, re.M | re.S)))
    matched = any(values) or re.search(_VERDICT, err, re.M) or trace != ABSENT
    return {f"F{i}": READ(v) if matched else ABSENT for i, v in enumerate(values, 5)}


def _witness(mode, side, run, before, target, text):
    witness = _read(side.state / "witness")
    if mode == "started":
        return isinstance(_read(side.state / mode), READ)
    if mode == "goes-on":
        return isinstance(witness, READ) and re.search(_VERDICT, run.stderr, re.M)
    if mode in ("incomplete-goes-on", "incomplete-pricing"):
        notice = (b"VERIFY GATE: the Python gate is not complete in this crew version and is not in use. "
                  b"Verification did NOT run. Work is not complete.")
        return witness == ABSENT and run.trace is None and before == run.map_bytes and notice in run.stderr
    if mode == "pricing":
        if (run.trace != b"rule0\n" or not before or not run.map_bytes or before == run.map_bytes
                or text != READ(_PRICE.format("<N>", target).encode(), 1)):
            return False
        original = _document(before)
        rules = _price_rules(original)
        if not rules or "seconds" in rules[0] or any(r.get("reach") != "local" for r in rules):
            return False
        rules[0]["seconds"] = json.loads(run.map_bytes)["rules"][0]["seconds"]
        return _dump(original) == run.map_bytes
    return mode and mode.encode() in run.stderr


def _capture(side, case):
    state, crew, mode = side.state, side.repo / ".crew", case.witnesses[side.index]
    args = case.args[1:] if case.args[:1] == ("--price",) else ()
    target = next((a for a in reversed(args) if a != "--force"), ".crew/verify.json")
    path = side.repo / target
    _require(path.resolve().is_relative_to(side.repo), "refused external map")
    before = _read(path)
    code, ready, elapsed = _execute(side, case)
    streams = [_read(state / stream) for stream in ("out", "err")]
    _require(all(isinstance(v, READ) for v in streams), "unreadable output")
    stdout, stderr = (v.data for v in streams)
    trace, after = _read(state / "trace"), _read(path)
    _require(not any(isinstance(v, UNREADABLE) for v in (trace, before, after)), "unreadable witness")
    run = Run((*side.command, *case.args), code, stdout, stderr, getattr(trace, "data", None),
              getattr(after, "data", None), {}, ready, elapsed)
    if mode == "pricing" and run.map_bytes:
        stdout, after = normalise_price(stdout, run.map_bytes, elapsed)
    else:
        stdout = READ(stdout)
    _require(_witness(mode, side, run, getattr(before, "data", None), target, stdout),
             f"missing witness {mode} on side {side.index}")
    values = {"F1": READ(str(code).encode()), "F2": stdout, "F3": READ(stderr), "F4": trace,
              "F19": _read(state / "lock", during=True), "F20": _read(crew / ".verify-gate.lock", during=False),
              "F21": _read(state / "env"), "F22": _read(state / "cwd")}
    values.update({k: _read(crew / file) for k, file in _FILES.items()})
    values.update(_lists(stderr, values["F16"], ABSENT if mode == "pricing" else trace))
    values["F23"] = READ(repr((tuple(_tree(side, target=path)), after)).encode(), getattr(after, "replaced", 0))
    check_plants(values)
    trace_bytes = run.trace or b""
    lines = trace_bytes.count(b"\n") + int(bool(trace_bytes) and not trace_bytes.endswith(b"\n"))
    limit = math.ceil(elapsed) + lines
    run.fields.update((k, normalise(k, v, root=side.root, head=side.head, limit=limit)) for k, v in values.items())
    return run


def run_case(case, *, entries=ENTRIES) -> Report:
    """Run one case with the full inventory checks."""
    return run_cases((case,), (case.name,), entries=entries)


def _difference(a, b):
    left, right = repr(a), repr(b)
    first = next((i for i, (x, y) in enumerate(zip(left, right)) if x != y), min(len(left), len(right)))
    start = max(0, first - 120)
    return " vs ".join(("..." if start else "") + s[start:start + 320] + ("..." if len(s) > start + 320 else "")
                       for s in (left, right))


def _pair(case, errors, shell_only):
    base = Path(tempfile.mkdtemp(prefix="gate-")).resolve()
    try:
        probe = dict(os.environ, TMP=str(base), TEMP=str(base))
        with msys_tmp_pinned(resolve_bash(), probe):
            sides = []
            for i in range(2):
                temp = str(base / str(i) / "temp")
                sides.append(_side(case, base, i, {"TMP": temp, "TEMP": temp, "TMPDIR": temp}))
            _require(_inputs(sides[0]) == _inputs(sides[1]), "unequal starting repositories")
            return tuple(_capture(side, case) for side in (sides[:1] if shell_only else sides))
    finally:
        try:
            cleanup(base)
        except OSError:
            errors.append(f"cleanup failed {base}")


def run_cases(cases, expected, *, entries=ENTRIES) -> Report:
    """Run the expected cases and report every field verdict."""
    cases, entries = tuple(cases), tuple(entries)
    table = load_entries(entries, cases)
    shell_only = {e.case for e in entries if e.kind == NOT_COMPARED and e.reason == SHELL_ONLY}
    for name in shell_only:
        if any((name, k) not in table or table[name, k].kind != NOT_COMPARED for k in FIELDS):
            raise ValueError(f"missing shell-only entry for {name}")
    results, runs, errors = {}, {}, []
    excluded = tuple(c.name for c in cases if os.name not in c.systems or (os.name == "nt" and c.signal))
    active = tuple(c.name for c in cases if c.name not in excluded)
    if not active or sorted(active) != sorted(expected) or len({c.name for c in cases}) != len(cases):
        errors.append(f"invalid case inventory {active!r}, expected {expected!r}")
    for case in cases:
        name = case.name
        if name in excluded:
            for key in FIELDS:
                entry = table.get((name, key))
                if entry or case.signal:
                    results[name, key] = compare_field(key, None, None, entry=entry)
            continue
        try:
            _require(resolve_bash(), "bash missing")
            pair = runs[name] = _pair(case, errors, name in shell_only)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            errors.append(f"{name} launch or observation: {exc}")
            results.update({(name, key): Result(COULD_NOT_TELL) for key in FIELDS})
            continue
        for i, run in enumerate(pair):
            if run.code != case.exits[i]:
                errors.append(f"{name} side {i} exit {run.code} expected {case.exits[i]}")
        for key in FIELDS:
            entry = table.get((name, key))
            a = pair[0].fields[key]
            b = None if name in shell_only else pair[1].fields[key]
            result = compare_field(key, a, b, absent=key in case.absent, entry=entry)
            results[name, key] = result
            if result.kind in (DIFFERENT, COULD_NOT_TELL):
                errors.append(f"{name} {key} {result.kind} {result.off} {_difference(a, b)}")
    counts = {k: sum(r.kind == k for r in results.values()) for k in (EQUAL, DIFFERS_AS_STATED, NOT_COMPARED)}
    counts["failed"] = len(results) - sum(counts.values())
    lines = [f"{k} {v}" for k, v in counts.items()] + list(map(str, entries))
    lines.extend(EXCLUSIONS)
    for case in cases:
        left, right = case.kinds
        lines.append(f"case {case.name}: {left} against {right}"
                     + (" (same kind on both sides)" if left == right else ""))
    lines += [f"excluded {n}" for n in excluded] + errors
    return Report(not errors and not counts["failed"], results, counts, runs, entries, excluded, "\n".join(lines))
