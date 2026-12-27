#!/usr/bin/env python3
"""What bootstrap.sh and bootstrap.ps1 do. Both are launchers for this file.

    python3 -I bootstrap.py --shell bash -- [--user] [--dry-run] [-h|--help]
    python3 -I bootstrap.py --shell powershell [--host <powershell>] --

Each tool installs on its own: a failure in one does not stop the rest. The one exception is
the Nuclei template download, which ends the run (update_nuclei_templates says why).

`--shell` is the launcher that was used, not the operating system. Posix is the Linux and WSL
installer (apt, /usr/local/bin and /opt, or the tool home with --user). Windows is the Windows
one (winget, %LOCALAPPDATA%\\Programs). They install differently, so they share only the
helpers at the top.

Standard library only, and always run with -I: this is started from any directory, and must
not import a module from it. For the same reason a program is only ever looked up in the
absolute directories of PATH and run by its full path: Windows also searches the current one.
"""
import errno
import fnmatch
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import uuid
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
# scripts/defender-exclusions.ps1, by its sha256. scripts/bootstrap-digests.py writes it.
RELEASED_DEFENDER = "9b1d0ef08122ea6dc53b358437f78a2530c0bad10f21d9ad4be9807b68a8622f"
ON_WINDOWS = os.name == "nt"
# `python3 -m` and the pythons that pip starts import from the current directory, and -I would
# turn off the user site that `pip --user` installs into, so those runs start here instead.
SAFE_DIR = os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32") \
    if ON_WINDOWS else "/"

STABLE_TAG = re.compile(r"v?(\d+)\.(\d+)\.(\d+)", re.ASCII)
JAVA_17 = re.compile(r'"(1\.)?(1[7-9]|[2-9][0-9])')
# `nikto --version` is not a nikto option: it prints "Unknown option: version" and exits 0
# (measured on 2.6.1). `-Version` prints "Nikto 2.6.1 (LW 2.5)", so that string is required.
NIKTO_VERSION = re.compile(r"nikto[^0-9\n]*[0-9]+\.[0-9]+", re.IGNORECASE)
# Under 1000 B/s for 30 s aborts a git transfer, so a stalled network fails one step.
GIT_LOW_SPEED = {"GIT_HTTP_LOW_SPEED_LIMIT": "1000", "GIT_HTTP_LOW_SPEED_TIME": "30"}

NVD_MESSAGE = """
------------------------------------------------------------
 Dependency-Check + NVD API key (optional, recommended):
 The first scan syncs the full NVD CVE database. Without an API
 key NIST rate-limits that to ~5 req/30s (~10x slower than with
 one) - the run can take a long time and print nothing, which
 looks hung but isn't.

 Get a free key (no account, no cost - just an email + org):
   https://nvd.nist.gov/developers/request-an-api-key
 NIST emails an ACTIVATION LINK, not the key itself - open that
 link, then copy the key shown on the page behind it.

 Then set it before running dependency-check:
   {}
------------------------------------------------------------"""


class Failure(Exception):
    """One step failed. `status` is the exit status of whatever failed."""

    def __init__(self, message="", status=1):
        super().__init__(message)
        self.status = status


def say(text=""):
    print(text, flush=True)


def warn(text):
    print(text, file=sys.stderr, flush=True)


def find_program(name):
    """The full path of a program on PATH, or None. Relative and empty entries are skipped."""
    names = [name]
    if ON_WINDOWS:
        extensions = (os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";")
        names = [name + ext.lower() for ext in extensions if ext]
        if os.path.splitext(name)[1]:
            names.insert(0, name)
    if os.path.isabs(name):
        folders = [""]
    else:
        folders = [part.strip('"') for part in os.environ.get("PATH", "").split(os.pathsep)]
        folders = [part for part in folders if os.path.isabs(part)]
    for folder in folders:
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


def run_found(argv, capture=False, merge=False, quiet=False, env=None, stdin=None, cwd=None):
    """(exit status, output) of a program named or given by path; 127 when it is not there.

    `capture` returns stdout, `merge` puts stderr in with it, `quiet` drops stderr.
    """
    path = find_program(argv[0])
    if not path:
        if not (quiet or merge):
            warn(f"{argv[0]}: command not found")
        return 127, ""
    sys.stdout.flush()
    options = {"input": stdin, "cwd": cwd,
               "env": dict(os.environ, **env) if env else None}
    if capture or merge:
        options["stdout"] = subprocess.PIPE
    if merge or quiet:
        options["stderr"] = subprocess.STDOUT if merge else subprocess.DEVNULL
    try:
        try:
            done = subprocess.run([path] + list(argv[1:]), check=False, **options)
        except OSError as error:
            if error.errno != errno.ENOEXEC or not find_program("sh"):
                raise
            # A script with no #! line, which a shell runs itself.
            done = subprocess.run([find_program("sh"), path] + list(argv[1:]), check=False,
                                  **options)
    except OSError as error:
        if not (quiet or merge):
            warn(f"{argv[0]}: {error.strerror or error}")
        return 126, ""
    text = (done.stdout or b"").decode("utf-8", "replace").replace("\r\n", "\n")
    return done.returncode, text.rstrip("\n")


def newest_stable_tag(ls_remote):
    """The highest plain X.Y.Z tag (optionally v-prefixed) in `git ls-remote` output, or ''.

    rc, beta and alpha tags, ZAP's w2026-... weekly ones and oddities like nuclei's
    `v.1.0.0` do not count. A tag is not proof of a release with assets, but the download
    that follows fails loudly without one.
    """
    found = []
    for line in ls_remote.split("\n"):
        tag = line.rpartition("refs/tags/")[2].strip()
        match = STABLE_TAG.fullmatch(tag)
        if match:
            found.append((tuple(int(part) for part in match.groups()), tag))
    return max(found)[1] if found else ""


def file_sha256(path):
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return ""
    return digest.hexdigest()


def checksum_line(sums, name):
    """The sha256 that a checksums file gives for exactly this file name, or ''. An exact
    match, so foo.zip never picks up foo.zip.sig's."""
    try:
        with open(sums, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                fields = line.split()
                if len(fields) > 1 and fields[1] in (name, "*" + name):
                    return fields[0].lower()
    except OSError:
        pass
    return ""


def has_templates(folder):
    """Whether a *.yaml is in the directory. Links are not followed, the directory included."""
    if os.path.islink(folder):
        return False
    return any(fnmatch.filter(files + folders, "*.yaml")
               for _, folders, files in os.walk(folder))


# --- Linux and WSL ----------------------------------------------------------------

class Posix:  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """bootstrap.sh. A step that returns worked; one that raises Failure did not."""

    # API calls are small; downloads include ZAP's ~286MB zip, hence the long ceiling.
    CURL_API = ["--connect-timeout", "20", "--max-time", "60"]
    CURL_DL = ["--connect-timeout", "20", "--max-time", "1800"]

    def __init__(self):
        env = os.environ
        self.user_mode = self.dry_run = False
        self.failed, self.skipped = [], []
        # The elevation prefix of every privileged command, set by decide_privilege.
        self.priv, self.priv_label = ["sudo"], "via sudo"
        self.force = env.get("GIZMODUCK_BOOTSTRAP_FORCE") == "1"
        self.tool_home = ""
        # The GIZMODUCK_*_DIR overrides are a TEST seam, not a setting: what is under these
        # is written with `sudo rm -rf`, so one inherited from a profile or a CI job must not
        # redirect a real run (C-0015).
        self.testing = env.get("GIZMODUCK_BOOTSTRAP_TEST") == "1"
        self.bin_dir = self._seam("BIN", "/usr/local/bin")
        self.opt_dir = self._seam("OPT", "/opt")
        self.apt_lists_dir = self._seam("APT_LISTS", "/var/lib/apt/lists")
        if not self.testing and any(env.get(f"GIZMODUCK_{name}_DIR")
                                    for name in ("BIN", "OPT", "APT_LISTS")):
            warn("!! GIZMODUCK_BIN_DIR / GIZMODUCK_OPT_DIR / GIZMODUCK_APT_LISTS_DIR are "
                 "test-only and\n!!   ignored here (they need GIZMODUCK_BOOTSTRAP_TEST=1); "
                 "installing to the defaults.")
        # Downloads are staged beside what they become and never in /tmp, which is
        # world-writable and the usual place for malware to be dropped.
        self.stage_dir = self.zap_root = self.opt_dir

    def _seam(self, name, default):
        return (os.environ.get(f"GIZMODUCK_{name}_DIR") if self.testing else "") or default

    def set_user_dirs(self):
        """--user: everything goes into the tool home. The same rule as tool_home() in
        scripts/scanners/base.py; a test holds them together."""
        env = os.environ
        self.tool_home = env.get("GIZMODUCK_HOME") or (
            env["XDG_DATA_HOME"] + "/gizmoduck" if env.get("XDG_DATA_HOME")
            else os.path.expanduser("~") + "/.local/share/gizmoduck")
        self.bin_dir = self._seam("BIN", self.tool_home + "/bin")
        self.opt_dir = self._seam("OPT", self.tool_home)
        self.stage_dir = self.tool_home + "/.download"
        self.zap_root = self.opt_dir + "/zap"

    def decide_privilege(self):
        if self.user_mode:
            self.priv, self.priv_label = [], "user"
        elif run_found(["id", "-u"], capture=True, quiet=True)[1] == "0":
            self.priv, self.priv_label = [], "as root"
        elif find_program("sudo"):
            # -n without a terminal, so a password prompt cannot hang a pipeline.
            self.priv = ["sudo"] if sys.stdin and sys.stdin.isatty() else ["sudo", "-n"]
            self.priv_label = "via sudo"
        else:
            warn("!! not root and no sudo on PATH: a system install cannot run here.\n"
                 "!! Re-run with --user to install into the gizmoduck tool home without root.")
            raise SystemExit(2)

    # --- Running things ---

    @staticmethod
    def run(*argv, **options):
        """Run a program; the step fails if it does."""
        status, output = run_found(argv, **options)
        if status:
            raise Failure(f"{argv[0]} failed", status)
        return output

    def as_root(self, *argv, **options):
        """The only way a privileged command runs."""
        return self.run(*self.priv, *argv, **options)

    @staticmethod
    def bounded(seconds, *argv):
        """The command under coreutils' `timeout` where that exists, else as it is."""
        return (["timeout", str(seconds)] if find_program("timeout") else []) + list(argv)

    def git_net(self, seconds, *args, **options):
        return run_found(self.bounded(seconds, "git", *args), env=GIT_LOW_SPEED, **options)

    def git_as_root(self, *args):
        self.as_root("env", *(f"{name}={value}" for name, value in GIT_LOW_SPEED.items()),
                     "git", *args)

    def apt_get(self, *args):
        """Every apt-get call goes through here.

        APT::Sandbox::User=root: apt drops to its `_apt` user, which cannot write temporary
        files where /tmp is 755 (the Claude Code cloud image). Do not chmod /tmp instead.
        noninteractive, through env so sudo cannot drop it: no prompt can stall a CI job.
        DPkg::Lock::Timeout: wait for another apt holding the lock instead of failing.
        """
        self.as_root("env", "DEBIAN_FRONTEND=noninteractive", "apt-get",
                     "-o", "APT::Sandbox::User=root", "-o", "DPkg::Lock::Timeout=600", *args)

    def apt_install(self, *packages):
        # A fresh image can have no package lists, and then no package can be located.
        try:
            lists = os.listdir(self.apt_lists_dir)
        except OSError:
            lists = []
        if not fnmatch.filter(lists, "*_Packages*"):
            self.apt_get("update", "-y")
        self.apt_get("install", "-y", *packages)
        try:
            self.apt_get("clean")   # the downloaded .debs are dead weight now
        except Failure:
            warn("!! apt-get clean failed - continuing")

    # --- Steps ---

    def try_install(self, name, step):
        say(f">> installing {name}...")
        try:
            step()
            say(f">> {name}: OK")
        except (Failure, OSError) as error:
            if isinstance(error, OSError):
                warn(f"{error}")
            warn(f"!! {name}: install failed - continuing with the rest")
            self.failed.append(name)

    def github_api(self, url):
        """The reply to a GitHub API request, or ''. GITHUB_TOKEN is sent when it is set (a
        far higher rate limit), as a file on stdin: never in an argv a process listing
        shows, and never printed."""
        header, token = [], os.environ.get("GITHUB_TOKEN")
        if token:
            header = ["-H", "@/dev/stdin" if os.path.exists("/dev/stdin") else "@-"]
        status, text = run_found(
            ["curl", "-fsSL", *self.CURL_API, *header, url], capture=True, quiet=True,
            stdin=f"Authorization: Bearer {token}\n".encode() if token else None)
        return "" if status else text

    def resolve_latest_tag(self, repo, tool):
        """The newest stable release tag of a GitHub repository.

        Some networks answer api.github.com with a 403 while still serving git and the
        versioned release assets, so a failed lookup falls back to the repository's tags.
        """
        reply = self.github_api(f"https://api.github.com/repos/{repo}/releases/latest")
        found = re.search(r'"tag_name"\s*:\s*"([^"]+)"', reply)
        if found:
            return found.group(1)
        warn(f">> {tool}: GitHub API lookup failed - trying git tags of github.com/{repo}")
        status, listed = self.git_net(120, "ls-remote", "--tags", "--refs",
                                      f"https://github.com/{repo}.git",
                                      capture=True, quiet=True)
        tag = "" if status else newest_stable_tag(listed)
        if tag:
            return tag
        warn(f"!! {tool}: could not determine the latest version - both the GitHub API\n"
             f"!!   (api.github.com/repos/{repo}/releases/latest) and\n"
             f"!!   'git ls-remote --tags https://github.com/{repo}.git' failed or found no "
             "stable tag.")
        raise Failure(f"no version of {tool}")

    def already_installed(self, name, command, probe=None):
        """Whether a tool is on PATH AND runs. A name that only resolves proves nothing: a
        zero-byte binary or a half-unpacked install is reinstalled."""
        path = None if self.force else find_program(command)
        if not path:
            return False
        # An empty file "runs" as an empty script, so the size is checked first.
        if not self._has_content(path):
            say(f">> {name}: {path} is empty - reinstalling")
            return False
        if probe:
            if not probe(path):
                say(f">> {name}: {path} is present but fails its check - reinstalling")
                return False
        elif run_found([path, "--version"], merge=True)[0]:
            say(f">> {name}: {path} is present but '--version' fails - reinstalling")
            return False
        say(f">> {name}: already installed ({path}) - skipping; "
            "GIZMODUCK_BOOTSTRAP_FORCE=1 reinstalls")
        return True

    @staticmethod
    def _has_content(path):
        try:
            return os.path.getsize(path) > 0
        except OSError:
            return False

    @staticmethod
    def verify_sha256(folder, name, sums):
        """Nothing unverified gets installed."""
        want, got = checksum_line(f"{folder}/{sums}", name), file_sha256(f"{folder}/{name}")
        if not want:
            warn(f"!! {name}: no checksum line in {sums} - refusing to install it")
        elif want != got:
            warn(f"!! {name}: sha256 mismatch (expected {want}, got {got}) - "
                 "refusing to install it")
        else:
            say(f">> {name}: sha256 OK")
            return
        raise Failure(f"{name} is not verified")

    def user_package_tool(self, name, command, package):
        """--user and a tool only a package manager provides: present when it runs, a failure
        when it is there and does not, else skipped."""
        path = find_program(command)
        if not path:
            say(f">> {name}: SKIPPED - needs a package manager (add '{package}' to the image)")
            self.skipped.append(name)
        elif self._has_content(path) and run_found(self.bounded(30, path, "--version"),
                                                   merge=True)[0] == 0:
            say(f">> {name}: present ({path})")
        else:
            warn(f"!! {name}: {path} is on PATH but '--version' fails - --user cannot "
                 f"reinstall it; fix it or add '{package}' to the image")
            raise Failure(f"{name} does not run")

    @staticmethod
    def has_java17():
        status, text = run_found(["java", "-version"], merge=True)
        return status == 0 and bool(JAVA_17.search(text))

    def user_needs_java17(self, name):
        if not self.has_java17():
            warn(f"!! {name} needs a Java 17+ runtime and --user cannot install one: "
                 "add openjdk-17-jre to the image")
            raise Failure("no Java 17")

    def user_folders(self, *folders):
        """A tool home may not exist yet; /usr/local/bin and /opt do."""
        if self.user_mode:
            self.run("mkdir", "-p", *folders)

    def install_prereqs(self):
        if self.user_mode:
            # curl, unzip, git and python3 were checked before anything ran.
            self.user_package_tool("wkhtmltopdf (PDF reports)", "wkhtmltopdf", "wkhtmltopdf")
        needed = ("curl", "unzip", "git", "python3", "pip3", "wkhtmltopdf")
        if all(find_program(name) for name in needed) and not self.force:
            say(">> prerequisites: already installed - skipping apt-get")
        elif find_program("apt-get"):
            self.apt_get("update", "-y")
            self.apt_install("curl", "unzip", "git", "python3", "python3-pip", "wkhtmltopdf")

    def _arch(self, x86, arm):
        machine = self.run("uname", "-m", capture=True)
        if machine in ("x86_64", "amd64"):
            return x86
        if machine in ("aarch64", "arm64"):
            return arm
        say(f"Unsupported arch {machine}")
        raise Failure("unsupported architecture")

    def _install_release(self, tool, repo, tag, archive, sums, unpack, version):
        """Download one release asset, verify it, and move its one binary into place."""
        base = f"https://github.com/{repo}/releases/download/{tag}"
        stage, target = f"{self.stage_dir}/gizmoduck-{tool}-download", f"{self.bin_dir}/{tool}"
        self.as_root("rm", "-rf", stage)
        self.as_root("mkdir", "-p", stage)
        self.as_root("curl", "-fsSL", *self.CURL_DL, "-o", f"{stage}/{archive}",
                     f"{base}/{archive}")
        self.as_root("curl", "-fsSL", *self.CURL_API, "-o", f"{stage}/{sums}", f"{base}/{sums}")
        try:
            self.verify_sha256(stage, archive, sums)
        except Failure:
            self.as_root("rm", "-rf", stage)
            raise
        self.as_root(*unpack(f"{stage}/{archive}", stage))
        self.as_root("mv", f"{stage}/{tool}", target)
        self.as_root("chmod", "+x", target)
        self.as_root("rm", "-rf", stage)
        say(">> installed: " + run_found([target, version], merge=True)[1].split("\n")[0])

    def install_nuclei(self):
        if self.already_installed("nuclei", "nuclei", self.probe_nuclei):
            return
        arch = self._arch("amd64", "arm64")
        tag = self.resolve_latest_tag("projectdiscovery/nuclei", "nuclei")
        number = re.sub("^v", "", tag)
        self.user_folders(self.bin_dir, self.stage_dir)
        self._install_release(
            "nuclei", "projectdiscovery/nuclei", tag, f"nuclei_{number}_linux_{arch}.zip",
            f"nuclei_{number}_checksums.txt",
            lambda archive, stage: ["unzip", "-oq", archive, "-d", stage], "-version")

    @staticmethod
    def probe_nuclei(path):
        return run_found([path, "-version"], merge=True)[0] == 0

    def update_nuclei_templates(self):
        """NOT run through try_install, on purpose - do not soften it. Nuclei without
        templates still runs and exits 0, and finds nothing on every target: worse than a
        failure the operator sees.

        Judged by templates being on disk, not by the exit code: where api.github.com is
        refused, `nuclei -update-templates` exits 0 having downloaded nothing. Only then is
        the release cloned with git. A failed update over existing templates keeps them.
        """
        if not find_program("nuclei"):
            warn("!! the nuclei engine is not installed, so there is nothing to fetch\n"
                 "!! templates for. Fix the nuclei install above and re-run.")
            raise SystemExit(1)
        say(">> downloading Nuclei community templates...")
        folder = self.nuclei_templates_dir()
        status = run_found(["nuclei", "-update-templates", "-silent"])[0]
        if has_templates(folder):
            if status:
                warn(f"!! nuclei -update-templates failed (exit {status}); "
                     f"keeping the existing templates in {folder}")
            return
        warn(f">> no templates in {folder} after nuclei -update-templates (exit {status}) - "
             "trying git clone")
        try:
            self.clone_nuclei_templates(folder)
        except Failure:
            pass
        except OSError as error:
            warn(f"{error}")
        else:
            if has_templates(folder):
                say(f">> nuclei templates cloned to {folder}")
                return
        warn("!! template download failed. The engine is installed but has no\n"
             "!! templates, so a scan would report zero findings on every target.\n"
             "!! Re-run 'nuclei -update-templates' once the network allows it.")
        raise SystemExit(1)

    @staticmethod
    def nuclei_templates_dir():
        """The directory nuclei's own configuration records, else its default."""
        home = os.path.expanduser("~")
        try:
            with open(f"{home}/.config/nuclei/.templates-config.json",
                      encoding="utf-8") as handle:
                folder = json.load(handle).get("nuclei-templates-directory")
        except (OSError, ValueError, AttributeError):
            folder = None
        return folder if folder and isinstance(folder, str) else f"{home}/nuclei-templates"

    def clone_nuclei_templates(self, folder):
        """Clone the newest release to `folder`, but only if that is missing or holds no
        files. The path comes from a file the user edits, so nothing there that is a file or
        a link is ever deleted: the clone goes into a directory beside it first, and only
        empty directories are removed."""
        tag = self.resolve_latest_tag("projectdiscovery/nuclei-templates", "nuclei templates")
        beside = folder.rstrip("/") or folder
        os.makedirs(os.path.dirname(beside) or ".", exist_ok=True)
        ours = tempfile.mkdtemp(prefix=os.path.basename(beside) + ".gizmoduck-clone.",
                                dir=os.path.dirname(beside) or ".")
        try:
            if self.git_net(900, "-c", "advice.detachedHead=false", "clone", "-q",
                            "--depth", "1", "--branch", tag,
                            "https://github.com/projectdiscovery/nuclei-templates.git",
                            f"{ours}/t")[0]:
                raise Failure("git clone failed")
            if os.path.exists(folder):
                if not os.path.islink(folder):
                    for place, _, _ in os.walk(folder, topdown=False):
                        try:
                            os.rmdir(place)   # refuses one that is not empty
                        except OSError:
                            pass
                if os.path.exists(folder):
                    warn(f"!! {folder} holds files but no templates - not replacing it.\n"
                         "!! Move them aside (or point nuclei elsewhere) and re-run.")
                    raise Failure("not replacing the templates directory")
            # A dangling link is still there, and a directory cannot replace it.
            os.rename(f"{ours}/t", beside)
        finally:
            shutil.rmtree(ours, ignore_errors=True)   # never the user's directory

    def install_nmap(self):
        if self.user_mode:
            self.user_package_tool("nmap", "nmap", "nmap")
        elif not self.already_installed("nmap", "nmap"):
            self.apt_install("nmap")

    def install_nikto(self):
        if self.user_mode:
            self.install_nikto_user()
        elif not self.already_installed("nikto", "nikto", self.probe_nikto):
            self.apt_install("nikto")

    @staticmethod
    def probe_nikto(*command):
        status, text = run_found([*command, "-Version"], merge=True)
        return status == 0 and bool(NIKTO_VERSION.search(text))

    def install_nikto_user(self):
        """--user: nikto's own repository, where scripts/scanners/nikto.py finds it. A clone
        that runs is kept with no network call; one that does not is updated in place, never
        deleted: a missing perl module fails the check too, and deleting would not fix it."""
        if not find_program("perl"):
            say(">> nikto: SKIPPED - needs perl (add 'perl' and 'libxml-writer-perl' to the "
                "image)")
            self.skipped.append("nikto")
            return
        folder = f"{self.opt_dir}/nikto"
        script = f"{folder}/program/nikto.pl"
        if self._has_content(script) and not self.force:
            if self.probe_nikto("perl", script):
                say(f">> nikto: already installed ({folder}) - skipping; "
                    "GIZMODUCK_BOOTSTRAP_FORCE=1 updates it")
                return
            say(f">> nikto: {folder} is present but fails its check - updating it")
        if os.path.isdir(f"{folder}/.git"):
            if self.git_net(600, "-C", folder, "pull", "--ff-only")[0]:
                warn(f"!! nikto: git pull in {folder} failed")
                raise Failure("git pull failed")
        else:
            self.keep_foreign_dir("nikto", folder)
            self.run("rm", "-rf", folder)
            self.run("mkdir", "-p", self.opt_dir)
            if self.git_net(600, "clone", "--depth", "1", "https://github.com/sullo/nikto.git",
                            folder)[0]:
                warn(f"!! nikto: git clone into {folder} failed")
                raise Failure("git clone failed")
        if not os.path.isfile(script):
            raise Failure("no nikto.pl in the clone")
        if not self.probe_nikto("perl", script):
            warn(f"!! nikto: perl cannot run {script} (add 'libxml-writer-perl' to the image)")
            raise Failure("nikto does not run")

    def keep_foreign_dir(self, name, folder):
        """--user: what is not a git clone was not made by this script, so it is not replaced
        without being told to."""
        if self.user_mode and not self.force and os.path.lexists(folder) \
                and not os.path.isdir(f"{folder}/.git"):
            warn(f"!! {name}: {folder} exists and is not a git clone - move it aside, or set "
                 "GIZMODUCK_BOOTSTRAP_FORCE=1 to replace it")
            raise Failure("not a git clone")

    def _clone_or_pull(self, name, url):
        folder = f"{self.opt_dir}/{name}"
        self.user_folders(self.opt_dir, self.bin_dir)
        if os.path.isdir(f"{folder}/.git"):
            self.git_as_root("-C", folder, "pull", "--ff-only")
        else:
            self.keep_foreign_dir(name, folder)
            self.as_root("rm", "-rf", folder)
            self.git_as_root("clone", "--depth", "1", url, folder)
        return folder

    def install_testssl(self):
        # testssl.sh refuses to scan without hexdump, which a minimal Ubuntu 24.04 lacks,
        # but its --version passes: an install without it would read as working.
        if not find_program("hexdump"):
            if self.user_mode:
                say(">> testssl.sh: SKIPPED - needs hexdump (add 'bsdextrautils' to the image)")
                self.skipped.append("testssl.sh")
                return
            self.apt_install("bsdextrautils")
        if self.already_installed("testssl.sh", "testssl.sh"):
            return
        folder = self._clone_or_pull("testssl.sh", "https://github.com/drwetter/testssl.sh.git")
        self.as_root("chmod", "+x", f"{folder}/testssl.sh")
        self.as_root("ln", "-sf", f"{folder}/testssl.sh", f"{self.bin_dir}/testssl.sh")

    def install_trivy(self):
        if self.already_installed("trivy", "trivy"):
            return
        self.user_folders(self.bin_dir)
        # The official script finds the release and installs it. Fetched whole before any of
        # it runs, so a dropped download runs nothing.
        script = b""
        curl = find_program("curl")
        if curl:
            sys.stdout.flush()
            done = subprocess.run(
                [curl, "-sfL", *self.CURL_API,
                 "https://raw.githubusercontent.com/aquasecurity/trivy/main/contrib/install.sh"],
                stdout=subprocess.PIPE, check=False)
            script = b"" if done.returncode else done.stdout
        if script:
            try:
                self.as_root("sh", "-s", "--", "-b", self.bin_dir, stdin=script)
                return
            except Failure:
                pass
        # It reads github.com/<repo>/releases/<tag>, which the networks that block
        # api.github.com refuse too, so fall back to the versioned asset.
        warn(">> trivy: official install script failed - installing the release asset directly")
        self.install_trivy_asset()

    def install_trivy_asset(self):
        arch = self._arch("64bit", "ARM64")
        tag = self.resolve_latest_tag("aquasecurity/trivy", "trivy")
        number = re.sub("^v", "", tag)
        self._install_release(
            "trivy", "aquasecurity/trivy", tag, f"trivy_{number}_Linux-{arch}.tar.gz",
            f"trivy_{number}_checksums.txt",
            lambda archive, stage: ["tar", "-xzf", archive, "-C", stage, "trivy"], "--version")

    def _pip_tool(self, name):
        if not self.already_installed(name, name):
            self.run("pip3", "install", "--user", "--upgrade", name, cwd=SAFE_DIR)
            self.link_user_script(name)

    def install_checkov(self):
        self._pip_tool("checkov")

    def install_semgrep(self):
        # The only tool here that reads source, so the only one that can see a check that is
        # MISSING: an authorization gate nobody wrote has no signature and no CVE.
        self._pip_tool("semgrep")

    def link_user_script(self, name):
        """--user: pip puts a script in python's own user base, which need not be on PATH.
        Link it into the tool home's bin, where gizmoduck looks first."""
        if not self.user_mode:
            return
        base = self.run("python3", "-m", "site", "--user-base", capture=True, cwd=SAFE_DIR)
        script = f"{base}/bin/{name}"
        if not os.access(script, os.X_OK):
            warn(f"!! {name}: pip reported success but {script} is not there")
            raise Failure("pip left no script")
        self.run("mkdir", "-p", self.bin_dir)
        self.run("ln", "-sf", script, f"{self.bin_dir}/{name}")

    def _unpack_release(self, url, archive, target):
        self.as_root("curl", "-fsSL", *self.CURL_DL, "-o", f"{self.stage_dir}/{archive}", url)
        self.as_root("unzip", "-oq", f"{self.stage_dir}/{archive}", "-d", target)
        self.as_root("rm", "-f", f"{self.stage_dir}/{archive}")

    def install_depcheck(self):
        if self.already_installed("dependency-check", "dependency-check"):
            return
        if self.user_mode:
            self.user_needs_java17("dependency-check")
        self.user_folders(self.opt_dir, self.stage_dir, self.bin_dir)
        tag = self.resolve_latest_tag("jeremylong/DependencyCheck", "dependency-check")
        archive = f"dependency-check-{re.sub('^v', '', tag)}-release.zip"
        self._unpack_release("https://github.com/jeremylong/DependencyCheck/releases/download/"
                             f"{tag}/{archive}", archive, self.opt_dir)
        script = f"{self.opt_dir}/dependency-check/bin/dependency-check.sh"
        self.as_root("chmod", "+x", script)
        self.as_root("ln", "-sf", script, f"{self.bin_dir}/dependency-check")
        # It is a Java app; make sure something can run it.
        if not self.user_mode and not find_program("java"):
            self.apt_install("default-jre")

    def install_sqlmap(self):
        if self.already_installed("sqlmap", "sqlmap"):
            return
        # A git clone is sqlmap's own documented install method.
        folder = self._clone_or_pull("sqlmap", "https://github.com/sqlmapproject/sqlmap.git")
        wrapper = f'#!/usr/bin/env bash\nexec python3 "{folder}/sqlmap.py" "$@"\n'
        self.as_root("tee", f"{self.bin_dir}/sqlmap", stdin=wrapper.encode(), capture=True)
        self.as_root("chmod", "+x", f"{self.bin_dir}/sqlmap")

    def install_zap(self):
        # ZAP 2.16+ needs Java 17. Without it this step would "succeed" and ZAP would refuse
        # to start later, for reasons nobody can see from `doctor`. So it comes first.
        if self.user_mode:
            self.user_needs_java17("OWASP ZAP")
        elif not self.has_java17():
            self.apt_install("openjdk-17-jre")
        if self.already_installed("OWASP ZAP", "zap.sh", self.probe_zap):
            return
        # The Crossplatform zip, not the docker image: Docker was explicitly ruled out.
        tag = self.resolve_latest_tag("zaproxy/zaproxy", "OWASP ZAP")
        number = re.sub("^v", "", tag)
        archive = f"ZAP_{number}_Crossplatform.zip"
        self.user_folders(self.zap_root, self.stage_dir, self.bin_dir)
        self._unpack_release(f"https://github.com/zaproxy/zaproxy/releases/download/{tag}/"
                             f"{archive}", archive, self.zap_root)
        script = f"{self.zap_root}/ZAP_{number}/zap.sh"
        self.as_root("chmod", "+x", script)
        self.as_root("ln", "-sf", script, f"{self.bin_dir}/zap.sh")

    @staticmethod
    def probe_zap(path):
        """`zap.sh -version` starts a JVM, so look for what a half-unpacked zip lacks: the
        launcher's own zap-<version>.jar."""
        try:
            beside = os.listdir(os.path.dirname(os.path.realpath(path)))
        except OSError:
            return False
        return bool(fnmatch.filter(beside, "zap-*.jar"))

    # --- The plan, the summary, and the order of it all ---

    @staticmethod
    def plan_line(name, where, how):
        say(f"plan: {name:<18} -> {where} ({how})")

    def plan_package_tool(self, name):
        path = find_program(name)
        if not self.user_mode:
            self.plan_line(name, "apt package", self.priv_label)
        elif path:
            self.plan_line(name, path, "present")
        else:
            self.plan_line(name, "-", "SKIPPED: needs a package manager")

    def print_plan(self):
        """--dry-run. Reads PATH and the environment; writes nothing."""
        how = java = self.priv_label
        pip = "user" if self.user_mode or self.priv else "as root"
        linked = f", linked in {self.bin_dir}"
        if self.user_mode:
            if not self.has_java17():
                java = "user - will FAIL: needs a Java 17+ runtime (openjdk-17-jre)"
            say(f"tool home: {self.tool_home}")
            say("privilege: none (--user)")
        else:
            say("privilege: " + (" ".join(self.priv) or "none (running as root)"))
        self.plan_package_tool("wkhtmltopdf")
        self.plan_line("nuclei", f"{self.bin_dir}/nuclei", how)
        self.plan_line("nuclei templates", f"{os.path.expanduser('~')}/nuclei-templates "
                       "(or nuclei's configured directory)", pip)
        self.plan_package_tool("nmap")
        if not self.user_mode:
            self.plan_package_tool("nikto")
        elif find_program("perl"):
            self.plan_line("nikto", f"{self.opt_dir}/nikto/program/nikto.pl", how)
        else:
            self.plan_line("nikto", "-", "SKIPPED: needs a package manager (perl)")
        if self.user_mode and not find_program("hexdump"):
            self.plan_line("testssl.sh", "-",
                           "SKIPPED: needs a package manager (hexdump: bsdextrautils)")
        else:
            self.plan_line("testssl.sh", f"{self.opt_dir}/testssl.sh{linked}", how)
        self.plan_line("trivy", f"{self.bin_dir}/trivy", how)
        for name in ("checkov", "semgrep"):
            self.plan_line(name, "pip3 install --user" + (linked if self.user_mode else ""), pip)
        self.plan_line("dependency-check", f"{self.opt_dir}/dependency-check{linked}", java)
        self.plan_line("sqlmap", f"{self.opt_dir}/sqlmap, wrapper in {self.bin_dir}", how)
        self.plan_line("OWASP ZAP",
                       f"{self.zap_root}/ZAP_<version>, zap.sh linked in {self.bin_dir}", java)

    def finish(self):
        """Print the outcome; the exit status is 1 when a tool failed."""
        say()
        if self.failed:
            warn(f"!! {len(self.failed)} tool(s) failed to install: {' '.join(self.failed)}\n"
                 "!! Re-run this script, or install them by hand, then check with:\n"
                 "!!   /gizmoduck:doctor\n"
                 "!! If a failure looks like your AV/EDR deleted or quarantined a file (nikto,\n"
                 "!! sqlmap, ZAP, a Nuclei template), see docs/antivirus-exclusions.md.")
        elif self.skipped:
            say(">> every tool this mode can install is installed; "
                f"{len(self.skipped)} skipped.")
        else:
            say(">> all tools installed.")
        if self.skipped:
            say(f"GIZMODUCK_BOOTSTRAP_SKIPPED: {' '.join(self.skipped)}")
        return 1 if self.failed else 0

    @staticmethod
    def usage():
        """The launcher's banner is the usage text: one copy cannot drift from itself."""
        with open(os.path.join(HERE, "bootstrap.sh"), encoding="utf-8") as handle:
            banner = handle.read().split("\nset -uo", 1)[0]
        return "\n".join(re.sub("^# ?", "", line) for line in banner.split("\n")[1:])

    def parse(self, args):
        for arg in args:
            if arg == "--user":
                self.user_mode = True
            elif arg == "--dry-run":
                self.dry_run = True
            elif arg in ("-h", "--help"):
                say(self.usage())
                raise SystemExit(0)
            else:
                warn(f"bootstrap.sh: unknown option '{arg}'\n{self.usage()}")
                raise SystemExit(2)

    def main(self, args):
        self.parse(args)
        self.decide_privilege()
        if self.user_mode:
            self.set_user_dirs()
            missing = [name for name in ("curl", "unzip", "git", "python3")
                       if not find_program(name)]
            if missing:
                warn("!! --user needs these on PATH first (it cannot install packages): "
                     + " ".join(missing))
                return 2
        if self.dry_run:
            self.print_plan()
            return 0
        if self.user_mode:
            say(f">> --user: installing into the tool home {self.tool_home}")
            # gizmoduck finds these itself (scanners/base.py); this run's checks need PATH.
            os.environ["PATH"] = os.path.abspath(self.bin_dir) + os.pathsep + os.environ.get("PATH", "")

        self.try_install("prerequisites", self.install_prereqs)
        self.try_install("nuclei", self.install_nuclei)
        self.update_nuclei_templates()   # ends the run when it fails; see there
        self.try_install("nmap", self.install_nmap)
        self.try_install("nikto", self.install_nikto)
        self.try_install("testssl.sh", self.install_testssl)
        self.try_install("trivy", self.install_trivy)
        self.try_install("checkov", self.install_checkov)
        self.try_install("semgrep", self.install_semgrep)
        self.try_install("dependency-check", self.install_depcheck)
        # Printed whether or not that worked: it matters as much for an install by hand.
        say(NVD_MESSAGE.format("export NVD_API_KEY=<your key>"))
        self.try_install("sqlmap", self.install_sqlmap)
        self.try_install("OWASP ZAP", self.install_zap)
        say("""
------------------------------------------------------------
 Nuclei is ready. Try:
   nuclei -u https://example.com -severity critical,high

 Or drive it through the plugin:
   /gizmoduck:scan https://your-new-site.com high

 For the full scanner routine across a manifest of targets:
   python3 scripts/gizmoduck.py routine targets.yaml --scan-root .   (then /gizmoduck:doctor confirms what installed)
------------------------------------------------------------""")
        if self.user_mode:
            say(f">> --user: gizmoduck finds the tools in {self.bin_dir}; "
                "add it to PATH to run them by hand.")
        return self.finish()


# --- Windows ------------------------------------------------------------------------
# The registry, the network and the terminal are each reached through one function here, so
# the suite can replace them. Off Windows the registry ones do what .NET does: nothing.

def user_path():
    """(the User PATH, whether it holds unexpanded %NAME% parts)."""
    if not ON_WINDOWS:
        return "", False
    import winreg  # pylint: disable=import-outside-toplevel,import-error
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, kind = winreg.QueryValueEx(key, "Path")
    except OSError:
        return "", False
    return str(value), kind == winreg.REG_EXPAND_SZ


def set_user_path(value, unexpanded):
    if not ON_WINDOWS:
        return
    import ctypes  # pylint: disable=import-outside-toplevel
    import winreg  # pylint: disable=import-outside-toplevel,import-error
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment", 0,
                            winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Path", 0,
                          winreg.REG_EXPAND_SZ if unexpanded else winreg.REG_SZ, value)
    # WM_SETTINGCHANGE to every window, giving up on one that hangs.
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 1000, None)


def fetch(url, path=None, timeout=100):
    """Download to `path`, or return the reply's text."""
    request = urllib.request.Request(url, headers={"User-Agent": "gizmoduck-bootstrap"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        if path is None:
            return reply.read().decode("utf-8", "replace")
        with open(path, "wb") as handle:
            shutil.copyfileobj(reply, handle)
    return ""


def colour_works():
    """Whether stdout is a terminal that will show colours."""
    if not sys.stdout.isatty():
        return False
    if not ON_WINDOWS:
        return True
    import ctypes  # pylint: disable=import-outside-toplevel
    kernel, mode = ctypes.windll.kernel32, ctypes.c_ulong()
    handle = kernel.GetStdHandle(-11)
    return bool(kernel.GetConsoleMode(handle, ctypes.byref(mode))
                and kernel.SetConsoleMode(handle, mode.value | 4))


def is_link(path):
    """A symlink, a junction, or any other reparse point."""
    info = os.lstat(path)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def remove_tree(path):
    """Delete a directory. A link is removed itself and never followed; git's read-only
    files are made writable first."""
    if not os.path.lexists(path):
        return
    if is_link(path):
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)   # a junction
        return

    def writable_then_again(function, name, _error):
        os.chmod(name, stat.S_IWRITE | stat.S_IREAD)
        function(name)

    # onexc, which replaces onerror, needs Python 3.12.
    shutil.rmtree(path, onerror=writable_then_again)  # pylint: disable=deprecated-argument


class Windows:
    """bootstrap.ps1. The exit status is 0 even when a tool failed, as it always was; only the
    template download makes it 1."""

    STRAWBERRY = "C:\\Strawberry\\perl\\bin"

    def __init__(self, host=""):
        self.host = host   # the PowerShell that started this
        self.failed = []
        self.colour = colour_works()
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            warn("!! LOCALAPPDATA is not set, so there is nowhere to install to.")
            raise SystemExit(1)
        self.tools = os.path.join(base, "Programs")

    def coloured(self, code, text):
        say(f"\033[{code}m{text}\033[0m" if self.colour else text)

    def yellow(self, text):
        self.coloured(93, text)

    def red(self, text):
        self.coloured(91, text)

    # --- Running things ---

    @staticmethod
    def run(*argv, failure=None, **options):
        """Run a program; the step fails, saying why, if it does."""
        status, output = run_found(argv, **options)
        if status == 127 and not find_program(argv[0]):
            raise Failure(f"{argv[0]} is not on PATH")
        if status:
            raise Failure(failure or f"{argv[0]} exited {status}", status)
        return output

    @staticmethod
    def winget(package, why=""):
        if not find_program("winget"):
            raise Failure("winget is not available on this machine")
        status = run_found(["winget", "install", "--id", package, "-e",
                            "--accept-package-agreements", "--accept-source-agreements"])[0]
        if status:
            signed = status - 2 ** 32 if status >= 2 ** 31 else status
            raise Failure(f"winget exited {signed}{why}")

    def try_install(self, name, step):
        say(f">> installing {name}...")
        try:
            step()
            say(f">> {name}: OK")
        except (Failure, OSError, ValueError, zipfile.BadZipFile, tarfile.TarError) as error:
            self.yellow(f"!! {name}: install failed - continuing with the rest ({error})")
            self.failed.append(name)

    @staticmethod
    def resolve_latest_tag(repo, tool):
        """The newest stable release tag of a GitHub repository; see Posix's."""
        try:
            tag = json.loads(fetch(f"https://api.github.com/repos/{repo}/releases/latest",
                                   timeout=60)).get("tag_name")
            if tag:
                return str(tag)
        except (OSError, ValueError, AttributeError):
            pass
        say(f">> {tool}: GitHub API lookup failed - trying git tags of github.com/{repo}")
        tag = newest_stable_tag(run_found(
            ["git", "ls-remote", "--tags", "--refs", f"https://github.com/{repo}.git"],
            capture=True, quiet=True, env=GIT_LOW_SPEED)[1])
        if tag:
            return tag
        raise Failure(f"{tool}: could not determine the latest version - both the GitHub API "
                      f"(api.github.com/repos/{repo}/releases/latest) and 'git ls-remote --tags "
                      f"https://github.com/{repo}.git' failed or found no stable tag.")

    @staticmethod
    def assert_sha256(path, sums):
        """Nothing unverified gets installed."""
        name, want, got = os.path.basename(path), None, file_sha256(path)
        want = checksum_line(sums, name)
        if not want:
            raise Failure(f"{name}: no checksum line in {os.path.basename(sums)} - "
                          "refusing to install it")
        if want != got:
            raise Failure(f"{name}: sha256 mismatch (expected {want}, got {got}) - "
                          "refusing to install it")
        say(f">> {name}: sha256 OK")

    @staticmethod
    def add_to_user_path(folder):
        current, unexpanded = user_path()
        if folder.lower() in (current + ";" + os.path.expandvars(current)).lower():
            return
        set_user_path(f"{current};{folder}", unexpanded)
        os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + folder
        say(f">> added {folder} to your user PATH (restart terminals to pick it up)")

    @staticmethod
    def _unzip(archive, folder):
        with zipfile.ZipFile(archive) as opened:
            opened.extractall(folder)

    # --- Steps ---
    # Downloads are staged in the (AV-excluded) install directory, not in %TEMP%: that is
    # where malware is usually dropped, and where Defender quarantined a ZAP download.
    # docs/antivirus-exclusions.md section 5.

    def install_nuclei(self):
        folder = os.path.join(self.tools, "nuclei")
        os.makedirs(folder, exist_ok=True)
        machine = os.environ.get("PROCESSOR_ARCHITEW6432") or platform.machine()
        arch = "amd64" if "64" in machine else "386"
        tag = self.resolve_latest_tag("projectdiscovery/nuclei", "nuclei")
        number = tag.lstrip("v")
        base = f"https://github.com/projectdiscovery/nuclei/releases/download/{tag}"
        names = f"nuclei_{number}_windows_{arch}.zip", f"nuclei_{number}_checksums.txt"
        archive, sums = (os.path.join(folder, name) for name in names)
        try:
            fetch(f"{base}/{names[0]}", archive, 1800)
            fetch(f"{base}/{names[1]}", sums, 60)
            self.assert_sha256(archive, sums)
            self._unzip(archive, folder)
        finally:
            for path in (archive, sums):
                if os.path.exists(path):
                    os.remove(path)
        self.add_to_user_path(folder)
        version = run_found([os.path.join(folder, "nuclei.exe"), "-version"], merge=True)[1]
        say(f">> installed: {version.split(chr(10))[0]}")

    def update_nuclei_templates(self):
        """NOT run through try_install, on purpose; Posix's says why, and why success is
        templates on disk and not an exit code."""
        nuclei = os.path.join(self.tools, "nuclei", "nuclei.exe")
        if not os.path.exists(nuclei):
            self.red(f"!! the nuclei engine is not installed ({nuclei}), so there is nothing "
                     "to fetch")
            self.red("!! templates for. Fix the nuclei install above and re-run.")
            raise SystemExit(1)
        say(">> downloading Nuclei community templates...")
        folder = os.path.join(os.path.expanduser("~"), "nuclei-templates")
        status = run_found([nuclei, "-update-templates", "-silent"])[0]
        if self._templates_present(folder):
            if status:
                self.yellow(f"!! nuclei -update-templates failed (exit {status}); keeping the "
                            f"existing templates in {folder}")
            return
        say(f">> no templates in {folder} after nuclei -update-templates (exit {status}) - "
            "trying git clone")
        try:
            self.clone_nuclei_templates(folder)
        except (Failure, OSError) as error:
            self.red(f"!! {error}")
        if not self._templates_present(folder):
            self.red("!! template download failed. The engine is installed but has no "
                     "templates,")
            self.red("!! so a scan would report zero findings on every target.")
            self.red("!! Re-run 'nuclei -update-templates' once the network allows it.")
            raise SystemExit(1)
        say(f">> nuclei templates cloned to {folder}")

    @staticmethod
    def _templates_present(folder):
        """As has_templates, but the directory itself may be a link here."""
        return has_templates(os.path.realpath(folder))

    def clone_nuclei_templates(self, folder):
        """Clone the newest release to `folder`, only if that is missing or holds nothing but
        empty directories. The clone goes into a directory beside it first."""
        tag = self.resolve_latest_tag("projectdiscovery/nuclei-templates", "nuclei templates")
        parent = os.path.dirname(folder)
        os.makedirs(parent, exist_ok=True)
        ours = os.path.join(parent, f"{os.path.basename(folder)}.gizmoduck-clone."
                            f"{uuid.uuid4().hex[:8]}")
        try:
            self.run("git", "-c", "advice.detachedHead=false", "clone", "-q", "--depth", "1",
                     "--branch", tag, "https://github.com/projectdiscovery/nuclei-templates.git",
                     ours, env=GIT_LOW_SPEED,
                     failure=f"git clone of nuclei-templates {tag} failed")
            if os.path.lexists(folder):
                for place in self.empty_dirs_deepest_first(folder):
                    os.rmdir(place)   # refuses one that is not empty
            os.rename(ours, folder)
        finally:
            remove_tree(ours)   # never the user's directory

    @staticmethod
    def empty_dirs_deepest_first(folder):
        """Every directory in `folder`, itself included, provided all are real and empty.

        Raises on a file, and on a symlink or junction anywhere: deleting one, or an empty
        directory reached through one, would act on what it points at. One level at a time,
        looking before going in, because a recursive walk can follow a junction.
        """
        found, todo = [], [folder]
        while todo:
            place = todo.pop()
            if is_link(place):
                raise Failure(f"{folder} holds a symlink or junction ({place}) - not replacing "
                              "it. Remove the link (or point nuclei elsewhere) and re-run.")
            if not os.path.isdir(place):
                raise Failure(f"{folder} holds files but no templates - not replacing it. "
                              "Move them aside and re-run.")
            found.append(place)
            todo += [os.path.join(place, name) for name in os.listdir(place)]
        return sorted(found, key=len, reverse=True)

    def install_nmap(self):
        self.winget("Insecure.Nmap")

    @staticmethod
    def perl_has_xml_writer(perl="perl"):
        """Any perl is not enough: the one Git for Windows brings can lack XML::Writer, which
        nikto needs, and has no working CPAN to add it with."""
        return run_found([perl, "-MXML::Writer", "-e", "1"], merge=True)[0] == 0

    def install_xml_writer(self, perl):
        """XML::Writer is one file of pure Perl, so put it in that perl's own vendorlib."""
        library = self.run(perl, "-MConfig", "-e", "print $Config::Config{vendorlib}",
                           capture=True).strip()
        if not library:
            raise Failure(f"could not determine {perl}'s vendorlib")
        url = json.loads(fetch("https://fastapi.metacpan.org/v1/download_url/XML::Writer")
                         ).get("download_url")
        if not url:
            raise Failure("could not resolve an XML::Writer release from MetaCPAN")
        stage = os.path.join(self.tools, ".download", "xml-writer")
        remove_tree(stage)
        os.makedirs(stage)
        archive = os.path.join(stage, "gizmoduck-xml-writer.tar.gz")
        fetch(url, archive)
        with tarfile.open(archive) as opened:
            # At the root of the distribution, not under lib/XML: found by name alone.
            member = next((entry for entry in opened if entry.isfile()
                           and entry.name.rsplit("/", 1)[-1] == "Writer.pm"), None)
            if not member:
                raise Failure("Writer.pm not found inside the XML::Writer release")
            source = opened.extractfile(member).read()
        os.makedirs(os.path.join(library, "XML"), exist_ok=True)
        with open(os.path.join(library, "XML", "Writer.pm"), "wb") as handle:
            handle.write(source)
        remove_tree(stage)

    @staticmethod
    def add_strawberry_to_path(folder, persist=False):
        """First on this run's PATH: winget's own change reaches only new terminals. `persist`
        also puts it first on the User PATH, so that a broken perl stops winning there."""
        if not os.path.exists(os.path.join(folder, "perl.exe")):
            return
        if persist:
            current, unexpanded = user_path()
            set_user_path(f"{folder};{current}", unexpanded)
        os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")

    def install_nikto(self, strawberry=STRAWBERRY):
        """A Perl script: it needs a perl that can run it. scanners/nikto.py launches the one
        on PATH, so that has to be right when this returns."""
        if not find_program("winget"):
            raise Failure("winget is not available on this machine")
        package, why = "StrawberryPerl.StrawberryPerl", " installing Strawberry Perl"
        perl = find_program("perl")
        if not perl:
            self.winget(package, why)
            self.add_strawberry_to_path(strawberry)
        elif not self.perl_has_xml_writer(perl):
            say(f">> {perl} is missing XML::Writer (nikto's hard dependency) - installing it...")
            try:
                self.install_xml_writer(perl)
            except (Failure, OSError, ValueError, AttributeError, tarfile.TarError) as error:
                self.yellow(f"!! could not add XML::Writer to {perl}: {error}")
                self.yellow("!! falling back to installing Strawberry Perl instead")
                self.winget(package, why)
                self.add_strawberry_to_path(strawberry, persist=True)
            if not self.perl_has_xml_writer():
                self.yellow("!! nikto may still fail: no perl on PATH could be confirmed to "
                            "have XML::Writer")
                self.yellow("!! after this install. Re-run bootstrap once network/CPAN access "
                            "is available.")
        folder = self._clone_or_pull("nikto", "https://github.com/sullo/nikto.git")
        script = os.path.join(folder, "program", "nikto.pl")
        if not self.nikto_runs("perl", script):
            raise Failure(f"nikto was cloned to {folder} but 'perl {script} -Version' printed no "
                          "version - it cannot run yet (a Perl installed just now needs a new "
                          "terminal: re-run bootstrap there)")
        say(f'>> nikto cloned to {folder} - run via: perl "{script}" -h <target>')

    @staticmethod
    def nikto_runs(perl, script):
        status, text = run_found([perl, script, "-Version"], merge=True)
        return status == 0 and bool(NIKTO_VERSION.search(text))

    def _clone_or_pull(self, name, url):
        folder = os.path.join(self.tools, name)
        failure = f"git clone/pull failed for {name}"
        if os.path.exists(os.path.join(folder, ".git")):
            self.run("git", "-C", folder, "pull", "--ff-only", failure=failure)
        else:
            remove_tree(folder)
            self.run("git", "clone", "--depth", "1", url, folder, failure=failure)
        return folder

    def install_testssl(self):
        # A bash script, run through the Git Bash that comes with git.
        if not find_program("git"):
            raise Failure("git is required to install testssl.sh (and to run it via Git Bash)")
        folder = self._clone_or_pull("testssl.sh", "https://github.com/drwetter/testssl.sh.git")
        script = os.path.join(folder, "testssl.sh")
        say(f'>> testssl.sh cloned to {folder} - run via Git Bash: bash "{script}" <host>')
        # Git Bash has no hexdump, which testssl.sh refuses to run without. The adapter
        # (scanners/testssl.py) adds an MSYS2 it finds at these places or in
        # GIZMODUCK_MSYS2_BIN.
        if not find_program("hexdump") and not any(
                os.path.exists(f"C:\\{place}msys64\\usr\\bin\\hexdump.exe")
                for place in ("tools\\", "")):
            self.yellow("!! hexdump not found (needed by testssl.sh) and no MSYS2 install "
                        "detected")
            self.yellow("!! at the usual locations. testssl scans will fail until either is "
                        "present -")
            self.yellow("!! install MSYS2, or set GIZMODUCK_MSYS2_BIN to a directory containing "
                        "hexdump.exe.")

    def install_trivy(self):
        self.winget("AquaSecurity.Trivy")

    def install_checkov(self):
        pip = next((name for name in ("pip3", "pip") if find_program(name)), None)
        if not pip:
            raise Failure("pip (Python) is required to install checkov")
        self.run(pip, "install", "--user", "--upgrade", "checkov", cwd=SAFE_DIR)

    def install_semgrep(self):
        if not find_program("python"):
            raise Failure("python is not available on this machine")
        status = run_found(["python", "-m", "pip", "install", "--user", "--upgrade", "semgrep"],
                           cwd=SAFE_DIR)[0]
        if status:
            raise Failure(f"pip exited {status}")

    def _unpack_release(self, url, archive, wiped, target):
        path = os.path.join(self.tools, archive)
        fetch(url, path)
        remove_tree(wiped)
        self._unzip(path, target)
        os.remove(path)

    def install_depcheck(self):
        tag = self.resolve_latest_tag("jeremylong/DependencyCheck", "dependency-check")
        archive = f"dependency-check-{tag.lstrip('v')}-release.zip"
        folder = os.path.join(self.tools, "dependency-check")
        self._unpack_release("https://github.com/jeremylong/DependencyCheck/releases/download/"
                             f"{tag}/{archive}", archive, folder, self.tools)
        if not find_program("java"):
            self.winget("EclipseAdoptium.Temurin.17.JDK",
                        " installing a JRE for dependency-check")
        script = os.path.join(folder, "dependency-check", "bin", "dependency-check.bat")
        say(f">> dependency-check installed to {folder} - run via: {script}")

    def install_sqlmap(self):
        if not find_program("git"):
            raise Failure("git is required to install sqlmap")
        folder = self._clone_or_pull("sqlmap", "https://github.com/sqlmapproject/sqlmap.git")
        script = os.path.join(folder, "sqlmap.py")
        say(f'>> sqlmap cloned to {folder} - run via: python "{script}"')

    def install_zap(self):
        # Java 17 first; Posix.install_zap says why.
        version = run_found(["java", "-version"], merge=True)[1].split("\n")[0]
        if not JAVA_17.search(version):
            self.winget("EclipseAdoptium.Temurin.17.JDK", " installing Java 17 for ZAP")
        tag = self.resolve_latest_tag("zaproxy/zaproxy", "OWASP ZAP")
        archive = f"ZAP_{tag.lstrip('v')}_Crossplatform.zip"
        folder = os.path.join(self.tools, "zap")
        self._unpack_release(f"https://github.com/zaproxy/zaproxy/releases/download/{tag}/"
                             f"{archive}", archive, folder, folder)
        script = os.path.join(folder, "zap.bat")
        say(f">> ZAP unpacked to {folder} - run via: {script} -cmd -autorun <plan>.yaml")

    # --- The summary, and the order of it all ---

    def finish(self):
        say()
        if not self.failed:
            say(">> all tools installed.")
            return
        self.yellow(f"!! {len(self.failed)} tool(s) failed to install: "
                    f"{', '.join(self.failed)}")
        say("!! Re-run this script, or install them by hand, then check with:")
        say("!!   /gizmoduck:doctor")
        self.yellow("!! If a failure looks like your AV/EDR deleted or quarantined a file "
                    "(nikto,")
        self.yellow("!! sqlmap, ZAP, a Nuclei template), see docs/antivirus-exclusions.md.")

    def defender_preview(self):
        """Before the closing banner, because a missing exclusion is the usual reason a fresh
        install finds nothing: Defender deletes a flagged template, and the scan comes back
        clean. A preview only: registering one narrows this machine's protection, so that
        stays a decision the operator makes."""
        script = os.path.join(HERE, "scripts", "defender-exclusions.ps1")
        if not self.host or not os.path.exists(script):
            return
        start = [self.host, "-NoProfile", "-ExecutionPolicy", "Bypass"]
        if run_found([*start, "-Command", "if (-not (Get-Command Get-MpPreference -ErrorAction "
                      "SilentlyContinue)) { exit 1 }"], merge=True)[0]:
            return
        say("\n>> checking Windows Defender exclusions...")
        run_found([*start, "-File", script])
        say()
        self.coloured(96, ">> to register any missing ones, from an ELEVATED prompt:")
        self.coloured(96, f'   powershell -ExecutionPolicy Bypass -File "{script}" -Apply')

    def main(self):
        # The launcher checked this file, not its folder, which can be somebody else's, and
        # defender_preview runs a script from there.
        script = os.path.join(HERE, "scripts", "defender-exclusions.ps1")
        if os.path.lexists(script):
            with open(script, "rb") as handle:
                data = handle.read().replace(b"\r\n", b"\n")
            if hashlib.sha256(data).hexdigest() != RELEASED_DEFENDER:
                warn(f"!! {script} is not the released one, so nothing was installed.\n"
                     "!! Reinstall the gizmoduck plugin. After a change in a clone, run "
                     "scripts/bootstrap-digests.py.")
                return 1
        os.makedirs(self.tools, exist_ok=True)
        self.try_install("nuclei", self.install_nuclei)
        self.update_nuclei_templates()   # ends the run when it fails; see there
        self.try_install("nmap", self.install_nmap)
        self.try_install("nikto", self.install_nikto)
        self.try_install("testssl.sh", self.install_testssl)
        self.try_install("trivy", self.install_trivy)
        self.try_install("checkov", self.install_checkov)
        self.try_install("semgrep", self.install_semgrep)
        self.try_install("dependency-check", self.install_depcheck)
        # Printed whether or not that worked: it matters as much for an install by hand.
        say(NVD_MESSAGE.format("$env:NVD_API_KEY = '<your key>'"))
        self.try_install("sqlmap", self.install_sqlmap)
        self.try_install("OWASP ZAP", self.install_zap)
        if not find_program("python"):
            say("!! Python not found. Install it (winget install Python.Python.3.12) for the "
                "report/ticket/routine CLI.")
        if not find_program("wkhtmltopdf"):
            say("!! wkhtmltopdf not found. Install it (winget install wkhtmltopdf) for PDF "
                "reports; HTML works without it.")
        self.finish()
        self.defender_preview()
        say(r"""
------------------------------------------------------------
 Nuclei is ready. Try:
   nuclei -u https://example.com -severity critical,high
 Or drive it through the plugin:  /gizmoduck:scan https://your-site.com high
 For the full scanner routine across a manifest of targets:
   python scripts\gizmoduck.py routine targets.yaml --scan-root .   (then /gizmoduck:doctor confirms what installed)
------------------------------------------------------------""")
        return 0


def main(argv):
    if argv[:1] != ["--shell"] or argv[1:2] not in (["bash"], ["powershell"]) or "--" not in argv:
        warn("Run bootstrap.sh or bootstrap.ps1; they start this file.")
        return 2
    clean_environment()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace", newline="\n" if argv[1] == "bash" else None)
    split = argv.index("--")
    try:
        if argv[1] == "bash":
            return Posix().main(argv[split + 1:])
        return Windows(argv[3] if argv[2] == "--host" else "").main()
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
