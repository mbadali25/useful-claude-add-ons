#!/usr/bin/env python3
"""The local gate's lint and test tools, from a venv pinned to what CI installs
(CLDDEV-235). The venv lives outside every git worktree.

Run: python3 scripts/gate-venv.py build [--set gate|lint]
     python3 scripts/gate-venv.py check [--set gate|lint] [--spec-only] [--workflows DIR]
     python3 scripts/gate-venv.py path TOOL
     python3 scripts/gate-venv.py run [--fallback] TOOL -- ARGS...

SETS is the spec. `check` compares it to every install in
.github/workflows/*.yml (read as text: pip, uv, pipx, uvx, ruff-action, and the
files `-r` names, relative to the repo root), its python to the setup-python of
the set's own workflow, and the venv's installed versions and build record to it.
A version change is a workflow edit plus the SETS row. `build` holds a lock
beside the venv; a second build exits 77.

Location: $CREW_GATE_VENV_ROOT, else %LOCALAPPDATA% (Windows) or
${XDG_CACHE_HOME:-~/.cache}, then useful-claude-add-ons/gate-venvs/<set>-py<minor>.

Exit: 0 ok; 1 drift; 2 usage or a refused location; 77 could not tell or the
tool, interpreter or venv is missing (never a pass). `run` returns the tool's
own exit code. `run --fallback` with no venv runs this interpreter's copy. If
this interpreter matches the pins (CI's own venv does) the tool's code stands;
otherwise it says NOT PINNED on stderr and a clean run exits 77, never 0.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata

if os.name == "nt":
    import msvcrt
else:
    import fcntl

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
WORKFLOWS = os.path.join(REPO, ".github", "workflows")
LOCK = "gate-venv.lock.json"
EXIT_OK, EXIT_DRIFT, EXIT_USAGE, EXIT_UNKNOWN = 0, 1, 2, 77

_LINT = ("pylint~=4.0", "ruff~=0.16.0")
SETS = {
    "lint": {"workflow": "pylint.yml", "python": "3.12", "requirements": _LINT},
    # a superset, and the default
    "gate": {"workflow": "verify-gate.yml", "python": "3.12",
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


_INSTALL = r"\b(?:pip3?\s+install|pipx\s+install|uv\s+tool\s+install|(uvx|pipx\s+run))(?=\s)"


def line_pins(line: str, includes: list | None = None) -> list:
    """(name, specifier) for every package an install on this line names. The
    files `-r` names go to `includes`."""
    pins = []
    includes = [] if includes is None else includes
    if line.lstrip().startswith("#"):
        return pins
    if re.search(r"\buses:\s*\S*/ruff-action@", line):
        pins.append(("ruff", " (by ruff-action, not comparable)"))
    for found in re.finditer(_INSTALL, line):
        lexer = shlex.shlex(line[found.end():], posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        option = None
        try:
            for token in lexer:
                if token and set(token) <= set(";&|"):
                    break
                if option:
                    if option in ("-r", "--requirement"):
                        includes.append(token)
                    elif option == "--from":
                        pins.extend(filter(None, [split_requirement(token)]))
                        break
                    option = None
                elif token in ("-r", "-c", "--requirement", "--constraint", "--from"):
                    option = token
                elif token.startswith("--requirement="):
                    includes.append(token.partition("=")[2])
                elif token.startswith("-r") and len(token) > 2:
                    includes.append(token[2:])
                elif not token.startswith("-"):
                    pin = split_requirement(token)
                    if pin:
                        pins.append(pin)
                    if found.group(1):  # uvx / pipx run: the rest are the tool's arguments
                        break
        except ValueError as exc:
            raise Unknown(f"cannot parse an install line: {line.strip()!r}: {exc}") from exc
    return pins


def requirement_pins(path: str, seen: set) -> list:
    """(name, specifier, file, line) of a requirements file and those it includes."""
    path = os.path.normpath(path)
    if path in seen:
        return []
    seen.add(path)
    try:
        with open(path, encoding="utf-8") as fh:
            lines = list(_logical_lines(fh.read()))
    except (OSError, UnicodeDecodeError) as exc:
        raise Unknown(f"cannot read the requirements file {path}: {exc}") from exc
    pins = []
    for number, line in lines:
        text = re.split(r"(?:^|\s)#", line)[0].strip()
        nested = re.match(r"^(?:-r|--requirement)(?:\s*=\s*|\s*)(\S+)$", text)
        if nested:
            pins.extend(requirement_pins(os.path.join(os.path.dirname(path), nested.group(1)), seen))
        elif text and not text.startswith("-"):
            pin = split_requirement("".join(text.split(";")[0].split(" --")[0].split()))
            if pin:
                pins.append((*pin, os.path.basename(path), number))
    return pins


def workflow_pins(directory: str = WORKFLOWS) -> list:
    """(name, specifier, file, line) for every installed package. `-r` paths are
    relative to the repo root, two levels above `directory`."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(directory)))
    try:
        names = sorted(n for n in os.listdir(directory) if n.endswith((".yml", ".yaml")))
        pins = []
        for name in names:
            with open(os.path.join(directory, name), encoding="utf-8") as fh:
                for number, line in _logical_lines(fh.read()):
                    includes = []
                    pins.extend((pkg, spec, name, number)
                                for pkg, spec in line_pins(line, includes))
                    for include in includes:
                        pins.extend(requirement_pins(os.path.join(root, include), set()))
    except (OSError, UnicodeDecodeError) as exc:
        raise Unknown(f"cannot read the workflows in {directory}: {exc}") from exc
    return pins


def python_drift(directory: str, sets: dict) -> list:
    """Each set's python must be one its workflow hands to setup-python."""
    problems = []
    for set_name, entry in sets.items():
        path = os.path.join(directory, entry["workflow"])
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except FileNotFoundError as exc:
            if os.path.abspath(directory) != os.path.abspath(WORKFLOWS):
                continue  # a --workflows fixture need not hold every workflow
            raise Unknown(f"set {set_name!r}: no workflow {path}") from exc
        except (OSError, UnicodeDecodeError) as exc:
            raise Unknown(f"cannot read {path}: {exc}") from exc
        found = set()
        for value in re.findall(r"(?m)^\s*python-version:(.*)$", text):
            if "${{" not in value:
                found.update(re.findall(r"\d+\.\d+", value))
        if entry["python"] not in found:
            problems.append(f"{entry['workflow']} sets up python {', '.join(sorted(found)) or '?'}; "
                            f"set {set_name!r} says python {entry['python']}")
    return problems


def spec_drift(directory: str = WORKFLOWS, sets: dict | None = None) -> list:
    """Problems between SETS and the workflows; raises Unknown when the
    workflows hold no watched pin at all."""
    sets = SETS if sets is None else sets
    watched = [p for p in workflow_pins(directory) if p[0] in WATCHED]
    if not watched:
        raise Unknown(f"no gate tool pip install found in {directory}")
    problems = python_drift(directory, sets)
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


def spec_sha256(set_name: str) -> str:
    entry = {key: SETS[set_name][key] for key in ("python", "requirements")}
    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()


def running_python() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}"


def running_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def running_drift(tool: str) -> list:
    """How this interpreter differs from the lint pins for `tool` (for anything
    else, such as `python`, all of them). Empty means pinned."""
    entry = SETS["lint"]
    wanted = dict(split_requirement(r) for r in entry["requirements"])
    if tool in wanted:
        wanted = {tool: wanted[tool]}
    problems = []
    if running_python() != entry["python"]:
        problems.append(f"python is {running_python()}, the spec says {entry['python']}")
    for name, specifier in wanted.items():
        have = running_version(name)
        try:
            if have is None or not satisfies(have, specifier):
                problems.append(f"{name} {have or 'not installed'} does not satisfy {specifier}")
        except Unknown as exc:
            problems.append(f"{name}: {exc}")
    return problems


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
    try:
        with open(os.path.join(venv, LOCK), encoding="utf-8") as fh:
            built = json.load(fh)["spec_sha256"]
        if built != spec_sha256(set_name):
            drift.append(f"the venv was built from another {set_name!r} spec; run build")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        unknown.append(f"no readable build record ({LOCK}); run build: {exc}")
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


@contextlib.contextmanager
def build_lock(venv: str):
    """One build per venv. The file sits beside the venv because --clear empties
    it; the OS drops the lock if the builder dies."""
    path = venv + ".lock"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.seek(0)
        try:
            if os.name == "nt":
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Unknown(f"another build holds {path}; run again when it ends: {exc}") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def build(set_name: str) -> int:
    venv = venv_dir(set_name)
    refuse_location(venv)
    with build_lock(venv):
        return build_locked(set_name, venv)


def build_locked(set_name: str, venv: str) -> int:
    entry = SETS[set_name]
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
    text = json.dumps({"set": set_name, "python": minor, "packages": packages,
                       "spec_sha256": spec_sha256(set_name),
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


def run_unpinned(tool: str, args: list, venv: str) -> int:
    """This interpreter's copy. A clean run is a pass only when it matches the pins."""
    if tool != "python":
        try:
            capture([sys.executable, "-m", tool, "--version"])
        except Unknown:
            print(f"TOOL MISSING: {tool} is not importable by this python3, so the {tool} pass "
                  "DID NOT RUN. This is a missing tool, not a passing check and not a failing "
                  f"one. CI still runs it. Install {tool} to check locally.", file=sys.stderr)
            return EXIT_UNKNOWN
    problems = running_drift(tool)
    if problems:
        print(f"gate-venv: NOT PINNED: no venv at {venv}; {'; '.join(problems)}", file=sys.stderr)
    else:
        print(f"gate-venv: no venv at {venv}; this interpreter matches the pins", file=sys.stderr)
    argv = [sys.executable, *args] if tool == "python" else [sys.executable, "-m", tool, *args]
    code = execute(argv)
    if code == EXIT_OK and problems:
        print(f"gate-venv: NOT PINNED: {tool} found nothing, but this is not a pass (exit "
              f"{EXIT_UNKNOWN}); run python3 scripts/gate-venv.py build", file=sys.stderr)
        return EXIT_UNKNOWN
    return code


def run(tool: str, args: list, set_name: str, fallback: bool) -> int:
    venv = venv_dir(set_name)
    refuse_location(venv)
    if not os.path.isdir(venv):
        if not fallback:
            raise Unknown(f"no venv at {venv} (python3 scripts/gate-venv.py build)")
        return run_unpinned(tool, args, venv)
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
