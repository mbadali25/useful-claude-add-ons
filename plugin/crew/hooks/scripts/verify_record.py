"""Per-rule verified record, machine-local, shared by verify-gate.sh and
verify-gate.ps1 (deleted in L-0869) so the two flavours could not write two different shapes of the
same file.

WHY THIS EXISTS. The single sha marker (.crew/.verify-verified-at) only ever
advances when NOTHING was deferred this turn. A rule that is over its Stop
budget on its own -- this repo's own rules[8] at 185s against a 60s default --
is therefore deferred on EVERY Stop, forever, and the marker never advances.
That does not just leave rules[8] unverified; it leaves EVERY rule unverified,
because a frozen marker means every later Stop diffs against the same old
base and re-matches (and re-runs) the whole accumulated changeset again. The
fix is to let the marker advance past a rule that is KNOWN to be permanently
over budget, while making sure that rule cannot quietly read as "verified":
its own entry here persists, and is reported, until it is actually run clean
(via --all) or its budget changes.

WHAT THIS FILE IS NOT. It does not decide whether the marker may advance this
turn -- that stays exactly where it lives today, in verify-gate.sh/ps1's own
DEFERRED_COUNT (now counting only ACUTE budget-contention deferrals; a
chronic, over-budget-alone deferral is excluded from that count by the
matcher itself). This script only persists PER-RULE STATUS across turns so a
chronic/skipped/reach-excluded rule is not silently forgotten once the
marker moves past the commit where its own files last changed, and it caches
measured wall time for rules verify.json has not priced.

FAIL-SAFE DIRECTION. An unreadable or corrupt record is treated as EMPTY, not
as "everything already verified" -- the same direction as DEFERRED_COUNT
defaulting to 1 in verify-gate.sh. Losing this file loses only history; it
never invents a clean rule that never ran.
"""
import json
import math
import os
import re
import stat
import subprocess
import sys
import hashlib

import crew_common

# `core.fsmonitor` off: a repo's `.git/config` can name a command git runs for
# `diff` and `ls-files` (L-0888).
_GIT_QUIET = ("-c", "core.fsmonitor=false", "-c", "core.quotePath=false")

# Every line this module writes to stdout is read by a shell on the other
# end (bash `read` or a PowerShell pipe), one record per line. On native
# Windows Python, stdout defaults to TEXT mode and translates every '\n' to
# '\r\n' - the read site then gets a trailing \r baked into its last field.
# Measured: `unset "$VAR"` where $VAR was "AWS_PROFILE\r" (a name nothing
# ever exports) silently failed to unset the real AWS_PROFILE, so a
# credential the pin exists to strip rode along into the check anyway.
# Fixed at the SOURCE - the read site ALSO strips '\r' defensively (see
# verify-gate.sh/.ps1's `tr -d '\r'` at each call site), but a source that
# never emits '\r' is the fix that does not depend on every caller
# remembering the workaround. Done in `main`, not at import (T-0087): the
# consumers that import this module for `read_record` must not have their
# own process's stdout changed by the import.

RECORD_PATH = os.path.join(".crew", ".verify-gate.record.json")
TIMINGS_PATH = os.path.join(".crew", ".verify-gate.timings.json")
# The command a Stop run is executing right now, with when it started and the
# hook deadline it started under (see cmd_progress / cmd_inflight_settle).
INFLIGHT_PATH = os.path.join(".crew", ".verify-gate.inflight.json")


def _load_state(path):
    """(data, state): state is "absent" (no file), "ok", or "corrupt" (a
    file is there but is not a JSON object). Round 8 (verify_record.py:54):
    a corrupt record used to load as {} and the standing obligations in it
    were simply gone - the next successful sync then wrote an empty record
    and the marker advanced past work nothing had verified. Absent and
    corrupt must be told apart, because only one of them means "we have
    lost track of what is owed"."""
    if not os.path.lexists(path):
        return {}, "absent"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}, "corrupt"
    if not isinstance(data, dict):
        return {}, "corrupt"
    return data, "ok"


def _load(path):
    return _load_state(path)[0]


def read_record(root):
    """(state, rules) for `<root>/.crew/.verify-gate.record.json`: state is
    "absent", "ok" or "corrupt", rules {} unless ok. The one reader the
    record's consumers (review_prompt.py, crew_status.py) share; a record
    whose `rules` is not an object is corrupt -- which rules are owed is then
    UNKNOWN, never "none"."""
    data, state = _load_state(os.path.join(root, RECORD_PATH))
    if state != "ok":
        return state, {}
    if not isinstance(data.get("rules"), dict):
        return "corrupt", {}
    return "ok", data["rules"]


def _save(path, data):
    """Returns None on success, the exception on failure - never raises.

    Swallowing a write failure here used to mean the CALLER (verify-gate.sh)
    had no way to know the record was never actually persisted, so it kept
    advancing the sha marker and fingerprint as though the chronic/skipped
    obligation just written had actually made it to disk. A `_save` that
    fails now has to fail LOUDLY enough that the gate can refuse to advance
    anything - see cmd_sync, which turns a non-None return here into exactly
    that refusal.
    """
    try:
        os.makedirs(".crew", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
        os.replace(tmp, path)
        return None
    except OSError as e:
        return e


# CANONICAL, and the ONLY place this hash is computed - verify-gate.sh
# imports this module in-process (it is already a python interpreter) and
# verify-gate.ps1 (deleted in L-0869) shelled out to `rule_key` below, rather than either flavour
# hashing independently. They used to: the .sh matcher's own inline
# `_rule_key` used `json.dumps(..., sort_keys=True)` (space-separated,
# python's default), while the .ps1 side used `ConvertTo-Json -Compress`
# (no spaces) - two different byte strings for the same logical rule, so
# every content-hash key the two flavours wrote NEVER matched: a timing
# seeded by one was invisible to the other, and neither could ever clear the
# other's chronic record entry. `separators=(",", ":")` fixes the byte
# string; being the one function BOTH flavours call is what keeps it fixed.
def rule_key(rule):
    """A content hash of everything about a rule that changes what it
    actually DOES, so a persisted entry survives verify.json being
    reordered (an index alone would not) and so an edited rule starts fresh
    rather than inheriting a stale clean/deferred status.

    `env`, `reach` and `requiresCleanTree` are hashed alongside `paths`/
    `run` - Codex round 2: two rules with identical paths/run but different
    `env` (ENV=prod, seconds=999 chronic; ENV=test, seconds=1, passes) used
    to hash to the SAME key (env was not part of it), so the passing test
    rule's clean result overwrote the chronic prod rule's record entry -
    the chronic obligation vanished from a run that never actually checked
    prod at all. `env` is re-serialised with its own keys sorted (a dict is
    unordered) rather than trusted to arrive pre-sorted.
    """
    env = rule.get("env")
    env_sorted = ({k: env[k] for k in sorted(env)}
                  if isinstance(env, dict) else None)
    blob = json.dumps({
        "paths": rule.get("paths"),
        "run": rule.get("run"),
        "env": env_sorted,
        "reach": rule.get("reach"),
        "requiresCleanTree": rule.get("requiresCleanTree"),
    }, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


# --- env pinning, shared with --price (Codex round 2, FIX verify_price.py:63) ---
#
# The gates already pin these five correctly (bash export/unset, PowerShell
# Set-Item/Remove-Item); --price ran commands with NO pinning at all, so a
# caller's inherited ENV=prod rode straight into a `seconds` measurement
# whose whole point is to be reusable by everyone who later reads the map.
# verify_price.py reads PINNED_VARS. verify-gate.sh and verify-gate.ps1 (deleted in L-0869) name
# the list literally (they pin it in shell, before any python runs), and
# `tests/test_cloud_guard.py` asserts all three spellings are this tuple -- the
# earlier version of this comment said both gates read PINNED_VARS, which they
# never did.
#
# The second five arrived with the cloud guard (crew 1.0, T5), and for the
# same reason as the first: each one silently picks an account, region,
# subscription or environment. `AWS_REGION` is the variable AWS SDKs and CLI v2
# prefer over `AWS_DEFAULT_REGION`, `AWS_DEFAULT_PROFILE` is the CLI's fallback
# profile, `AZURE_SUBSCRIPTION_ID` / `ARM_SUBSCRIPTION_ID` pick the Azure
# subscription for az-adjacent tooling and the azurerm provider, and
# `TF_VAR_environment` is the conventional Terraform input naming the
# environment a plan targets.
PINNED_VARS = ("ENV", "AWS_PROFILE", "AWS_DEFAULT_REGION", "KUBECONFIG",
               "TF_WORKSPACE", "AWS_REGION", "AWS_DEFAULT_PROFILE",
               "AZURE_SUBSCRIPTION_ID", "ARM_SUBSCRIPTION_ID",
               "TF_VAR_environment")


def pinned_env(rule_env, base=None):
    """The environment `--price` should run a rule's commands under: a copy
    of `base` (default os.environ) with every PINNED_VARS entry removed,
    then the rule's own declared `env` (string values only) applied on top.
    Never touches anything outside PINNED_VARS - this is isolation for the
    five variables a Stop gate cannot reason about if they leak in, not a
    general env sandbox."""
    env = dict(base if base is not None else os.environ)
    for v in PINNED_VARS:
        env.pop(v, None)
    if isinstance(rule_env, dict):
        for k, v in rule_env.items():
            if isinstance(k, str) and isinstance(v, str) and k in PINNED_VARS:
                env[k] = v
    return env


# --- reach scanning, shared by both gates and --price (Codex round 2, BLOCK
# verify-gate.sh:841 / verify_price.py:35) ---
#
# ONE function, called by all three (verify-gate.sh in-process, .ps1 via the
# `scan-reach` CLI, verify_price.py in-process).
#
# WE STOP MODELLING SHELL, as of Codex round 6. Rounds 2-5 each tried to
# read THROUGH one more layer of shell syntax to find what a command
# actually runs - follow the wrapper it names, split it into the segments a
# shell would run separately, follow a `$( ... )` substitution's own
# contents - and every round of review found a new shape that defeated
# whatever the previous round had just added: subshell parentheses glued to
# a path, `-n` granted by mere PRESENCE anywhere in the token list rather
# than its actual position, a compound hidden inside a substitution the
# segmenter had not been told to open. Five rounds, the same lesson each
# time: a hand-rolled shell grammar is never finished, because "model shell
# more completely" is not a fixable bug, it is the wrong approach.
#
# So this scan does not parse shell at all any more. It is two rules:
#   (1) If the command string contains ANY shell metacharacter - anything
#       that could combine, substitute, quote, glob, redirect or comment -
#       the map author has written something this scan will not try to
#       read. Defer, unconditionally. No exception for `2>&1`, none for a
#       trailing `#` comment: a character on the list means "declare
#       reach", full stop, not "declare reach unless the shape is one we
#       recognise as probably fine" - recognising shapes is exactly the
#       modelling this round stops doing.
#   (2) Only once NOTHING on that list is present does whitespace-only
#       splitting become safe (there is no quoting left to get wrong), and
#       classification proceeds token by token: a reach verb anywhere,
#       then a short, closed set of interpreter-flag rules (see
#       _classify_command's docstring), then plain existing-file
#       resolution for anything else.
# There is no more file-content reading anywhere in this module - not even
# one level. A wrapper is "wrapper", full stop, whether or not this scan
# could have read what is inside it; reading it was always in service of
# possibly finding a MORE SPECIFIC reason ("verb" instead of generic
# "wrapper"), never of approving anything, so removing it changes no
# decision, only how precisely a few notices are worded.
REACH_VERBS = ("ssm", "ssh", "curl", "aws", "az", "gh", "psql", "mysql")
_REACH_RE = re.compile(r"\b(" + "|".join(re.escape(v) for v in REACH_VERBS) + r")\b")
# Recognised interpreters AND recognised script-running tools - anything
# that can be handed a file and made to execute it. `powershell` (Windows'
# built-in, distinct from `pwsh`) and `ruby`/`perl` were added in round 4.
_INTERPRETERS = ("bash", "sh", "dash", "zsh", "pwsh", "powershell",
                 "python", "python3", "py", "node", "ruby", "perl")
# Per-interpreter flag semantics (round 7): only these shells treat -n as
# parse-only, and only these Pythons treat -m as a module name.
_POSIX_SHELLS = frozenset({"bash", "sh", "dash", "zsh"})
_PYTHONS = frozenset({"python", "python3", "py"})
# Codex round 6 BLOCKs 352/474/543 were three different ways a hand-rolled
# shell grammar missed something it was reading through: subshell parens
# glued to a path (`(./check.sh)`), `-n` granted by mere presence anywhere
# in the token list rather than its actual position (`bash check.sh -n`),
# and a command substitution's contents bypassing segmentation entirely
# (`echo "$(true;./check.sh)"`). Every one of these characters, present
# ANYWHERE in the command, means "this scan will not try to read this" -
# not "unless the shape looks like a redirection we know about" (round 5's
# `2>&1` exception is GONE: no exceptions this round, by design).
_SHELL_METACHARS = frozenset('()$;&|<>`"\'\\{}*?[]~#!' + "\n\t")


def _has_shell_metachar(cmd):
    return any(c in _SHELL_METACHARS for c in cmd)


def _looks_remote_text(text):
    if not text:
        return None
    m = _REACH_RE.search(text)
    return m.group(1) if m else None


def _base_name(token):
    """The interpreter/executable name a token would resolve to on PATH,
    lower-cased and with a trailing .exe dropped - `Bash`, `BASH.EXE` and
    `bash` are all the same interpreter for this check's purposes."""
    base = os.path.basename(token).lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base


def _resolves_to_repo_file(token, repo_root):
    """The real, symlink-resolved path if `token` names an existing FILE
    under repo_root (any extension or none - existence is the only test),
    else None. A file that exists but resolves OUTSIDE repo_root (an
    absolute path, or a symlink escaping it) does not count as "under the
    repo" and returns None here."""
    candidate = token if os.path.isabs(token) else os.path.join(repo_root, token)
    real = os.path.realpath(candidate)
    root_real = os.path.realpath(repo_root)
    inside = real == root_real or real.startswith(root_real + os.sep)
    if inside and os.path.isfile(real):
        return real
    return None


def _classify_command(cmd, repo_root):
    """Classify ONE command string. Returns (status, detail):

      "verb"    - detail is the matched reach verb, found as a whole word
                  in the command text.
      "syntax"  - detail is None. The command contains a shell
                  metacharacter (see _SHELL_METACHARS) this scan will not
                  try to read through; it is deferred unconditionally,
                  before anything else about it is examined.
      "wrapper" - detail is a short human-readable reason: the command
                  invokes something (an interpreter's inline-code/script
                  flag, or a token that resolves to an existing repo
                  file) that could run anything.
      "local"   - detail is None. No metacharacter, no verb, no wrapper.

    Once (1) `_has_shell_metachar` has cleared the command, whitespace is
    the only remaining delimiter that could possibly mean anything (no
    quoting survives to make a whitespace-split wrong), so tokenising is
    `cmd.split()` - nothing shell-aware needed, or wanted.

    Interpreter-flag rules, checked only when token[0] is a recognised
    interpreter, in this order:
      - `-n` grants the parse-only exemption ONLY when it is EXACTLY
        token[1] and there is EXACTLY ONE further token - `bash -n a.sh`
        is parse-only; `bash a.sh -n` is not (that argument order never
        makes bash treat -n as a parse-only flag at all), and neither is
        `bash -n a.sh b.sh` (round 6 BLOCK verify_record.py:474: -n used
        to be granted by mere PRESENCE in the token list, not its actual
        position and arity).
      - `-m` as token[1] names a MODULE, never a file - local,
        unconditionally, regardless of what follows (`python3 -m pytest
        x -q` is local).
      - `-c` / `-Command` / `-File` as token[1] name inline code or a
        script argument - wrapper, unconditionally.
      - any other token from token[1] onward that resolves to an existing
        repo file - wrapper.
      - otherwise: local.
    Otherwise (token[0] is not a recognised interpreter): any token at all
    that resolves to an existing repo file - wrapper; otherwise local.
    """
    if _has_shell_metachar(cmd):
        return ("syntax", None)

    parts = cmd.split()
    if not parts:
        return ("local", None)

    verb = _looks_remote_text(cmd)
    if verb:
        return ("verb", verb)

    head_base = _base_name(parts[0])
    if head_base in _INTERPRETERS:
        # Round 7 (verify_record.py:306, :313): the flag exemptions are
        # PER INTERPRETER, not interpreter-wide - `-n` is parse-only for
        # POSIX shells alone (`perl -n x.pl` EXECUTES x.pl), `-m` names a
        # module for Python alone (`bash -m x.sh` enables job control and
        # EXECUTES x.sh). And an interpreter given ANY non-flag argument is
        # running a script whether or not that path resolves inside the
        # repo (`python ../outside.py` executes) - so the decision no
        # longer consults the filesystem at all.
        if head_base in _POSIX_SHELLS and len(parts) == 3 and parts[1] == "-n":
            return ("local", None)
        if head_base in _PYTHONS and len(parts) >= 2 and parts[1] == "-m":
            return ("local", None)
        if len(parts) >= 2 and parts[1] in ("-c", "-Command", "-File"):
            return ("wrapper", f"`{parts[1]}` names inline code or a script argument")
        for p in parts[1:]:
            if not p.startswith("-"):
                return ("wrapper", f"interpreter given a script argument {p!r}")
        return ("local", None)

    for p in parts:
        if _resolves_to_repo_file(p, repo_root) is not None:
            return ("wrapper", f"invokes an existing repo file {p!r}")
    return ("local", None)


def scan_reach(run, repo_root):
    """Classify every command in a rule's `run` (see _classify_command).
    Returns (status, detail) for the FIRST command that is not "local" -
    "local" (detail None) only when every command in `run` is local."""
    for cmd in run or []:
        if not isinstance(cmd, str):
            continue
        result = _classify_command(cmd, repo_root)
        if result[0] != "local":
            return result
    return ("local", None)


def cmd_scan_reach():
    """CLI entry that existed for verify-gate.ps1 (deleted in L-0869; no caller remains, removal is a
    harness-only follow-up, docs/adr/0009-hook-single-dispatch.md):
    reads {"run": [...], "root": "..."} from stdin, prints `status\\tdetail` (detail empty for "local").
    verify-gate.sh and verify_price.py never call this - both already run
    inside python and import scan_reach directly."""
    try:
        payload = json.load(sys.stdin)
    except (OSError, ValueError):
        payload = {}
    run = payload.get("run") if isinstance(payload, dict) else None
    root = payload.get("root") if isinstance(payload, dict) else None
    status, detail = scan_reach(run or [], root or os.getcwd())
    print(f"{status}\t{detail or ''}")


def cmd_rule_key():
    """CLI entry that existed for verify-gate.ps1 (deleted in L-0869; no caller remains, removal is a
    harness-only follow-up, docs/adr/0009-hook-single-dispatch.md):
    reads a JSON object from stdin with
    the same fields rule_key() hashes (paths, run, env, reach,
    requiresCleanTree - extra keys are ignored), prints the canonical key.
    verify-gate.sh never calls this - it imports rule_key directly, since
    it already runs inside python."""
    try:
        rule = json.load(sys.stdin)
    except (OSError, ValueError):
        rule = {}
    if not isinstance(rule, dict):
        rule = {}
    print(rule_key(rule))


def cmd_time_key(cmd):
    return hashlib.sha1(cmd.encode("utf-8")).hexdigest()[:16]


# --- declared coverage (L-0572) -------------------------------------------
#
# `verify-gate --all` used to spend more than half its time re-running crew
# test-subset rules whose tests the full-suite rule had just run and passed
# (992s total, 536s of it subset reruns, /root/crew-tmp/l-0558/verify-final.log).
# A rule may now DECLARE that another rule covers it: the superset carries
# `"id": "<name>"`, the subset `"coveredBy": "<name>"`. Nothing is inferred
# from command text. The planner below only decides what MAY be credited and
# in what order; whether a command IS credited is decided at run time by the
# gate, from the superset's actual exit codes in the same invocation.
#
# Shared by both flavours for the same reason as scan_reach: verify-gate.sh
# imports it, verify-gate.ps1 (deleted in L-0869) piped JSON to `cover-plan`. Every way this can
# go wrong resolves to RUNNING the subset, never to crediting it.
COVERED = "covered"


def _rule_env(rule):
    """The env a rule's commands run under, filtered exactly as the gates
    filter it (string names to string values)."""
    env = rule.get("env") if isinstance(rule, dict) else None
    if not isinstance(env, dict):
        return {}
    return {k: v for k, v in env.items() if isinstance(k, str) and isinstance(v, str)}


def _runnable(run):
    """True when `run` is a non-empty list of non-blank command strings.
    A blank command is skipped by verify-gate.sh and executed by the .ps1,
    so a superset carrying one is not evidence either flavour agrees on."""
    return (isinstance(run, list) and bool(run)
            and all(isinstance(c, str) and c.strip() for c in run))


def cover_declarations(rules):
    """({subset index: superset index}, notices) for every VALID declaration.

    A declaration is ignored, with a notice naming why, when its value is not
    a non-empty string, names no rule `id` or one more than one rule claims,
    names the rule itself, names a rule that itself declares `coveredBy` (no
    chains, so no cycles), names a rule with no runnable commands, or the two
    rules declare different `env` (the superset's pass was under another
    environment). Ignored means the subset runs - the safe direction."""
    if not isinstance(rules, list):
        return {}, []
    ids, notices = {}, []
    for i, rule in enumerate(rules):
        if isinstance(rule, dict) and "id" in rule:
            rid = rule["id"]
            if isinstance(rid, str) and rid.strip():
                ids.setdefault(rid, []).append(i)
            else:
                notices.append(f"verify-gate: rules[{i}] has an `id` that is not a non-empty "
                               "string - no rule can name it in coveredBy")
    valid = {}
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict) or "coveredBy" not in rule:
            continue
        target = rule["coveredBy"]
        why = None
        if not isinstance(target, str) or not target.strip():
            why = "is not a non-empty string"
        elif target not in ids:
            why = "names no rule id"
        elif len(ids[target]) > 1:
            why = "names an id more than one rule declares"
        else:
            j = ids[target][0]
            sup = rules[j]
            if j == i:
                why = "names the rule itself"
            elif "coveredBy" in sup:
                why = "names a rule that itself declares coveredBy (no chains)"
            elif not _runnable(sup.get("run")):
                why = "names a rule with no runnable commands"
            elif _rule_env(rule) != _rule_env(sup):
                why = "declares an env different from the superset's"
        if why:
            notices.append(f"verify-gate: rules[{i}] coveredBy {target!r} ignored - {why}; "
                           "the rule runs")
        else:
            valid[i] = ids[target][0]
    return valid, notices


def cover_plan(rules, rule_order, rule_cmds, cmds, always=(), environ=None):
    """(cmds, guards, notices) for one `--all` run.

    `cmds` comes back reordered: every command a covered subset may be
    credited for moves to the end, in its original relative order, so its
    superset has run (and its exit code is known) before it is reached.
    `guards[k]` is None (run cmds[k] as usual) or {"rules": [superset rule
    indices], "pos": [positions of every command of those supersets]}, all
    earlier than k; the gate credits cmds[k] only when every one of those
    positions exited 0 this run.

    A rule is a candidate only when its declaration is valid, its superset
    matched this run and contributed commands, and EVERY command it names is
    owned by candidates alone - never by `always`, an undeclared rule or the
    superset. That last part is a fixpoint, so a candidate sharing one
    command with a rule that must run is disqualified whole, and no rule's
    own command order ever changes. A non-empty PYTEST_ADDOPTS declines all
    credit: an ambient `-m` there would make a subset select tests the
    superset's own explicit `-m` deselects."""
    environ = os.environ if environ is None else environ
    cmds = list(cmds)
    valid, notices = cover_declarations(rules)
    none = [None] * len(cmds)
    owners = {}
    for ri in rule_order:
        for c in rule_cmds.get(ri, []):
            owners.setdefault(c, set()).add(ri)
    pinned = set(always or ())
    contributed = {ri for ri in rule_order if rule_cmds.get(ri)}
    candidates = {ri for ri in contributed if valid.get(ri) in contributed}
    changed = True
    while changed:
        changed = False
        for ri in sorted(candidates):
            if any(c.split("\x1c", 1)[0] in pinned or not owners[c] <= candidates
                   for c in rule_cmds[ri]):
                candidates.discard(ri)
                changed = True
    if not candidates:
        return cmds, none, notices
    if environ.get("PYTEST_ADDOPTS", "") != "":
        notices.append("verify-gate: PYTEST_ADDOPTS is set, so a subset's test selection may "
                       "differ from its superset's - declared coverage NOT applied, every rule runs")
        return cmds, none, notices
    moved = [c for c in cmds if c in owners and owners[c] <= candidates]
    moved_set = set(moved)
    order = [c for c in cmds if c not in moved_set] + moved
    pos = {c: k for k, c in enumerate(order)}
    guards = []
    for k, c in enumerate(order):
        if c not in moved_set:
            guards.append(None)
            continue
        sups = sorted({valid[ri] for ri in owners[c]})
        positions = sorted({pos[x] for j in sups for x in rule_cmds[j]})
        guards.append({"rules": sups, "pos": positions}
                      if positions and all(p < k for p in positions) else None)
    if sorted(order) != sorted(cmds) or len(guards) != len(order):
        return cmds, none, notices + ["verify-gate: declared coverage plan failed its own "
                                      "check - NOT applied, every rule runs"]
    return order, guards, notices


def tree_snapshot(root, stable=False):
    """A digest of the whole working tree as the checks would read it - HEAD,
    every ref (stable=True only: the tree-pass cache), the deciders, and the
    index entry and bytes of every tracked, deleted, renamed and untracked
    (not ignored) path - or None when git cannot list
    it. The gate takes one before the first command and one before the first
    coverage credit; a credit needs the two equal, so a superset's pass is
    only ever credited for the tree it actually ran against."""
    listing = []
    for args in (("ls-files", "-z"),
                 ("ls-files", "-z", "--others", "--exclude-standard"),
                 ("diff", "--name-only", "-z", "--cached"),
                 ("diff", "--name-only", "-z", "HEAD")):
        try:
            out = subprocess.run((crew_common.require_tool("git"), *_GIT_QUIET) + args,
                                 cwd=root,
                                 capture_output=True, check=False, timeout=120,
                                 stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return None
        if out.returncode != 0:
            return None
        listing.extend(p for p in out.stdout.decode("utf-8", "surrogateescape").split("\0") if p)
    try:
        flags = subprocess.run((crew_common.require_tool("git"), *_GIT_QUIET, "ls-files", "-v", "-z"),
                               cwd=root, capture_output=True, check=False, timeout=120,
                               stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    # Review r2: skip-worktree (`S`) and assume-unchanged (a lowercase tag)
    # make git stop reporting a path's working-tree edits, so neither listing
    # above would see them. Refuse rather than model it: could-not-tell.
    if flags.returncode != 0 or any(e[:1] == "S" or e[:1].islower()
                                    for e in flags.stdout.decode("utf-8", "surrogateescape").split("\0") if e):
        return None
    paths = sorted(set(listing))
    if stable:
        # ACROSS runs (the tree-pass cache), the gate's own files differ by
        # construction -- the lock it holds now, the marker and record the
        # last run wrote -- so they are left out by NAME, the list the
        # fingerprint already excludes. Within one run (coverage) they stay
        # in, unchanged from before.
        import verify_fingerprint  # pylint: disable=import-outside-toplevel
        paths = [p for p in paths
                 if not verify_fingerprint._gate_owned(p.replace(os.sep, "/"))]  # pylint: disable=protected-access
    meta = _tree_meta(root, paths)
    if meta is None:
        return None
    import verify_fingerprint  # pylint: disable=import-outside-toplevel
    snap = verify_fingerprint.fingerprint(root, paths) + "-" + meta
    if stable:
        refs = _refs_digest(root)
        if refs is None:
            return None
        snap += "-" + refs
    return snap


def _refs_digest(root):
    """Every ref and the commit it names, hashed (review r1 on the tree-pass
    cache): a rule may read a ref the working tree does not show -- rules[39]
    diffs `origin/main...HEAD` -- so a fetch that moves `origin/main` must
    empty the cache as surely as an edit. None when git cannot list them."""
    try:
        out = subprocess.run((crew_common.require_tool("git"), "for-each-ref",
                              "--format=%(refname) %(objectname)"),
                             cwd=root, capture_output=True, check=False, timeout=120,
                             stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return hashlib.sha256(out.stdout).hexdigest()


# --- the tree-pass cache ---------------------------------------------------
#
# A command that exited 0 is not re-run while the tree is byte-for-byte the
# tree it passed on. The key is `tree_snapshot(stable=True)` -- HEAD, every
# ref, the deciders (.crew/verify.json, .crew/config.json), and the index
# entry, bytes, type and mode of every tracked and untracked (not ignored)
# path -- so ANY edit anywhere, or a fetch, empties it. A rule's
# `paths` say when it must run, never everything it reads, which is why a
# per-rule key would be unsound and this one is the whole tree.
#
# What it buys: an acutely deferred Stop on an unchanged tree runs only what
# it has not yet run, instead of re-running the same cheap rules and
# deferring the same expensive one again; and `--all` on the tree a Stop just
# checked skips what that Stop already ran. Ignored files (node_modules, a
# venv) are not in the key, exactly as they are not in the gate's own
# fingerprint; CREW_VERIFY_FRESH=1 turns the cache off for one run.
PASSES_PATH = os.path.join(".crew", ".verify-gate.passes.json")


def passes_load(root, snapshot):
    """The command identities that passed on `snapshot`, or an empty set when
    the file is absent, unreadable, wrong-shaped, for another tree, or
    CREW_VERIFY_FRESH=1 is set. Every could-not-tell is "re-run"."""
    if not snapshot or os.environ.get("CREW_VERIFY_FRESH") == "1":
        return set()
    try:
        with open(os.path.join(root, PASSES_PATH), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return set()
    if not isinstance(data, dict) or data.get("snapshot") != snapshot:
        return set()
    cmds = data.get("cmds")
    if not isinstance(cmds, list) or not all(isinstance(c, str) for c in cmds):
        return set()
    return set(cmds)


def passes_save(root, snapshot, cmd_log):
    """Record what passed on `snapshot`: the commands whose cmd_log status is
    "pass", plus what was already recorded for this same snapshot. Credited
    ("covered") commands add nothing of their own. Written whole to a temp
    file and renamed, never truncated in place."""
    keep = passes_load(root, snapshot)
    keep.update(e["cmd"] for e in cmd_log
                if isinstance(e, dict) and e.get("status") == "pass" and isinstance(e.get("cmd"), str))
    text = json.dumps({"snapshot": snapshot, "cmds": sorted(keep)}, separators=(",", ":"))
    path = os.path.join(root, PASSES_PATH)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def passes_clear(root):
    try:
        os.remove(os.path.join(root, PASSES_PATH))
    except FileNotFoundError:
        pass


def _tree_meta(root, paths):
    """What the content fingerprint does not see, hashed per path BEFORE it
    runs (review r1): the file type and permission bits from lstat, and a
    symlink's own target text (the fingerprint follows the link, so two
    dangling targets both read as "absent"). Anything that is not a regular
    file, a directory or a symlink to one - a FIFO, a socket, a device -
    returns None: the fingerprint would block opening a FIFO, and an
    unreadable entry is could-not-tell, which means no credit."""
    import verify_fingerprint  # pylint: disable=import-outside-toplevel
    digest = hashlib.sha256()
    for rel in paths:
        full = verify_fingerprint.on_disk(root, rel)
        name = rel.encode("utf-8", "surrogateescape")
        try:
            st = os.lstat(full)
        except FileNotFoundError:
            digest.update(b"\0" + name + b":absent")
            continue
        except OSError:
            return None
        if stat.S_ISLNK(st.st_mode):
            try:
                target = os.readlink(full)
                followed = os.stat(full)
            except FileNotFoundError:
                followed = None
            except OSError:
                return None
            if followed is not None and not (stat.S_ISREG(followed.st_mode)
                                             or stat.S_ISDIR(followed.st_mode)):
                return None
            digest.update(b"\0" + name + b":link:" + os.fsencode(target))
        elif stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode):
            kind = b"f" if stat.S_ISREG(st.st_mode) else b"d"
            digest.update(b"\0" + name + b":" + kind + b"%o" % stat.S_IMODE(st.st_mode))
        else:
            return None
    return digest.hexdigest()


def _str_list(value):
    """`value` itself when it is a list of strings; TypeError otherwise. A
    number where a command should be is a malformed payload, not a command."""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise TypeError("expected a list of strings")
    return list(value)


def _int_list(value):
    if not isinstance(value, list) or not all(isinstance(v, int) and not isinstance(v, bool)
                                              for v in value):
        raise TypeError("expected a list of integers")
    return list(value)


def cmd_cover_plan():
    """CLI entry that existed for verify-gate.ps1 (deleted in L-0869; no caller remains, removal is a
    harness-only follow-up, docs/adr/0009-hook-single-dispatch.md).
    stdin: {"rules": [...], "always": [...],
    "rule_order": [int], "rule_cmds": {"<int>": [identity]}, "cmds":
    [identity]} - the .ps1's OWN parsed map, never a second read of the
    file. stdout: {"cmds": [...], "guards": [...], "notices": [...]}. Any
    malformed input exits 1 with nothing on stdout: no plan, no credit."""
    try:
        payload = json.load(sys.stdin)
        rules = payload["rules"]
        rule_order = _int_list(payload["rule_order"])
        rule_cmds = {int(k): _str_list(v) for k, v in payload["rule_cmds"].items()}
        cmds = _str_list(payload["cmds"])
        always = _str_list(payload.get("always") or [])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return 1
    if not isinstance(rules, list) or not all(isinstance(k, str) and k.isdigit()
                                              for k in payload["rule_cmds"]):
        return 1
    order, guards, notices = cover_plan(rules, rule_order, rule_cmds, cmds, always)
    print(json.dumps({"cmds": order, "guards": guards, "notices": notices}))
    return 0


REASON_TEXT = {
    "chronic": ("permanently over budget - deferred to CI (the verify-gate check); "
                "/crew:done needs its VERIFIED receipt, or run /crew:verify --all"),
    "skipped": "SKIP (rc 77, environment absent) - not verified",
    "reach_declared": ("declared reach is not local - not run on Stop, "
                        "run /crew:verify --all"),
    "reach_undeclared": ("remote verb detected - declare `reach` or run "
                          "/crew:verify --all"),
    # Renamed from "reach_uninspected" in Codex round 4: the reject-only
    # redesign (see scan_reach's module docstring) means a wrapper the
    # scanner cannot fully verify is not a SOFTER, "could not tell" bucket
    # any more - it is classified the exact same way as any other wrapper
    # invocation, verified or not. "Wrapper" names what actually happened
    # (an unattended script or interpreter invocation was found), not an
    # epistemic state about how well it was read.
    "reach_wrapper": ("wrapper or inline shell invocation - declare "
                       '`"reach": "local"` (or network/host) to run it on Stop'),
    # Codex round 6: a command containing ANY shell metacharacter is a
    # SEPARATE kind from "reach_wrapper" - not because it is handled any
    # differently (both defer, both persist, both need `reach` declared),
    # but because the reason a map author reads should name the actual
    # trigger (shell syntax this scan will not try to read through) rather
    # than the generic wrapper phrasing, which used to say "invokes an
    # existing repo file" for a command that may not even name one.
    "reach_syntax": ('shell syntax in an undeclared rule - declare '
                      '`"reach": "local"` (or network/host) to run it on Stop'),
    "clean_tree_required": ("requires a clean working tree - not run on "
                             "Stop, run /crew:verify --all"),
}

# Kinds a matched rule can be classified as that mean "never ran this turn
# by construction" -- see cmd_sync's docstring. requiresCleanTree shares this
# set with the reach kinds and chronic: all six are decided BEFORE the rule
# ever runs, so all six persist and get reported the same way.
_NEVER_RAN_KINDS = ("chronic", "reach_declared", "reach_undeclared",
                    "reach_wrapper", "reach_syntax", "clean_tree_required")

# L-0733. The three kinds a rule with NO `reach` is deferred as on Stop. They
# are a missing declaration, not a check that failed or did not fit: the
# fix is one edit to the map (`/crew:verify --stamp-reach`), so the gate says
# so ONCE per map content (`reach_notice`) and then in one line per Stop
# (`_undeclared_summary`), never a line per rule per turn - a map written
# before `reach` existed (TheSelectSource: 29 of 30 rules) printed a wall on
# every Stop. The deferral itself is unchanged.
UNDECLARED_REACH_KINDS = ("reach_undeclared", "reach_wrapper", "reach_syntax")
# Machine-local, `.crew/.verify-gate.*` bookkeeping (crew_ticket
# CREW_BOOKKEEPING_PATHS) and named in verify_fingerprint._GATE_OWNED_FILES:
# the sha256 of the `.crew/verify.json` bytes the full notice was last shown
# for.
REACH_NOTICE_PATH = os.path.join(".crew", ".verify-gate.reach-notice")
_STAMP_HINT = "/crew:verify --stamp-reach"
_SUMMARY_SHOWN = 5
_LABEL_INDEX_RE = re.compile(r"^rules\[(\d+)\]")


def _map_bytes(root):
    try:
        with open(os.path.join(root, ".crew", "verify.json"), "rb") as fh:
            return fh.read()
    except OSError:
        return None


def _count_undeclared(data):
    """Rules in the map with no `reach` (absent or null, as the gate reads
    it), or None when the map does not parse."""
    try:
        cfg = json.loads(data.decode("utf-8"))
    except (AttributeError, ValueError):
        return None
    rules = cfg.get("rules") if isinstance(cfg, dict) else None
    if not isinstance(rules, list):
        return None
    return sum(1 for r in rules if isinstance(r, dict) and r.get("reach") is None)


def reach_notice(root, items):
    """The lines a Stop prints for this turn's undeclared-reach deferrals.
    `items` is [(rule index, reason)], one per deferred rule.

    The full notice - a header naming the count and `--stamp-reach`, then
    each rule's own reason - once per `.crew/verify.json` content; nothing
    after that, because the record's one summary line carries every later
    Stop. A map that cannot be read, or a digest that cannot be recorded,
    shows the notice again next time: the visible direction. Only a regular
    file is read (a FIFO would hang Stop)."""
    if not items:
        return []
    data = _map_bytes(root)
    digest = hashlib.sha256(data).hexdigest() if data is not None else None
    notice_path = os.path.join(root, REACH_NOTICE_PATH)
    if digest is not None and os.path.isfile(notice_path):
        try:
            with open(notice_path, encoding="utf-8", errors="replace", newline="") as fh:
                if fh.read(128).strip() == digest:
                    return []
        except (OSError, ValueError):
            pass
    total = _count_undeclared(data) if data is not None else None
    in_map = f" {total} rule(s) in .crew/verify.json have no `reach`." if total else ""
    lines = [
        f"verify-gate: {len(items)} rule(s) matched this turn declare no `reach`, so Stop did NOT "
        "run them - each wraps a script, uses shell syntax or names a remote verb, which Stop "
        f"never runs unattended (it may reach a live host).{in_map} Declare it once: {_STAMP_HINT} "
        "(a dry run: what each rule would get), then --stamp-reach --apply; "
        "--set N=local|network|host decides a wrapper or shell rule only you can judge. Shown "
        "once per verify.json content; later Stops say it in one line."]
    lines.extend(f"verify-gate: rules[{ri}] {reason}" for ri, reason in items)
    if digest is not None:
        try:
            os.makedirs(os.path.dirname(notice_path), exist_ok=True)
            tmp = notice_path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(digest + "\n")
            os.replace(tmp, notice_path)
        except OSError:
            pass
    return lines


def _undeclared(info):
    return isinstance(info, dict) and info.get("status") in UNDECLARED_REACH_KINDS


def _label_order(label):
    found = _LABEL_INDEX_RE.match(label)
    return (int(found.group(1)) if found else 1 << 30, label)


def _undeclared_summary(entries):
    """ONE line for every undeclared-reach entry in the record, or None.
    Each other entry keeps its own line."""
    owed = [info for info in entries.values() if _undeclared(info)]
    if not owed:
        return None
    labels = sorted((str(info.get("label", "?")).split(": ", 1)[0] for info in owed),
                    key=_label_order)
    names = ", ".join(labels[:_SUMMARY_SHOWN])
    if len(labels) > _SUMMARY_SHOWN:
        names += f" (+{len(labels) - _SUMMARY_SHOWN} more)"
    orphans = sum(1 for info in owed if info.get("orphaned"))
    orph = (f"; {orphans} of them from a rule since edited or removed (it no longer holds the "
            "marker)") if orphans else ""
    return (f"verify-gate: NOT VERIFIED ON THIS TREE - {len(owed)} rule(s) with no `reach` not "
            f"run on Stop: {names}{orph} - declare reach with {_STAMP_HINT}; /crew:status counts "
            "them and /crew:verify --all runs them")


def _print_owed(entries):
    """The standing NOT VERIFIED lines: one for every undeclared-reach entry
    together, then one per other entry, each naming the record it is read
    from (L-0733: the record is per checkout, so which file matters)."""
    where = f" [record: {_record_abs()}]"
    summary = _undeclared_summary(entries)
    if summary:
        print(summary + where)
    owed = {k: v for k, v in entries.items() if not _undeclared(v)}
    for key, info in sorted(owed.items(), key=lambda kv: kv[1].get("label", kv[0])):
        print(f"verify-gate: NOT VERIFIED ON THIS TREE - "
              f"{info.get('label', key)}: {_shown_reason(info)}{where}")


def cmd_reach_notice():
    """verify-gate.ps1's (deleted in L-0869; no caller remains, harness-only
    follow-up) half of `reach_notice` (the .sh matcher imports it):
    stdin is a JSON list of [index, reason] pairs; prints the lines."""
    try:
        payload = json.load(sys.stdin)
    except (OSError, ValueError):
        payload = None
    # Shape first (PYTHON-10): a list of [int, str] pairs, nothing else.
    items = [(pair[0], pair[1]) for pair in payload
             if isinstance(pair, list) and len(pair) == 2 and isinstance(pair[0], int)
             and not isinstance(pair[0], bool) and isinstance(pair[1], str)] \
        if isinstance(payload, list) else []
    for line in reach_notice(os.getcwd(), items):
        print(line)
    return 0


def cmd_forget_orphans():
    """Drop every orphaned obligation from the record and say which, running
    nothing. An orphan is an entry whose rule was edited or removed since it
    was recorded; one that still holds the marker otherwise clears only under
    `/crew:verify --all`, which also runs every `network`/`host` rule. This
    is the person deciding instead, by name. A record that cannot be read is
    left alone (exit 1): what it holds is unknown."""
    record, state = _load_state(RECORD_PATH)
    if state == "corrupt":
        print(f"verify_record: the record ({RECORD_PATH}) is unreadable, so its obligations are "
              "unknown; nothing dropped - run /crew:verify --all to rebuild it", file=sys.stderr)
        return 1
    entries = record.get("rules")
    if not isinstance(entries, dict):
        entries = {}
    dropped = sorted(((k, v) for k, v in entries.items() if isinstance(v, dict) and v.get("orphaned")),
                     key=lambda kv: _label_order(str(kv[1].get("label", kv[0]))))
    if not dropped:
        print("verify_record: no orphaned obligation in the record - nothing dropped")
        return 0
    for key, _ in dropped:
        del entries[key]
    record["rules"] = entries
    err = _save(RECORD_PATH, record)
    if err:
        print(f"verify_record: could not write the record ({err}); nothing dropped", file=sys.stderr)
        return 1
    for key, info in dropped:
        print(f"verify_record: dropped {info.get('label', key)} ({info.get('status', '?')}) - its "
              "rule was edited or removed, and it was never verified")
    print(f"verify_record: {len(dropped)} orphaned obligation(s) dropped; no rule was run")
    return 0


def cmd_sync():
    """Read a JSON payload from stdin:

        {"sha": "<HEAD>",
         "matched_rules": [{"key":..., "label":..., "kind": "normal"|
             "chronic"|"reach_declared"|"reach_undeclared"|"reach_wrapper"|
             "reach_syntax"|"clean_tree_required", "reason":..., "cmds": [...],
             "unknown": bool}, ...],
         "cmd_log": [{"cmd":..., "status": "pass"|"fail"|"skip77"|"covered"|
             "unknown", "elapsed": N}, ...]}

    `matched_rules` is every rule that matched a changed path this turn,
    from the SAME matcher run that decided what to execute; `cmd_log` is
    only the commands that were ACTUALLY RUN (so an acutely budget-deferred
    rule's commands are simply absent from it). The caller now invokes this
    on EVERY turn, including one where a rule FAILED -- see verify-gate.sh/
    .ps1: discarding a turn's whole record because one rule among many
    failed threw away every OTHER rule's passing evidence too.

    Classification, per matched rule:
      - chronic / reach_declared / reach_undeclared / reach_wrapper /
        reach_syntax / clean_tree_required (see _NEVER_RAN_KINDS): never
        ran this turn by construction. Persist it, named, so it cannot go
        quiet once the sha marker advances past the commit where its own
        files last changed.
      - normal, but one of its commands is missing from cmd_log (an acute
        budget deferral this turn): leave any prior record entry untouched.
        The sha marker already refuses to advance while this is outstanding,
        so nothing here needs to say so a second time.
      - normal, and one of its commands came back rc not in (0, 77): the
        rule DID run and did not pass, but this is deliberately NOT
        persisted (see the long comment at the "fail" branch in `_sync`) --
        a FAILED turn never advances either marker on its own (verify-
        gate.sh/.ps1 still exit 2 right after calling this), so nothing here
        needs to survive to the next turn, and persisting it under this
        rule's CURRENT content hash would orphan the moment the rule is
        edited to fix the failure. Any PRIOR entry for this key (from an
        earlier, different turn) is left exactly as it was.
      - normal, and one of its commands came back rc=77 (and none failed):
        record "skipped". Not a pass, not a fail -- see verify-gate.sh/.ps1's
        SKIP handling.
      - normal, and every command reports "pass" or "covered" (credited by
        a declared superset that passed this same `--all` run, L-0572) - not
        merely "neither fail nor skip77", see the explicit check in `_sync`:
        the rule is CLEAN. Its timing is cached only when every command
        actually ran. Any previous entry for it is cleared,
        and if it had no declared or cached cost (`unknown`), its measured
        elapsed time is written to the timings cache so the NEXT Stop can
        price it instead of running it forever.
    """
    try:
        raw = sys.stdin.read()
    except OSError:
        raw = ""
    if not raw.strip():
        # An empty payload means the producer upstream of this pipe died
        # before printing (an exec that failed): refusing is the only answer
        # that cannot let the caller advance its verified marker on nothing.
        print("verify_record: sync refused an empty payload (the producer "
              "printed nothing); the record was not written", file=sys.stderr)
        return False
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    sha = payload.get("sha") or ""
    matched = payload.get("matched_rules") or []
    cmd_log = payload.get("cmd_log") or []
    all_run = bool(payload.get("all")) if isinstance(payload, dict) else False
    return _sync(sha, matched, cmd_log, all_run)


def paths_key(paths):
    """A digest of a rule's `paths` alone, order-insensitive for a list of
    strings. Two rules with the same paths_key watch the same files; an edit
    that keeps `paths` (adding `reach` or `seconds`, changing `run`) keeps it
    while rule_key changes."""
    if isinstance(paths, list) and all(isinstance(p, str) for p in paths):
        paths = sorted(set(paths))
    blob = json.dumps(paths, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _current_rules():
    """{rule_key: (index, paths_key)} for every rule verify.json currently
    declares, or None if the map could not be read at all. None (not an
    empty dict) is the unknown case: an unreadable map must not be read as
    "no rules exist", which would prune every standing obligation on a
    transient read error. Only a SUCCESSFULLY read map may prune anything."""
    try:
        with open(os.path.join(".crew", "verify.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        return None
    rules = cfg.get("rules") if isinstance(cfg, dict) else None
    if not isinstance(rules, list):
        return None
    current = {}
    for i, r in enumerate(rules):
        if isinstance(r, dict):
            current.setdefault(rule_key(r), (i, paths_key(r.get("paths"))))
    return current


def _current_rule_keys():
    """The set of rule_key() values verify.json currently declares, or None
    if the map could not be read (see _current_rules)."""
    current = _current_rules()
    return None if current is None else set(current)


def _stamp_paths(entries, current):
    """L-0733: give every entry whose rule is still in the map its rule's
    paths_key and the keys of the OTHER current rules with the same paths
    (its peers). Refreshed on every sync while the rule exists, frozen once
    it is orphaned - which is what lets _replacements tell "this rule was
    edited" (a new key with its paths) from "this rule was removed and a
    sibling that already watched the same paths remains" (a peer)."""
    by_paths = {}
    for k, (_, pk) in current.items():
        by_paths.setdefault(pk, []).append(k)
    for k, info in entries.items():
        if k in current and isinstance(info, dict):
            pk = current[k][1]
            info["pathsKey"] = pk
            info["peers"] = sorted(x for x in by_paths.get(pk, ()) if x != k)


def _replacements(info, current):
    """The current rules that replace an orphaned entry: same paths_key, and
    not one of the peers that already sat beside it. [] when the entry
    predates pathsKey (written before L-0733) - which rule replaced it is
    then unknown, and unknown keeps the orphan."""
    pk = info.get("pathsKey")
    peers = info.get("peers")
    if not isinstance(pk, str) or not isinstance(peers, list):
        return []
    return sorted((current[k][0], k) for k in current
                  if current[k][1] == pk and k not in peers)


def _record_abs():
    return os.path.abspath(RECORD_PATH)


def _cmd_log_index(cmd_log):
    """({identity: status}, {identity: elapsed seconds}) from a run's cmd_log."""
    status_by_cmd = {}
    elapsed_by_cmd = {}
    for row in cmd_log:
        if not isinstance(row, dict):
            continue
        c = row.get("cmd")
        if not isinstance(c, str):
            continue
        status_by_cmd[c] = row.get("status")
        try:
            elapsed_by_cmd[c] = int(row.get("elapsed") or 0)
        except (TypeError, ValueError):
            elapsed_by_cmd[c] = 0
    return status_by_cmd, elapsed_by_cmd


def _clean_timing(statuses, cmds, elapsed_by_cmd):
    """The seconds to cache for a rule, or None when nothing may be cached.

    Only a rule whose every command actually RAN and passed has a wall time
    worth caching. A credited command took 0s here and costs its full price
    wherever it runs, so caching it would price the rule as free.

    STORE EVEN 0s, as max(1, ceil(...)). `if total > 0` used to discard a
    subsecond measurement outright, so a genuinely fast rule with no declared
    `seconds` never got cached at all and stayed "truly unknown" (mandatory,
    runs every Stop) forever - the one case measure-and-cache exists for and
    the one case the old guard silently excluded from it."""
    if not cmds or not all(s == "pass" for s in statuses):
        return None
    total = sum(elapsed_by_cmd.get(c, 0) for c in cmds)
    return max(1, math.ceil(total))


def _sync(sha, matched, cmd_log, all_run=False):

    status_by_cmd, elapsed_by_cmd = _cmd_log_index(cmd_log)

    record, record_state = _load_state(RECORD_PATH)
    entries = record.get("rules")
    if not isinstance(entries, dict):
        entries = {}
    # Round 8 (verify_record.py:54): a corrupt record means the obligations
    # it held are UNKNOWN, and unknown never collapses into "none". Until a
    # --all run rebuilds the record from a full pass, the sync refuses (the
    # gate then withholds both markers) and says why, every turn. On --all
    # every rule ran, so the rebuild below is the recovery.
    record_lost = record_state == "corrupt" and not all_run

    timings = _load(TIMINGS_PATH)
    if not isinstance(timings.get("rules"), dict):
        timings["rules"] = {}

    for rule in matched:
        if not isinstance(rule, dict):
            continue
        key = rule.get("key")
        if not isinstance(key, str) or not key:
            continue
        label = rule.get("label", key)
        kind = rule.get("kind")
        if kind in _NEVER_RAN_KINDS:
            entries[key] = {
                "status": kind,
                "reason": rule.get("reason") or REASON_TEXT.get(kind, ""),
                "label": label,
                "sha": sha,
            }
            continue
        cmds = rule.get("cmds") or []
        if not cmds:
            continue
        statuses = [status_by_cmd.get(c) for c in cmds]
        if any(s is None for s in statuses):
            # At least one of this rule's commands never ran this turn --
            # an acute budget deferral. Leave whatever was recorded before
            # exactly as it was; the sha marker already will not advance.
            continue
        if any(s == "fail" for s in statuses):
            # The rule ran this turn and did NOT pass. Deliberately NOT
            # persisted here - reviewed and reverted from an earlier version
            # of this fix that DID write a "failed" entry keyed on this
            # rule's CURRENT content hash. That entry then became an ORPHAN
            # the moment someone fixed the rule (rule_key hashes `run`, so
            # editing the command to fix it is, by design, a new key): the
            # OLD "failed" key would no longer be in _current_rule_keys(),
            # so the STALE OBLIGATIONS prune below marks it orphaned rather
            # than resolved, and _sync keeps returning False - freezing the
            # sha marker behind a rule that was ALREADY fixed, forever,
            # until someone ran --all. Reproduced: rule `exit 1` -> Stop
            # (rc 2, "failed" persisted under key K1) -> edit to `echo
            # fixed` (new key K2) -> Stop -> still blocked, because K1 is
            # now orphaned.
            #
            # The exit code (2) already carries "this rule failed" for the
            # turn that just ran; nothing needs to survive to the NEXT turn,
            # because a FAILED turn never advances either marker (see
            # verify-gate.sh/.ps1: the exit-2 check runs right after this
            # sync and before both). So the very next Stop simply re-diffs
            # against the SAME, un-advanced baseline and re-matches this
            # same rule again - nothing is lost by leaving any prior record
            # entry (if any) exactly as it was, the same discipline the
            # acute-deferral branch above already uses.
            continue
        if any(s == "skip77" for s in statuses):
            entries[key] = {
                "status": "skipped",
                "reason": REASON_TEXT["skipped"],
                "label": label,
                "sha": sha,
            }
            continue
        if not all(s in ("pass", COVERED) for s in statuses):
            # "unknown" (T-0082: a rule the gate could not judge - killed,
            # never started, no completion record) lands here, and so would
            # any status this list does not know. The rule's record entry is
            # left exactly as it was, for the reason the fail branch gives
            # for not persisting a failure. Kept explicit rather than falling
            # through to "clean" by default - an unrecognised status must not
            # silently read as a pass, the same fail-safe direction this
            # module's docstring already states for a corrupt record.
            continue
        # Every command this rule names ran and passed, or was credited by a
        # superset that ran and passed this same run (L-0572): clean.
        entries.pop(key, None)
        # Only a rule whose every command actually RAN has a wall time worth
        # caching. A credited command took 0s here and costs its full price
        # wherever it runs, so caching it would price the rule as free.
        # Cached for EVERY rule, declared `seconds` or not: the gate prices a
        # rule at its cached measurement when one is valid (latest wins), so a
        # stale declared price, over- or under-stated, is replaced once one
        # clean run here measures it.
        # Inline rather than through _clean_timing (which `progress` uses with
        # the same rule): sabotage_tooling.py's two timing mutations anchor here.
        if all(s == "pass" for s in statuses):
            # STORE EVEN 0s, as max(1, ceil(...)) - see _clean_timing.
            total = sum(elapsed_by_cmd.get(c, 0) for c in cmds)
            timings["rules"][key] = max(1, math.ceil(total))

    # STALE OBLIGATIONS. A key here that verify.json no longer declares - the
    # rule was edited (rule_key is a content hash, so a changed `run` or
    # `paths` is a NEW key) or deleted outright - would otherwise sit in
    # `entries` forever, since nothing else ever visits a key absent from
    # THIS turn's `matched_rules`. Only prune when the current map was
    # actually readable (see _current_rule_keys) - an unreadable map must
    # not be read as "no rules exist" and silently clear every obligation.
    current = _current_rules()
    orphaned = 0
    superseded = []
    if current is not None:
        _stamp_paths(entries, current)
        for stale_key in [k for k in entries if k not in current]:
            info = entries[stale_key]
            # Round 8 (verify_record.py:558): an entry whose rule was edited
            # (its content hash changed) or removed is NOT thereby verified.
            # A resolved entry can go; an unresolved one stays, marked
            # orphaned, reported every turn, and holds the marker until a
            # --all run (where every rule ran) clears it. Deleting it used
            # to let one edit to a rule's `paths` erase the obligation and
            # advance the marker with zero commands run.
            # Every entry here IS an unresolved obligation - a rule that
            # passed is removed from `entries`, never stored - so a stale
            # key is orphaned, not resolved, unless this is an --all run.
            if all_run or not isinstance(info, dict):
                del entries[stale_key]
                continue
            # L-0733: SUPERSEDED. The map now has a rule on the same paths
            # that did not sit beside this one - its edited form (adding
            # `reach`, `seconds`, a new `run`). That rule is what owes these
            # paths now, and it runs or is recorded under its own key, so the
            # old key is dropped instead of holding the marker until --all.
            # An orphan nothing replaced (removed, or its paths edited) stays.
            replaced_by = _replacements(info, current)
            if replaced_by:
                del entries[stale_key]
                superseded.append((info, replaced_by))
            else:
                if not info.get("orphaned"):
                    info["orphaned"] = True
                    info["reason"] = (info.get("reason", "") +
                                      " [rule edited or removed since - still unverified; "
                                      "run /crew:verify --all]")
                # L-0733: an undeclared-reach orphan is kept and counted in
                # the summary line, but does not hold the marker. Its live
                # form never did (it is not in DEFERRED_COUNT), so the same
                # obligation re-keyed by an edit - `--stamp-reach` in another
                # checkout is one - must not freeze it for good.
                if not _undeclared(info):
                    orphaned += 1

    record["rules"] = entries
    record_err = _save(RECORD_PATH, record)
    timings_err = _save(TIMINGS_PATH, timings)
    failure = record_err or timings_err
    if failure:
        # NEITHER marker may advance on a record that was never actually
        # written - the caller (verify-gate.sh/.ps1) checks THIS process's
        # exit code and skips both record_verified and the fingerprint write
        # when it is non-zero. Printing "NOT VERIFIED" entries below would be
        # honest about the STALE state on disk but silent about why nothing
        # NEW made it there - say that first.
        print(f"verify-gate: could not persist the record ({failure}); "
              f"NOT advancing the marker")

    for info, replaced_by in superseded:
        by = ", ".join(f"rules[{i}]" for i, _ in replaced_by)
        print(f"verify-gate: dropped the obligation of {info.get('label', '?')} "
              f"({info.get('status', '?')}) - its rule was edited, and {by} on the same paths "
              f"replaces it [record: {_record_abs()}]")

    # L-0733: the undeclared-reach entries in one line; `entries` is saved
    # above, so from here on it is only what gets a line of its own.
    _print_owed(entries)
    if record_lost:
        print("verify-gate: the verified record was unreadable, so the obligations it "
              "held are UNKNOWN; NOT advancing the marker - run /crew:verify --all to rebuild it")
        return False
    if orphaned:
        print(f"verify-gate: {orphaned} unverified obligation(s) belong to a rule that was "
              "edited or removed and that no rule on the same paths replaced; NOT advancing the "
              f"marker [record: {_record_abs()}] - run /crew:verify --all (it clears only this "
              "checkout's record), or drop them by name, running nothing: python3 "
              f"{os.path.abspath(__file__)} forget-orphans (from the repo root)")
        return False
    return failure is None


_OLD_CHRONIC_TAIL = " - run /crew:verify --all"
_CI_TAIL = (" - deferred to CI (the verify-gate check); "
            "/crew:done needs its VERIFIED receipt, or run /crew:verify --all")


def _shown_reason(info):
    """The reason as printed. A chronic entry a pre-L-0710 gate wrote still
    carries the old "run /crew:verify --all" tail, and an unchanged turn
    only reports the record, never rewrites it - so that tail is re-said
    the way the current gate says it, naming CI (L-0710 review round 1)."""
    reason = info.get("reason", "")
    if not isinstance(reason, str):
        return ""
    if (info.get("status") == "chronic" and "deferred to CI" not in reason
            and reason.endswith(_OLD_CHRONIC_TAIL)):
        return reason[:-len(_OLD_CHRONIC_TAIL)] + _CI_TAIL
    return reason


def cmd_report():
    """Read-only: print the standing reminders without changing anything.
    Used when nothing ran this turn (CHANGED was empty) so a permanently
    deferred rule is still not allowed to go quiet forever."""
    record = _load(RECORD_PATH)
    entries = record.get("rules")
    if not isinstance(entries, dict):
        return
    _print_owed(entries)


def cmd_timings_get():
    """Print `<ruleKey><TAB><seconds>` for every cached measurement, for the
    matcher to fold into its budget arithmetic as '(measured, not
    declared)'. Missing/corrupt cache prints nothing -- unknown stays
    unknown, which keeps a rule mandatory exactly as before this feature
    existed."""
    timings = _load(TIMINGS_PATH)
    rules = timings.get("rules")
    if not isinstance(rules, dict):
        return
    for key, secs in rules.items():
        if isinstance(secs, int) and secs > 0:
            print(f"{key}\t{secs}")


# --- persistence DURING a run (crew 1.2.117) ---------------------------------
#
# The timings cache used to be written only by `sync`, after the run loop. The
# Stop hook kills a gate that outlives its deadline with `taskkill /F` (or
# SIGKILL), so no exit trap runs: a killed run recorded NOTHING, the matcher
# priced the same rules from the same stale numbers next turn, and the same
# run was killed again. Measured 2026-11-07 on a Windows desktop: 862s on a
# clean origin/main against the 600s hook limit, every turn.
#
# So the gate calls `progress` before each command it runs, and once after the
# loop. Each call (1) caches the wall time of every rule that has by then run
# clean, exactly as `sync` would, and (2) records which command is starting
# (INFLIGHT_PATH), or removes that record when none is. A run killed mid-rule
# leaves the in-flight record behind, and the next run settles it
# (`inflight-settle`) into a price for the rule that was running.

def _matched_from_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            extras = json.loads(fh.read() or "{}")
    except (OSError, ValueError):
        return None
    matched = extras.get("matched_rules") if isinstance(extras, dict) else None
    return matched if isinstance(matched, list) else None


def _read_cmd_log(text):
    log = []
    for line in text.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            log.append(entry)
    return log


def _write_json_atomic(path, data):
    """None on success, the exception on failure. The payload is serialised
    BEFORE anything is opened, and lands by os.replace, so a reader (or a kill)
    never sees a truncated file: `open(p, "w")` truncates at open time."""
    try:
        text = json.dumps(data, indent=2, sort_keys=True)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
        return None
    except OSError as exc:
        return exc


def progress(matched, cmd_log, inflight=None):
    """Cache every clean rule's timing so far, then record (or clear) the
    command now in flight. Returns a list of problems, empty when both writes
    landed. Never decides anything about the run: the end-of-run `sync` still
    owns the record and the markers."""
    problems = []
    status_by_cmd, elapsed_by_cmd = _cmd_log_index(cmd_log)
    timings = _load(TIMINGS_PATH)
    rules = timings.get("rules")
    if not isinstance(rules, dict):
        rules = timings["rules"] = {}
    changed = False
    for rule in matched:
        if not isinstance(rule, dict) or rule.get("kind") in _NEVER_RAN_KINDS:
            continue
        key = rule.get("key")
        cmds = rule.get("cmds") or []
        if not isinstance(key, str) or not key or not cmds:
            continue
        measured = _clean_timing([status_by_cmd.get(c) for c in cmds], cmds, elapsed_by_cmd)
        if measured is not None and rules.get(key) != measured:
            rules[key] = measured
            changed = True
    if changed:
        err = _write_json_atomic(TIMINGS_PATH, timings)
        if err is not None:
            problems.append(f"the timings cache could not be written ({err})")
    if inflight is None:
        try:
            if os.path.lexists(INFLIGHT_PATH):
                os.remove(INFLIGHT_PATH)
        except OSError as exc:
            problems.append(f"the in-flight record could not be removed ({exc})")
        return problems
    ident = inflight["cmd"]
    keys = sorted({r.get("key") for r in matched
                   if isinstance(r, dict) and isinstance(r.get("key"), str)
                   and ident in (r.get("cmds") or [])})
    record = {"cmd": ident.split("\x1c", 1)[0], "keys": keys,
              "started": inflight["started"], "deadline": inflight.get("deadline")}
    err = _write_json_atomic(INFLIGHT_PATH, record)
    if err is not None:
        problems.append(f"the in-flight record could not be written ({err})")
    return problems


def cmd_progress(argv):
    """`progress <extras-file> [<identity> <started-epoch> [<deadline-epoch>]]`,
    the run's cmd_log so far on stdin. Exit 0 when everything landed, 1 when a
    write failed (said on stderr; the gate carries on - this is evidence for a
    later run, not a verdict on this one), 2 on a usage error."""
    if len(argv) < 3:
        print("usage: verify_record.py progress <extras-file> [<identity> <started> [<deadline>]]",
              file=sys.stderr)
        return 2
    matched = _matched_from_file(argv[2])
    if matched is None:
        print(f"verify-gate: progress could not read the matched rules ({argv[2]}) - nothing was "
              "persisted for this rule", file=sys.stderr)
        return 1
    cmd_log = _read_cmd_log(sys.stdin.read())
    inflight = None
    if len(argv) >= 5 and argv[4].isdigit():
        deadline = int(argv[5]) if len(argv) >= 6 and argv[5].isdigit() else None
        inflight = {"cmd": argv[3], "started": int(argv[4]), "deadline": deadline}
    problems = progress(matched, cmd_log, inflight)
    for problem in problems:
        print("verify-gate: " + problem + " - a run killed from here on records less",
              file=sys.stderr)
    return 1 if problems else 0


def inflight_settle(now):
    """Settle a leftover in-flight record into a price; returns the lines to
    print ([] when there was nothing to settle).

    Called by a gate that HOLDS the lock, so the run that wrote the record is
    over. If it started under a known hook deadline and that deadline has now
    passed, it was killed at that deadline with the command still going: the
    rule ran at least `deadline - started` seconds, and that is cached as its
    price (raised, never lowered). The next Stop then prices it honestly -
    over the Stop budget it is chronic and named, never retried into the same
    kill. Anything else (no deadline, or one still in the future, so the run
    ended some other way) re-prices nothing and says so: how long it ran is
    unknown, and an unknown is not a measurement."""
    if not os.path.lexists(INFLIGHT_PATH):
        return []
    data, state = _load_state(INFLIGHT_PATH)
    try:
        os.remove(INFLIGHT_PATH)
    except OSError as exc:
        return [f"verify-gate: a previous run's in-flight record could not be removed ({exc}) - "
                "it was not used"]
    if state != "ok":
        return ["verify-gate: a previous run left an unreadable in-flight record - removed; "
                "nothing was re-priced"]
    cmd = data.get("cmd") if isinstance(data.get("cmd"), str) else "?"
    keys = [k for k in (data.get("keys") or []) if isinstance(k, str) and k]
    started, deadline = data.get("started"), data.get("deadline")
    ints = all(isinstance(v, int) and not isinstance(v, bool) for v in (started, deadline))
    if not ints or deadline <= started or now < deadline or not keys:
        return [f"verify-gate: a previous run ended while running {cmd} without recording a result, "
                "and not at a known hook deadline - how long it ran is unknown, so nothing was "
                "re-priced"]
    lower = deadline - started
    timings = _load(TIMINGS_PATH)
    rules = timings.get("rules")
    if not isinstance(rules, dict):
        rules = timings["rules"] = {}
    for key in keys:
        old = rules.get(key)
        if not (isinstance(old, int) and not isinstance(old, bool) and old >= lower):
            rules[key] = lower
    err = _write_json_atomic(TIMINGS_PATH, timings)
    if err is not None:
        return [f"verify-gate: a previous run was killed at the hook deadline while running {cmd}, "
                f"but its price could not be recorded ({err})"]
    return [f"verify-gate: a previous run was killed at the hook deadline while running {cmd} "
            f"({lower}s after it started) - its rule is priced at {lower}s or more from now on, so Stop "
            "defers it by name until /crew:verify --all measures it"]


# --- whether a lock's holder is still alive (crew 1.2.117) -------------------
#
# The lock records its holder as `win <windows pid> <epoch the lock was taken>`
# (Git Bash: /proc/$$/winpid) or `proc <pid> <starttime ticks>` (Linux:
# /proc/<pid>/stat field 22). Both pair the pid with something a reused pid
# cannot share. NOT `kill -0` on the MSYS pid: verify-gate.sh's 2026-09-13
# note measured it reporting a hard-killed Git Bash process ALIVE. Re-measured
# 2026-11-07 (Git for Windows bash, `taskkill /F /PID <winpid>`): kill -0
# said dead at +0.5s, +5s and +15s that time, so the old result is not
# reliably reproducible either way - which is reason enough not to depend on
# it. Asking Windows about the Windows pid read alive before the kill, dead
# after it at all three points, and dead for a pid that never existed. One
# trap measured on the way: an `exec` in Git Bash starts a NEW Windows process,
# so a winpid read before an exec names a process that has already exited.
# The gate never execs itself.

def _win_owner_state(pid, stamp):
    import ctypes  # pylint: disable=import-outside-toplevel
    from ctypes import wintypes  # pylint: disable=import-outside-toplevel
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        err = ctypes.get_last_error()
        if err == 87:   # ERROR_INVALID_PARAMETER: no process has this id
            return "dead"
        if err == 5:    # ERROR_ACCESS_DENIED: one exists, and is not ours to read
            return "alive"
        return "unknown"
    try:
        code = wintypes.DWORD()
        if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return "unknown"
        if code.value != 259:  # not STILL_ACTIVE: exited, the handle merely outlives it
            return "dead"
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return "alive"
        ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        created = ticks / 10_000_000 - 11_644_473_600
        # Created after the lock was taken: the id now belongs to someone else.
        return "alive" if created < stamp + 2 else "dead"
    finally:
        k32.CloseHandle(handle)


def owner_state(scheme, pid, stamp):
    """"alive", "dead" or "unknown" for a lock holder. Only "dead" lets the
    gate reclaim a lock early; "unknown" keeps the deadline and age rules."""
    try:
        pid, stamp = int(pid), int(stamp)
    except (TypeError, ValueError):
        return "unknown"
    if pid <= 0 or stamp < 0:
        return "unknown"
    if scheme == "win":
        if os.name != "nt":
            return "unknown"
        try:
            return _win_owner_state(pid, stamp)
        except (OSError, AttributeError, ValueError):
            return "unknown"
    if scheme != "proc" or not os.path.isdir("/proc"):
        return "unknown"
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as fh:
            text = fh.read()
    except FileNotFoundError:
        return "dead"
    except OSError:
        return "unknown"
    try:
        rest = text.rsplit(")", 1)[1].split()
        state, start = rest[0], int(rest[19])
    except (IndexError, ValueError):
        return "unknown"
    if state in ("Z", "X"):
        return "dead"
    return "alive" if start == stamp else "dead"


def utf8_output():
    """Print in UTF-8 whatever the machine's code page is, one `\\n` per line.

    A label holds command text, and one character outside the code page ended the report
    before its line was printed (CLDDEV-364). What UTF-8 cannot hold is printed escaped.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
        except (AttributeError, ValueError):
            pass


def main(argv):
    # Every line this module writes is read one record per line by a shell;
    # see the comment above RECORD_PATH for the '\r' this prevents.
    utf8_output()
    usage = ("usage: verify_record.py sync|report|timings-get|rule-key|scan-reach|"
             "cover-plan|tree-snapshot|passes-load|passes-save|passes-clear|"
             "reach-notice|forget-orphans|progress|inflight-settle|owner-state")
    if len(argv) < 2:
        print(usage, file=sys.stderr)
        return 2
    cmd = argv[1]
    if cmd == "progress":
        return cmd_progress(argv)
    if cmd == "inflight-settle":
        import time  # pylint: disable=import-outside-toplevel
        for line in inflight_settle(int(time.time())):
            print(line)
        return 0
    if cmd == "owner-state":
        # argv: scheme pid stamp. Prints alive | dead | unknown.
        print(owner_state(argv[2], argv[3], argv[4]) if len(argv) >= 5 else "unknown")
        return 0
    if cmd == "sync":
        # Non-zero exit is the signal the gate scripts check: a record that
        # could not be persisted must not let the sha marker or fingerprint
        # advance either. See _sync's "STALE OBLIGATIONS" / failure handling.
        return 0 if cmd_sync() else 1
    if cmd == "reach-notice":
        return cmd_reach_notice()
    if cmd == "forget-orphans":
        return cmd_forget_orphans()
    if cmd == "report":
        cmd_report()
    elif cmd == "timings-get":
        cmd_timings_get()
    elif cmd == "rule-key":
        cmd_rule_key()
    elif cmd == "scan-reach":
        cmd_scan_reach()
    elif cmd == "cover-plan":
        return cmd_cover_plan()
    elif cmd == "tree-snapshot":
        snap = tree_snapshot(os.getcwd(), stable="--stable" in argv[2:])
        if not snap:
            return 1
        print(snap)
    elif cmd == "passes-save":
        # argv[2] is the snapshot the run started on; stdin is the run's
        # cmd_log, one JSON object per line, as `sync` reads it.
        if len(argv) < 3 or not argv[2]:
            print(usage, file=sys.stderr)
            return 2
        log = []
        for line in sys.stdin.read().splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                log.append(entry)
        try:
            passes_save(os.getcwd(), argv[2], log)
        except OSError as exc:
            print(f"verify-gate: the tree-pass cache could not be written ({exc})", file=sys.stderr)
            return 1
    elif cmd == "passes-load":
        # The PowerShell gate's half (the .sh matcher imports this module):
        # the identities that passed on argv[2], as one JSON list.
        print(json.dumps(sorted(passes_load(os.getcwd(), argv[2] if len(argv) > 2 else ""))))
    elif cmd == "passes-clear":
        passes_clear(os.getcwd())
    else:
        print(usage, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
