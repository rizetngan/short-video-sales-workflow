param(
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$HostId = ''
)

$ErrorActionPreference = 'Stop'
$repo = (Get-Item -LiteralPath $RepoRoot).FullName
$portable = Join-Path $repo 'portable'
$basePython = Join-Path $portable 'python311\python.exe'
if (-not (Test-Path -LiteralPath $basePython -PathType Leaf)) {
    throw "portable Python is missing: $basePython"
}
if (-not $HostId) {
    $HostId = [Environment]::MachineName.ToLowerInvariant()
}
if ($HostId -notmatch '^[a-z0-9._-]+$') {
    throw 'HostId must contain only ASCII letters, digits, dot, underscore or hyphen.'
}

$runtime = Join-Path $portable (Join-Path 'runtime' $HostId)
$seedRoot = Join-Path $portable 'env-seeds'
$pythonRepair = Join-Path $repo 'scripts\repair_portable_venv.py'
$envs = @(
    @{ name = 'controller'; seed = (Join-Path $seedRoot 'controller'); target = (Join-Path $runtime 'controller') },
    @{ name = 'sensevoice_gpu'; seed = (Join-Path $seedRoot 'sensevoice-gpu'); target = (Join-Path $runtime 'sensevoice-gpu') },
    @{ name = 'bgm_gpu'; seed = (Join-Path $seedRoot 'bgm-gpu'); target = (Join-Path $runtime 'bgm-gpu') }
)
New-Item -ItemType Directory -Path $runtime -Force | Out-Null
foreach ($entry in $envs) {
    if (-not (Test-Path -LiteralPath $entry.seed -PathType Container)) {
        throw "portable environment seed is missing: $($entry.seed)"
    }
    if (-not (Test-Path -LiteralPath $entry.target -PathType Container)) {
        New-Item -ItemType Directory -Path $entry.target -Force | Out-Null
        Get-ChildItem -LiteralPath $entry.seed -Force | Copy-Item -Destination $entry.target -Recurse -Force
    }
    & $basePython -B $pythonRepair --env $entry.target --base-python $basePython | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "portable environment repair failed: $($entry.name)"
    }
}

$modelScope = Join-Path $portable 'models\modelscope'
$senseVoiceRoot = Join-Path $portable 'source\SenseVoice'
$ffmpeg = Join-Path $portable 'tools\ffmpeg\bin\ffmpeg.exe'
$ffprobe = Join-Path $portable 'tools\ffmpeg\bin\ffprobe.exe'
$bgmModel = Join-Path $portable 'models\audio-separator\model_bs_roformer_ep_317_sdr_12.9755.ckpt'
$result = [ordered]@{
    status = if (Test-Path -LiteralPath $bgmModel -PathType Leaf) { 'ready_for_doctor' } else { 'blocked_missing_bgm_model' }
    profile = 'portable-gpu'
    repo_root = $repo
    host_id = $HostId
    base_python = $basePython
    controller_python = Join-Path $runtime 'controller\Scripts\python.exe'
    sensevoice_python = Join-Path $runtime 'sensevoice-gpu\Scripts\python.exe'
    bgm_python = Join-Path $runtime 'bgm-gpu\Scripts\python.exe'
    modelscope_cache = $modelScope
    sensevoice_root = $senseVoiceRoot
    ffmpeg = $ffmpeg
    ffprobe = $ffprobe
    bgm_model = $bgmModel
}
$result | ConvertTo-Json -Depth 5 -Compress
