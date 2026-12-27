#!/usr/bin/env python3
"""What bootstrap.sh and bootstrap.ps1 do. Both are launchers for this file.

    python3 -I bootstrap.py --shell bash|powershell [--tty] -- [options]

Six steps, in order: driver, Ollama, venv, models, VRAM setting, verify. Every step
detects before it acts and reports "already installed" rather than reinstalling.

`--shell` is the launcher that was used, not the operating system: it picks option names,
messages, and where a setting is made persistent (shell profiles for bash, the User
environment for PowerShell). `--tty` says the launcher's stdin is a terminal; under Git Bash's
own window a Windows python cannot see that for itself, and would install without asking.

Standard library only, and always run with -I: this is started from any directory, and must
not import a module from it. For the same reason a program is only ever looked up in the
absolute directories of PATH and run by its full path: Windows also searches the current one.
"""
import hashlib
import importlib.machinery
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

OLLAMA_URL = "http://127.0.0.1:11434"
EMBED_MODEL = "nomic-embed-text"
CHAT_MODEL = "qwen2.5-coder:7b-instruct-q4_K_M"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
WINDOWS = os.name == "nt"
# pip starts pythons of its own, not all of them isolated, and those import from the current
# directory. So pip is started here.
SAFE_DIR = os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32") \
    if WINDOWS else "/"

PATH_MARKER = "# Added by localgpu bootstrap - exposes the venv console scripts"
VRAM_MARKER = "# Added by localgpu bootstrap"
VRAM_LINE = "export OLLAMA_MAX_LOADED_MODELS=1"

# "Can I import it?" is not enough: an editable install from a PREVIOUS plugin directory
# still imports fine, it just runs the old code. The module has to live under this one.
CLI_IS_OURS = """
import os, sys
try:
    import localgpu_cli
except Exception:
    sys.exit(1)
want = os.path.realpath(os.path.join(sys.argv[1], "cli"))
got = os.path.realpath(os.path.dirname(getattr(localgpu_cli, "__file__", "") or ""))
sys.exit(0 if want == got else 1)
"""
NUMPY_VERSION = "import numpy; print(numpy.__version__)"
# What pip installs from this folder, by its sha256. scripts/bootstrap-digests.py writes it.
RELEASED = {
    "cli/anthropic_proxy.py":
        "446715d1a4ad0c584cf178e15af57be1a5c8e6dfad89a6a72237c2ec01c6b604",
    "cli/localgpu_cli.py":
        "85294cb57dbd2d53af76067c184102fb3c2572ec32e46a11d685897828d926c1",
    "mcp/_version.py":
        "1bb89cb1b01148485c49664fab5a7d5904c6daa8946616f0085d8e77e03d499b",
    "mcp/config.py":
        "85a4a67aab5655edea7ddeb5a70b8f7b480b4cfa586f11be56f764ac8076bb30",
    "mcp/indexer.py":
        "0ff52c545f0d523b906e86d48822a8117bf06675c875837858b2511c5e8cca16",
    "mcp/ollama.py":
        "0fc63a19966bfede42eb0bb18e19dc3d1e705b6db38c13dbaf2de1bd57c02157",
    "mcp/requirements.txt":
        "2663cdc27d07577addb19f0e1b8486d345edb8c8b1d90b6d8e98173d57c90bd8",
    "mcp/server.py":
        "ac0582ccdcc16b347d75afad98dee5a17faba57d277f26e296fe979c70468cce",
    "mcp/store.py":
        "19dbea89298bb938f0dc4acefe7e0a7ec2e3e661bb0adeb7bc83ee0e058483d8",
    "pyproject.toml":
        "5168add3bae093adf80d78b2c62aa73cfb22a76d0513acc99ca94243bf5c6fab",
}


class Stop(Exception):
    """Ends the run. Holds the exit status."""


# --- Programs -----------------------------------------------------------------

def find_program(name):
    """The full path of a program on PATH, or None. Relative and empty entries are skipped."""
    names = [name]
    if WINDOWS:
        extensions = (os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";")
        names = [name + ext.lower() for ext in extensions if ext]
        if os.path.splitext(name)[1]:
            names.insert(0, name)
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip('"')
        if not os.path.isabs(folder):
            continue
        for candidate in names:
            path = os.path.join(folder, candidate)
            # lexists: winget is an app execution alias, which cannot be followed.
            if os.path.lexists(path) and not os.path.isdir(path) and os.access(path, os.X_OK):
                return path
    return None


def clean_environment():
    """Keep only the absolute entries of PATH. find_program skips the others, but `env`,
    `timeout`, `sudo` and `sh` search PATH themselves, and there a relative or empty entry finds
    a program in the current directory. An empty PATH would mean that directory too.

    PYTHONPATH and PYTHONHOME go: pip, apt's scripts and some tools start a python without -I,
    which would load modules from wherever these two say."""
    for name in ("PYTHONPATH", "PYTHONHOME"):
        os.environ.pop(name, None)
    parts = [part.strip('"') for part in os.environ.get("PATH", "").split(os.pathsep)]
    os.environ["PATH"] = os.pathsep.join(filter(os.path.isabs, parts)) or os.devnull


def execute(argv, capture=True, merge=False, stdin=None, cwd=None):
    """(exit status, output). The status is 127 when the program cannot be started."""
    sys.stdout.flush()
    options = {}
    if capture:
        options = {"stdout": subprocess.PIPE,
                   "stderr": subprocess.STDOUT if merge else subprocess.DEVNULL}
    try:
        done = subprocess.run(argv, input=stdin, cwd=cwd, check=False, **options)
    except OSError as error:
        return 127, str(error) if merge else ""
    output = (done.stdout or b"").decode("utf-8", "replace").replace("\r\n", "\n")
    return done.returncode, output.rstrip("\n")


def first_line(text):
    return text.split("\n", 1)[0].strip()


# --- The Windows environment ----------------------------------------------------
# Nothing outside these three functions reads or writes the registry, so the suite replaces
# them. Elsewhere they do what .NET does there: nothing.

def _environment_key(scope, access):
    import winreg  # pylint: disable=import-outside-toplevel,import-error
    if scope == "Machine":
        return winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                              r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
                              0, getattr(winreg, access))
    return winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment", 0,
                              getattr(winreg, access))


def stored_env(name, scope="User"):
    """(value, unexpanded). ('', False) when it is not set."""
    if not WINDOWS:
        return "", False
    import winreg  # pylint: disable=import-outside-toplevel,import-error
    try:
        with _environment_key(scope, "KEY_READ") as key:
            value, kind = winreg.QueryValueEx(key, name)
    except OSError:
        return "", False
    return str(value), kind == winreg.REG_EXPAND_SZ


def store_user_env(name, value, unexpanded=False):
    """Set a User variable and tell running programs. `unexpanded` keeps %NAME% parts."""
    if not WINDOWS:
        return
    import ctypes  # pylint: disable=import-outside-toplevel
    import winreg  # pylint: disable=import-outside-toplevel,import-error
    with _environment_key("User", "KEY_SET_VALUE") as key:
        winreg.SetValueEx(key, name, 0,
                          winreg.REG_EXPAND_SZ if unexpanded else winreg.REG_SZ, value)
    # WM_SETTINGCHANGE to every window, giving up on one that hangs.
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 1000, None)


def colour_works():
    """Whether stdout is a terminal that will show colours."""
    if not sys.stdout.isatty():
        return False
    if not WINDOWS:
        return True
    import ctypes  # pylint: disable=import-outside-toplevel
    kernel, mode = ctypes.windll.kernel32, ctypes.c_ulong()
    handle = kernel.GetStdHandle(-11)
    return bool(kernel.GetConsoleMode(handle, ctypes.byref(mode))
                and kernel.SetConsoleMode(handle, mode.value | 4))


# --- The run --------------------------------------------------------------------

class Bootstrap:  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    def __init__(self, shell, tty=False):
        self.powershell = shell == "powershell"
        self.tty = tty
        self.yes = self.dry_run = self.skip_models = self.verify_only = False
        self.install_root = ""
        self.colour = colour_works() if self.powershell else True
        # Git Bash, MSYS or Cygwin. The python they find is normally a Windows one, which is
        # given Windows paths; what is printed or written to a profile must be the POSIX form.
        self.git_bash = not self.powershell and (
            WINDOWS or sys.platform.startswith(("msys", "cygwin")))
        self._shown = {}
        self.gpu_name = self.gpu_cc = self.gpu_driver = self.gpu_vram = ""
        self.home = self.venv = self.index = ""
        self.requirements = self.join(SCRIPT_DIR, "mcp", "requirements.txt")

    def pick(self, bash, powershell):
        return powershell if self.powershell else bash

    # --- Output ---

    @staticmethod
    def _print(text):
        print(text, flush=True)

    def _tagged(self, tag, code, message):
        if not self.colour:
            self._print(f"    {tag}: {message}")
        elif self.powershell:
            self._print(f"\033[{code}m    {tag}: {message}\033[0m")
        else:
            self._print(f"    \033[{code}m{tag}:\033[0m {message}")

    def heading(self, text, code=36, blank=True):
        if blank:
            self._print("")
        self._print(f"\033[{code}m{text}\033[0m" if self.colour else text)

    def step(self, message):
        self.heading(f"==> {message}")

    def ok(self, message):
        self._tagged("OK", 32, message)

    def warn(self, message):
        self._tagged("WARN", 33, message)

    def skip(self, message):
        self._tagged("SKIP", 90, message)

    def info(self, message):
        self._print(f"    {message}")

    def note(self, message):
        self._print(f"        {message}")

    def die(self, message, *detail):
        """Everything that ends the run goes to stderr: a failure that only ever reached
        stdout is a failure nobody sees when this is driven from another script."""
        headline = f"FAIL: {message}"
        if self.colour:
            headline = f"\033[31m{headline}\033[0m"
        print("\n".join(["", headline] + [f"      {line}" for line in detail] + [""]),
              file=sys.stderr, flush=True)
        raise Stop(1)

    # --- Paths ---

    def join(self, *parts):
        if self.powershell:
            path = os.path.join(*parts)
            return path.replace("/", "\\") if WINDOWS else path
        return "/".join([parts[0].rstrip("/\\") or "/"] + list(parts[1:]))

    def shown(self, path):
        """The path as this shell writes it."""
        if not (self.git_bash and WINDOWS):
            return path
        if path not in self._shown:
            status, text = 1, ""
            cygpath = find_program("cygpath")
            if cygpath:
                status, text = execute([cygpath, "-u", path])
            if status or not text:
                text = path.replace("\\", "/")
                if text[1:2] == ":":
                    text = f"/{text[0].lower()}{text[2:]}"
            self._shown[path] = text
        return self._shown[path]

    def user_home(self):
        home = os.environ.get("HOME") or os.path.expanduser("~")
        return home.replace("\\", "/") if self.git_bash else home

    def posix_default_root(self):
        return self.join(self.user_home(), ".local/share/localgpu")

    def windows_default_root(self):
        """The root bootstrap.ps1 uses, or '' where there is no LOCALAPPDATA."""
        base = os.environ.get("LOCALAPPDATA", "")
        if not base or self.powershell:
            return self.join(base, "localgpu") if base else ""
        if not WINDOWS:
            cygpath = find_program("cygpath")
            base = (execute([cygpath, "-u", base])[1] if cygpath else "") or base
        return self.join(base.replace("\\", "/"), "localgpu")

    def choose_root(self):
        """The option, then $LOCALGPU_HOME, then the platform's default. On Git Bash that is
        the WINDOWS default: both are reachable there, and picking the POSIX one is what
        split an install in two (T-0002)."""
        self.home = self.install_root or os.environ.get("LOCALGPU_HOME", "")
        if not self.home:
            if self.powershell or self.git_bash:
                self.home = self.windows_default_root()
            if not self.home and self.powershell:
                self.die("LOCALAPPDATA is not set, so there is no default install root.",
                         "Give one with -InstallRoot <dir>, or set LOCALGPU_HOME.")
            self.home = self.home or self.posix_default_root()
        self.venv = self.join(self.home, "venv")
        self.index = self.join(self.home, "index")

    def check_other_root_duplicate(self):
        """Name an install at the default root that is not in use. Deletes nothing."""
        if not self.git_bash:
            return
        roots = [self.windows_default_root(), self.posix_default_root()]
        here = [os.path.normcase(os.path.abspath(root)) if root else "" for root in roots]
        mine = os.path.normcase(os.path.abspath(self.home))
        if not roots[0] or here[0] == here[1] or mine not in here:
            return
        other = roots[1 - here.index(mine)]
        if not os.path.isdir(self.join(other, "venv")):
            return
        other = self.shown(other)
        self.warn(f"Also found a venv at {other} - a DIFFERENT install root than the one in use.")
        self.note("That is the split T-0002 fixed: two venvs, two 'localgpu' binaries, and which one")
        self.note(f"runs depends on which shell you're in. This run uses {self.shown(self.home)} (canonical on")
        self.note(f"Windows - it's what bootstrap.ps1 already defaults to) and will NOT touch {other}.")
        self.note("Remove the stray install once you've confirmed it's not the one you want:")
        self.note(f"  rm -rf '{other}'")

    # --- Interpreters ---

    def venv_python(self):
        """The venv's interpreter: bin/ from a POSIX python, Scripts/ from a Windows one."""
        names = self.pick([("bin", "python"), ("Scripts", "python.exe")],
                          [("Scripts", "python.exe"), ("bin", "python.exe"), ("bin", "python")])
        for folder, name in names:
            path = self.join(self.venv, folder, name)
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    @staticmethod
    def resolve_python():
        """(name, full path) of the first python that answers as 3.9 or later. Each has to
        answer: on Windows 'python3' can be the alias stub that opens the Store."""
        for name in ("python3", "python", "py"):
            path = find_program(name)
            if path and execute([path, "-I", "-c", "import sys; raise SystemExit("
                                 "0 if sys.version_info >= (3, 9) else 1)"])[0] == 0:
                return name, path
        return None, None

    # --- Step 1: driver ---

    def check_driver(self):
        self.step("1/6  NVIDIA driver")
        quoted = self.pick("'nvidia-smi'", '"nvidia-smi"')
        smi = find_program("nvidia-smi")
        if not smi:
            self.die(
                "nvidia-smi is not on PATH, so there is no usable NVIDIA driver here.",
                "localgpu runs its models on the GPU; without a driver there is nothing to run",
                "them on, and Ollama would fall back to the CPU without telling you.",
                "",
                f"Install the NVIDIA driver for this machine, reboot, confirm that {quoted}",
                "prints a table, then re-run this script.")
        if execute([smi])[0] != 0:
            self.die(
                "nvidia-smi is installed but returned an error.",
                f"That usually means the kernel {self.pick('module', 'driver')} and the userspace"
                " driver are different",
                "versions - most often after an unattended driver upgrade without a reboot.",
                "",
                f"Reboot, run {quoted} by hand, and re-run this script once it prints a table.")

        def query(fields, form="csv,noheader"):
            return first_line(execute([smi, f"--query-gpu={fields}", f"--format={form}"])[1])

        # compute_cap is a relatively recent field. An older driver answers with a sentence
        # instead of four values; that only costs step 6 the architecture's name.
        fields = [part.strip() for part in
                  query("name,compute_cap,driver_version,memory.total",
                        "csv,noheader,nounits").split(",")]
        if len(fields) >= 4:
            self.gpu_name, self.gpu_cc, self.gpu_driver, self.gpu_vram = fields[:4]
        if not self.gpu_name:
            self.gpu_name = query("name")
            self.gpu_driver = query("driver_version")
            self.warn("This driver does not answer --query-gpu=compute_cap; "
                      "compute capability unknown.")
        if not self.gpu_name:
            self.die("nvidia-smi ran but reported no GPU.",
                     "Check that the card is visible to the OS and that nothing holds it "
                     "exclusively.")

        self.ok(f"GPU     : {self.gpu_name}")
        self.ok(f"driver  : {self.gpu_driver or 'unknown'}")
        vram = f"   VRAM: {self.gpu_vram} MiB" if self.gpu_vram else ""
        self.ok(f"compute : {self.gpu_cc or 'unknown'}{vram}")
        # New enough that an Ollama built against an older CUDA runtime has no kernel for it
        # and falls back to the CPU. Said now, so step 6 is not the first to mention it.
        if self.gpu_cc.startswith("12."):
            self.info("Compute capability 12.x is Blackwell (sm_120). Ollama needs to have been built")
            self.info("against CUDA 12.8 or newer to have a kernel for it; older builds run the model")
            self.info("on the CPU instead, silently. Step 6 checks for exactly that.")

    # --- Step 2: Ollama ---

    def find_ollama(self):
        """Put an installed Ollama on this process's PATH. A shell that was already running
        when it was installed does not have it there, and believing PATH would reinstall it."""
        if find_program("ollama"):
            return True
        env = os.environ
        if self.powershell:
            # Merge, do not replace: PATH can hold entries that are in no registry (a venv).
            merged = [part for part in env.get("PATH", "").split(os.pathsep) if part]
            known = {part.lower() for part in merged}
            for scope in ("Machine", "User"):
                for part in os.path.expandvars(stored_env("Path", scope)[0]).split(";"):
                    if part and part.lower() not in known:
                        known.add(part.lower())
                        merged.append(part)
            env["PATH"] = os.pathsep.join(merged)
            clean_environment()
            if find_program("ollama"):
                return True
            folders = [os.path.join(env[name], *rest) for name, rest in
                       (("LOCALAPPDATA", ("Programs", "Ollama")), ("ProgramFiles", ("Ollama",)))
                       if env.get(name)]
        else:
            home = self.user_home()
            folders = ["/usr/local/bin", f"{home}/.local/bin",
                       f"{env.get('LOCALAPPDATA') or home + '/AppData/Local'}/Programs/Ollama",
                       f"{home}/AppData/Local/Programs/Ollama",
                       f"{env.get('ProgramFiles') or '/c/Program Files'}/Ollama"]
        for folder in folders:
            if not os.path.isabs(folder) or os.pathsep in folder:
                continue
            if any(os.access(os.path.join(folder, name), os.X_OK)
                   for name in ("ollama", "ollama.exe")):
                parts = [env.get("PATH", ""), folder]
                env["PATH"] = os.pathsep.join(reversed(parts) if self.powershell else parts)
                if find_program("ollama"):
                    return True
        return False

    @staticmethod
    def ollama(*args, merge=False):
        path = find_program("ollama")
        return execute([path, *args], merge=merge) if path else (127, "")

    def install_ollama(self):
        self.step("2/6  Ollama")
        if find_program("ollama"):
            version = first_line(self.ollama("--version", merge=True)[1])
            self.skip(f"Ollama already installed - {version or 'version unknown'}")
            return
        if self.dry_run:
            self.info("Would install Ollama: " + self.pick(
                "curl -fsSL https://ollama.com/install.sh | sh",
                "winget install --id Ollama.Ollama -e"))
            return
        if not self.yes and self.tty:
            how = self.pick("from https://ollama.com/install.sh? [Y/n] ", "with winget? [Y/n]: ")
            sys.stdout.write(f"    Ollama is not installed. Install it now {how}")
            sys.stdout.flush()
            if sys.stdin.readline().strip().lower().startswith("n"):
                self.die("Ollama is required and was declined.", *self.pick(
                    ["Install it yourself, then re-run with --verify-only to check the GPU path."],
                    ["Install it yourself from https://ollama.com/download, then re-run with",
                     "-VerifyOnly to check the GPU path."]))
        if self.powershell:
            self._winget_ollama()
        else:
            self._script_ollama()
        self.ok(f"Installed Ollama - {first_line(self.ollama('--version', merge=True)[1])}")

    def _script_ollama(self):
        curl, shell = find_program("curl"), find_program("sh")
        if not curl:
            self.die("curl is not installed, and the official Ollama installer is fetched with it.",
                     "Install curl (or install Ollama by hand from https://ollama.com/download),",
                     "then re-run.")
        self.info("Installing Ollama from https://ollama.com/install.sh ...")
        # Fetched whole before any of it runs, so a dropped download runs nothing.
        done = subprocess.run([curl, "-fsSL", "https://ollama.com/install.sh"],
                              stdout=subprocess.PIPE, check=False)
        if done.returncode or not shell or execute([shell], capture=False,
                                                   stdin=done.stdout)[0]:
            self.die("The Ollama install script failed.",
                     "Re-run it by hand to see its output:",
                     "  curl -fsSL https://ollama.com/install.sh | sh")
        if not self.find_ollama():
            self.die("The Ollama installer reported success but 'ollama' is still not on PATH.",
                     "Open a new shell (the installer adds /usr/local/bin) and re-run this script.")

    def _winget_ollama(self):
        winget = find_program("winget")
        if not winget:
            self.die("winget is not available, and it is how this script installs Ollama.",
                     "winget ships with App Installer on Windows 11. Either install App Installer",
                     "from the Microsoft Store, or install Ollama by hand from",
                     "https://ollama.com/download and re-run this script - step 2 will then detect",
                     "it and skip.")
        self.info("Installing Ollama via winget ...")
        status = execute([winget, "install", "--id", "Ollama.Ollama", "-e", "--silent",
                          "--accept-source-agreements", "--accept-package-agreements"],
                         capture=False)[0]
        signed = status - 2 ** 32 if status >= 2 ** 31 else status
        # 0x8A150061 is "no applicable upgrade / already installed": a success here.
        if signed not in (0, -1978335135):
            self.die(f"winget exited {signed} installing Ollama.Ollama.",
                     "Re-run it by hand to see its output:",
                     "  winget install --id Ollama.Ollama -e")
        if not self.find_ollama():
            self.die('winget reported success but "ollama" is still not on PATH.',
                     "Open a new PowerShell window and re-run this script; the installer edits the",
                     "user PATH, which an already-running shell does not always pick up.")

    # --- Step 3: venv ---

    @staticmethod
    def _pip(vpy, *args, capture=False):
        """(exit status, output). The install root may be relative, so vpy too."""
        return execute([os.path.abspath(vpy), "-I", "-m", "pip", *args], capture=capture,
                       cwd=SAFE_DIR)

    def install_venv(self):
        self.step(f"3/6  Python venv at {self.shown(self.venv)}")
        name, python = self.resolve_python()
        if not python:
            self.die("No usable Python found: tried python3, then python, then py.", *self.pick(
                ["None of them is on PATH with a version of 3.9 or newer.",
                 "",
                 "Install Python 3.9+ (on Debian/Ubuntu: 'sudo apt install python3 python3-venv')",
                 "and re-run. Note that Git Bash on Windows ships without python3 - on Windows,",
                 "run the PowerShell twin, bootstrap.ps1, instead."],
                ['None of them is on PATH with a version of 3.9 or newer, or the only "python3"',
                 "here is the Microsoft Store App Execution Alias, which answers no version query.",
                 "",
                 'Install Python 3.9+ from https://www.python.org/downloads/ (tick "Add python.exe',
                 'to PATH") or "winget install --id Python.Python.3.13 -e", then re-run.']))
        version = execute([python, "-I", "-c", "import sys; print(sys.version.split()[0])"])[1]
        self.info(f"python: {name} ({version})")

        venv, index = self.shown(self.venv), self.shown(self.index)
        requirements, here = self.shown(self.requirements), self.shown(SCRIPT_DIR)
        plan = [f"Would create the index directory: {index}",
                f"Would pip install numpy, and -r {requirements} if that file exists",
                f"Would pip install the localgpu CLI editable from {here}, "
                "if pyproject.toml is there"]
        vpy = self.venv_python()
        if vpy:
            self.skip(f"venv already exists at {venv}")
        elif self.dry_run:
            for line in [f"Would create the venv: {name} -I -m venv {venv}"] + plan:
                self.info(line)
            return
        else:
            vpy = self._create_venv(name, python)

        if self.dry_run:
            if self.powershell:
                self.info(plan[0])
            else:
                self._tagged("DRY-RUN", 90, f"mkdir -p {index}")
                if os.path.isdir(self.index):
                    self.ok(f"index directory: {index}")
            for line in plan[1:]:
                self.info(line)
            return
        try:
            os.makedirs(self.index, exist_ok=True)
        except OSError as error:
            print(error, file=sys.stderr, flush=True)
        if os.path.isdir(self.index):
            self.ok(f"index directory: {index}")
        self._install_packages(vpy)

    def _create_venv(self, name, python):
        venv = self.shown(self.venv)
        try:
            os.makedirs(self.home, exist_ok=True)
        except OSError as error:
            self.die(f"Could not create {self.shown(self.home)}", str(error))
        # This starts pip too.
        if execute([python, "-I", "-m", "venv", os.path.abspath(self.venv)], capture=False,
                   cwd=SAFE_DIR)[0]:
            self.die(f"'{name} -I -m venv {venv}' failed.", *self.pick(
                ["On Debian/Ubuntu the venv module is a separate package:",
                 "  sudo apt install python3-venv"],
                ["Run it by hand to see the error. A venv failure on Windows is usually a",
                 "path-length or permissions problem under LOCALAPPDATA."]))
        vpy = self.venv_python()
        if not vpy:
            self.die(f"The venv was created but no interpreter appeared under {venv}.")
        self.ok("Created the venv")
        return vpy

    def check_released(self):
        """The launcher checked this file, not its folder, which can be somebody else's. pip
        installs that folder in place, so its modules are run now and by every later
        `localgpu`: they have to be the released ones, with nothing importable beside them."""
        def refuse(name):
            self.die(f"{self.shown(self.join(SCRIPT_DIR, name))} is not part of the released "
                     "localgpu plugin, so nothing was done.",
                     "Reinstall the localgpu plugin. After a change in a clone, run "
                     "scripts/bootstrap-digests.py.")

        project = os.path.lexists(self.join(SCRIPT_DIR, "pyproject.toml"))
        for name, digest in RELEASED.items():
            path = os.path.join(SCRIPT_DIR, *name.split("/"))
            if name == "mcp/requirements.txt":
                if not os.path.lexists(path):
                    continue
            elif not project:
                continue   # then no CLI is installed
            try:
                with open(path, "rb") as handle:
                    data = handle.read().replace(b"\r\n", b"\n")
            except OSError:
                data = b""
            if name == "pyproject.toml":
                data = re.sub(rb'(?m)^version = "[\w.+-]*"$', b'version = ""', data, count=1)
            if hashlib.sha256(data).hexdigest() != digest:
                refuse(name)
        if not project:
            return
        for name in ("setup.py", "setup.cfg"):
            if os.path.lexists(os.path.join(SCRIPT_DIR, name)):
                refuse(name)
        for part in ("cli", "mcp"):
            folder = os.path.join(SCRIPT_DIR, part)
            for name in sorted(os.listdir(folder)):
                path = os.path.join(folder, name)
                if name == "__pycache__":
                    # Compiled copies, which python would run in place of the files checked
                    # above. It makes them again.
                    shutil.rmtree(path, ignore_errors=True)
                    if os.path.lexists(path):
                        refuse(f"{part}/{name}")
                elif name != "_test" and f"{part}/{name}" not in RELEASED and (
                        name.endswith(tuple(importlib.machinery.all_suffixes()))
                        or (os.path.isdir(path) and name.isidentifier())):
                    refuse(f"{part}/{name}")

    def _install_packages(self, vpy):
        shown, requirements = self.shown(vpy), self.shown(self.requirements)
        named = self.pick("mcp/requirements.txt", "mcp\\requirements.txt")
        have_requirements = os.path.isfile(self.requirements)

        # Whether numpy imports is what matters, and a truer question than pip's output.
        numpy = execute([vpy, "-I", "-c", NUMPY_VERSION])[1]
        if numpy and not have_requirements:
            self.skip(f"numpy already installed ({numpy}), and there is no {named} yet")
            return

        def must_install(what, *args):
            if self._pip(vpy, "install", "--quiet", *args)[0]:
                self.die(f"pip could not install {what}.",
                         "Re-run it by hand to see the error:",
                         f"  {shown} -I -m pip install "
                         + " ".join(self.shown(arg) if os.path.isabs(arg) else arg
                                    for arg in args))

        # pip exits 0 whether or not it changed anything, so compare the frozen set.
        before = self._pip(vpy, "freeze", capture=True)[1]
        if numpy:
            self.skip(f"numpy already installed ({numpy})")
        else:
            self.info("Installing numpy into the venv ...")
            self._pip(vpy, "install", "--quiet", "--upgrade", "pip", capture=True)
            must_install(f"numpy into {self.shown(self.venv)}", "numpy")
        if have_requirements:
            self.info(f"Installing {requirements} ...")
            must_install(requirements, "-r", self.requirements)
        else:
            self.info(f"No {named} yet - installed numpy only.")

        # The `localgpu` console script. EDITABLE on purpose: cli/localgpu_cli.py finds its
        # sibling mcp/ relative to its own __file__, and a copied install puts that in
        # site-packages, where mcp/ does not exist. Do not drop the -e.
        if not os.path.isfile(self.join(SCRIPT_DIR, "pyproject.toml")):
            self.info("No pyproject.toml next to this script - skipping the localgpu CLI.")
        elif execute([vpy, "-I", "-c", CLI_IS_OURS, SCRIPT_DIR])[0] == 0:
            self.skip("localgpu CLI already installed")
        else:
            self.info("Installing the localgpu CLI (editable) ...")
            must_install(f"the localgpu CLI from {self.shown(SCRIPT_DIR)}", "-e", SCRIPT_DIR)

        if self._pip(vpy, "freeze", capture=True)[1] == before:
            self.skip("Python dependencies already installed - pip changed nothing")
        else:
            numpy = execute([vpy, "-I", "-c", NUMPY_VERSION])[1]
            self.ok(f"Python dependencies installed (numpy {numpy})")

    # --- The CLI's own PATH entry ---

    def expose_cli(self):
        """pip never puts a venv's console scripts on PATH, so `localgpu shell` would
        resolve only from inside the venv."""
        if self.dry_run:
            where = self.pick("bin or Scripts", "Scripts or bin")
            self.info(f"Would expose the venv's script directory ({where}) on PATH, persistently")
            return
        vpy = self.venv_python()
        folder = os.path.dirname(vpy) if vpy else ""
        if not vpy or not any(os.path.isfile(os.path.join(folder, name))
                              for name in ("localgpu", "localgpu.exe")):
            return
        if self.powershell:
            self._path_in_registry(folder)
        else:
            self._path_in_profiles(self.shown(folder))
        # This process needs it now too.
        parts = os.environ.get("PATH", "").split(os.pathsep)
        if os.path.normcase(folder) not in [os.path.normcase(part) for part in parts]:
            os.environ["PATH"] = os.pathsep.join([os.path.abspath(folder)] + parts)
        found = find_program("localgpu")
        if found:
            shown = self.shown(found)
            if self.git_bash and shown.endswith(".exe"):
                shown = shown[:-4]
            self.ok(f"localgpu resolves: {shown}")

    def _path_in_registry(self, folder):
        value, unexpanded = stored_env("Path")
        entries = [part for part in value.split(";") if part]
        if folder.lower() in [os.path.expandvars(part).lower() for part in entries]:
            self.skip(f"localgpu already on PATH ({folder}, User environment scope)")
            return
        store_user_env("Path", ";".join(entries + [folder]), unexpanded)
        self.ok(f"Added {folder} to PATH (User environment scope)")

    def profiles(self):
        """Each shell profile that exists, plus .profile, which every POSIX login shell
        agrees on. Creating a .zshrc on a machine with no zsh is litter."""
        for name in (".profile", ".bashrc", ".zshrc"):
            path = f"{self.user_home()}/{name}"
            if os.path.isfile(path):
                try:
                    with open(path, "rb") as handle:
                        yield path, handle.read()
                except OSError:
                    yield path, b""
            elif name == ".profile":
                yield path, b""

    def _append(self, path, marker, line):
        try:
            with open(path, "ab") as handle:
                handle.write(f"\n{marker}\n{line}\n".encode())
            return True
        except OSError:
            self.warn(f"Could not write to {self.shown(path)}")
            return False

    def _path_in_profiles(self, folder):
        line = f'export PATH="{folder}:$PATH"'
        wrote = False
        for path, text in self.profiles():
            shown = self.shown(path)
            if line.encode() in text:
                self.skip(f"localgpu already on PATH via {shown}")
            elif PATH_MARKER.encode() in text:
                # An earlier run's line names a DIFFERENT root: correct it in place. A second
                # block would make it a coin flip which root a new shell picks up.
                if self._correct_path_line(path, text, line.encode()):
                    self.ok(f"Corrected stale PATH entry in {shown} -> {folder}")
                    wrote = True
                else:
                    self.warn(f"Could not rewrite {shown} to correct the stale PATH entry")
            elif self._append(path, PATH_MARKER, line):
                self.ok(f"Added {folder} to PATH in {shown}")
                wrote = True
        if not wrote:
            self.info("Nothing to change - localgpu is already persistent on PATH.")

    @staticmethod
    def _correct_path_line(path, text, line):
        """Replace the line after each marker. Written beside the file and moved over it, so a
        failure leaves the profile as it was; a linked profile stays a link."""
        lines, fixed, replace = text.split(b"\n"), [], False
        if lines[-1] == b"":
            lines.pop()
        for old in lines:
            if old == PATH_MARKER.encode():
                fixed += [old, line]
                replace = True
            elif replace:
                replace = False
            else:
                fixed.append(old)
        target, temporary = os.path.realpath(path), None
        try:
            handle, temporary = tempfile.mkstemp(dir=os.path.dirname(target),
                                                 prefix=".localgpu-profile-")
            with os.fdopen(handle, "wb") as out:
                out.write(b"\n".join(fixed) + b"\n")
            shutil.copymode(target, temporary)
            os.replace(temporary, target)
            return True
        except OSError:
            if temporary and os.path.exists(temporary):
                os.remove(temporary)
            return False

    # --- Step 4: models ---

    def model_present(self, model):
        """'ollama list' prints NAME first, and a bare name is listed with ':latest'."""
        listed = [row.split()[0] for row in self.ollama("list")[1].split("\n")[1:] if row.split()]
        return model in listed or (":" not in model and f"{model}:latest" in listed)

    def pull_model(self, model):
        if self.model_present(model):
            self.skip(f"{model} already installed")
            return
        if self.dry_run:
            self.info(f"Would pull: ollama pull {model}")
            return
        self.info(f"Pulling {model} (a first run downloads gigabytes) ...")
        if execute([find_program("ollama"), "pull", model], capture=False)[0]:
            self.die(f"'ollama pull {model}' failed.",
                     "Check that the Ollama server is running and that this machine can reach",
                     "registry.ollama.ai, then re-run.")
        self.ok(f"Pulled {model}")

    def install_models(self):
        self.step("4/6  Models")
        if self.skip_models:
            option = self.pick("--skip-models", "-SkipModels")
            self.skip(f"{option} given - not pulling {EMBED_MODEL} or {CHAT_MODEL}")
            return
        if not find_program("ollama") and not self.dry_run:
            self.die("Ollama is not on PATH, so no model can be pulled.")
        self.pull_model(EMBED_MODEL)
        self.pull_model(CHAT_MODEL)

    # --- Step 5: VRAM discipline ---
    # 8 GB of VRAM does not hold a 7B chat model and an embedding model at once. With more
    # than one loadable, Ollama keeps the idle one resident and spills the next onto the CPU,
    # which looks exactly like the fallback step 6 hunts for, and is not it.

    def set_vram_discipline(self):
        self.step("5/6  VRAM discipline (OLLAMA_MAX_LOADED_MODELS=1)")
        if self.powershell:
            self._vram_in_registry()
            wrote = True
        else:
            wrote = self._vram_in_profiles()
            self._vram_in_systemd()
        # Whatever the persistence story, this process and step 6 need it now.
        os.environ["OLLAMA_MAX_LOADED_MODELS"] = "1"
        if not wrote and not self.dry_run:
            self.info("Nothing to change - the setting is already persistent.")
        self.info("keep_alive: the MCP client sends a short keep_alive on every request - seconds for")
        self.info("an embedding call, minutes at most for a chat call - instead of Ollama's 5m default,")
        self.info("so a model it has finished with releases its VRAM rather than squatting on it. That")
        self.info("is what lets one 8 GB card serve both an embedding model and a 7B chat model;")
        self.info("OLLAMA_MAX_LOADED_MODELS=1 is the backstop for when it does not.")

    def _vram_in_registry(self):
        name = "OLLAMA_MAX_LOADED_MODELS"
        current = stored_env(name)[0]
        if current == "1":
            self.skip(f"{name} is already 1 in the User environment scope")
        elif self.dry_run:
            shown = f"'{current}'" if current else "(unset)"
            self.info(f"Would set the User environment variable {name}=1 (currently {shown})")
        else:
            store_user_env(name, "1")
            self.ok(f"Set {name}=1 in the User environment scope")
            self.note("The Ollama tray app reads this at startup, so restart it (or sign out and")
            self.note("back in) for an already-running server to pick the change up.")

    def _vram_in_profiles(self):
        wrote = False
        for path, text in self.profiles():
            shown = self.shown(path)
            if VRAM_LINE.encode() in text:
                self.skip(f"OLLAMA_MAX_LOADED_MODELS=1 already exported in {shown}")
            elif self.dry_run:
                self.info(f"Would append '{VRAM_LINE}' to {shown}")
                wrote = True
            elif self._append(path, VRAM_MARKER, VRAM_LINE):
                self.ok(f"Exported OLLAMA_MAX_LOADED_MODELS=1 in {shown}")
                wrote = True
        return wrote

    def _vram_in_systemd(self):
        """A profile reaches only a server started from a shell. A user unit gets a drop-in;
        the system unit needs root, so its command is printed rather than run."""
        systemctl = find_program("systemctl")
        if not systemctl:
            return
        unit = f"{self.user_home()}/.config/systemd/user/ollama.service"
        dropin = f"{unit}.d/localgpu.conf"
        if os.path.isfile(unit):
            text = b""
            if os.path.isfile(dropin):
                with open(dropin, "rb") as handle:
                    text = handle.read()
            if b"OLLAMA_MAX_LOADED_MODELS=1" in text:
                self.skip(f"systemd user drop-in already sets it: {dropin}")
            elif self.dry_run:
                self.info(f"Would write the systemd user drop-in: {dropin}")
            else:
                try:
                    os.makedirs(os.path.dirname(dropin), exist_ok=True)
                    with open(dropin, "wb") as handle:
                        handle.write(b'[Service]\nEnvironment="OLLAMA_MAX_LOADED_MODELS=1"\n')
                except OSError as error:
                    self.warn(f"Could not write {dropin}: {error}")
                    return
                execute([systemctl, "--user", "daemon-reload"])
                execute([systemctl, "--user", "restart", "ollama"])
                self.ok(f"Wrote the systemd user drop-in: {dropin}")
        elif execute([systemctl, "list-unit-files", "ollama.service"])[0] == 0:
            self.warn("Ollama runs as a system service here, which does not read your shell profile.")
            self.note("Run this once, as root, or the setting never reaches the server:")
            self.note("  sudo systemctl edit ollama    # then add:")
            self.note("  [Service]")
            self.note('  Environment="OLLAMA_MAX_LOADED_MODELS=1"')
            self.note("  sudo systemctl restart ollama")

    # --- Step 6: VERIFY ---

    def request(self, path, body=None, timeout=120):
        """The reply's text, or None. Never through a proxy: this is this machine. From
        PowerShell an error reply is returned as well, since the messages quote it."""
        data = json.dumps(body, separators=(",", ":")).encode() if body else None
        request = urllib.request.Request(OLLAMA_URL + path, data=data,
                                         headers={"Content-Type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=timeout) as reply:
                return reply.read().decode("utf-8", "replace").rstrip("\n")
        except urllib.error.HTTPError as error:
            text = error.read().decode("utf-8", "replace").rstrip("\n")
            return text if self.powershell and '"error"' in text else None
        except (OSError, ValueError):
            return None

    def ollama_up(self):
        return self.request("/api/version", timeout=3) is not None

    def ensure_ollama_running(self):
        if self.ollama_up():
            return True
        self.info(f"Ollama is not answering on {OLLAMA_URL} - starting it ...")
        detached = {"creationflags": 0x08000000 | 0x00000200} if WINDOWS \
            else {"start_new_session": True}  # no window, own group
        try:
            subprocess.Popen(  # pylint: disable=consider-using-with
                [find_program("ollama"), "serve"], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **detached)
        except OSError:
            return False
        for _ in range(15):
            time.sleep(2)
            if self.ollama_up():
                self.ok("Ollama server is up")
                return True
        return False

    @staticmethod
    def embed_dimension(body):
        """How many numbers the reply's first embedding holds, or None."""
        try:
            payload = json.loads(body)
            vector = payload.get("embeddings") or payload.get("embedding")
        except (ValueError, AttributeError):
            return None
        # /api/embed returns a list of vectors; /api/embeddings returns one flat vector.
        if isinstance(vector, list) and vector and isinstance(vector[0], list):
            vector = vector[0]
        if not isinstance(vector, list) or not vector:
            return None
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in vector):
            return None
        return len(vector)

    def assert_on_gpu(self, model):
        """The whole reason this script exists. Never returns on a GPU failure."""
        listing = self.ollama("ps", merge=True)[1]
        base = model.split(":")[0]
        row = next((line for line in self.ollama("ps")[1].split("\n")[1:] if base in line), "")
        verbatim = ["Verbatim 'ollama ps' output:", listing]
        if not row:
            self.die(
                f"{model} ran, but 'ollama ps' does not list {model} as resident.",
                "The request was sent with an explicit 60s keep_alive, so the model should still",
                "have been loaded when we looked. A model that is gone this fast means the server",
                "evicted it immediately - which on this hardware means it could not fit, or could",
                "not run, on the GPU.",
                "", *verbatim)
        # PROCESSOR reads '100% GPU', '100% CPU', or a split like '38%/62% CPU/GPU'. Any CPU
        # at all is an offload, and a failure here. The CPU test MUST stay above the GPU test:
        # a split row holds both words, and testing GPU first would pass it.
        if "CPU" in row:
            card = f"This GPU reports compute capability {self.gpu_cc or 'unknown'}."
            if self.gpu_cc.startswith("12."):
                card = f"This is a Blackwell card (compute capability {self.gpu_cc}, sm_120)."
            vram = f"{self.gpu_vram} MiB" if self.gpu_vram else "this card's VRAM"
            self.die(
                f"{model} is running on the CPU, not the GPU.",
                f"{card} Ollama only has a kernel for sm_120 if it was built against CUDA",
                "12.8 or newer. An older build finds no usable kernel, says nothing about it,",
                "and quietly runs the model on the CPU instead - roughly an order of magnitude",
                "slower, and not what localgpu is for.",
                "", *verbatim, "",
                "What to do:",
                "  1. Update Ollama to the newest release, then re-run with "
                + self.pick("--verify-only:", "-VerifyOnly:"),
                "       " + self.pick("curl -fsSL https://ollama.com/install.sh | sh",
                                      "winget upgrade --id Ollama.Ollama -e"),
                "  2. If it still offloads, check that nothing else is holding the VRAM:",
                "       nvidia-smi",
                "  3. A partial split ('38%/62% CPU/GPU') with a clean nvidia-smi means the model",
                f"     does not fit in {vram} - use a smaller quantisation.")
        if "GPU" not in row:
            self.die(f"{model}: could not read a PROCESSOR column out of 'ollama ps'.",
                     "This script refuses to report a pass it did not actually observe.",
                     "", *verbatim)
        self.ok(f"{model} is on the GPU - {row}")

    def verify(self):
        self.step("6/6  VERIFY - a real request, on the GPU")
        if self.dry_run:
            self.info(f"Would POST an embed request for {EMBED_MODEL} to {OLLAMA_URL}/api/embed")
            self.info("Would then require 'ollama ps' to show it on GPU with no CPU offload")
            if not self.skip_models:
                self.info(f"Would do the same for {CHAT_MODEL} via {OLLAMA_URL}/api/generate")
            return
        if not find_program("ollama"):
            self.die("Ollama is not on PATH, so nothing can be verified.")
        if not self.ensure_ollama_running():
            self.die(f"Ollama is not answering on {OLLAMA_URL} after 30 seconds.",
                     "Start it by hand ('ollama serve') and re-run with "
                     + self.pick("--verify-only.", "-VerifyOnly."))

        self.info(f"Embedding a test string with {EMBED_MODEL} ...")
        text = "localgpu bootstrap verification"
        # /api/embeddings is the older endpoint, still served.
        body = self.request("/api/embed", {"model": EMBED_MODEL, "input": text,
                                           "keep_alive": "60s"}, 180) \
            or self.request("/api/embeddings", {"model": EMBED_MODEL, "prompt": text,
                                                "keep_alive": "60s"}, 180)
        if not body:
            quoted = f'{{"model":"{EMBED_MODEL}","input":"hi"}}'
            command = self.pick("curl", "curl.exe")
            quoted = self.pick(quoted, quoted.replace('"', '\\"'))
            self.die(f"The embed request to {OLLAMA_URL} returned nothing.",
                     "Reproduce it by hand:",
                     f"  {command} -s {OLLAMA_URL}/api/embed -d '{quoted}'")
        if '"error"' in body:
            self.die("Ollama rejected the embed request.", "Its reply, verbatim:", body)
        dimension = self.embed_dimension(body)
        if not dimension:
            self.die("The embed reply contained no usable embedding.",
                     "Its reply, verbatim:", body)
        self.ok(f"Embedded - {EMBED_MODEL} returned {dimension} dimensions")
        self.assert_on_gpu(EMBED_MODEL)

        # The 137M embedding model runs anywhere, so on its own it would be a false green.
        # The 7B chat model is the one that has to fit and has to find an sm_120 kernel.
        if self.skip_models:
            option = self.pick("--skip-models", "-SkipModels")
            self.skip(f"{option} given - not loading {CHAT_MODEL} to check its placement")
        else:
            self.info(f"Generating one token with {CHAT_MODEL} (loads ~5 GB, give it a minute) ...")
            body = self.request("/api/generate", {
                "model": CHAT_MODEL, "prompt": "ok", "stream": False,
                "options": {"num_predict": 1}, "keep_alive": "60s"}, 600)
            if not body:
                quoted = f'{{"model":"{CHAT_MODEL}","prompt":"ok","stream":false}}'
                self.die(f"The generate request for {CHAT_MODEL} returned nothing.",
                         "Reproduce it by hand:",
                         self.pick(f"  curl -s {OLLAMA_URL}/api/generate -d '{quoted}'",
                                   f"  ollama run {CHAT_MODEL} ok"))
            if '"error"' in body:
                self.die(f"Ollama rejected the generate request for {CHAT_MODEL}.",
                         "Its reply, verbatim:", body)
            self.ok(f"{CHAT_MODEL} answered")
            self.assert_on_gpu(CHAT_MODEL)
        self.heading("Verified: every model checked loads on the GPU with no CPU offload.", 32)

    # --- Usage, options, and the order of it all ---

    def usage(self):
        """The launcher's banner is the usage text: one copy cannot drift from itself."""
        name = self.pick("bootstrap.sh", "bootstrap.ps1")
        with open(os.path.join(SCRIPT_DIR, name), encoding="utf-8-sig") as handle:
            text = handle.read()
        if self.powershell:
            self._print(text.split("<#", 1)[1].split("#>", 1)[0].strip())
            return
        lines = text.split("\n")[1:34]
        self._print("\n".join(re.sub("^#+ ?", "", line) for line in lines))

    def parse(self, args):
        """The bash options, read in order. bootstrap.ps1 passes its own in this form."""
        flags = {"--yes": "yes", "-y": "yes", "--dry-run": "dry_run",
                 "--skip-models": "skip_models", "--verify-only": "verify_only"}
        args = list(args)
        while args:
            arg = args.pop(0)
            if arg in flags:
                setattr(self, flags[arg], True)
            elif arg == "--install-root":
                self.install_root = args.pop(0) if args else ""
            elif arg in ("--help", "-h"):
                self.usage()
                raise Stop(0)
            else:
                print(f"Unknown option: {arg} (try --help)", file=sys.stderr, flush=True)
                raise Stop(2)

    def places(self, say):
        say(f"install root : {self.shown(self.home)}")
        say(f"venv         : {self.shown(self.venv)}")
        say(f"index        : {self.shown(self.index)}")

    def run(self, args):
        self.parse(args)
        self.choose_root()
        self.check_other_root_duplicate()
        dry_run, verify_only = self.pick(("--dry-run", "--verify-only"), ("-DryRun", "-VerifyOnly"))
        self.heading("localgpu bootstrap", blank=False)
        self.places(self.info)
        self.info(f"ollama       : {OLLAMA_URL}")
        if self.dry_run:
            self.info(f"mode         : {dry_run} (nothing will be changed)")
        if self.verify_only:
            self.info(f"mode         : {verify_only} (steps 1 and 6 only)")

        if not (self.dry_run or self.verify_only):   # those two install nothing
            self.check_released()
        # Step 1 always runs: it only reads, and step 6's diagnosis needs its answers.
        self.check_driver()
        # Steps 2, 4 and 6 all ask "is Ollama installed?", and a verify-only run skips 2.
        self.find_ollama()
        if self.verify_only:
            self.skip(f"{verify_only} given - skipping steps 2-5")
        else:
            self.install_ollama()
            self.install_venv()
            self.expose_cli()
            self.install_models()
            self.set_vram_discipline()
        self.verify()

        self.step("Done")
        self.places(self.ok)
        self.ok(f"models       : {EMBED_MODEL}, {CHAT_MODEL}")
        if self.dry_run:
            self.info(f"This was a {dry_run}. Nothing was installed, written, or verified.")
            return
        self.info("Re-run any time; every step above detects before it acts.")
        self.info("To re-check the GPU path alone: "
                  + self.pick("./bootstrap.sh --verify-only", ".\\bootstrap.ps1 -VerifyOnly"))
        if not self.verify_only:
            self.info("")
            self.info("IMPORTANT: this shell does not see the PATH change above - open a NEW"
                      + self.pick(" shell", ""))
            self.info(self.pick("before 'localgpu' will resolve there.",
                                'PowerShell window before "localgpu" will resolve there.'))


def main(argv):
    if argv[:1] != ["--shell"] or argv[1:2] not in (["bash"], ["powershell"]) or "--" not in argv:
        print("Run bootstrap.sh or bootstrap.ps1; they start this file.", file=sys.stderr)
        return 2
    clean_environment()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace", newline="\n" if argv[1] == "bash" else None)
    split = argv.index("--")
    try:
        Bootstrap(argv[1], "--tty" in argv[:split]).run(argv[split + 1:])
    except Stop as stop:
        return stop.args[0]
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
