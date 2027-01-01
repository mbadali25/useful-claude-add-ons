#!/usr/bin/env python3
"""Suite: a draft PR's --pending-bump run can never satisfy a required check.

marketplace.yml's `check` job runs check-marketplace.py with --pending-bump on
a DRAFT pull request, which passes version drift as "pending at land". Branch
protection requires the `check` context (strict, admins not exempt). If the
draft run reports under that same name, a PR marked ready can merge on the
draft run's green before the full ready_for_review run reports: PR #758 did,
6 s after it was marked ready, and main went red.

CLDDEV-160: a PR whose base is not main (a lane PR into batch/*) is unbumped
by design, so it also takes --pending-bump when ready for review. A push or a
manual run has an empty base_ref, so the base test needs an event_name guard
or main itself would take the pending run.

The rule this suite holds, for every job in every workflow that has a
--pending-bump step, evaluated per scenario (draft or ready PR into main,
draft or ready PR into batch/x, push to main, manual run) from the job name
and the `if:` of each check-marketplace.py step:
  - a run that takes --pending-bump (draft, or base not main) must not report
    a REQUIRED context;
  - a ready PR into main, a push and a manual run must take the full check
    (no --pending-bump) and report `check`, or every PR would wait forever
    for a context nothing reports;
  - a ready PR into a non-main base must take --pending-bump;
  - the pull_request trigger lists opened, synchronize, reopened and
    ready_for_review, so marking a draft ready re-runs the full check on the
    same head (without it a draft run's green could stand for a ready PR).
    `edited` is deliberately NOT required: the job is heavy, and a retargeted
    base is re-run by a push or a reopen (see the rationale doc).
  - it must carry no job-level `if:`, because a skipped job reports a
    conclusion branch protection accepts;
  - neither the job nor any of its steps may carry `continue-on-error`
    (other than a literal false), because a failing step under it leaves the
    job, and so the required context, green.
CLDDEV-424: pending and full runs of one PR must have separate concurrency
groups so neither can cancel the other. A new run cancels its own kind.
Pushes and manual runs each get a unique group and never cancel in progress.
An unknown name, condition or concurrency setting fails ("could not tell").

The main-push cap (cap_problems): the jobs of pytest-crew.yml that can run at the
same time on a push to main add up to at most MAIN_PUSH_CAP legs, with
CREW_RUNNER set or not, and no other event is held below its number of legs.

REQUIRED mirrors main's branch protection as read with
`gh api repos/mbadali25/useful-claude-add-ons/branches/main/protection/required_status_checks`
on 2026-11-11. Change both together.

Run: python3 scripts/_test/draft-check-name.py
"""

from __future__ import annotations

import copy
import itertools
import json
import os
import re
import sys

try:
    import yaml
except ImportError:  # pragma: no cover - the CI job installs pyyaml first
    print("draft-check-name: pyyaml not importable; NOT RUN")
    sys.exit(77)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
WFDIR = os.path.join(ROOT, ".github", "workflows")

REQUIRED = (
    "check", "shell", "build (3.11)", "build (3.12)", "build (3.13)",
    "test (3.11)", "test (3.12)", "test (3.13)", "test (ubuntu-latest)",
    "test (windows-latest)", "crew-shell-matrix (windows-latest)",
)
FULL_NAME = "check"
DRAFT = "github.event.pull_request.draft"
EVENT = "github.event_name"
BASE = "github.base_ref"
# (label, draft, event, base_ref, must the run take --pending-bump)
SCENARIOS = (
    ("a draft PR into main", True, "pull_request", "main", True),
    ("a ready PR into main", False, "pull_request", "main", False),
    ("a draft PR into batch/x", True, "pull_request", "batch/x", True),
    ("a ready PR into batch/x", False, "pull_request", "batch/x", True),
    ("a push to main", None, "push", "", False),
    ("a manual run", None, "workflow_dispatch", "", False),
)
RUNNER = "vars.CREW_RUNNER"
CAP_WORKFLOW = "pytest-crew.yml"
MAIN_PUSH_CAP = 8
# Matrix jobs whose legs only the select job knows: the most they can be.
MAX_LEGS = {"test-combined": 12, "test-wallclock": 6}
_WORDS = {"and", "or", "True", "False", "None"}
TRIGGER_TYPES = ("opened", "synchronize", "reopened", "ready_for_review")


def evaluate(expr, draft, event, base, runner=""):
    """Evaluate a GitHub expression over the four contexts these workflows
    use (`&&`, `||`, ==, !=, parentheses, string, number and true/false literals).
    Returns (value,) or None when it cannot be told; None is never a pass."""
    text = str(expr).strip()
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2].strip()
    text = (text.replace(DRAFT, repr(draft)).replace(EVENT, repr(event))
            .replace(BASE, repr(base)).replace(RUNNER, repr(runner)))
    text = re.sub(r"\btrue\b", "True", text)
    text = re.sub(r"\bfalse\b", "False", text)
    text = text.replace("&&", " and ").replace("||", " or ")
    bare = re.sub(r"'[^']*'", "", text)
    if re.sub(r"==|!=|[()\s]", "", bare) and any(
            w not in _WORDS for w in re.findall(r"[A-Za-z_][A-Za-z_.]*", bare)):
        return None
    if re.search(r"[^A-Za-z0-9_.=!()\s]", bare):
        return None
    try:
        return (eval(text, {"__builtins__": {}}, {}),)  # pylint: disable=eval-used  # nosec - whitelisted above
    except Exception:  # pylint: disable=broad-except
        return None


def job_name(job_id: str, job: dict, draft=False, event="push", base=""):
    """The check-run name for this job, or None when it cannot be told."""
    name = job.get("name", job_id)
    if not isinstance(name, str):
        return None
    if "${{" not in name:
        return name
    got = evaluate(name, draft, event, base)
    if got is None or not isinstance(got[0], str):
        return None
    return got[0]


def step_runs(step: dict, draft, event, base):
    """Whether a step runs in a scenario; None when its `if:` cannot be told."""
    if "if" not in step:
        return True
    got = evaluate(step["if"], draft, event, base)
    return None if got is None else bool(got[0])


def is_required(name: str, has_matrix: bool) -> bool:
    if name in REQUIRED:
        return True
    return has_matrix and any(r.startswith(name + " (") for r in REQUIRED)


def has_pending_bump(job: dict) -> bool:
    return any("--pending-bump" in str(step.get("run", ""))
               for step in job.get("steps") or [] if isinstance(step, dict))


def trigger_problems(doc: dict, wf: str) -> list:
    """The pull_request trigger must list every type in TRIGGER_TYPES."""
    on = (doc or {}).get("on", (doc or {}).get(True))  # YAML reads a bare `on` as True
    pr = on.get("pull_request") if isinstance(on, dict) else None
    types = pr.get("types") if isinstance(pr, dict) else None
    if not isinstance(types, list):
        return [f"{wf}: the pull_request trigger has no `types:` list, so "
                "ready_for_review does not re-run the check"]
    return [f"{wf}: the pull_request trigger lacks type {t!r}"
            for t in TRIGGER_TYPES if t not in types]


def concurrency_expr(expr, draft, event, base, run_id):
    """Use the same ref across runs, with a distinct ID for each run."""
    ref = "refs/pull/42/merge" if event == "pull_request" else "refs/heads/main"
    text = (str(expr).replace("github.workflow", "'Marketplace'")
            .replace("github.ref", repr(ref)).replace("github.run_id", repr(run_id)))
    return evaluate(text, draft, event, base)


def concurrency_group(group, draft, event, base, run_id):
    """Render each expression between literal pieces, or None if unknown."""
    if not isinstance(group, str):
        return None
    parts = re.split(r"(\$\{\{[^{}]*\}\})", group)
    for i, part in enumerate(parts):
        if i % 2 == 0:
            if "${{" in part or "}}" in part:
                return None
            continue
        got = concurrency_expr(part, draft, event, base, run_id)
        if got is None or not isinstance(got[0], str):
            return None
        parts[i] = got[0]
    return "".join(parts).casefold()


def concurrency_problems(doc: dict, wf: str) -> list:
    block = doc.get("concurrency")
    if not isinstance(block, dict):
        return [f"{wf}: could not tell concurrency without a mapping"]
    out, runs = [], []
    for label, draft, event, base, pending in SCENARIOS:
        pr = event == "pull_request"
        for _ in range(2):
            run_id = str(1000 + len(runs))
            group = concurrency_group(block.get("group"), draft, event, base, run_id)
            cancel = concurrency_expr(block.get("cancel-in-progress"), draft, event, base, run_id)
            if not group or cancel is None or not isinstance(cancel[0], bool):
                return [f"{wf}: could not tell concurrency group or cancel-in-progress for {label}"]
            if cancel[0] != pr:
                out.append(f"{wf}: {label} must set cancel-in-progress to {pr}")
            runs.append((label, pending if pr else run_id, group))
    # Group equality is symmetric, so this covers either queue order.
    for (a, kind, group), (b, other, second) in itertools.combinations(runs, 2):
        if kind != other and group == second:
            out.append(f"{wf}: {a} and {b} must not share a concurrency group")
        if kind == other and group != second:
            out.append(f"{wf}: {a} and {b} must share a concurrency group")
    return list(dict.fromkeys(out))


def problems(doc: dict, wf: str) -> list:
    out = []
    jobs = (doc or {}).get("jobs") or {}
    if any(isinstance(j, dict) and has_pending_bump(j) for j in jobs.values()):
        out += trigger_problems(doc, wf)
        out += concurrency_problems(doc, wf)
    for job_id, job in jobs.items():
        if not isinstance(job, dict) or not has_pending_bump(job):
            continue
        where = f"{wf}: job {job_id}"
        if "if" in job:
            out.append(f"{where}: has a job-level `if:`; a skipped job reports a "
                       "conclusion branch protection accepts")
        if job.get("continue-on-error", False) is not False:
            out.append(f"{where}: has a job-level `continue-on-error`; a failure "
                       "would not fail the required context")
        for n, step in enumerate(job.get("steps") or []):
            if isinstance(step, dict) and step.get("continue-on-error", False) is not False:
                label = step.get("name") or step.get("run") or step.get("uses") or f"#{n + 1}"
                out.append(f"{where}: step {label!r} has `continue-on-error`; its "
                           "failure would leave the required context green")
        matrix = bool((job.get("strategy") or {}).get("matrix"))
        steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
        pend = [s for s in steps if "--pending-bump" in str(s.get("run", ""))]
        full = [s for s in steps if "check-marketplace.py" in str(s.get("run", ""))
                and "--pending-bump" not in str(s.get("run", ""))]
        for label, draft, event, base, want_pending in SCENARIOS:
            name = job_name(job_id, job, draft, event, base)
            pend_ran = [step_runs(s, draft, event, base) for s in pend]
            full_ran = [step_runs(s, draft, event, base) for s in full]
            if name is None or None in pend_ran or None in full_ran:
                out.append(f"{where}: could not tell its check-run name or step "
                           f"conditions for {label} from {job.get('name')!r}")
                continue
            pending = any(pend_ran)
            if pending and is_required(name, matrix):
                out.append(f"{where}: {label} (--pending-bump) reports the REQUIRED "
                           f"context {name!r}" if draft else
                           f"{where}: {label} takes --pending-bump and reports the "
                           f"REQUIRED context {name!r}")
            if pending != want_pending:
                out.append(f"{where}: {label} {'does not take' if want_pending else 'takes'} "
                           "--pending-bump, but must" + ("" if want_pending else " not"))
            if not want_pending and name != FULL_NAME:
                out.append(f"{where}: the full run ({label}) reports {name!r}, not the "
                           f"required {FULL_NAME!r}")
            if not want_pending and not any(full_ran):
                out.append(f"{where}: {label} runs no full check-marketplace.py step")
    return out


def values(raw, draft, event, base):
    """A matrix key's values: a list, or a fromJSON() expression. None when it
    cannot be told."""
    if isinstance(raw, list):
        return raw
    match = re.fullmatch(r"\$\{\{\s*fromJSON\((.*)\)\s*\}\}", str(raw).strip())
    got = evaluate(match.group(1), draft, event, base) if match else None
    try:
        out = json.loads(got[0]) if got else None
    except (TypeError, ValueError):
        return None
    return out if isinstance(out, list) else None


def width(job_id, job, event, runner):
    """(the most legs of this job that run at once, its legs); None parts when
    it cannot be told."""
    strategy = job.get("strategy") or {}
    legs = MAX_LEGS.get(job_id)
    if legs is None:
        legs = 1
        for raw in (strategy.get("matrix") or {}).values():
            got = values(raw, None, event, "")
            if got is None:
                return None, None
            legs *= len(got)
    if "max-parallel" not in strategy:
        return legs, legs
    got = evaluate(strategy["max-parallel"], None, event, "", runner)
    if got is None or isinstance(got[0], bool) or not isinstance(got[0], int) or got[0] < 1:
        return None, None
    return min(legs, got[0]), legs


def needs_of(jobs, job_id):
    """Every job that must finish before job_id starts."""
    direct = (jobs.get(job_id) or {}).get("needs") or []
    direct = [direct] if isinstance(direct, str) else direct
    out = set(direct)
    for name in direct:
        out |= needs_of(jobs, name)
    return out


def cap_problems(doc: dict, wf: str) -> list:
    out = []
    jobs = doc.get("jobs") or {}
    before = {j: needs_of(jobs, j) for j in jobs}
    for runner in ("", "self-hosted"):
        at_once = {}
        for job_id, job in jobs.items():
            wide, _ = width(job_id, job, "push", runner)
            if wide is None:
                out.append(f"{wf}: job {job_id}: could not tell how many legs run at once")
                return out
            at_once[job_id] = wide
        # The widest set of jobs none of which waits for another.
        peak, group = max(
            (sum(at_once[j] for j in some), some)
            for size in range(1, len(jobs) + 1) for some in itertools.combinations(jobs, size)
            if not any(a in before[b] or b in before[a] for a, b in itertools.combinations(some, 2)))
        if peak > MAIN_PUSH_CAP:
            out.append(f"{wf}: a push to main can run {peak} jobs at once, over the cap of "
                       f"{MAIN_PUSH_CAP} (CREW_RUNNER {runner!r}): {', '.join(group)}")
    for event in ("pull_request", "schedule", "workflow_dispatch"):
        for job_id, job in jobs.items():
            wide, legs = width(job_id, job, event, "")
            if wide != legs:
                out.append(f"{wf}: job {job_id} is held to {wide} of its {legs} legs on {event}; "
                           "the cap is for a push to main only")
    return out


def workflow(wf: str) -> dict:
    with open(os.path.join(WFDIR, wf), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def sabotage(wf, edit):
    """This repo's own workflow with one thing broken."""
    doc = copy.deepcopy(workflow(wf))
    edit(doc)
    return doc


def _set(*path):
    """An edit that sets doc[path[0]]...[path[-2]] to path[-1]."""
    def edit(doc):
        for key in path[:-2]:
            doc = doc[key]
        doc[path[-2]] = path[-1]
    return edit


def _no_max_parallel(doc):
    del doc["jobs"]["crew-windows-default"]["strategy"]["max-parallel"]


CREW = "pytest-crew.yml"
OLD_GROUP = ("${{ github.workflow }}-"
             "${{ github.event_name == 'pull_request' && github.ref || github.run_id }}")
# (label, the check, workflow, edit, text the failure must contain)
REPO_SABOTAGE = (
    ("the old shared PR group fails", problems, "marketplace.yml",
     _set("concurrency", "group", OLD_GROUP), "must not share a concurrency group"),
    ("a main push with an uncapped matrix fails", cap_problems, CREW, _no_max_parallel,
     "over the cap of 8"),
    ("a main push with an uncapped wallclock matrix fails", cap_problems, CREW,
     _set("jobs", "crew-windows-wallclock", "strategy", "max-parallel", 3),
     "can run 10 jobs at once"),
    ("a main push one job over the cap fails", cap_problems, CREW,
     _set("jobs", "crew-windows-slow", "strategy", "max-parallel",
          "${{ " + EVENT + " == 'push' && 2 || 3 }}"), "can run 9 jobs at once"),
    ("a cap that also holds PRs back fails", cap_problems, CREW,
     _set("jobs", "crew-windows-default", "strategy", "max-parallel", 2),
     "held to 2 of its 12 legs on pull_request"),
)


def repo_problems() -> tuple:
    found, out = 0, []
    for wf in sorted(os.listdir(WFDIR)):
        if not wf.endswith((".yml", ".yaml")):
            continue
        with open(os.path.join(WFDIR, wf), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        found += sum(1 for j in ((doc or {}).get("jobs") or {}).values()
                     if isinstance(j, dict) and has_pending_bump(j))
        out += problems(doc, wf)
    return found, out


NONMAIN = f"({EVENT} == 'pull_request' && {BASE} != 'main')"
FULL_IF = f"{DRAFT} != true && ({EVENT} != 'pull_request' || {BASE} == 'main')"
PEND_IF = f"{DRAFT} == true || {NONMAIN}"
GROUP = OLD_GROUP + "-${{ (" + PEND_IF + ") && 'pending' || 'full' }}"
CANCEL = "${{ github.event_name == 'pull_request' }}"


def fixture(name=None, job_if=None, matrix=False, job_coe=None, step_coe=None,
            full_if=FULL_IF, pend_if=PEND_IF, types=TRIGGER_TYPES,
            group=GROUP, cancel=CANCEL) -> dict:
    job = {"runs-on": "ubuntu-latest", "steps": [
        {"run": "python3 scripts/check-marketplace.py", "if": full_if},
        {"run": "python3 scripts/check-marketplace.py --pending-bump", "if": pend_if},
    ]}
    if name is not None:
        job["name"] = name
    if job_if is not None:
        job["if"] = job_if
    if matrix:
        job["strategy"] = {"matrix": {"python-version": ["3.11"]}}
    if job_coe is not None:
        job["continue-on-error"] = job_coe
    if step_coe is not None:
        job["steps"].append({"name": "a suite", "run": "python3 x.py",
                             "continue-on-error": step_coe})
    on = {"pull_request": {"types": list(types)} if types is not None else None}
    return {True: on, "jobs": {"check": job},
            "concurrency": {"group": group, "cancel-in-progress": cancel}}


PENDING_NAME = "'check-draft (version bump pending at land)'"
FIXED = "${{ (" + DRAFT + " || " + NONMAIN + ") && " + PENDING_NAME + " || 'check' }}"
DRAFT_ONLY = "${{ " + DRAFT + " && " + PENDING_NAME + " || 'check' }}"
DRAFT_IF = (f"{DRAFT} != true", f"{DRAFT} == true")
CASES = (
    # (label, doc, must_fail, text the failure must contain)
    ("the fixed shape passes", fixture(FIXED), False, ""),
    ("literal group prefix passes",
     fixture(FIXED, group=GROUP.replace("${{ github.workflow }}", "market")), False, ""),
    ("a draft-only split misses ready batch PRs",
     fixture(FIXED, group=GROUP.replace(PEND_IF, DRAFT)), True,
     "a ready PR into main and a ready PR into batch/x must not share"),
    ("a group per PR run fails", fixture(FIXED, group=GROUP + "-${{ github.run_id }}"),
     True, "must share a concurrency group"),
    ("shared main runs fail", fixture(FIXED, group=GROUP.replace("github.run_id", "github.ref")),
     True, "a push to main and a push to main must not share"),
    ("PRs must cancel", fixture(FIXED, cancel=False), True, "must set cancel-in-progress to True"),
    ("manual runs must not cancel", fixture(FIXED, cancel=True), True,
     "a manual run must set cancel-in-progress to False"),
    ("unknown group fails", fixture(FIXED, group=GROUP + "${{ github.sha }}"), True,
     "could not tell"),
    ("unknown cancellation fails", fixture(FIXED, cancel="${{ github.sha }}"), True,
     "could not tell"),
    ("no concurrency mapping fails", fixture(FIXED) | {"concurrency": GROUP}, True,
     "could not tell"),
    ("no spaces in the expression still evaluates", fixture(FIXED.replace(" && ", "&&")
                                                            .replace(" || ", "||")), False, ""),
    # CLDDEV-160: the base-ref cases.
    ("a ready PR into batch/x with the draft-only steps (the bug) fails",
     fixture(DRAFT_ONLY, full_if=DRAFT_IF[0], pend_if=DRAFT_IF[1]), True,
     "a ready PR into batch/x does not take --pending-bump"),
    ("a base test without the event guard puts the pending run on a push to main",
     fixture("${{ (" + DRAFT + " || " + BASE + " != 'main') && " + PENDING_NAME + " || 'check' }}",
             full_if=f"{DRAFT} != true && {BASE} == 'main'",
             pend_if=f"{DRAFT} == true || {BASE} != 'main'"), True,
     "a push to main takes --pending-bump, but must not"),
    ("a ready PR into main taking the pending run fails",
     fixture(FIXED, full_if=f"{DRAFT} != true && {BASE} != 'main'",
             pend_if=f"{DRAFT} == true || {BASE} == 'main'"), True,
     "a ready PR into main takes --pending-bump, but must not"),
    ("the name and the steps disagreeing on a batch PR fails (pending run named `check`)",
     fixture(DRAFT_ONLY), True,
     "a ready PR into batch/x takes --pending-bump and reports the REQUIRED context 'check'"),
    ("a step if the suite cannot evaluate fails as could-not-tell",
     fixture(FIXED, pend_if="contains(github.base_ref, 'batch')"), True, "could not tell"),
    # The trigger types: each one removed turns it red.
    ("a trigger without ready_for_review fails",
     fixture(FIXED, types=("opened", "synchronize", "reopened")), True,
     "lacks type 'ready_for_review'"),
    ("a trigger without synchronize fails",
     fixture(FIXED, types=("opened", "reopened", "ready_for_review")), True,
     "lacks type 'synchronize'"),
    ("a trigger without opened or reopened fails",
     fixture(FIXED, types=("synchronize", "ready_for_review")), True, "lacks type 'opened'"),
    ("a pull_request trigger with no types list fails", fixture(FIXED, types=None), True,
     "no `types:` list"),
    ("extra trigger types (edited) are allowed",
     fixture(FIXED, types=TRIGGER_TYPES + ("edited",)), False, ""),
    ("the pre-fix shape (no name: draft reports `check`) fails", fixture(), True,
     "a draft PR into main (--pending-bump) reports the REQUIRED context 'check'"),
    ("a literal name `check` fails", fixture("check"), True, "REQUIRED context 'check'"),
    ("an inverted expression fails", fixture("${{ " + DRAFT + " && 'check' || 'check-draft' }}"),
     True, "REQUIRED context 'check'"),
    ("a draft name equal to another required context fails",
     fixture("${{ " + DRAFT + " && 'shell' || 'check' }}"), True, "REQUIRED context 'shell'"),
    ("a matrix leg of `build` fails", fixture("${{ " + DRAFT + " && 'build' || 'check' }}",
                                              matrix=True), True, "REQUIRED context 'build'"),
    ("a full run not named `check` fails (every PR would wait forever)",
     fixture("${{ (" + DRAFT + " || " + NONMAIN + ") && 'check-draft' || 'check-full' }}"), True,
     "the full run (a ready PR into main) reports 'check-full'"),
    ("an expression it cannot evaluate fails as could-not-tell",
     fixture("${{ format('check{0}', " + DRAFT + ") }}"), True, "could not tell"),
    ("a job-level if (skipped job) fails", fixture(FIXED, job_if=f"{DRAFT} != true"), True,
     "job-level `if:`"),
    ("a step with continue-on-error: true fails", fixture(FIXED, step_coe=True), True,
     "step 'a suite' has `continue-on-error`"),
    ("a step with a continue-on-error expression fails",
     fixture(FIXED, step_coe="${{ " + DRAFT + " }}"), True, "has `continue-on-error`"),
    ("a step with continue-on-error: false passes", fixture(FIXED, step_coe=False), False, ""),
    ("a job-level continue-on-error fails", fixture(FIXED, job_coe=True), True,
     "job-level `continue-on-error`"),
    ("a job with no --pending-bump step is not judged",
     {"jobs": {"check": {"steps": [{"run": "python3 scripts/check-marketplace.py"}]}}}, False, ""),
)


def main() -> int:
    failed = 0
    for label, doc, must_fail, text in CASES:
        got = problems(doc, "fixture.yml")
        ok = (bool(got) and any(text in p for p in got)) if must_fail else not got
        print(f"{'PASS' if ok else 'FAIL'}: {label}" + ("" if ok else f" -> {got}"))
        failed += not ok
    found, got = repo_problems()
    if found == 0:
        print("FAIL: this repo: no job with a --pending-bump step found; "
              "the suite would be checking nothing")
        failed += 1
    elif got:
        print("FAIL: this repo's workflows:\n  " + "\n  ".join(got))
        failed += 1
    else:
        print(f"PASS: this repo's workflows ({found} --pending-bump job(s), none can "
              "satisfy a required context from a draft run)")
    for label, check, wf, edit, text in REPO_SABOTAGE:
        got = check(sabotage(wf, edit), wf)
        ok = any(text in p for p in got)
        print(f"{'PASS' if ok else 'FAIL'}: {label}" + ("" if ok else f" -> {got}"))
        failed += not ok
    got = cap_problems(workflow(CAP_WORKFLOW), CAP_WORKFLOW)
    print("FAIL: this repo's main-push cap:\n  " + "\n  ".join(got) if got else
          "PASS: this repo's push to main "
          f"runs at most {MAIN_PUSH_CAP} {CAP_WORKFLOW} jobs at once")
    failed += bool(got)
    total = len(CASES) + len(REPO_SABOTAGE) + 2
    print(f"draft-check-name: {total - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
