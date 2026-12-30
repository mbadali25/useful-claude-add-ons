#!/usr/bin/env python3
"""Record GitHub Actions timings for a commit or run, and compare two recordings.

    python3 scripts/ci-timings.py record --commit SHA [--commit SHA ...] --out before.json
    python3 scripts/ci-timings.py record --run RUN_ID --out one.json
    python3 scripts/ci-timings.py show before.json
    python3 scripts/ci-timings.py compare before.json after.json

Read-only: the only `gh` calls are `gh run list`, `gh run view` and GET
`gh api .../jobs`. Standard library only. History and baseline: docs/ci-timings.md.

A recording holds one sample per commit (or per --run). `show` and `compare`
print the median over the samples.

Measures, per workflow run, per job and per job set (shards folded together):
  wall    run created -> last job completed, queueing included (minutes)
  runner  sum of job started -> completed, over jobs that ran (minutes). This is
          not GitHub's billed figure, which rounds per job and weights by OS.
  longest the longest single job in the set (minutes)
  wait    the longest job created -> started (minutes), including any
          max-parallel cap the workflow sets itself

A run that is not completed and successful is refused unless --allow-red: a
cancelled or failed run stops early and reads as a speed-up.

Exit: 0 ok, 2 refused or bad input, 3 `gh` failed (could not tell).
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
from datetime import datetime

SCHEMA = 1
RUN_FIELDS = "databaseId,workflowName,headSha,event,status,conclusion,createdAt,attempt"


class Refused(Exception):
    exit_code = 2


class GhFailed(Refused):
    exit_code = 3


def gh(args: list[str]) -> str:
    try:
        proc = subprocess.run(["gh", *args], capture_output=True, encoding="utf-8", check=False)
    except OSError as err:
        raise GhFailed(f"gh could not be started: {err}") from err
    if proc.returncode != 0:
        raise GhFailed(f"gh {' '.join(args)} failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


def minutes(start: str, end: str) -> float:
    a, b = (datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (start, end))
    return (b - a).total_seconds() / 60


def job_set(name: str) -> str:
    """Fold shard suffixes: `x (3/12)` -> `x`, `x (3.12, 4)` -> `x (3.12)`."""
    name = re.sub(r" \(\d+/\d+\)$", "", name)
    return re.sub(r", \d+\)$", ")", name)


def repo_args(repo: str | None) -> list[str]:
    return ["--repo", repo] if repo else []


def fetch_jobs(repo: str | None, run_id: int) -> list[dict]:
    path = f"repos/{repo or '{owner}/{repo}'}/actions/runs/{run_id}/jobs?per_page=100"
    out = gh(["api", "--method", "GET", "--paginate", path, "--jq", ".jobs[]"])
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def measure_run(run: dict, jobs: list[dict]) -> dict:
    rows = []
    for job in jobs:
        # A skipped job carries timestamps but never held a runner.
        if job.get("conclusion") == "skipped" or not (job.get("started_at") and job.get("completed_at")):
            continue
        rows.append({
            "name": job["name"],
            "runner": "+".join(job.get("labels") or []),
            "minutes": round(max(0.0, minutes(job["started_at"], job["completed_at"])), 3),
            "wait": round(max(0.0, minutes(job["created_at"], job["started_at"])), 3),
            "completed_at": job["completed_at"],
        })
    if not rows:
        raise Refused(f"run {run['databaseId']} ({run['workflowName']}) has no job that ran")
    last = max(row.pop("completed_at") for row in rows)
    return {
        "workflow": run["workflowName"],
        "run_id": run["databaseId"],
        "event": run["event"],
        "attempt": run.get("attempt", 1),
        "conclusion": run["conclusion"],
        "created_at": run["createdAt"],
        "wall": round(minutes(run["createdAt"], last), 3),
        "runner": round(sum(r["minutes"] for r in rows), 3),
        "jobs": sorted(rows, key=lambda r: r["name"]),
    }


def check_green(run: dict, allow_red: bool) -> None:
    good = run["status"] == "completed" and run["conclusion"] == "success"
    if not good and not allow_red:
        raise Refused(f"run {run['databaseId']} ({run['workflowName']}) is "
                      f"{run['status']}/{run['conclusion'] or '-'}, not green; "
                      "pick another commit or pass --allow-red")


def sample_for(label: str, runs: list[dict], repo: str | None, allow_red: bool) -> dict:
    if not runs:
        raise Refused(f"no workflow run found for {label}")
    for run in runs:
        check_green(run, allow_red)
        if run.get("attempt", 1) > 1:
            print(f"warning: run {run['databaseId']} is attempt {run['attempt']}; "
                  "its wall time includes the gap before the rerun", file=sys.stderr)
    shas = sorted({r["headSha"] for r in runs})
    return {"label": label, "sha": shas[0],
            "workflows": [measure_run(r, fetch_jobs(repo, r["databaseId"])) for r in runs]}


def cmd_record(args: argparse.Namespace) -> int:
    samples = []
    for sha in args.commit or []:
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise Refused(f"--commit needs the full 40-character sha, got {sha!r}")
        cmd = ["run", "list", "--commit", sha, "--limit", "100", "--json", RUN_FIELDS]
        runs = json.loads(gh(cmd + repo_args(args.repo)))
        if args.event:
            runs = [r for r in runs if r["event"] == args.event]
        # Newest run per (workflow, event): a re-triggered one replaces the older.
        newest = {}
        for run in sorted(runs, key=lambda r: r["createdAt"]):
            newest[(run["workflowName"], run["event"])] = run
        samples.append(sample_for(sha, list(newest.values()), args.repo, args.allow_red))
    for run_id in args.run or []:
        cmd = ["run", "view", str(run_id), "--json", RUN_FIELDS]
        run = json.loads(gh(cmd + repo_args(args.repo)))
        samples.append(sample_for(f"run {run_id}", [run], args.repo, args.allow_red))
    if not samples:
        raise Refused("give at least one --commit or --run")
    text = json.dumps({"schema": SCHEMA, "samples": samples}, indent=1) + "\n"
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    return 0


def summarise(recording: dict) -> dict:
    """{(workflow, event, scope, name): {metric: median over samples}}"""
    seen: dict = {}
    for sample in recording["samples"]:
        for flow in sample["workflows"]:
            base = (flow["workflow"], flow["event"])
            values = {base + ("workflow", ""): {
                "wall": flow["wall"], "runner": flow["runner"],
                "longest": max(j["minutes"] for j in flow["jobs"]),
                "wait": max(j["wait"] for j in flow["jobs"]),
                "jobs": len(flow["jobs"])}}
            sets: dict = {}
            for job in flow["jobs"]:
                values[base + ("job", job["name"])] = {"runner": job["minutes"], "wait": job["wait"]}
                sets.setdefault(job_set(job["name"]), []).append(job)
            for name, members in sets.items():
                values[base + ("set", name)] = {
                    "runner": sum(j["minutes"] for j in members),
                    "longest": max(j["minutes"] for j in members),
                    "wait": max(j["wait"] for j in members),
                    "jobs": len(members)}
            for key, metrics in values.items():
                for metric, value in metrics.items():
                    seen.setdefault(key, {}).setdefault(metric, []).append(value)
    return {key: {m: statistics.median(v) for m, v in metrics.items()}
            for key, metrics in seen.items()}


def load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as err:
        raise Refused(f"cannot read {path}: {err}") from err
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not data.get("samples"):
        raise Refused(f"{path} is not a schema {SCHEMA} recording with samples")
    return data


def label(key: tuple) -> str:
    workflow, event, scope, name = key
    head = f"{workflow} [{event}]"
    return head if scope == "workflow" else f"  {name}"


def selected(keys, jobs: bool) -> list:
    wanted = ("workflow", "job") if jobs else ("workflow", "set")
    return sorted((k for k in keys if k[2] in wanted), key=lambda k: (k[0], k[1], k[2] != "workflow", k[3]))


METRICS = ("wall", "runner", "longest", "wait", "jobs")


def cmd_show(args: argparse.Namespace) -> int:
    data = load(args.file)
    summary = summarise(data)
    print(f"median of {len(data['samples'])} sample(s), minutes")
    print("| workflow / job | " + " | ".join(METRICS) + " |")
    print("|---|" + "---:|" * len(METRICS))
    for key in selected(summary, args.jobs):
        row = summary[key]
        cells = ["-" if m not in row else f"{row[m]:.0f}" if m == "jobs" else f"{row[m]:.1f}"
                 for m in METRICS]
        print(f"| {label(key).replace('  ', '- ', 1)} | " + " | ".join(cells) + " |")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    before, after = summarise(load(args.before)), summarise(load(args.after))
    print("median minutes, before -> after (change)")
    for key in selected(set(before) | set(after), args.jobs):
        if key not in before or key not in after:
            print(f"{label(key)}: only in {'after' if key in after else 'before'}")
            continue
        parts = []
        for metric in METRICS:
            if metric in before[key] and metric in after[key]:
                a, b = before[key][metric], after[key][metric]
                pct = f", {100 * (b - a) / a:+.0f}%" if a else ""
                parts.append(f"{metric} {a:.1f} -> {b:.1f} ({b - a:+.1f}{pct})")
        print(f"{label(key)}: " + "; ".join(parts))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--commit", action="append")
    rec.add_argument("--run", action="append", type=int)
    rec.add_argument("--event", help="with --commit, keep only this event (push, pull_request)")
    rec.add_argument("--repo", help="owner/name; default: the current checkout's repository")
    rec.add_argument("--allow-red", action="store_true")
    rec.add_argument("--out")
    rec.set_defaults(func=cmd_record)
    show = sub.add_parser("show")
    show.add_argument("file")
    show.add_argument("--jobs", action="store_true", help="every job, not job sets")
    show.set_defaults(func=cmd_show)
    comp = sub.add_parser("compare")
    comp.add_argument("before")
    comp.add_argument("after")
    comp.add_argument("--jobs", action="store_true", help="every job, not job sets")
    comp.set_defaults(func=cmd_compare)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Refused as err:
        print(f"ci-timings: {err}", file=sys.stderr)
        return err.exit_code


if __name__ == "__main__":
    sys.exit(main())
