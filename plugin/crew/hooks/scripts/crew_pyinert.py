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
    "copy_into", "hardlink_to", "link_to", "mkdir", "move", "move_into",
    "open", "rename", "symlink_to", "touch", "write", "write_bytes",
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
