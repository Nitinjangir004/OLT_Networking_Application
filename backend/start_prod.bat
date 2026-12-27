@echo off
title Syrotech OLT Manager API
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_prod.ps1"
if errorlevel 1 (
    echo.
    echo Server stopped with an error. Press any key to close...
    pause >nul
)
