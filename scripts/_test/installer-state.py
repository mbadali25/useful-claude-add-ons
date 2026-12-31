#!/usr/bin/env python3
"""Suite for scripts/installer_state.py (CLDDEV-336): the same listings, both installers.

Parity: the detection functions are cut out of the shipped install-prerequisites.{sh,ps1}
and run with `claude` replaced by a function that prints a made-up listing, and every
answer must equal the module's. The .sh is run with jq (where there is one) and with its
Python back end. INSTALL_SHELL_SELECTION=1 makes each use its own reading there.

Routing: the same functions, in a file laid out as in a clone, take the listings from the
module. What they then hold must equal their own reading. A copy of the module that adds
an entry to every listing proves the route is taken, and every way of not taking it must
leave the installer's own reading.

Decision: Install-Group and install_group install made-up groups against stand-ins for
`claude` and `git`. For every case in decisions() the messages, the counts and the claude
commands, in order, must be the same from the installer's own decision and the module's.

Sabotage: each defect in DEFECTS goes into a copy of the module and must turn a case red,
and each in ROUTE_DEFECTS and DECISION_DEFECTS must turn a routed one red.

No real `claude` is started, nothing is installed and no real config is read. A shell that
is missing is NOT RUN, which is not a pass.

Run: python3 scripts/_test/installer-state.py
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SH = os.path.join(SCRIPTS, "install-prerequisites.sh")
PS1 = os.path.join(SCRIPTS, "install-prerequisites.ps1")
MODULE = os.path.join(SCRIPTS, "installer_state.py")
WINDOWS = os.name == "nt"


def market(name, repo=None):
    return {"name": name, "repo": repo} if repo else {"name": name}


def plugin(ident, version="1.0.0", enabled=True):
    row = {"id": ident, "enabled": enabled}
    if version is not None:
        row["version"] = version
    return row


# Names only: 'plugin' is what both installers take from 'plugin:github:github'.
SERVERS = ("Checking MCP server health\u2026\n\nplaywright: npx -y @playwright/mcp - \u2713 Connected\n"
           "  aws.docs_1 : uvx aws --key=PRIVATE\nclaude.ai Mail: https://mail.example - ! Sign in\n"
           "plugin:github:github: https://api.example\nPlaywright: again\nno colon here\n")
CRLF = "Windows line ends"
# name -> (marketplaces, plugins, what `claude mcp list` prints)
CASES = {
    "nothing": ([], [], "No MCP servers configured.\n"),
    "by name and repo": ([market("official", "anthropics/claude-plugins-official"),
                          market("useful-claude-add-ons")],
                         [plugin("github@official", "2.0.0")], SERVERS),
    "two marketplaces, one bare name": ([market("a", "o/a"), market("b", "o/b")],
                                        [plugin("github@a", "1.0.0", False),
                                         plugin("github@b", "2.0.0", True),
                                         plugin("github@b", "3.0.0", False)], "a: b\n"),
    "none enabled": ([], [plugin("github@a", "1.0.0", False), plugin("github@b", "2.0.0", False)],
                     ""),
    "last enabled wins": ([], [plugin("github@a", "1.0.0"), plugin("github@b", "2.0.0")], ""),
    "no version, no marketplace": ([], [plugin("github", None), plugin("crew@a", None, False)], ""),
    "capitals": ([market("Official", "Owner/Repo")], [plugin("GitHub@Official")], "PLAYWRIGHT: x\n"),
    "a non-English name": ([market("m\u00f6rket", "\u00f6/m\u00f6rket")],
                           [plugin("caf\u00e9@m\u00f6rket", "1.0-\u00e4")],
                           "caf\u00e9: x\nb: caf\u00e9\n"),
    CRLF: ([market("a", "o/a"), market("b")],
           [plugin("github@a"), plugin("crew@b", "2.0.0", False)], SERVERS),
}
FEW = [list(CASES).index(name) for name in
       ("by name and repo", "two marketplaces, one bare name", "a non-English name")]
MARKETS = ("official", "Official", "useful-claude-add-ons", "anthropics/claude-plugins-official",
           "someone/useful-claude-add-ons", "owner/repo", "a", "o/b", "missing", "x/missing")
NAMES = ("github", "GitHub", "crew", "missing")
WANTED = ("", "a", "b", "official", "Official")
MCP_NAMES = ("playwright", "Playwright", "aws.docs_1", "plugin", "claude.ai", "no", "a", "b")

# (what breaks, text in installer_state.py, its replacement)
DEFECTS = [
    ("the .sh ignores case", "return left == right if sh else",
     "return left.lower() == right.lower() if sh else"),
    ("the .ps1 keeps case", "else left.lower() == right.lower()", "else left == right"),
    ("repo not matched", "or (repo and self._same(repo, ident))", ""),
    ("repo half not matched", 'or ("/" in ident and self._same(name, tail))', ""),
    ("the .sh takes the last version", "return copies[0][1]", "return copies[-1][1]"),
    ("the .ps1 ignores enabled", "[copy for copy in copies if copy[2]] or copies", "copies"),
    ("any marketplace counts", "return any(not marketplace or self._same(copy[3], marketplace)",
     "return any(True or self._same(copy[3], marketplace)"),
    ("unknown marketplace dropped", 'market or "unknown"', "market"),
    ("the .ps1 repeats a marketplace", "unique.setdefault(market.lower(), market)",
     "unique[str(len(unique))] = market"),
    ("all copies must be enabled", "return any(copy[2] for copy", "return all(copy[2] for copy"),
    ("missing version is empty everywhere", '("unknown" if self.sh else "")', '""'),
]
# The same, run through the installers.
ROUTE_DEFECTS = [
    ("the repo is lost", '("marketplace", name, repo)', '("marketplace", name, "")'),
    ("every plugin is enabled", '"1" if enabled else "0"', '"1"'),
    ("a server needs no colon", "{space}*:", "{space}*"),
    ("the text is not read as UTF-8", 'decode("utf-8-sig")', 'decode("latin-1")'),
    ("the .sh gets one plugin", "for copy in self.plugins]", "for copy in self.plugins[:1]]"),
    ("the .ps1 gets the last copy", "chosen = self._chosen(copies)", "chosen = copies[-1]"),
    ("the .ps1 gets one marketplace", "*self._unique(copies)", "*self._unique(copies)[:1]"),
]
# The CLI prints [] for none, so empty text is a failed read.
UNREADABLE = ("", " \n", "{", '{"name": "a"}', "[1]")
UNREADABLE_MARKETPLACES = ('[{"name": 3}]', '[{"name": "a\\tb"}]', "[{}]")
UNREADABLE_PLUGINS = ('[{"id": 3}]', '[{"id": "a\\tb"}]', '[{"id": "a", "version": 3}]',
                      '[{"id": "@a"}]', '[{"id": "a", "version": "\\u0001"}]',
                      '[{"id": "a", "enabled": "yes"}]')
# Listings each installer reads in its own way, as the module refuses them.
DOUBTFUL = ([(text, "[]", "a: b\n") for text in UNREADABLE + UNREADABLE_MARKETPLACES]
            + [("[]", text, "a: b\n") for text in UNREADABLE + UNREADABLE_PLUGINS]
            + [("[]", '[{"id": "a", "version": "-"}]', " \n")])

SH_FUNCTIONS = ("have", "json_query", "claude_available", "load_marketplaces",
                "marketplace_installed", "load_plugins", "plugin_version",
                "plugin_installed_from", "plugin_marketplaces", "plugin_enabled",
                "load_mcp_servers", "mcp_server_registered")
SH_CORE = re.compile(r"^# --- Shared Python core.*?(?=^# --- )", re.M | re.S)
PS1_FUNCTIONS = ("Test-ClaudeAvailable", "Find-SharedCore", "Invoke-SharedListing",
                 "Get-ClaudeMarketplaces", "Test-MarketplaceInstalled", "Get-ClaudePlugins",
                 "Get-ClaudeMcpServers", "Test-McpServerRegistered")

# The .ps1 asks "installed from that marketplace" inline in Install-ClaudePlugin.
PS1_INLINE = "(@($existing.Marketplaces) -notcontains $wantMkt)"

# "raw" lines show what the installer then holds. They are compared between its own
# reading and the routed one, not with the module.
PS1_DRIVER = r"""
$ErrorActionPreference = 'Stop'
function Write-Warn2 { param($Message) $script:answers.Add("raw WARN $Message") }
function claude {
    if ($args -contains 'marketplace') { $script:case.marketplaces }
    elseif ($args -contains 'mcp') { $script:case.servers -split "`n" }
    else { $script:case.plugins }
}
$data = ConvertFrom-Json ([IO.File]::ReadAllText($env:STATE_CASES))
$results = @{}
foreach ($case in $data.cases) {
    $script:case = $case
    $script:MarketplaceCache = $null; $script:PluginCache = $null; $script:McpCache = $null
    $script:answers = [Collections.Generic.List[string]]::new()
    $global:LASTEXITCODE = 42
    foreach ($id in $data.markets) { $answers.Add("market $id $([int](Test-MarketplaceInstalled $id))") }
    $map = Get-ClaudePlugins
    foreach ($name in $data.names) {
        $found = $map[$name]
        if (-not $found) { $answers.Add("plugin $name -") } else {
            $answers.Add("plugin $name $($found.Version)|$((@($found.Marketplaces) | Where-Object { $_ }) -join ', ')|$([int][bool]$found.Enabled)")
        }
        foreach ($wanted in $data.wanted) {
            $from = $found -and (-not $wanted -or @($found.Marketplaces) -contains $wanted)
            $answers.Add("from $name $wanted $([int][bool]$from)")
        }
    }
    foreach ($name in $data.servers) { $answers.Add("server $name $([int](Test-McpServerRegistered $name))") }
    foreach ($m in (Get-ClaudeMarketplaces)) { $answers.Add("raw market $($m.name)|$($m.repo)") }
    foreach ($key in (@($map.Keys) | Sort-Object)) {
        $p = $map[$key]
        $answers.Add("raw plugin $key|$($p.Id)|$($p.Version)|$($null -eq $p.Version)|$([int][bool]$p.Enabled)|$(@($p.Marketplaces).Count)|$($p.Marketplaces -join ',')")
    }
    $answers.Add("raw servers $((Get-ClaudeMcpServers) -join ',')")
    $answers.Add("raw exit $LASTEXITCODE")
    $results[$case.number] = $answers.ToArray()
}
[IO.File]::WriteAllText($env:STATE_OUT, (ConvertTo-Json $results -Depth 4))
"""

# How the .sh's shell sees Python: it works, it is too old, or there is none.
SH_PYTHONS = {
    "good": "python3() {{ {real} \"$@\"; }}",
    "old": "python3() {{ case \"$*\" in *version_info*) return 1 ;; esac; {real} \"$@\"; }}\n"
           "python() {{ return 1; }}\npy() {{ return 1; }}",
    "none": "have() {{ case \"$1\" in python3|python|py) return 1 ;; esac; "
            "command -v \"$1\" >/dev/null 2>&1; }}",
}


def listings(case):
    markets, plugins, servers = CASES[case]
    if case == CRLF:
        return tuple(text.replace("\n", "\r\n") for text in
                     (json.dumps(markets, indent=1), json.dumps(plugins, indent=1), servers))
    return (json.dumps(markets, ensure_ascii=False), json.dumps(plugins, ensure_ascii=False),
            servers)


def everything(few=False):
    """number -> listings: the cases, then the doubtful ones. A few of them are enough
    where the question is only whose reading is in use."""
    texts = dict(enumerate([listings(case) for case in CASES] + DOUBTFUL))
    return {number: texts[number] for number in (FEW if few else texts)}


def load(text):
    names = {"__name__": "installer_state"}
    exec(compile(text, MODULE, "exec"), names)  # pylint: disable=exec-used
    return names


def module_answers(text, style, case):
    names = load(text)
    markets, plugins, servers = listings(case)
    state = names["State"](style, markets, plugins)
    answers = [f"market {ident} {int(bool(state.marketplace_installed(ident)))}" for ident in MARKETS]
    for name in NAMES:
        version = state.plugin_version(name)
        answers.append(f"plugin {name} -" if version is None else
                       f"plugin {name} {version}|{state.plugin_marketplaces(name)}|"
                       f"{int(state.plugin_enabled(name))}")
        answers += [f"from {name} {wanted} {int(state.installed_from(name, wanted))}"
                    for wanted in WANTED]
    fold = str.lower if style == "ps1" else str
    found = [fold(name) for name in names["mcp_servers"](style, servers)] if servers else []
    return answers + [f"server {name} {int(fold(name) in found)}" for name in MCP_NAMES]


def module_lines(lines):
    """An installer's answers without what only the installer itself can say."""
    return [line for line in lines if re.match("(market|plugin|from|server) ", line)]


def write(path, text, encoding="utf-8"):
    with open(path, "w", encoding=encoding, newline="\n") as handle:
        handle.write(text)


def clone(tmp, name, module_text, marketplace=True):
    """A directory laid out as in a clone; the runner puts its installer there."""
    base = os.path.join(tmp, name)
    os.makedirs(os.path.join(base, "scripts"))
    if module_text is not None:
        write(os.path.join(base, "scripts", "installer_state.py"), module_text)
    if marketplace:
        os.makedirs(os.path.join(base, ".claude-plugin"))
        write(os.path.join(base, ".claude-plugin", "marketplace.json"), "{}")
    return os.path.join(base, "scripts")


def shipped(path, names, head):
    """An installer's text, and the named functions as it has them."""
    with open(path, encoding="utf-8-sig") as handle:
        text = handle.read()
    found = []
    for name in names:
        start = head.format(name=re.escape(name))
        match = (re.search(rf"^{start} *\{{[^\n]*\}}$", text, re.M)
                 or re.search(rf"^{start} *\{{.*?^\}}$", text, re.M | re.S))
        if not match:
            raise RuntimeError(f"{name} was not found in {os.path.basename(path)}")
        found.append(match.group(0))
    return text, "\n".join(found)


def environment(routed, **extra):
    env = dict(os.environ, **extra)
    env.pop("INSTALL_SHELL_SELECTION", None)
    if not routed:
        env["INSTALL_SHELL_SELECTION"] = "1"
    return env


def quoted(words):
    return " ".join("'" + word + "'" for word in words)


def sh_answers(bash, backend, here, routed=False, python="good", piped=False,
               name="install-prerequisites.sh", few=False):
    """Every listing through the .sh's own functions, in one bash process."""
    text, code = shipped(SH, SH_FUNCTIONS, r"{name}\(\)")
    core = SH_CORE.search(text)
    if not core:
        raise RuntimeError("the shared core section was not found in the .sh")
    real = shlex.quote(sys.executable.replace("\\", "/"))
    script = [
        "set -uo pipefail", 'SCRIPT_FILE=""',
        '[ -n "${FUNCNAME[*]-}" ] || SCRIPT_FILE="${BASH_SOURCE[0]:-}"',
        code, core.group(0), SH_PYTHONS[python].format(real=real),
        'have() { [ "$1" != jq ] && command -v "$1" >/dev/null 2>&1; }' if backend == "python" else "",
        "claude() { case \"$*\" in *marketplace*) printf '%s' \"$MARKETS\" ;; "
        "*mcp*) printf '%s' \"$SERVERS\" ;; *) printf '%s' \"$PLUGINS\" ;; esac; }",
        "ask() {", "load_marketplaces", "load_plugins", "load_mcp_servers",
        f"for id in {quoted(MARKETS)}; do marketplace_installed \"$id\" && v=1 || v=0; "
        'echo "market $id $v"; done',
        f"for n in {quoted(NAMES)}; do",
        '  if ver="$(plugin_version "$n")"; then plugin_enabled "$n" && e=1 || e=0',
        '    echo "plugin $n $ver|$(plugin_marketplaces "$n")|$e"',
        '  else echo "plugin $n -"; fi',
        f"  for w in {quoted(WANTED)}; do plugin_installed_from \"$n\" \"$w\" && v=1 || v=0; "
        'echo "from $n $w $v"; done',
        "done",
        f"for n in {quoted(MCP_NAMES)}; do mcp_server_registered \"$n\" && v=1 || v=0; "
        'echo "server $n $v"; done',
        "printf 'raw [%s]\\n' \"$MARKETPLACES_CACHE\" \"$PLUGINS_CACHE\" \"$MCP_CACHE\"",
        "}"]
    for number, (markets, plugins, servers) in everything(few).items():
        script += [f"MARKETS={shlex.quote(markets)}", f"PLUGINS={shlex.quote(plugins)}",
                   f"SERVERS={shlex.quote(servers)}", f"echo '== {number}'; ask"]
    path = os.path.join(here, name)
    write(path, "\n".join(script) + "\n")
    with open(path if piped else os.devnull, "rb") as feed:
        done = subprocess.run([bash, "-s"] if piped else [bash, path], stdin=feed, cwd=here,
                              capture_output=True, timeout=600, check=False,
                              env=environment(routed))
    if done.returncode or done.stderr:
        raise RuntimeError(f"the .sh: exit {done.returncode}: {done.stderr.decode(errors='replace')}")
    parts = re.split(r"^== (\d+)\n", done.stdout.decode(errors="replace"), flags=re.M)[1:]
    return {int(number): lines.split("\n")[:-1] for number, lines in zip(parts[::2], parts[1::2])}


def ps1_answers(shell, here, routed=False, python="good", piped=False,
                name="install-prerequisites.ps1", few=False):
    """Every listing through the .ps1's own functions, in one PowerShell process."""
    text, code = shipped(PS1, PS1_FUNCTIONS, "function {name}")
    if PS1_INLINE not in text:
        raise RuntimeError("Install-ClaudePlugin's marketplace test changed: update PS1_DRIVER")
    path, wanted, got = (os.path.join(here, file) for file in (name, "in.json", "out.json"))
    write(path, code + PS1_DRIVER, "utf-8-sig")
    cases = [dict(zip(("marketplaces", "plugins", "servers"), texts), number=str(number))
             for number, texts in everything(few).items()]
    write(wanted, json.dumps({"cases": cases, "markets": MARKETS, "names": NAMES,
                              "wanted": WANTED, "servers": MCP_NAMES}))
    paths = os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"]
    if python != "good":
        paths = os.path.join(here, python)
        os.makedirs(paths, exist_ok=True)
        for file in ("python3", "python", "py") if python == "old" else ():
            stub = os.path.join(paths, file + (".cmd" if WINDOWS else ""))
            write(stub, "@exit /b 1\n" if WINDOWS else "#!/bin/sh\nexit 1\n")
            os.chmod(stub, 0o755)
    argv = [shell, "-NoProfile", "-NonInteractive"]
    argv += ["-ExecutionPolicy", "Bypass"] if WINDOWS else []
    argv += (["-Command", f"Invoke-Expression ([IO.File]::ReadAllText('{path}'))"] if piped
             else ["-File", path])
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, cwd=here, capture_output=True,
                          timeout=600, check=False,
                          env=environment(routed, PATH=paths, STATE_CASES=wanted, STATE_OUT=got))
    if done.returncode or done.stdout or not os.path.exists(got):
        raise RuntimeError(f"the .ps1 driver failed (exit {done.returncode}): "
                           f"{(done.stdout + done.stderr).decode(errors='replace')}")
    with open(got, encoding="utf-8-sig") as handle:
        results = json.load(handle)
    os.remove(got)
    return {int(number): lines for number, lines in results.items()}


def shells():
    """label -> (style, a function of a scripts directory giving every listing's answers);
    what is missing; and label -> a function giving what its installs print."""
    found, missing, deciders = {}, [], {}
    if WINDOWS:
        bash = next((path for path in (r"C:\Program Files\Git\bin\bash.exe",
                                       r"C:\Program Files\Git\usr\bin\bash.exe")
                     if os.path.exists(path)), None)
    else:
        bash = shutil.which("bash")
    if bash:
        found[".sh, python back end"] = (
            "sh", lambda here, **how: sh_answers(bash, "python", here, **how))
        deciders[".sh, python back end"] = lambda *how: sh_decisions(bash, "python", *how)
        probe = subprocess.run([bash, "-c", "command -v jq"], capture_output=True, check=False)
        if probe.returncode == 0:
            found[".sh, jq"] = ("sh", lambda here, **how: sh_answers(bash, "jq", here, **how))
            deciders[".sh, jq"] = lambda *how: sh_decisions(bash, "jq", *how)
        else:
            missing.append(".sh, jq")
    else:
        missing.append(".sh")
    pwsh = shutil.which("pwsh") or next(
        (path for path in ("/snap/bin/pwsh", r"C:\Program Files\PowerShell\7\pwsh.exe")
         if os.path.exists(path)), None)
    for label, shell in (("pwsh", pwsh),
                         ("powershell 5.1", shutil.which("powershell") if WINDOWS else None)):
        if shell:
            found[label] = ("ps1", lambda here, shell=shell, **how: ps1_answers(shell, here, **how))
            deciders[label] = lambda *how, shell=shell: ps1_decisions(shell, *how)
        elif label == "pwsh" or WINDOWS:
            missing.append(label)
    return found, missing, deciders


# A module that adds an entry to every listing, to show whose reading is in use.
ROWS = "rows = records(style, listing, text, args[2:])\n"
MARK = "ROUTED"
LIE = ROWS + f"""        rows.append({{"marketplaces": ("marketplace", "{MARK}", ""),
                     "plugins": ("plugin", "{MARK}", "1", "1", "x"),
                     "mcp": ("server", "{MARK}")}}[listing])
"""


def changed(text, old, new):
    if text.count(old) != 1:
        raise RuntimeError(f"the module's text is there {text.count(old)} times: {old!r}")
    return text.replace(old, new)


def with_record(source, *fields):
    """The module with one more record, of a shape no listing has."""
    return changed(source, ROWS, ROWS + f"        rows.append({fields!r})\n")


def difference(want, got):
    return [(number, pair) for number, lines in want.items()
            for pair in zip(lines, got.get(number, ["missing"])) if pair[0] != pair[1]][:6] or got


def check_routing(tmp, source, label, style, answers, own, check):
    """Routed equals its own reading; every way out of the route leaves that reading."""
    got = answers(clone(tmp, "good", source), routed=True)
    check(f"{label}: routed", got == own, difference(own, got))
    lies = changed(source, ROWS, LIE)
    got = answers(clone(tmp, "lies", lies), routed=True, few=True)
    for number in FEW:
        seen = sum(MARK in line for line in got[number])
        check(f"{label}: the module is asked for all three listings: {number}",
              seen == 3, got[number])
    # what -> (the module, how the installer is started)
    ways = {
        "INSTALL_SHELL_SELECTION=1": (lies, {"routed": False}),
        "no Python that is new enough": (lies, {"python": "old"}),
        "piped to the shell": (lies, {"piped": True}),
        "the installer under another name": (lies, {"name": "renamed." + style}),
        "no module beside it": (None, {}),
        "not a clone of this repository": (lies, {"marketplace": False}),
        "no last line": (changed(lies, '"end\\n"', '""'), {}),
        "a failure after the output": (changed(lies, "return 0\n", "return 3\n"), {}),
        "the module raises": ("raise SystemError\n", {}),
        "an unknown record": (with_record(source, "other", "x"), {}),
        "a record with a field missing": (with_record(source, "plugin", "x"), {}),
        "a record with an empty name": (with_record(source, "marketplace", "", "x"), {}),
    }
    if "python back end" not in label:   # that back end needs a Python itself
        ways["no Python"] = (lies, {"python": "none"})
    few = {number: own[number] for number in FEW}
    with ThreadPoolExecutor(4) as pool:
        jobs = {}
        for number, (what, (text, how)) in enumerate(ways.items()):
            here = clone(tmp, f"way{number}", text, how.pop("marketplace", True))
            jobs[what] = pool.submit(answers, here, **{"routed": True, "few": True, **how})
        for what, job in jobs.items():
            got = job.result()
            check(f"{label}: not routed: {what}", got == few, difference(few, got))


def check_command_line(tmp, source, check):
    """What a case cannot send, and what must never be repeated."""
    path = os.path.join(clone(tmp, "command", source), "installer_state.py")

    def ask(text, *args):
        done = subprocess.run([sys.executable, "-I", path, *args], input=text,
                              capture_output=True, timeout=60, check=False)
        return done.returncode, done.stdout, done.stderr

    got = ask(b'\xef\xbb\xbf[{"name": "caf\xc3\xa9"}]', "ps1", "marketplaces")
    check("command line: a byte order mark, UTF-8 and plain line feeds",
          got == (0, b"marketplace\tcaf\xc3\xa9\t\nend\n", b""), got)
    got = ask(SERVERS.encode(), "sh", "mcp")
    check("command line: server names only", got[0] == 0 and b"PRIVATE" not in got[1] + got[2], got)
    for args, text in ((("sh", "mcp"), b"a: PRIVATE \xff\n"), (("sh", "mcp"), b"  \n"),
                       (("sh", "plugins"), b"PRIVATE"),
                       (("ps1", "plugins"), b'[{"id": "PRIVATE@a", "version": "-"}]')):
        got = ask(text, *args)
        check(f"command line: refused: {args} {text!r}",
              got[:2] == (1, b"") and b"PRIVATE" not in got[2], got)
    for args in ((), ("sh",), ("zsh", "mcp"), ("sh", "skills"), ("sh", "mcp", "x"),
                 ("sh", "plan"), ("sh", "plan", "c", "1", "1", "2"), ("ps1", "after", "c")):
        got = ask(b"[]", *args)
        check(f"command line: usage: {args}", got[:2] == (2, b""), got)


# --- the install decision -----------------------------------------------------
OLD, NEW = "1111111aaaa", "2222222bbbb"
A = plugin("a@m")
DEFAULTS = {
    "specs": ["a@m"], "held": [A], "old": OLD, "head": NEW,
    "diff": 1,                    # what `git diff --quiet` exits with: 1 is "changed"
    "known": 0,                   # what `git cat-file -e` exits with
    "after": None,                # the listing once `claude plugin update` ran, if it moved
    "enabled": None,              # the listing once `claude plugin enable` ran
    "refreshed": False,           # the update records the new commit
    "later": None,                # what the update leaves in installed_plugins.json instead
    "update": 0, "install": 0, "uninstall": 0, "force": False, "off": False,
    "pwsh": True, "windows": True, "source": "./skills/a", "recorded": True, "files": {}}


def decisions():
    """name -> what differs from DEFAULTS."""
    cases = {
        "not installed": {"held": []},
        "the install fails": {"held": [], "install": 1},
        "not installed, no marketplace named": {"held": [], "specs": ["a"]},
        "not in the catalogue": {"held": [], "specs": ["zz@m"]},
        "updates off": {"off": True},
        "updates off, disabled": {"off": True, "held": [plugin("a@m", "1.0.0", False)], "enabled": [A]},
        "updates off, no version": {"off": True, "held": [plugin("a@m", None)]},
        "from another marketplace": {"held": [plugin("a@x"), plugin("a@y")]},
        "from another marketplace, updates off": {"held": [plugin("a@x")], "off": True},
        "from both marketplaces": {"held": [plugin("a@x"), A], "old": NEW},
        "the marketplace in capitals": {"held": [plugin("a@M")], "old": NEW},
        "the name in capitals": {"held": [plugin("A@m")], "old": NEW},
        "no marketplace named": {"specs": ["a"], "old": NEW},
        "no marketplace recorded": {"held": [plugin("a")]},
        "one commit": {"old": NEW},
        "one commit in capitals": {"old": NEW.upper()},
        "one commit, disabled": {"old": NEW, "held": [plugin("a@m", "1.0.0", False)], "enabled": [A]},
        "enabling does not work": {"old": NEW, "held": [plugin("a@m", "1.0.0", False)]},
        "the marketplace has no commit": {"head": ""},
        "no commit recorded": {"old": ""},
        "no commit recorded, version moved": {"old": "", "after": [plugin("a@m", "2.0.0")]},
        "its files are the same": {"diff": 0},
        "a commit git does not have": {"known": 1, "force": True},
        "a source that is no path": {"source": {"url": "https://x.example"}, "force": True},
        "no source": {"source": None, "force": True},
        "the marketplace in its usual place": {"recorded": False, "old": NEW},
        "the uninstall fails": {"force": True, "uninstall": 1},
        "the reinstall fails": {"force": True, "install": 1},
        "a non-English name": {"specs": ["caf\u00e9@m"], "held": [plugin("caf\u00e9@m")], "old": NEW},
        "a group, all current": {"specs": ["a@m", "b@m", "c@m"], "old": NEW,
                                 "held": [A, plugin("b@m"), plugin("c@m", "3.0.0")]},
        "a group, one name twice": {"specs": ["a@x", "a@m", "b@m"], "held": []},
        "a group, one updated": {"specs": ["a@m", "b@m"], "held": [A, plugin("b@m")],
                                 "after": [plugin("a@m", "2.0.0"), plugin("b@m")]},
        "a group, one refreshed": {"specs": ["a@m", "b@m"], "held": [A, plugin("b@m")],
                                   "refreshed": True},
        "a group, none refreshed": {"specs": ["a@m", "b@m"], "held": [A, plugin("b@m")]},
        "the version only changes its capitals": {"held": [plugin("a@m", "1.0.0-RC")],
                                                  "after": [plugin("a@m", "1.0.0-rc")]},
        "the version goes": {"after": [plugin("a@m", None)]},
        "there never was a version": {"held": [plugin("a@m", None)], "refreshed": True},
        "the plugin goes": {"after": []},
    }
    for what, content in (("cut off", "{"), ("a list", "[]"), ("without the plugin", "{}")):
        for force in (False, True):
            cases[f"after the update the installed file is {what}, force {force}"] = {
                "refreshed": True, "later": content, "force": force}
    for diff in (1, 128):
        for bits in range(16):
            moved, refreshed, force, fails = (bool(bits & bit) for bit in (1, 2, 4, 8))
            cases[f"diff {diff}, version moved {moved}, commit moved {refreshed}, force {force}, "
                  f"update fails {fails}"] = {
                      "diff": diff, "refreshed": refreshed, "force": force, "update": int(fails),
                      "after": [plugin("a@m", "2.0.0")] if moved else None}
    pair = ["pwsh-lsp@m", "powershell-lsp@m"]
    for bits in range(4):
        pwsh, windows = bool(bits & 1), bool(bits & 2)
        for held in ([], pair[:1], pair[1:]):
            cases[f"PowerShell servers: pwsh {pwsh}, Windows {windows}, has {held}"] = {
                "specs": pair, "held": [plugin(ident) for ident in held], "old": NEW,
                "pwsh": pwsh, "windows": windows}
    cases["PowerShell servers, the other order"] = {
        "specs": pair[::-1], "held": [], "pwsh": False}
    for file in ("installed", "known", "catalogue"):
        for what, content in (("missing", None), ("cut off", "{"), ("a list", "[]")):
            cases[f"{file} file: {what}"] = {"files": {file: content}, "force": True}
    cases["installed file: another shape"] = {
        "files": {"installed": '{"plugins": {"a@m": {"gitCommitSha": 5}}}'}}
    cases["catalogue file: another shape"] = {"files": {"catalogue": '{"plugins": [{"name": 5}]}'}}
    return {name: dict(DEFAULTS, **case) for name, case in cases.items()}


# Every message of the pair must come up somewhere, or the table proves little.
MESSAGES = ("already installed (", "already current (", "Installing 'a@m' alongside", "updated 1.0.0",
            "refreshed (version", "reinstalled to pick up", "still declares version", "failed - keeping",
            "could not uninstall", "was uninstalled but", "is enabled (", "may be installed but",
            "powershell-lsp is already", "is not on PATH, and", "exists on Windows only",
            "is on PATH, so pwsh-lsp", "pwsh-lsp is already", "installed plugin 'a@m'")

# (what breaks, text in installer_state.py, its replacement, a case that shows it)
DECISION_DEFECTS = [
    ("another marketplace counts as installed", 'return ("alongside",', 'return ("off",) or (',
     "from another marketplace"),
    ("updates are never off", "if not self.updates:", "if False:", "updates off"),
    ("an equal commit still updates", 'return ("current",)', 'return ("update",)', "one commit"),
    ("a moved marketplace is current", "if self._same(head, commit):", "if True:",
     "diff 1, version moved False, commit moved False, force False, update fails False"),
    ("no commit recorded is current", "if not (head and commit):\n            return (\"update\",)",
     "if not (head and commit):\n            return (\"current\",)", "no commit recorded"),
    ("the files are not compared", 'return ("compare", commit, source) if source else ("update",)',
     'return ("update",)', "its files are the same"),
    ("pwsh is not asked for", 'return "" if self.pwsh else "no-pwsh"', 'return ""',
     "PowerShell servers: pwsh False, Windows False, has []"),
    ("Windows is not asked for", "if not self.windows:", "if False:",
     "PowerShell servers: pwsh False, Windows False, has []"),
    ("PowerShell 7 does not win", "if self.pwsh:", "if False:",
     "PowerShell servers, both"),
    ("the installed pwsh-lsp is not seen", 'return "pwsh-installed" if self._held("pwsh-lsp") else ""',
     'return ""', "PowerShell servers: pwsh False, Windows True, has ['pwsh-lsp@m']"),
    ("the installed powershell-lsp is not seen", 'if self._held("powershell-lsp"):', "if False:",
     "PowerShell servers: pwsh True, Windows True, has ['powershell-lsp@m']"),
    ("a moved version is not seen", "if not self._same(before, after):", "if False:",
     "diff 1, version moved True, commit moved False, force False, update fails False"),
    ("the new commit is not seen", "if self._same(self.commit(spec), head):", "if False:",
     "diff 1, version moved False, commit moved True, force True, update fails False"),
    ("every refresh is forced", 'return "reinstall" if force else "stale"', 'return "reinstall"',
     "diff 1, version moved False, commit moved False, force False, update fails False"),
    ("no refresh is forced", 'return "reinstall" if force else "stale"', 'return "stale"',
     "diff 1, version moved False, commit moved False, force True, update fails False"),
    ("unknown files count as changed", "if not changed:", "if False:",
     "diff 128, version moved False, commit moved False, force True, update fails False"),
]

SLICE = re.compile(r"^# --- Shared Python core.*?(?=^# --- Install catalog and menu)", re.M | re.S)

SH_DECISION = r"""
exec 3>&1
have() { case "$1" in jq) [ "$BACKEND" = jq ] || return 1 ;; pwsh) [ "$PWSH" = 1 ]; return ;; esac
  command -v "$1" >/dev/null 2>&1; }
ok() { echo "OK $1" >&3; }
warn() { echo "WARN $1" >&3; }
skip() { echo "SKIP $1" >&3; COUNT_SKIPPED=$((COUNT_SKIPPED+1)); }
is_windows_shell() { [ "$WINDOWS" = 1 ]; }
add_marketplace() { :; }
run_step() { shift; "$@"; echo "exit $?" >&3; }
group_count() { echo "${#SPECS[@]}"; }
group_state() { echo 1; }
group_spec() { printf '%s|source|%s' "${SPECS[$2]}" "${SPECS[$2]#*@}"; }
claude() {
  [ "$*" = "plugin list --json" ] && { printf '%s' "$PLUGINS"; return 0; }
  echo "claude $*" >&3
  case "$*" in
    "plugin update "*)
      [ "$UPDATE" = 0 ] || return 1
      [ -z "$AFTER" ] || PLUGINS="$AFTER"
      [ -z "$REFRESHED" ] || cp "$REFRESHED" "$CLAUDE_CONFIG_DIR/plugins/installed_plugins.json" ;;
    "plugin enable "*) [ -z "$ENABLED" ] || PLUGINS="$ENABLED" ;;
    "plugin uninstall "*) return "$UNINSTALL" ;;
    "plugin install "*) return "$INSTALL" ;;
  esac
  return 0
}
git() {
  case "$*" in
    *rev-parse*) [ -n "$HEAD" ] && echo "$HEAD" ;;
    *cat-file*) return "$KNOWN" ;;
    *diff*) shift 3; echo "git diff $*" >&3; return "$DIFF" ;;
  esac
}
shared_core installer_state.py || true
decide() {
  load_plugins
  install_group X
  echo "counts $COUNT_INSTALLED $COUNT_UPDATED $COUNT_SKIPPED"
}
"""

PS1_DECISION = r"""
$ErrorActionPreference = 'Stop'
$InstallScope = 'user'
function Say { param($Line) $script:said.Add($Line) }
function Write-Step { param($Message) }
function Write-Ok { param($Message) Say "OK $Message" }
function Write-Warn2 { param($Message) Say "WARN $Message" }
function Write-Skip { param($Message) Say "SKIP $Message"; $script:Summary.Skipped++ }
function Add-ClaudeMarketplace { param($Source, $Name) }
function Test-IsWindowsHost { $script:case.windows }
function pwsh { }
function Get-Command {
    if ($args[0] -eq 'pwsh' -and -not $script:case.pwsh) { return }
    Microsoft.PowerShell.Core\Get-Command @args
}
function claude {
    $line = $args -join ' '
    $global:LASTEXITCODE = 0
    if ($line -eq 'plugin list --json') { return $script:plugins }
    Say "claude $line"
    if ($line -like 'plugin update *') {
        if ($script:case.update) { $global:LASTEXITCODE = 1; return }
        if ($script:case.after) { $script:plugins = $script:case.after }
        if ($script:case.refreshed) {
            Copy-Item $script:case.refreshed (Join-Path $env:CLAUDE_CONFIG_DIR 'plugins/installed_plugins.json')
        }
    } elseif ($line -like 'plugin enable *') {
        if ($script:case.enabled) { $script:plugins = $script:case.enabled }
    } elseif ($line -like 'plugin uninstall *') { $global:LASTEXITCODE = $script:case.uninstall }
    elseif ($line -like 'plugin install *') { $global:LASTEXITCODE = $script:case.install }
}
function git {
    $line = $args -join ' '
    $global:LASTEXITCODE = 0
    if ($line -like '*rev-parse*') {
        if ($script:case.head) { $script:case.head } else { $global:LASTEXITCODE = 128 }
    } elseif ($line -like '*cat-file*') { $global:LASTEXITCODE = $script:case.known }
    else { Say "git diff $(($line -split ' diff ')[1])"; $global:LASTEXITCODE = $script:case.diff }
}
$results = @{}
foreach ($case in (ConvertFrom-Json ([IO.File]::ReadAllText($env:STATE_CASES))).cases) {
    $script:case = $case
    $script:said = [Collections.Generic.List[string]]::new()
    $script:Summary = @{ Installed = 0; Updated = 0; Skipped = 0 }
    $script:FailedSteps = @()
    $NoUpdate = $case.off; $ForceRefresh = $case.force
    $env:CLAUDE_CONFIG_DIR = $case.config
    $script:plugins = $case.plugins
    $script:PluginCache = $null; $script:InstalledShaCache = $null; $script:MarketplaceDirCache = $null
    $script:MarketplaceShaCache = @{}; $script:MarketplaceCatalogCache = @{}
    $script:PluginWanted = @(); $script:PluginVerdicts = $null
    $entries = @($case.specs | ForEach-Object {
        [pscustomobject]@{ Selected = $true; Spec = "$_|source|$($_.Split('@')[-1])" } })
    Install-Group ([pscustomobject]@{ Catalog = { $entries } })
    Say "failed $($script:FailedSteps -join ',')"
    Say "counts $($Summary.Installed) $($Summary.Updated) $($Summary.Skipped)"
    $results[$case.name] = $said.ToArray()
}
[IO.File]::WriteAllText($env:STATE_OUT, (ConvertTo-Json $results -Depth 4))
"""


def lay_out(base, case):
    """The files Claude Code keeps, for one case; what the drivers need to know of it."""
    config, clone_dir = (os.path.join(base, name).replace("\\", "/") for name in ("cfg", "market"))
    if not case["recorded"]:
        clone_dir = config + "/plugins/marketplaces/m"
    os.makedirs(config + "/plugins", exist_ok=True)
    os.makedirs(clone_dir + "/.git")
    os.makedirs(clone_dir + "/.claude-plugin")

    def installed(sha):
        return json.dumps({"version": 2, "plugins": {
            row["id"]: [{"scope": "user", "gitCommitSha": sha} if sha else {"scope": "user"}]
            for row in case["held"]}})
    names = [spec.split("@")[0] for spec in case["specs"] if not spec.startswith("zz")]
    entries = [dict({"name": name, "version": "9.0.0"},
                    **({} if case["source"] is None else {"source": case["source"]})) for name in names]
    files = {
        "installed": (config + "/plugins/installed_plugins.json", installed(case["old"])),
        "known": (config + "/plugins/known_marketplaces.json", json.dumps(
            {"m": {"installLocation": clone_dir}, "x": {}}) if case["recorded"] else None),
        "catalogue": (clone_dir + "/.claude-plugin/marketplace.json", json.dumps({"plugins": entries}))}
    for name, (path, content) in files.items():
        content = case["files"].get(name, content)
        if content is not None:
            write(path, content)
    later = base.replace("\\", "/") + "/later.json"
    write(later, installed(case["head"]) if case["later"] is None else case["later"])

    def listing(rows):
        return json.dumps(rows, ensure_ascii=False) if rows is not None else ""
    return {"config": config, "plugins": listing(case["held"]), "after": listing(case["after"]),
            "enabled": listing(case["enabled"]), "refreshed": later if case["refreshed"] else ""}


def sh_decisions(bash, backend, here, cases, routed):
    text, code = shipped(SH, ("json_query", "claude_available", "claude_config_root",
                              "lsp_plugin_conflict", "install_plugin_unless_conflict",
                              "install_group"), r"{name}\(\)")
    script = ["set -uo pipefail", 'SCRIPT_FILE="${BASH_SOURCE[0]}"', f"BACKEND={backend} PWSH=1",
              "INSTALL_SCOPE=user COUNT_INSTALLED=0 COUNT_UPDATED=0 COUNT_SKIPPED=0",
              code, SLICE.search(text).group(0),
              SH_PYTHONS["good"].format(real=shlex.quote(sys.executable.replace("\\", "/"))), SH_DECISION]
    for number, (name, case) in enumerate(cases.items()):
        told = lay_out(os.path.join(here, f"case{number}"), case)
        values = {"NO_UPDATE": int(case["off"]), "FORCE_REFRESH": int(case["force"]),
                  "PWSH": int(case["pwsh"]), "WINDOWS": int(case["windows"]), "HEAD": case["head"],
                  "KNOWN": case["known"], "DIFF": case["diff"], "UPDATE": case["update"],
                  "INSTALL": case["install"], "UNINSTALL": case["uninstall"],
                  "CLAUDE_CONFIG_DIR": told["config"], "PLUGINS": told["plugins"],
                  "AFTER": told["after"], "ENABLED": told["enabled"], "REFRESHED": told["refreshed"]}
        script += [f"echo {shlex.quote('== ' + name)}",
                   "( " + " ".join(f"{key}={shlex.quote(str(value))}" for key, value in values.items()),
                   f"  SPECS=({' '.join(map(shlex.quote, case['specs']))}); decide )"]
    path = os.path.join(here, "install-prerequisites.sh")
    write(path, "\n".join(script) + "\n")
    done = subprocess.run([bash, path], stdin=subprocess.DEVNULL, cwd=here, capture_output=True,
                          timeout=900, check=False, env=environment(routed))
    if done.stderr:
        raise RuntimeError(f"the .sh's decisions: {done.stderr.decode(errors='replace')}")
    parts = re.split(r"^== (.*)\n", done.stdout.decode(errors="replace"), flags=re.M)[1:]
    return {name: lines.split("\n")[:-1] for name, lines in zip(parts[::2], parts[1::2])}


def ps1_decisions(shell, here, cases, routed):
    text, code = shipped(PS1, ("Invoke-Step", "Get-GroupCatalog", "Get-LspPluginConflict",
                               "Install-ClaudePluginUnlessConflict", "Install-Group"),
                         "function {name}")
    path, wanted, got = (os.path.join(here, file) for file in
                         ("install-prerequisites.ps1", "in.json", "out.json"))
    write(path, SLICE.search(text).group(0) + code + PS1_DECISION, "utf-8-sig")
    write(wanted, json.dumps({"cases": [
        dict(case, name=name, **lay_out(os.path.join(here, f"case{number}"), case))
        for number, (name, case) in enumerate(cases.items())]}))
    argv = [shell, "-NoProfile", "-NonInteractive"]
    argv += ["-ExecutionPolicy", "Bypass"] if WINDOWS else []
    paths = os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"]
    done = subprocess.run(argv + ["-File", path], stdin=subprocess.DEVNULL, cwd=here,
                          capture_output=True, timeout=900, check=False,
                          env=environment(routed, PATH=paths, STATE_CASES=wanted, STATE_OUT=got))
    if done.returncode or done.stdout or done.stderr or not os.path.exists(got):
        raise RuntimeError(f"the .ps1's decisions: exit {done.returncode}: "
                           f"{(done.stdout + done.stderr).decode(errors='replace')}")
    with open(got, encoding="utf-8-sig") as handle:
        return json.load(handle)


# The rest of a module that notes how it was started.
NOTE = """
    with open({path!r}, "a", encoding="utf-8") as note:
        note.write(" ".join(args[1:2]) + "\\n")
"""


def check_decisions(source, label, decide, check):
    """The same table from the installer's own decision and from the module's."""
    cases = decisions()
    cases["PowerShell servers, both"] = dict(DEFAULTS, specs=["powershell-lsp@m", "pwsh-lsp@m"], held=[])
    verdicts = 'return [("verdict", spec, *rules.verdict(spec)) for spec in wanted]'
    current, moved = "a group, all current", "a group, one updated"
    few = {name: cases[name] for name in (current, moved, "from another marketplace")}
    # what -> the module's replies made unusable
    ways = {
        "no last line": changed(source, '"end\\n"', '""'),
        "a failure": changed(source, "return 0\n", "return 3\n"),
        "no verdict for a plugin": changed(source, verdicts, "return []"),
        "an unknown verdict": changed(source, verdicts, 'return [("verdict", s, "fine") for s in wanted]'),
        "a comparison of nothing": changed(
            source, verdicts, 'return [("verdict", s, "compare", "1") for s in wanted]'),
        "an unknown reason": changed(
            source, verdicts, 'return [("verdict", s, "blocked", "x") for s in wanted]'),
        "an unknown outcome": changed(source, 'return [("after", ', 'return [("after", "x" + '),
        "two outcomes": changed(source, 'return [("after", ', 'return [("after", "current"), ("after", '),
        "no outcome": changed(source, 'return [("after", ', 'return [] and [("after", '),
    }
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(4) as pool:
        def start(name, module, table, routed=True):
            return pool.submit(decide, clone(tmp, name, module), table, routed)
        notes = os.path.join(tmp, "notes")
        noting = changed(source, "    style, listing = args[:2]\n",
                         "    style, listing = args[:2]\n" + NOTE.format(path=notes).lstrip("\n"))
        jobs = {"own": start("own", source, cases, False), "routed": start("routed", source, cases),
                "noted": start("noted", noting, {current: cases[current]})}
        broken = [(what, case, start(f"defect{number}", changed(source, old, new), {case: cases[case]}))
                  for number, (what, old, new, case) in enumerate(DECISION_DEFECTS)]
        lost = [(what, start(f"way{number}", module, few))
                for number, (what, module) in enumerate(ways.items())]
        own, routed = jobs["own"].result(), jobs["routed"].result()
        for name in cases:
            check(f"{label}: decision: {name}", own[name] == routed[name],
                  f"(own, routed) {own[name]} {routed[name]}")
        said = "\n".join(line for lines in own.values() for line in lines)
        for message in MESSAGES:
            check(f"{label}: the table reaches: {message}", message in said, "never printed")
        jobs["noted"].result()
        with open(notes, encoding="utf-8") as handle:
            starts = handle.read().split()
        check(f"{label}: one start for a group's verdicts", starts == ["plugins", "plan"], starts)
        for what, case, job in broken:
            check(f"{label}: decision sabotage '{what}'", job.result()[case] != own[case], "not red")
        for what, job in lost:
            got = job.result()
            check(f"{label}: decision not routed: {what}", got == {name: own[name] for name in few}, got)


def check_decision_files(names, check):
    """A file that cannot be read in full is refused. One that is not there is not."""
    good = {"installed_plugins.json": '{"plugins": {"a@m": [{"gitCommitSha": "1"}]}}',
            "known_marketplaces.json": '{"m": {"installLocation": "C:/m"}}',
            "marketplace.json": '{"plugins": [{"name": "a", "source": "./s"}]}'}
    request = "held\ta\tm\nhead\tm\t2\nwant\ta@m\nend\n"

    def ask(style, text=request, **files):
        texts = dict(good, **{key + ".json": value for key, value in files.items()})
        try:
            return names["plan"](style, text, "/c", (True, True, True),
                                 lambda path: texts[re.split(r"[\\/]", path)[-1]])
        except names["ListingError"]:
            return "refused"

    for style in ("sh", "ps1"):
        check(f"files ({style}): good", ask(style) == [("verdict", "a@m", "compare", "1", "s")], ask(style))
        for file in ("installed_plugins", "known_marketplaces", "marketplace"):
            got = ask(style, **{file: None})
            check(f"files ({style}): no {file}", got != "refused" and "current" not in got[0], got)
            for bad in ("", "{", "[]", "3", '{"m": 1, "M": 1}', '{"plugins": 3, "m": 3}'):
                check(f"files ({style}): refused: {file} {bad!r}", ask(style, **{file: bad}) == "refused",
                      ask(style, **{file: bad}))
        for file, bad in (("installed_plugins", '{"plugins": {"a@m": {"gitCommitSha": "2"}}}'),
                          ("installed_plugins", '{"plugins": {"a@m": [{"gitCommitSha": 2}]}}'),
                          ("known_marketplaces", '{"m": {"installLocation": 2}}'),
                          ("marketplace", '{"plugins": [{"name": "a", "version": ""}]}'),
                          ("marketplace", '{"plugins": [{"name": "a", "source": "a\\tb"}]}')):
            check(f"files ({style}): refused: {file} {bad!r}", ask(style, **{file: bad}) == "refused",
                  ask(style, **{file: bad}))
        for text in ("", "want\ta@m\n", "want\t\nend\n", "head\tm\nend\n", "other\tx\nend\n"):
            check(f"request ({style}): refused: {text!r}", ask(style, text) == "refused", ask(style, text))


def check_outcome_requests(names, check):
    """A second question that is cut off, incomplete or repeated is refused, and so is a
    file that the answer hangs on. Neither may come out as "current" or "reinstall"."""
    lines = {"spec": "a@m", "before": "1", "after": "1", "changed": "1", "head": "2"}

    def ask(style, content='{"plugins": {"a@m": [{"gitCommitSha": "1"}]}}', end="end\n", **other):
        told = dict(lines, **other)
        text = "".join(f"{key}\t{value}\n" for key, value in told.items() if value is not None)
        try:
            return names["after_update"](style, text + end, "/c", True, lambda path: content)[0][1]
        except names["ListingError"]:
            return "refused"

    for style in ("sh", "ps1"):
        for want, told in (
                ("reinstall", {}), ("refreshed", {"head": "1"}), ("current", {"changed": "0"}),
                ("current", {"changed": "0", "head": None}), ("updated", {"after": "2"}),
                ("updated", {"after": None}), ("reinstall", {"content": None}),
                # Only an answer that needs the file is refused with it.
                ("refused", {"content": "{"}), ("updated", {"content": "{", "after": "2"}),
                ("refused", {"content": "[]"}), ("refused", {"content": '{"plugins": {"a@m": 3}}'}),
                ("refused", {"end": ""}), ("refused", {"spec": None}), ("refused", {"changed": None}),
                ("refused", {"changed": "2"}), ("refused", {"head": None}), ("refused", {"spec": ""}),
                ("refused", {"end": "head\t3\nend\n"}), ("refused", {"other": "x"}),
                ("refused", {"end": "after\t1\t2\nend\n", "after": None})):
            check(f"outcome request ({style}): {told}", ask(style, **told) == want, ask(style, **told))


def check_defects(source, reference, routes, check):
    both = {"sh", "ps1"} <= set(reference)
    for what, old, new in DEFECTS:
        broken = changed(source, old, new)
        red = any(module_answers(broken, style, case) != module_lines(own[number])
                  for style, own in reference.items() for number, case in enumerate(CASES))
        if red or both:
            check(f"sabotage '{what}'", red, "no case went red")
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(4) as pool:
        jobs = {}
        for number, (what, old, new) in enumerate(ROUTE_DEFECTS):
            broken = changed(source, old, new)
            jobs[what] = [(style, pool.submit(answers, clone(tmp, f"{style}{number}", broken),
                                              routed=True, few=True))
                          for style, answers in routes.items()]
        for what, runs in jobs.items():
            red = any(run.result() != {number: reference[style][number] for number in FEW}
                      for style, run in runs)
            if red or both:
                check(f"routed sabotage '{what}'", red, "no case went red")


def check_refusals(names, check):
    # One listing is bad and the other good, so each is shown to be refused on its own.
    bad = [(text, "[]") for text in UNREADABLE + UNREADABLE_MARKETPLACES]
    bad += [("[]", text) for text in UNREADABLE + UNREADABLE_PLUGINS]
    for style in ("sh", "ps1"):
        for markets, plugins in bad:
            try:
                names["State"](style, markets, plugins)
                refused = False
            except names["ListingError"]:
                refused = True
            check(f"refused ({style}): {markets!r} {plugins!r}", refused, "accepted")


def main():
    with open(MODULE, encoding="utf-8") as handle:
        source = handle.read()
    passed, failed, reference, routes = [], [], {}, {}

    def check(name, good, detail=""):
        (passed if good else failed).append(name if good else f"{name}: {detail}")

    found, missing, deciders = shells()
    for label, (style, answers) in found.items():
        with tempfile.TemporaryDirectory() as tmp:
            own = answers(clone(tmp, "own", source))
            reference.setdefault(style, own)
            routes.setdefault(style, answers)
            for number, case in enumerate(CASES):
                mine, got = module_answers(source, style, case), module_lines(own[number])
                check(f"{label}: {case}", mine == got, "(module, installer) "
                      f"{[pair for pair in zip(mine, got) if pair[0] != pair[1]] or (mine, got)}")
            check_routing(tmp, source, label, style, answers, own, check)
        check_decisions(source, label, deciders[label], check)
    check_defects(source, reference, routes, check)
    with tempfile.TemporaryDirectory() as tmp:
        check_command_line(tmp, source, check)
    check_refusals(load(source), check)
    check_decision_files(load(source), check)
    check_outcome_requests(load(source), check)

    for line in failed:
        print("FAIL " + line)
    for label in missing:
        print("NOT RUN " + label)
    print(f"\ninstaller-state: {len(passed)} passed, {len(failed)} failed, {len(missing)} not run")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
