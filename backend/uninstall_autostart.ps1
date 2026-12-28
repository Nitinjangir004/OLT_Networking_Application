# Removes the Syrotech-OLT-API Windows auto-start scheduled task
# Run PowerShell as Administrator.
$TaskName = "Syrotech-OLT-API"
Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Write-Host "Removed auto-start task: $TaskName"
