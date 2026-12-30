"""The body of providers.sh: which providers are here, and whether they work.

providers.sh finds a python and runs this file with `-I`, and only if it has the
sha256 written there. After a change here, put the new digest in providers.sh;
test_providers_port.py fails until it matches, and says what it should be.

Read-only. With --probe-kimi it also runs kimi_probe.py, which SPENDS ONE Kimi
request. What a program prints is handled as bytes: it can be in any encoding.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.join(HERE, "..", "..", "..", "hooks", "scripts")
KIMI_PROBE = os.path.join(HOOKS, "kimi_probe.py")
if os.name == "nt":  # what this starts looks programs up on PATH only
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
TOKENS = ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN")


def write(line=b""):
    """Bytes, so a Windows python adds no carriage return. Flushed, because a
    provider's answer can take a while."""
    sys.stdout.buffer.write(line + b"\n")
    sys.stdout.buffer.flush()


def say(label, value):
    if isinstance(value, str):
        value = value.encode("utf-8")
    write(b"%-14s %s" % (label.encode("ascii"), value))


def find_program(name):
    """The full path of a program on PATH, or None. providers.sh left only absolute entries
    in PATH, so nothing is found in the current directory."""
    names = [name]
    if os.name == "nt":
        extensions = (os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";")
        names = [name + ext.lower() for ext in extensions if ext]
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        for candidate in names:
            path = os.path.join(folder.strip('"'), candidate)
            # lexists: a Windows app execution alias cannot be followed.
            if os.path.lexists(path) and not os.path.isdir(path) and os.access(path, os.X_OK):
                return path
    return None


def output(argv, merge=False, env=None):
    """What a program prints on stdout, with stderr too if `merge`. Its exit status is not
    looked at, and one that cannot be started printed nothing."""
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT if merge else subprocess.DEVNULL,
                              env=env, check=False)
    except OSError:
        return b""
    return done.stdout.replace(b"\r\n", b"\n") if os.name == "nt" else done.stdout


def first_line(data):
    return data.split(b"\n", 1)[0]


def found(program, env=None):
    return b"found (" + first_line(output([program, "--version"], env=env)) + b")"


def settle(program):
    """(environment, None) to start `program` with, or (None, why not): the answer of the
    check every Kimi start goes through (CLDDEV-403). Without it nothing is started."""
    if HOOKS not in sys.path:  # last, so a module of python's own is found first
        sys.path.append(HOOKS)
    try:
        import review_launch  # pylint: disable=import-outside-toplevel
    except ImportError:
        return None, "review_launch.py is missing. Reinstall the crew plugin"
    return review_launch.settle([program])


def codex():
    program = find_program("codex")
    if program is None:
        say("codex:", "NOT FOUND -> /crew:review moves to the next provider in qa.order")
        return
    say("codex:", found(program))
    say("auth:", "run: python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/provider_probe.py codex "
                 "--root .  -  one real call from the repo root, review's own flags")


def kimi(probe_kimi):
    program = find_program("kimi")
    if program is None:
        say("kimi:", "not found -> curl -fsSL https://code.kimi.com/kimi-code/install.sh | bash")
        say("", "then: kimi login   (~/.kimi-code/bin must be on PATH)")
        return
    env, why = settle(program)
    say("kimi:", "not started - " + why if why else found(program, env))
    # tests/sabotage_kimi.py looks for the next line, once in this file.
    if probe_kimi:
        say("probe:", first_line(output([sys.executable, "-I", "-X", "utf8", KIMI_PROBE],
                                        merge=True)))
    else:
        say("probe:", "not run - it spends one request. To run it:")
        say("", "bash providers.sh --probe-kimi   (or: python3 kimi_probe.py --model k3)")
    say("states:", "only ok launches; not-installed / not-authenticated /")
    say("", "rate-limited / unknown each skip to the next provider, named")


def copilot_login():
    """Who `copilot login` recorded, or None if it never ran here. A text match, not JSON:
    the file may hold comments."""
    try:
        with open(os.environ.get("HOME", "") + "/.copilot/config.json", "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    if b'"lastLoggedInUser"' not in data:
        return None
    for line in data.split(b"\n"):
        match = re.match(rb'.*"login": *"([^"]*)"', line)
        if match:
            return match.group(1)
    return b""


def copilot():
    program = find_program("copilot")
    if program is None:
        say("copilot:", "not found -> npm i -g @github/copilot (needs a Copilot seat)")
        return
    say("copilot:", found(program))

    # Gate 2, checked locally and for free: has `copilot login` ever run here?
    # The token itself lives in the OS keychain; config.json records who owns it.
    login = copilot_login()
    if login is None:
        say("login:", "NO -> run: copilot login   (gate 2 - the CLI needs its OWN token)")
    else:
        say("login:", b"yes (" + login + b")")

    # A borrowed token silently outranks that login and is the classic false lead:
    # it authenticates, then fails the policy check, which reads like a billing bug.
    token = next((name for name in TOKENS if os.environ.get(name)), None)
    if token:
        say("WARNING:", token + " is set and OVERRIDES your copilot login.")
        say("", "If it lacks Copilot entitlement you get 'Access denied by")
        say("", "policy settings' that no policy change will ever fix. Unset it.")

    say("gate 1:", "policy must allow the CLI - this is an ACCOUNT setting, not local:")
    say("", "gh api orgs/<org>/copilot/billing --jq '.cli'   # must be: enabled")
    say("", "if greyed out in org settings, the enterprise policy overrides it:")
    say("", "github.com/settings/enterprises > Policies > Copilot")
    say("gate 3:", "copilot -p 'reply OK' -s; echo $?   # check the EXIT CODE")
    say("", "do not pipe to head/tail while reading $? - you get the pipe's 0")
    say("model:", "pin LAST, only after gate 3 returns. MUST NOT be a claude-* model.")
    say("", "Copilot defaults to claude-sonnet-4.6 - the author's own family, so")
    say("", "an unpinned Copilot reviews its own family while looking independent.")
    say("", "Pin a Google model such as gemini-3.7-flash instead. Names churn -")
    say("", "a stale one fails at startup, before any diff is sent.")


def gemini():
    program = find_program("gemini")
    if program is None:
        say("gemini CLI:", "not found")
    else:
        say("gemini CLI:", "found")
        flag = re.search(rb"--prompt|-p\b", output([program, "--help"], merge=True))
        say("flag check:", flag.group() if flag else b"")
    key = os.environ.get("GEMINI_API_KEY")
    if key:
        say("GEMINI_API_KEY:", f"set ({len(key)} chars)")
    else:
        say("GEMINI_API_KEY:",
            "not set -> get one at aistudio.google.com, export in your shell profile")


def ollama():
    program = find_program("ollama")
    if program is None:
        say("ollama:", "not found -> only needed if code must stay local")
        return
    say("ollama:", "found")
    lines = output([program, "list"]).split(b"\n")
    if not lines[-1]:
        lines.pop()
    names = [re.match(rb"[ \t]*([^ \t]*)", line).group(1) for line in lines[1:]]
    say("models:", b" ".join(names))


def main(args):
    write(b"== QA reviewer ==")
    codex()
    kimi("--probe-kimi" in args)
    copilot()
    write()
    write(b"== Design second opinion ==")
    gemini()
    write()
    write(b"== Local fallback ==")
    ollama()
    write()
    write(b"Presence on PATH is not working auth. Make one real call per provider")
    write(b"before trusting it: a provider that fails silently turns every gate green.")


if __name__ == "__main__":
    main(sys.argv[1:])
