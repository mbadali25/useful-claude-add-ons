#!/usr/bin/env python3
"""Config fix: the WRITE step behind `crew_config_doctor.py --apply`.

    python crew_config_doctor.py [--repo DIR] [--global-file PATH] --apply [--json]

Slice 2 of "when crew has a new version, validate the configuration and remove
the fields that no longer exist". Slice 1 (`crew_config_doctor`) only reports.
This module removes ONE kind of key, and nothing else:

  a TOMBSTONED key: a key in `crew_dropped.DROPPED` (what L-0725 removed) that
  still holds the default it had.

Every other finding is reported and left exactly as written: a removed key
holding another value (the owner decides), a key crew's registry does not list
(`unregistered`: the registry lags the code, so it may still be read), a
wrong-layer or out-of-range value, and EVERY key under a humanOnly, trust-root
or protected root (the protected-key comparator, `crew_humanonly`, `scope.allowCliApproval`,
`guards.git.allow`, `approvals.*`, `environments`...), which the owner changes
with their own words. Nothing is moved from one layer to the other.

For each of the two layers (the repo's own `.crew/config.json`, and the machine
file every repo shares) that has something to remove:

  1. the file is read once, as bytes, and the removal is planned from those bytes;
  2. a copy of exactly those bytes is saved beside it as `<file>.bak-<UTC>`
     (owner-only permissions) together with `<file>.bak-<UTC>.report.json`
     (key names and kinds, never a value);
  3. the file is read again: if it is no longer the bytes the plan was made
     from (another session wrote it), the backup is removed and the plan is
     rebuilt from the new bytes ONCE; a second change writes nothing and says
     so;
  Steps 1-4 run under the config lock every crew writer takes
  (`crew_config_files`); if it is held, nothing is written.
  4. the new bytes replace the file with `crew_migrate.atomic_write` (a unique
     temp file beside it, `os.replace`): the file is never truncated in place.
     Its line endings, BOM, indent and file mode are kept.

A repo config whose `schema` is NEWER than this plugin is warned about and not
rewritten (downgrade safety), and so is a repo layer that is only the main
checkout's file seen from a linked worktree, a file that is a symlink, and one
that cannot be read. Run twice, the second run finds nothing to remove and
writes nothing and no backup (idempotent).

Why removing a tombstoned key at its old default is safe: `crew_dropped.DROPPED` is
append-only and no key in it is ever revived with a different default. If either
stopped being true, a key removed here could once have been a live setting.

A writer that does not take the lock (a hand edit) can still land between step
3 and the replace, and is then lost. The backup holds the
bytes this tool read, so nothing is unrecoverable.

A config VALUE is never printed, in text, JSON or the report file.

Exit codes: 0 every layer was fixed or had nothing to remove; 1 a layer was
skipped for a safe reason (newer schema, inherited, symlink, changed during the
apply); 3 could not tell or could not write (unreadable file, a file nested too
deeply to read, a repo `schema` that is not an integer, not in a git repo,
write failure).

SessionStart opts into a narrower mode (`auto=True`). A file is edited only if
re-rendering it unchanged reproduces its bytes, and only tombstones on a
positive list are removed. The machine file also needs `guards.git.allow` absent
or "off" and no pending confirmation. No receipt is touched.

For manual apply the machine file carries the owner's confirmed `guards.git.allow`: that
receipt is bound to the file's bytes, so after the rewrite it is re-bound to the
new bytes (`crew_gitallow.rebind`, best effort, fails closed to "off"). A switch
that was not confirmed is never turned on, and the result says `gitAllowRebound`
(true, false, or null when no receipt backed the file).
"""

import contextlib
import copy
import datetime
import json
import os
import re
import stat

import crew_common
import crew_config
import crew_config_doctor as doctor
import crew_config_files
import crew_dropped
import crew_gitallow
import crew_humanonly
import crew_migrate

EXIT_OK, EXIT_SKIPPED, EXIT_COULD_NOT = 0, 1, 3

# Layer outcomes. `would-write` is a dry run that found something to remove.
CLEAN, ABSENT, WROTE, WOULD_WRITE = "clean", "absent", "written", "would-write"
SKIP_NEWER, SKIP_INHERITED = "skipped-newer-schema", "skipped-inherited"
SKIP_SYMLINK, SKIP_CHANGED = "skipped-symlink", "skipped-changed-during-apply"
SKIP_UNREADABLE, FAILED = "skipped-unreadable", "failed"
HELD = "skipped-held"
BUSY = "skipped-locked"
# Seconds to wait for another crew config writer before giving up until next time.
LOCK_WAIT = 1.0
SKIPPED = (SKIP_NEWER, SKIP_INHERITED, SKIP_SYMLINK, SKIP_CHANGED, HELD)
COULD_NOT = (SKIP_UNREADABLE, FAILED, BUSY)

_INDENT = re.compile(r'^([ \t]+)"', re.MULTILINE)


class _Changed(Exception):
    """The file is no longer the bytes the plan was made from."""


class _Internal(Exception):
    """The planned result is not exactly the original minus the removed keys."""


def _utc_stamp(now=None):
    return (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y%m%dT%H%M%SZ")


def _read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def _style(raw):
    """`(bom, newline, indent)` of an existing JSON file, so a rewrite keeps
    the shape its owner gave it."""
    text = raw.decode("utf-8-sig")
    indent = _INDENT.search(text)
    return (raw.startswith(b"\xef\xbb\xbf"), "\r\n" if "\r\n" in text else "\n",
            indent.group(1) if indent else "  ")


def _render_bytes(cfg, raw):
    bom, newline, indent = _style(raw)
    text = json.dumps(cfg, indent=indent, ensure_ascii=False) + "\n"
    data = text.replace("\n", newline).encode("utf-8")
    return (b"\xef\xbb\xbf" + data) if bom else data


def _remove_key(cfg, parts):
    """Delete the leaf at `parts`, then each parent the removal left empty
    (one that was already empty, or is protected, stays)."""
    chain = [cfg]
    for part in parts[:-1]:
        if not isinstance(chain[-1].get(part), dict):
            return  # already gone (the same key listed twice): nothing to remove
        chain.append(chain[-1][part])
    if parts[-1] not in chain[-1]:
        return
    del chain[-1][parts[-1]]
    for depth in range(len(parts) - 1, 0, -1):
        if chain[depth] == {} and not doctor.is_protected(".".join(parts[:depth])):
            del chain[depth - 1][parts[depth - 1]]
        else:
            break


_MISSING = object()


def removable(layer, cfg):
    """Dotted keys to remove from `cfg`: tombstoned (in `DROPPED`), at their
    old default, not protected. Decided here again from the file's own value,
    not taken on trust from the report."""
    out = []
    for finding in doctor.diagnose_layer(layer, cfg):
        if finding["action"] != doctor.WOULD_REMOVE:
            continue
        key = finding["key"]
        row = crew_dropped.DROPPED.get(key)
        if row is None or doctor.is_protected(key):
            continue
        default = row[0]
        if layer == "machine":
            default = crew_dropped.GLOBAL_DEFAULTS.get(key, default)
        node = cfg
        for part in key.split("."):
            node = node[part] if isinstance(node, dict) and part in node else _MISSING
        if node is _MISSING or type(node) is not type(default) or node != default:
            continue
        out.append(key)
    return sorted(set(out))


# Positive list by replacement constant, so new tombstones, gates, external
# writes, disclosure, command execution and consent settings default to held.
_AUTO_CONSTANTS = frozenset("""
CHANGE_SDP_TEMPLATE CHANGE_JIRA_ISSUE_TYPE CHANGE_CATEGORY
CONTEXT_BUDGET_TOKENS STALE_HANDOFF_MAX_AGE_HOURS STALE_HANDOFF_MAX_COMMITS_BEHIND
DOCS_THEME DOCS_REPORT_THEME OBSIDIAN_COLUMNS PM_ENABLED PM_MODE PM_QUIET_LINES
PM_MAX_LINES GRANULARITY_DEFAULT RESUME_TYPE_DELAY_SECONDS RESUME_READY_TIMEOUT_SECONDS
""".split())


def _auto_removable(key):
    replacement = crew_dropped.DROPPED[key][1]
    return key not in crew_dropped.NARROWED and (
        replacement == "retired: read only for display"
        or replacement.removeprefix("crew_state.") in _AUTO_CONSTANTS)


def _plan(layer, raw, auto=False):
    """`(cfg, new_cfg, removed, findings)` for these bytes."""
    cfg = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=doctor._no_repeats)  # pylint: disable=protected-access
    if not isinstance(cfg, dict):
        raise ValueError("not a JSON object")
    findings = doctor.diagnose_layer(layer, cfg)
    removed = removable(layer, cfg)
    if auto:
        removed = [key for key in removed if _auto_removable(key)]
    new_cfg = copy.deepcopy(cfg)
    for key in removed:
        _remove_key(new_cfg, tuple(key.split(".")))
    before = dict(doctor._leaves(cfg))  # pylint: disable=protected-access
    # A protected parent (`autopilot`...) whose tombstoned children all went stays as
    # `{}`: that new empty leaf is expected, not a defect.
    after = {parts: value for parts, value in doctor._leaves(new_cfg)  # pylint: disable=protected-access
             if not (value == {} and parts not in before)}
    gone = {tuple(key.split(".")) for key in removed}  # by path: a flat key spelled the same stays
    expect = {parts: value for parts, value in before.items() if parts not in gone}
    if after != expect:
        raise _Internal("the result is not the original minus the removed keys")
    return cfg, new_cfg, removed, findings


def _classify(findings, removed):
    """The report groups: every key by name and kind, never a value."""
    def names(pick):
        return sorted({f["key"] for f in findings if pick(f)})
    return {
        "removed": list(removed),
        "keptUnknown": names(lambda f: f["kind"] in ("unregistered", "pending")),
        "needsOwner": names(lambda f: f["action"] == doctor.NEEDS_OWNER),
        "protectedKept": names(lambda f: doctor.is_protected(f["key"])
                               and f["action"] != doctor.WOULD_REMOVE),
        "otherKept": names(lambda f: f["action"] == doctor.REPORT_ONLY
                           and f["kind"] not in ("unregistered", "pending")
                           and not doctor.is_protected(f["key"])),
    }


def _exclusive_copy(path, data, stamp):
    """Create `<path>.bak-<stamp>` (then `-1`, `-2`...) that did not exist, with
    owner-only permissions, holding `data`. Returns its path."""
    for n in range(1000):
        name = f"{path}.bak-{stamp}" + (f"-{n}" if n else "")
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                         0o600)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            with contextlib.suppress(OSError):
                os.remove(name)  # a failed write leaves no partial restore point
            raise
        return name
    raise OSError("no free backup name")


def _switch_off(cfg):
    """True only where `crew_gitallow.read_layer` and `normalise` read the
    switch as off: absent or null at any level, or "off"."""
    guards = cfg.get("guards")
    if guards is None:
        return True
    if not isinstance(guards, dict):
        return False
    git = guards.get("git")
    if git is None:
        return True
    return isinstance(git, dict) and crew_gitallow.normalise(git.get("allow")) == crew_gitallow.OFF


def _auto_hold(layer, path, cfg, raw):
    if layer == "machine" and not _switch_off(cfg):
        return "guards.git.allow is set or could not be determined"
    if _render_bytes(cfg, raw) != raw:
        return "formatting would change outside the fix"
    if layer == "repo":
        # No receipt binds the repo file. It does feed the verify fingerprint,
        # so a rewrite makes the gate run again (never skip).
        return ""
    records, problems = crew_humanonly.all_records(crew_humanonly.store_dir(path))
    if problems:
        return "could not read the confirmation store"
    target = crew_humanonly.target_key(path)
    if any(r.get("state") == crew_humanonly.PENDING and
           (r.get("target") == target or r.get("layer") == "machine")
           for r in records):
        return "pending confirmation depends on the file digest"
    return ""


def _write_once(layer, path, raw, stamp, info):
    """One attempt from the bytes `raw`. Returns the layer result, or raises
    `_Changed` (the file moved under us; the backup is already removed)."""
    auto = info["auto"]
    cfg, new_cfg, removed, findings = _plan(layer, raw, auto)
    result = _classify(findings, removed)
    if auto and any(f["kind"] == "obsolete" for f in findings):
        try:
            reason = _auto_hold(layer, path, cfg, raw)
        except Exception:  # pylint: disable=broad-except
            reason = "could not establish that automatic cleanup is safe"
        if reason:
            result.update(why=reason, removed=[])
        result["held"] = sorted({f["key"] for f in findings if f["kind"] == "obsolete"
                                 and f["key"] not in result["removed"]})
        result["protectedKept"] = sorted(set(result["protectedKept"]) | {
            ".".join(parts) for parts, _ in doctor._leaves(cfg)  # pylint: disable=protected-access
            if doctor.is_protected(".".join(parts))})
        if reason or (not removed and result["held"]):
            result.setdefault("why", "held obsolete settings")
            return HELD, result, None
    if not removed:
        return CLEAN, result, None
    if not info["apply"]:
        return WOULD_WRITE, result, None
    new_bytes = _render_bytes(new_cfg, raw)
    if json.loads(new_bytes.decode("utf-8-sig")) != new_cfg:
        raise _Internal("the rewritten file does not parse back to the planned config")
    mode = stat.S_IMODE(os.stat(path).st_mode)
    backup = _exclusive_copy(path, raw, stamp)
    try:
        if auto:
            info["reportFile"] = _write_report(backup, layer, result, info["crew"], stamp)
        if _read_bytes(path) != raw or (auto and os.path.islink(path)):
            if auto:
                os.remove(info.pop("reportFile"))
            os.remove(backup)  # the plan is stale: this copy is not its restore point
            raise _Changed
        # Machine file only: the receipt that backs `guards.git.allow` is bound to the
        # file's bytes, so the rewrite must re-bind it (as crew's own writer does).
        # It is read here, before the replace, and never created.
        before = None
        if not auto and layer == "machine" and crew_gitallow.KEY not in removed:
            before = crew_gitallow.backing(path, global_path=path)
        crew_migrate.atomic_write(path, new_bytes, mode)
        if not auto and layer == "machine":
            info["gitAllowRebound"] = _rebind(path, before)
    except _Changed:
        raise
    except BaseException:
        with contextlib.suppress(OSError):
            if _read_bytes(path) == raw:
                if info.get("reportFile"):
                    os.remove(info["reportFile"])
                os.remove(backup)  # the write did not land: the copy is redundant
        raise
    return WROTE, result, backup


def _rebind(path, before):
    """True when the receipt was re-bound to the rewritten file, False when it
    could not be (the switch then reads off until confirmed again, never on),
    None when no receipt backed the file. Best effort: never fails the fix."""
    if before is None:
        return None
    try:
        return bool(crew_gitallow.rebind(path, before, global_path=path))
    except Exception:  # noqa: BLE001  # pylint: disable=broad-except
        return False


def _write_report(backup, layer, result, crew_version, stamp):
    body = {"crew": crew_version, "layer": layer, "utc": stamp, "backup": os.path.basename(backup),
            "valuesIncluded": False, **result}
    data = (json.dumps(body, indent=2, sort_keys=True) + "\n").encode("utf-8")
    name = backup + ".report.json"
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    return name


def fix_layer(layer, path, apply, skip=None, newer=False, stamp=None, crew_version="unknown",
              auto=False):
    """Fix one layer. `skip` is a pre-decided skip status (inherited...),
    `newer` the repo's newer-schema flag. Returns the layer's result dict."""
    out = {"layer": layer, "file": doctor.LABELS[layer], "status": ABSENT, "removed": [],
           "keptUnknown": [], "needsOwner": [], "protectedKept": [], "otherKept": [],
           "backup": None, "reportFile": None, "why": "", "gitAllowRebound": None}
    if skip:
        out["status"], out["why"] = skip
        return out
    if auto and path:
        try:
            os.lstat(path)
        except FileNotFoundError:
            return out
        except OSError:
            out["status"] = SKIP_UNREADABLE
            return out
    elif not path or not os.path.lexists(path):
        return out
    if newer:
        out["status"] = SKIP_NEWER
        out["why"] = "the schema is newer than this crew: not rewritten"
        return out
    if os.path.islink(path):
        out["status"] = SKIP_SYMLINK
        out["why"] = "the file is a symlink: not rewritten"
        return out
    stamp = stamp or _utc_stamp()
    info = {"apply": apply, "gitAllowRebound": None, "auto": auto, "crew": crew_version}
    # The lock every crew config writer takes, held from the read to the replace
    # so this write cannot undo theirs. A dry run writes nothing and takes none.
    take = crew_config_files.machine_lock if layer == "machine" else crew_config_files.Lock
    try:
        with take(path, LOCK_WAIT) if apply else contextlib.nullcontext():
            raw = _read_bytes(path)
            for attempt in (1, 2):
                try:
                    status, result, backup = _write_once(layer, path, raw, stamp, info)
                    break
                except _Changed:
                    if attempt == 2:
                        out["status"] = SKIP_CHANGED
                        out["why"] = ("the file changed twice while it was being fixed: "
                                      "nothing written")
                        return out
                    raw = _read_bytes(path)
        out.update(result)
        out["status"] = status
        out["gitAllowRebound"] = info["gitAllowRebound"]
        if backup:
            out["backup"] = backup
            if auto:
                out["reportFile"] = info["reportFile"]
                return out
            try:
                out["reportFile"] = _write_report(backup, layer, result, crew_version, stamp)
            except OSError as exc:  # the fix landed; only its report file did not
                out["why"] = f"fixed, but the report file could not be written ({type(exc).__name__})"
    except crew_config_files.Busy:
        out["status"] = BUSY
        out["why"] = (f"the config lock {path}.lock is held: nothing written. If no crew "
                      "command is running, a killed hook left it: remove that file by hand")
    except RecursionError:
        out["status"] = SKIP_UNREADABLE
        out["why"] = "could not tell: the file is nested too deeply to read; nothing written"
    except (OSError, ValueError, _Internal, KeyError) as exc:
        out["status"] = (FAILED if isinstance(exc, (OSError, _Internal, KeyError))
                         else SKIP_UNREADABLE)
        out["why"] = f"{type(exc).__name__}: {exc}"
    return out


def run(repo_dir, global_file=None, apply=False, stamp=None, *, auto=False,
        layers_due=("repo", "machine"), expected_version=None):
    """The whole fix, dry run unless `apply`. Never touches a path other than
    the opened repo's own `.crew/config.json` and the machine file."""
    if auto:
        # Platform already selected the root. Never follow a linked worktree
        # to another checkout or launch git to resolve it.
        repo_file = os.path.join(repo_dir, ".crew", "config.json")
        source, note, problem = crew_common.SOURCE_OWN, "", None
    else:
        repo_file, source, note, problem = doctor.resolve_repo(os.path.abspath(repo_dir))
    global_file = global_file or crew_config.GLOBAL_CONFIG_PATH
    report = doctor.diagnose(repo_file, global_file, source, note, problem)
    version = report["crew"]
    if auto and expected_version is not None and version != expected_version:
        raise ValueError("crew version changed")
    stamp = stamp or _utc_stamp()
    layers = []
    repo_skip = None
    if (auto and report["layers"]["repo"] == "absent"
            and os.path.isfile(os.path.join(repo_dir, ".git"))):
        repo_skip = (SKIP_INHERITED, "no local config, possible inherited worktree config")
    elif problem:
        repo_skip = (SKIP_UNREADABLE, problem)
    elif source == crew_common.SOURCE_MAIN:
        repo_skip = (SKIP_INHERITED, "this worktree reads the main checkout's config: "
                     "run it from the main checkout")
    elif report["layers"]["repo"] == "unreadable":
        repo_skip = (SKIP_UNREADABLE, "could not tell: the repo config cannot be read")
    elif report["schemaUnreadable"]:
        repo_skip = (SKIP_UNREADABLE, "could not tell: the repo config's schema is not an "
                     "integer, so it may be newer than this crew: not rewritten")
    if not auto or "repo" in layers_due:
        layers.append(fix_layer("repo", repo_file, apply, repo_skip, report["newerSchema"], stamp,
                                version, auto))
    machine_skip = ((SKIP_UNREADABLE, "could not tell: the machine config cannot be read")
                    if report["layers"]["machine"] == "unreadable" else None)
    if not auto or "machine" in layers_due:
        layers.append(fix_layer("machine", global_file, apply, machine_skip, False, stamp,
                                version, auto))
    statuses = [item["status"] for item in layers]
    code = (EXIT_COULD_NOT if any(s in COULD_NOT for s in statuses)
            else EXIT_SKIPPED if any(s in SKIPPED for s in statuses) else EXIT_OK)
    return {"crew": version, "mode": "apply" if apply else "dry-run", "layers": layers,
            "sourceNote": note, "exit": code,
            "removedTotal": sum(len(item["removed"]) for item in layers)}


def render(report):
    lines = [f"crew config fix ({report['mode']}), crew {report['crew']}"]
    if report["sourceNote"]:
        lines.append(f"repo config source: {doctor._shown(report['sourceNote'])}")  # pylint: disable=protected-access
    for item in report["layers"]:
        head = f"{item['layer']} layer ({item['file']}): {item['status']}"
        if item["why"]:
            head += f" - {doctor._shown(item['why'])}"  # pylint: disable=protected-access
        lines.append(head)
        verb = "would remove" if item["status"] == WOULD_WRITE else "removed"
        for label, key in ((verb, "removed"),
                           ("kept, not in crew's registry (it may still be read)", "keptUnknown"),
                           ("kept, needs the owner (removed key, non-default value)", "needsOwner"),
                           ("kept, protected (owner-only)", "protectedKept"),
                           ("kept, other", "otherKept")):
            if item[key]:
                lines.append(f"  {label}: "
                             + ", ".join(doctor._shown(k) for k in item[key]))  # pylint: disable=protected-access
        if item.get("gitAllowRebound") is False:
            lines.append("  guards.git.allow receipt could not be re-bound: the switch reads "
                         "as off until confirmed again")
        if item["backup"]:
            lines.append(f"  backup: {doctor._shown(item['backup'])}")  # pylint: disable=protected-access
            lines.append(f"  report: {doctor._shown(item['reportFile'])}")  # pylint: disable=protected-access
    lines.append(f"crew {report['crew']}: {report['removedTotal']} tombstoned "
                 + ("key(s) would be removed - nothing was changed (add --apply)"
                    if report["mode"] == "dry-run" else "key(s) removed"))
    return "\n".join(lines)


def main_apply(repo, global_file, as_json):
    """Entry for `crew_config_doctor.py --apply`."""
    report = run(repo, global_file, apply=True)
    print(json.dumps(report, indent=2, sort_keys=True) if as_json else render(report))
    return report["exit"]
