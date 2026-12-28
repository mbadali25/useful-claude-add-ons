#!/usr/bin/env python3
"""The localgpu and gizmoduck bootstraps do in Python what they did in bash and PowerShell.

CLDDEV-359 moved the steps of four scripts into two bootstrap.py files. This runs the scripts as
they were (scripts/_test/data/localgpu_bootstrap_frozen.*, plugin/gizmoduck/scripts/_test/data/
bootstrap_frozen.*) and today's in two equal temporary homes, and compares the exit status, both
outputs, every program started with its arguments, every request to the Ollama server and every
file left behind. Where today's differs on purpose, the case names the difference.

The launchers are then checked on their own: what they pass on, that they and what they start
load nothing from the working directory, what they say without bootstrap.py or a python, and that
only the released bootstrap.py and its released neighbours are run, whatever folder a launcher
takes for its own. That includes the digests being up to date (scripts/bootstrap-digests.py).

Nothing is installed and no real setting is read or written: HOME and the install roots are
temporary, and every program that could install or download is a stub. launch_guard.py starts
every program, and keeps the host's package managers out of reach. Full runs need a POSIX host, where the
stubs can be scripts; Windows compares the runs that change nothing.

Run: python3 scripts/_test/bootstrap-port.py [part of a case's name]
Exit 0 all passed, 1 a failure. Cases this host cannot run are printed as SKIP.
"""
import hashlib
import http.server
import itertools
import json
import os
import pathlib
import platform
import re
import shutil
import sys
import threading
import zipfile

from launch_guard import Guard, Unguarded

ROOT = pathlib.Path(__file__).resolve().parents[2]
DATA = ROOT / "scripts/_test/data"
LOCALGPU = ROOT / "plugin/localgpu"
GIZMODUCK = ROOT / "plugin/gizmoduck"
WINDOWS = os.name == "nt"
REAL = pathlib.Path(sys.executable).as_posix()
BASH = shutil.which("bash")
PWSH = shutil.which("pwsh")
SHELLS = [shell for shell in (PWSH, shutil.which("powershell") if WINDOWS else None) if shell]
EMBED, CHAT = "nomic-embed-text", "qwen2.5-coder:7b-instruct-q4_K_M"
ANSI = re.compile(r"\x1b\[[0-9;]*m")

GUARD = Guard("bootstrap-port-")
passed, failures, skips = 0, [], []
only = sys.argv[1] if len(sys.argv) > 1 else ""


def check(desc, good, detail=""):
    global passed  # pylint: disable=global-statement
    if good:
        passed += 1
    else:
        failures.append(f"{desc}\n    {detail}")


def compare(desc, old, new):
    """Line by line, so that a failure names the first difference."""
    if old == new:
        check(desc, True)
        return
    old, new = ([line[:300] for line in str(text).split("\n")] for text in (old, new))
    at = next((i for i, pair in enumerate(zip(old, new)) if pair[0] != pair[1]),
              min(len(old), len(new)))
    check(desc, False, f"line {at + 1}\n      was {old[at:at + 3]}\n      now {new[at:at + 3]}")


# --- One temporary machine ----------------------------------------------------------

LOG = 'echo "{name} $*" >> "$WORLD/log"\n'

PYTHON = """case "$*" in
  *"-m venv "*) for last; do :; done
    echo "python -m venv $last" >> "$WORLD/log"
    [ -f "$WORLD/no-venv" ] && { echo "Error: ensurepip is not available" >&2; exit 1; }
    mkdir -p "$last/bin"; cp "$WORLD/bin/python3" "$last/bin/python" ;;
  *"-m pip freeze"*) cat "$WORLD/packages" 2>/dev/null ;;
  *"-m pip install"*) echo "python $*" >> "$WORLD/log"
    [ -f "$WORLD/no-pip" ] && { echo "ERROR: No matching distribution" >&2; exit 1; }
    for last; do :; done
    echo "$last" >> "$WORLD/packages"
    case "$*" in *" -e "*) : > "${0%/*}/localgpu"; chmod 755 "${0%/*}/localgpu" ;; esac ;;
  *"-m site --user-base"*) echo "$WORLD/user-base" ;;
  *numpy.__version__*) grep -qx numpy "$WORLD/packages" 2>/dev/null && echo 2.0.0 ;;
  *"import localgpu_cli"*) grep -q plugin "$WORLD/packages" 2>/dev/null ;;
  *) exec "REAL" "$@" ;;
esac
""".replace("REAL", REAL)

OLLAMA = """[ "$1" = --version ] || echo "ollama $*" >> "$WORLD/log"
case "$1" in
  --version) echo "ollama version is 0.12.0" ;;
  list) echo "NAME ID SIZE MODIFIED"; cat "$WORLD/models" 2>/dev/null ;;
  pull) [ -f "$WORLD/no-pull" ] && exit 1; echo "$2 0a1b 4GB now" >> "$WORLD/models" ;;
  ps) echo "NAME ID SIZE PROCESSOR UNTIL"; cat "$WORLD/ps" 2>/dev/null ;;
esac
exit 0
"""

NVIDIA = """case "$*" in
  *compute_cap*) cat "$WORLD/gpu" ;;
  *query-gpu=name*) cat "$WORLD/gpu-name" 2>/dev/null ;;
  *driver_version*) echo 570.1 ;;
esac
[ ! -f "$WORLD/gpu-broken" ]
"""

SYSTEMCTL = LOG.format(name="systemctl") + '[ -f "$WORLD/system-unit" ]\n'


class World:
    """A HOME, a PATH of stubs, and a copy of the plugin directory."""

    def __init__(self, base, plugin, script):
        self.base = base
        self.home, self.bin, self.plugin = base / "home", base / "bin", base / "plugin"
        for folder in (self.home, self.bin, self.plugin):
            folder.mkdir(parents=True)
        (base / "log").touch()
        self.script = self.plugin / f"bootstrap{script.suffix}"
        shutil.copy(script, self.script)
        if "frozen" not in script.name:
            shutil.copy(plugin / "bootstrap.py", self.plugin)
        self.env = GUARD.env(self.bin, WORLD=base.as_posix(), HOME=str(self.home),
                             USERPROFILE=str(self.home), LOCALAPPDATA=str(base / "local"),
                             XDG_CACHE_HOME=str(base / "cache"), XDG_DATA_HOME=str(base / "data"),
                             ProgramFiles=str(base / "program-files"), PYTHONDONTWRITEBYTECODE="1",
                             PIP_NO_INDEX="1")
        for name in ("LOCALGPU_HOME", "OLLAMA_MAX_LOADED_MODELS", "GITHUB_TOKEN",
                     "GIZMODUCK_HOME", "GIZMODUCK_BOOTSTRAP_FORCE"):
            self.env.pop(name, None)

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8", newline="\n")
        path.chmod(0o755)

    def write(self, name, text):
        path = self.base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def tidy(self, text):
        for form in (str(self.base), self.base.as_posix(),
                     re.sub("^([A-Za-z]):", lambda m: "/" + m.group(1).lower(),
                            self.base.as_posix())):
            text = text.replace(form, "<base>")
        return text.replace("\r\n", "\n")

    def files(self):
        """Every file under HOME and the install roots, with what it holds."""
        found = []
        for top in ("home", "data", "local", "root", "inst-bin", "inst-opt"):
            for path in sorted((self.base / top).rglob("*")):
                if "powershell" in str(path).lower():
                    continue   # PowerShell's own history and start-up cache
                if path.is_symlink():
                    found.append(f"{path} -> {os.readlink(path)}")
                elif path.is_file():
                    found.append(f"{path}: {path.read_bytes()!r}")
                else:
                    found.append(f"{path}/")
        return self.tidy("\n".join(found))

    def run(self, argv, cwd=None):
        done = GUARD.launch(argv, self.env, cwd or self.base, timeout=240)
        out, err = (self.tidy(ANSI.sub("", part.decode("utf-8", "replace")))
                    for part in (done.stdout, done.stderr))
        return {"exit status": done.returncode, "stdout": out, "stderr": err}


# What the old scripts used to read and write text. The port does that itself.
TEXT_TOOLS = ("dirname", "readlink", "mktemp", "sed", "grep", "head", "tail", "cut", "sort", "awk",
              "sha256sum", "find", "cat", "rmdir", "uname", "basename", "tr", "seq", "sleep",
              "wc", "nohup", "stat", "touch", "date", "printf", "true")


def basic_tools(world):
    """The system's own basic tools beside the stubs, so that PATH can be those alone: never a
    real package manager, scanner, Ollama or driver."""
    for name in ("mkdir", "rm", "mv", "cp", "ln", "chmod", "tee", "env", "tar", "unzip", "sh",
                 "bash") + TEXT_TOOLS:
        if shutil.which(name) and not (world.bin / name).exists():
            (world.bin / name).symlink_to(shutil.which(name))


def in_shell(script, *args):
    if script.suffix == ".sh":
        return [BASH, script.as_posix(), *args]
    return [PWSH or SHELLS[0], "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(script), *args]


# --- localgpu ---------------------------------------------------------------------------

class FakeOllama(http.server.BaseHTTPRequestHandler):
    """What answers on Ollama's port. `replies` maps a path to (status, text)."""
    replies, seen = {}, []

    def _answer(self):
        size = int(self.headers.get("Content-Length") or 0)
        sent = self.rfile.read(size).decode()
        if self.path != "/api/version":
            self.seen.append(f"{self.path} {json.dumps(json.loads(sent), sort_keys=True)}")
        status, text = self.replies.get(self.path, (404, "404 page not found"))
        self.send_response(status)
        # As Ollama does. Without it PowerShell hands back bytes instead of text.
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text.encode())

    do_GET = do_POST = _answer

    def log_message(self, *_args):  # pylint: disable=arguments-differ
        pass


GOOD = {"/api/version": (200, '{"version":"0.12.0"}'),
        "/api/embed": (200, '{"embeddings":[[0.1,0.2,0.3]]}'),
        "/api/generate": (200, '{"response":"ok"}')}
ON_GPU = f"{EMBED}:latest 1 1GB 100% GPU soon\n{CHAT} 2 5GB 100% GPU soon\n"


def copy_released(folder):
    """The files of the localgpu plugin that its bootstrap installs."""
    shutil.copy(LOCALGPU / "pyproject.toml", folder)
    for name in ("cli", "mcp"):
        shutil.copytree(LOCALGPU / name, folder / name,
                        ignore=shutil.ignore_patterns("_test", "__pycache__", "*.egg-info"))


def localgpu_world(base, script):
    world = World(base, LOCALGPU, script)
    copy_released(world.plugin)
    world.write("gpu", "RTX 5070, 12.0, 570.1, 8192\n")
    world.write("ps", ON_GPU)
    world.stub("nvidia-smi", NVIDIA)
    world.stub("ollama", OLLAMA)
    if not WINDOWS:
        basic_tools(world)
    if WINDOWS:
        # A bash on Windows finds the script; a native program needs the .cmd.
        (world.bin / "nvidia-smi.cmd").write_text(
            "@echo off\necho %* | findstr compute_cap >nul && type \"%WORLD%\\gpu\"\nexit /b 0\n",
            encoding="ascii")
        (world.bin / "ollama.cmd").write_text(
            "@echo off\nif \"%1\"==\"--version\" echo ollama version is 0.12.0\n"
            "if not \"%1\"==\"--version\" echo ollama %*>>\"%WORLD%\\log\"\n"
            "if \"%1\"==\"list\" echo NAME ID SIZE MODIFIED\nexit /b 0\n", encoding="ascii")
    else:
        world.stub("python3", PYTHON)
        world.stub("systemctl", SYSTEMCTL)
        world.stub("curl", 'case "$*" in *install.sh*) echo "curl $*" >> "$WORLD/log"\n'
                   '  [ -f "$WORLD/offline" ] && exit 6\n  cat "$WORLD/install.sh"; exit 0 ;; esac\n'
                   f'exec {shutil.which("curl")} "$@"\n')
        world.env["PATH"] = str(world.bin)
    return world


def no_ollama(world):
    """Not installed; the installer puts it beside the other stubs."""
    (world.bin / "ollama").rename(world.base / "ollama-stub")
    (world.base / "ollama-stub").chmod(0o755)
    world.write("install.sh", 'echo "installing"; cp "$WORLD/ollama-stub" "$WORLD/bin/ollama"\n')
    world.stub("winget", LOG.format(name="winget") + '[ -f "$WORLD/offline" ] && exit 5\n'
               'mkdir -p "$LOCALAPPDATA/Programs/Ollama"\n'
               'cp "$WORLD/ollama-stub" "$LOCALAPPDATA/Programs/Ollama/ollama"\n'
               'cp "$WORLD/ollama-stub" "$LOCALAPPDATA/Programs/Ollama/ollama.exe"\n'
               '[ -f "$WORLD/own-folder" ] || cp "$WORLD/ollama-stub" "$WORLD/bin/ollama"\n')


def write(name, text=""):
    return lambda world: world.write(name, text)


def drop(name):
    return lambda world: (world.bin / name).unlink()


def both(*steps):
    return lambda world: [step(world) for step in steps]


BASHRC = ("alias ls='ls -F'\n"
          "\n# Added by localgpu bootstrap - exposes the venv console scripts\n"
          'export PATH="/old/place/bin:$PATH"\nexport EDITOR=vi\n')

OWN_FOLDER = "winget leaves Ollama off PATH"

# name, arguments (bash form), what is different about the machine, the server's replies.
LOCALGPU_FULL = [
    ("a first run", ["--yes"], None, {}),
    ("a profile with a stale entry", ["--yes"],
     both(write("home/.bashrc", BASHRC), write("home/.zshrc", "# mine")), {}),
    ("a systemd user unit", ["--yes"],
     write("home/.config/systemd/user/ollama.service", "[Service]\n"), {}),
    ("a systemd system unit", ["--yes"], write("system-unit"), {}),
    ("no models wanted", ["--yes", "--skip-models"], None, {}),
    ("Ollama is installed first", ["--yes"], no_ollama, {}),
    (OWN_FOLDER, ["--yes"], both(no_ollama, write("own-folder")), {}),
    ("the Ollama installer fails", ["--yes"], both(no_ollama, write("offline")), {}),
    ("the venv cannot be made", ["--yes"], write("no-venv"), {}),
    ("pip fails", ["--yes"], write("no-pip"), {}),
    ("no requirements and no project", ["--yes"],
     lambda world: [shutil.rmtree(world.plugin / "mcp"),
                    (world.plugin / "pyproject.toml").unlink()], {}),
    ("a pull fails", ["--yes"], write("no-pull"), {}),
    ("the only check is the last step", ["--verify-only"], None, {}),
    ("the model is on the CPU", ["--verify-only"],
     write("ps", f"{EMBED}:latest 1 1GB 100% CPU soon\n"), {}),
    ("the model is split", ["--verify-only"],
     both(write("ps", f"{EMBED} 1 1GB 100% GPU soon\n{CHAT} 2 5GB 38%/62% CPU/GPU soon\n"),
          write("gpu", "RTX 3070, 8.6, 550.2, 8192\n")), {}),
    ("the model is not listed", ["--verify-only"], write("ps", ""), {}),
    ("the listing has no processor", ["--verify-only"], write("ps", f"{EMBED} 1 1GB\n"), {}),
    ("an old Ollama has only the old endpoint", ["--verify-only", "--skip-models"], None,
     {"/api/embed": (404, "404 page not found"),
      "/api/embeddings": (200, '{"embedding":[1,2,3,4]}')}),
    ("the server returns an error with 200", ["--verify-only"], None,
     {"/api/embed": (200, '{"error":"model not found"}')}),
    ("the embedding is empty", ["--verify-only"], None, {"/api/embed": (200, '{"embeddings":[]}')}),
    ("the embedding holds no numbers", ["--verify-only"], None,
     {"/api/embed": (200, '{"embeddings":[["a"]]}')}),
    ("the server answers nothing", ["--verify-only"], None, {"/api/embed": (200, "")}),
    ("generating fails", ["--verify-only"], None, {"/api/generate": (200, '{"error":"no room"}')}),
    ("an old driver", ["--verify-only"],
     both(write("gpu", 'Field "compute_cap" is not valid.\n'), write("gpu-name", "GTX 1080\n")), {}),
    ("the driver is broken", ["--verify-only"], write("gpu-broken"), {}),
    ("the driver reports no GPU", ["--verify-only"], write("gpu", ""), {}),
    ("there is no Ollama to check", ["--verify-only"], drop("ollama"), {}),
]
READ_ONLY = [
    ("a dry run", ["--dry-run"], None, {}),
    ("a dry run without models", ["--dry-run", "--skip-models", "--yes"], None, {}),
    ("help", ["--help"], None, {}),
]
# bootstrap.sh only, different on purpose, and what bootstrap.ps1 always did: a reply with no
# numbers in it was a warning about a missing JSON parser, and an old driver's error sentence
# was taken for the GPU's name.
STRICTER = {
    "the embedding is empty": (1, "stderr", "The embed reply contained no usable embedding."),
    "the embedding holds no numbers": (1, "stderr",
                                       "The embed reply contained no usable embedding."),
    "an old driver": (0, "stdout", "GPU     : GTX 1080"),
}
PS_OPTIONS = {"--yes": "-Yes", "--dry-run": "-DryRun", "--skip-models": "-SkipModels",
              "--verify-only": "-VerifyOnly", "--install-root": "-InstallRoot", "--help": "-Help",
              "--nonsense": "--nonsense"}


def localgpu_pair(base, suffix, name, args, prepare, replies, rooted):
    """The same run, old and new; twice each, since a second run must change nothing."""
    desc = f"localgpu{suffix}: {name}"
    if only not in desc:
        return
    results = []
    for label, script in (("old", DATA / f"localgpu_bootstrap_frozen{suffix}"),
                          ("new", LOCALGPU / f"bootstrap{suffix}")):
        world = localgpu_world(base / f"{re.sub('[^a-z]', '', desc)}-{label}", script)
        if prepare:
            prepare(world)
        FakeOllama.replies = {**GOOD, **replies}
        full = list(args) + (["--install-root", (world.base / "root").as_posix()] if rooted else [])
        if suffix == ".ps1":
            full = [PS_OPTIONS.get(arg, arg) for arg in full]
        got = {}
        for turn in ("", ", again") if args == ["--yes"] else ("",):
            FakeOllama.seen.clear()
            for key, value in world.run(in_shell(world.script, *full)).items():
                got[key + turn] = value
            got["requests" + turn] = "\n".join(FakeOllama.seen)
        got["programs"] = world.tidy((world.base / "log").read_text(encoding="utf-8"))
        got["files"] = world.files()
        results.append(got)
    old, new = results  # pylint: disable=unbalanced-tuple-unpacking
    if name == "help":
        old["stdout"], new["stdout"] = old["stdout"].strip(), new["stdout"].strip()
    if suffix == ".ps1":
        # PowerShell writes the blank lines around a failure or not, depending on its version.
        for got in results:
            for key in [key for key in got if key.startswith("stderr")]:
                got[key] = "\n".join(line for line in got[key].split("\n") if line.strip())
        if name == OWN_FOLDER:
            # The old script joined PATH with ";", so only Windows can run its half of this.
            check(f"{desc}: found in the folder winget installs to", new["exit status"] == 0
                  and "Installed Ollama" in new["stdout"], new)
            return
    elif name in STRICTER:
        status, stream, text = STRICTER[name]
        check(f"{desc}: the old script went on", old["exit status"] == 0, old)
        check(f"{desc}: today's says what is wrong", new["exit status"] == status
              and text in new[stream], new)
        return
    for key, value in old.items():
        compare(f"{desc}: {key}", value, new[key])


def localgpu_cases(base):
    suffixes = [suffix for suffix, shell in ((".sh", BASH), (".ps1", SHELLS)) if shell]
    cases = [(case, True) for case in READ_ONLY]
    server = None
    if WINDOWS:
        skips.append("localgpu full runs: the stubs are shell scripts")
    else:
        try:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 11434), FakeOllama)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            cases += [(case, index % 2 == 0) for index, case in enumerate(LOCALGPU_FULL)]
        except OSError as error:
            skips.append(f"localgpu full runs: port 11434 is in use ({error})")
    for suffix in suffixes:
        for (name, args, prepare, replies), rooted in cases:
            if (suffix == ".ps1" and "systemd" in name) or (suffix == ".sh" and name == OWN_FOLDER):
                continue
            localgpu_pair(base, suffix, name, args, prepare, replies, rooted)
    if BASH:
        localgpu_pair(base, ".sh", "an unknown option", ["--nonsense"], None, {}, False)
    if server:
        if BASH:
            planted_ollama_cases(base)
        server.shutdown()
        server.server_close()
    if not PWSH and not SHELLS:
        skips.append("bootstrap.ps1: no PowerShell")


# --- gizmoduck --------------------------------------------------------------------------

DUCK_STUBS = {
    "id": "echo ${FAKE_UID:-0}\n",
    "sudo": LOG.format(name="sudo") + '[ "$1" = -n ] && shift\nexec "$@"\n',
    "apt-get": LOG.format(name="apt-get") + 'case "$*" in *"$APT_FAILS"*) exit 100 ;; esac\n',
    "timeout": LOG.format(name="timeout") + 'shift; exec "$@"\n',
    "pip3": LOG.format(name="pip3") + 'mkdir -p "$WORLD/user-base/bin"\n'
            'for last; do :; done; cp "$WORLD/bin/id" "$WORLD/user-base/bin/$last"\n',
    "python": LOG.format(name="python"),
    "python3": PYTHON,
    "perl": 'case "$*" in *-Version*) echo "Nikto 2.6.1 (LW 2.5)" ;; esac\n',
    "java": 'echo "openjdk version \\"17.0.1\\"" >&2\n',
    "hexdump": "exit 0\n",
    "winget": LOG.format(name="winget") + 'case "$*" in *Trivy*) exit 3 ;; esac\n',
    "nuclei": LOG.format(name="nuclei") + 'case "$1" in -version) echo "v3 banner" >&2 ;;\n'
              '  *) [ -f "$WORLD/no-templates" ] && exit 1; mkdir -p "$HOME/nuclei-templates/dns"\n'
              '     echo "id: x" > "$HOME/nuclei-templates/dns/x.yaml" ;; esac\n',
    "git": LOG.format(name="git") + """case "$*" in
  *ls-remote*) [ -f "$WORLD/no-git" ] && exit 128
    printf '1\\trefs/tags/v2.9.1\\n2\\trefs/tags/v2.10.0\\n3\\trefs/tags/v3.0.0-rc1\\n' ;;
  *clone*) for last; do :; done; mkdir -p "$last/.git" "$last/program" "$last/http"
    echo "id: y" > "$last/http/y.yaml"; echo perl > "$last/program/nikto.pl"
    echo sh > "$last/testssl.sh"; echo py > "$last/sqlmap.py" ;;
esac
""",
    "curl": LOG.format(name="curl") + """out=""; url=""; prev=""
for a; do [ "$prev" = -o ] && out="$a"; case "$a" in http*) url="$a" ;; esac; prev="$a"; done
case "$url" in
  *api.github.com*) [ -f "$WORLD/no-api" ] && exit 22; printf '{\\n  "tag_name": "v2.10.0"\\n}\\n' ;;
  *install.sh) [ -f "$WORLD/no-script" ] && exit 22; echo 'echo "trivy script $*" >> "$WORLD/log"' ;;
  *) cp "$WORLD/assets/${url##*/}" "$out" || exit 22 ;;
esac
""",
}
DUCK_BASH = [
    ("everything works, as root", [], {}, ()),
    ("everything works, through sudo", [], {"FAKE_UID": "1000"}, ()),
    ("nothing answers", [], {}, ("no-api", "no-git", "no-script")),
    ("the API is refused", [], {}, ("no-api", "no-script")),
    ("the templates come from git", [], {}, ("no-templates",)),
    ("no templates anywhere", [], {}, ("no-templates", "no-api", "no-git")),
    ("an apt package fails", [], {"APT_FAILS": "install -y nmap"}, ()),
    ("everything is replaced", [], {"GIZMODUCK_BOOTSTRAP_FORCE": "1"}, ()),
    ("a user install", ["--user"], {"FAKE_UID": "1000"}, ()),
    ("a user install, the API refused", ["--user"], {"FAKE_UID": "1000"}, ("no-api", "no-script")),
    ("a dry run", ["--dry-run"], {}, ()),
    ("a user dry run", ["--user", "--dry-run"], {}, ()),
    ("help", ["--help"], {}, ()),
    ("an unknown option", ["--user", "--nonsense"], {}, ()),
]


def duck_assets(world):
    folder = world.base / "assets"
    folder.mkdir()
    script = "#!/bin/sh\necho version 2.10.0\n"

    def archive(name, entries):
        with zipfile.ZipFile(folder / name, "w") as opened:
            for entry in entries:
                info = zipfile.ZipInfo(entry)
                info.external_attr = 0o755 << 16
                opened.writestr(info, script)

    machine = "arm64" if platform.machine() in ("aarch64", "arm64") else "amd64"
    archive(f"nuclei_2.10.0_linux_{machine}.zip", ["nuclei"])
    archive("nuclei_2.10.0_windows_amd64.zip", ["nuclei.exe"])
    archive("dependency-check-2.10.0-release.zip",
            ["dependency-check/bin/dependency-check.sh", "dependency-check/lib/a.jar"])
    archive("ZAP_2.10.0_Crossplatform.zip", ["ZAP_2.10.0/zap.sh", "ZAP_2.10.0/zap-2.10.0.jar"])
    # The sums do not match on purpose: nuclei must be refused.
    world.write("assets/nuclei_2.10.0_checksums.txt", "".join(
        f"{'0' * 64}  {path.name}\n" for path in sorted(folder.iterdir())))


def duck_world(base, script, env, markers):
    world = World(base, GIZMODUCK, script)
    for name, body in DUCK_STUBS.items():
        world.stub(name, body)
    basic_tools(world)
    duck_assets(world)
    for marker in markers:
        world.write(marker, "")
    for name in ("inst-bin", "inst-opt", "lists"):
        (world.base / name).mkdir()
    world.env.update({"PATH": str(world.bin), "APT_FAILS": "(none)", "GIZMODUCK_BOOTSTRAP_TEST": "1",
                      "GIZMODUCK_APT_LISTS_DIR": str(world.base / "lists"), **env})
    return world


# The old script read its skipped tools back with `mapfile`, which bash has had since 4.0. Under
# an older one (macOS ships 3.2) these cases lose the list: no GIZMODUCK_BOOTSTRAP_SKIPPED line,
# and "all tools installed" where nothing failed.
# Today's script does not, so there, and only there, the two differ on purpose.
NO_MAPFILE = ("a user install", "a user install, the API refused")
MAPFILE_ERROR = re.compile(r"^<base>/plugin/bootstrap\.sh: line \d+: mapfile: command not found\n",
                           re.MULTILINE)


def bash_major():
    """The major version of BASH, or None when it cannot be told."""
    done = GUARD.launch([BASH, "-c", 'echo "${BASH_VERSINFO[0]}"'], GUARD.env(), GUARD.base,
                        text=True)
    said = done.stdout.strip()
    return int(said) if done.returncode == 0 and said.isdigit() else None


def old_as_expected(old, name, major):
    """What today's script has to print, given the old one's run. `old` comes back untouched
    unless this is a NO_MAPFILE case under a bash known to be older than 4, and unless the old
    run shows the whole defect."""
    if major is None or major >= 4 or name not in NO_MAPFILE:
        return old
    skipped = re.findall(r"^>> (.+): SKIPPED - needs ", old["stdout"], re.MULTILINE)
    done = ">> all tools installed.\n"
    stderr, errors = MAPFILE_ERROR.subn("", old["stderr"])
    if not skipped or errors != 1 or "GIZMODUCK_BOOTSTRAP_SKIPPED" in old["stdout"]:
        return old
    stdout = old["stdout"]
    report = f"GIZMODUCK_BOOTSTRAP_SKIPPED: {' '.join(skipped)}\n"
    if stdout.endswith(done):
        stdout = stdout[:-len(done)]
        report = (f">> every tool this mode can install is installed; {len(skipped)} skipped.\n"
                  + report)
    elif " tool(s) failed to install: " not in stderr:
        return old
    return dict(old, stdout=stdout + report, stderr=stderr)


def bash_exception_cases():
    """The control for old_as_expected, on made-up output, so that every host runs it."""
    desc = "gizmoduck.sh: the old-bash exception"
    if only not in desc:
        return
    old = {"stdout": ">> nmap: SKIPPED - needs a package manager (add 'nmap' to the image)\n\n"
                     ">> all tools installed.\n",
           "stderr": "<base>/plugin/bootstrap.sh: line 813: mapfile: command not found\n"}
    for name in NO_MAPFILE:
        got = old_as_expected(old, name, 3)
        check(f"{desc}: applies to {name} under bash 3", got["stderr"] == "" and got["stdout"]
              .endswith("1 skipped.\nGIZMODUCK_BOOTSTRAP_SKIPPED: nmap\n"), got)
        failed = {"stdout": old["stdout"].replace(">> all tools installed.\n", ""),
                  "stderr": old["stderr"] + "!! 1 tool(s) failed to install: trivy\n"}
        got = old_as_expected(failed, name, 3)
        check(f"{desc}: applies to {name} under bash 3 with a tool failed",
              got["stdout"] == failed["stdout"] + "GIZMODUCK_BOOTSTRAP_SKIPPED: nmap\n"
              and "mapfile" not in got["stderr"], got)
        for major in (4, 5, None):
            check(f"{desc}: not to {name} under bash {major}",
                  old_as_expected(old, name, major) == old, old_as_expected(old, name, major))
    check(f"{desc}: not to another case under bash 3",
          old_as_expected(old, "everything works, as root", 3) == old, old)
    check(f"{desc}: names only cases there are",
          set(NO_MAPFILE) <= {case[0] for case in DUCK_BASH}, NO_MAPFILE)


def duck_bash_cases(base):
    major = bash_major()
    for name, args, env, markers in DUCK_BASH:
        desc = f"gizmoduck.sh: {name}"
        if only not in desc:
            continue
        results = []
        for label, script in (
                ("old", GIZMODUCK / "scripts/_test/data/bootstrap_frozen.sh"),
                ("new", GIZMODUCK / "bootstrap.sh")):
            world = duck_world(base / f"{re.sub('[^a-z]', '', desc)}-{label}", script, env, markers)
            if "--user" not in args:
                world.env.update(GIZMODUCK_BIN_DIR=str(world.base / "inst-bin"),
                                 GIZMODUCK_OPT_DIR=str(world.base / "inst-opt"))
            got = world.run(in_shell(world.script, *args))
            log = world.tidy((world.base / "log").read_text(encoding="utf-8"))
            # The header file the token goes in has a name of its own on each run.
            got["programs"] = re.sub("clone[.][A-Za-z0-9_]+", "clone.X", log)
            got["files"] = world.files()
            results.append(got)
        old, new = results  # pylint: disable=unbalanced-tuple-unpacking
        for key in ("stdout", "stderr"):   # the banner names the file the function is in now
            old[key] = old[key].replace("update_nuclei_templates() below",
                                        "update_nuclei_templates() in bootstrap.py")
        # The old script piped curl into sudo, so either could be first in the log.
        old["programs"] = re.sub("(sudo -n sh -s -- -b .*\n)(curl .*/install[.]sh\n)", r"\2\1",
                                 old["programs"])
        if "no-script" in markers:
            # Purposely different: the install script is fetched whole before it is run, so a
            # failed download starts no `sh` with nothing to do.
            old["programs"] = re.sub("sudo -n sh -s -- -b .*\n", "", old["programs"])
        old = old_as_expected(old, name, major)
        for key, value in old.items():
            compare(f"{desc}: {key}", value, new[key])


PS_NETWORK = r"""
function Get-Stub($Uri, $OutFile) {
  Add-Content -Path "$env:WORLD/log" -Value "fetch $Uri"
  if ($Uri -like '*api.github.com*') {
    if (Test-Path "$env:WORLD/no-api") { throw "403 $Uri" }
    return [pscustomobject]@{ tag_name = 'v2.10.0' }
  }
  $asset = Join-Path "$env:WORLD/assets" ($Uri -split '/')[-1]
  if (-not (Test-Path $asset)) { throw "404 $Uri" }
  Copy-Item $asset $OutFile
}
function Invoke-RestMethod { param($Uri, $TimeoutSec, $Headers) Get-Stub $Uri }
function Invoke-WebRequest { param($Uri, $OutFile, $TimeoutSec, $Headers) Get-Stub $Uri $OutFile }
"""
PY_NETWORK = """
import importlib.util, json, os, shutil, sys
world = os.environ["WORLD"]
spec = importlib.util.spec_from_file_location("bootstrap", world + "/plugin/bootstrap.py")
port = importlib.util.module_from_spec(spec)
spec.loader.exec_module(port)

def fetch(url, path=None, timeout=0):
    with open(world + "/log", "a", encoding="utf-8") as log:
        log.write(f"fetch {url}\\n")
    if "api.github.com" in url:
        if os.path.exists(world + "/no-api"):
            raise OSError(f"403 {url}")
        return json.dumps({"tag_name": "v2.10.0"})
    asset = world + "/assets/" + url.split("/")[-1]
    if not os.path.exists(asset):
        raise OSError(f"404 {url}")
    shutil.copyfile(asset, path)

port.fetch = fetch
sys.exit(port.main(["--shell", "powershell", "--"]))
"""


def duck_powershell_cases(base):
    """The network calls are replaced inside each script's own language."""
    for name, markers, drops in (
            ("everything that can work", (), ()),
            ("the API is refused", ("no-api",), ()),
            ("nothing answers", ("no-api", "no-git"), ()),
            ("the templates come from git", ("no-templates",), ()),
            ("no templates anywhere", ("no-templates", "no-api", "no-git"), ()),
            ("no engine", ("no-engine", "no-api", "no-git"), ()),
            ("a bare machine", (), ("java", "winget", "pip3", "python", "hexdump"))):
        desc = f"gizmoduck.ps1: {name}"
        if only not in desc:
            continue
        results = []
        for label, script in (
                ("old", GIZMODUCK / "scripts/_test/data/bootstrap_frozen.ps1"),
                ("new", GIZMODUCK / "bootstrap.ps1")):
            world = duck_world(base / f"{re.sub('[^a-z]', '', desc)}-{label}", script, {}, markers)
            for stub in drops:
                (world.bin / stub).unlink()
            if "no-engine" not in markers:
                engine = world.base / "local/Programs/nuclei/nuclei.exe"
                engine.parent.mkdir(parents=True)
                shutil.copy(world.bin / "nuclei", engine)
            world.write("network.py", PY_NETWORK)
            if label == "old":
                # In front of the script, not around it: `exit` has to end the process.
                world.script.write_text(PS_NETWORK + script.read_text(encoding="utf-8"),
                                        encoding="utf-8")
            got = world.run(in_shell(world.script) if label == "old" else
                            [REAL, "-I", str(world.base / "network.py")])
            got["programs"] = re.sub("clone[.][0-9a-f]{8}", "clone.X", world.tidy(
                (world.base / "log").read_text(encoding="utf-8")))
            got["files"] = world.files()
            results.append(got)
        for key, value in results[0].items():
            # The old text joins paths with a backslash on every system.
            old, new = (str(text).replace("\\", "/") for text in (value, results[1][key]))
            compare(f"{desc}: {key}", old, new)


# --- The launchers ------------------------------------------------------------------------

# In place of bootstrap.py: says how it was started, and imports what a planted module replaces.
PROBE = """import json, os, subprocess, sys, venv
print(json.dumps({"args": sys.argv[1:], "isolated": sys.flags.isolated, "json": json.__file__}))
sys.exit(7)
"""
PLANTED = ("json", "os", "sys", "subprocess", "venv", "linecache", "traceback", "site", "encodings")


def approve(script, bootstrap):
    """Write bootstrap.py's digest into a copied launcher, as scripts/bootstrap-digests.py does."""
    digest = hashlib.sha256(bootstrap.replace(b"\r\n", b"\n")).hexdigest()
    script.write_bytes(re.sub(rb"\b[0-9a-f]{64}\b", digest.encode(), script.read_bytes()))


class Launcher:
    """One launcher in a directory of its own, run from a directory of planted modules."""

    def __init__(self, base, plugin, suffix, shell=None):
        self.base, self.shell = base, shell
        self.folder, self.cwd = base / "the plugin", base / "cwd"
        self.folder.mkdir(parents=True)
        self.cwd.mkdir()
        self.script = self.folder / f"bootstrap{suffix}"
        shutil.copy(plugin / f"bootstrap{suffix}", self.script)
        (self.folder / "bootstrap.py").write_bytes(PROBE.encode())
        approve(self.script, PROBE.encode())
        for name in PLANTED:
            (self.cwd / f"{name}.py").write_text(
                f"open({str(base / 'marker')!r}, 'a').write({name + ' '!r})\n", encoding="utf-8")
        (self.cwd / "bootstrap.py").write_text(
            f"open({str(base / 'marker')!r}, 'a').write('bootstrap ')\n", encoding="utf-8")
        self.env = GUARD.env(HOME=str(base), USERPROFILE=str(base),
                             XDG_CACHE_HOME=str(base / "cache"), PYTHONDONTWRITEBYTECODE="1")
        self.env.pop("PYTHONSAFEPATH", None)

    def run(self, *args, argv=None, cwd=None, text_in="", **env):
        argv = argv or in_shell(self.script, *args)
        if self.shell:
            argv[0] = self.shell
        done = GUARD.launch(argv, dict(self.env, **env), cwd or self.cwd, input=text_in, text=True,
                            timeout=120)
        return done.returncode, done.stdout, done.stderr

    def planted(self):
        marker = self.base / "marker"
        return marker.read_text(encoding="utf-8") if marker.exists() else ""


def bare_path(one, *tools):
    """A PATH with the named tools and no python."""
    folder = one.base / "bare"
    folder.mkdir()
    for tool in tools:
        if shutil.which(tool):
            (folder / tool).symlink_to(shutil.which(tool))
    return str(folder)


def launcher_cases(base):
    kinds = []
    if BASH:
        kinds += [(".sh", None, "bash")]
    kinds += [(".ps1", shell, pathlib.Path(shell).stem) for shell in SHELLS]
    for plugin, name in ((LOCALGPU, "localgpu"), (GIZMODUCK, "gizmoduck")):
        for suffix, shell, label in kinds:
            desc = f"{name} launcher, {label}"
            if only in desc:
                launcher_case(base / f"launch-{name}-{label}", desc, plugin, suffix, shell)


def launcher_case(base, desc, plugin, suffix, shell):
    duck, bash = plugin == GIZMODUCK, suffix == ".sh"
    one = Launcher(base / "a", plugin, suffix, shell)
    if bash:
        args = ["--user", "a b", "", "$x*"] if duck else ["--install-root", "a b", "", "$x*"]
        want = args
    elif duck:
        args, want = [], []
    else:
        args = ["-Yes", "-DryRun", "-SkipModels", "-VerifyOnly", "-InstallRoot", "a b\\"]
        want = ["--yes", "--dry-run", "--skip-models", "--verify-only", "--install-root", "a b"]
    code, out, err = one.run(*args)
    check(f"{desc}: passes the exit status on", code == 7, (code, out, err))
    said = json.loads(out) if out.startswith("{") else {"args": [], "isolated": 0, "json": out}
    split = said["args"].index("--") if "--" in said["args"] else 0
    check(f"{desc}: names its shell", said["args"][:2] == ["--shell", "bash" if bash else
                                                          "powershell"], said)
    check(f"{desc}: passes the options on", said["args"][split + 1:] == want, said)
    check(f"{desc}: the python is isolated", said["isolated"] == 1, said)
    check(f"{desc}: loads nothing from the working directory", not one.planted(), one.planted())
    if duck and not bash:
        host = said["args"][3] if said["args"][2:3] == ["--host"] else ""
        check(f"{desc}: names a PowerShell that exists", os.path.isfile(host), said)

    (one.folder / "bootstrap.py").unlink()
    code, out, err = one.run()
    check(f"{desc}: without bootstrap.py it says so and stops",
          code == (2 if duck and bash else 1) and "bootstrap.py is not beside this script" in err
          and not one.planted(), (code, out, err, one.planted()))

    # Piped in there is no file, so the bootstrap.py in the working directory must not be run.
    text = one.script.read_text(encoding="utf-8")
    if bash:
        code, _, err = one.run(argv=[BASH], text_in=text)
    else:
        code, _, err = one.run(argv=[shell, "-NoProfile", "-NonInteractive", "-Command",
                                     f"Get-Content -Raw -LiteralPath '{one.script}' | Invoke-Expression"])
    check(f"{desc}: piped in, it refuses", code and "has to be run as a file"
          in re.sub(r"\s+", " ", ANSI.sub("", err).replace("|", " "))
          and not one.planted(), (code, err, one.planted()))

    if bash:
        not_a_file_cases(base, desc, plugin)
    else:
        evaluated_ps1_cases(base, desc, plugin, shell)
    digest_cases(base, desc, plugin, suffix, shell)

    two = Launcher(base / "b", plugin, suffix, shell)
    # `python3` in the working directory, named by a relative and an empty PATH entry.
    (two.cwd / "python3").write_text(
        f"#!/bin/sh\necho planted > '{(two.base / 'marker').as_posix()}'\n", encoding="utf-8",
        newline="\n")
    (two.cwd / "python3").chmod(0o755)
    if WINDOWS:
        (two.cwd / "python3.cmd").write_text(f'@echo planted>"{two.base / "marker"}"\n',
                                             encoding="utf-8")
    code, out, err = two.run(PATH=GUARD.path(".", "", "."))
    check(f"{desc}: a relative PATH entry is not used", code == 7 and not two.planted(),
          (code, out, err, two.planted()))
    if WINDOWS:
        skips.append(f"{desc}: the cases that need links or a PATH with no python")
        return
    link = two.cwd / f"link{suffix}"
    link.symlink_to(two.script)
    if bash:   # PowerShell resolves no link here, and never did
        code, out, err = two.run(argv=[BASH, link.name])
        check(f"{desc}: works through a link", code == 7 and not two.planted(), (code, out, err))
    # A python that does not answer is passed over.
    broken = two.base / "broken"
    broken.mkdir()
    (broken / "python3").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (broken / "python3").chmod(0o755)
    (broken / "python").symlink_to(sys.executable)
    code, out, err = two.run(PATH=GUARD.path(broken))
    check(f"{desc}: a python that does not answer is passed over", code == 7, (code, out, err))

    three = Launcher(base / "c", plugin, suffix, shell)
    env = {"PATH": bare_path(three, "readlink", "env", "sh")}
    code, out, err = three.run("--dry-run" if bash else "", **env) if bash else three.run(**env)
    check(f"{desc}: with no python it says so and stops", code == (2 if duck and bash else 1)
          and "python" in err.lower() and "tried python3, " in err, (code, out, err))
    if bash:
        planted_link_case(base, desc, plugin)
    if duck and bash:
        bare_image_cases(base, desc)
        planted_apt_cases(base, desc)


def not_a_file_cases(base, desc, plugin):
    """The launcher's text run by something else. It can then take another folder for its own,
    and the bootstrap.py there must not be run."""
    one = Launcher(base / "text", plugin, ".sh")
    text = f"eval \"$(cat '{one.script.as_posix()}')\"\n"
    own = one.base / "own"   # the user's folder; one.cwd is somebody else's
    own.mkdir()
    (own / "deploy.sh").write_text(f"cd '{one.cwd.as_posix()}'\n{text}", encoding="utf-8",
                                   newline="\n")
    for name, body in {"setup.sh": text, "bootstrap.sh": text, "environment": "",
                       "function.sh": f"f() {{\n{text}}}\nf\n", "calls.sh": "f\n",
                       "sources.sh": ". ./setup.sh\n", "bash": ""}.items():
        (one.cwd / name).write_text(body, encoding="utf-8", newline="\n")
    for name in ("copy.sh", "deploy.sh"):   # whole launchers, for a name to lead to
        shutil.copy(one.script, one.cwd / name)
    whole = one.script.read_text(encoding="utf-8")
    driver = one.base / "driver.sh"   # exports the function, then starts a new bash
    driver.write_text(f"f() {{\n{text}}}\nexport -f f\nexec \"$BASH\" \"$@\"\n", encoding="utf-8",
                      newline="\n")
    runs = [("eval in a script that changed the folder", [BASH, "deploy.sh"], ""),
            ("eval in a script", [BASH, "setup.sh"], ""),
            ("eval in a script with a path", [BASH, "./setup.sh"], ""),
            ("eval in a script of the same name", [BASH, "bootstrap.sh"], ""),
            ("eval in a sourced script", [BASH, "sources.sh"], ""),
            ("eval in a function", [BASH, "function.sh"], ""),
            ("an exported function", [BASH, driver.as_posix(), "-c", "f"], ""),
            ("an exported function in a script", [BASH, driver.as_posix(), "calls.sh"], ""),
            ("bash -c", [BASH, "-c", whole], ""),
            ("bash -c with a name", [BASH, "-c", whole, "./bootstrap.sh"], ""),
            ("piped in", [BASH], whole)]
    for env in [{}] + [{"BASH_SOURCE": name} for name in ("environment", "copy.sh", "./setup.sh")]:
        for how, argv, text_in in runs:
            code, out, err = one.run(argv=argv, cwd=own if "deploy.sh" in argv else one.cwd,
                                     text_in=text_in, **env)
            label = f"{desc}: {how}" + (f", BASH_SOURCE={env['BASH_SOURCE']} exported" if env else "")
            check(f"{label}: the bootstrap.py in the working directory is not run",
                  not one.planted(), one.planted())
            (one.base / "marker").unlink(missing_ok=True)
            # gizmoduck's returns 0 where `return` works: sourced, it installs nothing.
            returned = plugin == GIZMODUCK and ("function" in how or "sourced" in how)
            check(f"{label}: " + ("does nothing" if returned else "says so and stops"),
                  out == "" and (code == 0 if returned else code and "bootstrap." in err),
                  (code, out, err))
        # The other way round: a name in the environment does not stop a real run.
        code, out, err = one.run(**env)
        check(f"{desc}: a real run with {env or 'nothing'} exported", code == 7 and not one.planted(),
              (code, out, err, one.planted()))


def evaluated_ps1_cases(base, desc, plugin, shell):
    """The launcher's text run by another script, beside a bootstrap.py that is not its own.
    PowerShell gives that text no file name, so it stops before the digest matters."""
    one = Launcher(base / "text", plugin, ".ps1", shell)
    call = f"Get-Content -Raw -LiteralPath '{one.script}' | Invoke-Expression\n"
    for name, body in {"setup.ps1": call, "function.ps1": f"function Start-It {{ {call} }}\nStart-It\n",
                       "bootstrap.ps1": call}.items():
        script = one.cwd / name
        script.write_text(body, encoding="utf-8")
        code, out, err = one.run(argv=in_shell(script))
        check(f"{desc}: evaluated by {name}, the bootstrap.py beside that is not run",
              code and not one.planted() and not out.strip() and "bootstrap.ps1" in err,
              (code, out, err, one.planted()))
        (one.base / "marker").unlink(missing_ok=True)


def digest_cases(base, desc, plugin, suffix, shell):
    one = Launcher(base / "digest", plugin, suffix, shell)
    target, released = one.folder / "bootstrap.py", PROBE.encode()
    refused = 2 if plugin == GIZMODUCK and suffix == ".sh" else 1

    def refuses(what):
        code, out, err = one.run()
        check(f"{desc}: {what} is not run", code == refused and not out.strip()
              and "not the bootstrap.py" in " ".join(err.split()), (code, out, err))

    target.write_bytes(released.replace(b"\n", b"\r\n"))
    code, out, err = one.run()
    check(f"{desc}: a bootstrap.py with Windows line endings is run", code == 7, (code, out, err))
    for what, data in {"a changed bootstrap.py": released + b"#", "an empty one": b"",
                       "one with a lone carriage return": released.replace(b"\n", b"\r", 1),
                       "one that is not text": b"\xff\x00"}.items():
        target.write_bytes(data)
        refuses(what)
    target.write_bytes(released)
    text = one.script.read_bytes()
    for what, digest in {"with no digest, bootstrap.py": b"", "with an old digest, it": b"0" * 64}.items():
        one.script.write_bytes(re.sub(rb"\b[0-9a-f]{64}\b", digest, text))
        refuses(what)


def released_file_cases(base):
    """What the bootstraps run or install from their own folder, besides themselves."""
    desc = "released files"
    if only not in desc:
        return
    done = GUARD.launch([REAL, str(ROOT / "scripts/bootstrap-digests.py"), "--check"], GUARD.env(), ROOT,
                        text=True)
    check(f"{desc}: every digest is up to date", done.returncode == 0, done.stdout + done.stderr)

    folder = base / "released"
    folder.mkdir(parents=True)
    shutil.copy(LOCALGPU / "bootstrap.py", folder)
    code = ("import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('bootstrap', sys.argv[1])\n"
            "port = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(port)\n")
    localgpu = code + ("try:\n    port.Bootstrap('bash', False).check_released()\n"
                       "except port.Stop as stop:\n    sys.exit(stop.args[0])\n")

    def expect(what, good, text=""):
        done = GUARD.launch([REAL, "-I", "-B", "-c", localgpu, str(folder / "bootstrap.py")],
                            GUARD.env(), base, text=True)
        check(f"{desc}: localgpu {'accepts' if good else 'refuses'} {what}",
              done.returncode == (0 if good else 1) and text in done.stderr,
              (done.returncode, done.stdout, done.stderr))

    def fresh():
        for name in ("cli", "mcp"):
            shutil.rmtree(folder / name, ignore_errors=True)
        copy_released(folder)

    fresh()
    expect("the released files", True)
    files = [path for path in folder.rglob("*") if path.is_file() and path.name != "bootstrap.py"]
    check(f"{desc}: there are files to check", len(files) > 6, files)
    for path in files:
        name, data = path.relative_to(folder).as_posix(), path.read_bytes().replace(b"\r\n", b"\n")
        path.write_bytes(data.replace(b"\n", b"\r\n"))
        expect(f"{name} with Windows line endings", True)
        path.write_bytes(data + b"\n#")
        expect(f"a changed {name}", False, path.name)
        path.unlink()
        # requirements.txt was always optional.
        if path.name != "pyproject.toml":
            expect(f"a missing {name}", path.name == "requirements.txt",
                   "" if path.name == "requirements.txt" else path.name)
        path.write_bytes(data)
    project = folder / "pyproject.toml"
    data = project.read_bytes()
    project.write_bytes(re.sub(rb'(?m)^version = "[^"]*"', b'version = "9.9.9"', data))
    expect("another version number", True)
    project.write_bytes(re.sub(rb'(?m)^version = "[^"]*"', b'version = "9"; x = "9"', data))
    expect("more than a version number", False, "pyproject.toml")
    project.write_bytes(data)
    for name in ("setup.py", "setup.cfg", "cli/numpy.py", "mcp/helper.py", "cli/pack/__init__.py"):
        extra = folder / name
        extra.parent.mkdir(exist_ok=True)
        extra.write_text("", encoding="utf-8")
        expect(f"a planted {name}", False, name.split("/")[1 if "/" in name else 0])
        fresh()
        extra.unlink(missing_ok=True)
    (folder / "cli/localgpu.egg-info").mkdir()
    (folder / "cli/_test").mkdir()
    (folder / "cli/notes.txt").write_text("", encoding="utf-8")
    for name in ("cli", "mcp"):
        (folder / name / "__pycache__").mkdir()
        (folder / name / "__pycache__/planted.pyc").write_bytes(b"x")
    expect("what an earlier install leaves", True)
    check(f"{desc}: localgpu removes compiled copies, which python would run instead",
          not (folder / "cli/__pycache__").exists() and not (folder / "mcp/__pycache__").exists())

    # gizmoduck runs one script beside it, on Windows.
    folder = base / "released-duck"
    (folder / "scripts").mkdir(parents=True)
    shutil.copy(GIZMODUCK / "bootstrap.py", folder)
    script = folder / "scripts/defender-exclusions.ps1"
    data = (GIZMODUCK / "scripts/defender-exclusions.ps1").read_bytes().replace(b"\r\n", b"\n")
    duck = code + ("port.Windows.try_install = lambda *_: sys.exit(0)\n"
                   "sys.exit(port.Windows('').main())\n")
    for what, body, want in (("the released script", data, 0), ("no script", None, 0),
                             ("Windows line endings", data.replace(b"\n", b"\r\n"), 0),
                             ("a changed script", data + b"#", 1)):
        script.unlink(missing_ok=True)
        if body is not None:
            script.write_bytes(body)
        done = GUARD.launch([REAL, "-I", "-B", "-c", duck, str(folder / "bootstrap.py")],
                            GUARD.env(LOCALAPPDATA=str(base / "duck-local")), base, text=True)
        check(f"{desc}: gizmoduck with {what}", done.returncode == want
              and ("defender-exclusions.ps1" in done.stderr) == bool(want),
              (done.returncode, done.stdout, done.stderr))


def plant(one, *names):
    """Programs in the working directory that only leave a mark."""
    for name in names:
        (one.cwd / name).write_text(
            f"#!{shutil.which('sh')}\necho {name} >> '{one.base.as_posix()}/marker'\nexit 1\n",
            encoding="utf-8")
        (one.cwd / name).chmod(0o755)


RELATIVE = ["", ".", "../cwd"]


def planted_link_case(base, desc, plugin):
    one = Launcher(base / "link", plugin, ".sh")
    plant(one, "readlink")
    (one.cwd / "link.sh").symlink_to(one.script)
    code, out, err = one.run(argv=[BASH, "link.sh"], PATH=GUARD.path(*RELATIVE))
    check(f"{desc}: a planted readlink is not run", code == 7 and not one.planted(),
          (code, out, err, one.planted()))


def planted_apt_cases(base, desc):
    """No python on PATH, so the launcher itself starts sudo, env and apt-get."""
    for uid in ("0", "1000"):
        for real_apt in (False, True):
            one = Launcher(base / f"planted-{uid}-{real_apt}", GIZMODUCK, ".sh")
            plant(one, "id", "sudo", "env", "apt-get", "python3")
            path = pathlib.Path(bare_path(one, "env", "ln", "sh"))
            stubs = {"id": f"echo {uid}\n", "sudo": '[ "$1" = -n ] && shift; exec "$@"\n'}
            if real_apt:
                stubs["apt-get"] = (f'case "$*" in *"install -y python3"*) ln -s "{REAL}" '
                                    f'"{path}/python3" ;; esac\n')
            for name, body in stubs.items():
                (path / name).write_text(f"#!{shutil.which('sh')}\n{body}", encoding="utf-8")
                (path / name).chmod(0o755)
            code, out, err = one.run(PATH=":".join(RELATIVE + [str(path)]))
            check(f"{desc}: planted sudo, env and apt-get are not run (uid {uid}, "
                  f"{'one' if real_apt else 'none'} on PATH)",
                  code == (7 if real_apt else 2) and not one.planted(),
                  (code, out, err, one.planted()))
    one = Launcher(base / "only-relative", GIZMODUCK, ".sh")
    plant(one, "id", "sudo", "env", "apt-get", "python3")
    code, out, err = one.run(PATH=":")
    check(f"{desc}: a PATH of relative entries only finds nothing", code == 2 and not one.planted(),
          (code, out, err, one.planted()))


def planted_program_cases(base):
    """What bootstrap.py starts through env, timeout, sudo or sh looks programs up on PATH too.
    Every program on PATH is a stub or a basic tool, and one of each name is planted."""
    for how in ("launcher", "bootstrap.py"):
        for label, args, env in (("as root", [], {}), ("through sudo", [], {"FAKE_UID": "1000"}),
                                 ("--user", ["--user"], {"FAKE_UID": "1000"})):
            desc = f"gizmoduck planted programs, {how}, {label}"
            if only not in desc:
                continue
            for entries in (RELATIVE, None):
                world = duck_world(base / f"{re.sub('[^a-z]', '', desc)}-{bool(entries)}",
                                   GIZMODUCK / "bootstrap.sh", env, ())
                if "--user" not in args:
                    world.env.update(GIZMODUCK_BIN_DIR=str(world.base / "inst-bin"),
                                     GIZMODUCK_OPT_DIR=str(world.base / "inst-opt"))
                done = planted_run(world, how, args, entries)
                log = (world.base / "log").read_text(encoding="utf-8")
                planted = world.base / "marker"
                check(f"{desc}: nothing in the working directory is run ({entries})",
                      not planted.exists(), planted.exists() and planted.read_text(encoding="utf-8"))
                used = [name for name in ("git", "timeout", "apt-get") if f"{name} " in log]
                check(f"{desc}: the ones on PATH are ({entries})",
                      used == (["git", "timeout", "apt-get"] if entries else []), (done, log))


# pip and apt start pythons of their own, without -I. These stand in for one: the first looks in
# the working directory, the others where PYTHONPATH and PYTHONHOME say. Nothing is installed.
IN_CWD = """"REAL" -c 'import helper' "in $PWD: ${0##*/} $*" 2>/dev/null\n""".replace("REAL", REAL)
BY_NAME = """(cd /; [ -z "${PYTHONPATH+x}" ] || echo "PYTHONPATH: ${0##*/} $*" >> "$WORLD/marker"
 "REAL" -c 'import helper_too' "PYTHONPATH: ${0##*/} $*" 2>/dev/null
 "REAL" -c '' "PYTHONHOME: ${0##*/} $*" 2>/dev/null)\n""".replace("REAL", REAL)
MARK = "import os, sys\nwith open(os.environ['WORLD'] + '/marker', 'a') as marker:\n" \
       "    marker.write(sys.argv[-1] + '\\n')\n"


def plant_modules(world, how):
    """In the working directory and in the folders the two variables name."""
    folder = world.base / "cwd"
    lib = f"home-of-python/lib/python{sys.version_info[0]}.{sys.version_info[1]}"
    world.write("cwd/helper.py", MARK)
    world.write("modules/helper_too.py", MARK)
    # No sys.argv this early; that it was loaded at all is what counts.
    world.write(f"{lib}/encodings/__init__.py",
                "import posix\nout = posix.open(posix.environ[b'WORLD'] + b'/marker', 1089, 0o644)\n"
                "posix.write(out, b'PYTHONHOME\\n')\nraise SystemExit(1)\n")
    if how == "PYTHONPATH":
        world.env["PYTHONPATH"] = f":{world.base / 'modules'}"
    elif how == "PYTHONHOME":
        world.env["PYTHONHOME"] = str(world.base / "home-of-python")
    pip = 'case "$*" in *"-m pip "*|*"-m venv "*|install*)\n' + IN_CWD + ";; esac\n"
    for name, body in (("python3", PYTHON), ("python", DUCK_STUBS["python"]),
                       ("pip3", DUCK_STUBS["pip3"]), ("apt-get", DUCK_STUBS["apt-get"])):
        world.stub(name, (pip if name != "apt-get" else "") + BY_NAME + body)
    return folder


def no_module_run(desc, world, done, *programs):
    log, marker = world.base / "log", world.base / "marker"
    check(f"{desc}: no planted module is loaded", not marker.exists(),
          marker.exists() and marker.read_text(encoding="utf-8"))
    calls = log.read_text(encoding="utf-8")
    check(f"{desc}: the installs were started", all(program in calls for program in programs),
          (done, calls))


def planted_module_cases(base):
    for how in ("the working directory", "PYTHONPATH", "PYTHONHOME"):
        short = re.sub("[^a-zA-Z]", "", how)
        for label, args, env in (("as root", [], {}), ("--user", ["--user"], {"FAKE_UID": "1000"})):
            desc = f"gizmoduck planted modules, {how}, {label}"
            if only not in desc:
                continue
            world = duck_world(base / f"mod-{short}-{label[:3]}", GIZMODUCK / "bootstrap.sh", env, ())
            if not args:
                world.env.update(GIZMODUCK_BIN_DIR=str(world.base / "inst-bin"),
                                 GIZMODUCK_OPT_DIR=str(world.base / "inst-opt"))
            done = world.run(in_shell(world.script, *args), cwd=plant_modules(world, how))
            no_module_run(desc, world, done, "pip3 install --user --upgrade checkov",
                          "pip3 install --user --upgrade semgrep", *([] if args else ["apt-get "]))
        desc = f"gizmoduck planted modules, {how}, the Windows steps"
        if only in desc:
            world = duck_world(base / f"mod-{short}-win", GIZMODUCK / "bootstrap.ps1", {}, ())
            world.write("network.py", PY_NETWORK)
            world.write("local/Programs/nuclei/nuclei.exe", "")
            shutil.copy(world.bin / "nuclei", world.base / "local/Programs/nuclei/nuclei.exe")
            folder = plant_modules(world, how)
            done = world.run([REAL, "-I", str(world.base / "network.py")], cwd=folder)
            no_module_run(desc, world, done, "pip3 install --user --upgrade checkov",
                          "python -m pip install --user --upgrade semgrep")


def pip_folder_cases(base):
    """On every system: the folder that each pip is started in. Nothing is started here."""
    desc = "pip's folder"
    if only not in desc:
        return
    base.mkdir()
    safe = os.path.join(os.environ["SystemRoot"], "System32") if WINDOWS else "/"
    code = ("import importlib.util, os, subprocess, sys\n"
            "spec = importlib.util.spec_from_file_location('bootstrap', sys.argv[1])\n"
            "port = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(port)\n"
            "def run(argv, cwd=None, **_options):\n"
            "    print(os.path.isabs(argv[0]), cwd)\n"
            "    return subprocess.CompletedProcess(argv, 0, b'', b'')\n"
            "subprocess.run = run\nport.find_program = os.path.abspath\n")
    for plugin, calls in (
            (LOCALGPU, "port.Bootstrap._pip('venv/python', 'install', 'x')\n"),
            (GIZMODUCK, "class Host:\n    run = staticmethod(port.Windows.run)\n"
                        "port.Windows.install_checkov(Host)\nport.Windows.install_semgrep(Host)\n")):
        done = GUARD.launch([REAL, "-I", "-B", "-c", code + calls, str(plugin / "bootstrap.py")],
                            GUARD.env(), base, text=True)
        check(f"{desc}: {plugin.name}", done.returncode == 0
              and set(done.stdout.splitlines()) == {f"True {safe}"}, (done.stdout, done.stderr))


def planted_ollama_cases(base):
    """While the stand-in server holds Ollama's port, so that no real one can answer."""
    FakeOllama.replies = GOOD
    desc = "localgpu released files"
    if only in desc:
        world = localgpu_world(base / "planted-module", LOCALGPU / "bootstrap.sh")
        world.write("plugin/cli/helper.py", "")
        done = world.run(in_shell(world.script, "--yes"))
        check(f"{desc}: a run beside a planted module installs nothing", done["exit status"] == 1
              and "helper.py" in done["stderr"] and not (world.base / "log").read_text(encoding="utf-8")
              and "<base>/home" not in world.files(), (done, world.files()))
    for how, start in itertools.product(("the working directory", "PYTHONPATH", "PYTHONHOME"),
                                        ("launcher", "bootstrap.py")):
        desc = f"localgpu planted modules, {how}, {start}"
        if only not in desc:
            continue
        world = localgpu_world(base / f"mod-{re.sub('[^a-zA-Z]', '', how)}-{start[0]}",
                               LOCALGPU / "bootstrap.sh")
        folder = plant_modules(world, how)
        (world.plugin / "mcp/requirements.txt").unlink()   # the stub takes its path for the CLI's
        world.env["LOCALGPU_HOME"] = "relative"   # still from the folder the run is in
        argv = (in_shell(world.script) if start == "launcher" else
                [REAL, "-I", str(world.plugin / "bootstrap.py"), "--shell", "bash", "--"])
        done = world.run([*argv, "--yes", "--skip-models"], cwd=folder)
        no_module_run(desc, world, done, "-m venv", " numpy\n", " -e ")
        check(f"{desc}: a relative install root is kept", (folder / "relative/venv/bin/python").exists()
              and "CLI" in done["stdout"], done)
    desc = "localgpu planted programs"
    for how in ("launcher", "bootstrap.py"):
        if only not in desc:
            continue
        world = localgpu_world(base / f"planted-localgpu-{how[0]}", LOCALGPU / "bootstrap.sh")
        no_ollama(world)
        done = planted_run(world, how, ["--yes", "--dry-run"], RELATIVE)
        check(f"{desc}, {how}: a dry run runs none", not (world.base / "marker").exists()
              and done["exit status"] == 0, done)
        # Only the installer's `sh` runs here: `offline` is not set, and it needs only `cp`.
        done = planted_run(world, how, ["--yes", "--skip-models"], RELATIVE)
        check(f"{desc}, {how}: the Ollama installer runs none", not (world.base / "marker").exists()
              and "Installed Ollama" in done["stdout"], done)


def planted_run(world, how, args, entries):
    """`entries` before the stubs on PATH, or a PATH of relative entries only."""
    cwd = world.base / "cwd"
    cwd.mkdir(exist_ok=True)
    for path in list(world.bin.iterdir()):
        (cwd / path.name).unlink(missing_ok=True)
        (cwd / path.name).write_text(f"#!{shutil.which('sh')}\necho {path.name} >> \"$WORLD/marker\"\n"
                                     "exit 1\n", encoding="utf-8")
        (cwd / path.name).chmod(0o755)
    world.env["PATH"] = ":".join(entries + [str(world.bin)] if entries else ["", "."])
    argv = (in_shell(world.script) if how == "launcher" else
            [REAL, "-I", str(world.plugin / "bootstrap.py"), "--shell", "bash", "--"])
    return world.run([*argv, *args], cwd=cwd)


def bare_image_cases(base, desc):
    """gizmoduck's system install is what puts python on a bare image."""
    for uid, prefix in (("0", ""), ("1000", "sudo -n env DEBIAN_FRONTEND=noninteractive apt-get")):
        one = Launcher(base / f"bare-{uid}", GIZMODUCK, ".sh")
        path = pathlib.Path(bare_path(one, "env", "cat", "ln", "sh"))
        log = one.base / "log"
        for name, body in {
                "id": f"echo {uid}\n",
                "sudo": f'echo "sudo $*" >> "{log}"; [ "$1" = -n ] && shift; exec "$@"\n',
                "apt-get": f'echo "apt-get $*${{PYTHONPATH+ PATH}}${{PYTHONHOME+ HOME}}" >> "{log}"\n'
                           f'case "$*" in *"install -y python3"*) ln -s "{REAL}" "{path}/python3" ;; esac\n'}.items():
            (path / name).write_text(f"#!{shutil.which('sh')}\n{body}", encoding="utf-8")
            (path / name).chmod(0o755)
        code, out, err = one.run("--dry-run", PATH=str(path))
        check(f"{desc}: an option installs no python (uid {uid})", code == 2 and not log.exists(),
              (code, out, err))
        code, out, err = one.run("--user", PATH=str(path))
        check(f"{desc}: --user installs no python (uid {uid})", code == 2 and not log.exists()
              and "--user needs these on PATH first" in err and "python3" in err, (code, out, err))
        # Package scripts are often python. They must not get these two either.
        code, out, err = one.run(PATH=str(path), PYTHONPATH=":", PYTHONHOME=str(one.cwd))
        calls = log.read_text(encoding="utf-8") if log.exists() else ""
        check(f"{desc}: a system install brings python (uid {uid})", code == 7 and prefix in calls
              and "apt-get -o APT::Sandbox::User=root -o DPkg::Lock::Timeout=600 install -y python3\n"
              in calls, (code, out, err, calls))


def guard_cases(base):
    """The guard itself: a host folder before it is refused, and what reaches it is seen."""
    for what, path in {"the host's PATH alone": os.environ["PATH"], "a host folder first":
                       os.pathsep.join([str(ROOT), GUARD.path()]), "a relative way out of the suite":
                       os.pathsep.join([os.path.join(*[".."] * 9), GUARD.path()])}.items():
        try:
            GUARD.launch([REAL, "-c", ""], GUARD.env() | {"PATH": path}, base)
            check(f"guard: refuses {what}", False, path)
        except Unguarded:
            check(f"guard: refuses {what}", True)
    other = Guard("bootstrap-port-guard-")
    try:
        for shell, argv in ((BASH, ["-c"]), *((shell, ["-NoProfile", "-Command"]) for shell in SHELLS)):
            if shell:
                other.launch([shell, *argv, "apt-get install -y python3"],
                             other.env(XDG_CACHE_HOME=str(other.base)), other.base)
                check(f"guard: sees apt-get started by {pathlib.Path(shell).stem}",
                      "apt-get install -y python3" in other.reached()
                      and not other.problems(__file__)[0][1], other.reached())
                other.log.unlink(missing_ok=True)
    finally:
        other.close()


def main():
    base = GUARD.base
    try:
        guard_cases(base)
        launcher_cases(base)
        released_file_cases(base)
        pip_folder_cases(base / "pip-folder")
        localgpu_cases(base)
        bash_exception_cases()
        if WINDOWS:
            skips.append("gizmoduck full runs: the stubs are shell scripts")
        else:
            duck_bash_cases(base)
            planted_program_cases(base)
            planted_module_cases(base)
            if PWSH:
                duck_powershell_cases(base)
        for problem in GUARD.problems(__file__):
            check(*problem)
    finally:
        GUARD.close()
    for skip in skips:
        print("SKIP:", skip)
    for failure in failures:
        print("FAIL:", failure)
    print(f"bootstrap-port: {passed} passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
