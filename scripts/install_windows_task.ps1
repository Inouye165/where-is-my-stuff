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
Stop and remove the scheduled task if it exists and belongs to WIMS.
#>
param(
    [string]$TaskName = "WIMS-Inventory-Server",
    [string]$ProjectDir = (Join-Path $PSScriptRoot ".."),
    [switch]$DryRun,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$UserPrincipal = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

if ($Uninstall) {
    $Existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($DryRun) {
        if ($Existing) {
            Write-Output "[DryRun] Would stop and unregister existing scheduled task '$TaskName'."
        } else {
            Write-Output "[DryRun] Scheduled task '$TaskName' does not exist."
        }
        exit 0
    }
    if (-not $Existing) {
        Write-Output "Scheduled task '$TaskName' does not exist; nothing to remove."
        exit 0
    }
    $IsWimsTask = ($Existing.Description -like "*WIMS*") -or ($Existing.Actions | Where-Object { $_.Arguments -like "*run.py*" })
    if (-not $IsWimsTask) {
        throw "Refusing to remove task '$TaskName': it does not appear to be a WIMS Inventory task."
    }
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Unregistered scheduled task '$TaskName'."
    exit 0
}

$ResolvedDir = (Resolve-Path -Path $ProjectDir).Path
$VenvPython = Join-Path $ResolvedDir ".venv\Scripts\python.exe"
$RunScript = Join-Path $ResolvedDir "run.py"

if (-not (Test-Path $VenvPython)) {
    throw "Virtual environment Python not found at: $VenvPython"
}
if (-not (Test-Path $RunScript)) {
    throw "Runner script not found at: $RunScript"
}

if ($DryRun) {
    $Existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Write-Output "[DryRun] TaskName: $TaskName (exists=$([bool]$Existing))"
    Write-Output "[DryRun] Execute: $VenvPython"
    Write-Output "[DryRun] Arguments: `"$RunScript`""
    Write-Output "[DryRun] WorkingDirectory: $ResolvedDir"
    Write-Output "[DryRun] Trigger: AtLogOn (user=$UserPrincipal)"
    Write-Output "[DryRun] RestartCount: 5, RestartInterval: PT1M"
    exit 0
}

$Action = New-ScheduledTaskAction -Execute $VenvPython -Argument "`"$RunScript`"" -WorkingDirectory $ResolvedDir
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserPrincipal
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 5 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "WhereIsMyStuff (WIMS) Inventory server with auto-restart on failure" -Force | Out-Null
Write-Output "Registered scheduled task '$TaskName'. Start it with: Start-ScheduledTask -TaskName '$TaskName'"
