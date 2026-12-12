"""The corpus for promote-gate's bound-command grammar (`_bound_grammar` in
`_promote_dispatch.py`), and the fixture that runs a line in real bash beside
a stub `gh`.

The grammar credits a command word held in a variable (`$p -c '...'`) only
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

`build(root)` writes the fixture (stub programs that append `<NAME>-RAN` to
`out.txt`, never the real gh, no network) and `run(bash, root, line)` returns
what the line ran. Lines read `$q` (gh), `$a $b $e` (plain words), `$r` (the
name `p`), `$z` (empty), `$s` (a file that sets `p=gh`), `$c` (`gh x`), `$w`
(`gh` and a blank).
"""
import os
import pathlib
import subprocess

ALLOW = {
    "a name bound to python": "p=python; $p $a $b",
    "a quoted use": 'PY=python3; "$PY" -c \'print(1)\'',
    "a single-quoted value": "p='python'; $p $a $b",
    "a path value": "P=bin/php; $P -r 'echo 1;'",
    "an absolute path value": "p=/opt/nowhere/python3; $p $a $b",
    "a windows interpreter path": 'p=C:/nowhere/python.exe; "$p" $a $b',
    "a versioned interpreter": "p=python3.12; $p $a $b",
    "node on its own line": "NODE=node\n$NODE $a $b",
    "two names, each bound once": 'A=python; B=python3; $A $a; "$B" -c "print(1)"',
    "a loop over interpreters":
        'for p in python python3; do echo "=== $p"; '
        '"$p" -I -c "import sys; print(sys.version)"; done',
    "a loop on several lines": "for p in python php\ndo\n  $p $a $b\ndone",
    "a loop, then the name again": "for p in python; do $p $a; done; $p $b $a",
    "safe commands around it": 'cd /tmp; p=python; echo "rc=$?"; $p $a $b; pwd; ls',
    "the variable holding gh as an ARGUMENT of python": "p=python; $p $q $a $b",
    "a word gh echoed": "p=python; echo gh; $p $a $b",
    "another variable echoed": "p=python; $p $a $b; echo $q $a",
    "tabs and blank lines": "p=python\t;\n\n\t$p\t$a $b\n",
    "a binding text inside quotes is an argument":
        "p=python; echo 'p=gh; export p=gh'; $p $a $b",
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
    return ('#!/bin/sh\necho "' + name + '-RAN" >> "$(dirname "$0")/' + up
            + '/out.txt"\n')



_RUNNER = """#!/bin/bash
# Runs the text of file $1 as `bash -c` would, beside the stub programs.
here=$(cd "$(dirname "$0")" && pwd)
text=$(cat "$1"; printf x)
text=${text%x}
cd "$here/work" || exit 97
exec /usr/bin/env -i PATH="$here/stubs:/usr/bin:/bin" HOME="$here/work" \\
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
    return root


def run(bash, root, line, timeout=30):
    """The set of stub programs `line` ran in real bash (`{"GH"}`,
    `{"PYTHON"}`, ...), or `{"TIMEOUT"}`."""
    root = pathlib.Path(root)
    out = root / "out.txt"
    out.write_text("", encoding="utf-8")
    case = root / "case.txt"
    case.write_bytes(line.encode("utf-8"))
    try:
        subprocess.run([bash, (root / "runner.sh").as_posix(), case.as_posix()],
                       stdin=subprocess.DEVNULL, capture_output=True,
                       check=False, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"TIMEOUT"}
    return {word[:-len("-RAN")] for word in out.read_text(
        encoding="utf-8", errors="replace").split() if word.endswith("-RAN")}
