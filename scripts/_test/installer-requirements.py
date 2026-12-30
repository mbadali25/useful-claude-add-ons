#!/usr/bin/env python3
"""Suite for section 1b of both installers (CLDDEV-336): Python and Rust are required.

The whole section, its final stop included, is cut out of the shipped
install-prerequisites.{sh,ps1} and run with PATH holding only stand-ins. A stand-in
"installs" by adding more stand-ins, so what each case checks is which commands were asked
for, what was printed, and whether the run went on.

Sabotage: each defect in DEFECTS goes into a copy of the section and must turn its case red.

Nothing is installed or downloaded and no real config is touched. A shell that is missing
is NOT RUN, which is not a pass.

Run: python3 scripts/_test/installer-requirements.py
"""
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLER = {"sh": os.path.join(SCRIPTS, "install-prerequisites.sh"),
             "ps1": os.path.join(SCRIPTS, "install-prerequisites.ps1")}
TOOLCHAIN = os.path.join(os.path.dirname(SCRIPTS), "rust", "crew-hook", "rust-toolchain.toml")
WINDOWS = os.name == "nt"

# argv: world directory, tool name, its arguments. world.json is {"says", "gives"}, both
# keyed by the start of a command line; the longest match wins. "says" is what to print,
# or an exit code; "gives" is what running it adds to "says".
STAND_IN = r'''
import json, os, sys
world, line = sys.argv[1], " ".join(sys.argv[2:])
path = os.path.join(world, "world.json")
with open(path, encoding="utf-8") as handle:
    state = json.load(handle)
with open(os.path.join(world, "log"), "a", encoding="utf-8") as handle:
    handle.write(line + "\n")
match = lambda table: max((key for key in table if (line + " ").startswith(key + " ")), key=len, default=None)
said = state["says"].get(match(state["says"]), 0)
key = match(state["gives"])
if key:
    sys.path.insert(0, world)
    import wrappers
    wrappers.add(world, state["gives"][key], "cargo/bin" if key == "rustup-init" else "bin")
if isinstance(said, str):
    print(said)
sys.exit(said if isinstance(said, int) else 0)
'''

WRAPPERS = r'''
import json, os, sys
def add(world, says, folder):
    path = os.path.join(world, "world.json")
    with open(path, encoding="utf-8") as handle:
        state = json.load(handle)
    state["says"].update(says)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle)
    os.makedirs(os.path.join(world, folder), exist_ok=True)
    python, root = sys.executable.replace("\\", "/"), world.replace("\\", "/")
    for name in {key.split()[0] for key in says}:
        texts = {"": '#!/bin/sh\nexec "%s" "%s/stand_in.py" "%s" %s "$@"\n' % (python, root, root, name)}
        if state["cmd"]:
            texts = {".cmd": '@"%s" "%s/stand_in.py" "%s" %s %%*\r\n' % (python, root, root, name)}
        for ending, text in texts.items():
            target = os.path.join(world, folder, name + ending)
            with open(target, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
            os.chmod(target, 0o755)
'''

RUST = {"rustc": "rustc 1.101.0 (abc 2026-11-01)", "cargo": "cargo 1.101.0"}
OLD_RUST = {"rustc": "rustc 1.70.0 (abc 2023-05-31)", "cargo": "cargo 1.70.0"}
# rustup with no toolchain: its proxies are on PATH and fail.
BARE_RUSTUP = {"rustup": "", "rustup run": 1, "rustc": 1, "cargo": 1}
TOOLCHAIN_STEPS = {"rustup toolchain install": {"rustup run": "cargo 1.101.0"}, "rustup default": RUST}
PYTHON = {"python3": "3.12.1"}
CC = {"cc": ""}
USER = {"id": "1000"}


def case(says, gives=None, *, on, has=(), asked=(), never=(), left="", twice=False, elevated=False,
         preference="Continue"):
    return {"says": says, "gives": gives or {}, "on": on, "has": has, "asked": asked, "never": never,
            "left": left, "twice": twice, "elevated": elevated, "preference": preference}


INSTALLS = ("install ","rustup-init", "rustup default", "apk add", "pacman")
CASES = {"sh": {
    "all present": case({**USER, **PYTHON, **RUST, **CC, "apt-get": 0}, on=True, never=INSTALLS, left="installed=0",
                        has=("SKIP: Python already installed (python3 3.12.1)",
                             "SKIP: Rust already installed (1.101.0)", "SKIP: C linker already installed")),
    "apt has rustup": case({**USER, **PYTHON, **CC, "apt-get": 0},
                           {"apt-get install -y rustup": BARE_RUSTUP, **TOOLCHAIN_STEPS}, on=True, twice=True,
                           left="installed=1", has=("OK: Rust installed (1.101.0)",),
                           asked=("apt-get update -y", "rustup toolchain install 1.101.0 --profile minimal",
                                  "rustup default 1.101.0")),
    "dnf packages rustup-init": case({**USER, **PYTHON, **CC, "dnf": 0},
                                     {"dnf install -y rustup": {"rustup-init": ""},
                                      "rustup-init": {"rustup": "", **RUST}}, on=True, left="installed=1",
                                     has=("PERSISTED", "cargo/bin"), never=("rustup default",),
                                     asked=("rustup-init -y --no-modify-path --profile minimal "
                                            "--default-toolchain 1.101.0",)),
    "dnf has only cargo": case({**USER, **PYTHON, **CC, "dnf": 0, "dnf install -y rustup": 1},
                               {"dnf install -y cargo": RUST}, on=True, left="installed=1"),
    "apt has no rustup": case({**USER, **PYTHON, **CC, "apt-get": 0, "apt-get install": 100}, on=False,
                              has=("Missing: Rust.", "https://rustup.rs"), never=("apt-get install -y cargo",)),
    "a failed refresh is not fatal": case({**USER, **PYTHON, **CC, "apt-get": 0, "apt-get update": 100},
                                          {"apt-get install -y rustup": {"rustup": "", **RUST}}, on=True,
                                          has=("apt-get update failed",)),
    "pacman without a partial upgrade": case({**USER, **RUST, **CC, "pacman": 0},
                                             {"pacman -S --needed --noconfirm python": PYTHON}, on=True,
                                             left="installed=1", never=("pacman -Sy",)),
    "Python missing": case({**USER, **RUST, **CC, "apt-get": 0}, {"apt-get install -y python3": PYTHON},
                           on=True, left="installed=1", has=("OK: Python installed (python3 3.12.1)",)),
    "Python too old": case({**USER, **RUST, **CC, "python3": "3.5.9", "apt-get": 0}, on=False,
                           has=("Missing: Python.",), asked=("apt-get install -y python3",)),
    "python3 does not start, python does": case({**USER, **RUST, **CC, "python3": 49, "python": "3.13.0"},
                                                on=True, has=("(python 3.13.0)",), never=INSTALLS),
    "a Rust from elsewhere is not replaced": case({**USER, **PYTHON, **CC, **OLD_RUST, "apt-get": 0}, on=False,
                                                  has=("version: 1.70.0", "Missing: Rust."), never=INSTALLS),
    "an old rustup default is kept": case({**USER, **PYTHON, **CC, **OLD_RUST, "rustup": "", "rustup run": 1},
                                          TOOLCHAIN_STEPS, on=True, twice=True, left="installed=1",
                                          has=("a rustup toolchain that is not the default",),
                                          asked=("rustup toolchain install 1.101.0",), never=("rustup default",)),
    "no package manager": case({**USER, **CC}, on=False, has=("Missing: Python Rust.",)),
    "linker installed": case({**USER, **PYTHON, **RUST, "apt-get": 0}, {"apt-get install -y gcc": CC}, on=True,
                             left="installed=1", asked=("apt-get install -y gcc libc6-dev",)),
    "linker missing does not stop": case({**USER, **PYTHON, **RUST}, on=True,
                                         has=("WARN: Rust cannot build anything yet",), left="note=Rust cannot"),
}, "ps1": {
    "all present": case({**PYTHON, **RUST, "winget": 0, "vswhere": "C:/VS"}, on=True, never=INSTALLS,
                        left="installed=0 note=|",
                        has=("SKIP: Python already installed (python3 3.12.1)",
                             "SKIP: Rust already installed (1.101.0)", "SKIP: C linker already installed (C:/VS)")),
    "winget installs both": case({"winget": 0, "vswhere": "C:/VS"},
                                 {"winget install --id Python.Python.3.13": {"python": "3.13.1"},
                                  "winget install --id Rustlang.Rustup": {"rustup": "", **RUST}},
                                 on=True, twice=True, left="installed=2", never=("choco", "rustup default"),
                                 asked=("--scope user", "--exact --source winget --silent")),
    "rustup without a toolchain": case({**PYTHON, **BARE_RUSTUP, "vswhere": "C:/VS"}, TOOLCHAIN_STEPS, on=True,
                                       left="installed=1", has=("OK: Rust installed (1.101.0)",),
                                       asked=("rustup toolchain install 1.101.0 --profile minimal",
                                              "rustup default 1.101.0")),
    "choco when elevated": case({**PYTHON, "winget": 1, "choco": 0, "vswhere": "C:/VS"},
                                {"choco install rustup.install -y": {"rustup": "", **RUST}}, on=True, elevated=True),
    "no choco when not elevated": case({**PYTHON, "winget": 1, "choco": 0}, on=False, never=("choco",),
                                       has=("Missing: Rust.", "https://rustup.rs")),
    "Python too old": case({**RUST, "python": "3.5.9", "winget": 0}, on=False, has=("Missing: Python.",)),
    "the Store's python is not one": case({**RUST, "python3": 49, "python": 49, "py": "3.13.0", "vswhere": "C:/VS"},
                                          on=True, has=("(py 3.13.0)",), never=INSTALLS),
    "a Rust from elsewhere is not replaced": case({**PYTHON, **OLD_RUST, "winget": 0}, on=False, never=INSTALLS,
                                                  has=("version: 1.70.0", "Missing: Rust.")),
    "an old rustup default is kept": case({**PYTHON, **OLD_RUST, "rustup": "", "rustup run": 1, "vswhere": "C:/VS"},
                                          TOOLCHAIN_STEPS, on=True, twice=True, left="installed=1",
                                          has=("a rustup toolchain that is not the default",),
                                          never=("rustup default",)),
    "nothing to install with": case({}, on=False, has=("Missing: Python Rust.",)),
    "stops whatever the caller's preference": case({**PYTHON}, on=False, preference="SilentlyContinue"),
    "no C++ build tools: reported only": case({**PYTHON, **RUST, "winget": 0, "vswhere": ""}, on=True, never=INSTALLS,
                                              has=("build tools were not found", "elevated prompt: winget install "
                                                   "--id Microsoft.VisualStudio.BuildTools"),
                                              left="note=Rust may not"),
    "no Visual Studio installer": case({**PYTHON, **RUST}, on=True, has=("build tools were not found",)),
    "vswhere fails": case({**PYTHON, **RUST, "vswhere": 3}, on=True, has=("could not be checked",)),
    "a windows-gnu Rust brings its linker": case({**PYTHON, **RUST, "rustc -vV": "host: x86_64-pc-windows-gnu"},
                                                 on=True, has=("comes with this Rust",), left="note=|"),
}}

# (what breaks, script, the case that must go red, text in the section, its replacement)
DEFECTS = [
    ("a missing requirement does not stop", "sh", "no package manager", "  exit 1\n", "  :\n"),
    ("another Rust is replaced", "sh", "a Rust from elsewhere is not replaced",
     "if have rustc || have cargo; then", "if false; then"),
    ("the user's default changes", "sh", "an old rustup default is kept",
     "rust_version >/dev/null || rustup", "rustup"),
    ("the version is not checked", "sh", "Python too old",
     'version_at_least "$ver" "$REQUIRED_PYTHON" &&', "true &&"),
    ("rustup-init is not run", "sh", "dnf packages rustup-init", "have rustup-init", "false"),
    ("a partial upgrade", "sh", "pacman without a partial upgrade", "pacman -S --needed", "pacman -Sy --needed"),
    ("a missing linker stops", "sh", "linker missing does not stop", '  warn "$LINKER_NOTE"', "  exit 1"),
    ("a missing requirement does not stop", "ps1", "nothing to install with", "    throw \"Stopping", "    \"Stopping"),
    ("a silenced throw goes on", "ps1", "stops whatever the caller's preference",
     "    return  # 'throw'", "    # 'throw'"),
    ("the exit code is ignored", "ps1", "vswhere fails", "if ($LASTEXITCODE -eq 0)", "if ($true)"),
    ("choco without elevation", "ps1", "no choco when not elevated", "$script:IsElevated -and ", ""),
    ("the user's default changes", "ps1", "an old rustup default is kept", "if (-not (Get-RustVersion))", "if ($true)"),
    ("a failed vswhere reads as none", "ps1", "vswhere fails", "if ($null -eq $where)", "if ($false)"),
]

SH_HEAD = r"""set -uo pipefail
%s
persist_path_entry() { echo "PERSISTED $1"; }
FAILED_STEPS=(); COUNT_INSTALLED=0; COUNT_SKIPPED=0
PATH="$(cd "$TEST_WORLD/bin" && pwd)"; export PATH
CARGO_HOME="${PATH%%/bin}/cargo"
"""
SH_TAIL = '\necho "CONTINUED installed=$COUNT_INSTALLED note=$LINKER_NOTE|"\n'
PS1_HEAD = r"""$script:PreviousErrorActionPreference = $env:TEST_PREFERENCE
$ErrorActionPreference = 'Stop'
$script:FailedSteps = @(); $script:Summary = [ordered]@{ Installed = 0; Updated = 0; Skipped = 0 }
$script:IsElevated = $env:TEST_ELEVATED -eq '1'
%s
function Sync-SessionEnvironment { }
function Get-StandInVsWhere { return $env:TEST_VSWHERE }
Set-Alias Get-VsWherePath Get-StandInVsWhere
$env:PATH = Join-Path $env:TEST_WORLD 'bin'
"""
PS1_TAIL = '\nWrite-Host "CONTINUED installed=$($script:Summary.Installed) note=$($script:LinkerNote)|"\n'
HELPERS = {"sh": ("step", "ok", "warn", "skip", "run_step", "as_root", "have", "uv_home_is_safe"),
           "ps1": ("Write-Step", "Write-Ok", "Write-Warn2", "Write-Skip", "Invoke-Step")}


def source(style):
    with open(INSTALLER[style], encoding="utf-8-sig") as handle:
        return handle.read()


def section(style):
    found = re.search(r"^# --- 1b\. .*?(?=^# --- 2\. )", source(style), re.M | re.S)
    if not found:
        raise RuntimeError(f"section 1b was not found in the .{style}")
    return found.group(0)


def helpers(style):
    text, found = source(style), []
    for name in HELPERS[style]:
        start = rf"^{name}\(\) *\{{" if style == "sh" else rf"^function {name} *\{{"
        match = re.search(start + r"[^\n]*\}$", text, re.M) or re.search(start + r".*?^\}$", text, re.M | re.S)
        if not match:
            raise RuntimeError(f"{name} was not found in the .{style}")
        found.append(match.group(0))
    return "\n".join(found)


def run(style, shell, wanted, body):
    """Every problem with this case, as text; none is a pass."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as world:
        cmd = style == "ps1" and WINDOWS
        for name, text in (("stand_in.py", STAND_IN), ("wrappers.py", WRAPPERS), ("log", ""),
                           ("world.json", json.dumps({"says": {}, "gives": wanted["gives"], "cmd": cmd}))):
            with open(os.path.join(world, name), "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
        names = {}
        exec(compile(WRAPPERS, "wrappers", "exec"), names)  # pylint: disable=exec-used
        names["add"](world, wanted["says"], "bin")
        sudo = os.path.join(world, "bin", "sudo")
        if style == "sh":
            with open(sudo, "w", encoding="utf-8", newline="\n") as handle:
                handle.write('#!/bin/sh\nexec "$@"\n')
            os.chmod(sudo, 0o755)
        head, tail = (SH_HEAD, SH_TAIL) if style == "sh" else (PS1_HEAD, PS1_TAIL)
        script = os.path.join(world, "case." + style)
        with open(script, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(head % helpers(style) + body + tail)
        env = {**os.environ, "TEST_WORLD": world.replace("\\", "/"), "HOME": world, "PYTHONDONTWRITEBYTECODE": "1",
               "CARGO_HOME": world.replace("\\", "/") + "/cargo", "XDG_CACHE_HOME": os.path.join(world, "cache"),
               "TEST_PREFERENCE": wanted["preference"], "TEST_ELEVATED": str(int(wanted["elevated"])),
               "TEST_VSWHERE": os.path.join(world, "bin", "vswhere.cmd" if cmd else "vswhere")}
        argv = [shell, script]
        if style == "ps1":
            argv = [shell, "-NoProfile", "-NonInteractive"] + (["-ExecutionPolicy", "Bypass"] if WINDOWS else [])
            argv += ["-File", script]

        def once():
            done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=300,
                                  check=False, env=env)
            text = re.sub(r"\x1b\[[0-9;]*m", "", (done.stdout + done.stderr).decode(errors="replace"))
            with open(os.path.join(world, "log"), encoding="utf-8") as handle:
                return done.returncode, text, handle.read()

        code, text, log = once()
        # 5.1 wraps an error at the console's width.
        flat = re.sub(r"\s+", " ", text)
        wrong = []
        if ("CONTINUED" in text) != wanted["on"]:
            wrong.append("went on" if "CONTINUED" in text else "stopped")
        # A silenced throw cannot set an exit code; not going on is all that case can show.
        if (code == 0) != wanted["on"] and wanted["preference"] == "Continue":
            wrong.append(f"exit {code}")
        wrong += [f"not printed: {part}" for part in wanted["has"] + (wanted["left"],) if part not in flat]
        wrong += [f"not asked for: {part}" for part in wanted["asked"] if part not in log]
        wrong += [f"asked for: {part}" for part in wanted["never"] if part in log]
        if wanted["twice"]:
            os.remove(os.path.join(world, "log"))
            _, again, log = once()
            wrong += [f"second run asked for: {part}" for part in INSTALLS if part in log]
            if again.count("already installed") != 3 or "CONTINUED installed=0" not in again:
                wrong.append("the second run did not find all three already installed")
        return wrong + ([f"output: {text}", f"log: {log}"] if wrong else [])


def shells():
    found, missing = {}, []
    if WINDOWS:
        bash = next((path for path in (r"C:\Program Files\Git\bin\bash.exe",
                                       r"C:\Program Files\Git\usr\bin\bash.exe") if os.path.exists(path)), None)
    else:
        bash = shutil.which("bash")
    pwsh = shutil.which("pwsh") or next(
        (path for path in ("/snap/bin/pwsh", r"C:\Program Files\PowerShell\7\pwsh.exe") if os.path.exists(path)), None)
    wanted = [("bash", "sh", bash), ("pwsh", "ps1", pwsh)]
    if WINDOWS:
        wanted.append(("powershell 5.1", "ps1", shutil.which("powershell")))
    for label, style, shell in wanted:
        if shell:
            found[label] = (style, shell)
        else:
            missing.append(label)
    return found, missing


def pair_problems():
    """What has to be equal in the two scripts, read from their text."""
    names = {"sh": ("REQUIRED_PYTHON", "REQUIRED_RUST", "RUST_TOOLCHAIN"),
             "ps1": (r"\$script:RequiredPython", r"\$script:RequiredRust", r"\$script:RustToolchain")}
    values, titles, stops = {}, {}, {}
    for style in ("sh", "ps1"):
        text = section(style)
        values[style] = [re.search(rf"^{name} ?= ?[\"']([^\"']+)", text, re.M).group(1) for name in names[style]]
        titles[style] = [title.split(" $")[0] for title in
                         re.findall(r'^(?:run_step|Invoke-Step) "([^"]+)"', text, re.M)]
        stop = re.search(r"Stopping: .*? re-run\.", text).group(0)
        stops[style] = re.sub(r"%s|\$\(.*?\)(?=\. Nothing)", "<names>", stop)
    problems = [f"the pair differs in its {what}: {both}" for what, both in
                (("versions", values), ("step titles", titles), ("stop message", stops))
                if both["sh"] != both["ps1"]]
    if len(titles["sh"]) != 3:
        problems.append(f"expected three steps: {titles['sh']}")
    with open(TOOLCHAIN, encoding="utf-8") as handle:
        channel = re.search(r'^channel = "([^"]+)"', handle.read(), re.M).group(1)
    if values["sh"][2] != channel:
        problems.append(f"the toolchain is {values['sh'][2]} but rust-toolchain.toml pins {channel}")
    return problems


def main():
    failed = pair_problems()
    passed = 0 if failed else 1
    found, missing = shells()
    jobs = []
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for label, (style, shell) in found.items():
            body = section(style)
            for name, wanted in CASES[style].items():
                jobs.append((f"{label}: {name}", False, pool.submit(run, style, shell, wanted, body)))
        for what, style, name, old, new in DEFECTS:
            body = section(style)
            if body.count(old) != 1:
                failed.append(f"sabotage '{what}' (.{style}): its text is not in the section exactly once")
                continue
            shell = next((shell for kind, shell in found.values() if kind == style), None)
            if shell:
                jobs.append((f"sabotage '{what}' (.{style})", True,
                             pool.submit(run, style, shell, CASES[style][name], body.replace(old, new))))
        for label, sabotage, job in jobs:
            wrong = job.result()
            if bool(wrong) == sabotage:
                passed += 1
            else:
                failed.append(f"{label}: " + ("no case went red" if sabotage else "\n    ".join(wrong)))
    for line in failed:
        print("FAIL " + line)
    for label in missing:
        print("NOT RUN " + label)
    print(f"\ninstaller-requirements: {passed} passed, {len(failed)} failed, {len(missing)} not run")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
