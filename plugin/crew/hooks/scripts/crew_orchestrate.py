"""INERT until R-73. Report the plan's fix rounds and track per-ticket limits.

One step up from Haiku is Sonnet, and Fable stays Fable at the top.
The original route and one re-route consume the two route slots. Round 10
only reports a restart. The caller must record it separately.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

import crew_common

REPORT_ONLY = True
_NAMES = {
    "claude-haiku-5-5": "Haiku 5.5",
    "claude-sonnet-5-6": "Sonnet 5.6",
    "claude-opus-5-6": "Opus 5.6",
    "claude-fable-5-2": "Fable 5.2",
    # CLDDEV-281: the 5.5 pins a ticket may still carry. Rounds 1-3 keep the pin as given;
    # rounds 4-5 step up from the rung `_RUNG` maps it to.
    "claude-sonnet-5-5": "Sonnet 5.5",
    "claude-opus-5-5": "Opus 5.5",
}
LADDER = ("claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6", "claude-fable-5-2")
_RUNG = {"claude-sonnet-5-5": "claude-sonnet-5-6", "claude-opus-5-5": "claude-opus-5-6"}
LIMITS = {"route": 2, "restart": 1}
_FLAGS = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
_CLAIM_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _FLAGS
_EMPTY_RETRIES = 20


class UsageError(ValueError):
    """Invalid input, exit 2."""


class LimitReached(Exception):
    """The ticket has consumed all slots of this kind."""


def model_for_round(start_model, round):  # pylint: disable=redefined-builtin
    """Return a report only, without running a model or consuming a restart."""
    rung = _RUNG.get(start_model, start_model)
    if rung not in LADDER:
        raise UsageError(f"could not tell: unknown start model {start_model!r}")
    if not isinstance(round, int) or isinstance(round, bool) or not 1 <= round <= 10:
        raise UsageError("round must be an integer from 1 to 10")
    if round == 10:
        return {"round": round, "action": "restart", "model": None, "model_name": None,
                "reason": "record a workflow restart before restarting"}
    if round <= 3:
        model, reason = start_model, "rounds 1-3 keep the assigned model"
    elif round <= 5:
        model = LADDER[min(LADDER.index(rung) + 1, len(LADDER) - 1)]
        reason = "rounds 4-5 move one step up, capped at Fable"
    else:
        model, reason = LADDER[-1], "rounds 6-9 use Fable 5.2"
    return {"round": round, "action": "run", "model": model, "model_name": _NAMES[model], "reason": reason}


def _validate(ticket, kind):
    if not isinstance(ticket, str) or not crew_common.TICKET_ID.fullmatch(ticket):
        raise UsageError(f"invalid ticket id {ticket!r}")
    if not isinstance(kind, str) or kind not in LIMITS:
        raise UsageError(f"unknown counter {kind!r}")


def _ledger(common, ticket, create=False):
    """Check each existing component, including Windows directory junctions."""
    path = Path(common)
    for part in ("crew", "tickets", ticket, "counters"):
        path /= part
        if create:
            path.mkdir(exist_ok=True)
        try:
            info = path.lstat()
        except FileNotFoundError:
            if create:
                raise
            return None
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"unsafe counter directory {path}")
    return path


def _load(path):
    """An exclusive claim can be visible briefly before the writer fills it."""
    for _ in range(_EMPTY_RETRIES):
        fd = os.open(path, os.O_RDONLY | _FLAGS | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError(f"{path} is not a regular file")
            raw = handle.read()
        if raw:
            return json.loads(raw.decode("utf-8", "strict"))
        time.sleep(0.05)
    raise ValueError(f"{path} is empty")


def count(common, ticket, kind):
    """Read a contiguous sequence. Only an absent ledger or empty set counts as zero."""
    _validate(ticket, kind)
    ledger = _ledger(common, ticket)
    if ledger is None:
        return 0
    entries = set()
    for name in os.listdir(ledger):
        path = ledger / name
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f"{path} is not a regular file")
        if name.startswith(kind):
            entries.add(name)
    for n in range(1, len(entries) + 1):
        name = f"{kind}-{n}"
        if name not in entries:
            raise ValueError(f"gap or invalid {kind} filename, expected {name}")
        data = _load(ledger / name)
        if (not isinstance(data, dict) or data.get("kind") != kind
                or not isinstance(data.get("n"), int) or isinstance(data["n"], bool) or data["n"] != n):
            raise ValueError(f"counter does not match {name}")
    return len(entries)


def record(common, ticket, kind, note=None):
    """Claim the next slot, re-reading after a concurrent writer wins."""
    _validate(ticket, kind)
    limit = LIMITS[kind]
    for _ in range(limit + 1):
        k = count(common, ticket, kind)
        if k >= limit:
            raise LimitReached(f"{kind} limit {limit} reached ({k} recorded)")
        path = _ledger(common, ticket, create=True) / f"{kind}-{k + 1}"
        data = {"kind": kind, "n": k + 1,
                "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if note is not None:
            data["note"] = note
        raw = (json.dumps(data) + "\n").encode("utf-8")
        try:
            fd = os.open(path, _CLAIM_FLAGS, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        return k + 1
    raise ValueError(f"repeated conflicts claiming {kind}")


def _common_dir(root):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    result = subprocess.run(
        [crew_common.require_tool("git"), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True,
        timeout=crew_common.GIT_TIMEOUT, check=False)
    path = result.stdout.decode("utf-8", "strict").removesuffix("\n")
    if result.returncode or not os.path.isabs(path) or "\n" in path or not os.path.isdir(path):
        raise ValueError("cannot resolve git common directory")
    return path


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)


def _parse(argv):
    parser = _Parser(allow_abbrev=False)
    parser.add_argument("--root", default=".")
    commands = parser.add_subparsers(dest="command", required=True)
    model = commands.add_parser("model", allow_abbrev=False)
    model.add_argument("--start", required=True)
    model.add_argument("--round", type=int, required=True)
    model.add_argument("--json", action="store_true")
    commands.add_parser("tables")
    for verb in ("record", "count"):
        counter = commands.add_parser(verb, allow_abbrev=False)
        counter.add_argument("--root", default=argparse.SUPPRESS)
        counter.add_argument("--ticket", required=True)
        counter.add_argument("--kind", required=True, choices=LIMITS)
        if verb == "record":
            counter.add_argument("--note")
    return parser.parse_args(argv)


def _report(args):
    if args.command == "tables":
        print("start", *range(1, 11), sep="\t")
        for start in LADDER:
            print(start, *(model_for_round(start, n)["model_name"] or "restart"
                           for n in range(1, 11)), sep="\t")
    elif args.command == "model":
        row = model_for_round(args.start, args.round)
        print(json.dumps(row) if args.json else row["model"] or row["action"])
    else:
        _validate(args.ticket, args.kind)
        common = _common_dir(args.root)
        if args.command == "record":
            n = record(common, args.ticket, args.kind, args.note)
            print(f"recorded: {args.kind} {n} of {LIMITS[args.kind]}")
        else:
            n = count(common, args.ticket, args.kind)
            print(f"{args.kind}: {n} of {LIMITS[args.kind]}")


def main(argv=None):
    """Return 0 on success, 1 at limit, 2 for usage and 3 for uncertainty."""
    try:
        _report(_parse(argv))
    except LimitReached as exc:
        print(exc, file=sys.stderr)
        return 1
    except UsageError as exc:
        print(crew_common.one_line(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError) as exc:
        print(f"could not tell: {crew_common.one_line(exc)}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
