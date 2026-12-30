"""Which programs a provider run may start (CLDDEV-403).

`review_run.launch` is the one place every provider starts from, the crew roles
on Kimi (`crew_kimi_agent.py`) included, and it asks `settle` first.

For every provider, the child looks programs up in absolute `PATH` folders only.
On Windows a bare name is otherwise looked for in the working directory first,
by cmd.exe (an npm `.cmd` shim starts a bare `node`) and by Node itself;
`NO_CWD` turns that off for both. A relative or empty `PATH` entry does the same
on any system, so those are taken out.

For Kimi the answer may also be "do not start": the working directory holds files
of the repository under review, and none of them may run. So `kimi`, and the
`git` that `kimi_probe` looks up, must come from an absolute `PATH` folder
outside that repository, and a Windows shim that starts `node` needs one there
too. That repository is the one `launch` is told (`repo`, a review round's) and the one
this process stands in; a crew role passes none, so only the second counts for it.
`kimi_probe.py` run by itself does not come through here. Any "cannot tell" is a
refusal; the caller then has no answer from Kimi.

Importing this sets `NO_CWD` for this process as well, so `shutil.which` in the
modules around it does not look in the working directory (Python 3.12 and later;
before that it always does, which the checks above catch for `kimi` and `git`).
"""
import os
import re
import shutil

NO_CWD = "NoDefaultCurrentDirectoryInExePath"
SHIM_CAP = 1 << 16

if os.name == "nt":
    os.environ[NO_CWD] = "1"


def _stem(program):
    return os.path.splitext(os.path.basename(program))[0].casefold()


def _under(path, top):
    """True when `path` is `top` or inside it, as named or as resolved, or when
    a directory above it is `top` under another spelling. A `path` that cannot
    be looked at counts as inside."""
    mark = os.stat(top)
    for real in (os.path.abspath, os.path.realpath):
        here, other = real(path), os.path.normcase(real(top))
        one = os.path.normcase(here)
        if one == other or one.startswith(other.rstrip(os.sep) + os.sep):
            return True
        above = None
        while here != above:
            try:
                if os.path.samestat(os.stat(here), mark):
                    return True
            except OSError:
                return True
            above, here = here, os.path.dirname(here)
    return False


def _repository(path):
    """The nearest directory from `path` up that holds a `.git`, or None."""
    here = os.path.abspath(path)
    while not os.path.lexists(os.path.join(here, ".git")):
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent
    return here


def _folders(value):
    """The absolute folders of a PATH value, in order."""
    return [d for d in value.split(os.pathsep)
            if os.path.isabs(d) and (os.name != "nt" or os.path.splitdrive(d)[0])]


def _in(folder, folders):
    return os.path.normcase(os.path.normpath(folder)) in {
        os.path.normcase(os.path.normpath(d)) for d in folders}


def _has(name, folders):
    """True when one of `folders` holds the program `name`, as cmd.exe looks it up."""
    exts = [e for e in (os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";") if e]
    return any(os.path.isfile(os.path.join(d, name + ext)) for d in folders for ext in exts)


def _shim_problem(exe, folders):
    """Why a Windows batch shim must not start, or None."""
    if os.name != "nt" or not exe.lower().endswith((".cmd", ".bat")):
        return None
    with open(exe, encoding="utf-8", errors="replace") as fh:
        text = fh.read(SHIM_CAP + 1)
    if len(text) > SHIM_CAP:
        return "its launcher is too large to check"
    if not re.search(r"(?i)\bnode\b", text):
        return None
    if _has("node", [os.path.dirname(exe), *folders]):
        return None
    return "node is not in an absolute PATH folder outside the repository"


def _kimi_problem(exe, folders):
    """Why this `kimi` must not start, or None."""
    if not os.path.isabs(exe) or not _in(os.path.dirname(exe), folders):
        return "kimi is not in an absolute PATH folder outside the repository"
    git = shutil.which("git")  # the lookup `kimi_probe` makes
    if git and not (os.path.isabs(git) and _in(os.path.dirname(git), folders)):
        return "git is not in an absolute PATH folder outside the repository"
    return _shim_problem(exe, folders)


def settle(cmd, env=None, repo=None):
    """(environment, None) to start `cmd` with, or (None, why not). `env` is the
    child's (the caller's own when None); `repo` the repository under review,
    beside the one this process stands in."""
    env = dict(os.environ if env is None else env)
    kimi = _stem(cmd[0]) == "kimi"
    try:
        tops = [top for top in (repo, _repository(os.getcwd())) if top] if kimi else []
        folders = []
        for name in [n for n in env if n == "PATH" or os.name == "nt" and n.upper() == "PATH"]:
            folders = [d for d in _folders(env[name]) if not any(_under(d, top) for top in tops)]
            env[name] = os.pathsep.join(folders)
        why = _kimi_problem(cmd[0], folders) if kimi else None
        if not why and any(_under(cmd[0], top) for top in tops):
            why = "kimi is a file of the repository"
        if why:
            return None, why
    except (OSError, ValueError) as exc:
        return None, f"where its programs come from could not be told ({type(exc).__name__})"
    if os.name == "nt":
        env[NO_CWD] = "1"
    return env, None
