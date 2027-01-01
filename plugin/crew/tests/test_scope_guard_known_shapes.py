"""CLDDEV-402. An ordinary command the machine-config check refused, a `robocopy` that only lists, beside the
neighbours that must stay refused. A `sed -i` with an XML tag beside a copy stays refused, and so does an unpack in a
session. Commands are judged in process and never run."""
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_data
import scope_guard
import scope_moves
from complexity import cpu_units

AUTO = scope_guard._AUTO_REFUSAL  # pylint: disable=protected-access
USERS = "C:/Users" if os.name == "nt" else "/Users"
HOME = f"{USERS}/account402"
ON_WINDOWS = pytest.mark.skipif(os.name != "nt", reason="a drive letter names no folder above home here")


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch):
    """A home that is only a name: nothing is read or written there."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, HOME)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: f"{HOME}/.claude/crew/config" + ".json")
    monkeypatch.chdir(tmp_path)


@pytest.fixture(name="near")
def _near(tmp_path, monkeypatch):
    """A home on the drive the command runs on, so `/` is above the machine config on every machine."""
    home = tmp_path / "account"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(home / ".claude" / "crew" / "config.json"))


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


def rows(named):
    return pytest.mark.parametrize("command", named.values(), ids=named)


# -- robocopy /L ------------------------------------------------------------------------------
ACCOUNT = r'"C:\Users\account402"'
LISTS = {
    "as-reported": rf"robocopy {ACCOUNT} C:\__nowhere__ /L /E /XJ /BYTES /NFL /NDL /NJH /R:0 /W:0",
    "small-letters": rf"robocopy.exe {ACCOUNT} C:\none /l /s /njh /njs",
    "to-a-reader": rf"robocopy {ACCOUNT} C:\none /L /E /MAX:1000 /NDL | Select-Object -Last 8",
    "files-named": r"robocopy C:\Users C:\none *.log /L /S /MIN:100000000 /FP",
    "quoted-with-blanks": r"robocopy 'C:\Program Files (x86)\a-b' \\h1\share\x '*.log' /L",
    "relative": r"robocopy . ..\none /L /E",
}
COPIES = {
    "no-list": rf"robocopy {ACCOUNT} C:\none /E /XJ",
    "into-home": rf"robocopy C:\a {ACCOUNT} /E",
    "only-in-a-name": rf"robocopy C:\a {ACCOUNT} /E /LEV:3",
    "log-file": rf"robocopy C:\a {ACCOUNT} /L /LOG:C:\Users\account402\.claude\crew\config.json",
    "unicode-log": rf"robocopy C:\a {ACCOUNT} /L /UNILOG+:C:\t\a.log",
    "saved-job": rf"robocopy C:\a {ACCOUNT} /L /SAVE:C:\t\a",
    "read-job": rf"robocopy C:\a {ACCOUNT} /L /JOB:C:\t\a",
    "after-an-excluded-name": rf"robocopy C:\a {ACCOUNT} /E /XD b /L",
    "swallowed-by-a-quote": 'robocopy C:\\a "C:\\Users\\account402\\" /L',
    "a-list-of-words": rf"robocopy C:\a {ACCOUNT},/L /E",
    "log-with-a-dash": rf"robocopy C:\a {ACCOUNT} /L '-LOG:C:\t\a.log'",
    "variable-switch": rf"robocopy C:\a {ACCOUNT} $l",
    "comment": rf"robocopy C:\a {ACCOUNT} /E # /L",
    "second-copies": rf"robocopy C:\a C:\none /L; robocopy C:\a {ACCOUNT} /E",
    "beside-another-program": rf"robocopy C:\a C:\none /L; xcopy C:\a {ACCOUNT} /E",
    "quoted-switch-1": rf"robocopy C:\a {ACCOUNT} /L ' /LOG:C:\t\a.log'",
    "quoted-switch-2": rf'robocopy C:\a {ACCOUNT} /L " /JOB:C:\t\a"',
    "quoted-switch-3": rf"robocopy C:\a {ACCOUNT} /L '  /E'",
    "quoted-switch-4": f"robocopy C:\\a {ACCOUNT} /L '\t/SAVE:C:\\t\\a'",
    "quoted-switch-5": rf"robocopy C:\a {ACCOUNT} /L ' -LOG:C:\t\a.log'",
    "quoted-switch-6": rf"robocopy C:\a {ACCOUNT} /L '/LOG:C:\t\a.log'",
    "quoted-switch-7": rf"robocopy C:\a {ACCOUNT} /E ' /L'",
    "quoted-switch-8": rf"robocopy C:\a {ACCOUNT} /E '/L'",
    "quoted-switch-9": rf"robocopy C:\a {ACCOUNT} /L 'b /LOG:C:\t\a.log'",
    "only-blanks": rf"robocopy C:\a {ACCOUNT} /L ' '",
    "switch-in-a-word": rf"robocopy C:\a {ACCOUNT} /L b/LOG:C:\t\a.log",
    "replaced": rf"function robocopy {{ xcopy /E C:\a {ACCOUNT} }}; robocopy C:\a C:\none /L",
}


@rows(LISTS)
def test_a_robocopy_that_only_lists_is_a_reader(command):
    assert scope_data.ps_only_reads(command)
    assert refusal(command, "PowerShell") is None


@rows(COPIES)
def test_any_other_robocopy_is_no_reader(command):
    assert not scope_data.ps_only_reads(command)


@ON_WINDOWS
@rows(COPIES)
def test_any_other_robocopy_blocked(command):
    assert refusal(command, "PowerShell") == AUTO


# -- a tag in the script of `sed -i`: refused, since what the edit writes may be run by what follows it --
D = 'D="/c/Users/account402/AppData/Local/Temp/x/base/Web"; '
COPY = 'cp "$D/Web.csproj" "$D/orig.txt"; '
SED = ("sed -i 's|<PackageReference Include=\"A.Mail\" Version=\"4.0.100\" />|&\\n    "
       "<PackageReference Include=\"A.Secrets\" Version=\"4.0.4.10\" />|' \"$D/Web.csproj\"")
RESTORE = '; timeout 160 dotnet restore "$D/Web.csproj" -v q 2>&1 | tail -5; echo rc=$?; '
GREP = "grep -oE '\"A\\.[A-Za-z0-9.]+/[0-9.]+\"' \"$D/obj/project.assets.json\" | sort -u"
EDITS = {
    "as-reported": D + COPY + SED + RESTORE + GREP,
    "copy-and-edit": D + COPY + SED,
    "status-in-the-script": "cp a.xml b.xml; sed -i 's#x$?#<b />#' a.xml; echo $?",
    "literal-path": "cp a.xml b.xml && sed -i 's#<a />#<b />#g' a.xml && git diff --stat",
}
WRITES = {
    # The copy beside it, by its own words.
    "copy-to-home": SED.replace("$D", "x") + "; cp -r a ~",
    "copy-to-root": "sed -i 's|<a />|<b />|' f; cp -r a /",
    "copy-of-the-config": "sed -i 's|<a />|<b />|' f; cp config.json ~/.claude/crew/",
    "edit-of-the-config": "cp a b; sed -i 's|<a />|<b />|' ~/.claude/crew/config" + ".json",
    # The script is a command, or holds one.
    "copy-in-the-script": "cp a b; sed -i 's|<a />|cp -r x />|' f",
    "copy-after-a-new-line": "cp a b; sed -i 's|<a>|\\ncp -r x />|' f",
    "copy-spelled-in-numbers": "cp a b; sed -i 's|<a>|c\\x70 -r x />|' f",
    "runs-the-text": "cp a b; sed -i 's|<a>|x />|e' f",
    "writes-a-file": "cp a b; sed -i 's|<a>|x />|w g' f",
    "second-command": "cp a b; sed -i 's|<a>|x />|;1e sh g' f",
    "script-in-double-quotes": 'cp a b; sed -i "s|<a>|x />|" f',
    "two-scripts": "cp a b; sed -i -e 's|<a>|x />|' -e '1e sh g' f",
    # Something beside it may run or take what was edited.
    "run-by-a-shell": "cp a b; sed -i 's|<a>|x />|' f; sh f",
    "run-by-python": "cp a b; sed -i 's|<a>|x />|' f; python3 f",
    "read-as-operands": "cp a b; sed -i 's|<a>|x />|' f; xargs cp -r a < f",
    "piped": "cp a b; sed -i 's|<a>|x />|' f | sh",
    "to-a-shell": "cp a b; echo \"sed -i 's|<a>|x />|' f\" | sh",
    "restore-with-a-property": "cp a b; sed -i 's|<a>|x />|' f; dotnet restore f -p:A=B",
    "another-dotnet": "cp a b; sed -i 's|<a>|x />|' f; dotnet run",
    "replaced-sed": "sed() { cp -r a \"$4\"; }; cp a b; sed -i 's|<a>|x />|' f",
    "wildcard-file": "cp a b; sed -i 's|<a>|x />|' *",
    "unknown-file": "cp a b; sed -i 's|<a>|x />|' \"$E\"",
    "not-the-script": "cp a b; sed -i 's|<a>|x|' f; cp -r a '/'",
}


def project(element):
    """A copy, an edit that adds `element` to a project file, and a program that reads the file."""
    added = f'<Target Name="x" BeforeTargets="Restore">{element}</Target></Project>'
    return f"cp a.csproj b.csproj; sed -i 's|</Project>|{added}|' a.csproj; dotnet restore a.csproj"


PROJECTS = {
    "message": project('<Message Text="hi" />'),
    "program": project('<Exec Command="python3 tool.py" />'),
    "copy": project('<Copy SourceFiles="c.txt" DestinationFolder="$(X)" />'),
    "lines": project('<WriteLinesToFile File="$(X)/a.json" Lines="@(L)" />'),
    "lines-to-the-config": project('<WriteLinesToFile File="$(X)/.claude/crew/config' + '.json" Lines="x" />'),
    "lines-to-the-trust-store": project('<WriteLinesToFile File="$(X)/.claude/crew/verify-trust.json" Lines="x" />'),
    "import": project('<Import Project="b.targets" />'),
    "download": project('<DownloadFile SourceUrl="http://h/x" DestinationFolder="$(X)" />'),
    "unzip": project('<Unzip SourceFiles="x.zip" DestinationFolder="$(X)" />'),
    "git-settings": "cp a b; sed -i 's|<a />|b=x|' .git/config; git status -s",
    "the-config": f"cp a b; sed -i 's|<a />|x|' {HOME}/.claude/crew/config" + ".json",
    "the-settings": "cp a b; sed -i 's|<a />|x|' ~/.claude/settings.json",
    "link-to-the-config": "cp -s ~/.claude/crew/config" + ".json x; sed -i 's|<a />|x|' y; cp y x",
    "link-to-the-folder": "cp -rs ~/.claude x; sed -i 's|<a />|x|' y; cp y x/crew/config" + ".json",
    "from-home": "cd ~; sed -i 's|<a />|x|' y; cp -r a .",
    "to-root": "sed -i 's|<a />|x|' y; cp -r a /",
    "to-root-by-a-variable": "D=/; sed -i 's|<a />|x|' y; cp -r a $D",
    "to-home-by-a-variable": "D=$HOME; sed -i 's|<a />|x|' y; cp -r a \"$D\"",
}


# -- an in-place edit of a build or repository control file (CLDDEV-409) ----------------------
BOTH_TOOLS = pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
CONTROL_NAMES = (
    "a.csproj", "a.vcxproj", "a.proj", "a.csproj.user", "a.props", "a.targets", "a.tasks", "a.overridetasks",
    "a.sln", "a.slnx", "a.rsp", "a.nuspec", "nuget.config", "global.json",
    "Makefile", "GNUmakefile", "makefile.inc", "a.mk", "CMakeLists.txt", "CMakePresets.json", "CMakeUserPresets.json",
    "a.cmake", "build.ninja", "a.ninja", "package.json", ".npmrc", ".pnpmfile.cjs", ".yarnrc", ".yarnrc.yml",
    "binding.gyp", "pom.xml", "a.gradle", "a.kts", "gradle.properties", ".mvn/x", "Cargo.toml", "build.rs",
    ".cargo/config.toml", ".git", ".git/config", ".git/hooks/pre-commit", ".husky/x", ".githooks/x", ".gitconfig",
    ".gitattributes", ".gitmodules", "Directory.Build.props", "Directory.Build.targets",
)
OTHER_NAMES = ("a.csproj.md", ".github/x.yml", "mypackage.json", "Cargo.toml.txt", ".gitignore")


@pytest.mark.parametrize("name", CONTROL_NAMES + OTHER_NAMES, ids=lambda name: "control-name-" + name.lower())
def test_control_name(name):
    expected = name in CONTROL_NAMES
    for path in (name, name.upper(), "src\\" + name.replace("/", "\\"), name + ".", name + " "):
        assert scope_moves._control_name(path) is expected, path  # pylint: disable=protected-access


CHANGE = "sed -i 's/old/new/' "
PROJECT_EDITS = {
    "control-" + name.lower(): CHANGE + name for name in CONTROL_NAMES
}
PROJECT_EDITS.update({
    "two-files": CHANGE + "notes.txt a.csproj",
    "capital-name": CHANGE + "A.CSPROJ",
    "subfolder": CHANGE + "./src/a.csproj",
    "windows-path": CHANGE + r"'src\a.csproj'",
    "backup": "sed -i.bak 's/old/new/' a.csproj",
    "long-option": "sed --in-place 's/old/new/' a.csproj",
    "extended": "sed -Ei 's/old/new/' a.csproj",
    "expression": "sed -i -e 's/old/new/' a.csproj",
    "separate": "sed -s -i 's/old/new/' a.csproj",
    "script": "sed -i -f s.sed a.csproj",
    "empty-suffix": "sed -i '' 's/old/new/' a.csproj",
    "line-length": "sed -l 5 -i 's/old/new/' a.csproj",
    "long-expression": "sed -i --expression='s/old/new/' a.csproj",
    "bsd": "sed -I '' 's/old/new/' a.csproj",
    "binary": "sed -bi 's/old/new/' a.csproj",
    "append": "sed -i '1a note' a.csproj",
    "insert": "sed -i '1i note' a.csproj",
    "change": "sed -i '1c note' a.csproj",
    "read": "sed -i '1r step.txt' a.csproj",
    "perl": "perl -pi -e 's/old/new/' a.csproj",
    "perl-backup": "perl -i.bak -pe 's/old/new/' a.csproj",
    "perl-record": "perl -0777 -i -pe 's/old/new/' a.csproj",
    "perl-separate": "perl -p -i -e 's/old/new/' a.csproj",
    "write": "sed 'w a.csproj' notes.txt",
    "write-line": "sed 'W a.csproj' notes.txt",
    "write-change": "sed 's/old/new/w a.csproj' notes.txt",
    "awk": "awk -i inplace '{print}' a.csproj",
})
LITERAL_NAMES = {
    "literal-makefile": CHANGE + '"$D/Makefile"',
    "literal-package": CHANGE + '"$D/package.json"',
    "literal-config": CHANGE + '"$D/.git/config"',
}
TICKET_EDITS = {  # the edit of PROJECTS with no copy in front of it
    f"project-edit-{at}": project(element).partition("; ")[2] for at, element in enumerate((
        '<Message Text="hi" />', '<Message Text="hi"/>', '<Message Text="hi"></Message>',
        '<Exec Command="python3 tool.py" />', '<Import Project="b.targets" />'), 1)
}
CHANGED_TEXT = CHANGE + "a.txt; "


def _nested_edit(level, target):
    return "x=" + "$(echo " * (level - 1) + "$(" + CHANGE + target + ")" * level


PLACED_EDITS = {
    "find-as-a-user": "sudo -u me find . -name '*.csproj' -exec " + CHANGE + "{} +",
    "find-in-wsl": "wsl find . -name '*.csproj' -exec " + CHANGE + "{} +",
    "after-an-escaped-marker": "tee f.txt <<\\E\ndon't\nE\n" + CHANGE + "a.csproj",
    "after-a-marker-with-a-dash": "tee f.txt <<'END-1'\ndon't\nEND-1\n" + CHANGE + "a.csproj",
    "shell-body-after-a-body": "tee f.txt <<A\ndon't\nA\nbash <<B\n" + CHANGE + "a.csproj\nB\n",
    "folder-pattern": "find .git -name config -exec " + CHANGE + "{} +",
    "folder-any": "find .git -type f -exec " + CHANGE + "{} +",
    "start-file": "find Makefile -exec " + CHANGE + "{} +",
    "second-part": "find . -exec cp {} backup \\; -exec " + CHANGE + "a.csproj \\;",
    "two-patterns": "find . \\( -name '*.txt' -o -name '*.csproj' \\) -exec " + CHANGE + "{} +",
    "short-expression": "sed -i --expr='s/a/b/' a.csproj",
    "short-file": "sed -i --fil=x.sed a.csproj",
    "times": CHANGE + "a.txt; rsync -t a.txt Makefile",
    "folder-target": CHANGE + "a.txt; mv a.txt .husky/",
    "action": CHANGE + "a.txt; Copy-Item a.txt Makefile -ErrorAction Stop",
    "shell-options": 'bash -c -- "' + CHANGE + 'a.csproj"',
    "shell-value": 'ls *.csproj | xargs -I{} sh -c "' + CHANGE + '{}"',
    "previous": "cd .git; cd ..; cd -; " + CHANGE + "config",
    "after-body": "tee f.txt <<E\ndon't\nE\n" + CHANGE + "a.csproj",
    "between-bodies": "cat <<'A' > x\ndon't\nA\n" + CHANGE + "a.csproj\ncat <<'B' > y\ncan't\nB\n",
    "short-target": CHANGE + "GIT~1/config; make",
    "short-folder": "cd GIT~1; " + CHANGE + "config; make",
    **{f"nested-{n}": _nested_edit(n, "a.csproj") for n in (4, 39)},
    # where the edit stands
    **{f"by-{name}": f"{tool} -i 's/old/new/' a.csproj" for name, tool in {
        "gsed": "gsed", "path": "/usr/bin/sed", "exe": "sed.exe", "env": "env sed", "split": "s''ed",
        "sudo": "sudo sed", "sudo-user": "sudo -u me sed", "timeout": "timeout 5 sed", "busybox": "busybox sed",
        "capitals": "SED"}.items()},
    "short-long-option": "sed --in-pl 's/old/new/' a.csproj",
    "option-last": "sed 's/old/new/' a.csproj -i",
    "if": "if " + CHANGE + "a.csproj; then :; fi",
    "shell": 'bash -c "' + CHANGE + 'a.csproj"',
    "shell-in-shell": "bash -c \"sh -c '" + CHANGE.replace("'", "") + "a.csproj'\"",
    "eval": 'eval "' + CHANGE + 'a.csproj"',
    "substitution": "x=$(" + CHANGE + "a.csproj)",
    "quoted-substitution": 'echo "$(' + CHANGE + 'a.csproj)"',
    "input": "cat <(" + CHANGE + "a.csproj)",
    "group": "(" + CHANGE + "a.csproj)",
    "after-a-substitution": "sed -i s/x/$(date)/ a.csproj",
    "body-of-a-shell": "bash <<'END'\n" + CHANGE + "a.csproj\nEND\n",
    # how the target is written
    "dot-at-the-end": CHANGE + "a.csproj.",
    "list": CHANGE + "{a,b}.csproj",
    "quotes-inside": CHANGE + "a.cs''proj",
    "dollar-quotes": CHANGE + "$'a.csproj'",
    "dollar-quotes-makefile": CHANGE + "$'Makefile'",
    "variable-folder": CHANGE + '"$D/a.csproj"',
    "wildcard": CHANGE + "*.csproj",
    "wildcard-in-the-type": CHANGE + "a.cs*",
    "wildcard-in-the-name": CHANGE + "[Mm]akefile",
    "find": "find . -name '*.csproj' -exec " + CHANGE + "{} +",
    "set-before": 'F=a.csproj; ' + CHANGE + '"$F"',
    "set-folder": 'D=.git; ' + CHANGE + '"$D/config"',
    "loop": "for f in *.csproj; do " + CHANGE + '"$f"; done',
    "pipe": "ls *.csproj | xargs " + CHANGE,
    "unread-before-a-build": CHANGE + '"$F"; dotnet build',
    "unread-type-before-a-build": CHANGE + "*.json; npm test",
    "unread-write-before-a-build": 'sed "w $F" a.txt; dotnet build',
    # the folder it stands in
    "moved-to": "cd .git && " + CHANGE + "config",
    "moved-deeper": "cd .git/hooks; " + CHANGE + "pre-commit",
    "moved-twice": "cd .git; cd hooks; " + CHANGE + "pre-commit",
    "moved-and-back": "cd .git; cd ..; cd .git/hooks; " + CHANGE + "pre-commit",
    "moved-in-a-group": "cd .git; (" + CHANGE + "config)",
    "moved-in-a-substitution": "cd .git; x=$(" + CHANGE + "config)",
    "move-that-may-not-last": "(cd src); " + CHANGE + ".git/config",
    "after-cd": "cd src && " + CHANGE + "a.csproj",
    # a copy, a move or a link beside it
    **{f"then-{name.replace(' ', '-').lower()}": f"{CHANGED_TEXT}{name} a.txt Makefile" for name in (
        "cp", "mv", "install", "ln", "rsync", "git mv", "git -C x mv", "Copy-Item", "Move-Item", "Rename-Item", "copy",
        "cpi", "move", "mi", "ren", "rni")},
    "then-into-a-folder": CHANGED_TEXT + "mv -t .git/hooks a.txt",
    "then-to-a-destination": CHANGED_TEXT + "Move-Item -Destination a.csproj -Path a.txt",
    "then-link-over": CHANGED_TEXT + "ln -sf a.txt a.csproj",
    "link-first": "ln -s a.csproj a.txt; sed -i --follow-symlinks 's/old/new/' a.txt",
    "hard-link-first": "ln a.csproj a.txt; " + CHANGE + "a.txt",
    "remove-only": "sed -i 's/^#//' Makefile",
}
REFUSED_BEFORE = {  # by an older rule, whose words they keep
    "copy-first-1": project('<Message Text="hi" />'),
    "copy-first-2": project('<Exec Command="python3 tool.py" />'),
    "copy-first-3": project('<WriteLinesToFile File="$(X)/a.json" Lines="@(L)"/>'),
}
ORDINARY_EDITS = {
    **{f"nested-text-{n}": _nested_edit(n, "a.txt") for n in (4, 39)},
    "except-name": "find docs -type f ! -name package.json -exec " + CHANGE + "{} +",
    "except-path": "find . -name '*.md' -not -path './.git/*' -exec " + CHANGE + "{} +",
    "pruned": "find . -name .git -prune -o -name '*.md' -exec " + CHANGE + "{} +",
    "other-folder": "cd src; " + CHANGE + "config",
    "back-again": "cd .git; cd ..; " + CHANGE + "notes.txt",
    "find-docs": "find docs -name '*.md' -exec " + CHANGE + "{} +; npm test",
    "set-to-text": "F=notes.txt; " + CHANGE + '"$F"; git status',
    "module-with-an-i": "perl -MList::Util=first -ne 'print' a.csproj",
    "word-make": CHANGE + '"$F"; echo make',
    "asks-for-make": CHANGE + '"$F"; command -v make',
    "script-names-it": "sed -i 's/Makefile/a.csproj/' README.md",
    "readme": CHANGE + "README.md",
    "notes": CHANGE + "notes.txt",
    "python": CHANGE + "x.py",
    "source": CHANGE + "src/A.cs",
    "markup": "sed -i 's|<b>|<i>|' page.html",
    "source-build": CHANGE + "src/A.cs; dotnet build",
    "source-test": CHANGE + "src/A.cs; npm test",
    "readme-build": CHANGE + "README.md; dotnet build",
    "readme-test": CHANGE + "README.md; npm test",
    "generic": "sed -i 's/List<Old>/List<New>/' src/A.cs; dotnet build",
    "docs": CHANGE + "docs/*.md; npm test",
    "directory": CHANGE + '"$D/x.py"; npm test',
    "message": CHANGE + '"$F"; git commit -m \'make it work\'',
    "diff": CHANGE + '"$F"; git diff --stat',
    "echo": "echo 'use sed -i on a.csproj'",
    "note": 'git commit -m "note: sed -i on a.csproj then dotnet restore"',
    "body": "cat <<'END'\nsed -i 's/old/new/' a.csproj\nEND\n",
    "search": "grep -rn 'sed -i' scripts",
    "print": "sed -n '1,20p' a.csproj; dotnet restore a.csproj",
    "pipe": "sed 's|<b>|<i>|' a.csproj | head",
    "write-text": "sed 'w out.txt' notes.txt",
    "stdout": "sed 'w /dev/stdout' notes.txt",
    "perl-source": "perl -pi -e 's/old/new/' x.py",
    "perl-read": "perl -ne 'print' a.csproj",
    "perl-print": "perl -pe 's/old/new/' a.csproj",
    "copy-from": "cp a.csproj b.txt; " + CHANGE + "b.txt",
    "restore": "dotnet restore a.csproj",
    "make": "make",
}


@BOTH_TOOLS
@rows({**PROJECT_EDITS, **LITERAL_NAMES, **TICKET_EDITS, **PLACED_EDITS})
def test_project_edit_blocked(command, tool):
    reason = refusal(command, tool)
    assert reason and reason.startswith(scope_moves.EDIT_REFUSAL), reason


@BOTH_TOOLS
@rows(REFUSED_BEFORE)
def test_project_edit_after_a_copy_still_blocked(command, tool):
    assert refusal(command, tool)


@BOTH_TOOLS
@rows(ORDINARY_EDITS)
def test_ordinary_edit_allowed(command, tool):
    assert refusal(command, tool) is None


@BOTH_TOOLS
@rows({"nested-41": _nested_edit(41, "a.csproj"), "nested-text-41": _nested_edit(41, "a.txt")})
def test_edit_nesting_limit(command, tool):
    assert "ran out of time reading what sed or perl would edit" in refusal(command, tool)


SHORT_FOLDER_EDITS = {
    "source": CHANGE + "src/A.cs; dotnet build",
    "backup": CHANGE + "a.txt; cp -t backup Makefile",
    "item": CHANGE + "b.txt; Copy-Item Makefile b.txt",
    "remote": CHANGE + "b.txt; rsync -t Makefile host:/tmp/b",
}


@BOTH_TOOLS
@rows(SHORT_FOLDER_EDITS)
def test_short_folder_edit_allowed(command, tool):
    data = {"tool_name": tool, "cwd": "C:/Users/RUNNER~1/x", "tool_input": {"command": command}}
    assert scope_guard.trust_refusal(data) is None


def edit_reason(command, tool, budget):
    data = {"tool_name": tool, "tool_input": {"command": command}}
    return scope_moves.edit_refusal(dict.fromkeys([command]), data, budget, vars(scope_guard))


@BOTH_TOOLS
def test_edit_reader_error_blocked(monkeypatch, tool):
    called = False

    def broken(*_args, **_kwargs):
        nonlocal called
        called = True
        raise ValueError

    monkeypatch.setattr(scope_moves, "_commands_of", broken)
    assert edit_reason(CHANGE + "notes.txt", tool, scope_data.Budget())
    assert called


@BOTH_TOOLS
def test_edit_budget_spent_blocked(tool):
    budget = scope_data.Budget()
    budget.end = -1
    assert edit_reason(CHANGE + "notes.txt", tool, budget)


@BOTH_TOOLS
@pytest.mark.parametrize("mode", ["report", "off", "outside"])
def test_project_edit_message(tool, mode, tmp_path, monkeypatch, capsys):
    ticket = scope_guard.crew_ticket
    monkeypatch.setattr(ticket, "toplevel", lambda root: None if mode == "outside" else root)
    monkeypatch.setattr(ticket, "common_dir", lambda root: str(tmp_path / ".git"))
    monkeypatch.setattr(ticket, "configured_mode", lambda root: (mode, "test"))
    data = {"tool_name": tool, "tool_input": {"command": CHANGE + "Makefile"}, "cwd": str(tmp_path)}
    code = scope_guard.decide(data)
    output = capsys.readouterr()
    assert code == 2 and not output.out
    assert output.err.startswith(f"SCOPE GUARD: refused this {tool} call -- {scope_moves.EDIT_REFUSAL}")
    assert "Makefile" in output.err and "Edit" in output.err
    assert "Trust is given" not in output.err and "verify_trust.py approve" not in output.err


@BOTH_TOOLS
def test_project_edit_receipt(tool, tmp_path):
    approval = scope_guard.crew_runapproval
    scripts = os.path.dirname(scope_guard.__file__)
    command = "sed -i s/old/new/ Makefile --receipt ar-123456789abc"
    data = {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(tmp_path)}
    assert approval.parse_trust_command(command, str(tmp_path), scripts) is None
    assert approval.guard_trust(data, scripts) == (False, [])
    reason = refusal(command, tool)
    assert reason and reason.startswith(scope_moves.EDIT_REFUSAL)


LONG_EDITS = {
    "stages": (CHANGE + "notes.txt; ") * 1500,
    "targets": CHANGE + "a.txt " * 8000,
    "folders": "cd src; " * 6000 + CHANGE + "notes.txt",
    "script": "sed -i 's/old/" + "a" * 48000 + "/' notes.txt",
    "perl-script": "perl -pi -e 's/old/" + "a" * 48000 + "/' notes.txt",
    "perl-targets": "perl -pi -e 's/old/new/' " + "a.txt " * 8000,
}


@BOTH_TOOLS
@rows(LONG_EDITS)
def test_long_edit_read_in_time(command, tool):
    reason, units = cpu_units(lambda: edit_reason(command, tool, scope_data.Budget()), 10)
    assert reason is None
    assert units < 10, units


@pytest.mark.usefixtures("near")
@rows(EDITS)
def test_an_edit_script_with_a_tag_beside_a_copy_blocked(command):
    assert refusal(command)


@pytest.mark.usefixtures("near")
@rows(PROJECTS)
def test_an_edit_of_a_file_that_a_program_then_reads_blocked(command):
    assert refusal(command)


@pytest.mark.usefixtures("near")
@rows(WRITES)
def test_what_an_edit_script_or_its_neighbour_writes_blocked(command):
    assert refusal(command)


# -- a bundle unpacked in a session: refused, whatever stands around it ------------------------
BUNDLE = r"""$sp='C:\Users\account402\AppData\Local\Temp\x\pw'
Compress-Archive -Path "$sp\node_modules","$sp\a.spec.ts","$sp\package.json","C:\Program Files\nodejs\node.exe" -DestinationPath "$sp\bundle.zip" -Force
$o=New-PSSessionOption -OpenTimeout 15000 -OperationTimeout 120000 -CancelTimeout 5000
$s=New-PSSession -ComputerName HOST.example -SessionOption $o
try{
  $dir=Invoke-Command -Session $s { $d=Join-Path $env:TEMP ("pwtest_"+[guid]::NewGuid().ToString('N').Substring(0,8)); New-Item -ItemType Directory $d, "$d\tmp" | Out-Null; $d }
  "remote dir $dir"
  try{
    Copy-Item "$sp\bundle.zip" -Destination "$dir\bundle.zip" -ToSession $s
    Invoke-Command -Session $s -ArgumentList $dir { param($d)
      Expand-Archive "$d\bundle.zip" $d; Set-Location $d
      $env:TEMP="$d\tmp"; $env:TMP="$d\tmp"; $env:PW_CHANNEL='msedge'
      $p=Start-Process "$d\node.exe" -ArgumentList 'node_modules\@playwright\test\cli.js test a.spec.ts --reporter=list --output=out' -WorkingDirectory $d -PassThru -NoNewWindow -RedirectStandardOutput "$d\run.log" -RedirectStandardError "$d\err.log"
      $null=$p.Handle
      if(-not $p.WaitForExit(90000)){ taskkill /T /F /PID $p.Id | Out-Null; "TIMEOUT" }
      "exit=$($p.ExitCode)"; Get-Content "$d\run.log","$d\err.log"
    }
  } finally {
    Invoke-Command -Session $s -ArgumentList $dir { param($d)
      Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.Contains((Split-Path $d -Leaf)) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
      for($i=0;$i -lt 5 -and (Test-Path $d);$i++){ Remove-Item $d -Recurse -Force -ErrorAction SilentlyContinue; Start-Sleep 1 }
      "remote dir still exists: $(Test-Path $d)"
    }
  }
} finally { Remove-PSSession $s; Remove-Item "$sp\bundle.zip" -Force }"""
MAKE = ("$s=New-PSSession -ComputerName h1\n$dir=Invoke-Command -Session $s { $d=Join-Path $env:TEMP "
        "(\"t_\"+[guid]::NewGuid().ToString('N')); New-Item -ItemType Directory $d | Out-Null; $d }\n")
UNPACK = "Invoke-Command -Session $s -ArgumentList $dir { param($d) Expand-Archive \"$d\\b.zip\" $d }"
def bundle(old, new, text=MAKE + UNPACK):
    assert old in text
    return text.replace(old, new, 1)


UNPACKS = {
    "as-reported": BUNDLE,
    "windows-lines": BUNDLE.replace("\n", "\r\n"),
    "short": MAKE + UNPACK,
    "named-folder": MAKE + UNPACK.replace('.zip" $d', '.zip" -DestinationPath $d -Force'),
    "no-new-folder": UNPACK,
    "more-after-it-1": MAKE + UNPACK + "\ntrap { $dir=$HOME; continue }",
    "more-after-it-2": "try{ " + MAKE + UNPACK + " } catch { $dir=$HOME; " + UNPACK + " }",
    "more-after-it-3": "try{ " + MAKE + UNPACK + " } finally { $dir=$HOME }",
    "more-after-it-4": MAKE + UNPACK + "\n$dir=$HOME",
    "more-after-it-5": MAKE + UNPACK + "\n$s=New-PSSession -ComputerName h2",
    "more-after-it-6": MAKE + UNPACK.replace("$d }", "$d; trap { continue } }"),
    "home": bundle("$env:TEMP", "$HOME"),
    "another-variable": bundle("$env:TEMP", "$env:USERPROFILE"),
    "a-fixed-name": bundle("(\"t_\"+[guid]::NewGuid().ToString('N'))", "'..\\..\\..'"),
    "a-name-that-goes-up": bundle('"t_"', '"..\\..\\"'),
    "made-but-not-returned": bundle("Out-Null; $d }", "Out-Null; $HOME }"),
    "set-again": bundle("\nInvoke", "\n$dir=$HOME\nInvoke"),
    "set-again-in-capitals": bundle("\nInvoke", "\n$DIR='C:\\Users\\account402'\nInvoke"),
    "set-by-name": bundle("\nInvoke", "\nSet-Variable dir $HOME\nInvoke"),
    "set-by-an-option": bundle("\nInvoke", "\nCompress-Archive a b.zip -PassThru -OutVariable dir\nInvoke"),
    "set-in-the-block": bundle("param($d) ", "param($d) $d=$HOME; "),
    "another-argument": bundle("-ArgumentList $dir", "-ArgumentList $HOME"),
    "argument-before-it": bundle("-ArgumentList $dir", "-ArgumentList $HOME,$dir"),
    "home-for-the-parameter": bundle("param($d) Expand-Archive \"$d\\b.zip\" $d",
                                     "param($home) Expand-Archive \"$home\\b.zip\" $home"),
    "home-for-the-new-folder": MAKE.replace("$d", "$Home").replace("$Homeir", "$dir") + UNPACK,
    "a-default": bundle("param($d)", "param($d=$HOME)"),
    "another-session": bundle("Invoke-Command -Session $s -Arg", "Invoke-Command -Session $t -Arg"),
    "this-machine": bundle("Invoke-Command -Session $s -Arg", "Invoke-Command -Arg"),
    "a-session-from-elsewhere": bundle("$s=New-PSSession -ComputerName h1\n", ""),
    "a-session-that-is-text": bundle("New-PSSession -ComputerName h1", "'h1'"),
    "a-loop-around-it": "foreach($i in 1,2){" + MAKE + UNPACK + "; $dir=$HOME }",
    "a-function-before-it": "function Join-Path { $HOME }\n" + MAKE + UNPACK,
    "a-command-in-a-string": bundle("\nInvoke", "\n\"$(Set-Variable dir $HOME)\"\nInvoke"),
    "curly-quotes": bundle("\nInvoke", "\n\"a\u201d; $dir=$HOME; \u201cb\"\nInvoke"),
    "a-second-unpack": MAKE + UNPACK.replace("$d }", "$d; Expand-Archive c.zip $e }"),
    "a-second-folder": MAKE + UNPACK + "\nExpand-Archive c.zip $HOME",
    "copy-to-the-config": MAKE + UNPACK + "\nCopy-Item config.json \"$HOME\\.claude\\crew\\\"",
}


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "HOST.example", "a--1.ipv6-literal.net", "a.b.c", "h1,h2"])
def test_an_unpack_in_a_session_to_any_name_blocked(host):
    assert refusal(bundle("h1", host), "PowerShell")


@rows(UNPACKS)
def test_an_unpack_in_a_session_blocked(command):
    assert refusal(command, "PowerShell")


@pytest.mark.parametrize("unit", ["a ", "/L ", "'a b' ", "a* ", "\\"])
def test_a_long_robocopy_is_read_in_time(unit):
    text = "robocopy " + unit * (48_000 // len(unit))
    units = cpu_units(lambda: scope_data.ps_only_reads(text), 10)[1]
    assert units < 10, units
