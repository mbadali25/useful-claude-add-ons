"""deploy/deploy.py and its deploy.sh / deploy.ps1 pair, against fakes only.

The fake machine (tests/deploy_box.py) and its fixtures (conftest.py) keep every
run inside tmp_path. Both OS flavours (systemd + ufw, scheduled task + netsh) run
on any host through AI_CONNECT_DEPLOY_OS.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from deploy_box import (AUTH_KEY, BASH, DEPLOY_DIR, NATIVE, PEER_TOKEN, PLUGIN, PWSH, SUBNET, Box, FakeBridge,
                        OwnBridge, Phase, already, leaks, output, owner_only, steps)

# ---------------------------------------------------------------- bridge


@pytest.fixture(scope="module", params=["linux", "windows"])
def bridge(request, tmp_path_factory, venv):
    """A Bridge machine's whole life, run once per OS flavour: each test reads one phase of it.

    dry run on a clean machine -> deploy -> the same again -> status -> add a peer ->
    uninstall dry run -> uninstall -> uninstall again.
    """
    box = Box(tmp_path_factory.mktemp(f"bridge-{request.param}"), venv, request.param)

    def accepted():  # the real Bridge's rule: the hashes in its own auth.peers
        if not box.config_file.exists():
            return set()
        return set(((box.config().get("auth") or {}).get("peers") or {}).values())
    server = FakeBridge(accepted)
    args = ["bridge", "--name", "hub", "--peer", "laptop", "--port", str(server.port)]
    port = ["--port", str(server.port)]
    run = SimpleNamespace()
    run.box, run.port, run.target = box, server.port, request.param
    try:
        run.dry = Phase(box, *args, "--dry-run")
        run.dry_left_config = box.config_file.exists()
        run.first = Phase(box, *args)
        run.app_installed = (box.app / "server" / "main.py").is_file()
        run.app_has_tests = (box.app / "tests").exists() or (box.app / "venv").exists()
        run.config = box.config()
        run.state = box.state()
        run.unit = box.systemd / "ai-connect.service"
        run.unit_text = run.unit.read_text(encoding="utf-8") if run.unit.exists() else ""
        config_dir = box.home / ".config" / "ai-connect"
        run.config_dir_private = owner_only(config_dir)
        run.laptop_token = (config_dir / "peer-tokens" / "laptop.token").read_text(encoding="utf-8").strip()
        run.secrets = [run.laptop_token, run.config["client"]["token"],
                       (config_dir / "observer.token").read_text(encoding="utf-8").strip(),
                       (config_dir / "user.token").read_text(encoding="utf-8").strip()]
        run.second = Phase(box, *args)
        run.status = Phase(box, "status", non_root=True)  # ufw is read only as root: a user, whatever the uid
        run.add_peer = Phase(box, *args, "--peer", "desk")
        run.peers_after_add = set(box.config()["auth"]["peers"])
        run.uninstall_dry = Phase(box, "uninstall", "--purge", "--dry-run", *port)
        run.uninstall = Phase(box, "uninstall", "--yes", "--purge", *port)
        run.state_after_uninstall = box.state()
        run.config_after_uninstall = box.config_file.exists()
        run.unit_after_uninstall = run.unit.exists()
        run.app_after_uninstall = box.app.parent.exists()
        run.uninstall_again = Phase(box, "uninstall", "--yes", "--purge", *port)
    finally:
        server.close()
    return run


def test_bridge_happy_path(bridge):
    first = bridge.first
    assert first.res.returncode == 0, first.text
    assert [s.split("]")[0] for s in steps(first.out)] == [f"[{n}/7" for n in range(1, 8)]
    config = bridge.config
    assert config["server"]["host"] == "127.0.0.1"
    assert config["server"]["port"] == bridge.port
    assert config["client"]["bridge_url"] == f"ws://127.0.0.1:{bridge.port}"
    assert set(config["auth"]["peers"]) == {"hub", "laptop"}
    assert hashlib.sha256(bridge.laptop_token.encode()).hexdigest() == config["auth"]["peers"]["laptop"]
    assert "accepted this machine's token" in first.out
    state = bridge.state
    # The service runs from a copy outside this checkout, so a worktree or a clone can go afterwards
    app = bridge.box.app
    assert bridge.app_installed and not bridge.app_has_tests
    if bridge.target == "linux":
        assert "-m server.main" in bridge.unit_text and f"WorkingDirectory={app}\n" in bridge.unit_text
        assert str(PLUGIN) not in bridge.unit_text
        assert state["units"]["ai-connect"] == {"active": True, "enabled": True}
        assert any(SUBNET in line and str(bridge.port) in line for line in state["ufw"])
    else:
        assert state["tasks"]["AI-Connect Bridge"] == "Running"
        assert state["rules"]["AI-Connect Bridge"] == SUBNET
        assert "pythonw.exe" in state["task_xml"] and "LeastPrivilege" in state["task_xml"]
        assert f"<WorkingDirectory>{app}</WorkingDirectory>" in state["task_xml"]
        assert str(PLUGIN) not in state["task_xml"]
        added = [c for c in first.calls if c[:5] == ["netsh", "advfirewall", "firewall", "add", "rule"]]
        assert len(added) == 1 and "profile=private" in added[0] and f"remoteip={SUBNET}" in added[0]


def test_bridge_config_dir_is_owner_only(bridge):
    """The directory of the config and every token: 0700, on Windows an ACL of the deploying user alone."""
    assert bridge.first.res.returncode == 0, bridge.first.text
    assert bridge.config_dir_private


def test_bridge_rerun_is_idempotent(bridge):
    second = bridge.second
    assert second.res.returncode == 0, second.text
    assert second.mutations == []
    assert not second.files_changed and not second.state_changed
    # installed files, deps, Tailscale installed, on the tailnet, its settings pinned, its node key not expiring,
    # config, peer, service, firewall; the health check always runs
    assert len(already(second.res)) == 10, second.out
    assert "matches this checkout" in second.out
    assert "would:" not in second.out and "  done: write" not in second.out


def test_bridge_dry_run_changes_nothing(bridge):
    dry = bridge.dry
    assert dry.res.returncode == 0, dry.text
    assert "(dry run)" in dry.out and dry.out.count("would:") >= 6, dry.out
    assert dry.changed_nothing(), dry.mutations
    assert dry.calls == [], dry.calls  # no tool at all: not even a read-only one
    assert not bridge.dry_left_config


def test_bridge_never_prints_a_token(bridge):
    text = "".join(p.text for p in (bridge.dry, bridge.first, bridge.second, bridge.status, bridge.add_peer,
                                    bridge.uninstall_dry, bridge.uninstall))
    for secret in bridge.secrets:
        assert len(secret) == 64
        assert not leaks(secret, text), "a token leaked"
    assert f"token ****{bridge.laptop_token[-4:]} written" in bridge.first.out  # shown masked, not hidden


def test_bridge_status(bridge):
    status = bridge.status
    assert status.res.returncode == 0, status.text
    assert "service: running" in status.out
    if bridge.target == "linux":  # run as a user, and status runs nothing through sudo
        assert "firewall: not checked (ufw needs root" in status.out
    else:
        assert f"firewall: rule present for {SUBNET} on port {bridge.port}" in status.out
    assert not any(c[0] in ("sudo", "claude") for c in status.calls), status.calls
    assert "bridge: ok" in status.out
    assert status.changed_nothing()


def test_bridge_new_peer_on_rerun_restarts_service(bridge):
    add = bridge.add_peer
    assert add.res.returncode == 0, add.text
    assert bridge.peers_after_add == {"hub", "laptop", "desk"}
    restart = ["systemctl", "restart", "ai-connect"] if bridge.target == "linux" else ["schtasks", "/Run"]
    assert any(c[:len(restart)] == restart for c in add.calls), add.calls
    assert "already done: peer 'laptop'" in add.out


def test_uninstall_dry_run_changes_nothing(bridge):
    dry = bridge.uninstall_dry
    assert dry.res.returncode == 0, dry.text
    assert dry.out.count("would:") >= 3
    assert dry.changed_nothing(), dry.mutations
    assert dry.calls == [], dry.calls


def test_uninstall_removes_everything_and_reruns_clean(bridge):
    assert bridge.uninstall.res.returncode == 0, bridge.uninstall.text
    state = bridge.state_after_uninstall
    assert not bridge.config_after_uninstall and not bridge.unit_after_uninstall
    assert not bridge.app_after_uninstall  # --purge: the installed copy and its venv go too
    if bridge.target == "linux":
        assert state["ufw"] == [] and not state["units"]["ai-connect"]["active"]
    else:
        assert state["tasks"] == {} and state["rules"] == {}
    again = bridge.uninstall_again
    assert again.res.returncode == 0, again.text
    assert again.changed_nothing(), again.mutations
    assert len(already(again.res)) == 6, again.out


def test_uninstall_purge_keeps_a_venv_deploy_did_not_make(tmp_path, venv):
    """AI_CONNECT_HOME on a busier directory whose venv/ is not deploy's (AI_CONNECT_VENV points elsewhere)."""
    box = Box(tmp_path, venv, NATIVE)
    home = {"AI_CONNECT_HOME": str(tmp_path / "shared")}
    theirs = tmp_path / "shared" / "venv"
    (theirs / "bin").mkdir(parents=True)
    (theirs / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    with OwnBridge(box) as own:
        assert box.deploy(*own.args, extra_env=home).returncode == 0
        assert (tmp_path / "shared" / "app" / "server" / "main.py").is_file()
        run = Phase(box, "uninstall", "--yes", "--purge", "--port", str(own.server.port), extra_env=home)
    assert run.res.returncode == 0, run.text
    assert not (tmp_path / "shared" / "app").exists() and (theirs / "pyvenv.cfg").is_file()


def test_requirements_that_changed_are_installed_again(tmp_path, venv):
    """A newer checkout's pins: a venv that has the old ones is not 'already done'."""
    own_venv = tmp_path / "venv"
    shutil.copytree(venv, own_venv, symlinks=True)
    box = Box(tmp_path, own_venv, NATIVE)
    (own_venv / ".ai-connect-requirements.sha256").write_text("0" * 64 + "\n", encoding="utf-8")
    dry = Phase(box, "bridge", "--name", "hub", "--dry-run")
    assert dry.res.returncode == 0, dry.text
    assert "would: install requirements.txt into the venv" in dry.out


def test_deploy_takes_the_watcher_back_from_the_installers_venv(tmp_path, monkeypatch):
    """install.sh / install.ps1 mark the venv so the hook runs the plugin's watcher; once deploy installs
    its copy the hook is to run that one, so the mark goes. A dry run only says so."""
    monkeypatch.syspath_prepend(str(DEPLOY_DIR))
    import deploy  # pylint: disable=import-outside-toplevel,import-error
    marker = tmp_path / "venv" / ".ai-connect-installer"
    marker.parent.mkdir()
    marker.touch()
    monkeypatch.setattr(deploy, "VENV", tmp_path / "venv")
    monkeypatch.setattr(deploy, "APP", tmp_path / "app")
    monkeypatch.setattr(deploy, "inspect_config", lambda: {})
    deploy.step_app(deploy.Run(True, total=1), restart_on_change=False)
    assert marker.is_file() and not (tmp_path / "app").exists()
    deploy.step_app(deploy.Run(False, total=1), restart_on_change=False)
    assert not marker.exists() and (tmp_path / "app" / "server").is_dir()


@pytest.mark.parametrize("leftover_copy", [False, True], ids=["no-copy", "leftover-copy"])
def test_reinstalled_dependencies_drop_the_installers_mark(tmp_path, monkeypatch, leftover_copy):
    """`deploy peer` without --register-mcp writes its own digest into the installer's venv: the mark goes with
    it, or the hook calls the venv stale. With deploy's copy of the watcher there it stays, so that older copy
    does not take over."""
    monkeypatch.syspath_prepend(str(DEPLOY_DIR))
    import deploy  # pylint: disable=import-outside-toplevel,import-error
    venv, app = tmp_path / "venv", tmp_path / "app"
    marker = venv / ".ai-connect-installer"
    venv.mkdir()
    marker.touch()
    if leftover_copy:
        (app / "integrations" / "claude-code").mkdir(parents=True)
        (app / "integrations" / "claude-code" / "aiconnect_watch.py").touch()
    monkeypatch.setattr(deploy, "VENV", venv)
    monkeypatch.setattr(deploy, "APP", app)
    monkeypatch.setattr(deploy, "REQUIREMENTS_DIGEST", venv / ".ai-connect-requirements.sha256")
    monkeypatch.setattr(deploy, "venv_python", lambda: venv / "python")
    monkeypatch.setattr(deploy, "deps_ok", lambda _python: False)
    monkeypatch.setattr(deploy, "run", lambda *_args, **_kwargs: None)  # no pip
    monkeypatch.setattr(deploy, "must", lambda *_args: None)
    deploy.step_deps(deploy.Run(True, total=1))
    assert marker.is_file()
    deploy.step_deps(deploy.Run(False, total=1))
    assert (venv / ".ai-connect-requirements.sha256").is_file()
    assert marker.is_file() == leftover_copy


def test_the_requirements_digest_ignores_line_endings(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(DEPLOY_DIR))
    import deploy  # pylint: disable=import-outside-toplevel,import-error
    monkeypatch.setattr(deploy, "PLUGIN", tmp_path)
    (tmp_path / "requirements.txt").write_bytes(b"a==1\r\nb==2\r\n")
    assert deploy.requirements_digest() == hashlib.sha256(b"a==1\nb==2\n").hexdigest()


def test_a_bridge_owes_a_restart_before_its_installed_files_change(tmp_path, monkeypatch):
    """The marker is written before the copy, so an interrupted copy still restarts the Bridge next time;
    a copy made for the MCP server on a Bridge machine owes the restart too."""
    monkeypatch.syspath_prepend(str(DEPLOY_DIR))
    import deploy  # pylint: disable=import-outside-toplevel,import-error
    app, pending = tmp_path / "app", tmp_path / "config" / ".bridge-restart-pending"
    (app / "server").mkdir(parents=True)
    (app / "server" / "main.py").write_text("# older\n", encoding="utf-8")
    monkeypatch.setattr(deploy, "APP", app)
    monkeypatch.setattr(deploy, "RESTART_PENDING", pending)
    # step_app removes a marker from VENV: never this machine's own
    monkeypatch.setattr(deploy, "VENV", tmp_path / "venv")
    monkeypatch.setattr(deploy, "inspect_config",
                        lambda: {"exists": True, "host": "100.64.0.1", "name": "hub", "peers": ["hub"]})

    def interrupted(*_args, **_kwargs):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(deploy.shutil, "copy2", interrupted)
    with pytest.raises(OSError):
        deploy.step_app(deploy.Run(False, total=1), restart_on_change=False)
    assert pending.is_file()


def test_default_install_dir_and_venv_are_outside_the_checkout(tmp_path):
    """crew's blocker: a venv and a service inside a worktree die with it, and a stray venv in a checkout
    was picked up by the suites. Nothing deploy installs may default to a path inside the checkout."""
    env = {k: v for k, v in os.environ.items() if k not in ("AI_CONNECT_HOME", "AI_CONNECT_VENV")}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path))
    probe = "import deploy_core as d, json; print(json.dumps([str(d.APP), str(d.VENV), str(d.PLUGIN)]))"
    res = subprocess.run([sys.executable, "-c", probe], cwd=DEPLOY_DIR, env=env,
                         capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    app, venv_dir, plugin = (Path(p) for p in json.loads(res.stdout))
    for path in (app, venv_dir):
        assert plugin not in path.parents and path != plugin, path
        assert tmp_path in path.parents, path


@pytest.mark.parametrize("target", ["linux", "windows"])
def test_bridge_restarts_after_the_installed_files_change(tmp_path, venv, target):
    """A newer checkout: the copy is brought up to date and the running Bridge restarted to load it."""
    box = Box(tmp_path, venv, target)
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        (box.app / "server" / "main.py").write_text("# an older version\n", encoding="utf-8")
        (box.app / "server" / "left_over.py").write_text("", encoding="utf-8")
        again = Phase(box, *own.args)
    assert again.res.returncode == 0, again.text
    assert (box.app / "server" / "main.py").read_bytes() == (PLUGIN / "server" / "main.py").read_bytes()
    assert not (box.app / "server" / "left_over.py").exists()
    assert "1 changed, 1 removed" in again.out
    restart = ["schtasks", "/Run"] if box.target == "windows" else ["systemctl", "restart", "ai-connect"]
    assert any(restart in (c[:len(restart)], c[1:1 + len(restart)]) for c in again.calls), again.calls  # or sudo


def test_windows_task_that_runs_another_copy_is_registered_again(tmp_path, venv):
    """The desktop's task from 0.1.5 runs a venv inside a worktree: a rerun must move it, not say 'already'."""
    box = Box(tmp_path, venv, "windows")
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        old = box.state()
        old["task_xml"] = old["task_xml"].replace(str(box.app), r"C:\repos\gone-worktree\plugin\ai-connect")
        box.set(task_xml=old["task_xml"])
        again = Phase(box, *own.args)
        third = Phase(box, *own.args)
    assert again.res.returncode == 0, again.text
    assert any(c[:2] == ["schtasks", "/Create"] for c in again.calls), again.calls
    assert f"<WorkingDirectory>{box.app}</WorkingDirectory>" in box.state()["task_xml"]
    assert any(c[:2] == ["schtasks", "/Run"] for c in again.calls)
    assert third.mutations == [], third.mutations


def test_bridge_without_tailscale_ip_fails(box):
    box.set(ts_ip="")
    res = box.deploy("bridge", "--name", "hub")
    assert res.returncode == 1
    assert "no Tailscale IPv4 address" in res.stderr
    assert not box.config_file.exists() and box.mutations() == []


def test_bridge_without_tailscale_and_told_not_to_install(box):
    box.remove_tool("tailscale")
    res = box.deploy("bridge", "--name", "hub", "--no-install-tailscale")
    assert res.returncode == 3, output(res)
    assert "tailscale is not installed" in res.stderr and box.mutations() == []


def test_bridge_health_check_fails_when_bridge_refuses(box):
    server = FakeBridge(set)  # refuses every token
    try:
        res = box.deploy("bridge", "--name", "hub", "--port", str(server.port))
    finally:
        server.close()
    assert res.returncode == 1
    assert "refused this machine's token" in res.stderr


def test_a_malformed_config_never_shows_the_token_in_it(box):
    secret = "c0ffee" * 10 + "feed"
    box.config_file.parent.mkdir(parents=True)
    # An undefined alias: PyYAML's own message for it quotes the name, here the token
    box.config_file.write_text(f'server:\n  host: "127.0.0.1"\nclient:\n  token: *{secret}\n', encoding="utf-8")
    status, bridge = box.deploy("status"), box.deploy("bridge", "--name", "hub")
    assert status.returncode == 1 and bridge.returncode == 1
    assert "is not valid YAML (line" in status.stderr and "is not valid YAML (line" in bridge.stderr
    assert not leaks(secret, output(status) + output(bridge))


def test_a_peer_whose_token_cannot_be_written_is_not_left_provisioned(box):
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        (box.home / ".config" / "ai-connect" / "peer-tokens").write_text("a file, not a directory", encoding="utf-8")
        res = box.deploy(*own.args, "--peer", "laptop")
    assert res.returncode == 1
    assert "could not write the token file" in res.stderr and "was not provisioned" in res.stderr
    assert set(box.config()["auth"]["peers"]) == {"hub"}


def test_a_provisioned_peer_without_its_token_file_is_said_so(box):
    with OwnBridge(box) as own:
        assert box.deploy(*own.args, "--peer", "laptop").returncode == 0
        token_file = box.home / ".config" / "ai-connect" / "peer-tokens" / "laptop.token"
        if os.name == "nt":  # owner-only on Windows too: no inherited entry, written through icacls
            acl = subprocess.run(["icacls", str(token_file)], capture_output=True, text=True, check=True).stdout
            assert "(I)" not in acl, acl
        else:
            assert token_file.stat().st_mode & 0o077 == 0
        token_file.unlink()
        res = box.deploy(*own.args, "--peer", "laptop")
    assert res.returncode == 0, output(res)
    assert "its token file is not on this machine" in res.stdout and "revoke-peer laptop" in res.stdout
    assert f"token file: {token_file}" not in res.stdout


def test_windows_firewall_rule_for_another_subnet_or_port_is_replaced(tmp_path, venv):
    box = Box(tmp_path, venv, "windows")
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        assert box.state()["rules"]["AI-Connect Bridge"] == SUBNET
        narrow = Phase(box, *own.args, "--vpn-subnet", "100.100.0.0/16")
        same = Phase(box, *own.args, "--vpn-subnet", "100.100.0.0/16")
        status = box.deploy("status", "--vpn-subnet", SUBNET)
    assert narrow.res.returncode == 0, narrow.text
    assert "which is for another subnet or port" in narrow.out
    assert box.state()["rules"] == {"AI-Connect Bridge": "100.100.0.0/16"}
    assert box.state()["rule_ports"] == {"AI-Connect Bridge": str(own.server.port)}
    assert same.mutations == [] and "already done: netsh rule for 100.100.0.0/16" in same.out
    assert "firewall: no rule" in status.stdout  # the rule that is there is not the one asked about


def test_linux_uninstall_stops_when_the_service_cannot_be_stopped(tmp_path, venv):
    box = Box(tmp_path, venv, "linux")
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        box.set(disable_rc=1)
        res = box.deploy("uninstall", "--yes", "--purge", "--port", str(own.server.port))
    assert res.returncode == 1
    assert "systemctl disable --now failed" in res.stderr
    assert (box.systemd / "ai-connect.service").exists() and box.config_file.exists()


def test_windows_uninstall_stops_when_the_task_cannot_be_ended(tmp_path, venv):
    box = Box(tmp_path, venv, "windows")
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        box.set(end_rc=1)
        res = box.deploy("uninstall", "--yes", "--purge", "--port", str(own.server.port))
    assert res.returncode == 1 and "schtasks /End failed" in res.stderr
    assert "AI-Connect Bridge" in box.state()["tasks"] and box.config_file.exists()


def test_linux_narrowing_the_subnet_removes_the_wider_ufw_rule(tmp_path, venv):
    box = Box(tmp_path, venv, "linux")
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        narrow = Phase(box, *own.args, "--vpn-subnet", "100.100.0.0/16")
        same = Phase(box, *own.args, "--vpn-subnet", "100.100.0.0/16")
        uninstall = box.deploy("uninstall", "--yes", "--port", str(own.server.port))  # default subnet: not the rule's
    assert narrow.res.returncode == 0, narrow.text
    assert f"delete the ufw rule for {SUBNET} on port {own.server.port}" in narrow.out
    assert same.mutations == [] and "already done: ufw rule for 100.100.0.0/16" in same.out
    assert uninstall.returncode == 0 and box.state()["ufw"] == [], output(uninstall)


def test_a_wider_ufw_rule_beside_the_wanted_one_is_removed(tmp_path, venv):
    box = Box(tmp_path, venv, "linux")
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        wide = box.state()["ufw"]
        narrow_line = wide[0].replace(SUBNET, "100.100.0.0/24")
        box.set(ufw=wide + [narrow_line])  # the narrow rule was staged by hand, with the comment
        narrow = Phase(box, *own.args, "--vpn-subnet", "100.100.0.0/24")
    assert narrow.res.returncode == 0, narrow.text
    assert f"delete the ufw rule for {SUBNET} on port {own.server.port}" in narrow.out
    assert box.state()["ufw"] == [narrow_line]


def test_a_ufw_status_that_fails_is_not_read_as_no_rule(tmp_path, venv):
    box = Box(tmp_path, venv, "linux")
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        rules = box.state()["ufw"]
        box.set(ufw_status_rc=1)
        uninstall = box.deploy("uninstall", "--yes", "--port", str(own.server.port))
        rerun = box.deploy(*own.args)
    assert uninstall.returncode == 1 and "ufw status failed" in uninstall.stderr, output(uninstall)
    assert "no AI-Connect firewall rule" not in uninstall.stdout and box.state()["ufw"] == rules
    assert rerun.returncode == 1 and "ufw status failed" in rerun.stderr


@pytest.fixture
def firewalld_box(tmp_path, venv):
    box = Box(tmp_path, venv, "linux")
    box.remove_tool("ufw")
    return box


def test_firewalld_rule_is_added_reloaded_and_removed(firewalld_box):
    box = firewalld_box
    with OwnBridge(box) as own:
        first = Phase(box, *own.args)
        state = box.state()
        second = Phase(box, *own.args)
        status = box.deploy("status", extra_env={"AI_CONNECT_DEPLOY_ROOT": "1"})  # reading firewalld needs root
        uninstall = Phase(box, "uninstall", "--yes", "--port", str(own.server.port))
        again = Phase(box, "uninstall", "--yes", "--port", str(own.server.port))
    assert first.res.returncode == 0, first.text
    rule = f'rule family="ipv4" source address="{SUBNET}" port port="{own.server.port}" protocol="tcp" accept'
    assert state["fw_permanent"] == [rule] and state["fw_runtime"] == [rule]
    assert second.mutations == [] and f"already done: firewall-cmd rule for {SUBNET}" in second.out
    assert f"firewall: rule present for {SUBNET}" in status.stdout
    assert uninstall.res.returncode == 0, uninstall.text
    assert box.state()["fw_permanent"] == [] and box.state()["fw_runtime"] == []
    assert again.mutations == [] and "already done: no AI-Connect firewall rule" in again.out


def test_firewalld_reload_that_failed_is_done_on_the_next_run(firewalld_box):
    box = firewalld_box
    with OwnBridge(box) as own:
        box.set(reload_rc=1)
        failed = Phase(box, *own.args)
        left = box.state()
        status = box.deploy("status", extra_env={"AI_CONNECT_DEPLOY_ROOT": "1"})
        box.set(reload_rc=0)
        again = Phase(box, *own.args)
        ready = box.state()
        box.set(reload_rc=1)
        stuck = Phase(box, "uninstall", "--yes", "--port", str(own.server.port))
        box.set(reload_rc=0)
        gone = Phase(box, "uninstall", "--yes", "--port", str(own.server.port))
    assert failed.res.returncode == 1 and "firewall-cmd --reload failed" in failed.res.stderr
    assert len(left["fw_permanent"]) == 1 and left["fw_runtime"] == []
    assert "firewall: no rule" in status.stdout  # saved, but not in the running firewall: peers are still shut out
    assert again.res.returncode == 0, again.text
    assert ["firewall-cmd", "--reload"] in again.calls and ready["fw_runtime"] == ready["fw_permanent"] != []
    # The other way round: gone from the saved rules, still open in the running firewall
    assert stuck.res.returncode == 1 and gone.res.returncode == 0, gone.text
    assert ["firewall-cmd", "--reload"] in gone.calls and box.state()["fw_runtime"] == []


def test_a_firewalld_that_does_not_answer_is_not_read_as_no_rule(firewalld_box):
    box = firewalld_box
    # Answers 64 to everything: neither "yes" (0) nor "no" (1)
    (box.bin / ("firewall-cmd.cmd" if os.name == "nt" else "firewall-cmd")).write_bytes(
        box.shim("tailscale bogus").encode("utf-8"))
    with OwnBridge(box) as own:
        res = box.deploy(*own.args)
    assert res.returncode == 1 and "firewall-cmd --query-rich-rule failed" in res.stderr, output(res)


def test_windows_task_state_is_not_read_from_localised_text(tmp_path, venv):
    box = Box(tmp_path, venv, "windows")
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        second = Phase(box, *own.args)
        status = box.deploy("status")
        add = Phase(box, "add-peer", "--name", "laptop", "--token-sha256", "ab" * 32)
    assert second.mutations == [] and "installed and running" in second.out, second.text
    assert "service: running" in status.stdout
    assert not any(c[:2] == ["schtasks", "/Query"] for c in second.calls + add.calls)
    verbs = [c[1] for c in add.calls if c[0] == "schtasks"]
    assert verbs == ["/End", "/Run"], add.calls  # ended without asking what state it shows, then started


def test_windows_task_state_that_cannot_be_read_is_not_absence(tmp_path, venv):
    box = Box(tmp_path, venv, "windows")
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        box.set(task_state_rc=1)
        res = Phase(box, "uninstall", "--yes", "--purge", "--port", str(own.server.port))
    assert res.res.returncode == 1 and "could not read the state of scheduled task" in res.res.stderr, res.text
    assert "no Bridge service installed" not in res.out
    assert "AI-Connect Bridge" in box.state()["tasks"] and box.config_file.exists()


def test_windows_task_that_runs_on_after_end_is_not_started_over(tmp_path, venv):
    box = Box(tmp_path, venv, "windows")
    add = ["add-peer", "--name", "laptop", "--token-sha256", "ab" * 32]
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        box.set(end_noop=True)
        stuck = Phase(box, *add)
        uninstall = Phase(box, "uninstall", "--yes", "--port", str(own.server.port))
        box.set(end_noop=False)
        again = Phase(box, *add)
    assert stuck.res.returncode == 1 and "still running after schtasks /End" in stuck.res.stderr, stuck.text
    assert not any(c[:2] == ["schtasks", "/Run"] for c in stuck.calls)
    assert uninstall.res.returncode == 1 and not any(c[:2] == ["schtasks", "/Delete"] for c in uninstall.calls)
    assert again.res.returncode == 0 and any(c[:2] == ["schtasks", "/Run"] for c in again.calls), again.text


def test_a_restart_that_failed_is_still_owed_on_the_next_run(box):
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        knob = {"end_rc": 1} if NATIVE == "windows" else {"restart_rc": 1}
        box.set(**knob)
        add = ["add-peer", "--name", "laptop", "--token-sha256", "ab" * 32]
        failed = Phase(box, *add)
        box.set(**dict.fromkeys(knob, 0))
        again = Phase(box, *add)
        third = Phase(box, *add)
    assert failed.res.returncode == 1 and box.config()["auth"]["peers"]["laptop"] == "ab" * 32
    restart = ["schtasks", "/Run"] if NATIVE == "windows" else ["systemctl", "restart", "ai-connect"]
    assert again.res.returncode == 0, again.text
    assert any(restart in (c[-len(restart):], c[:len(restart)]) for c in again.calls), again.calls
    assert third.mutations == [] and not third.files_changed

def test_a_bridge_on_macos_is_refused_before_anything_changes(box):
    mac = {"AI_CONNECT_DEPLOY_PLATFORM": "darwin"}
    phase = Phase(box, "bridge", "--name", "hub", extra_env=mac)
    assert phase.res.returncode == 2
    assert "a Bridge on macOS is not supported" in phase.res.stderr
    assert phase.calls == [] and phase.changed_nothing()
    uninstall = Phase(box, "uninstall", "--yes", extra_env=mac)
    assert uninstall.res.returncode == 0, uninstall.text
    assert not any(c[0] in ("systemctl", "ufw", "netsh", "schtasks") for c in uninstall.calls)

def test_a_fake_machine_cannot_resolve_a_real_tailscale(box):
    found = shutil.which("tailscale", path=box.env["PATH"])
    assert found and Path(found).parent == box.bin
    assert not Path(box.env["AI_CONNECT_TAILSCALE_DIRS"]).exists()
    assert Path(shutil.which("tailscale")).parent.parent.name == "tailscale-guard"  # this process: the tripwire


# ---------------------------------------------------------------- other VPNs on the machine

PINNED = ["--accept-routes=false", "--exit-node=", "--accept-dns=false"]
OTHER_VPN = {"linux": "tun0", "windows": "AWS Client VPN TAP-Windows Adapter V9 #1"}


def coexistence_line(text: str) -> dict:
    (line,) = [ln.strip() for ln in text.splitlines() if "vpn-coexistence: " in ln]
    return json.loads(line.split("vpn-coexistence: ", 1)[1])


@pytest.mark.parametrize("target", ["linux", "windows"])
def test_a_browser_login_takes_no_routes_exit_node_or_dns(tmp_path, venv, target):
    box = Box(tmp_path, venv, target)
    box.set(ts_backend="NeedsLogin", ts_ip="")
    with OwnBridge(box) as own:
        first = Phase(box, *own.args)
    assert first.res.returncode == 0, first.text
    (up,) = [c for c in first.calls if "up" in c[:3] and "tailscale" in c[:2]]
    assert up[up.index("up") + 1:][:3] == PINNED, up
    assert not any(a.startswith(("--advertise-routes", "--advertise-exit-node")) for a in up)
    assert box.state()["prefs"] == {"RouteAll": False, "ExitNodeID": "", "CorpDNS": False}


@pytest.mark.parametrize("target", ["linux", "windows"])
def test_a_machine_already_on_the_tailnet_is_pinned_once(tmp_path, venv, target):
    """A desktop joined by hand had RouteAll on: an AWS VPN for 10.5.0.0/16 then cut every connection."""
    box = Box(tmp_path, venv, target)
    box.set(prefs={"RouteAll": True, "ExitNodeID": "nEXIT1CNTRL", "CorpDNS": True})
    with OwnBridge(box) as own:
        first = Phase(box, *own.args)
        status = box.deploy("status")
        again = Phase(box, *own.args)
    assert first.res.returncode == 0, first.text
    sets = [c for c in first.calls if c[:2] == ["tailscale", "set"]]
    assert len(sets) == 1 and sets[0][-3:] == PINNED, first.calls
    assert "RouteAll" in first.out and "ExitNode" in first.out and "CorpDNS" in first.out
    assert box.state()["prefs"] == {"RouteAll": False, "ExitNodeID": "", "CorpDNS": False}
    assert "tailscale settings: RouteAll false, ExitNode none, CorpDNS false" in status.stdout
    assert " - ON:" not in status.stdout
    assert not any(c[:2] == ["tailscale", "set"] for c in again.calls)
    assert "already done: Tailscale takes no routes" in again.out


def test_status_flags_every_setting_that_is_on(box):
    box.set(prefs={"RouteAll": True, "ExitNodeID": "nEXIT1CNTRL", "CorpDNS": True})
    status = Phase(box, "status")
    assert status.res.returncode == 0, status.text
    line = next(ln for ln in status.out.splitlines() if "tailscale settings:" in ln)
    assert "RouteAll true, ExitNode nEXIT1CNTRL, CorpDNS true - ON:" in line
    assert "(RouteAll)" in line and "(ExitNode)" in line and "(CorpDNS)" in line
    assert status.mutations == []  # status only reports


@pytest.mark.parametrize("target", ["linux", "windows"])
@pytest.mark.parametrize("route", ["100.100.12.0/24", "100.64.0.0/10", "fd7a:115c:a1e0:ab12::/64"])
def test_another_vpn_routing_tailnet_addresses_stops_before_anything_changes(tmp_path, venv, target, route):
    box = Box(tmp_path, venv, target)
    box.set(vpns=[{"name": OTHER_VPN[target], "routes": ["10.5.0.0/16", route]}])
    run = Phase(box, "bridge", "--name", "hub")
    assert run.res.returncode == 1, run.text
    assert "another VPN routes Tailscale's addresses" in run.res.stderr and OTHER_VPN[target] in run.res.stderr
    assert route.split("/")[0] in run.res.stderr
    assert run.mutations == [] and not box.config_file.exists()


@pytest.mark.parametrize("target", ["linux", "windows"])
def test_another_vpn_elsewhere_is_named_in_one_line_and_left_alone(tmp_path, venv, target):
    box = Box(tmp_path, venv, target)
    # A full tunnel's routes are wider than Tailscale's /10: it loses by longest-prefix match, no conflict
    routes = ["10.5.0.0/16", "0.0.0.0/1", "128.0.0.0/1", "0.0.0.0/0"]
    box.set(vpns=[{"name": OTHER_VPN[target], "routes": routes}])
    with OwnBridge(box) as own:
        run = Phase(box, *own.args)
    assert run.res.returncode == 0, run.text
    record = coexistence_line(run.out)
    assert record["other_vpns"] == [{"name": OTHER_VPN[target], "routes": routes}]
    assert record["tailscale_takes"] == {"routes": False, "exit_node": False, "dns": False}


def test_other_vpns_that_cannot_be_listed_are_said_so_not_taken_as_none(box):
    box.set(vpn_probe_rc=1)
    with OwnBridge(box) as own:
        run = Phase(box, *own.args)
    assert run.res.returncode == 0, run.text
    record = coexistence_line(run.out)
    assert record["other_vpns"] is None and "failed (exit 1)" in record["other_vpns_unknown"]


def test_a_tool_writing_bytes_that_are_not_utf8_or_cp1252_does_not_break_status(box):
    """Seen live on Windows: a cp1252 reader thread died on 0x9d, stdout became None, status crashed."""
    box.set(noise=True)
    with OwnBridge(box) as own:
        assert box.deploy(*own.args).returncode == 0
        status = Phase(box, "status")
    assert status.res.returncode == 0, status.text
    assert "unexpected" not in status.text and "tailscale: Running, IPv4 127.0.0.1" in status.out

# ---------------------------------------------------------------- peer


def peer_args(port: int, token_file: Path) -> list[str]:
    return ["peer", "--name", "laptop", "--bridge", "127.0.0.1", "--port", str(port), "--token-file", str(token_file)]


@pytest.fixture(scope="module")
def peer(tmp_path_factory, venv):
    """A peer machine, off the tailnet at first: dry run -> deploy -> the same again -> status."""
    tmp = tmp_path_factory.mktemp("peer")
    box = Box(tmp, venv, NATIVE)
    box.set(ts_backend="Stopped", ts_ip="")
    token_file = tmp / "laptop.token"
    token_file.write_text(PEER_TOKEN + "\n", encoding="utf-8")
    server = FakeBridge(lambda: {hashlib.sha256(PEER_TOKEN.encode()).hexdigest()})
    args, key = peer_args(server.port, token_file), {"TS_AUTHKEY": AUTH_KEY}
    run = SimpleNamespace()
    run.box, run.port = box, server.port
    try:
        run.dry = Phase(box, *args, "--dry-run", extra_env=key)
        run.first = Phase(box, *args, extra_env=key)
        run.state = box.state()
        run.client = box.config()["client"]
        run.second = Phase(box, *args, extra_env=key)
        run.status = Phase(box, "status", non_root=True)  # ufw is read only as root: a user, whatever the uid
    finally:
        server.close()
    return run


def test_peer_happy_path(peer):
    first = peer.first
    assert first.res.returncode == 0, first.text
    assert [s.split("]")[0] for s in steps(first.out)] == [f"[{n}/5" for n in range(1, 6)]
    # No hooks and no MCP server unless asked for: a shared machine runs bypass-mode sessions
    assert peer.state.get("plugins", []) == [] and peer.state.get("mcp", {}) == {}
    assert not any(c[0] == "claude" for c in first.calls) and "skipped: no plugin hooks and no MCP server" in first.out
    assert peer.state["ts_backend"] == "Running"
    up = [c for c in first.calls if c[:2] == ["tailscale", "up"]]
    assert len(up) == 1 and "--hostname=laptop" in up[0]
    assert (peer.client["name"], peer.client["token"], peer.client["bridge_url"]) == \
        ("laptop", PEER_TOKEN, f"ws://127.0.0.1:{peer.port}")
    assert "accepted this machine's token" in first.out


def test_peer_rerun_is_idempotent(peer):
    second = peer.second
    assert second.res.returncode == 0, second.text
    assert second.changed_nothing(), second.mutations
    assert len(already(second.res)) == 4, second.out  # deps, VPN, its settings, config
    assert not peer.box.app.exists()  # nothing to run from a copy: no MCP server unless asked


def test_peer_dry_run_changes_nothing(peer):
    dry = peer.dry
    assert dry.res.returncode == 0, dry.text
    assert dry.out.count("would:") >= 4, dry.out
    assert dry.changed_nothing(), dry.mutations
    assert dry.calls == [], dry.calls  # no tool at all: not even a read-only one


def test_peer_never_prints_token_or_auth_key(peer):
    text = "".join(p.text for p in (peer.dry, peer.first, peer.second, peer.status))
    for secret in (PEER_TOKEN, AUTH_KEY):
        assert not leaks(secret, text), "a secret leaked"
    assert "token ****beef" in peer.dry.out and "token ****beef" in peer.first.out
    # Not even `tailscale up` carries it: tailscale reads it from an owner-only file, which is gone afterwards
    assert [c for c in peer.first.calls if any(AUTH_KEY in a for a in c)] == []
    (up,) = [c for c in peer.first.calls if c[:2] == ["tailscale", "up"]]
    assert any(a.startswith("--auth-key=file:") for a in up)
    assert peer.state["up_key_sha256"] == hashlib.sha256(AUTH_KEY.encode()).hexdigest()
    key_files = list((peer.box.tmp / "ts-state").glob("auth-key-*"))
    assert key_files == []


def peer_on_tailnet(box, tmp_path, *extra, dry=False):
    box.set(ts_backend="Running")
    token_file = tmp_path / "laptop.token"
    token_file.write_text(PEER_TOKEN, encoding="utf-8")
    server = FakeBridge(lambda: {hashlib.sha256(PEER_TOKEN.encode()).hexdigest()})
    try:
        return Phase(box, *peer_args(server.port, token_file), *extra, *(["--dry-run"] if dry else []))
    finally:
        server.close()


def test_peer_registers_the_mcp_server_in_this_project_only_when_asked(box, tmp_path):
    run = peer_on_tailnet(box, tmp_path, "--register-mcp")
    assert run.res.returncode == 0, run.text
    (add,) = [c for c in run.calls if c[:3] == ["claude", "mcp", "add"]]
    assert add[3:6] == ["-s", "project", "ai-connect"] and add[-1] == str(box.app / "client" / "server.py")
    assert "WARNING: --register-mcp" in run.out and "bypass-permissions" in run.out
    assert box.state().get("plugins", []) == []  # the MCP server, not the hooks


def test_peer_registers_for_every_project_with_scope_user(box, tmp_path):
    run = peer_on_tailnet(box, tmp_path, "--register-mcp", "--scope", "user")
    assert run.res.returncode == 0, run.text
    (add,) = [c for c in run.calls if c[:3] == ["claude", "mcp", "add"]]
    assert add[3:5] == ["-s", "user"] and "every project of this user" in run.out


def test_peer_registers_again_for_another_scope(box, tmp_path):
    """A project registration is not 'already done' when user scope is asked for."""
    assert peer_on_tailnet(box, tmp_path, "--register-mcp").res.returncode == 0
    run = peer_on_tailnet(box, tmp_path, "--register-mcp", "--scope", "user")
    assert run.res.returncode == 0, run.text
    adds = [c for c in run.calls if c[:3] == ["claude", "mcp", "add"]]
    assert len(adds) == 1 and adds[0][3:5] == ["-s", "user"], run.calls


def test_peer_installs_the_hooks_only_when_asked_and_warns(box, tmp_path):
    run = peer_on_tailnet(box, tmp_path, "--install-hooks")
    assert run.res.returncode == 0, run.text
    assert box.state()["plugins"] == ["ai-connect@useful-claude-add-ons"] and box.state().get("mcp", {}) == {}
    assert "WARNING: --install-hooks" in run.out and "bypass-permissions" in run.out


def test_peer_opt_ins_in_a_dry_run_run_no_claude_command(box, tmp_path):
    run = peer_on_tailnet(box, tmp_path, "--install-hooks", "--register-mcp", dry=True)
    assert run.res.returncode == 0, run.text
    assert run.calls == [] and run.changed_nothing()
    assert "would: claude plugin install" in run.out and "would: register MCP server" in run.out


# The peer-state hooks (busy / idle / waiting) are mcp_tool hooks: an error on every event wherever the MCP
# server they call is not registered. So the plugin ships none, and deploy writes them with the server
# (--register-mcp, on by default since 0.2.4; --no-state-hooks opts out), into the settings of the scope
# the server is in (state_hooks.py).


def state_hooks_module():
    sys.path.insert(0, str(PLUGIN))
    import state_hooks  # pylint: disable=import-outside-toplevel,import-error
    return state_hooks


def test_peer_writes_the_state_hooks_for_this_project_with_both_opt_ins(box, tmp_path):
    """--scope project (the default): the server is in this project's .mcp.json, so the hooks are in this
    project's settings. In the user's settings they would fail in every other project."""
    run = peer_on_tailnet(box, tmp_path, "--install-hooks", "--register-mcp")
    assert run.res.returncode == 0, run.text
    assert state_hooks_module().present(box.project_settings), run.out
    assert not box.user_settings.exists()
    assert f"done: write the peer-state hooks to {box.project_settings}" in run.out
    calls = [c[:3] for c in run.calls if c[0] == "claude" and c[1:3] in (["mcp", "add"], ["plugin", "install"])]
    assert calls == [["claude", "plugin", "install"], ["claude", "mcp", "add"]]  # the server before its hooks
    written = box.project_settings.read_bytes()
    again = peer_on_tailnet(box, tmp_path, "--install-hooks", "--register-mcp")
    # Not changed_nothing(): each run here has a new fake Bridge on a new port, which rewrites config.yaml
    assert again.res.returncode == 0 and again.mutations == [], again.mutations
    assert f"already done: peer-state hooks in {box.project_settings}" in again.out
    assert box.project_settings.read_bytes() == written


def test_peer_writes_the_state_hooks_for_the_user_with_scope_user(box, tmp_path):
    foreign = {"model": "opus", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo stopped"}]}]}}
    box.user_settings.parent.mkdir(parents=True)
    box.user_settings.write_text(json.dumps(foreign), encoding="utf-8")
    run = peer_on_tailnet(box, tmp_path, "--install-hooks", "--register-mcp", "--scope", "user")
    assert run.res.returncode == 0, run.text
    hooks = state_hooks_module()
    assert hooks.present(box.user_settings) and not box.project_settings.exists()
    assert hooks.without_state_hooks(json.loads(box.user_settings.read_text(encoding="utf-8"))) == foreign


def test_peer_writes_the_state_hooks_with_the_server_alone(box, tmp_path):
    """--register-mcp is enough: the owner's 2026-11-06 default is state reporting ON where the server is."""
    run = peer_on_tailnet(box, tmp_path, "--register-mcp")
    assert run.res.returncode == 0, run.text
    assert state_hooks_module().present(box.project_settings), run.out
    assert [c for c in run.calls if c[:3] == ["claude", "plugin", "install"]] == []  # the watcher stays opt-in


@pytest.mark.parametrize("opt_in", [["--install-hooks"], []])
def test_peer_writes_no_state_hooks_without_the_server(box, tmp_path, opt_in):
    """Hooks alone have no server to call: they would be an error on every event."""
    run = peer_on_tailnet(box, tmp_path, *opt_in)
    assert run.res.returncode == 0, run.text
    assert not box.user_settings.exists() and not box.project_settings.exists()
    assert "peer-state hooks to" not in run.out
    assert ("note: the peer-state hooks" in run.out) == (opt_in == ["--install-hooks"])


@pytest.mark.parametrize("scope", [[], ["--scope", "user"]])
def test_peer_no_state_hooks_keeps_the_server_alone(box, tmp_path, scope):
    run = peer_on_tailnet(box, tmp_path, "--register-mcp", "--no-state-hooks", *scope)
    assert run.res.returncode == 0, run.text
    assert [c for c in run.calls if c[:3] == ["claude", "mcp", "add"]]
    assert not box.user_settings.exists() and not box.project_settings.exists()
    assert "peer-state hooks to" not in run.out


def test_peer_dry_run_names_the_state_hooks_and_writes_none(box, tmp_path):
    run = peer_on_tailnet(box, tmp_path, "--install-hooks", "--register-mcp", dry=True)
    assert run.res.returncode == 0 and run.changed_nothing(), run.text
    assert f"would: write the peer-state hooks to {box.project_settings}" in run.out
    assert not box.project_settings.exists()


def test_peer_stops_on_settings_it_cannot_read_before_registering_anything(box, tmp_path):
    box.project_settings.parent.mkdir(parents=True)
    box.project_settings.write_text('{"hooks": [', encoding="utf-8")
    run = peer_on_tailnet(box, tmp_path, "--install-hooks", "--register-mcp")
    assert run.res.returncode == 1, run.text
    assert "not valid JSON" in run.text and str(box.project_settings) in run.text
    assert box.project_settings.read_text(encoding="utf-8") == '{"hooks": ['
    assert [c for c in run.calls if c[:3] == ["claude", "mcp", "add"]] == []
    assert box.state().get("mcp", {}) == {}


def test_uninstall_removes_the_state_hooks_and_nothing_else_from_the_settings(box, tmp_path):
    foreign = {"hooks": {"PostToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "fmt"}]}]}}
    for path in (box.user_settings, box.project_settings):
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(foreign), encoding="utf-8")
    assert peer_on_tailnet(box, tmp_path, "--install-hooks", "--register-mcp").res.returncode == 0
    assert peer_on_tailnet(box, tmp_path, "--install-hooks", "--register-mcp", "--scope", "user").res.returncode == 0
    hooks = state_hooks_module()
    assert hooks.present(box.user_settings) and hooks.present(box.project_settings)
    dry = Phase(box, "uninstall", "--dry-run")
    assert dry.res.returncode == 0 and dry.changed_nothing(), dry.text
    assert "would: remove the peer-state hooks from" in dry.out
    run = Phase(box, "uninstall", "--yes")
    assert run.res.returncode == 0, run.text
    for path in (box.user_settings, box.project_settings):
        assert json.loads(path.read_text(encoding="utf-8")) == foreign
        assert f"done: remove the peer-state hooks from {path}" in run.out
    again = Phase(box, "uninstall", "--yes")
    assert again.res.returncode == 0 and "peer-state hooks" not in again.out, again.text


def test_uninstall_removes_the_state_hooks_without_the_claude_cli_and_past_unreadable_settings(box, tmp_path):
    """The hooks are in files: no CLI is needed to take them out. And settings uninstall cannot read must not
    stop it half-way, with the service gone and the rest left."""
    assert peer_on_tailnet(box, tmp_path, "--install-hooks", "--register-mcp", "--scope", "user").res.returncode == 0
    box.project_settings.parent.mkdir(parents=True)
    box.project_settings.write_text("{", encoding="utf-8")
    box.remove_tool("claude")
    run = Phase(box, "uninstall", "--yes")
    assert run.res.returncode == 0, run.text
    assert json.loads(box.user_settings.read_text(encoding="utf-8")) == {}
    assert "WARNING" in run.out and str(box.project_settings) in run.out
    assert box.project_settings.read_text(encoding="utf-8") == "{"


def test_peer_dry_run_needs_no_token_and_no_key(box):
    """A first look at a fresh machine: no token made yet, no key minted yet, Tailscale's state unknown."""
    box.set(ts_backend="Stopped", ts_ip="")
    run = Phase(box, "peer", "--name", "laptop", "--bridge", "100.64.0.1", "--token-file", str(box.tmp / "none"),
                "--dry-run")
    assert run.res.returncode == 0, run.text
    assert run.calls == [] and run.changed_nothing()
    assert "no peer token here yet" in run.out and "would: join the tailnet as 'laptop'" in run.out


def test_a_dry_run_cannot_start_a_tool_even_by_mistake(monkeypatch):
    """The backstop behind every dry-run branch: once no_tools() is on, run, interactive and tsadmin refuse."""
    monkeypatch.syspath_prepend(str(DEPLOY_DIR))
    import deploy_core  # pylint: disable=import-outside-toplevel,import-error
    deploy_core.no_tools()
    try:
        for call in (lambda: deploy_core.run(["tailscale", "status"]),
                     lambda: deploy_core.interactive(["sudo", "true"]),
                     lambda: deploy_core.tsadmin.capture(["ip", "-j", "link"])):
            with pytest.raises((deploy_core.Failure, deploy_core.tsadmin.Failure), match="a dry run runs no tool"):
                call()
    finally:
        deploy_core.tsadmin.NO_EXEC[0] = False


def test_peer_wrong_token_fails_verification(box, tmp_path):
    box.set(ts_backend="Running")
    wrong = tmp_path / "wrong.token"
    wrong.write_text("0123456789abcdef" * 4, encoding="utf-8")
    server = FakeBridge(lambda: {hashlib.sha256(PEER_TOKEN.encode()).hexdigest()})
    try:
        res = box.deploy(*peer_args(server.port, wrong))
    finally:
        server.close()
    assert res.returncode == 1
    assert "refused this machine's token" in res.stderr
    assert not leaks("0123456789abcdef" * 4, output(res))


def test_peer_without_auth_key_when_off_tailnet_fails(box, tmp_path):
    box.set(ts_backend="Stopped", ts_ip="")
    token_file = tmp_path / "laptop.token"
    token_file.write_text(PEER_TOKEN, encoding="utf-8")
    res = box.deploy(*peer_args(9, token_file))
    assert res.returncode == 1
    assert "no auth key" in res.stderr
    assert not box.config_file.exists() and box.mutations() == []


# ---------------------------------------------------------------- enrolment by hash


def test_enrolment_by_hash_end_to_end(tmp_path, venv):
    """The peer makes its own token; only {name, token_sha256} reaches the Bridge."""
    (tmp_path / "bridge").mkdir()
    (tmp_path / "peer").mkdir()
    hub, laptop = Box(tmp_path / "bridge", venv, NATIVE), Box(tmp_path / "peer", venv, NATIVE)
    printed = Phase(laptop, "peer", "--name", "laptop", "--bridge", "127.0.0.1", "--print-enrolment")
    again = Phase(laptop, "peer", "--name", "laptop", "--bridge", "127.0.0.1", "--print-enrolment")
    assert printed.res.returncode == 0, printed.text
    enrolment = json.loads(printed.out)
    own = laptop.home / ".config" / "ai-connect" / "own-peer.token"
    token = own.read_text(encoding="utf-8").strip()
    assert enrolment == {"name": "laptop", "token_sha256": hashlib.sha256(token.encode()).hexdigest()}
    assert len(token) == 64 and not leaks(token, printed.text + again.text)
    assert json.loads(again.out) == enrolment and printed.calls == []  # the same token, and no tool was run
    if os.name != "nt":
        assert own.stat().st_mode & 0o077 == 0

    with OwnBridge(hub) as own_bridge:
        assert hub.deploy(*own_bridge.args).returncode == 0
        add = ["add-peer", "--name", "laptop", "--token-sha256", enrolment["token_sha256"]]
        dry = Phase(hub, *add, "--dry-run")
        first = Phase(hub, *add)
        second = Phase(hub, *add)
        other = Phase(hub, "add-peer", "--name", "laptop", "--token-sha256", "0" * 64)
        joined = laptop.deploy("peer", "--name", "laptop", "--bridge", "127.0.0.1", "--port",
                               str(own_bridge.server.port))
    assert dry.res.returncode == 0 and dry.changed_nothing() and "would: enrol peer 'laptop'" in dry.out
    assert dry.calls == [], dry.calls
    assert first.res.returncode == 0, first.text
    assert hub.config()["auth"]["peers"]["laptop"] == enrolment["token_sha256"]
    restart = ["schtasks", "/Run"] if NATIVE == "windows" else ["systemctl", "restart", "ai-connect"]
    assert any(restart in (c[-len(restart):], c[:len(restart)]) for c in first.calls), first.calls
    assert second.res.returncode == 0 and second.mutations == [] and not second.files_changed, second.text
    assert other.res.returncode == 1 and "already provisioned with another token" in other.res.stderr
    assert hub.config()["auth"]["peers"]["laptop"] == enrolment["token_sha256"]
    # The peer then deploys with no token file: its own token is the one the Bridge knows by hash
    assert joined.returncode == 0, output(joined)
    assert laptop.config()["client"]["token"] == token and not leaks(token, output(joined))
    assert not (hub.home / ".config" / "ai-connect" / "peer-tokens" / "laptop.token").exists()


@pytest.mark.parametrize("args", [
    ["add-peer", "--name", "laptop"], ["add-peer", "--token-sha256", "0" * 64],
    ["add-peer", "--name", "laptop", "--token-sha256", "ABCDEF" + "0" * 58],
    ["add-peer", "--name", "laptop", "--token-sha256", "0" * 63],
    ["add-peer", "--name", "bad name!", "--token-sha256", "0" * 64],
    ["peer", "--name", "bad name!", "--bridge", "127.0.0.1", "--print-enrolment"],
    ["peer", "--name", "laptop", "--bridge", "127.0.0.1", "--print-enrolment", "--dry-run"],
], ids=" ".join)
def test_enrolment_bad_arguments(box, args):
    phase = Phase(box, *args)
    assert phase.res.returncode == 2, phase.text
    assert phase.calls == [] and phase.changed_nothing()


def test_add_peer_needs_a_bridge(box):
    phase = Phase(box, "add-peer", "--name", "laptop", "--token-sha256", "0" * 64)
    assert phase.res.returncode == 1 and "not a Bridge yet" in phase.res.stderr
    assert phase.mutations == [] and not box.config_file.exists()

# ---------------------------------------------------------------- bad arguments


@pytest.fixture(scope="module")
def args_box(tmp_path_factory, venv):
    return Box(tmp_path_factory.mktemp("bad-args"), venv, NATIVE)


@pytest.mark.parametrize("args", [
    [], ["bogus"], ["peer", "--bridge", "127.0.0.1"], ["peer", "--name", "laptop"],
    ["peer", "--name", "bad name!", "--bridge", "127.0.0.1"], ["peer", "--name", "laptop", "--bridge", "a b"],
    ["peer", "--name", "laptop", "--bridge", "127.0.0.1"], ["bridge", "--port", "70000"],
    ["bridge", "--vpn-subnet", "nope"], ["bridge", "--peer", "-x-"], ["uninstall"], ["status", "--dry-run"],
], ids=lambda a: " ".join(a) or "no-args")
def test_bad_arguments_exit_2_and_change_nothing(args_box, args):
    phase = Phase(args_box, *args)
    assert phase.res.returncode == 2, phase.text
    assert phase.res.stderr.strip()
    assert phase.calls == [] and phase.changed_nothing()


# ---------------------------------------------------------------- the .sh / .ps1 pair


def test_shims_are_lf_and_paired():
    for name in ("deploy.sh", "deploy.ps1", "deploy.py", "config_tool.py", "deploy_core.py", "ts_install.py",
                 "tailnet_setup.py", "smoke_test.py"):
        assert b"\r" not in (DEPLOY_DIR / name).read_bytes(), name


def _sh(box, args):
    env = dict(box.env)
    if os.name == "nt":  # Git Bash needs its own coreutils (dirname) on PATH
        env["PATH"] = os.pathsep.join([r"C:\Program Files\Git\usr\bin", env["PATH"]])
    return subprocess.run([BASH, str(DEPLOY_DIR / "deploy.sh"), *args], capture_output=True, text=True,
                          check=False, stdin=subprocess.DEVNULL, env=env, timeout=180,
                          cwd=box.project)


def _ps1(box, args, tmp_path):
    return subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(DEPLOY_DIR / "deploy.ps1"), *args],
                          capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL, timeout=180,
                          cwd=box.project, env=dict(box.env, XDG_CACHE_HOME=str(tmp_path / "xdg-cache")))


@pytest.mark.skipif(not BASH or not PWSH, reason="needs both bash and pwsh at known paths")
def test_sh_and_ps1_print_the_same_steps(box, tmp_path):
    cases = [["bridge", "--name", "hub", "--peer", "laptop", "--dry-run"], ["uninstall", "--dry-run"],
             ["peer", "--name", "bad name!", "--bridge", "x"]]
    for args in cases:
        sh, ps1 = _sh(box, args), _ps1(box, args, tmp_path)
        assert (sh.returncode, sh.stdout, sh.stderr) == (ps1.returncode, ps1.stdout, ps1.stderr), args
        assert sh.stdout or sh.stderr
    assert len(steps(_sh(box, cases[0]).stdout)) == 7
    assert box.mutations() == []


@pytest.mark.skipif(not BASH, reason="bash not found")
def test_deploy_sh_syntax():
    res = subprocess.run([BASH, "-n", str(DEPLOY_DIR / "deploy.sh")], capture_output=True, text=True, check=False,
                         stdin=subprocess.DEVNULL)
    assert res.returncode == 0, res.stderr


@pytest.mark.skipif(not PWSH, reason="pwsh not found at an absolute path")
def test_deploy_ps1_passes_the_repo_powershell_static_check(box, tmp_path):
    # The fake machine's environment: with the caller's HOME, PowerShell writes into the real ~/.local/share
    checker = PLUGIN.parents[1] / "scripts" / "check-powershell.ps1"
    res = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(checker), "-Path",
                          str(DEPLOY_DIR / "deploy.ps1")], capture_output=True, text=True, check=False,
                         stdin=subprocess.DEVNULL, env=dict(box.env, XDG_CACHE_HOME=str(tmp_path / "xdg-cache")))
    assert res.returncode == 0, res.stdout + res.stderr


# ---------------------------------------------------------------- root seam (#609)


@pytest.mark.parametrize("forced,euid,expect", [("0", 0, False), ("1", 1000, True), ("", 0, True), ("", 1000, False)])
def test_deploy_root_seam_wins_over_the_real_euid(forced, euid, expect):
    """AI_CONNECT_DEPLOY_ROOT=0 means not root even when the real euid is 0; unset keeps the euid."""
    env = {k: v for k, v in os.environ.items() if k != "AI_CONNECT_DEPLOY_ROOT"}
    if forced:
        env["AI_CONNECT_DEPLOY_ROOT"] = forced
    code = (f"import os, sys; os.geteuid = lambda: {euid}; sys.path.insert(0, {str(DEPLOY_DIR)!r}); "
            "import deploy_core; print(deploy_core.IS_ROOT)")
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60, check=False)
    assert res.stdout.strip() == str(expect), res.stderr


def test_the_box_defaults_to_not_root(tmp_path, venv):
    """A suite run as root still exercises the sudo branch unless a test asks for root."""
    box = Box(tmp_path, venv, NATIVE)
    assert box.env["AI_CONNECT_DEPLOY_ROOT"] == "0"
