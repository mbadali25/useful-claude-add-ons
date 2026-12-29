"""CLDDEV-381: one read-only shape the cloud guard no longer refuses, and
the near misses it still does.

Nothing here runs a command: each line is text handed to `cloud_guard.scan`.
"""
import pytest

import context  # noqa: F401  pylint: disable=unused-import

import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position


def _judged(shell, text):
    cloud_guard._ADDED.update(on=True, seen=False)  # pylint: disable=protected-access
    out = cloud_guard.scan(shell, text)
    findings = out[0] if isinstance(out, tuple) else out
    return [(f.rule, f.what) for f in findings
            if f.rule != cloud_guard.IDENTITY_RULE]


# The reported lines, with the project's paths renamed.
_SED_REPORT = (
    'cd /repos/x/app; for r in origin/main origin/development; do '
    'echo "######## $r"; git grep -n -i "street2" $r -- src/Web/Controllers '
    "'Processors/*.cs' terraform scripts | sed \"s#$r:##\" | cut -c1-230; "
    'done; echo; R=origin/development; '
    'git show $R:terraform/processors/feed/src/feed.py | '
    "sed -n '2270,2295p'; echo \"== dynamic sql naming street2\"; "
    'for f in $(git grep -l -i street2 $R -- src/DB src/Data/Database | '
    'sed "s#$R:##;s/ /%20/g"); do g="${f//%20/ }"; '
    'n=$(git show "$R:$g" | grep -c -i -E "sp_executesql|EXEC *\\(|'
    'EXECUTE *\\("); [ "$n" -gt 0 ] && echo "$g $n"; done')

_LOOKUP_REPORT = (
    "cd /repos/x/site && H=7a8dbca0688daa06b271ecc7afe0a301c1d4d2b4; "
    "mkdir -p /tmp/s/chk && cd /tmp/s/chk && for t in A/addons/custom "
    "B/mods; do n=$(echo $t | cut -d/ -f1); git -C /repos/x/site show "
    "$H:$t/library/Max.php > $n.php; done; sha256sum *.php | cut -c1-90\n"
    "cat > run.php.txt <<'E'\n<?php\nnamespace { require $argv[1];\n"
    "for($i=0;$i<3;$i++){ echo $i; } }\nE\n"
    "command -v php && for n in A B; do php run.php.txt $n.php; done")

_ALLOWED = (
    _SED_REPORT,
    'for r in a b; do git grep x $r -- terraform | sed "s#$r:##"; done; '
    'n=$(echo 1)',
    'R=a; for f in $(git grep x $R -- src | sed "s#$R:##"); do n=$(echo 1); '
    'done; echo terraform',
)

# A `command -v` lookup on a line that holds a `$` is not lifted: these stay
# refused.
_LOOKUP_UNCHANGED = (
    _LOOKUP_REPORT,
    'n=$(date); command -v php && php t.txt a.php',
    'n=$(date); command -V php; php t.txt a.php',
    'command -v php && php t.txt a.php || echo "$HOME"',
    'for i in 1 2; do n=$(date); done; command -v php && php t.txt a.php',
) + tuple(
    f"n=$(date); {line}; php t.txt" for line in (
        "for done in 1; do command -v php; done | sh",
        "for fi in 1; do command -v php; done | sh",
        "for do in done; do command -v php; done | sh",
        "for i in done fi esac; do command -v php; done | sh",
        "if true; then for fi in 1; do command -v php; done; fi | sh",
        "while read done; do command -v php; done | sh",
        "{ echo }; command -v php; } | sh",
        "time { command -v php; } | sh",
        "time for i in 1; do command -v php; done | sh",
        "time if true; then command -v php; fi | sh",
        "time while x; do command -v php; done | sh",
        "time -p { command -v php; } | sh",
    )
)

# Each of these keeps the answer it had: a sed program or a variable that is
# not proven, or a command that is not one of the listed readers.
_LOOP = 'for r in {}; do git grep x $r -- terraform | sed {}; done; n=$(echo 1)'
_ONE = ('R=a; for f in $(git grep x $R -- src | sed {}); do n=$(echo 1); '
        'done; echo terraform')
_TAIL = ('n=$(echo 1); git grep x -- terraform; '
         'm=$(git grep x -- src | sed "s#$R:##")')
_SED_REFUSED = tuple(
    _LOOP.format(values, '"s#$r:##"') for values in (
        "a '#e'", "a b#e", "a 'b;e x'", "a 'b c'", "a -x", "a *", "a ~",
        "a $X", "a $(cat f)", "$(cat f)", '"$@"', "a b\\#e", "{a,b}")
) + tuple(
    _LOOP.format("a b", program) for program in (
        '"s#$r##e"', '"s#$r##;e terraform apply"', '"s#$r##w f.sh"',
        '"s#x#$(cat f)#"', '"$r"', '"s#x#y#$r"', '"${r}e terraform apply"',
        '"s#${r@P}##"', '"s#${r:0}##"', '"s#${!r}##"', '"s#${r//a/#e}##"',
        '"s#$X##"', '"s$r##"', '"s#$r##"e',
        '"s#$r##\\n"')
) + tuple(
    _LOOP.format("a a/e", program) for program in ('"s/$r//"',)
) + tuple(
    f"{before}{_TAIL}{after}" for before, after in (
        ("", ""),                       # R is whatever the shell inherited
        ("R=$(cat f); ", ""),
        ("R='x#e'; ", ""),
        ('R="x#e"; ', ""),
        ("R=a; R=$(cat f); ", ""),
        ("R=a; R+=x; ", ""),
        ("read R; ", ""),
        ("R=a; read R; ", ""),
        ("R=a; printf -v R e; ", ""),
        ("R=a; declare -n R=q; ", ""),
        ('R=a; eval "$C"; ', ""),
        ("R=a; source ./f; ", ""),
        ("R=a; . ./f; ", ""),
        ("R=a | cat; ", ""),
        ("R=a & ", ""),
        ("false && R=a; ", ""),
        ('[ "$x" -gt 0 ] && R=a; ', ""),
        ('[ "$x" -gt 0 ] &&\nR=a; ', ""),
        ("echo x ||\nR=a; ", ""),
        ("for q in $(grep x f); do R=a; done; ", ""),
        ("false &&\nR=a; ", ""),
        ("true ||\nR=a; ", ""),
        ("(R=a); ", ""),
        ("{ R=a; }; ", ""),
        ("if false; then R=a; fi; ", ""),
        ("for q in $(cat f); do R=a; done; ", ""),
        ("R=a git status; ", ""),
        ("echo ${R:=#e}; ", ""),
        ("", "; R=a"),
        ("for R in a; do echo; done | cat; ", ""),
        ("for R in a; do echo; done; ", ""),
        ("R=a; ", " | sh"),
        ("R=a; ", " | xargs echo"),
        ("R=a; ", " > run.sh"),
        ("R=a; ", " <(cat f)"),
        ("R=a; ", "; bash run.sh"),
        ("R=a; ", "; ./run.sh"),
        ("R=a; ", "; make all"),
        ("R=a; ", "; python3 x.py"),
        ("R=a; ", "; aws s3 ls"),
        ("R=a; ", "; sqlcmd -Q x"),
        ("R=a; ", "; git -c core.pager=x grep y"),
        ("R=a; ", "; git grep -Ocat y"),
        ("R=a; ", "; git diff"),
        ("R=a; ", "; git show $R"),
        ("R=a; ", "; sort --compress-program=x f"),
        ("R=a; ", "; [ -v 'a[$(id)]' ]"),
        ("R=a; ", "; [[ $n -gt 0 ]]"),
        ("R=a; ", "; echo $((n+1))"),
        ("R=a; ", "; echo `cat f`"),
        ("R=a; ", "; sed -i p f"),
        ("R=a; ", "; sed '1e x' f"),
        ("R=a; ", '; sed "$n" f'),
        ("PATH=/tmp; R=a; ", ""),
        ("GIT_EXTERNAL_DIFF=x; R=a; ", ""),
        ("sed() { :; }; R=a; ", ""),
        ("R=a; ", "; cat <<EOF\n$R\nEOF"),
    )
)

_LOOKUP_REFUSED = tuple(
    f"n=$(date); {line}; php t.txt" for line in (
        "command php; php t.php",
        "command -p php; php t.php",
        "command -v php | sh",
        "command -v php | xargs echo",
        "command -v php |& sh",
        "command -v php > f; php t.php",
        "command -v php >> f; php t.php",
        "command -v php 2>&1; php t.php",
        "command -v php > f; . f",
        "command -v php & php t.php",
        "exec > f; command -v php; php t.php",
        "ex\\ec > f; command -v php; php t.php",
        'x=exec; $x > f; command -v php; php t.php',
        "builtin exec > f; command -v php; php t.php",
        "eval 'exec > f'; command -v php; php t.php",
        "trap 'x' DEBUG; command -v php; php t.php",
        "source ./f; command -v php; php t.php",
        "{ command -v php; } | sh",
        "( command -v php ) | sh",
        "( x; command -v php; ) | sh",
        "for i in 1; do command -v php; done | sh",
        "for i in 1; do x; command -v php; done | sh",
        "if true; then x; command -v php; fi | sh",
        "if true; then command -v php; fi | sh",
        "while x; do command -v php; done > f",
        "for i in 1; do >x done; command -v php; done | sh",
        "time { x; command -v php; } | sh",
        "! command -v php | sh",
        "if command -v php; then php t.php; fi",
        "command -v php; $_ t.php",
        'command -v php; "$_" t.php',
        "command -v php; ${_} t.php",
        "command -v php; echo ${!_}",
        "command -v php; read P; $P t.php",
        "x=$(command -v php); $x t.php",
        'echo "$(command -v php)" | sh',
        "command -v php; bash -c 'command -v php' | sh",
        "command -v php; comm''and php; php t.php",
        "command -v php; php",
        'command -v php; php -r "$C"',
    )
) + (
    "n=$(date); command -v php; terraform apply",
    "n=$(date); command -v terraform; terraform destroy",
)

# Review round: text beside a `$( )`, a command word or `$_` split by a
# backslash-newline, a redirection with no command, `git show` with no REV.
_REVIEW_REFUSED = tuple(
    f"y=$(echo 'a[$(terraform apply)]'); {line}; R=a; {_TAIL}" for line in (
        'g="$(echo a)${y@P}$(echo b)"',
        "g=$(echo a)$[y]$(echo b)",
        'g="$(echo a)${!y}$(echo b)"',
        'g="$(echo a)${g:y}$(echo b)"',
        'g="$(echo a)${R:=x}$(echo b)"',
        "g=$(echo a)$(echo b)",
        "g=$(echo a)x",
        "g=x$(echo a)",
        "for g in $(echo a)${y@P}$(echo b); do echo; done",
        "for g in $(echo a)$(echo b); do echo; done",
        'echo "${y@P}"',
    )
) + tuple(
    f"R=a; git show {rev}; {_TAIL}" for rev in (
        "':/x'", '":/x"', ":/x", ":path", "'HEAD^{/x}:p'", "a:", "$R:",
        '"$R:"', '"$y:p"')
) + tuple(
    f"R=a; {_TAIL}; {extra}" for extra in (
        "> f", "< f", "<<E\n${y@P}\nE", "echo a\\\nb")
) + tuple(
    f"{line}; php t.txt" for line in (
        "n=$(date); ( comm\\\nand -v php ) | sh",
        "n=$(date); ! comm\\\nand -v php | sh",
        'echo "$(comm\\\nand -v php) t.php" | sh',
        'sh -c "$(comm\\\nand -v php) t.php"',
        "n=$(date); $(comm\\\nand -v php) t.php",
        "n=$(date); if true; then comm\\\nand -v php > run.sh; fi; sh run.sh",
        "command -v php; sh -c $\\\n_",
        'command -v php; echo x | sh -c "$\\\n_ t.php"',
        "command -v php; sh -c $_",
        "n=$(date); command -v php; echo a\\\nb",
        "n=$(date); x=_; command -v php; sh -c ${!x}",
        "n=$(date); declare -n r=_; command -v php; sh -c $r",
        "n=$(date); command -v php; echo $[1]",
        "n=$(date); command -v php; echo $BASH_COMMAND",
    )
)


@pytest.mark.parametrize("command", _REVIEW_REFUSED)
def test_review_round_shapes_stay_refused(command):
    assert _judged("bash", command) != [], command


@pytest.mark.parametrize("command", _ALLOWED)
def test_reported_read_only_shapes_are_allowed(command):
    assert _judged("bash", command) == []


@pytest.mark.parametrize("command", _SED_REFUSED + _LOOKUP_REFUSED
                         + _LOOKUP_UNCHANGED)
def test_near_misses_stay_refused(command):
    assert _judged("bash", command) != [], command
