# Production startup script for Syrotech OLT Manager API (Windows PowerShell)
$ErrorActionPreference = "Stop"

$BackendDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$EnvFile = Join-Path $BackendDir ".env"

if (-not (Test-Path $EnvFile)) {
    Write-Error "Missing backend\.env! Copy backend\.env.example to backend\.env and fill in real values."
    exit 1
}

$EnvContent = Get-Content $EnvFile -Raw
if ($EnvContent -match "CHANGE_ME_(?!NGROK)") {
    Write-Error "backend\.env still contains CHANGE_ME placeholder values. Replace them before starting production."
    exit 1
}
if (($EnvContent -match "(?m)^\s*NGROK_ENABLED\s*=\s*(true|1|yes)\s*$") -and ($EnvContent -match "CHANGE_ME_NGROK")) {
    Write-Error "NGROK_ENABLED=true but NGROK_AUTHTOKEN is still a placeholder in backend\.env."
    exit 1
}

# Load optional HOST / PORT overrides from .env
$ListenHost = "0.0.0.0"
$ListenPort = "8000"
foreach ($line in Get-Content $EnvFile) {
    if ($line -match "^\s*HOST\s*=\s*(.+?)\s*$") { $ListenHost = $Matches[1] }
    if ($line -match "^\s*PORT\s*=\s*(.+?)\s*$") { $ListenPort = $Matches[1] }
}

Set-Location $BackendDir
Write-Host "Starting Syrotech OLT Manager API (production) on http://${ListenHost}:${ListenPort} ..."
py -m uvicorn main:app --host $ListenHost --port $ListenPort --no-server-header
