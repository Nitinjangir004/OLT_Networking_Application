# Syrotech Multi-OLT Manager (CLI, FastAPI Backend & Mobile App)

Production-ready local-LAN toolset for managing **Syrotech GPON OLTs** (`https://192.168.8.201` and `https://192.168.8.200`) using direct HTTP/HTTPS requests (no browser automation, no CSV exports).

## Project Layout

```text
application/
├── olt_onu_optical_lookup_v6.py   # Standalone CLI tool & shared OLT HTTP/HTML client
├── backend/
│   ├── main.py                    # Production FastAPI server (security headers, audit logs, JWT)
│   ├── auth.py                    # Constant-time auth, JTI revocation on logout, login rate limit
│   ├── olt_service.py             # Thread-safe OLT session manager & strict who=1 reboot allow-list
│   ├── start_prod.ps1             # Production Windows PowerShell launcher
│   ├── requirements.txt
│   └── .env.example               # Copy to backend/.env and fill in real values
├── mobile/                        # Expo (React Native + TypeScript) mobile app
├── PHASED_TEST_AND_BUILD_PLAN.md  # Live go-live verification tracker
└── .gitignore
```

## Security & Operational Guardrails

- **No browser automation** (no Playwright/Selenium/Chrome).
- **No CSV exports** (terminal/JSON only; `--debug` HTML dumps are CLI-only and gitignored).
- **Only state-changing OLT action allowed:** explicit user-confirmed **ONU Reboot** (`onuauthinfo.html?who=1&ponid=<pon>&onuid=<onu>`). Destructive actions (`Delete`, `Deactivate`, `Modify`, `Activate`, config `Submit`) are never called and are actively blocked by `validate_reboot_href()`.
- **Backend hardening:** fail-fast `.env` validation (no placeholder secrets), per-IP login rate limiting (`429`), server-side JWT revocation on logout, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, API docs disabled by default (`ENABLE_DOCS=false`), clean JSON error responses (no tracebacks), and audit logging for all reboot actions without logging passwords or Wi-Fi keys.
- **Mobile hardening:** `expo-secure-store` token storage, single-shot `401` redirect guard, React `ErrorBoundary`, no pre-filled credentials or fake server IP.

## 1. Backend Setup (Production)

1. Install Python dependencies (if not already installed):
   ```powershell
   py -m pip install -r .\backend\requirements.txt
   ```
2. Create `backend\.env` from the template:
   ```powershell
   Copy-Item .\backend\.env.example .\backend\.env
   ```
3. Generate a strong `JWT_SECRET`:
   ```powershell
   py -c "import secrets; print(secrets.token_urlsafe(48))"
   ```
4. Edit `backend\.env` and replace **every** `CHANGE_ME_*` value with real credentials (`OLT_USERNAME`, `OLT_PASSWORD`, `APP_ADMIN_USER`, `APP_ADMIN_PASS`, `JWT_SECRET`).
5. Allow TCP port `8000` on your private LAN in Windows Firewall (run PowerShell as Administrator):
   ```powershell
   New-NetFirewallRule -DisplayName "Syrotech OLT API (LAN 8000)" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
   ```
6. *(Optional)* Enable automatic public **HTTPS** URL with **ngrok**:
   - In `backend\.env`, set:
     ```env
     NGROK_ENABLED=true
     NGROK_AUTHTOKEN=<your token from https://dashboard.ngrok.com>
     NGROK_DOMAIN=hadlee-gallooned-miley.ngrok-free.app
     ```
   - When the backend starts, it prints: `Ingress established at: https://hadlee-gallooned-miley.ngrok-free.app`
   - That URL is already pre-filled as the default **Server URL** in the mobile app (and stays editable).
   - Keep `APP_ADMIN_PASS` strong when exposing via ngrok.
7. Start the production API server:
   - Double-click `backend\start_prod.bat`, or run:
   ```powershell
   .\backend\start_prod.bat
   ```
   *(Or run `py .\backend\main.py` directly.)*
8. Check liveness:
   ```powershell
   Invoke-RestMethod https://hadlee-gallooned-miley.ngrok-free.app/api/health
   ```

## 2. Mobile App Setup

```powershell
cd mobile
npx tsc --noEmit
npx expo start
```

On first launch, enter:
- **Python API Server URL:** `http://<PC-LAN-IP>:8000` (or `https://...` if placed behind a TLS reverse proxy)
- **Username / Password:** the `APP_ADMIN_USER` / `APP_ADMIN_PASS` configured in `backend\.env`

> **Android Standalone APK Note:** Modern Android release builds block plain `http://` traffic by default. For production APK builds on a local LAN, either place the FastAPI backend behind HTTPS (recommended, e.g., Caddy/nginx with local CA) **or** install `expo-build-properties` and enable `android.usesCleartextTraffic` strictly for trusted LAN-only use.

## 3. Standalone CLI Live Verification (When OLTs Are Online)

```powershell
Test-Connection 192.168.8.201, 192.168.8.200 -Count 2
Test-NetConnection 192.168.8.201 -Port 443
Test-NetConnection 192.168.8.200 -Port 443
py .\olt_onu_optical_lookup_v6.py --debug
```

Inspect and remove any generated `debug_*.html` files immediately after verifying the 4 live OLT edge cases listed in `PHASED_TEST_AND_BUILD_PLAN.md`.
