#!/usr/bin/env python3
"""The local gate's lint and test tools, from a venv pinned to what CI installs
(CLDDEV-235). The venv lives outside every git worktree.

Run: python3 scripts/gate-venv.py build [--set gate|lint]
     python3 scripts/gate-venv.py check [--set gate|lint] [--spec-only] [--workflows DIR]
     python3 scripts/gate-venv.py path TOOL
     python3 scripts/gate-venv.py run [--fallback] TOOL -- ARGS...

SETS is the spec. `check` compares it to every `pip install` line of
.github/workflows/*.yml (read as text) and the venv's installed versions to it.
A version change is a workflow edit plus the SETS row.

Location: $CREW_GATE_VENV_ROOT, else %LOCALAPPDATA% (Windows) or
${XDG_CACHE_HOME:-~/.cache}, then useful-claude-add-ons/gate-venvs/<set>-py<minor>.

Exit: 0 ok; 1 drift; 2 usage or a refused location; 77 could not tell or the
tool, interpreter or venv is missing (never a pass). `run` returns the tool's
own exit code. `run --fallback` with no venv runs this interpreter's copy and
says NOT PINNED on stderr.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
WORKFLOWS = os.path.join(REPO, ".github", "workflows")
LOCK = "gate-venv.lock.json"
EXIT_OK, EXIT_DRIFT, EXIT_USAGE, EXIT_UNKNOWN = 0, 1, 2, 77

_LINT = ("pylint~=4.0", "ruff~=0.16.0")
SETS = {
    # .github/workflows/pylint.yml
    "lint": {"python": "3.12", "requirements": _LINT},
    # .github/workflows/verify-gate.yml: a superset, and the default
    "gate": {"python": "3.12",
             "requirements": ("pytest~=8.0", "pytest-xdist", "pyyaml", "python-docx", "numpy",
                              "pillow", "requests", *_LINT, "markdown==3.11")},
}
DEFAULT_SET = "gate"
# A workflow that installs one of these must use the SETS specifier for it; one
# that SETS does not list at all is drift too.
WATCHED = ("ruff", "pylint", "pytest", "markdown", "mypy", "flake8", "black", "isort", "bandit")


class Unknown(Exception):
    """Could not tell: exit 77, never a pass."""


class Refused(Exception):
    """A venv location inside a checkout or worktree: exit 2."""


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def split_requirement(token: str):
    found = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?(.*)$", token)
    return (norm(found.group(1)), found.group(3).strip()) if found else None


# ---- what the workflows install -------------------------------------------

def _logical_lines(text: str):
    """(first line number, line) with trailing-backslash lines joined."""
    buffer, start = "", 0
    for number, line in enumerate(text.splitlines(), 1):
        start = start or number
        if line.rstrip().endswith("\\"):
            buffer += line.rstrip()[:-1] + " "
            continue
        yield start, buffer + line
        buffer, start = "", 0
    if buffer:
        yield start, buffer


def line_pins(line: str) -> list:
    """(name, specifier) for every package a `pip install` on this line names."""
    pins = []
    if line.lstrip().startswith("#"):
        return pins
    for found in re.finditer(r"\bpip3?\s+install\b", line):
        lexer = shlex.shlex(line[found.end():], posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        skip = False
        try:
            for token in lexer:
                if token and set(token) <= set(";&|"):
                    break
                if skip:
                    skip = False
                elif token in ("-r", "-c", "--requirement", "--constraint"):
                    skip = True
                elif not token.startswith("-"):
                    pin = split_requirement(token)
                    if pin:
                        pins.append(pin)
        except ValueError as exc:
            raise Unknown(f"cannot parse a pip install line: {line.strip()!r}: {exc}") from exc
    return pins


def workflow_pins(directory: str = WORKFLOWS) -> list:
    """(name, specifier, file, line) for every pip-installed package."""
    try:
        names = sorted(n for n in os.listdir(directory) if n.endswith((".yml", ".yaml")))
        pins = []
        for name in names:
            with open(os.path.join(directory, name), encoding="utf-8") as fh:
                for number, line in _logical_lines(fh.read()):
                    pins.extend((pkg, spec, name, number) for pkg, spec in line_pins(line))
    except (OSError, UnicodeDecodeError) as exc:
        raise Unknown(f"cannot read the workflows in {directory}: {exc}") from exc
    return pins


def spec_drift(directory: str = WORKFLOWS, sets: dict | None = None) -> list:
    """Problems between SETS and the workflows; raises Unknown when the
    workflows hold no watched pin at all."""
    sets = SETS if sets is None else sets
    watched = [p for p in workflow_pins(directory) if p[0] in WATCHED]
    if not watched:
        raise Unknown(f"no gate tool pip install found in {directory}")
    problems = []
    for name, spec, workflow, line in watched:
        ours = {}
        for set_name, entry in sets.items():
            for requirement in entry["requirements"]:
                pkg, want = split_requirement(requirement)
                if pkg == name:
                    ours[set_name] = want
        if not ours:
            problems.append(f"{workflow}:{line} installs {name}{spec}, which no set lists")
        for set_name, want in ours.items():
            if want != spec:
                problems.append(f"{workflow}:{line} installs {name}{spec or ' (unpinned)'}; "
                                f"set {set_name!r} says {name}{want or ' (unpinned)'}")
    return problems


# ---- versions --------------------------------------------------------------

def _release(text: str) -> list:
    if not re.fullmatch(r"\d+(\.\d+)*", text):
        raise Unknown(f"cannot compare version {text!r}")
    return [int(part) for part in text.split(".")]


def satisfies(version: str, specifier: str) -> bool:
    """Only the operators SETS uses (==, ~=, >=, <) on plain release numbers;
    anything else raises Unknown."""
    have = _release(version)
    for clause in filter(None, (c.strip() for c in specifier.split(","))):
        found = re.match(r"^(==|~=|>=|<)\s*(.+)$", clause)
        if not found:
            raise Unknown(f"cannot read specifier {clause!r}")
        op, want = found.group(1), _release(found.group(2))
        width = max(len(have), len(want))
        left = have + [0] * (width - len(have))
        right = want + [0] * (width - len(want))
        if op == "==" and left != right:
            return False
        if op == ">=" and left < right:
            return False
        if op == "<" and left >= right:
            return False
        if op == "~=":
            if len(want) < 2:
                raise Unknown(f"cannot read specifier {clause!r}")
            if left < right or left[:len(want) - 1] != want[:-1]:
                return False
    return True


# ---- location ---------------------------------------------------------------

def venv_root(env=None) -> str:
    env = os.environ if env is None else env
    if env.get("CREW_GATE_VENV_ROOT"):
        return os.path.abspath(env["CREW_GATE_VENV_ROOT"])
    if os.name == "nt":
        base = env.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    else:
        base = env.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "useful-claude-add-ons", "gate-venvs")


def venv_dir(set_name: str = DEFAULT_SET, env=None) -> str:
    return os.path.join(venv_root(env), f"{set_name}-py{SETS[set_name]['python']}")


def worktrees(repo: str = REPO) -> list:
    out = capture(["git", "-C", repo, "worktree", "list", "--porcelain"])
    return [repo] + [ln[len("worktree "):] for ln in out.splitlines() if ln.startswith("worktree ")]


def refuse_location(path: str, trees: list | None = None) -> None:
    trees = worktrees() if trees is None else trees
    target = os.path.normcase(os.path.realpath(path))
    for tree in trees:
        top = os.path.normcase(os.path.realpath(tree))
        if target == top or target.startswith(top.rstrip(os.sep) + os.sep):
            raise Refused(f"{path} is inside the checkout or worktree {tree}")


# ---- the venv ----------------------------------------------------------------

def capture(argv: list) -> str:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unknown(f"{argv[0]} could not run: {exc}") from exc
    if proc.returncode != 0:
        raise Unknown(f"{' '.join(argv[:4])} exit {proc.returncode}: {proc.stderr.strip()[-300:]}")
    return proc.stdout


def execute(argv: list) -> int:
    try:
        return subprocess.call(argv)
    except OSError as exc:
        print(f"gate-venv: {argv[0]} could not start: {exc}", file=sys.stderr)
        return EXIT_UNKNOWN


def tool_path(venv: str, tool: str) -> str | None:
    if os.name == "nt":
        full = os.path.join(venv, "Scripts", tool + ".exe")
    else:
        full = os.path.join(venv, "bin", tool)
    return os.path.abspath(full) if os.path.isfile(full) else None


def python_minor(argv: list) -> str:
    return capture([*argv, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"]).strip()


def installed(venv: str):
    """(python minor, {package: version}) of the venv."""
    python = tool_path(venv, "python")
    if python is None:
        raise Unknown(f"no venv at {venv} (python3 scripts/gate-venv.py build)")
    minor = python_minor([python])
    try:
        rows = json.loads(capture([python, "-m", "pip", "list", "--format", "json"]))
        packages = {norm(row["name"]): row["version"] for row in rows}
    except (ValueError, KeyError, TypeError) as exc:
        raise Unknown(f"unreadable pip list from {venv}: {exc}") from exc
    return minor, packages


def check_venv(venv: str, set_name: str = DEFAULT_SET):
    """(exit code, problems, {package: version}). Drift beats could-not-tell."""
    entry = SETS[set_name]
    try:
        minor, packages = installed(venv)
    except Unknown as exc:
        return EXIT_UNKNOWN, [str(exc)], {}
    drift, unknown = [], []
    if minor != entry["python"]:
        drift.append(f"venv python is {minor}, the spec says {entry['python']}")
    for requirement in entry["requirements"]:
        name, specifier = split_requirement(requirement)
        if name not in packages:
            drift.append(f"{name} is not installed")
            continue
        try:
            if specifier and not satisfies(packages[name], specifier):
                drift.append(f"{name} {packages[name]} does not satisfy {specifier}")
        except Unknown as exc:
            unknown.append(f"{name}: {exc}")
    code = EXIT_DRIFT if drift else EXIT_UNKNOWN if unknown else EXIT_OK
    return code, drift + unknown, packages


def find_python(minor: str) -> list:
    """An existing interpreter of that minor; nothing is downloaded."""
    candidates = [["py", f"-{minor}"]] if os.name == "nt" else []
    candidates += [[f"python{minor}"], [sys.executable], ["python3"], ["python"]]
    try:
        found = capture(["uv", "python", "find", "--no-python-downloads", minor]).strip()
        if found:
            candidates.append([found])
    except Unknown:
        pass
    for argv in candidates:
        try:
            if python_minor(argv) == minor:
                return argv
        except Unknown:
            continue
    raise Unknown(f"TOOL MISSING: python {minor}")


def build(set_name: str) -> int:
    entry = SETS[set_name]
    venv = venv_dir(set_name)
    refuse_location(venv)
    python = tool_path(venv, "python")
    have = None
    if python is not None:
        try:
            have = python_minor([python])
        except Unknown:
            have = None
    if have != entry["python"]:
        if os.path.isdir(venv) and os.listdir(venv) \
                and not os.path.isfile(os.path.join(venv, "pyvenv.cfg")):
            raise Refused(f"{venv} exists, is not empty and is not a venv")
        if execute([*find_python(entry["python"]), "-m", "venv", "--clear", venv]) != 0:
            raise Unknown(f"could not create the venv at {venv}")
        python = tool_path(venv, "python")
    if python is None or execute([python, "-m", "pip", "install", "--upgrade",
                                  *entry["requirements"]]) != 0:
        raise Unknown(f"pip install into {venv} failed")
    minor, packages = installed(venv)
    spec = json.dumps(entry, sort_keys=True).encode()
    text = json.dumps({"set": set_name, "python": minor, "packages": packages,
                       "spec_sha256": hashlib.sha256(spec).hexdigest(),
                       "built": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                      indent=2, sort_keys=True)
    tmp = os.path.join(venv, LOCK + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text + "\n")
    os.replace(tmp, os.path.join(venv, LOCK))
    code, problems, _ = check_venv(venv, set_name)
    for problem in problems:
        print(f"DRIFT {problem}")
    print(f"gate-venv: built {venv} (exit {code})")
    return code


def check(set_name: str, spec_only: bool, directory: str) -> int:
    code = EXIT_OK
    try:
        problems = spec_drift(directory)
        code = EXIT_DRIFT if problems else EXIT_OK
    except Unknown as exc:
        problems, code = [str(exc)], EXIT_UNKNOWN
    if not spec_only:
        venv = venv_dir(set_name)
        refuse_location(venv)
        venv_code, venv_problems, packages = check_venv(venv, set_name)
        problems += venv_problems
        if EXIT_DRIFT in (code, venv_code):
            code = EXIT_DRIFT
        else:
            code = max(code, venv_code)
        for name in ("ruff", "pylint", "pytest", "markdown"):
            if name in packages:
                print(f"gate-venv: {name} {packages[name]}")
    for problem in problems:
        print(f"DRIFT {problem}" if code == EXIT_DRIFT else problem)
    word = {EXIT_OK: "ok", EXIT_DRIFT: "DRIFT", EXIT_UNKNOWN: "COULD NOT TELL"}[code]
    print(f"gate-venv check{' --spec-only' if spec_only else ''}: {word}")
    return code


def run(tool: str, args: list, set_name: str, fallback: bool) -> int:
    venv = venv_dir(set_name)
    refuse_location(venv)
    if not os.path.isdir(venv):
        if not fallback:
            raise Unknown(f"no venv at {venv} (python3 scripts/gate-venv.py build)")
        print(f"gate-venv: NOT PINNED: no venv at {venv}, running this interpreter's {tool}",
              file=sys.stderr)
        if tool == "python":
            return execute([sys.executable, *args])
        try:
            capture([sys.executable, "-m", tool, "--version"])
        except Unknown:
            print(f"TOOL MISSING: {tool} is not importable by this python3, so the {tool} pass "
                  "DID NOT RUN. This is a missing tool, not a passing check and not a failing "
                  f"one. CI still runs it. Install {tool} to check locally.", file=sys.stderr)
            return EXIT_UNKNOWN
        return execute([sys.executable, "-m", tool, *args])
    code, problems, _ = check_venv(venv, set_name)
    if code != EXIT_OK:
        for problem in problems:
            print(f"gate-venv: {problem}", file=sys.stderr)
        print(f"gate-venv: {venv} is not what the spec says; run build", file=sys.stderr)
        return code
    full = tool_path(venv, tool)
    if full is None:
        raise Unknown(f"{tool} is not in {venv}")
    return execute([full, *args])


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    rest = []
    if "--" in argv:
        cut = argv.index("--")
        argv, rest = argv[:cut], argv[cut + 1:]
    ap = argparse.ArgumentParser(description="The local gate's pinned tool venv.")
    ap.add_argument("command", choices=("build", "check", "path", "run"))
    ap.add_argument("tool", nargs="?")
    ap.add_argument("--set", default=DEFAULT_SET, choices=sorted(SETS), dest="set_name")
    ap.add_argument("--spec-only", action="store_true", help="check: the spec only, no venv")
    ap.add_argument("--workflows", default=WORKFLOWS, help="check: workflow directory")
    ap.add_argument("--fallback", action="store_true", help="run: without a venv, run unpinned")
    args = ap.parse_args(argv)
    if (args.command in ("path", "run")) != (args.tool is not None):
        ap.error("path and run take one TOOL; build and check take none")
    try:
        if args.command == "build":
            return build(args.set_name)
        if args.command == "check":
            return check(args.set_name, args.spec_only, args.workflows)
        if args.command == "run":
            return run(args.tool, rest, args.set_name, args.fallback)
        venv = venv_dir(args.set_name)
        refuse_location(venv)
        full = tool_path(venv, args.tool)
        if full is None:
            raise Unknown(f"{args.tool} is not in {venv}")
        print(full)
        return EXIT_OK
    except Refused as exc:
        print(f"gate-venv: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except Unknown as exc:
        print(f"gate-venv: {exc}", file=sys.stderr)
        return EXIT_UNKNOWN


if __name__ == "__main__":
    sys.exit(main())
