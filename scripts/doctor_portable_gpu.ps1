param(
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$RuntimeRoot = ''
)

$ErrorActionPreference = 'Stop'
$repo = (Get-Item -LiteralPath $RepoRoot).FullName
$portable = Join-Path $repo 'portable'
if (-not $RuntimeRoot) { $RuntimeRoot = Join-Path $portable 'env-seeds' }
$RuntimeRoot = (Get-Item -LiteralPath $RuntimeRoot).FullName
$sensePython = Join-Path $RuntimeRoot 'sensevoice-gpu\Scripts\python.exe'
$bgmPython = Join-Path $RuntimeRoot 'bgm-gpu\Scripts\python.exe'
$controllerPython = Join-Path $RuntimeRoot 'controller\Scripts\python.exe'
$modelScope = Join-Path $portable 'models\modelscope'
$bgmModel = Join-Path $portable 'models\audio-separator\model_bs_roformer_ep_317_sdr_12.9755.ckpt'
$ffmpeg = Join-Path $portable 'tools\ffmpeg\bin\ffmpeg.exe'
$ffprobe = Join-Path $portable 'tools\ffmpeg\bin\ffprobe.exe'

function Invoke-Check([string]$Name, [string]$Python, [string]$Code) {
    $line = & $Python -B -c $Code 2>&1 | Select-Object -Last 1
    [pscustomobject]@{ name = $Name; exit_code = $LASTEXITCODE; output = [string]$line }
}

$checks = @()
$checks += Invoke-Check 'controller_imports' $controllerPython 'import docx,gradio_client; print(1)'
$checks += Invoke-Check 'sensevoice_gpu' $sensePython 'import torch,funasr,modelscope,gradio; print(torch.__version__, int(torch.cuda.is_available()))'
$checks += Invoke-Check 'bgm_gpu' $bgmPython 'import torch,onnxruntime as ort,audio_separator; print(torch.__version__, int(torch.cuda.is_available()), ort.get_available_providers())'
$encoderText = if (Test-Path -LiteralPath $ffmpeg) { (& $ffmpeg -hide_banner -encoders 2>&1 | Out-String) } else { '' }
$ffmpegPass = $encoderText.Contains('libx264') -and $encoderText.Contains('aac')
$result = [ordered]@{
    status = if (($checks.exit_code -contains 1) -or -not $ffmpegPass -or -not (Test-Path -LiteralPath $bgmModel)) { 'fail' } else { 'pass' }
    profile = 'portable-gpu'
    repo_root = $repo
    controller_python = $controllerPython
    sensevoice_python = $sensePython
    bgm_python = $bgmPython
    modelscope_cache = $modelScope
    bgm_model = $bgmModel
    bgm_model_present = Test-Path -LiteralPath $bgmModel -PathType Leaf
    ffmpeg = $ffmpeg
    ffprobe = $ffprobe
    ffmpeg_encoders_pass = $ffmpegPass
    checks = @($checks)
}
$result | ConvertTo-Json -Depth 8 -Compress
