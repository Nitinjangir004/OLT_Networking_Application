# Syrotech Multi-OLT Manager — Production Status & Live Go-Live Tracker

> **Status:** All temporary mock servers, fixtures, pytest caches, and test scripts have been **removed**. The `backend/` FastAPI server and `mobile/` Expo (React Native / TypeScript) app are hardened for **production**.
>
> **Remaining Gate:** Both OLT IP addresses (`192.168.8.201` and `192.168.8.200`) are currently **DOWN**. Run the **Live Go-Live Checklist** below once they are reachable.

---

## Production Tracker

| Stage | Scope | Status |
| --- | --- | --- |
| **Cleanup** | Remove `tests/`, mock OLT server, fixtures, `.pytest_cache/`, `__pycache__/` | `[x] Complete` |
| **Backend Production Hardening** | `backend/auth.py`, `backend/olt_service.py`, `backend/main.py`, `backend/.env.example`, `backend/start_prod.ps1` | `[x] Complete` |
| **Mobile Production Hardening** | `mobile/app.json`, `api.ts`, `storage.ts`, `LoginScreen.tsx`, `ErrorBoundary.tsx`, `App.tsx` | `[x] Complete` |
| **Live Environment Config** | Create `backend/.env` with real creds & generated `JWT_SECRET` + Firewall rule | `[ ] Action Required (User)` |
| **Live CLI Verification** | Run `py .\olt_onu_optical_lookup_v6.py --debug` against real `201` & `200` | `[ ] Blocked (OLTs Down)` |
| **Live Full-Stack Acceptance** | Test Mobile App ↔ FastAPI ↔ Live OLTs & controlled test-ONU reboot | `[ ] Blocked (OLTs Down)` |

---

## Production Hardening Completed

### Backend (`backend/`)
- [x] Fail-fast startup validation (`validate_auth_config()` & `validate_olt_config()`) — refuses placeholder/weak secrets or missing `.env`.
- [x] Constant-time credential verification (`secrets.compare_digest`).
- [x] Per-IP login rate limiting (`429 Too Many Requests`, configurable via `LOGIN_MAX_ATTEMPTS` / `LOGIN_WINDOW_SECONDS`).
- [x] Server-side JWT revocation on `POST /api/auth/logout` (`jti` tracking with expiry pruning).
- [x] API docs (`/docs`, `/redoc`, `/openapi.json`) disabled by default (`ENABLE_DOCS=false`).
- [x] Security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on `/api/*`).
- [x] Global unhandled exception handler returning generic JSON (no stack traces leaked).
- [x] Strict path-traversal/SSRF guard (`validate_safe_relative_href`) & reboot allow-list (`validate_reboot_href` permits `onuauthinfo.html?who=1&ponid=N&onuid=M` only).
- [x] Input length & range validation on login, search, details, and reboot endpoints.
- [x] Audit logging for logins, reconnects, searches, and **every** reboot attempt (never logs OLT password, PPPoE creds, Wi-Fi keys, or JWTs).
- [x] Production launcher script: `backend/start_prod.ps1` (runs `uvicorn` without `--reload` and with `--no-server-header`).

### Mobile App (`mobile/`)
- [x] Production `app.json` metadata (`Syrotech OLT Manager`, `com.syrotech.oltmanager`, `userInterfaceStyle: "automatic"`).
- [x] Removed hardcoded fake default server IP (`DEFAULT_SERVER_URL = ""`) and pre-filled `"admin"` username.
- [x] Added React `ErrorBoundary` recovery screen in `App.tsx`.
- [x] Added single-shot `401` logout guard (prevents duplicate redirect toasts) and friendly `429` / `502` / `503` error messages.
- [x] Disabled autocorrect/spellcheck on sensitive server/login inputs.

---

## Pre-Launch Setup (Before First Live Run)

- [ ] Copy `backend/.env.example` → `backend/.env`.
- [ ] Generate `JWT_SECRET`: `py -c "import secrets; print(secrets.token_urlsafe(48))"`.
- [ ] Fill real `OLT_BASE_URLS`, `OLT_USERNAME`, `OLT_PASSWORD`, `APP_ADMIN_USER`, `APP_ADMIN_PASS`, `JWT_SECRET`.
- [ ] Add Windows Firewall inbound rule for TCP `8000` (Private LAN profile).
- [ ] Start backend via `.\backend\start_prod.ps1` and verify `GET /api/health`.
- [ ] Decide HTTP vs HTTPS for standalone Android APK builds (see `README.md`).

---

## Live Go-Live Verification (When `192.168.8.201` & `192.168.8.200` Are UP)

1. [ ] **Reachability:** `Test-Connection 192.168.8.201, 192.168.8.200 -Count 2` and `Test-NetConnection -Port 443` succeed.
2. [ ] **CLI `--debug` check:** Run `py .\olt_onu_optical_lookup_v6.py --debug` and confirm report matches live OLT UI.
3. [ ] **Inspect the 4 live edge cases:**
   - [ ] `debug_onuauthinfo_forms_*.html` — verify form Strategy (A/B/C) & all 16 PON ports scanned.
   - [ ] `debug_config_page_*.html` — verify `WAN` & `WIFI` tab discovery.
   - [ ] `debug_wifi_page_*.html` — verify multi-SSID extraction & `Shared Key` on dual-band ONU.
   - [ ] `debug_wan_page_*.html` — verify `Bind (Port Binding)` accuracy on multi-WAN / bound ONUs (check `BIND Mode` tab if empty).
4. [ ] **Delete raw `debug_*.html` files** immediately after inspection (they contain real credentials).
5. [ ] **Timing & Concurrency:** Measure 32-port scan time; keep `SCAN_CONCURRENCY=1` unless OLTs prove stable under parallel requests.
6. [ ] **Mobile E2E:** Sign in on phone → verify OLT `201`/`200` pills → search real customers → verify RX color badge, PPPoE, **all** SSIDs, Service Mode & Bind → pull-to-refresh → copy/reveal → logout (verify revoked token returns `401`).
7. [ ] **Controlled Reboot:** Test reboot **only** on an authorized test ONU; confirm audit log entry and ONU returns `Online`.
8. [ ] **Final Hygiene:** Confirm no `debug_*.html`, no `*.csv`, and `backend/.env` is not committed.
