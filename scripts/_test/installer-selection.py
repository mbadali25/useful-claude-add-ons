#!/usr/bin/env python3
"""Suite for scripts/installer_selection.py (CLDDEV-336): the same choices, both installers.

Parity: every case is given to the installer itself and to installer_selection.py,
and the printed lines must be equal, colours aside. The reference is the shipped
install-prerequisites.{sh,ps1}, not a frozen copy, with INSTALL_SHELL_SELECTION=1 so
that each runs its own selection code: that code is still what a single downloaded
file, or a machine without Python, runs.

Routing: in a clone, a flag-driven selection is settled by the module. It must print
what the shell code prints, a marked copy of the module proves the route is taken,
and every way of not taking it must leave the shell code's answer.

  * The .sh is really run, with --dry-run, for every case.
  * The .ps1's own catalogue and selection code is cut out of the shipped file and run
    for every case in one PowerShell process, because the whole script asks Windows
    whether it is elevated and so cannot start anywhere else. On Windows two cases also
    run the whole script with -DryRun.

Known differences are cases too: one that stops being true has to be reviewed.
An answer typed at the numbered menu is a case too: the picker is refused (TERM=dumb
for the .sh, redirected streams or an override for the .ps1) and the answer is piped in.
The .sh is run from a copy whose terminal test is forced, as a pipe is not a terminal.
A person typing at a real console is not covered.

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

# What is typed at the numbered menu, each with and without narrowing, and always with
# a group ticked beforehand: the answer must neither change its ticks nor add its row.
ANSWERS = ("", "   ", "a", "A", "all", "ALL", "d", "default", "Defaults", "n", "none",
           "1,3,7-9", "3-1", "0,99", "strix,nope", "Strix", "1 - 3", ",,", "alls", " all ",
           "own-skills")


def typed(answer, narrow=False):
    return dict(case(narrow=narrow, own_skills="drata"), answer=answer)


CASES.update({f"typed {answer!r}{' narrowed' * narrow}": typed(answer, narrow)
              for answer in ANSWERS for narrow in (False, True)})
# The numbered menu's last printed line: what follows it is the answer's doing.
MENU_END = ("--plugins (names, numbers, all, none)", "-Plugins (names, numbers, all, none)")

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
    ("empty answer is not the defaults", 'or "D"\n', 'or "N"\n'),
    ("answer words are case-sensitive", "word = text.lower()", "word = text"),
    ("an answer adds a row for a group", "            self.expand_menu(text)\n",
     '            self.expand_menu(text)\n            self.say("Also selecting")\n'),
    ("an answer is not narrowed", "            self.narrow()\n\n    def plan",
     "            pass\n\n    def plan"),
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
$used = @($ast.FindAll({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and
                         $n.Name -in 'Write-Warn2', 'Find-SharedCore' }, $true))
$from = $text.IndexOf('# --- Install catalog and menu')
$to = $text.IndexOf('function Select-SkillUIGuide')
if ($used.Count -ne 2 -or $from -lt 0 -or $to -le $from) { throw 'the selection code was not found' }
$code = [scriptblock]::Create(($used.Extent.Text -join "`n") + "`n" +$text.Substring($from, $to - $from))
$results = @{}
foreach ($case in (ConvertFrom-Json ([IO.File]::ReadAllText($CasesFile)))) {
    $Select = $case.select; $All = $case.all; $SkipBootstrap = $case.narrow
    $NonInteractive = $null -eq $case.answer
    $Skills = $case.Skills; $Team = $case.Team; $Community = $case.Community
    $Plugins = $case.Plugins; $SkillSets = $case.SkillSets
    . $code
    # A typed case: no picker, and the numbered menu is answered for it.
    function Test-PickerSupported { $false }
    function Read-Host { $case.answer }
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


def run(argv, tmp, routed=False, path=None, stdin=None, cwd=None, term=None):
    env = dict(os.environ, CLAUDE_CONFIG_DIR=os.path.join(tmp, "claude"))
    if term:
        env["TERM"] = term
    env.pop("INSTALL_SHELL_SELECTION", None)
    if not routed:
        env["INSTALL_SHELL_SELECTION"] = "1"
    if path:
        env["PATH"] = path + os.pathsep + env["PATH"]
    feed = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    done = subprocess.run(argv, cwd=cwd, **feed, stdout=subprocess.PIPE,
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


def after_menu(lines):
    """The lines that follow the numbered menu; all of them where no menu was drawn.
    PowerShell echoes its prompt in front of the first of them."""
    for number, line in enumerate(lines):
        if line.strip() in MENU_END:
            rest = [re.sub(r"^\s*Select \[D\]:\s?", "", text) for text in lines[number + 1:]]
            return rest
    return lines + ["<no numbered menu>"]


def keyboard(item, how):
    """How an answer reaches the menu: on stdin, with the picker refused."""
    if item.get("answer") is None:
        return how
    return dict(how, stdin=(item["answer"] + "\n").encode(), term="dumb")


def run_sh(bash, item, tmp, script=SH, **how):
    argv = [bash, script, "--dry-run"]
    argv += ["--non-interactive"] * (item.get("answer") is None)
    argv += ["--all"] * item["all"] + ["--skip-bootstrap"] * item["narrow"]
    if item["select"]:
        argv += ["--select", item["select"]]
    for key, spec in item["groups"].items():
        argv += [GROUP_FLAGS[key][0], spec]
    code, out, err = run(argv, tmp, **keyboard(item, how))
    out = without_ending(out)
    if item.get("answer") is not None:
        out = after_menu(out)
    return {"exit": code, "stdout": out, "stderr": err}


def run_ps1_whole(shell, item, tmp, script=PS1, **how):
    menu = item.get("answer") is not None
    argv = [shell, "-NoProfile"] + ["-NonInteractive"] * (not menu)
    argv += ["-ExecutionPolicy", "Bypass", "-File", script, "-DryRun"]
    argv += ["-NonInteractive"] * (not menu)
    argv += ["-All"] * item["all"] + ["-SkipBootstrap"] * item["narrow"]
    if item["select"]:
        argv += ["-Select", item["select"]]
    for key, spec in item["groups"].items():
        argv += ["-" + GROUP_FLAGS[key][1], spec]
    code, out, err = run(argv, tmp, **keyboard(item, how))
    out = without_ending(out)
    if menu:
        out = after_menu(out)
        # Read-Host echoes a redirected answer on a line of its own.
        if out[:1] == [item["answer"]]:
            out = out[1:]
    return {"exit": code, "stdout": out, "stderr": err}


def run_ps1_cases(shell, cases, tmp):
    """The .ps1's own selection code, every case in one process."""
    driver, wanted, got = (os.path.join(tmp, name) for name in ("d.ps1", "in.json", "out.json"))
    rows = [dict({GROUP_FLAGS[key][1]: spec for key, spec in item["groups"].items()},
                 name=str(number), select=item["select"], all=item["all"], narrow=item["narrow"],
                 answer=item.get("answer"))
            for number, (name, item) in enumerate(cases.items())]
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
    # By number: PowerShell reads two names that differ only in case as one key.
    return {name: {"exit": 0, "stderr": [], "stdout": results[str(number)]
                   if item.get("answer") is None else after_menu(results[str(number)])}
            for number, (name, item) in enumerate(cases.items())}


def module(text):
    names = {"__name__": "installer_selection"}
    exec(compile(text, MODULE, "exec"), names)  # pylint: disable=exec-used
    return types.SimpleNamespace(**names)


def planned(loaded, installer, item):
    planner = loaded.load(installer)
    if item.get("answer") is None:
        planner.select(item["groups"], item["all"], item["select"], item["narrow"])
    else:
        # The group's own lines are printed above the menu, so only its ticks stay.
        for group in planner.catalogue.groups:
            if item["groups"].get(group.menu_key):
                planner.expand_group(group, item["groups"][group.menu_key])
        planner.lines.clear()
        planner.answer(item["answer"], item["narrow"])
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
        menu_copy = keyboard_clone(tmp, "reference", source())[SH]
        with ThreadPoolExecutor(4) as pool:
            jobs = [(name, item, pool.submit(
                run_sh, bash, item, tmp, SH if item.get("answer") is None else menu_copy))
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


MARK = "ROUTED-BY-THE-MODULE"
SELECT_LINE = "        planner.select(specs, args.all, args.select, args.skip_bootstrap)\n"
ANSWER_LINE = "        planner.answer(args.answer, args.skip_bootstrap)\n"
SAY_MARK = f'        planner.say("{MARK}")\n'
TTY_TEST = b"\nif [ -t 0 ]; then\n  TTY_FD=0\n"
ROUTE_CASE = case("cli,nope", own_skills="drata", community="none")


def clone(tmp, name, module_text, marketplace=True):
    """A copy of both installers laid out as in this repository, with its own module."""
    base = os.path.join(tmp, "clone-" + name)
    os.makedirs(os.path.join(base, "scripts"))
    for installer in (SH, PS1):
        shutil.copy(installer, os.path.join(base, "scripts"))
    if module_text is not None:
        with open(os.path.join(base, "scripts", "installer_selection.py"), "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write(module_text)
    if marketplace:
        os.makedirs(os.path.join(base, ".claude-plugin"))
        with open(os.path.join(base, ".claude-plugin", "marketplace.json"), "w",
                  encoding="utf-8") as handle:
            handle.write("{}")
    return {installer: os.path.join(base, "scripts", os.path.basename(installer))
            for installer in (SH, PS1)}


def keyboard_clone(tmp, name, module_text, marketplace=True):
    """A clone whose .sh takes a piped stdin for a terminal, so an answer can be typed
    at its numbered menu. That one test is all that differs from the shipped file."""
    copies = clone(tmp, "typed-" + name, module_text, marketplace)
    with open(copies[SH], "rb") as handle:
        text = handle.read()
    if text.count(TTY_TEST) != 1:
        raise RuntimeError("the .sh's terminal test has moved")
    with open(copies[SH], "wb") as handle:
        handle.write(text.replace(TTY_TEST, b"\nif true; then\n  TTY_FD=0\n"))
    return copies


def check_typed_routing(tmp, report, found):
    """The same route for an answer typed at the numbered menu."""
    text = source()
    report.check("routing: the line an answer's mark hangs on", text.count(ANSWER_LINE) == 1)
    marked = text.replace(ANSWER_LINE, ANSWER_LINE + SAY_MARK)
    damaged = {
        "no module beside the installer": keyboard_clone(tmp, "nomodule", None),
        "not a clone of this repository": keyboard_clone(tmp, "bare", marked, marketplace=False),
        "the module fails": keyboard_clone(tmp, "fails",
                                           marked.replace('print("end")', "return 1")),
        "the plan is cut short": keyboard_clone(tmp, "short",
                                                marked.replace('print("end")', "pass")),
        "a row the installer lacks": keyboard_clone(
            tmp, "row", marked.replace('print("end")', 'print("row\\tnope\\nend")')),
    }
    good = keyboard_clone(tmp, "good", marked)
    # The module's catalogue ticks, applied over the ones the person made.
    wiping = keyboard_clone(tmp, "picks", marked.replace("picks=args.answer is None", "picks=True"))
    stubs = broken_python(os.path.join(tmp, "typed"))
    item = typed("own-skills,cli,nope")
    for label, installer, start in route_runners(tmp, report):
        shell = start(item, good[installer])
        got = start(item, good[installer], routed=True)
        report.check(f"[{label}] typed, routed: the module settles it",
                     got["stdout"].count(MARK) == 1
                     and [line for line in got["stdout"] if line != MARK] == shell["stdout"]
                     and got["stderr"] == shell["stderr"], f"{got}\n       shell {shell}")
        got = start(item, wiping[installer], routed=True)
        report.check(f"[{label}] typed, sabotage: pick records wipe the group ticks",
                     [line for line in got["stdout"] if line != MARK] != shell["stdout"], got)
        report.check(f"[{label}] typed, not routed: INSTALL_SHELL_SELECTION=1",
                     MARK not in shell["stdout"], shell)
        got = start(item, good[installer], routed=True, path=stubs)
        report.check(f"[{label}] typed, not routed: no Python that runs", got == shell, got)
        renamed = os.path.join(os.path.dirname(good[installer]),
                               "renamed" + os.path.splitext(installer)[1])
        shutil.copy(good[installer], renamed)
        got = start(item, renamed, routed=True)
        report.check(f"[{label}] typed, not routed: the installer under another name",
                     MARK not in got["stdout"] and got["exit"] == 0, got)
        for what, answer in (("a quote", 'cli,"x"'), ("a star", "cli,*"), ("a leading zero", "08"),
                             ("a very long number", "9" * 20), ("non-ASCII", "cli,\u00e9")):
            got = start(typed(answer), good[installer], routed=True)
            own = start(typed(answer), good[installer])
            report.check(f"[{label}] typed, not routed: {what}",
                         MARK not in got["stdout"] and got == own, f"{got}\n       shell {own}")
        for what, copies in damaged.items():
            got = start(item, copies[installer], routed=True)
            report.check(f"[{label}] typed, not routed: {what}", got == shell, got)
        # Each kind of answer applied for real, on the marked copy.
        references = {name: result for runner, _, name, _, result in found if runner == label}
        for answer, narrow in (("", False), ("ALL", True), ("n", False), ("1,3,7-9", False),
                               ("3-1", False), ("strix,nope", False), ("0,99", False)):
            name = f"typed {answer!r}{' narrowed' * narrow}"
            got = start(CASES[name], good[installer], routed=True)
            # The .ps1 has no whole-script reference run here: ask its own code now.
            want = references.get(name) or start(CASES[name], good[installer])
            report.check(f"[{label}] routed: {name}",
                         got["stdout"].count(MARK) == 1 and want == dict(
                             got, stdout=[line for line in got["stdout"] if line != MARK]),
                         f"routed {got}\n       shell {want}")


def broken_python(tmp):
    """A directory whose python3, python and py all fail, as a Store alias does."""
    stubs = os.path.join(tmp, "no-python")
    os.makedirs(stubs)
    for name in ("python3", "python", "py"):
        for file, text in ((name, "#!/bin/sh\nexit 9\n"), (name + ".cmd", "@exit /b 9\r\n")):
            with open(os.path.join(stubs, file), "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
            os.chmod(os.path.join(stubs, file), 0o755)
    return stubs


def look_alikes(tmp):
    """A directory laid out like a clone around files named as a piped shell names itself.
    Its module only records that it ran."""
    base = os.path.join(tmp, "look-alikes")
    for part in ("scripts", ".claude-plugin"):
        os.makedirs(os.path.join(base, part))
    here = os.path.join(base, "scripts")
    for name, text in (("bash", ""), ("main", ""), ("install-prerequisites.sh", ""),
                       ("installer_selection.py",
                        "import sys\nopen(sys.argv[0] + '.ran', 'w').close()\n"),
                       (os.path.join("..", ".claude-plugin", "marketplace.json"), "{}")):
        with open(os.path.join(here, name), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    return here


def check_started_without_a_file(tmp, report):
    """Piped to a shell or given to -c, nothing in the current directory is used,
    whatever name the shell was started under."""
    bash = bash_path()
    if not bash:
        return
    here = look_alikes(tmp)
    marker = os.path.join(here, "installer_selection.py.ran")
    with open(SH, "rb") as handle:
        piped = handle.read()
    own = "install-prerequisites.sh"
    starts = (("piped to bare bash", 'exec -a bash "$BASH" -s -- --dry-run {}'),
              (f"piped, $0 = {own}", f'exec -a {own} "$BASH" -s -- --dry-run {{}}'),
              # The script is read by the inner shell: Linux refuses one argument this long.
              (f"bash -c, $0 = {own}",
               f'"$BASH" -c \'eval "$(cat)"\' {own} --dry-run {{}}'),
              # bash 5.3 fills BASH_SOURCE with $0 inside the function.
              (f"eval in a function, $0 = {own}",
               f'"$BASH" -c \'f() {{{{ eval "$(cat)"; }}}}; f "$@"\' {own} --dry-run {{}}'))
    for label, start in starts:
        for flags in ("--all", "--non-interactive", "--select cli"):
            if os.path.exists(marker):
                os.remove(marker)
            code, out, _ = run([bash, "-c", start.format(flags)], tmp,
                               routed=True, stdin=piped, cwd=here)
            ran = os.path.exists(marker)
            report.check(f"[sh] not routed: {label}, {flags}",
                         code == 0 and not ran and any("Will install" in line for line in out),
                         f"exit {code}, module ran: {ran}")


def route_runners(tmp, report):
    """[(label, installer, run(item, script, **how))] for each whole installer that runs here."""
    runners = []
    bash = bash_path()
    if bash:
        runners.append(("sh", SH, lambda item, script, **how:
                        run_sh(bash, item, tmp, script, **how)))
    else:
        report.skip("routing, .sh", "no bash resolves here")
    for shell, path in powershells().items() if WINDOWS else []:
        runners.append((shell, PS1, lambda item, script, path_=path, **how:
                        run_ps1_whole(path_, item, tmp, script, **how)))
    if not WINDOWS:
        report.skip("routing, .ps1", "the whole script starts only on Windows")
    return runners


def check_routing(tmp, report, found):
    """The installers take their selection from the module, in a clone and nowhere else."""
    text = source()
    report.check("routing: the line the marked module hangs on", text.count(SELECT_LINE) == 1)
    marked = text.replace(SELECT_LINE, SELECT_LINE + SAY_MARK)
    damaged = {
        "no module beside the installer": clone(tmp, "nomodule", None),
        "not a clone of this repository": clone(tmp, "bare", marked, marketplace=False),
        "the module fails": clone(tmp, "fails", marked.replace('print("end")', "return 1")),
        "the plan is cut short": clone(tmp, "short", marked.replace('print("end")', "pass")),
        "a row the installer lacks":
            clone(tmp, "row", marked.replace('print("end")', 'print("row\\tnope\\nend")')),
        "a group of the wrong size":
            clone(tmp, "size", marked.replace('print("end")', 'print("pick\\tteam\\t1\\nend")')),
    }
    good = clone(tmp, "good", marked)
    stubs = broken_python(tmp)
    for label, installer, start in route_runners(tmp, report):
        shell = start(ROUTE_CASE, installer)
        got = start(ROUTE_CASE, good[installer], routed=True)
        report.check(f"[{label}] routed: the module settles it",
                     got["stdout"].count(MARK) == 1
                     and [line for line in got["stdout"] if line != MARK] == shell["stdout"]
                     and got["stderr"] == shell["stderr"], f"{got}\n       shell {shell}")
        got = start(ROUTE_CASE, good[installer])
        report.check(f"[{label}] not routed: INSTALL_SHELL_SELECTION=1", got == shell, got)
        got = start(ROUTE_CASE, good[installer], routed=True, path=stubs)
        report.check(f"[{label}] not routed: no Python that runs", got == shell, got)
        unsafe = case('cli,"x"')
        got = start(unsafe, good[installer], routed=True)
        report.check(f"[{label}] not routed: a character the module is not given",
                     MARK not in got["stdout"] and got == start(unsafe, installer), got)
        renamed = os.path.join(os.path.dirname(good[installer]),
                               "renamed" + os.path.splitext(installer)[1])
        shutil.copy(installer, renamed)
        got = start(ROUTE_CASE, renamed, routed=True)
        report.check(f"[{label}] not routed: the installer under another name",
                     MARK not in got["stdout"] and got["exit"] == 0, got)
        # Numbers the two shells and Python read differently stay with the shell code.
        for what, item in (("a leading zero", case("08")), ("a very long number", case("9" * 20))):
            got = start(item, good[installer], routed=True)
            own = start(item, good[installer])
            report.check(f"[{label}] not routed: {what}",
                         MARK not in got["stdout"] and got == own, f"{got}\n       shell {own}")
        for what, copies in damaged.items():
            got = start(ROUTE_CASE, copies[installer], routed=True)
            report.check(f"[{label}] not routed: {what}", got == shell, got)
        # Each kind of record applied for real, on the marked copy so that a silent
        # fall back cannot pass. The rest of CASES is the module against the shell code.
        names = ["defaults", "every group at once", "all wins over select", "narrowed"]
        if label == "sh":
            names += ["narrowed with a group", "group None", "names, one unknown"]
        references = {name: result for runner, _, name, _, result in found
                      if runner in (label, label + ", whole script")}
        with ThreadPoolExecutor(4) as pool:
            jobs = {name: pool.submit(start, CASES[name], good[installer], routed=True)
                    for name in names}
        for name, job in jobs.items():
            got = job.result()
            report.check(f"[{label}] routed: {name}",
                         got["stdout"].count(MARK) == 1 and references[name] == dict(
                             got, stdout=[line for line in got["stdout"] if line != MARK]),
                         f"routed {got}\n       shell {references[name]}")
    bash = bash_path()
    if bash:
        with open(good[SH], "rb") as handle:
            piped = handle.read()
        code, out, _ = run([bash, "-s", "--", "--dry-run", "--non-interactive"], tmp,
                           routed=True, stdin=piped)
        report.check("[sh] not routed: piped to bash", code == 0 and MARK not in out, out[:5])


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
    code, out, _ = command(SH, "--select", "cli", "--plan")
    report.check("command: --plan", code == 0 and out[-1:] == ["end"] and "row\tcli" in out, out)
    code, out, _ = command(SH, "--answer=cli", "--plan")
    report.check("command: --answer plans rows and no picks", (code, out) == (0, ["row\tcli", "end"]),
                 out)
    got = command(SH, "--answer=", "--plan")
    report.check("command: an empty --answer is the defaults",
                 got == (0, command(SH, "--answer=D", "--plan")[1], []), got)
    got = command(SH, "--answer=a", "--all")
    report.check("command: --answer with a flag", got[0] == 2 and not got[1], got)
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
        check_routing(tmp, report, found)
        check_typed_routing(tmp, report, found)
        check_started_without_a_file(tmp, report)
    check_command(report)
    print(f"\ninstaller-selection: {report.passed} passed, {report.failed} failed, "
          f"{report.not_run} not run")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
