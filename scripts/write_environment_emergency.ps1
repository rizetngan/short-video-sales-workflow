[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$AttemptId,
    [Parameter(Mandatory = $true)][string]$Stage,
    [Parameter(Mandatory = $true)][string]$ErrorCode,
    [Parameter(Mandatory = $true)][string]$Summary,
    [Parameter(Mandatory = $true)][string]$NextAction,
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
$OutputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

try {
    if ($AttemptId -notmatch '^[0-9a-f]{32}$') { throw 'AttemptId must be a lowercase 32-character GUID without separators.' }
    $record = [ordered]@{
        schema_version = '1.0'
        receipt_kind = 'environment-onboarding-emergency-unvalidated'
        attempt_id = $AttemptId
        status = 'blocked'
        timestamp_utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
        computer_name = $env:COMPUTERNAME
        repo_root = $RepoRoot
        stage = $Stage
        error_code = $ErrorCode
        summary = $Summary
        report_validation = 'not_run'
        next_action = $NextAction
    }
    $line = $record | ConvertTo-Json -Depth 5 -Compress
    $candidateDirectories = @(
        (Join-Path $RepoRoot '日志'),
        (Join-Path ([IO.Path]::GetTempPath()) 'outbound-video-onboarding-emergency')
    )
    $writtenPath = $null
    $writeErrors = [System.Collections.Generic.List[string]]::new()
    foreach ($directory in $candidateDirectories) {
        $stream = $null
        $writer = $null
        try {
            [IO.Directory]::CreateDirectory($directory) | Out-Null
            $path = Join-Path $directory 'environment_emergency.jsonl'
            $stream = [IO.File]::Open($path, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::None)
            try {
                $writer = [IO.StreamWriter]::new($stream, [Text.UTF8Encoding]::new($false))
                $writer.WriteLine($line)
                $writer.Flush()
                $stream.Flush()
            }
            finally {
                if ($writer) { $writer.Dispose() } else { $stream.Dispose() }
            }
            $writtenPath = [IO.Path]::GetFullPath($path)
            break
        }
        catch { [void]$writeErrors.Add($_.Exception.Message) }
    }
    if (-not $writtenPath) { throw ('No emergency receipt location was writable: ' + ($writeErrors -join ' | ')) }
    [ordered]@{ status = 'written'; receipt_kind = $record.receipt_kind; attempt_id = $AttemptId; path = $writtenPath; formal_report = $false; next_action = $NextAction } | ConvertTo-Json -Compress
}
catch {
    [ordered]@{ status = 'failed'; attempt_id = $AttemptId; error = $_.Exception.Message; stdout_receipt_required = $true } | ConvertTo-Json -Compress
    exit 1
}
