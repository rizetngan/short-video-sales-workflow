[CmdletBinding()]
param([string]$PythonLauncher = '', [string]$SenseVoiceUrl = 'http://127.0.0.1:7860')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if ($root.StartsWith('\\')) { throw 'Clone the repository to a local Windows disk.' }
foreach ($tool in @('nvidia-smi','ffmpeg','ffprobe','codex')) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "Missing prerequisite: $tool. See docs/INSTALLATION.md."
    }
}
& (Join-Path $PSScriptRoot 'setup_gpu.ps1') -ProjectRoot $root -PythonLauncher $PythonLauncher -SenseVoiceUrl $SenseVoiceUrl
if ($LASTEXITCODE -ne 0) { throw 'GPU setup failed.' }
$result = & (Join-Path $PSScriptRoot 'doctor_gpu.ps1') -ProjectRoot $root -SenseVoiceUrl $SenseVoiceUrl | Select-Object -Last 1
if ($LASTEXITCODE -ne 0) { throw 'GPU doctor failed.' }
$receipt = $result | ConvertFrom-Json
if ($receipt.status -ne 'passed') { throw 'GPU doctor did not pass.' }
$result
