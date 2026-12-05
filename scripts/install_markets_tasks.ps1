<#
.SYNOPSIS
Registers Cortex Markets Windows Task Scheduler jobs in US Eastern Time with StartWhenAvailable wake catch-up.
#>
param(
    [string]$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path,
    [string]$PythonExe = "python"
)

$ErrorActionPreference = "Stop"
if ($PythonExe -eq "python") {
    try {
        $resolvedPy = (& python -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1).Trim()
        if ($resolvedPy -and (Test-Path $resolvedPy)) {
            $PythonExe = $resolvedPy
        }
    } catch {}
}
$Runner = Join-Path $RepoRoot "scripts\run_markets_job.py"
if (-not (Test-Path $Runner)) {
    throw "Cannot find $Runner"
}

$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun:$false -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
$CurrentUserId = "$env:USERDOMAIN\$env:USERNAME"

$Tasks = @(
    @{ Name = "Cortex-Markets-PreMarket";    Args = "`"$Runner`" --job pre_market";    Trigger = (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 8:45AM) },
    @{ Name = "Cortex-Markets-IntradayScan"; Args = "`"$Runner`" --job intraday_scan"; Trigger = (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 1:00PM) },
    @{ Name = "Cortex-Markets-EodDigest";    Args = "`"$Runner`" --job eod_digest";    Trigger = (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 4:30PM) },
    @{ Name = "Cortex-Markets-WeeklyReview"; Args = "`"$Runner`" --job weekly_review"; Trigger = (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 6:00PM) },
    @{ Name = "Cortex-Markets-WakeCatchup";  Args = "`"$Runner`" --job catchup";       Trigger = (New-ScheduledTaskTrigger -AtLogOn -User $CurrentUserId) }
)

foreach ($T in $Tasks) {
    $Action = New-ScheduledTaskAction -Execute $PythonExe -Argument $T.Args -WorkingDirectory $RepoRoot
    Register-ScheduledTask -TaskName $T.Name -Action $Action -Trigger $T.Trigger -Settings $Settings -Force | Out-Null
    Write-Output "Registered $($T.Name) (StartWhenAvailable=True)"
}
