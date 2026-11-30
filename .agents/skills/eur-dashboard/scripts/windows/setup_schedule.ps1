# Registers (or removes) the daily "EUR dashboard" task for the current Windows user.
# The task runs update_dashboard.bat in the project folder. If the computer is off or asleep
# at that time, the task runs as soon as it is back (StartWhenAvailable).
param([string]$Time = "", [switch]$Remove)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..\..\..')).Path
$name = 'EUR dashboard - daily rates'

if ($Remove) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "Removed the task '$name'."
    } else { Write-Host "There is no task '$name'." }
    exit 0
}

if (-not $Time) {
    try { $Time = (Get-Content (Join-Path $root 'config\settings.json') -Raw -Encoding UTF8 | ConvertFrom-Json).schedule_time } catch { }
}
if (-not $Time) { $Time = '17:30' }
if ($Time -notmatch '^\d{1,2}:\d{2}$') { Write-Host "Use a time like 17:30, not '$Time'."; exit 1 }

$bat = Join-Path $root 'update_dashboard.bat'
if (-not (Test-Path $bat)) { Write-Host "update_dashboard.bat not found in $root"; exit 1 }
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"`"$bat`" auto`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description "Collects EUR/PLN rates and rebuilds $root\eur_dashboard.html" -Force | Out-Null
Write-Host "Daily task '$name' is set for $Time (runs later if the computer was off)."
Write-Host "Log of each run: $root\data\run_log.txt"
