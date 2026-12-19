#!/usr/bin/env python3
"""Config doctor: a READ-ONLY report of what is stale or wrong in the two crew
config layers. Without `--apply` it writes nothing, to any file, ever.

    python crew_config_doctor.py [--repo DIR] [--global-file PATH] [--json]
    python crew_config_doctor.py [--repo DIR] [--global-file PATH] [--json] --apply

Slice 1 of "when crew has a new version, validate the configuration and remove
the fields that no longer exist" finds and reports (this module's `diagnose`
never writes). `--apply` (slice 2) hands the same findings to `crew_config_fix`,
which removes ONLY a tombstoned key still at its old default, after a backup;
see that module. The SessionStart notice is a separate slice.

Layers: the machine file (`~/.claude/crew/config.json`) and the repo file
(`.crew/config.json`). Per layer, each finding has a `kind`:

  obsolete       the key is in `crew_dropped.DROPPED` (removed in L-0725). The
                 detail says whether it holds the default it had or another
                 value, never the value. A key in `NARROWED` also says that its
                 non-default value used to restrict something.
  unregistered   not in `crew_keys.KEY_META`, `COMING` or `DROPPED`, and not a
                 runtime-written root (`platform`). crew's registry lags the
                 code, so this is NOT evidence the key is dead: it may still be
                 read, and nothing will remove it.
  pending        a key in `crew_keys.COMING`: approved, not landed yet. Kept.
  wrong-layer    a known key in a layer that ignores it.
  invalid-value  a value outside the registry's allowed set (the key and the
                 allowed set are named, never the value).
  schema         the repo schema is below the current one (`/crew:migrate`), or
                 ABOVE it (newer than this plugin: nothing may be rewritten).
  unreadable     the file is there and cannot be read: "could not tell" for
                 that layer, never "no findings".

and an `action` for a later write step: `would-remove` ONLY for a key in
`crew_dropped.DROPPED` holding its dropped default (a tombstoned key),
`needs-owner` (obsolete holding another value), and `report-only` for
everything else, unregistered keys included, and for EVERY key under a humanOnly,
trust-root or protected root (`TRUST_ROOTS` below, `crew_humanonly.PATHS`,
`crew_state.UNATTENDED_CLOUD_MACHINE_ONLY`), which no tool rewrites on its own.

A config VALUE is never printed, in text or JSON: values may be secrets or
private paths. Key names and kinds only.

Exit codes: 0 no findings; 1 findings; 3 could not tell (a layer's file is
unreadable, nested too deeply to read, or has a repeated key; the repo `schema`
is not an integer; the directory is not in a git repo, or git cannot say where
the repo config lives). A missing file is "absent", not an
error. The repo is resolved to its top level, so a subdirectory works; a linked
worktree with no `.crew/` of its own reads the main checkout's, says so, and
carries `inherited: true` in the JSON (a write step must refuse on it).
"""

import argparse
import json
import os
import sys

import crew_common
import crew_config
import crew_dropped
import crew_humanonly
import crew_keys
import crew_state

EXIT_CLEAN, EXIT_FINDINGS, EXIT_COULD_NOT_TELL = 0, 1, 3

KINDS = ("obsolete", "unregistered", "pending", "wrong-layer", "invalid-value", "schema",
         "unreadable")
WOULD_REMOVE, NEEDS_OWNER, REPORT_ONLY = "would-remove", "needs-owner", "report-only"
LAYERS = ("repo", "machine")
LABELS = {"repo": ".crew/config.json", "machine": "~/.claude/crew/config.json"}

# Written by the runtime (`crew_platform`), never by a person: not stale, not unknown.
RUNTIME_ROOTS = ("platform",)


# The protected roots (plan 4.3). Not imported from the protected-policy
# comparator: nothing in the plugin may reach it until R-32b wires it
# (its own suite guards that), so this list is the doctor's own and fails
# closed. tests/test_config_doctor.py checks it still covers that module's
# roots, so a new protected key cannot be left out silently.
TRUST_ROOTS = ("guards", "approvals", "humanOnly", "environments", "production", "tiers",
               "cloud", "unattendedCloud", "worktrees.root", "autopilot.sleep", "scope", "mode",
               "decider", "serious", "accounts", "applications", "admin")


def protected_roots():
    """Every dotted root a tool must only report on: the trust roots here plus
    the humanOnly and unattended-cloud tables, so a new key there needs no edit."""
    roots = set(TRUST_ROOTS) | set(crew_humanonly.PATHS)
    roots |= set(crew_state.UNATTENDED_CLOUD_MACHINE_ONLY)
    roots |= {"humanOnly.approve", "humanOnly.promoteMarker", "scope.allowCliApproval",
              "guards.git.allow", "environments.prodUnattended"}
    return tuple(sorted(roots))


def is_protected(dotted):
    """True when `dotted` is, is under, or is a parent of a protected root
    (a parent is included so an unknown block that could hold one is never
    offered for removal)."""
    for root in protected_roots():
        if dotted == root or dotted.startswith(root + ".") or root.startswith(dotted + "."):
            return True
    return False


def _leaves(node, prefix=()):
    """`(key tuple, value)` for every leaf (a list or an empty dict is one).
    Iterative (an explicit stack), so a deeply nested file is walked, never a
    RecursionError; the order is the same depth-first order a recursion gives."""
    out = []
    stack = [(prefix, iter(node.items()))]
    while stack:
        here, items = stack[-1]
        for key, value in items:
            path = here + (str(key),)
            if isinstance(value, dict) and value and path != ("mode",):
                stack.append((path, iter(value.items())))
                break
            out.append((path, value))
        else:
            stack.pop()
    return out


def _known():
    """`(leaf table, prefix set)` over both default templates and the registry:
    every key a crew layer may legitimately hold."""
    table = {}
    for tmpl in (crew_config.default_config(), crew_config.default_global_config()):
        for parts, value in _leaves(tmpl):
            table[parts] = value
    for key in crew_keys.KEY_META:
        table.setdefault(tuple(key.split(".")), None)
    prefixes = set()
    for parts in table:
        for i in range(1, len(parts) + 1):
            prefixes.add(parts[:i])
    return table, prefixes


def _under_open_table(parts, table):
    return any(parts[:i] in table and isinstance(table[parts[:i]], dict)
               for i in range(1, len(parts)))


def _dropped_row(parts):
    """`(name, default)` of the DROPPED key at or above the key path `parts`, or
    None. Matched by PATH, never by the joined string: a flat one-part key whose
    text is a dotted tombstone's text is not that key."""
    for name, row in crew_dropped.DROPPED.items():
        want = tuple(name.split("."))
        if parts[:len(want)] == want:
            return name, row[0]
    return None


def _coming_key(parts):
    """The COMING key at or above the key path `parts` (by path, as above)."""
    for row in crew_keys.COMING:
        want = tuple(row["key"].split("."))
        if parts[:len(want)] == want:
            return row["key"]
    return None


def _shown(text):
    """`text` with non-printable characters escaped: a key name is whatever the
    file holds and it reaches a terminal."""
    return "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in str(text))


def _finding(layer, key, kind, action, detail, **extra):
    if is_protected(key):
        action = REPORT_ONLY
    out = {"layer": layer, "key": key, "kind": kind, "action": action, "detail": detail}
    out.update(extra)
    return out


def _value_problem(layer, key, value):
    """The allowed set when `value` is outside it, else None. Only keys whose
    registry row lists values are checked."""
    row = crew_keys.KEY_META.get(key)
    if row is None or row["kind"] not in ("tuple", "ratchet"):
        return None
    try:
        allowed = crew_keys.values_of(key)
    except (KeyError, TypeError, ValueError):
        return None
    if allowed is None:
        return None
    if key == "mode":
        # A scalar on both layers. Only the machine can opt into directive.
        if crew_config.value_allowed(key, layer, value) is None:
            return None
        return ["null", "guided"] if layer == "repo" else list(allowed)
    items = value if isinstance(value, list) else [value]
    try:
        bad = any(item not in allowed for item in items)
    except TypeError:
        bad = True
    return list(allowed) if bad else None


def _schema_findings(cfg):
    current = crew_state.SCHEMA_CURRENT
    if "schema" not in cfg:
        return [_finding("repo", "schema", "schema", REPORT_ONLY,
                         f"no schema key: run /crew:migrate (current is {current})")]
    value = cfg["schema"]
    if isinstance(value, bool) or not isinstance(value, int):
        return [_finding("repo", "schema", "schema", REPORT_ONLY,
                         f"schema is not an integer: could not tell if it is newer; "
                         f"nothing will be rewritten (current is {current})",
                         unreadableSchema=True)]
    if value < current:
        return [_finding("repo", "schema", "schema", REPORT_ONLY,
                         f"schema is below {current}: run /crew:migrate")]
    if value > current:
        return [_finding("repo", "schema", "schema", REPORT_ONLY,
                         "newer schema: nothing will be rewritten", newer=True)]
    return []


def diagnose_layer(layer, cfg):
    """Findings for one parsed layer (`layer` is `repo` or `machine`)."""
    table, prefixes = _known()
    findings = []
    if layer == "repo":
        findings.extend(_schema_findings(cfg))
    seen_unknown = set()
    for parts, value in _leaves(cfg):
        dotted = ".".join(parts)
        if parts[0] in RUNTIME_ROOTS:
            continue
        if layer == "repo" and dotted == "schema":
            continue
        dropped = _dropped_row(parts)
        if dropped:
            name, default = dropped
            if layer == "machine":
                default = crew_dropped.GLOBAL_DEFAULTS.get(name, default)
            holds_default = (parts == tuple(name.split(".")) and value == default
                             and type(value) is type(default))
            narrowed = name in crew_dropped.NARROWED
            if holds_default:
                findings.append(_finding(layer, dotted, "obsolete", WOULD_REMOVE,
                                         "removed key, holds its old default"))
            else:
                why = "removed key, holds a non-default value"
                if narrowed:
                    why += "; its non-default value used to restrict something"
                findings.append(_finding(layer, dotted, "obsolete", NEEDS_OWNER, why,
                                         narrowed=narrowed))
            continue
        coming = _coming_key(parts)
        if parts not in table and not _under_open_table(parts, table):
            if coming:
                findings.append(_finding(layer, dotted, "pending", REPORT_ONLY,
                                         "approved but not landed in this crew: kept"))
                continue
            if parts in prefixes:  # a known block held as a scalar or an empty table
                findings.append(_finding(layer, dotted, "invalid-value", REPORT_ONLY,
                                         "this key is a block of settings, not a single value"))
                continue
            # The shortest prefix that is not a known path names the block once.
            cut = next(i for i in range(1, len(parts) + 1) if parts[:i] not in prefixes)
            block = ".".join(parts[:cut])
            if block not in seen_unknown:
                seen_unknown.add(block)
                findings.append(_finding(layer, block, "unregistered", REPORT_ONLY,
                                         "crew's registry does not list this key; it may "
                                         "still be read, and nothing will remove it"))
            continue
        if layer == "machine" and not crew_config.is_global_path(dotted):
            findings.append(_finding(layer, dotted, "wrong-layer", REPORT_ONLY,
                                     "the machine file does not read this key: set it in "
                                     "the repo's .crew/config.json"))
            continue
        # The repo template spells out every key, machine-only ones at their default;
        # only a value that differs from it is a setting the person made.
        if layer == "repo" and dotted in crew_keys.KEY_META \
                and crew_keys.layer_of(dotted) == "machine-only":
            if value is None or (parts in table and value == table[parts]):
                continue
            findings.append(_finding(layer, dotted, "wrong-layer", REPORT_ONLY,
                                     "read from the machine file only: a repo value "
                                     "does nothing"))
            continue
        allowed = _value_problem(layer, dotted, value)
        if allowed is not None:
            findings.append(_finding(layer, dotted, "invalid-value", REPORT_ONLY,
                                     "value is outside the allowed set: "
                                     + ", ".join(_shown(a) for a in allowed),
                                     allowed=[_shown(a) for a in allowed]))
    return findings


def _no_repeats(pairs):
    seen = set()
    for key, _ in pairs:
        if key in seen:
            raise ValueError("repeated key")
        seen.add(key)
    return dict(pairs)


def _read(path):
    """`(state, cfg, why)`: state is `absent`, `present` or `unreadable`. A
    repeated key in one object is unreadable: which value wins is a guess."""
    deep = f"{os.path.basename(path or '')} is nested too deeply to read"
    try:
        why = crew_config._unreadable_config(path)  # pylint: disable=protected-access
    except RecursionError:  # json.load on 100,000 `[`: not caught by the shared reader
        return "unreadable", None, deep
    if why:
        return "unreadable", None, why
    if not path or not os.path.lexists(path):
        return "absent", {}, None
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return "present", json.load(handle, object_pairs_hook=_no_repeats), None
    except RecursionError:
        return "unreadable", None, deep
    except ValueError:
        return "unreadable", None, f"{os.path.basename(path)} repeats a key in one object"


def resolve_repo(directory):
    """`(repo_file, source, note, problem)` for a directory anywhere in a repo:
    the top level via git (as crew's own readers are given), then
    `crew_common.repo_config_dir` for where the config is read from. `problem`
    is a could-not-tell reason, else None. `note` is crew's own source line."""
    top = crew_common.git_out(directory, "rev-parse", "--show-toplevel")
    if not top:
        return None, None, "", "not inside a git repository"
    top = os.path.normpath(top)
    crew_dir, source, detail = crew_common.repo_config_dir(top)
    if source == crew_common.SOURCE_UNKNOWN:
        return None, source, "", f"could not tell where the repo config lives ({detail})"
    return (os.path.join(crew_dir, "config.json"), source,
            crew_common.repo_config_source_line(top), None)


def diagnose(repo_file, global_file, source=None, note="", problem=None):
    """The whole report from two file paths. Reads both, writes nothing.
    `source`, `note` and `problem` come from `resolve_repo`."""
    version = crew_config.installed_version() or "unknown"
    layers, findings = {}, []
    for layer, path in (("repo", repo_file), ("machine", global_file)):
        state, cfg, why = _read(path) if not (layer == "repo" and problem) else (
            "unreadable", None, problem)
        layers[layer] = state
        if state == "unreadable":
            findings.append({"layer": layer, "key": LABELS[layer], "kind": "unreadable",
                             "action": REPORT_ONLY,
                             "detail": f"could not tell: {why}"})
        elif state == "present":
            findings.extend(diagnose_layer(layer, cfg))
    counts = {"removable": sum(f["action"] == WOULD_REMOVE for f in findings),
              "needOwner": sum(f["action"] == NEEDS_OWNER for f in findings),
              "reportOnly": sum(f["action"] == REPORT_ONLY for f in findings)}
    schema_unreadable = any(f.get("unreadableSchema") for f in findings)
    exit_code = (EXIT_COULD_NOT_TELL if "unreadable" in layers.values() or schema_unreadable
                 else EXIT_FINDINGS if findings else EXIT_CLEAN)
    return {"crew": version, "layers": layers, "source": source or "own",
            "inherited": source == crew_common.SOURCE_MAIN, "sourceNote": note,
            "findings": findings, "counts": counts, "total": len(findings),
            "newerSchema": any(f.get("newer") for f in findings),
            "schemaUnreadable": schema_unreadable, "changed": False, "exit": exit_code}


def summary_line(report):
    counts = report["counts"]
    return (f"crew {report['crew']}: {report['total']} config findings "
            f"({counts['removable']} removable, {counts['needOwner']} need the owner, "
            f"{counts['reportOnly']} report-only) - nothing was changed")


def render(report):
    lines = []
    for layer in LAYERS:
        lines.append(f"{layer} layer ({LABELS[layer]}): {report['layers'][layer]}")
    if report["sourceNote"]:
        lines.append(f"repo config source: {_shown(report['sourceNote'])}")
    for item in report["findings"]:
        lines.append(f"  [{item['layer']}] {_shown(item['key'])}: {item['kind']} - "
                     f"{item['detail']} ({item['action']})")
    if report["exit"] == EXIT_COULD_NOT_TELL:
        lines.append("could not tell for an unreadable layer: this is not a clean result")
    lines.append(summary_line(report))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Read-only report of obsolete, unknown and invalid crew config keys.",
        epilog="Exit codes: 0 no findings, 1 findings, 3 could not tell. Writes nothing "
               "unless --apply (see crew_config_fix.py).")
    parser.add_argument("--repo", default=".", help="repo directory (default: the current one)")
    parser.add_argument("--global-file", default=None,
                        help="machine config file (default: ~/.claude/crew/config.json)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--apply", action="store_true",
                        help="remove tombstoned keys at their old default, after a backup "
                             "(crew_config_fix); without it nothing is written")
    args = parser.parse_args(argv)
    if args.apply:
        import crew_config_fix  # pylint: disable=import-outside-toplevel
        return crew_config_fix.main_apply(args.repo, args.global_file, args.json)
    repo_file, source, note, problem = resolve_repo(os.path.abspath(args.repo))
    global_file = args.global_file if args.global_file else crew_config.GLOBAL_CONFIG_PATH
    report = diagnose(repo_file, global_file, source, note, problem)
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else render(report))
    return report["exit"]


if __name__ == "__main__":
    sys.exit(main())
