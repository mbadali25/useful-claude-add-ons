"""The parts of resolve-tools.sh that need no shell: the map and the report.

`names` prints the tools .crew/verify.json names, run from the repo's root.
`report` reads NUL-ended fields from stdin (whether WSL answers, its distro,
then a state and a name for each tool) and prints the table.

resolve-tools.sh starts both with `-I`, and only bash looks a tool up: the
question is whether it is on that shell's PATH.
"""
import json
import os
import re
import shlex
import sys

# A command is ONE LINE. The same rule verify-gate.sh enforces, for the same
# map, refused in the same words -- the three readers of `run` have to agree,
# or setup writes a verify.json the gate then refuses at the end of a turn.
# Here the symptom was different and just as quiet: `scan` splits on shell
# operators, not on newlines, so a multi-line entry was tokenised into junk
# tool names and reported as MISSING TOOLS -- names nobody wrote, next to real
# ones, in the table a user copies into verify.json.
FRAMING = {"\n": "a newline", "\r": "a carriage return",
           "\x1d": "an ASCII group separator (0x1d)",
           "\x1e": "an ASCII record separator (0x1e)"}

ENV_KEYS = ("deploy", "smoke", "regression", "verify")

WSL_ONLY = r"""
WSL-ONLY TOOLS:{}

Write the wrapped form into .crew/verify.json - do not leave the bare name and
hope. A bare `terraform validate` in a rule, on a machine where terraform lives
only inside WSL, fails with "command not found", and the gate reports that as a
FAILED CHECK rather than as a missing tool. You then spend an afternoon on a
config bug that does not exist.

Two caveats before you wrap:

  1. Paths cross the boundary. `wsl.exe -e terraform validate` runs with the
     WSL view of the filesystem. If the repo is at C:\repos\x, WSL sees
     /mnt/c/repos/x - and `/mnt/c` is dramatically slower. Prefer moving the
     clone inside WSL and running Claude Code there, which removes this whole
     problem instead of papering over it.
  2. Credentials do not cross. An `aws` configured on Windows is not the
     `aws` inside WSL; they read different ~/.aws directories.
"""

MISSING = """
MISSING TOOLS:{}

A rule naming a tool that is not installed does not fail loudly at setup; it
fails at the gate, on the turn someone needed it, wearing the disguise of a
broken check. Install them, or delete the rules that name them and say in
.crew/STATUS.md that you did.
"""


def out_bytes(text):
    """Bytes, so a Windows python adds no carriage return for bash to read."""
    sys.stdout.buffer.write(text)


def reject_unrepresentable(where, entries):
    if not isinstance(entries, list):
        return
    for i, c in enumerate(entries):
        if not isinstance(c, str):
            continue
        for ch, name in FRAMING.items():
            if ch in c:
                head = c.split(ch, 1)[0].strip()[:60]
                print(f"PARSE_ERROR: .crew/verify.json {where}[{i}] contains "
                      f"{name}, so crew cannot represent it as one command. "
                      f"The entry begins: {head!r}. Split it into separate "
                      f"entries, or move it into a script and call that.",
                      file=sys.stderr)
                sys.exit(4)


def names():
    try:
        with open(".crew/verify.json", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:  # pylint: disable=broad-exception-caught
        return

    for ri, rule in enumerate(cfg.get("rules", []) or []):
        if isinstance(rule, dict):
            reject_unrepresentable(f"rules[{ri}].run", rule.get("run"))
    reject_unrepresentable("always", cfg.get("always"))
    reject_unrepresentable("default", cfg.get("default"))
    for env_name, env in (cfg.get("environments", {}) or {}).items():
        if isinstance(env, dict):
            for key in ENV_KEYS:
                reject_unrepresentable(f"environments[{env_name!r}].{key}",
                                       env.get(key))

    cmds = []
    for r in cfg.get("rules", []):
        cmds += r.get("run", [])
    cmds += cfg.get("always", []) + cfg.get("default", [])
    for e in cfg.get("environments", {}).values():
        for k in ENV_KEYS:
            cmds += e.get(k, [])

    found = []
    scripts_seen = set()
    for c in cmds:
        scan(c, found, scripts_seen)
    out_bytes(" ".join(found).encode("utf-8") + b"\n")


def scan_runner(args, found, scripts_seen):
    """Only look for literal run calls in a directly named _verify runner."""
    if args[:1] == ["-3"]:
        args = args[1:]
    if not args or not re.fullmatch(r"(?:\./)?_verify/[^/\\:]+\.py", args[0]):
        return
    script = os.path.normpath(args[0])
    if script in scripts_seen or not os.path.isfile(script):
        return
    scripts_seen.add(script)
    call = re.compile(r"""^\s*run\(\s*(["'])[^'"]*\1\s*,\s*(["'])([\w.+-]+)\2\s*[,)]""")
    try:
        with open(script, encoding="utf-8", errors="replace", newline=None) as source:
            for line in source:
                match = call.match(line)
                if match and match[3] not in found:
                    found.append(match[3])
    except OSError:
        pass


def scan(cmd_str, found, scripts_seen):
    """`bash some/script.sh` (or `sh`) resolves only "bash" itself, which tells
    you nothing about what the script calls. Look inside it too, so a rule that
    reads `["bash ./_verify/smoke.sh"]` still surfaces terraform, ruff, psql,
    whatever the script actually shells out to."""
    for part in re.split(r'&&|\|\||[|;]', cmd_str):
        part = part.strip()
        if not part:
            continue
        try:
            toks = shlex.split(part)
        except ValueError:
            toks = part.split()
        if not toks:
            continue
        word = toks[0]
        if word in ("bash", "sh"):
            script = next((t for t in toks[1:] if not t.startswith("-")), None)
            if script and script not in scripts_seen and os.path.isfile(script):
                scripts_seen.add(script)
                try:
                    with open(script, encoding="utf-8", errors="replace") as f:
                        for line in f:
                            line = line.split("#", 1)[0].strip()
                            if line:
                                scan(line, found, scripts_seen)
                except OSError:
                    pass
            continue
        if word.startswith(("./", "/", "$")) or "=" in word:
            continue
        if word in ("true", "false", "echo", "cd", "npx"):
            continue
        if word not in found:
            found.append(word)
        if word in ("python3", "python", "py"):
            scan_runner(toks[1:], found, scripts_seen)


def row(name, where, use):
    # Padded by bytes, as the shell's printf did.
    out_bytes(name.ljust(18) + b" " + where.ljust(10) + b" " + use + b"\n")


def report():
    fields = sys.stdin.buffer.read().split(b"\0")[:-1]
    wsl_ok, distro, tools = fields[0] == b"1", fields[1], fields[2:]
    row(b"TOOL", b"WHERE", b"USE THIS IN verify.json")
    row(b"----", b"-----", b"-----------------------")

    wrapped, missing = b"", b""
    for state, name in zip(tools[::2], tools[1::2]):
        if state == b"native":
            row(name, b"native", name)
        elif state == b"unknown":
            row(name, b"UNKNOWN", b"not a plain tool name, so WSL was not asked")
        elif state == b"wsl":
            row(name, b"wsl only", b"wsl.exe -e " + name)
            wrapped += b" " + name
        else:
            row(name, b"MISSING", b"install it, or remove the rule that needs it")
            missing += b" " + name

    out_bytes(b"\n")
    if wsl_ok:
        out_bytes(b"WSL reachable (distro: " + distro + b")\n")
    else:
        out_bytes(b"WSL not reachable from this shell\n")
    for note, listed in ((WSL_ONLY, wrapped), (MISSING, missing)):
        if listed:
            before, after = note.encode("utf-8").split(b"{}")
            out_bytes(before + listed + after)


if __name__ == "__main__":
    {"names": names, "report": report}[sys.argv[1]]()
