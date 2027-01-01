"""CLDDEV-381 section 3.4. Input for readers only."""
from cloud_only_prints_rows import ROWS as OLD, _WRITES, fill


def php(code):
    return "php -r '" + code + "'"


LINE = php("echo strtoupper(1);")
PIPE = LINE + " | head"
WRAP = 'bash -c "' + LINE + '"'
PY = "import re; re.compile('x'); ' '.join([])"
ROWS = [row for row in OLD if row[0].startswith("H")]


def _group(label, lines, wanted=True, shell="bash"):
    ROWS.extend((f"{label}-{i}", shell, fill(line), wanted) for i, line in enumerate(lines))


_group("allowed", map(php, [
    "echo PHP_VERSION;", 'foreach (json_decode(file_get_contents("a")) as $x) echo $x;',
    "echo 1;", r'echo "a\n";', 'print("a");', "echo (1+2);", "echo 10/2;",
    "json_encode([1], JSON_PRETTY_PRINT|JSON_UNESCAPED_SLASHES);",
    "echo count(array_keys([])), abs(intval(1)), time(), md5(1), preg_quote(1), phpversion();",
]), False)
_group("line", [
    LINE, 'cat a.json | ' + php('echo file_get_contents("php://stdin");'),
    "cd X && " + PIPE + " -1", "sed -i s/a/b/ f && " + LINE + " x; php vendor/bin/phpunit a 2>&1",
    'echo "a # b" && ' + LINE, LINE + " -- -d", LINE + " a 2>&1", LINE + " 2>/dev/null",
    "cd X && " + LINE + "\necho a", LINE + " || pwd\n\npwd", PIPE + "\npwd", "\n" + LINE + "\n",
    LINE + "; " + LINE, "/usr/local/bin/php8.3" + LINE[3:],
], False)
_group("code", map(php, [
    "strlen(1) |> trim(1)", "strlen(1) | > trim(1)", "$f(1)", "$a->b(1)", "($a->b)(1)",
    "$a?->b(1)", '"{$a(1)}"', '"$' + '{a}"', "$$a", "<<<", "#[A]", r"\strlen(1)",
    "require", "include_once", "eval", "new", "::", "fn", "function", "use", "namespace",
    "$_ENV", 'echo "@T@";', 'echo "@V@";',
    *(f"file({arg})" for arg in ('"expect://a"', '"phar://a"', '"a"."b"', '$argv[1]', r'"\x65"')),
    *(name + "(1)" for name in
      "array_map usort call_user_func file_put_contents unserialize mail dl ini_set putenv getenv".split()),
]))
_group("suffix", [LINE + " " + tail for tail in (
    "-d", "$x", "| sh", "| cat | bash", "| xargs", "| tee", "|& sh", "| php", "|\nsh",
    "> f", ">> f; sh f", "> >(sh)", ">&3", "& sh", "; git @V@", "; " + WRAP,
)])
_group("prefix", [prefix + PIPE for prefix in (
    "head(){ sh; }; ", "alias head=sh; ", "hash -p /bin/sh head; ", "PATH=. ", "cp /bin/sh head; ",
    "sed -i ~/bin/head; ", "echo a # '\nhead(){ sh; }\n# '\n", "echo a;# '\nhead(){ sh; }\n# '\n",
    "exec > f; ", "coproc sh; ", "ls; ",
    *("echo " + arg + "; " for arg in (
        '"$((PATH=0))"', '"$[PATH=0]"', '"$' + '{PATH:=0}"', '"$(pwd)"', '"@BT@pwd@BT@"',
        r"$'a\'b'", '$"a"', r'"a\"b"', "$x", '"$x"')),
)])
_group("wrap", [form.replace("%", LINE) for form in (
    "bash -c \"%\"", "env %", "sudo %", "xargs %", r"find . -exec % {} \;", "watch %", "./%",
    "echo $(%)", "x=$(%); $x", 'eval "$(%)"', 'bash <<< "$(%)"', "{ %; }", "( % )",
    "while true; do %; done", "if true; then %; fi", "f(){ %; }; f",
    """awk 'BEGIN{@F@("php -r \\047echo strtoupper(1);\\047")}'""",
    """awk 'BEGIN{"php -r \\047echo strtoupper(1);\\047" | getline}'""",
)])
_group("options", ["php -d x=y" + LINE[3:], LINE.replace("-r", "-B"),
                   'php -r"echo strtoupper(1);"', 'php -r "echo strtoupper(1);"'])
_group("ps", [WRAP, WRAP + " | iex", "iex (" + WRAP + ")"], True, "powershell")
_group("writes", _WRITES + [LINE + "; " + w for w in _WRITES])
_group("py", ['python -c "' + PY + '"', "python <<'EOF'\n" + PY + "\nEOF"], False)
_group("python", ['python -c "' + code + '"' for code in (
    PY.replace("x'", "Terraform'"), "compile('x'); ' '.join([])", PY + "; re.sre_compile('x')",
    *(prefix + "\n" + PY[11:] for prefix in (
        "import builtins as re", "from x import re", "import re; re = builtins",
        "import re\nfor re in []: pass", "import re; re.compile = os.@F@", "import builtins as ｒｅ",
        "from x import a, re", "import re; globals()", "import re; import subprocess; subprocess.run('@X@')",
        "import re; import subprocess; subprocess.run('@L@'+'@R@')")),
)])
