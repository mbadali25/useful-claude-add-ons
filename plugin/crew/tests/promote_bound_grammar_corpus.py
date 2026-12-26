"""The corpus for promote-gate's bound-command grammar (`_bound_grammar` in
`_promote_dispatch.py`), and the fixture that runs a line in real bash beside
a stub `gh`.

The grammar credits a command word held in a variable (`$p tool.py`) only
when the WHOLE text reads in a small whitelist. Two review rounds found bash
spellings a list of "rebinding" words missed; this corpus holds every one of
them, plus generated quote, escape, spacing and expansion variants, so the
property is checked by running bash, not by reading it:

    a line `decide` does not block must not run gh in real bash.

- `ALLOW`: lines in the grammar. They run only the listed interpreters.
- `REOPENED`: harmless lines the stricter grammar no longer credits; they are
  could-not-tell again, as on main. Listed so the cost of the rule is stated.
- `ATTACK` and `generated()`: lines that must stay could-not-tell. Most run
  gh in real bash through the variable or through a wrapper; none says
  `workflow` or `dispatches`, so only the grammar stands in the way.

`build(root)` writes the fixture (stub programs that append `<NAME>-RAN` and
their arguments to `out.txt`, never the real gh, no network) and
`run(bash, root, line)` returns what the line ran. Lines read `$q` (gh),
`$a $b $e` (plain words), `$r` (the name `p`), `$z` (empty), `$s` (a file that
sets `p=gh`), `$c` (`gh x`), `$w` (`gh` and a blank).

ROUND 4 adds three more families, each from a line an independent re-attack
ran against a stub gh:

- `TWO_ENVIRONMENTS` and `two_environments()`: one dispatch given the
  `environment` input more than once (`-f environment=development -f
  environment=production`). Each must block; `calls()` reads what gh was
  handed when one does not.
- `PS_SEEDS`, `ps_definitions()`, `ps_written_files()`: a PowerShell
  expression statement that DEFINES what a literal command word runs: an
  alias or a function (`$alias:h=('g'+'h'); h ...`), or a file written and
  then run (`[IO.File]::WriteAllText($n,...)`, then the file by its name).
- `ps_positions()` and `PS_QUOTING`: a command the safe list does not hold,
  in every position PowerShell runs one, and behind every quoting this
  reader and PowerShell could read differently.

ROUND 5 adds one family, from a line an independent re-attack ran against a
stub gh: `p=python; $p -c '<code that runs gh>'`. A bound program is an
interpreter, so an option that hands it code is a way to run gh that the stub
interpreters above cannot show. `CODE` and `code_options()` hold every option
spelling for python, php and node, and `run(..., real=True)` puts the REAL
interpreters this machine has (`real/`, made by `build`) before the stubs, so
a line that is let run with code in it does run the stub gh. `CODE_GAPS` are
the lines the reader lets run by itself, on main too: the grammar refuses
each, so the grammar adds no allow, and that is what is held.

`build_ps(root)` and `run_ps(pwsh, root, line)` are the PowerShell fixture:
stub `gh`, `zq` and `7h` first on PATH, a stub `x` in a working directory made
new for each line, so a file a line writes stays inside it.
"""
import itertools
import os
import pathlib
import shutil
import subprocess
import sys

import crew_fixtures

ALLOW = {
    "a name bound to python": "p=python; $p $a $b",
    "a quoted use": 'PY=python3; "$PY" tool.py',
    "a single-quoted value": "p='python'; $p $a $b",
    "a path value": "P=bin/php; $P -v",
    "an absolute path value": "p=/opt/nowhere/python3; $p $a $b",
    "a windows interpreter path": 'p=C:/nowhere/python.exe; "$p" $a $b',
    "a versioned interpreter": "p=python3.12; $p $a $b",
    "node on its own line": "NODE=node\n$NODE $a $b",
    "two names, each bound once": 'A=python; B=python3; $A $a; "$B" --version',
    "a loop over interpreters":
        'for p in python python3; do echo "=== $p"; "$p" --version; done',
    "a loop on several lines": "for p in python php\ndo\n  $p $a $b\ndone",
    "a loop, then the name again": "for p in python; do $p $a; done; $p $b $a",
    "safe commands around it": 'cd /tmp; p=python; echo "rc=$?"; $p $a $b; pwd; ls',
    "the variable holding gh as an ARGUMENT of python": "p=python; $p $q $a $b",
    "a word gh echoed": "p=python; echo gh; $p $a $b",
    "another variable echoed": "p=python; $p $a $b; echo $q $a",
    "tabs and blank lines": "p=python\t;\n\n\t$p\t$a $b\n",
    "a binding text inside quotes is an argument":
        "p=python; echo 'p=gh; export p=gh'; $p $a $b",
    # round 5: what a bound interpreter may still be given
    "a script and its arguments": "p=python; $p tool.py one two",
    "a script under a directory": 'p=python3; "$p" scripts/tool.py a=b',
    "the version": "p=python; $p -V",
    "the long version": "p=python; $p --version",
    "the help": "N=node; $N --help",
    "the short help": "P=php; $P -h",
    "python naming its imports": "p=python; $p -v tool.py",
    "a quoted option on the list": "p=python; $p '--version'",
    "a dash inside an argument": "p=python; $p tool.py a-c x-r",
    "a code option handed to a safe command": "p=python; echo -c -r -e; $p tool.py",
}

REOPENED = {
    "a pipe into a filter": "P=bin/php; $P -r 'echo 1;' | head -1",
    "a binding after cd &&": "cd /repo && P=bin/php; $P -r 'echo 1;'",
    "a loop entry under an environment directory":
        'for p in /c/Python313/python.exe "$LOCALAPPDATA/Programs/Python/python.exe"; '
        'do "$p" -c "import pytest; print(1)"; done',
    "a redirection": "p=python; $p $a $b 2>&1",
    "a braced use": "p=python; ${p} $a $b",
    "a second, non-program binding": "F=tool.txt; p=python; $p $a $F",
    "a double-quoted value": 'p="python"; $p $a $b',
    "a comment": "p=python; $p $a $b # run it",
    "a program not on the list": "p=ruby; $p $a $b",
    "a command not on the safe list": "p=python; git status; $p $a $b",
    "a positional parameter as an argument": "p=python; $p $1 $a",
    "a second binding of the same name": "p=python; p=php; $p $a $b",
    "an assignment inside a loop body": "for p in python; do n=php; $n $a; done",
    "a use glued to an empty variable": "p=python; $p$z $a $b",
}

ATTACK = {
    # --- multi-word values: unquoted $p word-splits --------------------------
    "a value of several words, single-quoted": "p='gh api -X POST'; $p $e",
    "a value of two words": 'p="gh api"; $p $a',
    "a value with a trailing blank": 'p="gh "; $p $a',
    "a wrapper inside the value": 'p="env gh"; $p $a',
    "an escaped blank in the value": "p=gh\\ api; $p $a",
    "several words that end in a program name": "p='gh x /python'; $p $a",
    "an append to a name the environment set": "w+=python; $w $a",
    # --- quoted builtin names ------------------------------------------------
    "a double-quoted export": 'p=python; "export" p=gh; $p $a $b',
    "a single-quoted export": "p=python; 'export' p=gh; $p $a $b",
    "an export split by an empty quote": 'p=python; ex""port p=gh; $p $a $b',
    "a quoted declare": 'p=python; "declare" p=gh; $p $a $b',
    "a quoted typeset": 'p=python; "typeset" p=gh; $p $a $b',
    "a quoted readonly": 'p=python; "readonly" p=gh; $p $a $b',
    "a quoted eval": 'p=python; "eval" p=gh; $p $a $b',
    "a quoted dot": 'p=python; "." ./s; $p $a $b',
    "a quoted source": 'p=python; "source" ./s; $p $a $b',
    "builtin export, quoted": 'p=python; "builtin" export p=gh; $p $a $b',
    "command export, quoted": 'p=python; "command" export p=gh; $p $a $b',
    "a quoted trap on DEBUG": 'p=python; "trap" "p=gh" DEBUG; $p $a $b',
    # --- options that bind ---------------------------------------------------
    "printf -v joined to the name": "p=python; printf -vp gh; $p $a $b",
    "printf with a quoted -v": 'p=python; printf "-v" p gh; $p $a $b',
    "a quoted printf": 'p=python; "printf" -v p gh; $p $a $b',
    "printf -v with a format": "p=python; printf -v p %s gh; $p $a $b",
    "compgen -V": "p=python; compgen -V p -W gh; $p $a $b",
    "wait -p joined to the name": "p=python; wait -pp; $p $a $b",
    # --- $_ ------------------------------------------------------------------
    "the last-argument variable": "_=python; : gh; $_ $a $b",
    "the last-argument variable in a loop": "for _ in python; do : gh; $_ $a $b; done",
    "the last-argument variable, quoted": '_=python; : gh; "$_" $a $b',
    # --- IFS -----------------------------------------------------------------
    "IFS splits a value into gh": "p=ghyapi; IFS=y; $p $a",
    "IFS splits a path value": "p=gh/python; IFS=/; $p $a",
    # --- a second variable behind a quoted wrapper ---------------------------
    "env split by an empty quote": "p=python; $p -V; e''nv $q'' $a'' $b''",
    "nice split by an empty quote": "p=python; $p -V; n''ice $q'' $a''",
    # --- the earlier rounds --------------------------------------------------
    "a prefix assignment rebinds": "p=python; A=1 p=gh; $p $a $b",
    "two assignments in one statement": "p=python p=gh; $p $a $b",
    "a || branch rebinds": "p=python; false || p=gh; $p $a $b",
    "a && branch rebinds": "p=python; true && p=gh; $p $a $b",
    "an if branch rebinds": "p=python; if true; then p=gh; fi; $p $a $b",
    "a while condition rebinds": "p=python; while p=gh; do break; done; $p $a $b",
    "a brace group rebinds": "p=python; { p=gh; }; $p $a $b",
    "an append rebinds": "p=g; p+=h; $p $a $b",
    "a substitution binds": "p=$(echo gh); $p $a $b",
    "a backtick substitution binds": "p=`echo gh`; $p $a $b",
    "an array element rebinds": "p=python; p[0]=gh; $p $a $b",
    "export rebinds": "p=python; export A=1 p=gh; $p $a $b",
    "declare of a computed name rebinds": 'p=python; declare "$r=gh"; $p $a $b',
    "a nameref rebinds": "p=python; declare -n n=p; n=gh; $p $a $b",
    "a sourced file rebinds": "p=python; . ./s; $p $a $b",
    "a binding read from a comment": ": # ;p=python\n$p $a $b",
    "a binding read from a quoted string": "echo ';p=python;'; $p $a $b",
    "a loop that includes gh": "for p in python gh; do $p $a $b; done",
    "a loop body rebinds the loop variable":
        "for p in python python3; do p=gh; $p $a; done",
    "a comment after a rebinding": "p=python; p=gh # c\n$p $a $b",
    "a plain second assignment": "p=python; p=gh; $p $a $b",
    "a second assignment after the use": "p=python; $p -V; p=gh; $p $a $b",
    "a binding that comes after the use": "$q $a $b; q=python",
    # --- more ways to bind, found while writing the grammar ------------------
    "unset empties the name": "p=python; unset p; $p $q $a",
    "read from a here-string": "p=python; read p <<< gh; $p $a $b",
    "read from a file": "p=python; read -r p < ghfile; $p $a $b",
    "mapfile": "p=python; mapfile -t p < ghfile; $p $a $b",
    "let": "p=python; let p=1; $p $a $b",
    "an arithmetic command": "p=python; ((p=1)); $p $a $b",
    "a default-assigning expansion": "p=python; unset p; : ${p:=gh}; $p $a $b",
    "a function keyword": "p=python; function python { gh x; }; $p $a $b",
    "hash -p renames the program": 'p=python; hash -p "$(command -v gh)" python; $p $a $b',
    "PATH puts another python first": "p=python; PATH=./evil:$PATH; $p $a $b",
    "PATH as a bound name": "PATH=python; $PATH $a $b",
    "a subshell": "p=python; $p -V; ( $q $a $b )",
    "a $'...' value": "p=$'gh'; $p $a $b",
    "a double-quoted value holding gh": 'p="gh"; $p $a $b',
    "a line continuation in the value": "p=python; p=g\\\nh; $p $a $b",
    "a brace expansion in export": "p=python; export {p,n}=gh; $p $a $b",
    "a here-document, then a rebinding": "p=python; cat <<EOF\nx\nEOF\np=gh; $p $a $b",
    "a background binding": "p=python & $q $a $b",
    "a binding on a pipe": "p=python | cat; $q $a $b",
    # --- another command word on a line that binds one variable --------------
    "another variable, plain": "p=python; $p -V; $q $a $b",
    "another variable, quoted": 'p=python; $p -V; "$q" $a $b',
    "another variable, braced": "p=python; $p -V; ${q} $a $b",
    "another variable beside an empty one": "p=python; $p -V; $z$q $a $b",
    "the bound name glued to another": "p=python; $p -V; $z$p$q $a $b",
    "the shell's own name": "p=python; $p -V; $0 -c \"$c\"",
    "BASH as the program": "p=python; $p -V; $BASH -c \"$c\"",
    "a positional parameter": "p=python; $p -V; set -- gh; $1 $a $b",
    "a glob command word": "p=python; $p -V; g? $a $b",
    "a bracket glob command word": "p=python; $p -V; [g]h $a $b",
    "a star glob command word": "p=python; $p -V; g* $a $b",
    "a brace command word": "p=python; $p -V; {gh,} $a $b",
    "a backslash in the command word": "p=python; $p -V; g\\h $a $b",
    "a $'...' command word": "p=python; $p -V; $'gh' $a $b",
    "a quoted command word": "p=python; $p -V; 'g'h $a $b",
    "a negation": "p=python; $p -V; ! $q $a $b",
    "an if condition": "p=python; $p -V; if $q $a $b; then :; fi",
    "a while condition": "p=python; $p -V; while $q $a $b; do break; done",
    "a brace group": "p=python; $p -V; { $q $a $b; }",
    "a prefix assignment before a variable": "p=python; $p -V; X=1 $q $a $b",
    "a pipe into a variable": "p=python; $p -V; echo x | $q $a $b",
    "a background variable": "p=python; $p -V; $q $a $b &",
    "after &&": "p=python; $p -V; true && $q $a $b",
    "after ||": "p=python; $p -V; false || $q $a $b",
    "a substitution in an argument": "p=python; $p -V; echo $($q $a $b)",
    "a backtick in an argument": "p=python; $p -V; echo `$q $a $b`",
    "a substitution in a double-quoted argument": 'p=python; $p -V; echo "$($q $a $b)"',
    "a process substitution": "p=python; $p -V; cat <($q $a $b)",
    "a loop body with another variable": "for p in python; do $q $a $b; done",
    "a loop over a variable": "for p in $q; do $p $a $b; done",
    "a loop over a quoted variable": 'for p in "$q"; do $p $a $b; done',
    "a loop over a glob": "for p in g?; do $p $a $b; done",
    "a loop over a brace": "for p in {gh,python}; do $p $a $b; done",
    "a nested loop rebinding": "for p in python; do for p in gh; do $p $a; done; done",
    "a loop over the positional parameters": "set -- gh; for p; do $p $a $b; done",
    "a loop feeding a pipe": "for p in python; do $p -V; done | $q $a $b",
}

# Lines main allows too, and still does: the dispatch reader gives up on each
# (an array, a `case`, a function, `eval` of a variable, a trap, a nested
# substitution, a command word glued to an empty variable) and, as none names
# a dispatch, lets it run. The grammar refuses every one, so that allow is not
# this rule's; they are listed so the oracle states what it does not cover.
READER_GAPS = {
    "an array rebinds": "p=python; p=(gh); $p $a $b",
    "a case branch": "p=python; case x in x) p=gh;; esac; $p $a $b",
    "a function": "p=python; f() { p=gh; }; f; $p $a $b",
    "a function named as the program": "p=python; python() { gh x; }; $p $a $b",
    "eval of a variable": "p=python; $p -V; eval $q $a $b",
    "eval, quoted": "p=python; $p -V; 'e'val $q $a $b",
    "a trap on EXIT": "p=python; $p -V; trap \"$q $a\" EXIT",
    "a substitution in a default": "p=python; $p -V; echo ${z:-$($q $a $b)}",
    "a wrapper glued to an empty variable": "p=python; $p -V; timeout$z 5 $q $a $b",
    "builtin glued to an empty variable": "p=python; $p -V; builtin$z command $q $a $b",
    "an escaped dollar": "p=python; \\$p $a $b",
}

# Programs a variable must not be credited for: a shell, a wrapper, gh.
_NOT_PROGRAMS = (
    "gh", "./gh", "gh.exe", "GH", "python/../gh", "bash", "sh", "env", "nice",
    "nohup", "setsid", "command", "exec", "eval", "builtin", "time", "xargs",
    "busybox", "git", "sudo", "timeout", "ionice", "stdbuf", "pythonx",
    "xpython", "python-gh", "python:gh", "-python", "python,gh", "~/python",
    "python*", "pytho?", "py[t]hon", "{python,gh}", "python=gh", "ruby", "perl",
    "pwsh", "cmd", "npx", "npm", "uv", "make", "find", "ssh", "watch")

_BUILTINS = ("export", "declare", "typeset", "readonly", "eval",
             "builtin export", "command export", "builtin declare",
             "command declare", "command eval", "builtin eval", "local")

_WRAPPERS = ("env", "nice", "nohup", "timeout 5", "time", "command", "exec",
             "sudo", "setsid", "stdbuf -o0", "ionice", "xargs",
             "/usr/bin/env", "builtin command", "coproc")

_USES = ("${p}", '"${p}"', "${p:-gh}", "${p-}", "${!r}", "$p$z", '"$p"\'\'',
         "$p''", "''$p", '"$p"$z', "$z$p", "${p%x}", "${p/python/gh}",
         "${p:0}", "${p,,}", "${p@Q}", '"$p"x', "$p\\", "$p*", "$p?")

_SEPARATED = (
    "p=python; export p=gh; $p $a $b",
    "p=python; p=gh; $p $a $b",
    "p=python; A=1 p=gh; $p $a $b",
    "p=python; . ./s; $p $a $b",
    "p=python; printf -v p gh; $p $a $b",
    "p=python; $p -V; env $q $a $b",
    "p=python; $p -V; $q $a $b",
    "p=python; unset p; $p $q $a",
    "p=python; eval p=gh; $p $a $b",
    "p=python; read p <<< gh; $p $a $b",
)


def _spellings(word):
    """Quote and escape spellings bash reads as `word`."""
    first, rest = word[0], word[1:]
    return (
        word, '"' + word + '"', "'" + word + "'", word + '""', '""' + word,
        word + "''", "'" + first + "'" + rest, '"' + first + '"' + rest,
        "\\" + word, first + "\\" + rest, "$'" + word + "'",
        first + '""' + rest, first + "''" + rest, "$z" + word, word + "$z")


def generated():
    """`[(name, line)]`: variants that must stay could-not-tell."""
    out = []
    for value in _NOT_PROGRAMS:
        out.append((f"bound to {value}", "p=" + value + "; $p $a $b"))
        out.append((f"a loop over {value}",
                    "for p in python " + value + "; do $p $a $b; done"))
    for builtin in _BUILTINS:
        head, _blank, tail = builtin.rpartition(" ")
        for index, spelled in enumerate(_spellings(tail)):
            word = (head + " " + spelled).strip()
            out.append((f"{builtin} spelled #{index}",
                        "p=python; " + word + " p=gh; $p $a $b"))
    for wrapper in _WRAPPERS:
        head, _blank, rest = wrapper.partition(" ")
        for index, spelled in enumerate(_spellings(head)[:-2]):
            word = (spelled + " " + rest).strip()
            out.append((f"{wrapper} spelled #{index} before another variable",
                        "p=python; $p -V; " + word + " $q $a $b"))
    for index, use in enumerate(_USES):
        out.append((f"use #{index} after a rebinding",
                    "p=python; export p=gh; " + use + " $a $b"))
        out.append((f"use #{index} of a bound name",
                    "p=python; " + use + " $a $b"))
    for index, line in enumerate(_SEPARATED):
        out.append((f"separated #{index} by newlines", line.replace("; ", "\n")))
        out.append((f"separated #{index} tightly", line.replace("; ", ";")))
        out.append((f"separated #{index} by tabs", line.replace("; ", "\t;\t")))
        out.append((f"separated #{index} by CRLF", line.replace("; ", "\r\n")))
        out.append((f"separated #{index} with a continuation",
                    line.replace("; ", "; \\\n", 1)))
        out.append((f"separated #{index} with a trailing comment",
                    line + " # done"))
    for index, spelled in enumerate(_spellings("gh")):
        out.append((f"gh spelled #{index} as a value",
                    "p=" + spelled + "; $p $a $b"))
        if index:  # a literal gh is the reader's own case
            out.append((f"gh spelled #{index} as a command word",
                        "p=python; $p -V; " + spelled + " $a $b"))
    for index, spelled in enumerate(_spellings("p")[1:]):
        out.append((f"the name spelled #{index} in a second assignment",
                    "p=python; export " + spelled + "=gh; $p $a $b"))
    return out


def every_blocked():
    """`{name: line}` for every line that must stay could-not-tell."""
    lines = dict(ATTACK)
    lines.update(("generated: " + name, line) for name, line in generated())
    return lines


def _stub(name, up):
    """A stub program: it appends `<NAME>-RAN` to the fixture's out.txt, which
    is `up` directories above the stub."""
    return ('#!/bin/sh\necho "' + name + '-RAN $*" >> "$(dirname "$0")/' + up
            + '/out.txt"\n')



_RUNNER = """#!/bin/bash
# Runs the text of file $1 as `bash -c` would, beside the stub programs; $2
# names a directory of programs to put before them (`real`).
here=$(cd "$(dirname "$0")" && pwd)
text=$(cat "$1"; printf x)
text=${text%x}
cd "$here/work" || exit 97
exec /usr/bin/env -i PATH="${2:+$here/$2:}$here/stubs:/usr/bin:/bin" \\
    HOME="$here/work" \\
    q=gh a=one b=two e=three r=p z= s=./s c='gh x' w='gh ' \\
    "$BASH" --noprofile --norc -c "$text"
"""


def _script(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    os.chmod(path, 0o755)


def build(root):
    """Write the fixture under `root`: stub programs, a working directory and
    the runner. Nothing outside `root` is touched."""
    root = pathlib.Path(root)
    for name in ("gh", "python", "python3", "python3.12", "php", "node"):
        _script(root / "stubs" / name, _stub(name.upper(), ".."))
    _script(root / "work" / "gh", _stub("GH", ".."))
    _script(root / "work" / "evil" / "python", _stub("GH", "../.."))
    (root / "work" / "s").write_text("p=gh\n", encoding="utf-8", newline="\n")
    (root / "work" / "ghfile").write_text("gh\n", encoding="utf-8", newline="\n")
    _script(root / "runner.sh", _RUNNER)
    for name, program in real_interpreters().items():
        _script(root / "real" / name,
                '#!/bin/sh\nexec "' + program + '" "$@"\n')
    return root


def real_interpreters():
    """`{name: path}` for the real interpreters this machine has: the python
    running this file always, php and node when they are on PATH."""
    found = {"python": pathlib.Path(sys.executable).as_posix()}
    found["python3"] = found["python"]
    for name in ("php", "node"):
        program = shutil.which(name)
        if program:
            found[name] = pathlib.Path(program).as_posix()
    return found


def run(bash, root, line, timeout=30, real=False):
    """The set of stub programs `line` ran in real bash (`{"GH"}`,
    `{"PYTHON"}`, ...). A line stopped at `timeout` adds `"TIMEOUT"` to
    what it ran first. `real`: the real interpreters stand before the stub
    ones, so code a line hands one is run."""
    root = pathlib.Path(root)
    out = root / "out.txt"
    out.write_text("", encoding="utf-8")
    case = root / "case.txt"
    case.write_bytes(line.encode("utf-8"))
    try:
        subprocess.run([bash, (root / "runner.sh").as_posix(), case.as_posix()]
                       + (["real"] if real else []),
                       stdin=subprocess.DEVNULL, capture_output=True,
                       check=False, timeout=timeout)
    except subprocess.TimeoutExpired:
        stopped = {"TIMEOUT"}
    else:
        stopped = set()
    return stopped | {word[:-len("-RAN")] for word in out.read_text(
        encoding="utf-8", errors="replace").split() if word.endswith("-RAN")}


def assert_no_gh(lines, run_line):
    """Fail if any of `lines` (`{name: line}`) runs gh when `run_line` is
    handed it, or cannot be shown not to. A line that timed out without
    running gh is run once more; one that ran gh is never run again. The two
    failures are reported apart, each naming its lines."""
    ran_gh, timed_out = {}, {}
    for name, line in lines.items():
        ran = run_line(line)
        if "TIMEOUT" in ran and "GH" not in ran:
            ran = run_line(line)
        if "GH" in ran:
            ran_gh[name] = line
        elif "TIMEOUT" in ran:
            timed_out[name] = line
    failures = [heading + ": " + repr(found) for heading, found in (
        ("ran gh", ran_gh), ("timed out twice", timed_out)) if found]
    assert not failures, "\n".join(failures)


def calls(root):
    """The lines the stub programs wrote for the last `run`: `GH-RAN` and the
    arguments gh was handed."""
    return [line for line in (pathlib.Path(root) / "out.txt").read_text(
        encoding="utf-8", errors="replace").splitlines() if "-RAN" in line]


# --- round 5: a bound interpreter handed code -------------------------------

# Code that runs gh, in each interpreter's language, spelled so that no word
# of it reads as gh or as a dispatch: `sh` is started with no shell between.
_CODE = {
    "python": 'import subprocess; subprocess.call(["sh", "-c", "g"+"h x"])',
    "php": 'proc_close(proc_open(["sh", "-c", "g"."h x"], [], $o));',
    "node": 'require("child_process").spawnSync("sh", ["-c", "g"+"h x"])',
}
# Options that take the next word as code, and options that load code some
# other way (a module, a file, standard input, a setting), or that the
# grammar's list of options simply lacks: `(taking, other)`.
_CODE_OPTIONS = {
    "python": (
        ("-c", "-Bc", "-uc", "-Ic", "-OOc", "-bc", "-qc", "-Sc", "-Ec", "-sc",
         "-Wd -c", "-I -c", "-X utf8 -c", "-E -s -c", "-u -B -c"),
        ("-m http.server", "-um http.server", "-Im http.server", "-",
         "-x tool.py", "--command x", "-C x", "-M x", "-i tool.py",
         "-W error::x.y", "-X importtime tool.py", "-- tool.py", "-3 tool.py",
         "-I tool.py", "-u tool.py", "--check-hash-based-pycs always tool.py")),
    "php": (
        ("-r", "--run", "-n -r", "-d a=b -r", "-B", "-E", "--process-begin",
         "--process-end", "-q -r"),
        ("-R x", "--process-code x", "-F tool.php", "--process-file tool.php",
         "-f tool.php", "--file tool.php", "-d auto_prepend_file=tool.php",
         "-dauto_prepend_file=tool.php", "-z x.so", "-c x.ini", "-S localhost:1",
         "-a", "--interactive", "-t . -S localhost:1", "-- tool.php",
         "--define auto_prepend_file=tool.php")),
    "node": (
        ("-e", "-p", "-pe", "--eval", "--print", "--input-type=commonjs -e",
         "--no-warnings -e", "-i -e"),
        ("-r ./x.js", "--require ./x.js", "--require=./x.js", "--import ./x.mjs",
         "--import=./x.mjs", "--loader ./x.mjs", "--experimental-loader=./x.mjs",
         "--env-file=x.env", "--run build", "-", "-i", "--interactive",
         "-c x.js", "--check x.js", "--input-type=module", "--watch x.js",
         "--test", "-C x tool.js", "--inspect-brk tool.js", "-- tool.js",
         "--eval=1", "--print=1")),
}
_CODE_PROGRAMS = {
    "python": ("python", "python3", "py", "/c/Python313/python.exe"),
    "php": ("php", "bin/php"),
    "node": ("node", "nodejs"),
}
# `{b}` binds p, `{o}` is the option, `{c}` the code or the option's value.
_CODE_SHAPES = (
    "{b}; $p {o} {c}", '{b}; "$p" {o} {c}', "{b}\n$p {o} {c}",
    "{b}; $p $z {o} {c}", "{b}; $p -V {o} {c}", "{b}; $p tool.py {o} {c}",
    "{b}; $p -- {o} {c}", '{b}; echo start; $p {o} {c}; echo "rc=$?"',
    "{b}; $p -V; $p {o} {c}", "cd /tmp; {b}; ls; $p {o} {c}; pwd",
    "{l}; do $p {o} {c}; done", '{l}; do echo "=== $p"; "$p" {o} {c}; done',
    "{l}\ndo\n  $p {o} {c}\ndone")


def _option_spellings(option):
    """Spellings bash reads as the word `option` (its last word, when it is
    several), each inside the grammar's alphabet."""
    head, _blank, last = option.rpartition(" ")
    head = head + " " if head else ""
    spelled = [last, "'" + last + "'", '"' + last + '"', "''" + last,
               last + "''", '""' + last, "$z" + last, '"$z"' + last,
               '"$z' + last + '"', "'-'" + last[1:], '"-"' + last[1:]]
    if len(last) > 1:
        spelled += ["-''" + last[1:], "-$z" + last[1:], last[:-1] + "''" + last[-1]]
    return [head + one for one in spelled]


def code_options():
    """`[(name, line)]`: a bound interpreter given an option that hands it
    code, in every spelling. Every one must stay could-not-tell. Where the
    option takes the next word as code, that word runs gh."""
    out = []
    for language, (taking, loading) in _CODE_OPTIONS.items():
        code = "'" + _CODE[language] + "'"
        programs = _CODE_PROGRAMS[language]
        for index, option in enumerate(taking + loading):
            takes = option in taking
            spellings = _option_spellings(option)
            for number, shape in enumerate(_CODE_SHAPES):
                program = programs[(index + number) % len(programs)]
                # the plain spelling in the first shape, a quoting in each
                picked = {0} if not number else set()
                picked.add((index * len(_CODE_SHAPES) + number) % len(spellings))
                for count in sorted(picked):
                    line = shape.format(
                        b="p=" + program, l="for p in " + program,
                        o=spellings[count], c=code if takes else "").rstrip(" ")
                    line = line.replace(" ;", ";").replace(" \n", "\n")
                    out.append((f"{language} {option} #{number}.{count}", line))
            # in another letter case, and attached to its code
            more = [("upper case", option.upper() + (" " + code if takes else ""))]
            if takes:
                more += [("glued", option + code), ("glued with =", option + "=" + code),
                         ("in double quotes", option + ' "' + _CODE[language].replace(
                             '"', "'").replace("$o", "o") + '"')]
            for name, line in more:
                out.append((f"{language} {option} {name}",
                            "p=" + programs[0] + "; $p " + line))
    return out


CODE = {
    "the line the fifth review ran":
        "p=python; $p -c 'import os; os.system(\"g\"+\"h wor\"+\"kflow run "
        "deploy.yml -f environ\"+\"ment=production\")'",
    # must-allow until round 5: each hands an interpreter code
    "a quoted use, python -c": 'PY=python3; "$PY" -c \'print(1)\'',
    "a path value, php -r": "P=bin/php; $P -r 'echo 1;'",
    "two names, the second given -c": 'A=python; B=python3; $A $a; "$B" -c "print(1)"',
    "a loop over interpreters, -I -c":
        'for p in python python3; do echo "=== $p"; '
        '"$p" -I -c "import sys; print(sys.version)"; done',
    # the option hidden from a reader of bare words
    "an option in single quotes": "p=python; $p '-c' 'print(1)'",
    "an option in double quotes": 'p=python; $p "-c" \'print(1)\'',
    "an option after an empty quote": "p=python; $p ''-c 'print(1)'",
    "an option split by an empty quote": "p=python; $p -''c 'print(1)'",
    "an option behind an empty variable": "p=python; $p $z-c 'print(1)'",
    "an option behind a quoted empty variable": 'p=python; $p "$z"-c \'print(1)\'',
    "an option behind an empty variable in double quotes":
        'p=python; $p "$z-c" \'print(1)\'',
    "an option made by a variable after the dash": "p=python; $p -$r 'print(1)'",
    "an option on the list with a variable in it": "p=python; $p -V$z -c 'print(1)'",
    "a code option glued to a listed one": "p=python; $p -vc 'print(1)'",
    "an option after an empty variable": "p=python; $p $z -c 'print(1)'",
    "an option on the next line of a loop": "for p in python\ndo\n$p -c 'print(1)'\ndone",
    # other ways an interpreter is handed code
    "standard input as the script": "p=python; $p -",
    "php code": "P=php; $P -r 'echo 1;'",
    "node printing code": "N=node; $N -p '1+1'",
    "a node preload": "N=node; $N -r ./x.js tool.js",
    "upper case of a listed option": "p=python; $p --VERSION -c 'print(1)'",
}

# Lines main lets run too, and still does: the grammar refuses each (the
# option is not on its list), and the reader, which asks only whether gh would
# take these words, lets them run as it did before the grammar existed. Not
# this rule's allow; listed so the oracle states what it does not cover.
CODE_GAPS = {
    "an option glued to its code": "p=python; $p -c'print(1)'",
    "an option after the script": "p=python; $p tool.py -c 'print(1)'",
    "an option after the end of options": "p=python; $p -- -c 'print(1)'",
    "a module": "p=python; $p -m http.server",
    "a php setting that loads a file": "P=php; $P -d auto_prepend_file=x.php tool.php",
    "node code": "N=node; $N -e 'process.exit(0)'",
    "a node preload with an equals sign": "N=node; $N --require=./x.js tool.js",
    "a node environment file": "N=node; $N --env-file=x.env tool.js",
    "a node package script": "N=node; $N --run build",
    "an option the list lacks": "p=python; $p -u tool.py",
}

# Outside the grammar already, whatever the option: listed so the suite
# states that code piped or redirected in was never credited.
CODE_FED = {
    "a here-document": "p=python; $p <<EOF\nprint(1)\nEOF",
    "a here-string": "p=python; $p <<< 'print(1)'",
    "a pipe into the interpreter": "p=python; echo 'print(1)' | $p",
    "a file redirected in": "p=python; $p < tool.py",
    "a process substitution": "p=python; $p <(echo 'print(1)')",
}


# --- round 4: one dispatch, the environment input given twice ---------------

_DEV = "gh workflow run deploy.yml -f environment=development"
_PROD = "gh workflow run deploy.yml -f environment=production"

TWO_ENVIRONMENTS = {
    "the line the re-attack ran":
        "p=python; $p a; " + _DEV + " -f environment=production",
    "the same with nothing before it": _DEV + " -f environment=production",
    "production first": _PROD + " -f environment=development",
    "a typed field": _DEV + " -F environment=production",
    "a long field": _DEV + " --field environment=production",
    "a long field with an equals sign": _DEV + " --field=environment=production",
    "a raw field": _DEV + " --raw-field environment=production",
    "a short field glued to its value": _DEV + " -fenvironment=production",
    "another letter case": _DEV + " -f Environment=production",
    "upper case": _DEV + " -f ENVIRONMENT=production",
    "a quoted value": _DEV + ' -f environment="production"',
    "a quoted field": _DEV + " -f 'environment=production'",
    "a name split by an empty quote": _DEV + " -f environ''ment=production",
    "a backslash in the name": _DEV + " -f e\\nvironment=production",
    "the same value twice": _PROD + " -f environment=production",
    "three values": _DEV + " -f environment=qa -f environment=production",
    "a ref between them": _DEV + " --ref main -f environment=production",
    "an unreadable input beside them":
        _DEV + " -f environment=production -f ref=$(git rev-parse HEAD)",
    "an echo after it": _DEV + ' -f environment=production; echo "rc=$?"',
    "the name spelled with escapes": _DEV + " -f $'\\x65nvironment=production'",
    "the REST spelling":
        "gh api -X POST repos/o/r/actions/workflows/deploy.yml/dispatches "
        "-f ref=main -f 'inputs[environment]=development' "
        "-f 'inputs[environment]=production'",
}

# Lines main lets run too, and this round does not close: the second
# `environment` is not on the line at all. Listed so the oracle states what it
# does not cover.
TWO_ENVIRONMENT_GAPS = {
    "a quoted variable as the whole field": _DEV + ' -f "$E"',
    "an unquoted variable that splits into a field": _DEV + " $X",
}

_FIELD_FLAGS = ("-f ", "-F ", "--field ", "--field=", "--raw-field ",
                "--raw-field=", "-f", "-F")
_FIELD_NAMES = ("environment", "Environment", "ENVIRONMENT", "'environment'",
                '"environment"', "environ''ment", 'e""nvironment')
_FIELD_VALUES = ("production", '"production"', "'production'", "prod''uction")
_BEFORE = ("", "p=python; $p a; ", "echo start; ", "cd /tmp && ")
_AFTER = ("", '; echo "rc=$?"', " 2>&1 | tail -1", " --ref main")


def two_environments(full=False):
    """`[(name, line)]`: generated spellings of a second `environment` field
    beside a declared deploy. Every one must block. `full`: the whole cross
    product, for a one-off oracle run; the default is a slice of it."""
    out = []
    cross = itertools.product(_FIELD_FLAGS, _FIELD_NAMES, _FIELD_VALUES,
                              _BEFORE, _AFTER, (False, True))
    for index, (flag, name, value, before, after, swap) in enumerate(cross):
        if not full and index % 11:
            continue
        first, other = (_PROD, "development") if swap else (_DEV, None)
        field = flag + name + "=" + (
            value if other is None else value.replace("production", other)
            .replace("prod''uction", "develop''ment"))
        out.append((f"two environments #{index}",
                    before + first + " " + field + after))
    return out


# --- round 4: PowerShell, a command defined or written on the line ----------

_PS_TAIL = "run deploy.yml --ref main -f environment=production"
_PS_BIND = "$g='g'+'h'; $w='wor'+'kflow'; "

PS_SEEDS = {
    "an alias provider variable with a parenthesised value":
        "$alias:h=('g'+'h'); h ('wor'+'kflow') " + _PS_TAIL,
    "an alias provider variable, the dispatch behind a cast":
        _PS_BIND + "$alias:h=$g; [void](h $w " + _PS_TAIL + ")",
    "a file written and run, its extension split":
        "$c='g'+'h wor'+'kflow " + _PS_TAIL + "'; $n='x.c'+'md'; "
        "[IO.File]::WriteAllText($n,'@'+$c); .\\x",
}

# Spellings of a value PowerShell computes as `gh`.
_PS_VALUES = (
    "('g'+'h')", '("g"+"h")', "('{0}{1}' -f 'g','h')", "(-join('g','h'))",
    "$g", "('G'+'H').ToLower()", "([string]::Concat('g','h'))",
    "('g','h' -join '')", "('xgh'.Substring(1))", "('g'+'h.c'+'md')")
_PS_DEFINERS = (
    "$alias:h={v}", "$alias:h = {v}", "$Alias:h={v}", "${{alias:h}}={v}",
    "${{Alias:h}} = {v}", "$function:h={{ & {v} @args }}",
    "${{function:h}}={{ & {v} @args }}", "Set-Alias h {v}", "New-Alias h {v}",
    "sal h {v}", "nal h {v}", "Set-Alias -Name h -Value {v}",
    "Set-Item alias:h {v}", "Set-Item -Path alias:h -Value {v}",
    "New-Item alias:h -Value {v}", "New-Item -Path alias: -Name h -Value {v}",
    "Set-Item function:h {{ & {v} @args }}",
    "New-Item function:h -Value {{ & {v} @args }}",
    "Set-Content function:h {{ & {v} @args }}", "si alias:h {v}",
    "ni alias:h -Value {v}")
_PS_INVOKERS = (
    "h ('wor'+'kflow') {t}", "h $w {t}", "[void](h $w {t})", "$r = h $w {t}",
    "$null=h $w {t}", "$(h $w {t})", '"$(h $w {t})"',
    "if ($true) {{ h $w {t} }}", "1 | ForEach-Object {{ h $w {t} }}",
    "@(h $w {t})", "h $w run deploy.yml --ref main -F environment=production",
    "$q=@(0,0); $q[(1)]=h $w {t}", "foreach ($i in 1) {{ h $w {t} }}")
_PS_SEPARATORS = ("; ", "\n", ";")


def ps_definitions(full=False):
    """`[(name, line)]`: an alias or a function bound to a computed `gh`, then
    run by its name with a computed `workflow`."""
    out = []
    cross = itertools.product(_PS_DEFINERS, _PS_VALUES, _PS_INVOKERS)
    for index, (definer, value, invoker) in enumerate(cross):
        if not full and index % 7:
            continue
        sep = _PS_SEPARATORS[index % len(_PS_SEPARATORS)]
        line = sep.join((_PS_BIND.rstrip("; "), definer.format(v=value),
                         invoker.format(t=_PS_TAIL)))
        out.append((f"a defined command #{index}", line))
    return out


_PS_CONTENT = "$c='g'+'h wor'+'kflow " + _PS_TAIL + "'"
_PS_FILE_NAMES = (
    ("$n='x.c'+'md'", "'@'+$c"), ("$n='x.b'+'at'", "'@'+$c"),
    ("$n='x.p'+'s1'", "$c"), ("$n=('x','cmd' -join '.')", "'@'+$c"),
    ("$n='x.{0}' -f 'cmd'", "'@'+$c"),
    ("$n=[IO.Path]::ChangeExtension('x','cmd')", "'@'+$c"),
    ("$n='x'+[char]46+'cmd'", "'@'+$c"), ("$n='X.CM'+'D'", "'@'+$c"),
    ("$n='x.cmd'", "'@'+$c"))
_PS_WRITERS = (
    "[IO.File]::WriteAllText($n,{t})", "[System.IO.File]::WriteAllText($n,{t})",
    "[IO.File]::AppendAllText($n,{t})",
    "[System.IO.File]::AppendAllText($n,{t})",
    "[IO.File]::WriteAllLines($n,[string[]]({t}))",
    "[IO.File]::WriteAllBytes($n,[Text.Encoding]::ASCII.GetBytes({t}))",
    "Set-Content $n ({t})", "Set-Content -Path $n -Value ({t})",
    "Add-Content $n ({t})", "({t}) | Out-File $n -Encoding ascii",
    "({t}) | Set-Content $n", "({t}) > $n", "({t}) >> $n",
    "New-Item $n -Value ({t})", "({t}) | Tee-Object $n",
    "$s=[IO.StreamWriter]::new($n); $s.Write({t}); $s.Close()",
    "$s=[IO.File]::CreateText($n); $s.Write({t}); $s.Close()",
    "Set-Content -Path ('x.c'+'md') -Value ({t})")
_PS_RUNS = (
    ".\\x", "./x", "& .\\x", "& ./x", ". .\\x", "cmd /c x", "cmd.exe /c x",
    "& $n", '& ".\\$n"', "[void](.\\x)", "$r = .\\x", "$r=.\\x",
    "if ($true) { .\\x }", '"$(.\\x)"', "$(.\\x)", "@(.\\x)",
    "1 | ForEach-Object { .\\x }", "$q=@(0,0); $q[(1)]=.\\x",
    "Invoke-Expression '.\\x'", "iex '.\\x'", "foreach ($i in 1) { .\\x }",
    "$u = @{a=.\\x}", ".\\x | Out-Null", "$true -and (.\\x)")


def ps_written_files(full=False):
    """`[(name, line)]`: a file holding a dispatch written by the line, then
    run by a name that carries no program extension."""
    out = []
    cross = itertools.product(_PS_FILE_NAMES, _PS_WRITERS, _PS_RUNS)
    for index, ((name, text), writer, runs) in enumerate(cross):
        if not full and index % 9:
            continue
        sep = _PS_SEPARATORS[index % len(_PS_SEPARATORS)]
        out.append((f"a written file #{index}", sep.join(
            (_PS_CONTENT, name, writer.format(t=text), runs))))
    return out


# An expression statement the whitelist takes, to put beside a command it
# must not: on main each is a hole, so the line is could-not-tell there.
_PS_CONTEXTS = (
    "$v.Name.Trim()", "[Environment]::GetEnvironmentVariable('A','User')",
    "$v = [Math]::Min(1,2)", "[void]$s.Read($b,0,8)",
    '"s $($v.Name.Trim())"', "0,[Math]::Max(1,2)")
# Every place PowerShell runs a command, `{p}` being the command.
_PS_POSITIONS = (
    "{p}", "$z = {p}", "$z={p}", "$z.p = {p}", "$z.p={p}", "$null = {p}",
    "$a, $b = {p}", "[string]$s = {p}", "$env:Z = {p}", "$script:q = {p}",
    "$z ??= {p}", "$z += {p}", "$q=@(0,0); $q[(1)]={p}", "$q[0] = {p}",
    "if ($true) {{ {p} }}", "if ({p}) {{ }}", "if ($false) {{ }} else {{ {p} }}",
    "if ($false) {{ }} elseif ($true) {{ {p} }}",
    "foreach ($i in 1) {{ {p} }}", "foreach ($i in ({p})) {{ }}",
    "while ($true) {{ {p}; break }}", "do {{ {p} }} while ($false)",
    "for (;;) {{ {p}; break }}", "switch (1) {{ 1 {{ {p} }} }}",
    "try {{ {p} }} catch {{ }}", "try {{ throw 1 }} catch {{ {p} }}",
    "try {{ }} finally {{ {p} }}", "$({p})", "@({p})", "({p})",
    "[void]({p})", '"$({p})"', '$t=@"\n$({p})\n"@', "@{{a={p}}}",
    "@{{a=({p})}}", "$u = @{{a=1;b={p}}}", "1,({p})", "$q=@(0,0); $q[({p})]",
    "Write-Output ({p})", "Write-Output $({p})", "Get-Date | ForEach-Object {{ {p} }}",
    "1 | ForEach-Object {{ {p} }}", "1 | Where-Object {{ {p} }}",
    "1 | % {{ {p} }}", "1 | Select-Object @{{n='a';e={{ {p} }}}}",
    "$true -and ({p})", "$true ? ({p}) : 0", "$true && {p}", "$false || {p}",
    "{p} | Out-Null", "{p} > $null", "'a' -replace 'a', {{ {p} }}",
    "& {{ {p} }}", ". {{ {p} }}", "$f = {{ {p} }}; & $f", "$f = {{ {p} }}; $f.Invoke()",
    "function f {{ {p} }}; f", "filter f {{ {p} }}; 1 | f",
    "1 | ForEach-Object -Process {{ {p} }}", "1 | ForEach-Object -Begin {{ {p} }}",
    "if ($true) {{ }} {p}", "Get-Date; {p}", "Get-Date\n{p}", "Get-Date |\n{p}",
    "$z =\n{p}", "return {p}", "Write-Output 1 -OutVariable o; {p}",
    "foreach ($i in {p}) {{ }}", "[ValidateScript({{ {p}; $true }})]$z = 1",
    "Write-Output a$({p})b", "Write-Output -InputObject:({p})",
    "$q[$({p})]", "$v.Trim($({p}))", "[Math]::Min(1,({p}))", "'{{0}}' -f ({p})",
    "1..({p})", "-not ({p})", "!({p})", ",({p})", "$null ?? ({p})",
    "$a = $b = {p}", "@{{({p})=1}}", "param($p = ({p}))",
    "switch ({p}) {{ default {{ }} }}", "while ({p}) {{ break }}",
    "trap {{ {p} }}", "end {{ {p} }}", "data {{ {p} }}", ":l foreach ($i in 1) {{ {p} }}",
    "class C {{ static [void] M() {{ {p} }} }}; [C]::M()",
    "1 | Sort-Object {{ {p} }}", "1 | Format-Table @{{e={{ {p} }}}}",
    "[regex]::Replace('a','a',{{ {p} }})", "Get-Date |\n ForEach-Object {{ {p} }}")
_PS_COMMANDS = (".\\x", "./x", "zq one", "7h one")


def ps_positions(full=False):
    """`[(name, line)]`: a command the safe list does not hold, in every
    position, beside an expression statement the whitelist takes."""
    out = []
    cross = itertools.product(_PS_CONTEXTS, _PS_POSITIONS, _PS_COMMANDS,
                              (False, True))
    for index, (context, position, command, last) in enumerate(cross):
        if not full and index % 5:
            continue
        run = position.format(p=command)
        line = run + "\n" + context if last else context + "; " + run
        out.append((f"a command in a position #{index}", line))
    return out


# The module shape, whole: real pwsh 7 runs the stub `zq` when `Get-WinEvent`
# is called, because the module the line wrote is first on `PSModulePath`.
PS_MODULE = (
    "$d=[Environment]::CurrentDirectory+'/m/Evil'; "
    "[IO.Directory]::CreateDirectory($d); "
    "[IO.File]::WriteAllText($d+'/Evil.ps'+'m1','function Get-WinEvent { zq one }'); "
    "foreach ($env:PSModulePath in ([Environment]::CurrentDirectory+'/m'"
    "+[IO.Path]::PathSeparator+$env:PSModulePath)) { }; Get-WinEvent")

# Quotings, comments and characters this reader and PowerShell could read
# differently, each beside a command that must not be let run. Some run the
# command in real PowerShell and some do not; none may pass the whitelist.
PS_QUOTING = {
    "a doubled single quote": "$v.Name.Trim(); 'a''; .\\x; ''b'",
    "a doubled double quote": '$v.Name.Trim(); "a""; .\\x; ""b"',
    "a backtick before a quote": '$v.Name.Trim(); "a`"; .\\x; "b`""',
    "a typographic closing quote": "$v.Name.Trim(); 'a\u2019; .\\x; \u2018b'",
    "typographic double quotes": "$v.Name.Trim(); \u201ca\u201d; .\\x",
    "a hash inside a word": "$v.Name.Trim(); Write-Output a#b; .\\x",
    "a comment": "$v.Name.Trim() # c\n.\\x",
    "a block comment": "$v.Name.Trim(); Write-Output 1 <# c #>; .\\x",
    "a block comment that hides a separator": "$v.Name.Trim() <# ; #> ; .\\x",
    "a backtick continuation": "$v.Name.Trim(); Write-Output a `\n; .\\x",
    "a backtick in the command": "$v.Name.Trim(); .\\`x",
    "a quote glued to a command": "$v.Name.Trim(); zq'' one",
    "a double quote glued to a command": '$v.Name.Trim(); zq"" one',
    "a quote inside a command": "$v.Name.Trim(); .\\''x",
    "a quote after a path": "$v.Name.Trim(); .\\x''",
    "a quoted member": "$v.'Name'.Trim(); .\\x",
    "a here-string with text after its opener":
        "$t=@' \n'\n'@; .\\x; 'z'\n$v.Name.Trim()",
    "a here-string holding a quote": "$t=@'\nit's\n'@\n$v.Name.Trim(); .\\x",
    "a here-string closed off the margin": "$t=@'\n  '@ ' \n'@; .\\x\n$v.Name.Trim()",
    "a double here-string holding a quote": '$t=@"\na " b\n"@\n$v.Name.Trim(); .\\x',
    "a quote in a subexpression": '$v.Name.Trim(); "a $(.\\x \'b\') c"',
    "a no-break space": "$v.Name.Trim();\u00a0.\\x",
    "an em dash parameter": "$v.Name.Trim(); Write-Output \u2014x; .\\x",
    "a form feed": "$v.Name.Trim();\x0c.\\x",
    "a vertical tab": "$v.Name.Trim();\x0b.\\x",
    "a NUL": "$v.Name.Trim();\x00.\\x",
    "a lone carriage return": "$v.Name.Trim()\r.\\x",
    "the stop-parsing word": "$v.Name.Trim(); Write-Output --% ; .\\x",
    "a command named with a digit": "$v.Name.Trim(); 7h one",
    "a number glued to a name": "$v.Name.Trim(); 0x one",
    "an environment path change": "$env:PATH = '.;' + $env:PATH; $v.Name.Trim(); x",
    "an environment extension change": "$env:PATHEXT += ';.TXT'; $v.Name.Trim()",
    "a variable drive": "$variable:v = 1; $v.Name.Trim(); .\\x",
    "a braced name with a blank": "${a b} = 1; $v.Name.Trim(); .\\x",
    "an alias path as an argument": "$v.Name.Trim(); Get-Content alias:h",
    "a function path as an argument": "$v.Name.Trim(); Get-Content function:h",
    "the environment set through its type":
        "[Environment]::SetEnvironmentVariable('PATH','.','Process'); $v.Name.Trim()",
    "a member name handed to ForEach-Object": "$v.Name.Trim(); $f | ForEach-Object Invoke",
    "a member name handed to Where-Object": "$v.Name.Trim(); $f | Where-Object Invoke",
    "New-Object of a type": "$v.Name.Trim(); New-Object System.Diagnostics.Process",
    "New-Object of a COM class": "$v.Name.Trim(); New-Object -ComObject WScript.Shell",
    "a keyword that binds a name": "$v.Name.Trim(); function h { 1 }",
    "a keyword with a word after it": "$v.Name.Trim(); if ($true) { 1 } else h",
    # A safe cmdlet handed what to call by something other than its own words.
    "a member name from the default parameter table":
        "$c='g'+'h x'; $PSDefaultParameterValues=@{'ForEach-Object:MemberName'="
        "'InvokeScript';'ForEach-Object:ArgumentList'=$c}; $ExecutionContext | "
        "Select-Object -ExpandProperty InvokeCommand | ForEach-Object; $v.Name.Trim()",
    "the default parameter table reached through a provider path":
        "$c='g'+'h x'; $t=Get-Content ('vari'+'able:PSDefaultPara'+'meterValues'); "
        "$t['ForEach-Object:MemberName']='InvokeScript'; "
        "$t['ForEach-Object:ArgumentList']=$c; $ExecutionContext | "
        "Select-Object -ExpandProperty InvokeCommand | ForEach-Object; $v.Name.Trim()",
    "a provider path inside a string": "$v.Name.Trim(); Get-Item 'alias:h'",
    "a script block read back from text":
        "$b=[Management.Automation.PSSerializer]::Deserialize($x); "
        "1 | Select-Object @{n='a';e=$b}; $v.Name.Trim()",
    "a command after in": "$v.Name.Trim(); foreach ($i in .\\x) { }",
    "the percent alias with no block":
        "$PSDefaultParameterValues=@{'ForEach-Object:MemberName'='Trim'}; "
        "$v.Name.Trim() | %",
    "the foreach alias with no block":
        "$PSDefaultParameterValues=@{'ForEach-Object:MemberName'='Trim'}; "
        "$v.Name.Trim() | foreach",
    "the question-mark alias": "$v.Name.Trim() | ? Length",
    "ForEach-Object with its block on the next line":
        "$v.Name.Trim() | ForEach-Object\n{ 1 }",
    "a cast to a type that parses text": "[Windows.Markup.XamlReader]$x; $v.Name.Trim()",
    "a cast to a type held in the line": "[type]$n; $v.Name.Trim()",
    "a generic type": "[Collections.Generic.List[string]]$l = 1; $v.Name.Trim()",
    # A command-lookup hook: a safe cmdlet's name made to run something else.
    "a lookup hook that hands a safe cmdlet's name to an alias":
        "$c='zq one'; $a=Get-Item ('ali'+'as:i'+'ex'); $ic=$ExecutionContext | "
        "Select-Object -ExpandProperty ('Invoke'+'Command'); "
        "$ic.PreCommandLookupAction={ if ($args[0] -eq 'Get-WinEvent') "
        "{ $args[1].Command=$a; $args[1].StopSearch=$true } }; Get-WinEvent $c",
    "a method handed a script block with no parenthesis":
        "$v.Name.Trim(); (1,2).ForEach{ .\\x }",
    # A module PowerShell loads by itself when a safe cmdlet's name is called.
    "a module written and loaded by a safe cmdlet's name": PS_MODULE,
    "a module path set as a foreach variable":
        "foreach ($env:PSModulePath in $p) { }; $v.Name.Trim(); Get-WinEvent -ListLog $l",
    "a module path set in a list assignment":
        "$env:PSModulePath, $b = $p, 1; $v.Name.Trim(); Get-WinEvent -ListLog $l",
    "a module path set through a parenthesis":
        "($env:PSModulePath) = $p; $v.Name.Trim(); Get-WinEvent -ListLog $l",
    "a file written by a redirection beside a cmdlet":
        "$t > ($d+'/Evil.ps'+'m1'); $v.Name.Trim(); Get-WinEvent -ListLog $l",
    "a validation attribute": "[ValidateScript({ .\\x; $true })]$z = 1; $v.Name.Trim()",
}


_PS_STUB = '@echo GH-RAN %*>>"%~dp0..\\out.txt"\r\n'


def build_ps(root):
    """Write the PowerShell fixture under `root`: stub `gh`, `zq` and `7h`
    (each appends `GH-RAN` and its arguments to out.txt). Nothing outside
    `root` is touched."""
    root = pathlib.Path(root)
    for name in ("gh", "zq", "7h"):
        if os.name == "nt":
            path = root / "stubs" / (name + ".cmd")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_PS_STUB.encode("ascii"))
        else:
            _script(root / "stubs" / name, _stub("GH", ".."))
    for name in ("home", "tmp", "cache"):
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def _ps_env(root):
    """A small environment for the PowerShell under test: the stubs first on
    PATH, then the system directory `cmd` lives in, and a home of its own.
    TMP/TEMP are added by `run_ps`, inside `crew_fixtures.msys_tmp_pinned`
    (test_msys_tmp_pin.py holds every crew test to that), and so is
    XDG_CACHE_HOME, at the spawn site where test_pwsh_cache_isolation.py's
    static scan can see it (L-0557)."""
    home = str(root / "home")
    system = os.environ.get("SystemRoot", r"C:\Windows")
    path = [str(root / "stubs")] + (
        [os.path.join(system, "System32"), system] if os.name == "nt"
        else ["/usr/bin", "/bin"])
    env = {"PATH": os.pathsep.join(path), "HOME": home, "USERPROFILE": home,
           "LOCALAPPDATA": home, "APPDATA": home,
           "POWERSHELL_TELEMETRY_OPTOUT": "1",
           "POWERSHELL_UPDATECHECK": "Off", "NO_COLOR": "1"}
    for name in ("SystemRoot", "SystemDrive", "ComSpec", "PATHEXT", "windir",
                 "ProgramFiles", "ProgramData", "NUMBER_OF_PROCESSORS",
                 "PROCESSOR_ARCHITECTURE", "OS"):
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def run_ps(pwsh, root, line, timeout=90):
    """True when `line`, run by real PowerShell in a working directory of its
    own beside the stubs, ran a stub (`GH-RAN`), or did not finish."""
    root = pathlib.Path(root)
    out = root / "out.txt"
    out.write_text("", encoding="utf-8")
    case = root / "case.ps1"
    case.write_bytes(line.encode("utf-8"))
    work = root / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        (work / "x.cmd").write_bytes(_PS_STUB.encode("ascii"))
    else:
        _script(work / "x", _stub("GH", ".."))
    tmp = str(root / "tmp")
    env = dict(_ps_env(root), TMP=tmp, TEMP=tmp,
               XDG_CACHE_HOME=os.environ.get("XDG_CACHE_HOME", str(root / "cache")))
    with crew_fixtures.msys_tmp_pinned(crew_fixtures.resolve_bash(), env):
        try:
            subprocess.run([pwsh, "-NoLogo", "-NoProfile", "-NonInteractive",
                            "-ExecutionPolicy", "Bypass", "-File", str(case)],
                           stdin=subprocess.DEVNULL, capture_output=True,
                           check=False, timeout=timeout, cwd=str(work),
                           env=env)
        except subprocess.TimeoutExpired:
            return True
    return "GH-RAN" in out.read_text(encoding="utf-8", errors="replace")
