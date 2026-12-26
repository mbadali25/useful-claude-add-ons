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
A job name this suite cannot evaluate is a failure ("could not tell"), never
a pass.

Windows jobs, in WINDOWS_WORKFLOWS (windows_problems):
  - a draft PR's run reports no required `... (windows-latest)` context, not
    even as a skip: a head that never ran Windows must not carry that green when
    the PR is marked ready;
  - a ready PR, a push and a manual run report it, and the trigger lists every
    type in TRIGGER_TYPES;
  - pytest-crew.yml's decide step skips on a draft only.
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
# The workflow -> the required Windows context it reports. mcp-servers.yml's is
# a matrix leg, pytest-crew.yml's a fan-in job.
WINDOWS_WORKFLOWS = {
    "mcp-servers.yml": "test (windows-latest)",
    "pytest-crew.yml": "crew-shell-matrix (windows-latest)",
}
CAP_WORKFLOW = "pytest-crew.yml"
MAIN_PUSH_CAP = 8
# Matrix jobs whose legs only the select job knows: the most they can be.
MAX_LEGS = {"test-combined": 12, "test-wallclock": 6}
DECIDE_DRAFT = 'if [ "$DRAFT" = true ]; then\n  run=false\n'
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


def problems(doc: dict, wf: str) -> list:
    out = []
    jobs = (doc or {}).get("jobs") or {}
    if any(isinstance(j, dict) and has_pending_bump(j) for j in jobs.values()):
        out += trigger_problems(doc, wf)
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


def context_names(job_id, job, draft, event, base):
    """Every check name the job reports, or None when it cannot be told. Only a
    job whose name can hold `windows-latest` matters, so a matrix without `os`
    reports its base name alone."""
    matrix = (job.get("strategy") or {}).get("matrix") or {}
    if "name" not in job and "os" in matrix:
        legs = values(matrix["os"], draft, event, base)
        return None if legs is None else [f"{job_id} ({leg})" for leg in legs]
    if "matrix." in str(job.get("name", "")):
        return [str(job["name"])] if "os" not in matrix else None
    name = job_name(job_id, job, draft, event, base)
    return None if name is None else [name]


def windows_problems(doc: dict, wf: str) -> list:
    required = WINDOWS_WORKFLOWS[wf]
    out = trigger_problems(doc, wf)
    jobs = doc.get("jobs") or {}
    for label, draft, event, base, _ in SCENARIOS:
        names = []
        for job_id, job in jobs.items():
            got = context_names(job_id, job, draft, event, base)
            if got is None:
                out.append(f"{wf}: job {job_id}: could not tell its check names for {label}")
            names += got or []
        if draft and required in names:
            out.append(f"{wf}: {label} reports the REQUIRED context {required!r}")
        if not draft and names.count(required) != 1:
            out.append(f"{wf}: {label} reports {required!r} {names.count(required)} times, not once")
    decide = jobs.get("crew-windows-decide")
    if wf == "pytest-crew.yml":
        steps = [s for s in (decide or {}).get("steps") or [] if s.get("id") == "decide"]
        step = steps[0] if steps else {}
        if DECIDE_DRAFT not in str(step.get("run", "")):
            out.append(f"{wf}: crew-windows-decide does not skip on a draft PR")
        if (step.get("env") or {}).get("DRAFT") != "${{ " + DRAFT + " }}":
            out.append(f"{wf}: crew-windows-decide's DRAFT is not {DRAFT}")
    return out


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


def _drop_draft_from_decide(doc):
    step = [s for s in doc["jobs"]["crew-windows-decide"]["steps"] if s.get("id") == "decide"][0]
    step["run"] = step["run"].replace("run=false\n  echo \"::notice::The Windows", "echo \"")


def _no_max_parallel(doc):
    del doc["jobs"]["crew-windows-default"]["strategy"]["max-parallel"]


CREW, MCP = "pytest-crew.yml", "mcp-servers.yml"
# (label, the check, workflow, edit, text the failure must contain)
REPO_SABOTAGE = (
    ("the Windows gate under its required name on a draft fails", windows_problems, CREW,
     _set("jobs", "crew-windows-gate", "name", "crew-shell-matrix (windows-latest)"),
     "a draft PR into main reports the REQUIRED context"),
    ("the Windows gate renamed on every event fails", windows_problems, CREW,
     _set("jobs", "crew-windows-gate", "name", "crew-shell-matrix-draft"),
     "a ready PR into main reports 'crew-shell-matrix (windows-latest)' 0 times"),
    ("a decide step that runs Windows on a draft fails", windows_problems, CREW,
     _drop_draft_from_decide, "does not skip on a draft PR"),
    ("an mcp-servers Windows leg on a draft fails", windows_problems, MCP,
     _set("jobs", "test", "strategy", "matrix", "os", ["ubuntu-latest", "windows-latest"]),
     "a draft PR into main reports the REQUIRED context 'test (windows-latest)'"),
    ("an mcp-servers matrix with no Windows leg fails", windows_problems, MCP,
     _set("jobs", "test", "strategy", "matrix", "os", ["ubuntu-latest"]),
     "a ready PR into main reports 'test (windows-latest)' 0 times"),
    ("pytest-crew.yml without ready_for_review fails", windows_problems, CREW,
     _set(True, "pull_request", None), "no `types:` list"),
    ("mcp-servers.yml without ready_for_review fails", windows_problems, MCP,
     _set(True, "pull_request", "types", ["opened", "synchronize", "reopened"]),
     "lacks type 'ready_for_review'"),
    ("a main push with an uncapped matrix fails", cap_problems, CREW, _no_max_parallel,
     "over the cap of 8"),
    ("a main push one job over the cap fails", cap_problems, CREW,
     _set("jobs", "crew-windows-slow", "strategy", "max-parallel",
          "${{ " + EVENT + " == 'push' && 2 || 3 }}"), "can run 9 jobs at once"),
    ("a cap that also holds PRs back fails", cap_problems, CREW,
     _set("jobs", "crew-windows-default", "strategy", "max-parallel", 2),
     "held to 2 of its 10 legs on pull_request"),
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


def fixture(name=None, job_if=None, matrix=False, job_coe=None, step_coe=None,
            full_if=FULL_IF, pend_if=PEND_IF, types=TRIGGER_TYPES) -> dict:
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
    return {True: on, "jobs": {"check": job}}


PENDING_NAME = "'check-draft (version bump pending at land)'"
FIXED = "${{ (" + DRAFT + " || " + NONMAIN + ") && " + PENDING_NAME + " || 'check' }}"
DRAFT_ONLY = "${{ " + DRAFT + " && " + PENDING_NAME + " || 'check' }}"
DRAFT_IF = (f"{DRAFT} != true", f"{DRAFT} == true")
CASES = (
    # (label, doc, must_fail, text the failure must contain)
    ("the fixed shape passes", fixture(FIXED), False, ""),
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
    got = [p for wf in WINDOWS_WORKFLOWS for p in windows_problems(workflow(wf), wf)]
    got += cap_problems(workflow(CAP_WORKFLOW), CAP_WORKFLOW)
    print("FAIL: this repo's Windows jobs and main-push cap:\n  " + "\n  ".join(got) if got else
          "PASS: this repo's draft runs report no required Windows context, and a push to main "
          f"runs at most {MAIN_PUSH_CAP} {CAP_WORKFLOW} jobs at once")
    failed += bool(got)
    total = len(CASES) + len(REPO_SABOTAGE) + 2
    print(f"draft-check-name: {total - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
