"""The shell and PowerShell config readers inherit the main checkout's repo
config in a linked worktree, by the same rules as the Python resolver (T-0096).

T-0088 routed every Python reader of `.crew/config.json` through
`crew_common.repo_config_dir`; the shell and PowerShell readers kept reading
the worktree's own file, which a lane never has (`.crew/*` is gitignored). In
the guards' no-python fallbacks "absent" is the proof of off, so a lane whose
main checkout armed the cloud guard let a command through unjudged. This file
holds the two shell resolvers to the Python one case by case, and the readers
this slice routes (`_common.sh`'s incident stand-down, the cloud-guard
fallback, promote-gate.ps1's stand-down, auto-clear.sh's repo veto) to the
inherited layer, with must-block and must-allow cases. L-0680 adds the session
hooks (notify, handoff-read, handoff-write, context-watch): they read the
resolved file, and everything they write stays in the lane.

Every case builds throwaway repositories under tmp_path; nothing reads the real
repository's config. bash cases skip where bash is absent, PowerShell cases
where pwsh is absent: written and skipped, not passed.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

import pytest

# isort: split
import context  # noqa: F401  pylint: disable=unused-import
import crew_common
import crew_config
import crew_fixtures
import crew_guards
import record_golden_hooks
from review_fixtures import git, init_repo
from scope_fixtures import make_repo

SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access
COMMON_SH = os.path.join(SCRIPTS, "_common.sh")

_BASH = crew_fixtures.resolve_bash()
_PWSH = crew_fixtures.resolve_pwsh()
needs_bash = pytest.mark.skipif(_BASH is None, reason="no MSYS/POSIX bash")
needs_pwsh = pytest.mark.skipif(
    _PWSH is None, reason="pwsh is not installed here; the .ps1 cases are written and skipped")

# The .ps1 files that carry their own copy of Get-CrewRepoConfigDir. L-0869
# deleted verify-gate.ps1, scope-guard.ps1 and completion-audit.ps1, so
# promote-gate.ps1 is the last copy - which is also why
# test_powershell_resolver_copies_are_identical still earns its keep: it holds
# that copy to the same bytes as any future one, and to crew_common's answer.
PS_COPIES = ("promote-gate",)
SHELL_SOURCE = {crew_common.SOURCE_OWN: "own", crew_common.SOURCE_MAIN: "main",
                crew_common.SOURCE_UNKNOWN: "unknown"}
NO_PYTHON = {"PYTHONHOME": "/nonexistent-python-home"}


def _lane(tmp_path, main_cfg, lane_name="wt"):
    """A main checkout whose `.crew/config.json` is `main_cfg` (none when None)
    and a linked worktree of it with no crew config."""
    main = make_repo(tmp_path, mode=None, name="main")
    if main_cfg is not None:
        (main / ".crew" / "config.json").write_text(json.dumps(main_cfg), encoding="utf-8")
    git(main, "worktree", "add", "-q", "-b", "lane", str(tmp_path / lane_name))
    return main, tmp_path / lane_name


def _own(root, name, data):
    (root / ".crew").mkdir(exist_ok=True)
    (root / ".crew" / name).write_text(json.dumps(data), encoding="utf-8")


# --- the resolver matrix -----------------------------------------------------------------

def _case_main_checkout(tmp_path):
    main, _wt = _lane(tmp_path, {"scope": {"mode": "block"}})
    return main


def _case_lane_no_config(tmp_path):
    return _lane(tmp_path, {"scope": {"mode": "block"}})[1]


def _case_lane_own_config(tmp_path):
    wt = _lane(tmp_path, {"scope": {"mode": "block"}})[1]
    _own(wt, "config.json", {})
    return wt


def _case_lane_own_crew_json_only(tmp_path):
    wt = _lane(tmp_path, {"scope": {"mode": "block"}})[1]
    _own(wt, "crew.json", {})
    return wt


def _case_lane_own_dangling_link(tmp_path):
    """A dangling link counts as an own file: Python tests it with `lexists`."""
    wt = _lane(tmp_path, {"scope": {"mode": "block"}})[1]
    (wt / ".crew").mkdir()
    try:
        os.symlink(tmp_path / "nowhere.json", wt / ".crew" / "config.json")
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot make a symlink")
    return wt


def _case_lane_main_has_no_config(tmp_path):
    return _lane(tmp_path, None)[1]


def _case_submodule(tmp_path):
    other = init_repo(tmp_path / "other")
    main = make_repo(tmp_path, mode="block", name="main")
    git(main, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(other), "sub")
    return main / "sub"


def _case_bare_worktree(tmp_path):
    seed = init_repo(tmp_path / "seed")
    bare = tmp_path / "repo.git"
    git(tmp_path, "clone", "-q", "--bare", str(seed), str(bare))
    (bare / ".crew").mkdir()  # a bare repository has no checkout to inherit from
    (bare / ".crew" / "config.json").write_text("{}", encoding="utf-8")
    git(bare, "worktree", "add", "-q", str(tmp_path / "wt"))
    return tmp_path / "wt"


def _case_git_file_naming_a_missing_dir(tmp_path):
    root = tmp_path / "broken"
    root.mkdir()
    (root / ".git").write_text("gitdir: " + str(tmp_path / "nowhere") + "\n", encoding="utf-8")
    return root


def _case_lane_with_a_space(tmp_path):
    return _lane(tmp_path, {"scope": {"mode": "block"}}, lane_name="a lane")[1]


CASES = {
    "main-checkout": _case_main_checkout,
    "lane-no-config": _case_lane_no_config,
    "lane-own-config": _case_lane_own_config,
    "lane-own-crew-json-only": _case_lane_own_crew_json_only,
    "lane-own-dangling-link": _case_lane_own_dangling_link,
    "lane-main-has-no-config": _case_lane_main_has_no_config,
    "submodule": _case_submodule,
    "bare-worktree": _case_bare_worktree,
    "git-file-missing-dir": _case_git_file_naming_a_missing_dir,
    "lane-with-space": _case_lane_with_a_space,
}
EXPECTED = {"main-checkout": "own", "lane-no-config": "main", "lane-own-config": "own",
            "lane-own-crew-json-only": "own", "lane-own-dangling-link": "own",
            "lane-main-has-no-config": "own",
            "submodule": "own", "bare-worktree": "own", "git-file-missing-dir": "unknown",
            "lane-with-space": "main"}


def _posix(path):
    return str(path).replace("\\", "/")


def bash_resolve(root):
    """(source, dir) from `_common.sh`'s `crew_repo_config_dir`."""
    snippet = ('. "$1" || exit 99; crew_repo_config_dir "$2"; d=$CREW_CFG_DIR; '
               'if command -v cygpath >/dev/null 2>&1; then d=$(cygpath -w "$d"); fi; '
               'printf "%s\\n%s\\n" "$CREW_CFG_SOURCE" "$d"')
    proc = subprocess.run([_BASH, "-c", snippet, "_", _posix(COMMON_SH), _posix(root)],
                          capture_output=True, text=True, check=False, timeout=60,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stderr
    source, directory = proc.stdout.splitlines()
    return source, directory


def ps_function(stem, name="Get-CrewRepoConfigDir"):
    src = pathlib.Path(SCRIPTS, stem + ".ps1").read_text(encoding="utf-8")
    start = src.index(f"function {name}(")
    return src[start:src.index("\n}\n", start) + 3]


def pwsh_resolve(tmp_path, root):
    """(source, dir) from promote-gate.ps1's copy of `Get-CrewRepoConfigDir`."""
    script = tmp_path / "resolve.ps1"
    script.write_text(ps_function("promote-gate") +
                      "$r = Get-CrewRepoConfigDir $args[0]\n"
                      "Write-Output $r.Source\nWrite-Output $r.Dir\n", encoding="utf-8")
    proc = subprocess.run([_PWSH, "-NoProfile", "-NonInteractive", "-File", str(script),
                           str(root)], capture_output=True, text=True, check=False,
                          timeout=120, stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stderr
    source, directory = proc.stdout.splitlines()[-2:]
    return source, directory


def _python(root):
    directory, source, _detail = crew_common.repo_config_dir(str(root))
    return SHELL_SOURCE[source], os.path.realpath(directory)


@needs_bash
@pytest.mark.parametrize("case", list(CASES))
def test_bash_resolver_agrees_with_python(tmp_path, case):
    root = CASES[case](tmp_path)
    source, directory = bash_resolve(root)

    assert _python(root)[0] == EXPECTED[case]
    assert (source, os.path.realpath(directory)) == _python(root)


@needs_pwsh
@pytest.mark.parametrize("case", list(CASES))
def test_powershell_resolver_agrees_with_python(tmp_path, case):
    root = CASES[case](tmp_path)
    source, directory = pwsh_resolve(tmp_path, root)

    assert (source, os.path.realpath(directory)) == _python(root)


@needs_pwsh
@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt",
                    reason="needs unprivileged symlinks")
def test_powershell_resolver_never_reads_main_through_a_symlinked_common_dir(tmp_path):
    """Windows PowerShell 5.1 cannot resolve a symlink the way realpath does,
    so a link in a path the resolver compares reads `unknown`, never `main`:
    here the common directory is a link named `.git` to a bare repository,
    which Python resolves to `own`."""
    wt = _case_bare_worktree(tmp_path)
    holder = tmp_path / "holder"
    holder.mkdir()
    os.symlink(tmp_path / "repo.git", holder / ".git")
    (holder / ".crew").mkdir()
    (holder / ".crew" / "config.json").write_text("{}", encoding="utf-8")
    (wt / ".git").write_text("gitdir: " + str(holder / ".git" / "worktrees" / "wt") + "\n",
                             encoding="utf-8")

    assert pwsh_resolve(tmp_path, wt)[0] in ("unknown", _python(wt)[0])
    assert pwsh_resolve(tmp_path, wt)[0] != "main"


@needs_pwsh
def test_powershell_resolver_reads_a_non_ascii_lane_path_whatever_the_console_encoding(tmp_path):
    """git prints paths as UTF-8; PowerShell decodes a native command's output
    with [Console]::OutputEncoding, the OEM code page on Windows. Under a
    Latin-1 console a lane below `José` read `unknown` until the resolver
    pinned UTF-8 around its git call."""
    base = tmp_path / "Jos\u00e9"
    base.mkdir()
    _main, wt = _lane(base, {"scope": {"mode": "block"}})
    script = tmp_path / "resolve_latin1.ps1"
    script.write_text("[Console]::OutputEncoding = [System.Text.Encoding]::GetEncoding(28591)\n" +
                      ps_function("promote-gate") +
                      "$before = [Console]::OutputEncoding.CodePage\n"
                      "$r = Get-CrewRepoConfigDir $args[0]\n"
                      "Write-Output $r.Source\n"
                      "Write-Output ($before -eq [Console]::OutputEncoding.CodePage)\n",
                      encoding="utf-8-sig")
    proc = subprocess.run([_PWSH, "-NoProfile", "-NonInteractive", "-File", str(script), str(wt)],
                          capture_output=True, text=True, check=False, timeout=120,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stderr
    source, restored = proc.stdout.splitlines()[-2:]
    assert (source, restored) == ("main", "True"), proc.stderr


def _ps_copies_bytes(name):
    """{script name: the function's bytes} for every .ps1 in hooks/scripts that
    defines `name`, found by search rather than a hand list."""
    marker = f"function {name}(".encode()
    found = {}
    for entry in sorted(os.listdir(SCRIPTS)):
        if not entry.endswith(".ps1"):
            continue
        data = pathlib.Path(SCRIPTS, entry).read_bytes()
        start = data.find(marker)
        if start >= 0:
            found[entry] = data[start:data.index(b"\n}\n", start) + 3]
    return found


@pytest.mark.parametrize("name,expected", [
    ("Get-CrewRepoConfigDir", {s + ".ps1" for s in PS_COPIES}),
])
def test_powershell_resolver_copies_are_identical(name, expected):
    copies = _ps_copies_bytes(name)
    assert expected <= set(copies), sorted(copies)
    assert len(set(copies.values())) == 1, f"{name} differs between {sorted(copies)}"


@needs_bash
def test_bash_config_file_helper_prints_the_resolved_path(tmp_path):
    _main, wt = _lane(tmp_path, {"scope": {"mode": "block"}})
    proc = subprocess.run(
        [_BASH, "-c", '. "$1"; crew_repo_config_file crew.json "$2"', "_",
         _posix(COMMON_SH), _posix(wt)],
        capture_output=True, text=True, check=False, timeout=60, stdin=subprocess.DEVNULL)
    out = proc.stdout.strip()
    if shutil.which("cygpath"):
        out = subprocess.run(["cygpath", "-w", out], capture_output=True, text=True,
                             check=False).stdout.strip()
    assert os.path.realpath(out) == os.path.realpath(tmp_path / "main" / ".crew" / "crew.json")


# --- the cloud guard's no-python fallback ------------------------------------------------

def _guard_env(tmp_path, root, driver):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("AWS_", "AZURE_", "ARM_"))
           and k not in ("CI", "CREW_UNATTENDED", "CLAUDE_PROJECT_DIR", "OS",
                         "CREW_CLOUD_GUARD_FLAVOUR")}
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env.update({"HOME": str(home), "USERPROFILE": str(home), "CLAUDE_PROJECT_DIR": str(root),
                "PYTHONDONTWRITEBYTECODE": "1"}, **NO_PYTHON)
    if driver == "ps1":
        env["OS"] = "Windows_NT"
    return env


def _run_guard(tmp_path, root, driver):
    argv = [_BASH, os.path.join(SCRIPTS, "cloud-guard.sh")]
    return subprocess.run(argv, input=b'{"tool_name":"Bash","tool_input":'
                                      b'{"command":"terraform destroy"}}',
                          capture_output=True, env=_guard_env(tmp_path, root, driver),
                          cwd=str(root), timeout=120, check=False)


GUARD_DRIVERS = [pytest.param("sh", marks=needs_bash)]


@pytest.mark.parametrize("driver", GUARD_DRIVERS)
def test_cloud_guard_without_python_is_armed_by_the_main_checkouts_config(tmp_path, driver):
    _main, wt = _lane(tmp_path, {"guards": {"cloudGuard": "block"}})
    proc = _run_guard(tmp_path, wt, driver)
    assert proc.returncode == 2, proc.stderr


@pytest.mark.parametrize("driver", GUARD_DRIVERS)
def test_cloud_guard_without_python_is_armed_when_git_cannot_tell(tmp_path, driver):
    root = _case_git_file_naming_a_missing_dir(tmp_path)
    proc = _run_guard(tmp_path, root, driver)
    assert proc.returncode == 2, proc.stderr


@pytest.mark.parametrize("driver", GUARD_DRIVERS)
def test_cloud_guard_without_python_follows_the_lanes_own_off(tmp_path, driver):
    _main, wt = _lane(tmp_path, {"guards": {"cloudGuard": "block"}})
    _own(wt, "config.json", {"guards": {"cloudGuard": "off"}})
    proc = _run_guard(tmp_path, wt, driver)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("driver", GUARD_DRIVERS)
@pytest.mark.parametrize("where", ["lane", "main-checkout"])
def test_cloud_guard_without_python_allows_when_no_layer_arms_it(tmp_path, driver, where):
    main, wt = _lane(tmp_path, None)
    proc = _run_guard(tmp_path, wt if where == "lane" else main, driver)
    assert proc.returncode == 0, proc.stderr


@needs_bash
def test_cloud_guard_without_common_sh_is_armed_in_a_main_checkout(tmp_path):
    """A `_common.sh` that cannot be sourced leaves no resolver: that is
    "could not tell", so the fallback refuses, as it did before T-0096."""
    main = make_repo(tmp_path, mode=None, name="main")
    (main / ".crew" / "config.json").write_text(json.dumps({"guards": {"cloudGuard": "block"}}),
                                                encoding="utf-8")
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    shutil.copy(os.path.join(SCRIPTS, "cloud-guard.sh"), hooks / "cloud-guard.sh")
    proc = subprocess.run([_BASH, str(hooks / "cloud-guard.sh")],
                          input=b'{"tool_name":"Bash","tool_input":{"command":"terraform destroy"}}',
                          capture_output=True, env=_guard_env(tmp_path, main, "sh"),
                          cwd=str(main), timeout=120, check=False)
    assert proc.returncode == 2, proc.stderr


# --- the incident stand-down -------------------------------------------------------------

VERIFY_JSON = {"version": 1, "rules": [], "always": [], "default": [], "unmapped": "warn",
               "environments": {"production": {"deploy": ["./deploy.sh prod"],
                                               "requires": ["qa"]}}}


def _incident_lane(tmp_path, lane_cfg):
    """A lane with an open incident and a deploy map of its own; the main
    checkout forbids stand-downs. `lane_cfg` is the lane's own config, or None."""
    _main, wt = _lane(tmp_path, {"emergency": {"standDown": False}})
    _own(wt, "incident.json", {"id": "INC-T", "summary": "suite",
                               "expiresAtEpoch": int(time.time()) + 3600})
    _own(wt, "verify.json", VERIFY_JSON)
    if lane_cfg is not None:
        _own(wt, "config.json", lane_cfg)
    return wt


def _incident_active_sh(root):
    proc = subprocess.run([_BASH, "-c", '. "$1"; crew_incident_active; echo "rc=$?"', "_",
                           _posix(COMMON_SH)], capture_output=True, text=True, check=False,
                          cwd=str(root), timeout=60, stdin=subprocess.DEVNULL)
    return proc.stdout.strip().splitlines()[-1] == "rc=0"


def _promote_ps1(root, argv=None):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), OS="Windows_NT")
    proc = subprocess.run(
        argv or [_PWSH, "-NoProfile", "-NonInteractive", "-File", os.path.join(SCRIPTS, "promote-gate.ps1")],
        input=json.dumps({"tool_name": "PowerShell", "tool_input": {"command": "./deploy.sh prod"}}),
        cwd=str(root), env=env, capture_output=True, text=True, check=False, timeout=120)
    assert proc.returncode in (0, 2), proc.stderr
    return proc.returncode == 0  # 0: stood down and recorded a skip; 2: blocked


@pytest.mark.parametrize("flavour", [pytest.param("sh", marks=needs_bash),
                                     pytest.param("promote-gate.ps1", marks=needs_pwsh),
                                     "python-route"])
@pytest.mark.parametrize("lane_cfg,active", [(None, False), ({}, True)],
                         ids=["inherits-standDown-false", "own-config-without-the-key"])
def test_incident_stand_down_false_is_inherited(tmp_path, flavour, lane_cfg, active):
    wt = _incident_lane(tmp_path, lane_cfg)
    if flavour == "python-route":
        stood_down = _promote_ps1(wt, argv=crew_fixtures.python_gate_argv(SCRIPTS))
    else:
        stood_down = _incident_active_sh(wt) if flavour == "sh" else _promote_ps1(wt)
    assert stood_down is active


# Run by a child that owns a private console, so no shared one changes.
_LATIN1_CONSOLE = (
    "import ctypes, subprocess, sys; k = ctypes.windll.kernel32; "
    "assert k.SetConsoleCP(28591) and k.SetConsoleOutputCP(28591); "
    "sys.exit(subprocess.run(sys.argv[1:], check=False).returncode)")


@pytest.mark.skipif(os.name != "nt", reason="needs a Windows console")
@pytest.mark.parametrize("route", ["python-route",
                                   pytest.param("wrapper", marks=[needs_bash, pytest.mark.slow])])
def test_the_gate_reads_a_non_ascii_lane_path_on_a_latin1_console(tmp_path, route):
    """git prints paths as UTF-8. A lane below `Jos\u00e9` still finds its main
    checkout, whose `standDown: false` keeps an open incident from standing the
    gate down (CLDDEV-334)."""
    base = tmp_path / "Jos\u00e9"
    base.mkdir()
    wt = _incident_lane(base, None)
    argv = (crew_fixtures.python_gate_argv(SCRIPTS) if route == "python-route"
            else [_BASH, _posix(os.path.join(SCRIPTS, "promote-gate.sh"))])
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(wt), OS="Windows_NT")
    for name in ("PYTHONUTF8", "PYTHONIOENCODING"):
        env.pop(name, None)
    proc = subprocess.run(
        [sys.executable, "-c", _LATIN1_CONSOLE, *argv],
        input=json.dumps({"tool_name": "PowerShell",
                          "tool_input": {"command": "./deploy.sh prod"}}).encode("utf-8"),
        cwd=str(wt), env=env, capture_output=True, check=False, timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    err = proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == 2, err
    assert "PROMOTION BLOCKED" in err, err


# --- auto-clear.sh's repo veto -----------------------------------------------------------

def _auto_clear(root, home, flavour):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), CREW_AUTOCLEAR_INHIBIT="1",
               HOME=str(home), USERPROFILE=str(home))
    argv = [_BASH, os.path.join(SCRIPTS, "auto-clear.sh")]
    return subprocess.run(argv, cwd=str(root), env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, check=False, timeout=120)


@pytest.mark.parametrize("flavour", [pytest.param("sh", marks=needs_bash)])
@pytest.mark.parametrize("main_enabled,armed", [(False, False), (None, True)],
                         ids=["main-vetoes", "main-silent"])
def test_auto_clear_reads_the_inherited_repo_veto(tmp_path, flavour, main_enabled, armed):
    """Machine opted in, main checkout's repo config vetoes, lane has `.crew/`
    but no config: auto-clear is off, as crew_autocycle.py decides. Armed, it
    reaches the session check and logs it."""
    main_cfg = {} if main_enabled is None else {"context": {"autoClear": {"enabled": main_enabled}}}
    _main, wt = _lane(tmp_path, main_cfg)
    (wt / ".crew").mkdir()
    home = tmp_path / "home"
    (home / ".claude" / "crew").mkdir(parents=True)
    (home / ".claude" / "crew" / "config.json").write_text(
        json.dumps({"context": {"autoClear": {"enabled": True}}}), encoding="utf-8")

    proc = _auto_clear(wt, home, flavour)

    assert proc.returncode == 0, proc.stderr
    assert (wt / ".crew" / ".autoclear.log").exists() is armed, proc.stderr


# --- the session hooks (L-0680) ----------------------------------------------------------
#
# notify, handoff-read, handoff-write and context-watch read the
# resolved repo config: a lane with none of its own reads the main checkout's,
# its own file wins whole, and `unknown` reads nothing. Every write stays in the
# lane. No test sends a real notification: the provider is `telegram` pointed (via
# CREW_NOTIFY_TELEGRAM_BASE) at a local HTTP stub that counts the posts.

SESSION_DRIVERS = [pytest.param("sh", marks=needs_bash)]
SESSION_HOOKS = ("notify", "handoff-read", "handoff-write", "context-watch")
_TOKEN_ENV = "CREW_L0680_STUB_TOKEN"
_STUB_TOKEN = "123456789:AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"


def _session_env(tmp_path, root, flavour, extra=None):
    env = {k: v for k, v in os.environ.items()
           if k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")
           and k not in ("CLAUDE_PROJECT_DIR", "OS", "CI", "CREW_UNATTENDED")}
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env.update({"HOME": str(home), "USERPROFILE": str(home), "CLAUDE_PROJECT_DIR": str(root),
                "CREW_AUTOCLEAR_INHIBIT": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})
    env.update(extra or {})
    return env


def _run_session_hook(tmp_path, hook, flavour, root, payload=None, args=(), extra=None):
    argv = [_BASH, _posix(os.path.join(SCRIPTS, hook + ".sh")), *args]
    data = b"" if payload is None else json.dumps(payload).encode("utf-8")
    return subprocess.run(argv, input=data, capture_output=True, cwd=str(root),
                          env=_session_env(tmp_path, root, flavour, extra), timeout=120,
                          check=False)


class _Stub:
    """A local HTTP endpoint that counts POSTs: the notify provider."""

    def __init__(self):
        import http.server  # pylint: disable=import-outside-toplevel
        import threading  # pylint: disable=import-outside-toplevel
        posts = self.posts = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802  pylint: disable=invalid-name
                length = int(self.headers.get("Content-Length") or 0)
                posts.append(self.rfile.read(length))
                self.send_response(200)
                self.send_header("Content-Length", "12")
                self.end_headers()
                self.wfile.write(b'{"ok": true}')

            def log_message(self, *_args):  # pylint: disable=arguments-differ
                return

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def stub():
    server = _Stub()
    yield server
    server.close()


# T-0051: the provider and events come from the repo layer (here the main
# checkout's, inherited by the lane), but `tokenEnv` is honoured from the
# machine-global file only (crew_notify.GLOBAL_ONLY_KEYS), so it is written there;
# the global file names no provider, so a lane with its own config sends nothing.
# `waiting` is the legacy name crew_notify.py reads as `question`.
NOTIFY_CFG = {"notify": {"provider": "telegram", "chatId": "4242", "events": ["question"]}}


def _notify(tmp_path, flavour, root, stub_server):
    machine = tmp_path / "home" / ".claude" / "crew"
    machine.mkdir(parents=True, exist_ok=True)
    (machine / "config.json").write_text(json.dumps({"notify": {"tokenEnv": _TOKEN_ENV}}),
                                         encoding="utf-8")
    return _run_session_hook(tmp_path, "notify", flavour, root, args=("waiting", "suite ping"),
                             extra={_TOKEN_ENV: _STUB_TOKEN,
                                  "CREW_NOTIFY_TELEGRAM_BASE": stub_server.url})


@pytest.mark.parametrize("flavour", SESSION_DRIVERS)
def test_notify_in_a_lane_uses_the_main_checkouts_provider(tmp_path, flavour, stub):
    _main, wt = _lane(tmp_path, NOTIFY_CFG)
    proc = _notify(tmp_path, flavour, wt, stub)
    assert proc.returncode == 0, proc.stderr
    assert len(stub.posts) == 1, proc.stderr
    assert b"suite+ping" in stub.posts[0]


@pytest.mark.parametrize("flavour", SESSION_DRIVERS)
def test_notify_in_a_lane_with_its_own_config_ignores_the_main_checkouts(tmp_path, flavour, stub):
    _main, wt = _lane(tmp_path, NOTIFY_CFG)
    _own(wt, "config.json", {"scope": {"mode": "block"}})
    proc = _notify(tmp_path, flavour, wt, stub)
    assert proc.returncode == 0, proc.stderr
    assert not stub.posts, proc.stderr


@pytest.mark.parametrize("flavour", SESSION_DRIVERS)
def test_notify_in_the_main_checkout_still_uses_its_own_provider(tmp_path, flavour, stub):
    main, _wt = _lane(tmp_path, NOTIFY_CFG)
    proc = _notify(tmp_path, flavour, main, stub)
    assert proc.returncode == 0, proc.stderr
    assert len(stub.posts) == 1, proc.stderr


def _transcripts(root):
    return sorted((root / ".crew" / "transcripts").glob("*.jsonl"))


def _crew_listing(root):
    return sorted(str(p.relative_to(root)) for p in (root / ".crew").rglob("*"))


def _seed_transcripts(root, count):
    folder = root / ".crew" / "transcripts"
    folder.mkdir(parents=True, exist_ok=True)
    for n in range(count):
        path = folder / f"2020010{n}-000000-auto.jsonl"
        path.write_text("{}\n", encoding="utf-8")
        stamp = time.time() - 3600 * (n + 1)
        os.utime(path, (stamp, stamp))


@pytest.mark.parametrize("keep", [0, 2, 3_000_000_000, "2", True, -1])
@pytest.mark.parametrize("where", ["lane", "main"])
@pytest.mark.parametrize("flavour", SESSION_DRIVERS)
def test_keep_transcripts_is_constant(tmp_path, flavour, where, keep):
    """The inherited (or own) `context.keepTranscripts` changes nothing: the
    hook keeps the fixed 5 newest snapshots."""
    main, wt = _lane(tmp_path, {"context": {"keepTranscripts": keep}})
    root = wt if where == "lane" else main
    _seed_transcripts(root, 8)
    transcript = tmp_path / "session.jsonl"
    transcript.write_text("{}\n", encoding="utf-8")
    proc = _run_session_hook(tmp_path, "handoff-write", flavour, root, payload={
        "transcript_path": str(transcript), "trigger": "manual", "cwd": str(root),
        "session_id": f"s-keep-{flavour}-{where}"})
    assert proc.returncode == 0, proc.stderr
    assert len(_transcripts(root)) == 5


def _context_cfg(**over):
    cfg = {"warnAt": 0.8, "reserveTokens": 0}
    cfg.update(over)
    return {"context": cfg}


def _context_watch(tmp_path, flavour, root, extra=None, session="s-watch"):
    transcript = root / "transcript.jsonl"
    transcript.write_bytes(b"x" * 1_000_000)  # over 0.8 of the 200k default window
    return _run_session_hook(tmp_path, "context-watch", flavour, root, payload={
        "transcript_path": str(transcript), "cwd": str(root), "session_id": session,
        "stop_hook_active": False}, extra=extra)


CONTEXT_DRIVERS = [pytest.param("sh", marks=needs_bash),
                   pytest.param("sh-no-python", marks=needs_bash)]


def _watch_flavour(driver):
    return ("sh", NO_PYTHON) if driver == "sh-no-python" else (driver, None)


def _markers(root):
    return list((root / ".crew").glob(".handoff-requested-*"))


@pytest.mark.parametrize("driver", CONTEXT_DRIVERS)
def test_context_watch_in_a_lane_follows_the_inherited_enabled_false(tmp_path, driver):
    _main, wt = _lane(tmp_path, _context_cfg(enabled=False))
    (wt / ".crew").mkdir()
    flavour, extra = _watch_flavour(driver)
    proc = _context_watch(tmp_path, flavour, wt, extra)
    assert proc.returncode == 0, proc.stderr
    assert not _markers(wt)


@pytest.mark.parametrize("driver", CONTEXT_DRIVERS)
def test_context_watch_in_a_lane_warns_at_the_inherited_threshold(tmp_path, driver):
    main, wt = _lane(tmp_path, _context_cfg())
    (wt / ".crew").mkdir()
    flavour, extra = _watch_flavour(driver)
    first = _context_watch(tmp_path, flavour, wt, extra)
    assert first.returncode == 2, first.stderr
    if driver == "sh-no-python":
        return  # the no-python branch asks once per turn and claims no marker, by design
    second = _context_watch(tmp_path, flavour, wt, extra)
    assert second.returncode == 0, second.stderr
    assert len(_markers(wt)) == 1
    assert not _markers(main)


@pytest.mark.parametrize("flavour", SESSION_DRIVERS)
def test_session_hooks_read_only_their_own_file_when_git_cannot_tell(tmp_path, flavour, stub):
    """A real lane of a main checkout whose config would make every hook act
    (notify, a low warnAt), with the
    lane's `.git` naming a missing directory: git cannot tell, nothing is
    inherited, and each hook behaves as with no config."""
    loose = dict(NOTIFY_CFG, context=_context_cfg()["context"])
    main, wt = _lane(tmp_path, loose)
    (wt / ".git").unlink()  # Windows: git marks it hidden, and a hidden file cannot be opened "w"
    (wt / ".git").write_text("gitdir: " + str(tmp_path / "nowhere") + "\n", encoding="utf-8")
    (wt / ".crew").mkdir()
    assert _notify(tmp_path, flavour, wt, stub).returncode == 0
    assert not stub.posts
    transcript = tmp_path / "session.jsonl"
    transcript.write_text("{}\n", encoding="utf-8")
    write = _run_session_hook(tmp_path, "handoff-write", flavour, wt, payload={
        "transcript_path": str(transcript), "trigger": "manual", "cwd": str(wt),
        "session_id": "s-unknown"})
    assert write.returncode == 0 and not _transcripts(wt)
    assert not (wt / ".work" / "HANDOFF.md").exists()
    watch = _context_watch(tmp_path, flavour, wt)
    assert watch.returncode == 0 and not _markers(wt), watch.stderr
    # the same config does act in the main checkout itself: the case is not vacuous
    assert _context_watch(tmp_path, flavour, main).returncode == 2


# --- review round 1 ---------------------------------------------------------------------

@pytest.mark.parametrize("value", ["notes/H.md", "../main/.work/HANDOFF.md", "notes", "."])
@pytest.mark.parametrize("flavour", SESSION_DRIVERS)
def test_handoff_path_is_constant(tmp_path, flavour, value):
    """The handoff note is always `.work/HANDOFF.md` in the checkout the hook
    runs in, whatever an inherited `context.handoffPath` says."""
    main, wt = _lane(tmp_path, None)
    (main / "notes").mkdir()
    _own(main, "config.json", {"context": {"handoffPath": value}})
    proc = _run_session_hook(tmp_path, "handoff-write", flavour, wt, payload={
        "transcript_path": str(tmp_path / "none.jsonl"), "trigger": "manual", "cwd": str(wt),
        "session_id": "s-const-path"})
    assert proc.returncode == 0, proc.stderr
    assert (wt / ".work" / "HANDOFF.md").exists(), proc.stderr
    assert not (main / ".work").exists(), "a lane hook wrote into the main checkout"
    assert not list((main / "notes").iterdir())


@pytest.mark.parametrize("flavour", SESSION_DRIVERS)
def test_context_watch_names_the_fixed_handoff_path(tmp_path, flavour):
    main, _wt = _lane(tmp_path, _context_cfg(handoffPath="notes/H.md"))
    proc = _context_watch(tmp_path, flavour, main)
    err = proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == 2, err
    assert ".work/HANDOFF.md" in err and "notes/H.md" not in err, err


@pytest.mark.parametrize("flavour", SESSION_DRIVERS)
def test_handoff_write_records_a_compact_in_a_lane_whose_main_has_only_crew_json(tmp_path,
                                                                                  flavour):
    """F1: the inherited branch's crew.json disjunct. A main checkout retired to
    crew.json alone still gets the lane its PreCompact record, and nothing else."""
    main, wt = _lane(tmp_path, None)
    _own(main, "crew.json", {})
    proc = _run_session_hook(tmp_path, "handoff-write", flavour, wt, payload={
        "hook_event_name": "PreCompact", "transcript_path": str(tmp_path / "none.jsonl"),
        "trigger": "manual", "cwd": str(wt), "session_id": "s-crewjson"})
    assert proc.returncode == 0, proc.stderr
    import crew_resume  # pylint: disable=import-outside-toplevel
    record = os.path.join(crew_resume.state_dir(str(wt)), "precompact-s-crewjson.json")
    assert os.path.exists(record), proc.stderr
    assert not (wt / ".work" / "HANDOFF.md").exists()


# Lines in the scripts that may still name the own file outside a comment,
# exact text and count: the user-facing default of the name a message shows, and
# handoff-write's own-or-unknown gate, where the resolved directory is the own
# .crew/ and tests/sabotage_resume.py (a harness path) anchors on the literal text.
OWN_PATH_ALLOWED = {
    "handoff-write.sh": {"[ -f .crew/config.json ] || [ -f .crew/crew.json ] || exit 0": 1},
}


def _executable_mentions(path):
    found = {}
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text.startswith("#") or not any(n in text for n in (".crew/config.json",
                                                                ".crew/crew.json")):
            continue
        found[text] = found.get(text, 0) + 1
    return found


def test_no_session_hook_names_the_own_config_path():
    for hook in SESSION_HOOKS:
        name = f"{hook}.sh"
        assert _executable_mentions(os.path.join(SCRIPTS, name)) == \
            OWN_PATH_ALLOWED.get(name, {}), name


@pytest.mark.parametrize("flavour", [pytest.param("sh", marks=needs_bash)])
def test_auto_clear_knows_wrap_up_is_a_key(tmp_path, flavour):
    """From the #356 review: a known-key list lacked `wrapUp`
    (crew_autocycle.KNOWN_KEYS has it), so a recognised key was logged as not."""
    main = make_repo(tmp_path, mode=None, name="main")
    (main / ".crew" / "config.json").write_text("{}", encoding="utf-8")
    home = tmp_path / "home"
    (home / ".claude" / "crew").mkdir(parents=True)
    (home / ".claude" / "crew" / "config.json").write_text(
        json.dumps({"context": {"autoClear": {"enabled": True, "wrapUp": True}}}),
        encoding="utf-8")
    proc = _auto_clear(main, home, flavour)
    assert proc.returncode == 0, proc.stderr
    log = main / ".crew" / ".autoclear.log"
    text = log.read_text(encoding="utf-8") if log.exists() else ""
    assert "wrapUp" not in text or "not a recognised key" not in text, text


# --- L-0681: the verify gate, the review gate's twin, the fingerprint and the scope wrappers --

_GATE = {"sh": os.path.join(SCRIPTS, "verify-gate.sh")}
GATE_FLAVOURS = [pytest.param("sh", marks=needs_bash)]
_RED_MAP = {"version": 1, "rules": [{"paths": ["**"], "seconds": 5, "run": ["exit 1"],
                                     "reach": "local", "why": "fixture"}],
            "always": [], "default": [], "unmapped": "ignore"}


def _gate_lane(tmp_path, main_cfg, own_cfg=None):
    """A lane with a red verify map of its own and a changed file; its own
    config is `own_cfg` (none when None); the main checkout's is `main_cfg`."""
    _main, wt = _lane(tmp_path, main_cfg)
    _own(wt, "verify.json", _RED_MAP)
    if own_cfg is not None:
        _own(wt, "config.json", own_cfg)
    (wt / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    return wt


def _run_gate(root, flavour, ci=False):  # pylint: disable=unused-argument
    cmd = [_BASH, _GATE["sh"]] + (["--ci"] if ci else [])
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), OS="Windows_NT")
    return crew_fixtures.run_gate(cmd, input="{}", cwd=str(root), env=env,
                                  capture_output=True, text=True, check=False,
                                  timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)


@pytest.mark.parametrize("flavour", GATE_FLAVOURS)
def test_stop_budget_is_inherited(tmp_path, flavour):
    """A lane with no config reads the main checkout's `verify.stopBudgetSeconds`:
    its rule is deferred exactly as a lane whose own config says the same."""
    inherited = _run_gate(_gate_lane(tmp_path / "a", {"verify": {"stopBudgetSeconds": 1}}),
                          flavour)
    own = _run_gate(_gate_lane(tmp_path / "b", None, {"verify": {"stopBudgetSeconds": 1}}),
                    flavour)
    default = _run_gate(_gate_lane(tmp_path / "c", None), flavour)
    assert default.returncode == 2, default.stderr
    assert inherited.returncode == own.returncode != 2, (inherited.stderr, own.stderr)


def test_fingerprint_follows_the_resolved_config(tmp_path):
    import verify_fingerprint  # pylint: disable=import-outside-toplevel
    main, wt = _lane(tmp_path, {"verify": {"stopBudgetSeconds": 60}})
    before = verify_fingerprint.fingerprint(str(wt), [])
    (main / ".crew" / "config.json").write_text(
        json.dumps({"verify": {"stopBudgetSeconds": 5}}), encoding="utf-8")
    assert verify_fingerprint.fingerprint(str(wt), []) != before
    _own(wt, "config.json", {"verify": {"stopBudgetSeconds": 60}})
    pinned = verify_fingerprint.fingerprint(str(wt), [])
    (main / ".crew" / "config.json").write_text(
        json.dumps({"verify": {"stopBudgetSeconds": 9}}), encoding="utf-8")
    assert verify_fingerprint.fingerprint(str(wt), []) == pinned


@needs_bash
@pytest.mark.parametrize("own_cfg,gated", [(None, True), ({}, False)],
                         ids=["inherits-standDown-false", "own-config-without-the-key"])
def test_verify_gate_incident_stand_down_false_is_inherited(tmp_path, own_cfg, gated):
    """A lane with no config of its own inherits the main checkout's
    `emergency.standDown: false`, so an open incident does NOT stand the gate
    down; a lane whose own config omits the key falls back to the default and
    is stood down.

    This was `..._ps1_...` and ran only under pwsh, which made it the one
    `standDown` inheritance case with no bash cover at all. L-0869 deleted
    verify-gate.ps1, so it now drives verify-gate.sh - the flavour the
    dispatcher has run on Windows since L-0727 slice 2, and the only one on
    POSIX. It is the same assertion against the gate that actually runs.
    """
    wt = _gate_lane(tmp_path, {"emergency": {"standDown": False}}, own_cfg)
    _own(wt, "incident.json", {"id": "INC-T", "summary": "suite",
                               "expiresAtEpoch": int(time.time()) + 3600})
    proc = _run_gate(wt, "sh")
    assert (proc.returncode == 2) is gated, proc.stderr


# The no-python fallback of both scope wrappers, both flavours.
_WRAPPERS = {
    "scope-guard.sh": b'{"tool_name":"Write","tool_input":{"file_path":"src/app.py","content":"x"}}',
    "completion-audit.sh": b'{"session_id":"s-l0681","stop_hook_active":false}',
}
WRAPPER_DRIVERS = [pytest.param(w, marks=needs_bash) for w in _WRAPPERS]


# Not NO_PYTHON: these wrappers start Python with -E, which ignores PYTHONHOME. How Python is unusable -> what is said.
NO_USABLE_PYTHON = pytest.mark.parametrize("python,said", [
    ("fails", b" did not run to a "), ("missing", b"no usable python")], ids=["fails", "missing"])


def _env_without_python(tmp_path, root, python):
    env = _guard_env(tmp_path, root, "sh")
    for name in ("PYTHONHOME", "CREW_PYTHON"):
        env.pop(name, None)
    if python == "fails":
        return dict(env, **crew_fixtures.no_working_python(tmp_path / "nopy"))
    return dict(env, PATH=record_golden_hooks.no_python_path(str(tmp_path)))


def _run_wrapper(tmp_path, root, wrapper, python):
    script = os.path.join(SCRIPTS, wrapper)
    argv = [_BASH, script]
    env = _env_without_python(tmp_path, root, python)
    tmp = str(tmp_path)
    env = dict(env, TMPDIR=tmp, TEMP=tmp, TMP=tmp)
    with crew_fixtures.msys_tmp_pinned(_BASH, env):
        return subprocess.run(argv, input=_WRAPPERS[wrapper], capture_output=True, env=env,
                              cwd=str(root), timeout=120, check=False)


@NO_USABLE_PYTHON
@pytest.mark.parametrize("wrapper", WRAPPER_DRIVERS)
def test_scope_wrapper_without_python_blocks_in_a_lane_whose_main_checkout_has_a_config(
        tmp_path, wrapper, python, said):
    _main, wt = _lane(tmp_path, {"scope": {"mode": "block"}})
    proc = _run_wrapper(tmp_path, wt, wrapper, python)
    assert proc.returncode == 2, proc.stderr
    assert said in proc.stderr


@NO_USABLE_PYTHON
@pytest.mark.parametrize("wrapper", WRAPPER_DRIVERS)
def test_scope_wrapper_without_python_blocks_when_git_cannot_tell(tmp_path, wrapper, python, said):
    root = _case_git_file_naming_a_missing_dir(tmp_path)
    proc = _run_wrapper(tmp_path, root, wrapper, python)
    assert proc.returncode == 2, proc.stderr
    assert said in proc.stderr


@NO_USABLE_PYTHON
@pytest.mark.parametrize("wrapper", WRAPPER_DRIVERS)
@pytest.mark.parametrize("where", ["lane", "plain-repo"])
def test_scope_wrapper_without_python_allows_when_no_checkout_has_a_config(
        tmp_path, wrapper, where, python, said):
    main, wt = _lane(tmp_path, None)
    proc = _run_wrapper(tmp_path, wt if where == "lane" else main, wrapper, python)
    assert proc.returncode == 0, proc.stderr
    assert said in proc.stderr


# There used to be a `..._ps1_without_python_allows_an_inherited_strict_off`
# case here, driving scope-guard.ps1 and completion-audit.ps1. It was
# PowerShell-7-specific by design: pwsh parses the resolved config strictly, so
# a main checkout saying exactly `{"scope": {"mode": "off"}}` was PROVABLY off
# in its lane and the wrapper allowed. The bash wrapper without python
# deliberately CANNOT tell, and blocks instead - that is
# test_scope_wrapper_without_python_blocks_when_git_cannot_tell above, which
# stays. Porting the deleted case to `.sh` would have asserted the opposite of
# the surviving wrapper's documented behaviour, so L-0869 dropped it rather
# than translating it.


# Every hook script outside the session hooks above: a line that names the own
# config path outside a comment is a user-facing message (echo / WriteLine), and
# these are the counts; anything else must be in OWN_PATH_ALLOWED.
# promote-gate.sh: 0 since crew 1.3.33 - its one message moved into _promote_gate.py.
OWN_PATH_MESSAGES = {"promote-gate.ps1": 1, "scope-guard.sh": 2,
                     "verify-gate.sh": 3}


def test_no_hook_script_names_the_own_config_path():
    """L-0681: after the gate, the review gate and the scope wrappers are
    routed, no shell or PowerShell hook reads the own config outside the
    resolver; the only mentions left are messages and L-0680's gates."""
    for name in sorted(os.listdir(SCRIPTS)):
        if not name.endswith((".sh", ".ps1")):
            continue
        found = _executable_mentions(os.path.join(SCRIPTS, name))
        messages = {t: n for t, n in found.items()
                    if t.startswith(("echo ", "Write-CrewErr(", "PY=$(")) or "WriteLine(" in t}
        rest = {t: n for t, n in found.items() if t not in messages}
        assert sum(messages.values()) == OWN_PATH_MESSAGES.get(name, 0), (name, messages)
        assert rest == OWN_PATH_ALLOWED.get(name, {}), (name, rest)


# --- L-0725: the fallbacks stop trusting the first match ---------------------------------
#
# `guards.profile` and `guards.overrides.<guard>` arm the guards now, so a first
# `"cloudGuard"` match is not the answer: the legacy key can say `off` before the
# override says `block`, and an unrelated `"profile"` (`unattendedCloud.aws.readOnly`)
# can precede the real one. A layer counts as unarmed only when that can be PROVED.

_ARMED_CASES = {
    "profile-standard": '{"guards":{"profile":"standard"}}',
    "profile-strict": '{"guards":{"profile":"strict"}}',
    "profile-malformed": '{"guards":{"profile":"loud"}}',
    "override-block-alone": '{"guards":{"overrides":{"KEY":"block"}}}',
    "legacy-off-before-override-block":
        '{"guards":{"KEY":"off","overrides":{"KEY":"block"}}}',
    "unrelated-profile-off-before-strict":
        '{"unattendedCloud":{"aws":{"readOnly":{"profile":"off"}}},'
        '"guards":{"profile":"strict"}}',
    "escaped-profile-key": '{"guards":{"pro\\u0066ile":"strict"}}',
    "escaped-guard-key": '{"guards":{"overrides":{"escKEY":"block"}}}',
    "guards-null": '{"guards":null}',
    "guards-42": '{"guards":42}',
    "overrides-null": '{"guards":{"profile":"off","overrides":null}}',
    "overrides-42": '{"guards":{"profile":"off","overrides":42}}',
    "overrides-array": '{"guards":{"profile":"off","overrides":[]}}',
    "overrides-string": '{"guards":{"profile":"off","overrides":"x"}}',
    "overrides-true": '{"guards":{"overrides":true,"profile":"off"}}',
    "truncated-no-token": '{"scope":{"mode":"off"},"notes":',
    "truncated-after-off": '{"guards":{"profile":"off"',
    "value-split-over-lines": '{"guards":{"profile":\n"strict"}}',
    "guards-brace-on-next-line": '{"guards":\n{"profile":"strict"}}',
    "empty-file": "",
    "profile-null": '{"guards":{"profile":null}}',
    "newline-between-profile-and-colon": '{"guards":{"profile"\n:"strict"}}',
    "cr-between-profile-and-colon": '{"guards":{"profile"\r\n:"strict"}}',
    "newline-between-guard-key-and-colon": '{"guards":{"KEY"\n:"block"}}',
    "newline-between-override-key-and-colon":
        '{"guards":{"overrides":{"KEY"\n:"block"}}}',
    "newline-between-guards-and-colon": '{"guards"\n:{"profile":"strict"}}',
    "newline-between-guards-colon-and-brace":
        '{"guards":\r\n{"profile":"strict"}}',
    "value-off-comma-block": '{"guards":{"profile":"off,block"}}',
    "value-off-space-strict": '{"guards":{"profile":"off strict"}}',
    "value-off-brace-x": '{"guards":{"profile":"off}x"}}',
    "value-upper-off": '{"guards":{"profile":"OFF"}}',
    "value-off-trailing-space": '{"guards":{"profile":"off "}}',
    "value-single-quoted-off": "{\"guards\":{\"profile\":'off'}}",
    "value-unquoted-off": '{"guards":{"profile":off}}',
    "value-number": '{"guards":{"profile":0}}',
    "value-true": '{"guards":{"profile":true}}',
    "guard-key-off-comma-block": '{"guards":{"KEY":"off,block"}}',
    "guard-key-unquoted-off": '{"guards":{"KEY":off}}',
    "trailing-comma": '{"guards":{"profile":"off"},}',
    "garbage-before-close": '{"guards":{"profile":"off"} garbage }',
    "missing-comma": '{"guards":{"profile":"off"} "x":1}',
    "missing-comma-in-guards": '{"guards":{"profile":"off" "overrides":{}}}',
    "unbalanced-open-brace": '{"guards":{{"profile":"off"}}',
    "unbalanced-bracket": '{"guards":{"profile":"off"},"x":[1,2}',
    "extra-close-brace": '{"guards":{"profile":"off"}}}',
    "body-starts-with-text": 'x{"guards":{"profile":"off"}}',
    "body-starts-with-junk-then-members": 'x"a":1,"guards":{"profile":"off"}}',
    "missing-comma-in-array": '{"a":[1 2],"guards":{"profile":"off"}}',
    "body-starts-with-array": '[{"guards":{"profile":"off"}}]}',
    "nul-byte": '{"guards":{"profile":"off"}}\x00',
    "nul-byte-inside": '{"guards":{"profile":"off"},"x":"a\x00b"}',
    "over-the-size-cap": '{"guards":{"profile":"off"}}' + " " * 262144,
    "one-of-two-profiles-not-off":
        '{"a":{"profile":"off"},"guards":{"profile":"standard"}}',
    "bare-tab-in-string": '{"guards":{"profile":"off"},"x":"a\tb"}',
}
# Malformed `cloud` / `environments` blocks: python's `layer_state(cloud=True,
# environments=True)` calls them corrupt, which only the cloud guard reads.
_CLOUD_ONLY_ARMED_CASES = {
    "cloud-null": '{"guards":{"profile":"off"},"cloud":null}',
    "cloud-42": '{"guards":{"profile":"off"},"cloud":42}',
    "environments-string": '{"guards":{"profile":"off"},"environments":"x"}',
    "cloud-array": '{"guards":{"profile":"off"},"cloud":[]}',
}
_ALLOWED_CASES = {
    "neither-token": '{"scope":{"mode":"off"}}',
    "no-guards-block": "{}",
    "every-value-off":
        '{"guards":{"profile":"off","overrides":{"KEY":"off"},"KEY":"off"}}',
    "pretty-printed-off": '{\n  "guards": {\n    "profile": "off",\n'
                          '    "overrides": {}\n  }\n}\n',
    "crlf-off": '{\r\n  "guards": {\r\n    "profile": "off"\r\n  }\r\n}\r\n',
    "duplicate-profiles-all-off": '{"guards":{"profile":"off","profile":"off"}}',
    "newline-before-colon-off": '{"guards":{"profile"\n:\n"off"}}',
    "guards-colon-brace-split-off": '{"guards"\n:\n{"profile":"off"}}',
    "spaced-off": '{ "guards" : { "profile" : "off" } }',
    "valid-cloud-and-environments-blocks":
        '{"guards":{"profile":"off"},"cloud":{"identities":["a"]},'
        '"environments":{"nonProd":["dev"],"prodUnattended":false}}',
    "other-valid-json-values":
        '{"n":-1.5e+3,"t":true,"f":false,"z":null,"a":[1,[2],{"b":"c\\n"}],'
        '"guards":{"profile":"off"}}',
    "just-under-the-size-cap": '{"guards":{"profile":"off"}}' + " " * 262000,
}
# (script, the guard's own key, an escaped spelling of it)
_FALLBACKS = [("cloud-guard.sh", "cloudGuard", "cloud\\u0047uard"),
              ("env-guard.sh", "envGuard", "env\\u0047uard")]


def _fallback_case(text, key, escaped):
    return text.replace("escKEY", escaped).replace("KEY", key)


def _run_fallback(tmp_path, root, script):
    argv = [_BASH, os.path.join(SCRIPTS, script)]
    return subprocess.run(argv, input=b'{"tool_name":"Bash","tool_input":'
                                      b'{"command":"terraform destroy"}}',
                          capture_output=True, env=_guard_env(tmp_path, root, "sh"),
                          cwd=str(root), timeout=120, check=False)


def _write_raw(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


@needs_bash
@pytest.mark.parametrize("script,key,escaped", _FALLBACKS)
@pytest.mark.parametrize("name", sorted(_ARMED_CASES))
def test_fallback_is_armed_unless_off_is_proved(tmp_path, script, key, escaped, name):
    main, _wt = _lane(tmp_path, None)
    _write_raw(main / ".crew" / "config.json",
               _fallback_case(_ARMED_CASES[name], key, escaped))

    proc = _run_fallback(tmp_path, main, script)

    assert proc.returncode == 2, (name, proc.stderr)


@needs_bash
@pytest.mark.parametrize("script,key,escaped", _FALLBACKS)
@pytest.mark.parametrize("name", sorted(_ALLOWED_CASES))
def test_fallback_allows_when_every_layer_is_proved_off(tmp_path, script, key, escaped, name):
    main, _wt = _lane(tmp_path, None)
    _write_raw(main / ".crew" / "config.json",
               _fallback_case(_ALLOWED_CASES[name], key, escaped))

    proc = _run_fallback(tmp_path, main, script)

    assert proc.returncode == 0, (name, proc.stderr)


@needs_bash
@pytest.mark.parametrize("name", sorted(_CLOUD_ONLY_ARMED_CASES))
def test_cloud_fallback_is_armed_by_a_malformed_cloud_or_environments_block(tmp_path, name):
    main, _wt = _lane(tmp_path, None)
    _write_raw(main / ".crew" / "config.json", _CLOUD_ONLY_ARMED_CASES[name])

    proc = _run_fallback(tmp_path, main, "cloud-guard.sh")

    assert proc.returncode == 2, (name, proc.stderr)


def _bash_layer_armed(tmp_path, bodies, keys):
    """`{name: armed}` from `crew_guard_layer_armed` over each body, one bash run.

    The script goes in on stdin. As a `-c` argument (about 13,000 characters) bash on the
    Windows runner stopped at "unexpected EOF" on line 45 (run 39990494910), so a long script
    is not passed on the command line.
    """
    files = tmp_path / "parity"
    files.mkdir()
    lines = []
    for index, name in enumerate(sorted(bodies)):
        _write_raw(files / f"{index}.json", bodies[name])
        lines.append(f'crew_guard_layer_armed "{_posix(files / f"{index}.json")}" {keys}; '
                     f'echo "{index} $?"')
    script = f'. "{_posix(COMMON_SH)}"\n' + "\n".join(lines) + "\n"
    out = subprocess.run([_BASH, "-s"], input=script.encode("utf-8"), capture_output=True,
                         check=True, timeout=300)
    status = dict(row.split() for row in out.stdout.decode().splitlines())
    return {name: status[str(i)] == "0" for i, name in enumerate(sorted(bodies))}


def _python_layer_armed(path, guard):
    """Whether python resolves the layer at `path` to anything but off or corrupt-free."""
    cloud = guard == "cloudGuard"
    if crew_config.layer_state(path, cloud=cloud, environments=cloud) == "corrupt":
        return True
    with open(path, encoding="utf-8") as handle:
        layer = json.load(handle)
    return crew_guards.layer_guard_state(layer, guard)["value"] not in (None, "off")


@needs_bash
@pytest.mark.parametrize("guard", ["cloudGuard", "envGuard"])
def test_bash_layer_check_never_says_unarmed_where_python_says_armed(tmp_path, guard):
    bodies = {}
    for table in (_ARMED_CASES, _ALLOWED_CASES, _CLOUD_ONLY_ARMED_CASES):
        for name, text in table.items():
            bodies[name] = _fallback_case(text, guard, f"{guard[:3]}\\u{ord(guard[3]):04x}"
                                                       f"{guard[4:]}")
    bodies["override-block"] = json.dumps({"guards": {"overrides": {guard: "block"}}})
    bodies["override-off-profile-strict"] = json.dumps(
        {"guards": {"profile": "strict", "overrides": {guard: "off"}}})
    bodies["legacy-block"] = json.dumps({"guards": {guard: "block"}})
    bodies["legacy-report"] = json.dumps({"guards": {guard: "report"}})
    keys = f"profile {guard}"

    bash = _bash_layer_armed(tmp_path, bodies, keys)

    unsafe = []
    for name in sorted(bodies):
        path = tmp_path / "py" / f"{name}.json"
        _write_raw(path, bodies[name])
        try:
            python_armed = _python_layer_armed(str(path), guard)
        except ValueError:
            python_armed = True
        if python_armed and not bash[name]:
            unsafe.append(name)
    assert unsafe == []


@needs_bash
@pytest.mark.parametrize("script,key,escaped", _FALLBACKS)
def test_fallback_allows_when_no_config_file_exists(tmp_path, script, key, escaped):
    main, _wt = _lane(tmp_path, None)

    proc = _run_fallback(tmp_path, main, script)

    assert proc.returncode == 0, proc.stderr


@needs_bash
@pytest.mark.parametrize("script,key,escaped", _FALLBACKS)
@pytest.mark.parametrize("name", ["profile-strict", "guards-null", "guards-42",
                                  "escaped-profile-key", "value-split-over-lines"])
def test_fallback_reads_the_machine_layer_the_same_way(tmp_path, script, key, escaped, name):
    main, _wt = _lane(tmp_path, {"guards": {"profile": "off"}})
    _write_raw(tmp_path / "home" / ".claude" / "crew" / "config.json",
               _fallback_case(_ARMED_CASES[name], key, escaped))

    proc = _run_fallback(tmp_path, main, script)

    assert proc.returncode == 2, (name, proc.stderr)


@needs_bash
@pytest.mark.parametrize("script,key,escaped", _FALLBACKS)
def test_fallback_is_armed_by_a_second_layer_after_an_off_first(tmp_path, script, key, escaped):
    main, _wt = _lane(tmp_path, {"guards": {"profile": "off"}})
    _write_raw(tmp_path / "home" / ".claude" / "crew" / "config.json",
               '{"guards":{"overrides":{"' + key + '":"block"}}}')

    proc = _run_fallback(tmp_path, main, script)

    assert proc.returncode == 2, proc.stderr


@needs_bash
@pytest.mark.skipif((hasattr(os, "geteuid") and os.geteuid() == 0) or os.name == "nt",
                    reason="root reads a mode-000 file, and Windows has no mode bits; "
                           "run as a normal user on POSIX")
@pytest.mark.parametrize("script,key,escaped", _FALLBACKS)
def test_fallback_is_armed_when_the_config_file_cannot_be_read(tmp_path, script, key, escaped):
    main, _wt = _lane(tmp_path, {"guards": {"profile": "off"}})
    cfg = main / ".crew" / "config.json"
    cfg.chmod(0)
    try:
        proc = _run_fallback(tmp_path, main, script)
    finally:
        cfg.chmod(0o644)

    assert proc.returncode == 2, proc.stderr


@needs_bash
@pytest.mark.parametrize("script,key,escaped", _FALLBACKS)
def test_fallback_is_armed_when_the_config_is_a_directory(tmp_path, script, key, escaped):
    main, _wt = _lane(tmp_path, None)
    (main / ".crew" / "config.json").mkdir(parents=True)

    proc = _run_fallback(tmp_path, main, script)

    assert proc.returncode == 2, proc.stderr


@needs_bash
@pytest.mark.parametrize("script,key,escaped", _FALLBACKS)
def test_fallback_is_armed_when_the_config_parent_is_a_file(tmp_path, script, key, escaped):
    main, _wt = _lane(tmp_path, None)
    shutil.rmtree(main / ".crew")
    (main / ".crew").write_text("not a directory", encoding="utf-8")

    proc = _run_fallback(tmp_path, main, script)

    assert proc.returncode == 2, proc.stderr
