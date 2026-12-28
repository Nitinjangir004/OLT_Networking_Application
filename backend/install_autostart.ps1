# Registers Windows Task Scheduler auto-start for Syrotech OLT Manager API
# Run PowerShell as Administrator once on the backend PC.
$ErrorActionPreference = "Stop"

$TaskName = "Syrotech-OLT-API"
$BackendDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$StartScript = Join-Path $BackendDir "start_prod.ps1"
$LogDir = Join-Path $BackendDir "logs"
$LogFile = Join-Path $LogDir "backend.log"

if (-not (Test-Path $StartScript)) {
    Write-Error "Missing $StartScript"
    exit 1
}
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null

# Redirect stdout+stderr to backend\logs\backend.log so you can inspect ngrok URL & logs anytime
$WrapperCmd = "& '$StartScript' *>> '$LogFile'"
$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"$WrapperCmd`"" `
    -WorkingDirectory $BackendDir

$Trigger = New-ScheduledTaskTrigger -AtStartup
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -RunLevel Highest `
    -Force | Out-Null

Start-ScheduledTask -TaskName $TaskName
Write-Host ""
Write-Host "Installed & started auto-start task: $TaskName"
Write-Host "  Log file : $LogFile"
Write-Host "  Stop     : double-click backend\stop_prod.bat  (or: Stop-ScheduledTask -TaskName $TaskName)"
Write-Host "  Start    : Start-ScheduledTask -TaskName $TaskName"
Write-Host "  Remove   : run backend\uninstall_autostart.ps1"
