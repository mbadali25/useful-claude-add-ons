"""Reconciles .crew/verify.json against the checks that actually exist on disk.

Reports both directions of drift. Read-only. Started by `map-audit.sh`, which
picks the repo directory and the python; this file reads the map in the current
directory. Exit 0: the report was printed. Exit 4: the map names a command crew
cannot represent, and `map-audit.sh` turns that into its own exit 2.
"""
import glob
import json
import os
import re
import sys

MAP = ".crew/verify.json"
EXIT_UNREPRESENTABLE = 4

# A command is ONE LINE. The same rule verify-gate.sh and resolve-tools.sh
# enforce over the same map, refused in the same words: three readers of `run`
# that disagree about what a rule IS would let setup write a map the gate then
# refuses at the end of a turn. Here the symptom was a false report rather than
# a skipped check - the `.sh|.py|...` token scan below runs over the joined
# text, so half of a multi-line entry reads as a filename and is reported under
# "rules pointing at files that do not exist", sending the reader after a file
# nobody named. A report drawn from a map crew cannot represent is not a
# report, so this refuses to print one.
FRAMING = {"\n": "a newline", "\r": "a carriage return",
           "\x1d": "an ASCII group separator (0x1d)",
           "\x1e": "an ASCII record separator (0x1e)"}

# Where checks live on disk.
CHECK_PATTERNS = (
    "scripts/smoke.sh", "_verify/**/*", "qa/**/*",
    "e2e/**/*.spec.*", "e2e/**/*.test.*",
    "tests/**/*", "test/**/*", "spec/**/*",
    "**/*_test.py", "**/*Tests.cs", "**/*Test.php")

SCRIPT_TOKEN = re.compile(r'[\w./\-]+\.(?:sh|py|ps1|js|ts)\b')


def reject_unrepresentable(where, entries):
    if not isinstance(entries, list):
        return
    for i, command in enumerate(entries):
        if not isinstance(command, str):
            continue
        for char, name in FRAMING.items():
            if char in command:
                head = command.split(char, 1)[0].strip()[:60]
                print(f"PARSE_ERROR: .crew/verify.json {where}[{i}] contains "
                      f"{name}, so crew cannot represent it as one command. "
                      f"The entry begins: {head!r}. Split it into separate "
                      f"entries, or move it into a script and call that.",
                      file=sys.stderr)
                sys.exit(EXIT_UNREPRESENTABLE)


def commands_of(verify_map):
    """Every command the map runs, in map order. Refuses an unrepresentable one."""
    for i, rule in enumerate(verify_map.get("rules", []) or []):
        if isinstance(rule, dict):
            reject_unrepresentable(f"rules[{i}].run", rule.get("run"))
    reject_unrepresentable("always", verify_map.get("always"))
    reject_unrepresentable("default", verify_map.get("default"))

    commands = []
    for rule in verify_map.get("rules", []):
        commands += rule.get("run", [])
    commands += verify_map.get("always", []) + verify_map.get("default", [])
    return commands


def checks_on_disk():
    """Files that look like checks. One matched by two patterns is listed twice,
    which is the count the report has always printed."""
    return [path for pattern in CHECK_PATTERNS
            for path in glob.glob(pattern, recursive=True)
            if os.path.isfile(path) and "node_modules" not in path and ".git" not in path]


def is_referenced(path, blob):
    if path in blob or os.path.basename(path) in blob:
        return True
    # a rule may invoke the whole directory or a runner that globs it
    directory = os.path.dirname(path)
    while directory and directory != ".":
        if directory in blob:
            return True
        directory = os.path.dirname(directory)
    return False


def missing_scripts(commands):
    """(command, token) for each script a rule names that is not on disk."""
    missing = []
    for command in commands:
        for token in SCRIPT_TOKEN.findall(command):
            if not os.path.exists(token.lstrip("./")) and not os.path.exists(token):
                missing.append((command, token))
    return missing


def main():
    with open(MAP) as handle:  # pylint: disable=unspecified-encoding
        verify_map = json.load(handle)
    commands = commands_of(verify_map)
    blob = " ".join(commands)
    found = checks_on_disk()
    orphans = sorted({path for path in found if not is_referenced(path, blob)})
    missing = missing_scripts(commands)

    print("== checks on disk with no rule (they never run) ==")
    for path in orphans[:40]:
        print("  ", path)
    if len(orphans) > 40:
        print(f"   ... and {len(orphans)-40} more")
    if not orphans:
        print("   none")

    print()
    print("== rules pointing at files that do not exist ==")
    for command, token in missing:
        print(f"   {token}   (in: {command})")
    if not missing:
        print("   none")

    print()
    print(f"rules: {len(verify_map.get('rules', []))}   checks found: {len(found)}"
          f"   orphaned: {len(orphans)}")
    print()
    print("An orphaned check is the dangerous one: it looks like coverage and never runs.")
    print("Check before acting: a runner that globs a directory (pytest, playwright)")
    print("may cover files this cannot see - but a restrictive --grep or -k means it")
    print("does not, which is exactly the gap worth finding.")


if __name__ == "__main__":
    main()
