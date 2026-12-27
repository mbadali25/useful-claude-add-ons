"""Reports the OS, the WSL variant and the installed tools as JSON. Read-only.

    platform_facts.py bash <uname -s> <tool>=true|false ...
    platform_facts.py powershell [--wsl=<path>] wsl=true|false <tool>=true|false ...

Started by `platform.sh` or `platform.ps1`, which say what only their own shell
can: which tools it would run. The two reports have different fields, and a
field or tool that one entry does not look for is left out of its report. It is
never filled in as false or empty, which would read as "looked for, not there".
"""
import errno
import json
import os
import re
import signal
import subprocess
import sys

CLOSED_STDOUT = 141  # 128 + SIGPIPE, as a shell reports it
OSRELEASE = "/proc/sys/kernel/osrelease"
OS_RELEASE = "/etc/os-release"
# pwsh is often not on PATH even when it is installed.
PWSH = "C:/Program Files/PowerShell/7/pwsh.exe"
TOOLS_PER_LINE = 3


def read(path):
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as handle:
            return handle.read()
    except OSError:
        return ""


def output_of(command):
    """What `command` prints on stdout, as bytes."""
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=False).stdout
    except OSError:
        return b""


def os_name(uname):
    for prefix, name in (("Linux", "linux"), ("Darwin", "macos"), ("MINGW", "windows-bash"),
                         ("MSYS", "windows-bash"), ("CYGWIN", "windows-bash")):
        if uname.startswith(prefix):
            return name
    return "unknown"


def distro_id():
    """The ID from /etc/os-release, which may be quoted there."""
    found = re.search(r"^ID=([^=\n]*)", read(OS_RELEASE), re.M)
    return found.group(1).strip('"') if found else ""


def windows_host():
    """The default gateway. Under WSL2, services on the Windows host are there
    and not on localhost."""
    for line in os.fsdecode(output_of(["ip", "route", "show", "default"])).splitlines():
        if "default" in line:
            return (line.split() + ["", "", ""])[2]
    return ""


def wsl_facts():
    """The WSL fields, or None where this Linux is not WSL."""
    release = read(OSRELEASE).lower()
    if "microsoft" not in release and "wsl" not in release:
        return None
    return {
        "wsl": "yes",
        "wslVersion": "2" if "wsl2" in release or os.environ.get("WSL_INTEROP") else "1",
        "distro": os.environ.get("WSL_DISTRO_NAME") or distro_id(),
        "windowsHostIp": windows_host(),
        # A repo on the Windows filesystem is dramatically slower.
        "repoFilesystem": "windows-mount" if re.match(r"/mnt/[a-z]/", os.getcwd()) else "native",
    }


def has_cr(path, first_line_only):
    """Whether the file has a CR. bash fails on one with "bad interpreter"."""
    try:
        with open(path, "rb") as handle:
            return b"\r" in (handle.readline() if first_line_only else handle.read())
    except OSError as exc:
        print(f"platform: could not read {path} ({exc.strerror}), so crlfDetected does not cover it",
              file=sys.stderr)
        return False


def shell_scripts(folder):
    """What `<folder>/*.sh` names."""
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [f"{folder}/{name}" for name in names if name.endswith(".sh") and name[0] != "."]


def from_bash(uname, tools):
    facts = {"os": os_name(uname), "wsl": "no", "wslVersion": "", "distro": "",
             "windowsHostIp": "", "repoFilesystem": "native", "shell": "bash"}
    if facts["os"] == "linux":
        facts.update(wsl_facts() or {})
    if "pwsh" in tools:
        tools["pwsh"] = tools["pwsh"] or os.access(PWSH, os.X_OK)
    scripts = [*shell_scripts("_verify"), *shell_scripts("_verify/cases"), "scripts/smoke.sh",
               *shell_scripts(".crew")]
    found = [has_cr(path, first_line_only=True) for path in scripts if os.path.isfile(path)]
    return facts, any(found)


def wsl_distros(wsl):
    """The lines `wsl --list --quiet` prints, joined with commas. It writes UTF-16
    unless WSL_UTF8 is set, and PowerShell splits that into lines before the NULs
    go, so each name is followed by an empty entry. Kept as it always was."""
    lines = re.split("\r\n|\r|\n", output_of([wsl, "--list", "--quiet"]).decode("utf-8", "replace"))
    if lines[-1] == "":
        lines.pop()
    return ",".join(lines).replace("\0", "")


def from_powershell(wsl, tools):
    available = tools.pop("wsl")
    facts = {"os": "windows", "wsl": "available" if available else "no",
             "wslDistros": wsl_distros(wsl) if wsl else "",
             "repoFilesystem": "native", "shell": "powershell"}
    scripts = ("_verify/smoke.sh", "_verify/run-all.sh", "scripts/smoke.sh")
    found = [has_cr(path, first_line_only=False) for path in scripts if os.path.exists(path)]
    return facts, any(found)


def layout(facts, tools, crlf):
    pairs = [f"{json.dumps(name)}: {json.dumps(found)}" for name, found in tools.items()]
    rows = [", ".join(pairs[at:at + TOOLS_PER_LINE])
            for at in range(0, len(pairs), TOOLS_PER_LINE)]
    lines = [f"  {json.dumps(name)}: {json.dumps(value)}," for name, value in facts.items()]
    return "\n".join(["{", *lines, '  "tools": {', ",\n".join("    " + row for row in rows),
                      "  },", f'  "crlfDetected": {json.dumps(crlf)}', "}", ""])


def answers(args):
    """{tool: found} from `<tool>=true|false`. Anything else is no answer, and is
    refused so that it cannot be reported as false."""
    tools = {}
    for arg in args:
        name, _, answer = arg.partition("=")
        if answer not in ("true", "false"):
            sys.exit(f"platform: no answer for the tool in {arg!r} - nothing was detected")
        tools[name] = answer == "true"
    return tools


def main():
    # Ctrl-C and a closed stdout end this quietly, as they end a shell script. A
    # SIGINT the caller ignores (a background job) stays ignored.
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)

    entry, first, *rest = sys.argv[1:]
    tools = answers(rest)
    if entry == "bash":
        facts, crlf = from_bash(first, tools)
    else:
        facts, crlf = from_powershell(first.partition("=")[2], tools)
    try:
        sys.stdout.buffer.write(layout(facts, tools, crlf).encode("ascii"))
        sys.stdout.buffer.flush()
    except OSError as exc:
        # Windows has no SIGPIPE to end this when the reader of stdout has gone.
        if os.name == "nt" and exc.errno in (errno.EPIPE, errno.EINVAL):
            os._exit(CLOSED_STDOUT)  # pylint: disable=protected-access
        raise


if __name__ == "__main__":
    main()
