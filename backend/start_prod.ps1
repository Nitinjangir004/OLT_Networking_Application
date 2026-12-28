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
$NgrokEnabled = $EnvContent -match "(?m)^\s*NGROK_ENABLED\s*=\s*(true|1|yes)\s*$"
if ($NgrokEnabled -and ($EnvContent -match "CHANGE_ME_NGROK")) {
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

# Wait briefly for internet/DNS on PC boot before launching ngrok
if ($NgrokEnabled) {
    Write-Host "Checking internet connection for ngrok ..."
    for ($i = 1; $i -le 12; $i++) {
        try {
            $null = [System.Net.Dns]::GetHostAddresses("connect.ngrok-agent.com")
            Write-Host "Network ready."
            break
        } catch {
            Write-Host "Waiting for network ($i/12) ..."
            Start-Sleep -Seconds 5
        }
    }
}

# Allow uvicorn/ngrok stderr INFO lines without aborting under $ErrorActionPreference = "Stop"
$ErrorActionPreference = "Continue"

# Auto-restart loop if uvicorn/ngrok drops unexpectedly (use stop_prod.bat or Ctrl+C to stop)
while ($true) {
    Write-Host "Starting Syrotech OLT Manager API (production) on http://${ListenHost}:${ListenPort} ..."
    py -m uvicorn main:app --host $ListenHost --port $ListenPort --no-server-header
    $code = $LASTEXITCODE
    if ($code -eq 0 -or $code -eq 130) {
        break
    }
    Write-Host "Server exited (code $code). Retrying in 10 seconds ... (Ctrl+C or stop_prod.bat to stop)"
    Start-Sleep -Seconds 10
}
