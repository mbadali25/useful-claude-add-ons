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
reason only: a name `denied_name` matches, a path the repository's own
`.claude/secrets-denylist` or `Read(...)` deny rules cover, a link or anything
that is not a regular file under its own full name inside the repository, a file
git keeps in another form (a `filter` attribute other than LFS's), a file
`secret_rule` matches, a file holding a NUL byte, and the project files Kimi Code loads by
itself (`kimi_probe.KIMI_PROJECT_FILES`), because this workspace is trusted so
that crew's own rules load.

A CHANGE sent as a diff is held to the same tests, on the whole of each file it
touches, before and after (`change_withheld`): a hunk alone does not show what
kind of file it came from.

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
import posixpath
import re
import stat
import subprocess
import sys

import crew_graph_ignore
import crew_reference
import env_guard
import kimi_probe
import review_checks
import review_patch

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
    "appsettings*.json", "local.settings.json", "web.config", "connectionstrings.config",
    "wp-config.php", "*.publishsettings", "*.ovpn", "*.p8", "*.pk8", "*.pkcs12", "*.gpg",
    ".secret", ".secrets", "secret", "secrets", "*.secret", "*.secrets",
    "passwd", "password", "passwords", ".htpasswd*", "pgpass.conf", ".my.cnf", ".mylogin.cnf",
    ".vault_pass*", ".vault-pass*", "vault_pass*", "vault-pass*", ".vault-token", ".vault_token",
    "vault.yml", "vault.yaml", ".token", "*.token", "token.json", "tokens.json", "auth.json",
    ".dockercfg", ".terraformrc", "terraform.rc", ".boto", ".s3cfg", ".config/gcloud",
    "*credentials*.json", "service-account*.json", "service_account*.json",
    *("*secret*." + suffix for suffix in (
        "json", "yml", "yaml", "toml", "ini", "txt", "cfg", "conf", "properties", "xml", "csv")),
    "*password*.txt", "*password*.csv",
)
# As above, but a file with a source or document suffix is code about
# credentials, not a store of them; its content is still scanned.
_ENV_WORDS = ("env.*", "*.env.*")
DENIED_WORDS = ("credentials*", "secret.*", "secrets.*", "password.*", "passwords.*",
                *_ENV_WORDS)
SOURCE_SUFFIXES = (
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".java", ".kt",
    ".cs", ".rb", ".php", ".c", ".h", ".cc", ".cpp", ".hpp", ".swift", ".scala", ".sh", ".ps1",
    ".sql", ".tf", ".md", ".rst", ".html", ".css",
)
TEMPLATES = (".env.example", ".env.sample", ".env.template")
# What an editor or a hand-made backup adds to a name, taken off before the
# name is compared (the name as it stands is compared too).
_BACKUP = re.compile(
    r"(?:~\d+~|~|[ ._-]+(?:bak|backup|old|orig|save|saved|copy|tmp|temp|new|rej|sw[nopx]|prev"
    r"|previous|disabled|off|dist|local|txt)(?:[._-]?\d+)*|[._-]\d[\dtz:._-]*| ?\(\d+\))$")
# A Windows short name stands for another file, whose own name is not known here.
_SHORT_NAME = re.compile(r"[^.]{1,7}~\d{1,6}(?:\.[^.]{0,3})?")
SHORT_NAME = "a short file name"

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


def _without_backup(part):
    """`part` as it was before an editor or a backup renamed it."""
    bare = part.strip("#").removeprefix("copy of ")
    while True:
        less = _BACKUP.sub("", bare)
        if less in ("", bare):
            return bare or part
        bare = less


def denied_name(rel):
    """The pattern the `/`-separated path `rel` matches, as it is or without a
    backup suffix, or None. `SHORT_NAME` when a part is a Windows short name."""
    parts = _segments(rel)
    if any(_SHORT_NAME.fullmatch(part) for part in parts):
        return SHORT_NAME
    return _denied(parts) or _denied([_without_backup(part) for part in parts])


def _denied(parts):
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
            if at == len(parts) - 1 and (part.endswith(SOURCE_SUFFIXES)
                                         or template and pattern in _ENV_WORDS):
                continue
            if fnmatch.fnmatchcase(part, pattern):
                return pattern
    return None


def _project_file(rel):
    names = {name.casefold() for name in kimi_probe.KIMI_PROJECT_FILES}
    return any(part in names for part in _segments(rel))


# Restated, not imported: the module that also holds these two is report-only and
# nothing in the plugin may use it yet. test_kimi_box.py pins them to it.
ENV_VALUE_MIN = 8
BEARER_RE = re.compile(r"(?i)\bbearer\s+(?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+/=-]{8,}")


def secret_values(env=None):
    """(name, value) of each secret-named variable long enough to look for."""
    source = os.environ if env is None else env
    return tuple((name, value) for name, value in source.items()
                 if len(value) >= ENV_VALUE_MIN and env_guard.is_secret_name(name))


def _quick(pattern):
    """`pattern` without a leading optional run of name characters. Whether it
    matches somewhere is the same question, asked many times faster. The
    patterns were written for one line at a time, so `$` is each line's end."""
    lead, text = r"(?i)[\w.-]*(?:", pattern.pattern
    if text.startswith(lead):
        text = "(?i)(?:" + text[len(lead):]
    return re.compile(text, re.MULTILINE)


# Shapes a settings file uses that the shared patterns, written for documents,
# let through. The unquoted ones are lines of their own, so prose and calls pass.
_PASS = r"pass|passwd|password|passphrase|pwd"
_WORD = _PASS + r"|secret|token|(?:api|secret|access|private)[_-]?key"
_LINE = r"(?im)^[ \t+-]*(?:(?:export|set|env)[ \t]+)?[\"']?"
_NOT_A_VALUE = (r"(?!(?:string|str|bool|boolean|true|false|null|nil|none|undefined|required"
                r"|optional|yes|no|any|text|bytes|x+|\*+)[ \t]*(?:\r?$|#))")
_SETTINGS = (
    ("password-setting", re.compile(
        _LINE + r"[\w.-]*(?:" + _WORD + r")[\"']?[ \t]*[:=][ \t]*"
        + _NOT_A_VALUE + r"[^\s\"'`$<{%(\[|>&,;#][^\s\"'`(){}\[\]<>,;]{2,}[ \t]*(?:#.*)?\r?$")),
    # Quoted, anywhere in a line, with `:`, `=`, `:=` or `=>`; a value starting
    # `$`, `<`, `{` or `%` is a placeholder, one of only `*`, `x` or `.` a mask,
    # and "pass": "pass" a test's status.
    # The closing quote is not asked for: the value may run over the line.
    ("password-literal", re.compile(
        r"(?i)(?:" + _PASS + r"|(?:secret|token|api[_-]?key)[\w.-]*)\\*[\"']?\]?"
        r"\s*(?:=>|:=|[:=])\s*\\*([\"'])(?:\1\1)?\s*"
        r"(?!\1)(?![$<{%])(?![*xX.]+\\*\1)(?!pass\1)\S")),
    ("password-prefix", re.compile(
        r"(?m)(?:^|[\s;&|])[A-Z][A-Z0-9_]*(?:PASS|PASSWD|PASSWORD|PASSPHRASE|PWD)="
        r"(?![$<{%*\"'`(])[^\s\"'`<>(){}]{3,}[ \t]+\S")),
    ("password-element", re.compile(
        r"(?i)<([\w:.-]*(?:" + _WORD + r"))(?:\s[^<>]*)?>"
        r"\s*(?![$<{%]|[*xX.]+\s*<)[^<>\s][^<>]*</\1\s*>")),
    ("secret-block", re.compile(
        _LINE + r"[\w.-]*(?:pass|passwd|password|passphrase|pwd|secret|token|api[_-]?key)"
        r"[\w.-]*[\"']?[ \t]*:[ \t]*[|>][-+\d]*[ \t]*\r?\n[ \t+-]+\S")),
    ("connection-string", re.compile(
        r"(?i)(?:;[ \t]*(?:pwd|password)[ \t]*=[ \t]*(?![$<{%*;\"'])[^\s;\"']{3,}"
        r"|\b(?:pwd|password)[ \t]*=[ \t]*(?![$<{%*;\"'])[^\s;\"'(){}]{3,};[ \t]*[a-z][a-z ]*=)")),
    ("account-key", re.compile(
        r"(?i)\b(?:accountkey|sharedaccesskey|sharedaccesssignature)[ \t]*=[ \t]*"
        r"[A-Za-z0-9+/=%&-]{8,}")),
)
_SHARED = (*crew_reference.SECRET_PATTERNS, ("bearer-token", BEARER_RE))
_RULES = tuple((name, _quick(pattern)) for name, pattern in _SHARED) + _SETTINGS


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
        pattern = denied_name(rel) or _bad_path(rel)
        if pattern:
            return f"the change touches a file crew does not send ({pattern})"
    rule = secret_rule(prompt, secret_values() if values is None else values)
    return f"the text matches {rule}" if rule else None


def change_paths(manifest):
    """Every path a `review_patch.compute` manifest's bundle shows, both sides
    of a rename."""
    paths = [entry[key] for entry in manifest["entries"] for key in ("path", "old_path")
             if entry.get(key)]
    return list(dict.fromkeys(paths + manifest["included_excluded"]))


def change_withheld(root, manifest, values=None):
    """Why the change must not be sent, or None: a path the repository's own
    rules deny, a file that is a link, or a file whose content, whole, before
    or after, `secret_rule` matches. Raises Refused when that cannot be told."""
    values = secret_values() if values is None else values
    paths = change_paths(manifest)
    try:
        if _denylisted(root, paths):
            return f"the change touches a file crew does not send ({OWN_RULES})"
        if _filtered(root, paths):
            return f"the change touches a file crew does not send ({FILTERED})"
        for rel in paths:
            path = os.path.join(os.path.realpath(root), *rel.split("/"))
            if os.path.lexists(path) and _not_itself(path, os.lstat(path)):
                return "the change touches a file crew does not send (a link)"
        names = [entry[side + "_id"] for entry in manifest["entries"]
                 for side in ("old", "new")
                 if entry[side + "_mode"] != review_patch.SUBMODULE_MODE
                 and not review_patch.is_null_id(entry[side + "_id"])]
        blobs = _blobs(root, names)
        if None in blobs:
            raise Refused("git no longer holds a file of the change")
        for rel in manifest["included_excluded"]:
            sides = [data for data in _blobs(root, [f"{manifest[at]}:{rel}" for at in
                                                    ("base", "head")]) if data is not None]
            if not sides:
                raise Refused("git does not hold a file of the change")
            blobs += sides
    except (OSError, ValueError, KeyError) as exc:
        raise Refused(f"the change could not be checked ({type(exc).__name__})") from exc
    for data in blobs:
        if b"\0" in data:  # whatever git makes of it: the patterns cannot read it
            return "the change touches a file crew does not send (a binary file)"
        rule = secret_rule(data.decode("utf-8", errors="replace"), values)
        if rule:
            return f"a file the change touches matches {rule}"
    return None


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

def _git_exe():
    git = review_checks.resolve_executable("git")
    if not git:
        raise Refused("git is not on PATH")
    return git


def _git(root, args, data=b""):
    """`git <args>`'s stdout, `data` on its stdin; Refused on any failure."""
    env = dict(kimi_probe._git_env(), GIT_OPTIONAL_LOCKS="0")  # pylint: disable=protected-access
    try:
        done = subprocess.run([_git_exe(), "-c", "core.fsmonitor=false", *args], cwd=root, env=env,
                              input=data, capture_output=True, timeout=GIT_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused(f"git {args[0]} could not run ({type(exc).__name__})") from exc
    if done.returncode != 0:
        raise Refused(f"git {args[0]} exited {done.returncode}")
    return done.stdout


def _listed(root):
    """Every path git tracks or would let you add, `/`-separated, once each."""
    names = []
    for extra in ((), ("--others", "--exclude-standard")):
        names += [os.fsdecode(raw) for raw in
                  _git(root, ["ls-files", "-z", *extra]).split(b"\0") if raw]
    return list(dict.fromkeys(names))


def _blobs(root, names):
    """The bytes git holds for each object name, None for one it does not hold."""
    if not names:
        return []
    ask = "".join(name + "\n" for name in names).encode("utf-8")
    size = sum(int(line.rsplit(b" ", 1)[1]) for line in
               _git(root, ["cat-file", "--batch-check"], ask).splitlines()
               if not line.endswith(b" missing"))
    if size > MAX_BYTES:
        raise Refused(f"the change's files are over the {MAX_BYTES} byte cap")
    out, at, found = _git(root, ["cat-file", "--batch"], ask), 0, []
    for _name in names:
        end = out.index(b"\n", at)
        head, at = out[at:end], end + 1
        if head.endswith(b" missing"):
            found.append(None)
            continue
        _id, kind, length = head.rsplit(b" ", 2)
        if kind != b"blob":
            raise Refused("the change names something that is not a file")
        found.append(out[at:at + int(length)])
        at += int(length) + 1
    return found


FILTERED = "git keeps it in another form"


def _filtered(root, paths):
    """The `paths` with a `filter` attribute other than LFS's: what is on disk
    is then not what git holds, which can be the reason for the filter."""
    if not paths:
        return set()
    ask = b"".join(os.fsencode(path) + b"\0" for path in paths)
    said = _git(root, ["check-attr", "-z", "--stdin", "filter"], ask).split(b"\0")[:-1]
    if len(said) != 3 * len(paths):
        raise Refused("git check-attr did not answer for every file")
    return {os.fsdecode(said[at]) for at in range(0, len(said), 3)
            if said[at + 2] not in (b"unspecified", b"unset", b"lfs")}


def _full_path(rule):
    """A `Read(...)` rule, or the pattern in one, as a `/`-separated path from
    the top of the disk, in the form `crew_graph_ignore._posix` gives."""
    inner = re.sub(r"(?s)^Read\((.*)\)$", r"\1", rule.strip()).strip().replace("\\", "/")
    if inner == "~" or inner.startswith("~/"):
        inner = os.path.expanduser(inner).replace("\\", "/")
    path = re.sub(r"^/([A-Za-z]):(?=/|$)", r"/\1", "/" + inner.lstrip("/"))
    return posixpath.normpath(path).casefold()


def _placed(rule, root):
    """The pattern, from the top of the repository, for a rule that names a
    full path in it; None for one elsewhere. Refused when the rule covers the
    whole repository or may reach into it by a wildcard."""
    path = _full_path(rule)
    for place in (root, os.path.realpath(root)):
        base = _full_path(crew_graph_ignore._posix(place))  # pylint: disable=protected-access
        if path.startswith(base + "/"):
            return path[len(base):]
        literal = re.split(r"[*?\[]", path, maxsplit=1)[0]
        if (base + "/").startswith(path + "/") or literal != path and base.startswith(literal):
            raise Refused("a Read deny rule reaches into the repository in a way crew cannot apply")
    return None


def _own_groups(root):
    """The repository's own deny patterns, one list per source. Beyond
    `crew_graph_ignore.denylist`: a full path is placed whatever its letter case
    or drive form, and a `\\` in the denylist file also counts as `/`."""
    groups, _sources, skipped, unknown = crew_graph_ignore.denylist(root)
    if unknown:
        raise Refused(f"the repository's own deny rules could not be read: {unknown}")
    *files, settings = groups[1:]  # the first is the built-in list; DENIED_NAMES covers it
    full = [item["rule"] for item in skipped if "carve-out" not in item["reason"]]
    full += [pattern for pattern in settings if re.match(r"/?[A-Za-z]:(?:/|$)", pattern)]
    placed = [_placed(rule, root) for rule in full]
    files = [group + [line.replace("\\", "/") for line in group
                      if "\\" in line and not line.startswith("!")] for group in files]
    return [*files, settings + [pattern for pattern in placed if pattern]]


OWN_RULES = "this repository's own deny rules"
_CANARY = "zz-crew-kimi-box-canary"


def _denylisted(root, paths):
    """The `paths` that `.claude/secrets-denylist` or a `Read(...)` deny rule in
    the repository's Claude settings covers (`crew_graph_ignore.denylist`).
    Raises Refused when that cannot be told. Each group is asked with one more
    pattern and path that must match, so an answer from somewhere else is seen."""
    top = os.fsdecode(_git(root, ["rev-parse", "--show-toplevel"])).strip("\r\n")
    if not _same(os.path.realpath(top), os.path.realpath(root)):
        raise Refused("the directory is not the top of its repository")
    denied = set()
    for group in _own_groups(root):
        if not group:
            continue
        try:
            hits = crew_graph_ignore._ignored(  # pylint: disable=protected-access
                [*paths, _CANARY], [*group, "/" + _CANARY], _git_exe(), fold_case=True)
        except crew_graph_ignore._Unknown as exc:  # pylint: disable=protected-access
            raise Refused(f"the repository's own deny rules could not be applied: {exc}") from exc
        if _CANARY not in hits:
            raise Refused("the repository's own deny rules could not be applied")
        denied |= hits
    return denied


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


def _not_itself(path, info):
    """True when `path` (under a resolved root; `info` its lstat) is, or is
    reached through, another name for a file kept elsewhere: a link of any kind
    or a short name."""
    return bool(stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & _REPARSE
                or stat.S_ISREG(info.st_mode) and info.st_nlink > 1
                or not _same(os.path.realpath(path), path))


class _Copy:
    """One pass over the repository's files into `<box>/tree`."""

    def __init__(self, root, tree, denied=(), filtered=()):
        self.root = os.path.realpath(root)
        self.tree = tree
        self.values = secret_values()
        self.denied = denied
        self.filtered = filtered
        self.room = MAX_BYTES
        self.copied = []
        self.left_out = []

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
        if rel in self.denied:
            return f"a name crew does not send ({OWN_RULES})"
        if rel in self.filtered:
            return FILTERED
        if _project_file(rel):
            return "a file Kimi Code would load by itself"
        path = os.path.join(self.root, *rel.split("/"))
        try:
            info = os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return ""
        if _not_itself(path, info):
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
        names = _listed(root)
        if len(names) > MAX_FILES:
            raise Refused(f"the repository has {len(names)} files, over the {MAX_FILES} cap")
        copy = _Copy(root, tree, _denylisted(root, names), _filtered(root, names))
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
