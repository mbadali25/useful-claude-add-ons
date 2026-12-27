"""bootstrap.sh's modes, privilege decision and exit status (L-0685).

Every case that starts or sources the script runs twice (CLDDEV-359): on data/bootstrap_frozen.sh,
the script as it was when all of it was bash, and on today's bootstrap.sh and the bootstrap.py it
starts. A case that calls one function sources data/bridge.sh in place of today's script; that
runs the method of the same name. The input and the expected result are the same for both.

Nothing here installs anything or reaches the network. Every run is
`--dry-run`, `--help`, a refusal, or the sourced `finish` summary. PATH is a
temp directory holding fakes (`id`, `sudo`, `curl`, `git`, `unzip`,
`python3`) plus links to the system's coreutils, and bash is called by
absolute path, so a removed fake is really missing and a stray write really
happens. `sudo`, `curl` and `git` append to a log;
a test that expects no action asserts the log is empty. HOME, GIZMODUCK_HOME
and XDG_DATA_HOME live under tmp_path.
"""
import ast
import os
import re
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scanners import base

_PLUGIN = Path(__file__).resolve().parents[2]
_DATA = Path(__file__).resolve().parent / "data"
_FROZEN = _DATA / "bootstrap_frozen.sh"
_PORT = _PLUGIN / "bootstrap.py"
_BASH = shutil.which("bash")
_SED = shutil.which("sed")
_COREUTILS = ("mkdir", "rm", "mv", "cp", "ln", "chmod", "cat", "touch", "dirname", "basename",
              "readlink", "mktemp", "sed", "grep", "head", "tail", "cut", "sort", "awk", "tr",
              "uname", "find", "tar", "sha256sum", "date", "env", "tee", "ls")

pytestmark = pytest.mark.skipif(_BASH is None, reason="bash not available")

_LOGGING = '#!{bash}\necho "{name} $*" >> "$FAKE_LOG"\n'
_TOKEN = "ghp_marker_never_print_me_0123456789"


@pytest.fixture(params=["frozen", "port"])
def impl(request):
    """Which scripts a case runs: (the one started, the one sourced)."""
    if request.param == "port" and sys.platform == "win32":
        # The stubs are shell scripts. A Windows python cannot start those, so it would pass
        # them over and run this machine's real curl, git, pip or sudo.
        pytest.skip("the stubs cannot stand in for real programs under a Windows python")
    if request.param == "frozen":
        return _FROZEN, _FROZEN
    return _PLUGIN / "bootstrap.sh", _DATA / "bridge.sh"


@pytest.fixture
def env(tmp_path, impl):
    """A fake PATH and a clean home; returns (env dict, fakes dir, log path)."""
    fakes = tmp_path / "fakes"
    fakes.mkdir()
    log = tmp_path / "fakes.log"
    log.write_text("")
    for name in ("sudo", "curl", "git", "unzip"):
        _fake(fakes, name, _LOGGING.format(bash=_BASH, name=name))
    # The port runs on python3, always with -I; any other use of it is still only logged.
    _fake(fakes, "python3", f'#!{_BASH}\n[[ "${{1:-}}" == -I ]] && exec "{sys.executable}" "$@"\n'
                            'echo "python3 $*" >> "$FAKE_LOG"\n')
    _fake(fakes, "id", f'#!{_BASH}\necho "${{FAKE_UID:-1000}}"\n')
    # The system's coreutils and text tools, so a stray write (a mkdir in
    # --dry-run, say) really happens and is caught; never curl, git, unzip,
    # python3, sudo or id, which are the fakes above.
    for tool in _COREUTILS:
        real = shutil.which(tool)
        if real:
            os.symlink(real, fakes / tool)
    home = tmp_path / "home"
    home.mkdir()
    e = {"PATH": str(fakes), "HOME": str(home), "FAKE_LOG": str(log), "FAKE_UID": "1000",
         "RUN_SCRIPT": str(impl[0]), "SOURCE_SCRIPT": str(impl[1]),
         "BRIDGE_PYTHON": sys.executable, "BRIDGE_STATE": str(tmp_path / "bridge-state")}
    return e, fakes, log


def _fake(fakes, name, body):
    p = fakes / name
    p.write_text(body, newline="\n")
    p.chmod(0o755)
    return p


def _run(e, *args, stdin=subprocess.DEVNULL):
    return subprocess.run([_BASH, e["RUN_SCRIPT"], *args], env=e, capture_output=True,
                          text=True, stdin=stdin, timeout=60, check=False)


def _plans(proc):
    return [ln for ln in proc.stdout.splitlines() if ln.startswith("plan:")]


def _tree(path):
    return sorted(str(p.relative_to(path)) for p in path.rglob("*"))


def test_unknown_option_is_exit_2_and_does_nothing(env):
    e, _fakes, log = env
    proc = _run(e, "--frobnicate")
    assert proc.returncode == 2
    assert "unknown option '--frobnicate'" in proc.stderr
    assert not _plans(proc) and ">> installing" not in proc.stdout
    assert log.read_text() == ""


@pytest.mark.skipif(_SED is None, reason="sed not available")
def test_help_exits_0_and_names_user_and_dry_run(env):
    e, _fakes, log = env
    proc = _run(e, "--help")
    assert proc.returncode == 0, proc.stderr
    assert "--user" in proc.stdout and "--dry-run" in proc.stdout
    assert log.read_text() == ""


@pytest.mark.parametrize("mode", [[], ["--user"]])
def test_dry_run_writes_nothing_and_calls_nothing(env, tmp_path, mode):
    e, _fakes, log = env
    e["GIZMODUCK_HOME"] = str(tmp_path / "toolhome")
    before = _tree(Path(e["HOME"]))
    proc = _run(e, *mode, "--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert _plans(proc)
    assert _tree(Path(e["HOME"])) == before
    assert not (tmp_path / "toolhome").exists()
    assert log.read_text() == ""


def test_root_uses_no_sudo(env):
    e, _fakes, log = env
    e["FAKE_UID"] = "0"
    proc = _run(e, "--dry-run")
    assert proc.returncode == 0, proc.stderr
    plans = _plans(proc)
    assert plans and all(ln.endswith("(as root)") for ln in plans), plans
    assert not re.search(r"(^|\s)sudo(\s|$)", proc.stdout), proc.stdout
    assert log.read_text() == ""


def test_non_root_with_sudo_plans_via_sudo(env):
    e, _fakes, _log = env
    proc = _run(e, "--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert any(ln.endswith("(via sudo)") for ln in _plans(proc))
    assert "/usr/local/bin/nuclei" in proc.stdout


def test_non_root_without_sudo_is_exit_2_and_points_at_user_mode(env):
    e, fakes, log = env
    (fakes / "sudo").unlink()
    proc = _run(e, "--dry-run")
    assert proc.returncode == 2
    assert "--user" in proc.stderr
    assert not _plans(proc)
    assert log.read_text() == ""


def test_sudo_is_non_interactive_without_a_terminal(env):
    e, _fakes, _log = env
    proc = _run(e, "--dry-run", stdin=subprocess.DEVNULL)
    assert "privilege: sudo -n" in proc.stdout


def test_user_mode_plans_every_tool_under_the_tool_home(env, tmp_path):
    e, _fakes, _log = env
    e["GIZMODUCK_HOME"] = str(tmp_path / "toolhome")
    proc = _run(e, "--user", "--dry-run")
    assert proc.returncode == 0, proc.stderr
    plans = _plans(proc)
    assert len(plans) >= 12
    for ln in plans:
        assert "/opt" not in ln and "/usr/local" not in ln, ln
        assert "sudo" not in ln, ln
    assert f"plan: nuclei             -> {tmp_path / 'toolhome' / 'bin' / 'nuclei'} (user)" in plans


@pytest.mark.parametrize("which", ["gizmoduck_home", "xdg", "neither"])
def test_user_mode_tool_home_matches_base_tool_home(env, tmp_path, monkeypatch, which):
    e, _fakes, _log = env
    monkeypatch.delenv("GIZMODUCK_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", e["HOME"])
    monkeypatch.setattr(base.Path, "home", classmethod(lambda cls: Path(e["HOME"])))
    if which == "gizmoduck_home":
        e["GIZMODUCK_HOME"] = str(tmp_path / "gh")
        monkeypatch.setenv("GIZMODUCK_HOME", e["GIZMODUCK_HOME"])
    elif which == "xdg":
        e["XDG_DATA_HOME"] = str(tmp_path / "xdg")
        monkeypatch.setenv("XDG_DATA_HOME", e["XDG_DATA_HOME"])
    proc = _run(e, "--user", "--dry-run")
    assert proc.returncode == 0, proc.stderr
    printed = [ln for ln in proc.stdout.splitlines() if ln.startswith("tool home: ")]
    assert printed == [f"tool home: {base.tool_home()}"]


def test_user_mode_lists_package_only_tools_as_skipped(env, tmp_path):
    e, fakes, _log = env
    e["GIZMODUCK_HOME"] = str(tmp_path / "toolhome")
    proc = _run(e, "--user", "--dry-run")
    plans = _plans(proc)
    for tool in ("nmap", "wkhtmltopdf", "testssl.sh"):  # testssl.sh: no hexdump here
        line = next(ln for ln in plans if ln.startswith(f"plan: {tool} "))
        assert "SKIPPED" in line and "FAILED" not in line, line
    nmap = _fake(fakes, "nmap", f"#!{_BASH}\nexit 0\n")
    proc = _run(e, "--user", "--dry-run")
    line = next(ln for ln in _plans(proc) if ln.startswith("plan: nmap "))
    assert line.endswith("(present)") and str(nmap) in line, line


@pytest.mark.parametrize("missing", ["curl", "unzip", "git", "python3"])
def test_user_mode_missing_prerequisite_is_exit_2_naming_it(env, tmp_path, missing):
    e, fakes, log = env
    e["GIZMODUCK_HOME"] = str(tmp_path / "toolhome")
    (fakes / missing).unlink()
    proc = _run(e, "--user")
    assert proc.returncode == 2
    assert missing in proc.stderr
    assert ">> installing" not in proc.stdout
    assert log.read_text() == ""
    assert not (tmp_path / "toolhome").exists()


@pytest.mark.parametrize("mode", [[], ["--user"]])
def test_github_token_is_never_printed(env, tmp_path, mode):
    e, _fakes, _log = env
    e["GITHUB_TOKEN"] = _TOKEN
    e["GIZMODUCK_HOME"] = str(tmp_path / "toolhome")
    proc = _run(e, *mode, "--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert _TOKEN not in proc.stdout and _TOKEN not in proc.stderr


def test_github_token_reaches_curl_as_a_header_file_not_an_argument(env, tmp_path):
    e, fakes, log = env
    # A curl that records its argv and what each `-H @file` holds.
    _fake(fakes, "curl", f'#!{_BASH}\necho "curl $*" >> "$FAKE_LOG"\n'
          'prev=""; for a in "$@"; do [[ "$prev" == -H && "$a" == @* ]] && '
          'while IFS= read -r l; do echo "$l"; done < "${a#@}" >> "$FAKE_LOG.hdr"; prev="$a"; done\nexit 22\n')
    e["GITHUB_TOKEN"] = _TOKEN
    proc = subprocess.run([_BASH, "-c", 'source "$0"; github_api https://api.github.com/x',
                           e["SOURCE_SCRIPT"]], env=e, capture_output=True, text=True,
                          timeout=30, check=False)
    assert _TOKEN not in log.read_text(), "the token was on curl's command line"
    assert Path(str(log) + ".hdr").read_text(encoding="utf-8") == f"Authorization: Bearer {_TOKEN}\n"
    assert _TOKEN not in proc.stdout + proc.stderr


def _finish(e, failed, skipped):
    script = (f"source \"$0\"; FAILED=({' '.join(failed)}); SKIPPED=({' '.join(skipped)}); "
              "finish; echo \"rc=$?\"")
    return subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e,
                          capture_output=True, text=True, timeout=30, check=False)


def test_script_exit_status_is_1_when_a_tool_failed(env):
    e, _fakes, _log = env
    failed = _finish(e, ["trivy"], ["nmap"])
    assert "rc=1" in failed.stdout, failed.stdout + failed.stderr
    assert "trivy" in failed.stderr
    skipped = _finish(e, [], ["nmap", "wkhtmltopdf"])
    lines = skipped.stdout.splitlines()
    assert lines[-1] == "rc=0"
    assert lines[-2] == "GIZMODUCK_BOOTSTRAP_SKIPPED: nmap wkhtmltopdf"
    clean = _finish(e, [], [])
    assert clean.stdout.splitlines()[-1] == "rc=0"
    assert "GIZMODUCK_BOOTSTRAP_SKIPPED" not in clean.stdout


def test_main_exits_with_finish_status():
    # The executed script must end on finish's status, not on a trailing cat.
    tail = [ln.strip() for ln in _FROZEN.read_text().splitlines() if ln.strip()][-2:]
    assert tail == ["finish", "exit $?"], tail


@pytest.mark.parametrize("failed, status", [(["trivy"], 1), ([], 0)])
def test_the_port_exits_with_finish_status(tmp_path, monkeypatch, failed, status):
    # The same promise, run: every step is replaced, so nothing is installed.
    port = runpy.run_path(str(_PORT))
    posix = port["Posix"]()
    monkeypatch.setenv("GIZMODUCK_HOME", str(tmp_path / "toolhome"))
    monkeypatch.setitem(port["Posix"].main.__globals__, "find_program", lambda name: "/x/" + name)
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    steps = []
    posix.try_install = lambda name, step: steps.append(name)
    posix.update_nuclei_templates = lambda: steps.append("templates")
    posix.failed = failed
    assert posix.main(["--user"]) == status
    assert steps == ["prerequisites", "nuclei", "templates", "nmap", "nikto", "testssl.sh", "trivy",
                     "checkov", "semgrep", "dependency-check", "sqlmap", "OWASP ZAP"]


def test_no_install_step_calls_sudo_directly():
    # Every privileged command goes through as_root, so --user and root runs
    # never reach sudo; the only code lines naming sudo are the decision itself.
    allowed = re.compile(r'PRIV=\(sudo|command -v sudo|^\s*echo |PRIV_LABEL="via sudo"')
    offenders = []
    for n, line in enumerate(_FROZEN.read_text().splitlines(), 1):
        code = line.split(" #", 1)[0]
        if line.lstrip().startswith("#") or not re.search(r"(^|[\s;|&(])sudo\b", code):
            continue
        if not allowed.search(code):
            offenders.append(f"{n}: {line.strip()}")
    assert not offenders, offenders


def test_the_port_names_sudo_only_where_it_decides():
    # In code, "sudo" is a string only in __init__ (the default) and decide_privilege.
    text = _PORT.read_text(encoding="utf-8")
    named = {node.name for node in ast.walk(ast.parse(text)) if isinstance(node, ast.FunctionDef)
             for part in ast.walk(node)
             if isinstance(part, ast.Constant) and part.value == "sudo"}
    assert named == {"__init__", "decide_privilege"}, named


def test_a_skip_inside_try_install_reaches_the_last_line(env, tmp_path):
    # try_install runs each install in a subshell: the skip must survive it.
    e, _fakes, _log = env
    e["GIZMODUCK_HOME"] = str(tmp_path / "toolhome")
    script = ('source "$0"; USER_MODE=1; SKIP_LOG=$(mktemp); '
              'try_install nmap install_nmap; try_install wkhtmltopdf install_prereqs; '
              'finish; echo "rc=$?"; rm -f -- "$SKIP_LOG"')
    proc = subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e, capture_output=True,
                          text=True, timeout=30, check=False)
    lines = proc.stdout.splitlines()
    assert lines[-1] == "rc=0", proc.stdout + proc.stderr
    assert lines[-2] == "GIZMODUCK_BOOTSTRAP_SKIPPED: nmap wkhtmltopdf (PDF reports)", lines


@pytest.mark.parametrize("works", [True, False])
def test_user_mode_cached_nikto_is_kept_only_when_it_runs(env, tmp_path, works):
    # A cached clone is kept with no network call only when perl runs it.
    e, fakes, log = env
    out = "Nikto 2.5.0" if works else "Can't locate object method"
    _fake(fakes, "perl", f'#!{_BASH}\necho "{out}"\n')
    opt = tmp_path / "opt"
    (opt / "nikto" / "program").mkdir(parents=True)
    (opt / "nikto" / "program" / "nikto.pl").write_text("#!/usr/bin/perl\n", newline="\n")
    script = f'source "$0"; USER_MODE=1; OPT_DIR={opt}; install_nikto_user; echo "rc=$?"'
    proc = subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e, capture_output=True,
                          text=True, timeout=30, check=False)
    calls = log.read_text()
    if works:
        assert "nikto: already installed" in proc.stdout, proc.stdout + proc.stderr
        assert proc.stdout.splitlines()[-1] == "rc=0"
        assert "git" not in calls, calls
    else:
        # Not a git clone: kept, and the step fails naming the way out.
        assert "fails its check - updating it" in proc.stdout, proc.stdout + proc.stderr
        assert "not a git clone" in proc.stderr, proc.stderr
        assert proc.stdout.splitlines()[-1] == "rc=1", proc.stdout
        assert "git" not in calls, calls
        assert (opt / "nikto" / "program" / "nikto.pl").is_file(), "the cached directory was deleted"


@pytest.mark.parametrize("works", [True, False])
def test_user_mode_fresh_nikto_clone_must_run(env, tmp_path, works):
    # A fresh clone is an install only when perl runs it, like a cached one.
    e, fakes, _log = env
    out = "Nikto 2.5.0" if works else "Can't locate XML/Writer.pm"
    _fake(fakes, "perl", f'#!{_BASH}\necho "{out}"\n')
    _fake(fakes, "git", f'#!{_BASH}\nfor d; do :; done\nmkdir -p "$d/program"\n'
                        f'echo "#!/usr/bin/perl" > "$d/program/nikto.pl"\n')
    opt = tmp_path / "opt"
    script = (f'source "$0"; USER_MODE=1; OPT_DIR={opt}; '
              'install_nikto_user; echo "rc=$?"')
    proc = subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e, capture_output=True,
                          text=True, timeout=30, check=False)
    assert (opt / "nikto" / "program" / "nikto.pl").is_file(), proc.stdout + proc.stderr
    if works:
        assert proc.stdout.splitlines()[-1] == "rc=0", proc.stdout + proc.stderr
    else:
        assert proc.stdout.splitlines()[-1] == "rc=1", proc.stdout + proc.stderr
        assert "perl cannot run" in proc.stderr, proc.stderr


def test_user_mode_cached_nikto_git_clone_is_updated_not_deleted(env, tmp_path):
    # A clone that fails the run check (a missing perl module, say) is pulled
    # in place, never deleted and re-cloned.
    e, fakes, log = env
    _fake(fakes, "perl", f'#!{_BASH}\necho "Can\'t locate XML/Writer.pm"\n')
    opt = tmp_path / "opt"
    (opt / "nikto" / "program").mkdir(parents=True)
    (opt / "nikto" / ".git").mkdir()
    (opt / "nikto" / "local-note").write_text("keep me\n")
    (opt / "nikto" / "program" / "nikto.pl").write_text("#!/usr/bin/perl\n", newline="\n")
    script = f'source "$0"; USER_MODE=1; OPT_DIR={opt}; install_nikto_user; echo "rc=$?"'
    proc = subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e, capture_output=True,
                          text=True, timeout=30, check=False)
    calls = log.read_text()
    assert "pull" in calls and "clone" not in calls, calls
    assert (opt / "nikto" / "local-note").is_file(), "the cached clone was deleted"
    assert proc.stdout.splitlines()[-1] == "rc=1", proc.stdout + proc.stderr


def test_user_dry_run_needs_no_home_with_an_explicit_tool_home(env, tmp_path):
    e, _fakes, log = env
    del e["HOME"]
    e["GIZMODUCK_HOME"] = str(tmp_path / "toolhome")
    proc = _run(e, "--user", "--dry-run")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "unbound variable" not in proc.stderr, proc.stderr
    assert log.read_text() == ""


def test_user_mode_force_replaces_a_cached_non_clone_nikto(env, tmp_path):
    e, fakes, log = env
    e["GIZMODUCK_BOOTSTRAP_FORCE"] = "1"
    _fake(fakes, "perl", f'#!{_BASH}\necho "Nikto 2.5.0"\n')
    opt = tmp_path / "opt"
    (opt / "nikto" / "program").mkdir(parents=True)
    (opt / "nikto" / "program" / "nikto.pl").write_text("#!/usr/bin/perl\n", newline="\n")
    script = f'source "$0"; USER_MODE=1; OPT_DIR={opt}; install_nikto_user; echo "rc=$?"'
    proc = subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e, capture_output=True,
                          text=True, timeout=30, check=False)
    assert "clone" in log.read_text(), proc.stdout + proc.stderr


def test_user_mode_forced_nikto_refresh_whose_pull_fails_is_a_failure(env, tmp_path):
    # A healthy cached clone under GIZMODUCK_BOOTSTRAP_FORCE=1 whose pull fails is
    # not reported installed, even though the old nikto.pl still runs.
    e, fakes, log = env
    e["GIZMODUCK_BOOTSTRAP_FORCE"] = "1"
    _fake(fakes, "perl", f'#!{_BASH}\necho "Nikto 2.5.0"\n')
    _fake(fakes, "git", f'#!{_BASH}\necho "git $*" >> "$FAKE_LOG"\nexit 1\n')
    opt = tmp_path / "opt"
    (opt / "nikto" / "program").mkdir(parents=True)
    (opt / "nikto" / ".git").mkdir()
    (opt / "nikto" / "program" / "nikto.pl").write_text("#!/usr/bin/perl\n", newline="\n")
    script = (f'source "$0"; USER_MODE=1; OPT_DIR={opt}; '
              'try_install nikto install_nikto_user; echo "failed=${FAILED[*]}"')
    proc = subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e, capture_output=True,
                          text=True, timeout=30, check=False)
    assert "pull" in log.read_text()
    assert proc.stdout.splitlines()[-1] == "failed=nikto", proc.stdout + proc.stderr
    assert "git pull" in proc.stderr and "failed" in proc.stderr, proc.stderr


def test_the_port_fails_a_step_whose_middle_command_failed(capfd):
    # The case below, for a step written in Python.
    posix = runpy.run_path(str(_PORT))["Posix"]()

    def step():
        posix.run(sys.executable, "-I", "-c", "raise SystemExit(1)")
        print("reached-after-failure")

    posix.try_install("demo", step)
    out, err = capfd.readouterr()
    assert "reached-after-failure" not in out and "demo: OK" not in out
    assert "!! demo: install failed - continuing with the rest" in err
    assert posix.failed == ["demo"]


@pytest.mark.parametrize("impl", ["frozen"], indirect=True)
def test_try_install_fails_a_step_whose_middle_command_failed(env):
    # set -e must stop the step at the failed command: a later command that
    # succeeds must not turn it into OK (it did while try_install ran it in an `if`).
    e, _fakes, _log = env
    script = ('source "$0"; step() { false; echo reached-after-failure; }; '
              'try_install demo step; echo "failed=${FAILED[*]}"')
    proc = subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e, capture_output=True,
                          text=True, timeout=30, check=False)
    assert "reached-after-failure" not in proc.stdout, proc.stdout
    assert proc.stdout.splitlines()[-1] == "failed=demo", proc.stdout + proc.stderr


@pytest.mark.parametrize("tool,func", [("sqlmap", "install_sqlmap"),
                                       ("testssl.sh", "install_testssl")])
def test_user_mode_keeps_a_tool_home_dir_that_is_not_a_clone(env, tmp_path, tool, func):
    e, fakes, log = env
    _fake(fakes, "hexdump", f"#!{_BASH}\nexit 0\n")
    home = tmp_path / "toolhome"
    (home / tool).mkdir(parents=True)
    (home / tool / "mine.txt").write_text("keep me\n")
    e["GIZMODUCK_HOME"] = str(home)
    script = (f'source "$0"; USER_MODE=1; set_user_dirs; PRIV=(); '
              f'try_install {tool} {func}; echo "failed=${{FAILED[*]}}"')
    proc = subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e, capture_output=True,
                          text=True, timeout=30, check=False)
    assert (home / tool / "mine.txt").is_file(), proc.stdout + proc.stderr
    assert "clone" not in log.read_text(), log.read_text()
    assert proc.stdout.splitlines()[-1] == f"failed={tool}", proc.stdout + proc.stderr
    assert "not a git clone" in proc.stderr


def test_user_mode_keeps_a_dangling_link_where_a_clone_would_go(env, tmp_path):
    e, _fakes, log = env
    home = tmp_path / "toolhome"
    home.mkdir()
    (home / "sqlmap").symlink_to(tmp_path / "nowhere")
    e["GIZMODUCK_HOME"] = str(home)
    script = ('source "$0"; USER_MODE=1; set_user_dirs; PRIV=(); '
              'try_install sqlmap install_sqlmap; echo "failed=${FAILED[*]}"')
    proc = subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e, capture_output=True,
                          text=True, timeout=30, check=False)
    assert (home / "sqlmap").is_symlink(), proc.stdout + proc.stderr
    assert "clone" not in log.read_text(), log.read_text()
    assert proc.stdout.splitlines()[-1] == "failed=sqlmap", proc.stdout + proc.stderr


@pytest.mark.parametrize("tool, func, label", [("nmap", "install_nmap", "nmap"),
                                               ("wkhtmltopdf", "install_prereqs",
                                                "wkhtmltopdf (PDF reports)")])
@pytest.mark.parametrize("works", [True, False])
def test_user_mode_package_tool_is_present_only_when_it_runs(env, tmp_path, tool, func, label,
                                                             works):
    # Group review r4 (G5): `command -v` alone read a broken nmap as present and
    # bootstrap exited 0 with "all tools installed". It must run `--version`.
    e, fakes, _log = env
    e["GIZMODUCK_HOME"] = str(tmp_path / "toolhome")
    _fake(fakes, tool, f'#!{_BASH}\necho "{tool} 1.0"\n' if works
          else f'#!{_BASH}\necho "{tool}: cannot open shared object" >&2\nexit 127\n')
    script = (f'source "$0"; USER_MODE=1; SKIP_LOG=$(mktemp); FAILED=(); '
              f'try_install "{label}" {func}; finish; echo "rc=$?"; rm -f -- "$SKIP_LOG"')
    proc = subprocess.run([_BASH, "-c", script, e["SOURCE_SCRIPT"]], env=e, capture_output=True,
                          text=True, timeout=30, check=False)
    out = proc.stdout
    if works:
        assert f">> {label}: present (" in out, out + proc.stderr
        assert out.splitlines()[-1] == "rc=0", out + proc.stderr
    else:
        assert f">> {label}: present" not in out, out
        assert "'--version' fails" in proc.stderr, proc.stderr
        assert "all tools installed" not in out, out
        assert out.splitlines()[-1] != "rc=0", out + proc.stderr
