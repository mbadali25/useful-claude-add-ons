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
# Where the crate is, and where CLDDEV-404 moves it to. The move may not change this file.
TOOLCHAIN_PLACES = (("rust", "crew-hook"), ("plugin", "crew", "hooks", "native", "crew-hook"))
WINDOWS = os.name == "nt"

# argv: world directory, tool name, its arguments. world.json is {"says", "gives"}, both
# keyed by the start of a command line; the longest match wins. "says" is what to print,
# or an exit code; "gives" is what running it adds to "says". A name starting with ~ is the
# program of that name in the world's cargo/bin, which is not on PATH. curl and wget write a
# rustup-init that is a stand-in too; the digest it "has" is what the case's sha256sum says.
STAND_IN = r'''
import json, os, sys
world, line = sys.argv[1], " ".join(sys.argv[2:])
path = os.path.join(world, "world.json")
with open(path, encoding="utf-8") as handle:
    state = json.load(handle)
with open(os.path.join(world, "log"), "a", encoding="utf-8") as handle:
    handle.write(line + "\n")
if sys.argv[2] in ("curl", "wget"):
    sys.path.insert(0, world)
    import wrappers
    wrappers.put(world, sys.argv[max(sys.argv.index(flag) for flag in ("-o", "-O") if flag in sys.argv) + 1],
                 "rustup-init", False)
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
    os.makedirs(os.path.join(world, "cargo", "bin"), exist_ok=True)
    for name in {key.split()[0] for key in says}:
        where = "cargo/bin" if name.startswith("~") else folder
        put(world, os.path.join(world, where, name.lstrip("~")), name, state["cmd"])
def put(world, target, name, cmd):
    python, root = sys.executable.replace("\\", "/"), world.replace("\\", "/")
    text = '#!/bin/sh\nexec "%s" "%s/stand_in.py" "%s" "%s" "$@"\n' % (python, root, root, name)
    if cmd:
        target, text = target + ".cmd", '@"%s" "%s/stand_in.py" "%s" "%s" %%*\r\n' % (python, root, root, name)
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
# rustup beside an older Rust that is ahead of it on PATH.
HIDDEN_RUSTUP = {"~rustup": "", "~rustc": RUST["rustc"], "~cargo": RUST["cargo"]}
USER = {"id": "1000", "uname -s": "Linux", "uname -m": "x86_64", "ldd": "ldd (GNU libc) 2.36"}
# The sha256 rustup publishes for 1.29.4, written out again here: a pin that changes in only
# one place is a failure.
PINS = {"x86_64-unknown-linux-gnu": "dd881cd289f588cae10e098b675fe77e2dc66cba7246a2ef2381f33a0f363c13",
        "aarch64-unknown-linux-gnu": "62688ed6e38d7331725d3d7d6029811188350be85d74f07f6edf22929a8a9125",
        "x86_64-unknown-linux-musl": "a397e77f0ad7c5238e11a33ac1b3dfe93afe226fe58eea5193b137046c9e1fce",
        "aarch64-unknown-linux-musl": "d1a89ace81f633bc00a712e34a95fb4131609ac7f1f1719657742709b18116c7",
        "x86_64-apple-darwin": "f97e49b1b02ec47930267463c8f1167971e1cef8b664ef98eabb891cdd420d40",
        "aarch64-apple-darwin": "217d1f3386b158fa54c14e234bf59b060abfb955d511e2603e94ace0467796f8",
        "x86_64-pc-windows-msvc": "0dc87b5146cae6cc2f7dd73ba0c44d5937cdbb50b3937d6a5bb3b9a8f303876b",
        "aarch64-pc-windows-msvc": "0d1c9c7694cc96d5d578fbc014b0dad3ee9672759a8647e2db36198ba9fa8297"}
ARCHIVE = "https://static.rust-lang.org/rustup/archive/1.29.4/"
RUSTUP_INIT = {"rustup-init": {"rustup": "", **RUST}}


def download(target, tool="curl"):
    """A machine that can fetch rustup-init and gets the file pinned for target."""
    return {tool: "", "sha256sum": PINS[target] + "  rustup-init"}


def case(says, gives=None, *, on, has=(), asked=(), never=(), left="", twice=False, elevated=False,
         preference="Continue", absent=()):
    return {"says": says, "gives": gives or {}, "on": on, "has": has, "asked": asked, "never": never,
            "left": left, "twice": twice, "elevated": elevated, "preference": preference, "absent": absent}


INSTALLS = ("install ", "rustup-init", "rustup default", "apk add", "pacman")
# A logged command line starting with ~: a program in cargo/bin ran. A "~" inside a path is not that.
HIDDEN_RAN = "\n~"
DOWNLOADS = "https://www.python.org/downloads/"
DISTROS = ("dnf install python3.12", "zypper install python311", "~/.local/bin/python3")


def old_python(version):
    return (f"python3 {version} is older than Python 3.8", "This script does not replace it",
            DOWNLOADS, "ahead of the old one on PATH", "re-run", "Stopping:", "Missing: Python.")


def python_cases(style):
    base = {**RUST, **USER, **CC, "dnf": 0} if style == "sh" else {**RUST, "winget": 0, "vswhere": "C:/VS"}
    install = "dnf install -y python3" if style == "sh" else "winget install --id Python.Python.3.13"
    tips = DISTROS if style == "sh" else ()
    return {
        **{f"Python {v}": case({**base, "python3": v}, on=False, asked=(install,), has=old_python(v) + tips)
           for v in ("3.7.17", "3.6.8")},
        "Python 2.7 has no -I": case({**base, "python3": 2}, on=False, asked=(install,),
                                     has=("Stopping:", "Missing: Python.", DOWNLOADS), absent=("older than",)),
        "Python garbage": case({**base, "python3": "garbage"}, on=False, has=("Missing: Python.", DOWNLOADS),
                               absent=("older than",)),
        **{f"Python {v}": case({**base, "python3": v}, on=True, never=INSTALLS,
                              has=(f"SKIP: Python already installed (python3 {v})",))
           for v in ("3.8.0", "3.10.0", "4.0.0")},
        "old python3 beside python": case({**base, "python3": "3.6.8", "python": "3.8.0"}, on=True,
                                          has=("SKIP: Python already installed (python 3.8.0)",), never=INSTALLS),
    }


CASES = {"sh": {
    **python_cases("sh"),
    "dnf upgrades python3": case({**USER, **RUST, **CC, "python3": "3.6.8", "dnf": 0},
                                 {"dnf install -y python3": PYTHON}, on=True, twice=True,
                                 has=("OK: Python installed (python3 3.12.1)",), absent=("older than",)),
    "old Python without a package manager": case({**USER, **RUST, **CC, "python3": "3.6.8"}, on=False,
                                                  has=old_python("3.6.8") + DISTROS),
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
    "apt has no rustup: its own installer": case(
        {**USER, **PYTHON, **CC, "apt-get": 0, "apt-get install": 100, **download("x86_64-unknown-linux-gnu")},
        RUSTUP_INIT, on=True, twice=True, left="installed=1",
        has=("OK: Rust installed (1.101.0)", "PERSISTED"), never=("rustup default",),
        asked=("apt-get install -y rustup", "curl --proto =https --proto-redir =https -LsSf "
               + ARCHIVE + "x86_64-unknown-linux-gnu/rustup-init",
               "rustup-init -y --no-modify-path --profile minimal --default-toolchain 1.101.0")),
    "no package manager: its own installer": case(
        {**USER, **PYTHON, **CC, **download("x86_64-unknown-linux-gnu")}, RUSTUP_INIT, on=True, left="installed=1"),
    "wget where there is no curl": case(
        {**USER, **PYTHON, **CC, **download("x86_64-unknown-linux-gnu", "wget")}, RUSTUP_INIT, on=True,
        left="installed=1", asked=("wget --https-only -nv -O",)),
    "musl on arm": case(
        {**USER, **PYTHON, **CC, "uname -m": "aarch64", "ldd": "musl libc (aarch64)",
         **download("aarch64-unknown-linux-musl")}, RUSTUP_INIT, on=True,
        asked=(ARCHIVE + "aarch64-unknown-linux-musl/rustup-init",)),
    "a Mac": case(
        {**USER, **PYTHON, **CC, "uname -s": "Darwin", "uname -m": "arm64", "xcode-select": "/Library/Developer",
         **download("aarch64-apple-darwin")}, RUSTUP_INIT, on=True, left="note=|",
        has=("SKIP: C linker already installed",), asked=(ARCHIVE + "aarch64-apple-darwin/rustup-init",)),
    "a rustup installer that is not the pinned one": case(
        {**USER, **PYTHON, **CC, "curl": "", "sha256sum": "0" * 64 + "  rustup-init"}, RUSTUP_INIT, on=False,
        has=("sha256 MISMATCH", "Missing: Rust."), never=("rustup-init -y",)),
    "a rustup installer that cannot be checked": case(
        {**USER, **PYTHON, **CC, "curl": ""}, RUSTUP_INIT, on=False,
        has=("cannot verify rustup's installer", "Missing: Rust."), never=("rustup-init -y",)),
    "the rustup download fails": case(
        {**USER, **PYTHON, **CC, **download("x86_64-unknown-linux-gnu"), "curl": 22}, RUSTUP_INIT, on=False,
        has=("could not download " + ARCHIVE,), never=("rustup-init -y",)),
    "no pinned rustup for this machine": case(
        {**USER, **PYTHON, **CC, "uname -m": "riscv64", **download("x86_64-unknown-linux-gnu")}, on=False,
        has=("no pinned rustup installer for this machine (Linux riscv64)",), never=("curl",)),
    "rustup behind an old Rust": case(
        {**USER, **PYTHON, **CC, **OLD_RUST, **HIDDEN_RUSTUP, "apt-get": 0}, on=True, never=INSTALLS,
        left="installed=0", has=("SKIP: Rust already installed (1.101.0)",)),
    "a working Rust is used before a rustup off PATH": case(
        {**USER, **PYTHON, **CC, **RUST, **HIDDEN_RUSTUP}, on=True, never=(HIDDEN_RAN,), left="installed=0"),
    "root and somebody else's home": case(
        {**USER, **PYTHON, **CC, **OLD_RUST, **HIDDEN_RUSTUP, "id": "0", "stat": "1000", "apt-get": 0}, on=False,
        never=INSTALLS + (HIDDEN_RAN,), has=("not installing Rust: this is running as root", "without sudo")),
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
    "a Mac's cc is only a placeholder": case(
        {**USER, **PYTHON, **RUST, **CC, "uname -s": "Darwin", "xcode-select": 2, "brew": ""}, on=True,
        left="note=Rust cannot", has=("xcode-select --install",), never=("brew install",)),
}, "ps1": {
    **python_cases("ps1"),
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
    "no winget: its own installer": case(
        {**PYTHON, "vswhere": "C:/VS", **download("x86_64-pc-windows-msvc")}, RUSTUP_INIT, on=True, twice=True,
        left="installed=1", has=("OK: Rust installed (1.101.0)",), never=("rustup default",),
        asked=("curl " + ARCHIVE + "x86_64-pc-windows-msvc/rustup-init.exe",
               "rustup-init -y --profile minimal --default-toolchain 1.101.0")),
    "a rustup installer that is not the pinned one": case(
        {**PYTHON, "winget": 1, "curl": "", "sha256sum": "0" * 64}, RUSTUP_INIT, on=False,
        has=("sha256 MISMATCH", "Missing: Rust."), never=("rustup-init -y",)),
    "a rustup installer that cannot be checked": case(
        {**PYTHON, "curl": ""}, RUSTUP_INIT, on=False, has=("cannot verify rustup's installer",),
        never=("rustup-init -y",)),
    "the rustup download fails": case(
        {**PYTHON, **download("x86_64-pc-windows-msvc"), "curl": 22}, RUSTUP_INIT, on=False,
        has=("could not download " + ARCHIVE,), never=("rustup-init -y",)),
    "rustup behind an old Rust": case(
        {**PYTHON, **OLD_RUST, **HIDDEN_RUSTUP, "winget": 0, "vswhere": "C:/VS"}, on=True, never=INSTALLS,
        left="installed=0", has=("SKIP: Rust already installed (1.101.0)",)),
    "a working Rust is used before a rustup off PATH": case(
        {**PYTHON, **RUST, **HIDDEN_RUSTUP, "vswhere": "C:/VS"}, on=True, never=(HIDDEN_RAN,), left="installed=0"),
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
    ("Python floor lowered", "sh", "Python 3.7.17", 'REQUIRED_PYTHON="3.8"', 'REQUIRED_PYTHON="3.6"'),
    ("Python floor lowered", "ps1", "Python 3.7.17", "RequiredPython = '3.8'", "RequiredPython = '3.6'"),
    ("old Python not explained", "sh", "Python 3.6.8", 'if [ -z "$1" ]; then', "if true; then"),
    ("old Python not explained", "ps1", "Python 3.6.8", "if ($script:OldPython)", "if ($false)"),
    ("a missing requirement does not stop", "sh", "no package manager", "  exit 1\n", "  :\n"),
    ("another Rust is replaced", "sh", "a Rust from elsewhere is not replaced",
     "if have rustc || have cargo; then", "if false; then"),
    ("the user's default changes", "sh", "an old rustup default is kept",
     "rust_version >/dev/null || rustup", "rustup"),
    ("the version is not checked", "sh", "Python too old",
     'version_at_least "$ver" "$REQUIRED_PYTHON" &&', "true &&"),
    ("rustup-init is not run", "sh", "dnf packages rustup-init", "have rustup-init", "false"),
    ("a partial upgrade", "sh", "pacman without a partial upgrade", "pacman -S --needed", "pacman -Sy --needed"),
    ("an old Rust hides rustup", "sh", "rustup behind an old Rust",
     "if have rustup || ! uv_home_is_safe; then", "if have rustup || have rustc || ! uv_home_is_safe; then"),
    ("root runs what another user can write", "sh", "root and somebody else's home",
     " || ! uv_home_is_safe; then", "; then"),
    ("the digest is not compared", "sh", "a rustup installer that is not the pinned one",
     'elif [ "$got" != "$want" ]; then', "elif false; then"),
    ("an unknown digest passes", "sh", "a rustup installer that cannot be checked",
     'elif ! got="$(uv_sha256_of "$dir/rustup-init")"; then',
     'elif ! got="$(uv_sha256_of "$dir/rustup-init" || printf %s "$want")"; then'),
    ("a failed download is run", "sh", "the rustup download fails", 'if [ "$rc" -ne 0 ]; then', "if false; then"),
    ("musl gets the glibc build", "sh", "musl on arm", "*musl*)", "*nothing*)"),
    ("the download is left behind", "sh", "no package manager: its own installer", '  rm -rf "$dir"\n', ""),
    ("the placeholder counts as a linker", "sh", "a Mac's cc is only a placeholder",
     '[ "$(uname -s)" != Darwin ] ||', "true ||"),
    ("an old Rust hides rustup", "ps1", "rustup behind an old Rust",
     "if (Test-Application 'rustup') { return $false }", "if (Test-Application 'rustup', 'rustc') { return $false }"),
    ("the digest is not compared", "ps1", "a rustup installer that is not the pinned one",
     "if ($got -ne $want)", "if ($false)"),
    ("the download is left behind", "ps1", "no winget: its own installer",
     "        Remove-Item -LiteralPath $dir", "        #"),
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
for tool in mktemp rm chmod; do eval "$tool() { '$(command -v "$tool")' \"\$@\"; }"; done
export TMPDIR="$TEST_WORLD/tmp"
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
# What a stand-in cannot be on Windows is a file called rustup-init.exe that starts.
function Save-StandIn([string]$Url, [string]$OutFile) {
    curl $Url -o $OutFile
    if ($LASTEXITCODE -ne 0) { throw 'the stand-in download failed' }
}
function Get-StandInHash {
    if (-not (Get-Command sha256sum -ErrorAction SilentlyContinue)) { throw 'no digest' }
    return ([string](sha256sum)).Split(' ')[0]
}
function Invoke-StandInInit([string]$Path, [string[]]$Arguments) {
    if (-not (Test-Path -LiteralPath $Path) -or (Split-Path -Leaf $Path) -ne 'rustup-init.exe') { throw "not there: $Path" }
    & $env:TEST_INIT @Arguments
}
Set-Alias Save-RustupInit Save-StandIn
# The real one is checked first, on a file whose digest is known.
$known = Join-Path $env:TEST_WORLD 'known'
[IO.File]::WriteAllText($known, 'abc')
if ((Get-Sha256 $known) -ne 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad') { throw 'Get-Sha256 is wrong' }
Set-Alias Get-Sha256 Get-StandInHash
Set-Alias Invoke-RustupInit Invoke-StandInInit
# 5.1 has an alias of its own called curl.
if (Test-Path Alias:curl) { Remove-Item Alias:curl -Force }
$env:PROCESSOR_ARCHITECTURE = 'AMD64'; $env:PROCESSOR_ARCHITEW6432 = ''
$env:PATH = Join-Path $env:TEST_WORLD 'bin'
"""
PS1_TAIL = '\nWrite-Host "CONTINUED installed=$($script:Summary.Installed) note=$($script:LinkerNote)|"\n'
HELPERS = {"sh": ("step", "ok", "warn", "skip", "run_step", "as_root", "have", "uv_home_is_safe", "uv_sha256_of"),
           "ps1": ("Write-Step", "Write-Ok", "Write-Warn2", "Write-Skip", "Invoke-Step", "Get-Sha256")}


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
    # A Windows 8.3 temp path (RUNNER~1) puts a "~" in the logged commands, so every world has one.
    with tempfile.TemporaryDirectory(prefix="world~1-", ignore_cleanup_errors=True) as world:
        cmd = style == "ps1" and WINDOWS
        for name, text in (("stand_in.py", STAND_IN), ("wrappers.py", WRAPPERS), ("log", ""),
                           ("world.json", json.dumps({"says": {}, "gives": wanted["gives"], "cmd": cmd}))):
            with open(os.path.join(world, name), "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
        names = {}
        exec(compile(WRAPPERS, "wrappers", "exec"), names)  # pylint: disable=exec-used
        names["add"](world, wanted["says"], "bin")
        for folder in ("tmp", "init"):
            os.mkdir(os.path.join(world, folder))
        names["put"](world, os.path.join(world, "init", "rustup-init"), "rustup-init", cmd)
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
               "TEST_INIT": os.path.join(world, "init", "rustup-init.cmd" if cmd else "rustup-init"),
               **{name: os.path.join(world, "tmp") for name in ("TMP", "TEMP", "TMPDIR")},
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
        wrong += [f"unexpected output: {part}" for part in wanted["absent"] if part in flat]
        wrong += [f"not asked for: {part}" for part in wanted["asked"] if part not in log]
        wrong += [f"asked for: {part.strip()}" for part in wanted["never"] if part in "\n" + log]
        # PowerShell keeps files of its own in there while it starts.
        wrong += [f"left behind: {name}" for name in os.listdir(os.path.join(world, "tmp"))
                  if name.startswith(("tmp.", "rustup-"))]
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


def toolchain_file(root):
    """The one rust-toolchain.toml under root; two would leave it open which one is built with."""
    found = [path for path in (os.path.join(root, *parts, "rust-toolchain.toml") for parts in TOOLCHAIN_PLACES)
             if os.path.exists(path)]
    if len(found) != 1:
        raise RuntimeError(f"expected one rust-toolchain.toml, found {found}")
    return found[0]


def pair_problems():
    """What has to be equal in the two scripts, read from their text."""
    unread = []

    def find(pattern, text, what):
        match = re.search(pattern, text, re.M)
        if match:
            return match.group(match.lastindex or 0)
        unread.append(f"{what} was not found")
        return ""

    names = {"sh": ("REQUIRED_PYTHON", "REQUIRED_RUST", "RUST_TOOLCHAIN", "RUSTUP_VERSION"),
             "ps1": (r"\$script:RequiredPython", r"\$script:RequiredRust", r"\$script:RustToolchain",
                     r"\$script:RustupVersion")}
    values, titles, stops = {}, {}, {}
    for style in ("sh", "ps1"):
        text = section(style)
        values[style] = [find(rf"^{name} ?= ?[\"']([^\"']+)", text, f"{name.lstrip(chr(92))} in the .{style}")
                         for name in names[style]]
        probe = ('ver="$("$p" -I -c ' if style == "sh" else "$ver = Invoke-Probe $name @('-I', '-c', ")
        find(rf"^[ \t]*{re.escape(probe)}[^\n]*sys\.version_info", text,
             f"section 1b Python version probe with -I in the .{style}")
        start = r"shared_core\(\)" if style == "sh" else "function Find-SharedCore"
        lookup = find(rf"^{start} \{{(?s:.*?)^\}}$", source(style), f"shared core in the .{style}")
        floor = find(r"^[ \t]*[^#\n]*sys\.version_info < \(([0-9]+, [0-9]+)\)", lookup,
                     f"shared core Python floor in the .{style}")
        if floor and floor.replace(", ", ".") != values[style][0]:
            unread.append(f"shared core Python floor ({floor}) differs from {values[style][0]} in the .{style}")
        titles[style] = [title.split(" $")[0] for title in
                         re.findall(r'^(?:run_step|Invoke-Step) "([^"]+)"', text, re.M)]
        stop = find(r"Stopping: .*? re-run\.", text, f"the stop message in the .{style}")
        stops[style] = re.sub(r"%s|\$\(.*?\)(?=\. Nothing)", "<names>", stop)
    problems = [f"the pair differs in its {what}: {both}" for what, both in
                (("versions", values), ("step titles", titles), ("stop message", stops))
                if both["sh"] != both["ps1"]]
    if len(titles["sh"]) != 3:
        problems.append(f"expected three steps: {titles['sh']}")
    pinned = dict(re.findall(r"^\s*'?([a-z0-9_]+-[a-z0-9_-]+)'? +(?:= ')?([0-9a-f]{64})\b",
                             section("sh") + section("ps1"), re.M))
    if pinned != PINS or f"/{values['sh'][3]}/" not in ARCHIVE:
        problems.append(f"the rustup pins are not the ones this suite expects: {values['sh'][3]} {pinned}")
    with open(toolchain_file(os.path.dirname(SCRIPTS)), encoding="utf-8") as handle:
        channel = find(r'^channel = "([^"]+)"', handle.read(), "the channel in rust-toolchain.toml")
    if values["sh"][2] != channel:
        problems.append(f"the toolchain is {values['sh'][2]} but rust-toolchain.toml pins {channel}")
    return unread + problems


def place_problems():
    """The toolchain file is read from the one place that has it; none or both is an error."""
    old, new = (os.path.join(*parts, "rust-toolchain.toml") for parts in TOOLCHAIN_PLACES)
    wrong = []
    for present, wanted in (((old,), old), ((new,), new), ((), None), ((old, new), None)):
        with tempfile.TemporaryDirectory() as root:
            for name in present:
                os.makedirs(os.path.dirname(os.path.join(root, name)))
                with open(os.path.join(root, name), "w", encoding="utf-8") as handle:
                    handle.write("[toolchain]\n")
            try:
                got = os.path.relpath(toolchain_file(root), root)
            except RuntimeError:
                got = None
        if got != wanted:
            wrong.append(f"toolchain file with {list(present)} present: got {got}, wanted {wanted}")
    return wrong


def note_problems():
    """The notes that say where the crate is name both places, so they stay true across the move."""
    wrong = []
    for name, start in (("install-prerequisites.sh", "RUST_TOOLCHAIN="),
                        ("install-prerequisites.ps1", "$script:RustToolchain ="),
                        ("gate-runner.py", '    ("rust-hook.yml",')):
        with open(os.path.join(SCRIPTS, name), encoding="utf-8-sig") as handle:
            lines = [line for line in handle if line.startswith(start)]
        if len(lines) != 1:
            wrong.append(f"{name}: expected one line starting {start!r}, found {len(lines)}")
            continue
        wrong += [f"{name}: the note does not name {'/'.join(parts)}" for parts in TOOLCHAIN_PLACES
                  if "/".join(parts) not in lines[0]]
    return wrong


def main():
    failed = place_problems()
    passed = 0 if failed else 1
    notes = note_problems()
    passed += 0 if notes else 1
    failed += notes
    pair = pair_problems()
    passed += 0 if pair else 1
    failed += pair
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
