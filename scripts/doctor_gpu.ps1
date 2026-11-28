[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$SenseVoiceRoot = '',
    [string]$ModelScopeCache = '',
    [string]$BgmModelCache = '',
    [string]$SenseVoiceUrl = 'http://127.0.0.1:7860'
)

$ErrorActionPreference = 'Stop'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$repoRoot = (Resolve-Path -LiteralPath $PSScriptRoot).ProviderPath | Split-Path -Parent
$resolvedProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).ProviderPath
if (-not $resolvedProjectRoot.Equals($repoRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'GPU environment doctor only accepts the repository root as ProjectRoot.'
}
if (-not $SenseVoiceRoot) {
    $portableSenseVoice = Join-Path $repoRoot 'portable\source\SenseVoice'
    $siblingSenseVoice = Join-Path (Split-Path -Parent $repoRoot) 'SenseVoice'
    $SenseVoiceRoot = @($portableSenseVoice, $siblingSenseVoice) |
        Where-Object { Test-Path -LiteralPath (Join-Path $_ 'app.py') -PathType Leaf } |
        Select-Object -First 1
}
if (-not $SenseVoiceRoot -or -not (Test-Path -LiteralPath (Join-Path $SenseVoiceRoot 'app.py') -PathType Leaf)) {
    throw 'No local SenseVoice source package with app.py was found.'
}
$SenseVoiceRoot = (Resolve-Path -LiteralPath $SenseVoiceRoot).ProviderPath
if (-not $ModelScopeCache) { $ModelScopeCache = Join-Path $repoRoot '.cache\modelscope' }
if (-not $BgmModelCache) { $BgmModelCache = Join-Path $repoRoot '.cache\audio-separator-models' }
$ModelScopeCache = [IO.Path]::GetFullPath($ModelScopeCache)
$BgmModelCache = [IO.Path]::GetFullPath($BgmModelCache)
$uri = [Uri]$SenseVoiceUrl
if (-not $uri.IsLoopback -or $uri.Scheme -ne 'http') {
    throw 'GPU-only doctor requires a local http://127.0.0.1:<port> SenseVoice URL.'
}
$attemptId = [guid]::NewGuid().ToString('N')
$legacyDoctor = Join-Path $repoRoot 'scripts\doctor.ps1'
if ($repoRoot.StartsWith('\\')) { throw 'Public release requires a local disk checkout for strict GPU validation.' }
$smokeArg = @()
$raw = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $legacyDoctor `
    -ProjectRoot $repoRoot -EnvironmentRoot $repoRoot -RequireSenseVoice -RequireBgm `
    -SenseVoiceProfile local -SenseVoiceRoot $SenseVoiceRoot -SenseVoiceMode Gpu `
    -BgmMode Gpu -SenseVoiceUrl $SenseVoiceUrl -ModelScopeCache $ModelScopeCache `
    -BgmModelCache $BgmModelCache -AttemptId $attemptId @smokeArg 2>&1 | Out-String
$lastLine = @($raw -split "`r?`n" | Where-Object { $_.Trim() })[-1]
try { $report = $lastLine | ConvertFrom-Json } catch { Write-Output $raw; exit 1 }
$checks = @($report.checks)
$failed = @($checks | Where-Object { $_.status -eq 'fail' })
$selected = $report.selected
if ($failed.Count -ne 0 -or -not $selected.controller_python -or -not $selected.sensevoice_python -or -not $selected.bgm_gpu_python -or $report.overall -ne 'pass') {
    $result = [ordered]@{
        schema_version = '1.0'; topology = 'gpu-only'; status = 'failed'; repository_root = $repoRoot
        sensevoice_url = $SenseVoiceUrl; checks = @($checks | ForEach-Object { [ordered]@{ name = $_.name; status = $_.status } })
        errors = @($failed | ForEach-Object { "$($_.name):$($_.detail)" })
    }
    $result | ConvertTo-Json -Depth 8 -Compress
    exit 1
}

$controllerDoctorLine = & $selected.controller_python -B (Join-Path $repoRoot 'scripts\run_workflow.py') --doctor --sensevoice-url $SenseVoiceUrl |
    Select-Object -Last 1
$controllerDoctorExit = $LASTEXITCODE
$controllerDoctor = $controllerDoctorLine | ConvertFrom-Json
if ($controllerDoctorExit -ne 0 -or $controllerDoctor.overall -ne 'pass') {
    [ordered]@{ schema_version = '1.0'; topology = 'gpu-only'; status = 'failed'; repository_root = $repoRoot; errors = @('controller_runtime_doctor_failed') } |
        ConvertTo-Json -Depth 8 -Compress
    exit 1
}

$receiptDirectory = Join-Path $repoRoot '日志\environment-gpu'
New-Item -ItemType Directory -Path $receiptDirectory -Force | Out-Null
$hostName = $env:COMPUTERNAME.ToLowerInvariant()
$receiptPath = Join-Path $receiptDirectory ($hostName + '.json')
$receipt = [ordered]@{
    schema_version = '1.0'
    status = 'passed'
    topology = 'gpu-only'
    host = $env:COMPUTERNAME
    checked_at_utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
    repository_root = $repoRoot
    workflow_version = $report.workflow_version
    controller_python = [IO.Path]::GetFullPath($selected.controller_python)
    sensevoice_python = [IO.Path]::GetFullPath($selected.sensevoice_python)
    bgm_gpu_python = [IO.Path]::GetFullPath($selected.bgm_gpu_python)
    sensevoice_root = $SenseVoiceRoot
    modelscope_cache = $ModelScopeCache
    bgm_model_cache = $BgmModelCache
    sensevoice_url = $SenseVoiceUrl
    api_contract_sha256 = $selected.api_contract_sha256
}
$temporaryReceipt = Join-Path $receiptDirectory ($hostName + '.' + [guid]::NewGuid().ToString('N') + '.tmp')
[IO.File]::WriteAllText($temporaryReceipt, ($receipt | ConvertTo-Json -Depth 8), [Text.UTF8Encoding]::new($false))
Move-Item -LiteralPath $temporaryReceipt -Destination $receiptPath -Force

[ordered]@{
    schema_version = '1.0'
    topology = 'gpu-only'
    status = 'passed'
    receipt = $receiptPath
    controller_python = $receipt.controller_python
    sensevoice_python = $receipt.sensevoice_python
    bgm_gpu_python = $receipt.bgm_gpu_python
    sensevoice_url = $SenseVoiceUrl
    checks = @($checks | ForEach-Object { [ordered]@{ name = $_.name; status = $_.status } })
} | ConvertTo-Json -Depth 8 -Compress
