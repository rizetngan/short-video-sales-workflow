[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$EnvironmentRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$RequireBgm,
    [switch]$RequireSenseVoice,
    [ValidateSet('local', 'remote')]
    [string]$SenseVoiceProfile = 'local',
    [string]$SenseVoiceRoot = '',
    [ValidateSet('Gpu')]
    [string]$SenseVoiceMode = 'Gpu',
    [string]$SenseVoiceUrl = 'http://127.0.0.1:7860',
    [string]$ModelScopeCache = '',
    [string]$BgmModelCache = '',
    [ValidateSet('Gpu')]
    [string]$BgmMode = 'Gpu',
    [string]$AttemptId = '',
    [switch]$NoWriteProbe,
    [switch]$AllowSystemPython,
    [switch]$PortableGpu
)

$ErrorActionPreference = 'Stop'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
if (-not $SenseVoiceRoot) {
    $SenseVoiceRoot = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'SenseVoice'
}
$checks = [System.Collections.Generic.List[object]]::new()

function Add-Check {
    param(
        [string]$Name,
        [ValidateSet('pass', 'warn', 'fail', 'skip')][string]$Status,
        [object]$Detail
    )
    [void]$script:checks.Add([ordered]@{ name = $Name; status = $Status; detail = $Detail })
}

function Get-Sha256File {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (Get-Command -Name Get-FileHash -ErrorAction SilentlyContinue) {
        return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    try {
        $stream = [System.IO.File]::OpenRead($Path)
        try {
            return ([BitConverter]::ToString($sha256.ComputeHash($stream))).Replace('-', '').ToLowerInvariant()
        }
        finally {
            $stream.Dispose()
        }
    }
    finally {
        $sha256.Dispose()
    }
}

function Invoke-JsonProbe {
    param([string]$Executable, [string[]]$Arguments)
    if (-not $Executable -or -not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
        return [pscustomobject]@{ ok = $false; exit_code = $null; data = $null; raw = 'executable_missing' }
    }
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

function Get-EnvironmentProbe {
    param([string]$Python, [string]$Kind, [string]$Mode = 'Any', [switch]$LoadModel)
    $lockName = switch ($Kind) {
        'controller' { 'requirements-core.lock.txt' }
        'sensevoice' { if ($Mode -eq 'Gpu') { 'requirements-sensevoice-gpu.lock.txt' } else { 'requirements-sensevoice-cpu.lock.txt' } }
        'bgm-gpu' { 'requirements-bgm-gpu.lock.txt' }
        'bgm-cpu' { 'requirements-bgm-cpu.lock.txt' }
        default { throw "Unsupported environment probe kind: $Kind" }
    }
    $arguments = @('-B', $script:environmentProbe, '--kind', $Kind, '--spec', $script:specPath)
    if (-not $script:PortableGpu) { $arguments += @('--lock', (Join-Path $script:repoRoot $lockName)) }
    if ($Kind -eq 'sensevoice') {
        $arguments += @('--mode', $Mode, '--app', (Join-Path $script:senseRoot 'app.py'))
    }
    if ($NoWriteProbe) { $arguments += '--read-only' }
    if ($LoadModel -and -not $NoWriteProbe) { $arguments += '--load-model' }
    return Invoke-JsonProbe -Executable $Python -Arguments $arguments
}

function Get-EnvironmentCandidates {
    param([string]$Base, [string]$Versioned)
    $paths = [System.Collections.Generic.List[string]]::new()
    $parent = Split-Path -Parent $Base
    $leaf = Split-Path -Leaf $Base
    if (Test-Path -LiteralPath $parent -PathType Container) {
        Get-ChildItem -LiteralPath $parent -Directory -Filter ($leaf + '-recovery-*') -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTimeUtc -Descending |
            ForEach-Object { [void]$paths.Add((Join-Path $_.FullName 'Scripts\python.exe')) }
    }
    foreach ($path in @($Versioned, $Base)) {
        $python = Join-Path $path 'Scripts\python.exe'
        if (-not $paths.Contains($python)) { [void]$paths.Add($python) }
    }
    return @($paths)
}

function Select-ReadyEnvironment {
    param([string[]]$Candidates, [string]$Kind, [string]$Mode = 'Any', [switch]$LoadModel)
    $rejected = [System.Collections.Generic.List[object]]::new()
    $provisional = $null
    foreach ($candidate in $Candidates) {
        if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            continue
        }
        $probe = Get-EnvironmentProbe -Python $candidate -Kind $Kind -Mode $Mode -LoadModel:$LoadModel
        if ($probe.ok) {
            return [pscustomobject]@{ ready = $true; provisional = $false; python = $candidate; probe = $probe.data; rejected = @($rejected) }
        }
        if ($NoWriteProbe -and $probe.data -and $probe.data.status -eq 'provisional' -and -not $provisional) {
            $provisional = [pscustomobject]@{ python = $candidate; probe = $probe.data }
            continue
        }
        [void]$rejected.Add([ordered]@{
            python = $candidate
            exit_code = $probe.exit_code
            errors = if ($probe.data) { @($probe.data.errors) } else { @($probe.raw) }
        })
    }
    if ($provisional) {
        return [pscustomobject]@{ ready = $false; provisional = $true; python = $provisional.python; probe = $provisional.probe; rejected = @($rejected) }
    }
    return [pscustomobject]@{ ready = $false; provisional = $false; python = $null; probe = $null; rejected = @($rejected) }
}

function Test-WritableDirectory {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        return [pscustomobject]@{ status = 'fail'; detail = 'directory_missing' }
    }
    if ($NoWriteProbe) {
        return [pscustomobject]@{ status = 'skip'; detail = 'true_read_only_baseline; run strict doctor without -NoWriteProbe for final acceptance' }
    }
    $probe = Join-Path $Path ('.doctor-write-' + [guid]::NewGuid().ToString('N'))
    try {
        [IO.File]::WriteAllText($probe, 'doctor', [Text.UTF8Encoding]::new($false))
        Remove-Item -LiteralPath $probe -Force
        return [pscustomobject]@{ status = 'pass'; detail = 'write_delete_ok' }
    }
    catch {
        if (Test-Path -LiteralPath $probe) {
            try { Remove-Item -LiteralPath $probe -Force } catch { }
        }
        return [pscustomobject]@{ status = 'fail'; detail = $_.Exception.Message }
    }
}

function Get-DiskDetails {
    param([object[]]$Targets, [double]$MinimumGiB)
    try {
        $drives = @{}
        foreach ($target in $Targets) {
            $fullPath = [IO.Path]::GetFullPath([string]$target.path)
            $driveRoot = [IO.Path]::GetPathRoot($fullPath)
            if (-not $driveRoot) { throw "Cannot determine drive for $($target.path)" }
            $key = $driveRoot.ToUpperInvariant()
            if (-not $drives.ContainsKey($key)) {
                $drive = [IO.DriveInfo]::new($driveRoot)
                $drives[$key] = [ordered]@{
                    drive = $driveRoot
                    free_gib = [math]::Round(([double]$drive.AvailableFreeSpace / 1GB), 2)
                    required_gib = $MinimumGiB
                }
            }
        }
        $details = @($drives.Values | Sort-Object { $_.drive })
        return [pscustomobject]@{
            status = if (@($details | Where-Object { $_.free_gib -lt $_.required_gib }).Count -eq 0) { 'pass' } else { 'fail' }
            detail = [ordered]@{ drives = $details }
        }
    }
    catch {
        return [pscustomobject]@{ status = 'warn'; detail = $_.Exception.Message }
    }
}

function Get-ListenerDetail {
    param([int]$Port)
    try {
        $listener = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction Stop | Select-Object -First 1
        if (-not $listener) { return $null }
        return [pscustomobject]@{ process_id = [int]$listener.OwningProcess; local_port = [int]$Port }
    }
    catch { return $null }
}

function Test-ProcessBelongsToAttempt {
    param([int]$RootProcessId, [int]$CandidateProcessId)
    if ($RootProcessId -eq $CandidateProcessId) { return $true }
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    $parents = @{}
    foreach ($item in $all) { $parents[[int]$item.ProcessId] = [int]$item.ParentProcessId }
    $current = $CandidateProcessId
    for ($i = 0; $i -lt 32; $i++) {
        if (-not $parents.ContainsKey($current)) { return $false }
        $current = $parents[$current]
        if ($current -eq $RootProcessId) { return $true }
    }
    return $false
}

function Stop-ProcessTree {
    param([int]$RootProcessId)
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    $ids = [System.Collections.Generic.HashSet[int]]::new()
    [void]$ids.Add($RootProcessId)
    $changed = $true
    while ($changed) {
        $changed = $false
        foreach ($item in $all) {
            if ($ids.Contains([int]$item.ParentProcessId) -and $ids.Add([int]$item.ProcessId)) { $changed = $true }
        }
    }
    foreach ($id in @($ids | Sort-Object -Descending)) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
}

function Invoke-LocalSenseVoiceSmoke {
    param([string]$Python, [string]$Mode)
    if ($NoWriteProbe) {
        return [pscustomobject]@{ status = 'skip'; detail = 'read_only_baseline_defers_local_service_start_stop_smoke' }
    }
    if (-not $Python) { return [pscustomobject]@{ status = 'fail'; detail = 'sensevoice_python_missing' } }
    $runner = Join-Path $script:repoRoot 'scripts\run_sensevoice_service.py'
    if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) { return [pscustomobject]@{ status = 'fail'; detail = "runner_missing:$runner" } }
    $tcp = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $tcp.Start()
    $port = ([Net.IPEndPoint]$tcp.LocalEndpoint).Port
    $tcp.Stop()
    $smokeRoot = Join-Path $script:repoRoot ('.doctor-sensevoice-smoke-' + [guid]::NewGuid().ToString('N'))
    $repoPrefix = $script:repoRoot.TrimEnd('\') + '\'
    $smokeFull = [IO.Path]::GetFullPath($smokeRoot)
    if (-not $smokeFull.StartsWith($repoPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        return [pscustomobject]@{ status = 'fail'; detail = 'smoke_path_escaped_repository' }
    }
    $process = $null
    $result = [pscustomobject]@{ status = 'fail'; detail = 'local_service_smoke_not_started' }
    $cleanupErrors = [System.Collections.Generic.List[string]]::new()
    $stoppedConfirmed = $false
    try {
        [IO.Directory]::CreateDirectory($smokeFull) | Out-Null
        $configPath = Join-Path $smokeFull 'service.json'
        $stdoutPath = Join-Path $smokeFull 'stdout.log'
        $stderrPath = Join-Path $smokeFull 'stderr.log'
        $config = [ordered]@{ sensevoice_root = $script:senseRoot; server_name = '127.0.0.1'; server_port = $port; mode = $Mode } | ConvertTo-Json -Compress
        [IO.File]::WriteAllText($configPath, $config, [Text.UTF8Encoding]::new($false))
        $process = Start-Process -FilePath $Python -ArgumentList @('-B', $runner, '--config', $configPath) -WorkingDirectory ([System.IO.Path]::GetTempPath()) -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath -WindowStyle Hidden -PassThru
        $deadline = [DateTime]::UtcNow.AddSeconds(300)
        while ([DateTime]::UtcNow -lt $deadline) {
            Start-Sleep -Milliseconds 1000
            $process.Refresh()
            if ($process.HasExited) {
                $stderr = if (Test-Path -LiteralPath $stderrPath) { (Get-Content -LiteralPath $stderrPath -Encoding UTF8 -Raw) } else { '' }
                $result = [pscustomobject]@{ status = 'fail'; detail = "smoke_process_exit:$($process.ExitCode):$stderr" }
                break
            }
            $probe = Invoke-JsonProbe -Executable $Python -Arguments @('-B', $script:apiProbeScript, '--url', "http://127.0.0.1:$port", '--spec', $script:specPath)
            if ($probe.ok) {
                $listener = Get-ListenerDetail -Port $port
                if (-not $listener -or -not (Test-ProcessBelongsToAttempt -RootProcessId $process.Id -CandidateProcessId ([int]$listener.process_id))) {
                    $result = [pscustomobject]@{ status = 'fail'; detail = 'smoke_listener_pid_mismatch' }
                    break
                }
                $result = [pscustomobject]@{ status = 'pass'; detail = [ordered]@{ process_id = $process.Id; port = $port; api_contract_sha256 = $probe.data.contract_sha256; preload_model = $true; stopped_by_doctor = $false } }
                break
            }
        }
        if ($result.detail -eq 'local_service_smoke_not_started') {
            $result = [pscustomobject]@{ status = 'fail'; detail = 'local_service_smoke_timeout' }
        }
    }
    catch {
        $result = [pscustomobject]@{ status = 'fail'; detail = ('local_service_smoke_exception:' + $_.Exception.Message) }
    }
    finally {
        if ($process) {
            try {
                $process.Refresh()
                Stop-ProcessTree -RootProcessId $process.Id
                if (-not $process.WaitForExit(10000)) { throw "process_did_not_exit:$($process.Id)" }
                $process.Refresh()
                if (-not $process.HasExited) { throw "process_still_running:$($process.Id)" }
                $stoppedConfirmed = $true
            }
            catch { [void]$cleanupErrors.Add(('process_cleanup_failed:' + $_.Exception.Message)) }
        }
        else { $stoppedConfirmed = $true }
        $listenerAfter = Get-ListenerDetail -Port $port
        if ($listenerAfter) {
            $listenerProcess = Get-CimInstance Win32_Process -Filter ("ProcessId = " + [int]$listenerAfter.process_id) -ErrorAction SilentlyContinue
            if ($listenerProcess -and $listenerProcess.CommandLine -like ("*" + $smokeFull + "*")) {
                Stop-Process -Id ([int]$listenerAfter.process_id) -Force -ErrorAction SilentlyContinue
                Start-Sleep -Milliseconds 250
            }
        }
        $listenerAfter = Get-ListenerDetail -Port $port
        if ($listenerAfter) { [void]$cleanupErrors.Add("listener_still_present:$($listenerAfter.process_id):$port") }
        if ($stoppedConfirmed -and -not $listenerAfter -and $result.status -eq 'pass') {
            $result.detail.stopped_by_doctor = $true
        }
        if ($stoppedConfirmed -and -not $listenerAfter -and (Test-Path -LiteralPath $smokeFull -PathType Container)) {
            try {
                $resolved = (Resolve-Path -LiteralPath $smokeFull).ProviderPath
                if (-not $resolved.StartsWith($repoPrefix, [StringComparison]::OrdinalIgnoreCase)) { throw 'cleanup_path_escaped_repository' }
                Remove-Item -LiteralPath $resolved -Recurse -Force
                if (Test-Path -LiteralPath $resolved) { throw 'smoke_directory_still_exists' }
            }
            catch { [void]$cleanupErrors.Add(('directory_cleanup_failed:' + $_.Exception.Message)) }
        }
        if ($cleanupErrors.Count -gt 0) {
            $result = [pscustomobject]@{ status = 'fail'; detail = [ordered]@{ reason = 'local_service_cleanup_failed'; service_result = $result.detail; cleanup_errors = @($cleanupErrors); smoke_root = $smokeFull } }
        }
    }
    return $result
}

try {
    $formalAttempt = [bool]($RequireSenseVoice -and $RequireBgm)
    if ($AttemptId -and $AttemptId -notmatch '^[0-9a-f]{32}$') {
        throw 'AttemptId must be a lowercase 32-character GUID without separators.'
    }
    if ($formalAttempt -and -not $AttemptId) {
        throw 'AttemptId is required when both RequireSenseVoice and RequireBgm are enabled.'
    }
    $repoRoot = (Get-Item -LiteralPath $EnvironmentRoot).FullName
    $project = (Get-Item -LiteralPath $ProjectRoot).FullName
    if (-not $project.Equals($repoRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'ProjectRoot and EnvironmentRoot must resolve to the same repository path for environment onboarding.'
    }
    if ($PortableGpu) {
        $portableRoot = Join-Path $repoRoot 'portable'
        $portableRuntime = Join-Path $portableRoot ('runtime\' + $env:COMPUTERNAME.ToLowerInvariant())
        $portableSeed = Join-Path $portableRoot 'env-seeds'
        $SenseVoiceRoot = Join-Path $portableRoot 'source\SenseVoice'
        $ModelScopeCache = Join-Path $portableRoot 'models\modelscope'
        $BgmModelCache = Join-Path $portableRoot 'models\audio-separator'
        $env:PORTABLE_GPU_PROFILE = '1'
        $env:PATH = (Join-Path $portableRoot 'tools\ffmpeg\bin') + ';' + $env:PATH
    }
    $senseRoot = if (Test-Path -LiteralPath $SenseVoiceRoot) { (Get-Item -LiteralPath $SenseVoiceRoot).FullName } else { $SenseVoiceRoot }
    $specPath = Join-Path $repoRoot 'workflow_spec.json'
    $environmentProbe = Join-Path $repoRoot 'scripts\probe_python_environment.py'
    $apiProbeScript = Join-Path $repoRoot 'scripts\probe_sensevoice_api.py'
    $clientProbeScript = Join-Path $repoRoot 'scripts\probe_gradio_client.py'
    if (-not (Test-Path -LiteralPath $specPath -PathType Leaf)) { throw "workflow_spec.json is missing: $specPath" }
    if (-not (Test-Path -LiteralPath $environmentProbe -PathType Leaf)) { throw "Environment probe is missing: $environmentProbe" }
    if (-not (Test-Path -LiteralPath $apiProbeScript -PathType Leaf)) { throw "API probe is missing: $apiProbeScript" }
    if (-not (Test-Path -LiteralPath $clientProbeScript -PathType Leaf)) { throw "Client probe is missing: $clientProbeScript" }
    $spec = Get-Content -LiteralPath $specPath -Encoding UTF8 -Raw | ConvertFrom-Json
    try { $requestedUri = [Uri]$SenseVoiceUrl } catch { throw 'SenseVoiceUrl must be an absolute HTTP(S) URL.' }
    if (-not $requestedUri.IsAbsoluteUri -or $requestedUri.Scheme -notin @('http', 'https') -or $requestedUri.UserInfo -or $requestedUri.Query -or $requestedUri.Fragment) {
        throw 'SenseVoiceUrl must be an absolute credential-free HTTP(S) base URL without query or fragment.'
    }
    if ($SenseVoiceProfile -eq 'local' -and -not $requestedUri.IsLoopback) {
        throw 'The local SenseVoice profile requires a loopback URL; use the remote profile for non-loopback services.'
    }
    $specHash = Get-Sha256File -Path $specPath
    if ($SenseVoiceProfile -eq 'local') {
        if (-not $ModelScopeCache -and $env:MODELSCOPE_CACHE) { throw 'Ambient MODELSCOPE_CACHE is set; pass the approved absolute path explicitly with -ModelScopeCache.' }
        if (-not $ModelScopeCache) { $ModelScopeCache = Join-Path $HOME '.cache\modelscope' }
        if (-not [IO.Path]::IsPathRooted($ModelScopeCache)) { throw 'ModelScopeCache must be an absolute path.' }
        $ModelScopeCache = [IO.Path]::GetFullPath($ModelScopeCache)
        $env:MODELSCOPE_CACHE = $ModelScopeCache
    }
    if (-not $BgmModelCache -and $env:AUDIO_SEPARATOR_MODEL_DIR) { throw 'Ambient AUDIO_SEPARATOR_MODEL_DIR is set; pass the approved absolute path explicitly with -BgmModelCache.' }
    if (-not $BgmModelCache) { $BgmModelCache = Join-Path $repoRoot '.cache\audio-separator-models' }
    if (-not [IO.Path]::IsPathRooted($BgmModelCache)) { throw 'BgmModelCache must be an absolute path.' }
    $BgmModelCache = [IO.Path]::GetFullPath($BgmModelCache)
    $env:AUDIO_SEPARATOR_MODEL_DIR = $BgmModelCache

    Add-Check -Name 'project_root' -Status 'pass' -Detail $project
    Add-Check -Name 'workflow_contract' -Status 'pass' -Detail ([ordered]@{
        workflow_version = [string]$spec.workflow_version
        schema_version = [string]$spec.schema_version
        workflow_spec_sha256 = $specHash
    })
    $profileModeValid = if ($SenseVoiceProfile -eq 'local') { $SenseVoiceMode -in @('Gpu', 'Cpu') } else { $SenseVoiceMode -eq 'Any' }
    Add-Check -Name 'sensevoice_profile_mode' -Status $(if ($profileModeValid) { 'pass' } elseif ($RequireSenseVoice) { 'fail' } else { 'skip' }) -Detail ([ordered]@{
        profile = $SenseVoiceProfile
        mode = $SenseVoiceMode
        rule = 'local requires Gpu/Cpu; remote requires Any'
    })
    if (-not $profileModeValid) { throw 'Invalid profile/mode combination: local requires Gpu/Cpu; remote requires Any.' }
    $osIsWindows = $env:OS -eq 'Windows_NT'
    $powerShellSupported = $PSVersionTable.PSVersion -ge [version]'5.1'
    $architecture = try { [Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString() } catch { $env:PROCESSOR_ARCHITECTURE }
    $supportedArchitectures = @($spec.environment.supported_architectures)
    $architectureSupported = $architecture -in $supportedArchitectures
    Add-Check -Name 'host_platform' -Status $(if ($osIsWindows -and $powerShellSupported -and $architectureSupported) { 'pass' } else { 'fail' }) -Detail ([ordered]@{
        os = $env:OS
        architecture = $architecture
        powershell_version = $PSVersionTable.PSVersion.ToString()
        supported_architectures = $supportedArchitectures
        supported = [bool]($osIsWindows -and $powerShellSupported -and $architectureSupported)
    })
    $diskTargets = [System.Collections.Generic.List[object]]::new()
    [void]$diskTargets.Add([ordered]@{ purpose = 'project_root'; path = $repoRoot })
    if ($SenseVoiceProfile -eq 'local') {
        [void]$diskTargets.Add([ordered]@{ purpose = 'sensevoice_root'; path = $senseRoot })
        [void]$diskTargets.Add([ordered]@{ purpose = 'modelscope_cache'; path = $ModelScopeCache })
    }
    if ($RequireBgm) {
        [void]$diskTargets.Add([ordered]@{ purpose = 'bgm_model_cache'; path = $BgmModelCache })
    }
    $disk = Get-DiskDetails -Targets @($diskTargets) -MinimumGiB ([double]$spec.environment.minimum_free_disk_gib)
    Add-Check -Name 'disk_space' -Status $disk.status -Detail $disk.detail

    $controllerCandidates = Get-EnvironmentCandidates `
        -Base (Join-Path $repoRoot '.venv-controller') `
        -Versioned (Join-Path $repoRoot '.venv-controller-v3_2')
    if ($PortableGpu) { $controllerCandidates = @((Join-Path $portableRuntime 'controller\Scripts\python.exe'), (Join-Path $portableSeed 'controller\Scripts\python.exe')) + $controllerCandidates }
    $controller = Select-ReadyEnvironment -Candidates $controllerCandidates -Kind 'controller'
    if (-not $controller.ready -and $AllowSystemPython) {
        $systemCommand = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($systemCommand) {
            $systemProbe = Get-EnvironmentProbe -Python $systemCommand.Source -Kind 'controller'
            if ($systemProbe.ok) {
                $controller = [pscustomobject]@{ ready = $true; provisional = $false; python = $systemCommand.Source; probe = $systemProbe.data; rejected = $controller.rejected }
            }
        }
    }
    Add-Check -Name 'controller_environment' -Status $(if ($controller.ready) { 'pass' } elseif ($controller.provisional) { 'warn' } else { 'fail' }) -Detail ([ordered]@{
        selected_python = $controller.python
        probe = $controller.probe
        rejected_candidates = @($controller.rejected)
        system_python_allowed = [bool]$AllowSystemPython
    })

    $sense = [pscustomobject]@{ ready = $false; provisional = $false; python = $null; probe = $null; rejected = @() }
    if ($SenseVoiceProfile -eq 'local') {
        $senseApp = Join-Path $senseRoot 'app.py'
        $senseSourceReady = Test-Path -LiteralPath $senseApp -PathType Leaf
        Add-Check -Name 'sensevoice_source' -Status $(if ($senseSourceReady) { 'pass' } elseif ($RequireSenseVoice) { 'fail' } else { 'skip' }) -Detail $senseApp
        $senseCandidates = Get-EnvironmentCandidates `
            -Base (Join-Path $senseRoot '.venv-sensevoice') `
            -Versioned (Join-Path $senseRoot '.venv-sensevoice-v3_2')
        if ($PortableGpu) { $senseCandidates = @((Join-Path $portableRuntime 'sensevoice-gpu\Scripts\python.exe'), (Join-Path $portableSeed 'sensevoice-gpu\Scripts\python.exe')) + $senseCandidates }
        $sense = Select-ReadyEnvironment -Candidates $senseCandidates -Kind 'sensevoice' -Mode $SenseVoiceMode
        Add-Check -Name 'sensevoice_environment' -Status $(if ($sense.ready) { 'pass' } elseif ($sense.provisional) { 'warn' } elseif ($RequireSenseVoice) { 'fail' } else { 'skip' }) -Detail ([ordered]@{
            profile = $SenseVoiceProfile
            requested_mode = $SenseVoiceMode
            selected_python = $sense.python
            probe = $sense.probe
            rejected_candidates = @($sense.rejected)
        })
        $senseSmoke = Invoke-LocalSenseVoiceSmoke -Python $sense.python -Mode $SenseVoiceMode
        Add-Check -Name 'sensevoice_local_service_smoke' -Status $senseSmoke.status -Detail $senseSmoke.detail
    }
    else {
        Add-Check -Name 'sensevoice_source' -Status 'skip' -Detail 'remote_profile'
        Add-Check -Name 'sensevoice_environment' -Status 'skip' -Detail ([ordered]@{ profile = 'remote'; local_runtime_required = $false })
        Add-Check -Name 'sensevoice_local_service_smoke' -Status 'skip' -Detail 'remote_profile'
    }

    $apiProbePython = if ($controller.ready -or $controller.provisional) { $controller.python } elseif ($sense.ready -or $sense.provisional) { $sense.python } else {
        $system = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($system) { $system.Source } else { $null }
    }
    $urlProbeScript = Join-Path $repoRoot 'scripts\sensevoice_url.py'
    $urlProbe = if ($apiProbePython) { Invoke-JsonProbe -Executable $apiProbePython -Arguments @('-B', $urlProbeScript, '--url', $SenseVoiceUrl) } else { $null }
    if (-not $urlProbe -or -not $urlProbe.ok) { throw "SenseVoiceUrl normalization failed: $(if ($urlProbe) { $urlProbe.raw } else { 'no_python' })" }
    $SenseVoiceUrl = [string]$urlProbe.data.url
    $apiProbe = if ($apiProbePython) {
        Invoke-JsonProbe -Executable $apiProbePython -Arguments @('-B', $apiProbeScript, '--url', $SenseVoiceUrl, '--spec', $specPath)
    }
    else {
        [pscustomobject]@{ ok = $false; exit_code = $null; data = $null; raw = 'no_python_available_for_api_probe' }
    }
    $apiStatus = if ($apiProbe.ok) { 'pass' } elseif ($RequireSenseVoice) { 'fail' } else { 'skip' }
    Add-Check -Name 'sensevoice_api_contract' -Status $apiStatus -Detail $(if ($apiProbe.data) { $apiProbe.data } else { $apiProbe.raw })
    if ($NoWriteProbe) {
        Add-Check -Name 'gradio_client_handshake' -Status 'skip' -Detail 'read_only_baseline_defers_third_party_client_import'
    }
    elseif ($controller.ready -and $apiProbe.ok) {
        $clientProbe = Invoke-JsonProbe -Executable $controller.python -Arguments @('-B', $clientProbeScript, '--url', $SenseVoiceUrl, '--api-name', [string]$spec.environment.sensevoice.api_name)
        Add-Check -Name 'gradio_client_handshake' -Status $(if ($clientProbe.ok) { 'pass' } else { 'fail' }) -Detail $(if ($clientProbe.data) { $clientProbe.data } else { $clientProbe.raw })
    }
    else {
        Add-Check -Name 'gradio_client_handshake' -Status $(if ($RequireSenseVoice) { 'fail' } else { 'skip' }) -Detail 'controller_or_api_not_ready'
    }

    $ffmpegCommand = Get-Command ffmpeg -ErrorAction SilentlyContinue | Select-Object -First 1
    $ffprobeCommand = Get-Command ffprobe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $ffmpegCommand) {
        Add-Check -Name 'ffmpeg_encoders' -Status 'fail' -Detail 'ffmpeg_not_on_PATH'
    }
    else {
        $encoders = (& $ffmpegCommand.Source -hide_banner -encoders 2>&1 | Out-String)
        $libx264 = [bool]($encoders -match '(?im)\blibx264\b')
        $aac = [bool]($encoders -match '(?im)\baac\b')
        Add-Check -Name 'ffmpeg_encoders' -Status $(if ($libx264 -and $aac) { 'pass' } else { 'fail' }) -Detail ([ordered]@{
            executable = $ffmpegCommand.Source
            required = @($spec.environment.ffmpeg_required_encoders)
            libx264 = $libx264
            aac = $aac
        })
    }
    Add-Check -Name 'ffprobe' -Status $(if ($ffprobeCommand) { 'pass' } else { 'fail' }) -Detail $(if ($ffprobeCommand) { $ffprobeCommand.Source } else { 'ffprobe_not_on_PATH' })

    $projectWrite = Test-WritableDirectory -Path $project
    Add-Check -Name 'project_root_write' -Status $projectWrite.status -Detail $projectWrite.detail
    if ($SenseVoiceProfile -eq 'local') {
        if (Test-Path -LiteralPath $senseRoot -PathType Container) {
            $senseWrite = Test-WritableDirectory -Path $senseRoot
            Add-Check -Name 'sensevoice_root_write' -Status $senseWrite.status -Detail $senseWrite.detail
        }
        else {
            Add-Check -Name 'sensevoice_root_write' -Status $(if ($RequireSenseVoice) { 'fail' } else { 'skip' }) -Detail 'directory_missing'
        }
    }
    else {
        Add-Check -Name 'sensevoice_root_write' -Status 'skip' -Detail 'remote_profile'
    }

    $gpu = Select-ReadyEnvironment -Candidates $(Get-EnvironmentCandidates `
        -Base (Join-Path $repoRoot '.venv-bgm-gpu') `
        -Versioned (Join-Path $repoRoot '.venv-bgm-gpu-v3_2')) -Kind 'bgm-gpu' -LoadModel
    if ($PortableGpu) {
        $gpuCandidates = @((Join-Path $portableRuntime 'bgm-gpu\Scripts\python.exe'), (Join-Path $portableSeed 'bgm-gpu\Scripts\python.exe')) + (Get-EnvironmentCandidates -Base (Join-Path $repoRoot '.venv-bgm-gpu') -Versioned (Join-Path $repoRoot '.venv-bgm-gpu-v3_2'))
        $gpu = Select-ReadyEnvironment -Candidates $gpuCandidates -Kind 'bgm-gpu' -LoadModel
    }
    $cpu = Select-ReadyEnvironment -Candidates $(Get-EnvironmentCandidates `
        -Base (Join-Path $repoRoot '.venv-bgm') `
        -Versioned (Join-Path $repoRoot '.venv-bgm-v3_2')) -Kind 'bgm-cpu' -LoadModel:$($BgmMode -in @('Cpu', 'Both') -or -not $gpu.ready)
    $gpuRequired = $RequireBgm -and $BgmMode -in @('Gpu', 'Both')
    $cpuRequired = $RequireBgm -and $BgmMode -in @('Cpu', 'Both')
    $gpuSelected = $BgmMode -in @('Any', 'Gpu', 'Both')
    $cpuSelected = $BgmMode -in @('Any', 'Cpu', 'Both')
    if (-not $gpuSelected) {
        Add-Check -Name 'bgm_gpu' -Status 'skip' -Detail ([ordered]@{ reason = 'not_requested'; rejected_candidates = @($gpu.rejected) })
    }
    elseif ($gpu.ready) {
        Add-Check -Name 'bgm_gpu' -Status 'pass' -Detail ([ordered]@{ selected_python = $gpu.python; probe = $gpu.probe; rejected_candidates = @($gpu.rejected) })
    }
    elseif ($gpu.provisional) {
        Add-Check -Name 'bgm_gpu' -Status 'warn' -Detail ([ordered]@{ reason = 'read_only_provisional'; selected_python = $gpu.python; probe = $gpu.probe; rejected_candidates = @($gpu.rejected) })
    }
    elseif ($BgmMode -eq 'Any' -and $cpu.ready) {
        Add-Check -Name 'bgm_gpu' -Status 'skip' -Detail ([ordered]@{ reason = 'cpu_ready_gpu_optional'; rejected_candidates = @($gpu.rejected) })
    }
    else {
        Add-Check -Name 'bgm_gpu' -Status $(if ($gpuRequired) { 'fail' } else { 'skip' }) -Detail ([ordered]@{ rejected_candidates = @($gpu.rejected) })
    }
    if (-not $cpuSelected) {
        Add-Check -Name 'bgm_cpu' -Status 'skip' -Detail ([ordered]@{ reason = 'not_requested'; rejected_candidates = @($cpu.rejected) })
    }
    elseif ($cpu.ready) {
        Add-Check -Name 'bgm_cpu' -Status 'pass' -Detail ([ordered]@{ selected_python = $cpu.python; probe = $cpu.probe; rejected_candidates = @($cpu.rejected) })
    }
    elseif ($cpu.provisional) {
        Add-Check -Name 'bgm_cpu' -Status 'warn' -Detail ([ordered]@{ reason = 'read_only_provisional'; selected_python = $cpu.python; probe = $cpu.probe; rejected_candidates = @($cpu.rejected) })
    }
    elseif ($BgmMode -eq 'Any' -and $gpu.ready) {
        Add-Check -Name 'bgm_cpu' -Status 'skip' -Detail ([ordered]@{ reason = 'gpu_ready_cpu_optional'; rejected_candidates = @($cpu.rejected) })
    }
    else {
        Add-Check -Name 'bgm_cpu' -Status $(if ($cpuRequired) { 'fail' } else { 'skip' }) -Detail ([ordered]@{ rejected_candidates = @($cpu.rejected) })
    }
    $bgmReady = switch ($BgmMode) {
        'Gpu' { $gpu.ready }
        'Cpu' { $cpu.ready }
        'Both' { $gpu.ready -and $cpu.ready }
        default { $gpu.ready -or $cpu.ready }
    }
    $bgmProvisional = switch ($BgmMode) {
        'Gpu' { $gpu.provisional }
        'Cpu' { $cpu.provisional }
        'Both' { $gpu.provisional -or $cpu.provisional }
        default { $gpu.provisional -or $cpu.provisional }
    }
    $selectedBgmPython = if ($BgmMode -eq 'Cpu') { $cpu.python } elseif ($gpu.ready) { $gpu.python } elseif ($BgmMode -eq 'Any') { $cpu.python } else { $null }
    Add-Check -Name 'bgm_ready' -Status $(if ($bgmReady) { 'pass' } elseif ($bgmProvisional) { 'warn' } elseif ($RequireBgm) { 'fail' } else { 'skip' }) -Detail ([ordered]@{
        gpu = [bool]$gpu.ready
        cpu = [bool]$cpu.ready
        requested_mode = $BgmMode
        provisional = [bool]$bgmProvisional
        selected_python = $selectedBgmPython
        model = [string]$spec.environment.bgm_model
    })

    $overall = if (@($checks | Where-Object status -eq 'fail').Count -gt 0) {
        'fail'
    }
    elseif (@($checks | Where-Object status -eq 'warn').Count -gt 0) {
        'warn'
    }
    else {
        'pass'
    }
    $firstProblem = @($checks | Where-Object status -eq 'fail' | Select-Object -First 1)
    if (-not $firstProblem.Count) { $firstProblem = @($checks | Where-Object status -eq 'warn' | Select-Object -First 1) }
    $nextAction = if ($overall -eq 'pass') { 'none' } elseif ($firstProblem.Count) { "Resolve check: $($firstProblem[0].name)" } else { 'Review doctor result.' }
    [ordered]@{
        schema_version = '2.0'
        timestamp_utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
        attempt_id = if ($AttemptId) { $AttemptId } else { $null }
        project_root = $project
        environment_root = $repoRoot
        workflow_version = [string]$spec.workflow_version
        workflow_spec_sha256 = $specHash
        sensevoice_profile = $SenseVoiceProfile
        sensevoice_mode = $SenseVoiceMode
        sensevoice_url = $SenseVoiceUrl
        modelscope_cache = if ($SenseVoiceProfile -eq 'local') { $ModelScopeCache } else { $null }
        bgm_model_cache = $BgmModelCache
        acceptance_mode = if ($NoWriteProbe) { 'read_only_baseline' } else { 'strict' }
        acceptance_eligible = [bool](-not $NoWriteProbe -and -not $AllowSystemPython -and $formalAttempt -and $AttemptId -match '^[0-9a-f]{32}$')
        requirements = [ordered]@{
            require_sensevoice = [bool]$RequireSenseVoice
            require_bgm = [bool]$RequireBgm
            bgm_mode = $BgmMode
            no_write_probe = [bool]$NoWriteProbe
            allow_system_python = [bool]$AllowSystemPython
        }
        overall = $overall
        selected = [ordered]@{
            controller_python = $controller.python
            sensevoice_python = $sense.python
            bgm_gpu_python = if ($BgmMode -in @('Gpu', 'Both')) { $gpu.python } else { $null }
            bgm_cpu_python = if ($BgmMode -eq 'Both') { $cpu.python } else { $null }
            bgm_python = $selectedBgmPython
            api_contract_sha256 = if ($apiProbe.data) { $apiProbe.data.contract_sha256 } else { $null }
        }
        checks = @($checks)
        next_action = $nextAction
    } | ConvertTo-Json -Depth 14 -Compress
    if ($overall -eq 'fail') { exit 1 }
    if ($overall -eq 'warn') { exit 2 }
}
catch {
    [ordered]@{
        schema_version = '2.0'
        timestamp_utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
        attempt_id = if ($AttemptId -and $AttemptId -match '^[0-9a-f]{32}$') { $AttemptId } else { $null }
        overall = 'fail'
        error_code = 'doctor_exception'
        error = $_.Exception.Message
        checks = @($checks)
        next_action = 'Resolve the reported doctor exception before deployment or workflow execution.'
    } | ConvertTo-Json -Depth 12 -Compress
    exit 1
}
