<#
.SYNOPSIS
Registers (or previews/removes) a Windows Scheduled Task to run WIMS automatically at logon with restart-on-failure.
Never run this automatically against production without owner review.

.PARAMETER TaskName
Scheduled task name. Defaults to "WIMS-Inventory-Server".

.PARAMETER ProjectDir
Path to the WIMS repository. Defaults to the parent of this script directory.

.PARAMETER DryRun
Print the task configuration without creating or modifying any scheduled task.

.PARAMETER Uninstall
Remove the scheduled task by name.
#>
param(
    [string]$TaskName = "WIMS-Inventory-Server",
    [string]$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path,
    [switch]$DryRun,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

if ($Uninstall) {
    if ($DryRun) {
        Write-Output "[DryRun] Would unregister scheduled task '$TaskName'."
        exit 0
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Unregistered scheduled task '$TaskName'."
    exit 0
}

$VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$RunScript = Join-Path $ProjectDir "run.py"

if (-not (Test-Path $VenvPython)) {
    throw "Virtual environment Python not found at: $VenvPython"
}
if (-not (Test-Path $RunScript)) {
    throw "Runner script not found at: $RunScript"
}

if ($DryRun) {
    Write-Output "[DryRun] TaskName: $TaskName"
    Write-Output "[DryRun] Execute: $VenvPython"
    Write-Output "[DryRun] Arguments: `"$RunScript`""
    Write-Output "[DryRun] WorkingDirectory: $ProjectDir"
    Write-Output "[DryRun] Trigger: AtLogOn (current user)"
    Write-Output "[DryRun] RestartCount: 5, RestartInterval: PT1M"
    exit 0
}

$Action = New-ScheduledTaskAction -Execute $VenvPython -Argument "`"$RunScript`"" -WorkingDirectory $ProjectDir
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 5 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "WhereIsMyStuff (WIMS) Inventory server with auto-restart on failure" -Force | Out-Null
Write-Output "Registered scheduled task '$TaskName'. Start it with: Start-ScheduledTask -TaskName '$TaskName'"
