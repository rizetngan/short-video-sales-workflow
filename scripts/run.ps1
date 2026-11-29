[CmdletBinding(PositionalBinding=$false)]
param(
    [Parameter(Mandatory=$true)][string]$Project,
    [switch]$Continue,
    [switch]$NextTask,
    [int]$BridgeCount = -1,
    [string]$ReuseProject = ''
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$receiptFile = Join-Path $root ('日志\environment-gpu\' + $env:COMPUTERNAME.ToLowerInvariant() + '.json')
if (-not (Test-Path -LiteralPath $receiptFile -PathType Leaf)) { throw 'Run scripts/install.ps1 first.' }
$receipt = Get-Content -LiteralPath $receiptFile -Raw -Encoding UTF8 | ConvertFrom-Json
$python = [IO.Path]::GetFullPath([string]$receipt.controller_python)
$prefix = $root.TrimEnd('\') + '\'
if ($receipt.status -ne 'passed' -or -not $python.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Invalid GPU receipt. Run install or doctor.' }
if (([int]$Continue.IsPresent + [int]$NextTask.IsPresent + [int]($BridgeCount -ge 0)) -gt 1) { throw 'Choose only one action.' }
# Update checks are advisory and never start installation during a workflow.
try {
    $notice = & $python -B (Join-Path $PSScriptRoot 'release_update.py') --check | ConvertFrom-Json
    if ($notice.status -eq 'available') { Write-Host ("Update available: " + $notice.latest + ". Confirm and run scripts/release_update.py --apply " + $notice.latest + " before the next workflow.") }
} catch { }
$arguments = @('-B',(Join-Path $PSScriptRoot 'run_workflow.py'),'--project',$Project,'--sensevoice-url',[string]$receipt.sensevoice_url)
if ($Continue) { $arguments += '--continue' }
if ($NextTask) { $arguments += '--next-task' }
if ($BridgeCount -ge 0) { $arguments += @('--bridge-count',[string]$BridgeCount) }
if ($ReuseProject) { $arguments += @('--reuse-project',$ReuseProject) }
& $python @arguments
exit $LASTEXITCODE
