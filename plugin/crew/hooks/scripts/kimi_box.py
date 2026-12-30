"""The isolated copy a Kimi crew role works in (CLDDEV-403).

`crew_kimi_agent.py` never starts Kimi in the repository. It starts it in a
temporary directory this module fills:

  <box>/tree              the working directory: the repository's files as they
                          are on disk now, less the ones left out below
  <box>/tree/.kimi-code/  `local.toml` (crew's rules for this run) and
                          `files.txt` (what is here, and what was left out)
  <box>/io                the prompt, the agent file, an empty skills directory

WHAT IS COPIED. Every file git tracks plus every untracked file it does not
ignore, working-tree content. LEFT OUT, and named in `files.txt` by path and
reason only: a name on `DENIED_NAMES`, a link or anything that is not a regular
file inside the repository, a file `secret_rule` matches, a binary file, and
the project files Kimi Code loads by itself (`kimi_probe.KIMI_PROJECT_FILES`),
because this workspace is trusted so that crew's own rules load.

WHAT HOLDS KIMI TO THE BOX. The role's allowlist has no search and no shell
(`crew_kimi_agent.ROLE_TOOLS`), and `local.toml` denies `Read` outside the box.
`audit` then reads the tool calls the run reported. That last step detects; it
does not prevent.

NOTHING IS GUESSED. `Refused` is raised for a git call that failed, a file that
could not be read or written, a size over the cap, or a box path the rule could
not name exactly. A caller must answer it by not launching Kimi: there is no
partial box and no fallback to the real tree. A Kimi Code version is used only
when it is in `VERIFIED`.

KNOWN LIMITS. The name list and the patterns know the shapes they know. A
secret in neither is copied when it sits in a tracked or unignored file.
"""
import fnmatch
import json
import os
import re
import stat
import subprocess
import sys

import crew_never
import crew_reference
import env_guard
import kimi_probe
import review_checks

# (version, sys.platform) pairs on which the run's rules were seen to load
# before the first tool call and to hold. Add one only after that check, on made-up
# files: README, "Agents on Kimi".
# 2.11.1 on Windows: 2026-12-30, five runs, one of them without the rule.
VERIFIED = frozenset((("2.11.1", "win32"),))
_VERSION = re.compile(r"\d+\.\d+\.\d+")
VERSION_TIMEOUT = 30

MAX_FILES = 50000
MAX_BYTES = 256 << 20
GIT_TIMEOUT = 60
SNIFF = 8192
CHUNK = 1 << 20

TREE = "tree"
IO = "io"
OWN = ".kimi-code"
RULES = "local.toml"
LISTING = OWN + "/files.txt"
TRUST = "KIMI_CODE_TRUST_WORKSPACE"

# Matched without case against every segment of a path, or, for a pattern with a
# `/`, against that many consecutive segments.
DENIED_NAMES = (
    ".env", ".env.*", ".env-*", ".env_*", "*.env", ".envrc",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.ppk", "*.kdbx",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
    "*.tfvars", "*.tfvars.json", "*.tfstate", "*.tfstate.*",
    ".npmrc", ".pypirc", ".netrc", "_netrc", ".git-credentials", ".pgpass", ".htpasswd",
    ".aws", ".ssh", ".gnupg", ".azure", ".kube", "kubeconfig*", ".docker/config.json",
    "appsettings*.json", "web.config",
    "*secret*.json", "*secret*.yml", "*secret*.yaml", "*secret*.toml", "*secret*.ini",
)
# As above, but a file with a source or document suffix is code about
# credentials, not a store of them; its content is still scanned.
DENIED_WORDS = ("credentials*", "secrets.*")
SOURCE_SUFFIXES = (
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".java", ".kt",
    ".cs", ".rb", ".php", ".c", ".h", ".cc", ".cpp", ".hpp", ".swift", ".scala", ".sh", ".ps1",
    ".sql", ".tf", ".md", ".rst", ".html", ".css",
)
TEMPLATES = (".env.example", ".env.sample", ".env.template")

# Tools a role is refused by rule as well as by its allowlist.
RULED_OUT = ("Bash", "Write", "Edit", "Grep", "Glob", "FetchURL", "ReadMediaFile", "Agent",
             "mcp__*")
# A box path holding any of these could not be written into a rule as itself.
_NOT_LITERAL = re.compile(r"[\\*?\[\]{}()!+@|,'\"$^#%\x00-\x1f\x7f]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
# The patterns take quadratic time on a long unbroken run of word characters,
# so text holding one is not scanned and not sent.
_LONG_RUN = re.compile(r"[\w.+-]{2000}")
LONG_RUN = "unscannable-text"
_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT


class Refused(Exception):
    """No box can be built; the message is the reason."""


# --- what is never sent -------------------------------------------------------

def _segments(rel):
    return [part.casefold().rstrip(". ") or part for part in rel.split("/") if part]


def denied_name(rel):
    """The `DENIED_NAMES` or `DENIED_WORDS` pattern the `/`-separated path
    `rel` matches, or None."""
    parts = _segments(rel)
    if not parts:
        return None
    template = parts[-1].endswith(TEMPLATES)
    for pattern in DENIED_NAMES:
        width = pattern.count("/") + 1
        for at in range(len(parts) - width + 1):
            if template and at + width == len(parts):
                continue
            if fnmatch.fnmatchcase("/".join(parts[at:at + width]), pattern):
                return pattern
    for pattern in DENIED_WORDS:
        for at, part in enumerate(parts):
            if at == len(parts) - 1 and part.endswith(SOURCE_SUFFIXES):
                continue
            if fnmatch.fnmatchcase(part, pattern):
                return pattern
    return None


def _project_file(rel):
    names = {name.casefold() for name in kimi_probe.KIMI_PROJECT_FILES}
    return any(part in names for part in _segments(rel))


def secret_values(env=None):
    """(name, value) of each secret-named variable long enough to look for."""
    source = os.environ if env is None else env
    return tuple((name, value) for name, value in source.items()
                 if len(value) >= crew_never.ENV_VALUE_MIN and env_guard.is_secret_name(name))


def _quick(pattern):
    """`pattern` without a leading optional run of name characters. Whether it
    matches somewhere is the same question, asked many times faster."""
    lead, text = r"(?i)[\w.-]*(?:", pattern.pattern
    return re.compile("(?i)(?:" + text[len(lead):]) if text.startswith(lead) else pattern


_RULES = tuple((name, _quick(pattern)) for name, pattern in
               (*crew_reference.SECRET_PATTERNS, ("bearer-token", crew_never.BEARER_RE)))


def secret_rule(text, values):
    """The name of the first rule `text` matches, or None. Never the value."""
    if _LONG_RUN.search(text):
        return LONG_RUN
    for name, value in values:
        if value in text:
            return f"env:{name}"
    for name, pattern in _RULES:
        if pattern.search(text):
            return name
    return None


def withheld(prompt, paths, values=None):
    """Why this prompt must not be sent, or None. `paths` are the files the
    change it carries touches."""
    for rel in paths:
        pattern = denied_name(rel)
        if pattern:
            return f"the change touches a file crew does not send ({pattern})"
    rule = secret_rule(prompt, secret_values() if values is None else values)
    return f"the text matches {rule}" if rule else None


# --- the version ----------------------------------------------------------------

def version_problem(exe, runner, directory):
    """None when `exe` is a Kimi Code in `VERIFIED` on this platform, else why
    not. `runner` is `kimi_probe.probe`'s: (cmd, env, timeout, cwd)."""
    try:
        out, _err, code, timed_out = runner([exe, "--version"], kimi_probe.kimi_env(),
                                            VERSION_TIMEOUT, directory)
    except Exception as exc:  # pylint: disable=broad-except  # any failure is could-not-tell
        return f"the Kimi Code version could not be read ({type(exc).__name__})"
    said = (out or "").strip()
    if timed_out or code != 0 or not _VERSION.fullmatch(said):
        return "the Kimi Code version could not be read"
    if (said, sys.platform) not in VERIFIED:
        return f"Kimi Code {said} on {sys.platform} is not a version crew has verified"
    return None


# --- the box --------------------------------------------------------------------

def _listed(root):
    """Every path git tracks or would let you add, `/`-separated, once each."""
    git = review_checks.resolve_executable("git")
    if not git:
        raise Refused("git is not on PATH")
    names = []
    env = dict(kimi_probe._git_env(), GIT_OPTIONAL_LOCKS="0")  # pylint: disable=protected-access
    for extra in ((), ("--others", "--exclude-standard")):
        try:
            done = subprocess.run([git, "-c", "core.fsmonitor=false", "ls-files", "-z", *extra],
                                  cwd=root, env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=GIT_TIMEOUT, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise Refused(f"git ls-files could not run ({type(exc).__name__})") from exc
        if done.returncode != 0:
            raise Refused(f"git ls-files exited {done.returncode}")
        names += [os.fsdecode(raw) for raw in done.stdout.split(b"\0") if raw]
    return list(dict.fromkeys(names))


def _bad_path(rel):
    """Why `rel` is not a plain relative path to one file, or None."""
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "not a regular file"
    if _CONTROL.search(rel) or (os.name == "nt" and re.search(r'[\\:<>"|?*]', rel)):
        return "a name crew does not copy"
    try:
        rel.encode("utf-8")
    except UnicodeEncodeError:
        return "a name crew does not copy"
    return None


def _same(one, other):
    return os.path.normcase(os.path.normpath(one)) == os.path.normcase(os.path.normpath(other))


class _Copy:
    """One pass over the repository's files into `<box>/tree`."""

    def __init__(self, root, tree):
        self.root = os.path.realpath(root)
        self.tree = tree
        self.values = secret_values()
        self.parents = {}
        self.room = MAX_BYTES
        self.copied = []
        self.left_out = []

    def _inside(self, folder):
        """True when the directory `folder` is itself, not a way out of the tree."""
        if folder not in self.parents:
            path = os.path.join(self.root, *folder.split("/")) if folder else self.root
            self.parents[folder] = _same(os.path.realpath(path), path)
        return self.parents[folder]

    def _read(self, path):
        """(bytes, None) or (None, why it is left out)."""
        flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_BINARY", 0))
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None, "not a regular file"
            head = fh.read(SNIFF)
            if b"\0" in head:
                return None, "a binary file"
            chunks, size = [head], len(head)
            while chunks[-1] and size <= self.room:
                chunks.append(fh.read(CHUNK))
                size += len(chunks[-1])
        if size > self.room:
            raise Refused(f"the repository's files are over the {MAX_BYTES} byte cap")
        data = b"".join(chunks)
        return (None, "a binary file") if b"\0" in data else (data, None)

    def _why_not(self, rel):
        """Why the listed path is left out by name or kind, or None; "" when
        the file is gone (a deletion not yet staged)."""
        why = _bad_path(rel)
        if why:
            return why
        pattern = denied_name(rel)
        if pattern:
            return f"a name crew does not send ({pattern})"
        if _project_file(rel):
            return "a file Kimi Code would load by itself"
        try:
            info = os.lstat(os.path.join(self.root, *rel.split("/")))
        except (FileNotFoundError, NotADirectoryError):
            return ""
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE
                or not self._inside(rel.rpartition("/")[0])):
            return "a link"
        return None if stat.S_ISREG(info.st_mode) else "not a regular file"

    def add(self, rel):
        why = self._why_not(rel)
        if why is not None:
            if why:
                self.left_out.append((rel, why))
            return
        data, why = self._read(os.path.join(self.root, *rel.split("/")))
        if data is None:
            self.left_out.append((rel, why or "not readable"))
            return
        rule = secret_rule(data.decode("utf-8", errors="replace"), self.values)
        if rule:
            self.left_out.append((rel, f"content crew does not send ({rule})"))
            return
        target = os.path.join(self.tree, *rel.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "xb") as fh:
            fh.write(data)
        self.room -= len(data)
        self.copied.append(rel)


def rules_text(box, tools):
    """`local.toml` for a role allowed `tools`: no `Read` outside `box`, and no
    tool of `RULED_OUT`. Kimi's `**` does not match a name that starts with a
    dot, hence the two further alternatives."""
    inside = box.replace("\\", "/") if os.name == "nt" else box
    if _NOT_LITERAL.search(inside) or inside.startswith("//") or not os.path.isabs(box):
        raise Refused("the temporary directory's path cannot be written into a rule; "
                      "set TMPDIR to a plain one")
    denied = ["Read(!{%s})" % ",".join(inside + tail for tail in ("/**", "/**/.*", "/**/.*/**"))]
    denied += [name for name in RULED_OUT if name not in tools]
    return "".join(f"[[permission.rules]]\ndecision = \"deny\"\npattern = '{pattern}'\n\n"
                   for pattern in denied)


def _write(path, text):
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _listing(copy):
    lines = ["Files in this copy of the repository, one path a line:", "", *sorted(copy.copied)]
    if copy.left_out:
        lines += ["", "Left out of this copy (path - reason):", ""]
        lines += [f"{_CONTROL.sub('?', rel).encode('utf-8', 'replace').decode('utf-8')} - {why}"
                  for rel, why in sorted(copy.left_out)]
    return "\n".join(lines) + "\n"


def build(root, box, tools):
    """Fill the empty directory `box`; return (tree, io). `box` must be its own
    real path. Raises Refused when any part cannot be done in full."""
    if not _same(os.path.realpath(box), box):
        raise Refused("the temporary directory is reached through a link")
    outside = kimi_probe._inside_a_repository(box)  # pylint: disable=protected-access
    if outside:
        raise Refused(f"the temporary directory cannot hold the copy: {outside}")
    rules = rules_text(box, tools)
    tree, scratch = os.path.join(box, TREE), os.path.join(box, IO)
    try:
        for folder in (tree, scratch, os.path.join(tree, OWN)):
            os.mkdir(folder)
        copy = _Copy(root, tree)
        names = _listed(root)
        if len(names) > MAX_FILES:
            raise Refused(f"the repository has {len(names)} files, over the {MAX_FILES} cap")
        for rel in names:
            copy.add(rel)
        listing = _listing(copy)
        if secret_rule(listing, copy.values):
            raise Refused("a file's name matches a secret pattern")
        _write(os.path.join(tree, *LISTING.split("/")), listing)
        _write(os.path.join(tree, OWN, RULES), rules)
    except (OSError, ValueError) as exc:
        raise Refused(f"the copy could not be made ({type(exc).__name__})") from exc
    return tree, scratch


# --- after the run ----------------------------------------------------------------

def _calls(stdout):
    """Every tool call the stream reports, as (name, arguments); arguments is
    None when they cannot be read."""
    for line in (stdout or "").split("\n"):
        if not line.strip():
            continue
        event = json.loads(line)
        calls = event.get("tool_calls") if isinstance(event, dict) else None
        for call in calls or ():
            function = call["function"]
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    arguments = None
            yield str(function["name"]), arguments if isinstance(arguments, dict) else None


def _outside(path, tree, box):
    if path.startswith("~") or "\0" in path:
        return True
    real = os.path.normcase(os.path.realpath(os.path.join(tree, path)))
    top = os.path.normcase(os.path.realpath(box))
    try:
        return os.path.commonpath([real, top]) != top
    except ValueError:
        return True


def audit(stdout, tree, box, tools):
    """Why the run's answer must not be used, or None: a tool outside `tools`,
    or a `Read` of a path outside `box`, or a call that cannot be read. An
    attempt counts whether or not Kimi refused it."""
    try:
        for name, arguments in _calls(stdout):
            if name not in tools:
                return f"the run called {name}, which this role may not use"
            if name == "Read":
                path = (arguments or {}).get("path")
                if not isinstance(path, str) or not path:
                    return "the run made a Read call whose path cannot be read"
                if _outside(path, tree, box):
                    return f"the run asked to read outside its copy: {path}"
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
        return f"the run's tool calls could not be read ({type(exc).__name__})"
    return None
