"""Stop gate output, verdicts and per-session repeat suppression."""
from collections import namedtuple
from contextlib import suppress
from dataclasses import dataclass
import hashlib
import json
import os
import re
import stat
import tempfile


LOG = ".crew/.verify-gate.log"
STATE = ".crew/.verify-gate.last-stop"
BLOCKED_LINE = (b"VERIFY GATE: BLOCKED (exit 2) - this Stop did not pass; "
                b"the reason is in the lines above. Work is not complete.\n")
HINT = (b"verify-gate: Stop does not run reach-excluded, over-budget, dirty-tree or deferred rules; "
        b"/crew:verify --all runs every rule.\n")
BLOCKED = namedtuple("BLOCKED", "reason")
FAULT = namedtuple("FAULT", "reason")
Flushed = namedtuple("Flushed", "code reason")


def _bytes(text):
    return text if isinstance(text, bytes) else text.encode("utf-8", "surrogateescape")


def _terminated(data):
    return data + b"\n" if data and not data.endswith(b"\n") else data


def is_quiet(ci, every, verbose, environ):
    return not (ci or every or verbose or environ.get("CREW_VERIFY_VERBOSE") == "1")


def _top_level(prefix):
    bare = re.sub(r'"[^"]*"', "", re.sub(r"\\.", "", prefix))
    return bare.count("{") - bare.count("}") == 1 and bare.count("[") == bare.count("]")


def session_id(payload: bytes) -> bytes:
    cleaned = payload.replace(b"\n", b"").replace(b"\r", b"")
    try:
        text = cleaned.decode("utf-8", "strict")
    except UnicodeDecodeError:
        return b""
    keys = re.finditer(r'"session_id"\s*:', text)
    key = next(keys, None)
    if not key or next(keys, None):
        return b""
    value = re.match(r'"session_id"[ \t\v\f]*:[ \t\v\f]*"([^"]*)"', text[key.start():])
    if not value or not _top_level(text[:text.index('"session_id"')]) or not _top_level(text[:key.start()]):
        return b""
    return _bytes(value[1])


def is_info(line: bytes) -> bool:
    if line.startswith((b"deferred to /crew:verify: ", b"verify-gate: stop budget ")):
        return True
    prefix = b"verify-gate: "
    if not line.startswith(prefix):
        return False
    rest = line[len(prefix):]
    if rest.endswith((b"has no `seconds` in verify.json - cost UNSTATED, ran anyway",
                      b"it RAN past the budget; the cost is charged but cannot defer it")):
        return True
    if b" command(s) passed on this exact tree in an earlier run and are credited" in rest:
        return True
    return rest.startswith(b"rules[") and any(part in rest for part in (
        b"] priced from a cached measurement", b"] priced at ", b"] is permanently over budget",
        b"] declared reach: ", b"] requires a clean working tree"))


def _natural(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _extras(raw):
    if not isinstance(raw, (str, bytes)) or not raw:
        return None
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(record, dict) or not _natural(record.get("fallback_excluded")):
        return None
    rules = record.get("matched_rules")
    if not isinstance(rules, list) or not all(isinstance(r, dict) and isinstance(r.get("kind"), str) for r in rules):
        return None
    digest = record.get("nv_digest")
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]*", digest):
        return None
    if record.get("budget") is not None and not _natural(record["budget"]):
        return None
    return record


class Counters:
    def __init__(self):
        self.statuses = self.covered = self.tree = self.tree_moved = self.unmapped_failed = None
        self.deferred = self.deadline_deferred = self.skipped = self.elapsed = self.extras = None

    def fault(self):
        if not isinstance(self.statuses, (list, tuple)):
            return FAULT("invalid statuses")
        for name in ("tree_moved", "unmapped_failed"):
            if not isinstance(getattr(self, name), bool):
                return FAULT(f"invalid {name}")
        for name in ("covered", "tree", "deferred", "deadline_deferred", "skipped", "elapsed"):
            if not _natural(getattr(self, name)):
                return FAULT(f"invalid {name}")
        return None


class _Counts:
    def __init__(self, counters):
        self.reason = None
        self.failed = int(counters.unmapped_failed)
        self.passed = 0
        for index, word in enumerate(counters.statuses, 1):
            if word == "pass":
                self.passed += 1
            elif word not in ("skip77", "covered", "deadline"):
                self.failed += 1
                if word not in ("fail", "unknown") and not self.reason:
                    self.reason = BLOCKED(f"unexpected status {word!r} at position {index}")
        self.credited = counters.covered + (0 if counters.tree_moved else counters.tree)
        self.other = counters.tree if counters.tree_moved else 0
        self.deferred = counters.deferred + counters.deadline_deferred
        self.skipped = counters.skipped
        self.elapsed = counters.elapsed
        self.reach = self.over = self.dirty = 0
        self.budget = "?"
        self.digest = None
        record = _extras(counters.extras)
        if record:
            self.digest = record["nv_digest"]
            budget = record.get("budget", "?")
            self.budget = "none" if budget is None else budget
            self.reach = record["fallback_excluded"]
            for rule in record["matched_rules"]:
                kind = rule["kind"]
                if kind.startswith("reach_"):
                    self.reach += 1
                elif kind == "chronic":
                    self.over += 1
                elif kind == "clean_tree_required":
                    self.dirty += 1
                elif kind not in ("normal", ""):
                    self.other += 1
        self.total = self.reach + self.over + self.dirty + self.deferred + self.skipped + self.other

    def verdict(self, code, detail):
        failed = "0 (exit 2, see below)" if code == 2 and not self.failed else self.failed
        total = f"{self.total}+" if self.digest is None else self.total
        other = "unknown" if self.digest is None else self.other
        return _bytes(f"verify-gate: FAILED {failed} cmd | PASSED {self.passed} cmd | NOT VERIFIED {total} item(s) "
                      f"(reach {self.reach}, over-budget {self.over}, dirty tree {self.dirty}, "
                      f"deferred {self.deferred}, skipped {self.skipped}, other {other}) "
                      f"| credited {self.credited} | budget {self.elapsed}s/{self.budget}s | detail: ") + _bytes(detail)

    def state(self, session, plain):
        suffix = (f"\n--nv {self.reach} {self.over} {self.dirty} {self.deferred} "
                  f"{self.skipped} {self.other} {self.failed} {self.digest}\n")
        return session + b"\t" + _bytes(hashlib.sha256(plain + _bytes(suffix)).hexdigest()) + b"\n"

    def unchanged(self, plain):
        prefix = b"VERIFY FAILED: "
        lines = plain.split(b"\n")
        first = next((line[len(prefix):] for line in lines if line.startswith(prefix)), b"") or lines[0]
        return (_bytes(f"verify-gate: unchanged since last Stop ({max(1, self.failed)} failing, "
                       f"{self.total} NOT VERIFIED): ") + first +
                _bytes(f" | detail: {LOG} | /crew:verify --all runs every rule\n"))


def _change(path, operation):
    try:
        operation()
    except PermissionError:
        if os.name != "nt":
            raise
        mode = os.lstat(path).st_mode
        if not stat.S_ISREG(mode) or mode & stat.S_IWRITE:
            raise
        os.chmod(path, stat.S_IWRITE)
        operation()


def _remove(path):
    with suppress(OSError):
        if not os.path.isdir(path):
            _change(path, lambda: os.unlink(path))


def _save(path, data):
    if not os.path.isdir(".crew") or os.path.isdir(path):
        return False
    temp = None
    try:
        fd, temp = tempfile.mkstemp(dir=".crew", prefix=os.path.basename(path) + ".tmp")
        try:
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(data)
        finally:
            os.close(fd)
        _change(path, lambda: os.replace(temp, path))
        temp = None
        return True
    except OSError:
        return False
    finally:
        if temp:
            _remove(temp)


def _matches(state):
    try:
        mode = os.lstat(STATE).st_mode
        if not stat.S_ISREG(mode) or not os.access(STATE, os.W_OK):
            return False
        with open(STATE, "rb") as stream:
            return stream.read(len(state) + 1) == state
    except OSError:
        return False


@dataclass
class _Plan:
    result: Flushed
    pieces: list
    # None leaves the previous state alone, empty bytes invalidate it.
    state: bytes = None
    shown: int = 0
    blocked: bool = False


class Output:
    def __init__(self, write, quiet, session=b""):
        self.write = write
        self.quiet = quiet
        self.session = _bytes(session)
        self.ready = self.may_log = self.backed_off = False
        self.counters = Counters()
        self._records = []
        self._plans = []

    def _record(self, detail, data):
        if not self.quiet:
            self.write(2, data)
        elif self._plans:
            pieces = self._plans[0].pieces
            if detail and pieces and not pieces[-1].endswith(b"\n"):
                pieces.append(b"\n")
            visible = data.replace(b"\0", b"")
            if visible:
                pieces.append(visible)
        elif data:
            if detail and self._records and not self._records[-1][1].endswith(b"\n"):
                self._records.append((False, b"\n"))
            self._records.append((detail, data))

    def plain(self, data):
        self._record(False, _bytes(data))

    def detail(self, text):
        self._record(True, _bytes(text) + b"\n")

    def notice(self, line):
        data = _bytes(line)
        self._record(is_info(data), data + b"\n")

    def owed(self, data):
        data = _bytes(data)
        if not self.quiet:
            self.plain(data)
            return
        count = 0
        prefix = b"verify-gate: NOT VERIFIED ON THIS TREE - "
        for line in _terminated(data.replace(b"\0", b"")).split(b"\n")[:-1]:
            if line.startswith(prefix):
                self.detail(line)
                count += 1
            else:
                self.plain(line + b"\n")
        if count:
            self.plain(prefix + b"%d further obligation(s) owed by the record (not in the NOT VERIFIED "
                       b"item total above), each listed in the detail log\n" % count)

    def verdict_line(self, code, detail):
        return _Counts(self.counters).verdict(code, detail)

    def _plan(self, code):
        fault = self.counters.fault() if self.ready else None
        counts = _Counts(self.counters) if self.ready and not fault else None
        reason = fault or (counts and counts.reason)
        if not _natural(code):
            code, reason = 2, FAULT(f"invalid exit code {code!r}")
        extra = b""
        if reason:
            code = max(code, 2)
            extra = _bytes(f"verify-gate: COULD NOT TELL - {reason.reason}\n")
        result = Flushed(code, reason)
        if not self.quiet:
            return _Plan(result, [extra] if extra else [])
        if not code and not self.backed_off:
            _remove(STATE)
        full = b"".join(data for _, data in self._records)
        plain = _terminated(b"".join(data for hidden, data in self._records if not hidden))
        if extra:
            full = _terminated(full) + extra
            plain += extra
        logged = bool(full) and not self.backed_off and self.may_log and _save(LOG, full)
        detail = LOG if logged else "unavailable"
        if not self.ready:
            if not logged and not code and not self.backed_off:
                _remove(LOG)
            if not full:
                return _Plan(result, [])
            header = "run ended before a verdict; unproven rules are listed below"
        elif fault:
            header = "the run could not be counted, so nothing in it counts as passed"
        else:
            return self._finished(result, counts, detail, plain, full)
        text = _bytes(f"verify-gate: {header} | detail: {detail}\n") + full
        return _Plan(result, [text.replace(b"\0", b"")], b"" if fault and not self.backed_off else None)

    def _finished(self, result, counts, detail, plain, full):
        state = None
        if not self.backed_off and result.code:
            if counts.digest is None:
                state = b""
            elif self.session and b"\t" not in self.session and b"\n" not in self.session:
                state = counts.state(self.session, plain)
                if detail == LOG and _matches(state):
                    return _Plan(result, [counts.unchanged(plain).replace(b"\0", b"")])
        body = plain if detail == LOG else full
        if result.code or counts.total or counts.digest is None:
            body = _terminated(body) + HINT
        text = counts.verdict(result.code, detail) + b"\n" + body
        return _Plan(result, [text.replace(b"\0", b"")], state)

    def _emit(self, plan):
        while plan.shown < len(plan.pieces):
            index = plan.shown
            self.write(2, plan.pieces[index])
            plan.shown = max(plan.shown, index + 1)

    def flush(self, code):
        if not self._plans:
            self._plans.append(self._plan(code))
        plan = self._plans[0]
        result = Flushed(max(code if _natural(code) else 2, plan.result.code), plan.result.reason)
        self._emit(plan)
        if plan.state is not None:
            if plan.state:
                _save(STATE, plan.state)
            else:
                _remove(STATE)
            plan.state = None
        if result.code == 2 and not plan.blocked:
            self.write(1, BLOCKED_LINE)
            plan.blocked = True
            self._emit(plan)
        return result
