' Launches Syrotech OLT Manager API completely hidden in the background (no terminal window).
' Logs are written to backend\logs\backend.log
' Stop anytime with backend\stop_prod.bat
Option Explicit

Dim fso, shell, backendDir, startScript, logDir, logFile, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

backendDir = fso.GetParentFolderName(WScript.ScriptFullName)
startScript = fso.BuildPath(backendDir, "start_prod.ps1")
logDir = fso.BuildPath(backendDir, "logs")
logFile = fso.BuildPath(logDir, "backend.log")

If Not fso.FolderExists(logDir) Then
    fso.CreateFolder(logDir)
End If

shell.CurrentDirectory = backendDir
cmd = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command ""& '" & startScript & "' *>> '" & logFile & "'"""
shell.Run cmd, 0, False
