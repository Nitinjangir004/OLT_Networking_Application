# Project Context: Syrotech OLT Mobile App (React Native) + Python API Server

You are building a full-stack local-network mobile solution for managing **Syrotech GPON OLTs** (`https://192.168.8.201` and `https://192.168.8.200`). It consists of:
1. **Python Backend API Server (FastAPI)** running on a local PC/server on the same LAN as the OLTs, wrapping the direct-HTTP OLT logic from `olt_onu_optical_lookup_v6.py`.
2. **React Native Mobile App (Expo / TypeScript)** that connects to the Python API server over the local Wi-Fi/LAN so technicians can log in, search ONUs across both OLTs, view RX Optical / WAN / Wi-Fi / Bind details, and reboot ONUs from their phones.

Read `PROJECT_CONTEXT.md` and `olt_onu_optical_lookup_v6.py` in this workspace for the exact Syrotech OLT HTML/HTTP reverse-engineered details.

---

## 1. System Architecture

```text
[React Native Mobile App (Android / iOS)]
       │  HTTP / JSON (LAN Wi-Fi, Bearer Token Auth)
       ▼
[Python FastAPI Server (e.g., http://<PC-LAN-IP>:8000)]
       │  Direct HTTP/HTTPS via requests.Session (No Chrome/Playwright, No CSV)
       ├──► Syrotech OLT 201 (https://192.168.8.201) [16 PON ports]
       └──► Syrotech OLT 200 (https://192.168.8.200) [16 PON ports]
```

### Core Constraints
* **NO browser automation** (no Playwright/Selenium/Chrome) on the backend—use direct `requests.Session` + `BeautifulSoup` from `olt_onu_optical_lookup_v6.py`.
* **NO CSV exports** on the backend.
* **Strict Safety Guardrails:** Never expose or call OLT `Delete`, `Deactivate`, `Modify`, `Activate`, or WAN/WIFI `Submit` endpoints. The **only** state-changing OLT action allowed is an explicitly confirmed **ONU Reboot**.
* **10-Second Failover per OLT:** Keep the strict 10-second connection budget per OLT IP (`CONNECT_BUDGET_SECONDS = 10.0`) with HTTPS/HTTP auto-fallback. If one OLT is down, skip it and serve results from the working OLT; if both are down, return a clear error status and allow one-tap reconnect from the app.

---

## 2. Backend: Python FastAPI Server (`/backend`)

### Recommended Stack
* **Framework:** FastAPI + Uvicorn (`fastapi`, `uvicorn[standard]`, `pydantic`, `requests`, `beautifulsoup4`, `pyjwt` or `itsdangerous`)
* **CORS:** Enabled for local LAN mobile dev/production clients.
* **Session Manager:** Maintain persistent `OltClient` sessions (`201` and `200`) in memory with thread-safe locking, automatic re-login if an OLT returns `lgform` (session expired), and optional `ThreadPoolExecutor` for faster 16-port scanning if the OLT tolerates concurrent requests (fallback to sequential if needed).
* **OLT Credentials (Pre-configured via `.env` / config):**
  * `OLT_BASE_URLS=https://192.168.8.201,https://192.168.8.200`
  * `OLT_USERNAME=admin`
  * `OLT_PASSWORD=A@9828131006`
  * App login credentials (for mobile app users) configured separately in `.env` (`APP_ADMIN_USER`, `APP_ADMIN_PASS`, `JWT_SECRET`).

### Required REST API Endpoints

1. **Auth**
   * `POST /api/auth/login` — Validates mobile app username/password and returns a JWT Bearer token + user info.
   * `POST /api/auth/logout` — Invalidates/clears token client-side.
2. **OLT Status & Connection Control**
   * `GET /api/olts/status` — Returns connection status of each configured OLT (`201`, `200`), active origin URL, response time, and any failure message.
   * `POST /api/olts/reconnect` — Re-runs `connect_olts()` (10s max wait per OLT) and returns updated status for both OLTs.
3. **ONU Search (Across All Connected OLTs)**
   * `GET /api/onus/search?q=<name>` — Scans all 16 PON ports on all connected OLTs for `Descriptions`, `ONU ID`, or `Info`.
   * Returns a list of matches with:
     * `olt_short` (`"201"` or `"200"`)
     * `olt_origin`
     * `display_name` (e.g., `"sunil.shakti-20 (200)"`)
     * `description`, `pon_port`, `onu_id`, `status` (`Online`/`Offline`)
     * `optical_href`, `config_href`, `reboot_href` (or an opaque `onu_token` / composite key `olt_short + ponid + onuid`)
     * `warnings` (e.g., if one OLT was offline or a port failed)
4. **ONU Full Details**
   * `POST /api/onus/details` (or `GET /api/onus/{olt_short}/{ponid}/{onuid}`) — Fetches and returns ONLY the clean required fields:
     * **Basic:** `display_name` (`name (200/201)`), `olt_origin`, `olt_short`, `pon_port`, `onu_id`, `status`
     * **Optical:** `rx_optical_level` (e.g., `"-20.810(dBm)"`) + parsed numeric `rx_dbm` (e.g., `-20.81`) for signal-health color coding
     * **WAN:** List of `{ index, status, username, password, service_mode, bind }`
     * **WIFI:** List of all SSIDs `{ ssid, name, shared_key }`
     * **Rebootable:** `can_reboot: bool`
     * **Notes:** Any non-fatal warnings (e.g., if a tab was unavailable)
5. **ONU Reboot (Explicit User Action)**
   * `POST /api/onus/reboot` — Accepts `{ olt_short, reboot_href, confirm: true }`. Sends the GET request to `onuauthinfo.html?who=1&ponid=...&onuid=...` on the matching OLT, captures any JS `alert(...)` text, and returns `{ success: true, message: "Reboot command sent..." }`.

---

## 3. Frontend: React Native Mobile App (`/mobile`)

### Recommended Stack
* **Framework:** Expo (React Native + TypeScript)
* **Navigation:** Expo Router or React Navigation (Auth Stack + Main App Stack)
* **State & Networking:** Axios or `fetch` with Bearer token interceptor + `expo-secure-store` (for saving JWT token & server URL)
* **UI & UX:** NativeWind (Tailwind for RN) or React Native Paper, Lucide/Ionicons icons, `expo-clipboard` (copy PPPoE/Wi-Fi passwords), `expo-haptics` (tactile feedback on reboot/copy)
* **Notifications:**
  * **In-App Toasts / Banners:** `react-native-toast-message` (or custom animated toast banner) for instant feedback.
  * **Local Push Notifications:** `expo-notifications` for background/completion alerts (e.g., when a 32-port scan finishes or an ONU reboot command completes).

### Screens & Features

1. **Login Screen**
   * Modern, clean card UI with app logo/title (*Syrotech OLT Manager*).
   * Inputs: **Server URL** (editable, saved locally, e.g., `http://192.168.1.50:8000`), **Username**, **Password** (with show/hide toggle).
   * "Sign In" button with loading spinner + clear inline/toast error messages if server is unreachable or credentials are invalid.

2. **Home / ONU Search Screen**
   * **Top OLT Status Bar:** Compact status pills for **OLT 201** and **OLT 200** (Green = Connected, Red = Offline/Timed out) + a **Reconnect** icon button.
   * **Both-Offline State:** If both OLTs failed to connect, show a prominent warning banner with a **"Retry Connection"** button.
   * **Search Bar:** Prominent search input (`Search ONU / Customer Name...`) with clear button and Search action.
   * **Recent Searches:** Quick-tap chips for recent customer lookups.
   * **Search Results List:** Clean cards showing:
     * Customer Name with OLT badge: e.g., **`sunil.shakti-20 (200)`**
     * Online/Offline status pill (Green/Red)
     * PON Port & ONU ID (e.g., `PON2 • GPON0/2:1`)
   * Tapping a card navigates to the **ONU Details Screen**.

3. **ONU Details Screen**
   * Pull-to-refresh to re-fetch live readings.
   * **Header Card:** Customer Name + OLT tag (`200`/`201`), OLT Address, PON Port, ONU ID, Online/Offline badge.
   * **RX Optical Level Card (Highlighted):**
     * Large, bold reading (e.g., `-20.810 dBm`).
     * Color-coded signal health indicator (e.g., Good `> -24 dBm` green, Warning `-24 to -27 dBm` amber, Weak `< -27 dBm` red).
   * **WAN Configuration Card:**
     * For each WAN entry: `WAN Status` (badge), `PPPoE UserName` (with copy button), `PPPoE Password` (masked by default with eye toggle + copy button).
   * **WIFI SSID Configuration Card:**
     * Lists **all SSIDs** (`SSID1`, `SSID2`, etc.) cleanly in sub-cards:
     * `SSID` label, `Name (Wi-Fi Name)` (with copy button), `Shared Key` (masked with eye toggle + copy button).
   * **WAN Service Mode & Bind Card (At the bottom, matching CLI layout):**
     * For each WAN entry: `Service Mode` and `Bind (Port Binding)` chips/text.
   * **Reboot ONU Action Button (Bottom):**
     * Distinct warning-styled button (`Reboot ONU`).
     * Tapping opens a **Confirmation Modal**: *"Are you sure you want to reboot `sunil.shakti-20 (200)` [GPON0/2:1]? The customer's internet will drop briefly."* with **Cancel** and **Confirm Reboot** buttons.

4. **Settings / Server Screen (Optional Tab or Drawer)**
   * Change Python Server IP/Port, view OLT connection diagnostics, toggle Dark/Light mode, and Logout.

---

## 4. Notification Requirements
Ensure the user receives clear, timely notifications for every key event:
* **Connection & Failover:** Toast/banner when an OLT skips after 10s timeout (*"OLT 201 unreachable (10s timeout) — searching OLT 200 only"*), or when both OLTs fail (*"Both OLTs offline — tap Retry"*).
* **Authentication:** Toast on login success, invalid credentials, or expired session (auto-redirect to Login).
* **Search Feedback:** Progress indicator while scanning 16 PON ports per OLT; toast if no ONU matches; notification if a partial port error occurred.
* **Clipboard Actions:** Subtle toast + haptic feedback (*"PPPoE Password copied"*, *"Wi-Fi Shared Key copied"*).
* **Reboot Lifecycle:** Confirmation modal before reboot -> loading state -> success/error toast + local notification (*"Reboot command sent to sunil.shakti-20 (200)"*).

---

## 5. Recommended Folder Structure

```text
syrotech-olt-mobile/
├── PROJECT_CONTEXT.md          # Existing CLI & OLT reverse-engineering context
├── MOBILE_APP_CONTEXT.md       # This file
├── olt_onu_optical_lookup_v6.py # Reference CLI script
├── backend/
│   ├── main.py                 # FastAPI app & routes
│   ├── olt_service.py          # Refactored OltClient + parsers from v6
│   ├── auth.py                 # JWT login & middleware
│   ├── requirements.txt        # fastapi, uvicorn, requests, beautifulsoup4, pyjwt, python-dotenv
│   └── .env                    # OLT URLs, OLT creds, App login creds, JWT secret
└── mobile/                     # Expo React Native TypeScript app
    ├── app/                    # Screens (login, index/search, onu/[id], settings)
    ├── components/             # OltStatusBar, OnuCard, OpticalCard, WanCard, WifiCard, RebootModal
    ├── services/api.ts         # Axios client + auth interceptor
    └── package.json
```

---

## 6. First Steps for Antigravity
1. Scaffold `/backend` by extracting the tested parsing & HTTP session logic from `olt_onu_optical_lookup_v6.py` into `backend/olt_service.py` and exposing the FastAPI routes in `backend/main.py`.
2. Scaffold `/mobile` using Expo (TypeScript) with the Login, Search, and ONU Details screens, modern card UI, copy/reveal password controls, OLT status pills, reboot confirmation modal, and toast/local notifications.
3. Provide clear Windows PowerShell commands to start the Python FastAPI server (`uvicorn main:app --host 0.0.0.0 --port 8000`) and run the Expo mobile app (`npx expo start`).