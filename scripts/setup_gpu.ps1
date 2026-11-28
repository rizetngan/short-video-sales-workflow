[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$SenseVoiceRoot = '',
    [string]$PythonLauncher = '',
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
    throw 'GPU environment setup only accepts the repository root as ProjectRoot.'
}
# Use an explicit stable Python 3.11 installation or the repository runtime.
if (-not $PythonLauncher) {
    $portablePython = Join-Path $repoRoot 'portable\python311\python.exe'
    if (Test-Path -LiteralPath $portablePython -PathType Leaf) {
        $PythonLauncher = $portablePython
    } else {
        $pyCommand = Get-Command py.exe -ErrorAction SilentlyContinue
        if ($null -ne $pyCommand) {
            $PythonLauncher = (& $pyCommand.Source -3.11 -c 'import sys; print(sys.executable)' | Select-Object -Last 1)
            if ($LASTEXITCODE -ne 0) { $PythonLauncher = '' }
        }
    }
}
if (-not $PythonLauncher -or -not (Test-Path -LiteralPath $PythonLauncher -PathType Leaf)) {
    throw 'Install official 64-bit Python 3.11, then pass -PythonLauncher <absolute python.exe path>.'
}
$PythonLauncher = (Resolve-Path -LiteralPath $PythonLauncher).ProviderPath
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
    throw 'GPU-only setup requires a local http://127.0.0.1:<port> SenseVoice URL.'
}
$attemptId = [guid]::NewGuid().ToString('N')

$bootstrapLine = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repoRoot 'scripts\bootstrap_env.ps1') `
    -ProjectRoot $repoRoot -EnvironmentRoot $repoRoot -Controller -SenseVoice `
    -SenseVoiceProfile local -SenseVoiceRoot $SenseVoiceRoot -SenseVoiceMode Gpu `
    -WarmSenseVoiceModel -BgmMode Gpu -WarmModel -ModelScopeCache $ModelScopeCache `
    -BgmModelCache $BgmModelCache -PythonLauncher $PythonLauncher -AttemptId $attemptId |
    Select-Object -Last 1
$bootstrapExit = $LASTEXITCODE
$bootstrap = $bootstrapLine | ConvertFrom-Json
if ($bootstrapExit -ne 0 -or $bootstrap.status -ne 'passed') {
    $bootstrapDetail = if ($bootstrap.error) { $bootstrap.error } else { $bootstrap.status }
    throw "GPU environment bootstrap failed: $bootstrapDetail"
}

$startLine = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repoRoot 'scripts\start_sensevoice.ps1') `
    -ProjectRoot $repoRoot -SenseVoiceRoot $SenseVoiceRoot -SenseVoiceUrl $SenseVoiceUrl `
    -SenseVoiceMode Gpu -ModelScopeCache $ModelScopeCache -AttemptId $attemptId |
    Select-Object -Last 1
$startExit = $LASTEXITCODE
$start = $startLine | ConvertFrom-Json
if ($startExit -ne 0 -or $start.status -notin @('started', 'already_running')) {
    $startDetail = if ($start.error) { $start.error } else { $start.status }
    throw "SenseVoice GPU service start failed: $startDetail"
}

[ordered]@{
    schema_version = '1.0'
    topology = 'gpu-only'
    status = 'passed'
    repository_root = $repoRoot
    attempt_id = $attemptId
    sensevoice_root = $SenseVoiceRoot
    modelscope_cache = $ModelScopeCache
    bgm_model_cache = $BgmModelCache
    sensevoice_url = $SenseVoiceUrl
    bootstrap = $bootstrap
    service_start = $start
} | ConvertTo-Json -Depth 8 -Compress
