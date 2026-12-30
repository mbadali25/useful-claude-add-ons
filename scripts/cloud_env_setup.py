#!/usr/bin/env python3
"""Setup for a Claude Code cloud environment (claude.ai/code) working on this repo.

NOT a hook and not run by anything in this repo. The environment's setting
(environment menu in the session title bar -> Edit -> Setup script) runs:

    bash scripts/cloud-env-setup.sh

which only execs this file. It runs as root once per new Linux container, before
Claude starts. Every step is idempotent and reports "already installed" when
there is nothing to do, so it is also safe to re-run by hand mid-session.

One failing step does not stop the rest: each step's error is printed under a
FAILED line and listed again in the summary. The script exits 1 only when a CORE
step failed (git, codex, py-libs, ruff, pylint); an optional tool failing is
reported but exits 0. Steps run most-needed first. The last lines list every
tool the steps install as "ok" or "MISSING", so one run doubles as a doctor.

The gizmoduck step runs plugin/gizmoduck/bootstrap.sh, the slowest step by far.
Skip it with SKIP_GIZMODUCK=1 (prefix the pasted line: SKIP_GIZMODUCK=1 bash ...).

Network as measured in a cloud session (2026-10-05): api.github.com and
github.com/*/releases/latest answer 403; versioned release downloads, git over
https, apt, PyPI, npm and proxy.golang.org work. So a "latest" version is
resolved with `git ls-remote --tags`, never the GitHub API.

Versions follow what CI pins (.github/workflows/pylint.yml, verify-gate.yml) and
what .crew/verify.json's preReview linters call, so a local run agrees with CI.

Codex sign-in is NOT done here: the device-code flow needs a person to approve it,
and the setup script runs before anyone is watching. After the session starts:
    codex login --device-auth
Requires auth.openai.com, chatgpt.com and api.openai.com in the environment's
allowed domains; the default "trusted" network policy denies them.
"""

import hashlib
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile

RUFF_SPEC = "ruff~=0.16.0"                        # pylint.yml
PYLINT_SPEC = "pylint~=4.0"                       # pylint.yml
PYTEST_SPEC = "pytest~=8.0"                       # every CI job that runs pytest
SHELLCHECK_SPEC = "shellcheck-py==0.11.0.1"       # .crew/verify.json preReview
ACTIONLINT_SPEC = "actionlint-py==1.7.12.25"      # .crew/verify.json preReview
ACTIONLINT_GO = "github.com/rhysd/actionlint/cmd/actionlint@v1.7.12"
MERMAID_VERSION = "12.0.0"                        # verify-gate.yml
PWSH_DIR = "/opt/microsoft/powershell/7"
OS_RELEASE = "/etc/os-release"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = ("git", "codex", "py-libs", "ruff", "pylint")

# This image ships /tmp as 755 root:root, so apt's _apt sandbox user cannot write
# its key-check temp files there and `apt-get update` fails. Run that step as root
# instead of loosening /tmp. The lock timeout waits out an apt run already going.
APT = ("apt-get", "-o", "APT::Sandbox::User=root", "-o", "DPkg::Lock::Timeout=600")

# Session start waits on this script, so no download may hang it: curl gives up
# after 10 minutes, git when a transfer stalls under 1 KB/s for 30 seconds.
CURL = ("curl", "-fsSL", "--connect-timeout", "20", "--max-time", "600")
ENVIRONMENT = {"GIT_HTTP_LOW_SPEED_LIMIT": "1000", "GIT_HTTP_LOW_SPEED_TIME": "30",
               "DEBIAN_FRONTEND": "noninteractive"}

GIZMODUCK_TOOLS = ("nuclei", "nmap", "nikto", "testssl.sh", "trivy", "checkov", "semgrep",
                   "dependency-check", "sqlmap", "zap.sh")

PY_PROBE = ('import pytest, xdist, yaml, docx, numpy, PIL, requests, markdown\n'
            'raise SystemExit(not pytest.__version__.startswith("8."))')


def which(name):
    return shutil.which(name)


def have(name):
    return which(name) is not None


def spawn(argv, stdout=None, stderr=None, env=None, cwd=None):
    """Run argv with no stdin. A command that cannot start is 127 or 126, as in a shell."""
    try:
        done = subprocess.run(list(argv), stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                              env=None if env is None else {**os.environ, **env}, cwd=cwd,
                              check=False)
    except OSError as error:
        code = 127 if isinstance(error, FileNotFoundError) else 126
        message = f"{argv[0]}: {error.strerror}\n".encode("utf-8", "replace")
        if stderr == subprocess.STDOUT:
            stderr = stdout
        if isinstance(stderr, int) and stderr >= 0:
            os.write(stderr, message)
        return subprocess.CompletedProcess(argv, code, b"", message)
    if done.returncode < 0:
        done.returncode = 128 - done.returncode
    return done


class Step:
    """One step's output: its own lines and every command's, in one log file."""

    def __init__(self, fd, log_dir):
        self.fd = fd
        self.log_dir = log_dir

    def log(self, message):
        os.write(self.fd, f"[cloud-env-setup] {message}\n".encode("utf-8", "replace"))
        return 0

    def error(self, message):
        os.write(self.fd, f"{message}\n".encode("utf-8", "replace"))

    def run(self, *argv, env=None, cwd=None):
        return spawn(argv, stdout=self.fd, stderr=self.fd, env=env, cwd=cwd).returncode

    def chain(self, *commands):
        """Run each command until one fails; its status."""
        for argv in commands:
            status = self.run(*argv)
            if status:
                return status
        return 0

    def output(self, *argv, stderr=subprocess.DEVNULL):
        """(status, stdout without its trailing newlines). `stderr` None keeps it in the log."""
        done = spawn(argv, stdout=subprocess.PIPE, stderr=self.fd if stderr is None else stderr)
        text = (done.stdout or b"").decode("utf-8", "replace")
        if stderr == subprocess.STDOUT and done.returncode in (126, 127) and not text:
            text = (done.stderr or b"").decode("utf-8", "replace")
        return done.returncode, text.rstrip("\n")


def latest_tag(step, repo):
    """The newest stable vX.Y.Z tag, through git (the API is 403)."""
    _, listing = step.output("timeout", "120", "git", "ls-remote", "--tags", "--refs",
                             f"https://github.com/{repo}.git", stderr=None)
    tags = [re.sub(r".*refs/tags/", "", line) for line in listing.split("\n")]
    stable = [tag for tag in tags if re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", tag)]
    # As `sort -V`: every "v" tag after every bare one, then by the numbers.
    return max(stable, default="", key=lambda tag: (tag.startswith("v"),
                                                    [int(n) for n in tag.lstrip("v").split(".")]))


# ---- git ---------------------------------------------------------------------
# rerere: record how a conflict was resolved and replay it next time the same
# hunk conflicts - the base-branch merges in the PR-driving loop hit the same
# hunks repeatedly. zdiff3 shows the common ancestor of a conflict.
def git_config(step):
    settings = (("rerere.enabled", "true"), ("rerere.autoupdate", "true"),
                ("merge.conflictStyle", "zdiff3"), ("fetch.prune", "true"),
                ("diff.algorithm", "histogram"))
    status = step.chain(*(("git", "config", "--global", key, value) for key, value in settings))
    return status or step.log("git: rerere on (autoupdate), zdiff3, fetch.prune, histogram diff")


# ---- Node ---------------------------------------------------------------------
def codex_cli(step):
    def version():
        return step.output("codex", "--version")[1].split("\n")[0]

    if have("codex"):
        return step.log(f"codex: already installed ({version()})")
    return step.run("npm", "install", "-g", "@openai/codex") or step.log(
        f"codex: installed ({version()})")


# ---- Python: libraries the suites import --------------------------------------
# .crew/verify.json runs `python3 -m pytest`, which needs pytest importable by the
# system python3, not just a pytest CLI on PATH. Same set as verify-gate.yml.
# A pytest other than 8.x counts as missing, so the install re-pins it.
#
# The base image also ships pytest 9 as a uv tool in ~/.local/bin: isolated (no
# xdist) and ahead of this pytest on PATH, so `pytest -n auto` breaks. Drop it,
# then check what PATH actually resolves; a wrong pytest fails this CORE step.
def uv_tool_installed(step, package):
    status, listing = step.output("uv", "tool", "list")
    return status == 0 and re.search(rf"^{package} v", listing, re.M) is not None


def py_libs(step):
    libs = [PYTEST_SPEC, "pytest-xdist", "pyyaml", "python-docx", "numpy", "pillow", "requests",
            "markdown"]
    # Not -I: it would hide the user's own installed packages from the probe.
    if spawn(("python3", "-c", PY_PROBE), stdout=step.fd, stderr=subprocess.DEVNULL).returncode == 0:
        step.log("python3: suite libraries already importable")
    else:
        status = step.run("uv", "pip", "install", "--system", "--break-system-packages", *libs)
        if status:
            return status
        step.log(f"python3: installed {' '.join(libs)}")
    if uv_tool_installed(step, "pytest"):
        status = step.run("uv", "tool", "uninstall", "pytest")
        if status:
            return status
        step.log(f"pytest: removed the image's uv-tool pytest (shadowed {PYTEST_SPEC})")
    _, version = step.output("pytest", "--version", stderr=subprocess.STDOUT)
    if not version.startswith("pytest 8."):
        step.error(f"pytest on PATH is not 8.x: {which('pytest') or ''}: {version}")
        return 1
    return step.log(f"python3: PATH resolves {version}")


# ---- Python: CLIs as isolated uv tools ----------------------------------------
# One venv per tool, so pinning ruff for CI parity cannot fight another package.
# `uv tool install` on an installed tool re-pins it if the spec moved.
def uv_tool(step, spec):
    if uv_tool_installed(step, re.escape(re.split(r"[~=<>]", spec)[0])):
        return step.run("uv", "tool", "install", spec) or step.log(
            f"uv tool: {spec} already installed")
    return step.run("uv", "tool", "install", "--force", spec) or step.log(
        f"uv tool: installed {spec}")


# Check what PATH actually resolves: another ruff earlier on PATH fails this CORE
# step loudly rather than letting a local run disagree with CI.
def ruff_tool(step):
    status = uv_tool(step, RUFF_SPEC)
    if status:
        return status
    _, version = step.output("ruff", "--version", stderr=subprocess.STDOUT)
    if not version.startswith("ruff 0.16."):
        step.error(f"ruff on PATH is not 0.16.x: {which('ruff') or ''}: {version}")
        return 1
    return step.log(f"ruff: PATH resolves {version}")


# actionlint-py has no wheel: building it downloads the binary from github.com
# release assets, which the setup phase's network can refuse. Fall back to
# building from source through proxy.golang.org, which the proxy always allows.
# Note .crew/verify.json's preReview calls `uvx --from actionlint-py` itself, so
# when the wheel route fails here it fails there too; this fallback only gives
# you an `actionlint` on PATH to run by hand.
def actionlint_tool(step):
    if have("actionlint"):
        version = step.output("actionlint", "--version", stderr=None)[1].split("\n")[0]
        return step.log(f"actionlint: already installed ({version})")
    if uv_tool(step, ACTIONLINT_SPEC) == 0:
        return 0
    step.log(f"actionlint: {ACTIONLINT_SPEC} failed to build, trying go install")
    if not have("go"):
        return 1
    gobin = f"{os.environ['HOME']}/.local/bin"
    return step.run("go", "install", ACTIONLINT_GO, env={"GOBIN": gobin}) or step.log(
        f"actionlint: installed via go install {ACTIONLINT_GO}")


# ---- apt tools ---------------------------------------------------------------
# apt_install: update, install, then clean - disk is a fixed per-session
# allowance, and the .deb cache is dead weight once installed.
def apt_install(step, *packages):
    status = step.chain((*APT, "update", "-qq"), (*APT, "install", "-y", "-qq", *packages))
    if status:
        return status
    step.log(f"apt: installed {' '.join(packages)}")
    step.run("apt-get", "clean")
    return 0


# bubblewrap (bwrap) is Codex's sandbox. Without it on PATH, every codex run warns
# and falls back to a bundled copy.
def apt_tools(step):
    packages = [package for command, package in
                (("bwrap", "bubblewrap"), ("fdfind", "fd-find"), ("hyperfine", "hyperfine"))
                if not have(command)]
    if not packages:
        step.log("apt: bubblewrap, fd-find, hyperfine already installed")
    else:
        status = apt_install(step, *packages)
        if status:
            return status
    # Ubuntu names the binary fdfind; give it its usual name.
    if have("fdfind") and not have("fd"):
        return step.run("ln", "-sf", which("fdfind"), "/usr/local/bin/fd")
    return 0


# ---- PowerShell 7 ------------------------------------------------------------
# crew's .ps1 hooks, install-prerequisites.ps1 and the suites' pwsh cases need it.
# The tarball from the newest stable tag's release, checked against that
# release's hashes.sha256 and unpacked where Microsoft's package puts it. If the
# download is refused (the setup phase's network can differ from the session's),
# the hash is missing or wrong, or the unpacked pwsh cannot start (no libicu, say),
# fall back to Microsoft's apt repo. Installed means pwsh reports a version.
# A pwsh that hangs on start must not hold up session start: 60 seconds, when
# `timeout` exists.
def pwsh_version(step, path="pwsh"):
    bound = ("timeout", "60") if have("timeout") else ()
    return step.output(*bound, path, "-NoLogo", "-NoProfile", "-Command",
                       "$PSVersionTable.PSVersion.ToString()")[1]


def listed_hashes(listing, name):
    """The hashes hashes.sha256 gives for `name`. UTF-16 with a BOM; "<hash> *<file>"."""
    rows = (line.split() for line in listing.decode("utf-16", "replace").split("\n"))
    return [row[0].lower() for row in rows
            if len(row) > 1 and re.sub(r"^\*", "", row[1]) == name]


def pwsh_tarball(step, tag, version, arch):
    name = f"powershell-{version}-linux-{arch}.tar.gz"
    base = f"https://github.com/PowerShell/PowerShell/releases/download/{tag}"
    tarball = os.path.join(step.log_dir, "powershell.tar.gz")
    status = step.run(*CURL, "-o", tarball, f"{base}/{name}")
    if status:
        return status
    listing = spawn((*CURL, f"{base}/hashes.sha256"), stdout=subprocess.PIPE, stderr=step.fd)
    wanted = listed_hashes(listing.stdout or b"", name)
    try:
        with open(tarball, "rb") as handle:
            got = hashlib.sha256(handle.read()).hexdigest()
    except OSError as error:
        step.error(f"pwsh: cannot read {tarball}: {error.strerror}")
        got = ""
    if wanted != [got]:
        if not wanted:
            step.error(f"pwsh: no sha256 for {name} in hashes.sha256")
        elif len(wanted) > 1:
            step.error(f"pwsh: hashes.sha256 lists {name} more than once "
                       f"(lines conflict or repeat): {' '.join(wanted)}")
        else:
            step.error(f"pwsh: sha256 of {name} is {got}, hashes.sha256 says {wanted[0]}")
        remove(tarball)
        return 1
    status = step.chain(("mkdir", "-p", PWSH_DIR), ("tar", "-xzf", tarball, "-C", PWSH_DIR),
                        ("chmod", "+x", f"{PWSH_DIR}/pwsh"))
    remove(tarball)
    if status:
        return status
    if not pwsh_version(step, f"{PWSH_DIR}/pwsh"):
        step.error(f"pwsh: the unpacked {PWSH_DIR}/pwsh does not start")
        return 1
    return step.run("ln", "-sf", f"{PWSH_DIR}/pwsh", "/usr/local/bin/pwsh")


def remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def version_id():
    try:
        with open(OS_RELEASE, encoding="utf-8", errors="replace") as handle:
            lines = handle.read().split("\n")
    except OSError:
        return ""
    found = ""
    for line in lines:
        if line.startswith("VERSION_ID="):
            try:
                found = "".join(shlex.split(line[len("VERSION_ID="):], comments=True))
            except ValueError:
                return ""
    return found


def pwsh_tool(step):
    installed = pwsh_version(step)
    if installed:
        return step.log(f"pwsh: already installed ({installed})")
    machine = platform.machine()
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    if not arch:
        step.error(f"unsupported arch {machine}")
        return 1
    tag = latest_tag(step, "PowerShell/PowerShell")
    version = tag[1:] if tag.startswith("v") else tag
    if version and pwsh_tarball(step, tag, version, arch) == 0:
        return step.log(f"pwsh: installed {pwsh_version(step)} from the {tag} release tarball "
                        "(sha256 checked)")
    step.log(f"pwsh: release tarball for '{tag or 'no tag resolved'}' failed, "
             "trying Microsoft's apt repo")
    vid = version_id()
    if not vid:
        step.error("pwsh: no VERSION_ID in /etc/os-release, cannot pick Microsoft's repo")
        return 1
    deb = os.path.join(step.log_dir, "packages-microsoft-prod.deb")
    status = step.chain(
        (*CURL, f"https://packages.microsoft.com/config/ubuntu/{vid}/packages-microsoft-prod.deb",
         "-o", deb),
        ("dpkg", "-i", deb)) or apt_install(step, "powershell")
    if status:
        return status
    installed = pwsh_version(step)
    if not installed:
        step.error("pwsh: installed from apt but does not start")
        return 1
    return step.log(f"pwsh: installed {installed} from Microsoft's apt repo")


# ---- Node tools --------------------------------------------------------------
# mmdc renders docs/diagrams. Same version as verify-gate.yml; the image's
# Chromium is used, so puppeteer must not download its own.
def mermaid_cli(step):
    current = step.output("mmdc", "--version")[1] if have("mmdc") else ""
    if current == MERMAID_VERSION:
        return step.log(f"mermaid-cli: already installed (mmdc {current})")
    status = step.run("npm", "install", "-g", f"@mermaid-js/mermaid-cli@{MERMAID_VERSION}",
                      env={"PUPPETEER_SKIP_DOWNLOAD": "1"})
    was = f" (was {current})" if current else ""
    return status or step.log(f"mermaid-cli: installed mmdc {MERMAID_VERSION}{was}")


def newer(first, second):
    """bash's `first -nt second`."""
    if not os.path.exists(first):
        return False
    return not os.path.exists(second) or os.stat(first).st_mtime_ns > os.stat(second).st_mtime_ns


# npm ci writes node_modules/.package-lock.json; a package-lock.json newer than
# that (a pull moved the deps) means node_modules is stale and npm ci reruns.
def mcp_deps(step):
    folder = os.path.join(REPO, "mcp-servers")
    marker = os.path.join(folder, "node_modules", ".package-lock.json")
    if os.path.isfile(marker) and not newer(os.path.join(folder, "package-lock.json"), marker):
        return step.log("mcp-servers: node_modules already installed")
    if not os.path.isdir(folder):
        step.error(f"{folder}: No such file or directory")
        return 1
    return step.run("npm", "ci", "--no-audit", "--no-fund", cwd=folder) or step.log(
        "mcp-servers: npm ci done")


# ---- gizmoduck scanners ------------------------------------------------------
# bootstrap.sh reinstalls every scanner on each run, so skip it when all of them
# are already on PATH. Before the C-0008 fix (PR #506), bootstrap.sh looks up the
# Nuclei, dependency-check and ZAP versions through api.github.com, which answers
# 403 here. A failed Nuclei install then fails the template update, which exits 1
# and stops bootstrap before nmap, nikto, testssl.sh, trivy and the rest: on a
# fresh container this step installs almost nothing and is reported FAILED (it
# is optional, so setup still exits 0). After #506 (a git-tag fallback for the
# version, skip-if-present, a templates-on-disk check) Nuclei installs here and
# bootstrap runs to the end.
def gizmoduck_scanners(step):
    missing = [tool for tool in GIZMODUCK_TOOLS if not have(tool)]
    if not missing:
        return step.log(f"gizmoduck: scanners already installed ({' '.join(GIZMODUCK_TOOLS)})")
    status = step.run("bash", os.path.join(REPO, "plugin", "gizmoduck", "bootstrap.sh"))
    still = [tool for tool in missing if not have(tool)]
    if not still and status == 0:
        return step.log(f"gizmoduck: bootstrap.sh installed {' '.join(missing)}")
    step.log(f"gizmoduck: bootstrap.sh exited {status}; still missing: {' '.join(still) or 'none'}")
    return status or 1


def path_setup(step):
    # uv tool installs land in ~/.local/bin; make sure every shell sees them.
    bashrc = os.path.join(os.environ["HOME"], ".bashrc")
    try:
        with open(bashrc, "rb") as handle:
            present = re.search(rb"HOME/.local/bin", handle.read()) is not None
    except OSError:
        present = False
    if not present:
        try:
            with open(bashrc, "ab") as handle:
                handle.write(b'export PATH="$HOME/.local/bin:$PATH"\n')
        except OSError as error:
            step.error(f"{bashrc}: {error.strerror}")
    return step.log("path: ~/.local/bin on PATH for new shells")


# Most-needed first. ruff also drops the image's shadowing uv-tool pytest; the
# graphify PyPI name has two y's and installs `graphify`.
STEPS = (
    ("git", git_config),
    ("codex", codex_cli),
    ("py-libs", py_libs),
    ("ruff", ruff_tool),
    ("pylint", lambda step: uv_tool(step, PYLINT_SPEC)),
    ("path", path_setup),
    ("shellcheck", lambda step: uv_tool(step, SHELLCHECK_SPEC)),
    ("actionlint", actionlint_tool),
    ("pre-commit", lambda step: uv_tool(step, "pre-commit")),
    ("graphify", lambda step: uv_tool(step, "graphifyy")),
    ("apt", apt_tools),
    ("pwsh", pwsh_tool),
    ("mermaid", mermaid_cli),
    ("mcp-deps", mcp_deps),
    ("gizmoduck", gizmoduck_scanners),
)

DOCTOR = ("git", "codex", "python3", "uv", "pytest", "ruff", "pylint", "shellcheck", "actionlint",
          "pre-commit", "graphify", "bwrap", "fd", "hyperfine", "pwsh", "node", "npm", "mmdc",
          *GIZMODUCK_TOOLS)


def say(message):
    print(f"[cloud-env-setup] {message}", flush=True)


def run_step(name, function, log_dir):
    """Run one step with its output captured; on failure print it and carry on."""
    path = os.path.join(log_dir, f"{name}.log")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_APPEND, 0o644)
    try:
        step = Step(fd, log_dir)
        try:
            status = function(step)
        except Exception as error:  # pylint: disable=broad-exception-caught
            step.error(f"{type(error).__name__}: {error}")
            status = 1
    finally:
        os.close(fd)
    with open(path, "rb") as handle:
        lines = handle.read().decode("utf-8", "replace").split("\n")
    if lines and not lines[-1]:
        lines.pop()
    if not status:
        for line in lines:
            if line.startswith("[cloud-env-setup]"):
                print(line, flush=True)
        return True
    say(f"FAILED: {name} (exit {status}) - last lines of its output:")
    for line in lines[-15:]:
        print(f"    {line}", flush=True)
    return False


def main():
    home = os.environ.get("HOME")
    if not home:
        print("cloud-env-setup: HOME is not set", file=sys.stderr)
        return 1
    os.environ.update(ENVIRONMENT)
    os.environ["PATH"] = f"{home}/.local/bin{os.pathsep}{os.environ.get('PATH', '')}"
    log_dir = tempfile.mkdtemp()
    failed = []
    for name, function in STEPS:
        if name == "gizmoduck" and os.environ.get("SKIP_GIZMODUCK") == "1":
            say("gizmoduck: skipped (SKIP_GIZMODUCK=1)")
        elif not run_step(name, function, log_dir):
            failed.append(name)
    # Doctor: what is on PATH now, whatever the steps reported.
    say("tools:")
    for tool in DOCTOR:
        print(f"    {'ok     ' if have(tool) else 'MISSING'}  {tool}", flush=True)
    if not failed:
        say("done, all steps OK")
        return 0
    say(f"done with FAILURES: {' '.join(failed)} (full logs: {log_dir})")
    if any(name in CORE for name in failed):
        return 1
    say("only optional tools failed; exiting 0")
    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    sys.stdout.reconfigure(errors="replace")
    sys.exit(main())
