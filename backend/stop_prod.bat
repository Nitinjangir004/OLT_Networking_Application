@echo off
title Stop Syrotech OLT Manager API
echo Stopping Syrotech-OLT-API scheduled task (if running)...
schtasks /End /TN "Syrotech-OLT-API" >nul 2>&1
echo Stopping any running uvicorn main:app process...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*uvicorn*main:app*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
echo Done. Backend is stopped.
pause
