"""One-time move of a 0.20 crew setup onto the 1.0 layout.

    python3 crew_migrate.py [--root .] [--preview]        # default; writes nothing
    python3 crew_migrate.py [--root .] --apply            # backup, then atomic writes
    python3 crew_migrate.py [--root .] --rollback <dir>   # undo one apply, byte-identical
    python3 crew_migrate.py --global [--preview|--apply|--rollback <dir>]   # the machine file
    ... [--accept-dropped <key>]                          # repeatable; see below

What moves, and what does not:

| Source (0.20)                          | Target (1.0)                                  | Original      |
|----------------------------------------|-----------------------------------------------|---------------|
| `.crew/config.json` (schema 8)         | `.crew/crew.json` (schema 1, table below)     | kept, retireable |
| `.crew/config.json` (no schema, or 1-7) | upgraded in place, then as above            | backed up, restored |
| `~/.claude/crew/config.json` (`--global`) | rewritten in place (guards, dropped keys)  | backed up, restored |
| `.work/tickets/<ID>.md` (files mode)   | `.work/tickets/<ID>/ticket.md` + provenance   | kept          |
| `.work/cache/<ID>.md` (jira/sdp/obsidian) | `.work/tickets/<ID>/ticket.md` + provenance | kept          |
| `.crew/metrics.md`                     | `.crew/metrics.jsonl`, missing values UNKNOWN | kept          |
| `.crew/pm-journal.md`, `pm-standing.md` | `.crew/archive/<name>` (a copy)              | kept, retireable |
| `.crew/codemap/**`, anchors            | untouched                                     | untouched     |

The PM journal was only ever appended to through `pm_journal.py`; migrate
never appends to it, it copies the bytes into `.crew/archive/` whole.

Nothing a user owns is deleted or moved in place. Every target is new, and apply
refuses when a target already exists with different bytes, so the only thing
`--rollback` ever has to do is remove what apply created -- after checking the
bytes are still the ones apply wrote.

One exception, and only for a config below the current schema (no `schema` key,
or an integer 1-7): `.crew/config.json` is brought to the current schema by
`crew_upgrade.upgrade_config` -- the code `/crew:upgrade` ran -- and rewritten
in place in the same apply, before crew.json is built from it. Its original is
copied into the backup first, the manifest records it as `existed` with its
`originalSha256`, and both the in-process undo and `--rollback` write those
original bytes back. They never remove it. A block the upgrade could not
migrate is a conflict, so a half-upgraded config never reaches crew.json.

## Schema 8 (L-0725), both config layers

The upgrade rewrites the twelve `guards.<name>` keys into `guards.profile`
(`off | standard | strict`, the one needing the fewest overrides, a tie going
off, standard, strict) plus `guards.overrides`; every guard keeps the value it
had in that file. It removes the 60 keys in `crew_dropped.DROPPED` that hold
their default, and `tier` and `roles` (retired) whatever they hold. A dropped key
holding anything else is a CONFLICT -- nothing is written, each key is named
with the constant that replaces it -- until the person removes it or passes
`--accept-dropped <key>` for it; an accepted key is removed, kept in the backup
and listed in the backup's manifest (`acceptedDropped`). A key crew does not
know is carried untouched and listed as `unknown`.

`--global` does the same two rewrites to the machine file, which has no schema:
preview writes nothing; apply backs the file up under `backups/` beside it
(same `migrate-<stamp>` folder and manifest as the repo path, `scope: global`),
then replaces it atomically; `--global --rollback <dir>` restores it
byte-identically.

## crew.json schema 1 -- the whole mapping

Every top-level key of `config.json` lands somewhere. A key this table does
not name is carried whole under `unmapped.<key>` and listed in the report. A
key the 1.0 layout no longer reads is carried whole under `retired.<key>`.
Nothing is dropped, and `to_legacy()` rebuilds the original dict exactly from
crew.json alone -- that inverse is what the round-trip test asserts.

A setting 1.0 carries but no longer acts on is also said out loud: crew.json
gains a `notes` list and the report a `note` line. Today that is two cases:
`pm.authority: autonomous` -> "/crew:autopilot drives one ticket; set
autopilot.mode: plan to enable"; and any `autopilot` key -> the crew.json copy
is never read: crew reads `autopilot` from `.crew/config.json`, and the personal
keys also from `~/.claude/crew/config.json`, where the stricter value wins
(docs/crew/config-rationale.md).

| config.json (<= 7) | crew.json (1)            | Note |
|--------------------|--------------------------|------|
| `schema`           | `migratedFrom.schema`    | crew.json's own `schema` is 1 |
| `tier`             | `retired.tier`           | tiers go with the 54-agent roster |
| `roles`            | `retired.roles`          | also filtered into `agents` (see ROSTER) |
| `qa`               | `review`                 | provider walk and pins, unchanged |
| `dev`              | `dev`                    | |
| `worktree`         | `worktree`               | |
| `secondOpinion`    | `secondOpinion`          | |
| `tracker`          | `tracker.kind`           | |
| `jira`             | `tracker.jira`           | |
| `sdp`              | `tracker.sdp`            | |
| `obsidian`         | `tracker.obsidian`       | |
| `memory`           | `memory`                 | |
| `verifyGate`       | `gates.verify`           | |
| `context`          | `context`                | |
| `emergency`        | `emergency`              | |
| `notify`           | `notify`                 | |
| `platform`         | `platform`               | |
| `pm`               | `retired.pm`             | the PM agent and pulse are removed in 1.0 |
| `graph`            | `graph`                  | |
| `docs`             | `docs`                   | |
| `bitbucket`        | `mergeGate.bitbucket`    | |
| `github`           | `mergeGate.github`       | |
| `install`          | `install`                | |
| `guards`           | `guards`                 | |
| `production`       | `production`             | |
| `change`           | `change`                 | |
| `autopilot`        | `autopilot`              | never read here: `.crew/config.json` (+ machine file, §20a) |

`MAPPING` below is this table as code; a test asserts the two agree.

Standard library, plus crew's own `crew_upgrade` for a pre-0.20 config. Exit 0
on success (or a clean preview), 1 when the
migration cannot proceed (conflict, unreadable source, interrupted apply), 2 on
a usage error.
"""

import argparse
import contextlib
import copy
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import time

import crew_common
import crew_config_files
import crew_dropped
import crew_guards

CREW_SCHEMA = 1
LEGACY_SCHEMA_MAX = 8

UNKNOWN = "UNKNOWN"

# (legacy top-level key, dotted crew.json path). Order is report order.
MAPPING = (
    ("schema", "migratedFrom.schema"),
    ("tier", "retired.tier"),
    ("roles", "retired.roles"),
    ("qa", "review"),
    ("dev", "dev"),
    ("worktree", "worktree"),
    ("secondOpinion", "secondOpinion"),
    ("tracker", "tracker.kind"),
    ("jira", "tracker.jira"),
    ("sdp", "tracker.sdp"),
    ("obsidian", "tracker.obsidian"),
    ("memory", "memory"),
    ("verifyGate", "gates.verify"),
    ("context", "context"),
    ("emergency", "emergency"),
    ("notify", "notify"),
    ("platform", "platform"),
    ("pm", "retired.pm"),
    ("graph", "graph"),
    ("docs", "docs"),
    ("bitbucket", "mergeGate.bitbucket"),
    ("github", "mergeGate.github"),
    ("install", "install"),
    ("guards", "guards"),
    ("production", "production"),
    ("change", "change"),
    ("autopilot", "autopilot"),
)

# The 1.0 roster (docs/review/04-redesign.md, "Roster: 54 agents -> 4").
ROSTER = ("explorer", "reviewer", "security", "researcher")
RENAMED = {"qa-reviewer": "reviewer"}
# `pm.authority: autonomous` moves under `retired.pm` with the rest of the PM
# block and arms nothing: `/crew:autopilot` (T-0004) is the successor, off
# until `autopilot.mode: plan` is set in `.crew/config.json`. Said in the report
# and in crew.json, never dropped silently.
AUTOPILOT_NOTE = ("pm.authority: autonomous - /crew:autopilot drives one ticket; set "
                  "autopilot.mode: plan to enable (kept under retired.pm)")
# crew_autopilot.settings reads `autopilot` from `.crew/config.json` and, for the
# personal keys (crew_guards.PERSONAL_KEYS, T-0050), the machine-global file too,
# so the copy migrate writes to crew.json arms nothing (T-0105).
AUTOPILOT_FILE_NOTE = ("autopilot - the copy in crew.json is never read; crew reads autopilot "
                       "from .crew/config.json, and the personal keys also from "
                       "~/.claude/crew/config.json, where the stricter value wins "
                       "(docs/crew/config-rationale.md)")

# `LETTERS-digits`, the shape the rest of crew recognises as a ticket id, any
# prefix (crew_common.TICKET_ID, L-0509). Anchored, so it doubles as a
# path-safety check: an id that passes cannot contain a separator or `..`.
_ID_RE = crew_common.TICKET_ID
_REVIEW_ROUND_RE = re.compile(r"\br(\d+)\b")
_METRIC_FIELDS_1_0 = (
    "phases", "activeTime", "tokens", "cost", "findingsConfirmed",
    "findingsRejected", "findingsDuplicate", "scopeBlocks", "injectedChars",
    "escapedDefects",
)
JOURNAL_FILES = ("pm-journal.md", "pm-standing.md")
CONFIG_REL = ".crew/config.json"
# `crew_upgrade` lives in the crew-graph skill, two levels up from here.
UPGRADE_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir,
    "skills", "crew-graph", "scripts"))
UPGRADE_NOTE_PREFIX = "config.json upgraded from schema "
BACKUP_DIR = os.path.join(".crew", "backups")
# The same folder as the user reads it: forward slashes on every platform, as `_rel` prints.
BACKUP_DIR_SHOWN = ".crew/backups"
TMP_SUFFIX = ".crew-migrate.tmp"
# The machine file's scope: `backups/` and `config.json` beside it, no `.crew/`.
GLOBAL_BACKUP_DIR = "backups"
GLOBAL_CONFIG_REL = "config.json"

# Every path apply may write, and so every path rollback may remove. A
# manifest naming anything else was not written by this tool.
_TARGET_RE = re.compile(
    r"^(?:\.crew/crew\.json|\.crew/config\.json|\.crew/metrics\.jsonl"
    r"|\.crew/archive/(?:pm-journal|pm-standing)\.md"
    rf"|\.work/tickets/{crew_common.TICKET_ID_CORE}/(?:ticket(?:\.[a-z-]+)?\.md|provenance\.json))$")

_GLOBAL_TARGET_RE = re.compile(r"^config\.json$")

_MISSING = object()


class MigrateError(Exception):
    """A refusal the caller reports and exits 1 on."""


# ---------------------------------------------------------------- helpers

def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _read_bytes(path):
    """File bytes, or None when absent. A symlink is refused, not followed."""
    if os.path.islink(path):
        raise MigrateError(f"{path} is a symlink; refusing to read through it")
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def _rel(root, path):
    return os.path.relpath(path, root).replace(os.sep, "/")


def _is_link(path):
    """A symlink, or a Windows directory junction (which `islink` misses)."""
    isjunction = getattr(os.path, "isjunction", None)
    # pylint on 3.11 infers `isjunction` as Optional[None] (the attribute
    # doesn't exist there) and flags the call below as not-callable even
    # though it is guarded by `isjunction and`; os.path.isjunction only
    # exists on 3.12+.
    return os.path.islink(path) or bool(isjunction and isjunction(path))  # pylint: disable=not-callable


def _within(path, real_root):
    try:
        return (os.path.commonpath([os.path.normcase(path), os.path.normcase(real_root)])
                == os.path.normcase(real_root))
    except ValueError:
        return False


def contained(root, rel):
    """Absolute path for repo-relative `rel`, or MigrateError.

    Refused: an absolute path, an empty, `.` or `..` component, any existing
    component that is a symlink or junction, and a deepest existing ancestor
    whose realpath is not inside the root's realpath.
    """
    parts = rel.replace("\\", "/").split("/")
    if os.path.isabs(rel) or any(p in ("", ".", "..") for p in parts):
        raise MigrateError(f"{rel}: not a plain path inside the repository; refused")
    path = os.path.join(root, *parts)
    probe = root
    for part in parts:
        probe = os.path.join(probe, part)
        if _is_link(probe):
            raise MigrateError(f"{_rel(root, probe)} is a symlink or junction; refusing to "
                               "write or remove through it")
        if not os.path.lexists(probe):
            break
    existing = path
    while not os.path.lexists(existing):
        existing = os.path.dirname(existing)
    if not _within(os.path.realpath(existing), os.path.realpath(root)):
        raise MigrateError(f"{rel} resolves outside {root}; refused")
    return path


def _get(tree, dotted):
    node = tree
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


def _put(tree, dotted, value):
    parts = dotted.split(".")
    node = tree
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


def _json_bytes(obj):
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def atomic_write(path, data, mode=None):
    """Write `data` to `path` via a sibling temp file and `os.replace`.

    The payload is fully built before anything is opened, and the target is
    only ever replaced whole -- never truncated in place (CLAUDE.md, the
    `open(p, "w")` landmine). The temp file is created exclusively under a
    unique name, so no file already beside the target is truncated or removed.
    `mode`, when given, is set on the temp file before it replaces the target
    (mkstemp's own is 0600).
    """
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=os.path.basename(path) + ".",
                               suffix=TMP_SUFFIX)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if mode is not None:
            # a read-only temp file cannot be deleted on Windows
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        _remove(tmp)
        raise


# ---------------------------------------------------------------- config

def to_crew(legacy):
    """(crew.json dict, unmapped key list) from a legacy config dict."""
    crew = {"schema": CREW_SCHEMA, "migratedFrom": {"file": ".crew/config.json"}}
    known = {old for old, _ in MAPPING}
    for old, new in MAPPING:
        if old in legacy:
            _put(crew, new, legacy[old])
    roles = legacy.get("roles")
    if isinstance(roles, list):
        agents = []
        for role in roles:
            name = RENAMED.get(role, role) if isinstance(role, str) else None
            if name in ROSTER and name not in agents:
                agents.append(name)
        crew["agents"] = agents
    else:
        crew["agents"] = list(ROSTER)
    unmapped = [key for key in legacy if key not in known]
    if unmapped:
        crew["unmapped"] = {key: legacy[key] for key in unmapped}
    notes = migration_notes(legacy)
    if notes:
        crew["notes"] = notes
    return crew, unmapped


def migration_notes(legacy):
    """Settings 1.0 carries but does not act on, said out loud. `to_legacy`
    never reads `notes`, so the round trip is unaffected."""
    notes = []
    pm = legacy.get("pm")
    if isinstance(pm, dict) and pm.get("authority") == "autonomous":
        notes.append(AUTOPILOT_NOTE)
    if "autopilot" in legacy:
        notes.append(AUTOPILOT_FILE_NOTE)
    return notes


def to_legacy(crew):
    """The inverse of `to_crew`: rebuild the legacy dict from crew.json alone."""
    legacy = {}
    for old, new in MAPPING:
        value = _get(crew, new)
        if value is not _MISSING:
            legacy[old] = value
    for key, value in (crew.get("unmapped") or {}).items():
        legacy[key] = value
    return legacy


def _upgrade_module():
    """`crew_upgrade`, imported only when a pre-0.20 config needs it, or
    MigrateError. Never a fallback to migrating the old config unupgraded."""
    path = UPGRADE_DIR
    try:
        if path not in sys.path:
            sys.path.insert(0, path)
        import crew_upgrade  # pylint: disable=import-outside-toplevel
    except (ImportError, OSError) as exc:
        raise MigrateError(f"cannot load crew_upgrade from {path}: {exc} - a pre-0.20 "
                           "config needs it; nothing is migrated") from exc
    return crew_upgrade


def _config_bytes(cfg):
    """The bytes `crew_upgrade.run()` writes, as UTF-8 LF on every OS."""
    return (json.dumps(cfg, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _load_legacy(root):
    """(config dict, raw bytes, upgrade) -- `upgrade` is None for a config at
    LEGACY_SCHEMA_MAX, else {"from": the schema int, or None when absent}."""
    path = os.path.join(root, ".crew", "config.json")
    data = _read_bytes(path)
    if data is None:
        return None, None, None
    try:
        cfg = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise MigrateError(f".crew/config.json is not valid JSON: {exc}") from exc
    if not isinstance(cfg, dict):
        raise MigrateError(".crew/config.json is not a JSON object")
    if "schema" not in cfg:
        return cfg, data, {"from": None}
    schema = cfg.get("schema")
    if isinstance(schema, bool) or not isinstance(schema, int):
        raise MigrateError(
            f".crew/config.json schema is {schema!r}, not an integer - cannot "
            "tell which layout it is, so nothing is migrated")
    if schema > LEGACY_SCHEMA_MAX:
        raise MigrateError(
            f".crew/config.json schema {schema} is newer than {LEGACY_SCHEMA_MAX}; "
            "this migrate does not know it and refuses to guess")
    if schema <= 0:
        raise MigrateError(f".crew/config.json schema {schema} is not a schema crew ever "
                           "wrote; nothing is migrated")
    if schema < LEGACY_SCHEMA_MAX or _holds_legacy_guard_key(cfg):
        return cfg, data, {"from": schema}
    return cfg, data, None


def _tier_repeat(plan, label, raw):
    """Record a conflict, and return True, when `raw` repeats a key crew_tiers
    reads (`crew_config_files.tier_map_duplicates`). Migrate plans every write
    from the PARSED config, and `json.loads` keeps one value of a repeated key,
    so the write would turn a `conflicting` tier into whichever value survived
    (R-05 review round 5). Nothing is planned from such a file."""
    try:
        why = crew_config_files.tier_map_duplicates(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        return False
    if why:
        plan["conflicts"].append(f"{label} {why}, then preview again")
    return bool(why)


def _holds_legacy_guard_key(cfg):
    """Whether `cfg["guards"]` still carries a per-guard key (`guards.<name>`),
    which the guard rewrite owns even in a file already stamped current."""
    block = cfg.get("guards")
    return isinstance(block, dict) and any(key in crew_guards.ALL_GUARD_NAMES for key in block)


# ---------------------------------------------------------------- tickets

def _index_lines(root):
    data = _read_bytes(os.path.join(root, ".work", "INDEX.md"))
    lines = {}
    for line in (data or b"").decode("utf-8", "replace").splitlines():
        found = crew_common.TICKET_ID_SEARCH.search(line)
        if found and found.group(1) not in lines:
            lines[found.group(1)] = line.strip()
    return lines


def _cache_source(ticket_id, tracker, index_ids=()):
    """Which tracker a `.work/cache/<id>.md` came from: by the configured
    tracker, not by a `T-` prefix (L-0509), so an `L-`/`W-` id this box minted
    is not labelled jira. Under the files tracker an id INDEX holds (or a `T-`
    id, as before) is a files cache; any other id there is, as before, jira's."""
    if ticket_id.startswith("SDP-"):
        return "sdp"
    if tracker in ("jira", "sdp", "obsidian"):
        return tracker
    if ticket_id in index_ids or ticket_id.startswith("T-"):
        return "files-cache"
    return "jira"


def _ticket_candidates(root, tracker, index_ids=()):
    """[(id, source, abs path)] from the files tracker and the tracker caches,
    plus [(rel path, reason)] for every file skipped, so nothing is silent."""
    found, skipped = [], []
    for sub, kind in ((os.path.join(".work", "tickets"), "files"),
                      (os.path.join(".work", "cache"), "cache")):
        folder = os.path.join(root, sub)
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            if os.path.isdir(path) and not os.path.islink(path):
                continue
            if not name.endswith(".md"):
                skipped.append((_rel(root, path), "not a .md ticket file"))
                continue
            ticket_id = name[:-3]
            if not _ID_RE.match(ticket_id):
                skipped.append((_rel(root, path), "name is not a LETTERS-digits ticket id"))
                continue
            source = "files" if kind == "files" else _cache_source(ticket_id, tracker, index_ids)
            found.append((ticket_id, source, path))
    return found, skipped


# ---------------------------------------------------------------- metrics

def _metric_value(cell):
    if cell is None or not cell.strip():
        return UNKNOWN
    found = re.match(r"^\s*(\d+)\b", cell)
    return int(found.group(1)) if found else UNKNOWN


def metrics_rows(text):
    """(rows, skipped): one dict per table row; header/separator/prose skipped
    and counted, never parsed into a row of guesses."""
    rows, skipped = [], 0
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        if "|" not in stripped or re.fullmatch(r"[|:\-\s]+", stripped):
            skipped += 1
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        lowered = [c.lower() for c in cells]
        if "date" in lowered[:1] and any("ticket" in c for c in lowered):
            skipped += 1
            continue

        def cell(i, cells=cells):
            return cells[i] if i < len(cells) and cells[i] else None
        date = cell(0)
        ticket = cell(1)
        reviewer = cell(2)
        found = crew_common.TICKET_ID_SEARCH.search(ticket or "")
        rnd = _REVIEW_ROUND_RE.search(reviewer or "")
        row = {
            "date": date if date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else UNKNOWN,
            "ticket": ticket or UNKNOWN,
            "ticketId": found.group(1) if found else UNKNOWN,
            "reviewer": reviewer or UNKNOWN,
            "reviewRound": int(rnd.group(1)) if rnd else UNKNOWN,
            "block": _metric_value(cell(3)),
            "fix": _metric_value(cell(4)),
        }
        for name in _METRIC_FIELDS_1_0:
            row[name] = UNKNOWN
        row["source"] = {"file": ".crew/metrics.md", "line": number, "raw": line}
        rows.append(row)
    return rows, skipped


# ---------------------------------------------------------------- the plan

def build_plan(root, accept_dropped=()):
    """Read-only. Returns a plan dict; nothing on disk changes.

    `accept_dropped` names dropped keys (`crew_dropped.DROPPED`) that may be
    removed although they hold a non-default value."""
    root = os.path.abspath(root)
    plan = {"root": root, "writes": [], "conflicts": [], "notes": [], "upgrade": [],
            "retireable": [], "unmapped": [], "skipped": [], "untouched": [],
            "unknown": [], "accepted": []}
    _check_accepted(accept_dropped)

    def want(rel, data, why):
        try:
            path = contained(root, rel.replace(os.sep, "/"))
        except MigrateError as exc:
            plan["conflicts"].append(str(exc))
            return
        if os.path.lexists(path + TMP_SUFFIX):
            plan["conflicts"].append(f"{_rel(root, path + TMP_SUFFIX)}: exists - migrate "
                                     "stages through that name and will not overwrite it")
            return
        current = _read_bytes(path)
        if current is None:
            plan["writes"].append({"path": rel.replace(os.sep, "/"), "data": data, "why": why,
                                   "pre_sha256": None})
        elif current == data:
            plan["notes"].append(f"{rel.replace(os.sep, '/')}: already migrated (identical)")
        else:
            plan["conflicts"].append(
                f"{rel.replace(os.sep, '/')}: exists with different content - not overwritten")

    cfg, raw, upgrade = _load_legacy(root)
    tracker = "files"
    if cfg is None:
        if _read_bytes(os.path.join(root, ".crew", "crew.json")) is None:
            plan["notes"].append(".crew/config.json absent - no config to migrate")
    elif _tier_repeat(plan, CONFIG_REL, raw):
        pass  # neither config.json's rewrite nor crew.json is built from it
    elif upgrade is None or _plan_upgrade(plan, root, cfg, raw, upgrade, accept_dropped):
        if upgrade is not None:
            cfg = plan.pop("upgraded")
        crew, unmapped = to_crew(cfg)
        if to_legacy(crew) != cfg:
            raise MigrateError("internal: config mapping does not round-trip; refusing")
        if upgrade is not None:
            crew.setdefault("notes", []).append(
                f"{UPGRADE_NOTE_PREFIX}{upgrade['from'] or 'absent'} to {cfg['schema']} in "
                "the same apply (crew_upgrade.upgrade_config); rollback restores the original")
        plan["unmapped"] = unmapped
        plan["unknown"] = sorted(set(unknown_keys(cfg, machine=False))
                                 | set(plan.pop("upgradeUnknown", [])))
        plan["notes"].extend(crew.get("notes", []))
        tracker = cfg.get("tracker") if isinstance(cfg.get("tracker"), str) else "files"
        want(os.path.join(".crew", "crew.json"), _crew_json_bytes(root, crew),
             f"config schema {cfg['schema']} -> crew.json schema {CREW_SCHEMA}")
        plan["retireable"].append(".crew/config.json")

    index = _index_lines(root)
    by_id = {}
    candidates, skipped = _ticket_candidates(root, tracker, set(index))
    plan["skipped"].extend(skipped)
    for ticket_id, source, path in candidates:
        by_id.setdefault(ticket_id, []).append((source, path))
    for ticket_id, sources in sorted(by_id.items()):
        # A ticket already archived in Complete/ is not given a second, live
        # folder; one whose folder cannot be located refuses the apply.
        _, where, why = crew_common.locate_ticket(root, ticket_id)
        if where == crew_common.COMPLETE:
            plan["skipped"].extend((_rel(root, path), f"archived in {crew_common.ARCHIVE_DIR}/; not migrated")
                                   for _, path in sources)
            continue
        if where == crew_common.COULD_NOT_TELL:
            plan["conflicts"].append(f"could not tell where {ticket_id} lives: {why}")
            continue
        records = []
        bodies = {}
        for source, path in sources:
            body = _read_bytes(path)
            records.append({"source": source, "originalId": ticket_id,
                            "originalPath": _rel(root, path), "sha256": _sha(body)})
            bodies.setdefault(_sha(body), (source, body))
        primary_source, primary = bodies[records[0]["sha256"]]
        provenance = {"id": ticket_id, "source": primary_source,
                      "tracker": tracker, "sources": records,
                      "indexLine": index.get(ticket_id, UNKNOWN)}
        base = os.path.join(".work", "tickets", ticket_id)
        want(os.path.join(base, "ticket.md"), primary, f"ticket from {primary_source}")
        for digest, (source, body) in bodies.items():
            if digest != records[0]["sha256"]:
                want(os.path.join(base, f"ticket.{source}.md"), body,
                     f"differing copy from {source}, kept beside ticket.md")
                plan["notes"].append(f"{ticket_id}: {source} copy differs from "
                                     f"{primary_source}; both kept")
        want(os.path.join(base, "provenance.json"), _json_bytes(provenance), "provenance")

    metrics = _read_bytes(os.path.join(root, ".crew", "metrics.md"))
    if metrics is not None:
        rows, skipped_lines = metrics_rows(metrics.decode("utf-8-sig", "replace"))
        payload = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        want(os.path.join(".crew", "metrics.jsonl"), payload.encode("utf-8"),
             f"{len(rows)} metric rows ({skipped_lines} header/prose lines skipped)")

    for name in JOURNAL_FILES:
        data = _read_bytes(os.path.join(root, ".crew", name))
        if data is not None:
            want(os.path.join(".crew", "archive", name), data, "PM journal archived (copy)")
            plan["retireable"].append(f".crew/{name}")

    codemap = os.path.join(root, ".crew", "codemap")
    if os.path.isdir(codemap):
        count = sum(len(files) for _, _, files in os.walk(codemap))
        plan["untouched"].append(f".crew/codemap/ ({count} files, anchors unchanged)")
    interrupted, unknown = scan_backups(root)
    if interrupted:
        plan["conflicts"].append(
            f"interrupted apply at {interrupted} - run --rollback {interrupted} first")
    for entry in unknown:
        plan["conflicts"].append(
            f"could not tell whether an apply was interrupted: {entry}"
            " - fix or remove it, then preview again")
    return plan


def _plan_upgrade(plan, root, cfg, raw, upgrade, accept_dropped=()):
    """The pre-0.20 stage. Puts `config.json`'s in-place write first in
    `plan["writes"]` and the upgraded dict under `plan["upgraded"]`, and
    returns True; or records a conflict, writes nothing, and returns False."""
    crew_upgrade = _upgrade_module()
    current = crew_upgrade.crew_state.SCHEMA_CURRENT
    if current != LEGACY_SCHEMA_MAX:
        raise MigrateError(f"internal: crew_upgrade's current schema is {current}, "
                           f"migrate maps {LEGACY_SCHEMA_MAX}; refusing")
    upgraded, notes = crew_upgrade.upgrade_config(copy.deepcopy(cfg), accept_dropped)
    headline = crew_upgrade._absent_global_headline(notes)  # pylint: disable=protected-access
    lines = crew_upgrade._config_lines(notes)  # pylint: disable=protected-access
    plan["upgrade"].extend(line for line in ([headline] if headline else []) + lines if line)
    if notes["unmigrated"]:
        plan["conflicts"].append(
            ".crew/config.json: the upgrade left these blocks unmigrated (wrong "
            f"type, left as written): {', '.join(notes['unmigrated'])} - fix them by hand, "
            "then preview again")
        return False
    if _refuse_dropped(plan, ".crew/config.json", crew_upgrade, notes):
        return False
    plan["accepted"] = list(notes["acceptedDropped"])
    plan["upgradeUnknown"] = list(notes.get("unknown", []))
    path = contained(root, CONFIG_REL)
    if os.path.lexists(path + TMP_SUFFIX):
        plan["conflicts"].append(f"{CONFIG_REL}{TMP_SUFFIX}: exists - migrate stages "
                                 "through that name and will not overwrite it")
        return False
    data = _config_bytes(upgraded)
    plan["writes"].insert(0, {
        "path": CONFIG_REL, "data": data,
        "why": f"upgrade: schema {upgrade['from'] or 'absent'} -> {current} "
               "(crew_upgrade.upgrade_config)",
        "pre_sha256": _sha(raw), "replaces": True, "original": raw})
    # crew.json is built from the config AS WRITTEN (sorted keys), the dict a
    # re-run reads back, so a second apply plans byte-identical crew.json.
    plan["upgraded"] = json.loads(data.decode("utf-8"))
    return True


def _crew_json_bytes(root, crew):
    """crew.json's bytes. After a pre-0.20 apply, config.json is current and
    a re-run no longer knows it was upgraded, so the crew.json on disk carries
    one upgrade note this run cannot produce. When that is the ONLY difference,
    plan the on-disk bytes, so a second apply is a no-op, not a conflict."""
    data = _json_bytes(crew)
    current = _read_bytes(os.path.join(root, ".crew", "crew.json"))
    if current is None or current == data:
        return data
    try:
        notes = json.loads(current.decode("utf-8")).get("notes")
    except (ValueError, UnicodeDecodeError, AttributeError):
        return data
    if not isinstance(notes, list):
        return data  # a malformed crew.json stays a conflict, never a crash
    upgrade_notes = [n for n in notes if isinstance(n, str)
                     and n.startswith(UPGRADE_NOTE_PREFIX)]
    if len(upgrade_notes) != 1:
        return data
    with_note = dict(crew, notes=list(crew.get("notes", [])) + upgrade_notes)
    return _json_bytes(with_note) if _json_bytes(with_note) == current else data


# ---------------------------------------------------------------- schema 8

def _check_accepted(names):
    """MigrateError unless every `--accept-dropped` name is a droppable key.
    `tier` and `roles` are retired and need no accepting."""
    bad = [key for key in names if key not in crew_dropped.DROPPED
           or crew_dropped.DROPPED[key][1].startswith("retired:")]
    if bad:
        raise MigrateError("--accept-dropped names " + ", ".join(sorted(bad))
                           + ", which is not a key migrate drops "
                           "(crew_dropped.DROPPED, minus tier and roles)")


def _refuse_dropped(plan, label, crew_upgrade, notes):
    """Record a conflict for every dropped key that holds a non-default value
    nobody accepted losing, naming the constant that replaces it. The value
    itself is never printed: it may be a secret or a path. True if any."""
    refused = crew_upgrade.refused_drops(notes)
    for key, constant in refused:
        plan["conflicts"].append(
            f"{label}: {key} holds a non-default value, and that setting no longer "
            f"has any effect (now {constant}) - remove the key, or pass "
            f"--accept-dropped {key} to let migrate remove it (the backup keeps it)")
    return bool(refused)


def unknown_keys(cfg, machine):
    """Dotted keys in `cfg` that crew's key set does not name, each at the
    shallowest unknown level (`platform.tools`, not its fifteen leaves). They
    are carried untouched and reported; none is ever deleted. `machine` adds
    the machine-only keys to the set that is known."""
    import crew_config  # pylint: disable=import-outside-toplevel
    # pylint: disable=protected-access
    known = dict(crew_config._leaf_items(crew_config.default_config()))
    if machine:
        known.update(dict(crew_config._leaf_items(crew_config.default_global_config())))
    prefixes = {leaf[:i] for leaf in known for i in range(1, len(leaf) + 1)}
    found = []
    for parts, _value in crew_config._leaf_items(cfg):
        if crew_config._known_leaf(parts, known):
            continue
        for i in range(1, len(parts) + 1):
            if parts[:i] not in prefixes:
                dotted = ".".join(parts[:i])
                if dotted not in found:
                    found.append(dotted)
                break
    # pylint: enable=protected-access
    return sorted(found)


def global_config_path():
    """The machine file: `crew_state.GLOBAL_CONFIG_PATH`."""
    return _upgrade_module().crew_state.GLOBAL_CONFIG_PATH


def build_global_plan(path=None, accept_dropped=()):
    """Read-only plan for the machine file (`~/.claude/crew/config.json`).

    The same two rewrites as the repo layer (guards into a profile plus
    overrides; the dropped keys), no schema and no crew.json. One write at most,
    the file replaced in place; nothing is written when nothing changes."""
    _check_accepted(accept_dropped)
    path = os.path.abspath(path or global_config_path())
    root = os.path.dirname(path)
    plan = {"scope": "global", "root": root, "path": path, "writes": [], "conflicts": [],
            "notes": [], "upgrade": [], "retireable": [], "unmapped": [], "skipped": [],
            "untouched": [], "unknown": [], "accepted": []}
    try:
        raw = _read_bytes(path)
    except OSError as exc:
        raise MigrateError(f"cannot read {path}: {_why(exc)}; nothing is migrated") from exc
    if raw is None:
        plan["notes"].append(f"{path} absent - no machine config to migrate")
    else:
        _plan_global_file(plan, path, raw, accept_dropped)
    interrupted, unknown = scan_backups(root, GLOBAL_BACKUP_DIR, GLOBAL_BACKUP_DIR)
    if interrupted:
        plan["conflicts"].append(
            f"interrupted apply at {interrupted} - run --global --rollback "
            f"{os.path.join(root, interrupted)} first")
    for entry in unknown:
        plan["conflicts"].append(
            f"could not tell whether an apply was interrupted: {entry}"
            " - fix or remove it, then preview again")
    return plan


def _plan_global_file(plan, path, raw, accept_dropped):
    try:
        cfg = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise MigrateError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(cfg, dict):
        raise MigrateError(f"{path} is not a JSON object")
    crew_upgrade = _upgrade_module()
    out, notes = crew_upgrade.upgrade_global(cfg, accept_dropped)
    plan["upgrade"].extend(crew_upgrade.schema8_lines(notes))
    plan["unknown"] = sorted(set(unknown_keys(out, machine=True)) | set(notes["unknown"]))
    if notes["unmigrated"]:
        plan["conflicts"].append(
            f"{path}: these blocks are the wrong type and were left as written: "
            f"{', '.join(notes['unmigrated'])} - fix them by hand, then preview again")
    _refuse_dropped(plan, path, crew_upgrade, notes)
    if plan["conflicts"]:
        return
    if out == cfg:
        plan["notes"].append(f"{path}: already migrated (nothing to change)")
        return
    if _tier_repeat(plan, path, raw):
        return
    repeated = crew_config_files.repeated_key(raw)
    if repeated:
        # CLDDEV-171 review 3: the run-approval reader reads a machine file
        # that repeats ANY key as off; this rewrite keeps one value per key,
        # so it would hand that reader a clean file it reads as on.
        plan["conflicts"].append(
            f"{path} holds a {repeated}; a rewrite keeps only one of its values, "
            "and the run-approval reader reads a file with a repeated key as off. "
            "Fix the duplicate by hand, then preview again")
        return
    if os.path.lexists(path + TMP_SUFFIX):
        plan["conflicts"].append(f"{path}{TMP_SUFFIX}: exists - migrate stages through that "
                                 "name and will not overwrite it")
        return
    plan["accepted"] = list(notes["acceptedDropped"])
    plan["writes"].append({
        "path": GLOBAL_CONFIG_REL,
        "data": (json.dumps(out, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        "why": "machine file: guards profile, dropped keys (crew_upgrade.upgrade_global)",
        "pre_sha256": _sha(raw), "replaces": True, "original": raw})


def render_plan(plan, mode):
    out = [f"crew migrate {mode}: {plan.get('path', plan['root'])}"]
    for item in plan["writes"]:
        verb = "upgrade" if item.get("replaces") else "write"
        out.append(f"  {verb}  {item['path']}  ({item['why']})")
    for line in plan.get("upgrade", []):
        out.append(f"  upgrade  {line}")
    for note in plan["notes"]:
        out.append(f"  note   {note}")
    for key in plan["unmapped"]:
        out.append(f"  unmapped  config key '{_shown(key)}' carried under crew.json unmapped.{_shown(key)}")
    for key in plan.get("unknown", []):
        out.append(f"  unknown  {_shown(key)} (crew does not read it; carried untouched)")
    for rel, why in plan["skipped"]:
        out.append(f"  skip   {rel}: {why}")
    for rel in plan["untouched"]:
        out.append(f"  keep   {rel}")
    for rel in plan["retireable"]:
        out.append(f"  retireable  {rel} (left in place; remove by hand once 1.0 is settled)")
    for conflict in plan["conflicts"]:
        out.append(f"  CONFLICT  {conflict}")
    out.append(f"{len(plan['writes'])} write(s), {len(plan['conflicts'])} conflict(s)")
    return "\n".join(out)


# ---------------------------------------------------------------- apply

def _manifest_path(backup):
    return os.path.join(backup, "manifest.json")


def _escape(text):
    """One printable line: control characters in a file name are escaped."""
    return "".join(ch if ch.isprintable() else repr(ch)[1:-1] for ch in str(text))


def _why(exc):
    return _escape(exc.strerror or exc)


def _read_regular(path):
    """The bytes of a regular file, or None when `path` is not one at open time.

    Opened non-blocking and without following a link, then checked with `fstat`
    on the descriptor itself: a manifest swapped for a FIFO after the `lstat`
    can neither block the report nor be followed."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            return None
        return fh.read()


def _classify_backup(root, folder, name):
    """One `.crew/backups` entry: ("skip"|"interrupted"|"unknown", detail)."""
    path = os.path.join(folder, name)
    rel = _escape(_rel(root, path))
    try:
        info = os.lstat(path)
    except OSError as exc:
        return "unknown", f"{rel}: {_why(exc)}"
    if stat.S_ISREG(info.st_mode):
        return "skip", ""
    if stat.S_ISLNK(info.st_mode) or _is_link(path):
        return "unknown", f"{rel}: symlink or junction, not a backup folder"
    if not stat.S_ISDIR(info.st_mode):
        return "unknown", f"{rel}: not a regular file or directory"
    manifest = _manifest_path(path)
    try:
        minfo = os.lstat(manifest)
    except FileNotFoundError:
        return "skip", ""
    except OSError as exc:
        return "unknown", f"{rel}: {_why(exc)}"
    if not stat.S_ISREG(minfo.st_mode) or _is_link(manifest):
        return "unknown", f"{rel}: manifest.json is a symlink or not a regular file"
    try:
        data = _read_regular(manifest)
    except OSError as exc:
        return "unknown", f"{rel}: manifest.json {_why(exc)}"
    if data is None:
        return "unknown", f"{rel}: manifest.json is not a regular file"
    try:
        state = json.loads(data).get("state")
    except (ValueError, AttributeError):
        return "interrupted", rel
    if state not in ("applied", "rolled-back"):
        return "interrupted", rel
    return "skip", ""


def _shown(text):
    """`text` with every non-printable character escaped: a config key is
    whatever a file holds, and these lines reach a terminal (`completion_audit.
    shown`, the helper `crew_config._escaped` uses)."""
    from completion_audit import shown  # pylint: disable=import-outside-toplevel
    return shown(text)


def scan_backups(root, backup_dir=None, shown=None):
    """Walk `.crew/backups`. Returns (interrupted, unknown): the relative path
    of the first backup whose write never finished (else None), and a list of
    "<path>: <why>" for every entry that could not be read. A file or a folder
    without a manifest is not a backup and is skipped; only an absent
    `.crew/backups` means "nothing here". An entry that cannot be read is never
    reported as "nothing interrupted"."""
    backup_dir = BACKUP_DIR if backup_dir is None else backup_dir
    shown = BACKUP_DIR_SHOWN if shown is None else shown
    folder = os.path.join(root, backup_dir)
    try:
        names = sorted(os.listdir(folder))
    except OSError as exc:
        # Windows raises WinError 267, not FileNotFoundError, for a dangling link.
        if os.path.lexists(folder) and not os.path.exists(folder):
            return None, [f"{shown}: a link to a missing target"]
        if isinstance(exc, FileNotFoundError):
            return None, []
        return None, [f"{shown}: {_why(exc)}"]
    interrupted = None
    unknown = []
    for name in names:
        verdict, detail = _classify_backup(root, folder, name)
        if verdict == "interrupted" and interrupted is None:
            interrupted = detail
        elif verdict == "unknown":
            unknown.append(detail)
    return interrupted, unknown


def _new_backup_dir(root, backup_dir=None):
    backup_dir = BACKUP_DIR if backup_dir is None else backup_dir
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    base = os.path.join(root, backup_dir, f"migrate-{stamp}")
    path, n = base, 1
    while os.path.exists(path):
        n += 1
        path = f"{base}-{n}"
    return path


def _missing_dirs(root, rels):
    """Directories apply will create, deepest first, so rollback can remove them."""
    made = set()
    for rel in rels:
        parent = os.path.dirname(os.path.join(root, rel))
        while parent and parent != root and not os.path.isdir(parent):
            made.add(parent)
            parent = os.path.dirname(parent)
    return sorted((_rel(root, p) for p in made), key=lambda p: -p.count("/"))


def apply_plan(plan):
    """Back up, then make every write land or none of them.

    Order: (1) the backup directory and a `prepared` manifest naming every
    target, its absence, and the sha256 about to be written; (2) every payload
    staged as a sibling temp file; (3) manifest -> `committing`; (4) one
    `os.replace` per target; (5) manifest -> `applied`. An exception in (2)-(4)
    undoes whatever landed and removes the temps before re-raising, so the tree
    is the old one; a landed file edited since it landed is left as it is and
    named, as `--rollback` would refuse it. A hard kill in (4) leaves the manifest at `committing`,
    which every later run reports, and `--rollback` finishes the undo.

    Every target is resolved inside the repository before it is touched, its
    temp is created with O_EXCL (an existing file of that name is an error,
    never truncated), and immediately before each replace the target is
    re-read and compared with the pre-state the plan recorded: a file that
    appeared since the plan was built aborts the apply and undoes it.
    """
    if plan["conflicts"]:
        raise MigrateError("refusing to apply with conflicts:\n  " + "\n  ".join(plan["conflicts"]))
    root = plan["root"]
    if not plan["writes"]:
        return None
    scope = plan.get("scope", "repo")
    backup = _new_backup_dir(root, GLOBAL_BACKUP_DIR if scope == "global" else BACKUP_DIR)
    contained(root, _rel(root, backup))
    os.makedirs(backup)
    if scope == "global":
        sources = [GLOBAL_CONFIG_REL]
    else:
        sources = [".crew/config.json", ".crew/metrics.md"] + [f".crew/{n}" for n in JOURNAL_FILES]
    for rel in sources:
        data = _read_bytes(os.path.join(root, rel))
        if data is not None:
            atomic_write(os.path.join(backup, "sources", rel), data)
    rels = [w["path"] for w in plan["writes"] if not w.get("replaces")]
    manifest = {
        "tool": "crew_migrate", "crewSchema": CREW_SCHEMA, "state": "prepared",
        "scope": scope, "acceptedDropped": list(plan.get("accepted", [])),
        "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "createdDirs": _missing_dirs(root, rels),
        "targets": [_manifest_target(w) for w in plan["writes"]],
    }
    atomic_write(_manifest_path(backup), _json_bytes(manifest))

    staged, landed = [], []
    locks = contextlib.ExitStack()
    try:
        for item in plan["writes"]:
            os.makedirs(os.path.dirname(contained(root, item["path"])), exist_ok=True)
            path = contained(root, item["path"])
            # A replaced config.json keeps its own permission bits (a 0600
            # file stays 0600); a created file is 0666 less the umask.
            mode = _mode_of(path) if item.get("replaces") else None
            try:
                fd = os.open(path + TMP_SUFFIX,
                             os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0))
            except FileExistsError as exc:
                raise MigrateError(f"{item['path']}{TMP_SUFFIX} appeared since the plan was "
                                   "built; not overwritten, and this apply is undone") from exc
            staged.append((item, path))
            with os.fdopen(fd, "wb") as fh:
                fh.write(item["data"])
                fh.flush()
                os.fsync(fh.fileno())
            # os.open made it 0777 less the umask; dropping the execute bits
            # leaves 0666 less the umask without reading the umask.
            staged_mode = _mode_of(path + TMP_SUFFIX)
            if mode is None and staged_mode is not None:
                mode = staged_mode & 0o666
            if mode is not None:
                os.chmod(path + TMP_SUFFIX, mode)
        manifest["state"] = "committing"
        atomic_write(_manifest_path(backup), _json_bytes(manifest))
        _lock_replaced(locks, root, plan["writes"], scope)
        for item, path in staged:
            _check_pre_state(root, item)
            os.replace(path + TMP_SUFFIX, path)
            landed.append((item, path))
        manifest["state"] = "applied"
        atomic_write(_manifest_path(backup), _json_bytes(manifest))
    except BaseException:
        left = _undo_landed(landed)
        for _, path in staged:
            _remove(path + TMP_SUFFIX)
        _prune_dirs(root, manifest["createdDirs"])
        manifest["state"] = "rolled-back"
        manifest["note"] = "apply raised; undone in-process"
        if left:
            manifest["note"] += "; edited since apply, left as is: " + ", ".join(left)
            print("crew migrate: edited since apply, not removed or restored; resolve by hand:\n  "
                  + "\n  ".join(left), file=sys.stderr)
        atomic_write(_manifest_path(backup), _json_bytes(manifest))
        raise
    finally:
        locks.close()
    return backup


def _lock_replaced(stack, root, writes, scope):
    """Take, on `stack`, the lock the config writer takes for every file this
    apply replaces, so its pre-state check and its `os.replace` cannot straddle
    another writer's edit (the check re-reads under the lock). The machine file
    uses `machine_lock`, the repo's config.json the plain `Lock`. A held lock is
    a refusal that undoes the apply. Released by the caller on every exit."""
    for item in writes:
        if not item.get("replaces"):
            continue
        path = contained(root, item["path"])
        lock = (crew_config_files.machine_lock(path) if scope == "global"
                else crew_config_files.Lock(path))
        try:
            stack.enter_context(lock)
        except crew_config_files.Busy as exc:
            raise MigrateError(f"{item['path']}: {exc}; nothing written, and this apply "
                               "is undone") from exc


def _undo_landed(landed):
    """Undo each landed write whose file still holds the bytes apply wrote,
    as `--rollback` does: restore a replaced config.json, remove a created
    file. A file edited since it landed is left as it is -- restoring or
    removing it would lose that edit -- and its path is returned."""
    left = []
    for item, path in landed:
        current = _read_bytes(path)
        if current is None and not item.get("replaces"):
            continue
        if current is None or _sha(current) != _sha(item["data"]):
            left.append(item["path"])
        elif item.get("replaces"):
            atomic_write(path, item["original"], _mode_of(path))
        else:
            _remove(path)
    return left


def _manifest_target(write):
    """A created file is `existed: False`; the one file apply replaces
    (a pre-0.20 config.json) is `existed: True` with its original's hash."""
    if write.get("replaces"):
        return {"path": write["path"], "existed": True, "sha256": _sha(write["data"]),
                "originalSha256": write["pre_sha256"]}
    return {"path": write["path"], "existed": False, "sha256": _sha(write["data"])}


def _check_pre_state(root, item):
    current = _read_bytes(contained(root, item["path"]))
    now = None if current is None else _sha(current)
    if now != item.get("pre_sha256"):
        raise MigrateError(f"{item['path']} changed since the plan was built; not "
                           "overwritten, and this apply is undone")


def _mode_of(path):
    """The permission bits of `path`, or None when it cannot be read."""
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        return None


def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _prune_dirs(root, rels):
    for rel in rels:
        try:
            os.rmdir(os.path.join(root, rel))
        except OSError:
            pass


def _existed_ok(rel, target, config_rel=CONFIG_REL):
    """config.json is the one target apply replaces: it must say `existed`
    and carry its original's hash. Every other target must not, or rollback
    would restore bytes over a file it should remove -- or remove a config."""
    if rel == config_rel:
        return target.get("existed") is True and isinstance(target.get("originalSha256"), str)
    return target.get("existed", False) is False


def _manifest_entries(root, manifest, scope="repo"):
    """([(target, abs path)], [dir rel]) from a manifest, or MigrateError
    before anything is removed. A target must be a path apply writes, resolve
    inside the repository and pass through no symlink; a created directory
    must be an ancestor of one of those targets."""
    targets = manifest.get("targets")
    if not isinstance(targets, list):
        raise MigrateError("manifest has no targets list; refused")
    out = []
    for target in targets:
        rel = target.get("path") if isinstance(target, dict) else None
        target_re = _GLOBAL_TARGET_RE if scope == "global" else _TARGET_RE
        config_rel = GLOBAL_CONFIG_REL if scope == "global" else CONFIG_REL
        if (not isinstance(rel, str) or not target_re.match(rel)
                or not isinstance(target.get("sha256"), str)
                or not _existed_ok(rel, target, config_rel)):
            raise MigrateError(f"manifest names {rel!r}, which migrate never writes; "
                               "refusing the whole rollback")
        out.append((target, contained(root, rel)))
    dirs = manifest.get("createdDirs", [])
    rels = [t["path"] for t, _ in out]
    for rel in dirs if isinstance(dirs, list) else [None]:
        if not isinstance(rel, str) or not any(r.startswith(rel + "/") for r in rels):
            raise MigrateError(f"manifest createdDirs names {rel!r}, which no target is in; "
                               "refusing the whole rollback")
        contained(root, rel)
    return out, dirs


def rollback(root, backup, scope="repo"):
    """Undo one apply. Refuses, changing nothing, if any file apply wrote has
    been edited since -- removing a file someone changed is data loss.

    `scope` is "repo" (`root` is the repository) or "global" (`root` is the
    machine file's folder, `~/.claude/crew`); a backup made in the other scope
    is refused."""
    root = os.path.abspath(root)
    backup = backup if os.path.isabs(backup) else os.path.join(root, backup)
    shown = GLOBAL_BACKUP_DIR if scope == "global" else BACKUP_DIR_SHOWN
    backups = os.path.realpath(os.path.join(
        root, GLOBAL_BACKUP_DIR if scope == "global" else BACKUP_DIR))
    real_backup = os.path.realpath(backup)
    if real_backup == backups or not _within(real_backup, backups):
        raise MigrateError(f"{backup} is not a backup under {shown}; refused")
    contained(root, _rel(root, backup))
    if not os.path.isdir(real_backup):
        raise MigrateError(f"{backup} is not a migrate backup (not a directory); refused")
    try:
        data = _read_bytes(_manifest_path(backup))
    except OSError as exc:
        raise MigrateError(f"cannot read {_manifest_path(backup)}: {_why(exc)}") from exc
    if data is None:
        raise MigrateError(f"no manifest.json in {backup}")
    try:
        manifest = json.loads(data)
    except ValueError as exc:
        raise MigrateError(f"{_manifest_path(backup)} is not valid JSON: {exc}") from exc
    if not isinstance(manifest, dict):
        raise MigrateError(f"{_manifest_path(backup)} is not a manifest")
    made_in = manifest.get("scope", "repo")
    if made_in != scope:
        raise MigrateError(f"{backup} is a {made_in} backup; "
                           + ("pass --global to roll it back" if made_in == "global"
                              else "roll it back without --global"))
    if manifest.get("state") == "rolled-back":
        return []
    targets, dirs = _manifest_entries(root, manifest, scope)
    with contextlib.ExitStack() as locks:
        # The config writer's lock is held from the edited-since check to the
        # last restore, so a concurrent edit cannot land between the hash read
        # and the replace and then be overwritten.
        _lock_replaced(locks, root, [{"path": t["path"], "replaces": True}
                                     for t, _ in targets if t.get("existed")], scope)
        originals = _backed_up_originals(backup, targets)
        edited = []
        for target, path in targets:
            current = _read_bytes(path)
            if target.get("existed"):
                if current is None or _sha(current) not in (target["sha256"],
                                                            target["originalSha256"]):
                    edited.append(target["path"])
            elif current is not None and _sha(current) != target["sha256"]:
                edited.append(target["path"])
        if edited:
            raise MigrateError("edited since apply, not removed or restored; resolve by hand:\n  "
                               + "\n  ".join(edited))
        removed = []
        for target, path in targets:
            staged = _read_bytes(path + TMP_SUFFIX)
            if staged is not None and _sha(staged) == target["sha256"]:
                os.remove(path + TMP_SUFFIX)
            if target.get("existed"):
                if _sha(_read_bytes(path)) == target["sha256"]:
                    atomic_write(path, originals[target["path"]], _mode_of(path))
                    removed.append(("restored", target["path"]))
            elif os.path.exists(path):
                os.remove(path)
                removed.append(("removed", target["path"]))
        _prune_dirs(root, dirs)
        manifest["state"] = "rolled-back"
        atomic_write(_manifest_path(backup), _json_bytes(manifest))
        return removed


def _backed_up_originals(backup, targets):
    """{rel: original bytes} for each replaced target, read from the backup
    and checked against the manifest's `originalSha256` before anything
    changes -- a forged or damaged backup is never written over a config."""
    originals = {}
    for target, _path in targets:
        if not target.get("existed"):
            continue
        data = _read_bytes(os.path.join(backup, "sources", *target["path"].split("/")))
        if data is None or _sha(data) != target["originalSha256"]:
            raise MigrateError(f"{target['path']}: the backed-up original does not match "
                               "the manifest's originalSha256; refusing the whole rollback")
        originals[target["path"]] = data
    return originals


# ---------------------------------------------------------------- main

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".")
    parser.add_argument("--global", dest="machine", action="store_true",
                        help="migrate the machine file (~/.claude/crew/config.json), "
                             "not the repository")
    parser.add_argument("--accept-dropped", action="append", default=[], metavar="KEY",
                        help="let a dropped key that holds a non-default value be removed "
                             "(repeatable; the backup keeps it)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="show the plan; write nothing (default)")
    mode.add_argument("--apply", action="store_true", help="back up, then write atomically")
    mode.add_argument("--rollback", metavar="BACKUP_DIR", help="undo one apply")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    try:
        if args.machine:
            return _main_global(args)
        if args.rollback:
            done = rollback(root, args.rollback)
            removed = [rel for verb, rel in done if verb == "removed"]
            print(f"crew migrate rollback: removed {len(removed)} file(s) apply created")
            for verb, rel in done:
                print(f"  {verb}  {rel}")
            return 0
        plan = build_plan(root, args.accept_dropped)
        if not args.apply:
            print(render_plan(plan, "preview (nothing written)"))
            return 1 if plan["conflicts"] else 0
        print(render_plan(plan, "apply"))
        backup = apply_plan(plan)
        if backup is None:
            print("nothing to write")
        else:
            print(f"backup: {_rel(root, backup)}  (undo: --rollback {_rel(root, backup)})")
        return 0
    except MigrateError as exc:
        print(f"crew migrate: {exc}", file=sys.stderr)
        return 1


def _main_global(args):
    """`--global`: the machine file. Same exit codes as the repo path."""
    path = os.path.abspath(global_config_path())
    root = os.path.dirname(path)
    if args.rollback:
        done = rollback(root, args.rollback, scope="global")
        print(f"crew migrate rollback (machine file): {len(done)} file(s) restored")
        for verb, rel in done:
            print(f"  {verb}  {rel}")
        return 0
    plan = build_global_plan(path, args.accept_dropped)
    if not args.apply:
        print(render_plan(plan, "preview (nothing written)"))
        return 1 if plan["conflicts"] else 0
    print(render_plan(plan, "apply"))
    backup = apply_plan(plan)
    if backup is None:
        print("nothing to write")
    else:
        print(f"backup: {backup}  (undo: --global --rollback {backup})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
