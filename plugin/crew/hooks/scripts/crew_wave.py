"""`/crew:autopilot wave`: an owner-designed set of approved tickets, run as
parallel lanes, one isolated worktree each (T-0029).

    python3 crew_wave.py set --root . --slug <s> --tickets <id>... [--deps <id>=<id>,<id>|none]
    python3 crew_wave.py plan --root . [--set <slug> | --tickets <id>...] [--json]
    python3 crew_wave.py start --root . --set <slug> [--json]
    python3 crew_wave.py lane-init --root . --main <main checkout> --set <slug> --ticket <id>
    python3 crew_wave.py lane-prompt --root . --set <slug> --ticket <id> [--resume-round N]
    python3 crew_wave.py lane-done --main <main checkout> --set <slug> --ticket <id>
                                   --state clean|findings|question|failed --reason <text>
    python3 crew_wave.py collect --root . --set <slug> [--json]
    python3 crew_wave.py cleanup --root . --set <slug> [--json]

## The shape

Design is the main session's: `/crew:brainstorm`, `/crew:spec`, `/crew:plan`
per ticket, then `set` records `.work/autopilot/<slug>.json`. Approval is the
owner's own group approval (T-0024). `plan` is read-only: per ticket
`eligible` or `refused: <reason>`, the lanes of this wave, the later waves and
the landing order. `start` writes one lane file per wave-1 lane under
`.work/autopilot/<slug>/lanes/<id>.json` and prints one launch per lane: an
`Agent`, `isolation: worktree`, prompt from `lane-prompt`. It places no
worktree and launches nothing. Each lane's first command is `lane-init`, in
its isolated worktree; `lane-done` writes its one terminal state; `collect`
reports the whole wave to the owner in one batch. `cleanup` removes a lane's
worktree and branch only once its branch is on origin's default branch and
the worktree is clean with nothing untracked -- `git worktree remove` without
`--force`, `git branch -d`, never `-D` -- and keeps and names everything else.

## Why `isolation: worktree`, and why the checks in lane-init

The Step 1 spike (`.work/tickets/T-0029/spike.md`) measured the scope guard's
payload: an `Agent` with `isolation: worktree` carries `agent_type` and a
`cwd` that is its own worktree; one without isolation carries the MAIN
checkout's `cwd`, so its writes into a lane worktree were judged against the
wrong ticket and allowed. So a lane is only ever an isolated `Agent`
(owner, 2026-09-26), and `lane-init` refuses to run anywhere else: in the
main checkout, outside `<main>/.claude/worktrees/`, or in a worktree another
lane file names. `.crew/config.json` is untracked, so a fresh worktree has
none and the guard reads `off` there: `lane-init` copies it in and refuses
unless the guard would enforce `block` in that worktree.

## Never, at any setting

A lane never accepts or rejects a review, never approves a plan, and never
merges; the rendered prompt carries none of those commands. The scope
guard's subagent never-list (T-0029 Step 7) is review harness and lands
separately (T-0087): until it does, only the prompt stops a lane's accept,
reject or admin merge (`crew_ticket.py approve` is refused already). The wave refuses to run
at all unless `scope.mode` is `block` for every lane ticket
(`scope-not-enforcing`). Anything that cannot be told -- a set file, a lane
file, an INDEX row, a dependency, an approval -- is a refusal or `unknown`,
never the permissive answer.
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

import crew_autopilot
import crew_common
import crew_config
import crew_contract
import crew_coord
import crew_load
import crew_state
import crew_ticket
import crew_value
import review_ledger

# A wave set's slug (T-0012's grammar).
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
WAVE_ARGS = ("wave takes nothing, `--set <slug>` ([a-z0-9][a-z0-9-]{0,63}), or one or more "
             "ticket ids, never both")
REVIEW_POLICIES = ("stop", "clean-only", "fix-and-rereview")
STATES = ("clean", "findings", "question", "failed")
LIVE = ("pending", "running")
UNKNOWN = "unknown"
SCOPE_STOP = "scope-not-enforcing"
SCOPE_FIX = "set scope.mode to block in .crew/config.json"
SCHEMA = 1
SCRIPTS = os.path.dirname(os.path.abspath(__file__))


def _plain_path(path):
    """`path` as one argv word: '/' for '\\' on Windows, where a lane's Bash is Git Bash."""
    return path.replace("\\", "/") if os.name == "nt" else path


def _shell_path(path):
    """`path` as a lane's Bash command line names it: quoted, and on Windows with '/' for
    '\\'. A lane's Bash is Git Bash there, where '/' is native and needs no quoting, so a
    rendered command reads as it does on POSIX. On POSIX a backslash is a filename
    character and is kept."""
    return shlex.quote(path.replace("\\", "/") if os.name == "nt" else path)


class WaveError(RuntimeError):
    """A wave operation that could not be carried out."""


def _top(root):
    return crew_ticket.toplevel(root) or os.path.abspath(root)


def _write_json(path, data):
    """Temp file then os.replace; the text is built before anything opens."""
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(tmp, path)


def _read_json(path):
    """(data, 'ok'|'missing'|'corrupt')."""
    text = crew_common.read_text(path)
    if text is None:
        return None, ("corrupt" if os.path.lexists(path) else "missing")
    try:
        return json.loads(text), "ok"
    except ValueError:
        return None, "corrupt"


# --- settings and the scope precondition --------------------------------------

def settings(root):
    """`{"maxLanes", "maxDispatches", "reviewPolicy", "warnings"}` from
    `crew_config.resolve_config`. `maxLanes` is at most the resolved
    `pm.maxDispatches`; `reviewPolicy` anything but REVIEW_POLICIES is `stop`."""
    cfg = crew_config.resolve_config(_top(root))
    block = cfg.get("autopilot") if isinstance(cfg.get("autopilot"), dict) else {}
    pm = cfg.get("pm") if isinstance(cfg.get("pm"), dict) else {}
    warnings = []
    fallback = crew_state.PM_DEFAULTS["maxDispatches"]
    dispatches = crew_state.int_or(pm.get("maxDispatches", fallback), fallback)
    if dispatches < 1:
        warnings.append(f"pm.maxDispatches is {dispatches!r}, not positive; using {fallback}")
        dispatches = fallback
    lanes = block.get("maxLanes")
    if lanes is None:
        lanes = dispatches
    elif isinstance(lanes, bool) or not isinstance(lanes, int) or lanes < 1:
        warnings.append(f"autopilot.maxLanes is {lanes!r}, not a positive integer; using "
                        f"pm.maxDispatches ({dispatches})")
        lanes = dispatches
    elif lanes > dispatches:
        warnings.append(f"autopilot.maxLanes {lanes} capped to pm.maxDispatches ({dispatches}): "
                        "it can only lower it")
        lanes = dispatches
    policy = block.get("reviewPolicy", "stop")
    if not isinstance(policy, str) or policy not in REVIEW_POLICIES:
        warnings.append(f"autopilot.reviewPolicy is {policy!r}, not one of "
                        f"{'|'.join(REVIEW_POLICIES)}; it reads as stop")
        policy = "stop"
    return {"maxLanes": lanes, "maxDispatches": dispatches, "reviewPolicy": policy,
            "warnings": warnings}


def scope_enforcing(root, tickets):
    """(ok, reason). ok only when the repo config parses and the scope
    guard's effective mode is `block` for every ticket: a lane's writes are
    judged by it and nothing else. Could not tell is not ok. The config is
    read through crew_common.repo_config_file, as the guard reads it: a
    linked worktree with no config of its own reads the main checkout's."""
    top = _top(root)
    stop = f"{SCOPE_STOP}: "
    fix = f"; the wave runs only under the scope guard -- {SCOPE_FIX}"
    data, state = _read_json(crew_common.repo_config_file(top))
    if state != "ok" or not isinstance(data, dict):
        return False, f"{stop}.crew/config.json is {state if state != 'ok' else 'not an object'}{fix}"
    scope = data.get("scope")
    raw = scope.get("mode") if isinstance(scope, dict) else None
    if raw not in ("block", "auto"):
        # The guard fails closed on a value it does not know; the wave does not
        # guess what the owner meant by one.
        return False, f"{stop}scope.mode is {raw!r}{fix}"
    for ticket in tickets or [None]:
        try:
            mode, why = crew_ticket.effective_mode(top, ticket)
        except Exception as exc:  # pylint: disable=broad-except
            return False, f"{stop}scope.mode could not be told ({type(exc).__name__}){fix}"
        if mode != "block":
            return False, f"{stop}scope.mode is {mode} for {ticket or 'this repo'} ({why}){fix}"
    return True, ""


# --- the set file ------------------------------------------------------------------

def check_slug(slug):
    if not isinstance(slug, str) or not SLUG_RE.match(slug):
        raise WaveError(f"set slug {slug!r} is not [a-z0-9][a-z0-9-]{{0,63}}")
    return slug


def set_path(top, slug):
    return os.path.join(top, ".work", "autopilot", check_slug(slug) + ".json")


def write_set(root, slug, tickets, deps=None):
    """Write `.work/autopilot/<slug>.json`. A ticket's `deps` key is written
    only when given: absent means "read INDEX.md", `[]` means none."""
    check_slug(slug)
    deps = deps or {}
    stray = sorted(set(deps) - set(tickets))
    if stray:
        # A dependency the set does not carry would be dropped without a word (group review r1).
        raise WaveError(f"--deps names {', '.join(stray)}, which this set does not; "
                        "nothing written")
    rows = []
    for ticket in tickets:
        _plain_id(ticket)
        row = {"id": ticket}
        if ticket in deps:
            row["deps"] = [_dep_id(d) for d in deps[ticket]]
        rows.append(row)
    if not rows:
        raise WaveError("a set names at least one ticket")
    if len(set(tickets)) != len(tickets):
        raise WaveError("a set names each ticket once")
    top = _top(root)
    if os.path.lexists(start_path(top, slug)):
        # A started set is fixed: a rewrite would let start plan the new tickets without the
        # running lanes' Touch and maxLanes, and cleanup miss them (group review r8, rush g0).
        raise WaveError(f"set {slug} was started (.work/autopilot/{slug}/start.json); "
                        "name a new set instead; nothing written")
    _write_json(set_path(top, slug), {"schema": SCHEMA, "set": slug, "tickets": rows})


def _plain_id(value):
    """crew_ticket.check_ticket, plus no newline: its pattern's `$` lets one
    trailing newline through, and an id is printed into `/crew:approve` lines."""
    crew_ticket.check_ticket(value)
    if "\n" in value:
        raise crew_ticket.TicketError(f"ticket id {value!r} holds a newline")
    return value


# A cross-session dependency (L-0633): `<channel>:<id>` or `<channel>:<repo>:<id>`, a
# ticket another session claims on `crew-coord/<channel>`. The channel follows
# crew_coord's channel rule, the repo half the derived repo key's rule, and the id the
# claim key's, upper-cased as crew_coord.parse_ticket does.
_CHANNEL_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_REPO_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}")


def cross_dep(value):
    """(channel, repo or None, id) for a cross-session dependency, None for a
    plain id (no ':'). TicketError for anything else: an empty part, a fourth
    part, a channel or repo outside its rule, an id the claim key refuses,
    whitespace anywhere."""
    if not isinstance(value, str) or ":" not in value:
        return None
    parts = value.split(":")
    if len(parts) not in (2, 3) or any(not part or part != part.strip() or any(c.isspace() for c in part)
                                       for part in parts):
        raise crew_ticket.TicketError(f"dependency {crew_coord.safe(value)!r} is not <channel>:<id> or "
                                      "<channel>:<repo>:<id>")
    channel, repo, ticket = parts[0], (parts[1] if len(parts) == 3 else None), parts[-1]
    if not _CHANNEL_RE.fullmatch(channel):
        raise crew_ticket.TicketError(f"dependency {crew_coord.safe(value)!r}: the channel must match "
                                      "[a-z0-9][a-z0-9-]{0,63}")
    if repo is not None and (not _REPO_RE.fullmatch(repo) or "__" in repo or ".." in repo):
        raise crew_ticket.TicketError(f"dependency {crew_coord.safe(value)!r}: the repo is not a derived "
                                      "repo key")
    try:
        _, ticket, _ = crew_coord.parse_ticket(ticket, "")
    except crew_coord.UsageError as exc:
        raise crew_ticket.TicketError(f"dependency {crew_coord.safe(value)!r}: {exc}") from exc
    return channel, repo, ticket


def _dep_id(value):
    """A set-file dependency: a plain ticket id, or a valid cross-session one."""
    if isinstance(value, str) and ":" in value:
        cross_dep(value)
        return value
    return _plain_id(value)


def _valid_set(data, slug):
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or data.get("set") != slug:
        return False
    rows = data.get("tickets")
    if not isinstance(rows, list) or not rows:
        return False
    ids = [row.get("id") if isinstance(row, dict) else None for row in rows]
    if len(set(map(repr, ids))) != len(ids):  # a ticket named twice is one lane listed twice
        return False
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            return False
        try:
            _plain_id(row["id"])
            deps = row.get("deps", [])
            if not isinstance(deps, list):
                return False
            for dep in deps:
                _dep_id(dep)
        except crew_ticket.TicketError:
            return False
    return True


def read_set(root, slug):
    """(data, 'ok'|'missing'|'corrupt'). A set file that does not parse, or
    whose shape is wrong, is `corrupt` -- never an empty set."""
    data, state = _read_json(set_path(_top(root), slug))
    if state != "ok":
        return None, state
    return (data, "ok") if _valid_set(data, slug) else (None, "corrupt")


# --- plan: eligibility, overlap, landing order (read-only) -----------------------------

_DEPENDS_RE = re.compile(r"\bdepends on\b([^);]*)", re.IGNORECASE)
_ID_RE = re.compile(crew_common.TICKET_ID_CORE)  # L-0509: the one ticket-id shape
# A token with a ':' in it, as a whole: cross_dep then judges its parts.
_CROSS_TOKEN_RE = re.compile(r"(?<![^\s,])[^\s,]*:[^\s,]*")
_DEP_FILLER_RE = re.compile(r"^(?:[\s,]|\band\b)*$", re.IGNORECASE)
CREW_GLOB = "plugin/crew/**"
PLUGIN_JSON = "plugin/crew/.claude-plugin/plugin.json"


def _index_line(top, ticket):
    """(line, state): the first INDEX.md line whose first id is `ticket`.
    state is ok, missing (no file), unreadable or norow."""
    path = os.path.join(top, ".work", "INDEX.md")
    text = crew_common.read_text(path)
    if text is None:
        return None, ("unreadable" if os.path.lexists(path) else "missing")
    for line in text.splitlines():
        found = crew_state._TICKET_RE.search(line)  # pylint: disable=protected-access
        if found and found.group(1) == ticket:
            return line, "ok"
    return None, "norow"


def _table_cell(line, ticket):
    """The status cell after `ticket`'s own cell, lower-cased, or None when
    `line` is not a table row naming it."""
    if line.count("|") < 2:
        return None
    cells = [c.strip() for c in line.split("|")]
    for index, cell in enumerate(cells):
        if cell == ticket and index + 1 < len(cells):
            return cells[index + 1].lower()
    return None


# The INDEX statuses a lane may run from: crew_tracker.STATUS_ORDER's open rows past
# `direction`, plus `approved`. `needs-owner` waits on the owner; anything else is unknown.
OPEN_STATUSES = frozenset({"ready", "spec", "planned", "approved", "in-progress", "review"})


def _status_refusal(top, ticket):
    line, state = _index_line(top, ticket)
    if state != "ok":
        return line, (f"no .work/INDEX.md row for {ticket} ({state}): its status cannot be told")
    status = _table_cell(line, ticket)
    if status is None:
        return line, f"{ticket}'s INDEX.md line is not a table row: its status cannot be told"
    if status in crew_state._TABLE_DONE_WORDS:  # pylint: disable=protected-access
        return line, f"{ticket} is closed in INDEX.md ({status})"
    if status == "direction":
        return line, f"{ticket} is INDEX status direction: its direction is not approved"
    if status not in OPEN_STATUSES:  # an unrecognised word is could-not-tell, never "open"
        return line, (f"{ticket}'s INDEX status {status!r} is not one a lane runs "
                      f"({'|'.join(sorted(OPEN_STATUSES))}): its status cannot be told")
    return line, None


def _deps(line, given):
    """The dependency list: the set file's when it has one, else the INDEX
    row's `(depends on T-a, T-b)`. None -- unknown -- when neither parses."""
    if given is not None:
        return list(given)
    found = _DEPENDS_RE.search(line or "")
    if not found:
        return None
    text = found.group(1)
    cross = _CROSS_TOKEN_RE.findall(text)
    try:
        for token in cross:
            cross_dep(token)
    except crew_ticket.TicketError:
        return None
    local = _CROSS_TOKEN_RE.sub(lambda m: " " * len(m.group(0)), text)  # positions kept
    ids = _ID_RE.findall(local)
    if not (ids or cross) or not _DEP_FILLER_RE.match(_ID_RE.sub("", local)):
        return None
    # In the row's own order.
    order = {m.start(): m.group(0) for m in _CROSS_TOKEN_RE.finditer(text)}
    order.update({m.start(): m.group(0) for m in _ID_RE.finditer(local)})
    return [order[at] for at in sorted(order)]


def _dep_refusal(top, deps, channels=None):
    """The first reason a dependency keeps the ticket out, or None. Local
    dependencies first, so a ticket refused on one never fetches a channel;
    `channels` caches each channel's read for one plan."""
    if deps is None:
        return ("dependencies unknown: no set-file deps and no parseable `(depends on ...)` "
                "in its INDEX.md row")
    for dep in deps:
        if ":" in dep:
            continue
        line, state = _index_line(top, dep)
        if state != "ok":
            return f"dependency {dep} has no INDEX.md row ({state})"
        if crew_state._table_status(line, dep) is not True:  # pylint: disable=protected-access
            return f"dependency {dep} is not closed"
    for dep in deps:
        if ":" in dep:
            refusal = _cross_refusal(top, dep, {} if channels is None else channels)
            if refusal:
                return refusal
    return None


def _channel_files(top, channel, channels, remote=None):
    """(files, None) for the fetched `crew-coord/<channel>`, or (None, why).
    Read once per plan and remote. The remote is `remote` when given (a
    contract binding's own, L-0634), else crew_coord's `coord.remote` (default
    origin). Fetching writes objects and nothing else: no ref, no FETCH_HEAD."""
    configured = remote is None
    if configured:
        cfg = crew_config.resolve_config(top).get("coord")
        # Only an absent coord.remote means origin: a set one that is not a
        # non-empty string ([], "", an object) is unknown, never origin and
        # never a crash on the cache key (L-0633 r2, r3).
        # A coord block that is not an object cannot tell its remote either (r4).
        remote = (cfg.get("remote", "origin") if isinstance(cfg, dict) else "origin" if cfg is None
                  else {"coord": cfg})
    valid = isinstance(remote, str) and bool(remote)
    # An invalid value gets a key no remote name can share, so it never reads a
    # valid remote's cached channel (repr(0) is "0", a legal name; r5).
    key = (remote, channel) if valid else ("invalid", repr(remote), channel)
    if key in channels:
        return channels[key]
    listed = crew_coord.run_git(top, ["remote"])
    if not valid:
        got = (None, f"coord.remote {crew_coord.safe(remote, 60)!r} is not a remote name")
    elif listed.code != 0 or remote not in listed.out.decode("utf-8", "replace").split():
        got = (None, f"{crew_coord.safe(remote)!r}{' (coord.remote)' if configured else ''} "
                     "is not a configured remote")
    else:
        chan = crew_coord.Channel(top, remote, channel)
        tip, state, why = chan.fetch()
        if state == "failed":
            got = (None, f"could not fetch crew-coord/{channel} from {remote}: {why}")
        elif state == "absent":
            got = (None, f"crew-coord/{channel} does not exist on {remote}")
        else:
            files = chan.read(tip)
            got = (files, None) if files is not None else (None, f"could not read crew-coord/{channel}")
    channels[key] = got
    return got


def _cross_refusal(top, dep, channels):
    """Closed only when the channel was fetched and exactly one claim for the
    ticket reads `done`. A peer's claim is data: it decides only whether this
    side may start. `released` and `working`, stale or not, are not closed."""
    channel, repo, ticket = cross_dep(dep)
    unknown = f"dependency {dep} unknown"
    files, why = _channel_files(top, channel, channels)
    if files is None:
        return f"{unknown}: {why}"
    keys = []
    for path in files:
        if path.startswith(crew_coord.CLAIMS) and path.endswith(".json"):
            key = path[len(crew_coord.CLAIMS):-len(".json")]
            owner, sep, held = key.partition("__")
            if sep and held == ticket and (repo is None or owner == repo.lower()):
                keys.append(key)
    if not keys:
        return f"{unknown}: no claim for {ticket} on crew-coord/{channel}"
    if len(keys) > 1:
        return (f"{unknown}: {len(keys)} repositories on crew-coord/{channel} hold {ticket}; name one "
                f"as {channel}:<repo>:{ticket}")
    claim, bad = crew_coord.parse_claim(keys[0], files[crew_coord.claim_path(keys[0])])
    if claim is None:
        return crew_coord.peer(f"{unknown}: its claim {crew_coord.safe(keys[0])} is corrupt ({bad})")
    if claim["state"] == "done":
        return None
    if claim["state"] == "working":
        try:
            stale = crew_coord.is_stale(claim, crew_coord.ttl_minutes(top))
        except crew_coord.UsageError as exc:
            return f"{unknown}: {exc}"
        held = "owner unknown, " if stale else ""
        return crew_coord.peer(f"dependency {dep} is not closed: the peer claim reads working "
                               f"({held}held by {crew_coord.describe(claim)})")
    return crew_coord.peer(f"dependency {dep} is not closed: the peer claim reads {claim['state']} "
                           f"(by {crew_coord.describe(claim)}); only done closes it")


def _literal_prefix(entry):
    out = []
    for segment in [s for s in entry.split("/") if s not in ("", ".")]:
        if any(c in segment for c in ("*", "?", "[")):
            break
        out.append(os.path.normcase(segment))
    return out


def _entries_overlap(one, two):
    """Whether two Touch entries could both name one path. Segment-aware
    (`crew_ticket.path_matches`); when either holds a wildcard, prefix-related
    literal parts count as overlap. Anything undecidable is overlap."""
    try:
        if crew_ticket.path_matches(one, two) or crew_ticket.path_matches(two, one):
            return True
        if crew_ticket._is_glob(one) or crew_ticket._is_glob(two):  # pylint: disable=protected-access
            left, right = _literal_prefix(one), _literal_prefix(two)
            short = min(len(left), len(right))
            return left[:short] == right[:short]
        return False
    except Exception:  # pylint: disable=broad-except
        return True


def touch_overlaps(one, two):
    return any(_entries_overlap(a, b) for a in one for b in two)


def _version_at(top, ref):
    """crew's version in `ref`'s plugin.json as (major, minor, patch), or None."""
    try:
        done = subprocess.run([crew_common.require_tool("git"), "-C", top, "show", f"{ref}:{PLUGIN_JSON}"],
                              capture_output=True, text=True, check=False, timeout=30,
                              stdin=subprocess.DEVNULL)
        version = json.loads(done.stdout).get("version") if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return None
    if not isinstance(version, str):  # a number, list or null is unreadable, never a crash
        return None
    found = re.fullmatch(r"([0-9]+)\.([0-9]+)\.([0-9]+)", version)
    return tuple(int(n) for n in found.groups()) if found else None


def _main_version(top):
    """The crew version lanes bump from, as (major, minor, patch), or None.

    origin/main's, unless the checkout the lanes are cut from (HEAD) already
    declares a higher one -- a release branch ahead of main -- when it is
    HEAD's: a lane must never be told to lower the declared version (group
    review, rush g0). Either one unreadable is None, never a guess."""
    main, head = _version_at(top, "origin/main"), _version_at(top, "HEAD")
    if main is None or head is None:
        return None
    return max(main, head)


def _entries(root, slug, tickets):
    """[(ticket, given deps or None)] from the set file or the ids given."""
    if slug:
        data, state = read_set(root, slug)
        if state != "ok":
            raise WaveError(f"set {slug} is {state}: .work/autopilot/{slug}.json")
        return [(row["id"], row.get("deps")) for row in data["tickets"]]
    for ticket in tickets or []:
        _plain_id(ticket)
    if len(set(tickets or [])) != len(tickets or []):
        raise WaveError("a wave names each ticket once")
    return [(ticket, None) for ticket in tickets or []]


def _judge(top, ticket, given, channels=None):
    """One plan row: `{"ticket", "eligible", "reason", "deps", "touch"}`."""
    row = {"ticket": ticket, "eligible": False, "reason": "", "deps": None, "touch": []}
    try:
        approval = crew_ticket.accepted(top, ticket)
    except Exception as exc:  # pylint: disable=broad-except
        return dict(row, reason=f"its approval could not be told ({type(exc).__name__})")
    if approval["status"] != "approved":
        return dict(row, reason=f"no current approval ({approval['status']}: {approval['why']})")
    line, refusal = _status_refusal(top, ticket)
    if refusal:
        return dict(row, reason=refusal)
    deps = _deps(line, given)
    channels = {} if channels is None else channels
    refusal = _dep_refusal(top, deps, channels) or _contract_refusal(top, ticket, channels)
    if refusal:
        return dict(row, deps=deps, reason=refusal)
    return dict(row, eligible=True, deps=deps, touch=list(approval["touch"]))


def _contract_refusal(top, ticket, channels):
    """L-0634: the ticket's contract bindings (`.work/tickets/<id>/contracts.json`)
    must all still hold on their channels; a ticket with none fetches nothing.
    Checked after the dependencies, so the cheaper refusals come first, and
    through this plan's channel cache."""
    try:
        result = crew_contract.check_bindings(
            top, ticket, read=lambda remote, channel: _channel_files(top, channel, channels, remote))
    except Exception as exc:  # pylint: disable=broad-except
        return f"its contract bindings could not be checked ({type(exc).__name__})"
    return result["reason"] or None


def plan(root, slug=None, tickets=None):
    """The wave, read-only. `{"set", "rows", "wave", "later", "land", "stop",
    "stopReason", "maxLanes", "warnings"}`; `later` is [[ticket, why]] and
    `land` [[ticket, version]] for this wave, in set order."""
    top = _top(root)
    conf = settings(top)
    entries = _entries(top, slug, tickets)
    ok, why = scope_enforcing(top, [t for t, _ in entries])
    channels = {}
    rows = [_judge(top, ticket, given, channels) for ticket, given in entries]
    wave, later = [], []
    for row in rows:
        if not row["eligible"]:
            continue
        clash = next((w["ticket"] for w in wave if touch_overlaps(row["touch"], w["touch"])), None)
        if clash:
            reason = f"Touch overlaps {clash}: a later wave"
        elif len(wave) >= conf["maxLanes"]:
            reason = f"over autopilot.maxLanes ({conf['maxLanes']}): a later wave"
        else:
            wave.append(row)
            continue
        row.update(eligible=False, reason=reason)
        later.append([row["ticket"], reason])
    base, land, bump = _main_version(top), [], 0
    for row in wave:
        if not touch_overlaps(row["touch"], [CREW_GLOB]):
            land.append([row["ticket"], "-"])
        elif base is None:
            land.append([row["ticket"], UNKNOWN])
        else:
            bump += 1
            land.append([row["ticket"], f"{base[0]}.{base[1]}.{base[2] + bump}"])
    return {"set": slug or "", "rows": rows, "wave": [r["ticket"] for r in wave],
            "later": later, "land": land, "stop": not ok, "stopReason": why,
            "maxLanes": conf["maxLanes"], "warnings": conf["warnings"]}


def list_sets(root):
    """A bare `wave`: the set files there are, and how to name one."""
    folder = os.path.join(_top(root), ".work", "autopilot")
    try:
        names = sorted(n[:-5] for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        names = []
    return ("sets: " + (", ".join(names) or "(none)")
            + "\nname one: /crew:autopilot wave --set <slug>, or wave <id> <id>...")


def plan_text(result):
    lines = [f"stop: {result['stopReason']}"] if result["stop"] else []
    lines += [f"{r['ticket']} eligible" if r["eligible"] else f"{r['ticket']} refused: {r['reason']}"
              for r in result["rows"]]
    lines.append(f"wave 1: {', '.join(result['wave']) or '(none)'}")
    lines += [f"later: {ticket} - {why}" for ticket, why in result["later"]]
    lines.append("land order: " + (", ".join(f"{t} {v}" for t, v in result["land"]) or "(none)"))
    lines += [f"warning: {w}" for w in result["warnings"]]
    return "\n".join(lines)


# --- lane files, start and lane-init ----------------------------------------------------------

AGENT_DIR = os.path.join(".claude", "worktrees")
LAUNCH = "Agent(subagent_type: general-purpose, isolation: worktree)"


def lanes_dir(top, slug):
    return os.path.join(top, ".work", "autopilot", check_slug(slug), "lanes")


def lane_path(top, slug, ticket):
    return os.path.join(lanes_dir(top, slug), _plain_id(ticket) + ".json")


def read_lane(root, slug, ticket):
    """(lane, 'ok'|'missing'|'corrupt'). A lane file that parses but is not
    an object with a known `state`, naming this set and ticket, with a text
    `version` and a text or null `worktree` -- the fields `start` writes -- is
    `corrupt`: unknown, never a state (group review r3, rush g0: a bare
    `{"state": "clean"}` was collected as a clean lane)."""
    data, state = _read_json(lane_path(_top(root), slug, ticket))
    if state != "ok":
        return None, state
    return (data, "ok") if _lane_shape_ok(data, slug, ticket) else (None, "corrupt")


# States only a lane that lane-init set up can reach honestly: it recorded the branch and
# the worktree (cleanup later drops the worktree and marks it removed). `failed` is exempt:
# a lane whose lane-init refused reports failed from where it stands.
SET_UP = ("running", "clean", "findings", "question")


def _lane_shape_ok(data, slug, ticket):
    """The fields `start` and `lane-init` write (group review r3 and r6, rush g0: a lane file
    missing them was collected as clean)."""
    if not isinstance(data, dict) or data.get("state") not in LIVE + STATES:
        return False
    if data.get("set") != slug or data.get("ticket") != ticket:
        return False
    if not (isinstance(data.get("version"), str) and isinstance(data.get("base"), str) and data["base"]):
        return False
    if not isinstance(data.get("worktree"), (str, type(None))):
        return False
    if data["state"] not in SET_UP:
        return True
    placed = (isinstance(data["worktree"], str) and data["worktree"] != "") or data.get("removed") is True
    return data.get("branch") == branch_for(ticket) and placed


def write_lane(root, slug, ticket, lane):
    _write_json(lane_path(_top(root), slug, ticket), lane)


def branch_for(ticket):
    return f"{_plain_id(ticket)}-wave"


def _git(top, *args):
    """(returncode, stdout) of one git call; (None, '') when it could not run."""
    try:
        done = subprocess.run([crew_common.require_tool("git"), "-C", top] + list(args),
                              capture_output=True, text=True, check=False, timeout=60,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None, ""
    return done.returncode, done.stdout.strip()


def worktrees(top):
    """{real worktree path: branch name or ''} from `git worktree list
    --porcelain`, or None when git could not answer."""
    code, out = _git(top, "worktree", "list", "--porcelain")
    if code != 0:
        return None
    found, path = {}, None
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = os.path.realpath(line[len("worktree "):])
            found[path] = ""
        elif line.startswith("branch refs/heads/") and path:
            found[path] = line[len("branch refs/heads/"):]
    return found


def holder(top, branch):
    """The worktree that has `branch` checked out, '' for none, None for
    could not tell."""
    found = worktrees(top)
    if found is None:
        return None
    return next((path for path, name in found.items() if name == branch), "")


def _ledger(top, ticket):
    """review_ledger.status, refusing a ledger it cannot read (`UNKNOWN`):
    could-not-tell is never read as "no round reserved" or "no receipt"."""
    got = review_ledger.status(top, ticket)
    if got.get("state") == review_ledger.UNKNOWN:
        raise WaveError(f"{ticket}'s review ledger is unreadable ({got.get('path')})")
    return got


def _reserved_round(top, ticket):
    """The latest round's number while it is reserved and unrecorded, else
    None. What a relaunch hands back to the lane instead of reserving."""
    rounds = _ledger(top, ticket).get("rounds") or []
    last = rounds[-1] if rounds else {}
    return last.get("round") if last.get("status") == "reserved" else None


def _receipt_mark(top, ticket):
    """[kind, round, accepted_at] of the ledger's receipt, or None: what
    `collect` compares to spot an owner-accepted receipt written mid-lane."""
    receipt = _ledger(top, ticket).get("receipt")
    if not isinstance(receipt, dict):
        return None
    return [receipt.get("kind"), receipt.get("round"), receipt.get("accepted_at")]


MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]*(?:\[[A-Za-z0-9]+\])?\Z")


# `fable` (Fable 5.2, `claude-fable-5-2`) is accepted as an explicit pin only: crew
# never selects it, and Opus stays the escalation target (owner decision D1).
CLAUDE_MODEL_HEADS = ("claude", "opus", "sonnet", "haiku", "fable")


def role_model(top, role, cfg=None):
    """`(model, warning)` for a `dev.roles.<role>` pin that is a claude pin with a model:
    what the dispatcher passes as the Agent `model`. `(None, "")` when no role pin is set
    (a block default is not a pin) or the pin is another provider's; `(None, why)` when the
    pin cannot be honoured (not a model id, no provider under a non-claude block, a
    miscased provider, a claude provider with a non-claude model), so an odd value is named,
    never put on a line. `cfg` is a resolved config, so one caller reads the layers once."""
    if cfg is None:
        cfg = crew_config.resolve_config(top)
    pin = crew_state.dict_or_empty(crew_state.dict_or_empty(
        crew_state.dict_or_empty(cfg.get("dev")).get("roles")).get(role))
    model = pin.get("model")
    if not model:
        return None, ""
    where = f"dev.roles.{role}"
    named = pin.get("provider")
    if isinstance(named, str) and named != "claude" and named.strip().lower() == "claude":
        return None, f"{where}.provider {named!r} is not 'claude' (case matters); no model pinned"
    row = crew_state.resolve_role(cfg, "dev", role)
    if row["provider"] != "claude":
        if (not named and isinstance(model, str)
                and crew_state.family(None, model) in CLAUDE_MODEL_HEADS):
            return None, (f"{where}.model {model!r} has no provider and "
                          f"dev.provider is {row['provider']!r}; no model pinned "
                          f"(set {where}.provider to claude)")
        return None, ""
    if not isinstance(model, str) or not MODEL_ID.match(model):
        return None, f"{where}.model {model!r} is not a model id; no model pinned"
    if crew_state.family(None, model) not in CLAUDE_MODEL_HEADS:
        return None, f"{where}.model {model!r} is not a claude model; no model pinned"
    return model.lower(), ""


class _Launch(str):
    """A `launch` line that also carries the lane-prompt `argv` and the pinned `model` (or
    None) it was built from, so `start --json` lists exactly the lines it prints."""
    argv = ()
    model = None


def _launch(top, slug, ticket, resume):
    model, _ = role_model(top, "developer")
    argv = ["python3", _plain_path(os.path.join(SCRIPTS, "crew_wave.py")), "lane-prompt",
            "--root", _plain_path(top), "--set", slug, "--ticket", ticket]
    if resume is not None:
        argv += ["--resume-round", str(resume)]
    command = " ".join(shlex.quote(word) for word in argv)
    launch = LAUNCH if model is None else LAUNCH[:-1] + f", model: {model})"
    line = _Launch(f"launch {ticket}: {launch} prompt: the output of `{command}`")
    line.argv, line.model = argv, model
    return line


def _valid_receipts(receipts):
    """True for start.json's `receipts`: {ticket id: None or [kind, round,
    accepted_at]}, as `_receipt_mark` writes it. Anything else is no baseline."""
    if not isinstance(receipts, dict):
        return False
    for ticket, mark in receipts.items():
        if not isinstance(ticket, str) or not (
                mark is None or (isinstance(mark, list) and len(mark) == 3)):
            return False
    return True


def start_path(top, slug):
    return os.path.join(top, ".work", "autopilot", check_slug(slug), "start.json")


def start(root, slug):
    """`{"stop", "stopReason", "plan", "lines", "launches"}`; `launches` is
    `[{"ticket", "argv"[, "model"]}]`, one per `launch` line in the same order (`model` only
    when the developer role pins one, as the line's `model:` does). Writes a `pending` lane file
    for each new wave-1 lane and `start.json` (base commit, lanes, receipt
    kinds at start); prints one isolated launch per lane to (re)launch. Never
    reserves a review round, places a worktree or launches an agent."""
    top = _top(root)
    result = plan(top, slug=slug)
    if result["stop"]:
        return {"stop": True, "stopReason": result["stopReason"], "plan": result,
                "lines": [f"stop: {result['stopReason']}"], "launches": []}
    code, base = _git(top, "rev-parse", "HEAD")
    if code != 0 or not base:
        raise WaveError("could not read the main checkout's HEAD for the lanes' base commit")
    record, rstate = _read_json(start_path(top, slug))
    if rstate == "missing":
        record = {}
    elif rstate != "ok" or not isinstance(record, dict) or not isinstance(record.get("lanes"), list):
        # Never rebuilt from nothing: its lanes would drop out of collect's report. A record
        # with no `lanes` is not "nothing started" (group review r2, rush g0).
        raise WaveError(f"{start_path(top, slug)} is unreadable; it was left as it is -- the owner "
                        "repairs or removes it")
    receipts = record.get("receipts", {})
    if not _valid_receipts(receipts):
        raise WaveError(f"{start_path(top, slug)} holds a receipts map that is not ticket -> "
                        "[kind, round, accepted_at] or null; it was left as it is -- the owner "
                        "repairs or removes it")
    receipts = dict(receipts)
    lanes = list(record.get("lanes") or [])
    versions = dict(result["land"])
    started = list(lanes)
    lines = []
    launches = []
    cfg = crew_config.resolve_config(top)
    _, lane_warning = role_model(top, "developer", cfg)
    coordinator, coordinator_warning = role_model(top, "coordinator", cfg)
    lines += [f"warning: {w}" for w in (lane_warning, coordinator_warning) if w]
    if coordinator:
        lines.append(f"coordinator: model {coordinator}")
    limit = len(result["wave"])
    waiting = []  # held by load: recorded under `later`, so collect still reports them
    if not started:
        load = crew_load.status(top)
        lines.extend(f"warning: {warning}" for warning in load["warnings"])
        cap = load["caps"].get("lanes")
        if cap is not None and cap < limit:
            names = ", ".join(result["wave"][cap:])
            label = f"load {load['level']} (lanes {cap})"
            if load["mode"] == "warn":
                lines.append(f"warning: {label} would hold {names}")
            elif cap == 0:
                reason = f"{label} holds {names}, try again later"
                return {"stop": True, "stopReason": reason, "plan": result,
                        "lines": lines + [f"stop: {reason}"], "launches": []}
            else:
                limit = cap
    for ticket in result["wave"]:
        if len(launches) >= limit:
            lines.append(f"{ticket} held by {label}: start it later in a new set")
            waiting.append([ticket, f"held by {label}: start it in a new set"])
            continue
        if started and ticket not in started:
            # A relaunch replans from today's approvals, without the lanes already running:
            # a newcomer could overlap one or pass maxLanes (group review r9, rush g0).
            lines.append(f"{ticket} not started: this set's wave already started; a ticket it did "
                         "not launch goes in a new set")
            continue
        lane, state = read_lane(top, slug, ticket)
        if state == "corrupt":
            lines.append(f"{ticket} unknown: its lane file is unreadable; not relaunched")
            continue
        if state == "ok" and lane["state"] in STATES:
            lines.append(f"{ticket} skipped: {lane['state']}")
            continue
        held = holder(top, branch_for(ticket))
        if held is None:
            lines.append(f"{ticket} unknown: git could not list worktrees; not relaunched")
            continue
        if held:
            lines.append(f"{ticket} blocked: {branch_for(ticket)} is checked out in {held}; "
                         "the owner removes that worktree after checking it is clean, or "
                         "resumes the lane there by hand")
            continue
        if state == "missing" and ticket in lanes:
            # Started before, file gone: its outcome cannot be told, so never restart it.
            lines.append(f"{ticket} unknown: start.json lists it but its lane file is missing; "
                         "not relaunched")
            continue
        if state == "missing":
            lane = {"set": slug, "ticket": ticket, "state": "pending", "base": base,
                    "version": versions.get(ticket, UNKNOWN), "worktree": None,
                    "step": "pending", "reason": ""}
            receipts.setdefault(ticket, _receipt_mark(top, ticket))  # an unreadable ledger stops first
            write_lane(top, slug, ticket, lane)
        if ticket not in lanes:
            lanes.append(ticket)
        lines.append(_launch(top, slug, ticket, _reserved_round(top, ticket)))
        launches.append(dict({"ticket": ticket, "argv": list(lines[-1].argv)},
                             **({"model": lines[-1].model} if lines[-1].model else {})))
    _write_json(start_path(top, slug), {"base": record.get("base") or base, "lanes": lanes,
                                        "later": result["later"] + waiting, "receipts": receipts})
    lines += [f"later: {ticket} - {why}" for ticket, why in result["later"]]
    return {"stop": False, "stopReason": "", "plan": result, "lines": lines, "launches": launches}


def _same_bytes(one, two):
    try:
        with open(one, "rb") as left, open(two, "rb") as right:
            return left.read() == right.read()
    except OSError:
        return False


def _copy_in(source, target):
    """Copy one file and prove the bytes arrived; a problem, or None."""
    if not os.path.isfile(source):
        return f"{source} does not exist"
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copy2(source, target)
    return None if _same_bytes(source, target) else f"{target} does not match {source}"


def _standard_worktrees(main_top):
    """crew's standard worktree directory for this repo, or None when the
    setting is refused or unreadable (then only `.claude/worktrees` admits)."""
    try:
        import crew_worktrees  # pylint: disable=import-outside-toplevel
        return crew_worktrees.resolve(main_top)["dir"]
    except Exception:  # pylint: disable=broad-except
        return None


def _init_refusal(top, main_top, slug, ticket):
    """Why `lane-init` must not run here (checks that write nothing), or None."""
    if crew_ticket.common_dir(top) != crew_ticket.common_dir(main_top):
        return f"{top} is not a worktree of {main_top}"
    if os.path.normcase(top) == os.path.normcase(main_top):
        return "this is the main checkout; a lane runs only in its own isolated worktree"
    agents = os.path.join(main_top, AGENT_DIR)
    if not os.path.normcase(top).startswith(os.path.normcase(agents) + os.sep):
        # crew 1.3.19: an Agent whose WorktreeCreate hook is crew's places the
        # lane under the standard root instead; that directory is admitted too.
        standard = _standard_worktrees(main_top)
        if not (standard and os.path.normcase(os.path.realpath(top)).startswith(
                os.path.normcase(os.path.realpath(standard)) + os.sep)):
            return (f"{top} is not under {agents.replace(os.sep, '/')} (.claude/worktrees): a lane "
                    "is launched only as an Agent with isolation: worktree")
    lane, state = read_lane(main_top, slug, ticket)
    if state != "ok":
        return f"{ticket}'s lane file is {state}: `crew_wave.py start --set {slug}` names the lanes"
    if lane["state"] not in LIVE:
        return f"{ticket}'s lane is already {lane['state']}"
    try:
        others = [n[:-5] for n in os.listdir(lanes_dir(main_top, slug)) if n.endswith(".json")]
    except OSError:
        return "the set's lane files could not be listed"
    for other in others:
        if other == ticket:
            continue
        found, ostate = read_lane(main_top, slug, other)
        if ostate != "ok":
            return f"{other}'s lane file is {ostate}: whether it names this worktree cannot be told"
        if found.get("worktree") and os.path.normcase(found["worktree"]) == os.path.normcase(top):
            return f"this worktree is {other}'s lane; lanes never share a worktree"
    held = holder(main_top, branch_for(ticket))
    if held is None:
        return "git could not list worktrees, so who holds the branch cannot be told"
    if held and os.path.normcase(held) != os.path.normcase(top):
        return f"{branch_for(ticket)} is checked out in {held}; a lane's branch is in one worktree"
    return None


def lane_init(root, main, slug, ticket):
    """(ok, reason). The lane's first command, in its isolated worktree: the
    ticket branch, the ticket folder and `.crew/config.json` copied in, the
    approval and the scope guard's mode checked there, then activation."""
    _plain_id(ticket)
    top, main_top = crew_ticket.toplevel(root), crew_ticket.toplevel(main)
    if not top or not main_top:
        return False, "not a git worktree"
    refusal = _init_refusal(top, main_top, slug, ticket)
    if refusal:
        return False, refusal
    lane, _ = read_lane(main_top, slug, ticket)
    branch = branch_for(ticket)
    code, tip = _git(top, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
    if code == 0 and lane.get("branch") != branch and tip != lane["base"]:
        # Not this lane's (it never set one up) and not at the recorded base: an earlier
        # wave's branch, whose commits this lane must not start from (group review r10).
        return False, (f"{branch} already exists at {tip[:12]}, not this lane's and not at its base "
                       f"{lane['base'][:12]}; the owner deletes or renames it")
    args = ["checkout", "-q", branch] if code == 0 else ["checkout", "-q", "-b", branch, lane["base"]]
    if _git(top, *args)[0] != 0:
        return False, f"git {' '.join(args)} failed in {top}"
    rel_folder = os.path.join(".work", "tickets", ticket)
    names, failed = [], []
    source = os.path.join(main_top, rel_folder)
    if not os.path.isdir(source):
        return False, f"copy refused: {rel_folder} could not be listed (not a directory)"
    for here, dirs, files in os.walk(source, onerror=failed.append):  # nested files too
        dirs.sort()
        names += [os.path.relpath(os.path.join(here, n), source) for n in sorted(files)
                  if os.path.isfile(os.path.join(here, n))]
    if failed:
        return False, f"copy refused: {rel_folder} could not be listed ({failed[0]})"
    config = os.path.join(".crew", "config.json")
    if not os.path.isfile(os.path.join(main_top, config)):
        return False, (f"{SCOPE_STOP}: {main_top}/.crew/config.json does not exist, so the scope "
                       f"guard would read scope.mode off in this worktree -- {SCOPE_FIX}")
    for rel in [os.path.join(rel_folder, n) for n in names] + [config]:
        if os.path.lexists(os.path.join(top, rel)) and not _same_bytes(os.path.join(main_top, rel),
                                                                         os.path.join(top, rel)):
            # A re-run lane-init must not overwrite the lane's own edits.
            return False, (f"copy refused: {rel} in this worktree differs from the main checkout's; "
                           "nothing overwritten")
        problem = _copy_in(os.path.join(main_top, rel), os.path.join(top, rel))
        if problem:
            return False, f"copy refused: {problem}"
    approval = crew_ticket.accepted(top, ticket)
    if approval["status"] != "approved":
        return False, f"{ticket} is {approval['status']} in this worktree: {approval['why']}"
    ok, why = scope_enforcing(top, [ticket])
    if not ok:
        return False, why
    crew_ticket.activate(top, ticket)
    write_lane(main_top, slug, ticket, dict(lane, state="running", worktree=top, branch=branch,
                                            step="activated"))
    return True, ""


# --- the lane prompt ---------------------------------------------------------------------------

POLICY_TEXT = {
    "stop": ("autopilot.reviewPolicy stop: the lane ends at the first recorded verdict. "
             "FINDINGS or INCOMPLETE: step 8 with --state findings. CLEAN: write the question "
             "`Run /crew:done?` (below; recommended: yes, the review is CLEAN) and go to step 8 "
             "with --state question and the reason `review CLEAN; reviewPolicy stop leaves "
             "/crew:done to the owner`."),
    "clean-only": ("autopilot.reviewPolicy clean-only: CLEAN goes on to step 7. FINDINGS or "
                   "INCOMPLETE: step 8 with --state findings."),
    "fix-and-rereview": ("autopilot.reviewPolicy fix-and-rereview: CLEAN goes on to step 7. On "
                         "FINDINGS, read rounds_left from `{ledger} --status --root . --ticket "
                         "{ticket}`: above 0, fix every BLOCK and FIX inside the ticket's Touch, "
                         "commit, rerun step 4, then step 5 for the next round; at 0, step 8 "
                         "with --state findings. INCOMPLETE: step 8 with --state findings."),
}


# Every place crew's version is declared (CLAUDE.md: a plugin with its own plugin.json
# bumps in both, and PLUGINS.md's version claim is checked against it).
VERSION_FILES = ("plugin/crew/.claude-plugin/plugin.json, .claude-plugin/marketplace.json and "
                 "plugin/PLUGINS.md's `<!-- claim: plugin-version:crew -->` line")


def lane_prompt(root, slug, ticket, resume_round=None):
    """The one prompt every lane runs, rendered with absolute script paths
    (`${CLAUDE_PLUGIN_ROOT}` is a command-file substitution, not a variable a
    lane's Bash has). It carries no accept, reject, approve or merge command."""
    top = _top(root)
    lane, state = read_lane(top, slug, ticket)
    if state != "ok":
        raise WaveError(f"{ticket}'s lane file is {state}: run `crew_wave.py start --set {slug}`")
    policy = settings(top)["reviewPolicy"]

    def script(name):
        return "python3 " + _shell_path(os.path.join(SCRIPTS, name))

    version = lane.get("version") or UNKNOWN
    if version == "-":
        bump = ("3. version: this ticket touches no plugin/crew/ path; leave "
                f"{VERSION_FILES} alone.")
    elif version == UNKNOWN:
        bump = ("3. version: the wave could not tell this lane's version. If the ticket changed "
                "any plugin/crew/ path, write a question (the version to set; below) and go to "
                f"step 8 with --state question: never reach clean unbumped. Otherwise leave {VERSION_FILES} "
                "alone.")
    else:
        bump = (f"3. version: set crew's version to {version} in {VERSION_FILES}, "
                "all in one commit.")
    if resume_round is not None:
        resume = (f"Resume: round {resume_round} is already reserved and unrecorded, so do "
                  "not reserve another; run the reviewer for it and record it with "
                  f"`{script('review_run.py')} ... --round {resume_round}`.")
    else:
        resume = (f"Reserve each round with `{script('review_run.py')} ... --reserve-only` "
                  "before the reviewer runs, and record it with `--round N`.")
    shape = "\n".join(f"    {row}" for row in crew_autopilot.QUESTIONS_SHAPE)
    main = _shell_path(top)
    done = (f"{script('crew_wave.py')} lane-done --main {main} --set {slug} --ticket {ticket} "
            "--state <clean|findings|question|failed> --reason \"<one line>\"")
    return "\n".join([
        f"Ticket ID: {ticket}",
        f"You are lane {ticket} of wave {slug}. Your current directory is your own isolated "
        "worktree: work only here (--root .) and never write to another checkout's path. "
        "Never ask the owner anything; a question goes to a file and the lane stops.",
        f"1. lane-init: {script('crew_wave.py')} lane-init --root . --main {main} --set {slug} "
        f"--ticket {ticket}. If it prints `refused:` or exits non-zero, go to step 8 with "
        "--state failed and that reason.",
        f"2. implement: follow /crew:implement {ticket} here up to, not including, its last "
        "step's `/crew:review` (step 5 is the only review); commit on the ticket branch, with "
        "no Co-Authored-By trailer and no 'Generated with Claude Code' line.",
        bump,
        f"4. refresh: {script('crew_refresh_check.py')} --root . --ticket {ticket}; run each "
        "refresh command it names (/crew:onboard --refresh, /crew:diagram refresh, graphify "
        "update .) and commit it before the review.",
        f"5. review: follow /crew:review {ticket} (crew:reviewer while Codex is out) up to its "
        "recorded verdict only - none of its after-verdict steps (fixing, another round, accepting, "
        f"asking the owner); this policy decides instead. {resume} "
        + POLICY_TEXT[policy].format(ledger=script("review_ledger.py"), ticket=ticket),
        "6. after a fix, rerun step 4 before the next round.",
        f"7. done checks: {script('completion_audit.py')} --check --ticket {ticket} --root . - "
        "exit 0: step 8 with --state clean; anything else: step 8 with --state failed and its "
        "output.",
        f"8. lane-done, exactly once, then stop: {done}",
        "Questions: research first (crew:explorer for this repo, crew:researcher outside), then "
        f"write .work/tickets/{ticket}/questions.md in this shape, recommendation first, and "
        "go to step 8 with --state question:",
        shape,
        "A question for another session (a peer on a coordination channel) is never sent from "
        "this lane: return it in your report like any question (questions.md and the lane-done "
        "reason) for the main session to file in the record and ring.",
        crew_value.CORE,
        crew_value.DELETE,
        "Never, at any setting: accepting or rejecting a review, approving a plan, merging, or "
        "opening a PR. Those are the owner's. If a step needs one, it is a question.",
    ])


def lane_done(main, slug, ticket, state, reason):
    """Write the lane's one terminal state. Refuses a state outside STATES,
    and a lane file that is missing or unreadable."""
    if state not in STATES:
        raise WaveError(f"state {state!r} is not one of {'|'.join(STATES)}")
    top = _top(main)
    lane, got = read_lane(top, slug, ticket)
    if got != "ok":
        raise WaveError(f"{ticket}'s lane file is {got}; nothing written")
    if state in SET_UP and not lane.get("branch"):
        raise WaveError(f"{ticket}'s lane was never set up by lane-init, so it can only end "
                        "--state failed; nothing written")
    write_lane(top, slug, ticket, dict(lane, state=state, reason=reason or "", step="done"))


# --- collect: one batch for the owner ------------------------------------------------------------

OWNER_ACCEPTED = "owner-accepted"


def _open_questions(worktree, ticket):
    """(questions, problem): each open `## Q<n>` in the lane's questions.md as
    {"id", "title", "options": [(heading, cost)]}, the recommended option
    first. `problem` names a file that cannot be read."""
    path = os.path.join(worktree or "", ".work", "tickets", ticket, "questions.md")
    text = crew_common.read_text(path) if worktree else None
    if text is None:
        return [], f"{ticket}: questions.md unknown ({'unreadable' if worktree else 'no worktree'})"
    found = []
    blocks = crew_autopilot._question_blocks(text)  # pylint: disable=protected-access
    for number, title, _preamble, options, taken in blocks:
        if taken:
            continue
        rows = []
        for oid, rest, lines in options:
            cost = next((line.split("Cost:", 1)[1].strip() for line in lines
                         if crew_autopilot._COST_RE.match(line)), "")  # pylint: disable=protected-access
            rows.append((f"Option {oid}{rest}".strip(), cost))
        rows.sort(key=lambda row: crew_autopilot.RECOMMENDED not in row[0])
        found.append({"id": f"Q{number}", "title": title, "options": rows})
    return found, None


def _lane_row(top, slug, ticket, started, marks):
    """{"ticket", "state", "reason", "worktree", "version"} for one lane."""
    row = {"ticket": ticket, "state": UNKNOWN, "reason": "", "worktree": None, "version": None}
    if not started:
        return dict(row, reason="the wave was not started (no readable start.json)")
    if ticket not in started:
        return dict(row, state="later", reason="not in a started wave")
    if marks is None:
        return dict(row, reason="start.json's receipts map is unreadable; no receipt baseline")
    lane, state = read_lane(top, slug, ticket)
    if state != "ok":
        return dict(row, reason=f"its lane file is {state}")
    row.update(state=lane["state"], reason=lane.get("reason") or "", worktree=lane.get("worktree"),
               version=lane.get("version"))
    try:
        now = _receipt_mark(top, ticket)
    except Exception as exc:  # pylint: disable=broad-except
        return dict(row, state=UNKNOWN, reason=f"its review ledger could not be read ({exc})")
    if now and now[0] == OWNER_ACCEPTED and now != marks.get(ticket):
        return dict(row, state="failed", reason="accepted without the owner: an owner-accepted "
                    "receipt was written while the lane ran")
    return row


def collect(root, slug):
    """The whole wave, read-only: `{"lanes", "questions", "problems",
    "approvals", "land", "later"}`. A lane that cannot be read is `unknown`,
    never `clean`."""
    top = _top(root)
    data, state = read_set(top, slug)
    if state != "ok":
        raise WaveError(f"set {slug} is {state}")
    record, rstate = _read_json(start_path(top, slug))
    ok = rstate == "ok" and isinstance(record, dict) and isinstance(record.get("lanes"), list)
    started = record["lanes"] if ok else None
    marks = record.get("receipts", {}) if ok else {}
    if ok and not _valid_receipts(marks):
        marks = None  # no baseline: every started lane reads unknown, never clean (r1)
    ids = [row["id"] for row in data["tickets"]]
    problems = []
    # A lane that was started stays in the report even if the set file was rewritten without it;
    # an entry that is not a ticket id is a problem, never read (a path like `../x`).
    for entry in started or []:
        try:
            _plain_id(entry if isinstance(entry, str) else "")
        except crew_ticket.TicketError:
            problems.append(f"start.json lists {entry!r}, which is not a ticket id; not read")
            continue
        if entry not in ids:
            ids.append(entry)
    lanes = [_lane_row(top, slug, ticket, started, marks) for ticket in ids]
    questions = []
    for lane in lanes:
        if lane["state"] != "question":
            continue
        found, problem = _open_questions(lane["worktree"], lane["ticket"])
        questions += [dict(q, ticket=lane["ticket"]) for q in found]
        problems += [problem] if problem else []
    unapproved = []
    for ticket in ids:
        try:
            approved = crew_ticket.accepted(top, ticket)["status"] == "approved"
        except Exception:  # pylint: disable=broad-except
            approved = False
        if not approved:
            unapproved.append(ticket)
    approvals = ([f"/crew:approve {unapproved[0]}"] if len(unapproved) == 1 else
                 [f"/crew:approve {' '.join(unapproved)}", "/crew:approve --confirm"]
                 if unapproved else [])
    land = [[lane["ticket"], lane["version"] or UNKNOWN] for lane in lanes
            if lane["state"] == "clean"]
    return {"set": slug, "lanes": lanes, "questions": questions, "problems": problems,
            "approvals": approvals, "land": land, "later": (record.get("later") or []) if ok else []}


def collect_text(result):
    lines = [f"{lane['ticket']} {lane['state']}" + (f" - {lane['reason']}" if lane["reason"] else "")
             + (f" [{lane['worktree']}]" if lane["worktree"] else "") for lane in result["lanes"]]
    lines.append(f"Questions ({len(result['questions'])}):")
    for question in result["questions"]:
        lines.append(f"  {question['ticket']} {question['id']}: {question['title']}")
        lines += [f"    {heading} - Cost: {cost}" for heading, cost in question["options"]]
    lines += [f"  {problem}" for problem in result["problems"]]
    lines.append("Approvals to type:")
    lines += [f"  {line}" for line in result["approvals"]] or ["  (none)"]
    lines.append("Land order (clean): " + (", ".join(f"{t} {v}" for t, v in result["land"])
                                           or "(none)"))
    lines.append("Later waves: " + (", ".join(f"{t} ({why})" for t, why in result["later"])
                                    or "(none)"))
    return "\n".join(lines)


# --- cleanup: merged lanes' worktrees (Step 11) --------------------------------------------------

def _default_ref(top):
    """`origin/<default>` as the remote says it now, or None when it cannot be
    told. Neither a local origin/HEAD nor a guessed origin/main proves it: the
    default may have moved since (group review r1, rush g0), so "cannot tell"
    keeps the lane."""
    code, out = _git(top, "ls-remote", "--symref", "origin", "HEAD")
    heads = [line[len("ref: "):].split("\t")[0] for line in out.splitlines()
             if line.startswith("ref: ") and line.endswith("\tHEAD")] if code == 0 else []
    if len(heads) != 1 or not heads[0].startswith("refs/heads/"):
        return None
    name = heads[0][len("refs/heads/"):]
    code, _ = _git(top, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{name}")
    return f"origin/{name}" if code == 0 and name else None


def _merged(top, commit, ref):
    """True, False, or None (could not tell) for `commit` reachable from `ref`."""
    code, _ = _git(top, "merge-base", "--is-ancestor", commit, ref)
    return {0: True, 1: False}.get(code)


# crew's own machine-local state that lane-init's activate writes (scope_base.RECORD);
# not lane work, so it does not keep a worktree.
CREW_STATE = frozenset({".crew/.scope-base"})


def _dirt(worktree, main_top):
    """'' when clean, else why not; None when git could not say. An ignored
    file byte-identical to the main checkout's copy (lane-init's ticket folder
    and config), and crew's own CREW_STATE, are not the lane's and do not count."""
    # --ignored: a lane's .work/ ticket copy, questions.md and review files are ignored
    # by the repo, yet exist only in that worktree (codex review, rush g0).
    code, out = _git(worktree, "status", "--porcelain", "--ignored", "--untracked-files=all")
    if code != 0:
        return None
    lines = [line for line in out.splitlines() if line.strip() and not (
        line.startswith("!! ") and (line[3:] in CREW_STATE or _same_bytes(
            os.path.join(worktree, line[3:]), os.path.join(main_top, line[3:]))))]
    if not lines:
        return ""
    untracked = sum(1 for line in lines if line.startswith("??"))
    ignored = sum(1 for line in lines if line.startswith("!!"))
    changed = len(lines) - untracked - ignored
    parts = ([f"dirty ({changed} changed)"] if changed else []) + (
        [f"untracked ({untracked} files)"] if untracked else []) + (
        [f"ignored files ({ignored})"] if ignored else [])
    return ", ".join(parts)


def _clean_lane(top, lane, ref, trees):
    """(removed, reason) for one lane. Removes only a worktree that is clean,
    with no untracked file, whose HEAD and branch are both on `ref`; never
    `--force`, never `branch -D`."""
    if lane.get("state") not in STATES:  # a pending or running lane has not landed
        return False, f"not landed: the lane is {lane.get('state') or 'unknown'}"
    branch = lane.get("branch") or branch_for(lane["ticket"])
    code, head = _git(top, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
    if code == 0 and head == lane.get("base"):
        return False, f"not landed: {branch} has no commit past its base"
    worktree = next((p for p, name in trees.items() if name == branch), None)
    recorded = lane.get("worktree")
    if worktree and not (recorded and os.path.normcase(os.path.realpath(worktree))
                         == os.path.normcase(os.path.realpath(recorded))):
        return False, (f"not the lane's worktree: {branch} is checked out in {worktree}, the lane "
                       f"recorded {recorded or 'none'}")
    if code != 0:
        return False, ("not merged: no lane branch" if worktree is None
                       else f"could not tell: {branch} is not a branch here")
    merged = _merged(top, head, ref)
    if merged is None:
        return False, f"could not tell whether {branch} is on {ref}"
    if not merged:
        return False, f"not merged: {branch} has commits that are not on {ref}"
    if worktree:
        dirt = _dirt(worktree, top)
        if dirt is None:
            return False, f"could not tell whether {worktree} is clean"
        if dirt:
            return False, f"{dirt} in {worktree}"
        code, wt_head = _git(worktree, "rev-parse", "HEAD")
        if code != 0 or _merged(top, wt_head, ref) is not True:
            return False, f"unpushed commits: {worktree}'s HEAD is not on {ref}"
        if _git(top, "worktree", "remove", worktree)[0] != 0:
            return False, f"could not tell: git worktree remove {worktree} refused"
    if _git(top, "branch", "-d", branch)[0] != 0:
        return bool(worktree), (f"worktree removed; {branch} kept: git branch -d refused it "
                                "(not merged into this checkout's HEAD)")
    return True, f"worktree {worktree or '(none)'} and branch {branch} removed"


def cleanup(root, slug):
    """`{"lanes": [{"ticket", "removed", "reason"}]}`: every lane of the set,
    each removed only when merged into origin's default branch and clean.
    Anything that cannot be told is kept and says so."""
    top = _top(root)
    data, state = read_set(top, slug)
    if state != "ok":
        raise WaveError(f"set {slug} is {state}")
    rows = []
    fetched = _git(top, "fetch", "--quiet", "origin")[0] == 0
    ref = _default_ref(top) if fetched else None
    trees = worktrees(top)
    for ticket in [row["id"] for row in data["tickets"]]:
        lane, lstate = read_lane(top, slug, ticket)
        if lstate != "ok":
            rows.append({"ticket": ticket, "removed": False,
                         "reason": f"could not tell: its lane file is {lstate}"})
            continue
        if not fetched or ref is None or trees is None:
            why = ("git fetch origin failed" if not fetched else
                   "origin's default branch is unknown" if ref is None else
                   "git could not list worktrees")
            rows.append({"ticket": ticket, "removed": False, "reason": f"could not tell: {why}"})
            continue
        removed, reason = _clean_lane(top, dict(lane, ticket=ticket), ref, trees)
        if removed:
            write_lane(top, slug, ticket, dict(lane, worktree=None, removed=True))
        rows.append({"ticket": ticket, "removed": removed, "reason": reason})
    _git(top, "worktree", "prune")
    return {"set": slug, "lanes": rows}


def cleanup_text(result):
    return "\n".join(f"{'removed' if row['removed'] else 'kept'} {row['ticket']}: {row['reason']}"
                     for row in result["lanes"])


# --- CLI ------------------------------------------------------------------------------

def _parse_deps(values):
    deps = {}
    for value in values or []:
        ticket, sep, rest = value.partition("=")
        parts = [d.strip() for d in rest.split(",")]
        # `T-1=` or `T-1=,` is a typo, never "no dependencies": only `none` says that
        # (group review r5, rush g0).
        if not sep or (rest.strip() != "none" and not all(parts)):
            raise WaveError(f"--deps {value!r} is not <id>=<id>,<id> or <id>=none")
        key = _plain_id(ticket.strip())
        if key in deps:  # a later flag must not quietly replace an earlier one (group review r10)
            raise WaveError(f"--deps names {key} twice; give its dependencies once")
        deps[key] = [] if rest.strip() == "none" else [_dep_id(d) for d in parts]
    return deps


def wave_args(top, got, rest):
    """`crew_autopilot.route_args` for `wave` (T-0029): nothing, `--set <slug>`,
    or ticket ids -- each INDEX-shaped or an existing ticket folder, once.
    Anything else stops (`route` has already applied `focus_guard`). Lives
    here, not in crew_autopilot.py, which is at `.pylintrc`'s max-module-lines."""
    base = dict(got, ticket="", set="", tickets=[])
    if rest[:1] == ["--set"]:
        if len(rest) != 2 or not SLUG_RE.fullmatch(rest[1]):
            return dict(base, stop=True, reason=WAVE_ARGS)
        base["set"] = rest[1]
    elif rest:
        if len(set(rest)) != len(rest) or not all(
                crew_autopilot._INDEX_ID.fullmatch(w)  # pylint: disable=protected-access
                or crew_autopilot._existing_ticket(top, w)  # pylint: disable=protected-access
                for w in rest):
            return dict(base, stop=True, reason=WAVE_ARGS)
        base["tickets"] = list(rest)
    return base


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    made = sub.add_parser("set")
    made.add_argument("--root", default=".")
    made.add_argument("--slug", required=True)
    made.add_argument("--tickets", nargs="+", required=True)
    made.add_argument("--deps", action="append", default=[])
    planned = sub.add_parser("plan")
    planned.add_argument("--root", default=".")
    planned.add_argument("--json", action="store_true")
    which = planned.add_mutually_exclusive_group()
    which.add_argument("--set", dest="slug", default=None)
    which.add_argument("--tickets", nargs="+", default=None)
    started = sub.add_parser("start")
    started.add_argument("--root", default=".")
    started.add_argument("--set", dest="slug", required=True)
    started.add_argument("--json", action="store_true")
    init = sub.add_parser("lane-init")
    done = sub.add_parser("lane-done")
    for action in (init, done):
        action.add_argument("--main", required=True)
        action.add_argument("--set", dest="slug", required=True)
        action.add_argument("--ticket", required=True)
    init.add_argument("--root", default=".")
    prompt = sub.add_parser("lane-prompt")
    prompt.add_argument("--root", default=".")
    prompt.add_argument("--set", dest="slug", required=True)
    prompt.add_argument("--ticket", required=True)
    prompt.add_argument("--resume-round", type=int, default=None)
    done.add_argument("--state", required=True)
    done.add_argument("--reason", default="")
    swept = sub.add_parser("cleanup")
    swept.add_argument("--root", default=".")
    swept.add_argument("--set", dest="slug", required=True)
    swept.add_argument("--json", action="store_true")
    gathered = sub.add_parser("collect")
    gathered.add_argument("--root", default=".")
    gathered.add_argument("--set", dest="slug", required=True)
    gathered.add_argument("--json", action="store_true")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    # Read-only commands: git must not even refresh the index's stat cache.
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        if args.action == "set":
            write_set(args.root, args.slug, args.tickets, _parse_deps(args.deps))
            print(f"set {args.slug}: {' '.join(args.tickets)}")
            return 0
        if args.action == "plan":
            if not args.slug and not args.tickets:
                print(list_sets(args.root))
                return 0
            result = plan(args.root, args.slug, args.tickets)
            print(json.dumps(result, indent=2) if args.json else plan_text(result))
            return 1 if result["stop"] else 0
        if args.action == "start":
            result = start(args.root, args.slug)
            print(json.dumps(result, indent=2) if args.json else "\n".join(result["lines"]))
            return 1 if result["stop"] else 0
        if args.action == "lane-init":
            os.environ.pop("GIT_OPTIONAL_LOCKS", None)
            ok, reason = lane_init(args.root, args.main, args.slug, args.ticket)
            print(f"lane-init {args.ticket}: ok" if ok else f"lane-init {args.ticket}: refused: {reason}")
            return 0 if ok else 1
        if args.action == "cleanup":
            os.environ.pop("GIT_OPTIONAL_LOCKS", None)
            result = cleanup(args.root, args.slug)
            print(json.dumps(result, indent=2) if args.json else cleanup_text(result))
            return 0
        if args.action == "collect":
            result = collect(args.root, args.slug)
            print(json.dumps(result, indent=2) if args.json else collect_text(result))
            return 0
        if args.action == "lane-prompt":
            print(lane_prompt(args.root, args.slug, args.ticket, args.resume_round))
            return 0
        if args.action == "lane-done":
            lane_done(args.main, args.slug, args.ticket, args.state, args.reason)
            print(f"lane {args.ticket}: {args.state}")
            return 0
    except (WaveError, crew_ticket.TicketError, OSError) as exc:
        sys.stderr.write(f"crew-wave: {exc}\n")
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
