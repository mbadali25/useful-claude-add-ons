# Native Windows equivalent of platform.sh. Read-only. Emits JSON, with fields of
# its own (see ../platform.md). The report itself is platform_facts.py, beside
# this file. This finds that file and a python, says so when either is missing,
# and answers what only PowerShell can: which tools it would run.

$ErrorActionPreference = "Continue"

$Report = Join-Path $PSScriptRoot "platform_facts.py"
if (-not (Test-Path -LiteralPath $Report -PathType Leaf)) {
    Write-Error "platform: $Report is missing - nothing was detected. Reinstall the crew plugin."
    exit 1
}

# Asked a question, not only found: `python3` can be a stub that offers the
# Store, and it can sit in front of a python that works.
$Python = $null
foreach ($Candidate in @(Get-Command python3, python, py -CommandType Application -All -ErrorAction SilentlyContinue)) {
    try {
        $Answer = & $Candidate.Source -I -c "import sys; print('works' if sys.version_info >= (3, 6) else 'old')" 2>$null
    } catch {
        $Answer = $null
    }
    if ("$Answer" -eq "works") { $Python = $Candidate.Source; break }
}
if (-not $Python) {
    Write-Error "platform: no working python 3.6 or later found (tried python3, python, py) - nothing was detected. Install one, or run this from a shell that has it."
    exit 1
}

# Only what is looked for here is reported, in this order.
$Tools = foreach ($Name in "wsl", "git", "docker", "python", "node", "npx", "dotnet", "php", "composer",
    "terraform", "aws", "az", "psql", "codex", "bash") {
    if (Get-Command $Name -ErrorAction SilentlyContinue) { "$Name=true" } else { "$Name=false" }
}
$Wsl = Get-Command wsl -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1

# Joined, so that a caller still gets one string and not one per line.
$Lines = & $Python -I $Report powershell "--wsl=$($Wsl.Source)" $Tools
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$Lines -join "`n"
