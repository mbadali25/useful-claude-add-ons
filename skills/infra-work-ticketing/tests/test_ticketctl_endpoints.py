"""Offline checks for ticketctl and the Exchange preflight health URL."""
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import uuid

import pytest


SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
PREFLIGHT = [SKILL.parent / f"exchange-mailbox-{name}/scripts/exo_preflight.ps1"
             for name in ("cleanup", "restore")]
KEYS = [
    ("mcp", "endpoint", "INFRA_TICKET_MCP_ENDPOINT"),
    ("mcp", "health_url", "INFRA_TICKET_MCP_HEALTH_URL"),
    ("zoho_sdp", "base_url", "ZOHO_SDP_BASE_URL"),
    ("jira", "site_url", "JIRA_SITE_URL"),
]
FILE_URL = "https://desk.test/health"
ENV_URL = "https://override.test/health"
POWERSHELL = shutil.which("powershell.exe")


def forbidden(*_args, **_kwargs):
    pytest.fail("unexpected network or authentication attempt")


def write_config(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps(data).encode("utf-8"))


@pytest.fixture
def ctl(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith(("INFRA_TICKET_", "ZOHO_", "JIRA_", "XDG_")):
            monkeypatch.delenv(key)
    for key in ("APPDATA", "LOCALAPPDATA", "HOME", "USERPROFILE", "XDG_CONFIG_HOME",
                "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    name = f"ticketctl_endpoints_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / "ticketctl.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "http_request", forbidden)
    return module


def test_init_and_example(ctl, tmp_path, monkeypatch):
    output = io.StringIO()
    monkeypatch.setattr(sys, "stdout", output)
    assert ctl.main(["init"]) == 0
    example = json.loads((SCRIPTS / "config.example.json").read_bytes())
    config = json.loads(ctl.default_config_path().read_bytes())
    assert ctl.default_config_path().is_relative_to(tmp_path)
    for section, key, _ in KEYS:
        assert ctl.CONFIG_TEMPLATE[section][key] == config[section][key] == ""
        assert f"{section}.{key}" in output.getvalue()
        assert not ctl.endpoint_value(example[section][key])


@pytest.mark.parametrize("section,key,env", KEYS)
def test_sources(ctl, tmp_path, monkeypatch, section, key, env):
    path = tmp_path / ".infra-ticket/config.json"

    def resolved():
        return ctl.endpoint_value(ctl.load_config()[section][key])

    write_config(path, {})
    assert not resolved()
    monkeypatch.setenv(env, ENV_URL)
    assert resolved() == ENV_URL
    write_config(path, {section: {key: FILE_URL}})
    assert resolved() == ENV_URL
    monkeypatch.delenv(env)
    assert resolved() == FILE_URL
    assert ctl.CONFIG_TEMPLATE[section][key] == ""
    for value in ("  ", None, 42, [], "https://REPLACE_WITH.test", "https://example.com",
                  "https://Sub.Example.COM:443/path"):
        write_config(path, {section: {key: value}})
        assert not resolved()


@pytest.mark.parametrize("auth", ["zoho", "api_token", "oauth"])
@pytest.mark.parametrize("value", ["", "https://desk.example.com", 12])
def test_provider_guard_and_dry_run(ctl, tmp_path, monkeypatch, auth, value):
    section, key, env = KEYS[2 if auth == "zoho" else 3]
    path = tmp_path / ".infra-ticket/config.json"
    settings = {key: value, "auth_method": auth, "oauth": {"cloud_id": "cached"}}
    write_config(path, {"provider": section, section: settings})
    provider = ctl.get_provider(ctl.load_config())
    monkeypatch.setattr(provider, "access_token", forbidden)
    assert any(f"{section}.{key}" in msg and env in msg for msg in provider.check_config())
    with pytest.raises(ctl.TicketError) as error:
        provider.call("GET", "/test")
    for part in (f"{section}.{key}", env, str(path)):
        assert part in str(error.value)
    assert ctl.main(["create", "--title", "Test", "--body", "offline",
                     "--project", "OPS", "--dry-run"]) == 0
    settings[key] = FILE_URL
    write_config(path, {"provider": section, section: settings})
    root = ctl.get_provider(ctl.load_config()).api_root()
    assert ("cached" if auth == "oauth" else FILE_URL) in root


@pytest.mark.parametrize("command,section,key,env", [
    ("zoho-token", *KEYS[2]), ("jira-token", *KEYS[3]),
])
def test_token_exchange_requires_endpoint(ctl, tmp_path, monkeypatch, command, section, key, env):
    path = tmp_path / ".infra-ticket/config.json"
    write_config(path, {})
    output = io.StringIO()
    monkeypatch.setattr(sys, "stderr", output)
    assert ctl.main([command, "--code", "offline"]) == 2
    for part in (f"{section}.{key}", env, str(path)):
        assert part in output.getvalue()


@pytest.mark.parametrize("missing", ["both", "endpoint", "health_url", None])
def test_doctor(ctl, tmp_path, monkeypatch, missing):
    output = io.StringIO()
    monkeypatch.setattr(sys, "stdout", output)
    urls = {"endpoint": "https://desk.test/mcp", "health_url": FILE_URL}
    calls = []

    def probe(method, url, timeout):
        calls.append((method, url, timeout))
        return 200, "ok"

    monkeypatch.setattr(ctl, "http_request", probe)
    for _, key, _ in KEYS[:2]:
        if missing in ("both", key):
            urls[key] = "" if missing == "both" else "https://example.com"
    write_config(tmp_path / ".infra-ticket/config.json", {"mcp": urls})
    assert ctl.main(["doctor"]) == 1  # Provider credentials are still missing.
    for _, key, env in KEYS[:2]:
        if missing in ("both", key):
            assert f"(not set) - set mcp.{key} in the config file or {env}" in output.getvalue()
        else:
            assert urls[key] in output.getvalue()
    assert calls == ([] if missing else [("GET", FILE_URL, 5)])


def test_preflight_copies():
    script = PREFLIGHT[0].read_bytes()
    assert script == PREFLIGHT[1].read_bytes()
    assert script.startswith(b"\xef\xbb\xbf")
    assert not re.search(rb"""\$TicketingHealthUrl\s*=\s*['"]?https?://""", script, re.I)


RESOLVE = r"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0
$tokens = $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:SCRIPT_PATH, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw $errors[0] }
$functions = $ast.FindAll({param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -in 'Get-TicketingHealthUrl', 'Test-Ticketing'
}, $true)
foreach ($fn in $functions) { . ([scriptblock]::Create($fn.Extent.Text)) }
function Invoke-WebRequest { Write-Output 'unexpected probe' ; exit 2 }
function Add-Result($Status, $Label, $Detail) {
    if ($Label -eq 'TicketingUnavailable') { Write-Output "$Status $Label $Detail" }
}
$url = Get-TicketingHealthUrl
Write-Output ('resolved=' + $url)
if (-not $url) { Test-Ticketing }
"""


@pytest.mark.skipif(not POWERSHELL, reason="Windows PowerShell (powershell.exe) unavailable")
@pytest.mark.parametrize("case,expected", [
    ("unset", ""), ("env", ENV_URL), ("file", FILE_URL), ("both", ENV_URL),
    ("malformed", ""), ("missing_mcp", ""), ("missing_health", ""),
    ("placeholder", ""), ("marker", ""), ("nonstring", ""), ("missing_override", ""),
    ("appdata", FILE_URL), ("home", FILE_URL), ("override", ENV_URL),
])
def test_windows_resolver(ctl, tmp_path, monkeypatch, case, expected):
    local = tmp_path / ".infra-ticket/config.json"
    roaming = tmp_path / "infra-ticket/config.json"
    home = tmp_path / ".config/infra-ticket/config.json"
    data = {"mcp": {"health_url": FILE_URL}}
    if case not in ("unset", "env", "home", "appdata"):
        write_config(local, data)
        write_config(roaming, {"mcp": {"health_url": ENV_URL}})
    if case in ("env", "both"):
        monkeypatch.setenv("INFRA_TICKET_MCP_HEALTH_URL", ENV_URL)
    elif case in ("override", "missing_override"):
        path = roaming if case == "override" else tmp_path / "absent.json"
        monkeypatch.setenv("INFRA_TICKET_CONFIG", str(path))
    elif case == "malformed":
        local.write_bytes(b"{")
    elif case in ("missing_mcp", "missing_health"):
        write_config(local, {} if case == "missing_mcp" else {"mcp": {}})
    elif case in ("placeholder", "marker", "nonstring"):
        values = {"placeholder": "https://sub.example.com/health",
                  "marker": "https://REPLACE_WITH.test", "nonstring": 7}
        write_config(local, {"mcp": {"health_url": values[case]}})
    elif case in ("appdata", "home"):
        write_config(roaming if case == "appdata" else home, data)
    env = {k: os.environ[k] for k in ("SystemRoot", "PATH", "APPDATA", "LOCALAPPDATA",
                                     "USERPROFILE", "HOME", "INFRA_TICKET_CONFIG",
                                     "INFRA_TICKET_MCP_HEALTH_URL") if k in os.environ}
    env.update(SCRIPT_PATH=str(PREFLIGHT[0]), TEMP=str(tmp_path), TMP=str(tmp_path))
    result = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", RESOLVE],
                            env=env, cwd=tmp_path, capture_output=True, timeout=120, check=False)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.decode("ascii", errors="strict").splitlines()
    assert lines[0] == f"resolved={expected}"
    if not expected:
        assert lines[1].startswith("NOTICE TicketingUnavailable")
        for text in ("INFRA_TICKET_MCP_HEALTH_URL", "mcp.health_url", "continues without ticket notes"):
            assert text in lines[1]
