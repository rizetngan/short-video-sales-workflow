[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$EnvironmentRoot = (Split-Path -Parent $PSScriptRoot),
    [ValidateSet('None', 'Gpu')]
    [string]$BgmMode = 'Gpu',
    [switch]$Controller,
    [switch]$SenseVoice,
    [ValidateSet('local', 'remote')]
    [string]$SenseVoiceProfile = 'local',
    [string]$SenseVoiceRoot = '',
    [ValidateSet('Gpu')]
    [string]$SenseVoiceMode = 'Gpu',
    [switch]$WarmSenseVoiceModel,
    [switch]$WarmModel,
    [string]$ModelScopeCache = '',
    [string]$BgmModelCache = '',
    [string]$SenseVoiceUrl = 'http://127.0.0.1:7860',
    [string]$PythonLauncher = 'python',
    [string]$AttemptId = ''
)

$ErrorActionPreference = 'Stop'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
if (-not $SenseVoiceRoot) {
    $SenseVoiceRoot = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'SenseVoice'
}

$environments = [ordered]@{}
$preserved = [System.Collections.Generic.List[object]]::new()
$createdPaths = [System.Collections.Generic.List[string]]::new()
$failureStage = 'initialization'
$failureCode = 'environment_deployment_failed'
$attemptId = if ($AttemptId) { $AttemptId } else { [guid]::NewGuid().ToString('N') }
$deploymentLocks = [System.Collections.Generic.List[object]]::new()
$lockFileReadLeases = [System.Collections.Generic.List[object]]::new()
$diskChecks = [System.Collections.Generic.List[object]]::new()
$processExitCode = 0

function Invoke-External {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "External command failed (exit=$LASTEXITCODE): $Executable $($Arguments -join ' ')"
    }
}

function Invoke-JsonProbe {
    param([string]$Executable, [string[]]$Arguments)
    try {
        $raw = (& $Executable @Arguments 2>&1 | Out-String).Trim()
        $exitCode = $LASTEXITCODE
        $lastLine = @($raw -split "`r?`n" | Where-Object { $_.Trim() })[-1]
        $data = $lastLine | ConvertFrom-Json
        return [pscustomobject]@{ ok = ($exitCode -eq 0 -and $data.status -eq 'passed'); exit_code = $exitCode; data = $data; raw = $raw }
    }
    catch {
        return [pscustomobject]@{ ok = $false; exit_code = $LASTEXITCODE; data = $null; raw = $_.Exception.Message }
    }
}

function Enter-ExclusiveLock {
    param([string]$Path)
    try {
        $stream = [IO.File]::Open($Path, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        $owner = [Text.Encoding]::UTF8.GetBytes(([ordered]@{
            attempt_id = $script:attemptId
            process_id = $PID
            started_at_utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
        } | ConvertTo-Json -Compress))
        $stream.SetLength(0)
        $stream.Write($owner, 0, $owner.Length)
        $stream.Flush()
        [void]$script:deploymentLocks.Add($stream)
    }
    catch {
        throw "Another environment-onboarding process holds lock: $Path"
    }
}

function Exit-DeploymentLocks {
    foreach ($stream in @($script:deploymentLocks)) {
        try { $stream.Dispose() } catch { }
    }
    $script:deploymentLocks.Clear()
}

function Enter-LockFileReadLease {
    param([string]$Path)
    try {
        $resolved = (Get-Item -LiteralPath $Path -ErrorAction Stop).FullName
        $stream = [IO.File]::Open(
            $resolved,
            [IO.FileMode]::Open,
            [IO.FileAccess]::Read,
            [IO.FileShare]::Read
        )
        [void]$script:lockFileReadLeases.Add($stream)
    }
    catch {
        $script:failureCode = 'environment_lock_contract_lease_failed'
        throw "Unable to hold a deny-write/delete read lease for lock contract: path=$Path error=$($_.Exception.Message)"
    }
}

function Exit-LockFileReadLeases {
    foreach ($stream in @($script:lockFileReadLeases)) {
        try { $stream.Dispose() } catch { }
    }
    $script:lockFileReadLeases.Clear()
}

function Assert-DiskBudget {
    param([string]$Path, [double]$RequiredGiB, [string]$Purpose)
    $fullPath = [IO.Path]::GetFullPath($Path)
    $driveRoot = [IO.Path]::GetPathRoot($fullPath)
    $drive = [IO.DriveInfo]::new($driveRoot)
    $freeGiB = [math]::Round(([double]$drive.AvailableFreeSpace / 1GB), 2)
    [void]$script:diskChecks.Add([ordered]@{
        purpose = $Purpose
        path = $fullPath
        drive = $driveRoot
        required_gib = $RequiredGiB
        free_gib = $freeGiB
        status = if ($freeGiB -ge $RequiredGiB) { 'passed' } else { 'failed' }
    })
    if ($freeGiB -lt $RequiredGiB) {
        throw "Insufficient free disk for $Purpose on $driveRoot (required_gib=$RequiredGiB, free_gib=$freeGiB)"
    }
}

function Add-AggregateDiskBudget {
    param([hashtable]$Totals, [string]$Path, [double]$RequiredGiB, [string]$Purpose)
    $fullPath = [IO.Path]::GetFullPath($Path)
    $driveRoot = [IO.Path]::GetPathRoot($fullPath)
    if (-not $Totals.ContainsKey($driveRoot)) {
        $Totals[$driveRoot] = [ordered]@{ required_gib = 0.0; purposes = [System.Collections.Generic.List[string]]::new() }
    }
    $Totals[$driveRoot].required_gib = [double]$Totals[$driveRoot].required_gib + $RequiredGiB
    [void]$Totals[$driveRoot].purposes.Add($Purpose)
}

function Assert-AggregateDiskBudgets {
    param([hashtable]$Totals)
    foreach ($driveRoot in @($Totals.Keys | Sort-Object)) {
        $drive = [IO.DriveInfo]::new($driveRoot)
        $freeGiB = [math]::Round(([double]$drive.AvailableFreeSpace / 1GB), 2)
        $requiredGiB = [math]::Round([double]$Totals[$driveRoot].required_gib, 2)
        [void]$script:diskChecks.Add([ordered]@{
            purpose = 'aggregate_prewrite'
            purposes = @($Totals[$driveRoot].purposes)
            drive = $driveRoot
            required_gib = $requiredGiB
            free_gib = $freeGiB
            status = if ($freeGiB -ge $requiredGiB) { 'passed' } else { 'failed' }
        })
        if ($freeGiB -lt $requiredGiB) {
            throw "Insufficient aggregate free disk on $driveRoot (required_gib=$requiredGiB, free_gib=$freeGiB, purposes=$(@($Totals[$driveRoot].purposes) -join ','))"
        }
    }
}

function Add-AggregateDiskReserves {
    param([hashtable]$Totals, [double]$ReserveGiB)
    foreach ($driveRoot in @($Totals.Keys)) {
        $Totals[$driveRoot].required_gib = [double]$Totals[$driveRoot].required_gib + $ReserveGiB
        [void]$Totals[$driveRoot].purposes.Add('post_install_reserve')
    }
}

function Get-EnvironmentProbe {
    param(
        [string]$Python,
        [string]$Kind,
        [string]$Mode = 'Any',
        [switch]$AllowMissingModel
    )
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        return [pscustomobject]@{ ok = $false; exit_code = $null; data = $null; raw = 'python_executable_missing' }
    }
    $lockName = switch ($Kind) {
        'controller' { 'requirements-core.lock.txt' }
        'sensevoice' { if ($Mode -eq 'Gpu') { 'requirements-sensevoice-gpu.lock.txt' } else { 'requirements-sensevoice-cpu.lock.txt' } }
        'bgm-gpu' { 'requirements-bgm-gpu.lock.txt' }
        'bgm-cpu' { 'requirements-bgm-cpu.lock.txt' }
        default { throw "Unsupported environment probe kind: $Kind" }
    }
    $arguments = @('-B', $script:probeScript, '--kind', $Kind, '--spec', $script:specPath, '--lock', (Join-Path $script:repoRoot $lockName))
    if ($Kind -eq 'sensevoice') {
        $arguments += @('--mode', $Mode, '--app', (Join-Path $script:senseRoot 'app.py'))
    }
    if ($AllowMissingModel) { $arguments += '--allow-missing-model' }
    return Invoke-JsonProbe -Executable $Python -Arguments $arguments
}

function Assert-LockContract {
    param([string]$LockName)
    $lockPath = Join-Path $script:repoRoot $LockName
    $probe = Invoke-JsonProbe -Executable $script:launcher -Arguments @(
        '-B', $script:probeScript,
        '--kind', 'controller',
        '--spec', $script:specPath,
        '--lock', $lockPath,
        '--validate-lock-only'
    )
    if (-not $probe.ok) {
        $script:failureCode = if (
            $LockName -like 'requirements-sensevoice-*.lock.txt' -and
            $probe.raw -match 'has no artifact sha256 hash'
        ) { 'source_only_dependencies_require_approved_wheel_build' } else { 'environment_lock_contract_invalid' }
        throw "Artifact-hashed lock contract failed before environment creation: lock=$LockName probe=$($probe.raw)"
    }
}

function Get-RecoveryPath {
    param([string]$Base)
    $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
    $candidate = "$Base-recovery-$stamp"
    $counter = 1
    while (Test-Path -LiteralPath $candidate) {
        $candidate = "$Base-recovery-$stamp-$counter"
        $counter++
    }
    return $candidate
}

function Select-EnvironmentTarget {
    param(
        [string]$Base,
        [string]$Versioned,
        [string]$Kind,
        [string]$Mode = 'Any',
        [switch]$AllowMissingModel
    )
    $existingPaths = [System.Collections.Generic.List[string]]::new()
    $parent = Split-Path -Parent $Base
    $leaf = Split-Path -Leaf $Base
    if (Test-Path -LiteralPath $parent -PathType Container) {
        Get-ChildItem -LiteralPath $parent -Directory -Filter ($leaf + '-recovery-*') -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTimeUtc -Descending |
            ForEach-Object { [void]$existingPaths.Add($_.FullName) }
    }
    foreach ($path in @($Versioned, $Base)) { if (-not $existingPaths.Contains($path)) { [void]$existingPaths.Add($path) } }
    foreach ($path in @($existingPaths)) {
        if (-not (Test-Path -LiteralPath $path -PathType Container)) { continue }
        $python = Join-Path $path 'Scripts\python.exe'
        $probe = Get-EnvironmentProbe -Python $python -Kind $Kind -Mode $Mode -AllowMissingModel:$AllowMissingModel
        if ($probe.ok) {
            return [pscustomobject]@{ action = 'reused_ready'; path = $path; python = $python; probe = $probe.data }
        }
        [void]$script:preserved.Add([ordered]@{
            kind = $Kind
            path = $path
            reason = if ($probe.data) { @($probe.data.errors) } else { $probe.raw }
        })
    }
    foreach ($path in @($Base, $Versioned)) {
        if (-not (Test-Path -LiteralPath $path)) {
            return [pscustomobject]@{ action = 'create'; path = $path; python = (Join-Path $path 'Scripts\python.exe'); probe = $null }
        }
    }
    $recovery = Get-RecoveryPath -Base $Base
    return [pscustomobject]@{ action = 'create_recovery'; path = $recovery; python = (Join-Path $recovery 'Scripts\python.exe'); probe = $null }
}

function New-Venv {
    param([string]$Path, [double]$RequiredGiB, [string]$Purpose)
    Assert-DiskBudget -Path $Path -RequiredGiB $RequiredGiB -Purpose $Purpose
    Write-Host ("creating=" + $Path)
    Invoke-External -Executable $script:launcher -Arguments @('-m', 'venv', $Path)
    [void]$script:createdPaths.Add($Path)
    $python = Join-Path $Path 'Scripts\python.exe'
    return $python
}

function Remove-UnlockedSeedPackages {
    param([string]$Python, [string]$LockPath)
    $lockText = [IO.File]::ReadAllText($LockPath, [Text.Encoding]::UTF8)
    foreach ($package in @('setuptools', 'wheel')) {
        $pattern = '(?im)^\s*' + [regex]::Escape($package) + '=='
        if ($lockText -notmatch $pattern) {
            Invoke-External -Executable $Python -Arguments @('-m', 'pip', 'uninstall', '--yes', $package)
        }
    }
}

function Ensure-RequirementsEnvironment {
    param(
        [string]$Base,
        [string]$Versioned,
        [string]$Requirements,
        [string]$Kind,
        [object]$Selection = $null
    )
    $allowMissingModel = $Kind -like 'bgm-*'
    $selection = if ($Selection) { $Selection } else { Select-EnvironmentTarget -Base $Base -Versioned $Versioned -Kind $Kind -AllowMissingModel:$allowMissingModel }
    if ($selection.action -eq 'reused_ready') {
        if (-not $allowMissingModel -or [bool]$selection.probe.model_ready) { return $selection }
        if (-not $WarmModel) { throw 'The selected BGM environment is usable but its fixed model is missing; rerun with -WarmModel.' }
        return $selection
    }
    if ($Kind -like 'bgm-*' -and -not $WarmModel) {
        throw "A new BGM environment requires -WarmModel so the fixed model is part of the same verified deployment."
    }
    $budgetKey = if ($Kind -eq 'controller') { 'controller_create' } elseif ($Kind -eq 'bgm-gpu') { 'bgm_gpu_create' } else { 'bgm_cpu_create' }
    $python = New-Venv -Path $selection.path -RequiredGiB ([double]$script:spec.environment.disk_requirements_gib.$budgetKey) -Purpose $budgetKey
    $installArguments = @(
        '-m', 'pip', 'install',
        '--require-hashes',
        '--only-binary=:all:',
        '--index-url', 'https://pypi.org/simple',
        '--requirement', (Join-Path $script:repoRoot $Requirements)
    )
    if ($Kind -eq 'bgm-gpu') { $installArguments += @('--extra-index-url', 'https://download.pytorch.org/whl/cu124') }
    Invoke-External -Executable $python -Arguments $installArguments
    Remove-UnlockedSeedPackages -Python $python -LockPath (Join-Path $script:repoRoot $Requirements)
    $probe = Get-EnvironmentProbe -Python $python -Kind $Kind -AllowMissingModel
    if (-not $probe.ok) {
        throw "New $Kind environment failed dependency probe: $($probe.raw)"
    }
    return [pscustomobject]@{ action = $selection.action; path = $selection.path; python = $python; probe = $probe.data }
}

function Ensure-SenseVoiceEnvironment {
    param([object]$Selection = $null)
    $selection = if ($Selection) { $Selection } else {
        Select-EnvironmentTarget `
            -Base (Join-Path $script:senseRoot '.venv-sensevoice') `
            -Versioned (Join-Path $script:senseRoot '.venv-sensevoice-v3_2') `
            -Kind 'sensevoice' `
            -Mode $SenseVoiceMode `
            -AllowMissingModel
    }
    if ($selection.action -eq 'reused_ready' -and [bool]$selection.probe.model_ready) { return $selection }
    if (-not $WarmSenseVoiceModel) {
        throw 'A local SenseVoice environment without cached base/VAD models requires -WarmSenseVoiceModel.'
    }
    $modelCache = if ($env:MODELSCOPE_CACHE) { $env:MODELSCOPE_CACHE } else { Join-Path $HOME '.cache\modelscope' }
    if (-not [IO.Path]::IsPathRooted($modelCache)) { throw 'MODELSCOPE_CACHE must be an absolute path.' }
    Assert-DiskBudget -Path $modelCache -RequiredGiB ([double]$script:spec.environment.disk_requirements_gib.sensevoice_model_cache) -Purpose 'sensevoice_model_cache'
    if ($selection.action -eq 'reused_ready') {
        $python = $selection.python
        $finalAction = 'reused_and_warmed_model'
    }
    else {
        $python = New-Venv -Path $selection.path -RequiredGiB ([double]$script:spec.environment.disk_requirements_gib.sensevoice_create) -Purpose 'sensevoice_create'
        $finalAction = $selection.action
        $torchIndex = if ($SenseVoiceMode -eq 'Gpu') { 'https://download.pytorch.org/whl/cu121' } else { 'https://download.pytorch.org/whl/cpu' }
        $lockName = if ($SenseVoiceMode -eq 'Gpu') { 'requirements-sensevoice-gpu.lock.txt' } else { 'requirements-sensevoice-cpu.lock.txt' }
        $wheelhouse = Join-Path $script:repoRoot 'wheelhouse\sensevoice-cp311-win_amd64'
        if (-not (Test-Path -LiteralPath $wheelhouse -PathType Container)) {
            throw "Approved SenseVoice wheelhouse is missing: $wheelhouse"
        }
        $failureStage = 'wheelhouse_validation'
        Invoke-External -Executable $PythonLauncher -Arguments @(
            '-B', (Join-Path $script:repoRoot 'scripts\verify_sensevoice_wheelhouse.py'),
            '--repo-root', $script:repoRoot
        )
        Invoke-External -Executable $python -Arguments @(
            '-m', 'pip', 'install',
            '--require-hashes',
            '--only-binary=:all:',
            '--index-url', 'https://pypi.org/simple',
            '--extra-index-url', $torchIndex,
            '--find-links', $wheelhouse,
            '--requirement', (Join-Path $script:repoRoot $lockName)
        )
        Remove-UnlockedSeedPackages -Python $python -LockPath (Join-Path $script:repoRoot $lockName)
    }
    Invoke-External -Executable $python -Arguments @('-B', (Join-Path $script:repoRoot 'scripts\warm_sensevoice_models.py'), '--mode', $SenseVoiceMode)
    $probe = Get-EnvironmentProbe -Python $python -Kind 'sensevoice' -Mode $SenseVoiceMode
    if (-not $probe.ok) {
        throw "New SenseVoice environment failed $SenseVoiceMode probe: $($probe.raw)"
    }
    return [pscustomobject]@{ action = $finalAction; path = $selection.path; python = $python; probe = $probe.data }
}

function Complete-BgmEnvironment {
    param([object]$Environment, [string]$Kind, [string]$Model)
    $needsModelWarm = -not [bool]$Environment.probe.model_ready
    if ($Environment.action -ne 'reused_ready' -or $needsModelWarm) {
        $modelCache = if ($env:AUDIO_SEPARATOR_MODEL_DIR) { $env:AUDIO_SEPARATOR_MODEL_DIR } else { Join-Path $script:repoRoot '.cache\audio-separator-models' }
        if (-not [IO.Path]::IsPathRooted($modelCache)) { throw 'AUDIO_SEPARATOR_MODEL_DIR must be an absolute path.' }
        Assert-DiskBudget -Path $modelCache -RequiredGiB ([double]$script:spec.environment.disk_requirements_gib.bgm_model_cache) -Purpose 'bgm_model_cache'
        [IO.Directory]::CreateDirectory($modelCache) | Out-Null
        $env:AUDIO_SEPARATOR_MODEL_DIR = [IO.Path]::GetFullPath($modelCache)
        $separator = Join-Path (Split-Path -Parent $Environment.python) 'audio-separator.exe'
        Invoke-External -Executable $separator -Arguments @('--model_filename', $Model, '--download_model_only')
    }
    $probe = Get-EnvironmentProbe -Python $Environment.python -Kind $Kind
    if (-not $probe.ok) { throw "$Kind failed final package/provider/model probe: $($probe.raw)" }
    $finalAction = if ($Environment.action -eq 'reused_ready' -and $needsModelWarm) { 'reused_and_warmed_model' } else { $Environment.action }
    return [ordered]@{ action = $finalAction; path = $Environment.path; python = $Environment.python; probe = $probe.data }
}

try {
    $failureStage = 'path_validation'
    if ($attemptId -notmatch '^[0-9a-f]{32}$') { throw 'AttemptId must be a lowercase 32-character GUID without separators.' }
    $project = (Get-Item -LiteralPath $ProjectRoot).FullName
    $repoRoot = (Get-Item -LiteralPath $EnvironmentRoot).FullName
    if (-not $project.Equals($repoRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'ProjectRoot and EnvironmentRoot must resolve to the same repository path for environment onboarding.'
    }
    $senseRoot = if (Test-Path -LiteralPath $SenseVoiceRoot) { (Get-Item -LiteralPath $SenseVoiceRoot).FullName } else { $SenseVoiceRoot }
    $specPath = Join-Path $repoRoot 'workflow_spec.json'
    $probeScript = Join-Path $repoRoot 'scripts\probe_python_environment.py'
    if (-not (Test-Path -LiteralPath (Join-Path $repoRoot 'requirements-core.txt'))) {
        throw "Not a workflow repository root: requirements-core.txt is missing under $repoRoot"
    }
    if (-not (Test-Path -LiteralPath $probeScript)) { throw "Environment probe script is missing: $probeScript" }
    $spec = Get-Content -LiteralPath $specPath -Encoding UTF8 -Raw | ConvertFrom-Json

    $requestedActions = [bool]$Controller -or [bool]$SenseVoice -or ($BgmMode -ne 'None')
    if (-not $requestedActions) {
        [ordered]@{
            schema_version = '2.0'
            status = 'no_changes'
            attempt_id = $attemptId
            error_code = 'no_deployment_action'
            project_root = $project
            environment_root = $repoRoot
            next_step = 'Select at least one of -Controller, -SenseVoice, or -BgmMode Cpu/Gpu/Both after doctor identifies a missing environment.'
        } | ConvertTo-Json -Depth 6 -Compress
        exit 2
    }

    $profileModeValid = if ($SenseVoiceProfile -eq 'local') { $SenseVoiceMode -in @('Gpu', 'Cpu') } else { $SenseVoiceMode -eq 'Any' }
    if (-not $profileModeValid) { throw 'Invalid profile/mode combination: local requires Gpu/Cpu; remote requires Any.' }
    try { $requestedUri = [Uri]$SenseVoiceUrl } catch { throw 'SenseVoiceUrl must be an absolute HTTP(S) URL.' }
    if ($SenseVoiceProfile -eq 'local' -and -not $requestedUri.IsLoopback) {
        throw 'The local SenseVoice profile requires a loopback URL; use the remote profile for non-loopback services.'
    }
    if ($SenseVoiceProfile -eq 'remote' -and $SenseVoice) { throw 'Remote profile forbids local -SenseVoice deployment. Deploy only Controller/BGM and validate the authorized remote URL.' }
    if ($SenseVoice -and (-not (Test-Path -LiteralPath $senseRoot -PathType Container) -or -not (Test-Path -LiteralPath (Join-Path $senseRoot 'app.py') -PathType Leaf))) {
        throw "Local SenseVoice source root/app.py is missing: $senseRoot"
    }
    if ($SenseVoice) {
        if (-not $ModelScopeCache -and $env:MODELSCOPE_CACHE) { throw 'Ambient MODELSCOPE_CACHE is set; pass the approved absolute path explicitly with -ModelScopeCache.' }
        if (-not $ModelScopeCache) { $ModelScopeCache = Join-Path $HOME '.cache\modelscope' }
        if (-not [IO.Path]::IsPathRooted($ModelScopeCache)) { throw 'ModelScopeCache must be an absolute path.' }
        $ModelScopeCache = [IO.Path]::GetFullPath($ModelScopeCache)
        $env:MODELSCOPE_CACHE = $ModelScopeCache
    }
    if ($BgmMode -ne 'None') {
        if (-not $BgmModelCache -and $env:AUDIO_SEPARATOR_MODEL_DIR) { throw 'Ambient AUDIO_SEPARATOR_MODEL_DIR is set; pass the approved absolute path explicitly with -BgmModelCache.' }
        if (-not $BgmModelCache) { $BgmModelCache = Join-Path $repoRoot '.cache\audio-separator-models' }
        if (-not [IO.Path]::IsPathRooted($BgmModelCache)) { throw 'BgmModelCache must be an absolute path.' }
        $BgmModelCache = [IO.Path]::GetFullPath($BgmModelCache)
        $env:AUDIO_SEPARATOR_MODEL_DIR = $BgmModelCache
    }
    $architecture = [Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()
    if ($env:OS -ne 'Windows_NT' -or $architecture -notin @($spec.environment.supported_architectures)) {
        throw "Unsupported host platform or architecture: os=$($env:OS), architecture=$architecture"
    }

    $failureStage = 'lock_contract_lease'
    $requestedLocks = [System.Collections.Generic.List[string]]::new()
    if ($Controller) { [void]$requestedLocks.Add('requirements-core.lock.txt') }
    if ($SenseVoice) {
        $senseLockName = if ($SenseVoiceMode -eq 'Gpu') { 'requirements-sensevoice-gpu.lock.txt' } else { 'requirements-sensevoice-cpu.lock.txt' }
        [void]$requestedLocks.Add($senseLockName)
    }
    if ($BgmMode -in @('Gpu', 'Both')) { [void]$requestedLocks.Add('requirements-bgm-gpu.lock.txt') }
    if ($BgmMode -in @('Cpu', 'Both')) { [void]$requestedLocks.Add('requirements-bgm-cpu.lock.txt') }
    $requestedLocks = @($requestedLocks | Select-Object -Unique)
    foreach ($lockName in $requestedLocks) {
        Enter-LockFileReadLease -Path (Join-Path $repoRoot $lockName)
    }

    $failureStage = 'launcher_validation'
    $launcherCommand = Get-Command $PythonLauncher -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $launcherCommand) { throw "Python launcher not found: $PythonLauncher" }
    $launcher = $launcherCommand.Source
    $launcherProbe = Invoke-JsonProbe -Executable $launcher -Arguments @('-c', "import json,os,sys,venv; base=getattr(sys,'_base_executable',sys.executable); print(json.dumps({'status':'passed','version':sys.version.split()[0],'executable':sys.executable,'base_executable':base,'is_venv':sys.prefix!=sys.base_prefix,'base_exists':os.path.isfile(base),'valid':sys.version_info[:2]==(3,11) and sys.prefix==sys.base_prefix and os.path.isfile(base)}))")
    if (-not $launcherProbe.data -or -not [bool]$launcherProbe.data.valid) {
        throw "PythonLauncher must be a stable base Python 3.11.x executable, not an Agent/project virtual environment: $launcher"
    }
    $urlProbe = Invoke-JsonProbe -Executable $launcher -Arguments @('-B', (Join-Path $repoRoot 'scripts\sensevoice_url.py'), '--url', $SenseVoiceUrl)
    if (-not $urlProbe.ok) { throw "Invalid SenseVoiceUrl: $($urlProbe.raw)" }
    $SenseVoiceUrl = [string]$urlProbe.data.url

    $failureStage = 'lock_contract_validation'
    foreach ($lockName in $requestedLocks) {
        Assert-LockContract -LockName $lockName
    }

    $failureStage = 'deployment_lock'
    Enter-ExclusiveLock -Path (Join-Path $repoRoot '.environment-onboarding.lock')
    if ($SenseVoice) { Enter-ExclusiveLock -Path (Join-Path $senseRoot '.environment-onboarding.lock') }

    $gpuRequested = ($SenseVoice -and $SenseVoiceMode -eq 'Gpu') -or ($BgmMode -in @('Gpu', 'Both'))
    $gpuDriver = $null
    if ($gpuRequested) {
        $failureStage = 'gpu_driver_validation'
        $nvidiaSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $nvidiaSmi) { throw 'GPU deployment was requested, but nvidia-smi is not available.' }
        $driverRaw = (& $nvidiaSmi.Source --query-gpu=name,driver_version --format=csv,noheader 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -ne 0 -or -not $driverRaw) { throw "nvidia-smi GPU/driver probe failed: $driverRaw" }
        $gpuDriver = [ordered]@{ executable = $nvidiaSmi.Source; query = $driverRaw }
    }

    $failureStage = 'deployment_prewrite_plan'
    $plannedController = if ($Controller) {
        Select-EnvironmentTarget -Base (Join-Path $repoRoot '.venv-controller') -Versioned (Join-Path $repoRoot '.venv-controller-v3_2') -Kind 'controller'
    } else { $null }
    $plannedSense = if ($SenseVoice) {
        Select-EnvironmentTarget -Base (Join-Path $senseRoot '.venv-sensevoice') -Versioned (Join-Path $senseRoot '.venv-sensevoice-v3_2') -Kind 'sensevoice' -Mode $SenseVoiceMode -AllowMissingModel
    } else { $null }
    $plannedBgmGpu = if ($BgmMode -in @('Gpu', 'Both')) {
        Select-EnvironmentTarget -Base (Join-Path $repoRoot '.venv-bgm-gpu') -Versioned (Join-Path $repoRoot '.venv-bgm-gpu-v3_2') -Kind 'bgm-gpu' -AllowMissingModel
    } else { $null }
    $plannedBgmCpu = if ($BgmMode -in @('Cpu', 'Both')) {
        Select-EnvironmentTarget -Base (Join-Path $repoRoot '.venv-bgm') -Versioned (Join-Path $repoRoot '.venv-bgm-v3_2') -Kind 'bgm-cpu' -AllowMissingModel
    } else { $null }
    if ($plannedSense -and ($plannedSense.action -ne 'reused_ready' -or -not [bool]$plannedSense.probe.model_ready) -and -not $WarmSenseVoiceModel) {
        throw 'Planned local SenseVoice create/model repair requires -WarmSenseVoiceModel.'
    }
    foreach ($plannedBgm in @($plannedBgmGpu, $plannedBgmCpu)) {
        if ($plannedBgm -and ($plannedBgm.action -ne 'reused_ready' -or -not [bool]$plannedBgm.probe.model_ready) -and -not $WarmModel) {
            throw 'Planned BGM create/model repair requires -WarmModel.'
        }
    }
    $budgetTotals = @{}
    $smokePath = Join-Path $repoRoot ('.launcher-venv-smoke-' + $attemptId)
    Add-AggregateDiskBudget -Totals $budgetTotals -Path $smokePath -RequiredGiB 1 -Purpose 'launcher_venv_smoke'
    if ($plannedController -and $plannedController.action -ne 'reused_ready') {
        Add-AggregateDiskBudget -Totals $budgetTotals -Path $plannedController.path -RequiredGiB ([double]$spec.environment.disk_requirements_gib.controller_create) -Purpose 'controller_create'
    }
    if ($plannedSense) {
        if ($plannedSense.action -ne 'reused_ready') {
            Add-AggregateDiskBudget -Totals $budgetTotals -Path $plannedSense.path -RequiredGiB ([double]$spec.environment.disk_requirements_gib.sensevoice_create) -Purpose 'sensevoice_create'
        }
        if ($plannedSense.action -ne 'reused_ready' -or -not [bool]$plannedSense.probe.model_ready) {
            Add-AggregateDiskBudget -Totals $budgetTotals -Path $ModelScopeCache -RequiredGiB ([double]$spec.environment.disk_requirements_gib.sensevoice_model_cache) -Purpose 'sensevoice_model_cache'
        }
    }
    $bgmNeedsModel = $false
    foreach ($plannedBgm in @($plannedBgmGpu, $plannedBgmCpu)) {
        if ($plannedBgm -and ($plannedBgm.action -ne 'reused_ready' -or -not [bool]$plannedBgm.probe.model_ready)) { $bgmNeedsModel = $true }
    }
    if ($plannedBgmGpu -and $plannedBgmGpu.action -ne 'reused_ready') {
        Add-AggregateDiskBudget -Totals $budgetTotals -Path $plannedBgmGpu.path -RequiredGiB ([double]$spec.environment.disk_requirements_gib.bgm_gpu_create) -Purpose 'bgm_gpu_create'
    }
    if ($plannedBgmCpu -and $plannedBgmCpu.action -ne 'reused_ready') {
        Add-AggregateDiskBudget -Totals $budgetTotals -Path $plannedBgmCpu.path -RequiredGiB ([double]$spec.environment.disk_requirements_gib.bgm_cpu_create) -Purpose 'bgm_cpu_create'
    }
    if ($bgmNeedsModel) {
        Add-AggregateDiskBudget -Totals $budgetTotals -Path $BgmModelCache -RequiredGiB ([double]$spec.environment.disk_requirements_gib.bgm_model_cache) -Purpose 'bgm_model_cache'
    }
    Add-AggregateDiskReserves -Totals $budgetTotals -ReserveGiB ([double]$spec.environment.minimum_free_disk_gib)
    Assert-AggregateDiskBudgets -Totals $budgetTotals

    $failureStage = 'launcher_venv_smoke'
    $smokeFull = [IO.Path]::GetFullPath($smokePath)
    $repoPrefix = $repoRoot.TrimEnd('\') + '\'
    if (-not $smokeFull.StartsWith($repoPrefix, [StringComparison]::OrdinalIgnoreCase)) { throw 'Launcher smoke path escaped the repository root.' }
    try {
        Invoke-External -Executable $launcher -Arguments @('-m', 'venv', $smokeFull)
        $smokePython = Join-Path $smokeFull 'Scripts\python.exe'
        $smokeProbe = Invoke-JsonProbe -Executable $smokePython -Arguments @('-c', "import json,sys; print(json.dumps({'status':'passed','valid':sys.version_info[:2]==(3,11) and sys.prefix!=sys.base_prefix}))")
        if (-not $smokeProbe.ok -or -not [bool]$smokeProbe.data.valid) { throw 'Stable launcher failed disposable venv execution smoke.' }
    }
    finally {
        if (Test-Path -LiteralPath $smokeFull -PathType Container) {
            $resolvedSmoke = (Get-Item -LiteralPath $smokeFull).FullName
            if (-not $resolvedSmoke.StartsWith($repoPrefix, [StringComparison]::OrdinalIgnoreCase)) { throw 'Refusing to remove launcher smoke path outside repository root.' }
            Remove-Item -LiteralPath $resolvedSmoke -Recurse -Force
        }
    }

    $model = [string]$spec.environment.bgm_model
    if ($Controller) {
        $failureStage = 'controller_environment'
        $controllerEnvironment = Ensure-RequirementsEnvironment `
            -Base (Join-Path $repoRoot '.venv-controller') `
            -Versioned (Join-Path $repoRoot '.venv-controller-v3_2') `
            -Requirements 'requirements-core.lock.txt' `
            -Kind 'controller' `
            -Selection $plannedController
        $environments.controller = [ordered]@{
            action = $controllerEnvironment.action
            path = $controllerEnvironment.path
            python = $controllerEnvironment.python
            probe = $controllerEnvironment.probe
        }
    }
    if ($SenseVoice) {
        $failureStage = 'sensevoice_source'
        if (-not (Test-Path -LiteralPath $senseRoot -PathType Container)) { throw "SenseVoice root is missing: $senseRoot" }
        if (-not (Test-Path -LiteralPath (Join-Path $senseRoot 'app.py') -PathType Leaf)) { throw "SenseVoice app.py is missing: $senseRoot" }
        $failureStage = 'sensevoice_environment'
        $senseEnvironment = Ensure-SenseVoiceEnvironment -Selection $plannedSense
        $environments.sensevoice = [ordered]@{
            action = $senseEnvironment.action
            path = $senseEnvironment.path
            python = $senseEnvironment.python
            probe = $senseEnvironment.probe
        }
    }
    if ($BgmMode -in @('Gpu', 'Both')) {
        $failureStage = 'bgm_gpu_environment'
        $gpuEnvironment = Ensure-RequirementsEnvironment `
            -Base (Join-Path $repoRoot '.venv-bgm-gpu') `
            -Versioned (Join-Path $repoRoot '.venv-bgm-gpu-v3_2') `
            -Requirements 'requirements-bgm-gpu.lock.txt' `
            -Kind 'bgm-gpu' `
            -Selection $plannedBgmGpu
        $environments.bgm_gpu = Complete-BgmEnvironment -Environment $gpuEnvironment -Kind 'bgm-gpu' -Model $model
    }
    if ($BgmMode -in @('Cpu', 'Both')) {
        $failureStage = 'bgm_cpu_environment'
        $cpuEnvironment = Ensure-RequirementsEnvironment `
            -Base (Join-Path $repoRoot '.venv-bgm') `
            -Versioned (Join-Path $repoRoot '.venv-bgm-v3_2') `
            -Requirements 'requirements-bgm-cpu.lock.txt' `
            -Kind 'bgm-cpu' `
            -Selection $plannedBgmCpu
        $environments.bgm_cpu = Complete-BgmEnvironment -Environment $cpuEnvironment -Kind 'bgm-cpu' -Model $model
    }

    $apiProbePython = if ($environments.controller) { $environments.controller.python } elseif ($environments.sensevoice) { $environments.sensevoice.python } else { $launcher }
    $apiProbe = Invoke-JsonProbe -Executable $apiProbePython -Arguments @('-B', (Join-Path $repoRoot 'scripts\probe_sensevoice_api.py'), '--url', $SenseVoiceUrl, '--spec', $specPath)
    $nextStep = if ($apiProbe.ok) {
        'Run the strict doctor with the same SenseVoice profile, mode, and URL.'
    }
    else {
        'If using the local profile, run start_sensevoice.ps1 and wait for a passed API contract; otherwise verify the authorized remote URL. Then run strict doctor.'
    }

    [ordered]@{
        schema_version = '2.0'
        status = 'passed'
        project_root = $project
        environment_root = $repoRoot
        workflow_version = [string]$spec.workflow_version
        attempt_id = $attemptId
        launcher = [ordered]@{ executable = $launcher; base_executable = $launcherProbe.data.base_executable; version = $launcherProbe.data.version; stable_base = $true; venv_smoke = 'passed' }
        gpu_driver = $gpuDriver
        requests = [ordered]@{
            controller = [bool]$Controller
            sensevoice = [bool]$SenseVoice
            sensevoice_profile = $SenseVoiceProfile
            sensevoice_url = $SenseVoiceUrl
            modelscope_cache = if ($SenseVoice) { $ModelScopeCache } else { $null }
            bgm_model_cache = if ($BgmMode -ne 'None') { $BgmModelCache } else { $null }
            sensevoice_mode = $SenseVoiceMode
            warm_sensevoice_model = [bool]$WarmSenseVoiceModel
            bgm_mode = $BgmMode
            warm_model = [bool]$WarmModel
        }
        sensevoice_root = if ($SenseVoiceProfile -eq 'local') { $senseRoot } else { $null }
        modelscope_cache = if ($SenseVoice) { $ModelScopeCache } else { $null }
        bgm_model_cache = if ($BgmMode -ne 'None') { $BgmModelCache } else { $null }
        environments = $environments
        preserved_stale_environments = @($preserved)
        created_environment_paths = @($createdPaths)
        disk_checks = @($diskChecks)
        api_contract_ready = [bool]$apiProbe.ok
        api_probe = $apiProbe.data
        next_step = $nextStep
    } | ConvertTo-Json -Depth 12 -Compress
}
catch {
    $blocked = $failureStage -eq 'deployment_lock'
    [ordered]@{
        schema_version = '2.0'
        status = if ($blocked) { 'blocked' } else { 'failed' }
        attempt_id = $attemptId
        failure_stage = $failureStage
        error_code = if ($blocked) { 'environment_deployment_locked' } else { $failureCode }
        error = $_.Exception.Message
        environments = $environments
        preserved_stale_environments = @($preserved)
        created_environment_paths = @($createdPaths)
        disk_checks = @($diskChecks)
        next_step = 'Keep every existing environment. Correct only the reported failure stage, then rerun that requested deployment mode.'
    } | ConvertTo-Json -Depth 12 -Compress
    $processExitCode = if ($blocked) { 3 } else { 1 }
}
finally {
    Exit-DeploymentLocks
    Exit-LockFileReadLeases
}
if ($processExitCode -ne 0) {
    exit $processExitCode
}
