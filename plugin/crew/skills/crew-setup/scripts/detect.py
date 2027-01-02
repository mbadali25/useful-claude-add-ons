"""Reports what the repo in the current directory already has. Read-only.

Started by `detect.sh`, which hands over on stdin, each ended by a NUL: the
Windows pid to outlive by no more than a moment (empty elsewhere), the branch
line, and the name of every tool it can run. Which program a name runs is
bash's answer to give: on Windows it differs from a native python's. They do
not come as arguments because MSYS rewrites a POSIX-looking argument on its way
to a native Windows python.
"""
import ctypes
import errno
import os
import re
import signal
import sys
import threading

CLOSED_STDOUT = 141  # 128 + SIGPIPE, as a shell reports it
PWSH = "C:/Program Files/PowerShell/7/pwsh.exe"
# Any one character between the two words, in whatever encoding the file has.
ANGULAR = re.compile(rb"angular(?:[^\n\0]|[\xc2-\xf4][\x80-\xbf]{1,3})module")
NAME_SURROGATE = 0x20000000  # the bit a Windows reparse tag has when it is a link


def is_junction(entry):
    """A Windows link that os.DirEntry takes for a folder or a file of its own."""
    return os.name == "nt" and bool(
        getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) & NAME_SURROGATE)


def walk(folder, prefix="./"):
    """(path from "./", entry, is it a folder) for all below `folder`, each folder
    before what is in it, in the order the disk lists them. Links are left out
    and what cannot be read is passed over."""
    try:
        with os.scandir(folder) as listing:
            entries = list(listing)
    except OSError:
        return
    for entry in entries:
        try:
            if is_junction(entry):
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            if not is_dir and not entry.is_file(follow_symlinks=False):
                continue
        except OSError:
            continue
        path = prefix + entry.name
        yield path, entry, is_dir
        if is_dir:
            yield from walk(entry.path, path + "/")


def here():
    """The current directory, spelled so that Windows takes paths over 260 characters."""
    root = os.getcwd()
    if os.name != "nt" or root.startswith("\\\\?\\"):
        return root
    return "\\\\?\\UNC" + root[1:] if root.startswith("\\\\") else "\\\\?\\" + root


def has_angular(path):
    try:
        with open(path, "rb") as handle:
            return ANGULAR.search(handle.read()) is not None
    except OSError:
        return False


def visible(folder):
    try:
        return [name for name in os.listdir(folder) if not name.startswith(".")]
    except OSError:
        return []


def report(branch, tools):
    """The report's (label, value) lines, in order."""
    isfile = os.path.isfile
    top = visible(".")

    def ending(*suffixes):
        return [name for name in top if name.endswith(suffixes)]

    terraform = ending(".tf")
    # One folder named like a .tf file counts only when there is something in it.
    if len(terraform) == 1 and os.path.isdir(terraform[0]):
        terraform = visible(terraform[0])

    angular = migrations = False
    tests, conventions = [], []
    for path, entry, is_dir in walk(here()):
        name, lower = entry.name, entry.name.lower()
        if is_dir:
            migrations = migrations or lower in ("migrations", "migrate")
            if ((name in ("_verify", "qa", "spec") or name.startswith("_test"))
                    and path.count("/") <= 3
                    and not path.startswith(("./node_modules/", "./.git/"))):
                conventions.append(path)
            continue
        if ("test" in lower or "spec" in lower) and not path.startswith("./node_modules/"):
            tests.append(path)
        if not angular and name.endswith(".js"):
            angular = has_angular(entry.path)

    stack = [name for name, found in (
        ("dotnet", ending(".sln", ".csproj")),
        ("python", isfile("requirements.txt") or isfile("pyproject.toml")),
        ("node", isfile("package.json")),
        ("php", isfile("composer.json")),
        ("terraform", terraform),
        ("java", isfile("pom.xml") or isfile("build.gradle") or isfile("build.gradle.kts")),
        ("go", isfile("go.mod")),
        ("rust", isfile("Cargo.toml")),
        ("ruby", isfile("Gemfile")),
        ("powershell", ending(".psd1", ".psm1")),
        ("angularjs", angular)) if found]
    smoke = ("_verify/smoke.sh" if isfile("_verify/smoke.sh")
             else "scripts/smoke.sh (legacy)" if isfile("scripts/smoke.sh") else "MISSING")
    ci = (os.path.isdir(".github/workflows") or isfile("azure-pipelines.yml")
          or isfile(".gitlab-ci.yml"))
    linters = [name for name, found in (
        ("ruff", "ruff" in tools), ("tflint", "tflint" in tools),
        ("terraform-docs", "terraform-docs" in tools),
        ("phpstan", "phpstan" in tools or isfile("vendor/bin/phpstan")),
        ("pwsh", os.access(PWSH, os.X_OK) or "pwsh" in tools)) if found]
    tf_docs = ("present" if isfile(".terraform-docs.yml")
               else "MISSING - see crew-terraform" if terraform else "n/a")
    playwright = isfile("playwright.config.js") or isfile("playwright.config.ts")

    def lines(paths):
        """A newline in a name makes two lines of it."""
        return [line for line in "\n".join(paths).split("\n") if line]

    return [
        ("stack:", "".join(" " + name for name in stack) or "  unknown"),
        ("smoke:", smoke),
        ("regression:", "present" if isfile("_verify/run-all.sh") or isfile("_verify/run-all.py") else "MISSING"),
        ("tests:", f"{len(lines(tests))} files matching test/spec"),
        ("ci:", "present" if ci else "none"),
        ("crew:", "already set up" if isfile(".crew/config.json") else "new"),
        ("claude.md:", "present" if isfile("CLAUDE.md") else "none"),
        ("codex:", "available" if "codex" in tools else "not found - will use Claude fallback"),
        ("migrations:", "present" if migrations else "none"),
        ("conventions:", "".join(line + " " for line in lines(conventions)[:4])
         or "none found - ask the user"),
        ("linters:", "".join(" " + name for name in linters) or " none installed"),
        ("tf-docs cfg:", tf_docs),
        ("playwright:", "configured" if playwright else "none - phase 6"),
        ("mermaid:", "mmdc found" if "mmdc" in tools else "npm i -g @mermaid-js/mermaid-cli"),
        ("cloud:", "".join(name + " " for name in ("aws", "az", "uvx") if name in tools)),
        ("branch:", branch),
        ("find-skills:", "installed globally - see crew-setup, its trigger competes with crew skills"
         if "find-skills" in tools else "not global"),
    ]


def stop_with(winpid):
    """Ends this process, wherever it is, once the Windows process `winpid` ends."""
    synchronize, forever = 0x00100000, 0xFFFFFFFF
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(synchronize, False, winpid)
    if not handle:
        sys.exit("detect: could not watch the script that started this "
                 f"(Windows error {ctypes.get_last_error()})")

    def wait():
        kernel32.WaitForSingleObject(ctypes.c_void_p(handle), forever)
        os._exit(1)  # pylint: disable=protected-access

    threading.Thread(target=wait, daemon=True).start()


def main():
    # Ctrl-C and a closed stdout end this quietly, as they end a shell script. A
    # SIGINT the caller ignores (a background job) stays ignored.
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)

    winpid, branch, *tools = map(os.fsdecode, sys.stdin.buffer.read().split(b"\0")[:-1])
    if winpid:
        stop_with(int(winpid))
    text = "".join(f"{label:<16} {value}\n" for label, value in report(branch, tools))
    try:
        sys.stdout.buffer.write(os.fsencode(text))
        sys.stdout.buffer.flush()
    except OSError as exc:
        # Windows has no SIGPIPE to end this when the reader of stdout has gone.
        if os.name == "nt" and exc.errno in (errno.EPIPE, errno.EINVAL):
            os._exit(CLOSED_STDOUT)  # pylint: disable=protected-access
        raise


if __name__ == "__main__":
    main()
