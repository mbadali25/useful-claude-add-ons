"""R-40 REPORT-ONLY production timing. Nothing in the plugin imports this module.

A matching digest binds the recorded fields together. It cannot prove who
wrote them. Require an owner receipt before using this report to act.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import crew_common
import crew_state

REPORT_ONLY = True
ELIGIBLE, QUEUED, ASK = "eligible", "queued", "ask"
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


class Decision(NamedTuple):
    """One instant's outcome and supporting evidence."""

    outcome: str
    reasons: tuple[str, ...]
    window_id: str | None = None


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _invalid_constant(_token):
    raise ValueError("non-JSON numeric constant")


def _read(path):
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return "absent", {}, ""
    except OSError as exc:
        return "unknown", {}, str(exc)
    try:
        data = json.loads(raw.decode("utf-8-sig", errors="strict"),
                          object_pairs_hook=_unique, parse_constant=_invalid_constant)
    except (ValueError, RecursionError) as exc:
        return "unknown", {}, str(exc)
    if not isinstance(data, dict):
        return "unknown", {}, "expected a JSON object"
    block = data.get("production", {})
    if not isinstance(block, dict):
        return "unknown", {}, "production must be an object"
    return "ok", block, ""


def read_policy(machine_path=None, repo_root=None) -> dict:
    """Read only machine timing values. Repo values supply diagnostics alone."""
    state, block, why = _read(crew_state.GLOBAL_CONFIG_PATH if machine_path is None
                              else machine_path)
    policy = {"state": state, "why": why, "hours": block.get("hours"),
              "windows": block.get("windows", []), "repoIgnored": []}
    if repo_root is not None:
        _, repo, problem = _read(crew_common.repo_config_file(repo_root, "config.json"))
        policy["repoIgnored"] = ["production." + k for k in crew_state.PRODUCTION_MACHINE_ONLY_KEYS
                                 if k in repo]
        if problem:
            policy["repoProblem"] = problem
    return policy


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _valid_range(span):
    if not isinstance(span, dict) or span.keys() != {"days", "start", "end"}:
        return False
    days = span["days"]
    return (isinstance(days, list) and bool(days) and all(d in _DAYS for d in days)
            and len(set(days)) == len(days) and span["start"] != span["end"]
            and all(_text(t) and _CLOCK.fullmatch(t) for t in (span["start"], span["end"])))


def _valid_hours(hours):
    return (isinstance(hours, dict) and hours.keys() == {"timezone", "ranges"}
            and _text(hours["timezone"]) and isinstance(hours["ranges"], list)
            and bool(hours["ranges"]) and all(map(_valid_range, hours["ranges"])))


def _inside(local, span):
    day = local.weekday()
    clock = f"{local.hour:02d}:{local.minute:02d}"
    start, end, days = span["start"], span["end"], span["days"]
    if start < end:
        return _DAYS[day] in days and start <= clock < end
    return ((_DAYS[day] in days and clock >= start)
            or (_DAYS[day - 1] in days and clock < end))


def _instant(value):
    if not _text(value):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def _confirmed(record):
    proof = record.get("confirmed")
    if not (isinstance(proof, dict) and _text(proof.get("by")) and _instant(proof.get("at"))):
        return False
    fields = {key: record[key] for key in ("id", "start", "end")}
    raw = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return proof.get("digest") == "sha256:" + hashlib.sha256(raw).hexdigest()


def _matches(now, windows):
    """Validate even inactive records before returning any matching windows."""
    if not isinstance(windows, list):
        return None
    seen = set()
    matches = []
    for record in windows:
        if not isinstance(record, dict) or not _text(record.get("id")):
            return None
        name = record["id"]
        start, end = _instant(record.get("start")), _instant(record.get("end"))
        if name in seen or start is None or end is None or start >= end:
            return None
        seen.add(name)
        if start <= now < end:
            matches.append((start, name, _confirmed(record)))
    return sorted(matches)


def _evaluate(now, policy):
    if policy.get("state") == "absent" or (
            policy.get("state") == "ok" and policy.get("hours") is None):
        return Decision(ASK, ("production.hours not configured",))
    if policy.get("state") != "ok":
        return Decision(ASK, ("machine config unreadable: " + policy.get("why", "unknown"),))
    hours = policy["hours"]
    if not _valid_hours(hours):
        return Decision(ASK, ("invalid production.hours",))
    name = hours["timezone"]
    try:
        zone = timezone.utc if name == "UTC" else ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return Decision(ASK, ("unresolvable production.hours timezone",))
    matches = _matches(now, policy.get("windows", []))
    if matches is None:
        return Decision(ASK, ("invalid production.windows",))
    if matches:
        reasons = tuple(f"window {key} is {'owner-confirmed' if ok else 'not owner-confirmed'}"
                        for _, key, ok in matches)
        first = next((key for _, key, ok in matches if ok), None)
        return Decision(ELIGIBLE if first else ASK, reasons, first)
    local = now.astimezone(zone)
    if any(_inside(local, span) for span in hours["ranges"]):
        return Decision(QUEUED, ("inside production hours",))
    return Decision(ELIGIBLE, ("outside production hours",))


def decide(now, policy) -> Decision:
    """Evaluate an aware instant, normalizing folds before comparing windows."""
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise TypeError("now must be a timezone-aware datetime")
    try:
        decision = _evaluate(now.astimezone(timezone.utc), policy)
    except OverflowError:
        decision = Decision(ASK, ("instant outside representable range",))
    notes = tuple(f"repo-layer {key} ignored" for key in policy.get("repoIgnored", ()))
    if policy.get("repoProblem"):
        notes += ("could not inspect repo config: " + policy["repoProblem"],)
    return decision._replace(reasons=decision.reasons + notes)
