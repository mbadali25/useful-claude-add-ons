"""CLDDEV-337. Compare two gate runs in isolated, runner-owned repositories."""
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from crew_fixtures import resolve_bash  # pylint: disable=unused-import

FIELDS = {
    "F1": "exit", "F2": "stdout", "F3": "stderr", "F4": "commands", "F5": "deferred", "F6": "excluded",
    "F7": "credited", "F8": "unmapped", "F9": "verified", "F10": "record", "F11": "timings", "F12": "passes",
    "F13": "fingerprint", "F14": "base", "F15": "reach", "F16": "log", "F17": "last-stop", "F18": "inflight",
    "F19": "lock-during", "F20": "lock-after", "F21": "environment", "F22": "cwd", "F23": "other-paths",
}
EQUAL, DIFFERS_AS_STATED, NOT_COMPARED = "EQUAL", "DIFFERS_AS_STATED", "NOT_COMPARED"
DIFFERENT, COULD_NOT_TELL = "DIFFERENT", "COULD_NOT_TELL"
WINDOWS_SIGNAL, SHELL_ONLY = "signal case on Windows", "shell-only state"
SHELL_CASES = {
    "nt": ("pass", "fail", "skip77", "unmapped", "deferred", "credited", "backed-off", "pricing", "held"),
    "posix": ("pass", "fail", "skip77", "unmapped", "deferred", "credited", "backed-off", "pricing", "held",
              "TERM", "INT", "HUP"),
}
# The sh-against-py entries arrive with the Python gate.
ENTRIES = ()


@dataclass(frozen=True)
class READ:
    """Bytes read and the number of replacements in this field."""
    data: bytes
    replaced: int = 0


@dataclass(frozen=True)
class UNREADABLE:
    """Observation failed."""
    why: str


@dataclass(frozen=True)
class Absent:
    """A successful check found nothing."""


ABSENT = Absent()
Value = READ | Absent | UNREADABLE


@dataclass(frozen=True)
class Entry:
    """One temporary exception with an expiry."""
    case: str
    field: str
    kind: str
    sh: READ | Absent | None
    py: READ | Absent | None
    reason: str
    ends: str


@dataclass(frozen=True)
class Result:
    """A mandatory verdict and any sides off their stated values."""
    kind: str
    off: tuple[str, ...] = ()


@dataclass
class Side:
    """One of two equal-length roots with an independent environment."""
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

    def baseline(self):
        """Record identical fixture inputs at HEAD before making the test edit."""
        raise NotImplementedError


@dataclass(frozen=True)
class Case:
    """Build each side and require independent exit and witness evidence."""
    name: str
    builder: Callable[[Side], None]
    exits: tuple[int, int]
    witnesses: tuple[str, str]
    absent: frozenset[str]
    kinds: tuple[str, str] = ("sh", "sh")
    args: tuple[str, ...] = ()
    stdin: bytes = b"{}"
    env: dict[str, str] = field(default_factory=dict)
    systems: tuple[str, ...] = ("nt", "posix")
    timeout: float = 120
    barrier: bool = False
    signal: str | None = None


@dataclass
class Run:
    """Raw evidence from one side, captured before cleanup."""
    command: tuple[str, ...]
    code: int
    stdout: bytes
    stderr: bytes
    trace: bytes | None
    map_bytes: bytes | None
    fields: dict[str, Value]
    ready: bool
    elapsed: float


@dataclass
class Report:
    """Per-field decisions, counts, entries and rows outside this system."""
    passed: bool
    results: dict[tuple[str, str], Result]
    counts: dict[str, int]
    runs: dict[str, tuple[Run, ...]]
    entries: tuple[Entry, ...]
    excluded: tuple[str, ...]
    text: str


def check_plants(fields):
    """Require exactly one covered set of field names."""
    raise NotImplementedError


def load_entries(entries, cases):
    """Validate the entire table before starting a gate."""
    raise NotImplementedError


def compare_field(name, sh, py, *, absent=False, entry=None) -> Result:
    """Compare shaped observations or raise for a missing decision or stale entry."""
    raise NotImplementedError


def normalise(name, value, *, root, head=None) -> Value:
    """Replace known values only in their allowed positions and count them."""
    raise NotImplementedError


def normalise_price(stdout, map_bytes, elapsed) -> tuple[READ, READ]:
    """Match rule zero's two prices against each other and the rounded-up run time."""
    raise NotImplementedError


def bash_round_trip(args):
    """Prove that the shell receives each argument unchanged before a gate launch."""
    raise NotImplementedError


def validate(side):
    """Refuse any target outside the owned, marked sandbox or nested in a checkout."""
    raise NotImplementedError


def start(side, case):
    """Launch a validated command with private home, state and temporary files."""
    raise NotImplementedError


def survivors(proc):
    """Return processes still alive in the gate's group or job."""
    raise NotImplementedError


def cleanup(path):
    """Remove the owned sandbox or report its absolute path on failure."""
    raise NotImplementedError


def run_case(case, *, entries=ENTRIES) -> Report:
    """Check both starting repositories, launches, witnesses and all fields."""
    raise NotImplementedError


def run_cases(cases, expected, *, entries=ENTRIES) -> Report:
    """Require the full system inventory and report every exception and exclusion."""
    raise NotImplementedError
