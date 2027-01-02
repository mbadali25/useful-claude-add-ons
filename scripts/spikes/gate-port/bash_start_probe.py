#!/usr/bin/env python3
"""Compare plain and port rule starts on one Bash."""

import argparse
import json
import os
from pathlib import Path
import platform
import re
from shlex import quote
import subprocess
import sys
import tempfile

PREFIXES = ("BASH_FUNC_", "__BASH_FUNC<")
DROP = {"BASH_ENV", "ENV", "SHELLOPTS", "BASHOPTS", "POSIXLY_CORRECT"}
CLEAR = 'for f in $(compgen -A function); do unset -f "$f"; done'
LISTS = r"""{{ {options} """ + CLEAR + r"""
printf 'probe-set %s\n' "$SHELLOPTS"; printf 'probe-begin\n'; shopt -s; printf 'probe-end\n'; }}
"""
FACTS = r"""printf '%s\n' "$BASH_VERSION" "${BASH_VERSINFO[5]}" "$OSTYPE" "${BASH_VERSINFO[0]}.${BASH_VERSINFO[1]}"
set -o
echo probe-shopt
shopt
"""
KNOWN = 'if declare -F probe_fn >/dev/null; then echo yes; else echo no; fi'
PORT_NOTE = "these options act on the starting shell itself, so the port's own answer is checked"


def path_arg(path):
    """Quote a file name for Bash."""
    return quote(path.as_posix())


def stripped(env):
    """Remove exported functions."""
    return {k: v for k, v in env.items() if not k.startswith(PREFIXES)}


def options(text):
    """Read the available options and their defaults."""
    entries = dict(re.findall(r"^([a-zA-Z0-9_-]+)[ \t]+(on|off)$", text, re.M))
    if not entries:
        raise ValueError("bash listed no options")
    return entries


def parse_lists(text):
    """Return enabled options, or refuse incomplete output."""
    lines = text.split("\n")
    sets = [line[10:] for line in lines if line.startswith("probe-set ")]
    if len(sets) != 1 or not sets[0] or lines.count("probe-begin") != 1 or lines.count("probe-end") != 1:
        return None
    begin, end = lines.index("probe-begin"), lines.index("probe-end")
    if not lines.index("probe-set " + sets[0]) < begin < end:
        return None
    shops = set()
    for line in lines[begin + 1:end]:
        match = re.fullmatch(r"(\w+)\s+on", line)
        if not match:
            return None
        shops.add(match[1])
    return set(sets[0].split(":")) - {"privileged"}, shops


def changes(base, target):
    """Set POSIX mode before the other differences."""
    old, new = base[0], target[0]
    parts = [f"set {'-' if x in new else '+'}o {x};" for x in sorted(old ^ new, key=lambda x: (x != "posix", x))]
    parts.extend(f"shopt -{'s' if x in target[1] else 'u'} {x};" for x in sorted(base[1] ^ target[1]))
    return " ".join(parts)


class Probe:
    """Run both forms in a temporary workspace."""

    def __init__(self, args, root):
        self.bash = Path(args.bash).absolute()
        self.work = root / "work"
        self.work.mkdir()
        self.env = {k: v for k, v in stripped(os.environ).items() if k not in DROP}
        self.env["PATH"] = str(self.bash.parent) + os.pathsep + self.env.get("PATH", "")
        self.verbose = args.v
        self.total = self.differ = 0
        version, machine, ostype, major_minor, listing = self.run("facts", FACTS, self.env, self.work).split("\n", 4)
        if args.expect_version and major_minor != args.expect_version:
            raise ValueError(f"expected {args.expect_version}, got {major_minor}")
        sets, shops = listing.split("probe-shopt\n")
        self.sets, self.shops = options(sets), options(shops)
        self.function = self.export()
        host = f"{platform.system()} {platform.machine()}"
        self.publish(f"{self.bash} {version} {machine} {ostype} {host} {self.function[0]}")

    def run(self, name, script, env, cwd, privileged=False):
        """Run a script with separate regular files for output and diagnostics."""
        path = self.work / (name + ".sh")
        path.write_bytes(script.encode("utf-8", "strict"))
        argv = [str(self.bash)] + (["-p"] if privileged else []) + [path.as_posix()]
        with (self.work / "out").open("w+b") as out, (self.work / "err").open("wb") as err:
            subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err, timeout=30,
                           check=name in ("facts", "export"))
            out.seek(0)
            return out.read().decode("utf-8", "strict")

    def export(self):
        """Ask this Bash how it exports probe_fn."""
        dump = "import json, os; print(json.dumps(dict(os.environ)))"
        script = f"probe_fn() {{ :; }}; export -f probe_fn\n{path_arg(Path(sys.executable))} -c {quote(dump)}\n"
        data = json.loads(self.run("export", script, self.env, self.work))
        if isinstance(data, dict):
            for key, value in data.items():
                if "probe_fn" in key.lower() and isinstance(value, str):
                    # Windows os.environ folds names to uppercase.
                    name = key.replace("PROBE_FN", "probe_fn") if os.name == "nt" else key
                    if name.startswith(PREFIXES) and self.run("check", KNOWN, {**self.env, name: value},
                                                              self.work) != "yes\n":
                        break
                    return name, value
        raise ValueError("Python's environment cannot carry the exported probe_fn name")

    def port(self, env, cwd):
        """Return the option line, or None for refusal."""
        clean = stripped(env)

        def start(where, caller, privileged, line=""):
            return parse_lists(self.run("lists", LISTS.format(options=line), caller, where, privileged))

        base = start(self.work, clean, True)
        target = start(cwd, env, False)
        if not base or not target or target[0] - self.sets.keys() or target[1] - self.shops.keys():
            return None
        line = changes(base, target)
        if line and start(self.work, clean, True, line) != target:
            return None
        return line

    def answer(self, command, env, cwd, plain=False):
        """Read only the files produced by this start."""
        rc, report = self.work / "rc", self.work / "report"
        for path in (rc, report):
            path.unlink(missing_ok=True)
        save = r"""printf '%s\n' "$?" > """ + path_arg(rc)
        if plain:
            script = f"""{CLEAR}
unset f
cd {path_arg(self.work)}
( ( eval {quote(command)} ); {save} ) </dev/null &
wait $!
"""
            self.run("plain", script, env, cwd)
        else:
            line = self.port(env, cwd)
            if line is None:
                return "REFUSED"
            script = f"set +p; trap '' INT QUIT; set --\n( {line} eval {quote(command)} )\n{save}\n"
            self.run("rule", script, stripped(env), self.work, True)
        result = rc.read_bytes() if rc.exists() else None
        content = report.read_bytes() if report.exists() else None
        if content:
            first, _, rest = content.partition(b"\n")
            content = b":".join(x for x in first.split(b":") if x != b"privileged") + b"\n" + rest
        return result, content

    def callers(self):
        """Yield caller environments and start folders."""
        yield "none", self.env, self.work
        init = self.work.parent / "init.sh"
        caller = dict(self.env, BASH_ENV=init.as_posix())
        for group, defaults in (("set", self.sets), ("shopt", self.shops)):
            for name, state in defaults.items():
                if group == "set" and name in {"privileged", "noexec", "onecmd", "errexit"}:
                    continue
                flag = ("-o" if state == "off" else "+o") if group == "set" else ("-s" if state == "off" else "-u")
                init.write_bytes(f"{group} {flag} {name}\n".encode("ascii", "strict"))
                yield f"BASH_ENV {group} {name}", caller, self.work
                if group == "set" and state == "off":
                    yield f"SHELLOPTS {name}", dict(self.env, SHELLOPTS=name), self.work
        init.write_bytes(b'if [ -n "${GIT_DIR-}" ]; then set -o pipefail; fi\n')
        yield "GIT_DIR", dict(caller, GIT_DIR="yes"), self.work
        yield "relative GIT_DIR", dict(caller, GIT_DIR="yes", BASH_ENV="./init.sh"), init.parent
        init.write_bytes(b"probe_fn() { :; }; set -o pipefail\n")
        yield "BASH_ENV function", caller, self.work
        name, value = self.function
        if name.startswith(PREFIXES):
            yield "exported function", {**self.env, name: value, "SHELLOPTS": "pipefail"}, self.work
        else:
            self.row("unknown name form", "known prefix", name)

    def row(self, label, expected, actual):
        """Count one comparison."""
        self.total += 1
        self.differ += expected != actual
        if self.verbose or expected != actual:
            print(f"{label} {expected!r} {'!=' if expected != actual else '=='} {actual!r}")

    @staticmethod
    def publish(line):
        """Include header and totals in the Actions summary."""
        print(line, flush=True)
        path = os.environ.get("GITHUB_STEP_SUMMARY")
        if path:
            with open(path, "a", encoding="utf-8", errors="strict", newline="\n") as summary:
                summary.write(line + "\n\n")

    def compare(self):
        """Compare each rule and check the port-only rows."""
        pipeline = "false | true"
        destination = path_arg(self.work / "report")
        report = f'{{ echo "$SHELLOPTS"; shopt -s; {KNOWN}; "$BASH" -c {quote(KNOWN)}; }} > {destination}'
        for label, env, cwd in self.callers():
            for rule, cmd in zip("ABC", (pipeline, '"$BASH" -c ' + quote(pipeline), report)):
                self.row(f"{label} {rule}", self.answer(cmd, env, cwd, True), self.answer(cmd, env, cwd))
        print(PORT_NOTE)
        init = self.work / "errexit.sh"
        init.write_bytes(b"set -e\n")
        for key, value in (("BASH_ENV", init.as_posix()), ("SHELLOPTS", "errexit")):
            env = {**self.env, key: value}
            self.row(key + " errexit A", (b"0\n", None), self.answer(pipeline, env, self.work))
            self.row(key + " errexit false; true", (b"1\n", None), self.answer("false; true", env, self.work))
        self.row("onecmd A", (b"0\n", None), self.answer(pipeline, dict(self.env, SHELLOPTS="onecmd"), self.work))
        self.row("noexec A", "REFUSED", self.answer(pipeline, dict(self.env, SHELLOPTS="noexec"), self.work))
        self.publish(f"{self.total} rows, {self.differ} differ")
        return int(bool(self.differ))


def main():
    """Run the requested Bash or report why the probe could not run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bash", required=True)
    parser.add_argument("--expect-version")
    parser.add_argument("-v", action="store_true")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as directory:
            return Probe(args, Path(directory).resolve()).compare()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"could not run probe: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
