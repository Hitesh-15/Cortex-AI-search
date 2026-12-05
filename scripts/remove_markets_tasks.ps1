<#
.SYNOPSIS
Removes all Cortex Markets Windows Task Scheduler jobs cleanly.
#>
$ErrorActionPreference = "SilentlyContinue"
$Names = @(
    "Cortex-Markets-PreMarket",
    "Cortex-Markets-IntradayScan",
    "Cortex-Markets-EodDigest",
    "Cortex-Markets-WeeklyReview",
    "Cortex-Markets-WakeCatchup"
)
foreach ($Name in $Names) {
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false
    Write-Output "Removed $Name (if present)"
}
