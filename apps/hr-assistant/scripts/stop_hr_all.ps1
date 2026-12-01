[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'Low')]
param()

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$taskRoot = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$taskPlan = @{}
$taskPorts = @(8870,8872,8841)

function Get-TaskListeners {
    @(netstat -ano -p tcp | Select-String 'LISTENING' | ForEach-Object {
        $taskParts = $_.Line.Trim() -split '\s+'
        $taskPort = [int](($taskParts[1] -split ':')[-1])
        if ($taskPort -in $taskPorts) {
            [pscustomobject]@{Port=$taskPort;ProcessId=[int]$taskParts[4];Address=$taskParts[1]}
        }
    } | Sort-Object Port,ProcessId -Unique)
}

function Add-TaskTarget($taskProcess, [string]$taskPattern, [DateTimeOffset]$taskStarted) {
    if (-not $taskProcess -or $taskProcess.Name -notin @('python.exe','pythonw.exe') -or
        $taskProcess.CommandLine -notmatch $taskPattern -or
        [math]::Abs((([DateTimeOffset]$taskProcess.CreationDate)-$taskStarted).TotalSeconds) -gt 10) {
        throw 'K:LINK의 실행 기록과 일치하지 않는 프로그램이 있어 종료하지 않았습니다.'
    }
    $taskPlan[[int]$taskProcess.ProcessId] = [pscustomobject]@{
        ProcessId=[int]$taskProcess.ProcessId;Created=$taskProcess.CreationDate;Pattern=$taskPattern
    }
}

$taskListeners = Get-TaskListeners
# Validate all three services before stopping any. A port number alone never
# authorizes terminating its owner. Recorded Python wrappers and their exact
# matching listeners are both handled, without killing unrelated descendants.
foreach ($taskService in @(
    @{Port=8870;Name='gateway';Module='operations.unified:app'},
    @{Port=8872;Name='core';Module='server.app:app'},
    @{Port=8841;Name='encoder';Module=''}
)) {
    $taskIsEncoder = $taskService.Name -eq 'encoder'
    $taskRecordPath = Join-Path $taskRoot $(if ($taskIsEncoder) {
        '.demo-logs\hr-quality-closeout\encoder-process.json'
    } else { '.demo-logs\unified\' + $taskService.Name + '-process.json' })
    $taskListener = @($taskListeners | Where-Object { $_.Port -eq $taskService.Port })
    if (-not (Test-Path -LiteralPath $taskRecordPath)) {
        if ($taskListener.Count) { throw '실행 중인 프로그램의 K:LINK 소유 기록을 찾지 못해 종료하지 않았습니다.' }
        continue
    }
    $taskRecord = Get-Content -LiteralPath $taskRecordPath -Raw | ConvertFrom-Json
    if ($taskRecord.port -ne $taskService.Port) { throw 'K:LINK의 접속 번호 기록이 다릅니다.' }
    if ($taskIsEncoder) {
        if ($taskRecord.app_id -ne 'klink-kepco-query-encoder-20261107') { throw '검색 모델의 소유 기록이 다릅니다.' }
        $taskScript = Join-Path $taskRoot 'scripts\serve_kepco_query_encoder.py'
        $taskPattern = '(?:^|[\s"])' + [regex]::Escape($taskScript) + '(?:"|\s).*--port\s+8841(?:\s|$)'
        $taskStarted = [DateTimeOffset](Get-Item -LiteralPath $taskRecordPath).LastWriteTimeUtc
    } else {
        if ([IO.Path]::GetFullPath($taskRecord.root) -ne $taskRoot -or $taskRecord.module -ne $taskService.Module) {
            throw '통합 프로그램의 작업 폴더 또는 실행 모듈 기록이 다릅니다.'
        }
        $taskPattern = [regex]::Escape($taskService.Module) + '.*--port\s+' + $taskService.Port + '(?:\s|$)'
        $taskStarted = [DateTimeOffset]::FromUnixTimeMilliseconds([long]([double]$taskRecord.started*1000))
    }
    $taskRecordedProcess = Get-CimInstance Win32_Process -Filter ('ProcessId=' + [int]$taskRecord.pid)
    if (-not $taskListener.Count -and -not $taskRecordedProcess) { continue }
    if ($taskRecordedProcess) { Add-TaskTarget $taskRecordedProcess $taskPattern $taskStarted }
    if ($taskListener.Count) {
        if ($taskListener.Count -ne 1 -or $taskListener[0].Address -ne ('127.0.0.1:' + $taskService.Port)) {
            throw '예상한 로컬 K:LINK 접속 주소가 아니어서 종료하지 않았습니다.'
        }
        $taskListenerProcess = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $taskListener[0].ProcessId)
        if (-not $taskListenerProcess -or
            ($taskListenerProcess.ProcessId -ne $taskRecord.pid -and $taskListenerProcess.ParentProcessId -ne $taskRecord.pid)) {
            throw '실제 접속 프로그램과 K:LINK 실행 기록의 연결이 다릅니다.'
        }
        Add-TaskTarget $taskListenerProcess $taskPattern $taskStarted
    }
}

# Recheck identities immediately before mutation, after the complete plan passed.
foreach ($taskTarget in $taskPlan.Values) {
    $taskCurrent = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $taskTarget.ProcessId)
    if (-not $taskCurrent) { continue }
    if ($taskCurrent.CreationDate -ne $taskTarget.Created -or $taskCurrent.CommandLine -notmatch $taskTarget.Pattern) {
        throw '확인 중 실행 프로그램이 바뀌어 종료를 중단했습니다.'
    }
}
$taskStopOrder = @()
foreach ($taskPort in $taskPorts) {
    foreach ($taskListener in @($taskListeners | Where-Object { $_.Port -eq $taskPort })) {
        if ($taskPlan.ContainsKey($taskListener.ProcessId)) { $taskStopOrder += $taskPlan[$taskListener.ProcessId] }
    }
}
$taskListenerIds = @($taskStopOrder | Select-Object -ExpandProperty ProcessId)
$taskStopOrder += @($taskPlan.Values | Where-Object { $_.ProcessId -notin $taskListenerIds } | Sort-Object ProcessId)
foreach ($taskTarget in $taskStopOrder) {
    if ($PSCmdlet.ShouldProcess(('K:LINK PID ' + $taskTarget.ProcessId), '종료')) {
        if (Get-Process -Id $taskTarget.ProcessId -ErrorAction SilentlyContinue) {
            Stop-Process -Id $taskTarget.ProcessId -PassThru | Wait-Process -Timeout 10
        }
    }
}
if ($WhatIfPreference) {
    Write-Output '종료 대상 확인을 마쳤습니다. 실행 중인 프로그램은 그대로 유지했습니다.'
} elseif ((Get-TaskListeners).Count) {
    throw '일부 접속 주소가 남아 있습니다. 실행 기록을 확인해 주세요.'
} else {
    Write-Output 'K:LINK를 종료했습니다. 8870, 8872, 8841이 모두 꺼졌습니다. 저장된 자료는 보존됩니다.'
}
