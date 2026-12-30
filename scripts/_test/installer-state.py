#!/usr/bin/env python3
"""Suite for scripts/installer_state.py (CLDDEV-336): the same listings, both installers.

Parity: the detection functions are cut out of the shipped install-prerequisites.{sh,ps1}
and run with `claude` replaced by a function that prints a made-up listing, and every
answer must equal the module's. The .sh is run with jq (where there is one) and with its
Python back end.

Sabotage: each defect in DEFECTS goes into a copy of the module and must turn a case red.

No real `claude` is started, nothing is installed and no real config is read. A shell that
is missing is NOT RUN, which is not a pass.

Run: python3 scripts/_test/installer-state.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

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


# name -> (marketplaces, plugins)
CASES = {
    "nothing": ([], []),
    "by name and repo": ([market("official", "anthropics/claude-plugins-official"),
                          market("useful-claude-add-ons")],
                         [plugin("github@official", "2.0.0")]),
    "two marketplaces, one bare name": ([market("a", "o/a"), market("b", "o/b")],
                                        [plugin("github@a", "1.0.0", False),
                                         plugin("github@b", "2.0.0", True),
                                         plugin("github@b", "3.0.0", False)]),
    "none enabled": ([], [plugin("github@a", "1.0.0", False), plugin("github@b", "2.0.0", False)]),
    "last enabled wins": ([], [plugin("github@a", "1.0.0"), plugin("github@b", "2.0.0")]),
    "no version, no marketplace": ([], [plugin("github", None), plugin("crew@a", None, False)]),
    "capitals": ([market("Official", "Owner/Repo")], [plugin("GitHub@Official")]),
}
MARKETS = ("official", "Official", "useful-claude-add-ons", "anthropics/claude-plugins-official",
           "someone/useful-claude-add-ons", "owner/repo", "a", "o/b", "missing", "x/missing")
NAMES = ("github", "GitHub", "crew", "missing")
WANTED = ("", "a", "b", "official", "Official")

# Cases expected to differ under this shell. One that stops differing has to be reviewed.
LEGACY = "powershell 5.1"
LEGACY_DIFFERS = {case for case, (_, plugins) in CASES.items() if len(plugins) > 1}

# (what breaks, text in installer_state.py, its replacement)
DEFECTS = [
    ("the .sh ignores case", "return left == right if self.sh else",
     "return left.lower() == right.lower() if self.sh else"),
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
# The CLI prints [] for none, so empty text is a failed read.
UNREADABLE = ("", " \n", "{", '{"name": "a"}', "[1]")
UNREADABLE_MARKETPLACES = ('[{"name": 3}]', '[{"name": "a\\tb"}]', "[{}]")
UNREADABLE_PLUGINS = ('[{"id": 3}]', '[{"id": "a\\tb"}]', '[{"id": "a", "version": 3}]')

SH_FUNCTIONS = ("have", "json_query", "claude_available", "load_marketplaces",
                "marketplace_installed", "load_plugins", "plugin_version",
                "plugin_installed_from", "plugin_marketplaces", "plugin_enabled")

# The .ps1 asks "installed from that marketplace" inline in Install-ClaudePlugin.
PS1_INLINE = "(@($existing.Marketplaces) -notcontains $wantMkt)"

DRIVER = r"""param([string]$Installer, [string]$CasesFile, [string]$OutFile)
$ErrorActionPreference = 'Stop'
$errors = $null; $tokens = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($Installer, [ref]$tokens, [ref]$errors)
$code = ''
foreach ($name in 'Test-ClaudeAvailable', 'Get-ClaudeMarketplaces', 'Test-MarketplaceInstalled', 'Get-ClaudePlugins') {
    $found = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and
                         $n.Name -eq $name }, $true)
    if (-not $found) { throw "$name was not found" }
    $code += $found.Extent.Text + "`n"
}
. ([scriptblock]::Create($code))
function Write-Warn2 { param($Message) throw $Message }
function claude { if ($args -contains 'marketplace') { $script:case.marketplaces } else { $script:case.plugins } }
$data = ConvertFrom-Json ([IO.File]::ReadAllText($CasesFile))
$results = @{}
foreach ($case in $data.cases) {
    $script:case = $case
    $script:MarketplaceCache = $null; $script:PluginCache = $null
    $answers = [Collections.Generic.List[string]]::new()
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
    $results[$case.number] = $answers.ToArray()
}
[IO.File]::WriteAllText($OutFile, (ConvertTo-Json $results -Depth 4))
"""


def listings(case):
    markets, plugins = CASES[case]
    return json.dumps(markets), json.dumps(plugins)


def module_answers(text, style, case):
    names = {"__name__": "installer_state"}
    exec(compile(text, MODULE, "exec"), names)  # pylint: disable=exec-used
    state = names["State"](style, *listings(case))
    answers = [f"market {ident} {int(bool(state.marketplace_installed(ident)))}" for ident in MARKETS]
    for name in NAMES:
        version = state.plugin_version(name)
        answers.append(f"plugin {name} -" if version is None else
                       f"plugin {name} {version}|{state.plugin_marketplaces(name)}|"
                       f"{int(state.plugin_enabled(name))}")
        answers += [f"from {name} {wanted} {int(state.installed_from(name, wanted))}"
                    for wanted in WANTED]
    return answers


def sh_functions():
    with open(SH, encoding="utf-8") as handle:
        text = handle.read()
    found = []
    for name in SH_FUNCTIONS:
        match = (re.search(rf"^{name}\(\) *\{{[^\n]*\}}$", text, re.M)
                 or re.search(rf"^{name}\(\) *\{{.*?^\}}$", text, re.M | re.S))
        if not match:
            raise RuntimeError(f"{name} was not found in the .sh")
        found.append(match.group(0))
    return "\n".join(found)


def quoted(words):
    return " ".join("'" + word + "'" for word in words)


def sh_answers(bash, backend, tmp):
    """Every case through the .sh's own functions, one bash process per case."""
    results = {}
    python = sys.executable.replace("\\", "/")
    hide = 'have() { [ "$1" != jq ] && command -v "$1" >/dev/null 2>&1; }\n'
    for case in CASES:
        markets, plugins = listings(case)
        script = "\n".join([
            sh_functions(), hide if backend == "python" else "",
            f"python3() {{ '{python}' \"$@\"; }}",
            f"claude() {{ case \"$*\" in *marketplace*) printf '%s' '{markets}' ;; "
            f"*) printf '%s' '{plugins}' ;; esac; }}",
            "load_marketplaces", "load_plugins",
            f"for id in {quoted(MARKETS)}; do marketplace_installed \"$id\" && v=1 || v=0; "
            'echo "market $id $v"; done',
            f"for n in {quoted(NAMES)}; do",
            '  if ver="$(plugin_version "$n")"; then plugin_enabled "$n" && e=1 || e=0',
            '    echo "plugin $n $ver|$(plugin_marketplaces "$n")|$e"',
            '  else echo "plugin $n -"; fi',
            f"  for w in {quoted(WANTED)}; do plugin_installed_from \"$n\" \"$w\" && v=1 || v=0; "
            'echo "from $n $w $v"; done',
            "done", ""])
        path = os.path.join(tmp, "detect.sh")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(script)
        done = subprocess.run([bash, path], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=120, check=False)
        if done.returncode or done.stderr:
            raise RuntimeError(f"{case}: exit {done.returncode}: {done.stderr.decode()}")
        results[case] = done.stdout.decode().splitlines()
    return results


def ps1_answers(shell, tmp):
    with open(PS1, encoding="utf-8-sig") as handle:
        if PS1_INLINE not in handle.read():
            raise RuntimeError("Install-ClaudePlugin's marketplace test changed: update DRIVER")
    driver, wanted, got = (os.path.join(tmp, name) for name in ("d.ps1", "in.json", "out.json"))
    cases = [dict(zip(("marketplaces", "plugins"), listings(case)), number=str(number))
             for number, case in enumerate(CASES)]
    data = {"cases": cases, "markets": MARKETS, "names": NAMES, "wanted": WANTED}
    for path, text in ((driver, DRIVER), (wanted, json.dumps(data))):
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    argv = [shell, "-NoProfile", "-NonInteractive"]
    argv += ["-ExecutionPolicy", "Bypass"] if WINDOWS else []
    done = subprocess.run(argv + ["-File", driver, PS1, wanted, got], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=300, check=False)
    if done.returncode or not os.path.exists(got):
        raise RuntimeError(f"the .ps1 driver failed (exit {done.returncode}): "
                           f"{(done.stdout + done.stderr).decode(errors='replace')}")
    with open(got, encoding="utf-8-sig") as handle:
        results = json.load(handle)
    os.remove(got)
    return {case: results[str(number)] for number, case in enumerate(CASES)}


def shells():
    """label -> (style, a function of a scratch directory giving every case's answers)."""
    found, missing = {}, []
    if WINDOWS:
        bash = next((path for path in (r"C:\Program Files\Git\bin\bash.exe",
                                       r"C:\Program Files\Git\usr\bin\bash.exe")
                     if os.path.exists(path)), None)
    else:
        bash = shutil.which("bash")
    if bash:
        found[".sh, python back end"] = ("sh", lambda tmp: sh_answers(bash, "python", tmp))
        probe = subprocess.run([bash, "-c", "command -v jq"], capture_output=True, check=False)
        if probe.returncode == 0:
            found[".sh, jq"] = ("sh", lambda tmp: sh_answers(bash, "jq", tmp))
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
            found[label] = ("ps1", lambda tmp, shell=shell: ps1_answers(shell, tmp))
        elif label == "pwsh" or WINDOWS:
            missing.append(label)
    return found, missing


def main():
    with open(MODULE, encoding="utf-8") as handle:
        source = handle.read()
    passed, failed, reference = 0, [], {}
    found, missing = shells()
    with tempfile.TemporaryDirectory() as tmp:
        for label, (style, answers) in found.items():
            got = answers(tmp)
            if label != LEGACY:
                reference.setdefault(style, got)
            for case in CASES:
                mine = module_answers(source, style, case)
                if (mine != got[case]) == (label == LEGACY and case in LEGACY_DIFFERS):
                    passed += 1
                else:
                    differ = [pair for pair in zip(mine, got[case]) if pair[0] != pair[1]]
                    failed.append(f"{label}: {case}: (module, installer) {differ or (mine, got[case])}")

    for what, old, new in DEFECTS:
        if source.count(old) != 1:
            failed.append(f"sabotage '{what}': its text is not in the module exactly once")
            continue
        broken = source.replace(old, new)
        if any(module_answers(broken, style, case) != got[case]
               for style, got in reference.items() for case in CASES):
            passed += 1
        elif {"sh", "ps1"} <= set(reference):
            failed.append(f"sabotage '{what}': no case went red")

    names = {"__name__": "installer_state"}
    exec(compile(source, MODULE, "exec"), names)  # pylint: disable=exec-used
    # One listing is bad and the other good, so each is shown to be refused on its own.
    bad = [(text, "[]") for text in UNREADABLE + UNREADABLE_MARKETPLACES]
    bad += [("[]", text) for text in UNREADABLE + UNREADABLE_PLUGINS]
    for style in ("sh", "ps1"):
        for markets, plugins in bad:
            try:
                names["State"](style, markets, plugins)
                failed.append(f"unreadable listing accepted ({style}): {markets!r} {plugins!r}")
            except names["ListingError"]:
                passed += 1

    for line in failed:
        print("FAIL " + line)
    for label in missing:
        print("NOT RUN " + label)
    print(f"\ninstaller-state: {passed} passed, {len(failed)} failed, {len(missing)} not run")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
