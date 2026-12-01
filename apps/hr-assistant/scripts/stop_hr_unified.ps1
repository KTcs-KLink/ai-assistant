param([ValidateRange(1024,65535)][int]$Port = 8890)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$taskRoot = [System.IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$taskLogs = Join-Path $taskRoot $(if ($Port -eq 8870) { '.demo-logs\unified' } else { '.demo-logs\unified-' + $Port })
foreach ($taskName in @('gateway', 'core')) {
    $taskRecordPath = Join-Path $taskLogs ($taskName + '-process.json')
    if (-not (Test-Path -LiteralPath $taskRecordPath)) { continue }
    $taskRecord = Get-Content -LiteralPath $taskRecordPath -Raw | ConvertFrom-Json
    if ([System.IO.Path]::GetFullPath($taskRecord.root) -ne $taskRoot) { throw '작업 공간 기록이 다릅니다.' }
    $taskProcessId = [int]$taskRecord.pid
    $taskProcess = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $taskProcessId)
    if (-not $taskProcess) { continue }
    $taskPattern = [regex]::Escape([string]$taskRecord.module) + '.*--port\s+' + [int]$taskRecord.port + '(?:\s|$)'
    $taskStarted = [DateTimeOffset]::FromUnixTimeSeconds([long][math]::Floor($taskRecord.started)).UtcDateTime
    $taskAge = [math]::Abs(($taskProcess.CreationDate.ToUniversalTime() - $taskStarted).TotalSeconds)
    if ($taskProcess.CommandLine -notmatch $taskPattern -or $taskAge -gt 30) {
        throw '다른 프로세스일 수 있어 종료하지 않았습니다.'
    }
    Stop-Process -Id $taskProcessId
    Write-Output ($taskName + ' 통합 서비스를 종료했습니다.')
}
