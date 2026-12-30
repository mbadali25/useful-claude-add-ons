#!/usr/bin/env python3
"""Time crew's ported hooks: old shell version against the current route. Stdlib only.

    python harness_bench.py [--repo DIR] [--old REF] [--new REF] [--runs N] [--bash PATH]

Needs git and bash, and a clone that has both commits (git fetch first). Installs nothing.

old = `bash <hook>.sh` from the OLD commit.
new = what the NEW commit's dispatcher starts for that hook: on Windows, the Python file
      named in crew_hook.DIRECT when it has a row there; otherwise (and on Linux/macOS)
      `bash <hook>.sh` from the NEW commit.
The dispatcher's and launcher's own start-up is NOT included: it is the same place in both.

Isolation: both commits are exported into a temp folder; HOME, USERPROFILE, APPDATA, TMPDIR
and CLAUDE_PROJECT_DIR point inside it; CREW_*, CLAUDE_*, TMUX and similar are removed. The
throwaway project has a .crew/config.json with no verify map and notify off. verify-gate is
never run. Each side gets its own copy of the project.
"""
import argparse
import io
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time

OLD_DEFAULT = "2d128cc4e"  # main before the Python-port epic (CLDDEV-330), 2026-12-24
NEW_DEFAULT = "bc973c537"  # origin/main, 2026-12-30
HOOKS = "plugin/crew/hooks"
SCRIPTS = HOOKS + "/scripts"

PORTED = "ported"  # body moved from shell to Python between the two commits
ROUTE = "guard"    # decision was already Python at OLD; NEW may skip the wrapper (Windows)

# name, group, extra args, payload builder
ITEMS = [
    ("handoff-read", PORTED, [], lambda p, t: dict(hook_event_name="SessionStart", source="startup")),
    ("handoff-write", PORTED, [], lambda p, t: dict(hook_event_name="PreCompact", trigger="manual",
                                                    transcript_path=t)),
    ("notify", PORTED, ["hook"], lambda p, t: dict(hook_event_name="Notification", message="bench")),
    ("context-watch", PORTED, [], lambda p, t: dict(hook_event_name="Stop", stop_hook_active=False,
                                                    transcript_path=t)),
    ("platform-sync", ROUTE, [], lambda p, t: dict(hook_event_name="SessionStart", source="startup")),
    ("crew-context", ROUTE, [], lambda p, t: dict(hook_event_name="SessionStart", source="startup")),
    ("approval-hook", ROUTE, [], lambda p, t: dict(hook_event_name="UserPromptSubmit",
                                                   prompt="approve nothing, benchmark only")),
    ("promote-gate", ROUTE, [], lambda p, t: tool("Bash", command="echo hello")),
    ("cloud-guard", ROUTE, [], lambda p, t: tool("Bash", command="echo hello")),
    ("env-guard", ROUTE, [], lambda p, t: tool("Bash", command="echo hello")),
    ("scope-guard", ROUTE, [], lambda p, t: tool("Bash", command="echo hello")),
    ("role-write-guard", ROUTE, [], lambda p, t: tool("Write", file_path=os.path.join(p, "a.txt"),
                                                      content="x")),
    ("completion-audit", ROUTE, [], lambda p, t: dict(hook_event_name="Stop", stop_hook_active=False)),
]


def tool(name, **tool_input):
    return dict(hook_event_name="PreToolUse", tool_name=name, tool_input=tool_input)


def find_bash(given):
    if given:
        return given
    if os.name == "nt":  # never System32\bash.exe, which is WSL
        where = os.path.dirname(shutil.which("git") or "")
        for _ in range(4):
            candidate = os.path.join(where, "bin", "bash.exe")
            if os.path.isfile(candidate):
                return candidate
            where = os.path.dirname(where)
        sys.exit("Git Bash not found; pass --bash")
    return shutil.which("bash") or sys.exit("bash not found; pass --bash")


def export(repo, ref, dest):
    # the whole plugin: hooks import modules from its skills folders
    data = subprocess.run(["git", "-C", repo, "archive", ref, "plugin/crew"],
                          check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extractall(dest, filter="data")
        else:
            tar.extractall(dest)


def direct_table(scripts):
    """crew_hook.DIRECT of the NEW export, read in a child so nothing is imported here."""
    code = ("import sys,json; sys.path.insert(0, sys.argv[1]); import crew_hook as h; "
            "print(json.dumps({k:[v.module,list(v.args),dict(v.env),"
            "list(getattr(v,'flags',None) or getattr(v,'interp',None) or [])] for k,v in h.DIRECT.items()}))")
    out = subprocess.run([sys.executable, "-B", "-c", code, scripts], check=True, capture_output=True, text=True)
    table = json.loads(out.stdout)
    for name in ("handoff-read.sh", "handoff-write.sh"):  # crew_hook._ISOLATED
        if name in table and not table[name][3]:
            table[name][3] = ["-I", "-X", "utf8"]
    return table


def clean_env(root):
    drop = ("CREW_", "CLAUDE", "ANTHROPIC_", "TMUX", "STY", "WINDOWID", "ZELLIJ", "KITTY_", "WEZTERM_")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(drop)}
    home = os.path.join(root, "home")
    tmp = os.path.join(root, "tmp")
    for folder in (home, tmp):
        os.makedirs(folder, exist_ok=True)
    env.update(HOME=home, USERPROFILE=home, APPDATA=os.path.join(home, "appdata"),
               LOCALAPPDATA=os.path.join(home, "localappdata"), CODEX_HOME=os.path.join(home, ".codex"),
               HOMEDRIVE=os.path.splitdrive(home)[0], HOMEPATH=os.path.splitdrive(home)[1],
               XDG_CONFIG_HOME=os.path.join(home, ".config"), XDG_CACHE_HOME=os.path.join(home, ".cache"),
               XDG_DATA_HOME=os.path.join(home, ".local", "share"),
               XDG_STATE_HOME=os.path.join(home, ".local", "state"),
               TMPDIR=tmp, TMP=tmp, TEMP=tmp, GIT_CONFIG_NOSYSTEM="1",
               CREW_PYTHON=sys.executable.replace("\\", "/"))
    env.pop("GIT_CONFIG_GLOBAL", None)
    for folder in ("LOCALAPPDATA", "CODEX_HOME"):
        os.makedirs(env[folder], exist_ok=True)
    return env


def make_project(path, env):
    os.makedirs(os.path.join(path, ".crew"))
    os.makedirs(os.path.join(path, ".work"))
    write(os.path.join(path, ".crew", "config.json"), json.dumps({"notify": {"provider": "none"}}))
    write(os.path.join(path, ".work", "HANDOFF.md"), "# Handoff\n\nbenchmark\n")
    write(os.path.join(path, "a.txt"), "a\n")
    write(os.path.join(path, "transcript.jsonl"),
          json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}) + "\n")
    for args in (["init", "-q"], ["add", "a.txt"],
                 ["-c", "user.name=bench", "-c", "user.email=bench@example.invalid",
                  "-c", "commit.gpgsign=false", "commit", "-q", "-m", "bench"]):
        subprocess.run(["git", "-C", path] + args, check=True, capture_output=True, env=env)


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def once(argv, payload, env, cwd):
    start = time.perf_counter()
    done = subprocess.run(argv, input=payload, env=env, cwd=cwd, capture_output=True, timeout=180, check=False)
    return (time.perf_counter() - start) * 1000, done.returncode, done.stderr


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    ap.add_argument("--old", default=OLD_DEFAULT)
    ap.add_argument("--new", default=NEW_DEFAULT)
    ap.add_argument("--runs", type=int, default=15)
    ap.add_argument("--bash")
    ap.add_argument("--keep", action="store_true", help="keep the temp folder")
    args = ap.parse_args()
    bash = find_bash(args.bash)
    root = tempfile.mkdtemp(prefix="harness-bench-")
    try:
        env = clean_env(root)
        trees = {}
        for side, ref in (("old", args.old), ("new", args.new)):
            export(args.repo, ref, os.path.join(root, side))
            trees[side] = os.path.join(root, side, *SCRIPTS.split("/"))
        direct = direct_table(trees["new"])
        sha = {r: subprocess.run(["git", "-C", args.repo, "log", "-1", "--format=%h %cs", r], check=True,
                                 capture_output=True, text=True).stdout.strip() for r in (args.old, args.new)}
        print(f"host {platform.node()} | {platform.platform()} | {os.cpu_count()} CPUs | "
              f"python {platform.python_version()}")
        print(f"bash {bash}")
        print(f"old {sha[args.old]} | new {sha[args.new]} | runs {args.runs} (+1 warm-up) | "
              f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")
        print(f"{'item':18} {'group':7} {'new route':10} {'old ms':>8} {'new ms':>8} {'new/old':>8}  exit old/new")
        notes = []
        for name, group, extra, build in ITEMS:
            script = name + ".sh"
            sides = {}
            for side in ("old", "new"):
                if not os.path.isfile(os.path.join(trees[side], script)):
                    break
                project = os.path.join(root, f"proj-{name}-{side}")
                make_project(project, env)
                transcript = os.path.join(project, "transcript.jsonl")
                payload = dict(build(project, transcript), session_id="bench", cwd=project)
                penv = dict(env, CLAUDE_PROJECT_DIR=project, CLAUDE_PLUGIN_ROOT=os.path.join(root, side, *HOOKS.split("/")[:2]))
                argv = [bash, os.path.join(trees[side], script).replace("\\", "/")] + extra
                route = "bash"
                if side == "new" and os.name == "nt" and script in direct:
                    module, margs, menv, flags = direct[script]
                    argv = [sys.executable] + flags + [os.path.join(trees[side], module)] + margs + extra
                    penv.update(menv)
                    route = "python"
                    if script == "platform-sync.sh":
                        penv["MSYSTEM"] = "MINGW64"
                sides[side] = (argv, json.dumps(payload).encode(), penv, project, route)
            if len(sides) != 2:
                print(f"{name:18} missing in one commit, skipped")
                continue
            times, codes, errs = {"old": [], "new": []}, {"old": set(), "new": set()}, {}
            for i in range(args.runs + 1):
                for side in (("old", "new") if i % 2 else ("new", "old")):
                    argv, payload, penv, project, _route = sides[side]
                    ms, code, err = once(argv, payload, penv, project)
                    codes[side].add(code)
                    if code != 0 and err:
                        errs[side] = err.decode("utf-8", "replace").strip().splitlines()[-1][:300]
                    if i:
                        times[side].append(ms)
            old, new = statistics.median(times["old"]), statistics.median(times["new"])
            exits = "/".join(",".join(map(str, sorted(codes[s]))) for s in ("old", "new"))
            print(f"{name:18} {group:7} {sides['new'][4]:10} {old:8.0f} {new:8.0f} {new / old:8.2f}  {exits}")
            notes += [f"  {name} {side} stderr: {text}" for side, text in errs.items()]
        if notes:
            print("non-zero exits (their timings may not compare):")
            print("\n".join(notes))
    finally:
        if args.keep:
            print("kept", root)
        else:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
