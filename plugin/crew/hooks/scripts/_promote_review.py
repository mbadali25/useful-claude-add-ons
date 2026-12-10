"""promote-gate's review evidence (L-0703): is the sha being deployed covered
by an accepted review?

    _promote_review.py <tree> <full sha> <deadline> <environment>...

`<deadline>` is the gate's own deadline as a Unix time in seconds, so the
time this interpreter takes to start counts against it too.

Run by BOTH promote-gate.sh and promote-gate.ps1 from the project dir, so
the two flavours cannot decide this differently.

WHICH MAP (L-0768). The policy is the map COMMITTED IN THE SHA BEING DEPLOYED:
`git -C <tree> ls-tree --full-tree <sha> -- .crew/verify.json`, then that
blob (`policy_map_text`). The sha is the tree's HEAD (T-0505), so this is
exactly what a deploy from a checkout of that sha reads: a worktree can do
nothing a checkout of the same sha could not, and a waiver committed on the
branch being deployed is seen. Read from the project dir instead, a
worktree deploy was judged by the main checkout's map - its waiver admitted
a branch that required review, and the branch's own waiver was never read.
Only when the sha carries no map at all (an old sha, a repo whose map is
ignored) is the project dir's map the policy, read as before: the working
file held to the project dir's HEAD (`project_map_text`). That fallback is
why this still runs with the project dir as cwd: a worktree's untracked or
ignored copy is never read. A listing that fails is could-not-tell, never
"no map". Every read of the sha's map passes `--no-replace-objects`: a
`refs/replace/` entry would otherwise swap the map's bytes (or the commit's
tree) with nothing committed and the sha and tree hashes unchanged.
promote-gate.sh's VERDICT step imports `policy_map_text`, and
promote-gate.ps1 makes the same two git calls (`ls-tree --full-tree`, then
`cat-file blob`), so requires / rollback / requireHuman come from the same
map as requireReview. stdout carries only the unmet preconditions, joined by U+001E
(the gates' separator), and is empty when every environment is satisfied.
Exit 0 means "decided". Any other status is could-not-tell, and both gates
block on it ("the pre-deploy check could not be evaluated"); a traceback is a
non-zero status too, so a crash never reads as a pass.

WHICH ENVIRONMENTS. Every gated environment requires review evidence unless
its map entry says `"requireReview": false` AND gives a non-empty
`reviewReason` string - the `rollback: "none"` + `rollbackReason` pattern - AND
a `reviewWaiverSha` equal to the train base of the promotion (SRL-3312, owner
decision 2026-11-08). The train base is `train_base_sha()`: the merge-base of
the promoted sha with the base branch, or, when the promoted sha is itself on
the base branch, its first parent (a commit cannot name its own sha, and the
waiver is committed with the change). A missing, non-string or different
`reviewWaiverSha`, or a train base that could not be told, leaves review
required. KNOWN WEAKNESS: the waiver covers the train built on that base, so a
later commit on the same base inherits it. A
`requireReview` that is anything but true or false is refused, never read as
either. `requireHuman` does not waive it: the human's yes is a deploy
go/no-go, not a code review, and the approval marker is a file the session
can create itself.

WHAT COVERS THE SHA. A review ledger under `<git-common-dir>/crew/review/`,
read only through `review_ledger.status` and `review_ledger.check_receipt`,
for which ALL of these hold:
  1. its state is ACCEPTED and its receipt is for its latest round;
  2. that round's reviewed head H is a full sha whose TREE is the deploying
     commit's tree (`H^{tree} == D^{tree}`; D == H is the common case). An
     ancestor relation, or the delta gate's keep alone, would admit tracked
     bytes nobody was shown;
  3. `review_ledger.check_receipt`, run in the tree being deployed, says the
     receipt stands - the definition `/crew:done` uses: `receipt_stands`,
     check E, and the bundle rebuilt from the receipt's base equal to the
     accepted one (a review of a dirty tree cannot be rebuilt, so it fails);
  4. the ledger's bytes did not change while 3 ran.
What that does NOT prove - paths the bundle left out as identical to merged
main or excluded by check E, ignored build output, and who wrote the ledger
(local JSON, protected only by scope_guard's textual refusal) - is stated in
promote.md and the README.

EXTERNAL REVIEW (opt-in, development only by default). When no ledger
covers the sha, an environment entry may name the repository's OWN merge gate
as the evidence instead:

    "externalReview": {"command": ["php", "scripts/qa/verdict.php", "gate",
                                   "--pr", "{pr}", "--sha", "{sha}"],
                       "match": "tree", "expect": "GATE CLEAN:",
                       "timeoutSeconds": 8}

`external_spec` reads it and refuses a malformed one (a problem, never
ignored). It is honoured only for an environment named `development` or
`dev` (case folded) unless the entry ALSO sets
`"externalReviewOutsideDevelopment": true` - so `production`, `prod` and every
other name are refused by default. `external_candidates` lists the reviewed
heads it may ask about: with `match: "sha"` only the deployed sha; with
`match: "tree"` the deployed sha plus each of its parents whose TREE equals
the deployed sha's tree (a merge commit of an up-to-date PR head). `{pr}` is
the number in the deployed commit's subject when that subject is exactly
GitHub's `Merge pull request #N from <branch>`, and only for its second
parent; a command that uses `{pr}` is not run for a candidate with no number.
`run_external` runs the argv as a list (never a shell string; a `.bat`/`.cmd`
on Windows is refused), in the deploying tree, in its own process group,
bounded by `timeoutSeconds` AND what is left of the gate's deadline. Cover is
exit 0 with UTF-8 stdout and, when `expect` is set, a stdout line starting
with it. Anything else - non-zero, timeout, killed, command not found,
undecodable output, no `expect` line, no candidate - is no cover, and review
stays required.

VARIANTS. An optional `variants` list (at most 4) of extra argv SUFFIXES is
tried, in order, for a candidate only after the command itself did not cover
it, e.g. `[["--followups-accepted", "{followups_url}"], ["--single-pass"]]`;
the first try that covers ends the search. `{followups_url}` is resolved by
an optional `followupsComment` {prefix, authors, repo?}: `gh api --hostname
github.com --paginate repos/<owner>/<repo>/issues/<pr>/comments` (argv, own
process group, bounded like a gate run), keeping only comments whose author
login is in `authors` (case folded) and whose body STARTS with `prefix`; the
newest by created_at wins and its `html_url` (which must be that PR's
`#issuecomment-N` URL) is the value. `repo` defaults to the deploying tree's
github.com `origin`. A try that uses `{followups_url}` is skipped - never run
with a hole in it - when there is no PR number, no qualifying comment, or gh
fails, times out, or answers something unreadable. Every try is bounded by
`timeoutSeconds` and what is left of the gate's deadline; when too little is
left, the search stops and that is no cover. The author allowlist is the one
check here the repository's gate may not make itself; it proves which account
GitHub says posted the comment, not who typed it. A comment whose `updated_at`
differs from its `created_at` (or lacks either) is ignored: a collaborator
with write access can edit another author's comment, so an edited acceptance
no longer counts - post a fresh one. What this does NOT prove: who wrote the gate's inputs (verdict
files, local, out of scope as for the ledger), or anything the repository's
gate itself does not check.

BOUNDED. The search runs in a CHILD process in its own process group (it
rebuilds a bundle, and a git call inside review_patch may wait 30s). The
parent waits only until the gate's deadline (and never more than
`BUDGET_SECONDS`), then kills the whole group and reports could-not-tell.
`CREW_PROMOTE_REVIEW_BUDGET` may only SHORTEN that (tests use it to prove
the kill); it can never lengthen it. Less than `MIN_SECONDS`
left is could-not-tell without starting the search.
"""
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import crew_common  # noqa: E402  pylint: disable=wrong-import-position

BUDGET_SECONDS = 12.0
MIN_SECONDS = 1.0
BUDGET_ENV = "CREW_PROMOTE_REVIEW_BUDGET"
SEP = "\x1e"
GIT_SECONDS = 10
# Killing and reaping a search that ran out of time; the gate's 16s deadline
# leaves 4s of the 20s hook timeout for this and the hook's own exit.
REAP_SECONDS = 2.0
_FULL_SHA = re.compile(r"[0-9a-f]{40}")


class CouldNotTell(Exception):
    """The helper could not decide; the gate blocks."""


def fold(text):
    """The gates' key folding: per-character simple upper case (the
    matcher's `fold` in promote-gate.sh)."""
    return "".join(c.upper() if len(c.upper()) == 1 else c for c in text)


def no_case_twins(pairs):
    """Keys folded; a key repeated, or two differing only by case, refuses
    the map, as both gates refuse it."""
    seen = set()
    for key, _ in pairs:
        if fold(key) in seen:
            raise ValueError(f"duplicate or case-differing key `{key}`")
        seen.add(fold(key))
    return {fold(k): v for k, v in pairs}


def train_base_sha(tree, sha, deadline):
    """The full sha of the train base for the promoted `sha`, or None.

    merge-base of `sha` with the base branch (scope_base.base_branch); when
    that is `sha` itself (the promotion is on the base branch) its first
    parent. None - never a guess - when git cannot answer, there is no base
    branch, or there is no parent; the caller then keeps review required."""
    import scope_base  # noqa: E402  pylint: disable=import-outside-toplevel
    real_git_out = scope_base.crew_common.git_out

    def bounded_git_out(root, *args):
        _left(deadline)  # past the deadline: CouldNotTell, so no further probe runs
        return real_git_out(root, *args)

    try:
        _left(deadline)
        scope_base.crew_common.git_out = bounded_git_out
        try:
            ref, problem = scope_base.base_branch(tree)
        finally:
            scope_base.crew_common.git_out = real_git_out
        if problem or not ref:
            return None
        git = crew_common.require_tool("git")

        def ask(*args):
            done = subprocess.run([git, "-C", tree, *args], capture_output=True, text=True,
                                  check=False, timeout=_left(deadline),
                                  stdin=subprocess.DEVNULL)
            out = done.stdout.strip().lower()
            return out if done.returncode == 0 and _FULL_SHA.fullmatch(out) else None
        base = ask("merge-base", sha, ref)
        if base == sha:
            base = ask("rev-parse", "--verify", "--end-of-options", f"{sha}^1^{{commit}}")
        return base
    except (OSError, subprocess.SubprocessError, CouldNotTell):
        return None


def requirement(env, cfg, train_base=None):
    """(needs review, problem or None) for one environment's map entry.

    `requireReview: false` waives review only when the entry's
    `reviewWaiverSha` equals `train_base` (SRL-3312); a missing, non-string or
    different value, or an unknown `train_base`, leaves review required."""
    if "REQUIREREVIEW" not in cfg:
        return True, None
    value = cfg["REQUIREREVIEW"]
    if value is True:
        return True, None
    if value is False:
        reason = cfg.get("REVIEWREASON")
        if isinstance(reason, str) and reason.strip():
            waiver = cfg.get("REVIEWWAIVERSHA")
            if (train_base is not None and isinstance(waiver, str)
                    and waiver.strip().lower() == train_base):
                return False, None
            return True, None
        return False, (f"'{env}' sets requireReview: false but has no reviewReason string. "
                       f"State why {env} may take a deploy nobody reviewed. Fix: add a "
                       "non-empty reviewReason string next to requireReview in "
                       ".crew/verify.json.")
    return False, (f"'{env}' has requireReview: {json.dumps(value)}, which is not true or "
                   "false. Fix: set it to true, or to false plus a reviewReason string.")


def budget(deadline):
    """The seconds the search may take: what is left until the gate's
    deadline, capped, and only ever shortened by the environment variable."""
    try:
        left = float(deadline) - time.time()
    except ValueError as exc:
        raise CouldNotTell(f"deadline {deadline!r} is not a number") from exc
    cap = BUDGET_SECONDS
    raw = os.environ.get(BUDGET_ENV)
    if raw:
        try:
            cap = min(cap, max(0.5, float(raw)))
        except ValueError:
            pass
    return min(left, cap)


# --------------------------------------------------------------------------
# the search (child process)

def _git(tree, args, data=None):
    done = subprocess.run([crew_common.require_tool("git"), "-C", tree] + args, input=data,
                          capture_output=True, text=True, check=False, timeout=GIT_SECONDS,
                          stdin=None if data is not None else subprocess.DEVNULL)
    return done.returncode, done.stdout


def _digest(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def _accepted(tree, ledger_dir, names):
    """([(ticket, reviewed head, ledger path, digest)], [unreadable ticket])
    for every ledger whose state is ACCEPTED with its receipt on its latest
    round and a full-sha head. The digest is taken BEFORE the ledger is read,
    and compared again after check_receipt (find_cover), so a ledger replaced
    at any point in between cannot lend one receipt's head to another's
    check (L-0703 review r2)."""
    import review_ledger  # pylint: disable=import-outside-toplevel
    found, unreadable = [], []
    for name in names:
        if not name.endswith(".json"):
            continue
        ticket = name[:-len(".json")]
        digest = _digest(os.path.join(ledger_dir, name))
        try:
            review_ledger.check_ticket(ticket)
            st = review_ledger.status(tree, ticket)
        except review_ledger.LedgerError:
            continue
        if digest is None or st.get("state") == review_ledger.UNKNOWN:
            unreadable.append(ticket)
            continue
        receipt, rounds = st.get("receipt"), st.get("rounds")
        if st.get("state") != review_ledger.ACCEPTED or not isinstance(receipt, dict):
            continue
        if not isinstance(rounds, list) or not rounds or not isinstance(rounds[-1], dict):
            continue
        head = rounds[-1].get("head")
        if rounds[-1].get("round") != receipt.get("round") or not isinstance(head, str) \
                or not _FULL_SHA.fullmatch(head):
            continue
        found.append((ticket, head, os.path.join(ledger_dir, name), digest))
    return found, unreadable


def find_cover(tree, sha):
    """(covered, detail): the receipt that covers `sha`, or why none does."""
    import review_ledger  # pylint: disable=import-outside-toplevel
    code, out = _git(tree, ["rev-parse", "--verify", "-q", sha + "^{tree}"])
    want = out.strip()
    if code != 0 or not want:
        return False, f"could not tell: the tree of {sha} could not be read"
    try:
        ledger_dir = os.path.dirname(review_ledger.ledger_path(tree, "probe"))
    except review_ledger.LedgerError as exc:
        return False, f"could not tell: {exc}"
    try:
        names = sorted(os.listdir(ledger_dir))
    except FileNotFoundError:
        return False, "this repository has no review ledger at all"
    except OSError as exc:
        return False, f"could not tell: the review ledgers could not be listed ({exc})"
    accepted, unreadable = _accepted(tree, ledger_dir, names)
    # An unreadable ledger is could-not-tell, never "holds no receipt"; it
    # still cannot cover, so it only changes what the refusal says.
    unknown = (f"could not tell: {len(unreadable)} ledger(s) could not be read "
               f"({', '.join(unreadable[:5])}); " if unreadable else "")
    if not accepted:
        return False, unknown + "no readable ticket's review ledger holds an accepted receipt"
    code, out = _git(tree, ["cat-file", "--batch-check=%(objectname) %(objecttype)"],
                     data="".join(f"{head}^{{tree}}\n" for _, head, _, _ in accepted))
    lines = out.splitlines()
    if code != 0 or len(lines) != len(accepted):
        return False, "could not tell: the reviewed heads' trees could not be read"
    candidates = [entry for entry, line in zip(accepted, lines)
                  if line == f"{want} tree"]
    if not candidates:
        return False, unknown + ("no accepted review was of a tree identical to this sha's "
                                 "tree, so these bytes were never shown to a reviewer as they are")
    candidates.sort(key=lambda entry: os.path.getmtime(entry[2]), reverse=True)
    reasons = []
    for ticket, head, path, before in candidates:
        try:
            ok, why = review_ledger.check_receipt(tree, ticket)
        except (review_ledger.LedgerError, RuntimeError, OSError, ValueError) as exc:
            ok, why = False, f"could not be checked: {exc}"
        if ok and before is not None and before == _digest(path):
            return True, f"{ticket}: {why} (reviewed head {head[:12]})"
        reasons.append(f"{ticket}: {why}" if not ok else f"{ticket}: its ledger changed while read")
    return False, unknown + "the accepted reviews of this tree do not stand - " + "; ".join(reasons)


def child_main(tree, sha):
    covered, detail = find_cover(tree, sha)
    sys.stdout.write(json.dumps({"covered": covered, "detail": detail}))
    return 0


# --------------------------------------------------------------------------
# the bounded wait (parent process)

def _left(deadline):
    """Seconds left until `deadline` (a Unix time) for one bounded call;
    none left is could-not-tell."""
    try:
        left = float(deadline) - time.time()
    except ValueError as exc:
        raise CouldNotTell(f"deadline {deadline!r} is not a number") from exc
    if left < MIN_SECONDS / 2:
        raise CouldNotTell("the gate's deadline passed before the review check could finish")
    return min(left, GIT_SECONDS)


def _kill_group(proc, until):
    """Kill the child and everything it started, by `until` (a monotonic time)."""
    if os.name == "nt":
        # PATH first, then the system copy: a PATH without System32 must not
        # leave the search's descendants running.
        taskkill = crew_common.resolve_tool("taskkill") or next(
            (p for p in (os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                                      "taskkill.exe"),) if os.path.isfile(p)), None)
        if taskkill:
            try:
                # Half of what is left, so the reap below keeps the rest.
                subprocess.run([taskkill, "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                               check=False, stdin=subprocess.DEVNULL,
                               timeout=max((until - time.monotonic()) / 2, 0.1))
            except (OSError, subprocess.SubprocessError):
                pass  # the child is still killed below; the deploy is refused either way
        proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()


def _stop(proc):
    """Kill the search's group and reap it, the two together inside
    REAP_SECONDS. The gate's deadline is 16s of the 20s hook timeout, and
    this is what spends the difference: on Windows a flat 5s `taskkill` and
    then a 2s reap returned the refusal after the hook had timed out, which is
    not a block (L-0703 Codex r3)."""
    until = time.monotonic() + REAP_SECONDS
    _kill_group(proc, until)
    try:
        proc.communicate(timeout=max(until - time.monotonic(), 0.1))
    except subprocess.TimeoutExpired:
        pass


def search(tree, sha, seconds):
    """(covered, detail), bounded by `seconds` of wall clock."""
    if seconds < MIN_SECONDS:
        return False, (f"could not tell: only {max(seconds, 0):.1f}s of the gate's deadline "
                       "was left to look for a receipt")
    kwargs = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
              else {"start_new_session": True})
    proc = subprocess.Popen(  # pylint: disable=consider-using-with
        [sys.executable, os.path.abspath(__file__), "--cover", tree, sha],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
    try:
        out, err = proc.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        _stop(proc)
        return False, (f"could not tell: the receipt check did not finish inside {seconds:.1f}s "
                       "and was stopped")
    try:
        answer = json.loads(out.decode("utf-8", errors="replace"))
        if proc.returncode != 0:
            raise ValueError(f"exit {proc.returncode}")
        return answer["covered"] is True, str(answer["detail"])
    except (ValueError, KeyError, TypeError):
        tail = err.decode("utf-8", errors="replace").strip().splitlines()[-1:] or ["no output"]
        return False, (f"could not tell: the receipt check failed (exit {proc.returncode}: "
                       f"{tail[0]})")


# --------------------------------------------------------------------------
# externalReview: the repository's own merge gate as review evidence (opt-in)

EXTERNAL_KEYS = ("COMMAND", "MATCH", "EXPECT", "TIMEOUTSECONDS", "VARIANTS", "FOLLOWUPSCOMMENT")
FOLLOWUPS_KEYS = ("PREFIX", "AUTHORS", "REPO")
EXTERNAL_DEFAULT_SECONDS = 8.0
EXTERNAL_MAX_SECONDS = 60.0
EXTERNAL_MAX_VARIANTS = 4
OUTSIDE_DEV_KEY = "EXTERNALREVIEWOUTSIDEDEVELOPMENT"
_DEV_NAMES = ("DEVELOPMENT", "DEV")
_PLACEHOLDER = re.compile(r"\{([A-Za-z_]+)\}")
_PLACEHOLDERS = ("sha", "deployed", "pr", "followups_url")
_FOLLOWUPS = "{followups_url}"
_GITHUB_MERGE = re.compile(r"Merge pull request #([1-9][0-9]{0,8}) from \S+")
_GH_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_GH_REPO = re.compile(r"([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})")
_GH_REMOTE = re.compile(r"(?:https://(?:[^@/\s]+@)?github\.com/|git@github\.com:|"
                        r"ssh://git@github\.com/)([A-Za-z0-9][A-Za-z0-9-]{0,38})/"
                        r"([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?")


def _argv_problem(argv, what):
    """Why the argv list `argv` (the command, or one variant suffix) is not
    usable, or None."""
    if (not isinstance(argv, list) or not argv
            or not all(isinstance(a, str) and a and "\x00" not in a for a in argv)):
        return f"{what} must be a non-empty list of non-empty strings (an argv)."
    for arg in argv:
        for name in _PLACEHOLDER.findall(arg):
            if name not in _PLACEHOLDERS:
                return (f"placeholder {{{name}}} in {what} is not one of "
                        f"{', '.join('{' + p + '}' for p in _PLACEHOLDERS)}.")
    return None


def _followups_spec(raw):
    """(spec or None, problem or None) for `externalReview.followupsComment`."""
    if not isinstance(raw, dict):
        return None, "followupsComment must be an object with prefix and authors."
    unknown = [k for k in raw if k not in FOLLOWUPS_KEYS]
    if unknown:
        return None, f"followupsComment has unknown key(s) {', '.join(sorted(unknown))}."
    prefix = raw.get("PREFIX")
    if not isinstance(prefix, str) or not prefix.strip() or "\n" in prefix or "\r" in prefix:
        return None, "followupsComment.prefix must be a non-empty one-line string."
    authors = raw.get("AUTHORS")
    if (not isinstance(authors, list) or not authors
            or not all(isinstance(a, str) and _GH_LOGIN.fullmatch(a) for a in authors)):
        return None, "followupsComment.authors must be a non-empty list of GitHub logins."
    repo = raw.get("REPO")
    if repo is not None and (not isinstance(repo, str) or not _GH_REPO.fullmatch(repo)):
        return None, 'followupsComment.repo must be "owner/name".'
    return {"prefix": prefix, "authors": sorted({a.lower() for a in authors}), "repo": repo}, None


def external_spec(env, cfg):
    """(spec or None, problem or None) for one environment's `externalReview`.

    None, None: the key is absent (behaviour unchanged). A malformed value is
    a problem that blocks the environment, never read as absent. A
    well-formed value on an environment it is not honoured for comes back
    as a spec carrying `refused`, so the refusal can say why."""
    if "EXTERNALREVIEW" not in cfg:
        if OUTSIDE_DEV_KEY in cfg:
            return None, (f"'{env}' sets externalReviewOutsideDevelopment without externalReview. "
                          "Fix: remove it, or add the externalReview it is meant to allow.")
        return None, None
    raw = cfg["EXTERNALREVIEW"]
    bad = f"'{env}' has an externalReview that is not usable: "
    if not isinstance(raw, dict):
        return None, bad + "it must be an object with command and match."
    unknown = [k for k in raw if k not in EXTERNAL_KEYS]
    if unknown:
        return None, bad + f"unknown key(s) {', '.join(sorted(unknown))}."
    command = raw.get("COMMAND")
    problem = _argv_problem(command, "command")
    if problem:
        return None, bad + problem
    if _PLACEHOLDER.search(command[0]):
        return None, bad + "the program (command[0]) may not be a placeholder."
    variants = raw.get("VARIANTS", [])
    if not isinstance(variants, list) or len(variants) > EXTERNAL_MAX_VARIANTS:
        return None, bad + (f"variants must be a list of at most {EXTERNAL_MAX_VARIANTS} argv "
                            "suffixes.")
    for index, variant in enumerate(variants, start=1):
        problem = _argv_problem(variant, f"variant {index}")
        if problem:
            return None, bad + problem
    followups = None
    uses_followups = any(_FOLLOWUPS in a for argv in [command] + variants for a in argv)
    if "FOLLOWUPSCOMMENT" in raw:
        followups, problem = _followups_spec(raw["FOLLOWUPSCOMMENT"])
        if problem:
            return None, bad + problem
        if not uses_followups:
            return None, bad + ("followupsComment is set but no command or variant uses "
                                f"{_FOLLOWUPS}.")
    elif uses_followups:
        return None, bad + f"{_FOLLOWUPS} is used but followupsComment is not set."
    match = raw.get("MATCH")
    if match not in ("tree", "sha"):
        return None, bad + 'match must be "tree" or "sha".'
    expect = raw.get("EXPECT")
    if expect is not None and (not isinstance(expect, str) or not expect.strip()
                               or "\n" in expect or "\r" in expect):
        return None, bad + "expect must be a non-empty one-line string."
    seconds = raw.get("TIMEOUTSECONDS", EXTERNAL_DEFAULT_SECONDS)
    if (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
            or not 0 < seconds <= EXTERNAL_MAX_SECONDS):
        return None, bad + f"timeoutSeconds must be a number above 0 and at most " \
                           f"{EXTERNAL_MAX_SECONDS:g}."
    outside = cfg.get(OUTSIDE_DEV_KEY, False)
    if not isinstance(outside, bool):
        return None, (f"'{env}' has externalReviewOutsideDevelopment: {json.dumps(outside)}, "
                      "which is not true or false.")
    spec = {"command": list(command), "variants": [list(v) for v in variants],
            "followups": followups, "match": match, "expect": expect,
            "seconds": float(seconds), "refused": None}
    if fold(env) not in _DEV_NAMES and outside is not True:
        spec["refused"] = (f"externalReview is honoured only for an environment named development "
                           f"or dev, and '{env}' does not set externalReviewOutsideDevelopment: "
                           "true")
    return spec, None


def _git_bounded(tree, args, deadline):
    """(exit code, stdout) of one git call bounded by the gate's deadline;
    could-not-tell raises."""
    try:
        done = subprocess.run([crew_common.require_tool("git"), "--no-replace-objects", "-C", tree]
                              + args, capture_output=True, text=True, check=False,
                              timeout=_left(deadline), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CouldNotTell(f"git could not be run: {exc}") from exc
    return done.returncode, done.stdout


def external_candidates(tree, sha, match, deadline):
    """[(reviewed head, pr number or None)] the external gate may be asked
    about for deploying `sha`: `sha` itself, and with match "tree" each parent
    whose tree is `sha`'s tree. Could-not-tell raises."""
    code, out = _git_bounded(tree, ["rev-list", "--parents", "-n", "1", sha, "--"], deadline)
    shas = out.strip().lower().split()
    if code != 0 or not shas or shas[0] != sha or not all(_FULL_SHA.fullmatch(s) for s in shas):
        raise CouldNotTell(f"the parents of {sha} could not be read")
    candidates = [(sha, None)]
    parents = shas[1:]
    if match != "tree" or not parents:
        return candidates
    try:
        done = subprocess.run(
            [crew_common.require_tool("git"), "--no-replace-objects", "-C", tree, "cat-file",
             "--batch-check=%(objectname) %(objecttype)"],
            input="".join(f"{s}^{{tree}}\n" for s in shas), capture_output=True, text=True,
            check=False, timeout=_left(deadline))
    except (OSError, subprocess.SubprocessError) as exc:
        raise CouldNotTell(f"the trees of {sha} and its parents could not be read: {exc}") from exc
    lines = done.stdout.split("\n")[:len(shas)]
    if done.returncode != 0 or len(lines) != len(shas) or not all(
            line.endswith(" tree") for line in lines):
        raise CouldNotTell(f"the trees of {sha} and its parents could not be read")
    want = lines[0]
    code, subject = _git_bounded(tree, ["log", "-1", "--format=%s", sha, "--"], deadline)
    if code != 0:
        raise CouldNotTell(f"the subject of {sha} could not be read")
    found = _GITHUB_MERGE.fullmatch(subject.strip("\r\n"))
    pr = found.group(1) if found and len(parents) == 2 else None
    for index, (parent, line) in enumerate(zip(parents, lines[1:]), start=1):
        if line == want:
            candidates.append((parent, pr if index == 2 else None))
    return candidates


def _argv(command, head, deployed, pr, followups_url=None):
    """The argv with placeholders filled, or None when it needs `{pr}` or
    `{followups_url}` and there is none."""
    values = {"sha": head, "deployed": deployed, "pr": pr, "followups_url": followups_url}
    if pr is None and any("{pr}" in a for a in command):
        return None
    if followups_url is None and any(_FOLLOWUPS in a for a in command):
        return None
    return [_PLACEHOLDER.sub(lambda m: values[m.group(1)], a) for a in command]


def _resolve_program(tree, program):
    """(path, None) of the program to run, or (None, why not)."""
    if os.path.dirname(program):
        resolved = program if os.path.isabs(program) else os.path.join(tree, program)
        resolved = resolved if os.path.isfile(resolved) else None
    else:
        resolved = crew_common.resolve_tool(program)
    if resolved is None:
        return None, f"{program!r} was not found"
    if os.name == "nt" and resolved.lower().endswith((".bat", ".cmd")):
        return None, (f"{program!r} resolves to a batch file ({resolved}), which Windows runs "
                      "through cmd.exe; name the real executable")
    return resolved, None


def _run_group(argv, cwd, seconds, env=None):
    """(exit code, stdout bytes) of `argv` run in its own process group, or
    (None, None) when it did not finish inside `seconds` and was stopped.
    OSError when it could not be started."""
    kwargs = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
              else {"start_new_session": True})
    proc = subprocess.Popen(  # pylint: disable=consider-using-with
        argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=env, **kwargs)
    try:
        out, _err = proc.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        _stop(proc)
        return None, None
    return proc.returncode, out


def run_external(tree, argv, expect, seconds):
    """(covered, detail) for one run of the repository's gate. Fail closed."""
    if seconds < MIN_SECONDS:
        return False, (f"could not tell: only {max(seconds, 0):.1f}s of the gate's deadline was "
                       "left to run the external review gate")
    resolved, why = _resolve_program(tree, argv[0])
    if resolved is None:
        return False, f"the external review command {why}"
    try:
        code, out = _run_group([resolved] + argv[1:], tree, seconds)
    except OSError as exc:
        return False, f"the external review command could not be started: {exc}"
    if code is None:
        return False, (f"the external review command did not finish inside {seconds:.1f}s and "
                       "was stopped")
    if code != 0:
        return False, f"the external review command exited {code}"
    try:
        text = out.decode("utf-8")
    except UnicodeDecodeError:
        return False, "the external review command's output is not UTF-8, so it cannot be read"
    if expect is not None:
        lines = [line.rstrip("\r") for line in text.split("\n")]
        hit = next((line for line in lines if line.startswith(expect)), None)
        if hit is None:
            return False, (f"the external review command exited 0 but printed no line starting "
                           f"{expect!r}")
        return True, hit[:200]
    return True, "exit 0"


def _gh_program():
    """The `gh` the follow-ups lookup runs (a function so tests can replace
    it; there is deliberately no environment override): an argv prefix, or
    None."""
    found = crew_common.resolve_tool("gh")
    return [found] if found else None


def _github_repo(tree, followups, deadline):
    """(owner, name) the PR comments are read from: `followupsComment.repo`,
    else the deploying tree's github.com `origin` remote. Could-not-tell raises."""
    if followups["repo"]:
        owner, name = followups["repo"].split("/", 1)
        return owner, name
    code, out = _git_bounded(tree, ["remote", "get-url", "origin"], deadline)
    found = _GH_REMOTE.fullmatch(out.strip()) if code == 0 else None
    if not found:
        raise CouldNotTell("the deploying tree has no github.com `origin` remote to read PR "
                           "comments from (set followupsComment.repo)")
    return found.group(1), found.group(2)


def _json_arrays(text):
    """Every item of the JSON arrays `gh api --paginate` printed back to back."""
    decoder, items, at = json.JSONDecoder(), [], 0
    text = text.strip()
    while at < len(text):
        page, at = decoder.raw_decode(text, at)
        if not isinstance(page, list):
            raise ValueError("a page is not a JSON array")
        items.extend(page)
        while at < len(text) and text[at].isspace():
            at += 1
    return items


def _allowlisted(login, followups):
    """Whether the comment author `login` is on followupsComment.authors
    (GitHub logins are case-insensitive)."""
    return isinstance(login, str) and login.lower() in followups["authors"]


def followups_url(tree, pr, followups, seconds, deadline):
    """(url, None) of the newest comment on PR `pr` whose author is in
    `followups["authors"]` and whose body starts with `followups["prefix"]`,
    or (None, why) - no such comment, or anything that could not be read.
    Fail closed: every failure is "no url", so a variant that needs one is
    skipped and never run."""
    if seconds < MIN_SECONDS:
        return None, "no time was left to look up the follow-ups comment"
    try:
        owner, name = _github_repo(tree, followups, deadline)
    except CouldNotTell as exc:
        return None, str(exc)
    program = _gh_program()
    if not program:
        return None, "gh was not found, so the follow-ups comment could not be looked up"
    resolved, why = _resolve_program(tree, program[0])
    if resolved is None:
        return None, f"gh {why}"
    argv = [resolved] + program[1:] + ["api", "--hostname", "github.com", "--paginate",
                          f"repos/{owner}/{name}/issues/{pr}/comments?per_page=100"]
    env = dict(os.environ, GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1", NO_COLOR="1")
    try:
        code, out = _run_group(argv, tree, seconds, env=env)
    except OSError as exc:
        return None, f"gh could not be started: {exc}"
    if code is None:
        return None, f"gh did not finish inside {seconds:.1f}s and was stopped"
    if code != 0:
        return None, f"gh exited {code} reading the PR comments"
    try:
        comments = _json_arrays(out.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return None, f"gh's answer could not be read as JSON ({exc})"
    want = re.compile(rf"https://github\.com/{re.escape(owner)}/{re.escape(name)}/pull/{pr}"
                      r"#issuecomment-[0-9]+", re.IGNORECASE)
    best = None
    for item in comments:
        if not isinstance(item, dict):
            continue
        user, body, url = item.get("user"), item.get("body"), item.get("html_url")
        login = user.get("login") if isinstance(user, dict) else None
        # An edited comment no longer counts: a collaborator with write access
        # can edit another author's comment, so its text may not be the
        # allowlisted author's. A missing or different updated_at is "edited".
        created = item.get("created_at")
        if not isinstance(created, str) or not created or item.get("updated_at") != created:
            continue
        if not (_allowlisted(login, followups) and isinstance(body, str)
                and body.startswith(followups["prefix"])
                and isinstance(url, str) and want.fullmatch(url)):
            continue
        key = (str(item.get("created_at", "")), item.get("id") if isinstance(item.get("id"), int)
               else 0)
        if best is None or key > best[0]:
            best = (key, url)
    if best is None:
        return None, (f"no comment on PR #{pr} by {', '.join(followups['authors'])} starts with "
                      f"{followups['prefix']!r}")
    return best[1], None


def _seconds_for(spec, deadline):
    """Seconds one external run may take (its timeout, capped by what is left
    of the gate's deadline), or None when too little is left."""
    try:
        left = budget(deadline)
    except CouldNotTell:
        return None
    return min(spec["seconds"], left) if left >= MIN_SECONDS else None


def external_cover(tree, sha, spec, deadline):
    """(covered, detail) from `spec` (external_spec) for deploying `sha`.

    For each candidate head: the command, then each variant suffix in order,
    stopping at the first that covers. A try that needs `{pr}` or
    `{followups_url}` without one is skipped. Out of time is no cover."""
    if spec["refused"]:
        return False, spec["refused"]
    try:
        candidates = external_candidates(tree, sha, spec["match"], deadline)
    except CouldNotTell as exc:
        return False, f"could not tell: {exc}"
    tries = [spec["command"]] + [spec["command"] + v for v in spec.get("variants", [])]
    reasons, looked_up = [], {}
    for head, pr in candidates:
        for index, template in enumerate(tries):
            label = f"{head[:12]}" + (f" variant {index}" if index else "")
            seconds = _seconds_for(spec, deadline)
            if seconds is None:
                reasons.append(f"{label}: the gate's deadline ran out before it could run")
                return False, "the external review gate did not pass - " + "; ".join(reasons)
            url = None
            if pr is not None and any(_FOLLOWUPS in a for a in template):
                if pr not in looked_up:
                    looked_up[pr] = followups_url(tree, pr, spec["followups"], seconds, deadline)
                url, why = looked_up[pr]
                if url is None:
                    reasons.append(f"{label}: skipped, {why}")
                    continue
                seconds = _seconds_for(spec, deadline)
                if seconds is None:
                    reasons.append(f"{label}: the gate's deadline ran out before it could run")
                    return False, "the external review gate did not pass - " + "; ".join(reasons)
            argv = _argv(template, head, sha, pr, url)
            if argv is None:
                reasons.append(f"{label}: no PR number for {{pr}} or {_FOLLOWUPS}")
                continue
            ok, why = run_external(tree, argv, spec["expect"], seconds)
            if ok:
                return True, (f"external review gate for reviewed head {label}: {why}")
            reasons.append(f"{label}: {why}")
    return False, "the external review gate did not pass - " + "; ".join(reasons)


def project_map_text(deadline):
    """The PROJECT DIR's `.crew/verify.json` text (the cwd), read ONCE, and -
    when HEAD carries a map - only when those bytes are the map committed at
    HEAD. Used only when the deployed sha carries no map (policy_map_text).
    The gate refused an uncommitted map before it ran this, but that check and this read are two moments: an opt-out
    written in between would otherwise waive review for a deploy (L-0703
    review r1). git hash-object compares the bytes read, not the file now."""
    # Every git call here is bounded by what is left of the gate's deadline
    # (L-0703 review r2), never by a flat GIT_SECONDS that two calls could
    # spend past the hook timeout.
    try:
        if not os.path.isfile(".crew/verify.json"):
            raise CouldNotTell(".crew/verify.json is not a regular file")
        with open(".crew/verify.json", "rb") as fh:
            raw = fh.read()
        git = crew_common.require_tool("git")
        # --path: hash the bytes as git would store THIS path (autocrlf and
        # .gitattributes eol applied), or a Windows checkout's CRLF map never
        # equals its own LF blob.
        hashed = subprocess.run([git, "hash-object", "--stdin", "--path", ".crew/verify.json"],
                                input=raw, capture_output=True, check=False,
                                timeout=_left(deadline))
        # ls-tree, not rev-parse: "no such entry" is an empty answer at exit
        # 0, so a FAILED probe can never pass for "HEAD has no map".
        listed = subprocess.run([git, "ls-tree", "HEAD", "--", ".crew/verify.json"],
                                capture_output=True, check=False, timeout=_left(deadline),
                                stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CouldNotTell(f"the deployment map could not be read and compared with HEAD: {exc}") \
            from exc
    if listed.returncode != 0:
        raise CouldNotTell("git could not list HEAD's .crew/verify.json, so the map cannot be "
                           "held to its committed copy")
    entry = listed.stdout.decode("utf-8", errors="replace").split()
    if not entry:
        # No map at HEAD at all: an ignored, never-committed map, which the
        # gate itself treats as policy (git status cannot see it, so it is not
        # "dirty"). There is no committed copy to hold the bytes to.
        return raw.decode("utf-8-sig")
    mine = hashed.stdout.strip().decode("ascii", errors="replace")
    committed = entry[2] if len(entry) >= 3 else ""
    if hashed.returncode != 0 or not mine or mine != committed:
        raise CouldNotTell(".crew/verify.json as read now is not the map committed at HEAD, so "
                           "its requireReview cannot be trusted; commit or revert it")
    return raw.decode("utf-8-sig")


def _sha_map_blob(tree, sha, deadline):
    """The blob id of `.crew/verify.json` in commit `sha` of `tree`, or None
    when that commit carries no map. Could-not-tell raises."""
    try:
        found = subprocess.run(
            [crew_common.require_tool("git"), "--no-replace-objects", "-C", tree, "ls-tree",
             "--full-tree", sha, "--", ".crew/verify.json"],
            capture_output=True, check=False, timeout=_left(deadline), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CouldNotTell(f"the deployed sha's .crew/verify.json could not be listed: {exc}") \
            from exc
    if found.returncode != 0:
        raise CouldNotTell(f"git could not list .crew/verify.json in the deployed sha {sha} of "
                           f"{tree}, so which map is policy cannot be told")
    entry = found.stdout.decode("utf-8", errors="replace").split()
    if not entry:
        return None
    if len(entry) < 4 or entry[1] != "blob" or not _FULL_SHA.fullmatch(entry[2]):
        raise CouldNotTell(f".crew/verify.json in the deployed sha {sha} is not a file "
                           f"({' '.join(entry[:2])}), so it cannot be read as the map")
    return entry[2]


def policy_map_text(tree, sha, deadline):
    """(text, source) of the map that is policy for deploying `sha` from
    `tree` (module docstring, WHICH MAP). `source` is "sha" or "project"."""
    blob = _sha_map_blob(tree, sha, deadline)
    if blob is None:
        return project_map_text(deadline), "project"
    try:
        # Bounded by what is left of the gate's deadline, like every probe.
        shown = subprocess.run([crew_common.require_tool("git"), "--no-replace-objects", "-C",
                                tree, "cat-file", "blob", blob], capture_output=True, check=False,
                               stdin=subprocess.DEVNULL, timeout=_left(deadline))
    except (OSError, subprocess.SubprocessError) as exc:
        raise CouldNotTell(f"the deployed sha's .crew/verify.json could not be read: {exc}") \
            from exc
    if shown.returncode != 0:
        raise CouldNotTell(f"the deployed sha's .crew/verify.json could not be read (git "
                           f"cat-file exited {shown.returncode})")
    try:
        return shown.stdout.decode("utf-8-sig"), "sha"
    except UnicodeDecodeError as exc:
        raise CouldNotTell(f"the deployed sha's .crew/verify.json is not UTF-8: {exc}") from exc


def main(argv):
    if argv[:1] == ["--cover"] and len(argv) == 3:
        return child_main(argv[1], argv[2])
    if len(argv) < 4:
        print("usage: _promote_review.py <tree> <full sha> <deadline> <environment>...",
              file=sys.stderr)
        return 2
    tree, sha, deadline, envs = argv[0], argv[1].lower(), argv[2], argv[3:]
    if not _FULL_SHA.fullmatch(sha):
        print(f"_promote_review.py: not a full sha: {sha!r}", file=sys.stderr)
        return 2
    try:
        doc = json.loads(policy_map_text(tree, sha, deadline)[0], object_pairs_hook=no_case_twins)
    except ValueError as exc:
        print(f"_promote_review.py: the deployment map does not parse: {exc}", file=sys.stderr)
        return 3
    except CouldNotTell as exc:
        print(f"_promote_review.py: {exc}", file=sys.stderr)
        return 3
    environments = doc.get("ENVIRONMENTS", {}) if isinstance(doc, dict) else {}
    problems, needing, specs = [], [], {}
    base = None
    if any(isinstance(c, dict) and c.get("REQUIREREVIEW") is False
           for c in (environments.get(fold(e)) for e in envs)
           if isinstance(environments, dict)):
        base = train_base_sha(tree, sha, deadline)
    for env in envs:
        cfg = environments.get(fold(env), {}) if isinstance(environments, dict) else {}
        cfg = cfg if isinstance(cfg, dict) else {}
        need, problem = requirement(env, cfg, base)
        if not problem and need:
            spec, problem = external_spec(env, cfg)
            specs[env] = spec
        if problem:
            problems.append((env, problem))
        elif need:
            needing.append(env)
    if needing:
        # The budget is taken only now, so the map read above counts too.
        try:
            seconds = budget(deadline)
        except CouldNotTell as exc:
            print(f"_promote_review.py: {exc}", file=sys.stderr)
            return 2
        covered, detail = search(tree, sha, seconds)
        if not covered:
            # externalReview (opt-in): asked only when no ledger covers the
            # sha, once per distinct spec, each run bounded by the deadline.
            asked = {}
            for env in list(needing):
                spec = specs.get(env)
                if spec is None:
                    continue
                key = json.dumps(spec, sort_keys=True)
                if key not in asked:
                    asked[key] = external_cover(tree, sha, spec, deadline)
                ok, why = asked[key]
                if ok:
                    needing.remove(env)
                else:
                    specs[env] = dict(spec, detail=why)
            for env in needing:
                extra = (f" The externalReview did not cover it: {specs[env]['detail']}."
                         if specs.get(env) else "")
                problems.append((env, (
                    f"'{env}' requires an accepted review of the sha being deployed ({sha}), "
                    f"and there is none: {detail}. Run /crew:review on this exact tree and get "
                    f"it accepted, or set requireReview: false plus a reviewReason and a reviewWaiverSha "
                    f"(the train base: {base or 'could not be told'}) on '{env}' "
                    "in .crew/verify.json." + extra)))
    sys.stdout.write(SEP.join(f"[{env}] {msg}" if len(envs) > 1 else msg
                              for env, msg in problems))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
