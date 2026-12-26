#!/usr/bin/env python3
"""Suite for scripts/installer_selection.py (CLDDEV-336): the same choices, both installers.

Parity: every case is given to the installer itself and to installer_selection.py,
and the printed lines must be equal, colours aside. The reference is the shipped
install-prerequisites.{sh,ps1}, not a frozen copy: nothing has replaced their logic
yet, so a frozen copy could only hide a change to the real ones. When a later change
routes them through Python, the old text is frozen first.

  * The .sh is really run, with --dry-run, for every case.
  * The .ps1's own catalogue and selection code is cut out of the shipped file and run
    for every case in one PowerShell process, because the whole script asks Windows
    whether it is elevated and so cannot start anywhere else. On Windows two cases also
    run the whole script with -DryRun.

Known differences are cases too: one that stops being true has to be reviewed.
Sabotage: each defect in DEFECTS goes into a copy of the module, and must turn a parity
case red. A damaged catalogue must be refused, never read as a shorter one.

Installs nothing and touches no real config. An installer whose shell is missing is
NOT RUN, which is not a pass.

Run: python3 scripts/_test/installer-selection.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
from concurrent.futures import ThreadPoolExecutor

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SH = os.path.join(SCRIPTS, "install-prerequisites.sh")
PS1 = os.path.join(SCRIPTS, "install-prerequisites.ps1")
MODULE = os.path.join(SCRIPTS, "installer_selection.py")
WINDOWS = os.name == "nt"
GROUP_FLAGS = {"own-skills": ("--skills", "Skills"), "team": ("--team", "Team"),
               "community": ("--community", "Community"), "repo-plugins": ("--plugins", "Plugins"),
               "skill-sets": ("--skillsets", "SkillSets")}


def case(select="", everything=False, narrow=False, **groups):
    return {"select": select, "all": everything, "narrow": narrow,
            "groups": {key.replace("_", "-"): spec for key, spec in groups.items()}}


# No --select and no --all means --non-interactive.
CASES = {
    "defaults": case(),
    "all": case(everything=True),
    "all wins over select": case("strix", everything=True),
    "numbers and a range": case("1,3,7-9"),
    "last row and one past it": case("27,28"),
    "zero, and a range over both ends": case("0,0-2,26-99"),
    "backwards menu range": case("3-1"),
    "names, one unknown": case("strix,obsidian,nope"),
    "names in capitals": case("Strix,CLI"),
    "spaces and tabs between items": case(" 1  strix,\t2 "),
    "spaced range is three items": case("1 - 3"),
    "malformed tokens": case("1-,-2,1-2-3,1.5"),
    "only commas": case(",,"),
    "row named twice": case("2,cli,2"),
    "narrowed": case(narrow=True),
    "narrowed all": case(everything=True, narrow=True),
    "narrowed to nothing": case("strix", narrow=True),
    "narrowed with a group": case("cli", narrow=True, own_skills="drata"),
    "group names": case(own_skills="cloudflare,drata"),
    "group numbers": case(own_skills="1,4-6,99,0"),
    "group range over the end": case(team="0-1,4-9"),
    "group backwards range": case(own_skills="3-1,2"),
    "group unknown name": case(team="superpowers,not-a-plugin"),
    "group capitals": case(own_skills="Drata,drata"),
    "group ALL": case(community="ALL"),
    "group None": case(own_skills="None"),
    "group padded all": case(team=" all"),
    "group of commas": case(skill_sets=","),
    "none in a picked row": case("team,own-skills", team="none", own_skills="none"),
    "none does not pick its row": case("cli", repo_plugins="none"),
    "group picks its row": case("cli", repo_plugins="crew"),
    "group already picked": case("repo-plugins", repo_plugins="crew"),
    "opt-in rows by name": case(community="taste-skill,ui-ux-pro-max"),
    "every group at once": case("graphify", own_skills="2", team="1-2", community="eli5",
                                repo_plugins="all", skill_sets="packer,fortinet"),
}
# Run for one installer only: the module follows the .ps1 and the .sh does something else.
PS1_ONLY = {"leading zeros": case("08,010"), "leading zeros in a group": case(own_skills="08"),
            "a star": case("*")}
SH_DIFFERS = {"leading zeros": PS1_ONLY["leading zeros"]}

# (what breaks, text in installer_selection.py, its replacement)
DEFECTS = [
    ("menu numbers from zero", "menu[low - 1].key", "menu[low - 2].key"),
    ("menu range one short", "in menu[max(low, 1) - 1:high]", "in menu[max(low, 1) - 1:high - 1]"),
    ("menu range from zero wraps", "in menu[max(low, 1) - 1:high]", "in menu[low - 1:high]"),
    (".ps1 backwards range dropped", "    backwards_menu_range = True ",
     "    backwards_menu_range = False "),
    (".sh backwards range taken", "    backwards_menu_range = False ",
     "    backwards_menu_range = True "),
    (".sh warnings on stdout", 'menu_warnings = "stderr"', 'menu_warnings = "stdout"'),
    (".sh folds case", "        return name\n", "        return name.lower()\n"),
    (".ps1 keeps case", "return name.lower()", "return name"),
    ("unknown menu name silent",
     "if not hit:\n                    self.warn(f\"ignoring unknown menu",
     "if False:\n                    self.warn(f\"ignoring unknown menu"),
    ("unknown group name silent",
     "if not hit:\n                    self.warn(f\"ignoring unknown {",
     "if False:\n                    self.warn(f\"ignoring unknown {"),
    ("reversed group range taken", "elif low > high:", "elif False:"),
    ("group list adds to the defaults", "        group.set_all(False)\n", ""),
    ("group does not pick its row", "self.selected.add(group.menu_key)", "pass"),
    ("group of none picks its row", "if group.count() and group.menu_key not in",
     "if group.menu_key not in"),
    ("narrowing ignored", 'self.selected &= {"prereqs", "cli"}', "pass"),
    ("opt-in rows on by default", "not (prefix == \"COMMUNITY\" and entry in opt_in)", "True"),
    (".ps1 opt-in rows on by default", 'item["Selected"])', "True)"),
    ("all loses to select", "        if everything:", "        if everything and not select:"),
    ("defaults are everything", "in self.catalogue.menu if entry.on)", "in self.catalogue.menu)"),
    ("empty group warning lost", "if not group.count():", "if False:"),
    ("own row's warning used for all", 'if group.menu_key == "own-skills" else',
     "if True else"),
    ("full group spelled out", "elif group.count() < len(group.entries):", "else:"),
    ("label count is the total", "(group.count(), len(group.entries))\n        return",
     "(len(group.entries), len(group.entries))\n        return"),
    ("group all is case-sensitive", 'if spec.lower() in ("all", "none"):',
     'if spec in ("all", "none"):'),
]

# (installer, what is damaged, pattern, replacement): the reader must refuse each.
DAMAGE = [
    (SH, "a name without its key", r'"strix" "obsidian"\n', '"strix"\n'),
    (SH, "a repeated key", r'"supabase" "context7"', '"supabase" "supabase"'),
    (SH, "a variable in a label", r'"Supabase plugin', '"$X plugin'),
    (SH, "a missing array", r"\nGROUP_NOUN1=\(", "\nGROUP_NOUNX=("),
    (SH, "a group with no row", r'GROUP_MENU_KEYS=\("own-skills"', 'GROUP_MENU_KEYS=("other"'),
    (PS1, "a row in another form", r"\[pscustomobject\](@\{ Key = 'strix')", r"[ordered]\1"),
    (PS1, "a variable in a label", r'Name = "This repo.s marketplace', 'Name = "$X marketplace'),
    (PS1, "a row with no default", r"Default = \$false; (Name = 'Strix)", r"\1"),
    (PS1, "a repeated key", r"Key = 'context7'", "Key = 'supabase'"),
    (PS1, "a missing list", r"\n\$script:TeamCatalog = ", r"\n$script:TeamList = "),
]

DRIVER = r"""param([string]$Installer, [string]$CasesFile, [string]$OutFile)
$ErrorActionPreference = 'Stop'
$text = [IO.File]::ReadAllText($Installer)
$errors = $null; $tokens = $null
$ast = [Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
$warn = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and
                    $n.Name -eq 'Write-Warn2' }, $true)
$from = $text.IndexOf('# --- Install catalog and menu')
$to = $text.IndexOf('function Select-SkillUIGuide')
if (-not $warn -or $from -lt 0 -or $to -le $from) { throw 'the selection code was not found' }
$code = [scriptblock]::Create($warn.Extent.Text + "`n" + $text.Substring($from, $to - $from))
$results = @{}
foreach ($case in (ConvertFrom-Json ([IO.File]::ReadAllText($CasesFile)))) {
    $Select = $case.select; $All = $case.all; $SkipBootstrap = $case.narrow
    $NonInteractive = $true
    $Skills = $case.Skills; $Team = $case.Team; $Community = $case.Community
    $Plugins = $case.Plugins; $SkillSets = $case.SkillSets
    . $code
    $results[$case.name] = @(& { Select-InstallItems; Show-Selection } 6>&1 | ForEach-Object { "$_" })
}
[IO.File]::WriteAllText($OutFile, (ConvertTo-Json $results -Depth 4))
"""


def bash_path():
    if not WINDOWS:
        return shutil.which("bash")
    for path in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
        if os.path.exists(path):
            return path
    return None


def powershells():
    """Every PowerShell here: 7 anywhere, and Windows PowerShell 5.1 on Windows."""
    found = {}
    for path in (shutil.which("pwsh"), "/snap/bin/pwsh", "/usr/bin/pwsh",
                 "/opt/microsoft/powershell/7/pwsh", r"C:\Program Files\PowerShell\7\pwsh.exe"):
        if path and os.path.exists(path):
            found["pwsh"] = path
            break
    legacy = shutil.which("powershell") if WINDOWS else None
    if legacy:
        found["powershell 5.1"] = legacy
    return found


def run(argv, tmp):
    env = dict(os.environ, CLAUDE_CONFIG_DIR=os.path.join(tmp, "claude"))
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env, timeout=300, check=False)
    return done.returncode, plain(done.stdout.decode()), plain(done.stderr.decode())


def plain(text):
    return re.sub(r"\x1b\[[0-9;]*m", "", text).splitlines()


def without_ending(lines):
    """The dry run's own last words are not part of the selection."""
    if lines[-1:] and (lines[-1] == "Nothing to do." or "ryRun: stopping" in lines[-1]
                       or "--dry-run: stopping" in lines[-1]):
        return lines[:-2]
    return lines + ["<no dry-run ending>"]


def run_sh(bash, item, tmp):
    argv = [bash, SH, "--dry-run", "--non-interactive"]
    argv += ["--all"] * item["all"] + ["--skip-bootstrap"] * item["narrow"]
    if item["select"]:
        argv += ["--select", item["select"]]
    for key, spec in item["groups"].items():
        argv += [GROUP_FLAGS[key][0], spec]
    code, out, err = run(argv, tmp)
    return {"exit": code, "stdout": without_ending(out), "stderr": err}


def run_ps1_whole(shell, item, tmp):
    argv = [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", PS1,
            "-DryRun", "-NonInteractive"]
    if item["select"]:
        argv += ["-Select", item["select"]]
    for key, spec in item["groups"].items():
        argv += ["-" + GROUP_FLAGS[key][1], spec]
    code, out, err = run(argv, tmp)
    # Printed today on every run, with no unknown option given: $ExtraArgs is null and the
    # script loops over @($null). Reading options is not the module's job, so it is dropped.
    if out[:1] == ["Unknown option: <redacted value>"]:
        out = out[1:]
    return {"exit": code, "stdout": without_ending(out), "stderr": err}


def run_ps1_cases(shell, cases, tmp):
    """The .ps1's own selection code, every case in one process."""
    driver, wanted, got = (os.path.join(tmp, name) for name in ("d.ps1", "in.json", "out.json"))
    rows = [dict({GROUP_FLAGS[key][1]: spec for key, spec in item["groups"].items()},
                 name=name, select=item["select"], all=item["all"], narrow=item["narrow"])
            for name, item in cases.items()]
    for path, text in ((driver, DRIVER), (wanted, json.dumps(rows))):
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    argv = [shell, "-NoProfile", "-NonInteractive"]
    argv += ["-ExecutionPolicy", "Bypass"] if WINDOWS else []
    code, out, err = run(argv + ["-File", driver, PS1, wanted, got], tmp)
    if code or not os.path.exists(got):
        raise RuntimeError(f"the .ps1 driver failed (exit {code}): {out + err}")
    with open(got, encoding="utf-8-sig") as handle:
        results = json.load(handle)
    return {name: {"exit": 0, "stdout": results[name], "stderr": []} for name in cases}


def module(text):
    names = {"__name__": "installer_selection"}
    exec(compile(text, MODULE, "exec"), names)  # pylint: disable=exec-used
    return types.SimpleNamespace(**names)


def planned(loaded, installer, item):
    planner = loaded.load(installer)
    planner.select(item["groups"], item["all"], item["select"], item["narrow"])
    planner.show()
    lines = {"stdout": [], "stderr": []}
    for stream, text in planner.lines:
        lines[stream].append(text)
    return dict(lines, exit=0)


class Report:
    def __init__(self):
        self.passed = self.failed = self.not_run = 0

    def check(self, name, good, detail=""):
        self.passed += bool(good)
        self.failed += not good
        print("  ok   " + name if good else f"  FAIL {name}\n       {detail}")

    def skip(self, name, why):
        self.not_run += 1
        print(f"  NOT RUN  {name} - {why}; not a pass")


def collect(tmp, report):
    """What the installers print: [(runner, installer, case name, case, result)]."""
    found = []
    bash = bash_path()
    if bash:
        with ThreadPoolExecutor(4) as pool:
            jobs = [(name, item, pool.submit(run_sh, bash, item, tmp))
                    for name, item in CASES.items()]
            found += [("sh", SH, name, item, job.result()) for name, item, job in jobs]
            for name, item in SH_DIFFERS.items():
                want = planned(module(source()), SH, item)
                report.check("[sh] still differs: " + name, run_sh(bash, item, tmp) != want,
                             "the .sh now agrees; move this to CASES")
    else:
        report.skip("install-prerequisites.sh", "no bash resolves here")
    shells = powershells()
    if not shells:
        report.skip("install-prerequisites.ps1", "no PowerShell resolves here")
    cases = dict(CASES, **PS1_ONLY)
    for shell, path in shells.items():
        found += [(shell, PS1, name, cases[name], result)
                  for name, result in run_ps1_cases(path, cases, tmp).items()]
        for name in ("defaults", "every group at once"):
            if WINDOWS:
                found.append((shell + ", whole script", PS1, name, cases[name],
                              run_ps1_whole(path, cases[name], tmp)))
            else:
                report.skip(f"[{shell}, whole script] {name}", "it starts only on Windows")
    return found


def source():
    with open(MODULE, encoding="utf-8") as handle:
        return handle.read()


def check_defects(found, report):
    for what, old, new in DEFECTS:
        text = source()
        if text.count(old) != 1:
            report.check("sabotage: " + what, False, f"its text is there {text.count(old)} times")
            continue
        broken = module(text.replace(old, new))
        red = 0
        for _, installer, _, item, result in found:
            try:
                red += planned(broken, installer, item) != result
            except (AttributeError, IndexError, TypeError):
                red += 1
        report.check("sabotage: " + what, red, "no case noticed")


def check_damage(tmp, report):
    loaded = module(source())
    for number, (installer, what, pattern, new) in enumerate(DAMAGE):
        with open(installer, encoding="utf-8-sig") as handle:
            text, changed = re.subn(pattern, new, handle.read())
        name = f"damaged {os.path.splitext(installer)[1]}: {what}"
        path = os.path.join(tmp, f"damaged{number}{os.path.splitext(installer)[1]}")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        try:
            loaded.load(path)
            report.check(name, False, f"read without an error ({changed} places changed)")
        except loaded.CatalogueError as error:
            report.check(name, changed == 1, f"changed {changed} places: {error}")


def check_command(report):
    """The command line prints the plan, and says no where it cannot make one."""
    def command(*args):
        done = subprocess.run([sys.executable, MODULE, *args], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        return done.returncode, plain(done.stdout.decode()), plain(done.stderr.decode())

    item = case("cli,nope", own_skills="drata")
    want = planned(module(source()), SH, item)
    got = command(SH, "--select", "cli,nope", "--group", "own-skills=drata")
    report.check("command: prints the plan", got == (0, want["stdout"], want["stderr"]), got)
    for name, args, code in (("no choice given", [SH], 2),
                             ("unknown group", [SH, "--all", "--group", "x=1"], 2),
                             ("not an installer", [MODULE, "--all"], 1),
                             ("no such file", [SH + ".none.sh", "--all"], 1)):
        got = command(*args)
        report.check("command: " + name, got[0] == code and not got[1] and got[2], got)


def main():
    report = Report()
    with tempfile.TemporaryDirectory() as tmp:
        found = collect(tmp, report)
        loaded = module(source())
        for runner, installer, name, item, result in found:
            want = planned(loaded, installer, item)
            report.check(f"[{runner}] {name}", want == result,
                         f"installer {result}\n       module    {want}")
        if {installer for _, installer, _, _, _ in found} == {SH, PS1}:
            check_defects(found, report)
        else:
            report.skip("sabotage", "it needs both installers' results")
        check_damage(tmp, report)
    check_command(report)
    print(f"\ninstaller-selection: {report.passed} passed, {report.failed} failed, "
          f"{report.not_run} not run")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
