"""Python that provably starts no process (CLDDEV-178).

`crew_guards` reads Python code by words: `compile` in `re.compile`, a
variable named `nt`, `system` in a comment, or an `import json` below a file
read all count as "may start a process", and the line is then refused for
naming Terraform or for building a string. This module answers a narrower,
positive question from the parsed code: is every construct in it one that
cannot start a process or load code? Anything not listed here answers no,
and the word reading decides as before.

`provably_inert` is only ever asked about code that reaches the interpreter
byte for byte (`crew_guards._interpreter_names`).
"""
import ast
import encodings
import encodings.aliases
import re

# The modules the code may import, each with the only attributes it may use.
# A module is never used bare (passed, aliased, subscripted), so nothing a
# module re-exports (`glob.os`, `json.codecs`) is reachable.
_MODULES = {
    "base64": "b64decode b64encode urlsafe_b64decode urlsafe_b64encode",
    "collections": "Counter OrderedDict defaultdict deque namedtuple",
    "copy": "copy deepcopy",
    "csv": "DictReader DictWriter QUOTE_ALL QUOTE_MINIMAL QUOTE_NONE reader "
           "writer",
    "datetime": "date datetime time timedelta timezone UTC",
    "difflib": "SequenceMatcher context_diff get_close_matches ndiff "
               "unified_diff",
    "functools": "cmp_to_key lru_cache partial reduce",
    "glob": "escape glob iglob",
    "hashlib": "md5 sha1 sha256 sha384 sha512",
    "html": "escape unescape",
    "html.parser": "HTMLParser",
    "io": "BytesIO StringIO",
    "itertools": "accumulate chain combinations count cycle dropwhile "
                 "groupby islice permutations product repeat starmap "
                 "takewhile zip_longest",
    "json": "JSONDecodeError dump dumps load loads",
    "math": "ceil floor fsum inf isclose isinf isnan log log10 log2 pi prod "
            "sqrt trunc",
    "os": "environ getcwd getenv listdir path sep stat walk",
    "os.path": "abspath basename commonpath dirname exists expanduser "
               "getmtime getsize isabs isdir isfile join normpath realpath "
               "relpath sep split splitext",
    "pathlib": "Path PurePath PurePosixPath",
    "pprint": "pformat pprint",
    "re": "A ASCII DOTALL I IGNORECASE M MULTILINE S VERBOSE X compile "
          "error escape findall finditer fullmatch match search split sub "
          "subn",
    "statistics": "mean median mode pstdev stdev",
    "string": "Template ascii_letters ascii_lowercase ascii_uppercase digits "
              "hexdigits punctuation whitespace",
    "sys": "argv exit maxsize platform stderr stdin stdout version "
           "version_info",
    "textwrap": "dedent fill indent shorten wrap",
    "time": "gmtime localtime mktime monotonic perf_counter sleep strftime "
            "strptime time",
    "urllib.parse": "parse_qs quote quote_plus unquote urlencode urljoin "
                    "urlparse urlsplit",
}
_MODULES = {name: frozenset(attrs.split()) for name, attrs in _MODULES.items()}

# Builtins that run code, reach a name computed at run time, or (python 2's
# `input`) evaluate what they read. Banned by name, bound in the code or not.
_BANNED_NAMES = frozenset((
    "breakpoint", "compile", "copyright", "credits", "delattr", "eval",
    "exec", "execfile", "getattr", "globals", "help", "input", "license",
    "locals", "reload", "setattr", "vars"))
_PLAIN_DUNDERS = frozenset(("__doc__", "__file__", "__name__"))
# Attributes that lead from an ordinary object to a frame or its globals.
_FRAME_ATTR_RE = re.compile(r"_|(?:gi|cr|ag|tb|co|f)_")
# Attributes that name a module or start a process on whatever holds them:
# an ordinary object can hand one out (`Path.parser` is `posixpath`).
_DANGER_ATTR_RE = re.compile(
    r"(?:builtins|genericpath|modules|ntpath|os|parser|pathmod|posix|posixpath"
    r"|startfile|sys|system|(?:exec|fork|popen|posix_spawn|spawn)\w*)\Z")
# Attributes that can put a file where a later import would load it, called
# or only read (`w = path.rename`).
_WRITE_ATTRS = frozenset((
    "chmod", "chown", "copy_into", "hardlink_to", "lchmod", "lchown",
    "link_to", "mkdir", "move", "move_into", "open", "rename",
    "rmdir", "symlink_to", "touch", "unlink", "write", "write_bytes",
    "write_text", "writelines"))
# A source codec is a comment on line 1 or 2 (PEP 263); one line more is read.
# `encoding=` in code is not a comment, so it is not one.
_COOKIE_RE = re.compile("[\ufeff \t\f\v]*#.*coding[:=]")
# Every name such a comment gives, as the tokenizer reads it (`[-\w.]`, ASCII,
# after spaces and tabs). An empty name is not one crew can read.
_COOKIE_NAME_RE = re.compile(r"coding[:=][ \t]*([-\w.]*)", re.ASCII)
_COOKIE_LINES = 3
# The codecs the code may name, by their `encodings` module. Every one reads
# ASCII as ASCII; only UTF-8 reads the rest as the hook does, so the other
# three are vouched for only when the code is all ASCII.
_UTF8 = "utf_8"
_ASCII_CODECS = frozenset(("ascii", "latin_1", "cp1252"))
_MAX_CODE = 200_000


class _No(Exception):
    """The code is not one this module can vouch for."""


def _imports(tree):
    """`(modules, names)` bound by the module-level imports: alias -> module
    name for `import`, and the plain names `from` binds. Every import must
    be a statement of the module itself and listed in `_MODULES`."""
    top = [s for s in tree.body if isinstance(s, (ast.Import, ast.ImportFrom))]
    if sum(isinstance(n, (ast.Import, ast.ImportFrom))
           for n in ast.walk(tree)) != len(top):
        raise _No("nested import")
    # A name that two imports bind would be read against the wrong list
    # between them.
    bound = {}
    for node in top:
        for item in node.names:
            name = item.asname or item.name.split(".")[0]
            source = (getattr(node, "module", None), item.name)
            if bound.setdefault(name, source) != source:
                raise _No("name imported twice " + name)
    modules = {}
    for node in top:
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.name not in _MODULES:
                    raise _No("import " + item.name)
                if "." in item.name and not item.asname:
                    # `import os.path` binds `os`.
                    root = item.name.split(".")[0]
                    if item.name != "os.path":
                        raise _No("dotted import")
                    modules[root] = root
                else:
                    modules[item.asname or item.name] = item.name
            continue
        allowed = _MODULES.get(node.module or "")
        if node.level or allowed is None:
            raise _No("from import")
        for item in node.names:
            if item.name not in allowed:
                raise _No("from import " + item.name)
            if node.module == "os" and item.name == "path":
                modules[item.asname or "path"] = "os.path"
    return modules


def _read_only_open(call):
    """True for `open(path)` and `open(path, 'r'...)`, written out."""
    if any(k.arg is None for k in call.keywords) or \
            any(isinstance(a, ast.Starred) for a in call.args):
        return False
    mode = call.args[1] if len(call.args) > 1 else next(
        (k.value for k in call.keywords if k.arg == "mode"), None)
    return mode is None or (
        isinstance(mode, ast.Constant) and mode.value in ("r", "rb", "rt"))


def _writes(statement, modules, paths):
    """True when `statement` may write or move a file."""
    if _moves(statement, paths):
        return True
    calls = {id(n.func): n for n in ast.walk(statement)
             if isinstance(n, ast.Call)}
    for node in ast.walk(statement):
        call = calls.get(id(node))
        if isinstance(node, ast.Name) and node.id == "open":
            if call is None or not _read_only_open(call):
                return True
        elif isinstance(node, ast.Attribute):
            module = modules.get(node.value.id) \
                if isinstance(node.value, ast.Name) else None
            if node.attr in _WRITE_ATTRS:
                return True
            # `str.replace` takes two arguments or more, `Path.replace`
            # one; `dict.copy` none, `Path.copy` its target.
            if node.attr == "replace" and (call is None or len(call.args) < 2):
                return True
            if node.attr == "copy" and module != "copy" and (
                    call is None or call.args or call.keywords):
                return True
    return False


def _imports_follow_no_write(tree, modules, paths):
    """Refuse an import that runs after anything that may have written the
    module it loads. Only calls in this code can have; a function defined
    here and called before the import is read with its definition."""
    wrote = False
    for statement in tree.body:
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            if wrote:
                raise _No("import after a write")
            continue
        wrote = wrote or _writes(statement, modules, paths)


# `Path` methods that can put a file where a later import loads it.
_MOVE_ATTRS = frozenset((
    "copy", "copy_into", "hardlink_to", "link_to", "move", "move_into",
    "rename", "replace", "symlink_to", "write_bytes", "write_text"))
# The keywords those methods take a destination (or, called off the class,
# the path itself) by. `str.replace` takes none of them.
_DEST_KEYWORDS = frozenset(("self", "target", "target_dir"))


def _pathlib_names(tree):
    """`(classes, modules)`: the names this code binds to a `pathlib` class
    (`from pathlib import Path as P`, and `Q = P` after it) and to the
    `pathlib` module itself (`import pathlib as pl`). Every import is read,
    nested or not; an assignment is followed until nothing new is bound."""
    classes, modules = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "pathlib":
            classes.update(item.asname or item.name for item in node.names)
        elif isinstance(node, ast.Import):
            for item in node.names:
                if item.name == "pathlib":
                    modules.add(item.asname or "pathlib")
    pairs = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            pairs += [(t, node.value) for t in node.targets]
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value:
            pairs.append((node.target, node.value))
    grew = True
    while grew:
        grew = False
        for target, value in pairs:
            if isinstance(target, ast.Name) and target.id not in classes \
                    and _is_path_class(value, classes, modules):
                classes.add(target.id)
                grew = True
    return classes, modules


def _is_path_class(node, classes, modules):
    """True when `node` may be a `pathlib` class: a name bound to one, an
    attribute of the `pathlib` module, a name ending in `Path`, or what
    `type(...)` returns."""
    if isinstance(node, ast.Name):
        return node.id in classes or node.id.endswith("Path")
    if isinstance(node, ast.Attribute):
        return isinstance(node.value, ast.Name) and node.value.id in modules \
            or node.attr.endswith("Path")
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
        and node.func.id == "type"


def _names_a_destination(call):
    """True when `call` hands a method a destination as `Path` methods take
    one: one positional argument, an unpacked one, or a destination keyword
    (`target=`, `target_dir=`, `self=`, or `**`)."""
    if any(isinstance(a, ast.Starred) for a in call.args):
        return True
    if any(k.arg is None or k.arg in _DEST_KEYWORDS for k in call.keywords):
        return True
    return len(call.args) == 1


def _moves(statement, paths=(frozenset(), frozenset())):
    """True when `statement` may move, link or write a file with a `Path`
    method, called off the class (under any name it is bound to) or off an
    instance. `replace` and `copy` written as `str`, `dict`, `datetime` and
    `copy.copy` use them (two or more positional arguments for `replace`,
    none for `copy`, and no destination keyword) are not."""
    classes, modules = paths
    calls = {id(n.func): n for n in ast.walk(statement)
             if isinstance(n, ast.Call)}
    for node in ast.walk(statement):
        if not isinstance(node, ast.Attribute) or node.attr not in _MOVE_ATTRS:
            continue
        owner = node.value
        base = getattr(owner, "id", getattr(owner, "attr", ""))
        if base == "copy" and node.attr == "copy" and base not in classes:
            continue
        call = calls.get(id(node))
        if call is None or _is_path_class(owner, classes, modules):
            return True
        if isinstance(owner, ast.Call) and \
                _is_path_class(owner.func, classes, modules):
            return True  # an instance, made here
        if node.attr == "replace":
            if _names_a_destination(call):
                return True
        elif node.attr != "copy" or call.args or call.keywords:
            return True
    return False


def import_follows_move(code):
    """True when a module-level import of `code` comes after a statement that
    may have moved a file into the place it loads from. False for code that
    does not parse."""
    if len(code) > _MAX_CODE:
        return False
    try:
        tree = ast.parse(code)
        paths = _pathlib_names(tree)
        moved = False
        for statement in tree.body:
            if isinstance(statement, (ast.Import, ast.ImportFrom)):
                if moved:
                    return True
            else:
                moved = moved or _moves(statement, paths)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return False


def _check_bound_only_where_called(tree, paths):
    """A `pathlib` class, and `type`, may only be called or have an attribute
    read: passed on or rebound (`f(Path)`, `Q = P`, `t = type`), the name
    could reach a move under a name nothing here follows."""
    classes, modules = paths
    used = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    used |= {id(n.value) for n in ast.walk(tree)
             if isinstance(n, ast.Attribute)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) \
                and (node.id in classes or node.id == "type"):
            named = node.id
        elif isinstance(node, ast.Attribute) and \
                isinstance(node.value, ast.Name) and node.value.id in modules:
            named = node.value.id + "." + node.attr
        else:
            continue
        if id(node) not in used:
            raise _No("bare " + named)


def _check_attribute(node, modules):
    base = node.value
    if isinstance(base, ast.Name) and base.id in modules:
        if node.attr not in _MODULES[modules[base.id]]:
            raise _No(f"{base.id}.{node.attr}")
        return
    if isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name) \
            and modules.get(base.value.id) == "os" and base.attr == "path":
        if node.attr not in _MODULES["os.path"]:
            raise _No("os.path." + node.attr)
        return
    if node.attr == "__name__" and isinstance(node.ctx, ast.Load):
        return
    if node.attr == "__init__" and isinstance(base, ast.Call) \
            and isinstance(base.func, ast.Name) and base.func.id == "super":
        return
    if _DANGER_ATTR_RE.match(node.attr):
        raise _No("attribute " + node.attr)
    own = isinstance(base, ast.Name) and base.id == "self" \
        and node.attr.startswith("_") and not node.attr.startswith("__")
    if _FRAME_ATTR_RE.match(node.attr) and not own:
        raise _No("attribute " + node.attr)


def _check(tree, isolated):
    modules = _imports(tree)
    # Without `-I` the working directory is on `sys.path`: a module already
    # there, or one a shell redirect writes, runs on import. `sys` is built in.
    if not isolated and any(
            (item.name if isinstance(node, ast.Import) else node.module)
            != "sys" for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for item in node.names):
        raise _No("import without -I")
    paths = _pathlib_names(tree)
    _check_bound_only_where_called(tree, paths)
    _imports_follow_no_write(tree, modules, paths)
    # Each module name may appear only as the object of an attribute.
    owners = {id(n.value) for n in ast.walk(tree)
              if isinstance(n, ast.Attribute)}
    # `os.path` is itself only the object of an attribute.
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "path" \
                and isinstance(node.value, ast.Name) \
                and modules.get(node.value.id) == "os" and id(node) not in owners:
            raise _No("bare os.path")
    for node in ast.walk(tree):
        if type(node).__name__.startswith("Match"):
            # `case object(__class__=c)` reads an attribute with no
            # Attribute node.
            raise _No("match statement")
        if isinstance(node, ast.Name):
            if node.id in modules:
                if id(node) not in owners:
                    raise _No("bare module " + node.id)
            elif node.id in _BANNED_NAMES or (
                    node.id.startswith("__") and node.id not in _PLAIN_DUNDERS):
                raise _No("name " + node.id)
        elif isinstance(node, ast.Attribute):
            _check_attribute(node, modules)


def _codec(name):
    """The `encodings` module python decodes source under codec `name` with,
    found as python finds it but without importing anything: the tokenizer
    reads `utf-8-*` as UTF-8 and `latin-1-*` (and the ISO spellings) as
    Latin-1, then `codecs.lookup` lowercases, normalises and follows
    `encodings.aliases`. `utf-8-sig` is therefore UTF-8, as python treats it.
    None for a name crew does not follow (a dot, which `lookup` may read as
    a submodule)."""
    if not name or "." in name:
        return None
    low = name.lower().replace("_", "-")
    if low == "utf-8" or low.startswith("utf-8-"):
        return _UTF8
    if any(low == p or low.startswith(p + "-")
           for p in ("latin-1", "iso-8859-1", "iso-latin-1")):
        return "latin_1"
    norm = encodings.normalize_encoding(low)
    return encodings.aliases.aliases.get(norm, norm)


def _cookie_readable(code):
    """True when no source codec comment can make python read `code`
    differently from the hook: every name such a comment gives is UTF-8, or
    ASCII, Latin-1 or cp1252 over all-ASCII code. An unknown name is no."""
    for line in re.split(r"\r\n|\r|\n", code)[:_COOKIE_LINES]:
        if not _COOKIE_RE.match(line):
            continue
        names = _COOKIE_NAME_RE.findall(line)
        if not names:
            return False
        for name in names:
            codec = _codec(name)
            if codec == _UTF8:
                continue
            if codec not in _ASCII_CODECS or not code.isascii():
                return False
    return True


def provably_inert(code, isolated=False):
    """True when python `code`, run exactly as written, can start no process
    and load no code. `isolated`: it runs under `python -I`. False for
    anything else, a syntax error included."""
    if len(code) > _MAX_CODE or "\0" in code:
        return False
    if not _cookie_readable(code):
        return False
    try:
        _check(ast.parse(code), isolated)
    except (_No, SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return True


# --- python that only reads git (CLDDEV-178 follow-up) ----------------------
#
# `subprocess` to run read-only `git` and nothing else: the argv written out
# as a list, the program and subcommand literals, every option listed, no
# word that could be an unlisted option, no file write and no environment
# access anywhere in the code. The caller requires `python -I`.
# CLDDEV-247 round 3 (Codex r2 on #888): only object and ref reads. `diff`,
# `log`, `show`, `status` and `ls-files` can start clean/smudge filters, text
# conversion, a diff helper, the file-system monitor or signature checking
# (gpg) from configuration the code cannot see, so they are not on the list.
# CLDDEV-247 round 6 (Codex r5 on #888): none is left. In a partial clone a
# missing object starts a lazy `git fetch` (a process, the network, a packfile
# written), and each of the six round 5 subcommands reaches one, measured with
# git 2.53.0 and GIT_TRACE against a local promisor remote: `cat-file` and
# `for-each-ref` on a missing ref target, `ls-tree` and `rev-parse REV:path`
# under `--filter=tree:0`, `merge-base` under `--filter=object:type=blob` and
# `rev-list --objects` under `--filter=blob:none`. `GIT_NO_LAZY_FETCH` (kept in
# the environment below) stops that only on a git that checks it (2.44.1 and
# later, and the 2.39.4 backport; 2.44.0 does not), which the code cannot
# show. The proof below stays, so a subcommand that cannot reach an object
# read can be added back with its own evidence.
_GIT_READS = frozenset()
# The one git that is run (no PATH lookup) and the one environment it gets
# (nothing inherited: no GIT_* variables, no HOME config, no system config).
_GIT_PROGRAM = "/usr/bin/git"
# CLDDEV-247 round 5 (Codex r4 on #888): `GIT_NO_LAZY_FETCH=1` and
# `core.useReplaceRefs=false` (no replacement object swapped in) are part of
# the one environment and prefix. The variable is honoured only by git 2.44.1
# and later and the 2.39.4 backport (2.44.0 ignores it), so it is not what
# keeps a lazy fetch out: see `_GIT_READS`.
_GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_LAZY_FETCH": "1"}
# CLDDEV-247 round 4 (Codex r3 on #888): every call starts with exactly these
# global options, so a configured pager (stdout is not a terminal either: it
# is captured, see `_captures_stdout`), the file-system monitor hook and
# index refreshes are off before the subcommand is read.
_GIT_PREFIX = ("--no-pager", "--no-optional-locks", "-c",
               "core.fsmonitor=false", "-c", "core.useReplaceRefs=false")
_GIT_FLAG_RE = re.compile(
    r"--|-[rzpqste]|-[Un]\d+|-\d+|--(?:abbrev-ref|cached|count|is-ancestor"
    r"|name-only|name-status|no-color|no-ext-diff|no-renames|no-textconv"
    r"|numstat|oneline|porcelain|quiet|reverse|short|stat|verify)")
# CLDDEV-247 round 5 (Codex r4 on #888): `call` and `check_call` never read
# the pipe, so a read that fills it hangs; only `run` and `check_output`
# (which collect stdout) are vouched for.
_RUNNERS = frozenset(("check_output", "run"))
_RUN_KEYS = frozenset((
    "capture_output", "check", "encoding", "env", "errors", "stderr",
    "stdout", "text", "timeout", "universal_newlines"))
_STREAMS = frozenset(("DEVNULL", "PIPE", "STDOUT"))
_SUB_ATTRS = _STREAMS | frozenset(("CalledProcessError",))


def _text(node):
    value = getattr(node, "value", None) if isinstance(node, ast.Constant) \
        else None
    return value if isinstance(value, str) else None


def _sub_attr(node, names):
    return isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
        and node.value.id == "subprocess" and node.attr in names


def _literal_loop_names(tree):
    """Names bound only as the target of a `for` over a written-out list of
    non-empty strings none of which starts with `-` (an empty one would let
    a suffix decide whether the word is an option)."""
    good, targets = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name) \
                and isinstance(node.iter, (ast.List, ast.Tuple)) \
                and all(_text(e) and not _text(e).startswith("-")
                        for e in node.iter.elts):
            good.add(node.target.id)
            targets.add(id(node.target))
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load) \
                and id(node) not in targets:
            good.discard(node.id)
        elif isinstance(node, ast.arg):
            good.discard(node.arg)
        elif isinstance(node, ast.ExceptHandler):
            good.discard(node.name)
    return good


def _not_an_option(node, loops):
    """True when `node`'s value cannot start with `-`."""
    while isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        node = node.left
    if isinstance(node, ast.JoinedStr) and node.values:
        node = node.values[0]
    if isinstance(node, ast.Name):
        return node.id in loops
    value = _text(node)
    return bool(value) and not value.startswith("-")


def _env_is_clean(node):
    """True when `node` is the written-out dict `_GIT_ENV`, exactly: every
    key written once. CLDDEV-247 round 6 (Codex r5 on #888): a key written
    twice collapses to one entry, so a duplicate could stand in for a missing
    key and the child would run without it."""
    if not isinstance(node, ast.Dict) or None in node.keys:
        return False
    keys = [_text(k) for k in node.keys]
    return len(keys) == len(set(keys)) == len(_GIT_ENV) \
        and set(keys) == set(_GIT_ENV) \
        and all(_text(v) == _GIT_ENV[k] for k, v in zip(keys, node.values))


def _captures_stdout(call):
    """True when the call's stdout is a pipe, never the terminal."""
    if call.func.attr == "check_output":
        return not any(k.arg == "stdout" for k in call.keywords)
    return any(
        k.arg == "capture_output" and isinstance(k.value, ast.Constant)
        and k.value.value is True
        or k.arg == "stdout" and _sub_attr(k.value, ("PIPE",))
        for k in call.keywords)


def _check_git_call(call, loops):
    if len(call.args) != 1 or \
            not isinstance(call.args[0], (ast.List, ast.Tuple)):
        raise _No("argv not written out")
    envs = [k for k in call.keywords if k.arg == "env"]
    if len(envs) != 1 or not _env_is_clean(envs[0].value):
        raise _No("git environment not the written-out clean one")
    for key in call.keywords:
        if key.arg not in _RUN_KEYS or key.arg in ("stdout", "stderr") \
                and not _sub_attr(key.value, _STREAMS):
            raise _No("run option")
    argv = list(call.args[0].elts)
    if any(isinstance(a, ast.Starred) for a in argv) or not argv \
            or _text(argv[0]) != _GIT_PROGRAM:
        raise _No("program")
    if not _captures_stdout(call):
        raise _No("stdout not captured")
    if tuple(_text(a) for a in argv[1:1 + len(_GIT_PREFIX)]) != _GIT_PREFIX:
        raise _No("git global options")
    rest = argv[1 + len(_GIT_PREFIX):]
    if not rest or _text(rest[0]) not in _GIT_READS:
        raise _No("subcommand")
    paths = False
    for arg in rest[1:]:
        value = _text(arg)
        if paths:
            continue
        if value == "--":
            paths = True
        elif value is not None and value.startswith("-"):
            if not _GIT_FLAG_RE.fullmatch(value):
                raise _No("git option " + value)
        elif value is None and not _not_an_option(arg, loops):
            raise _No("word that may be an option")


class _Blank(ast.NodeTransformer):
    """Each checked `subprocess` use becomes the plain values it passes."""

    def visit_Call(self, node):  # pylint: disable=invalid-name
        if _sub_attr(node.func, _RUNNERS):
            parts = list(node.args[0].elts) + [
                k.value for k in node.keywords
                if k.arg not in ("stdout", "stderr")]
            return ast.Tuple(elts=[self.visit(p) for p in parts],
                             ctx=ast.Load())
        return self.generic_visit(node)

    def visit_Attribute(self, node):  # pylint: disable=invalid-name
        if _sub_attr(node, _SUB_ATTRS):
            return ast.Name(id="Exception", ctx=ast.Load())
        return self.generic_visit(node)


def _check_git_reads(tree):
    imported = False
    for statement in tree.body:
        if isinstance(statement, ast.Import):
            kept = [a for a in statement.names if a.name != "subprocess"
                    or a.asname]
            imported = imported or len(kept) != len(statement.names)
            statement.names = kept
    if not imported:
        raise _No("no subprocess import")
    tree.body = [s for s in tree.body
                 if not (isinstance(s, ast.Import) and not s.names)]
    loops, called = _literal_loop_names(tree), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            raise _No("class")
        if isinstance(node, ast.Attribute) and node.attr in (
                "environ", "environb", "getenv", "getenvb", "putenv",
                "unsetenv") or \
                isinstance(node, ast.ImportFrom) and node.module == "os":
            raise _No("environment")
        if isinstance(node, ast.Call) and _sub_attr(node.func, _RUNNERS):
            _check_git_call(node, loops)
            called.add(id(node.func))
    owners = {id(n.value) for n in ast.walk(tree)
              if isinstance(n, ast.Attribute)
              and (id(n) in called or _sub_attr(n, _SUB_ATTRS)
                   and isinstance(n.ctx, ast.Load))}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "subprocess" \
                and id(node) not in owners:
            raise _No("other use of subprocess")
    tree = ast.fix_missing_locations(_Blank().visit(tree))
    modules, paths = _imports(tree), _pathlib_names(tree)
    if any(_writes(s, modules, paths) for s in tree.body):
        raise _No("file write")
    return ast.unparse(tree)


def provably_git_reads(code):
    """True when python `code`, run under `-I`, can start no process but a
    read-only `git` and load no code. False for anything else."""
    if len(code) > _MAX_CODE or "\0" in code or not hasattr(ast, "unparse") \
            or not _cookie_readable(code):
        return False
    try:
        rest = _check_git_reads(ast.parse(code))
    except (_No, SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return provably_inert(rest, True)
