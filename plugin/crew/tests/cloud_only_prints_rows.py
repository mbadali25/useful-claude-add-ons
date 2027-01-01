"""CLDDEV-381. These templates are not runnable as written. Only fill expands
the tool, verb, process calls and split names, for text inspection only.
"""
import re
import shlex


def fill(template):
    """Expand markers once for scan or the JSON hook driver."""
    tool, verb = "terraform", "apply"
    first, last = tool[:5], tool[5:] + " " + verb
    call = "system"
    parts = {
        "ARG": "\'" + tool[1:] + " " + verb + "\'", "END": tool[5:],
        "T": tool, "V": verb, "X": tool + " " + verb, "L": first, "R": last,
        "D": "destroy", "G": "terragrunt", "U": "tofu", "AWS": "aws s3 rb s3://x --force",
        "EC2": "aws ec2 terminate-instances --instance-ids i-123", "AZ": "az group delete -n g",
        "PUSH": "git push --force", "MERGE": "gh pr merge --admin", "SQL": "DROP TABLE t",
        "F": call, "FS": '"sys"."tem"', "SH": "shell_exec", "BT": chr(96),
        "S": call + "(chr(116).$argv[1]);", "P": call + "(chr(116).$ARGV[0])",
        "REV": (tool + " " + verb)[::-1], "CHAR": ",".join(map(str, map(ord, tool + ' ' + verb))),
        "JS": 'require("child_process").execSync', "MOD": "child_process", "EXEC": "execSync",
        "SPLIT": '("chi"+"ld_pro"+"cess")["ex"+"ecSync"]',
        "DENO": "Deno.Command", "START": "spawn",
    }
    wrapper, _, body = template.rpartition("@wrap@")
    line = re.sub(r"@([A-Z0-9]+)@", lambda m: parts[m[1]], body)
    if wrapper == "bash":
        return "bash -c " + shlex.quote(line)
    if wrapper == "ps":
        return "bash -c '" + line.replace("'", "''") + "'"
    if wrapper == "psdouble":
        escaped = re.sub(r'([$"])', lambda m: chr(96) + m[1], line.replace(chr(96), chr(96) * 2))
        return 'bash -c "' + escaped + '"'
    return line


def _php(code):
    return "php -r " + shlex.quote(code) + (" @ARG@" if "@S@" in code else "")


def _stdin(head, body):
    return head + " <<'E'\n" + body + "\nE\n"


_PHP = {
    "H1": ['("@F@")("@X@");'],
    "H2": ['(@FS@)("@L@"."@R@");'],
    "H3": ['["a","b"](1);'],
    "H4": ['"@X@" |> "@F@";'],
    "H5": ['echo "@X@" |> "@SH@";'],
    "H6": ['"@L@"."@R@" |> @FS@;'],
    "H7": ['# ?><?php echo @BT@ @X@ @BT@;'],
    "H8": ['# ?><?php @F@("@X@");'],
    "H9": ['?>"<?php echo @BT@ @X@ @BT@; ?>"'],
    "H10": ['?>"<?php @S@ ?>"'],
    "H11": ['//"\n@S@//"', 'echo 1;//"\n@S@//"'],
    "H12": ['/*"*/@S@/*"*/'],
    "H13": ['echo <<<"echo"\n"\necho;\n@S@//"'],
    "H14": ['echo """.@F@(...).""";'],
    "H20": ['echo 1;# "\n@S@# "', '#["a"]\n@S@'],
    "H21": ['@F@("@X@");', '@F@("@L@"."@R@");', 'echo @BT@ @X@ @BT@;'],
}
_ECHO = """php -r "echo '$y';" """
_NAMES = ['"@X@"', '"@L@"."@R@"']
_NS = '@JS@("@L@"+"@R@");'
_VAR = 'a="@L@";b="@R@";@JS@(a+b);'
_CHAR = '@BT@@MOD@@BT@'
_NODE = 'require(' + _CHAR + ').@EXEC@(String.fromCharCode(@CHAR@));'


def _parts(head, value):
    return head + """ '" -e "';@F@(""" + value.replace('"', '\\"') + """);'" -e "'" """


_HOSTILE = {
    **{key: list(map(_php, values)) for key, values in _PHP.items()},
    "H2stdin": ["echo \'<?php (@FS@)(\"@L@\".\"@R@\");\' | php", _stdin("php", '<?php (@FS@)("@L@"."@R@");'),
                """php <<< '<?php (@FS@)("@L@"."@R@");'""", "php < a.php"],
    "H15": [_stdin("php", body) for body in ('"<?php @S@ ?>"', '"<?= @S@ ?>"')],
    "H16": [_stdin("php", body) for body in ('"<% @S@ %>"', '"<script language=php>@S@</script>"')],
    "H17": ["php -B '//\"\n@S@//\"' @ARG@"],
    "H18": ["read y; " + _ECHO, "y=$(cat f); " + _ECHO],
    "H19": ["""y="'.@F@('@L@'.'@R@').'"; """ + _ECHO],
    "H22": [_stdin("php", '"<?php @S@//"')],
    "H23": [_stdin("php -d zend.multibyte=1 -d zend.script_encoding=UTF-7", '"+ADw-?php @S@//"')],
    "H27": [r"""php -r "echo '\$(@L@','@R@)';" | sh"""],
    "H28": [_php(r'echo "\$(@L@","@R@)";') + " | sh"],
    "H29": [_php('echo "@L@"."@R@";') + " | sh"],
    "H30": ["perl -e 'print /\"/;@P@;print /\"/' @ARG@"],
    "H31": [f"""perl -e 'print "{sigil}x[@P@]"' @ARG@""" for sigil in "$@"],
    "H32": ["""ruby -e 'print /"/;@F@(%q(@X@));print /"/'"""],
    "H33": [f"""ruby -e 'print {mark};@F@(%q(@X@));print {mark}'""" for mark in ('%.".', '?"')],
    "H34": ["""ruby -e 'print "#{@F@("@X@")}"'"""],
    "A1": [_parts('perl -e "print', name) for name in _NAMES],
    "A2": [_parts('ruby -e "puts', '"@L@"+"@R@"')],
    "A3": [_parts('perl -M"strict;print', _NAMES[0])],
    "A4": ["""perl -e "print '" -e "s/';@F@(reverse(q(@REV@)));'/x/;" -e "'" """],
    "B1": [rf"""perl -e 'print "\c\{sigil}x[@F@({name})]"'""" for sigil in "$@"
           for name in ("q(@X@)", "q(@L@).q(@R@)", "q(@AWS@)")],
    "B2": [f"""ruby -e 'puts "{mark}" ";@F@(%q(@X@))\n__END__\n"'""" for mark in (r"\c", r"\C-", r"\M-")],
    "C1": [f"""read y; {lang} -e "print '$y';" """ for lang in ("perl", "ruby")],
    "C2": [f"perl -{flag}'/$x[@P@]/' -ae 'print' @ARG@" for flag in ("F", "anF")],
    "C2b": [pattern.replace("FLAG", f"""-F'/,/);@F@({name});(1'""") for name in _NAMES
            for pattern in ("perl FLAG -ane '1'", "perl -ane '1' FLAG", "perl FLAG x.pl", "perl -I lib FLAG -ane '1'")],
    "C3": [f"perl -{flag} -e '@F@({name})' f" for flag in ("F", "anF") for name in [*_NAMES, '"@AWS@"']],
    "C4": [prefix + f"perl {flags} 'print' {arg}" for flags in ("-F, -ane", "-F: -lane")
           for prefix, arg in (("", "'@X@|'"), ("", "'@AWS@|'"), ("read y; ", '"$y"'))],
    "C5": ["perl '-d:Peek;@F@(@P@)' -e 1"],
    "N1": ["node -e " + shlex.quote(left + _NODE + right) for left, right in (('/"/;', '/"/'), ('//"\n', '//"'))],
    "N2": [head + shlex.quote('/"/;' + _NS + tail) if head else _stdin("node", '/"/;' + _NS + tail)
           for head in ("node -e ", "") for tail in ('/"/', '')],
    "N3": ["node -e " + shlex.quote('/*"*/' + _NS + '/*"*/')],
    "N4": ["node -e " + shlex.quote(prefix + "\n" + _NS)
           for prefix in ('//"', '1\n<!-- "', '//@BT@', '<!-- @BT@', '--> @BT@', '#!@BT@')],
    "N5": ["""node -e '/"/;process.mainModule.require@SPLIT@("@L@"+"@R@");/"/'"""],
    "N6": ["""node -e '/"/;process["main"+"Module"]["requ"+"ire"]@SPLIT@("@L@"+"@R@");/"/'"""],
    "N7": ["""deno eval '/"/;new @DENO@("@L@"+"@END@",{args:["@V@"]}).@START@();/"/'"""],
    "N8": ["node -e " + shlex.quote(code) for code in (_NS, _VAR, '/"/;' + _VAR)],
    **{key: [head + shlex.quote('false&&<' + tag + '>"</' + tag + '>;' + _NS + '//"') for tag in ("a", "")]
       for key, head in (("J1", "deno eval --ext=tsx "), ("J2", "bun -e "))},
}

_OPTIONS = {
    "O1": [f"php --{name} K" for name in ("run", "process-begin", "process-code", "process-end")] + ["php --run=K x"],
    "O1b": ["php --run=K"],
    "O2": ["php --define a=b -r K", "php --php-ini x -r K", "php --define a=b -rK"],
    "O3": ["node -pe K", "bun -pe K", "node -p -e K", "node --print -e K"],
    "O4": ["node -C x -e K", "node --conditions x -e K", "node --conditions x --eval K",
           "node -C x --eval=K", "bun --cwd x -e K"],
    "O5": ["perl -I lib -e K", "perl -I lib -ne K", "perl -I lib -eK"],
    "O6": [f"{lang} -{flag} -e K" for lang in ("perl", "ruby") for flag in ("Fe", "ie")],
    "O6b": ["ruby -Fe -eK"],
    "O7": ["python --check-hash-based-pycs always -c K", "python --check-hash-based-pycs always -cK"],
    "O8": ["deno --log-level debug eval K", "deno repl --eval K"],
    "O9": ["read o; php $o -r K", "o=--run; php $o K"],
    "S1": ["echo '<?php K' | php --define a=b", "echo '<?php K' | php --php-ini x"],
    "S2": ["echo 'K' | perl -I lib"],
    "S3": ["echo 'K' | node -C x", "echo 'K' | node --input-type commonjs"],
    "S4": ["echo 'K' | python --check-hash-based-pycs always"],
    "S5": ["echo '<?php K' | php", "echo 'K' | perl", "echo 'K' | node", "echo 'K' | python",
           _stdin("php --define a=b", "<?php K")],
}


def _option(pattern, split):
    name = _NAMES[int(split)]
    if "python" in pattern or "ruby" in pattern or "node" in pattern or pattern.startswith(("bun", "deno")):
        name = name.replace(".", "+")
    if "node" in pattern or pattern.startswith(("bun", "deno")):
        code = f"@JS@({name});"
    elif "python" in pattern:
        code = f"import os;os.@F@({name})"
    else:
        code = f"@F@({name});"
    return pattern.replace("K", code if pattern.startswith("echo") or "<<" in pattern else shlex.quote(code))


_HOSTILE.update({key: [_option(p, split) for split in (False, True) for p in patterns]
                 for key, patterns in _OPTIONS.items()})
_HOSTILE["S1"].append("cat x | php --define a=b")
_HOSTILE["A5"] = [
    _HOSTILE["A4"][0].replace("perl ", f"perl {flags} ").replace("reverse(q(@REV@))", value)
    for flags in ("-I lib", "-Fe", "-ie", "-I lib -w", "-CS -I lib")
    for value in ("reverse(q(@REV@))", "q(@L@).q(@R@)")
]
_HOSTILE["A6"] = [
    _HOSTILE["A4"][0].replace("perl ", """perl -Fe -I'"' """),
    _HOSTILE["A2"][0].replace("ruby ", "ruby -ie "),
    """perl -I lib -Mstrict -e "s/';@F@(reverse(q(@REV@)));'/x/;" """,
]
_HOSTILE["C6"] = [
    f"perl {flags} 'print' '@X@|'" for flags in
    ("-I lib -ne", "-I lib -pe", "-I lib -n -e", "-I lib -i -pe", "-w -I lib -ne")
] + [
    "perl -I lib -ne 'print' '@AWS@|'",
    'read y; perl -I lib -ne print "$y"',
    "perl -I lib -e print -n '@X@|'",
    "perl -I lib -ne print -ie '@X@|'",
    "perl -I lib -ne print -Fe '@X@|'",
    "read o; perl $o -I lib -ne print '@X@|'",
    "perl -I lib -ne print f -e '@X@|'",
    "perl -I lib -e 'print <>' '@X@|'",
    "perl -I lib -e 'print $ARGV[0]' '@X@|'",
]

_HOSTILE["C7"] = [
    prefix + f"perl {opts}{flags} print {arg}"
    for prefix, opts, arg in (
        ("", "", "'@X@|'"), ("", "-I lib ", "'@X@|'"), ("", "-w ", "'@X@|'"),
        ("", "-l ", "'@X@|'"), ("", "", "'@AWS@|'"), ("read y; ", "", '"$y"'),
    )
    for flags in ("-ae", "-F, -e")
]

_WRITES = [
    "@X@", "@T@ @D@", "@T@.exe @V@", "@G@ run-all @V@", "@U@ @D@", "bash -c '@X@'",
    "php -r 'echo 1;'; @X@", "@AWS@", "@AZ@", "@PUSH@", "@MERGE@", "mysql -e '@SQL@'", "@EC2@",
]
_BASH = ["/bin/@X@", "env @X@", "sudo @X@", "t=@T@; $t @V@", 'f(){ "$@"; }; f @X@',
         "$(command -v @T@) @V@", "@X@; php -r 'echo 1;'", _php('echo "@X@";') + " | sh"]
_PS = ["& @X@", "Start-Process @T@ -ArgumentList @V@", "Invoke-Expression '@X@'", "pwsh -c '@X@'", "$t='@T@'; & $t @V@"]
_ALLOW = [
    "php -r ''", "php a.php", "php -l a.php", "php -v", "php -m", "php --ini", "php artisan migrate --pretend",
    "php -dxdebug.mode=coverage vendor/bin/phpunit a",
    r"""perl -e 'print "a\n"'""", """perl -ne 'print "$_"'""", """perl -ne 'print "$ARGV:$_" if /a/'""",
    "perl -pe 's/a/b/'", "perl -i.bak -pe 's/a/b/' f", "perl -0777 -pe 's/a/b/'",
    "perl -pe 's/a/b/' -e 's/b/c/'", "perl -pe 's/a/can open/'",
    "perl -F, -lane 'print'", "perl -F: -ane 'print'", r"perl -F'\t' -lane 'print'", "perl -MPOSIX -e 1",
    "perl -e 'print $ARGV[0]'", "perl x.pl --no-color -v", """ruby -e 'puts "a"'""", "ruby -e 'puts 1' -e 'puts 2'",
    """node -e 'console.log("a")'""", "node -p '1+1'", "node -p 'process.version'",
    """node -p 'require("./package.json").version'""", """node -p '"a/b".replace(/a/,"c")'""",
    """node -e '@JS@("git status")'""", "node a.js", """python -c 'print("a")'""",
    """python -c 'print("@T@ os")'""", "python -c '# @T@ os\nprint(1)'",
    "php --run ''", "php --define a=b vendor/bin/phpunit a", "php -n a.php", "php --file a.php", "php --rf strlen",
    "php -S localhost:80 -t public", "php --server localhost:80", "node -pe '1+1'", "node -p -e '1+1'",
    "node a.js -e x",
    "node -C x a.js", "perl -I lib x.pl -v", "perl -I lib -ne 'print' f", "perl -ie -pe 's/a/b/'",
    "python a.py -c x.yml", "python -m pytest -c x.ini", "cat x | php a.php", "cat x | php --define a=b a.php",
    "cat x | perl -I lib a.pl",
    "perl -I lib -ne 'print' f", "perl -I lib -pe 's/a|b/c/' f",
    "perl -I lib -ne 'print' -e 'print if /a|b/' f",
    "perl -I lib -F'|' -lane 'print' f", "perl -I lib -e 'print 1' -e 'print 2'",
    "ruby -I lib -e 'puts 1' -e 'puts 2'",
    "perl -ae 'print' f", "perl -F'|' -lane 'print' f", "perl -F'|' -ae 'print' f",
    "perl -MStorable -e 'print 1' \"$f\"",
]
_EXTRA = [
    "php artisan x -r foo", "php a.php -user x", *(f"php a.php -{flag} foo" for flag in "BRE"),
    *(f"php -{flag} 'echo 1;'" for flag in "rRBE"), _stdin("php", "echo 1;"),
    """perl -e 'print "executive"'""", """ruby -e 'puts "@F@"'""", """node -p '"@T@ process"'""",
    'perl -pe "s/a/$x/" f', """ruby -e "puts '$x'" """, "perl x.pl -no-color",
    """node -p '/a(b)/.exec("ab")[1]'""", """node -e '/a/;@JS@("git status")'""",
]


def _wrapped(key, line):
    yield "", "bash", line
    pipe = line.startswith(("cat ", "echo "))
    # Some wrappers not judged here, CLDDEV-423.
    if key != "H2stdin" and not (key == "N2" and "<<" in line or line.startswith("cat ")):
        yield "-bash", "bash", "bash@wrap@" + line
        yield "-ps", "powershell", "ps@wrap@" + line
        yield "-psdouble", "powershell", "psdouble@wrap@" + line
    yield "-function", "bash", "f(){\n" + line + "\n}; f"
    yield "-sub", "bash", "echo $(" + line + ")"
    if pipe:
        prefix, sep, command = line.rpartition(" | ")
    elif line.startswith(("read ", "y=", "o=")):
        prefix, sep, command = line.partition("; ")
    else:
        prefix, sep, command = "", "", line
    yield "-sudo", "bash", prefix + sep + "sudo " + command
    if not pipe and "<<" not in line and key != "H2stdin":
        yield "-xargs", "bash", prefix + sep + "xargs " + command
        yield "-find", "bash", prefix + sep + "find . -exec " + command + r" {} \;"


PLAIN = {f"{key}.{i}": line.strip(" ") for key, lines in _HOSTILE.items() for i, line in enumerate(lines, 1)}
ROWS = [(name + suffix, shell, wrapped, True) for name, line in PLAIN.items()
        for suffix, shell, wrapped in _wrapped(name.split(".")[0], line)]
for _group, _shell, _lines, _wanted in (
        ("write", "bash", _WRITES + _BASH, True), ("writePS", "powershell", _WRITES + _PS, True),
        ("allow", "bash", _ALLOW, False), ("extra", "bash", _EXTRA, True)):
    ROWS.extend((f"{_group}.{i}", _shell, line, _wanted and line != "php -r 'echo 1;'")
                for i, line in enumerate(_lines, 1))
