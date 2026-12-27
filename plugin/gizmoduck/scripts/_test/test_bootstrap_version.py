"""Tests for bootstrap.sh's resolve_latest_tag and already_installed (C-0008).

Some networks - the Claude Code cloud sandbox among them - answer
api.github.com with a 403 while git and the versioned
releases/download/<tag>/ assets still work. resolve_latest_tag tries the API
first, falls back to `git ls-remote --tags`, keeps only plain X.Y.Z tags, and
names the tool when both fail.

bootstrap.sh is SOURCED (it returns before installing anything when sourced),
and `curl`, `git` and `sudo` are stubs placed first on PATH, so nothing here
touches the network or the machine. Every stub logs its argv, which is how
the tests prove a fallback was (or was not) taken.

Every case runs twice (CLDDEV-359): on data/bootstrap_frozen.{sh,ps1}, the scripts as they were
when they held all of this, and on today's bootstrap.py through data/bridge.{sh,ps1}, which
define functions of the same names. The input and the expected result are the same for both.

`sudo` really runs what it is given (except apt-get, which it only logs), and
GIZMODUCK_BIN_DIR / GIZMODUCK_OPT_DIR (honoured only with
GIZMODUCK_BOOTSTRAP_TEST=1, which _run sets) point the install at tmp_path, so the
real download -> verify -> unpack -> install steps run against fixtures. The
`curl` stub serves `-o` downloads from a per-test assets directory.
"""
import ast
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

_PLUGIN = Path(__file__).resolve().parents[2]
_DATA = Path(__file__).resolve().parent / "data"
_FROZEN = _DATA / "bootstrap_frozen.sh"
_PORT = _PLUGIN / "bootstrap.py"
_BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(_BASH is None, reason="bash not available")

_STUB = """#!/usr/bin/env bash
echo "{name} $*" >> "$STUB_LOG"
{body}
"""

_CURL_BODY = """
out=""; url=""; prev=""
for a in "$@"; do
  [[ "$prev" == -o ]] && out="$a"
  [[ "$a" == http* ]] && url="$a"
  prev="$a"
done
if [[ -n "$out" ]]; then
  f="$STUB_ASSETS/${url##*/}"
  if [[ -f "$f" ]]; then cp "$f" "$out"; exit 0; fi
  echo "curl: (22) The requested URL returned error: 404" >&2; exit 22
fi
if [[ "${STUB_CURL_MODE:-fail}" == ok && "$url" == https://api.github.com/* ]]; then
  printf '{\\n  "url": "x",\\n  "tag_name": "v9.9.9",\\n  "name": "v9.9.9"\\n}\\n'
  exit 0
fi
echo "curl: (22) The requested URL returned error: 403" >&2; exit 22
"""

_GIT_BODY = """
[[ -n "${GIT_HTTP_LOW_SPEED_LIMIT:-}" ]] && \\
  echo "git-env ${GIT_HTTP_LOW_SPEED_LIMIT} ${GIT_HTTP_LOW_SPEED_TIME:-}" >> "$STUB_LOG"
if [[ "$1" == -c ]]; then shift 2; fi
if [[ "${STUB_GIT_MODE:-fail}" == ok && "$1" == ls-remote ]]; then
  cat "$STUB_GIT_TAGS"
elif [[ "${STUB_GIT_MODE:-fail}" == ok && "$1" == clone ]]; then
  dest="${@: -1}"
  mkdir -p "$dest/http/cves" && echo "id: stub" > "$dest/http/cves/stub.yaml"
else
  echo "fatal: unable to access: The requested URL returned error: 403" >&2
  exit 128
fi
"""

_SUDO_BODY = """
if [[ "$1" == apt-get || ( "$1" == env && " $* " == *" apt-get "* ) ]]; then
  [[ " $* " == *" install "* && -n "${STUB_APT_FAIL_INSTALL:-}" ]] && exit 100
  exit 0
fi
# Safety net: this stub really runs what it is given, so a bootstrap.sh that
# stopped honouring the test directories would install into the machine's
# own. Refuse any real install location instead - spelled directly, reached
# through `..` or a symlink (realpath -m), as an --opt=VALUE, VAR=VALUE or -tDIR, or
# inside an `sh -c` string.
is_system() {
  case "$1" in
    /usr/local/bin*|/opt|/opt/*|/var/lib/apt*) return 0 ;;
  esac
  return 1
}
# Only a path-like argument (one holding a `/`) is canonicalised, against
# this stub's own cwd: a bare word - a flag, a package name - resolved there
# would read as a system path whenever the cwd is under /opt, as a CI
# runner's checkout is.
refuse_if_system() {
  local a="$1" c
  [[ -n "$a" ]] || return 0
  case "$a" in
    *=*) refuse_if_system "${a#*=}" ;;
    -t?*) refuse_if_system "${a#-t}" ;;
  esac
  [[ "$a" == -* || "$a" != */* ]] && return 0
  c=$(realpath -m -- "$a" 2>/dev/null) || c="$a"
  if is_system "$a" || is_system "$c"; then
    echo "sudo-stub: refusing real path $a" >&2; exit 97
  fi
  return 0
}
prev=""
for a in "${@:2}"; do   # the arguments after the command
  refuse_if_system "$a"
  if [[ "$prev" == -c ]]; then
    read -ra words <<<"$(tr ";|&<>()'\\"" ' ' <<<"$a")"
    for w in "${words[@]}"; do refuse_if_system "$w"; done
  fi
  prev="$a"
done
exec "$@"
"""


_TIMEOUT_BODY = 'shift\nexec "$@"\n'


def _sha(i: int) -> str:
    return f"{i:040x}"


@pytest.fixture(params=["frozen", "port"])
def impl(request):
    """The file a case loads its functions from, without its extension."""
    if request.param == "port" and sys.platform == "win32":
        # The stubs are shell scripts. A Windows python cannot start those, so it would pass
        # them over and run this machine's real curl, git, pip or sudo.
        pytest.skip("the stubs cannot stand in for real programs under a Windows python")
    return str(_DATA / ("bootstrap_frozen" if request.param == "frozen" else "bridge"))


def _bridge_env(stubs):
    return {"BRIDGE_PYTHON": sys.executable, "BRIDGE_PY": str(_DATA / "bridge.py"),
            "BRIDGE_STATE": str(stubs["tmp"] / "bridge-state")}


@pytest.fixture
def stubs(tmp_path, impl):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (("curl", _CURL_BODY), ("git", _GIT_BODY), ("sudo", _SUDO_BODY),
                       ("timeout", _TIMEOUT_BODY)):
        p = bindir / name
        p.write_text(_STUB.format(name=name, body=body), newline="\n")
        p.chmod(0o755)
    log = tmp_path / "calls.log"
    log.write_text("")
    tags = tmp_path / "tags.txt"
    for d in ("assets", "inst-bin", "inst-opt", "apt-lists"):
        (tmp_path / d).mkdir()
    (tmp_path / "apt-lists" / "x_Packages").write_text("")
    return {"impl": impl, "bin": bindir, "log": log, "tags": tags, "tmp": tmp_path,
            "assets": tmp_path / "assets", "inst_bin": tmp_path / "inst-bin",
            "inst_opt": tmp_path / "inst-opt", "apt_lists": tmp_path / "apt-lists"}


_GUARDED_DIRS = ("/usr/local/bin", "/opt")


def _top_level_snapshot(d):
    """Names, sizes and mtimes of d's direct entries (lstat, no recursion), or
    None when d does not exist. Cheap enough to take around every test."""
    try:
        names = os.listdir(d)
    except FileNotFoundError:
        return None
    snap = {}
    for n in names:
        try:
            st = os.lstat(os.path.join(d, n))
            snap[n] = (st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            snap[n] = None
    try:
        snap["."] = os.lstat(d).st_mtime_ns
    except FileNotFoundError:
        pass
    return snap


@pytest.fixture(autouse=True)
def _system_dirs_tripwire():
    """Fail any test after which /usr/local/bin or /opt changed at the top
    level. The sudo stub really runs what it is given; this suite once
    overwrote real /usr/local/bin binaries."""
    before = {d: _top_level_snapshot(d) for d in _GUARDED_DIRS}
    yield
    for d in _GUARDED_DIRS:
        after = _top_level_snapshot(d)
        if after != before[d]:
            b, a = before[d] or {}, after or {}
            changed = sorted(k for k in set(b) | set(a) if b.get(k) != a.get(k))
            pytest.fail(f"this test changed the real {d}: {changed}")


def _run(stubs, script, curl="fail", git="fail", tags=(), extra_env=None):
    stubs["tags"].write_text(
        "".join(f"{_sha(i)}\trefs/tags/{t}\n" for i, t in enumerate(tags, 1)))
    env = {
        "PATH": f"{stubs['bin']}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(stubs["tmp"]),
        "STUB_LOG": str(stubs["log"]),
        "STUB_GIT_TAGS": str(stubs["tags"]),
        "STUB_CURL_MODE": curl,
        "STUB_GIT_MODE": git,
        "STUB_ASSETS": str(stubs["assets"]),
        "GIZMODUCK_BIN_DIR": str(stubs["inst_bin"]),
        "GIZMODUCK_OPT_DIR": str(stubs["inst_opt"]),
        "GIZMODUCK_APT_LISTS_DIR": str(stubs["apt_lists"]),
        # C-0015.3: the three directory overrides above are honoured only
        # with this flag, so an inherited one cannot redirect a real run.
        "GIZMODUCK_BOOTSTRAP_TEST": "1",
        **_bridge_env(stubs),
    }
    env.update(extra_env or {})
    proc = subprocess.run(
        [_BASH, "-c", f'source "$0"; {script}', stubs["impl"] + ".sh"],
        capture_output=True, text=True, env=env, timeout=30, check=False,
        cwd=str(stubs["tmp"]))
    return proc, stubs["log"].read_text()


def test_sourcing_installs_nothing(stubs):
    proc, log = _run(stubs, "true", curl="ok", git="ok")
    assert proc.returncode == 0, proc.stderr
    assert log == "", f"sourcing bootstrap.sh ran commands: {log!r}"
    assert ">> installing" not in proc.stdout


def test_api_ok_uses_api_and_never_asks_git(stubs):
    proc, log = _run(stubs, "resolve_latest_tag acme/tool tool",
                     curl="ok", git="ok", tags=["v1.0.0"])
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "v9.9.9"
    assert "https://api.github.com/repos/acme/tool/releases/latest" in log
    assert "--connect-timeout 20 --max-time 60" in log
    assert "git " not in log


def test_api_fails_then_highest_git_tag_is_used(stubs):
    tags = ["v1.2.0", "v1.10.0", "v1.9.3", "v1.10.0^{}", "v.1.0.0", "w2026-09-30", "svn_2.4"]
    proc, log = _run(stubs, "resolve_latest_tag acme/tool tool", tags=tags, git="ok")
    assert proc.returncode == 0, proc.stderr
    # 1.10.0 > 1.9.3 only under version order, not plain string order.
    assert proc.stdout.strip() == "v1.10.0"
    assert "git ls-remote --tags --refs https://github.com/acme/tool.git" in log
    assert "GitHub API lookup failed" in proc.stderr


def test_unprefixed_and_prefixed_tags_compare_by_number(stubs):
    proc, _ = _run(stubs, "resolve_latest_tag acme/tool tool",
                   tags=["9.0.0", "v10.0.0", "2.0.0"], git="ok")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "v10.0.0"


@pytest.mark.parametrize("pre", ["v3.0.0-rc1", "v3.0.0-beta.2", "v3.0.0-alpha",
                                 "v3.0.0rc1", "v3.0.0-pre", "3.0.0.dev1"])
def test_prerelease_tags_are_skipped(stubs, pre):
    proc, _ = _run(stubs, "resolve_latest_tag acme/tool tool",
                   tags=["v2.5.1", pre, "v2.4.0"], git="ok")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "v2.5.1"


def test_only_prerelease_tags_is_a_failure_not_a_prerelease(stubs):
    proc, _ = _run(stubs, "resolve_latest_tag acme/tool tool",
                   tags=["v3.0.0-rc1", "v3.0.0-beta"], git="ok")
    assert proc.returncode == 1
    assert proc.stdout.strip() == ""


def test_both_fail_gives_clear_error_naming_the_tool(stubs):
    proc, log = _run(stubs, "resolve_latest_tag acme/tool 'Widget Scanner'")
    assert proc.returncode == 1
    assert proc.stdout.strip() == ""
    assert "Widget Scanner: could not determine the latest version" in proc.stderr
    assert "api.github.com/repos/acme/tool/releases/latest" in proc.stderr
    assert "git ls-remote --tags https://github.com/acme/tool.git" in proc.stderr
    assert "curl " in log and "git ls-remote" in log


def test_both_fail_stays_isolated_in_try_install_and_downloads_nothing(stubs):
    script = ('try_install "nuclei" install_nuclei; '
              'echo "FAILED=${FAILED[*]}"; echo "after=still-running"')
    # FORCE: the skip-if-present branch must not hide this on a machine that
    # already has nuclei.
    proc, log = _run(stubs, script, extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    assert proc.returncode == 0, proc.stderr
    assert "FAILED=nuclei" in proc.stdout
    assert "after=still-running" in proc.stdout
    assert "nuclei: could not determine the latest version" in proc.stderr
    assert "!! nuclei: install failed - continuing with the rest" in proc.stderr
    assert "sudo " not in log, f"a download/install ran with no version: {log!r}"


def test_git_fallback_version_reaches_the_download_url(stubs):
    # sudo is a no-op stub, so the download command is logged, never run; all
    # that matters is which tag the asset URL was built from.
    script = 'try_install "nuclei" install_nuclei'
    _, log = _run(stubs, script, git="ok", tags=["v3.11.1", "v3.12.0-rc1", "v3.9.0"],
                     extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    assert "releases/download/v3.11.1/nuclei_3.11.1_linux_" in log, log


def test_already_installed_skips(stubs):
    fake = stubs["bin"] / "nuclei"
    fake.write_text("#!/usr/bin/env bash\necho nuclei-fake\n", newline="\n")
    fake.chmod(0o755)
    proc, log = _run(stubs, "install_nuclei")
    assert proc.returncode == 0, proc.stderr
    assert "nuclei: already installed" in proc.stdout
    assert log == "", f"a present tool was reinstalled: {log!r}"


def test_force_reinstalls_a_present_tool(stubs):
    fake = stubs["bin"] / "nuclei"
    fake.write_text("#!/usr/bin/env bash\necho nuclei-fake\n", newline="\n")
    fake.chmod(0o755)
    proc, log = _run(stubs, "install_nuclei", curl="ok",
                     extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    assert "already installed" not in proc.stdout
    assert "releases/download/v9.9.9/" in log


def test_trivy_falls_back_to_the_release_asset_when_its_install_script_fails(stubs):
    # The official install.sh (fetched with curl) fails, as it does where
    # github.com/<repo>/releases/<tag> is refused; the asset fallback must
    # then resolve the tag via git and fetch the versioned tarball plus its
    # checksums file. The tarball is served from STUB_ASSETS so the step gets
    # as far as the checksums download: try_install's set -e (L-0685) stops a
    # step at its first failed command, which a 404 on the tarball now is.
    asset_name = {"x86_64": "64bit", "amd64": "64bit", "aarch64": "ARM64",
                  "arm64": "ARM64"}.get(platform.machine().lower())
    if asset_name:
        (stubs["assets"] / f"trivy_0.75.0_Linux-{asset_name}.tar.gz").write_bytes(b"stub")
    proc, log = _run(stubs, 'try_install "trivy" install_trivy', git="ok",
                     tags=["v0.75.0", "v0.76.0-rc1", "v0.9.0"],
                     extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    assert "official install script failed" in proc.stderr
    assert "git ls-remote --tags --refs https://github.com/aquasecurity/trivy.git" in log
    asset = {"x86_64": "64bit", "amd64": "64bit", "aarch64": "ARM64", "arm64": "ARM64"}
    arch = asset.get(platform.machine().lower())
    if arch is None:
        pytest.skip(f"no trivy asset name known for {platform.machine()}")
    # The exact upstream asset name: Linux-64bit / Linux-ARM64, not amd64.
    assert f"releases/download/v0.75.0/trivy_0.75.0_Linux-{arch}.tar.gz" in log, log
    assert "releases/download/v0.75.0/trivy_0.75.0_checksums.txt" in log, log


def _fake_nuclei(stubs, writes_templates):
    body = 'echo "nuclei $*" >> "$STUB_LOG"\n'
    if writes_templates:
        body += 'mkdir -p "$HOME/nuclei-templates/dns" && echo "id: x" > "$HOME/nuclei-templates/dns/x.yaml"\n'
    p = stubs["bin"] / "nuclei"
    p.write_text("#!/usr/bin/env bash\n" + body + "exit 0\n", newline="\n")
    p.chmod(0o755)


def test_templates_from_nuclei_itself_need_no_git(stubs):
    _fake_nuclei(stubs, writes_templates=True)
    proc, log = _run(stubs, "update_nuclei_templates; echo rc=$?", git="ok", tags=["v10.4.9"])
    assert "rc=0" in proc.stdout, proc.stderr
    assert "nuclei -update-templates" in log
    assert "git " not in log


def test_update_that_exits_0_with_no_templates_falls_back_to_git_clone(stubs):
    # Measured in the cloud sandbox: rc 0 and an empty ~/nuclei-templates.
    _fake_nuclei(stubs, writes_templates=False)
    proc, log = _run(stubs, "update_nuclei_templates; echo rc=$?", git="ok",
                     tags=["v10.4.9", "v10.5.0-rc1", "v9.9.9"])
    assert "rc=0" in proc.stdout, proc.stderr
    assert "no templates in" in proc.stderr and "trying git clone" in proc.stderr
    assert "clone -q --depth 1 --branch v10.4.9 https://github.com/projectdiscovery/nuclei-templates.git" in log, log
    assert (stubs["tmp"] / "nuclei-templates" / "http" / "cves" / "stub.yaml").is_file()


def test_no_templates_anywhere_is_still_a_hard_failure(stubs):
    _fake_nuclei(stubs, writes_templates=False)
    proc, _ = _run(stubs, "update_nuclei_templates; echo reached-after")
    assert proc.returncode == 1
    assert "reached-after" not in proc.stdout
    assert "template download failed" in proc.stderr


# --- bootstrap.ps1's twin, Resolve-LatestTag -------------------------------
#
# Driven under pwsh with the script's function definitions loaded from its
# AST (nothing at top level runs), Invoke-RestMethod shadowed by a function
# and `git` a bash stub on PATH - so POSIX hosts only.

_PS1 = _DATA / "bootstrap_frozen.ps1"
_PWSH = shutil.which("pwsh") or next(
    (p for p in ("/opt/microsoft/powershell/7/pwsh", "/usr/bin/pwsh") if os.path.isfile(p)), None)

_PS_DRIVER = r"""
$ErrorActionPreference = "Stop"
$t = $null; $e = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:PS1_PATH, [ref]$t, [ref]$e)
if ($e.Count) { throw "parse errors in bootstrap.ps1: $($e.Count)" }
$ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true) |
  ForEach-Object { . ([scriptblock]::Create($_.Extent.Text)) }
function Invoke-RestMethod {
  Add-Content -Path $env:STUB_LOG -Value "irm $($args[0])"
  if ($env:STUB_CURL_MODE -eq "ok") { return [pscustomobject]@{ tag_name = "v9.9.9" } }
  throw "Response status code does not indicate success: 403 (Forbidden)."
}
if ($env:PS_BODY) {
  try { Invoke-Expression $env:PS_BODY } catch { Write-Output "ERR=$($_.Exception.Message)" }
  return
}
try {
  $v = Resolve-LatestTag -Repo "acme/tool" -Tool "Widget Scanner"
  Write-Output "TAG=$v"
} catch {
  Write-Output "ERR=$($_.Exception.Message)"
}
"""

ps_only = pytest.mark.skipif(_PWSH is None or os.name == "nt",
                             reason="needs pwsh and a POSIX shell for the git stub")


def _pwsh_cache_dir(tmp):
    """A fresh, empty startup-profile cache for one pwsh spawn (L-0557).

    pwsh reads and rewrites `$XDG_CACHE_HOME/powershell/StartupProfileData-*`,
    and concurrent pwsh sharing one copy can crash at start-up, so every spawn
    here gets a new mkdtemp dir. It is made INSIDE the ambient cache root when
    that is not the user's own ~/.cache: in CI this suite runs in the same
    pytest process as plugin/crew/tests, whose conftest points the variable at
    a session dir and audits that every pwsh cache sits under it. Otherwise
    (no ambient value, or the user default) it goes under the test's tmp."""
    ambient = os.environ.get("XDG_CACHE_HOME") or ""
    user_default = os.path.join(os.path.expanduser("~"), ".cache")
    usable = (ambient and os.path.isdir(ambient)
              and os.path.realpath(ambient) != os.path.realpath(user_default))
    return tempfile.mkdtemp(prefix="gizmoduck-pwsh-", dir=ambient if usable else str(tmp))


def _run_ps(stubs, curl="fail", git="fail", tags=(), body=""):
    stubs["tags"].write_text(
        "".join(f"{_sha(i)}\trefs/tags/{t}\n" for i, t in enumerate(tags, 1)))
    driver = stubs["tmp"] / "driver.ps1"
    driver.write_text(_PS_DRIVER)
    cache = _pwsh_cache_dir(stubs["tmp"])
    env = {
        "PATH": f"{stubs['bin']}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(stubs["tmp"]),
        "PS1_PATH": stubs["impl"] + ".ps1",
        **_bridge_env(stubs),
        "STUB_LOG": str(stubs["log"]),
        "STUB_GIT_TAGS": str(stubs["tags"]),
        "STUB_CURL_MODE": curl,
        "STUB_GIT_MODE": git,
        "XDG_CACHE_HOME": cache,
        "PS_BODY": body,
    }
    try:
        proc = subprocess.run([_PWSH, "-NoProfile", "-NonInteractive", "-File", str(driver)],
                              capture_output=True, text=True, env=env, timeout=120, check=False)
    finally:
        shutil.rmtree(cache, ignore_errors=True)
    return proc, stubs["log"].read_text()


@ps_only
def test_ps1_api_ok_uses_api_and_never_asks_git(stubs):
    proc, log = _run_ps(stubs, curl="ok", git="ok", tags=["v1.0.0"])
    assert "TAG=v9.9.9" in proc.stdout, proc.stdout + proc.stderr
    assert "irm https://api.github.com/repos/acme/tool/releases/latest" in log
    assert "git " not in log


@ps_only
def test_ps1_api_fails_then_highest_stable_git_tag(stubs):
    tags = ["v1.2.0", "v1.10.0", "v1.11.0-rc1", "v1.9.3", "v.1.0.0", "w2026-09-30", "9.0.0-beta"]
    proc, log = _run_ps(stubs, git="ok", tags=tags)
    assert "TAG=v1.10.0" in proc.stdout, proc.stdout + proc.stderr
    assert "git ls-remote --tags --refs https://github.com/acme/tool.git" in log


@ps_only
def test_ps1_both_fail_throws_naming_the_tool(stubs):
    proc, _ = _run_ps(stubs)
    assert "ERR=Widget Scanner: could not determine the latest version" in proc.stdout, \
        proc.stdout + proc.stderr
    assert "TAG=" not in proc.stdout


# --- apt-get options (a /tmp at 755 breaks apt's `_apt` sandbox user) -------

_APT_OPTS = ("env DEBIAN_FRONTEND=noninteractive apt-get -o APT::Sandbox::User=root "
             "-o DPkg::Lock::Timeout=600")


def test_apt_installs_run_the_sandbox_as_root_with_a_lock_timeout_then_clean(stubs):
    proc, log = _run(stubs, "install_nmap; install_nikto",
                     extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    assert proc.returncode == 0, proc.stderr
    assert f"sudo {_APT_OPTS} install -y nmap\n" in log, log
    assert f"sudo {_APT_OPTS} install -y nikto\n" in log, log
    assert log.count(f"sudo {_APT_OPTS} clean\n") == 2, log


def test_a_failed_apt_install_is_not_masked_by_clean_even_with_set_e_off(stubs):
    # `|| apt_install` runs it with set -e suspended (install_depcheck's JRE).
    failing = stubs["bin"] / "sudo"
    failing.write_text('#!/usr/bin/env bash\necho "sudo $*" >> "$STUB_LOG"\n'
                       '[[ " $* " == *" install "* ]] && exit 100\nexit 0\n', newline="\n")
    failing.chmod(0o755)
    proc, log = _run(stubs, "false || apt_install default-jre; echo rc=$?")
    assert "rc=100" in proc.stdout, proc.stdout + proc.stderr
    assert "clean" not in log


def test_the_port_names_apt_get_only_in_the_helper():
    text = _PORT.read_text(encoding="utf-8")
    named = [node.name for node in ast.walk(ast.parse(text)) if isinstance(node, ast.FunctionDef)
             for part in ast.walk(node)
             if isinstance(part, ast.Constant) and part.value == "apt-get"]
    # install_prereqs only asks whether there is one.
    assert sorted(named) == ["apt_get", "install_prereqs"], named


def test_every_apt_get_call_goes_through_the_helper():
    calls = [ln for ln in _FROZEN.read_text().splitlines()
             if "apt-get " in ln and not ln.lstrip().startswith("#")
             and "command -v apt-get" not in ln and "echo" not in ln]
    assert calls == [f"  as_root {_APT_OPTS} \"$@\""], calls



# --- review round 1 (C-0008): templates never lose files ---------------------

def _fake_nuclei_rc(stubs, rc):
    p = stubs["bin"] / "nuclei"
    p.write_text('#!/usr/bin/env bash\necho "nuclei $*" >> "$STUB_LOG"\n'
                 f'exit {rc}\n', newline="\n")
    p.chmod(0o755)


def _tree(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_failed_update_over_existing_templates_keeps_every_file(stubs):
    # Must-block: the clone fallback once ran on any non-zero exit and
    # replaced the directory, deleting a user's own templates.
    tdir = stubs["tmp"] / "nuclei-templates"
    (tdir / "custom").mkdir(parents=True)
    (tdir / "custom" / "mine.yaml").write_text("id: mine\n")
    (tdir / "notes.txt").write_text("keep me\n")
    before = _tree(tdir)
    _fake_nuclei_rc(stubs, 1)
    proc, log = _run(stubs, "update_nuclei_templates; echo rc=$?", git="ok", tags=["v10.4.9"])
    assert "rc=0" in proc.stdout, proc.stderr
    assert "keeping the existing templates" in proc.stderr
    assert _tree(tdir) == before
    assert "clone" not in log
    assert not list(stubs["tmp"].glob("nuclei-templates.gizmoduck-clone*"))


def test_files_but_no_templates_are_never_replaced(stubs):
    # Must-block: a directory with files but no *.yaml is refused, not wiped.
    tdir = stubs["tmp"] / "nuclei-templates"
    (tdir / "sub").mkdir(parents=True)
    (tdir / "sub" / "important.json").write_text("{}\n")
    _fake_nuclei_rc(stubs, 0)
    proc, _ = _run(stubs, "update_nuclei_templates; echo after", git="ok", tags=["v10.4.9"])
    assert proc.returncode == 1
    assert "holds files but no templates - not replacing it" in proc.stderr
    assert (tdir / "sub" / "important.json").read_text() == "{}\n"
    assert not list(tdir.rglob("*.yaml"))
    assert not list(stubs["tmp"].glob("nuclei-templates.gizmoduck-clone*"))


def test_empty_directories_are_replaced_by_the_clone(stubs):
    tdir = stubs["tmp"] / "nuclei-templates"
    (tdir / "github" / "empty").mkdir(parents=True)
    _fake_nuclei_rc(stubs, 0)
    proc, _ = _run(stubs, "update_nuclei_templates; echo rc=$?", git="ok", tags=["v10.4.9"])
    assert "rc=0" in proc.stdout, proc.stderr
    assert (tdir / "http" / "cves" / "stub.yaml").is_file()
    assert not list(stubs["tmp"].glob("nuclei-templates.gizmoduck-clone*"))


def test_missing_engine_is_a_hard_failure(stubs):
    # PATH without any directory holding a real nuclei.
    keep = [d for d in os.environ.get("PATH", "").split(os.pathsep)
            if d and not os.path.exists(os.path.join(d, "nuclei"))]
    proc, log = _run(stubs, "update_nuclei_templates; echo reached-after",
                     extra_env={"PATH": os.pathsep.join([str(stubs["bin"])] + keep)})
    assert proc.returncode == 1
    assert "reached-after" not in proc.stdout
    assert "nuclei engine is not installed" in proc.stderr
    assert "clone" not in log


def test_template_clone_runs_under_timeout_with_a_low_speed_limit(stubs):
    _fake_nuclei_rc(stubs, 0)
    _, log = _run(stubs, "update_nuclei_templates", git="ok", tags=["v10.4.9"])
    assert "timeout 900 git -c advice.detachedHead=false clone" in log, log
    assert "timeout 120 git ls-remote" in log, log
    assert "git-env 1000 30" in log, log


def test_ls_remote_still_runs_where_timeout_is_missing(stubs, tmp_path):
    # A PATH of only what resolve_latest_tag needs, and no `timeout`.
    lean = tmp_path / "lean"
    lean.mkdir()
    for tool in ("bash", "sed", "grep", "awk", "sort", "tail", "cut", "head", "cat"):
        real = shutil.which(tool)
        if real is None:
            pytest.skip(f"{tool} not found")
        (lean / tool).symlink_to(real)
    for tool in ("curl", "git"):
        (lean / tool).symlink_to(stubs["bin"] / tool)
    proc, log = _run(stubs, "resolve_latest_tag acme/tool tool", git="ok",
                     tags=["v1.2.3"], extra_env={"PATH": str(lean)})
    assert proc.stdout.strip() == "v1.2.3", proc.stderr
    assert "timeout 120" not in log
    assert "git-env 1000 30" in log


# --- review round 1: downloads are verified before anything is installed ----

posix_only = pytest.mark.skipif(os.name == "nt", reason="bootstrap.sh is Linux/WSL only")


def _need(*tools):
    missing = [t for t in tools if shutil.which(t) is None]
    if missing:
        pytest.skip(f"missing {missing}")


def _sha256(path):
    import hashlib  # pylint: disable=import-outside-toplevel
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _nuclei_assets(stubs, good=True, sums_line=True):
    import zipfile  # pylint: disable=import-outside-toplevel
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64",
            "arm64": "arm64"}.get(platform.machine().lower())
    if arch is None:
        pytest.skip(f"no nuclei asset name for {platform.machine()}")
    zpath = stubs["assets"] / f"nuclei_3.11.1_linux_{arch}.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        info = zipfile.ZipInfo("nuclei")
        info.external_attr = 0o755 << 16
        z.writestr(info, "#!/usr/bin/env bash\necho 'Nuclei Engine Version: v3.11.1' >&2\n")
    digest = _sha256(zpath) if good else "0" * 64
    if sums_line is not None:
        name = zpath.name if sums_line else zpath.name + ".sig"
        (stubs["assets"] / "nuclei_3.11.1_checksums.txt").write_text(f"{digest}  {name}\n")
    return zpath


@posix_only
def test_nuclei_installs_when_its_checksum_matches(stubs):
    _need("unzip", "sha256sum")
    _nuclei_assets(stubs)
    proc, _ = _run(stubs, 'try_install nuclei install_nuclei; echo "FAILED=${FAILED[*]}"',
                   git="ok", tags=["v3.11.1"], extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    assert "FAILED=\n" in proc.stdout, proc.stdout + proc.stderr
    assert "sha256 OK" in proc.stdout
    assert os.access(stubs["inst_bin"] / "nuclei", os.X_OK)
    assert not (stubs["inst_opt"] / "gizmoduck-nuclei-download").exists()


@posix_only
@pytest.mark.parametrize("case", ["mismatch", "no-line", "no-file"])
def test_nuclei_refuses_an_unverified_download(stubs, case):
    _need("unzip", "sha256sum")
    _nuclei_assets(stubs, good=(case != "mismatch"),
                   sums_line={"mismatch": True, "no-line": False, "no-file": None}[case])
    proc, _ = _run(stubs, 'try_install nuclei install_nuclei; echo "FAILED=${FAILED[*]}"',
                   git="ok", tags=["v3.11.1"], extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    assert "FAILED=nuclei" in proc.stdout, proc.stdout + proc.stderr
    assert not (stubs["inst_bin"] / "nuclei").exists()
    if case == "mismatch":
        assert "sha256 mismatch" in proc.stderr
    if case == "no-line":
        assert "no checksum line" in proc.stderr


def _trivy_assets(stubs, good=True):
    import io  # pylint: disable=import-outside-toplevel
    import tarfile  # pylint: disable=import-outside-toplevel
    arch = {"x86_64": "64bit", "amd64": "64bit", "aarch64": "ARM64",
            "arm64": "ARM64"}.get(platform.machine().lower())
    if arch is None:
        pytest.skip(f"no trivy asset name for {platform.machine()}")
    tpath = stubs["assets"] / f"trivy_0.75.0_Linux-{arch}.tar.gz"
    body = b"#!/usr/bin/env bash\necho 'Version: 0.75.0'\n"
    with tarfile.open(tpath, "w:gz") as t:
        info = tarfile.TarInfo("trivy")
        info.size, info.mode = len(body), 0o755
        t.addfile(info, io.BytesIO(body))
    digest = _sha256(tpath) if good else "f" * 64
    (stubs["assets"] / "trivy_0.75.0_checksums.txt").write_text(
        f"{'1' * 64}  {tpath.name}.sig\n{digest}  {tpath.name}\n")


@posix_only
def test_trivy_asset_installs_when_its_checksum_matches(stubs):
    _need("tar", "sha256sum")
    _trivy_assets(stubs)
    proc, _ = _run(stubs, 'try_install trivy install_trivy; echo "FAILED=${FAILED[*]}"',
                   git="ok", tags=["v0.75.0"], extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    assert "FAILED=\n" in proc.stdout, proc.stdout + proc.stderr
    assert "sha256 OK" in proc.stdout
    assert os.access(stubs["inst_bin"] / "trivy", os.X_OK)


@posix_only
def test_trivy_asset_with_a_bad_checksum_installs_nothing(stubs):
    # Must-fail: sha256 actually runs (the old no-op sudo stub hid it).
    _need("tar", "sha256sum")
    _trivy_assets(stubs, good=False)
    proc, _ = _run(stubs, 'try_install trivy install_trivy; echo "FAILED=${FAILED[*]}"',
                   git="ok", tags=["v0.75.0"], extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    assert "FAILED=trivy" in proc.stdout, proc.stdout + proc.stderr
    assert "sha256 mismatch" in proc.stderr
    assert not (stubs["inst_bin"] / "trivy").exists()


# --- review round 1: skip-if-present probes, apt lists ----------------------

def test_a_present_but_broken_tool_is_reinstalled(stubs):
    broken = stubs["bin"] / "nuclei"
    broken.write_text("", newline="\n")   # zero-byte: exec fails
    broken.chmod(0o755)
    proc, log = _run(stubs, "install_nuclei", git="ok", tags=["v3.11.1"])
    assert "is empty - reinstalling" in proc.stdout, proc.stdout + proc.stderr
    assert "releases/download/v3.11.1/" in log


def test_zap_without_its_jar_is_reinstalled_and_with_it_is_skipped(stubs):
    zdir = stubs["tmp"] / "ZAP_2.17.0"
    zdir.mkdir()
    (zdir / "zap.sh").write_text("#!/usr/bin/env bash\n", newline="\n")
    (zdir / "zap.sh").chmod(0o755)
    (stubs["bin"] / "zap.sh").symlink_to(zdir / "zap.sh")
    script = "already_installed 'OWASP ZAP' zap.sh probe_zap; echo rc=$?"
    proc, _ = _run(stubs, script)
    assert "rc=1" in proc.stdout and "fails its check" in proc.stdout
    (zdir / "zap-2.17.0.jar").write_text("")
    proc, _ = _run(stubs, script)
    assert "rc=0" in proc.stdout and "already installed" in proc.stdout


def test_empty_apt_lists_are_refreshed_before_an_install(stubs):
    (stubs["apt_lists"] / "x_Packages").unlink()
    _, log = _run(stubs, "install_nmap", extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    lines = [ln for ln in log.splitlines() if ln.startswith(f"sudo {_APT_OPTS.split(' -o', maxsplit=1)[0]}")]
    assert lines[0] == f"sudo {_APT_OPTS} update -y", lines
    assert lines[1] == f"sudo {_APT_OPTS} install -y nmap", lines


def test_present_apt_lists_skip_the_refresh(stubs):
    _, log = _run(stubs, "install_nmap", extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1"})
    assert " update -y" not in log


def test_a_present_tool_whose_version_check_fails_is_reinstalled(stubs):
    _fake_nuclei_rc(stubs, 1)
    proc, _ = _run(stubs, "already_installed nuclei nuclei probe_nuclei; echo rc=$?")
    assert "rc=1" in proc.stdout and "fails its check - reinstalling" in proc.stdout



# --- review round 1: bootstrap.ps1 twins (checksum, safe template clone) -----

@ps_only
@pytest.mark.parametrize("case,expect", [
    ("good", "OK-INSTALLED"),
    ("mismatch", "ERR=nuclei_9.zip: sha256 mismatch"),
    ("sig-only", "ERR=nuclei_9.zip: no checksum line"),
])
def test_ps1_assert_sha256(stubs, case, expect):
    z = stubs["tmp"] / "nuclei_9.zip"
    z.write_bytes(b"payload")
    digest = _sha256(z) if case != "mismatch" else "0" * 64
    name = z.name + (".sig" if case == "sig-only" else "")
    sums = stubs["tmp"] / "sums.txt"
    sums.write_text(f"{digest}  {name}\n")
    body = f"Assert-Sha256 -File '{z}' -SumsFile '{sums}'; Write-Output OK-INSTALLED"
    proc, _ = _run_ps(stubs, body=body)
    assert expect in proc.stdout, proc.stdout + proc.stderr
    if case != "good":
        assert "OK-INSTALLED" not in proc.stdout


@ps_only
def test_ps1_template_clone_never_replaces_a_dir_with_files(stubs):
    tdir = stubs["tmp"] / "nuclei-templates"
    (tdir / "sub").mkdir(parents=True)
    (tdir / "sub" / "keep.json").write_text("{}\n")
    proc, _ = _run_ps(stubs, git="ok", tags=["v10.4.9"],
                      body=f"Install-NucleiTemplatesClone -Dir '{tdir}'")
    assert "holds files but no templates" in proc.stdout, proc.stdout + proc.stderr
    assert (tdir / "sub" / "keep.json").read_text() == "{}\n"
    assert not list(tdir.rglob("*.yaml"))
    assert not list(stubs["tmp"].glob("nuclei-templates.gizmoduck-clone*"))


@ps_only
def test_ps1_template_clone_replaces_only_empty_dirs(stubs):
    tdir = stubs["tmp"] / "nuclei-templates"
    (tdir / "github" / "empty").mkdir(parents=True)
    proc, log = _run_ps(stubs, git="ok", tags=["v10.4.9"],
                        body=f"Install-NucleiTemplatesClone -Dir '{tdir}'; Write-Output DONE")
    assert "DONE" in proc.stdout, proc.stdout + proc.stderr
    assert (tdir / "http" / "cves" / "stub.yaml").is_file()
    assert "git-env 1000 30" in log
    assert not list(stubs["tmp"].glob("nuclei-templates.gizmoduck-clone*"))


def test_a_failed_move_onto_a_dangling_symlink_leaks_no_temp_clone(stubs):
    tdir = stubs["tmp"] / "nuclei-templates"
    tdir.symlink_to(stubs["tmp"] / "gone")   # dangling: not -e, mv cannot replace it
    _fake_nuclei_rc(stubs, 0)
    proc, _ = _run(stubs, "update_nuclei_templates; echo after", git="ok", tags=["v10.4.9"])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert tdir.is_symlink()
    assert not list(stubs["tmp"].glob("nuclei-templates.gizmoduck-clone*"))


@posix_only
def test_the_sqlmap_wrapper_quotes_its_path(stubs):
    opt = stubs["tmp"] / "opt with space"
    opt.mkdir()
    script = 'install_sqlmap; cat "$GIZMODUCK_BIN_DIR/sqlmap"'
    proc, _ = _run(stubs, script, git="ok",
                   extra_env={"GIZMODUCK_BOOTSTRAP_FORCE": "1", "GIZMODUCK_OPT_DIR": str(opt)})
    assert f'exec python3 "{opt}/sqlmap/sqlmap.py" "$@"' in proc.stdout, proc.stdout + proc.stderr


# --- C-0015.2: nikto's skip-if-present must prove nikto runs ----------------
#
# Measured against sullo/nikto 2.6.1 (312645d8): `nikto --version` prints
# "Unknown option: version" plus the usage text and exits 0; `nikto -Version`
# prints "Nikto 2.6.1 (LW 2.5)" and exits 0. So an exit code proves nothing,
# and the probe has to read a version string out of `-Version`.

_NIKTO_UNKNOWN = "echo 'Unknown option: version'; echo; echo '   Options:'; exit 0"
_NIKTO_OK = ('if [[ "$1" == -Version ]]; then echo "Nikto 2.6.1 (LW 2.5)"; exit 0; fi\n'
             "echo 'Unknown option: version'; exit 0")
_NIKTO_VERSION_RC1 = "echo 'Nikto 2.6.1 (LW 2.5)'; exit 1"


def _fake_nikto(stubs, body):
    p = stubs["bin"] / "nikto"
    p.write_text("#!/usr/bin/env bash\n" + body + "\n", newline="\n")
    p.chmod(0o755)


def test_nikto_that_only_prints_unknown_option_is_reinstalled(stubs):
    # Must-block: exit 0 with no version string is not "installed".
    _fake_nikto(stubs, _NIKTO_UNKNOWN)
    proc, log = _run(stubs, "install_nikto; echo rc=$?")
    assert "fails its check - reinstalling" in proc.stdout, proc.stdout + proc.stderr
    assert "already installed" not in proc.stdout
    assert f"sudo {_APT_OPTS} install -y nikto" in log, log


def test_nikto_that_prints_a_version_but_exits_1_is_reinstalled(stubs):
    # Must-block: the version string alone is not enough, probe_nikto also
    # needs exit 0. Twin of the .ps1 `version-but-rc1` case below.
    _fake_nikto(stubs, _NIKTO_VERSION_RC1)
    proc, log = _run(stubs, "install_nikto; echo rc=$?")
    assert "fails its check - reinstalling" in proc.stdout, proc.stdout + proc.stderr
    assert "already installed" not in proc.stdout
    assert f"sudo {_APT_OPTS} install -y nikto" in log, log


def test_nikto_that_prints_its_version_is_skipped(stubs):
    # Must-allow.
    _fake_nikto(stubs, _NIKTO_OK)
    proc, log = _run(stubs, "install_nikto; echo rc=$?")
    assert "nikto: already installed" in proc.stdout, proc.stdout + proc.stderr
    assert "rc=0" in proc.stdout
    assert log == "", log


@ps_only
@pytest.mark.parametrize("body,expect", [
    (_NIKTO_UNKNOWN, "RUNS=False"),
    (_NIKTO_OK, "RUNS=True"),
    (_NIKTO_VERSION_RC1, "RUNS=False"),
], ids=["unknown-option-rc0", "version", "version-but-rc1"])
def test_ps1_nikto_check_reads_the_version_not_the_exit_code(stubs, body, expect):
    perl = stubs["tmp"] / "fakeperl"
    # The fake "perl" drops its first argument (nikto.pl) and acts as nikto.
    perl.write_text("#!/usr/bin/env bash\nshift\n" + body + "\n", newline="\n")
    perl.chmod(0o755)
    ps = f"Write-Output \"RUNS=$(Test-NiktoRuns -PerlExe '{perl}' -NiktoPl 'nikto.pl')\""
    proc, _ = _run_ps(stubs, body=ps)
    assert expect in proc.stdout, proc.stdout + proc.stderr


@ps_only
def test_ps1_fresh_strawberry_perl_is_on_path_for_the_nikto_probe(stubs):
    # Must-allow: no perl anywhere until winget installs Strawberry Perl. The
    # install puts it on PATH only for new terminals, so Install-Nikto must
    # prepend its bin dir itself or Test-NiktoRuns finds no perl.
    strawberry = stubs["tmp"] / "Strawberry" / "perl" / "bin"
    strawberry.mkdir(parents=True)
    sysbin = stubs["tmp"] / "sysbin"    # bash only, so no host perl is found
    sysbin.mkdir()
    (sysbin / "bash").symlink_to(_BASH)
    tools = stubs["tmp"] / "tools"
    fake_perl = "#!/usr/bin/env bash\nshift\n" + _NIKTO_OK
    (stubs["tmp"] / "fake-perl").write_text(fake_perl + "\n", newline="\n")
    # Programs, not PowerShell functions: the port runs in a process of its own.
    for name, body in (("git", "exit 0"), ("winget", f"""echo "winget $*" >> "$STUB_LOG"
for n in perl perl.exe; do
  '{shutil.which("cp")}' '{stubs["tmp"] / "fake-perl"}' '{strawberry}'/$n
  '{shutil.which("chmod")}' 755 '{strawberry}'/$n
done""")):
        (sysbin / name).write_text(f"#!{_BASH}\n{body}\n", newline="\n")
        (sysbin / name).chmod(0o755)
    ps = f"""
$env:PATH = '{sysbin}'
$ToolsDir = '{tools}'
if (Get-Command perl -ErrorAction SilentlyContinue) {{ throw 'a perl was on PATH before the install' }}
Install-Nikto -StrawberryBin '{strawberry}'
Write-Output "PATH0=$(($env:PATH -split [IO.Path]::PathSeparator)[0])"
"""
    proc, log = _run_ps(stubs, body=ps)
    out = proc.stdout + proc.stderr
    assert "winget install --id StrawberryPerl.StrawberryPerl" in log, out
    assert "ERR=" not in proc.stdout, out
    assert "nikto cloned to" in out, out
    assert f"PATH0={strawberry}\n" in proc.stdout, out


# --- C-0015.1: a link inside the templates dir is refused, never followed ----
#
# The clone fallback may delete only EMPTY directories that are really inside
# the templates dir. A symlink or junction there points somewhere else, so
# deleting it, or recursing through it (PS 5.1's Get-ChildItem -Recurse
# follows junctions), could remove the user's directories outside it. Both
# scripts must refuse and leave everything as it was.

def _linked_layout(stubs, case):
    """A templates dir holding (or being) a link to an `outside` tree."""
    tdir = stubs["tmp"] / "nuclei-templates"
    outside = stubs["tmp"] / "outside"
    (outside / "empty-sub").mkdir(parents=True)
    (stubs["tmp"] / "outside-file").write_text("mine\n")
    if case == "self":
        tdir.symlink_to(outside, target_is_directory=True)
        return tdir, tdir
    (tdir / "github" / "empty").mkdir(parents=True)
    link = tdir / "github" / "link"
    if case == "dir-link":
        link.symlink_to(outside, target_is_directory=True)
    elif case == "file-link":
        link.symlink_to(stubs["tmp"] / "outside-file")
    else:   # dangling
        link.symlink_to(stubs["tmp"] / "gone")
    return tdir, link


def _assert_untouched(stubs, link):
    assert link.is_symlink(), "the link was deleted"
    assert (stubs["tmp"] / "outside" / "empty-sub").is_dir(), "an outside dir was deleted"
    assert (stubs["tmp"] / "outside-file").read_text() == "mine\n"
    assert not list(stubs["tmp"].glob("nuclei-templates.gizmoduck-clone*"))


_LINK_CASES = ["dir-link", "file-link", "dangling", "self"]


@ps_only
@pytest.mark.parametrize("case", _LINK_CASES)
def test_ps1_template_clone_refuses_a_link(stubs, case):
    # Must-block.
    tdir, link = _linked_layout(stubs, case)
    proc, _ = _run_ps(stubs, git="ok", tags=["v10.4.9"],
                      body=f"Install-NucleiTemplatesClone -Dir '{tdir}'; Write-Output DONE")
    assert "symlink or junction" in proc.stdout, proc.stdout + proc.stderr
    assert "DONE" not in proc.stdout
    _assert_untouched(stubs, link)
    assert not list(stubs["tmp"].rglob("stub.yaml"))


@pytest.mark.parametrize("case", _LINK_CASES)
def test_template_clone_refuses_a_link(stubs, case):
    # bootstrap.sh's half: `find -depth -type d -empty -delete` never follows
    # a link, and the link left behind makes the directory non-empty.
    tdir, link = _linked_layout(stubs, case)
    _fake_nuclei_rc(stubs, 0)
    proc, _ = _run(stubs, "update_nuclei_templates; echo after", git="ok", tags=["v10.4.9"])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "after" not in proc.stdout
    _assert_untouched(stubs, link)
    assert not (tdir / "http").exists()


def test_the_port_looks_at_each_entry_before_it_goes_in():
    # The twin of the case below: os.walk and glob can go through a junction, so the function
    # that picks what may be deleted uses neither.
    text = _PORT.read_text(encoding="utf-8")
    bodies = {node.name: ast.get_source_segment(text, node)
              for cls in ast.parse(text).body if isinstance(cls, ast.ClassDef) and cls.name == "Windows"
              for node in cls.body if isinstance(node, ast.FunctionDef)}
    picks = bodies["empty_dirs_deepest_first"]
    assert "os.walk" not in picks and "glob" not in picks and "is_link(place)" in picks
    clone = bodies["clone_nuclei_templates"]
    assert "self.empty_dirs_deepest_first(folder)" in clone and "remove_tree(folder)" not in clone


def test_ps1_template_clone_never_recurses_through_a_link():
    # PS 5.1's Get-ChildItem -Recurse follows junctions, which no POSIX test
    # can reproduce; so the function must not use -Recurse at all.
    text = _PS1.read_text()
    start = text.index("function Install-NucleiTemplatesClone")
    body = text[start:text.index("\n}\n", start)]
    helper_start = text.index("function Get-EmptyDirsDeepestFirst")
    helper = text[helper_start:text.index("\n}\n", helper_start)]
    for name, src in (("Install-NucleiTemplatesClone", body), ("Get-EmptyDirsDeepestFirst", helper)):
        code = [ln.split("#", 1)[0] for ln in src.splitlines()]
        bad = [ln for ln in code if "-Recurse" in ln and ("Get-ChildItem" in ln or "gci" in ln)]
        assert not bad, f"{name} walks the user's directory with Get-ChildItem -Recurse: {bad}"


# --- C-0015.3: the directory overrides are test-only -------------------------
#
# bootstrap.sh runs `sudo rm -rf` / `sudo mv` under these directories, so an
# override inherited from a shell profile or a CI job must not move a real
# run. They are honoured only with GIZMODUCK_BOOTSTRAP_TEST=1.

_SHOW_DIRS = 'echo "BIN=$BIN_DIR"; echo "OPT=$OPT_DIR"; echo "APT=$APT_LISTS_DIR"'


@pytest.mark.parametrize("flag", ["", "0", "yes"])
def test_dir_overrides_are_ignored_without_the_test_flag(stubs, flag):
    # Must-block.
    proc, log = _run(stubs, _SHOW_DIRS, extra_env={"GIZMODUCK_BOOTSTRAP_TEST": flag})
    assert "BIN=/usr/local/bin\n" in proc.stdout, proc.stdout + proc.stderr
    assert "OPT=/opt\n" in proc.stdout
    assert "APT=/var/lib/apt/lists\n" in proc.stdout
    assert "GIZMODUCK_BIN_DIR" in proc.stderr and "ignored" in proc.stderr, proc.stderr
    assert log == ""


def test_dir_overrides_are_honoured_with_the_test_flag(stubs):
    # Must-allow (and every install test above relies on it).
    proc, _ = _run(stubs, _SHOW_DIRS)
    assert f"BIN={stubs['inst_bin']}\n" in proc.stdout, proc.stdout + proc.stderr
    assert f"OPT={stubs['inst_opt']}\n" in proc.stdout
    assert f"APT={stubs['apt_lists']}\n" in proc.stdout
    assert "ignored" not in proc.stderr


def test_no_override_and_no_flag_is_silent(stubs):
    env = {"GIZMODUCK_BOOTSTRAP_TEST": "", "GIZMODUCK_BIN_DIR": "",
           "GIZMODUCK_OPT_DIR": "", "GIZMODUCK_APT_LISTS_DIR": ""}
    proc, _ = _run(stubs, _SHOW_DIRS, extra_env=env)
    assert "BIN=/usr/local/bin\n" in proc.stdout
    assert proc.stderr == "", proc.stderr


def _sudo_stub_decision(stubs, *args, cwd=None):
    """Run the sudo stub with `true` as the command, so a broken guard still
    executes nothing that could write anywhere. Returns (rc, stderr)."""
    env = dict(os.environ, STUB_LOG=str(stubs["log"]))
    proc = subprocess.run([_BASH, str(stubs["bin"] / "sudo"), "true", *args],
                          capture_output=True, text=True, env=env, timeout=30,
                          check=False, cwd=str(cwd or stubs["tmp"]))
    return proc.returncode, proc.stderr


@pytest.mark.parametrize("args", [
    ("/opt/gizmoduck-should-not-exist",),
    ("/usr/local/bin/nuclei",),
    ("/var/lib/apt/lists/x",),
    ("{tmp}/../../../../../../../opt/x",),
    ("{tmp}/looks-like-opt/x",),               # parent is a symlink to /opt
    ("--target-directory=/usr/local/bin",),
    ("--target-directory={tmp}/looks-like-opt",),
    ("-t", "/opt"),
    ("-t/opt",),
    ("DEST=/opt/x",),
    ("sh", "-c", ": src /usr/local/bin/nuclei"),
    ("sh", "-c", ": src;/opt/x"),
    ("sh", "-c", ": '{tmp}/looks-like-opt/x'"),
], ids=["opt", "usr-local-bin", "apt-lists", "dotdot", "symlinked-parent",
        "target-directory", "target-directory-symlink", "dash-t", "dash-t-joined",
        "var-assign", "sh-c", "sh-c-semicolon", "sh-c-quoted-symlink"])
def test_the_sudo_stub_refuses_real_install_paths(stubs, args):
    # Must-block. The net under every install test: with the overrides
    # ignored, nothing may reach /usr/local/bin or /opt. The command is `true`,
    # so even a broken guard touches no real directory (and the tripwire
    # fixture would still catch one that did).
    (stubs["tmp"] / "looks-like-opt").symlink_to("/opt", target_is_directory=True)
    argv = [a.format(tmp=stubs["tmp"]) for a in args]
    rc, err = _sudo_stub_decision(stubs, *argv)
    assert rc == 97, (argv, err)
    assert "sudo-stub: refusing real path" in err, err


@pytest.mark.parametrize("args", [
    ("{tmp}/inst-opt/x",),
    ("--target-directory={tmp}/inst-bin",),
    ("-t", "{tmp}/inst-bin"),
    ("sh", "-c", ": src {tmp}/inst-opt/x"),
    ("https://github.com/acme/tool/releases/download/v1/t.tar.gz?a=b",),
], ids=["tmp", "target-directory", "dash-t", "sh-c", "url"])
def test_the_sudo_stub_allows_test_paths(stubs, args):
    # Must-allow: the stub must still run what the install tests give it.
    argv = [a.format(tmp=stubs["tmp"]) for a in args]
    rc, err = _sudo_stub_decision(stubs, *argv)
    assert rc == 0, (argv, err)
    assert err == "", err


def test_the_sudo_stub_judges_bare_words_by_path_not_by_cwd(stubs):
    # A CI runner checks out under /opt/actions-runner, so the stub's cwd can
    # resolve into /opt. Flags and bare words are not paths there (must-allow);
    # a relative path that lands in /opt still is (must-block). The cwd is a
    # symlink to /opt, entered read-only, and the command is `true`.
    opt_cwd = stubs["tmp"] / "looks-like-opt"
    opt_cwd.symlink_to("/opt", target_is_directory=True)
    rc, err = _sudo_stub_decision(stubs, "-rf", "rm", "nuclei", "install", cwd=opt_cwd)
    assert rc == 0, err
    rc, err = _sudo_stub_decision(stubs, "sub/x", cwd=opt_cwd)
    assert rc == 97, err
    assert "refusing real path sub/x" in err
