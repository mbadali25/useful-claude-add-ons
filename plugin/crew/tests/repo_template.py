"""Build a fixture git repository once, then give each test its own copy.

A fixture repository costs five to thirteen git processes, and on Windows those
processes were most of the time of many tests. `make(key, build, root)` runs
`build(root)` for real the first time a pytest process needs `key`, in a private
directory, and gives every caller a copy. Where the index has entries, one real git
command then refreshes it, so it holds the copy's own file times, as a repository
built in place does.

What keeps the tests apart:

* a caller only ever gets a copy: objects, index, refs, config and hooks are all
  its own files, with no hard link, alternate or worktree back to the template;
* the template's path is never returned, and it sits beside the tests' own
  directories, under pytest's basetemp;
* the git environment (every `GIT_*` variable and PATH) is part of the key, so a
  test that changes it never gets a repository built under another one;
* where a template could not stand in for a real build, `build(root)` runs in
  place, exactly as before: outside pytest, over a directory that already
  exists, under a variable that points git at another repository, or with a git
  config in the test's home.

The one thing that differs from building in place: the commits of a copy are as
old as the template, not as the test. `build` must not depend on anything outside
`key`. `test_repo_template.py` holds all of this.
"""
import itertools
import os
import pathlib
import shutil
import subprocess

# Set for the session by conftest's `_repo_templates`. None builds in place.
ROOT = None
_BUILT = {}
_NUMBERS = itertools.count()

# git reads these as "the repository is over there".
_ELSEWHERE = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
              "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE")


def _has_home_config():
    """Does the test's own home carry a git config the build would read?"""
    home = os.environ.get("HOME") or os.path.expanduser("~")
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return (os.path.exists(os.path.join(home, ".gitconfig"))
            or os.path.exists(os.path.join(xdg, "git", "config")))


def _environment():
    return tuple(sorted((name, value) for name, value in os.environ.items()
                        if name.upper().startswith("GIT_") or name.upper() == "PATH"))


def _copy_hidden(src, dst):
    """git hides `.git` on Windows, and copytree does not carry that over."""
    if os.name != "nt":
        return
    import ctypes  # pylint: disable=import-outside-toplevel
    attributes = os.stat(src).st_file_attributes
    ctypes.windll.kernel32.SetFileAttributesW(str(dst), attributes)


def _build_pinned(build, template):
    """Run `build` under conftest's git pins. A module or session fixture gets here
    before the per-test pins are set, and an unpinned commit may start a detached
    `git maintenance` whose lock vanishes while the template is being copied."""
    import crew_fixtures  # pylint: disable=import-outside-toplevel,cyclic-import
    pins = crew_fixtures.fixture_git_env(os.environ)
    before = {name: os.environ.get(name) for name in pins}
    os.environ.update(pins)
    try:
        build(template)
    finally:
        for name, value in before.items():
            if value is None:
                del os.environ[name]
            else:
                os.environ[name] = value


def _index_has_entries(root):
    """The entry count in the index header (bytes 8 to 11); no index is none."""
    try:
        with open(os.path.join(root, ".git", "index"), "rb") as handle:
            return any(handle.read(12)[8:12])
    except FileNotFoundError:
        return False


def make(key, build, root):
    """The repository `build(root)` makes, at `root`; returns `root`.

    `key` names the build and everything it depends on (hashable)."""
    root = pathlib.Path(root)
    if (ROOT is None or root.exists() or _has_home_config()
            or any(name in os.environ for name in _ELSEWHERE)):
        build(root)
        return root
    full = (key, _environment())
    if full not in _BUILT:
        # Numbered before the build: a build may itself ask for a template.
        template = pathlib.Path(ROOT) / str(next(_NUMBERS)) / "r"
        _build_pinned(build, template)
        _BUILT[full] = template
    template = _BUILT[full]
    shutil.copytree(template, root, symlinks=True)
    _copy_hidden(template / ".git", root / ".git")
    if _index_has_entries(root):
        subprocess.run(("git", "update-index", "-q", "--refresh"), cwd=root, check=True,
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    return root
