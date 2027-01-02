"""Select verification rules and emit the gate's records.

verify-gate.sh starts this program once per run with -X utf8 -I and passes
the changed-path list file, budget flag, scripts directory and tree snapshot.
Exit 3 signals an unreadable or malformed map and exit 4 an unrepresentable
entry. Only the last statement writes to stdout.
"""
# The matcher moved unchanged from verify-gate.sh for byte comparison.
# ruff: noqa: E401, E402
# pylint: disable=consider-using-f-string,consider-using-with,line-too-long,multiple-imports,reimported
import json,sys,fnmatch,io,os,re,hashlib
try:
    sys.stdout.reconfigure(newline="\n")
except (AttributeError, ValueError):
    pass
# Shared canonical hashing (see verify_record.py's rule_key docstring for
# why "shared" is load-bearing): this process already IS python, so import
# in-process rather than shelling out per rule. sys.argv[3] is the scripts
# directory - passed explicitly because this file is fed via stdin (`- `),
# so __file__ is not a real path to derive it from.
if len(sys.argv) > 3 and sys.argv[3]:
    sys.path.insert(0, sys.argv[3])
try:
    import verify_record as _vr
except ImportError:
    _vr = None

# Shared by per-rule classification AND the default/always fallback below -
# Codex round 4 BLOCK verify-gate.sh:950: `default`/`always` used to run
# with NO reach check at all, so a command a matching RULE had just been
# excluded from Stop for could still execute via the fallback, reintroducing
# exactly what reach exclusion exists to stop. One function, called from
# both places, so neither can drift from the other again.
def _classify_run_reach(run):
    """(kind, reason) if `run` should be excluded from Stop for reach, else
    None. `run` is a list of command strings - a rule's `.run`, or a single
    default/always command wrapped in a one-item list."""
    _status, _detail = (_vr.scan_reach(run, os.getcwd())
                         if _vr is not None else
                         ("wrapper", "the shared scanner (verify_record.py) is not importable"))
    if _status == "verb":
        return ("reach_undeclared",
                "remote verb %r - declare `reach` or run /crew:verify --all" % _detail)
    # Codex round 6: a command containing ANY shell metacharacter is
    # deferred unconditionally, before anything else about it is read -
    # see verify_record.py's module docstring for why this scan stopped
    # trying to model shell at all.
    if _status == "syntax":
        return ("reach_syntax",
                'shell syntax in an undeclared rule - declare `"reach": "local"` '
                "(or network/host) to run it on Stop")
    if _status == "wrapper":
        return ("reach_wrapper",
                'wrapper or inline shell (%s) - declare `"reach": "local"` '
                "(or network/host) to run it on Stop" % _detail)
    return None

changed=[l for l in io.open(sys.argv[1],encoding="utf-8",errors="surrogateescape").read().split("\n") if l.strip()]
try:
    with open(".crew/verify.json", "rb") as _vf:
        _verify_raw = _vf.read()
    _verify_sha = hashlib.sha256(_verify_raw).hexdigest()
    cfg=json.loads(_verify_raw.decode("utf-8"))
except (OSError, ValueError) as e:
    print(f"PARSE_ERROR: {e}", file=sys.stderr)
    sys.exit(3)

# `verify.stopBudgetSeconds`, default 60. None means NO budget -- what
# `--all` asks for, and what /crew:verify uses to run the whole map. An
# unreadable or malformed config falls back to the DEFAULT rather than to no
# limit: "could not read the config" must not quietly become "no limit".
#
# `--ci` is no budget too: a PR job is asked about the whole map, and a rule
# deferred for time is a rule the job never ran. CI_MODE is kept as its own
# flag rather than folded into "budget is None", because the two no-budget
# callers part ways on reach (see REACH_FILTER below).
CI_MODE = len(sys.argv) > 2 and sys.argv[2] == "--ci"
budget = 60
if len(sys.argv) > 2 and sys.argv[2] in ("--all", "--ci"):
    budget = None
else:
    try:
        # The reader takes exactly what the writer (crew_state.STOP_BUDGET_BOUNDS,
        # crew_config.value_allowed) stores: a whole number from 1 to 540 (the Stop
        # hook's 600 s timeout less DEADLINE_MARGIN). Anything else -- 0, a negative,
        # a decimal (60.0 and 1e2 included), a string, a boolean, null, a number over
        # 540, or the key (or `verify`) written twice, where json keeps only the last
        # -- leaves the 60 s default. It fails closed to the default, never to a value
        # nobody could have set through /crew:config.
        def _once(_pairs):
            _names = [_k for _k, _unused in _pairs]
            if _names.count("stopBudgetSeconds") > 1 or _names.count("verify") > 1:
                raise ValueError("duplicate key")
            return dict(_pairs)
        with open(os.environ["CREW_REPO_CONFIG"], encoding="utf-8-sig") as _fh:  # a BOM (Notepad) is not part of the JSON
            _cc = json.load(_fh, object_pairs_hook=_once)
        _v = (_cc.get("verify") or {}).get("stopBudgetSeconds")
        if type(_v) is int and 1 <= _v <= 540:  # pylint: disable=unidiomatic-typecheck
            budget = _v
    except (OSError, ValueError, AttributeError, KeyError, RecursionError):
        pass

# A command is ONE LINE, and a command that is not is REJECTED rather than
# split or quietly accepted. Two separate places assume it:
#
#   1. This matcher returns two records - the commands, and the paths no rule
#      matched - down one text channel. A `\n` inside a command moved the
#      record boundary, so the rest of that command and EVERY command after it
#      landed in the unmapped record and never ran.
#   2. The caller feeds the command record to `eval` from a line-oriented read
#      loop, which would split a surviving multi-line command into separately
#      evaled lines even with the boundary right.
#
# Measured on a fixture with run = ["echo first\necho second", "exit 1"]:
# with "unmapped": "warn" the gate exited 0 while the rule contained `exit 1`;
# with "fail" it exited 2 but named `echo second` and `exit 1` as unmapped
# PATHS, pointing the reader at files that do not exist.
#
# So: a rule crew cannot represent is not a rule that passed. The separators
# below are the belt; this rejection is the braces, and it names the entry.
# The set is every character that can move a record or line boundary - the two
# separators included, since a command carrying one would split exactly the
# way a newline used to.
FRAMING = {"\n": "a newline", "\r": "a carriage return",
           "\x1d": "an ASCII group separator (0x1d)",
           "\x1e": "an ASCII record separator (0x1e)",
           "\x1c": "an ASCII file separator (0x1c)"}
# Half of a surrogate pair is legal in JSON and has no UTF-8 form: the low half would
# reach the shell as one raw byte, a command nobody wrote (CLDDEV-364).
SURROGATE = re.compile("[\ud800-\udfff]")

def reject_unrepresentable(where, entries):
    if not isinstance(entries, list):
        return
    for i, c in enumerate(entries):
        if not isinstance(c, str):
            continue
        framing = dict(FRAMING)
        if SURROGATE.search(c):
            framing[SURROGATE.search(c).group()] = "half of a surrogate pair"
        for ch, name in framing.items():
            if ch in c:
                head = c.split(ch, 1)[0].strip()[:60]
                print(f"PARSE_ERROR: .crew/verify.json {where}[{i}] contains "
                      f"{name}, so crew cannot represent it as one command. "
                      f"The entry begins: {head!r}. Split it into separate "
                      f"entries, or move it into a script and call that.",
                      file=sys.stderr)
                sys.exit(4)

for ri, rule in enumerate(cfg.get("rules", []) or []):
    if isinstance(rule, dict):
        reject_unrepresentable(f"rules[{ri}].run", rule.get("run"))
reject_unrepresentable("always", cfg.get("always"))
reject_unrepresentable("default", cfg.get("default"))

def matches(path, pat):
    # fnmatch's * spans '/', so '**/*.tf' demands a literal slash and silently
    # skips every root-level file - exactly the ones a Terraform module keeps
    # at its root. Test the '**/'-stripped form as well.
    cands = {pat}
    if pat.startswith("**/"): cands.add(pat[3:])
    cands.add(pat.replace("/**/", "/"))
    return any(fnmatch.fnmatch(path, c) for c in cands)

cmds, unmatched = [], []
# THE UNIT OF THE BUDGET IS THE RULE, AND `seconds` IS CHARGED ONCE.
#
# Say it here because the spec never did: it said "run matched rules in
# ascending seconds" and left the unit unstated, so the first implementation
# charged every COMMAND in a rule the whole rule's cost. A rule with
# `"seconds": 40` and two commands under the default 60s budget then ran its
# first command, priced the second at another 40, and deferred it -- the rule
# split in half, with the half that did not run reported as unverified. A
# rule's `seconds` is what the rule costs in total; a rule runs WHOLE or
# defers WHOLE.
#
# Two structures come out of the match, and they are not the same shape:
#
#   `cost` is per COMMAND and stays. It prices the deferral notices and sizes
#   the lock window (max_cost, below), both of which ask about a command. The
#   MAX is taken where several rules contribute the same command, because
#   under-stating there costs a too-short lock window.
#
#   `rule_cmds` / `rule_secs` are per matched RULE, in first-match order, and
#   are what the budget actually spends against.
#
# AND `mandatory` IS THE OBLIGATION, WHICH DEDUPLICATION MUST NOT WEAKEN.
# The same command string reaches `cmds` from several sources and is merged
# into one entry; the merged entry has to carry the STRONGEST obligation of
# any source, never the weakest. Three levels, strongest first:
#
#   `always`                 unconditional. The map says run it every turn.
#   a rule with no `seconds` unconditional-until-priced: the budget refuses
#                            to defer on a number nobody wrote down.
#   a rule with `seconds`    deferrable. This is the ONLY deferrable level.
#
# Merging resolves toward RUN. It used to resolve toward DEFER, because the
# classification asked only "does this command have a cost?" and any one
# priced rule set one -- so `"always": ["x"]` beside a 90s rule naming `x`
# DEFERRED the mandatory check and the gate exited 0 without running it.
# Measured in both flavours. The same reading deferred a command named by an
# unpriced rule as well, whenever a priced rule happened to name it too.
cost = {}
mandatory = set()  # commands no budget may defer, whatever they cost
rule_cmds = {}     # rule index -> its commands, in `run` order
rule_secs = {}     # rule index -> its stated cost, only when one is stated
rule_order = []    # matched rule indices, in the order they were first hit
def note_cost(cmd, rule):
    secs = rule.get("seconds")
    if not isinstance(secs, (int, float)) or isinstance(secs, bool) or secs < 0:
        return
    cost[cmd] = max(cost.get(cmd, 0), secs)
# --- reach ------------------------------------------------------------
#
# `local` | `network` | `host`. The Stop gate runs ONLY `local` rules;
# `network`/`host` rules run under /crew:verify --all (and the merge gate),
# never unattended on Stop. STOP_MODE is false exactly when --all or --ci was
# passed (budget is None then); --all is the one case reach never excludes
# anything, and --ci keeps the exclusion through REACH_FILTER below.
#
# UNDECLARED reach is NOT quietly treated as local. That was this brief's
# first draft and it is this repo's own named failure mode -- an unknown
# collapsing into the safe-looking value. TheSelectSource is the case that
# forced the correction: rules with no `reach` ran `bash _verify/smoke.sh`
# with no --ci, which reached a live dev host over SSM on every Stop, held
# safe only by an inherited `ENV` default. So an UNDECLARED rule whose
# command matches a reach verb is DEFERRED and NAMED at Stop time, exactly
# like a declared non-local rule -- it is not run, and it is not silent
# about why. An undeclared rule that matches nothing stays `local`, so an
# ordinary repo with no remote commands is unaffected.
STOP_MODE = budget is not None
# REACH_FILTER is the one Stop behaviour --ci shares, and it is a separate
# name so that sharing it cannot drag the rest of STOP_MODE along: the
# budget, the tree-pass cache and requiresCleanTree all stay Stop-only. A CI
# runner holds none of the credentials or network paths a `network`/`host`
# rule was written against, so --ci excludes it here exactly as Stop does;
# --all is still the one caller that reaches everything.
REACH_FILTER = STOP_MODE or CI_MODE
# Reach scanning is verify_record.scan_reach - ONE function, shared with
# verify-gate.ps1 (which shells out to it) and verify_price.py (which
# imports it directly, same as here). Round 2 deleted the THREE independent
# copies of this logic that used to exist (a python heredoc inline here, a
# native PowerShell copy over there, and NOTHING at all in --price) and
# made this the only one.
#
# REJECT-ONLY as of round 4 - see scan_reach's module docstring in
# verify_record.py for the full rationale. Status is now "verb" | "wrapper"
# | "local"; there is no more "could not tell" middle ground - a wrapper
# this scan cannot fully read is classified "wrapper" the same as one it
# reads and finds nothing in, never a softer category.
stop_excluded = {}   # rule index -> (kind, reason) for a rule Stop will not run

# --- measure-and-cache --------------------------------------------------
#
# An unpriced rule that RUNS gets its wall time recorded (by the caller,
# after this matcher returns) into .crew/.verify-gate.timings.json --
# machine-local, never verify.json, which is tracked. From the SECOND Stop
# onward this matcher folds that cached number into rule_secs as if it were
# a declared `seconds`, labelled "(measured, not declared)" below, so the
# rule becomes deferrable instead of mandatory-forever. No measurement means
# no change from today: the rule stays unknown and runs. verify_record.py
# owns the file format; this only reads it.
_rule_keys = {}   # rule index -> content-hash key, shared with verify_record.py
_timings = {}
try:
    with open(".crew/.verify-gate.timings.json", encoding="utf-8") as _tf:
        _td = json.load(_tf)
    # `isinstance(_td, dict)` FIRST. A structurally wrong cache - `[]` is
    # valid JSON, just the wrong shape - parsed fine and then crashed on
    # `_td.get("rules")`: a list has no `.get`, AttributeError is not caught
    # by `except (OSError, ValueError)`, and the whole matcher died before a
    # single check ran. A corrupt CACHE is not a reason to block the turn;
    # it is a reason to treat it as absent, same as everything else here.
    if isinstance(_td, dict) and isinstance(_td.get("rules"), dict):
        _timings = _td["rules"]
except (OSError, ValueError):
    _timings = {}
def _rule_key(rule):
    # See verify_record.py's rule_key docstring for why this delegates
    # rather than hashing independently.
    if _vr is not None:
        return _vr.rule_key(rule)
    blob = json.dumps({"paths": rule.get("paths"), "run": rule.get("run")},
                       sort_keys=True, separators=(",", ":"))
    import hashlib
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]

measured_used = {}   # rule index -> True when its cost came from the cache
measured_below = {} # rule index -> declared seconds a cheaper measurement replaced
measured_above = {} # rule index -> declared seconds a dearer measurement replaced
truly_unknown = {}   # rule index -> True when it needs a fresh measurement

# COMMAND IDENTITY includes the rule's declared env, not just its text. Two
# rules that both run `test "$ENV" = x` but declare DIFFERENT env used to
# collapse into ONE `cmds` entry (deduped on bare text), so only the LAST
# rule's env ever actually ran and BOTH rules were recorded as verified
# against a command neither of them, individually, was shown to pass under
# its own environment. An identity is the bare text alone when the rule
# declares no env, so nothing changes for the common case; when it does,
# `\x1c` (rejected in a raw command above, so this can never collide with
# one) joins the canonical env JSON, and the caller downstream strips it
# back off for eval and for display.
def _identity(cmd, env):
    if not env:
        return cmd
    return cmd + "\x1c" + json.dumps(env, sort_keys=True, separators=(",", ":"))
def _identity_text(identity):
    return identity.split("\x1c", 1)[0]

# T-0068: crew's own bookkeeping (`crew_ticket.CREW_BOOKKEEPING_PATHS`: this
# gate's records, the scope base, the metrics files) is dropped from the
# changed list, so in a repository that does not ignore `.crew/` the gate's
# last run is never this run's UNMAPPED CHANGE. A refresh artifact
# (`crew_refresh_check.REFRESH_ARTIFACT_PATHS`, which `/crew:done` checks for
# freshness on its own) still runs any rule that names it, but is never
# unmapped. One judgement for both flavours, `completion_audit.classify_paths`;
# the .ps1 pipes the same list to `completion_audit.py --classify`. If it
# cannot be imported every path stays `other`: unmapped, never mapped.
try:
    import completion_audit as _ca
    _kinds = dict(zip(changed, _ca.classify_paths(os.getcwd(), changed)))
except Exception as _e:  # pylint: disable=broad-except
    print("verify-gate: could not tell crew's bookkeeping and refresh artifacts from other "
          "changes (%s: %s) - every changed path is judged" % (type(_e).__name__, _e),
          file=sys.stderr)
    _kinds = {}
changed = [f for f in changed if _kinds.get(f) != "bookkeeping"]
for f in changed:
    hit=False
    for ri, r in enumerate(cfg.get("rules",[])):
        if any(matches(f,p) for p in r["paths"]):
            hit=True
            if ri not in rule_cmds:
                rule_cmds[ri] = []
                rule_order.append(ri)
                key = _rule_key(r)
                _rule_keys[ri] = key
                secs = r.get("seconds")
                if (isinstance(secs, (int, float))
                        and not isinstance(secs, bool) and secs >= 0):
                    rule_secs[ri] = secs
                    # A valid measurement on THIS machine replaces the declared
                    # price in BOTH directions (latest wins). Declared `seconds`
                    # are timed on one host and go stale: an over-stated rule
                    # that reads as over the budget alone is chronic and never
                    # runs at Stop, and an under-stated one spends budget it
                    # does not have and never defers its neighbour. The cache
                    # is rewritten from every clean run, so a rule that slows
                    # down re-prices upward. A rule priced over the budget by
                    # measurement is chronic and its entry is refreshed only by
                    # `/crew:verify --all`, which the notice names.
                    cached = _timings.get(key)
                    if (isinstance(cached, int) and not isinstance(cached, bool)
                            and cached > 0):
                        rule_secs[ri] = cached
                        if cached < secs:
                            measured_below[ri] = secs
                        elif cached > secs:
                            measured_above[ri] = secs
                else:
                    cached = _timings.get(key)
                    if (isinstance(cached, int) and not isinstance(cached, bool)
                            and cached > 0):
                        rule_secs[ri] = cached
                        measured_used[ri] = True
                if REACH_FILTER:
                    # requiresCleanTree shares this exclusion plumbing with
                    # reach: a rule that refuses on a dirty tree (the SRL
                    # case: sabotage-test.sh's "REFUSING TO RUN: the working
                    # tree is not clean") is a permanent red on every Stop
                    # during ordinary work, where the tree is dirty by
                    # definition. Stop never runs it at all - not "run it
                    # and see if it refuses" - and pushes it to --all and
                    # the merge gate, where a genuinely clean checkout (CI,
                    # or a deliberate `/crew:verify --all` before a PR) lets
                    # it actually check something. Checked BEFORE reach so a
                    # rule naming both gets the clean-tree reason, since that
                    # is the more specific precondition of the two.
                    #
                    # STOP_MODE only, not REACH_FILTER: --ci runs on a CI
                    # checkout, the clean tree this rule was sent to, so it
                    # RUNS there. Its reach is still read below, so a rule
                    # naming both a clean tree and `network` stays excluded.
                    if STOP_MODE and r.get("requiresCleanTree") is True:
                        stop_excluded[ri] = ("clean_tree_required",
                            "requires a clean working tree - not run on Stop, run /crew:verify --all")
                    else:
                        reach = r.get("reach")
                        if isinstance(reach, str) and reach != "local":
                            stop_excluded[ri] = ("reach_declared",
                                "declared reach: %s - not run on Stop, run /crew:verify --all" % reach)
                        elif reach is None:
                            _cls = _classify_run_reach(r.get("run"))
                            if _cls is not None:
                                stop_excluded[ri] = _cls
            if ri in stop_excluded:
                continue
            r_env = {}
            if isinstance(r.get("env"), dict):
                r_env = {k: v for k, v in r["env"].items()
                         if isinstance(k, str) and isinstance(v, str)}
            for c in r["run"]:
                # Under --ci a blank command checks nothing: drop it, so a map
                # of blanks reaches the zero-commands failure instead of a pass.
                if CI_MODE and not str(c).strip():
                    continue
                ident = _identity(c, r_env)
                if ident not in cmds: cmds.append(ident)
                if ident not in rule_cmds[ri]: rule_cmds[ri].append(ident)
                note_cost(ident, r if r.get("seconds") is not None else {"seconds": rule_secs.get(ri)})
    if not hit and _kinds.get(f) != "artifact": unmatched.append(f)
for ri in rule_order:
    if ri not in stop_excluded and ri not in rule_secs:
        truly_unknown[ri] = True
# A matched rule that states no cost makes every command it names
# unconditional -- including commands a priced rule also names. A
# reach-excluded rule contributes no commands at all (its `rule_cmds[ri]`
# stayed empty above), so it cannot make anything else mandatory.
for ri in rule_order:
    if ri not in rule_secs:
        mandatory.update(rule_cmds[ri])
# `default`/`always` commands go through the SAME reach classification as
# a rule's `run` - Codex round 4 BLOCK: they used to skip it entirely, so a
# command a matching RULE had just been excluded from Stop for could still
# reach Stop unattended through the fallback (default/always have no
# `reach` field of their own to declare, so every command here is treated
# as an undeclared rule would be). fallback_notices holds the reasons;
# `notices` itself is not defined yet at this point in the file.
fallback_notices = []
for c in cfg.get("always",[]) or []:
    if CI_MODE and not str(c).strip():
        continue
    _cls = _classify_run_reach([c]) if REACH_FILTER else None
    if _cls is not None:
        fallback_notices.append("`always` command %r %s" % (c, _cls[1]))
        continue
    if c not in cmds: cmds.append(c)
    mandatory.add(c)
if not cmds:
    _default_kept = []
    for c in cfg.get("default",[]) or []:
        if CI_MODE and not str(c).strip():
            continue
        _cls = _classify_run_reach([c]) if REACH_FILTER else None
        if _cls is not None:
            fallback_notices.append("`default` command %r %s" % (c, _cls[1]))
            continue
        _default_kept.append(c)
    cmds = _default_kept
    mandatory.update(cmds)

# --- the Stop budget ------------------------------------------------------
#
# A Stop gate that takes two minutes is a Stop gate people turn off, and
# .crew/verify.json carried its costs as PROSE in each `why` ("8s", "29s",
# "245s") which nothing could read. `seconds` is that number in a field.
#
# UNKNOWN COST IS NOT FREE. A rule with no `seconds` RUNS -- it is never
# deferred on the strength of a number nobody wrote down -- and the output
# says its cost is unstated. It is also left OUT of the budget arithmetic,
# because adding a guess would make the total a fiction; the summary says so
# rather than printing a number it cannot stand behind. Same rule this repo
# applies everywhere else: an unknown that cannot be measured stays an unknown
# and is labelled, instead of collapsing into a safe-looking value.
notices = []
deferred = []
chronic_rules = []
acute_rules = []

# Reach exclusions are decided at match time and do not depend on the
# budget arithmetic below - report them unconditionally.
# L-0733: on Stop, a rule deferred only because it declares no `reach` is
# not named on every turn. verify_record.reach_notice prints the full notice
# (the count, /crew:verify --stamp-reach, each rule's reason) once per map
# content, and the record's one summary line carries every Stop after that.
# --ci keeps a line per rule: a CI log is read once, not every turn.
_UNDECLARED_KINDS = ("reach_undeclared", "reach_wrapper", "reach_syntax")
_undeclared_now = []
for _ri in rule_order:
    if _ri in stop_excluded:
        _kind, _reason = stop_excluded[_ri]
        if STOP_MODE and _kind in _UNDECLARED_KINDS:
            _undeclared_now.append((_ri, _reason))
            continue
        notices.append("verify-gate: rules[%d] %s" % (_ri, _reason))
if _undeclared_now:
    try:
        notices.extend(_vr.reach_notice(os.getcwd(), _undeclared_now))
    except Exception:  # pylint: disable=broad-except
        # No scanner module, or it failed: one line naming the fix, never
        # silence (the deferral above still stands either way).
        notices.append("verify-gate: %d rule(s) declare no `reach` and were NOT run on Stop (%s) - "
                       "declare reach with /crew:verify --stamp-reach"
                       % (len(_undeclared_now), ", ".join("rules[%d]" % r for r, _ in _undeclared_now)))
for _fn in fallback_notices:
    notices.append("verify-gate: %s" % _fn)
# --ci: one line that counts what the per-rule notices above name, so a PR
# job's log says in one place that the green it reports is short of these.
# An exclusion does not fail the run - the rule is not broken, it is aimed
# at something a CI runner cannot reach - but it must not read as covered.
if CI_MODE and (stop_excluded or fallback_notices):
    notices.append("verify-gate --ci: %d rule(s) and %d `always`/`default` command(s) "
                   "excluded for reach and NOT run here - they run only under --all, "
                   "where they can reach their target" % (len(stop_excluded), len(fallback_notices)))
for _ri in sorted(measured_used):
    notices.append("verify-gate: rules[%d] priced from a cached measurement (%ss, measured not declared) - "
                    "add `seconds` to verify.json to make this permanent" % (_ri, int(rule_secs[_ri])))
for _ri in sorted(measured_below):
    notices.append("verify-gate: rules[%d] priced at %ss, measured on this machine, below its declared %ss"
                   % (_ri, int(rule_secs[_ri]), measured_below[_ri]))
for _ri in sorted(measured_above):
    notices.append("verify-gate: rules[%d] priced at %ss, measured on this machine, above its declared %ss "
                   "- run /crew:verify --all to re-measure"
                   % (_ri, int(rule_secs[_ri]), measured_above[_ri]))

# --- the tree-pass cache (verify_record.passes_load) ------------------------
# A command that passed on this exact tree (tree_snapshot(stable=True): HEAD,
# every ref, the deciders, and every tracked and untracked path's bytes, type
# and mode; bash took it and passes it as argv[4]) is credited by the run loop
# instead of re-run. A RULE every one of whose commands is credited costs
# nothing here, so it cannot spend the budget or be deferred: an acutely
# deferred Stop on an unchanged tree runs what it has not run yet, instead of
# the same cheap rules again. ONLY at Stop: --all means "run everything", the
# promise test_all_never_skips holds it to. Any failure here means an empty
# cache, and every command runs.
tree_snap = sys.argv[4] if len(sys.argv) > 4 else ""
tree_cached = set()
if STOP_MODE and tree_snap and _vr is not None and hasattr(_vr, "passes_load"):
    try:
        tree_cached = _vr.passes_load(".", tree_snap)
    except Exception:  # pylint: disable=broad-except
        tree_cached = set()
for _ri in rule_order:
    if (_ri in rule_secs and rule_cmds.get(_ri)
            and all(c in tree_cached for c in rule_cmds[_ri])):
        rule_secs[_ri] = 0
if tree_cached:
    _n = sum(1 for c in cmds if c in tree_cached)
    if _n:
        notices.append("verify-gate: %d command(s) passed on this exact tree in an earlier run "
                       "and are credited, not re-run (CREW_VERIFY_FRESH=1 runs them anyway)" % _n)

# Which rule SCHEDULES each command (crew 1.2.117, record 9): the run loop's
# deadline guard decides rule by rule, so a command must know the rule it
# runs as part of. Filled by the budget below; a command it did not place
# falls back to the first matched rule naming it, after the budget.
_owner = {}
if budget is not None:
    unknown = [c for c in cmds if c not in cost]
    # MANDATORY-NESS IS A PROPERTY OF THE RULE, NOT OF A COMMAND ON ITS OWN,
    # and everything below follows from that.
    #
    # 0.19.94 hoisted each mandatory COMMAND to the front of the list and
    # charged it there. Both halves of that were wrong:
    #
    #   ORDER. A rule that declares `run: ["prepare", "check"]` has stated a
    #   dependency, and hoisting `check` ran it FIRST -- measured, in both
    #   flavours. The check then fails for a reason that is not the user's:
    #   they see their check red and go debugging their own code while the
    #   gate is what reordered it. A check that reports the wrong cause is
    #   worse than no check. A command's position inside its rule is part of
    #   the rule's meaning; being mandatory changes whether it can be
    #   DEFERRED, never where it RUNS.
    #
    #   CHARGE. The hoisted command was charged its rule's cost, and then the
    #   rule was charged again for the rest of its commands. Measured: a 40s
    #   rule running [A, B] with A in `always`, under the 60s default, ran A
    #   and DEFERRED B -- 40 + 40 against a rule that costs 40 once. That is
    #   the per-command double-charge 0.19.92 removed, reintroduced from the
    #   other end. Each command is charged exactly once however many sources
    #   name it, because each RULE is charged exactly once.
    #
    # So the obligation is lifted from the command to the rule that carries
    # it: a rule is mandatory when it states no cost, or when ANY command it
    # names is unconditional. Whole-rule is forced by the two invariants
    # together -- a rule runs whole or defers whole (0.19.92), and a command
    # keeps its place inside it, so `check` cannot run without the `prepare`
    # that precedes it.
    def rule_is_mandatory(ri):
        return (ri not in rule_secs
                or any(c in mandatory for c in rule_cmds[ri]))

    priced = [ri for ri in rule_order if ri in rule_secs]
    # Mandatory rules first, in first-match order -- they are not competing
    # for the budget, so sorting them by cost would only shuffle the order
    # the map was written in. Then the deferrable ones, ascending cost with
    # first-match order breaking ties: cheapest-first fits the most RULES in,
    # and a stable sort keeps the run order reproducible across two turns.
    must = [ri for ri in priced if rule_is_mandatory(ri)]
    may = sorted((ri for ri in priced if not rule_is_mandatory(ri)),
                 key=lambda ri: (rule_secs[ri], rule_order.index(ri)))
    spent, keep, overrun = 0, [], []
    for ri in must + may:
        # Only the commands this rule would ADD. A rule every one of whose
        # commands an earlier rule already scheduled asks for no new work, so
        # it is charged nothing rather than billed for a second run of the
        # same commands. This is also what keeps each command to one charge.
        fresh = [c for c in rule_cmds[ri] if c in cost and c not in keep]
        if not fresh:
            continue
        if ri in must:
            # Charged, so the arithmetic tells the truth about the turn and
            # the remaining budget shrinks by what the mandatory work costs.
            # The cost simply cannot buy a deferral.
            if spent + rule_secs[ri] > budget:
                overrun.extend(fresh)
            keep.extend(fresh)
            spent += rule_secs[ri]
        elif spent + rule_secs[ri] <= budget:
            # WHOLE, in the rule's own `run` order. Half a rule is not a
            # cheaper rule; it is a rule nobody can say ran.
            keep.extend(fresh)
            spent += rule_secs[ri]
        else:
            for c in fresh:
                if c not in deferred: deferred.append(c)
            # CHRONIC: this one rule alone costs more than the whole Stop
            # budget, so no reordering ever lets it fit - the OLD behaviour
            # (block the sha marker forever) turned a single expensive rule
            # into every rule re-running every turn, because the marker
            # never advanced and CHANGED kept accumulating from the same old
            # base. It must not silently block the baseline; it must also
            # never silently read as verified - see verify_record.py, which
            # persists it until it actually runs clean under --all.
            # ACUTE: it would fit alone; the budget was just spent by other
            # rules this turn. This still blocks the baseline, same as
            # before this feature existed - a fluke of ordering is not the
            # same claim as "this can never fit".
            if ri not in chronic_rules and ri not in acute_rules:
                (chronic_rules if rule_secs[ri] > budget else acute_rules).append(ri)
    # A command can be deferred by one rule and kept by a later, cheaper one
    # -- keeping wins, because the command does run.
    deferred = [c for c in deferred if c not in keep]
    # Record 9's owners: the first rule, in the order the budget visited them,
    # whose every priced command was kept - the rule that scheduled it.
    for ri in must + may:
        _priced = [c for c in rule_cmds[ri] if c in cost]
        if _priced and all(c in keep for c in _priced):
            for c in _priced:
                _owner.setdefault(c, ri)
    # Unknown-cost commands run FIRST, so a map with no `seconds` anywhere
    # behaves exactly as it did before this feature existed.
    cmds = unknown + keep
    for c in unknown:
        notices.append("verify-gate: " + _identity_text(c) + " has no `seconds` in verify.json - cost UNSTATED, ran anyway")
    for c in overrun:
        notices.append("verify-gate: " + _identity_text(c) + " belongs to an unconditional rule (`always`, or no `seconds`) - it RAN past the budget; the cost is charged but cannot defer it")
    for c in deferred:
        notices.append("deferred to /crew:verify: " + _identity_text(c) + " (" + str(int(cost[c])) + "s)")
    for _ri in chronic_rules:
        notices.append("verify-gate: rules[%d] is permanently over budget (%ss > %ss stop budget) - "
                        "deferred to CI every Stop: NOT VERIFIED on this tree until the verify-gate CI check "
                        "(verify-gate.sh --all on the runner) passes it, and /crew:done refuses until that "
                        "receipt is VERIFIED or /crew:verify --all runs it clean here; the baseline still "
                        "advances past it." % (_ri, int(rule_secs[_ri]), int(budget)))
    if deferred:
        notices.append(
            "verify-gate: stop budget " + str(int(budget)) + "s; ran " + str(int(spent))
            + "s of stated cost"
            + (" plus " + str(len(unknown)) + " of unstated cost" if unknown else "")
            + ", deferred " + str(len(deferred))
            + ". The deferred ones were NOT checked - run /crew:verify.")
# --- declared coverage (L-0572), --all only --------------------------------
# A rule declaring `"coveredBy": "<id>"` may be credited instead of re-run
# when the rule carrying that `id` ran and passed earlier in this same run.
# verify_record.cover_plan decides only WHICH commands may be credited and
# moves them to the end; the run loop below decides whether each IS, from
# the superset's exit codes. Stop mode never reaches this: its budget order
# is its own contract, and the full-suite superset is chronic there anyway.
# No verify_record, or any failure here, means no plan and every rule runs.
cover_guards = [None] * len(cmds)
if budget is None and _vr is not None and hasattr(_vr, "cover_plan"):
    try:
        _ccmds, _cguards, _cnotes = _vr.cover_plan(
            cfg.get("rules", []) or [], rule_order, rule_cmds, cmds,
            [c for c in (cfg.get("always", []) or []) if isinstance(c, str)])
        cmds, cover_guards = _ccmds, _cguards
        notices.extend(_cnotes)
    except Exception as _cexc:  # pylint: disable=broad-except
        notices.append("verify-gate: declared coverage NOT applied (%s: %s) - every rule runs"
                       % (type(_cexc).__name__, _cexc))
# Record 7, aligned one-to-one with record 1: `<superset rule indices>;<positions>`
# for a command that may be credited, empty for every other.
cover_record = "\x1e".join(
    "" if not g else ",".join(str(r) for r in g["rules"]) + ";" + ",".join(str(p) for p in g["pos"])
    for g in cover_guards)
# Two records down one channel. The RECORD separator is \x1d (ASCII group
# separator) and the FIELD separator inside each record is \x1e; neither can
# appear in a command, because reject_unrepresentable above refused the map
# outright if one did. It used to be a bare newline, which a command
# containing one silently moved.
# Record 4 is now the ACUTE-deferred RULE count (budget contention this
# turn) rather than the deferred COMMAND count. A CHRONIC (permanently over
# budget) or reach-excluded rule is deliberately NOT counted here - see
# verify_record.py for why the baseline may advance past one of those while
# it still stays reported, forever, instead of collapsing into "verified".
acute_count = len(acute_rules)
# Record 5: the largest STATED cost among the commands actually selected.
# The lock uses it to size how long this run may legitimately go quiet
# for; 0 means nothing selected declared a cost. See lock_window below.
max_cost = max([cost[c] for c in cmds if c in cost] or [0])
# Record 6: JSON, everything the caller needs to persist per-rule status
# (via verify_record.py), pin env per rule, and cache a fresh measurement
# for a rule that ran with no declared or cached cost. Kept separate from
# records 1-5, which predate this feature, rather than folded into them.
matched_rules = []
for _ri in rule_order:
    if _ri in stop_excluded:
        _kind, _reason = stop_excluded[_ri]
    elif _ri in chronic_rules:
        _kind = "chronic"
        _reason = ("permanently over budget (%ss > %ss) - deferred to CI (the verify-gate check); "
                   "/crew:done needs its VERIFIED receipt, or run /crew:verify --all"
                   % (int(rule_secs.get(_ri, 0)), int(budget) if budget is not None else 0))
    else:
        _kind, _reason = "normal", ""
    # rule_cmds[_ri] stays empty for a reach-excluded rule (it never runs),
    # so fall back to the rule's own `run` list straight from the map for
    # the label text. Either way, strip a possible \x1c+env suffix - the
    # label is for a human, not a lookup key.
    _first_cmd = _identity_text((rule_cmds.get(_ri) or (cfg["rules"][_ri].get("run") or [""]))[0])
    matched_rules.append({
        "key": _rule_keys.get(_ri, str(_ri)),
        "ri": _ri,
        "label": "rules[%d]: %s" % (_ri, _first_cmd[:80]),
        "kind": _kind,
        "reason": _reason,
        # IDENTITIES (text+env), not bare text - see _identity above. Kept
        # exactly as `cmds` carries them so cmd_log (built from the same
        # identities in the run loop) matches these one-to-one; a rule
        # sharing its command TEXT but not its ENV with another rule must
        # not be classified from the other rule's outcome.
        "cmds": rule_cmds.get(_ri, []),
        "unknown": bool(truly_unknown.get(_ri)),
    })
_extras = {"matched_rules": matched_rules, "budget": budget, "verify_sha": _verify_sha}
# Quiet Stop (L-0796): reach-excluded `always`/`default` commands are
# NOT VERIFIED items too, and the repeat check hashes the IDENTITIES of what
# was not run (rule keys by kind, fallback commands, deferred and reach
# notice lines), not just their counts.
import hashlib as _nvh
_extras["fallback_excluded"] = len(fallback_notices)
_nv_ids = (sorted(m["key"] + "|" + m["kind"] for m in matched_rules if m["kind"] != "normal")
           + sorted(fallback_notices)
           + sorted(n for n in notices if n.startswith("deferred to /crew:verify: ")
                    or " is permanently over budget" in n or " declared reach: " in n
                    or " requires a clean working tree" in n))
_extras["nv_digest"] = _nvh.sha256("\n".join(_nv_ids).encode("utf-8", "replace")).hexdigest()
# --ci only: how many rules and fallback commands the reach filter took out
# (the pass line says whether any did), and, when nothing is left to run,
# why - the caller exits 2 on an empty command list and names this reason.
if CI_MODE:
    _n_excl = sum(1 for _ri in rule_order if _ri in stop_excluded)
    _extras["ci_excluded"] = _n_excl + len(fallback_notices)
    if cmds:
        _extras["ci_nothing"] = ""
    elif rule_order and _n_excl == len(rule_order):
        _extras["ci_nothing"] = "%d rule(s) matched, all excluded for reach" % _n_excl
    elif rule_order:
        _extras["ci_nothing"] = ("%d rule(s) matched (%d excluded for reach) and none named a command"
                                 % (len(rule_order), _n_excl))
    else:
        _extras["ci_nothing"] = "no rule matched any tracked file, and `always`/`default` added nothing"
    if not cmds and fallback_notices:
        _extras["ci_nothing"] += " (%d `always`/`default` command(s) excluded for reach)" % len(fallback_notices)
extras = json.dumps(_extras)
# Record 9 (crew 1.2.117), aligned with record 1: `<rule index>:<price>` for
# each command - the rule it runs as part of, and that rule's price in whole
# seconds as the budget charged it. Either half is empty when unknown (an
# `always`/`default` command has no rule; a rule with no `seconds` and no
# cached measurement has no price), and the run loop treats empty as unknown,
# never as zero.
import math as _m9
def _owner_spec(c):
    ri = _owner.get(c)
    if ri is None:
        ri = next((r for r in rule_order if c in rule_cmds.get(r, [])), None)
    if ri is None:
        return ":"
    price = rule_secs.get(ri)
    return "%d:%s" % (ri, "" if price is None else str(int(_m9.ceil(price))))
owner_record = "\x1e".join(_owner_spec(c) for c in cmds)
sys.stdout.write("\x1e".join(cmds) + "\x1d" + "\x1e".join(unmatched) + "\x1d" + "\x1e".join(notices)
                 + "\x1d" + str(acute_count)
                 + "\x1d" + str(int(max_cost))
                 + "\x1d" + extras
                 + "\x1d" + cover_record
                 + "\x1d" + "\x1e".join("1" if c in tree_cached else "" for c in cmds)
                 + "\x1d" + owner_record + "\n")
