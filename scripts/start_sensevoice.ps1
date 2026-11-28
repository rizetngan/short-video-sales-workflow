[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$SenseVoiceRoot = '',
    [string]$SenseVoiceUrl = 'http://127.0.0.1:7860',
    [string]$ModelScopeCache = '',
    [ValidateSet('Gpu')]
    [string]$SenseVoiceMode = 'Gpu',
    [ValidateRange(10, 600)]
    [int]$StartupTimeoutSeconds = 300,
    [string]$AttemptId = ''
)

$ErrorActionPreference = 'Stop'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
if (-not $SenseVoiceRoot) {
    $SenseVoiceRoot = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'SenseVoice'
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

function Get-ApiProbe {
    param([string]$Python)
    return Invoke-JsonProbe -Executable $Python -Arguments @('-B', $script:apiProbeScript, '--url', $SenseVoiceUrl, '--spec', $script:specPath)
}

function Find-ProbePython {
    param([string[]]$Candidates)
    foreach ($candidate in $Candidates) {
        if (-not $candidate -or -not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
        try {
            & $candidate --version *> $null
            if ($LASTEXITCODE -eq 0) { return $candidate }
        }
        catch { }
    }
    return $null
}

function Get-EnvironmentCandidates {
    param([string]$Base, [string]$Versioned)
    $paths = [System.Collections.Generic.List[string]]::new()
    $parent = Split-Path -Parent $Base
    $leaf = Split-Path -Leaf $Base
    Get-ChildItem -LiteralPath $parent -Directory -Filter ($leaf + '-recovery-*') -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTimeUtc -Descending |
        ForEach-Object { [void]$paths.Add((Join-Path $_.FullName 'Scripts\python.exe')) }
    foreach ($path in @($Versioned, $Base)) {
        $python = Join-Path $path 'Scripts\python.exe'
        if (-not $paths.Contains($python)) { [void]$paths.Add($python) }
    }
    return @($paths)
}

function Enter-ServiceLock {
    param([string]$Path, [string]$AttemptId)
    try {
        $stream = [IO.File]::Open($Path, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        $payload = [Text.Encoding]::UTF8.GetBytes(([ordered]@{ attempt_id = $AttemptId; process_id = $PID; started_at_utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffZ') } | ConvertTo-Json -Compress))
        $stream.SetLength(0)
        $stream.Write($payload, 0, $payload.Length)
        $stream.Flush()
        return $stream
    }
    catch { throw "Another SenseVoice starter holds lock: $Path" }
}

function Exit-ServiceLock {
    if ($script:serviceLock) {
        try { $script:serviceLock.Dispose() } catch { }
        $script:serviceLock = $null
    }
}

function Select-SenseVoicePython {
    param([string[]]$Candidates)
    $rejected = [System.Collections.Generic.List[object]]::new()
    $lockName = if ($SenseVoiceMode -eq 'Gpu') { 'requirements-sensevoice-gpu.lock.txt' } else { 'requirements-sensevoice-cpu.lock.txt' }
    foreach ($candidate in $Candidates) {
        if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
        $probe = Invoke-JsonProbe -Executable $candidate -Arguments @(
            '-B', $script:environmentProbe, '--kind', 'sensevoice', '--spec', $script:specPath,
            '--mode', $SenseVoiceMode, '--app', (Join-Path $script:senseRoot 'app.py'),
            '--lock', (Join-Path $script:repoRoot $lockName)
        )
        if ($probe.ok) {
            return [pscustomobject]@{ ready = $true; python = $candidate; probe = $probe.data; rejected = @($rejected) }
        }
        [void]$rejected.Add([ordered]@{
            python = $candidate
            exit_code = $probe.exit_code
            errors = if ($probe.data) { @($probe.data.errors) } else { @($probe.raw) }
        })
    }
    return [pscustomobject]@{ ready = $false; python = $null; probe = $null; rejected = @($rejected) }
}

function Get-ListenerDetail {
    param([int]$Port)
    try {
        $listener = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction Stop | Select-Object -First 1
        if (-not $listener) { return $null }
        $process = Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue
        return [ordered]@{
            process_id = [int]$listener.OwningProcess
            process_name = if ($process) { $process.ProcessName } else { $null }
            executable = if ($process) { $process.Path } else { $null }
        }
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

$startedProcess = $null
$serviceLock = $null
try {
    if ($AttemptId -and $AttemptId -notmatch '^[0-9a-f]{32}$') { throw 'AttemptId must be a lowercase 32-character GUID without separators.' }
    $repoRoot = (Get-Item -LiteralPath $ProjectRoot).FullName
    $senseRoot = (Get-Item -LiteralPath $SenseVoiceRoot).FullName
    $app = Join-Path $senseRoot 'app.py'
    $specPath = Join-Path $repoRoot 'workflow_spec.json'
    $apiProbeScript = Join-Path $repoRoot 'scripts\probe_sensevoice_api.py'
    $environmentProbe = Join-Path $repoRoot 'scripts\probe_python_environment.py'
    $runner = Join-Path $repoRoot 'scripts\run_sensevoice_service.py'
    foreach ($required in @($app, $specPath, $apiProbeScript, $environmentProbe, $runner)) {
        if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "Required file is missing: $required" }
    }

    try { $uri = [Uri]$SenseVoiceUrl } catch { throw "Invalid SenseVoiceUrl: $SenseVoiceUrl" }
    if (-not $uri.IsAbsoluteUri -or $uri.Scheme -ne 'http' -or $uri.Host -notin @('127.0.0.1', 'localhost')) {
        throw 'start_sensevoice.ps1 only starts an authorized local HTTP service. Remote profiles must be checked, never started here.'
    }
    if ($uri.AbsolutePath -ne '/') { throw 'SenseVoiceUrl must be the API base URL without a path.' }
    $SenseVoiceUrl = $SenseVoiceUrl.TrimEnd('/')
    if (-not $ModelScopeCache -and $env:MODELSCOPE_CACHE) { throw 'Ambient MODELSCOPE_CACHE is set; pass the approved absolute path explicitly with -ModelScopeCache.' }
    if (-not $ModelScopeCache) { $ModelScopeCache = Join-Path $HOME '.cache\modelscope' }
    if (-not [IO.Path]::IsPathRooted($ModelScopeCache)) { throw 'ModelScopeCache must be an absolute path.' }
    $ModelScopeCache = [IO.Path]::GetFullPath($ModelScopeCache)
    $env:MODELSCOPE_CACHE = $ModelScopeCache
    $port = if ($uri.IsDefaultPort) { 80 } else { $uri.Port }
    $attemptId = if ($AttemptId) { $AttemptId } else { [guid]::NewGuid().ToString('N') }
    $serviceLock = Enter-ServiceLock -Path (Join-Path $repoRoot '.sensevoice-service.lock') -AttemptId $attemptId

    $systemCommand = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
    $probeCandidates = @()
    $probeCandidates += @(Get-EnvironmentCandidates -Base (Join-Path $repoRoot '.venv-controller') -Versioned (Join-Path $repoRoot '.venv-controller-v3_2'))
    $probeCandidates += @(Get-EnvironmentCandidates -Base (Join-Path $senseRoot '.venv-sensevoice') -Versioned (Join-Path $senseRoot '.venv-sensevoice-v3_2'))
    if ($systemCommand) { $probeCandidates += $systemCommand.Source }
    $probePython = Find-ProbePython -Candidates $probeCandidates
    if (-not $probePython) { throw 'No runnable Python is available for the static API probe.' }
    $existingApi = Get-ApiProbe -Python $probePython
    if ($existingApi.ok) {
        $listener = Get-ListenerDetail -Port $port
        Exit-ServiceLock
        [ordered]@{
            schema_version = '2.0'
            attempt_id = $attemptId
            status = 'already_running'
            service_origin = 'preexisting'
            api_url = $SenseVoiceUrl
            api_contract_sha256 = $existingApi.data.contract_sha256
            requested_mode = $SenseVoiceMode
            actual_mode = 'unknown'
            service_mode = 'unknown'
            modelscope_cache = $ModelScopeCache
            listener = $listener
            process_id = if ($listener) { [int]$listener.process_id } else { $null }
            next_step = 'Run strict doctor with this exact URL and the selected local mode.'
        } | ConvertTo-Json -Depth 8 -Compress
        exit 0
    }
    if ($existingApi.data -and $existingApi.data.error_code -eq 'contract_mismatch') {
        throw "Port responds but the API contract is not SenseVoice-compatible: $($existingApi.data | ConvertTo-Json -Depth 8 -Compress)"
    }
    $occupiedListener = Get-ListenerDetail -Port $port
    if ($occupiedListener) {
        throw "Local port $port is already owned by an unknown/non-compatible listener: $($occupiedListener | ConvertTo-Json -Compress)"
    }

    $senseEnvironment = Select-SenseVoicePython -Candidates $(Get-EnvironmentCandidates `
        -Base (Join-Path $senseRoot '.venv-sensevoice') `
        -Versioned (Join-Path $senseRoot '.venv-sensevoice-v3_2'))
    if (-not $senseEnvironment.ready) {
        throw "No complete local SenseVoice $SenseVoiceMode environment is available: $($senseEnvironment.rejected | ConvertTo-Json -Depth 8 -Compress)"
    }

    $logRoot = Join-Path $repoRoot '日志\sensevoice-service'
    [IO.Directory]::CreateDirectory($logRoot) | Out-Null
    $configPath = Join-Path $logRoot ("service-$attemptId.json")
    $stdoutPath = Join-Path $logRoot ("service-$attemptId.stdout.log")
    $stderrPath = Join-Path $logRoot ("service-$attemptId.stderr.log")
    $config = [ordered]@{
        sensevoice_root = $senseRoot
        server_name = '127.0.0.1'
        server_port = $port
        mode = $SenseVoiceMode
    } | ConvertTo-Json -Depth 4 -Compress
    [IO.File]::WriteAllText($configPath, $config, [Text.UTF8Encoding]::new($false))
    $relativeConfig = '日志\sensevoice-service\' + (Split-Path -Leaf $configPath)

    $startedProcess = Start-Process `
        -FilePath $senseEnvironment.python `
        -ArgumentList @('-B', $runner, '--config', $configPath) `
        -WorkingDirectory ([System.IO.Path]::GetTempPath()) `
        -RedirectStandardOutput $stdoutPath `
        -RedirectStandardError $stderrPath `
        -WindowStyle Hidden `
        -PassThru

    $deadline = [DateTime]::UtcNow.AddSeconds($StartupTimeoutSeconds)
    do {
        Start-Sleep -Milliseconds 1000
        $startedProcess.Refresh()
        if ($startedProcess.HasExited) {
            $stderrTail = if (Test-Path -LiteralPath $stderrPath) { @((Get-Content -LiteralPath $stderrPath -Encoding UTF8 -Tail 20)) -join "`n" } else { '' }
            throw "SenseVoice process exited before API readiness (exit=$($startedProcess.ExitCode)): $stderrTail"
        }
        $apiProbe = Get-ApiProbe -Python $senseEnvironment.python
        if ($apiProbe.ok) {
            $readyListener = Get-ListenerDetail -Port $port
            if (-not $readyListener -or -not (Test-ProcessBelongsToAttempt -RootProcessId $startedProcess.Id -CandidateProcessId ([int]$readyListener.process_id))) {
                throw "API became ready, but listener PID does not belong to this attempt (expected=$($startedProcess.Id), actual=$(if ($readyListener) { $readyListener.process_id } else { 'none' }))."
            }
            Exit-ServiceLock
            [ordered]@{
                schema_version = '2.0'
                attempt_id = $attemptId
                status = 'started'
                service_origin = 'started_by_attempt'
                api_url = $SenseVoiceUrl
                api_contract_sha256 = $apiProbe.data.contract_sha256
                requested_mode = $SenseVoiceMode
                actual_mode = $senseEnvironment.probe.actual_mode
                local_runtime_mode = $senseEnvironment.probe.actual_mode
                service_mode = $senseEnvironment.probe.actual_mode
                python = $senseEnvironment.python
                modelscope_cache = $ModelScopeCache
                process_id = $startedProcess.Id
                listener = $readyListener
                config = $configPath
                stdout_log = $stdoutPath
                stderr_log = $stderrPath
                next_step = 'Run strict doctor with this exact URL and mode.'
            } | ConvertTo-Json -Depth 8 -Compress
            exit 0
        }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "SenseVoice startup timed out after $StartupTimeoutSeconds seconds."
}
catch {
    Exit-ServiceLock
    $stoppedStartedProcess = $false
    if ($startedProcess) {
        try {
            $startedProcess.Refresh()
            if (-not $startedProcess.HasExited) {
                Stop-ProcessTree -RootProcessId $startedProcess.Id
                $stoppedStartedProcess = $true
            }
        }
        catch { }
    }
    [ordered]@{
        schema_version = '2.0'
        attempt_id = if ($attemptId) { $attemptId } else { $AttemptId }
        status = 'failed'
        error_code = 'sensevoice_start_failed'
        error = $_.Exception.Message
        api_url = $SenseVoiceUrl
        started_process_id = if ($startedProcess) { $startedProcess.Id } else { $null }
        rollback_stopped_started_process = $stoppedStartedProcess
        next_step = 'Do not stop any preexisting listener. Resolve the reported environment, contract, or port issue, then rerun this starter once.'
    } | ConvertTo-Json -Depth 8 -Compress
    exit 1
}
