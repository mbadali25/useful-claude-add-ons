#!/usr/bin/env python3
"""The plugin installers must not import Python modules from the directory they are run in.

`python -c` and `python -m` put the working directory first on sys.path, so a file there named
like a standard module is imported. Python 3.13 and later do it for any `-c`, whatever the
program imports. `-I` turns that off (CLDDEV-347).

Behaviour cases lift one function from the shipped installer and run it in a directory whose
modules only write a marker file: no marker may appear, and the function must still give its
normal answer. Nothing is installed (PIP_NO_INDEX) and HOME is a temporary directory. The
sweep then reads each installer for a call no case reaches, such as the ones made through WSL.

Run: python3 scripts/_test/installer-python-isolated.py
Exit 0 all passed, 1 a failure. Cases for a shell this host lacks are printed as SKIP.
"""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
LOCALGPU_SH = ROOT / "plugin/localgpu/bootstrap.sh"
LOCALGPU_PS1 = ROOT / "plugin/localgpu/bootstrap.ps1"
GIZMODUCK_SH = ROOT / "plugin/gizmoduck/bootstrap.sh"
GIZMODUCK_PS1 = ROOT / "plugin/gizmoduck/bootstrap.ps1"
VAULT_SH = ROOT / "claude-obsidian-setup/setup-claude-obsidian.sh"
VAULT_PS1 = ROOT / "claude-obsidian-setup/setup-claude-obsidian.ps1"
DOCTOR = ROOT / "plugin/localgpu/commands/doctor.md"

PLANTED = ("json", "linecache", "traceback", "importlib", "fcntl", "numpy", "venv", "pip")
SH_STUBS = """
have() { command -v "$1" >/dev/null 2>&1; }
step() { :; }; info() { :; }; ok() { :; }; skip() { :; }
pass() { echo "PASS $1"; }; fix() { echo "FIX $1"; }; fail() { echo "FAIL $1"; }
run() { "$@"; }
die() { echo "DIED $1"; exit 1; }
"""
PS_STUBS = """
function Test-Have($n) { [bool](Get-Command $n -ErrorAction SilentlyContinue) }
function Write-Step($m) {}
function Write-Info($m) {}
function Write-Ok($m) {}
function Write-Skip($m) {}
function Stop-Bootstrap($m, $d) { "DIED $m"; exit 1 }
"""

# An interpreter, however the installers name it, given -c or -m without -I.
UNISOLATED = re.compile(
    r"""(?:\bpython3?(?:\.exe)?|\$\{?(?:py|vpy|candidate|cand|c|1|script:WslPy)\}?|\$py\.Source)"""
    r"""["']?\s+-[cm]\s""", re.IGNORECASE)
# `-I` disables the user site, which these two need; they change directory instead.
NEEDS_USER_SITE = ("python3 -m site --user-base", "python -m pip install --user")

passed, failures = 0, []


def check(desc, good, detail=""):
    global passed  # pylint: disable=global-statement
    if good:
        passed += 1
    else:
        failures.append(f"{desc}: {detail}")


def lift(path, header, end="\n}\n"):
    src = path.read_text(encoding="utf-8")
    start = src.index(header)
    return src[start:src.index(end, start) + len(end)]


class Case:
    """One temporary HOME and one directory of planted modules."""

    def __init__(self, base, name):
        self.base = base / name
        self.home, self.cwd = self.base / "home", self.base / "cwd"
        self.marker = self.base / "marker"
        self.home.mkdir(parents=True)
        self.cwd.mkdir()
        shim = self.base / "bin"
        shim.mkdir()
        python3 = shim / "python3"
        python3.write_text(f'#!/bin/sh\nexec "{pathlib.Path(sys.executable).as_posix()}" "$@"\n',
                           encoding="utf-8", newline="\n")
        python3.chmod(0o755)
        for module in PLANTED:
            (self.cwd / f"{module}.py").write_text(
                f"with open({str(self.marker)!r}, 'a', encoding='utf-8') as out:\n"
                f"    out.write('{module} ')\n"
                "if __name__ == '__main__':\n    raise SystemExit(1)\n", encoding="utf-8")
        self.env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                        PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1",
                        PYTHONDONTWRITEBYTECODE="1",
                        PATH=str(shim) + os.pathsep + os.environ["PATH"])
        self.env.pop("PYTHONSAFEPATH", None)

    def run(self, argv, desc, expect, env=None):
        done = subprocess.run(argv, cwd=self.cwd, env=env or self.env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, check=False, timeout=300)
        seen = self.marker.read_text(encoding="utf-8") if self.marker.exists() else ""
        check(f"{desc}: imports nothing from the working directory", not seen,
              f"imported {seen.strip()}")
        out = done.stdout + done.stderr
        check(f"{desc}: still gives its answer", re.search(expect, out),
              f"wanted {expect!r}, got {out.strip()!r}")


def posix(path):
    return pathlib.Path(path).as_posix()


def empty_venv(where):
    subprocess.run([sys.executable, "-I", "-m", "venv", "--without-pip", str(where)], check=True)


def bash_cases(base):
    bash = shutil.which("bash")
    if not bash:
        print("SKIP: no bash - no .sh installer was run")
        return

    def case(name, desc, body, expect, prepare=None):
        one = Case(base, name)
        if prepare:
            prepare(one)
        body = body.replace("@BASE@", posix(one.base))
        one.run([bash, "-c", SH_STUBS + body], desc, expect)

    venv = "".join(lift(LOCALGPU_SH, f"{name}() {{") for name in
                   ("venv_python", "resolve_python", "install_venv", "embed_dimension"))
    setup = ('LOCALGPU_HOME="@BASE@/gpu"; VENV_DIR="$LOCALGPU_HOME/venv"; '
             'INDEX_DIR="$LOCALGPU_HOME/index"; DRY_RUN=0; SCRIPT_DIR="@BASE@"; '
             'REQUIREMENTS="@BASE@/none"\n')
    case("sh-resolve", "localgpu resolve_python", venv + "resolve_python", r"^python3$")
    case("sh-venv", "localgpu install_venv, no venv yet", setup + venv + "install_venv",
         r"DIED pip could not install numpy")
    case("sh-pip", "localgpu install_venv, venv present", setup + venv + "install_venv",
         r"DIED pip could not install numpy", lambda one: empty_venv(one.base / "gpu/venv"))
    case("sh-embed", "localgpu embed_dimension",
         setup + venv + """embed_dimension '{"embeddings": [[1, 2, 3]]}'""", r"^3$")

    case("sh-nuclei", "gizmoduck nuclei_templates_dir",
         lift(GIZMODUCK_SH, "nuclei_templates_dir() {") + "nuclei_templates_dir",
         r"^/recorded/templates$", nuclei_config)
    # The message naming the user base is what proves `site` answered with exit 0.
    case("sh-site", "gizmoduck link_user_script",
         'USER_MODE=1; BIN_DIR="@BASE@/links"\n' + lift(GIZMODUCK_SH, "link_user_script() {")
         + "link_user_script no-such-tool", r"pip reported success but \S")

    select = lift(VAULT_SH, "py_version_ok() {") + lift(VAULT_SH, "select_python() {")
    case("sh-select", "claude-obsidian select_python", select + "select_python || true",
         r"(PASS|FIX|FAIL) python3")
    case("sh-fcntl", "claude-obsidian fcntl probe", "PY=python3; PY_PENDING=0\n"
         + lift(VAULT_SH, 'if command -v "$PY"', "\nfi\n"),
         r"FAIL python3-fcntl" if os.name == "nt" else r"PASS python3-fcntl")


def nuclei_config(one):
    config = one.home / ".config/nuclei"
    config.mkdir(parents=True)
    (config / ".templates-config.json").write_text(
        '{"nuclei-templates-directory": "/recorded/templates"}', encoding="utf-8")


def powershell_cases(base):
    pwsh = shutil.which("pwsh") or shutil.which("powershell")
    if not pwsh:
        print("SKIP: no PowerShell - no .ps1 installer was run")
        return

    def case(name, desc, body, expect, prepare=None):
        one = Case(base, name)
        if prepare:
            prepare(one)
        script = one.base / "case.ps1"
        script.write_text(PS_STUBS + body.replace("@BASE@", str(one.base)), encoding="utf-8")
        one.run([pwsh, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(script)], desc, expect,
                env=dict(one.env, XDG_CACHE_HOME=str(one.base / "xdg-cache")))

    real = sys.executable
    call_real = f"function python3 {{ & '{real}' @args }}\n"
    venv = "".join(lift(LOCALGPU_PS1, f"function {name} {{") for name in
                   ("Get-VenvPython", "Resolve-SystemPython", "Install-LocalGpuVenv"))
    setup = ("$script:LocalGpuHome = '@BASE@/gpu'; $script:VenvDir = '@BASE@/gpu/venv'; "
             "$script:IndexDir = '@BASE@/gpu/index'; $script:Requirements = '@BASE@/none'; "
             "$script:ScriptDir = '@BASE@'; $DryRun = $false\n")
    case("ps-resolve", "localgpu Resolve-SystemPython", call_real + venv + "Resolve-SystemPython",
         r"^python3\s*$")
    case("ps-venv", "localgpu Install-LocalGpuVenv, no venv yet",
         call_real + setup + venv + "Install-LocalGpuVenv", r"DIED pip could not install numpy")
    case("ps-pip", "localgpu Install-LocalGpuVenv, venv present",
         call_real + setup + venv + "Install-LocalGpuVenv", r"DIED pip could not install numpy",
         lambda one: empty_venv(one.base / "gpu/venv"))
    # `python` here lists the arguments and asks for pip's version, so nothing is installed.
    case("ps-semgrep", "gizmoduck Install-Semgrep",
         f"function python {{ \"ARGS $args\"; & '{real}' -m pip --version }}\n"
         "$before = (Get-Location).Path\n"
         + lift(GIZMODUCK_PS1, "function Install-Semgrep {")
         + "Install-Semgrep\nif ((Get-Location).Path -eq $before) { 'DIRECTORY RESTORED' }",
         r"(?s)ARGS -m pip install --user --upgrade semgrep.*DIRECTORY RESTORED")


def sweep():
    for path in (LOCALGPU_SH, LOCALGPU_PS1, GIZMODUCK_SH, GIZMODUCK_PS1, VAULT_SH, VAULT_PS1,
                 DOCTOR):
        found = [f"{number}: {line.strip()}" for number, line in
                 enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                 if UNISOLATED.search(line) and not any(ok in line for ok in NEEDS_USER_SITE)]
        check(f"{path.relative_to(ROOT).as_posix()}: every inline call has -I", not found, found)


def main():
    base = pathlib.Path(tempfile.mkdtemp(prefix="installer-isolated-"))
    try:
        bash_cases(base)
        powershell_cases(base)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    sweep()
    for failure in failures:
        print("FAIL:", failure)
    print(f"installer-python-isolated: {passed} passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
