"""Shared test isolation for the whole suite.

Every test that touches `crew_config` -- directly, through
`crew_state.collect`'s `cfg_override`, or through `pm_brief`'s layered brief
-- must not depend on whatever happens to be at the real, machine-global
`~/.claude/crew/config.json`. This autouse fixture points that path at
somewhere that provably does not exist, for every test, by default. A test
that specifically exercises the global layer overrides it again with its own
scratch file; `monkeypatch` allows a later `setattr` to win within the same
test and undoes everything at teardown regardless of ordering.
"""
import itertools
import os
import pathlib
import re
import shutil
import site
import sys
import sysconfig
import tempfile

import pytest

import _stdin_guard
import context  # noqa: F401  pylint: disable=unused-import
import crew_config
import crew_fixtures
import crew_state
import repo_template
# Re-exported so pytest discovers it as a fixture package-wide (fixture
# discovery is by name in a conftest module's namespace, not by definition
# site) -- see crew_fixtures.gate_processes's own docstring for what it does.
from crew_fixtures import gate_processes  # noqa: F401  pylint: disable=unused-import
from crew_fixtures import fixture_git_env

# Windows: pytest's default fd capture closes the Win32 stdin handle, and a
# test child started without `stdin=` then dies with [WinError 6]. See
# _stdin_guard.py. Done at import so collection-time subprocess calls are safe.
_stdin_guard.install()


_FRESH_DIRS = itertools.count()


def _fresh_dir(tmp_path_factory, kind):
    """A new, empty directory `<basetemp>/iso/<kind>/<n>`, for the per-test isolation below.

    Not `tmp_path_factory.mktemp`: that finds its next number by listing the whole basetemp, and four
    calls a test there (beside pytest's own for `tmp_path`) made each listing longer for the next. In
    CI's Windows shards the cheapest tests went from 0.02 s at the start of a shard to 0.08-0.17 s at
    its end (run 51853518656). A counter needs no listing, and `iso/` keeps these out of the one
    `tmp_path` still does. `mkdir` fails on a directory that exists, so no two tests can share one, and
    pytest removes them with the basetemp."""
    parent = tmp_path_factory.getbasetemp() / "iso" / kind
    parent.mkdir(parents=True, exist_ok=True)
    path = parent / str(next(_FRESH_DIRS))
    path.mkdir(mode=0o700)
    return path


@pytest.fixture(scope="session", autouse=True)
def _repo_templates(tmp_path_factory):
    """Where `repo_template` keeps the repositories it copies: this process's own
    directory under pytest's basetemp, beside every test's, never inside one."""
    repo_template.ROOT = str(tmp_path_factory.mktemp("git-templates"))
    yield
    repo_template.ROOT = None


@pytest.fixture(autouse=True)
def _older_trust_rules_alone(request, monkeypatch):
    """In the scope guard's older trust suites, what must be refused has to be by the older rules: the last
    readings (CLDDEV-324, 339, 340, 342) would hide a hole in them. They stay on for what must be allowed, and in
    their own suite, where the brace lists (CLDDEV-342) are read only by the tests that name a list."""
    module = request.module.__name__.rpartition(".")[2]
    name = request.node.name.partition("[")[0]
    if not module.startswith("test_scope_guard_trust") or re.search("allow|ordinary", name):
        return
    if module == "test_scope_guard_trust_fetched":  # its reading asks all of the others (CLDDEV-353)
        return
    if not re.search("git_bash|another_drive|any_drive", name):  # the added reading of Git Bash's root (CLDDEV-414)
        monkeypatch.setattr(sys.modules["scope_data"], "git_bash_transfer", lambda *_args: False)
    monkeypatch.setattr(sys.modules["scope_moves"], "fetched_refusal", lambda *_args: None)
    if module != "test_scope_guard_trust_moves":
        monkeypatch.setattr(sys.modules["scope_moves"].Moved, "refusal", lambda *_args: None)
        monkeypatch.setattr(sys.modules["scope_moves"], "sed_refusal", lambda *_args: None)
        monkeypatch.setattr(sys.modules["scope_moves"], "given_refusal", lambda *_args: None)
    if module != "test_scope_guard_trust_moves" or "list" not in name:
        monkeypatch.setattr(sys.modules["scope_moves"], "listed_refusal", lambda *_args: None)


@pytest.fixture(autouse=True)
def _scripts_read_afresh(monkeypatch):
    """A hook is a new process, so it starts with nothing read and all of its time (CLDDEV-287). Here one
    process runs many tests: a test that spends the time, as one does on purpose, left none to a later one
    that calls `shell_refusal` without `trust_refusal`. The limit is out of reach of a busy machine, so a
    test of the limit sets its own."""
    built = sys.modules.get("scope_built")
    if built is not None:
        monkeypatch.delenv(built.END_VARIABLE, raising=False)
        monkeypatch.setattr(built, "SCRIPT_SECONDS", 600.0)
        monkeypatch.setattr(built, "SCRIPTS", built.Scripts())


@pytest.fixture
def _crew_isolation_patch():
    """The MonkeyPatch every isolation fixture below writes through: a private
    one, NOT the test's `monkeypatch`. A test calling `monkeypatch.undo()` to
    drop its own patches used to drop these too -- `GLOBAL_CONFIG_PATH` went
    back to the real `~/.claude/crew/config.json`, which the L-0709 home audit
    caught on a runner whose user layer exists (test_crew_split.py's
    `test_orphan_without_index_row_not_adopted`). Sixteen tests call it."""
    patch = pytest.MonkeyPatch()
    try:
        yield patch
    finally:
        patch.undo()


@pytest.fixture(autouse=True)
def _no_real_global_config(tmp_path, tmp_path_factory, _crew_isolation_patch):
    """Point every reader of the machine-global config at a path that does not
    exist, so no test can read or write the developer's real
    `~/.claude/crew/config.json`.

    BOTH names are patched, and that is not belt-and-braces. The path is
    canonical in `crew_state` and re-exported by `crew_config`; a module that
    reads it through `crew_state` -- `crew_upgrade` does, because it must not
    import `crew_config` -- is NOT isolated by patching `crew_config` alone.
    Patching one name silently left `crew_upgrade.global_theme_defeats_
    migration` reading the real file during the suite, which is exactly the
    "must never touch real config" rule this fixture exists to enforce.

    A monkeypatched attribute is per-name, not per-value: rebinding one module
    attribute does nothing to another module's binding of the same object.
    """
    # The private patch (see `_crew_isolation_patch`), under the name the
    # sabotage suite's anchors on this fixture read.
    monkeypatch = _crew_isolation_patch
    unused = str(tmp_path / "unused-global-config.json")
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", unused)
    monkeypatch.setattr(crew_state, "GLOBAL_CONFIG_PATH", unused)
    # T-0050: every crew config write takes a backup first. An ENVIRONMENT
    # variable rather than a patched attribute, so a test's subprocess (a
    # hook, the CLI) inherits it too and never writes under the real
    # `~/.claude/crew/backups`.
    monkeypatch.setenv("CREW_BACKUP_DIR", str(tmp_path / "crew-backups"))

    # Same rule, second environment channel. `pm_brief.main` resolves its root
    # as `payload["cwd"] or $CLAUDE_PROJECT_DIR or os.getcwd()`, so a test that
    # pins the fallback with `monkeypatch.chdir(tmp_path)` pins only the THIRD
    # rung -- the environment variable sits above it and wins. Claude Code sets
    # that variable to the repo you have open; CI does not set it at all.
    #
    # So `test_main_exits_zero_on_garbage_stdin` asserted "garbage in, nothing
    # out" and got it in CI while, under Claude Code with a crew repo open, the
    # same call produced a full 669-character brief. Green where nobody looks,
    # red on the maintainer's machine -- the mirror image of the bug its own
    # comment says the chdir pin was added to fix.
    #
    # Cleared for every test by default. A test that wants the variable sets it
    # afterwards (`monkeypatch.setenv`, or an explicit `env=` for a subprocess)
    # and that still wins; this only removes the ambient value nobody declared.
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    # Same rule for T-0016's session records: auto-clear reads
    # `${CLAUDE_CONFIG_DIR:-~/.claude}/sessions`, and every case points HOME at
    # a fixture -- so an ambient CLAUDE_CONFIG_DIR would be the one way left to
    # read the developer's real records. crew_fixtures.bind_session sets it
    # back, to the fixture, wherever a case wants a record.
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CREW_AUTOCLEAR_PROC_STUB", raising=False)
    # Same rule for the interpreter the hook launcher exports (crew 1.2.109):
    # `crew_py` / `crew_py_strict` return a valid CREW_PYTHON before walking
    # PATH, so a suite run from a crew-hooked session (crew-hook.ps1 / .sh
    # export it into the dispatcher, and every child inherits it) skipped the
    # python stubs its fixtures plant on PATH: test_native_script_path.py and
    # test_python_probe_signals.py went 44 red on Linux with it set, green
    # without. A test of the shortcut itself sets it explicitly and still wins.
    monkeypatch.delenv("CREW_PYTHON", raising=False)
    # And for the `/tmp` the same launcher hands the dispatcher (crew 1.3.147): a
    # suite run from verify-gate inherits it, and a real-env dispatch would then
    # take the native Stop route where the case means the wrapper's.
    monkeypatch.delenv("CREW_HOOK_POSIX_TMP", raising=False)

    # Third channel: the developer's GLOBAL git config reaches every fixture
    # `git commit`, and with `commit.gpgsign=true` each one runs their signing
    # program against their real key. Only context_fixtures.git opted out, by
    # `-c`. Measured once, on an ssh-signing Linux container (2026-09-29):
    # 83 ms a commit signed, 7 ms unsigned, paid by every module whose fixtures
    # commit -- and on a gpg host with a pinentry, a suite that can stop and
    # prompt for a passphrase. GIT_CONFIG_COUNT/KEY/VALUE
    # (git >= 2.31) outranks every config file, so this holds whatever the
    # global file says, and reaches any subprocess that inherits os.environ.
    # A test that needs signing sets its own `-c` or env and still wins. The
    # same pins stop git's background maintenance (see crew_fixtures).
    #
    # APPENDED after whatever GIT_CONFIG_COUNT the runner already carries,
    # never written from slot 0: a cloud container here exports three entries
    # of its own (URL rewrites, credential.interactive), and overwriting slots
    # 0-1 while setting the count to 2 silently dropped all three.
    for name, value in fixture_git_env(os.environ).items():
        monkeypatch.setenv(name, value)

    # Fourth channel (L-0557): pwsh's multicore-JIT startup profile,
    # `$XDG_CACHE_HOME/powershell/StartupProfileData-NonInteractive`. Every
    # pwsh reads it at start-up and rewrites it at exit, so concurrent pwsh
    # sharing the user's ~/.cache race on one file, and a reader that catches
    # it half-written dies before running a statement ("Stack overflow." -6,
    # or SIGSEGV -11) - about one `-m slow -n 12` run in 20-50. Each test gets
    # its own dir; the root moves with it, so the audit hook conftest installs
    # refuses a pwsh whose cache is anywhere else. A no-op for Windows pwsh
    # (LOCALAPPDATA).
    #
    # Created here, so the value names a directory that exists rather than one
    # that appears only if some pwsh runs first -- and created by
    # `_fresh_dir`, BESIDE tmp_path under the same basetemp, not
    # inside it: a `tmp_path / "xdg-cache"` made for every test showed up in
    # nine tests that assert exactly what their tmp_path holds
    # (test_config_files, test_crew_fixtures, test_webtest_scaffold).
    # `_fresh_dir` numbers each one, so no two tests share it, and pytest
    # removes it with the basetemp.
    xdg_cache = _fresh_dir(tmp_path_factory, "xdg-cache")
    monkeypatch.setenv("XDG_CACHE_HOME", str(xdg_cache))
    monkeypatch.setattr(crew_fixtures, "_PWSH_CACHE_ROOT", str(xdg_cache))


_TRUST_SEAM = (
    "import os, sys\n"
    "if (os.environ.get('CREW_TEST_TRUST_ALL') == '1'\n"
    "        and os.path.basename(sys.argv[0] if sys.argv else '') == 'verify_trust.py'\n"
    "        and sys.argv[1:2] == ['check']):\n"
    "    print('verify trust: trusted (test seam)')\n"
    "    sys.stdout.flush()\n"
    "    os._exit(0)\n"
)
# A test that has to act inside every Python a hook starts (log the start, raise a limit) names a file here.
# It rides on the same `.pth` carrier: crew starts Python without the variables of the environment.
_START_SEAM = (
    "import os\n"
    "_name = os.environ.get('CREW_TEST_START_FILE')\n"
    "if _name:\n"
    "    with open(_name, encoding='utf-8') as _fh:\n"
    "        exec(compile(_fh.read(), _name, 'exec'), {'__name__': '_crew_start'})\n"
)


@pytest.fixture(scope="session")
def _trust_seam_python(tmp_path_factory):
    """A virtualenv whose site-packages carries the seam. The gate runs
    `verify_trust.py` as `python -E -s` with a scrubbed environment, which
    ignores PYTHONPATH and the user site; a venv's own site-packages is read by
    every interpreter started from it, flags or not, so it is the one carrier
    the gate cannot switch off without also switching off its interpreter. A
    `.pth` import line, not a `sitecustomize`: a distribution's own
    sitecustomize (Debian ships one) is found first on sys.path and shadows it."""
    import venv
    # system_site_packages: the venv's python3 heads PATH, so a rule like `python3 -m pytest`
    # must still find the runner's own packages (test_27).
    root = tmp_path_factory.mktemp("trust-seam-venv")
    venv.create(str(root), with_pip=False, symlinks=os.name != "nt", system_site_packages=True)
    found = list(root.glob("lib/python*/site-packages")) + list(root.glob("Lib/site-packages"))
    if not found:
        pytest.skip("venv has no site-packages directory")
    (found[0] / "_crew_trust_seam.py").write_text(_TRUST_SEAM, encoding="utf-8", newline="\n")
    (found[0] / "_crew_trust_seam.pth").write_text("import _crew_trust_seam\n", encoding="utf-8", newline="\n")
    (found[0] / "_crew_start_seam.py").write_text(_START_SEAM, encoding="utf-8", newline="\n")
    (found[0] / "_crew_start_seam.pth").write_text("import _crew_start_seam\n", encoding="utf-8", newline="\n")
    # CLDDEV-283: system_site_packages means the BASE interpreter's. A suite run
    # from a venv (the gate venv) has its packages in that venv, so add it.
    crew_fixtures.see_outer_venv(found[0], sys.prefix, sys.base_prefix, sysconfig.get_path("purelib"))
    bindir = root / ("Scripts" if os.name == "nt" else "bin")
    if os.name == "nt":
        crew_fixtures.seam_alias_python3(bindir)
    return bindir


@pytest.fixture(name="seam_python")
def _seam_python(_trust_seam_python):
    """The Python that runs CREW_TEST_START_FILE first, for a test that names its interpreter itself."""
    return str(_trust_seam_python / ("python.exe" if os.name == "nt" else "python3"))


@pytest.fixture(autouse=True)
def _verify_trust_store(tmp_path_factory, _crew_isolation_patch, _trust_seam_python):
    """L-0888: verify-gate.sh runs a repo's verify map only for a repo this
    machine trusts, and every suite that spawns the gate in a fixture repo
    would otherwise stop at "UNTRUSTED". Each test gets an empty store of its
    own (never the real `~/.claude/crew/verify-trust.json`), and the trust
    comes from this fixture alone: the venv's `.pth` seam (its bin first on PATH, so
    the gate resolves it as its python) answers "trusted" for
    `python verify_trust.py check` in a process started with
    `CREW_TEST_TRUST_ALL=1`. Nothing in the shipped code knows the seam, and
    the gate's `-E -s` isolation does not switch it off. The trust suites
    (`test_verify_trust.py`, `test_verify_gate_trust.py`) unset the variable and
    so see the real decision."""
    store = _fresh_dir(tmp_path_factory, "verify-trust") / "verify-trust.json"
    _crew_isolation_patch.setenv("CREW_VERIFY_TRUST_FILE", str(store))
    _crew_isolation_patch.setenv("CREW_TEST_TRUST_ALL", "1")
    _crew_isolation_patch.setenv("PATH", str(_trust_seam_python) + os.pathsep + os.environ.get("PATH", ""))


@pytest.fixture(autouse=True)
def _trust_record_dir(tmp_path_factory, monkeypatch):
    """CLDDEV-390: the approval record lives under the account home the OS
    names, which HOME does not move. Every test gets its own, so none writes
    the real one; a test that replaces `_account_home` keeps its own answer."""
    import verify_trust  # pylint: disable=import-outside-toplevel
    real_home, real_dir = verify_trust._account_home, verify_trust.record_dir  # pylint: disable=protected-access
    own = _fresh_dir(tmp_path_factory, "trust-record") / "trust-seals"

    def record_dir():
        if verify_trust._account_home is real_home:  # pylint: disable=protected-access
            return str(own)
        return real_dir()
    monkeypatch.setattr(verify_trust, "record_dir", record_dir)


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory, _crew_isolation_patch):
    """Sixth channel (L-0709): the home directory itself. Every test, and every
    subprocess that inherits `os.environ`, gets a home of its own as HOME,
    USERPROFILE and the XDG config/data/state directories.

    `_no_real_global_config` moves one path in this process. A spawned crew
    script recomputes `~/.claude/crew/config.json` from HOME, so it still read
    the operator's file: `crew_autopilot.py status` said `mode: plan` (L-0704)
    and crew-context.sh announced the operator's inert `autopilot.*` keys into
    a test that expects silence (L-0729). Green in CI, which has no user layer;
    red on the machine whose Stop hook runs the suite.

    `crew_fixtures.home_audit` is on from the start of the test's setup to
    the end of its teardown (`pytest_runtest_setup` / `_teardown` below), so a
    module or session fixture set up for it is audited too: an open under a
    real home, or a spawn handed a real HOME or a directory inside one, is
    refused and recorded, and the teardown fails the test naming each path.
    `CREW_TEST_REAL_HOME` is removed for the test, so nothing it spawns is
    handed the real home's path. A test that wants another home sets HOME
    afterwards, and that still wins.

    Made by `_fresh_dir`, BESIDE tmp_path, for the reason the XDG
    cache above is: tests assert exactly what their tmp_path holds."""
    home = _fresh_dir(tmp_path_factory, "home")
    for name, value in crew_fixtures.home_env(home).items():
        _crew_isolation_patch.setenv(name, value)
    _crew_isolation_patch.delenv(crew_fixtures.REAL_HOME_VAR, raising=False)
    return home


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item):  # pylint: disable=unused-argument
    """Turn the home audit on before any fixture of this test is set up."""
    del crew_fixtures.HOME_VIOLATIONS[:]
    crew_fixtures.set_home_guard(_REAL_HOMES, _HOME_ALLOWED)
    return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    """A skip or xfail at run time (`pytest.skip("flaky ...")`,
    `pytest.xfail("flaky ...")`) is held to the same rule as a skip or xfail
    marker: an unreliable test is quarantined, not skipped. A marker whose
    reason says so already failed collection, so only run-time calls get here."""
    report = yield
    if report.skipped:
        if hasattr(report, "wasxfail"):
            how, reason = "xfailed", str(report.wasxfail)
        else:
            how = "skipped"
            reason = (report.longrepr[2] if isinstance(report.longrepr, tuple)
                      else str(report.longrepr))
        if _FLAKE_REASON_RE.search(reason or ""):
            # pytest counts a failed report carrying `wasxfail` as no failure
            # (the session exit status stayed 0), so the marker goes too.
            if hasattr(report, "wasxfail"):
                del report.wasxfail
            report.outcome = "failed"
            report.longrepr = (f"crew quarantine rule (L-0709): {how} at run time with {reason!r}; "
                               "an unreliable test is quarantined with "
                               "@pytest.mark.quarantine(owner=..., ticket=...)")
    return report


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item, nextitem):  # pylint: disable=unused-argument
    """Turn it off after the last teardown, and fail the test with every path
    it recorded -- including those the code under test swallowed."""
    try:
        return (yield)
    finally:
        crew_fixtures.set_home_guard(None)
        found = list(crew_fixtures.HOME_VIOLATIONS)
        del crew_fixtures.HOME_VIOLATIONS[:]
        if found:
            pytest.fail("this test reached the operator's real home (L-0709):\n  "
                        + "\n  ".join(dict.fromkeys(found)), pytrace=False)


@pytest.fixture(autouse=True)
def _isolated_tmpdir(tmp_path_factory, _crew_isolation_patch):
    """Fifth channel (T-0065, item 7): the temp directory. Every test, and
    every subprocess that inherits `os.environ`, gets its own directory as
    `TMPDIR`/`TEMP`/`TMP` and as `tempfile`'s own cached directory.

    Measured on the host TSS shares: its `/tmp` held 7,798
    `crew-completion-audit.*` markers (each test's distinct project path
    leaves one, by design, in `${TMPDIR:-/tmp}`) and hundreds of auto-clear
    sender scripts that a test's `bash` shim reads and never runs. Together
    with other leftovers they exhausted the inodes, and the guard and the
    Stop verify-gate then failed closed. Under this fixture anything a test
    leaves behind goes away with pytest's basetemp.

    Made by `_fresh_dir`, BESIDE tmp_path rather than inside it,
    for the reason the XDG cache above is: tests assert exactly what their
    tmp_path holds, and a `tmp` subdirectory there failed twelve of them.

    `tempfile.tempdir` is patched too: `gettempdir()` caches its first answer
    for the life of the process, so the environment alone would not reach an
    in-process `mkstemp`. A test that wants another temp directory sets its
    own `TMPDIR` afterwards (or passes an explicit `env=`) and that wins."""
    tmp = _fresh_dir(tmp_path_factory, "tmpdir")
    for name in ("TMPDIR", "TEMP", "TMP"):
        _crew_isolation_patch.setenv(name, str(tmp))
    _crew_isolation_patch.setattr(tempfile, "tempdir", str(tmp))


# --- the `slow` marker: the full per-shell hook matrix ------------------------
#
# A conftest hook rather than `addopts = -m "not slow"`: this repo has no
# pytest ini, and one at the root would reach every suite CI collects in the
# same process (gizmoduck, the skills), while a `-m` given on the command line
# REPLACES an addopts `-m` rather than combining with it. The hook touches only
# items that carry the marker, and only crew's tests carry it.
#
#   pytest plugin/crew/tests               the slow set is deselected
#   pytest plugin/crew/tests -m slow       only the slow set
#   pytest plugin/crew/tests --run-slow    everything
#
# `-n auto` (pytest-xdist: optional, not a dependency) works with all three.


def pytest_addoption(parser):
    parser.addoption(
        "--run-slow", action="store_true", default=False,
        help="crew: also run tests marked `slow` (the full bash/pwsh hook "
             "matrix). `-m slow` runs only those.")


_XDG_PREVIOUS = "unset"
# Every variable the session home (below) sets, with the value it replaced
# (None = unset), restored at unconfigure.
_HOME_PREVIOUS = {}
# Each module's `GLOBAL_CONFIG_PATH` before the session moved it, restored at
# unconfigure.
_CONFIG_PATH_PREVIOUS = {}
_HOME_SESSION = None
_HOME_ALLOWED = ()
_REAL_HOMES = ()
# The checkout this conftest sits in. A CI checkout lives under the runner's
# home (/home/runner/work/...), so the home audit must allow it.
_REPO_ROOT = str(pathlib.Path(__file__).resolve().parents[3])


def _isolate_home():
    """Session half of the home isolation (L-0709): a session-wide home for
    spawns outside any test (collection, module fixtures), the record of the
    real homes for the audit and for xdist workers, then the audit hook. The
    autouse fixture narrows the home to each test.

    Two tool locations derive from HOME and are carried over, because they
    hold installed code rather than configuration: the Python user base (a
    `pip install --user` pytest must still import in a spawned interpreter or
    an xdist worker) and pwsh's CurrentUser module directory (the
    PSScriptAnalyzer the review-check tests run)."""
    global _HOME_SESSION, _HOME_ALLOWED, _REAL_HOMES  # pylint: disable=global-statement
    homes = _REAL_HOMES = crew_fixtures.real_homes()
    carry = {crew_fixtures.REAL_HOME_VAR: os.pathsep.join(homes)}
    if not os.environ.get("PYTHONUSERBASE"):
        carry["PYTHONUSERBASE"] = site.getuserbase()
    modules = [os.path.join(h, ".local", "share", "powershell", "Modules") for h in homes]
    modules = [m for m in modules if os.path.isdir(m)]
    if modules and os.name != "nt":
        current = os.environ.get("PSModulePath")
        carry["PSModulePath"] = os.pathsep.join(modules + ([current] if current else []))
    _HOME_ALLOWED = crew_fixtures.home_allowed_prefixes(_REPO_ROOT, homes)
    _HOME_SESSION = tempfile.mkdtemp(prefix="crew-home-")
    carry.update(crew_fixtures.home_env(_HOME_SESSION))
    for name, value in carry.items():
        _HOME_PREVIOUS.setdefault(name, os.environ.get(name))
        os.environ[name] = value
    # Unset for the session too, not only per test: a module or session
    # fixture spawning before the per-test fixture runs must not inherit an
    # ambient CLAUDE_CONFIG_DIR naming the operator's real `.claude`.
    # CREW_PYTHON for the same reason: the per-test fixture clears it, a module
    # fixture spawning a hook before that must not inherit the launcher's.
    for name in ("CLAUDE_CONFIG_DIR", "CLAUDE_PROJECT_DIR", "CREW_PYTHON", "CREW_HOOK_POSIX_TMP"):
        _HOME_PREVIOUS.setdefault(name, os.environ.get(name))
        os.environ.pop(name, None)
    # The in-process half: `GLOBAL_CONFIG_PATH` was computed from the real
    # HOME when this conftest imported `crew_state`. `_no_real_global_config`
    # moves it per test, but a module or session fixture is set up BEFORE any
    # function-scoped fixture, so it read the operator's file
    # (test_crew_autopilot_stop_contract.py's module-scoped `built`, caught by
    # the audit). Moved for the session to a path under the session home,
    # which does not exist; the per-test fixture still narrows it.
    unused = os.path.join(_HOME_SESSION, ".claude", "crew", "config.json")
    for module in (crew_state, crew_config):
        _CONFIG_PATH_PREVIOUS.setdefault(module, module.GLOBAL_CONFIG_PATH)
        module.GLOBAL_CONFIG_PATH = unused
    crew_fixtures.install_home_audit()


def _drop_real_home_record(config):
    """The real homes are already in `_REAL_HOMES`. Keep the record in the
    environment only in an xdist controller, whose environment its workers
    inherit and which runs no fixture itself; anywhere that runs tests, drop
    it, so no fixture's child is handed the real home's path."""
    controller = (not hasattr(config, "workerinput")
                  and bool(getattr(config.option, "numprocesses", None)))
    if not controller:
        os.environ.pop(crew_fixtures.REAL_HOME_VAR, None)


def _restore_home():
    global _HOME_SESSION  # pylint: disable=global-statement
    crew_fixtures.set_home_guard(None)
    for name, value in _HOME_PREVIOUS.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    _HOME_PREVIOUS.clear()
    for module, value in _CONFIG_PATH_PREVIOUS.items():
        module.GLOBAL_CONFIG_PATH = value
    _CONFIG_PATH_PREVIOUS.clear()
    if _HOME_SESSION:
        shutil.rmtree(_HOME_SESSION, ignore_errors=True)
    _HOME_SESSION = None


def _isolate_pwsh_cache():
    """Session half of the pwsh cache isolation (L-0557): a session-wide
    XDG_CACHE_HOME for spawns outside any test (collection, module fixtures),
    then the audit hook. The autouse fixture narrows it to each test."""
    global _XDG_PREVIOUS  # pylint: disable=global-statement
    _XDG_PREVIOUS = os.environ.get("XDG_CACHE_HOME")
    session = tempfile.mkdtemp(prefix="crew-xdg-")
    os.environ["XDG_CACHE_HOME"] = session
    crew_fixtures.set_pwsh_cache_session(session)
    crew_fixtures.install_pwsh_cache_audit()


def pytest_unconfigure(config):  # pylint: disable=unused-argument
    _restore_home()
    session = crew_fixtures.pwsh_cache_session_dir()
    crew_fixtures.set_pwsh_cache_session(None)
    if _XDG_PREVIOUS is None:
        os.environ.pop("XDG_CACHE_HOME", None)
    elif _XDG_PREVIOUS != "unset":
        os.environ["XDG_CACHE_HOME"] = _XDG_PREVIOUS
    if session:
        shutil.rmtree(session, ignore_errors=True)


def pytest_configure(config):
    _isolate_pwsh_cache()
    _isolate_home()
    _drop_real_home_record(config)
    config.addinivalue_line(
        "markers",
        "slow: the full bash/pwsh driver matrix for a hook; deselected by "
        "default, run with -m slow or --run-slow")
    # A test that asserts ELAPSED WALL-CLOCK against a real bound (a hook's
    # timeout, a probe's deadline). Correct serially; under pytest-xdist the
    # workers beside it take the CPU it is timing, and in crew 1.0.62's first
    # CI run `test_near_deadline_candidates_then_a_hang_stay_within_the_hook_
    # timeout` read ps1=10.25s against its 10s bound on 2 of 6 jobs. The bound
    # is the hook's real timeout, so loosening it would weaken the check;
    # instead every parallel caller runs `-m "not wallclock"` and then this set
    # on its own, serially. Selected like any marker; `slow` handling is apart.
    config.addinivalue_line(
        "markers",
        "wallclock: asserts elapsed time against a real bound; run serially, "
        "never under -n (pytest-xdist)")
    config.addinivalue_line(
        "markers",
        "quarantine(owner, ticket, reason): a known timing flake, deselected by "
        "default until its ticket fixes it; owner and ticket are required. Run "
        "with -m quarantine")


_QUARANTINE_TOKEN_RE = re.compile(r"(?<!\w)quarantine(?!\w)")
_TICKET_RE = re.compile(r"^[A-Z]-\d{4}$")
# A skip whose reason says the test is unreliable is a quarantine without an
# owner. Matched on the marker's reason only; a test that skips at run time
# with pytest.skip() is not visible at collection.
_FLAKE_REASON_RE = re.compile(r"flak|timing|intermittent", re.IGNORECASE)


def _quarantine_problem(item):
    """None, or why `item`'s markers break the quarantine rule (L-0709)."""
    for mark in item.iter_markers("quarantine"):
        owner, ticket = mark.kwargs.get("owner"), mark.kwargs.get("ticket")
        if not (isinstance(owner, str) and owner.strip()):
            return "quarantine marker without an owner= naming who fixes it"
        if not (isinstance(ticket, str) and _TICKET_RE.match(ticket)):
            return f"quarantine marker without a ticket= id like L-0001 (got {ticket!r})"
    for name in ("skip", "skipif", "xfail"):
        for mark in item.iter_markers(name):
            reason = mark.kwargs.get("reason") or (
                mark.args[0] if name == "skip" and mark.args else "")
            if isinstance(reason, str) and _FLAKE_REASON_RE.search(reason):
                return (f"{name} with reason {reason!r}: an unreliable test is "
                        "quarantined with @pytest.mark.quarantine(owner=..., ticket=...), "
                        "never also skipped")
    return None


def _named_tests(config):
    """The tests the command line names by node id (`file.py::test`), as
    (absolute file, the id after the first `::`) pairs. A file or directory
    argument names no test."""
    base = pathlib.Path(config.invocation_params.dir)
    named = []
    for arg in config.args:
        path, sep, rest = str(arg).partition("::")
        if sep and rest:
            named.append((os.path.normcase(str((base / path).resolve())), rest))
    return named


def _is_named(item, named):
    """True when `item` is one a command-line node id names: the same file,
    and the same test, or one parametrized case of it."""
    if not named:
        return False
    here = os.path.normcase(str(pathlib.Path(str(item.path)).resolve()))
    tail = item.nodeid.partition("::")[2]
    return any(here == path and (tail == rest or tail.startswith(rest + "["))
               for path, rest in named)


def _deselect_quarantined(config, items):
    """Validate every quarantine marker, refuse an ownerless flake skip, and
    deselect quarantined tests unless a `-m` expression names `quarantine` or
    the command line names the test by node id. The second exemption is the
    sabotage suite's: each of its entries runs one test by node id, and a
    quarantined target collecting nothing reads as a mutation it cannot
    prove caught (`a clean linter's leftover survives (S5a)`)."""
    problems = [f"{item.nodeid}: {why}" for item in items
                for why in [_quarantine_problem(item)] if why]
    if problems:
        raise pytest.UsageError("crew quarantine rule (L-0709):\n  " + "\n  ".join(problems))
    if _QUARANTINE_TOKEN_RE.search(config.option.markexpr or ""):
        return
    named = _named_tests(config)
    keep, drop = [], []
    for item in items:
        quarantined = item.get_closest_marker("quarantine") and not _is_named(item, named)
        (drop if quarantined else keep).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


_SLOW_TOKEN_RE = re.compile(r"(?<!\w)slow(?!\w)")


def pytest_collection_modifyitems(config, items):
    """Deselect `slow` unless asked for, by `--run-slow` or by any `-m`
    expression naming it -- so `-m slow` and `-m "slow and not pwsh"` both
    select from the full set rather than from an already-emptied one.

    `_SLOW_TOKEN_RE` is a WORD match, not `"slow" in markexpr`: a bare
    substring check reads `slow` inside `slowfoo` too, so `-m "not slowfoo"`
    -- a marker that has nothing to do with this one -- read as "slow was
    named" and returned early, collecting the full set (including the
    deselected-by-default matrix) instead of applying the expression the
    caller actually asked for.

    Quarantined timing flakes (L-0709) are handled first, by
    `_deselect_quarantined`."""
    _deselect_quarantined(config, items)
    if config.getoption("--run-slow") or _SLOW_TOKEN_RE.search(config.option.markexpr or ""):
        return
    keep, drop = [], []
    for item in items:
        (drop if item.get_closest_marker("slow") else keep).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


@pytest.fixture(autouse=True)
def _not_inside_a_claude_code_session(monkeypatch):
    """L-0888: `verify_trust.py` refuses to approve inside a Claude Code session
    (`CLAUDECODE` set), and the suites that drive `approve --yes` run inside
    one when a session runs them. The one test of the refusal sets it again."""
    monkeypatch.delenv("CLAUDECODE", raising=False)
