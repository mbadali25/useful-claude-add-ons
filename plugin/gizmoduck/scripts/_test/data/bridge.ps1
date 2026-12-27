# Test only. bridge.sh's twin for the functions the suites load from bootstrap.ps1: each runs
# the Windows method of bootstrap.py, returns what it returned and throws what it raised.

function Invoke-Bridge {
  $env:BRIDGE_TOOLS = "$ToolsDir"   # a case may have set $ToolsDir
  & $env:BRIDGE_PYTHON -I $env:BRIDGE_PY powershell @args | ForEach-Object { Write-Host $_ }
  $state = Get-Content -Raw -LiteralPath $env:BRIDGE_STATE | ConvertFrom-Json
  $env:PATH = $state.path
  if ($state.error) { throw $state.error }
  if ($state.value) { return $state.value }
}

function Resolve-LatestTag { param($Repo, $Tool) Invoke-Bridge resolve_latest_tag $Repo $Tool }
function Assert-Sha256 { param($File, $SumsFile) Invoke-Bridge assert_sha256 $File $SumsFile }
function Install-NucleiTemplatesClone { param($Dir) Invoke-Bridge clone_nuclei_templates $Dir }
function Test-NiktoRuns { param($PerlExe, $NiktoPl) Invoke-Bridge nikto_runs $PerlExe $NiktoPl }
function Install-Nikto { param($StrawberryBin) Invoke-Bridge install_nikto $StrawberryBin }
