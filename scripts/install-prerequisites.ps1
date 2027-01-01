#Requires -Version 5.1
<#
Bootstraps a Windows machine for this repo's skills: Chocolatey, git/awscli/nodejs/python,
the Claude Code CLI itself (with its path exported to the user PATH), and the team's
standard Claude Code plugin marketplaces. Idempotent - safe to re-run.

Everything is chosen from a menu up front, then installed unattended. The menu replaced
a linear run of ~15 yes/no prompts, which meant you had to sit through the whole script
to decline three things near the end. Every interactive answer (menu selection, API
keys, the SkillUI quick start) is collected before the first install starts.

The menu is a cursor picker: Up/Down to move, Space to toggle, Enter to start. On the
repo's own row, Right opens a second picker for the individual skills, so you can take
three of them instead of all twenty-five. Hosts that cannot read a key press - ISE, a
redirected console, a window under ten lines - get the original numbered prompt instead,
and every non-interactive path (-All, -Select, -Skills, -NonInteractive) bypasses both.

Everything is also detected before it is installed:
  * Chocolatey packages   - skipped when the package is already present (or its
                            command already resolves, e.g. git installed outside choco)
  * Marketplaces          - skipped when already registered (matched by name or repo)
  * Plugins               - skipped when already installed; optionally updated

Marketplaces and plugins are installed with the native 'claude plugin marketplace add'
and 'claude plugin install' commands - no 'npx claudepluginhub' wrapper. The wrapper
synthesized a local directory-backed marketplace per repo, which failed on Windows and
produced marketplace names ('cpd-<repo>-user') that this script's detection could not
match, so already-installed plugins were reinstalled on every run.

Run from an elevated (Administrator) PowerShell prompt for the full setup:
    .\scripts\install-prerequisites.ps1

If run from a non-elevated prompt, Chocolatey and the Chocolatey packages
(git/awscli/nodejs/python) are skipped - everything else still runs.

Python and Rust are both required: every run that installs anything checks for them,
installs what is missing with winget (no elevation needed), and stops if it cannot.
Where winget cannot provide rustup, it runs rustup's own installer, pinned by version and
sha256. Rust goes into the profile of the account that runs this.

Common switches:
    -All                select every menu item, no prompt
    -Select '1,3,7-9'   select these menu items, no prompt (also accepts keys:
                        -Select 'strix,obsidian')
    -Skills 'a,b'       install only these of this repo's skills, no prompt
    -Team / -Community / -Plugins / -SkillSets   the same for menu items 4, 6, 19 and 27
                        each accepts names, numbers, 'all' or 'none', and selecting any
                        of them implies its parent menu item
                        (-Skills 'all' | 'none' also work; implies the repo item)
    -NonInteractive     select the default set, no prompt (CI/unattended)
    -SkillUIGuide       print the SkillUI quick start after installing it, no prompt
    -NotifySetup        scaffold the notify config after installing it, no prompt
    -ObsidianRepoRoot   root the Obsidian item suggests for the vault (default: C:\repos)
    -PerplexityApiKey   Perplexity API key; falls back to $env:PERPLEXITY_API_KEY, and
                        without either the item explains and skips. Both key
                        parameters also take the -Flag=value spelling; an unknown
                        option is reported with any value redacted, and the run goes on
    -NoUpdate           never update an already-installed plugin, only report it
    -ForceRefresh       reinstall a plugin whose files changed in its marketplace
                        but whose declared version did not (see 'content drift')
    -DryRun             work out and print the selection, then stop without
                        installing anything
                        (in a clone with Python, a flag-driven selection, and an
                        answer typed at the numbered menu, are worked out by
                        installer_selection.py, and what is already installed is
                        read by installer_state.py; INSTALL_SHELL_SELECTION=1
                        keeps all of it in this script)
    -SkipBootstrap      narrow the selection to prerequisites + the Claude Code CLI
    -InstallScope       scope for marketplace/plugin installs: user (default), project, local
                        (accepts -PluginHubScope as an alias for backward compatibility)
#>

[CmdletBinding()]
param(
    [switch]$SkipBootstrap,   # narrow the selection to prerequisites + CLI
    [switch]$NonInteractive,  # take the default selection, no menu
    [switch]$NoUpdate,        # don't update already-installed plugins
    [switch]$ForceRefresh,    # reinstall a plugin whose files changed upstream without a version bump
    [switch]$DryRun,          # work out and print the selection, then stop without installing
    [switch]$All,             # select every menu item, no menu
    [string]$Select,          # explicit selection, no menu: '1,3,7-9' or 'strix,supabase'
    [string]$Skills,          # explicit skill subset, no sub-picker: 'cloudflare,drata' | 'all' | 'none'
    [string]$Team,            # explicit team-plugin subset (menu item 4)
    [string]$Community,       # explicit community-plugin subset (menu item 6)
    [string]$Plugins,         # explicit subset of this repo's own plugins (menu item 19)
    [string]$SkillSets,       # explicit subset of the AWS / Terraform + Packer / MSP skill sets (menu item 27)
    [switch]$SkillUIGuide,    # answer the SkillUI quick-start prompt up front
    [switch]$NotifySetup,     # answer the notify setup prompt up front
    [string]$ObsidianRepoRoot = 'C:\repos',  # root the Obsidian item suggests for the vault
    [string]$ObsidianMcpUrl = 'http://127.0.0.1:27123/mcp/',  # vault-server MCP endpoint (through an SSH tunnel)
    [string]$ObsidianMcpKey,                 # Local REST API key; without it the item explains and skips
    # The parameter wins over the environment; with neither, the item explains and skips.
    # The key itself is never echoed, logged, or put in a step name.
    [string]$PerplexityApiKey = $env:PERPLEXITY_API_KEY,
    [Alias('PluginHubScope')]
    [ValidateSet('user', 'project', 'local')]
    [string]$InstallScope = 'user',  # machine-wide by default, not per-project
    # Anything the binder could not match lands here instead of failing with an error
    # that quotes the whole token: '-PerplexityApiKey=<key>' is not a spelling
    # PowerShell binds, and its own message printed the key. Handled just below.
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ExtraArgs
)

# Under 'irm ... | iex' this runs in the caller's scope, so both of the following are
# the caller's session, not a private script scope: remember the old preference and put
# it back at the end rather than leaving every later command in that shell on 'Stop'.
$script:PreviousErrorActionPreference = $ErrorActionPreference
$ErrorActionPreference = 'Stop'

# #Requires is only honoured for script *files*. The advertised one-liner pipes this
# text through Invoke-Expression, where the directive is an inert comment, so the
# version gate has to be a real statement or a PS 3/4 host would fail somewhere deep in.
if ($PSVersionTable.PSVersion -lt [Version]'5.1') {
    throw "PowerShell 5.1 or newer is required (this host is $($PSVersionTable.PSVersion))."
}

# The .sh's unknown-option arm, in the flavour PowerShell needs. Two jobs, both of
# them the same one the .sh does at its argument loop: accept the '-Flag=value'
# spelling for the two flags that carry a secret, and report anything else by NAME
# only. Left to the binder, '-PerplexityApiKey=<key>' failed with a message quoting
# the whole token, which put the key on the terminal. Like the .sh, an unknown
# option is reported and the run continues. No @() here: @($null) is one null item.
foreach ($arg in $ExtraArgs) {
    if ($arg -match '^-{1,2}PerplexityApiKey=(.*)$') {
        $PerplexityApiKey = $Matches[1]
    } elseif ($arg -match '^-{1,2}ObsidianMcpKey=(.*)$') {
        $ObsidianMcpKey = $Matches[1]
    } elseif ($arg -match '^-{1,2}[^=]+=') {
        Write-Host "Unknown option: $(($arg -split '=', 2)[0])=<redacted>"
    } elseif ($arg -match '^-') {
        Write-Host "Unknown option: $arg"
    } else {
        # A bare token, most likely the value of the option before it.
        Write-Host "Unknown option: <redacted value>"
    }
}

$script:FailedSteps = @()
$script:Summary = [ordered]@{ Installed = 0; Updated = 0; Skipped = 0 }

function Write-Step { param([string]$Message) Write-Host "`n==> $Message" -ForegroundColor Cyan }
function Write-Ok   { param([string]$Message) Write-Host "    OK: $Message" -ForegroundColor Green }
function Write-Warn2 { param([string]$Message) Write-Host "    WARN: $Message" -ForegroundColor Yellow }
# The .sh half's mcp_warn, and used for the same class of message: a failure that is
# invisible where it is made and surfaces much later, inside a session. Write-Host
# cannot be redirected and Write-Warning is swallowed by $WarningPreference, so this
# goes at the console's error stream directly - which is what a caller piping this
# script's stdout to a log is actually reading.
function Write-WarnErr { param([string]$Message) [Console]::Error.WriteLine("    WARN: $Message") }
function Write-Skip { param([string]$Message) Write-Host "    SKIP: $Message" -ForegroundColor DarkGray; $script:Summary.Skipped++ }

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Sync-SessionEnvironment {
    # Chocolatey/npm installers write to the registry environment but never touch this
    # running process. git is the worst offender: it adds its own PATH entries *and*
    # GIT_INSTALL_ROOT, both of which later steps (git clone, Git Bash) depend on.
    # Refresh the whole environment, not just PATH, so those steps don't fail.
    # Prefer Chocolatey's own refreshenv implementation when it's available.
    $chocoProfile = if ($env:ChocolateyInstall) {
        Join-Path $env:ChocolateyInstall 'helpers\chocolateyProfile.psm1'
    } else { $null }

    if ($chocoProfile -and (Test-Path $chocoProfile)) {
        try {
            Import-Module $chocoProfile -DisableNameChecking -Force -ErrorAction Stop
            Update-SessionEnvironment
            return
        } catch {
            Write-Warn2 "Chocolatey refreshenv unavailable ($($_.Exception.Message)) - falling back to a manual refresh."
        }
    }

    # Manual fallback: replay Machine then User scope onto the process, leaving the
    # vars that are process-owned by nature alone.
    $preserve = @('USERNAME', 'COMPUTERNAME', 'PROCESSOR_ARCHITECTURE', 'PSModulePath', 'Path')
    foreach ($scope in 'Machine', 'User') {
        $vars = [Environment]::GetEnvironmentVariables($scope)
        foreach ($name in $vars.Keys) {
            if ($preserve -contains $name) { continue }
            [Environment]::SetEnvironmentVariable($name, $vars[$name], 'Process')
        }
    }
    $machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($machinePath, $userPath) | Where-Object { $_ }) -join ';'
}

function Invoke-Step {
    param([string]$Name, [scriptblock]$Action)
    Write-Step $Name
    try {
        & $Action
    } catch {
        Write-Warn2 "$Name failed: $($_.Exception.Message)"
        $script:FailedSteps += $Name
    }
}

# --- uv -----------------------------------------------------------------------
# The Linux counterpart of this function (ensure_uv in install-prerequisites.sh)
# carries a PEP 668 chain: Debian 12+, Ubuntu 23.04+ and Fedora 38+ mark their
# interpreter EXTERNALLY-MANAGED, pip refuses `install --user` outright with
# "error: externally-managed-environment", and that script therefore prefers pipx
# and Astral's standalone installer. The two scripts are a matched pair, so the
# whole of the divergence is written down here, not just the half that is obvious:
#
# 1. The PEP 668 guard is NOT ported, deliberately. The EXTERNALLY-MANAGED marker is
#    written by distribution packagers; the Windows builds this script installs
#    (Chocolatey, python.org, the Store) ship no such marker, so `pip install --user
#    uv` is a supported install on this side and a Windows PEP 668 guard would be
#    guarding against nothing.
#
# 2. The standalone-installer rung IS ported, as winget. It is the rung that matters
#    on a machine with no Python at all: without it this function's only two rungs
#    both need pip, so a fresh Windows box got "pip not found; install Python first"
#    for aws-api, aws-pricing and graphify - three rows failing on a dependency uv
#    itself does not have. (That gap shipped once, with this comment covering only
#    point 1 above, which is why point 2 is spelled out.)
#
# 3. What is NOT ported is the .sh's pin-and-verify block, because nothing here
#    downloads a script and runs it. The .sh fetches astral.sh's install.sh, so it
#    has to pin that file by version and sha256 and refuse anything else; winget
#    resolves a package whose manifest carries the installer's own hash and verifies
#    it before running it, so the integrity check is winget's, and duplicating it
#    here would mean re-implementing it. Astral's install.ps1 is deliberately NOT
#    fetched: it would need the same pin the .sh has, against a different artifact.
#
# What ports across unchanged is the other half of the same defect, which was never
# Linux-specific: two of the three callers ran pip and never looked at the result,
# so a failed install let the run carry on and register an MCP server whose uvx
# does not exist. The checked result, the idempotent "already installed" branch, the
# pipx-first preference and the once-per-run memo are all mirrored here.

# Memoised for the same reason ensure_uv is: three separately selectable rows
# (aws-mcp, aws-pricing-mcp, graphify) call this, and without a memo a box where uv
# will not install ran the whole chain three times and threw the same message three
# times, while a box that already has uv called Write-Skip three times and moved
# $script:Summary.Skipped by 3 for one tool.
# $null = not yet attempted; 'ok' = succeeded; anything else = the remembered failure.
$script:UvEnsured = $null

function Install-Uv {
    if ($script:UvEnsured -eq 'ok') { return }
    if ($null -ne $script:UvEnsured) { throw $script:UvEnsured }
    try {
        Install-UvOnce
        $script:UvEnsured = 'ok'
    } catch {
        $script:UvEnsured = $_.Exception.Message
        throw
    }
}

function Get-UvCommand {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $cmd) { $cmd = Get-Command uvx -ErrorAction SilentlyContinue }
    return $cmd
}

function Install-UvOnce {
    $existing = Get-UvCommand
    if ($existing) {
        Write-Skip "uv already installed ($($existing.Source))"
        return
    }

    $attempted = @()

    # 1. pipx gives uv its own virtualenv, which is the tidier install on any platform;
    #    it is preferred here for that reason, not for PEP 668.
    if (Get-Command pipx -ErrorAction SilentlyContinue) {
        $attempted += 'pipx'
        pipx install uv
        if ($LASTEXITCODE -eq 0) {
            Sync-SessionEnvironment
            $cmd = Get-UvCommand
            if ($cmd) {
                $script:Summary.Installed++
                Write-Ok "uv installed via pipx ($($cmd.Source))"
                return
            }
        }
        Write-Warn2 "'pipx install uv' did not produce a usable uv - trying the next method."
    } else {
        $attempted += 'pipx (absent)'
    }

    # 2. winget - Astral publishes uv there, and it needs no Python at all, so it is
    #    the rung that works on a machine where pip does not exist. The result is
    #    checked rather than the exit code trusted: winget reports several non-zero
    #    statuses ("already installed", "no applicable upgrade") that are not failures,
    #    and the only question that matters is whether uv resolves afterwards.
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        $attempted += 'winget'
        winget install --id astral-sh.uv --exact --source winget --silent `
            --accept-package-agreements --accept-source-agreements
        $wingetExit = $LASTEXITCODE
        Sync-SessionEnvironment
        $cmd = Get-UvCommand
        if ($cmd) {
            $script:Summary.Installed++
            Write-Ok "uv installed via winget ($($cmd.Source))"
            return
        }
        Write-Warn2 "'winget install --id astral-sh.uv' (exit $wingetExit) did not produce a usable uv - trying the next method."
    } else {
        $attempted += 'winget (absent)'
    }

    # 3. pip, last, and only reachable where Python is installed at all.
    if (-not (Get-Command pip -ErrorAction SilentlyContinue)) {
        $attempted += 'pip (absent)'
        throw "could not install uv - tried: $($attempted -join ', '). Install uv yourself from https://docs.astral.sh/uv/#installation (winget install --id astral-sh.uv needs no Python), or install Python first (choco install python) and re-run."
    }

    # $LASTEXITCODE is the only signal pip gives - it is a native command, so a
    # non-zero exit is not a PS error and does not throw on its own.
    $attempted += 'pip'
    pip install --user uv
    if ($LASTEXITCODE -ne 0) {
        throw "'pip install --user uv' failed (exit $LASTEXITCODE) - tried: $($attempted -join ', '). Install uv yourself from https://docs.astral.sh/uv/#installation and re-run."
    }
    Sync-SessionEnvironment
    $cmd = Get-UvCommand
    if (-not $cmd) {
        throw "uv installed but neither 'uv' nor 'uvx' is on PATH - tried: $($attempted -join ', '). Open a new shell and re-run this item."
    }
    $script:Summary.Installed++
    Write-Ok "uv installed via 'pip install --user uv' ($($cmd.Source))"
}

# --- Shared Python core ------------------------------------------------------
# CLDDEV-336: in a clone of this repository, installer_selection.py and
# installer_state.py beside this file work things out for both installers. They are not
# reached under 'iex' (no $PSCommandPath), from one downloaded file or without Python,
# and any doubt changes nothing, so each caller keeps its own code.
$script:SharedPython = $null

function Find-SharedCore {
    # The path of the module, or $null; sets $script:SharedPython. A Python that works
    # is remembered; its absence is not, because this run may install one.
    param([string]$Module)
    if ($env:INSTALL_SHELL_SELECTION -eq '1' -or -not $PSCommandPath) { return $null }
    # Only as this file under its own name, as in the .sh.
    if ((Split-Path -Leaf $PSCommandPath) -ne 'install-prerequisites.ps1') { return $null }
    $here = Split-Path -Parent $PSCommandPath
    $path = Join-Path $here $Module
    $marker = Join-Path (Split-Path -Parent $here) '.claude-plugin/marketplace.json'
    if (-not ((Test-Path -LiteralPath $path) -and (Test-Path -LiteralPath $marker))) { return $null }
    if ($script:SharedPython) { return $path }
    foreach ($name in @('python3', 'python', 'py')) {
        $found = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if (-not $found) { continue }
        $null = & $found.Source -I -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2>$null
        if ($LASTEXITCODE -eq 0) { $script:SharedPython = $found.Source; return $path }
    }
    return $null
}

function Invoke-SharedListing {
    # What claude printed, read by installer_state.py: a list of records, each an array
    # of fields, or $null for the caller's own parsing. For 'plan' and 'after' $Text is
    # the request and $More the configuration folder and the flags.
    param([string]$Listing, [string[]]$Text, [string[]]$More = @())
    $ErrorActionPreference = 'Continue'
    $exit = $global:LASTEXITCODE
    try {
        $module = Find-SharedCore 'installer_state.py'
        if (-not $module) { return $null }
        # 5.1 pipes ASCII to a program and reads its answer in the console's code page.
        # Not New-Object: 5.1 ignores the wrapped object it gives, and pipes ASCII still.
        $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
        $console = [Console]::OutputEncoding
        try {
            [Console]::OutputEncoding = $OutputEncoding
            # On stdin, never as an argument: the MCP listing can hold keys.
            $lines = @($Text | & $script:SharedPython -I $module ps1 $Listing @More 2>$null)
            $status = $LASTEXITCODE
        } finally {
            [Console]::OutputEncoding = $console
        }
        if ($status -ne 0 -or $lines.Count -eq 0 -or $lines[-1] -cne 'end') { return $null }
        $shape = switch ($Listing) {
            'marketplaces' { '^marketplace\t[^\t]+\t[^\t]*\z' }
            'plugins' { '^plugin\t[^\t@][^\t]*\t[^\t]+\t[01](\t[^\t]+)*\z' }
            'mcp' { '^server\t[A-Za-z0-9_.-]+\z' }
            'plan' {
                '^verdict\t[^\t]+\t((install|alongside)\t[^\t]+|off|current|update' +
                '|compare\t[^\t]+\t[^\t]+' +
                '|blocked\t(powershell-installed|no-pwsh|not-windows|has-pwsh|pwsh-installed))\z'
            }
            'after' { '^after\t(updated|refreshed|reinstall|stale|current)\z' }
        }
        # Read it all before using any of it.
        $records = New-Object System.Collections.ArrayList
        for ($i = 0; $i -lt $lines.Count - 1; $i++) {
            if ($lines[$i] -cnotmatch $shape) { return $null }
            [void]$records.Add(@($lines[$i] -split "`t"))
        }
        return , $records
    } catch {
        return $null
    } finally {
        $global:LASTEXITCODE = $exit
    }
}

# --- Detection helpers -------------------------------------------------------

function Test-ClaudeAvailable {
    return [bool](Get-Command claude -ErrorAction SilentlyContinue)
}

function Get-ClaudeConfigRoot {
    if ($env:CLAUDE_CONFIG_DIR) { return $env:CLAUDE_CONFIG_DIR }
    return (Join-Path $env:USERPROFILE '.claude')
}

$script:ChocoCache = $null
function Get-ChocoInstalled {
    # name -> version for every locally installed Chocolatey package.
    # 'choco list' is local-only in v2+; v1 needed --local-only, which v2 rejects.
    param([switch]$Refresh)
    if ($script:ChocoCache -and -not $Refresh) { return $script:ChocoCache }
    $map = @{}
    if (Get-Command choco -ErrorAction SilentlyContinue) {
        # Not $args - that's an automatic variable inside a function.
        $chocoArgs = @('list', '--limit-output')
        $major = 0
        try { $major = [int](([string](choco --version)).Split('.')[0]) } catch { $major = 0 }
        if ($major -lt 2) { $chocoArgs += '--local-only' }
        try {
            foreach ($line in (& choco @chocoArgs)) {
                $parts = "$line".Split('|')
                if ($parts.Count -ge 2 -and $parts[0]) { $map[$parts[0].Trim().ToLower()] = $parts[1].Trim() }
            }
        } catch {
            Write-Warn2 "Could not enumerate Chocolatey packages: $($_.Exception.Message)"
        }
    }
    $script:ChocoCache = $map
    return $map
}

function Test-ChocoPackageInstalled {
    # A package counts as present if Chocolatey knows about it under its own name or
    # the '.install' variant (nodejs installs as nodejs.install), or - importantly -
    # if the command it provides already resolves, since plenty of machines have git
    # or python installed outside Chocolatey and reinstalling would be wrong.
    param([string]$Package, [string]$Probe)
    $installed = Get-ChocoInstalled
    $key = $Package.ToLower()
    foreach ($candidate in @($key, "$key.install")) {
        if ($installed.ContainsKey($candidate)) {
            return [pscustomobject]@{ Present = $true; How = "choco package '$candidate' $($installed[$candidate])" }
        }
    }
    if ($Probe) {
        $cmd = Get-Command $Probe -ErrorAction SilentlyContinue
        if ($cmd) {
            return [pscustomobject]@{ Present = $true; How = "'$Probe' already resolves at $($cmd.Source)" }
        }
    }
    return [pscustomobject]@{ Present = $false; How = $null }
}

$script:MarketplaceCache = $null
function Get-ClaudeMarketplaces {
    param([switch]$Refresh)
    if ($null -ne $script:MarketplaceCache -and -not $Refresh) { return $script:MarketplaceCache }
    $list = @()
    if (Test-ClaudeAvailable) {
        try {
            $raw = claude plugin marketplace list --json
            $records = $null
            if ($raw) { $records = Invoke-SharedListing 'marketplaces' $raw }
            if ($null -ne $records) {
                $list = @($records | ForEach-Object { [pscustomobject]@{ name = $_[1]; repo = $_[2] } })
                $raw = $null
            }
            # 5.1's ConvertFrom-Json writes a JSON array as ONE object, so @() alone
            # holds the array, not its entries; ForEach-Object unrolls it.
            if ($raw) { $list = @($raw | ConvertFrom-Json | ForEach-Object { $_ }) }
        } catch {
            Write-Warn2 "Could not read marketplace list: $($_.Exception.Message)"
        }
    }
    $script:MarketplaceCache = $list
    return $list
}

function Test-MarketplaceInstalled {
    # Accepts either a marketplace name ('claude-plugins-official') or the GitHub
    # 'owner/repo' it was added from - the JSON carries both, and callers have one
    # or the other depending on which command registered it.
    param([string]$Identifier)
    foreach ($m in (Get-ClaudeMarketplaces)) {
        if ($m.name -and $m.name -eq $Identifier) { return $true }
        if ($m.repo -and $m.repo -eq $Identifier) { return $true }
        # 'owner/repo' also matches a marketplace named after just the repo half
        if ($Identifier -match '/' -and $m.name -eq $Identifier.Split('/')[-1]) { return $true }
    }
    return $false
}

$script:PluginCache = $null
function Get-ClaudePlugins {
    # name -> version, keyed on the bare plugin name (ids are 'name@marketplace').
    param([switch]$Refresh)
    if ($null -ne $script:PluginCache -and -not $Refresh) { return $script:PluginCache }
    $script:PluginVerdicts = $null   # they were worked out from the old list
    $map = @{}
    if (Test-ClaudeAvailable) {
        try {
            $raw = claude plugin list --json
            $records = $null
            if ($raw) { $records = Invoke-SharedListing 'plugins' $raw }
            if ($null -ne $records) {
                # One record per name, the copies already weighed as below; '-' is no version.
                foreach ($r in $records) {
                    $version = if ($r[2] -cne '-') { $r[2] }
                    $map[$r[1].Split('@')[0]] = [pscustomobject]@{ Id = $r[1]; Version = $version; Enabled = ($r[3] -eq '1'); Marketplaces = @($r | Select-Object -Skip 4) }
                }
            } elseif ($raw) {
                # Unrolled for 5.1, as in Get-ClaudeMarketplaces: without it two or
                # more plugins read as one entry and none of them matched.
                foreach ($p in @($raw | ConvertFrom-Json | ForEach-Object { $_ })) {
                    if (-not $p.id) { continue }
                    $name = "$($p.id)".Split('@')[0]
                    # Two marketplaces can publish the same plugin, and the map is keyed
                    # on the bare name. Let an enabled copy win over a disabled one -
                    # plain last-write-wins would report 'superpowers' as disabled just
                    # because the disabled duplicate sorts later by id.
                    $bits = "$($p.id)".Split('@')
                    $mkt = if ($bits.Count -gt 1) { $bits[1] } else { '' }
                    # Every marketplace this bare name is installed from, accumulated
                    # across the duplicates the map itself collapses. The bare name is
                    # not a unique key: 'github' is published BOTH by this repo (a
                    # gh-CLI skill for branch protection) and by
                    # anthropics/claude-plugins-official (the GitHub MCP server), and
                    # Claude Code holds both at once keyed on 'name@marketplace'.
                    # Without this list Install-ClaudePlugin read one as proof the
                    # other was present and skipped it while printing "already
                    # installed" - the SKIP line IS the success path, so nothing
                    # downstream could catch it.
                    $seen = @()
                    if ($map.ContainsKey($name)) { $seen = @($map[$name].Marketplaces) }
                    if ($mkt -and ($seen -notcontains $mkt)) { $seen += $mkt }
                    if ($map.ContainsKey($name) -and $map[$name].Enabled -and -not $p.enabled) {
                        $map[$name].Marketplaces = $seen
                        continue
                    }
                    $map[$name] = [pscustomobject]@{ Id = $p.id; Version = $p.version; Enabled = $p.enabled; Marketplaces = $seen }
                }
            }
        } catch {
            Write-Warn2 "Could not read plugin list: $($_.Exception.Message)"
        }
    }
    $script:PluginCache = $map
    return $map
}

$script:McpCache = $null
function Get-ClaudeMcpServers {
    # 'claude mcp list' prints one 'name: command args' line per server. There is no
    # --json flag for it, so the name is taken off the front of each line.
    param([switch]$Refresh)
    if ($null -ne $script:McpCache -and -not $Refresh) { return $script:McpCache }
    $names = @()
    if (Test-ClaudeAvailable) {
        try {
            $raw = @(claude mcp list 2>$null)
            $records = Invoke-SharedListing 'mcp' $raw
            if ($null -ne $records) {
                $names = @($records | ForEach-Object { $_[1] })
                $raw = @()
            }
            foreach ($line in $raw) {
                if ("$line" -match '^\s*([A-Za-z0-9_.-]+)\s*:') { $names += $Matches[1] }
            }
        } catch {
            Write-Warn2 "Could not read the MCP server list: $($_.Exception.Message)"
        }
    }
    $script:McpCache = $names
    return $names
}

function Test-McpServerRegistered {
    param([string]$Name)
    return ((Get-ClaudeMcpServers) -contains $Name)
}

function Add-McpServer {
    # Detect-then-act, same contract as Add-ClaudeMarketplace. $CommandArgs is the
    # server's own command line, passed after '--' so claude does not try to parse it.
    # Pass -Url instead for a server that is already listening over HTTP, where there
    # is no command to launch and claude takes the endpoint as a positional argument.
    param(
        [string]$Name,
        [string[]]$CommandArgs,
        [string]$Url,
        [hashtable]$EnvVars,
        [hashtable]$Headers,
        [string]$Note,
        # Lets a caller that must land at a fixed scope regardless of the
        # global -InstallScope default (Add-OrRefreshMcpServer, below) reuse
        # this one 'claude mcp add' call site instead of duplicating it -
        # empty means "use the global default", exactly today's behaviour.
        [string]$Scope
    )
    if (-not (Test-ClaudeAvailable)) {
        throw "claude not found on PATH in this session - open a new shell and re-run this script."
    }
    # `claude mcp add <name> -- <cmd> <args...>` WRITES CONFIG AND NEVER INVOKES <cmd>.
    # So without this check every registration below reported "added MCP server 'x'"
    # whether or not <cmd> exists, and the run succeeded for a server that can never
    # start. Nothing in this script reads Connected/Failed back out of
    # `claude mcp list` - Get-ClaudeMcpServers takes the NAME off each line and
    # nothing else - so there was no second chance to notice.
    #
    # Checked BEFORE the already-registered skip, not after: a registration made
    # blind on an earlier run is exactly as broken as one made blind now, and
    # skipping it would print "already registered" over a server that cannot start.
    #
    # Only the launcher is checked, never the package behind it: `npx -y @scope/pkg`
    # resolves its package at first launch and asking here would mean a network call.
    #
    # The -Url form gets no such check, and that is deliberate rather than an
    # omission: those rows register an endpoint, so there is no executable whose
    # absence could be detected, and the equivalent check would make this installer's
    # success depend on the network being up at install time.
    if (-not $Url) {
        $launcher = @($CommandArgs) | Select-Object -First 1
        if ($launcher -and -not (Get-Command $launcher -ErrorAction SilentlyContinue)) {
            Write-WarnErr "not registering MCP server '$Name': its launch command '$launcher' does not resolve on PATH in this session. 'claude mcp add' records a command without running it, so registering now would report success for a server that cannot start. Install '$launcher' (the prerequisites item installs Node.js, which provides npx) and re-run."
            throw "MCP server '$Name' not registered - '$launcher' is not on PATH."
        }
    }
    if (Test-McpServerRegistered $Name) {
        Write-Skip "MCP server '$Name' already registered"
        return
    }
    $effectiveScope = if ($Scope) { $Scope } else { $InstallScope }
    if ($Url) {
        $addArgs = @('mcp', 'add', '--scope', $effectiveScope, '--transport', 'http', $Name, $Url)
        # Headers go after the URL. Used for endpoints that authenticate with a
        # bearer token rather than launching a command, e.g. the Obsidian vault
        # server's Local REST API.
        if ($Headers) {
            foreach ($k in $Headers.Keys) { $addArgs += @('--header', "${k}: $($Headers[$k])") }
        }
    } else {
        $addArgs = @('mcp', 'add', '--scope', $effectiveScope, $Name)
        if ($EnvVars) {
            foreach ($k in $EnvVars.Keys) { $addArgs += @('--env', "$k=$($EnvVars[$k])") }
        }
        $addArgs += '--'
        $addArgs += $CommandArgs
    }
    & claude @addArgs
    if ($LASTEXITCODE -ne 0) { throw "'claude mcp add $Name' failed - see the output above." }
    Get-ClaudeMcpServers -Refresh | Out-Null
    $script:Summary.Installed++
    Write-Ok "added MCP server '$Name'"
    if ($Note) { Write-Ok $Note }
}

function Get-McpRegistrationCommand {
    # Full 'cmd arg arg...' string 'claude mcp get <name>' reports for an
    # already-registered server, or $null when it cannot be read or parsed.
    # 'claude mcp list' (Get-ClaudeMcpServers) only gives the name - this is
    # the only way to compare an existing registration's command/args against
    # the exact form a row requires. $null is its own value here, never read
    # as a match or a mismatch.
    param([string]$Name)
    if (-not (Test-ClaudeAvailable)) { return $null }
    try {
        $out = (claude mcp get $Name 2>$null) -join "`n"
    } catch {
        return $null
    }
    if ($LASTEXITCODE -ne 0) { return $null }
    $cmd = $null; $cargs = $null
    foreach ($line in ($out -split "`n")) {
        if ($line -match '^\s*Command:\s*(.*)$') { $cmd = $Matches[1].Trim() }
        if ($line -match '^\s*Args:\s*(.*)$') { $cargs = $Matches[1].Trim() }
    }
    if (-not $cmd) { return $null }
    return ("$cmd $cargs").Trim()
}

function Add-OrRefreshMcpServer {
    # Same detect-then-act contract as Add-McpServer, but for a row that must
    # land at a fixed scope regardless of the global -InstallScope default,
    # and that must notice when an earlier run (or a hand-added registration)
    # left different command/args behind rather than trusting the registered
    # name alone - Add-McpServer's plain 'already registered' skip treats any
    # registration under the name as current, which is exactly wrong once the
    # required flags change. The actual 'claude mcp add' still happens inside
    # Add-McpServer itself (via its own -Scope parameter) rather than here, so
    # this is not a second call site for it.
    param(
        [string]$Scope,
        [string]$Name,
        [string[]]$CommandArgs,
        [string]$Note
    )
    if (-not (Test-ClaudeAvailable)) {
        throw "claude not found on PATH in this session - open a new shell and re-run this script."
    }
    $launcher = @($CommandArgs) | Select-Object -First 1
    if ($launcher -and -not (Get-Command $launcher -ErrorAction SilentlyContinue)) {
        Write-WarnErr "not registering MCP server '$Name': its launch command '$launcher' does not resolve on PATH in this session. 'claude mcp add' records a command without running it, so registering now would report success for a server that cannot start."
        throw "MCP server '$Name' not registered - '$launcher' is not on PATH."
    }
    $required = ($CommandArgs -join ' ').Trim()
    if (Test-McpServerRegistered $Name) {
        $current = Get-McpRegistrationCommand -Name $Name
        if ($null -eq $current) {
            Write-Skip "MCP server '$Name' already registered (could not read its command/args back from 'claude mcp get' to compare against the required form)"
            return
        }
        if ($current -eq $required) {
            Write-Skip "MCP server '$Name' already registered with the required form"
            return
        }
        if ($NonInteractive -or $All -or $Select) {
            Write-Warn2 "MCP server '$Name' is registered as '$current', not the required '$required' - outdated registration left; run with -Select web-testing interactively to be asked to migrate it."
            return
        }
        Write-Host ""
        Write-Host "  MCP server '$Name' is already registered as:" -ForegroundColor Yellow
        Write-Host "    $current" -ForegroundColor DarkGray
        Write-Host "  This row requires:" -ForegroundColor Yellow
        Write-Host "    $required" -ForegroundColor DarkGray
        $answer = "$(Read-Host "  Remove and re-register '$Name' with the required form? [y/N]")".Trim()
        if ($answer -match '^(?i)y(es)?$') {
            try { claude mcp remove $Name 2>&1 | Out-Null } catch { }
            Get-ClaudeMcpServers -Refresh | Out-Null
        } else {
            Write-Skip "leaving the existing registration for '$Name' as it is"
            return
        }
    }
    Add-McpServer -Name $Name -CommandArgs $CommandArgs -Scope $Scope -Note $Note
}

function Get-ClaudeSkillsDir {
    # Some things (the 'skills' CLI, task-observer) install as plain user-level skills
    # rather than as Claude Code plugins, so they never show up in 'claude plugin list' -
    # detection for those is a filesystem check against the user-level skills directory.
    return (Join-Path (Get-ClaudeConfigRoot) 'skills')
}

function Test-UserSkillInstalled {
    param([string]$Name)
    return (Test-Path (Join-Path (Join-Path (Get-ClaudeSkillsDir) $Name) 'SKILL.md'))
}

# --- Install wrappers (detect, then act) -------------------------------------

function Add-ClaudeMarketplace {
    param([string]$Source, [string]$Name)
    $probe = if ($Name) { $Name } else { $Source }
    if (Test-MarketplaceInstalled $probe) {
        Write-Skip "marketplace '$probe' already registered"
        if (-not $NoUpdate) {
            $mp = (Get-ClaudeMarketplaces) | Where-Object { $_.name -eq $probe -or $_.repo -eq $probe } | Select-Object -First 1
            if ($mp -and $mp.name) {
                claude plugin marketplace update $mp.name | Out-Null
                Write-Ok "refreshed marketplace metadata for '$($mp.name)'"
            }
        }
        return
    }
    claude plugin marketplace add $Source --scope $InstallScope
    # $ErrorActionPreference = 'Stop' does not apply to native commands, so a failed
    # 'claude' invocation has to be caught on its exit code or it is reported as OK.
    if ($LASTEXITCODE -ne 0) { throw "'claude plugin marketplace add $Source' failed - see the output above." }
    Get-ClaudeMarketplaces -Refresh | Out-Null
    $script:Summary.Installed++
    Write-Ok "added marketplace '$Source'"
}

# --- Detection: what a marketplace clone and an installed plugin were built from ---
# A re-run used to spend one 'claude plugin update' spawn per plugin: 25 of this repo's
# skills meant 25 CLI launches that each re-checked the same marketplace and found
# nothing to do. Claude Code already records, per installed plugin, the marketplace
# commit it was installed from, and Add-ClaudeMarketplace has just re-cloned that
# marketplace. When the two SHAs match there is nothing to update and the spawn can be
# skipped outright. Everything below is a file read; any failure reports "cannot tell",
# which Install-ClaudePlugin treats as "ask the CLI" so the slow path is still there.
$script:InstalledShaCache = $null
function Get-InstalledPluginShas {
    # 'name@marketplace' -> the marketplace commit that copy was installed from.
    if ($null -ne $script:InstalledShaCache) { return $script:InstalledShaCache }
    $map = @{}
    $file = Join-Path (Join-Path (Get-ClaudeConfigRoot) 'plugins') 'installed_plugins.json'
    if (Test-Path $file) {
        try {
            $data = Get-Content -Raw -Path $file | ConvertFrom-Json
            if ($data.plugins) {
                foreach ($entry in $data.plugins.PSObject.Properties) {
                    foreach ($copy in @($entry.Value)) {
                        if ($copy.gitCommitSha -and -not $map.ContainsKey($entry.Name)) {
                            $map[$entry.Name] = "$($copy.gitCommitSha)"
                        }
                    }
                }
            }
        } catch {
            # An unreadable or reshaped state file just means "cannot tell".
        }
    }
    $script:InstalledShaCache = $map
    return $map
}

# Where a marketplace's checkout actually lives. Usually
# '<config>/plugins/marketplaces/<name>', but a marketplace added from a local path is
# used in place and Claude Code records that in known_marketplaces.json, so read the
# recorded location and only fall back to the conventional one.
$script:MarketplaceDirCache = $null
function Get-MarketplaceDir {
    param([string]$Marketplace)
    if ($null -eq $script:MarketplaceDirCache) {
        $map = @{}
        $file = Join-Path (Join-Path (Get-ClaudeConfigRoot) 'plugins') 'known_marketplaces.json'
        if (Test-Path $file) {
            try {
                $data = Get-Content -Raw -Path $file | ConvertFrom-Json
                foreach ($entry in $data.PSObject.Properties) {
                    if ($entry.Value.installLocation) { $map[$entry.Name] = "$($entry.Value.installLocation)" }
                }
            } catch { }
        }
        $script:MarketplaceDirCache = $map
    }
    if ($Marketplace -and $script:MarketplaceDirCache.ContainsKey($Marketplace)) {
        return $script:MarketplaceDirCache[$Marketplace]
    }
    return (Join-Path (Join-Path (Join-Path (Get-ClaudeConfigRoot) 'plugins') 'marketplaces') $Marketplace)
}

# Cached per marketplace - all of this repo's skills share one. A marketplace whose SHA
# cannot be read is remembered as '' so it is not re-probed once per plugin.
$script:MarketplaceShaCache = @{}
function Get-MarketplaceHeadSha {
    param([string]$Marketplace)
    if (-not $Marketplace) { return '' }
    if ($script:MarketplaceShaCache.ContainsKey($Marketplace)) {
        return $script:MarketplaceShaCache[$Marketplace]
    }
    $sha = ''
    $dir = Get-MarketplaceDir $Marketplace
    if ((Get-Command git -ErrorAction SilentlyContinue) -and (Test-Path (Join-Path $dir '.git'))) {
        try {
            $out = git -C $dir rev-parse HEAD 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) { $sha = "$out".Trim() }
        } catch { }
    }
    $script:MarketplaceShaCache[$Marketplace] = $sha
    return $sha
}

# name -> declared version and source path, read once per marketplace from the clone's
# own marketplace.json. The version fills the in-memory plugin cache after an install
# without paying for another 'claude plugin list --json'; the source path is what the
# drift check diffs.
$script:MarketplaceCatalogCache = @{}
function Get-MarketplaceCatalog {
    param([string]$Marketplace)
    if (-not $script:MarketplaceCatalogCache.ContainsKey($Marketplace)) {
        $map = @{}
        $file = Join-Path (Join-Path (Get-MarketplaceDir $Marketplace) '.claude-plugin') 'marketplace.json'
        if (Test-Path $file) {
            try {
                foreach ($p in @((Get-Content -Raw -Path $file | ConvertFrom-Json).plugins)) {
                    if (-not $p.name) { continue }
                    # 'source' is only useful when it is a path inside the checkout; an
                    # entry may instead carry an object (a git URL elsewhere), which is
                    # left empty so the drift check reports "cannot tell".
                    $src = ''
                    if ($p.source -is [string]) { $src = "$($p.source)" -replace '^\./', '' }
                    $map["$($p.name)"] = [pscustomobject]@{
                        Version = if ($p.version) { "$($p.version)" } else { 'unknown' }
                        Source  = $src
                    }
                }
            } catch { }
        }
        $script:MarketplaceCatalogCache[$Marketplace] = $map
    }
    return $script:MarketplaceCatalogCache[$Marketplace]
}

function Get-MarketplacePluginVersion {
    param([string]$Marketplace, [string]$Name)
    if (-not $Marketplace) { return 'unknown' }
    $e = (Get-MarketplaceCatalog $Marketplace)[$Name]
    if ($e -and $e.Version) { return $e.Version }
    return 'unknown'
}

function Get-MarketplacePluginSource {
    param([string]$Marketplace, [string]$Name)
    if (-not $Marketplace) { return '' }
    $e = (Get-MarketplaceCatalog $Marketplace)[$Name]
    if ($e) { return $e.Source }
    return ''
}

function Test-PluginSourceChanged {
    # Did this plugin's own files change between two marketplace commits? Any commit in
    # the marketplace moves HEAD, so without this an unrelated edit anywhere in the repo
    # would drag every plugin in it back onto the slow path. Returns 'changed', 'same',
    # or 'unknown' (no git, a shallow clone, or a commit a force-push pruned).
    #
    # Both preference variables are shadowed function-locally (PowerShell restores them
    # on return): a non-zero native exit under $PSNativeCommandUseErrorActionPreference,
    # or a stderr line under $ErrorActionPreference = 'Stop', becomes a *terminating*
    # error. 'git diff --quiet' exits 1 for "there are differences", which is the drift
    # case itself - the whole reason this function exists - so a throw there would take
    # the installer down on exactly the input it is meant to detect.
    param([string]$Marketplace, [string]$OldSha, [string]$NewSha, [string]$Source)
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    if (-not $Source) { return 'unknown' }
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { return 'unknown' }
    $dir = Get-MarketplaceDir $Marketplace
    if (-not (Test-Path (Join-Path $dir '.git'))) { return 'unknown' }
    try {
        foreach ($sha in @($OldSha, $NewSha)) {
            git -C $dir cat-file -e "$sha^{commit}" 2>&1 | Out-Null
            if ($LASTEXITCODE -ne 0) { return 'unknown' }
        }
        # 'git diff --quiet -- <path>' also exits 0 when the pathspec matches nothing,
        # which is indistinguishable from "unchanged" - so a plugin whose declared source
        # is not a real path in the clone would read as current forever. Check first.
        git -C $dir cat-file -e "${NewSha}:${Source}" 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { return 'unknown' }
        git -C $dir diff --quiet $OldSha $NewSha -- $Source 2>&1 | Out-Null
        switch ($LASTEXITCODE) {
            0       { return 'same' }
            1       { return 'changed' }
            default { return 'unknown' }
        }
    } catch {
        return 'unknown'
    }
}

function Invoke-ForcePluginRefresh {
    # The only way to make Claude Code re-copy a plugin whose files changed upstream but
    # whose declared version did not: uninstall and install again. '-KeepData' leaves the
    # plugin's persistent data directory alone, so this costs the user nothing beyond the
    # two CLI calls. Only ever reached with -ForceRefresh.
    #
    # Both preference variables are shadowed function-locally for the same reason as
    # Test-PluginSourceChanged: this inspects $LASTEXITCODE itself, so a native failure
    # must come back as an exit code rather than a terminating error.
    param([string]$Spec)
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        claude plugin uninstall $Spec --keep-data --scope $InstallScope 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Warn2 "could not uninstall '$Spec' to force a refresh - leaving the stale copy in place."
            return $false
        }
        # The install is deliberately NOT redirected, exactly as Install-ClaudePlugin
        # runs it: the CLI refuses a plugin whose marketplace declares an install command
        # when stdout is not a TTY, so swallowing the output here could fail the reinstall
        # of a plugin this function has already uninstalled.
        claude plugin install $Spec --scope $InstallScope
        if ($LASTEXITCODE -ne 0) {
            Write-Warn2 "'$Spec' was uninstalled but reinstalling it failed - run 'claude plugin install $Spec' by hand."
            return $false
        }
    } catch {
        Write-Warn2 "forcing a refresh of '$Spec' failed ($($_.Exception.Message)) - run 'claude plugin install $Spec' by hand."
        return $false
    }
    return $true
}

function Add-PluginToCache {
    # Record a just-installed plugin in the in-memory cache instead of reloading the
    # whole list. 'claude plugin install' enables what it installs, so the copy is live -
    # and trusting that is more accurate than re-reading, since a freshly installed
    # plugin can still read as disabled in 'claude plugin list --json' (see
    # Enable-ClaudePlugin).
    param([string]$Spec, [string]$Version)
    $name = $Spec.Split('@')[0]
    $cache = Get-ClaudePlugins
    $bits = $Spec.Split('@')
    $seen = @()
    if ($cache.ContainsKey($name)) { $seen = @($cache[$name].Marketplaces) }
    if ($bits.Count -gt 1 -and ($seen -notcontains $bits[1])) { $seen += $bits[1] }
    $cache[$name] = [pscustomobject]@{ Id = $Spec; Version = $Version; Enabled = $true; Marketplaces = $seen }
    $script:PluginVerdicts = $null
}

function Enable-ClaudePlugin {
    # $Spec is 'name@marketplace'. For a plugin that was ALREADY installed before this
    # run: one switched off in settings.json is installed, at the right scope, and
    # completely inert - none of its skills or hooks are visible.
    #
    # Deliberately NOT called after a fresh install. 'claude plugin install' enables what
    # it installs, and on a new machine the just-installed plugin can still read as
    # disabled in 'claude plugin list --json' - so calling it there tried to enable every
    # plugin in the run and turned a benign "already enabled at user scope" into 18
    # failed steps.
    #
    # Never throws. Both preference variables are shadowed function-locally (PowerShell
    # restores them on return) because a native stderr line under
    # $ErrorActionPreference = 'Stop' - or any non-zero exit when
    # $PSNativeCommandUseErrorActionPreference is $true - becomes a *terminating* error.
    # That is what turned this into 18 failed steps, and the throw preempted any attempt
    # to inspect the command's own output.
    #
    # Success is judged from 'claude plugin list --json', not from the CLI's message:
    # 'claude plugin enable' reports "is already enabled at user scope" even for a plugin
    # that does not exist, so the text cannot tell success from failure. The plugin list
    # can.
    param([string]$Spec)
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    $name = $Spec.Split('@')[0]
    $existing = (Get-ClaudePlugins)[$name]
    if (-not $existing) { return }      # not installed - nothing to enable
    if ($existing.Enabled) { return }   # already live
    foreach ($target in @($Spec, $name)) {
        try { claude plugin enable $target --scope $InstallScope 2>&1 | Out-Null } catch { }
        if ((Get-ClaudePlugins -Refresh)[$name].Enabled) {
            Write-Ok "plugin '$name' is enabled (--scope $InstallScope)"
            return
        }
    }
    Write-Warn2 "plugin '$name' may be installed but disabled - run '/plugin' and enable it by hand."
}

# --- What to do with a wanted plugin ------------------------------------------
# One verdict per plugin, from installer_state.py or, without it, Get-OwnPluginVerdict:
#   install, alongside   Arg is the version its marketplace declares
#   off, current, update
#   compare              Arg is the installed commit, Source its path in the marketplace
#   blocked              Arg is the reason Get-LspPluginConflict spells out
$script:PluginWanted = @()       # what Install-Group is installing, asked in one call
$script:PluginVerdicts = $null   # the answers; $false after a refusal, until the list changes

function Get-SharedPluginVerdict {
    # The shared core's verdict, or $null for the installer's own.
    param([string]$Spec)
    $ErrorActionPreference = 'Continue'   # as in Install-ClaudePlugin: git may write to stderr
    $PSNativeCommandUseErrorActionPreference = $false
    $installed = Get-ClaudePlugins   # first: loading the list drops the answers
    if ($script:PluginVerdicts -is [bool]) { return $null }
    if ($script:PluginVerdicts -and $script:PluginVerdicts.ContainsKey($Spec)) {
        return $script:PluginVerdicts[$Spec]
    }
    if (-not (Find-SharedCore 'installer_state.py')) { return $null }
    $script:PluginVerdicts = $false
    $specs = @(if ($script:PluginWanted -contains $Spec) { $script:PluginWanted } else { $Spec })
    $request = @(foreach ($name in $installed.Keys) {
        (@('held', $name) + @($installed[$name].Marketplaces | Where-Object { $_ })) -join "`t"
    })
    $seen = @()
    foreach ($wanted in $specs) {
        $request += "want`t$wanted"
        $mkt = if ($wanted -match '@') { $wanted.Substring($wanted.IndexOf('@') + 1) } else { '' }
        if (-not $mkt -or $seen -contains $mkt) { continue }
        $seen += $mkt
        $sha = Get-MarketplaceHeadSha $mkt
        if ($sha) { $request += "head`t$mkt`t$sha" }
    }
    $flags = @((-not $NoUpdate), [bool](Get-Command pwsh -ErrorAction SilentlyContinue), (Test-IsWindowsHost))
    $more = @("$(Get-ClaudeConfigRoot)".TrimEnd('\', '/')) + @($flags | ForEach-Object { "$([int][bool]$_)" })
    $records = Invoke-SharedListing 'plan' ($request + 'end') $more
    if ($null -eq $records) { return $null }
    $answers = @{}
    foreach ($r in $records) {
        $answers[$r[1]] = [pscustomobject]@{ Code = $r[2]; Arg = $r[3]; Source = $r[4] }
    }
    if (-not $answers.ContainsKey($Spec)) { return $null }
    $script:PluginVerdicts = $answers
    return $answers[$Spec]
}

function Get-OwnPluginVerdict {
    param([string]$Spec)
    $name = $Spec.Split('@')[0]
    $wantMkt = if ($Spec -match '@') { $Spec.Substring($Spec.IndexOf('@') + 1) } else { '' }
    $verdict = [pscustomobject]@{ Code = 'update'; Arg = ''; Source = '' }
    $existing = (Get-ClaudePlugins)[$name]
    # A spec naming one marketplace used to be satisfied by a plugin installed from a
    # different one - so adding 'github@claude-plugins-official' to a machine that
    # already has this repo's own 'github' skill printed "plugin 'github' already
    # installed" and installed nothing. An empty $wantMkt keeps the old bare-name
    # behaviour, which is what every spec without an '@' relies on.
    if ($existing -and $wantMkt -and (@($existing.Marketplaces) -notcontains $wantMkt)) {
        $verdict.Code = 'alongside'
    } elseif (-not $existing) {
        $verdict.Code = 'install'
    } elseif ($NoUpdate) {
        $verdict.Code = 'off'
    } elseif ($wantMkt) {
        # Claude Code records the marketplace commit each installed copy came from, and
        # Add-ClaudeMarketplace has just re-cloned that marketplace. Comparing the two
        # SHAs answers "is there anything to update?" from two file reads instead of a
        # CLI launch - the whole reason a re-run of the 25-skill item finishes in
        # seconds rather than minutes. Anything unreadable leaves both empty, and the
        # slow path runs exactly as it always did.
        $headSha = Get-MarketplaceHeadSha $wantMkt
        $oldSha = (Get-InstalledPluginShas)[$Spec]
        if ($headSha -and $oldSha) {
            if ($headSha -eq $oldSha) {
                $verdict.Code = 'current'
            } else {
                $verdict.Code = 'compare'
                $verdict.Arg = $oldSha
                $verdict.Source = Get-MarketplacePluginSource $wantMkt $name
            }
        }
    }
    if ($verdict.Code -in 'install', 'alongside') {
        $verdict.Arg = Get-MarketplacePluginVersion $wantMkt $name
    }
    return $verdict
}

function Get-PluginUpdateOutcome {
    # What 'claude plugin update' did: updated, refreshed, reinstall, stale or current.
    # $Drift is Test-PluginSourceChanged's answer, $HeadSha the marketplace's commit.
    param([string]$Spec, $Before, $After, [string]$Drift, [string]$HeadSha)
    # The commits read before the update are out of date where the files changed.
    if ($Drift -eq 'changed' -and $After -eq $Before) { $script:InstalledShaCache = $null }
    $request = @("spec`t$Spec", "changed`t$([int]($Drift -eq 'changed'))")
    if ($Before) { $request += "before`t$Before" }
    if ($After) { $request += "after`t$After" }
    if ($HeadSha) { $request += "head`t$HeadSha" }
    $more = @("$(Get-ClaudeConfigRoot)".TrimEnd('\', '/'), "$([int][bool]$ForceRefresh)")
    $records = Invoke-SharedListing 'after' ($request + 'end') $more
    if ($null -ne $records -and $records.Count -eq 1) { return $records[0][1] }
    if ($After -ne $Before) { return 'updated' }
    if ($Drift -ne 'changed') { return 'current' }
    if ((Get-InstalledPluginShas)[$Spec] -eq $HeadSha) { return 'refreshed' }
    if ($ForceRefresh) { return 'reinstall' }
    return 'stale'
}

function Install-ClaudePlugin {
    # $Spec is 'name@marketplace'. Detection is on the bare name, so a plugin already
    # installed from the SAME marketplace counts as present and is not duplicated -
    # but one installed from a DIFFERENT marketplace no longer does, because the same
    # bare name can belong to two unrelated plugins. See Get-ClaudePlugins.
    #
    # Both preference variables are shadowed function-locally, as everywhere else on
    # this path: this function reads $LASTEXITCODE to decide whether an update failed
    # (documented as "not fatal"), and a terminating error there would skip the whole
    # drift branch below instead.
    param([string]$Spec)
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    $name = $Spec.Split('@')[0]
    $wantMkt = if ($Spec -match '@') { $Spec.Substring($Spec.IndexOf('@') + 1) } else { '' }
    $existing = (Get-ClaudePlugins)[$name]
    $verdict = Get-SharedPluginVerdict $Spec
    if (-not $verdict -or $verdict.Code -eq 'blocked') { $verdict = Get-OwnPluginVerdict $Spec }
    if ($verdict.Code -eq 'alongside') {
        Write-Warn2 "plugin '$name' is installed from $((@($existing.Marketplaces) | Where-Object { $_ }) -join ', '), not from '$wantMkt' - two marketplaces publish different plugins under this one bare name. Installing '$Spec' alongside it."
        $existing = $null
    }
    if ($existing) {
        if ($verdict.Code -eq 'off') {
            Write-Skip "plugin '$name' already installed ($($existing.Id), version $($existing.Version))"
            Enable-ClaudePlugin $Spec
            return
        }
        $before = $existing.Version
        $headSha = ''; $drift = 'unknown'
        if ($verdict.Code -eq 'compare') {
            # The marketplace has moved, but that says nothing about *this* plugin: one
            # commit anywhere in the repo moves HEAD for every plugin it publishes. Ask
            # git whether this plugin's own files changed before paying for the CLI.
            $headSha = Get-MarketplaceHeadSha $wantMkt
            $drift = Test-PluginSourceChanged $wantMkt $verdict.Arg $headSha $verdict.Source
        }
        if ($verdict.Code -eq 'current' -or $drift -eq 'same') {
            Write-Skip "plugin '$name' already current (version $before)"
            Enable-ClaudePlugin $Spec
            return
        }
        # The fully qualified 'name@marketplace' is what 'claude plugin update' wants:
        # a bare name is rejected with 'Plugin "<name>" not found', which made every
        # update in a re-run fail and print a warning that read like a real problem.
        $target = if ($Spec -match '@') { $Spec } else { $name }
        claude plugin update $target | Out-Null
        # A failed *update* is not fatal - the plugin is already installed and usable,
        # and 'claude plugin update' legitimately fails when the marketplace it came
        # from has moved on. Report it and carry on; a failed *install* still throws.
        if ($LASTEXITCODE -ne 0) {
            Write-Warn2 "'claude plugin update $target' failed - keeping the installed version."
            Enable-ClaudePlugin $Spec
            return
        }
        $after = (Get-ClaudePlugins -Refresh)[$name].Version
        $outcome = Get-PluginUpdateOutcome $Spec $before $after $drift $headSha
        if ($outcome -eq 'updated') {
            $script:Summary.Updated++
            Write-Ok "plugin '$name' updated $before -> $after"
            Enable-ClaudePlugin $Spec
            return
        }
        # Content drift: this plugin's files changed upstream and the update did not
        # take. 'claude plugin update' decides by declared version, so a marketplace
        # that edits a plugin without bumping its version leaves every installed copy
        # silently stale - the CLI cheerfully reports "already at the latest version"
        # and copies nothing. Say so plainly rather than reporting it as current.
        if ($outcome -eq 'refreshed') {
            $script:Summary.Updated++
            Write-Ok "plugin '$name' refreshed (version $after, marketplace moved to $($headSha.Substring(0, [Math]::Min(7, $headSha.Length))))"
        } elseif ($outcome -eq 'reinstall') {
            # Invoke-ForcePluginRefresh uninstalls before installing, so a failure
            # here can leave the plugin *gone*, not merely stale. It says which half
            # failed; throwing fails the step so the run does not end with "All
            # steps completed".
            if (-not (Invoke-ForcePluginRefresh $Spec)) {
                throw "could not force-refresh '$Spec' - see the warning above."
            }
            Get-ClaudePlugins -Refresh | Out-Null
            $script:InstalledShaCache = $null
            $script:Summary.Updated++
            Write-Ok "plugin '$name' reinstalled to pick up changed files (version $after, unbumped)"
            return
        } elseif ($outcome -eq 'stale') {
            Write-Warn2 "plugin '$name' changed in its marketplace but still declares version $after, so 'claude plugin update' copied nothing - the installed copy is stale. Ask the marketplace to bump the version, or re-run with -ForceRefresh to reinstall it."
        } else {
            Write-Skip "plugin '$name' already current (version $after)"
        }
        Enable-ClaudePlugin $Spec
        return
    }
    claude plugin install $Spec --scope $InstallScope
    if ($LASTEXITCODE -ne 0) { throw "'claude plugin install $Spec' failed - see the output above." }
    # Add the new plugin to the in-memory cache rather than reloading the whole list:
    # a fresh run installs 25+ plugins, and 'claude plugin list --json' after each one
    # was a second CLI spawn per plugin that nothing in this run reads differently.
    Add-PluginToCache $Spec $verdict.Arg
    $script:Summary.Installed++
    Write-Ok "installed plugin '$Spec'"
    # No Enable-ClaudePlugin here: 'claude plugin install' already enabled it. See the
    # comment on that function for why calling it on this path breaks a fresh machine.
}

# --- Install catalog and menu -------------------------------------------------
# One ordered entry per selectable item. 'Key' is what the rest of the script tests
# with Test-Selected; 'Default' is what [D] (and -NonInteractive) picks, chosen to
# match the prompt defaults this script used before it had a menu.
$script:Catalog = @(
    [pscustomobject]@{ Key = 'prereqs';           Default = $true;  Name = 'Prerequisites: Chocolatey + git, awscli, nodejs, python (needs Administrator)' }
    [pscustomobject]@{ Key = 'cli';               Default = $true;  Name = 'Claude Code CLI (@anthropic-ai/claude-code) + PATH export + update check' }
    [pscustomobject]@{ Key = 'own-skills';        Default = $true;  Name = "This repo's marketplace + its skills" }
    [pscustomobject]@{ Key = 'team';              Default = $true;  Name = 'Team plugins: superpowers, frontend-design, excalidraw-generator, github' }
    [pscustomobject]@{ Key = 'find-skills';       Default = $true;  Name = 'find-skills skill (vercel-labs/skills)' }
    [pscustomobject]@{ Key = 'community';         Default = $true;  Name = 'Community marketplaces + plugins (adhd-output-style, azure-tools, voltagent, taste-skill, ...)' }
    [pscustomobject]@{ Key = 'claude-code-setup'; Default = $true;  Name = 'claude-code-setup plugin (anthropics/claude-plugins-official)' }
    [pscustomobject]@{ Key = 'task-observer';     Default = $true;  Name = 'task-observer skill (rebelytics/one-skill-to-rule-them-all)' }
    [pscustomobject]@{ Key = 'aws-mcp';           Default = $false; Name = 'MCP server: AWS (awslabs.aws-api-mcp-server)' }
    [pscustomobject]@{ Key = 'azure-mcp';         Default = $false; Name = 'MCP server: Azure (@azure/mcp)' }
    [pscustomobject]@{ Key = 'web-testing';       Default = $true;  Name = 'Web testing: Playwright (@playwright/test + axe-core) + MCP + Test Agents - project-local, needs Node >= 20.19' }
    [pscustomobject]@{ Key = 'obsidian-mcp';      Default = $false; Name = 'MCP server: Obsidian vault server (Local REST API over an SSH tunnel)' }
    [pscustomobject]@{ Key = 'supabase';          Default = $false; Name = 'Supabase plugin (supabase@claude-plugins-official)' }
    [pscustomobject]@{ Key = 'context7';          Default = $false; Name = 'Context7 up-to-date library docs (npx ctx7 setup)' }
    [pscustomobject]@{ Key = 'skillui';           Default = $false; Name = 'SkillUI (npm) + Playwright/Chromium - extract a design system from a URL' }
    [pscustomobject]@{ Key = 'strix';             Default = $false; Name = 'Strix AI pentesting CLI (needs Docker + an LLM API key)' }
    [pscustomobject]@{ Key = 'obsidian';          Default = $false; Name = 'Obsidian desktop + claude-obsidian + obsidian-skills plugins' }
    [pscustomobject]@{ Key = 'repo-plugins';      Default = $false; Name = "This repo's plugins: angular-lsp, bash-lsp, crew, css-lsp, gizmoduck, localgpu, obsidian-vault, powershell-lsp, pwsh-lsp, rule-of-two, sql-lsp, terraform-lsp (agents, hooks)" }
    [pscustomobject]@{ Key = 'graphify';          Default = $false; Name = 'graphify code graph (uv tool install graphifyy; per-repo, not global)' }
    [pscustomobject]@{ Key = 'ms-mcp';            Default = $false; Name = 'Microsoft MCP servers (mcp-servers/): Graph, Intune, Office 365 user/admin - needs az login or tenant credentials' }
    [pscustomobject]@{ Key = 'aws-docs-mcp';      Default = $false; Name = 'MCP server: AWS Knowledge (docs + API refs, hosted by AWS, no credentials)' }
    [pscustomobject]@{ Key = 'aws-pricing-mcp';   Default = $false; Name = 'MCP server: AWS Pricing (Price List API - needs AWS creds with pricing:*)' }
    [pscustomobject]@{ Key = 'ms-learn-mcp';      Default = $false; Name = 'MCP server: Microsoft Learn (Azure, SharePoint and Power Automate docs, no credentials)' }
    [pscustomobject]@{ Key = 'perplexity-mcp';    Default = $false; Name = 'MCP server: Perplexity (web-grounded search for the web-research skill - needs an API key)' }
    [pscustomobject]@{ Key = 'lsp-plugins';       Default = $false; Name = 'LSP plugins: csharp, pyright, typescript (claude-plugins-official) + angular, bash, css, powershell, sql, terraform (this repo), with their language servers' }
    [pscustomobject]@{ Key = 'stack-tools';       Default = $false; Name = 'Stack tooling: tflint, ruff, sqlfluff (uv), shellcheck, PSScriptAnalyzer (Windows PowerShell 5.1 and 7; pwsh only on non-Windows)' }
    [pscustomobject]@{ Key = 'skill-sets';        Default = $true;  Name = 'Skill sets: AWS (5 plugins), Terraform + Packer (HashiCorp), Fortinet + Cisco Meraki (Servosity)' }
)

$script:Selected = @{}
function Test-Selected { param([string]$Key) return [bool]$script:Selected[$Key] }

function Expand-SelectionSpec {
    # '1,3,7-9' -> the matching catalog keys. Item keys are accepted too, so
    # -Select 'strix,obsidian' works without counting rows in the menu.
    param([string]$Spec)
    $keys = @()
    foreach ($token in ($Spec -split '[,\s]+' | Where-Object { $_ })) {
        if ($token -match '^(\d+)\s*-\s*(\d+)$') {
            foreach ($n in [int]$Matches[1]..[int]$Matches[2]) {
                if ($n -ge 1 -and $n -le $script:Catalog.Count) { $keys += $script:Catalog[$n - 1].Key }
            }
        } elseif ($token -match '^\d+$') {
            $n = [int]$token
            if ($n -ge 1 -and $n -le $script:Catalog.Count) {
                $keys += $script:Catalog[$n - 1].Key
            } else {
                Write-Warn2 "ignoring out-of-range menu number '$token'"
            }
        } else {
            $hit = $script:Catalog | Where-Object { $_.Key -eq $token.ToLower() } | Select-Object -First 1
            if ($hit) { $keys += $hit.Key } else { Write-Warn2 "ignoring unknown menu item '$token'" }
        }
    }
    return $keys
}

# --- This repo's individual skills ---------------------------------------------
# Keep in sync with .claude-plugin/marketplace.json. Everything is on by default:
# picking a subset is the exception, and a fresh machine wants the lot.
$script:SkillCatalog = @(
    [pscustomobject]@{ Key = 'aws-opensearch';          Selected = $true; Name = 'aws-opensearch          - AWS OpenSearch: health, shards, reindex, ISM, snapshots' }
    [pscustomobject]@{ Key = 'bitbucket';               Selected = $true; Name = 'bitbucket               - Bitbucket Cloud: git auth, PRs, pipelines, REST API' }
    [pscustomobject]@{ Key = 'checkpoint-email';        Selected = $true; Name = 'checkpoint-email        - Check Point Email Security: phishing triage, quarantine' }
    [pscustomobject]@{ Key = 'cisco-meraki';            Selected = $true; Name = 'cisco-meraki            - Meraki Dashboard API: inventory, events, config changes' }
    [pscustomobject]@{ Key = 'cloudflare';              Selected = $true; Name = 'cloudflare              - Cloudflare v4: DNS, WAF, cache, Workers, Zero Trust' }
    [pscustomobject]@{ Key = 'config-tuneup';           Selected = $true; Name = 'config-tuneup           - Audit a slow Claude Code setup: dupes, hooks, context' }
    [pscustomobject]@{ Key = 'doc-builder';             Selected = $true; Name = 'doc-builder             - Reports + SOPs -> DOCX/PDF via Word or LibreOffice, brand pack sets the style' }
    [pscustomobject]@{ Key = 'drata';                   Selected = $true; Name = 'drata                   - Drata: controls, monitors, evidence, audit prep' }
    [pscustomobject]@{ Key = 'exchange-mailbox-cleanup';Selected = $true; Name = 'exchange-mailbox-cleanup - M365 offboarding walkthrough: hold, preserve, delete, export' }
    [pscustomobject]@{ Key = 'exchange-mailbox-restore';Selected = $true; Name = 'exchange-mailbox-restore - M365 restore walkthrough: triage, then one of five paths' }
    [pscustomobject]@{ Key = 'github';                  Selected = $true; Name = 'github                  - GitHub branch protection and rulesets: export, restore' }
    [pscustomobject]@{ Key = 'i-have-adhd';             Selected = $true; Name = 'i-have-adhd             - ADHD-friendly output: next action first, numbered steps' }
    [pscustomobject]@{ Key = 'infra-work-ticketing';    Selected = $true; Name = 'infra-work-ticketing    - ServiceDesk Plus / Jira: open tickets, log work notes' }
    [pscustomobject]@{ Key = 'intune-graph';            Selected = $true; Name = 'intune-graph            - Intune via Graph: devices, compliance, app deployment' }
    [pscustomobject]@{ Key = 'jira-manager';            Selected = $true; Name = 'jira-manager            - Jira Cloud REST API: JQL, create, transition, worklog' }
    [pscustomobject]@{ Key = 'knowbe4-admin';           Selected = $true; Name = 'knowbe4-admin           - KnowBe4 KSAT: SCIM sync diagnosis, reporting, writes' }
    [pscustomobject]@{ Key = 'mailgun';                 Selected = $true; Name = 'mailgun                 - Mailgun API: send, receive, events, stats, domain config' }
    [pscustomobject]@{ Key = 'mermaid-svg-bitbucket';   Selected = $true; Name = 'mermaid-svg-bitbucket   - Pre-render Mermaid to SVG so Bitbucket displays it' }
    [pscustomobject]@{ Key = 'notify';                  Selected = $true; Name = 'notify                  - Ping your phone or inbox: Telegram bot (two-way) or email' }
    [pscustomobject]@{ Key = 'obsidian-canvas';         Selected = $true; Name = 'obsidian-canvas         - Obsidian .canvas files as JSON: maps, boards, diagrams' }
    [pscustomobject]@{ Key = 'obsidian-vault-server';   Selected = $true; Name = 'obsidian-vault-server   - Self-hosted Obsidian on Ubuntu: Sync, REST/MCP endpoint' }
    [pscustomobject]@{ Key = 'power-automate-api';      Selected = $true; Name = 'power-automate-api      - Power Automate flows via API: definitions, auth errors' }
    [pscustomobject]@{ Key = 'repo-docs';               Selected = $true; Name = 'repo-docs               - Whole doc set: CLAUDE.md, READMEs, architecture, handoff' }
    [pscustomobject]@{ Key = 'report-builder';          Selected = $true; Name = 'report-builder          - Deprecated - use doc-builder' }
    [pscustomobject]@{ Key = 'session-defaults';        Selected = $true; Name = 'session-defaults        - Claude Code config: settings.json, permissions, hooks' }
    [pscustomobject]@{ Key = 'shipstation';             Selected = $true; Name = 'shipstation             - ShipStation V2/V1/ShipEngine: labels, rates, orders' }
    [pscustomobject]@{ Key = 'solomon-doc-builder';     Selected = $true; Name = 'solomon-doc-builder     - Brand pack only: Solomon house style for doc-builder' }
    [pscustomobject]@{ Key = 'solomon-sop-maker';       Selected = $true; Name = 'solomon-sop-maker       - Deprecated - use doc-builder + solomon-doc-builder' }
    [pscustomobject]@{ Key = 'sophos-central';          Selected = $true; Name = 'sophos-central          - Sophos Central: isolate endpoints, triage alerts, XDR' }
    [pscustomobject]@{ Key = 'terraform-docs-readme';   Selected = $true; Name = 'terraform-docs-readme   - Regenerate a Terraform module README with terraform-docs' }
    [pscustomobject]@{ Key = 'visio-diagrams';          Selected = $true; Name = 'visio-diagrams          - Native .vsdx diagrams from a spec, or via Visio COM' }
    [pscustomobject]@{ Key = 'wazuh-onprem';            Selected = $true; Name = 'wazuh-onprem            - Self-hosted Wazuh: server, indexer, dashboards, ossec.conf' }
    [pscustomobject]@{ Key = 'web-research';            Selected = $true; Name = 'web-research            - Live-web research via Perplexity MCP: search, ask, research' }
    [pscustomobject]@{ Key = 'web-testing-playwright';  Selected = $true; Name = 'web-testing-playwright  - Real-browser testing: screenshots, console, form flows' }
    [pscustomobject]@{ Key = 'windows-ssm';             Selected = $true; Name = 'windows-ssm             - Linux tools on Windows, and SSM output/payload limits' }
    [pscustomobject]@{ Key = 'work-log-reporter';       Selected = $true; Name = 'work-log-reporter       - Session work log + emailed PDF report over SMTP' }
)

foreach ($sk in $script:SkillCatalog) {
    $sk | Add-Member -NotePropertyName Spec -NotePropertyValue "$($sk.Key)@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
}

# --- This repo's own plugins --------------------------------------------------
# Keep in sync with .claude-plugin/marketplace.json and plugin/README.md. Unlike the
# skills, the menu row is off by default: a plugin can register hooks, and a hook runs
# whether or not Claude agrees with it, so it is opted into explicitly. 'Spec' is
# 'plugin@marketplace|marketplace-source|marketplace-name'.
$script:PluginCatalog = @(
    [pscustomobject]@{ Key = 'angular-lsp'; Selected = $true; Name = 'angular-lsp             - Angular template language server (ngserver). LSP only, no hooks'; Spec = 'angular-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'bash-lsp'; Selected = $true; Name = 'bash-lsp                - Bash language server (bash-language-server). LSP only, no hooks'; Spec = 'bash-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'crew'; Selected = $true; Name = 'crew                    - Virtual dev team: 5 agents, 39 commands, safety hooks'; Spec = 'crew@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'css-lsp'; Selected = $true; Name = 'css-lsp                 - CSS/SCSS/Less language server (vscode-langservers-extracted). No hooks'; Spec = 'css-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'gizmoduck'; Selected = $true; Name = 'gizmoduck               - Nuclei scans: diff, triaged reports, SDP tickets. No hooks'; Spec = 'gizmoduck@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'localgpu'; Selected = $true; Name = 'localgpu                - Local models via Ollama: index, search, ask. MCP, no hooks'; Spec = 'localgpu@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'obsidian-vault'; Selected = $true; Name = 'obsidian-vault          - Multi-vault memory: gardener/reflector agents, bridge+guard hooks'; Spec = 'obsidian-vault@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'powershell-lsp'; Selected = $true; Name = 'powershell-lsp          - PowerShell LSP in Windows PowerShell 5.1. Windows only; not with pwsh-lsp'; Spec = 'powershell-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'pwsh-lsp'; Selected = $true; Name = 'pwsh-lsp                - PowerShell LSP (Editor Services) in PowerShell 7. Not with powershell-lsp'; Spec = 'pwsh-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'rule-of-two'; Selected = $true; Name = 'rule-of-two              - Two-family adversarial review of agents, skills, plugins. No hooks'; Spec = 'rule-of-two@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'sql-lsp'; Selected = $true; Name = 'sql-lsp                 - SQL language server (sqls); no DB connection shipped. No hooks'; Spec = 'sql-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
    [pscustomobject]@{ Key = 'terraform-lsp'; Selected = $true; Name = 'terraform-lsp           - Terraform language server (terraform-ls). LSP only, no hooks'; Spec = 'terraform-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons' }
)

# --- Team plugins (menu item 4) -----------------------------------------------
# Unlike the skills these come from three different marketplaces, and only the ones
# behind a ticked plugin need registering. superpowers comes from
# anthropics/claude-plugins-official rather than obra's own marketplace: Install-
# ClaudePlugin detects on the bare name, so a machine that already had superpowers from
# the official marketplace would otherwise end up with an orphaned
# 'superpowers-marketplace' registration plus a second, disabled copy.
$script:TeamCatalog = @(
    [pscustomobject]@{ Key = 'superpowers';          Selected = $true; Name = 'superpowers             - Workflow skills: brainstorm, plans, TDD, code review'; Spec = 'superpowers@claude-plugins-official|anthropics/claude-plugins-official|claude-plugins-official' }
    [pscustomobject]@{ Key = 'frontend-design';      Selected = $true; Name = "frontend-design         - Anthropic's frontend design skill";                   Spec = 'frontend-design@claude-plugins-official|anthropics/claude-plugins-official|claude-plugins-official' }
    [pscustomobject]@{ Key = 'excalidraw-generator'; Selected = $true; Name = 'excalidraw-generator    - Excalidraw diagrams from a description';              Spec = 'excalidraw-generator@excalidraw-generator|lexiaoyao20/excalidraw-generator|excalidraw-generator' }
    # ANTHROPIC'S GitHub plugin (the official GitHub MCP server: issues, pull
    # requests, reviews), NOT this repo's own 'github' skill. This repo's one is
    # already installed by the own-skills row - it is in $script:SkillCatalog - so
    # adding that here would be a second registration of something already installed,
    # which is a no-op that reads like a fix. Same bare name, different plugins; see
    # Install-ClaudePlugin for what that used to cost.
    [pscustomobject]@{ Key = 'github';               Selected = $true; Name = "github                  - Anthropic's GitHub MCP server: issues, PRs, reviews";  Spec = 'github@claude-plugins-official|anthropics/claude-plugins-official|claude-plugins-official' }
)

# --- Community plugins (menu item 6) ------------------------------------------
# Source repo -> marketplace name is *not* mechanical: fcakyon/claude-codex-settings
# publishes itself as 'claude-settings', and the last field is what
# 'plugin@marketplace' has to match.
$script:CommunityOptIn = @('taste-skill', 'ui-ux-pro-max')
$script:CommunityCatalog = @(
    [pscustomobject]@{ Key = 'adhd-output-style';       Selected = $true; Name = 'adhd-output-style       - ADHD-friendly output style';                Spec = 'adhd-output-style@claude-settings|fcakyon/claude-codex-settings|claude-settings' }
    [pscustomobject]@{ Key = 'azure-tools';             Selected = $true; Name = 'azure-tools             - Azure CLI/portal helpers';                  Spec = 'azure-tools@claude-settings|fcakyon/claude-codex-settings|claude-settings' }
    [pscustomobject]@{ Key = 'anthropic-office-skills'; Selected = $true; Name = "anthropic-office-skills - Anthropic's docx/pptx/xlsx/pdf skills";      Spec = 'anthropic-office-skills@claude-settings|fcakyon/claude-codex-settings|claude-settings' }
    [pscustomobject]@{ Key = 'agent-browser';           Selected = $true; Name = 'agent-browser           - vercel-labs browser agent';                 Spec = 'agent-browser@agent-browser|vercel-labs/agent-browser|agent-browser' }
    [pscustomobject]@{ Key = 'ppt-master';              Selected = $true; Name = 'ppt-master              - PowerPoint deck generation';                Spec = 'ppt-master@ppt-master|hugohe3/ppt-master|ppt-master' }
    [pscustomobject]@{ Key = 'voltagent-infra';   Selected = $true; Name = 'voltagent-infra         - VoltAgent DevOps/cloud subagents: k8s, Terraform, AWS/Azure, SRE'; Spec = 'voltagent-infra@voltagent-subagents|VoltAgent/awesome-claude-code-subagents|voltagent-subagents' }
    [pscustomobject]@{ Key = 'voltagent-qa-sec';  Selected = $true; Name = 'voltagent-qa-sec        - VoltAgent testing/security subagents: review, pentest, QA';      Spec = 'voltagent-qa-sec@voltagent-subagents|VoltAgent/awesome-claude-code-subagents|voltagent-subagents' }
    # The LOCAL NAME of anthropics/claude-plugins-community is 'claude-community', NOT
    # 'claude-plugins-community'. That is what the repo publishes itself as, it is the
    # key under ~/.claude/plugins/known_marketplaces.json, and it is what
    # 'plugin@marketplace' has to match. Writing the repo name in the last field
    # instead would make Test-MarketplaceInstalled look for a name that never exists,
    # so this row would re-add the marketplace on EVERY run while reporting success.
    [pscustomobject]@{ Key = 'eli5';              Selected = $true; Name = "eli5                    - Explain any topic like I'm 5: big visuals, few words";           Spec = 'eli5@claude-community|anthropics/claude-plugins-community|claude-community' }
    # taste-skill and ui-ux-pro-max are OPT-IN (Selected = $false, and [D] leaves them
    # unticked via $script:CommunityOptIn): a tag can move and 'marketplace add' (on the CLI
    # this was written against) rejects a full SHA as a ref - 2.1.325 accepts one, see the skill-sets note - so default-on would install movable, unaudited code. Reviewed
    # 2026-10-23. They are unaudited third-party plugins, pinned to the tags
    # that were reviewed (marketplace add accepts owner/repo#ref): taste-skill v2.1.4 =
    # 6010f91a9935f1c167dfc500fb1a475681892e6b, ui-ux-pro-max-skill v2.15.0 =
    # a38d04c3d5c298c851dbe5e6ee1965ee3de42cb5. The marketplace probe matches on the last
    # field (the local name), so the '#ref' in the source does not break idempotence.
    [pscustomobject]@{ Key = 'taste-skill';       Selected = $false; Name = "taste-skill             - art-direction skill for frontend design";                        Spec = 'taste-skill@taste-skill|Leonxlnx/taste-skill#v2.1.4|taste-skill' }
    [pscustomobject]@{ Key = 'ui-ux-pro-max';     Selected = $false; Name = "ui-ux-pro-max           - UI/UX styles, palettes, fonts and stacks";                       Spec = 'ui-ux-pro-max@ui-ux-pro-max-skill|nextlevelbuilder/ui-ux-pro-max-skill#v2.15.0|ui-ux-pro-max-skill' }
)

# --- Skill sets (menu item 27) -------------------------------------------------
# Third-party marketplaces, each a different publisher. Owner request 2026-11-14. The
# last field of every Spec is the name in that repo's own .claude-plugin/marketplace.json
# and must be EXACT or the marketplace is re-added on every run (see the community
# note above); each was read from the repo, not guessed:
#   zxkane/aws-skills          -> 'aws-skills'  (plugins aws-common, aws-iac, aws-cost-ops,
#                                 serverless-eda, aws-agentic-ai)
#   hashicorp/agent-skills     -> 'hashicorp'   (plugins terraform, packer)
#   Servosity/msp-skills       -> 'msp-skills'  (111 plugins; ONLY fortinet and
#                                 cisco-meraki are listed here)
# Every source is pinned with '#<full commit SHA>'. 'claude plugin marketplace add'
# 2.1.325 accepts a full SHA there and checks that commit out (verified 2026-11-14 in a
# throwaway CLAUDE_CONFIG_DIR: known_marketplaces.json recorded the SHA as the ref and the
# clone's HEAD was that commit, and 'marketplace update' keeps it). An older CLI may
# refuse it ("Remote branch <sha> not found", see the community note above); that fails
# the marketplace step loudly, it never falls back to an unpinned add. Tags were not
# usable: zxkane/aws-skills publishes none, hashicorp's only tag (v1.0.0) predates the
# terraform/packer plugin layout, and Servosity's tags are per-plugin (zoom-phone-v*).
# SHAs reviewed 2026-11-14 as the repos' HEAD; bump them deliberately after a fresh review.
# aws-cost-ops and aws-agentic-ai declare MCP servers that start with an unpinned
# 'uvx <awslabs package>@latest' when Claude Code loads the plugin.
# Servosity's install.sh / install.ps1 (the fortinet-cli / cisco-meraki-cli binary
# installers) are NEVER run here: the skills install without them.
$script:SkillSetCatalog = @(
    [pscustomobject]@{ Key = 'aws-common';     Selected = $true; Name = 'aws-common              - AWS shared skills (zxkane/aws-skills)';                                    Spec = 'aws-common@aws-skills|zxkane/aws-skills#68530c6f296ccd2f5e99c79782f3e0fbf962c51a|aws-skills' }
    [pscustomobject]@{ Key = 'aws-iac';        Selected = $true; Name = 'aws-iac                 - AWS infrastructure as code: CDK, CloudFormation';                          Spec = 'aws-iac@aws-skills|zxkane/aws-skills#68530c6f296ccd2f5e99c79782f3e0fbf962c51a|aws-skills' }
    [pscustomobject]@{ Key = 'aws-cost-ops';   Selected = $true; Name = 'aws-cost-ops            - AWS cost and operations (starts unpinned uvx @latest MCP servers)';        Spec = 'aws-cost-ops@aws-skills|zxkane/aws-skills#68530c6f296ccd2f5e99c79782f3e0fbf962c51a|aws-skills' }
    [pscustomobject]@{ Key = 'serverless-eda'; Selected = $true; Name = 'serverless-eda          - AWS serverless and event-driven architecture';                             Spec = 'serverless-eda@aws-skills|zxkane/aws-skills#68530c6f296ccd2f5e99c79782f3e0fbf962c51a|aws-skills' }
    [pscustomobject]@{ Key = 'aws-agentic-ai'; Selected = $true; Name = 'aws-agentic-ai          - AWS agentic AI (starts an unpinned uvx @latest MCP server)';               Spec = 'aws-agentic-ai@aws-skills|zxkane/aws-skills#68530c6f296ccd2f5e99c79782f3e0fbf962c51a|aws-skills' }
    [pscustomobject]@{ Key = 'terraform';      Selected = $true; Name = 'terraform               - HashiCorp Terraform skills (hashicorp/agent-skills)';                      Spec = 'terraform@hashicorp|hashicorp/agent-skills#5e30fa5c867ba6777c37e4206babfd08049c396f|hashicorp' }
    [pscustomobject]@{ Key = 'packer';         Selected = $true; Name = 'packer                  - HashiCorp Packer skills (hashicorp/agent-skills)';                         Spec = 'packer@hashicorp|hashicorp/agent-skills#5e30fa5c867ba6777c37e4206babfd08049c396f|hashicorp' }
    [pscustomobject]@{ Key = 'fortinet';       Selected = $true; Name = 'fortinet                - Fortinet skill (Servosity/msp-skills, commit-pinned)';                     Spec = 'fortinet@msp-skills|Servosity/msp-skills#cc3f873bde09ffa06cd2a7e8e70f46cde1f95e11|msp-skills' }
    [pscustomobject]@{ Key = 'cisco-meraki';   Selected = $true; Name = 'cisco-meraki            - Cisco Meraki skill (Servosity/msp-skills, commit-pinned)';                 Spec = 'cisco-meraki@msp-skills|Servosity/msp-skills#cc3f873bde09ffa06cd2a7e8e70f46cde1f95e11|msp-skills' }
)

# --- Sub-picker groups --------------------------------------------------------
# Every menu row that installs more than one thing gets a sub-picker on the Right
# arrow, exactly like the repo's own skills row always had. 'Label' is a format string
# taking selected and total.
$script:Groups = @(
    [pscustomobject]@{ MenuKey = 'own-skills'; Single = 'skill';   Catalog = { $script:SkillCatalog };     Flag = '-Skills';    Noun = 'skills';            Title = 'Pick individual skills from this repo'; Label = "This repo's marketplace + {0} of {1} skills  >" }
    [pscustomobject]@{ MenuKey = 'team'; Single = 'team plugin';         Catalog = { $script:TeamCatalog };      Flag = '-Team';      Noun = 'team plugins';      Title = 'Pick team plugins';                     Label = 'Team plugins: {0} of {1} (superpowers, frontend-design, excalidraw, github)  >' }
    [pscustomobject]@{ MenuKey = 'community'; Single = 'community plugin';    Catalog = { $script:CommunityCatalog }; Flag = '-Community'; Noun = 'community plugins'; Title = 'Pick community plugins';                Label = 'Community marketplaces + {0} of {1} plugins  >' }
    [pscustomobject]@{ MenuKey = 'repo-plugins'; Single = 'plugin'; Catalog = { $script:PluginCatalog };    Flag = '-Plugins';   Noun = 'plugins';           Title = "Pick plugins from this repo";           Label = "This repo's plugins: {0} of {1} (angular-lsp, bash-lsp, crew, css-lsp, gizmoduck, localgpu, obsidian-vault, powershell-lsp, pwsh-lsp, rule-of-two, sql-lsp, terraform-lsp)  >" }
    [pscustomobject]@{ MenuKey = 'skill-sets'; Single = 'skill set'; Catalog = { $script:SkillSetCatalog }; Flag = '-SkillSets'; Noun = 'skill sets'; Title = 'Pick skill sets'; Label = 'Skill sets: {0} of {1} (AWS, Terraform + Packer, Fortinet + Cisco Meraki; MSP skills pinned to a commit)  >' }
)

function Get-Group {
    # Menu key -> its group descriptor, or $null when the row has no sub-picker.
    param([string]$MenuKey)
    return ($script:Groups | Where-Object { $_.MenuKey -eq $MenuKey } | Select-Object -First 1)
}

function Get-GroupCatalog {
    param($Group)
    return @(& $Group.Catalog)
}

function Get-GroupSelectedCount {
    param($Group)
    return @((Get-GroupCatalog $Group) | Where-Object { $_.Selected }).Count
}

function Set-AllInGroup {
    param($Group, [bool]$Value)
    foreach ($e in (Get-GroupCatalog $Group)) { $e.Selected = $Value }
}

function Test-GroupEntrySelected {
    # Only true when the parent menu row is selected too - an entry ticked in a
    # sub-picker whose parent is off installs nothing.
    param([string]$MenuKey, [string]$Key)
    if (-not (Test-Selected $MenuKey)) { return $false }
    $group = Get-Group $MenuKey
    if (-not $group) { return $false }
    $hit = (Get-GroupCatalog $group) | Where-Object { $_.Key -eq $Key } | Select-Object -First 1
    return [bool]($hit -and $hit.Selected)
}

function Expand-GroupSpec {
    # 'cloudflare,drata' | '1,4-6' | 'all' | 'none' -> sets .Selected on the catalog.
    param($Group, [string]$Spec)
    $catalog = Get-GroupCatalog $Group
    switch -Regex ($Spec) {
        '^(?i)all$'  { Set-AllInGroup $Group $true;  return }
        '^(?i)none$' { Set-AllInGroup $Group $false; return }
    }
    Set-AllInGroup $Group $false
    foreach ($token in ($Spec -split '[,\s]+' | Where-Object { $_ })) {
        if ($token -match '^(\d+)\s*-\s*(\d+)$') {
            $lo = [int]$Matches[1]; $hi = [int]$Matches[2]
            # Rejected rather than silently reinterpreted: PowerShell's '..' counts down
            # from '3-1' and would select three items while bash's for-loop selects none,
            # so the same command line would mean different things on the two platforms.
            if ($lo -gt $hi) {
                Write-Warn2 "ignoring reversed $($Group.Single) range '$token' - write it low-to-high"
            } else {
                foreach ($n in $lo..$hi) {
                    if ($n -ge 1 -and $n -le $catalog.Count) { $catalog[$n - 1].Selected = $true }
                }
            }
        } elseif ($token -match '^\d+$') {
            $n = [int]$token
            if ($n -ge 1 -and $n -le $catalog.Count) {
                $catalog[$n - 1].Selected = $true
            } else {
                Write-Warn2 "ignoring out-of-range $($Group.Single) number '$token'"
            }
        } else {
            # Match the catalog key, or the label the picker actually shows, which is
            # the only name the user ever sees. Every current catalog leads its label
            # with the key, but a group whose label differs still has to answer to
            # what is on screen.
            $want = $token.ToLower()
            $hit = $catalog | Where-Object {
                $_.Key -eq $want -or ($_.Name -split '\s+')[0].ToLower() -eq $want
            } | Select-Object -First 1
            if ($hit) { $hit.Selected = $true } else { Write-Warn2 "ignoring unknown $($Group.Single) '$token'" }
        }
    }
}

function Test-IsWindowsHost {
    # $IsWindows does not exist in Windows PowerShell 5.1; $env:OS does, on every
    # Windows host, and is unset on Linux and macOS.
    return ($env:OS -eq 'Windows_NT')
}

function Get-LspPluginConflict {
    # Claude Code starts ONE language server per file extension: the first plugin
    # registered wins and the other gets a warning. Two of this repo's plugins
    # serve the same extensions, so installing both is never right:
    #   pwsh-lsp        .ps1 .psm1 .psd1 PowerShell 7 (pwsh), any OS
    #   powershell-lsp  the same three   Windows PowerShell 5.1, Windows only
    # $Name is a bare plugin name, $Reason the one the shared core gave, if it did.
    # Returns why it must not be installed on this machine, or $null when it may be. A
    # plugin that is ALREADY installed is never blocked - the choice was made, and
    # blocking it here would only stop its updates.
    # Every install path asks this: Install-Group (the repo-plugins row, where
    # both are ticked by default) and the lsp-plugins row. That is what picks one
    # PowerShell plugin per machine: pwsh-lsp where pwsh resolves, powershell-lsp on
    # Windows where it does not.
    param([string]$Name, [string]$Reason = '')
    if (-not $Reason) {
        $installed = Get-ClaudePlugins
        if ($installed[$Name]) { return $null }
        $hasPwsh = [bool](Get-Command pwsh -ErrorAction SilentlyContinue)
        switch ($Name) {
            'pwsh-lsp' {
                if ($installed['powershell-lsp']) { $Reason = 'powershell-installed' }
                elseif (-not $hasPwsh) { $Reason = 'no-pwsh' }
            }
            'powershell-lsp' {
                if (-not (Test-IsWindowsHost)) { $Reason = 'not-windows' }
                elseif ($hasPwsh) { $Reason = 'has-pwsh' }
                elseif ($installed['pwsh-lsp']) { $Reason = 'pwsh-installed' }
            }
        }
    }
    switch ($Reason) {
        'powershell-installed' {
            return "powershell-lsp is already installed and serves .ps1/.psm1/.psd1; Claude Code runs one server per extension. To switch to PowerShell 7, run 'claude plugin uninstall powershell-lsp@useful-claude-add-ons' and re-run."
        }
        'no-pwsh' {
            return "pwsh (PowerShell 7) is not on PATH, and this plugin starts it. Install PowerShell 7 (https://aka.ms/powershell) and re-run."
        }
        'not-windows' {
            return "it hosts the server in Windows PowerShell 5.1 (powershell.exe), which exists on Windows only. pwsh-lsp is the one for this machine."
        }
        'has-pwsh' {
            return "PowerShell 7 (pwsh) is on PATH, so pwsh-lsp is the one for this machine; the two serve the same extensions and must not both be installed."
        }
        'pwsh-installed' {
            return "pwsh-lsp is already installed and serves .ps1/.psm1/.psd1; Claude Code runs one server per extension."
        }
    }
    return $null
}

function Install-ClaudePluginUnlessConflict {
    # $Spec is 'name@marketplace'. Not installing a plugin whose extensions another
    # plugin already serves is the correct outcome, not a failed step.
    param([string]$Spec)
    $verdict = Get-SharedPluginVerdict $Spec
    $reason = $null
    if (-not $verdict) {
        $reason = Get-LspPluginConflict ($Spec.Split('@')[0])
    } elseif ($verdict.Code -eq 'blocked') {
        $reason = Get-LspPluginConflict ($Spec.Split('@')[0]) $verdict.Arg
    }
    if ($reason) {
        Write-Warn2 "not installing '$Spec': $reason"
        return
    }
    Install-ClaudePlugin $Spec
}

function Install-Group {
    # Install a group's ticked entries. Every sub-picker group goes through here, so the
    # catalog really is the single source it claims to be: the menu label, the picker,
    # the -<Group> flag and this loop all read the same Spec.
    #
    # Marketplaces are registered once each, before any plugin. Registering per plugin
    # meant three 'claude plugin marketplace update' runs against claude-settings on the
    # community row alone - and a marketplace refresh re-clones the repo.
    #
    # -AlreadyRegistered names a marketplace the caller has registered itself.
    #
    # The locals are named so they cannot collide with Invoke-Step's own parameters, and
    # the script blocks are closed over their values: PowerShell resolves a variable in a
    # script block against the *dynamic* scope it runs in, so a plain '$name' here would
    # pick up Invoke-Step's [string]$Name - the step label.
    param($Group, [string]$AlreadyRegistered = '')
    $entries = @((Get-GroupCatalog $Group) | Where-Object { $_.Selected -and $_.Spec })
    $seen = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    if ($AlreadyRegistered) { $null = $seen.Add($AlreadyRegistered) }
    foreach ($entry in $entries) {
        $null, $entrySource, $entryMarketplace = $entry.Spec -split '\|', 3
        if (-not $seen.Add($entryMarketplace)) { continue }
        Invoke-Step "Marketplace: $entrySource" {
            Add-ClaudeMarketplace -Source $entrySource -Name $entryMarketplace
        }.GetNewClosure()
    }
    $script:PluginWanted = @($entries | ForEach-Object { ($_.Spec -split '\|', 3)[0] })
    $script:PluginVerdicts = $null
    foreach ($entry in $entries) {
        $entryPlugin = ($entry.Spec -split '\|', 3)[0]
        Invoke-Step "Plugin: $entryPlugin" {
            Install-ClaudePluginUnlessConflict $entryPlugin
        }.GetNewClosure()
    }
    $script:PluginWanted = @()   # a later step may change what the verdicts rest on
    $script:PluginVerdicts = $null
}

function Get-SelectedSkillCount { return (Get-GroupSelectedCount (Get-Group 'own-skills')) }

function Set-AllSkills {
    param([bool]$Value)
    Set-AllInGroup (Get-Group 'own-skills') $Value
}

function Expand-SkillsSpec {
    param([string]$Spec)
    Expand-GroupSpec (Get-Group 'own-skills') $Spec
}

function Get-MenuLabel {
    # A grouped row carries a live count, because "its 25 skills" stops being true the
    # moment someone opens the sub-picker and unticks one.
    param([int]$Index)
    $item = $script:Catalog[$Index]
    $group = Get-Group $item.Key
    if ($group) {
        $catalog = Get-GroupCatalog $group
        return ($group.Label -f (Get-GroupSelectedCount $group), $catalog.Count)
    }
    return $item.Name
}

# --- Cursor picker ---------------------------------------------------------------
# Up/Down move, Space toggles, Enter starts, Right opens a sub-picker. Drawing is
# done with SetCursorPosition and space-padded lines rather than ANSI escapes,
# because VT processing is not on by default in every Windows PowerShell 5.1 console.
function Test-PickerSupported {
    try {
        if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) { return $false }
        if (-not $Host.UI.RawUI) { return $false }
        # ISE has no real console: ReadKey there throws rather than returning a key.
        if ($Host.Name -match 'ISE') { return $false }
        if ([Console]::WindowHeight -lt 10 -or [Console]::WindowWidth -lt 40) { return $false }
        # Prove ReadKey is reachable before committing the screen to a live redraw.
        [Console]::TreatControlCAsInput | Out-Null
    } catch {
        return $false
    }
    return $true
}

# Every console touch the picker makes goes through one of these three. They exist so
# the draw loop can be exercised without a console attached - a test dot-sources the
# script and replaces them - and so a host that throws on one of them fails in a single
# identifiable place rather than halfway through a repaint.
function Get-PickerConsole {
    return [pscustomobject]@{
        Height       = [Console]::WindowHeight
        Width        = [Console]::WindowWidth
        BufferHeight = [Console]::BufferHeight
        Top          = [Console]::CursorTop
    }
}

function Set-PickerCursor {
    param([int]$Row, [switch]$Reset)
    if ($Reset) { Clear-Host; return [Console]::CursorTop }
    [Console]::SetCursorPosition(0, $Row)
    return $Row
}

function Read-PickerKey {
    return [Console]::ReadKey($true)
}

function Format-PickerLine {
    # Clip to the window width. A line that wraps shifts everything below it and the
    # next redraw paints over the wrong rows. The ellipsis is 3 characters, so 3 must
    # be reserved for it - reserving 1 (as this used to) returns Width + 2.
    param([string]$Text, [int]$Width)
    if ($Text.Length -gt $Width) { return $Text.Substring(0, [Math]::Max(0, $Width - 3)) + '...' }
    return $Text.PadRight($Width)
}

function Invoke-Picker {
    <#
      Renders a checkbox list and returns a hashtable:
        Action = 'confirm' | 'cancel' | 'submenu' | 'back'
        State  = bool[] in the same order as -Labels
        Cursor = the row the user was on
      Rows flagged in -Sub open a sub-picker on Right instead of toggling.
    #>
    param(
        [string[]]$Labels,
        [bool[]]$State,
        [bool[]]$Sub,
        [bool[]]$Defaults,
        [string]$Title,
        [string]$Hint,
        [int]$Cursor = 0
    )
    $state = @($State)
    $total = $Labels.Count
    $top = 0
    $origin = -1
    $action = ''

    try {
        # Not every host implements this - a redirected or embedded console throws
        # "The handle is invalid". Hiding the cursor is cosmetic, so never let it stop
        # the menu from appearing.
        try { [Console]::CursorVisible = $false } catch { }
        while ($true) {
            $con = Get-PickerConsole
            $winH = $con.Height
            $winW = $con.Width
            # Same width floor bash's term_cols() applies - without it a narrow window
            # has no lower bound at all and the title underline below can still wrap.
            if ($winW -lt 40) { $winW = 40 }
            $width = [Math]::Max(20, $winW - 10)
            # 2 title lines + rows + 1 scroll line + 2 hint lines, plus a line of slack.
            $avail = [Math]::Max(3, $winH - 6)
            if ($avail -gt $total) { $avail = $total }

            if ($Cursor -lt $top) { $top = $Cursor }
            if ($Cursor -ge $top + $avail) { $top = $Cursor - $avail + 1 }
            if ($top + $avail -gt $total) { $top = $total - $avail }
            if ($top -lt 0) { $top = 0 }

            $needed = $avail + 5
            if ($origin -lt 0 -or ($origin + $needed) -ge $con.BufferHeight) {
                # Repainting from a remembered row only works while that row is still on
                # screen; once the buffer would scroll, start clean instead of smearing.
                $origin = Set-PickerCursor -Reset
            }
            $null = Set-PickerCursor -Row $origin

            $fittedTitle = (Format-PickerLine "  $Title" $winW).TrimEnd()
            Write-Host $fittedTitle.PadRight($winW - 1) -ForegroundColor Cyan
            # Sized from the fitted title, not the raw one - a clipped title with an
            # unclipped underline is exactly the wrap this function exists to prevent.
            $dashCount = [Math]::Max(0, $fittedTitle.Length - 2)
            Write-Host ("  " + ('-' * $dashCount)).PadRight($winW - 1) -ForegroundColor Cyan
            for ($i = $top; $i -lt $top + $avail; $i++) {
                $mark = if ($state[$i]) { 'x' } else { ' ' }
                $arrow = if ($i -eq $Cursor) { '>' } else { ' ' }
                $line = "  $arrow [$mark] " + (Format-PickerLine $Labels[$i] $width)
                if ($i -eq $Cursor) {
                    Write-Host $line.PadRight($winW - 1) -ForegroundColor Black -BackgroundColor Cyan
                } else {
                    Write-Host $line.PadRight($winW - 1)
                }
            }
            $scroll = if ($total -gt $avail) { "  showing $($top + 1)-$($top + $avail) of $total" } else { '' }
            Write-Host $scroll.PadRight($winW - 1) -ForegroundColor DarkGray
            $keys = if ($winW -lt 84) {
                '  Up/Dn move  Space pick  Enter go  A/N/D  Q quit'
            } else {
                '  Up/Down move   Space toggle   Enter start   A all   N none   D defaults   Q cancel'
            }
            Write-Host (Format-PickerLine $keys ($winW - 1)) -ForegroundColor DarkGray
            Write-Host (Format-PickerLine "  $Hint" ($winW - 1)) -ForegroundColor DarkGray

            $key = Read-PickerKey
            switch ($key.Key) {
                'UpArrow'    { if ($Cursor -gt 0)          { $Cursor-- } }
                'DownArrow'  { if ($Cursor -lt $total - 1) { $Cursor++ } }
                'Spacebar'   { $state[$Cursor] = -not $state[$Cursor] }
                'Enter'      { $action = 'confirm' }
                'RightArrow' { if ($Sub[$Cursor]) { $action = 'submenu' } }
                'LeftArrow'  { $action = 'back' }
                'Escape'     { $action = 'cancel' }
                default {
                    switch ("$($key.KeyChar)".ToLower()) {
                        'k' { if ($Cursor -gt 0)          { $Cursor-- } }
                        'j' { if ($Cursor -lt $total - 1) { $Cursor++ } }
                        'l' { if ($Sub[$Cursor]) { $action = 'submenu' } }
                        'h' { $action = 'back' }
                        'a' { for ($i = 0; $i -lt $total; $i++) { $state[$i] = $true } }
                        'n' { for ($i = 0; $i -lt $total; $i++) { $state[$i] = $false } }
                        'd' { for ($i = 0; $i -lt $total; $i++) { $state[$i] = [bool]$Defaults[$i] } }
                        'q' { $action = 'cancel' }
                    }
                }
            }
            if ($action) {
                return @{ Action = $action; State = $state; Cursor = $Cursor }
            }
        }
    } finally {
        # Without this the cursor stays hidden in the user's shell after Ctrl-C.
        try { [Console]::CursorVisible = $true } catch { }
        Write-Host ""
    }
}

function Select-GroupInteractive {
    # Restores the previous ticks on Q, so backing out of a sub-picker cannot silently
    # rewrite a selection.
    param($Group)
    $catalog = Get-GroupCatalog $Group
    $labels = @($catalog | ForEach-Object { $_.Name })
    $state = @($catalog | ForEach-Object { [bool]$_.Selected })
    $sub = @($catalog | ForEach-Object { $false })
    $defaults = @($catalog | ForEach-Object { -not ($Group.MenuKey -eq 'community' -and $script:CommunityOptIn -contains $_.Key) })
    $saved = @($catalog | ForEach-Object { [bool]$_.Selected })
    $result = Invoke-Picker -Labels $labels -State $state -Sub $sub -Defaults $defaults `
        -Title $Group.Title `
        -Hint 'Enter or Left to go back to the main menu   Q to discard these changes'
    if ($result.Action -eq 'cancel') {
        for ($i = 0; $i -lt $catalog.Count; $i++) { $catalog[$i].Selected = $saved[$i] }
        return
    }
    for ($i = 0; $i -lt $catalog.Count; $i++) {
        $catalog[$i].Selected = [bool]$result.State[$i]
    }
}

function Select-MenuInteractive {
    $state = @($script:Catalog | ForEach-Object { [bool]$_.Default })
    $defaults = @($script:Catalog | ForEach-Object { [bool]$_.Default })
    $sub = @($script:Catalog | ForEach-Object { [bool](Get-Group $_.Key) })
    $cursor = 0

    while ($true) {
        $labels = @(for ($i = 0; $i -lt $script:Catalog.Count; $i++) { Get-MenuLabel $i })
        $result = Invoke-Picker -Labels $labels -State $state -Sub $sub -Defaults $defaults `
            -Title 'Select what to install' `
            -Hint 'Right on a row marked > picks the individual items inside it' -Cursor $cursor
        $state = @($result.State)
        $cursor = $result.Cursor
        if ($result.Action -eq 'submenu') {
            $group = Get-Group $script:Catalog[$cursor].Key
            if ($group) {
                Select-GroupInteractive $group
                # Opening a sub-picker is a statement of intent: tick the parent row so
                # a careful sub-selection is not silently thrown away by an unticked
                # parent.
                if ((Get-GroupSelectedCount $group) -gt 0) { $state[$cursor] = $true }
            }
            continue
        }
        if ($result.Action -eq 'cancel') {
            Write-Host "  Cancelled - nothing selected." -ForegroundColor Yellow
            return @()
        }
        $keys = @()
        for ($i = 0; $i -lt $script:Catalog.Count; $i++) {
            if ($state[$i]) { $keys += $script:Catalog[$i].Key }
        }
        return $keys
    }
}

function Select-MenuInteractiveSafe {
    <#
      Returns the selected keys, or $null if the picker failed part-way through.

      Test-PickerSupported only proves the picker can *start*. It can still die
      mid-draw - SetCursorPosition throws ArgumentOutOfRange if the window is
      resized smaller between frames - and $ErrorActionPreference is 'Stop' here,
      so an unguarded throw would take the whole installer with it. Returning $null
      lets the caller fall back to the numbered menu, which is what the docs promise.
    #>
    try {
        return ,@(Select-MenuInteractive)
    } catch {
        Write-Warn2 "the cursor menu stopped working ($($_.Exception.Message)) - falling back to the numbered menu."
        try { [Console]::CursorVisible = $true } catch { }
        return $null
    }
}

function Show-InstallMenu {
    Write-Host ""
    Write-Host "  Select what to install" -ForegroundColor Cyan
    Write-Host "  ----------------------" -ForegroundColor Cyan
    for ($i = 0; $i -lt $script:Catalog.Count; $i++) {
        $item = $script:Catalog[$i]
        $mark = if ($item.Default) { 'x' } else { ' ' }
        Write-Host ("  {0,2}  [{1}]  {2}" -f ($i + 1), $mark, (Get-MenuLabel $i))
    }
    Write-Host ""
    Write-Host "  [x] marks the default set." -ForegroundColor DarkGray
    Write-Host "  A = all   D = defaults   N = none   or numbers like 1,3,7-9" -ForegroundColor DarkGray
    Write-Host "  Rows marked > hold several items; pick inside them with the arrow" -ForegroundColor DarkGray
    Write-Host "  keys, or non-interactively with -Skills / -Team / -Community /" -ForegroundColor DarkGray
    Write-Host "  -Plugins (names, numbers, all, none)" -ForegroundColor DarkGray
}

function Invoke-SharedSelection {
    # CLDDEV-336: where Find-SharedCore allows it, installer_selection.py settles a
    # flag-driven selection and, given -Answer, what was typed at the numbered menu.
    # Any doubt returns $false before anything changes, so Select-InstallItems stays.
    param([hashtable]$Specs, [string]$Answer)
    $answering = $PSBoundParameters.ContainsKey('Answer')
    $ErrorActionPreference = 'Continue'
    try {
        $pyArgs = @($PSCommandPath, '--plan')
        # A typed answer says nothing about the groups: their ticks are already here.
        $typed = "$Select"
        $groups = $script:Groups
        if ($answering) { $pyArgs += "--answer=$Answer"; $typed = $Answer; $groups = @() }
        elseif ($All) { $pyArgs += '--all' }
        elseif ($Select) { $pyArgs += "--select=$Select" }
        elseif ($NonInteractive) { $pyArgs += '--non-interactive' }
        else { return $false }
        if ($SkipBootstrap) { $pyArgs += '--skip-bootstrap' }
        foreach ($group in $groups) {
            $spec = $Specs[$group.MenuKey]
            if (-not $spec) { continue }
            $pyArgs += "--group=$($group.MenuKey)=$spec"
            $typed += " $spec"
        }
        # A leading zero or a very long number is read differently here and in Python.
        if ($typed -match '(^|[^0-9])0[0-9]|[0-9]{10}') { return $false }
        # Anything else (quotes, '*') reaches the two differently, so it stays here.
        if ($typed -cnotmatch '^[A-Za-z0-9 ,._-]*\z') { return $false }

        $module = Find-SharedCore 'installer_selection.py'
        if (-not $module) { return $false }
        $plan = @(& $script:SharedPython -I $module @pyArgs 2>$null)
        if ($LASTEXITCODE -ne 0 -or $plan.Count -eq 0 -or $plan[-1] -cne 'end') { return $false }

        # Read it all before applying any of it: each record must fit this script's catalogue.
        $rows = @($script:Catalog | ForEach-Object { $_.Key })
        $records = @(foreach ($line in $plan) { , @($line -split "`t", 3) })
        foreach ($record in $records) {
            switch -CaseSensitive ($record[0]) {
                'out' {}
                'err' {}
                'end' {}
                'row' { if ($rows -cnotcontains $record[1]) { return $false } }
                'pick' {
                    $group = Get-Group $record[1]
                    if (-not $group -or $record[2] -cnotmatch '^[01]+\z' -or
                        $record[2].Length -ne @(Get-GroupCatalog $group).Count) { return $false }
                }
                default { return $false }
            }
        }
        $script:Selected = @{}
        foreach ($record in $records) {
            switch -CaseSensitive ($record[0]) {
                'row' { $script:Selected[$record[1]] = $true }
                'pick' {
                    $entries = @(Get-GroupCatalog (Get-Group $record[1]))
                    for ($i = 0; $i -lt $entries.Count; $i++) {
                        $entries[$i].Selected = ($record[2][$i] -eq [char]'1')
                    }
                }
                { $_ -in 'out', 'err' } {
                    if ($record[1].StartsWith('    WARN: ')) { Write-Warn2 $record[1].Substring(10) }
                    else { Write-Host $record[1] -ForegroundColor DarkGray }
                }
            }
        }
        return $true
    } catch {
        return $false
    }
}

function Select-InstallItems {
    $defaults = @($script:Catalog | Where-Object { $_.Default } | ForEach-Object { $_.Key })
    $everything = @($script:Catalog | ForEach-Object { $_.Key })

    # A -<Group> spec is a non-interactive answer in its own right: it settles that
    # group's list before anything is drawn, so it composes with -All and
    # -NonInteractive.
    $specs = @{ 'own-skills' = $Skills; 'team' = $Team; 'community' = $Community
                'repo-plugins' = $Plugins; 'skill-sets' = $SkillSets }
    if (Invoke-SharedSelection $specs) { return }
    foreach ($group in $script:Groups) {
        $spec = $specs[$group.MenuKey]
        if (-not $spec) { continue }
        Expand-GroupSpec $group $spec
        Write-Host ("{0} from {1} '{2}' ({3} of {4})." -f $group.Noun, $group.Flag, $spec,
            (Get-GroupSelectedCount $group), (Get-GroupCatalog $group).Count) -ForegroundColor DarkGray
    }

    $keys = @()
    $interactive = $false
    if ($All) {
        $keys = $everything
        Write-Host "Selecting every item (-All)." -ForegroundColor DarkGray
    } elseif ($Select) {
        $keys = Expand-SelectionSpec $Select
        Write-Host "Selecting from -Select '$Select'." -ForegroundColor DarkGray
    } elseif ($NonInteractive) {
        $keys = $defaults
        Write-Host "Selecting the default set (-NonInteractive)." -ForegroundColor DarkGray
    } elseif ((Test-PickerSupported) -and ($null -ne ($keys = Select-MenuInteractiveSafe))) {
        # Nothing more to do - Select-MenuInteractiveSafe returned a (possibly empty)
        # selection. It returns $null only when the picker itself failed, which drops
        # through to the numbered menu below rather than taking the script down.
        $interactive = $true
    } else {
        $interactive = $true
        Show-InstallMenu
        $answer = "$(Read-Host '  Select [D]')".Trim()
        if ([string]::IsNullOrWhiteSpace($answer)) { $answer = 'D' }
        if (Invoke-SharedSelection $specs -Answer $answer) { return }
        switch -Regex ($answer) {
            '^(?i)a(ll)?$'       { $keys = $everything; break }
            '^(?i)d(efaults?)?$' { $keys = $defaults;   break }
            '^(?i)n(one)?$'      { $keys = @();         break }
            default              { $keys = Expand-SelectionSpec $answer }
        }
    }

    $script:Selected = @{}
    foreach ($k in $keys) { $script:Selected[$k] = $true }

    # A -<Group> spec is also a statement that you want that row: naming plugins inside
    # a row that is off by default (-Plugins crew) would otherwise print a tidy summary
    # and install nothing. Only when something in the group is actually ticked, so
    # '-Plugins none' still means none - and never after the menu, where unticking the
    # row (or pressing Q) is a decision this must not quietly reverse.
    foreach ($group in $script:Groups) {
        if ($interactive) { break }
        $spec = $specs[$group.MenuKey]
        if (-not $spec) { continue }
        if ((Get-GroupSelectedCount $group) -eq 0) { continue }
        if (-not $script:Selected[$group.MenuKey]) {
            $script:Selected[$group.MenuKey] = $true
            Write-Host ("Also selecting '{0}' - {1} names items inside it." -f $group.MenuKey, $group.Flag) -ForegroundColor DarkGray
        }
    }

    if ($SkipBootstrap) {
        # -SkipBootstrap predates the menu, where it meant "prerequisites and the CLI
        # only". Keep that meaning by intersecting the selection rather than replacing it.
        foreach ($item in $script:Catalog) {
            if ($item.Key -ne 'prereqs' -and $item.Key -ne 'cli') { $script:Selected.Remove($item.Key) }
        }
        Write-Host "Narrowed to prerequisites + CLI (-SkipBootstrap)." -ForegroundColor DarkGray
    }
}

function Show-Selection {
    $chosen = @($script:Catalog | Where-Object { Test-Selected $_.Key })
    Write-Host ""
    if ($chosen.Count -eq 0) {
        Write-Host "  Nothing selected." -ForegroundColor Yellow
        return
    }
    Write-Host "  Will install ($($chosen.Count) item(s)):" -ForegroundColor Cyan
    for ($i = 0; $i -lt $script:Catalog.Count; $i++) {
        if (Test-Selected $script:Catalog[$i].Key) { Write-Host "    - $(Get-MenuLabel $i)" }
    }
    # Spell out any sub-selection: a row that says "3 of 25" is not enough to review.
    foreach ($group in $script:Groups) {
        if (-not (Test-Selected $group.MenuKey)) { continue }
        $catalog = Get-GroupCatalog $group
        $picked = Get-GroupSelectedCount $group
        if ($picked -eq 0) {
            # Only this repo's own row registers its marketplace regardless; for the
            # others registration follows a ticked plugin, so an empty group installs
            # and registers nothing at all.
            if ($group.MenuKey -eq 'own-skills') {
                Write-Warn2 "no $($group.Noun) selected - the marketplace will be registered but nothing installed from it. Re-run with $($group.Flag) all to get them."
            } else {
                Write-Warn2 "no $($group.Noun) selected - this item will install nothing and register no marketplace. Re-run with $($group.Flag) all to get them."
            }
        } elseif ($picked -lt $catalog.Count) {
            Write-Host "      $($group.Noun):" -ForegroundColor Cyan
            foreach ($e in ($catalog | Where-Object { $_.Selected })) { Write-Host "        - $($e.Key)" }
        }
    }
}

function Select-SkillUIGuide {
    # Asked up front with the menu, like every other interactive answer, so the install
    # run itself stays unattended. The guide is printed at the end of the SkillUI step.
    if (-not (Test-Selected 'skillui')) { return $false }
    if ($SkillUIGuide) { return $true }
    if ($NonInteractive -or $All -or $Select) { return $true }
    Write-Host ""
    Write-Host "  SkillUI extracts a design system from any URL into a folder" -ForegroundColor Cyan
    Write-Host "  Claude Code can build against. It ships a short quick start." -ForegroundColor DarkGray
    $answer = "$(Read-Host '  Print the SkillUI quick start after installing? [Y/n]')".Trim()
    return (-not ($answer -match '^(?i)n(o)?$'))
}

# --- notify skill setup -------------------------------------------------------

function Test-SkillSelected {
    # 'notify' is a sub-picker entry, not a top-level menu key, so Test-Selected would
    # always say no. Look it up in the skill catalog instead, and only count it when
    # this repo's marketplace item is itself selected.
    param([string]$Key)
    if (-not (Test-Selected 'own-skills')) { return $false }
    return @($script:SkillCatalog | Where-Object { $_.Key -eq $Key -and $_.Selected }).Count -gt 0
}

function Show-NotifyPrereqs {
    # Printed whether or not they opt into the config scaffold - a headless run should
    # still see what it owes.
    Write-Host "    Prerequisites:"
    Write-Host "      1. Python 3.8+ on PATH. No pip packages - the scripts are stdlib only."
    Write-Host "      2. A Telegram bot: message @BotFather, send /newbot, keep the token."
    Write-Host "      3. Message your new bot once (it cannot open a chat with you first),"
    Write-Host "         then run scripts\telegram_get_chat_id.py to read your chat_id."
    Write-Host "      4. `$env:TELEGRAM_BOT_TOKEN set in your shell - the config file only"
    Write-Host "         names the env var, it never stores the token."
    Write-Host "      5. A config at $HOME\.config\notify\config.json (global) or .\.notify.json"
    Write-Host "         (per project), holding telegram.chat_id."
    Write-Host "      6. Outbound HTTPS to api.telegram.org, and the bot in polling mode -"
    Write-Host "         a webhook on the bot makes getUpdates return 409. One poller per bot."
    Write-Host "    Optional:"
    Write-Host "      - topics mode (one thread per job): a forum supergroup with Topics on,"
    Write-Host "        the bot an admin with Manage Topics, and notifyd.py kept running."
    Write-Host "        Bare free-text answers there also need Group Privacy off in BotFather;"
    Write-Host "        button taps and reply-to work either way."
    Write-Host "      - email: backend smtp needs SMTP_USER/SMTP_PASS (an app password for"
    Write-Host "        Gmail/M365); backend connector needs an M365 or Gmail MCP connector"
    Write-Host "        and only works while a Claude session is driving."
    Write-Host "    Walkthroughs: references\get-bot-token.md, references\windows.md."
}

function Select-NotifySetup {
    # Asked up front with the menu, like every other interactive answer.
    if (-not (Test-SkillSelected 'notify')) { return $false }
    Write-Host ""
    Write-Host "  The notify skill pings your phone or inbox about a job - Telegram" -ForegroundColor Cyan
    Write-Host "  (two-way, so it can ask you a question and wait) or email." -ForegroundColor DarkGray
    Show-NotifyPrereqs
    if ($NotifySetup) { return $true }
    if ($NonInteractive -or $All -or $Select) { return $false }
    $answer = "$(Read-Host "  Scaffold $HOME\.config\notify\config.json now? [y/N]")".Trim()
    return ($answer -match '^(?i)y(es)?$')
}

function Install-NotifyConfig {
    # Deliberately writes no secrets: the config names TELEGRAM_BOT_TOKEN, the user sets
    # it. An existing config is never overwritten. notify.py resolves the global config
    # with os.path.expanduser('~/.config/notify/config.json'), so on Windows that is
    # $HOME\.config\notify - not %APPDATA%.
    $dir = Join-Path $HOME '.config\notify'
    $target = Join-Path $dir 'config.json'

    $py = Get-Command python3 -ErrorAction SilentlyContinue
    if (-not $py) { $py = Get-Command python -ErrorAction SilentlyContinue }
    if ($py) { Write-Ok "python found at $($py.Source)" }
    else { Write-Warn2 "python is not on PATH - notify's scripts need it. Install it and re-run." }

    if (Test-Path $target) {
        Write-Skip "notify config already exists at $target - left as it is"
    } else {
        $src = Get-ChildItem -Path (Join-Path (Get-ClaudeConfigRoot) 'plugins') -Filter 'config.example.json' -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match '[\\/]notify[\\/]assets[\\/]' } | Select-Object -First 1
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        if ($src) {
            Copy-Item -Path $src.FullName -Destination $target
        } else {
            # Same key set as the skill's assets/config.example.json, but in 'dm' mode
            # with a placeholder chat_id: 'topics' needs a forum supergroup nobody has yet.
            $starter = @'
{
  "default_channel": "telegram",
  "telegram": { "bot_token_env": "TELEGRAM_BOT_TOKEN", "chat_id": "REPLACE_ME", "mode": "dm" },
  "dispatcher": { "enabled": false, "spool_dir": "~/.local/state/notify/spool", "close_topic_on_complete": true },
  "email": {
    "backend": "smtp", "to": "me@example.com", "from": "claude-jobs@example.com",
    "smtp": { "provider": "gmail", "username_env": "SMTP_USER", "password_env": "SMTP_PASS" }
  },
  "events": { "complete": true, "error": true, "question": true, "info": true },
  "reply": { "enabled": true, "timeout_seconds": 3600 }
}
'@
            Set-Content -Path $target -Value $starter -Encoding utf8
        }
        $script:Summary.Installed++
        Write-Ok "wrote a starter config to $target"
    }

    Write-Host ""
    Write-Host "    Finish notify setup" -ForegroundColor Cyan
    Write-Host "    1. @BotFather -> /newbot -> copy the token, then:"
    Write-Host "         `$env:TELEGRAM_BOT_TOKEN = '123456789:AAE...'      # this session"
    Write-Host "         setx TELEGRAM_BOT_TOKEN '123456789:AAE...'        # future shells"
    Write-Host "    2. Message your bot once, then run telegram_get_chat_id.py and put the"
    Write-Host "       printed chat_id into telegram.chat_id in $target"
    Write-Host "    3. Test it:  python notify.py -e info -m 'hello' --dry-run"
    Write-Host "    Or let Claude do the whole thing for you: run /notify-setup in a session."
}

# --- Claude Code CLI update check --------------------------------------------

function Get-ClaudeLocalVersion {
    # 'claude --version' prints '2.1.226 (Claude Code)', and anything wrapping it (a
    # proxy, a shell function) can print a banner first - take the last line and its
    # leading semver rather than the whole string.
    try {
        $out = @(claude --version 2>$null)
    } catch {
        return $null
    }
    if (-not $out) { return $null }
    $last = "$($out[-1])"
    if ($last -match '(\d+\.\d+\.\d+)') { return $Matches[1] }
    return $null
}

function Test-ClaudeFromNpm {
    # Claude Code also ships a native installer. Reading the version tells us nothing
    # about which one put it there, and 'npm install -g' onto a native install lays a
    # second copy down beside the first. Only npm-owned installs get updated here.
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { return $false }
    try {
        npm ls -g --depth=0 '@anthropic-ai/claude-code' 2>&1 | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Update-ClaudeCli {
    # Runs when claude is already present. Never throws: a failed *update* leaves an
    # installed, working CLI behind, the same reasoning as Install-ClaudePlugin.
    param([string]$Source)
    $installed = Get-ClaudeLocalVersion
    if (-not $installed) {
        Write-Warn2 "could not read the installed Claude Code version - skipping the update check."
        return
    }
    if ($NoUpdate) {
        Write-Skip "Claude Code $installed installed at $Source (-NoUpdate set, not checking for a newer one)"
        return
    }
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        Write-Warn2 "npm not found on PATH - cannot check whether Claude Code $installed is current."
        return
    }
    # Native commands write to stderr for ordinary progress noise, and under
    # $ErrorActionPreference = 'Stop' a redirected stderr line becomes a terminating
    # error - so this needs the try/catch, not just 2>$null.
    $latest = $null
    try {
        $latest = "$(npm view '@anthropic-ai/claude-code' version 2>&1 | Select-Object -Last 1)".Trim()
    } catch {
        $latest = $null
    }
    if (-not ($latest -match '^\d+\.\d+\.\d+')) {
        Write-Warn2 "could not reach the npm registry - skipping the Claude Code update check."
        return
    }
    # Equal, or local *ahead* (a prerelease, or a dist-tag that moved back): installing
    # @latest there would be a downgrade.
    $behind = $false
    try { $behind = ([version]$installed -lt [version]$latest) } catch { $behind = ($installed -ne $latest) }
    if (-not $behind) {
        Write-Skip "Claude Code $installed is up to date (npm latest: $latest)"
        return
    }
    if (-not (Test-ClaudeFromNpm)) {
        Write-Warn2 "Claude Code $installed -> $latest available, but this install did not come from npm ($Source) - update it the way you installed it."
        return
    }
    Write-Step "Claude Code $installed -> $latest available"
    npm install -g '@anthropic-ai/claude-code@latest'
    if ($LASTEXITCODE -ne 0) {
        Write-Warn2 "the Claude Code update failed - keeping $installed."
        return
    }
    Sync-SessionEnvironment
    $script:Summary.Updated++
    Write-Ok "Claude Code updated $installed -> $(Get-ClaudeLocalVersion)"
}

# --- Selection ----------------------------------------------------------------

$script:IsElevated = Test-Admin

Select-InstallItems
Show-Selection

$chosenCount = @($script:Catalog | Where-Object { Test-Selected $_.Key }).Count
if ($chosenCount -eq 0) {
    Write-Host "`nNothing to do." -ForegroundColor Yellow
    # Every exit path has to hand the caller's shell back (see the note at the top);
    # this early return would otherwise leave an iex'd session on 'Stop'.
    $ErrorActionPreference = $script:PreviousErrorActionPreference
    return
}

if ($DryRun) {
    Write-Host "`n-DryRun: stopping here. Nothing was installed." -ForegroundColor Yellow
    # Every exit path has to hand the caller's shell back (see the note at the top).
    $ErrorActionPreference = $script:PreviousErrorActionPreference
    return
}

$script:SkillUIGuideChoice = Select-SkillUIGuide
$script:NotifySetupChoice = Select-NotifySetup

if ((Test-Selected 'prereqs') -and -not $script:IsElevated) {
    Write-Step "Not running as Administrator"
    Write-Warn2 "Skipping Chocolatey and Chocolatey packages (git/awscli/nodejs/python)."
    Write-Warn2 "Re-run from an elevated prompt to install those. Every other selected item still runs."
}

# --- 1. Chocolatey + packages -------------------------------------------------
if ((Test-Selected 'prereqs') -and $script:IsElevated) {
    Invoke-Step "Install Chocolatey package manager" {
        if (Get-Command choco -ErrorAction SilentlyContinue) {
            Write-Skip "Chocolatey already installed ($(choco --version))"
            return
        }
        Set-ExecutionPolicy Bypass -Scope Process -Force
        [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.ServicePointManager]::SecurityProtocol -bor 3072
        Invoke-Expression ((New-Object System.Net.WebClient).DownloadString('https://community.chocolatey.org/install.ps1'))
        Sync-SessionEnvironment
        $script:Summary.Installed++
        Write-Ok "Chocolatey installed"
    }

    $chocoPackages = @('git', 'awscli', 'nodejs', 'python')
    $packageProbe = @{ git = 'git'; awscli = 'aws'; nodejs = 'npm'; python = 'python' }
    foreach ($pkg in $chocoPackages) {
        $probe = $packageProbe[$pkg]
        Invoke-Step "Chocolatey package: $pkg" {
            $state = Test-ChocoPackageInstalled -Package $pkg -Probe $probe
            if ($state.Present) {
                Write-Skip "$pkg already installed - $($state.How)"
                return
            }
            choco install $pkg -y --no-progress
            # Refresh before the next package so this session picks up the new PATH
            # entries and vars - git especially, since later steps shell out to it.
            Sync-SessionEnvironment
            Get-ChocoInstalled -Refresh | Out-Null
            if ($probe -and -not (Get-Command $probe -ErrorAction SilentlyContinue)) {
                Write-Warn2 "$pkg installed but '$probe' is still not resolvable in this session - you may need a new shell."
            } else {
                Write-Ok "$pkg installed ('$probe' resolved)"
            }
            $script:Summary.Installed++
        }
    }
}

# --- 1b. Python and Rust, both required --------------------------------------
# Not a menu row: every run that installs anything needs both, so this runs whatever was
# selected, and the run stops here when either cannot be provided. What is already there
# is only reported. Everything comes from winget, or Chocolatey in an elevated prompt, or
# for Rust from rustup's own installer, pinned below (rustup then fetches the toolchain
# itself, checked against its own manifest); no download is piped into a shell. The .sh
# has the same steps in the same order with the same wording.
$script:RequiredPython = '3.8'
$script:RequiredRust = '1.85'      # the first release that builds edition 2024
$script:RustToolchain = '1.101.0'  # the channel in rust-toolchain.toml, in rust/crew-hook or plugin/crew/hooks/native/crew-hook
# rustup's installer, for when winget and Chocolatey cannot provide rustup. The .sh says
# how to move the pin; both scripts pin the same version.
$script:RustupVersion = '1.29.4'
$script:RustupSha256 = @{
    'x86_64-pc-windows-msvc'  = '0dc87b5146cae6cc2f7dd73ba0c44d5937cdbb50b3937d6a5bb3b9a8f303876b'
    'aarch64-pc-windows-msvc' = '0d1c9c7694cc96d5d578fbc014b0dad3ee9672759a8647e2db36198ba9fa8297'
}
$script:LinkerNote = ''

function Invoke-Probe {
    # What the command printed, or $null when it is missing, does not start or exits
    # non-zero. EAP is local: 5.1 turns redirected stderr into an error under 'Stop'.
    param([string]$Name, [string[]]$Arguments)
    $ErrorActionPreference = 'Continue'
    $cmd = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cmd) { return $null }
    try {
        $out = & $cmd.Source @Arguments 2>$null
        if ($LASTEXITCODE -eq 0) { return "$out".Trim() }
    } catch {
        return $null
    }
    return $null
}

function Test-VersionAtLeast {
    # Anything that is not a version is not new enough.
    param([string]$Version, [string]$Minimum)
    if ($Version -notmatch '^(\d+\.\d+)') { return $false }
    return ([version]$Matches[1] -ge [version]$Minimum)
}

function Get-WorkingPython {
    $script:OldPython = $null
    # Runs each candidate: the Microsoft Store puts a 'python' on PATH that is not one.
    foreach ($name in 'python3', 'python', 'py') {
        $ver = Invoke-Probe $name @('-I', '-c', "import sys; print('.'.join(map(str, sys.version_info[:3])))")
        if ($ver -notmatch '^[0-9]+\.[0-9]+\.[0-9]+$') { continue }
        if (Test-VersionAtLeast $ver $script:RequiredPython) { return "$name $ver" }
        if (-not $script:OldPython) { $script:OldPython = "$name $ver" }
    }
    return $null
}

function Install-RequiredPackage {
    # Tries winget, then Chocolatey where elevated, until $Ready answers. The exit codes
    # are not trusted: winget's "already installed" is non-zero.
    param([string]$WingetId, [string[]]$WingetExtra, [string]$ChocoName, [scriptblock]$Ready)
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Step "Installing with winget: $WingetId"
        winget install --id $WingetId --exact --source winget --silent `
            --accept-package-agreements --accept-source-agreements @WingetExtra | Out-Host
        Sync-SessionEnvironment
        if (& $Ready) { return }
    }
    if ($script:IsElevated -and (Get-Command choco -ErrorAction SilentlyContinue)) {
        Write-Step "Installing with choco: $ChocoName"
        choco install $ChocoName -y --no-progress | Out-Host
        Sync-SessionEnvironment
    }
}

function Confirm-RequiredPython {
    $found = Get-WorkingPython
    if ($found) { Write-Skip "Python already installed ($found)"; return }
    # --scope user: no Administrator needed.
    Install-RequiredPackage 'Python.Python.3.13' @('--scope', 'user') 'python' { Get-WorkingPython }
    $found = Get-WorkingPython
    if (-not $found) {
        if ($script:OldPython) {
            throw "$script:OldPython is older than Python $script:RequiredPython. This script does not replace it. Get Python from https://www.python.org/downloads/, put it ahead of the old one on PATH and re-run."
        }
        throw "no Python $script:RequiredPython or later runs after trying to install it with winget or an elevated Chocolatey. Install it yourself from https://www.python.org/downloads/."
    }
    $script:Summary.Installed++
    Write-Ok "Python installed ($found)"
}

function Test-Application {
    # Whether any of these is a program on PATH, or at the path given.
    param([string[]]$Name)
    return [bool](Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue)
}

function Add-RustToPath {
    # Puts a Rust that is not on this session's PATH there; $false when it found none. A
    # rustup goes ahead of another Rust, which may be too old. rustup's installer writes
    # its directory to the User PATH itself.
    if (Test-Application 'rustup') { return $false }
    $cargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $HOME '.cargo' }
    $bin = Join-Path $cargoHome 'bin'
    if ((Test-Application (Join-Path $bin 'rustup')) -or
        ((Test-Application (Join-Path $bin 'cargo')) -and -not (Test-Application 'cargo', 'rustc'))) {
        $env:PATH = $bin + [IO.Path]::PathSeparator + $env:PATH
        return $true
    }
    return $false
}

function Get-RustVersion {
    # Both have to run: rustup's proxies are on PATH even when no toolchain is installed.
    if ($null -eq (Invoke-Probe 'cargo' @('--version'))) { return $null }
    if ((Invoke-Probe 'rustc' @('--version')) -match '^rustc (\S+)') { return $Matches[1] }
    return $null
}

function Get-UsableRust {
    $ver = Get-RustVersion
    if (Test-VersionAtLeast $ver $script:RequiredRust) { return $ver }
    # An older default is the user's choice; the toolchain this repo pins is enough.
    if ($null -ne (Invoke-Probe 'rustup' @('run', $script:RustToolchain, 'cargo', '--version'))) {
        return "$script:RustToolchain, a rustup toolchain that is not the default"
    }
    return $null
}

function Get-WorkingRust {
    # What is on PATH comes first; looking further is only for when that is not enough.
    $found = Get-UsableRust
    if (-not $found -and (Add-RustToPath)) { $found = Get-UsableRust }
    return $found
}

function Get-RustupTarget {
    # The pinned build for this machine, or $null when there is none.
    $cpu = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
    if ($cpu -eq 'AMD64') { return 'x86_64-pc-windows-msvc' }
    if ($cpu -eq 'ARM64') { return 'aarch64-pc-windows-msvc' }
    return $null
}

function Save-RustupInit {
    param([string]$Url, [string]$OutFile)
    $ProgressPreference = 'SilentlyContinue'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing
}

function Get-Sha256 {
    # Not Get-FileHash: a 5.1 started from PowerShell 7's environment cannot load it.
    param([string]$Path)
    $sha = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try {
        return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
    } finally {
        $stream.Dispose()
        $sha.Dispose()
    }
}

function Invoke-RustupInit {
    # rustup reports progress on stderr, which 'Stop' must not turn into a failure.
    param([string]$Path, [string[]]$Arguments)
    $ErrorActionPreference = 'Continue'
    & $Path @Arguments | Out-Host
}

function Install-DownloadedRustup {
    # rustup's own installer: fetched to a file, checked against the pin, and only then run.
    # Only warns: the caller checks whether Rust works.
    $target = Get-RustupTarget
    if (-not $target) {
        Write-Warn2 "no pinned rustup installer for this machine ($env:PROCESSOR_ARCHITECTURE)."
        return
    }
    $url = "https://static.rust-lang.org/rustup/archive/$script:RustupVersion/$target/rustup-init.exe"
    $want = $script:RustupSha256[$target]
    $dir = Join-Path ([IO.Path]::GetTempPath()) ('rustup-' + [IO.Path]::GetRandomFileName())
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    try {
        Write-Step "Downloading rustup's installer: $url"
        # The file has to be called rustup-init: it decides what to be from its own name.
        $exe = Join-Path $dir 'rustup-init.exe'
        try {
            Save-RustupInit $url $exe
        } catch {
            Write-Warn2 "could not download $url. $($_.Exception.Message)"
            return
        }
        try {
            $got = Get-Sha256 $exe
        } catch {
            Write-Warn2 "cannot verify rustup's installer: its sha256 could not be computed. Refusing to run it."
            return
        }
        if ($got -ne $want) {
            Write-Warn2 "sha256 MISMATCH on rustup's installer $script:RustupVersion - refusing to run it. Expected $want, got $got. Either the pin in this script is stale or what $url served is not what was pinned."
            return
        }
        Invoke-RustupInit $exe @('-y', '--profile', 'minimal', '--default-toolchain', $script:RustToolchain)
        Sync-SessionEnvironment
    } finally {
        Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Confirm-RequiredRust {
    $found = Get-WorkingRust
    if ($found) { Write-Skip "Rust already installed ($found)"; return }
    if (-not (Get-Command rustup -ErrorAction SilentlyContinue)) {
        if (Get-Command rustc, cargo -CommandType Application -ErrorAction SilentlyContinue) {
            $ver = Get-RustVersion
            if (-not $ver) { $ver = 'could not tell' }
            throw "a Rust that rustup does not manage is installed (version: $ver) and is not a working $script:RequiredRust or later. This script does not replace it: update it, remove it, or install rustup beside it from https://rustup.rs, and re-run."
        }
        Install-RequiredPackage 'Rustlang.Rustup' @() 'rustup.install' { Get-WorkingRust }
        $found = Get-WorkingRust
        if (-not $found -and -not (Test-Application 'rustup')) {
            Install-DownloadedRustup
            $found = Get-WorkingRust
        }
    }
    if (-not $found -and (Get-Command rustup -ErrorAction SilentlyContinue)) {
        # rustup reports progress on stderr, which 'Stop' must not turn into a failure.
        $ErrorActionPreference = 'Continue'
        rustup toolchain install $script:RustToolchain --profile minimal | Out-Host
        # Only where there is no default that runs: an existing default is left alone.
        if (-not (Get-RustVersion)) { rustup default $script:RustToolchain | Out-Host }
        $ErrorActionPreference = 'Stop'
        $found = Get-WorkingRust
    }
    if (-not $found) {
        throw "no Rust $script:RequiredRust or later runs after trying to install it with winget or an elevated Chocolatey, and with rustup's own installer. Install it yourself from https://rustup.rs."
    }
    $script:Summary.Installed++
    Write-Ok "Rust installed ($found)"
}

function Get-VsWherePath {
    # Every Visual Studio and Build Tools installer puts it here.
    return "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
}

function Confirm-RustLinker {
    # Never stops the run, and never installs: the C++ build tools are a multi-gigabyte
    # machine-wide install that needs Administrator, so that is the user's to start.
    $hostLine = Invoke-Probe 'rustc' @('-vV')
    if ($hostLine -match 'windows-gnu') { Write-Skip "C linker comes with this Rust (a windows-gnu toolchain)"; return }
    $component = if ($hostLine -match 'host: aarch64') { 'ARM64' } else { 'x86.x64' }
    $state = 'were not found'
    $vswhere = Get-VsWherePath
    if (Test-Path $vswhere) {
        $where = Invoke-Probe $vswhere @('-products', '*', '-latest', '-property', 'installationPath',
            '-requires', "Microsoft.VisualStudio.Component.VC.Tools.$component")
        if ($where) { Write-Skip "C linker already installed ($where)"; return }
        if ($null -eq $where) { $state = 'could not be checked (vswhere failed)' }
    }
    $script:LinkerNote = "Rust may not be able to build anything yet: the Microsoft C++ build tools $state. This script does not install them (they need Administrator). From an elevated prompt: winget install --id Microsoft.VisualStudio.BuildTools --exact --source winget --override '--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended'"
    Write-Warn2 $script:LinkerNote
}

# The calls. scripts/_test/installer-requirements.py runs this whole section.
# Missing until a step has shown otherwise.
$script:MissingRequired = @('Python', 'Rust')
Invoke-Step "Required: Python $script:RequiredPython or later" {
    Confirm-RequiredPython
    $script:MissingRequired = @($script:MissingRequired | Where-Object { $_ -ne 'Python' })
}
Invoke-Step "Required: Rust $script:RequiredRust or later" {
    Confirm-RequiredRust
    $script:MissingRequired = @($script:MissingRequired | Where-Object { $_ -ne 'Rust' })
}
if ($script:MissingRequired.Count -gt 0) {
    # Every exit path has to hand the caller's shell back (see the note at the top).
    # 'throw', not 'exit': under 'irm | iex' an exit would close the user's window.
    $ErrorActionPreference = $script:PreviousErrorActionPreference
    throw "Stopping: Python and Rust are both required. Missing: $($script:MissingRequired -join ' '). Nothing after this step was installed. Install what is missing and re-run."
    return  # 'throw' alone goes on when the caller's preference is SilentlyContinue
}
Invoke-Step "Required: a C linker for Rust" { Confirm-RustLinker }

# --- 2. Claude Code CLI ------------------------------------------------------
if (Test-Selected 'cli') {
    Invoke-Step "Install Claude Code CLI" {
        Sync-SessionEnvironment
        $existing = Get-Command claude -ErrorAction SilentlyContinue
        if ($existing) {
            Update-ClaudeCli -Source $existing.Source
            return
        }
        if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
            throw "npm not found on PATH after installing nodejs - open a new shell and re-run this script."
        }
        npm install -g @anthropic-ai/claude-code
        Sync-SessionEnvironment
        $script:Summary.Installed++
    }

    Invoke-Step "Export Claude Code CLI path to PATH" {
        $npmPrefix = (npm config get prefix).Trim()
        if (-not $npmPrefix) {
            throw "Could not resolve npm global prefix."
        }
        $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
        if ($userPath -notlike "*$npmPrefix*") {
            $newPath = if ([string]::IsNullOrEmpty($userPath)) { $npmPrefix } else { "$userPath;$npmPrefix" }
            [Environment]::SetEnvironmentVariable('Path', $newPath, 'User')
            Write-Ok "Added '$npmPrefix' to the User PATH (persists across sessions)."
        } else {
            Write-Skip "'$npmPrefix' is already on the User PATH."
        }
        [Environment]::SetEnvironmentVariable('CLAUDE_CODE_HOME', $npmPrefix, 'User')
        Sync-SessionEnvironment

        $claudeCmd = Get-Command claude -ErrorAction SilentlyContinue
        if ($claudeCmd) {
            Write-Ok "claude resolved at $($claudeCmd.Source)"
        } else {
            Write-Warn2 "claude not found on PATH in this session - open a new shell for the PATH change to take effect."
        }
    }
}

# --- Skill-level Python dependencies -----------------------------------------
# The .sh half's run_skill_preflights, same behaviour and the same user-facing text.
# `claude plugin install` copies a skill's files and nothing else, so a skill whose
# scripts import third-party packages - doc-builder needs python-docx, PyMuPDF,
# Pillow, numpy and, here, pywin32 - installed "successfully" and then failed on the
# first document with ModuleNotFoundError. Neither half of this pair had ever run a
# skill's requirements.txt or its preflight: grep for either name returned zero hits
# outside comments, on every OS.
#
# This RUNS each selected skill's own scripts\preflight.py in that script's
# REPORT-ONLY mode - no --install, and stdin redirected from an empty file so its
# confirm() prompt cannot fire and cannot hang this installer - then reprints what is
# missing on STDERR with the exact command to fix it. It installs nothing, for two
# reasons that are separate and both sufficient:
#
#   1. PEP 668. On a managed interpreter `pip install --user` exits 1 with
#      externally-managed-environment. This pair already refuses to pass
#      --break-system-packages for uv; overriding a distribution's own guard to
#      install a document library is no more this script's call to make than it was
#      there. Windows is not usually the PEP 668 case, and the two halves still say
#      the same thing here on purpose - a user reading the Linux docs and running the
#      Windows script must not get a different promise.
#   2. `preflight.py --venv` WOULD succeed under PEP 668, and is still the wrong
#      thing: it installs into <skill>\.venv and prints "run the scripts with this
#      interpreter". Nothing makes that happen - the skill names the venv as an
#      option, not as its default - so the packages would be installed, unused, and
#      the skill would still fail while this step reported success. That is this
#      repo's named recurring bug, and it is why this step reports rather than
#      installs.
#
# It never fails the run.
function Resolve-PythonCommand {
    # python3, then python, then py. The caller WARNS on a failure here rather than
    # carrying on with an empty string - a silently absent interpreter is how a check
    # ends up reporting that it ran. 'py' is the Windows launcher and is last because
    # it can resolve to an interpreter the skill's scripts were not installed under.
    foreach ($name in @('python3', 'python', 'py')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    return $null
}

function Get-SkillPreflightPath {
    # The INSTALLED copy, wherever `claude plugin install` put it - the cache path
    # carries the version ("<mkt>\<skill>\1.2.1\scripts\preflight.py") and is not
    # worth reconstructing, so it is searched for, the same way Install-NotifyConfig
    # searches for notify's config.example.json. The cache is preferred over the
    # marketplace clone because the cache is the copy Claude actually runs.
    param([string]$Skill)
    $root = Join-Path (Get-ClaudeConfigRoot) 'plugins'
    foreach ($base in @((Join-Path $root 'cache'), $root)) {
        if (-not (Test-Path $base)) { continue }
        $hit = Get-ChildItem -Path $base -Filter 'preflight.py' -Recurse -File -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "[\\/]$([regex]::Escape($Skill))[\\/]" } | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    return $null
}

function Invoke-SkillPreflights {
    $py = $null
    $checked = 0
    foreach ($sk in $script:SkillCatalog) {
        if (-not $sk.Selected) { continue }
        $pf = Get-SkillPreflightPath $sk.Key
        if (-not $pf) { continue }
        $checked++
        if (-not $py) {
            $py = Resolve-PythonCommand
            if (-not $py) {
                Write-WarnErr "none of python3, python or py is on PATH, so '$($sk.Key)' and every other skill's Python dependencies are UNCHECKED - not absent, unchecked. Install Python 3 and re-run this script, or run '$pf' by hand."
                return
            }
        }
        $tmp = [IO.Path]::GetTempPath()
        $inFile  = Join-Path $tmp ([IO.Path]::GetRandomFileName())
        $outFile = Join-Path $tmp ([IO.Path]::GetRandomFileName())
        $errFile = Join-Path $tmp ([IO.Path]::GetRandomFileName())
        # An EMPTY file as stdin, not an inherited console: preflight.py offers to
        # install what is missing and its confirm() reads stdin. A tty there would
        # stop this installer dead on a prompt nobody is watching for.
        New-Item -ItemType File -Path $inFile -Force | Out-Null
        try {
            $proc = Start-Process -FilePath $py -ArgumentList @("`"$pf`"") -NoNewWindow -Wait -PassThru `
                -RedirectStandardInput $inFile -RedirectStandardOutput $outFile -RedirectStandardError $errFile
            $rc = $proc.ExitCode
            $text = @()
            foreach ($f in @($outFile, $errFile)) {
                if (Test-Path $f) { $text += @(Get-Content -Path $f -ErrorAction SilentlyContinue) }
            }
            switch ($rc) {
                0 {
                    # The "already installed" branch. Idempotent by construction: this
                    # step reads the machine and writes nothing, so a second run says
                    # the same thing.
                    Write-Skip "$($sk.Key): Python dependencies already satisfied"
                }
                3 {
                    # preflight.py's own exit code for "packages are missing and I did
                    # not install them".
                    Write-WarnErr "$($sk.Key): Python dependencies are MISSING. This script does not install them; see reason 1 and 2 in the comment above Invoke-SkillPreflights."
                    foreach ($line in $text) {
                        if ("$line" -match '^\s\sMISSING\s+(\S+)') {
                            [Console]::Error.WriteLine("        missing: $($Matches[1])")
                        }
                    }
                    $req = Join-Path (Split-Path -Parent (Split-Path -Parent $pf)) 'requirements.txt'
                    # The .sh half's list starts at (a) with the distribution's own
                    # packages ('sudo apt install python3-docx ...'). There is no
                    # counterpart to that here, so this list starts at (b) and the
                    # letters still line up between the two halves.
                    Write-WarnErr "$($sk.Key): fix it with ONE of - (b) a virtual environment the skill owns: '$py `"$pf`" --venv', then run its scripts with the interpreter it names; or (c) '$py -m pip install --user -r `"$req`"', which fails on a PEP 668 host unless you add --break-system-packages, which this script will not do for you."
                }
                default {
                    Write-WarnErr "$($sk.Key): its preflight exited $rc, so its Python dependencies are UNCHECKED - not absent, unchecked. Its last lines were:"
                    foreach ($line in ($text | Select-Object -Last 5)) {
                        [Console]::Error.WriteLine("        $line")
                    }
                }
            }
        } finally {
            foreach ($f in @($inFile, $outFile, $errFile)) {
                Remove-Item -Path $f -Force -ErrorAction SilentlyContinue
            }
        }
    }
    if ($checked -eq 0) {
        Write-Skip "no selected skill ships a scripts/preflight.py - nothing to check"
    }
}

# Everything from here to the MCP servers needs the claude CLI on PATH.
$claudeItems = @('own-skills', 'team', 'find-skills', 'community', 'claude-code-setup', 'supabase', 'repo-plugins', 'skill-sets')
$needsClaude = @($claudeItems | Where-Object { Test-Selected $_ }).Count -gt 0

if ($needsClaude -and -not (Test-ClaudeAvailable)) {
    Write-Step "Skipping marketplace/plugin items"
    Write-Warn2 "claude is not on PATH in this session - open a new shell and re-run to install them."
    foreach ($key in $claudeItems) { $script:Selected.Remove($key) }
}

# --- 3. This repo's own marketplace and skills -------------------------------
if (Test-Selected 'own-skills') {
    # Registered up front rather than left to Install-Group, so ticking zero skills
    # still leaves the marketplace available to browse with /plugin - which is what the
    # warning below promises. Install-Group is told about it so it is not added twice.
    Invoke-Step "Add this repo as a Claude Code marketplace" {
        Add-ClaudeMarketplace -Source 'mbadali25/useful-claude-add-ons' -Name 'useful-claude-add-ons'
    }

    # The catalog itself lives in $script:SkillCatalog next to the menu; only the ticked
    # ones get installed, so -Skills and the sub-picker both land here.
    if ((Get-SelectedSkillCount) -eq 0) {
        Write-Warn2 "no skills selected from this repo - marketplace registered, nothing installed. Re-run with -Skills all to get them."
    }
    Install-Group (Get-Group 'own-skills') -AlreadyRegistered 'useful-claude-add-ons'

    # notify is the one skill with machine-level setup (a config file and a bot token),
    # so it gets a post-install step when the user asked for it up front.
    if ($script:NotifySetupChoice -and (Test-SkillSelected 'notify')) {
        Invoke-Step "Set up the notify skill" { Install-NotifyConfig }
    }

    # After the install, never before: a preflight reads the copy that landed.
    Invoke-Step "Check skill Python dependencies (report only - installs nothing)" {
        Invoke-SkillPreflights
    }
}

# --- 4. Team marketplaces and plugins ----------------------------------------
# The catalog is $script:TeamCatalog next to the menu, so Right on the row (or -Team)
# narrows it. Each entry names its own marketplace, and only the ones behind a ticked
# plugin get registered; Add-ClaudeMarketplace is a no-op when one is already present.
if (Test-Selected 'team') {
    $group = Get-Group 'team'
    if ((Get-GroupSelectedCount $group) -eq 0) {
        Write-Warn2 "no team plugins selected - nothing installed for this item, and no marketplace registered."
    }
    Install-Group $group
}

# --- 5. find-skills ----------------------------------------------------------
if (Test-Selected 'find-skills') {
    Invoke-Step "Skill: find-skills (vercel-labs/skills)" {
        # find-skills is installed by the 'skills' CLI as a user-level skill, not as a
        # Claude Code plugin, so it is detected on disk rather than via 'claude plugin list'.
        $findSkillsDir = Join-Path (Get-ClaudeSkillsDir) 'find-skills'
        $present = Test-UserSkillInstalled 'find-skills'
        if ($present -and $NoUpdate) {
            Write-Skip "find-skills already installed at $findSkillsDir (-NoUpdate set)"
            return
        }
        # '--global --yes' go to the skills CLI (the '-y' before 'skills' is npx's own).
        # Without --global it installs into .\.claude\skills of whatever directory the
        # script was run from, exits 0, and the check below fails everywhere but the
        # profile directory; without --yes it prompts. --global follows
        # CLAUDE_CONFIG_DIR, the same root Get-ClaudeSkillsDir uses.
        npx -y skills add vercel-labs/skills --skill find-skills --agent claude-code --global --yes
        if (-not (Test-UserSkillInstalled 'find-skills')) {
            throw "the installer finished but '$findSkillsDir\SKILL.md' was not created - see the output above."
        }
        if ($present) {
            Write-Ok "find-skills re-installed (now current)"
        } else {
            $script:Summary.Installed++
            Write-Ok "installed find-skills to $findSkillsDir"
        }
    }
}

# --- 6. Community marketplaces and plugins -----------------------------------
# The catalog is $script:CommunityCatalog next to the menu, so Right on the row (or
# -Community) narrows it. Source repo -> marketplace name is *not* mechanical:
# fcakyon/claude-codex-settings publishes itself as 'claude-settings'. The last field
# of each Spec is the "name" in that repo's own .claude-plugin/marketplace.json, which
# is what 'plugin@marketplace' must match.
if (Test-Selected 'community') {
    $group = Get-Group 'community'
    if ((Get-GroupSelectedCount $group) -eq 0) {
        Write-Warn2 "no community plugins selected - nothing installed for this item, and no marketplace registered."
    }
    Install-Group $group
}

# --- 7. claude-code-setup ----------------------------------------------------
# Ships inside anthropics/claude-plugins-official, which the community item also
# registers - Add-ClaudeMarketplace is a no-op when it is already there, so this
# item works whether or not item 6 was selected.
if (Test-Selected 'claude-code-setup') {
    Invoke-Step "Marketplace: anthropics/claude-plugins-official" {
        Add-ClaudeMarketplace -Source 'anthropics/claude-plugins-official' -Name 'claude-plugins-official'
    }
    Invoke-Step "Plugin: claude-code-setup@claude-plugins-official" {
        Install-ClaudePlugin 'claude-code-setup@claude-plugins-official'
    }
}

# --- 8. task-observer --------------------------------------------------------
if (Test-Selected 'task-observer') {
    Invoke-Step "Skill: task-observer (rebelytics/one-skill-to-rule-them-all)" {
        # This repo publishes no marketplace.json, so there is nothing for
        # 'claude plugin install' to consume - it is a plain skill directory.
        # SKILL.md and references/ are the whole skill; the README, USER-GUIDE and
        # two 1.5 MB PNGs in the repo are not part of it and are deliberately not copied.
        $dest = Join-Path (Get-ClaudeSkillsDir) 'task-observer'
        $present = Test-UserSkillInstalled 'task-observer'
        if ($present -and $NoUpdate) {
            Write-Skip "task-observer already installed at $dest (-NoUpdate set)"
            return
        }
        if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
            throw "git not found on PATH - select the prerequisites item (or install git) and re-run."
        }
        $tmp = Join-Path ([IO.Path]::GetTempPath()) ("task-observer-" + [guid]::NewGuid().ToString('N'))
        try {
            git clone --depth 1 --quiet https://github.com/rebelytics/one-skill-to-rule-them-all.git $tmp
            if (-not (Test-Path (Join-Path $tmp 'SKILL.md'))) {
                throw "clone succeeded but SKILL.md was not found in $tmp - the upstream layout may have changed."
            }
            New-Item -ItemType Directory -Force -Path $dest | Out-Null
            Copy-Item -Path (Join-Path $tmp 'SKILL.md') -Destination $dest -Force
            Copy-Item -Path (Join-Path $tmp 'references') -Destination $dest -Recurse -Force
        } finally {
            if (Test-Path $tmp) { Remove-Item -Path $tmp -Recurse -Force -ErrorAction SilentlyContinue }
        }
        if ($present) {
            Write-Ok "task-observer re-installed (now current) at $dest"
        } else {
            $script:Summary.Installed++
            Write-Ok "installed task-observer to $dest"
        }
    }
}

# --- 9-12. Optional MCP servers ----------------------------------------------
if (Test-Selected 'aws-mcp') {
    Invoke-Step "Install AWS MCP server" {
        # Was an unchecked `pip install --user uv` whose result this step ignored:
        # Add-McpServer records a command without running it, so the run continued and
        # registered a server whose uvx does not exist.
        try { Install-Uv } catch {
            throw "not registering aws-api - 'uvx awslabs.aws-api-mcp-server@latest' needs uv. $($_.Exception.Message)"
        }
        if (-not (Test-ClaudeAvailable)) {
            throw "claude not found on PATH in this session - open a new shell and re-run this script."
        }
        Add-McpServer -Name 'aws-api' -CommandArgs @('uvx', 'awslabs.aws-api-mcp-server@latest') `
            -Note "Make sure AWS credentials are configured (aws configure)."
    }
}

if (Test-Selected 'azure-mcp') {
    Invoke-Step "Install Azure MCP server" {
        if (-not (Test-ClaudeAvailable)) {
            throw "claude not found on PATH in this session - open a new shell and re-run this script."
        }
        Add-McpServer -Name 'azure' -CommandArgs @('npx', '-y', '@azure/mcp@latest', 'server', 'start') `
            -Note "Make sure you have run 'az login' before using it."
    }
}

# The two hosted documentation endpoints are HTTP, not launched commands, so they
# go through Add-McpServer's -Url form and need neither uv nor a credential. That
# is the whole reason they are separate rows from 'aws-mcp': the AWS API server
# reads a real account and the Knowledge server reads published documentation, and
# a machine that is not allowed the first can still have the second.
if (Test-Selected 'aws-docs-mcp') {
    Invoke-Step "Register the AWS Knowledge MCP endpoint" {
        Add-McpServer -Name 'aws-knowledge' -Url 'https://knowledge-mcp.global.api.aws/mcp' `
            -Note "AWS Knowledge is public and rate-limited; no AWS account or credentials are used."
    }
}

# Pricing is the one of the three that DOES need credentials: the Price List API
# is an AWS API call, not a document fetch, and it needs pricing:*. The calls
# themselves are free of charge, which is worth saying because "pricing API" reads
# like something that bills.
if (Test-Selected 'aws-pricing-mcp') {
    Invoke-Step "Install AWS Pricing MCP server" {
        # Checked, not merely attempted. Add-McpServer records a command without
        # running it, so an install that failed followed by an unconditional add
        # registers a server whose executable is absent, and the failure surfaces
        # later inside a session with nothing pointing back here. Install-Uv checks
        # its own result and only returns once uv or uvx actually resolves; the
        # aws-api row above now goes through the same function.
        try { Install-Uv } catch {
            throw "not registering aws-pricing - 'uvx awslabs.aws-pricing-mcp-server@latest' needs uv. $($_.Exception.Message)"
        }
        Add-McpServer -Name 'aws-pricing' -CommandArgs @('uvx', 'awslabs.aws-pricing-mcp-server@latest') `
            -Note "Needs AWS credentials whose role allows pricing:*. The Price List calls are free."
    }
}

# One endpoint for three of this repo's domains: learn.microsoft.com carries the
# Azure, SharePoint and Power Automate / Power Platform documentation, so the
# intune-graph, power-automate-api and SharePoint skills all resolve against the
# same server rather than three.
if (Test-Selected 'ms-learn-mcp') {
    Invoke-Step "Register the Microsoft Learn MCP endpoint" {
        Add-McpServer -Name 'microsoft-learn' -Url 'https://learn.microsoft.com/api/mcp' `
            -Note "Covers Azure, SharePoint and Power Automate docs plus code samples. No credentials."
    }
}

# Folds the old separate 'playwright-mcp' and 'playwright-cli' rows into one: a
# modern Playwright setup is the test runner, the browsers, both MCP servers and
# the Test Agents together, not three things a user ticks separately. Default ON
# (see $script:Catalog above), so '-NonInteractive' now installs this row unless
# the user excludes it with '-Select' naming other keys.
if (Test-Selected 'web-testing') {
    Invoke-Step "Install web testing (Playwright test runner, browsers, MCP servers, Test Agents)" {
        if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
            throw "node not found on PATH - select the prerequisites item (or install Node.js >= 20.19) and re-run '-Select web-testing'."
        }
        # Told, not fixed: this script does not install or upgrade Node for any row.
        $nodeVer = (node -v 2>$null) -replace '^v', ''
        $parts = $nodeVer -split '\.'
        $major = [int]$parts[0]; $minor = [int]$parts[1]
        if ($major -lt 20 -or ($major -eq 20 -and $minor -lt 19)) {
            throw "node $nodeVer found, but Playwright 1.63 needs Node >= 20.19 (or >= 22.12). Install a newer Node yourself and re-run '-Select web-testing'."
        }
        if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
            throw "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run '-Select web-testing'."
        }

        # @playwright/test and @axe-core/playwright are project devDependencies, not
        # global tools: the pinned version travels with the repo's package.json and
        # has to match what CI runs. This installer does not run 'npm init' for you.
        if (-not (Test-Path 'package.json')) {
            throw "no package.json in $(Get-Location) - Playwright installs as a project devDependency, not globally. cd into the project's root (or run 'npm init -y' first) and re-run '-Select web-testing'."
        }
        $pkg = Get-Content 'package.json' -Raw | ConvertFrom-Json
        # Skip the reinstall entirely when both pinned versions are already exact -
        # without this a rerun against an already-installed project ran 'npm
        # install' again every time, so two runs looked identical to one that
        # only checked.
        if ($pkg.devDependencies.'@playwright/test' -eq '1.63.0' -and $pkg.devDependencies.'@axe-core/playwright' -eq '4.13.0') {
            Write-Skip "@playwright/test@1.63.0 and @axe-core/playwright@4.13.0 already pinned in package.json"
        } else {
            if ($pkg.devDependencies.'@playwright/test') {
                Write-Ok "@playwright/test already a devDependency here - reinstalling the pinned versions to pick up updates"
            }
            npm install -D '@playwright/test@1.63.0' '@axe-core/playwright@4.13.0'
            if ($LASTEXITCODE -ne 0) { throw "'npm install -D @playwright/test@1.63.0 @axe-core/playwright@4.13.0' failed - see the output above." }
            $script:Summary.Installed++
            Write-Ok "@playwright/test@1.63.0 and @axe-core/playwright@4.13.0 added as devDependencies"
        }

        # 'install --dry-run' prints each browser's cache directory without
        # touching the network, whether or not it is already there - its own
        # text never says "already installed", so the directory on disk is what
        # detects it, not the dry-run output's wording.
        $chromiumLoc = (npx --no-install playwright install --dry-run chromium 2>$null |
            Select-String -Pattern '^\s*Install location:\s*(.*)$' |
            ForEach-Object { $_.Matches[0].Groups[1].Value.Trim() } |
            Select-Object -First 1)
        if ($chromiumLoc -and (Test-Path $chromiumLoc)) {
            Write-Skip "Chromium already installed at $chromiumLoc"
        } else {
            # Unlike the Linux/macOS row, Windows browser installs never shell
            # out to a system package manager, so there is no sudo/root case
            # to branch on here - '--with-deps' is always safe to pass.
            npx playwright install --with-deps chromium
            if ($LASTEXITCODE -ne 0) {
                Write-Warn2 "'npx playwright install --with-deps chromium' failed - browsers or system deps may be missing; see https://playwright.dev/docs/browsers"
                throw "Chromium install failed."
            }
            Write-Ok "Chromium installed for Playwright"
        }

        if (Test-Path '.claude/agents/playwright-test-planner.md') {
            Write-Skip "Playwright Test Agents already scaffolded (.claude/agents/playwright-test-planner.md exists)"
        } else {
            # Report OK only when every requested loop actually succeeded - a run
            # where one loop failed and the other did not used to warn for the
            # failed one and then print an unconditional OK right after it.
            $failedLoops = @()
            npx playwright init-agents --loop=claude
            if ($LASTEXITCODE -ne 0) { $failedLoops += 'claude' }
            npx playwright init-agents --loop=codex
            if ($LASTEXITCODE -ne 0) { $failedLoops += 'codex' }
            if ($failedLoops.Count -eq 0) {
                Write-Ok "Playwright Test Agents scaffolded (planner/generator/healer; claude + codex loops)"
            } else {
                Write-Warn2 "Playwright Test Agents scaffolding failed for: $($failedLoops -join ', ') - run 'npx playwright init-agents --loop=<name>' by hand for each."
            }
        }

        # Registered at project scope regardless of the global -InstallScope
        # default - stack-web's SKILL.md documents this row's wiring as a
        # per-project .mcp.json, not a machine-wide registration - migrated
        # rather than trusted on name alone, and launched as 'cmd /c npx ...'
        # because the MCP host cannot execute npx's .cmd shim directly on
        # Windows ('Connection closed' at connect time otherwise).
        Add-OrRefreshMcpServer -Scope 'project' -Name 'playwright' `
            -CommandArgs @('cmd', '/c', 'npx', '@playwright/mcp@latest', '--isolated', '--headless', '--caps', 'testing') `
            -Note "Playwright downloads its browsers on first use if skipped above; 'npx playwright install' does it ahead of time."
        Add-OrRefreshMcpServer -Scope 'project' -Name 'chrome-devtools' -CommandArgs @('cmd', '/c', 'npx', 'chrome-devtools-mcp@latest')

        if (Get-Command docker -ErrorAction SilentlyContinue) {
            Write-Ok "Docker found - visual baselines can be captured in mcr.microsoft.com/playwright:v1.63.0-noble, the only image guaranteed to match CI's rendering."
        } else {
            Write-Warn2 "Docker not found - this is a warning, not a blocker: everything else in this row still works. Visual regression baselines (toHaveScreenshot) must be generated inside mcr.microsoft.com/playwright:v1.63.0-noble or they will not match CI's font hinting and subpixel rendering."
        }
    }
}

if (Test-Selected 'obsidian-mcp') {
    Invoke-Step "Register the Obsidian vault server MCP endpoint" {
        # Not a launched command: the endpoint is the obsidian-local-rest-api
        # plugin already running inside the vault-server container. It listens on
        # the SERVER's loopback, so the URL is a local port forwarded by SSH.
        # The API key is per-deployment, so it cannot be baked in here.
        if (-not $ObsidianMcpKey) {
            Write-Skip "Obsidian MCP: no -ObsidianMcpKey given"
            Write-Host "        Get the key from the vault server:"
            Write-Host "          sudo ./obsidian-vault-server.sh apikey"
            Write-Host "        Open the tunnel, then re-run with the key:"
            Write-Host "          ssh -N -L 27123:127.0.0.1:27123 <user>@<server>"
            Write-Host "          .\install-prerequisites.ps1 -Select obsidian-mcp -ObsidianMcpKey <key>"
            Write-Host "        See the obsidian-vault-server skill for the whole setup."
            return
        }
        Add-McpServer -Name 'obsidian-server' -Url $ObsidianMcpUrl `
            -Headers @{ Authorization = "Bearer $ObsidianMcpKey" } `
            -Note "Requires an SSH tunnel to the vault server: ssh -N -L 27123:127.0.0.1:27123 <user>@<server>"
    }
}

if (Test-Selected 'perplexity-mcp') {
    Invoke-Step "Register the Perplexity MCP server" {
        # The key is per-account and metered, so it cannot be baked in: it comes from
        # -PerplexityApiKey, or from PERPLEXITY_API_KEY in the environment. A
        # whitespace-only value counts as absent - registering with an empty key gives
        # a server that looks installed and can never authenticate.
        if ([string]::IsNullOrWhiteSpace($PerplexityApiKey)) {
            Write-Skip "Perplexity MCP: no -PerplexityApiKey given and PERPLEXITY_API_KEY is not set"
            Write-Host "        Create a key under your Perplexity account settings (API):"
            Write-Host "          https://docs.perplexity.ai/getting-started/quickstart"
            Write-Host "        Then re-run with the key:"
            Write-Host "          .\install-prerequisites.ps1 -Select perplexity-mcp -PerplexityApiKey <key>"
            Write-Host "        This is the server the web-research skill calls."
            return
        }
        Add-McpServer -Name 'perplexity' `
            -CommandArgs @('npx', '-y', '@perplexity-ai/mcp-server') `
            -EnvVars @{ PERPLEXITY_API_KEY = $PerplexityApiKey }
        # Printed here rather than passed as -Note, which Add-McpServer emits only on
        # the path where it actually registered. The .sh prints its note after the
        # helper returns, so on an already-registered server Linux said SKIP and then
        # the note while Windows said only SKIP - the same row behaving differently on
        # one platform, which is the failure the matched-pair rule exists to catch.
        Write-Ok "Backs the web-research skill. Restart the session, then 'claude mcp list' shows it as Connected."
    }
}

# --- 13. Supabase ------------------------------------------------------------ ---
# Ships inside anthropics/claude-plugins-official, the same marketplace items 6 and 7
# register - Add-ClaudeMarketplace is a no-op when it is already there, so this item
# stands on its own. Install-ClaudePlugin does the "already installed?" check.
if (Test-Selected 'supabase') {
    Invoke-Step "Marketplace: anthropics/claude-plugins-official" {
        Add-ClaudeMarketplace -Source 'anthropics/claude-plugins-official' -Name 'claude-plugins-official'
    }
    Invoke-Step "Plugin: supabase@claude-plugins-official" {
        Install-ClaudePlugin 'supabase@claude-plugins-official'
    }
}

# --- 14. Context7 ------------------------------------------------------------ ---
if (Test-Selected 'context7') {
    Invoke-Step "Configure Context7 (npx ctx7 setup)" {
        # 'ctx7 setup' writes the Context7 MCP/skill config for whichever agents it
        # finds. It is interactive, so there is nothing to do when the console has been
        # redirected - print the command instead of hanging on a prompt nobody sees.
        if (-not (Get-Command npx -ErrorAction SilentlyContinue)) {
            throw "npx not found on PATH - select the prerequisites item (or install Node.js) and re-run."
        }
        if ([Console]::IsInputRedirected) {
            Write-Warn2 "no interactive console for 'ctx7 setup' - run 'npx ctx7 setup' by hand once this finishes."
            return
        }
        npx -y ctx7@latest setup
        if ($LASTEXITCODE -ne 0) { throw "'npx ctx7 setup' failed - see the output above." }
        $script:Summary.Installed++
        Write-Ok "Context7 configured. Free tier works without a key; higher limits: https://context7.com"
    }
}

# --- 16. SkillUI ------------------------------------------------------------- ---
function Show-SkillUIQuickStart {
    Write-Host ""
    Write-Host "    SkillUI quick start  https://github.com/amaancoderx/npxskillui" -ForegroundColor Cyan
    Write-Host "    1. Extract a design system from any URL:" -ForegroundColor Gray
    Write-Host "         skillui --url https://notion.so" -ForegroundColor Gray
    Write-Host "    2. Open the output folder in Claude Code:" -ForegroundColor Gray
    Write-Host "         cd notion-design; claude" -ForegroundColor Gray
    Write-Host "    3. Ask for what you want built:" -ForegroundColor Gray
    Write-Host '         "Build me a landing page that matches this design system"' -ForegroundColor Gray
    Write-Host "    Claude reads the generated CLAUDE.md and SKILL.md on its own - no wiring up." -ForegroundColor Gray
    Write-Host "    Modes: --ultra (full extraction)   --dir <path>   --repo <url>" -ForegroundColor Gray
}

if (Test-Selected 'skillui') {
    Invoke-Step "Install SkillUI (+ Playwright and Chromium)" {
        # Three parts: the CLI, Playwright itself, and the Chromium build Playwright
        # drives. Playwright goes in globally rather than into the current directory -
        # this script can be run from anywhere, and 'npm install playwright' would
        # leave a node_modules tree wherever that happened to be.
        if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
            throw "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
        }
        $existing = Get-Command skillui -ErrorAction SilentlyContinue
        if ($existing -and $NoUpdate) {
            Write-Skip "skillui already installed at $($existing.Source) (-NoUpdate set)"
        } else {
            npm install -g skillui
            if ($LASTEXITCODE -ne 0) { throw "'npm install -g skillui' failed - see the output above." }
            $script:Summary.Installed++
            Write-Ok "skillui installed"
        }
        npm install -g playwright
        if ($LASTEXITCODE -ne 0) { Write-Warn2 "'npm install -g playwright' failed - skillui needs it to capture screenshots." }
        # Downloads the browser binary itself; skipping it leaves skillui able to start
        # and unable to render anything.
        npx -y playwright install chromium
        if ($LASTEXITCODE -ne 0) { Write-Warn2 "'npx playwright install chromium' failed - run it by hand before using skillui." }
        Sync-SessionEnvironment
        $cmd = Get-Command skillui -ErrorAction SilentlyContinue
        if (-not $cmd) {
            throw "skillui installed but is not resolvable in this session - open a new shell and try again."
        }
        Write-Ok "skillui ready at $($cmd.Source)"
        if ($script:SkillUIGuideChoice) { Show-SkillUIQuickStart }
    }
}

# --- 17. Strix --------------------------------------------------------------- ---
function Show-StrixNextSteps {
    Write-Host ""
    Write-Host "    Strix needs two more things before its first scan:" -ForegroundColor Yellow
    Write-Host "    1. Docker running - the first scan pulls the sandbox image." -ForegroundColor Gray
    Write-Host "    2. An LLM API key, set for your user:" -ForegroundColor Gray
    Write-Host '         setx STRIX_LLM "openai/gpt-5.4"     # or another supported provider' -ForegroundColor Gray
    Write-Host '         setx LLM_API_KEY "your-api-key"' -ForegroundColor Gray
    Write-Host "    Then: strix --target ./app-directory        Results: strix_runs/<run-name>" -ForegroundColor Gray
    Write-Host "    Providers and options: https://docs.strix.ai" -ForegroundColor Gray
}

if (Test-Selected 'strix') {
    Invoke-Step "Install Strix AI pentesting CLI" {
        # Upstream ships a POSIX shell installer rather than an npm/pip package
        # (https://github.com/usestrix/strix), so on Windows it has to run through a
        # bash: WSL first, then Git Bash, which the prerequisites item installs.
        if (Get-Command strix -ErrorAction SilentlyContinue) {
            if ($NoUpdate) {
                Write-Skip "strix already installed (-NoUpdate set)"
                Show-StrixNextSteps
                return
            }
            Write-Ok "strix already installed - running the installer again to pick up updates"
        }
        $installCmd = 'curl -sSL https://strix.ai/install | bash'
        $ran = $false
        if (Get-Command wsl -ErrorAction SilentlyContinue) {
            wsl -- bash -lc $installCmd
            if ($LASTEXITCODE -eq 0) {
                $ran = $true
                Write-Ok "strix installed inside WSL - run it from your WSL shell ('wsl strix --help')."
                $script:Summary.Installed++
            } else {
                Write-Warn2 "the Strix installer failed under WSL - trying Git Bash next."
            }
        }
        if (-not $ran) {
            $bash = Get-Command bash -ErrorAction SilentlyContinue
            if ($bash) {
                & $bash.Source -lc $installCmd
                if ($LASTEXITCODE -eq 0) {
                    $ran = $true
                    $script:Summary.Installed++
                    Write-Ok "strix installed via $($bash.Source)"
                }
            }
        }
        if (-not $ran) {
            Write-Warn2 "no WSL or bash found to run the Strix installer. Install WSL (wsl --install) or Git for Windows, then run: $installCmd"
        }
        Show-StrixNextSteps
    }
}

# --- 18. Obsidian + claude-obsidian ------------------------------------------ ---
function Show-ObsidianNextSteps {
    param([string]$VaultRoot)
    Write-Host ""
    Write-Host "    Obsidian is installed, but the vault is a separate step:" -ForegroundColor Yellow
    Write-Host "      claude-obsidian-setup\setup-claude-obsidian.ps1 -Apply -RepoRoot $VaultRoot" -ForegroundColor Gray
    Write-Host "    That creates and verifies the vault. Run it without -Apply first to preview." -ForegroundColor Gray
    Write-Host "    On Windows the vault is written through WSL - native Windows is read-only" -ForegroundColor Gray
    Write-Host "    for claude-obsidian, which the setup script detects and handles." -ForegroundColor Gray
    Write-Host "    Details: claude-obsidian-setup\README.md" -ForegroundColor Gray
}

if (Test-Selected 'obsidian') {
    Invoke-Step "Install Obsidian desktop + claude-obsidian and obsidian-skills plugins" {
        # Obsidian ships no npm/pip package, so this is a desktop installer:
        # Chocolatey first (the prerequisites item already installs it), then
        # winget for machines that have winget but not choco.
        $obsExe = @("$env:LOCALAPPDATA\Programs\Obsidian\Obsidian.exe",
                    "$env:ProgramFiles\Obsidian\Obsidian.exe") |
                  Where-Object { Test-Path $_ } | Select-Object -First 1
        if ($obsExe) {
            Write-Skip "Obsidian already installed ($obsExe)"
        } elseif (Test-ChocoPackageInstalled 'obsidian') {
            Write-Skip "Obsidian already installed (Chocolatey package present)"
        } elseif (Get-Command choco -ErrorAction SilentlyContinue) {
            if (-not (Test-Admin)) {
                Write-Warn2 "Obsidian needs an elevated prompt to install via Chocolatey - skipping the app, continuing with the plugins."
            } else {
                choco install obsidian -y --no-progress
                if ($LASTEXITCODE -ne 0) { throw "choco install obsidian failed with exit code $LASTEXITCODE - see the output above." }
                $script:Summary.Installed++
                Write-Ok "Obsidian installed via Chocolatey"
            }
        } elseif (Get-Command winget -ErrorAction SilentlyContinue) {
            winget install --id Obsidian.Obsidian -e --accept-source-agreements --accept-package-agreements
            if ($LASTEXITCODE -eq 0) {
                $script:Summary.Installed++
                Write-Ok "Obsidian installed via winget"
            } else {
                Write-Warn2 "winget install Obsidian.Obsidian failed (exit $LASTEXITCODE) - install it from https://obsidian.md"
            }
        } else {
            Write-Warn2 "no Chocolatey or winget found - install Obsidian from https://obsidian.md, then re-run."
        }

        if (Test-ClaudeAvailable) {
            # The vault engine, and Obsidian's own upstream syntax skills
            # (Markdown, Bases, JSON Canvas, the Obsidian CLI, Defuddle).
            Add-ClaudeMarketplace 'AgriciDaniel/claude-obsidian'
            Install-ClaudePlugin  'claude-obsidian@agricidaniel-claude-obsidian'
            Add-ClaudeMarketplace 'kepano/obsidian-skills'
            Install-ClaudePlugin  'obsidian@obsidian-skills'
        } else {
            Write-Warn2 "'claude' is not on PATH yet - re-run with item 2 selected, or open a new shell and re-run this item."
        }

        Show-ObsidianNextSteps $ObsidianRepoRoot
    }
}

# --- 19. This repo's own plugins --------------------------------------------- ---
# Same marketplace as item 3, so Add-ClaudeMarketplace is a no-op when item 3 already
# ran - this item stands on its own. Install-ClaudePlugin does the "already installed?"
# check.
# crew vendors its own narrowly-triggered find-skills copy (Task 12 narrowed its
# description so it stops competing with crew's other skills). A *global* find-skills
# install (menu item 5, or a prior 'npx skills add') is a second, separate copy with the
# old broad trigger, and the two can both fire on the same prompt. Detect and explain it;
# never delete it - it is the user's own global Claude Code config, not this repo's.
function Test-GlobalFindSkillsCollision {
    $dir = Join-Path (Get-ClaudeSkillsDir) 'find-skills'
    if (-not (Test-UserSkillInstalled 'find-skills')) { return }
    Write-Warn2 "global find-skills skill found at $dir"
    Write-Host "      This is vercel-labs/skills' find-skills (installed by menu item 5, or by"
    Write-Host "      'npx skills add vercel-labs/skills --skill find-skills' directly) - a"
    Write-Host "      separate, global copy from the one crew vendors internally. Two active"
    Write-Host "      copies can both trigger on the same prompt."
    Write-Host "      This script will not remove it for you. To remove the global copy yourself:"
    Write-Host "        Remove-Item -Recurse -Force '$dir'"
}

function Show-CrewNextSteps {
    Write-Host ""
    Write-Step "crew: next steps"
    Write-Host "  Unlike a skill, crew registers hooks that run on their own:"
    Write-Host "    - PreToolUse on Bash/PowerShell blocks terraform apply/destroy, destructive"
    Write-Host "      DDL, force push, hard reset, and commands that would print a secret."
    Write-Host "    - Stop runs the checks your changed paths map to and fails the turn on red."
    Write-Host "  Set it up per repository before relying on either:"
    Write-Host "    cd <your repo>; claude"
    Write-Host "    /crew:init         # guided, resumable setup"
    Write-Host "    /crew:onboard      # build the code map"
    Write-Host "    /crew:verify       # build the change-to-check map the Stop gate needs"
    Write-Host "  Full guide: https://github.com/mbadali25/useful-claude-add-ons/blob/main/plugin/crew/README.md"
}
if (Test-Selected 'repo-plugins') {
    Invoke-Step "Add this repo as a Claude Code marketplace" {
        Add-ClaudeMarketplace -Source 'mbadali25/useful-claude-add-ons' -Name 'useful-claude-add-ons'
    }

    # The catalog lives in $script:PluginCatalog next to the menu; Right on the row
    # (or -Plugins) narrows it, the same as every other multi-item row.
    Install-Group (Get-Group 'repo-plugins') -AlreadyRegistered 'useful-claude-add-ons'

    # Only worth printing when crew is actually one of the ones installed.
    if (Test-GroupEntrySelected 'repo-plugins' 'crew') {
        Test-GlobalFindSkillsCollision
        Show-CrewNextSteps
    }
}

# --- 20. graphify -------------------------------------------------------------- ---
# graphifyy on PyPI (double-y) provides two executables: 'graphify' and
# 'graphify-mcp'. Other 'graphify*' packages on PyPI are unaffiliated - installing the
# wrong one fails silently, so the double-y package is named explicitly below and in
# every message this step prints.
function Show-GraphifyNextSteps {
    Write-Host ""
    Write-Step "graphify: next steps"
    Write-Host "  Build the code graph for a repo (--code-only is required whenever the repo"
    Write-Host "  has any docs in it - without it graphify errors instead of skipping them):"
    Write-Host "    cd <your repo>; graphify . --no-viz --code-only"
    Write-Host "  graphify-mcp is installed alongside it if you want to wire it up as an MCP server."
}

if (Test-Selected 'graphify') {
    Invoke-Step "Install graphify (uv tool install graphifyy; registers --project)" {
        $existing = Get-Command graphify -ErrorAction SilentlyContinue
        if ($existing) {
            Write-Skip "graphify already installed ($($existing.Source))"
        } else {
            try { Install-Uv } catch {
                throw "not installing graphify - 'uv tool install graphifyy' needs uv. $($_.Exception.Message)"
            }
            # graphify needs uv itself, not just uvx: Install-Uv is satisfied by either.
            if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
                throw "uv still not found after attempting to install it - install it manually (https://docs.astral.sh/uv) and re-run."
            }
            uv tool install graphifyy
            if ($LASTEXITCODE -ne 0) { throw "'uv tool install graphifyy' failed - see the output above." }
            Sync-SessionEnvironment
            $cmd = Get-Command graphify -ErrorAction SilentlyContinue
            if (-not $cmd) {
                throw "graphify (from graphifyy) installed but not resolvable in this session - uv tool installs land under your user profile; open a new shell and re-run."
            }
            $script:Summary.Installed++
            Write-Ok "graphify installed at $($cmd.Source) (graphify-mcp alongside it)"
        }

        # Registered per-repo, never globally: a global graphify registration is the
        # same broad-global-skill collision Task 12 fixed by narrowing find-skills, above.
        graphify install --project
        if ($LASTEXITCODE -eq 0) {
            Write-Ok "registered graphify for this repo (--project)"
        } else {
            Write-Warn2 "'graphify install --project' failed - run it by hand from inside the target repo."
        }
        Show-GraphifyNextSteps
    }
}

# --- 21. Microsoft MCP servers (mcp-servers/) ---------------------------------
# Published to npm under @badali404 (2026-08-28), so like the item-9-12 MCP servers
# this registers the npx form - no clone, no build, no global install; npx resolves
# and caches the package on the server's first launch. The admin servers now
# authenticate through a chain (secret -> az CLI -> device code, see
# mcp-servers/README.md's "Admin auth chain, in detail"), so a real Azure AD app
# registration is no longer required to register them here - a signed-in
# 'az login' session is sufficient, checked below via 'az account show'.
#
# Registration is bare (no -EnvVars): Add-McpServer's -EnvVars persists the value into
# ~/.claude.json, and this repo's rule is secrets from env only, never written anywhere
# by this script. So MS_ADMIN_*/MS_USER_* (when used) still have to be set wherever
# the 'claude' process itself gets launched ($PROFILE, service manager, etc.) - this
# step just prints that. Developing against a local clone instead:
# mcp-servers/README.md keeps the 'npm install -g' workspace-link option documented.
if (Test-Selected 'ms-mcp') {
    Invoke-Step "Register Microsoft MCP servers (mcp-servers/)" {
        $haveAdminSecret = [bool]($env:MS_ADMIN_TENANT_ID -and $env:MS_ADMIN_CLIENT_ID -and $env:MS_ADMIN_CLIENT_SECRET)

        # 'az account show' reads the CLI's own cached session; it fails fast (no
        # network call) when 'az' is missing or nobody has run 'az login'. Sufficient
        # on its own to register the admin servers now that they fall back to it.
        $haveAdminCli = $false
        if (Get-Command az -ErrorAction SilentlyContinue) {
            try {
                az account show *> $null
                if ($LASTEXITCODE -eq 0) { $haveAdminCli = $true }
            } catch {
                $haveAdminCli = $false
            }
        }

        $haveAdmin = $haveAdminSecret -or $haveAdminCli
        $haveUser = [bool]$env:MS_USER_CLIENT_ID

        if (-not $haveAdmin -and -not $haveUser) {
            Write-Skip "Microsoft MCP servers: no MS_ADMIN_* creds, no 'az login' session, and no MS_USER_CLIENT_ID"
            Write-Host "        mcp-msgraph/mcp-intune/mcp-o365-admin now also work with just an existing"
            Write-Host "        Azure CLI session - no app registration needed. Either:"
            Write-Host "          az login                                                                   # then re-run this item"
            Write-Host "        or:"
            Write-Host "          `$env:MS_ADMIN_TENANT_ID='...'; `$env:MS_ADMIN_CLIENT_ID='...'; `$env:MS_ADMIN_CLIENT_SECRET='...'  # msgraph/intune/o365-admin"
            Write-Host "        mcp-o365-user always needs its own app registration:"
            Write-Host "          `$env:MS_USER_CLIENT_ID='...'                                                                     # o365-user (device code)"
            Write-Host "          .\install-prerequisites.ps1 -Select ms-mcp"
            return
        }
        if (-not (Test-ClaudeAvailable)) {
            throw "claude not found on PATH in this session - open a new shell and re-run this script."
        }
        if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
            throw "node not found on PATH - install Node.js first (item 1), then re-run."
        }

        # MCP_MS_ALLOW_WRITES is not a secret (a boolean gate, not a credential), so
        # unlike MS_ADMIN_*/MS_USER_* it is fine to bake into the registration via
        # -EnvVars rather than requiring it in the launching shell too - scoped to
        # just these servers. Detected the same way everything else in this step
        # is: present and '1' in the session running the installer means enable it.
        # A write tool still separately requires 'confirm: true' per call regardless
        # of how this flag got set.
        $envVars = $null
        $writesEnabled = $env:MCP_MS_ALLOW_WRITES -eq '1'
        if ($writesEnabled) { $envVars = @{ MCP_MS_ALLOW_WRITES = '1' } }

        # Counted rather than left to propagate, the same shape the .sh half uses:
        # one server failing still lets the other three be attempted AND still fails
        # the step. The bare calls this replaces threw out of the whole block on the
        # first failure, so the trailing guidance never printed and the operator was
        # told about one broken server when four were.
        $mcpFailures = 0
        if ($haveAdmin) {
            foreach ($srv in @('mcp-msgraph', 'mcp-intune', 'mcp-o365-admin')) {
                try {
                    Add-McpServer -Name $srv -CommandArgs @('npx', '-y', "@badali404/$srv@latest") -EnvVars $envVars
                } catch {
                    Write-WarnErr $_.Exception.Message
                    $mcpFailures++
                }
            }
            if (-not $haveAdminSecret) {
                Write-Host "        Registered via the Azure CLI fallback (no MS_ADMIN_* set) - each server will"
                Write-Host "        authenticate as whoever is signed in with 'az login' wherever it actually runs."
            }
        } else {
            Write-Skip "mcp-msgraph/mcp-intune/mcp-o365-admin: no MS_ADMIN_* credentials and no 'az login' session"
        }
        if ($haveUser) {
            try {
                Add-McpServer -Name 'mcp-o365-user' -CommandArgs @('npx', '-y', '@badali404/mcp-o365-user@latest') -EnvVars $envVars
            } catch {
                Write-WarnErr $_.Exception.Message
                $mcpFailures++
            }
        } else {
            Write-Skip "mcp-o365-user: no MS_USER_CLIENT_ID given"
        }
        if ($writesEnabled) {
            Write-Host "        Registered with MCP_MS_ALLOW_WRITES=1 baked in - write/destructive tools"
            Write-Host "        are enabled on every server registered by this run. Each call still"
            Write-Host "        separately requires confirm: true; the flag alone never lets a tool write."
        } else {
            Write-Host "        Every server registered read-only. To enable write/destructive tools:"
            Write-Host "          `$env:MCP_MS_ALLOW_WRITES='1'; .\install-prerequisites.ps1 -Select ms-mcp"
            Write-Host "        or per-server by hand: claude mcp remove <name>; claude mcp add <name> -e MCP_MS_ALLOW_WRITES=1 -- npx -y @badali404/<pkg>@latest"
        }
        Write-Ok "Registered via 'npx -y @badali404/<pkg>@latest' - no secrets were written to ~/.claude.json. If not relying on 'az login', set MS_ADMIN_TENANT_ID/MS_ADMIN_CLIENT_ID/MS_ADMIN_CLIENT_SECRET and/or MS_USER_CLIENT_ID (+ optional MS_USER_TENANT_ID) in `$PROFILE or wherever 'claude' itself gets launched, or the servers relying on them will fail to authenticate. Verify auth with 'npx -y @badali404/mcp-msgraph@latest doctor' (same pattern per server) - it reports which auth chain link actually authenticated and whether writes are enabled."
        if ($mcpFailures -gt 0) {
            throw "$mcpFailures Microsoft MCP server(s) were not registered - see the WARN lines above."
        }
    }
}

# --- 22. LSP plugins (C#, Python, TypeScript) + Angular language server ------ ---
# Anthropic's official language-server plugins register an LSP client entry each,
# but Claude Code's native LSP support only starts whatever binary the plugin's
# 'command' names - it does not vendor the language server itself. This step
# installs both halves: the plugin (via Install-ClaudePlugin, same as every other
# plugin row here) and the binary Claude Code will actually launch. There is no
# official Angular plugin to install - checked directly against
# anthropics/claude-plugins-official's own marketplace.json on 2026-09-23, which
# lists csharp-lsp/pyright-lsp/typescript-lsp (and eleven other languages) but no
# 'angular' entry - so Angular's language server goes in as a plain npm package
# instead, the same way skillui's Playwright/Chromium install is above.
#
# Six more plugins come from THIS repo's marketplace rather than Anthropic's:
# angular-lsp (the Angular gap above, closed here), bash-lsp, css-lsp,
# terraform-lsp, sql-lsp, and ONE of pwsh-lsp / powershell-lsp.
# css-lsp's server is the npm package vscode-langservers-extracted and
# bash-lsp's is bash-language-server, installed the same way as the other npm
# servers here. Python stays on the official pyright-lsp.
#
# PowerShell is one plugin per machine, because Claude Code runs one server per
# file extension and both plugins serve .ps1/.psm1/.psd1: pwsh-lsp where
# 'pwsh' resolves, powershell-lsp on Windows where only 5.1 exists
# (Get-LspPluginConflict, next to Install-Group). This script
# does NOT install PowerShell 7 itself; a Windows machine without it gets
# powershell-lsp. Both plugins start PowerShell Editor Services, which is not on
# the PowerShell Gallery or in any package manager here: Install-Pses downloads
# ONE release zip, pinned by version and sha256 ($script:PsesVersion /
# $script:PsesSha256, the digest GitHub publishes for that asset), refuses
# anything that does not match, and unzips it into the directory both plugins'
# launcher reads (Get-PsesDirectory - keep it equal to scripts/pses-launch.ps1's
# default).
# Each registers an LSP server and nothing else, and none of them installs its
# language server either. Two of those servers have no package this step will
# fetch unverified, following install_tflint's precedent in step 23:
#   terraform-ls - Homebrew (hashicorp/tap) or winget (Hashicorp.TerraformLanguageServer,
#                  present in microsoft/winget-pkgs on 2026-10-12). No Chocolatey
#                  package exists. Otherwise: stop and name the manual route.
#   sqls         - not in Homebrew core, Chocolatey or winget on 2026-10-12. With Go
#                  on PATH it is a version-pinned 'go install', which Go verifies
#                  against its checksum database. Otherwise: stop and name the
#                  manual route.
# Neither of those two functions downloads a release archive itself: that would
# be this script choosing and trusting a binary on the user's behalf with no
# pinned checksum. Install-Pses does download one, and pins it.
# SQLS_VERSION is the one place the sqls pin lives; bumping it is a reviewed edit.
function Install-LspBinary {
    # $Label for messages, $Probe the command Claude Code will actually run,
    # $Install a scriptblock run directly - never a string that gets invoked.
    param([string]$Label, [string]$Probe, [scriptblock]$Install)
    $existing = Get-Command $Probe -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Skip "$Label already installed ($($existing.Source))"
        return
    }
    Write-Step "Installing $Label"
    & $Install
    if ($LASTEXITCODE -ne 0) {
        throw "$Label install command failed (exit $LASTEXITCODE) - install it by hand, then re-run."
    }
    Sync-SessionEnvironment
    $cmd = Get-Command $Probe -ErrorAction SilentlyContinue
    if (-not $cmd) {
        throw "$Label installed but '$Probe' is not resolvable in this session - open a new shell and re-run."
    }
    $script:Summary.Installed++
    Write-Ok "$Label installed at $($cmd.Source)"
}
# typescript-language-server is a front end for tsserver and ships no TypeScript of its
# own (its package.json declares no dependencies), so outside a project that has a local
# 'typescript' it falls back to whatever Node resolves from its own install directory:
# a 'typescript' nested inside it, else the global one beside it. What it needs from
# that package is lib/tsserver.js - and that file is the invariant here, not a version
# number. TypeScript 7 (the native compiler) ships lib/tsc.js alone, so the unpinned
# 'npm install -g typescript' this step used to run started producing a server that
# answers every 'initialize' with:
#     Could not find a valid TypeScript installation. Please ensure that the
#     "typescript" dependency is installed in the workspace or that a valid
#     `tsserver.path` is specified. Exiting.
# ngserver dies on the same global package for the same reason when it is told to
# probe npm's global root: it wants lib/tsserverlibrary.js, minimum version 5.0.
#
# Measured against the registry on 2026-10-12 by unpacking each tarball: 5.9.3, 6.0.2
# and 6.0.3 carry lib/tsserver.js and lib/tsserverlibrary.js, 7.0.2 carries neither,
# and @angular/language-server 22.2.2 itself depends on exactly 6.0.3. So the spec
# below is the 6.x line - the newest that still ships a tsserver. Move it only to a
# release that has been unpacked and seen to contain lib/tsserver.js. The spec is
# deliberately a bare major rather than '<7': a '<' reaches cmd.exe through npm.cmd
# on this half of the pair, and the two halves install the same text.
$script:TypeScriptLspSpec = 'typescript@6'
function Get-TypeScriptLspTsserverState {
    # What would the typescript-language-server under npm's global root fall back to?
    # Returns one of:
    #   ok           a typescript with lib/tsserver.js
    #   no-tsserver  a typescript WITHOUT it (7 or later) - the broken combination
    #   absent       no typescript at all
    #   unknown      could not tell: no npm, or the server is not under npm's global
    #                root (pnpm, volta, a distribution package). Never folded into
    #                'ok' or 'no-tsserver' - the caller says so and leaves it alone.
    # A copy nested inside the server's own directory wins over the global one, in
    # Node's resolution order, so it is the one judged when it exists.
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { return 'unknown' }
    $root = ''
    try { $root = [string](& npm root -g 2>$null | Select-Object -First 1) } catch { $root = '' }
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($root)) { return 'unknown' }
    $root = $root.Trim()
    $tls = Join-Path $root 'typescript-language-server'
    if (-not (Test-Path -LiteralPath $tls -PathType Container)) { return 'unknown' }
    $nested = Join-Path (Join-Path $tls 'node_modules') 'typescript'
    $globalTs = Join-Path $root 'typescript'
    if (Test-Path -LiteralPath $nested -PathType Container) {
        if (Test-Path -LiteralPath (Join-Path (Join-Path $nested 'lib') 'tsserver.js') -PathType Leaf) { return 'ok' }
        return 'no-tsserver'
    }
    if (Test-Path -LiteralPath (Join-Path (Join-Path $globalTs 'lib') 'tsserver.js') -PathType Leaf) { return 'ok' }
    if (Test-Path -LiteralPath $globalTs -PathType Container) { return 'no-tsserver' }
    return 'absent'
}
function Install-TypeScriptLsp {
    $spec = $script:TypeScriptLspSpec
    $state = ''
    $existing = Get-Command typescript-language-server -ErrorAction SilentlyContinue
    if ($existing) {
        $state = Get-TypeScriptLspTsserverState
        # The binary being on PATH is not "already installed": with a typescript that has
        # no tsserver it starts and then refuses every request. Only 'ok' and 'unknown'
        # stop here; the other two states fall through to be repaired or reported.
        if ($state -eq 'ok') {
            Write-Skip "typescript-language-server already installed ($($existing.Source))"
            return
        }
        if ($state -eq 'unknown') {
            Write-Skip "typescript-language-server already installed ($($existing.Source))"
            Write-Warn2 "could not check which TypeScript it falls back to (it is not under npm's global root, or npm is missing) - it needs one that ships lib/tsserver.js, i.e. $spec, not 7 or later."
            return
        }
    }
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        throw "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
    }
    if (-not $existing) {
        Install-LspBinary -Label 'typescript-language-server' -Probe 'typescript-language-server' -Install { npm install -g typescript-language-server }
        $state = Get-TypeScriptLspTsserverState
    }
    if ($state -eq 'ok') { return }
    if ($state -eq 'absent') {
        # Nothing global to replace, so nobody's 'tsc' changes under them.
        & npm install -g $spec
        if ($LASTEXITCODE -ne 0) {
            throw "'npm install -g $spec' failed (exit $LASTEXITCODE) - typescript-language-server has no TypeScript to run. Install it by hand, then re-run."
        }
        $state = Get-TypeScriptLspTsserverState
        if ($state -ne 'ok') {
            throw "$spec installed but lib/tsserver.js is still not where typescript-language-server looks (state: $state)."
        }
        if ($existing) { $script:Summary.Installed++ }
        Write-Ok "$spec installed for typescript-language-server (it ships lib/tsserver.js)"
        return
    }
    if ($state -eq 'no-tsserver') {
        # A global typescript is already there and it is 7 or later. Whether this
        # script's own earlier unpinned install put it there or its owner wants the
        # native 'tsc' cannot be told apart from here, and replacing it changes what
        # every global 'tsc' call on this machine compiles with - so it is reported,
        # with the one command that fixes it, and never done silently. The step fails
        # on purpose: "already installed" is the wrong thing to say about a server
        # that cannot start.
        Write-Warn2 "typescript-language-server cannot start: the global 'typescript' has no lib/tsserver.js (TypeScript 7 and later ship only the native compiler)."
        throw "Not replacing it for you - that would change your global 'tsc'. To fix it: npm install -g $spec, then re-run. A project with its own local typescript 5 or 6 is unaffected either way."
    }
    Write-Warn2 "typescript-language-server installed, but could not check which TypeScript it falls back to - it needs one that ships lib/tsserver.js ($spec)."
}
function Install-CssLanguageServer {
    # Detect the binary BEFORE requiring its prerequisite, as the other npm
    # servers in this step do: one already on PATH is not a failure without npm.
    if (-not (Get-Command vscode-css-language-server -ErrorAction SilentlyContinue)) {
        if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
            throw "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
        }
    }
    Install-LspBinary -Label 'CSS language server (vscode-css-language-server)' -Probe 'vscode-css-language-server' -Install { npm install -g vscode-langservers-extracted }
}
function Install-BashLanguageServer {
    # Detect the binary BEFORE requiring its prerequisite, as the other npm
    # servers in this step do: one already on PATH is not a failure without npm.
    if (-not (Get-Command bash-language-server -ErrorAction SilentlyContinue)) {
        if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
            throw "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
        }
        # bash-language-server 5.x declares engines.node >= 20. npm only warns
        # about that and installs anyway, leaving a server that dies on start-up.
        # A version that cannot be read is left to npm rather than guessed at.
        $nodeVer = ''
        if (Get-Command node -ErrorAction SilentlyContinue) { $nodeVer = "$(node -v 2>$null)" -replace '^v', '' }
        $nodeMajor = ($nodeVer -split '\.')[0]
        if ($nodeMajor -match '^[0-9]+$' -and [int]$nodeMajor -lt 20) {
            throw "node v$nodeVer found, but bash-language-server needs Node.js 20 or newer. Install a newer Node yourself and re-run."
        }
    }
    Install-LspBinary -Label 'bash-language-server' -Probe 'bash-language-server' -Install { npm install -g bash-language-server }
}
function Install-PowerShellLspPlugin {
    # Exactly one of the two, chosen by what this machine can run. The conflict
    # check still applies: a machine that already has the other one keeps it.
    if (Get-Command pwsh -ErrorAction SilentlyContinue) {
        Install-ClaudePluginUnlessConflict 'pwsh-lsp@useful-claude-add-ons'
    } elseif (Test-IsWindowsHost) {
        Install-ClaudePluginUnlessConflict 'powershell-lsp@useful-claude-add-ons'
    } else {
        throw "pwsh (PowerShell 7) not found on PATH - pwsh-lsp starts it, and powershell-lsp is for Windows PowerShell 5.1 only. Install PowerShell 7 (https://aka.ms/powershell) and re-run. This script does not install it."
    }
}
$script:PsesVersion = 'v4.7.0'
$script:PsesSha256 = '5084f0326cc88539e9d880b08f6c52ce5be4672bb8ecee8921e35f8895a6b9d7'
function Get-PsesDirectory {
    # The one directory both plugins' launcher (scripts/pses-launch.ps1) reads.
    # Same three rules, same order, same conditions as the launcher's own:
    # PSES_BUNDLE_PATH when set; on Windows %LOCALAPPDATA%\powershell-editor-services,
    # the per-user data directory there; otherwise
    # ~/.local/share/powershell-editor-services.
    if ($env:PSES_BUNDLE_PATH) { return $env:PSES_BUNDLE_PATH }
    if ($env:OS -eq 'Windows_NT' -and $env:LOCALAPPDATA) {
        return (Join-Path $env:LOCALAPPDATA 'powershell-editor-services')
    }
    return (Join-Path (Join-Path (Join-Path $HOME '.local') 'share') 'powershell-editor-services')
}
function Get-PsesArchive {
    # The download, on its own so the regression suite can replace it. Windows
    # PowerShell 5.1 negotiates TLS 1.0 by default, which GitHub refuses.
    param([string]$Url, [string]$OutFile)
    $ProgressPreference = 'SilentlyContinue'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing
}
function Install-Pses {
    $dir = Get-PsesDirectory
    $start = Join-Path (Join-Path $dir 'PowerShellEditorServices') 'Start-EditorServices.ps1'
    if (Test-Path -LiteralPath $start -PathType Leaf) {
        Write-Skip "PowerShell Editor Services already installed ($dir)"
        return
    }
    if (-not (Get-Command pwsh -ErrorAction SilentlyContinue) -and -not (Test-IsWindowsHost)) {
        throw "not installing PowerShell Editor Services: no PowerShell on this machine to host it (pwsh not found on PATH). Install PowerShell 7 (https://aka.ms/powershell) and re-run."
    }
    if (Test-Path -LiteralPath $dir) {
        throw "'$dir' exists but holds no PowerShellEditorServices/Start-EditorServices.ps1 - not overwriting it. Move it aside and re-run."
    }
    $url = "https://github.com/PowerShell/PowerShellEditorServices/releases/download/$($script:PsesVersion)/PowerShellEditorServices.zip"
    $parent = Split-Path -Parent $dir
    New-Item -ItemType Directory -Path $parent -Force | Out-Null
    # Unpacked beside the destination, then renamed into place: a download or
    # unzip that dies half-way never leaves a directory the check above would
    # later report as "already installed".
    $tmp = Join-Path $parent (".pses-install." + [System.IO.Path]::GetRandomFileName())
    New-Item -ItemType Directory -Path $tmp -Force | Out-Null
    try {
        $zip = Join-Path $tmp 'PowerShellEditorServices.zip'
        try {
            Get-PsesArchive -Url $url -OutFile $zip
        } catch {
            throw "downloading $url failed: $($_.Exception.Message)"
        }
        if (-not (Test-Path -LiteralPath $zip -PathType Leaf)) { throw "downloading $url failed: nothing was written." }
        $want = $script:PsesSha256.ToLowerInvariant()
        $got = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($got -ne $want) {
            throw "sha256 MISMATCH on PowerShell Editor Services $($script:PsesVersion) - refusing to install it. Expected $want, got $got. Either the pin in this script is stale or what $url served is not what was pinned."
        }
        $bundle = Join-Path $tmp 'bundle'
        Expand-Archive -LiteralPath $zip -DestinationPath $bundle -Force
        if (-not (Test-Path -LiteralPath (Join-Path (Join-Path $bundle 'PowerShellEditorServices') 'Start-EditorServices.ps1') -PathType Leaf)) {
            throw "the PowerShell Editor Services archive holds no PowerShellEditorServices/Start-EditorServices.ps1 - not installing it."
        }
        Move-Item -LiteralPath $bundle -Destination $dir
    } finally {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
    $script:Summary.Installed++
    Write-Ok "PowerShell Editor Services $($script:PsesVersion) installed at $dir (sha256 verified)"
}
function Install-TerraformLs {
    $existing = Get-Command terraform-ls -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Skip "terraform-ls already installed ($($existing.Source))"
    } elseif (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install -e --id Hashicorp.TerraformLanguageServer --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE -ne 0) { throw "winget install Hashicorp.TerraformLanguageServer failed with exit code $LASTEXITCODE - see the output above." }
        Sync-SessionEnvironment
        $cmd = Get-Command terraform-ls -ErrorAction SilentlyContinue
        if (-not $cmd) { throw "terraform-ls installed via winget but not resolvable in this session - open a new shell and re-run." }
        $script:Summary.Installed++
        Write-Ok "terraform-ls installed via winget at $($cmd.Source)"
    } else {
        throw "terraform-ls has no unpinned auto-install path here (no winget on PATH) - download a release from https://releases.hashicorp.com/terraform-ls/ (verify it against the SHA256SUMS file published beside it, and put the binary on PATH), then re-run."
    }
}
$script:SqlsVersion = 'v0.2.48'
function Install-Sqls {
    $existing = Get-Command sqls -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Skip "sqls already installed ($($existing.Source))"
        return
    }
    if (-not (Get-Command go -ErrorAction SilentlyContinue)) {
        throw "sqls has no unpinned auto-install path here (no go on PATH) - install Go and re-run, or download a release from https://github.com/sqls-server/sqls/releases (verify its SHA-256 against the digest GitHub shows for that asset, and put the binary on PATH), then re-run."
    }
    # 'go install' writes into GOBIN, or GOPATH\bin when GOBIN is unset, and adds
    # neither to PATH - put it on this session's PATH before Install-LspBinary's
    # post-install probe runs.
    $gobin = (& go env GOBIN | Out-String).Trim()
    if (-not $gobin) { $gobin = Join-Path ((& go env GOPATH | Out-String).Trim()) 'bin' }
    $env:PATH = "$gobin$([System.IO.Path]::PathSeparator)$env:PATH"
    $pinned = "github.com/sqls-server/sqls@$($script:SqlsVersion)"
    Install-LspBinary -Label 'sqls' -Probe 'sqls' -Install { go install $pinned }
    Write-Warn2 "sqls is on PATH for this session only - add $gobin to your PATH to keep it there in new shells."
    Write-Warn2 "sqls ships with no database connection, and this script configures none. Schema-aware completion needs your own ~/.config/sqls/config.yml - see plugin/sql-lsp/README.md before pointing it at any database."
}
if (Test-Selected 'lsp-plugins') {
    Invoke-Step "Marketplace: anthropics/claude-plugins-official" {
        Add-ClaudeMarketplace -Source 'anthropics/claude-plugins-official' -Name 'claude-plugins-official'
    }
    Invoke-Step "Plugin: csharp-lsp@claude-plugins-official" {
        Install-ClaudePlugin 'csharp-lsp@claude-plugins-official'
    }
    Invoke-Step "csharp-ls (dotnet tool)" {
        # Detect the binary BEFORE requiring its prerequisite: a csharp-ls already on
        # PATH must not be reported as a failure just because dotnet is absent now.
        if (-not (Get-Command csharp-ls -ErrorAction SilentlyContinue)) {
            if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)) {
                throw "dotnet not found on PATH - csharp-ls (a dotnet tool) needs the .NET SDK; install it (https://dotnet.microsoft.com) and re-run."
            }
        }
        Install-LspBinary -Label 'csharp-ls' -Probe 'csharp-ls' -Install { dotnet tool install --global csharp-ls }
    }
    Invoke-Step "Plugin: pyright-lsp@claude-plugins-official" {
        Install-ClaudePlugin 'pyright-lsp@claude-plugins-official'
    }
    Invoke-Step "pyright-langserver (npm)" {
        if (-not (Get-Command pyright-langserver -ErrorAction SilentlyContinue)) {
            if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
                throw "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
            }
        }
        Install-LspBinary -Label 'pyright-langserver' -Probe 'pyright-langserver' -Install { npm install -g pyright }
    }
    Invoke-Step "Plugin: typescript-lsp@claude-plugins-official" {
        Install-ClaudePlugin 'typescript-lsp@claude-plugins-official'
    }
    Invoke-Step "typescript-language-server (npm)" {
        Install-TypeScriptLsp
    }
    Invoke-Step "Marketplace: mbadali25/useful-claude-add-ons" {
        Add-ClaudeMarketplace -Source 'mbadali25/useful-claude-add-ons' -Name 'useful-claude-add-ons'
    }
    Invoke-Step "Plugin: angular-lsp@useful-claude-add-ons" {
        Install-ClaudePlugin 'angular-lsp@useful-claude-add-ons'
    }
    Invoke-Step "Angular language server (npm)" {
        if (-not (Get-Command ngserver -ErrorAction SilentlyContinue)) {
            if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
                throw "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
            }
        }
        Install-LspBinary -Label 'Angular language server (ngserver)' -Probe 'ngserver' -Install { npm install -g '@angular/language-server' }
    }
    Invoke-Step "Plugin: bash-lsp@useful-claude-add-ons" {
        Install-ClaudePlugin 'bash-lsp@useful-claude-add-ons'
    }
    Invoke-Step "bash-language-server (npm)" { Install-BashLanguageServer }
    Invoke-Step "Plugin: css-lsp@useful-claude-add-ons" {
        Install-ClaudePlugin 'css-lsp@useful-claude-add-ons'
    }
    Invoke-Step "CSS language server (npm)" { Install-CssLanguageServer }
    Invoke-Step "Plugin: pwsh-lsp or powershell-lsp (one per machine)" { Install-PowerShellLspPlugin }
    Invoke-Step "PowerShell Editor Services (pinned release zip)" { Install-Pses }
    Invoke-Step "Plugin: terraform-lsp@useful-claude-add-ons" {
        Install-ClaudePlugin 'terraform-lsp@useful-claude-add-ons'
    }
    Invoke-Step "terraform-ls (HashiCorp)" { Install-TerraformLs }
    Invoke-Step "Plugin: sql-lsp@useful-claude-add-ons" {
        Install-ClaudePlugin 'sql-lsp@useful-claude-add-ons'
    }
    Invoke-Step "sqls (pinned go install)" { Install-Sqls }
}

# --- 23. Stack tooling: tflint, ruff, sqlfluff, shellcheck, PSScriptAnalyzer - ---
# The lint/format tools the stack-* skills write into verify.json's rules, per
# docs/review/04-redesign.md - installed here, never inside a skill, so a missing
# tool is a bounded warning at install time rather than a silent UNVERIFIED result
# the first time a ticket touches that stack. dotnet format, eslint and prettier
# are deliberately NOT here: dotnet/node are prerequisites this script already
# tells the user to install by hand rather than installing itself, and
# eslint/prettier are project-local (npm devDependencies), not a global tool this
# script would own.
function Install-Tflint {
    if (Get-Command tflint -ErrorAction SilentlyContinue) {
        Write-Skip "tflint already installed"
    } elseif (Get-Command choco -ErrorAction SilentlyContinue) {
        if (-not (Test-Admin)) {
            throw "tflint needs an elevated prompt to install via Chocolatey - re-run this script as Administrator."
        }
        choco install tflint -y --no-progress
        if ($LASTEXITCODE -ne 0) { throw "choco install tflint failed with exit code $LASTEXITCODE - see the output above." }
        Sync-SessionEnvironment
        $cmd = Get-Command tflint -ErrorAction SilentlyContinue
        if (-not $cmd) { throw "tflint installed via Chocolatey but not resolvable in this session - open a new shell and re-run." }
        $script:Summary.Installed++
        Write-Ok "tflint installed via Chocolatey at $($cmd.Source)"
    } elseif (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install -e --id TerraformLinters.tflint --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE -ne 0) { throw "winget install TerraformLinters.tflint failed with exit code $LASTEXITCODE - see the output above." }
        Sync-SessionEnvironment
        $cmd = Get-Command tflint -ErrorAction SilentlyContinue
        if (-not $cmd) { throw "tflint installed via winget but not resolvable in this session - open a new shell and re-run." }
        $script:Summary.Installed++
        Write-Ok "tflint installed via winget at $($cmd.Source)"
    } else {
        throw "no Chocolatey or winget found - install tflint from https://github.com/terraform-linters/tflint#installation and re-run."
    }
}
function Install-Ruff {
    $existing = Get-Command ruff -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Skip "ruff already installed ($($existing.Source))"
    } else {
        try { Install-Uv } catch {
            throw "not installing ruff - 'uv tool install ruff' needs uv. $($_.Exception.Message)"
        }
        # ruff needs uv itself, not just uvx: Install-Uv is satisfied by either.
        if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
            throw "uv still not found after attempting to install it - install it manually (https://docs.astral.sh/uv) and re-run."
        }
        uv tool install ruff
        if ($LASTEXITCODE -ne 0) { throw "'uv tool install ruff' failed - see the output above." }
        Sync-SessionEnvironment
        $cmd = Get-Command ruff -ErrorAction SilentlyContinue
        if (-not $cmd) { throw "ruff installed but not resolvable in this session - open a new shell and re-run." }
        $script:Summary.Installed++
        Write-Ok "ruff installed at $($cmd.Source)"
    }
}
function Install-Sqlfluff {
    $existing = Get-Command sqlfluff -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Skip "sqlfluff already installed ($($existing.Source))"
    } else {
        try { Install-Uv } catch {
            throw "not installing sqlfluff - 'uv tool install sqlfluff' needs uv. $($_.Exception.Message)"
        }
        # sqlfluff needs uv itself, not just uvx: Install-Uv is satisfied by either.
        if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
            throw "uv still not found after attempting to install it - install it manually (https://docs.astral.sh/uv) and re-run."
        }
        uv tool install sqlfluff
        if ($LASTEXITCODE -ne 0) { throw "'uv tool install sqlfluff' failed - see the output above." }
        Sync-SessionEnvironment
        $cmd = Get-Command sqlfluff -ErrorAction SilentlyContinue
        if (-not $cmd) { throw "sqlfluff installed but not resolvable in this session - open a new shell and re-run." }
        $script:Summary.Installed++
        Write-Ok "sqlfluff installed at $($cmd.Source)"
    }
}
function Install-Shellcheck {
    if (Get-Command shellcheck -ErrorAction SilentlyContinue) {
        Write-Skip "shellcheck already installed"
    } elseif (Get-Command choco -ErrorAction SilentlyContinue) {
        if (-not (Test-Admin)) {
            throw "shellcheck needs an elevated prompt to install via Chocolatey - re-run this script as Administrator."
        }
        choco install shellcheck -y --no-progress
        if ($LASTEXITCODE -ne 0) { throw "choco install shellcheck failed with exit code $LASTEXITCODE - see the output above." }
        Sync-SessionEnvironment
        $cmd = Get-Command shellcheck -ErrorAction SilentlyContinue
        if (-not $cmd) { throw "shellcheck installed via Chocolatey but not resolvable in this session - open a new shell and re-run." }
        $script:Summary.Installed++
        Write-Ok "shellcheck installed via Chocolatey at $($cmd.Source)"
    } elseif (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install --id koalaman.shellcheck --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE -ne 0) { throw "winget install koalaman.shellcheck failed with exit code $LASTEXITCODE - see the output above." }
        Sync-SessionEnvironment
        $cmd = Get-Command shellcheck -ErrorAction SilentlyContinue
        if (-not $cmd) { throw "shellcheck installed via winget but not resolvable in this session - open a new shell and re-run." }
        $script:Summary.Installed++
        Write-Ok "shellcheck installed via winget at $($cmd.Source)"
    } else {
        throw "no Chocolatey or winget found - install shellcheck from https://github.com/koalaman/shellcheck#installing and re-run."
    }
}
function Install-PSScriptAnalyzer {
    # -Scope CurrentUser installs into a DIFFERENT module path per host
    # (Documents\WindowsPowerShell\Modules for 5.1, Documents\PowerShell\Modules
    # for 7), so each host needs its own Install-Module run - one is not visible
    # to the other. Every 64-bit Windows since 7/8.1 ships powershell.exe; pwsh.exe
    # only exists once PowerShell 7 has been installed separately.
    $hosts = @()
    if (Get-Command powershell.exe -ErrorAction SilentlyContinue) { $hosts += 'powershell.exe' }
    if (Get-Command pwsh.exe -ErrorAction SilentlyContinue)       { $hosts += 'pwsh.exe' }
    if ($hosts.Count -eq 0) {
        throw "neither powershell.exe nor pwsh.exe found on PATH - nothing to install PSScriptAnalyzer into."
    }
    $failures = 0
    foreach ($h in $hosts) {
        $already = & $h -NoProfile -Command "if (Get-Module -ListAvailable -Name PSScriptAnalyzer) { 'yes' }"
        if ($already -match 'yes') {
            Write-Skip "PSScriptAnalyzer already installed for $h"
            continue
        }
        & $h -NoProfile -Command "Install-Module -Name PSScriptAnalyzer -Scope CurrentUser -Force -ErrorAction Stop"
        if ($LASTEXITCODE -ne 0) {
            Write-Warn2 "Install-Module PSScriptAnalyzer failed under $h (exit $LASTEXITCODE) - see the output above."
            $failures++
            continue
        }
        $verify = & $h -NoProfile -Command "if (Get-Module -ListAvailable -Name PSScriptAnalyzer) { 'yes' }"
        if ($verify -notmatch 'yes') {
            Write-Warn2 "Install-Module reported success but PSScriptAnalyzer is not resolvable under $h."
            $failures++
            continue
        }
        $script:Summary.Installed++
        Write-Ok "PSScriptAnalyzer installed for $h"
    }
    if ($failures -gt 0) { throw "PSScriptAnalyzer install failed for $failures of $($hosts.Count) PowerShell host(s) - see the WARN lines above." }
}
if (Test-Selected 'stack-tools') {
    Invoke-Step "tflint (Terraform linter)" { Install-Tflint }
    Invoke-Step "ruff (uv tool install ruff)" { Install-Ruff }
    Invoke-Step "sqlfluff (uv tool install sqlfluff)" { Install-Sqlfluff }
    Invoke-Step "shellcheck" { Install-Shellcheck }
    Invoke-Step "PSScriptAnalyzer (Windows PowerShell 5.1 and PowerShell 7)" { Install-PSScriptAnalyzer }
}

# --- 27. Skill sets: AWS, Terraform + Packer, Fortinet + Cisco Meraki ---------
# The catalog is $script:SkillSetCatalog next to the menu, so Right on the row (or
# -SkillSets) narrows it. Each source is pinned to a commit; see the note there.
if (Test-Selected 'skill-sets') {
    $group = Get-Group 'skill-sets'
    if ((Get-GroupSelectedCount $group) -eq 0) {
        Write-Warn2 "no skill sets selected - nothing installed for this item, and no marketplace registered."
    }
    Install-Group $group
    if ((Test-GroupEntrySelected 'skill-sets' 'fortinet') -or (Test-GroupEntrySelected 'skill-sets' 'cisco-meraki')) {
        # Printed, never acted on: the skill and the binary are separate installs.
        Write-Warn2 "fortinet / cisco-meraki: only the skills were installed. Their fortinet-cli / cisco-meraki-cli binaries are a separate install this script never runs (it is Servosity's install.ps1, a download-and-run installer from a third party). Read the script first, run it with DRY_RUN=1, and only then install it yourself."
    }
    if ((Test-GroupEntrySelected 'skill-sets' 'aws-cost-ops') -or (Test-GroupEntrySelected 'skill-sets' 'aws-agentic-ai')) {
        Write-Warn2 "aws-cost-ops / aws-agentic-ai declare MCP servers started with an unpinned 'uvx <package>@latest' when Claude Code loads the plugin (needs uv). Untick them in the Skill sets sub-picker (or leave them out of -SkillSets) if that is not wanted."
    }
}

# --- Summary -----------------------------------------------------------------
Write-Host ""
Write-Host ("Installed: {0}   Updated: {1}   Already present: {2}" -f `
    $script:Summary.Installed, $script:Summary.Updated, $script:Summary.Skipped) -ForegroundColor Cyan
if ($script:FailedSteps.Count -eq 0) {
    Write-Host "All steps completed. Open a new shell if 'claude' is not yet recognized." -ForegroundColor Green
} else {
    Write-Host "Completed with $($script:FailedSteps.Count) failed step(s):" -ForegroundColor Yellow
    $script:FailedSteps | ForEach-Object { Write-Host "  - $_" -ForegroundColor Yellow }
    Write-Host "Re-run this script after resolving the above; earlier successful steps are safe to repeat." -ForegroundColor Yellow
}
if ($script:LinkerNote) { Write-Warn2 $script:LinkerNote }

# Hand the caller's shell back the way we found it (see the note at the top).
$ErrorActionPreference = $script:PreviousErrorActionPreference
