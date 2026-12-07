# 02 – Complete Application Startup Flow

This document traces every step from launching the Windows desktop application through establishing an authenticated backend session and resolving active Salesforce org status.

---

## 1. End-to-End Startup Sequence (`[IMPLEMENTED]`)

| Step | Component & Phase | Exact File & Symbol | Called By | Action Performed & Next Step |
|---|---|---|---|---|
| **1. Windows Application Launch** | Desktop shortcut, Start Menu shortcut, or Windows Run key (`HKCU\...\Run\DigiCloudSalesforceDQM`) | `installer/setup_app.py` L151–L152, L210 (`"SalesforceDataQualityManager.exe" --tray`); `backend-python/app/main.py` L59–L66 | Windows Explorer / Login Startup / `salesforce-dqm-ctl.cmd tray` | `main()` parses `--tray` flag and delegates to `run_system_tray()` in `app.tray`. (Note: installer also launches `SalesforceDataQualityManager.exe` directly without `--tray` immediately after install in `setup_app.py` L267–L270). |
| **2. System Tray & Backend Lifecycle** | Win32 tray window, mutex lock, automatic backend launch | `backend-python/app/tray.py` L85–L348 (`run_system_tray`); `backend-python/app/core/lifecycle.py` L36–L54, L352–L397 (`acquire_named_mutex`, `start_backend`) | `main()` (`app/main.py` L65) | `run_system_tray()` hides any console window (`_hide_console_window_if_present`), acquires Windows named mutex `Local\DigiCloud_Salesforce_DQM_Tray_Mutex`, writes `tray-process.json`, creates the hidden Win32 window + system tray icon, and calls `_run_async_action("Starting", start_backend)` (`tray.py` L325). |
| **3. Python Executable Startup (`--server-only`)** | Isolated subprocess spawn & port/mutex ownership check | `backend-python/app/core/lifecycle.py` L247–L256 (`resolve_backend_executable`), L340–L397 (`start_backend`, `_clean_spawn_env`); `backend-python/app/main.py` L68–L104 | `tray.py` L325, `salesforce-dqm-ctl.cmd start`, or `native_host.py` (`START_BACKEND`) | `start_backend()` spawns `[SalesforceDataQualityManager.exe, "--server-only"]` with `_CREATE_NO_WINDOW \| _CREATE_NEW_PROCESS_GROUP` and stripped PyInstaller `_MEIPASS` env vars, records PID in `backend-process.json`, and polls `/api/system/health` until `Running` or 35s timeout. Inside child `main()`: acquires `Local\DigiCloud_Salesforce_DQM_Backend_Mutex` and calls `probe_backend_port()` (`127.0.0.1:8080`). Exits with code `2` if an unrelated process occupies port 8080. |
| **4. FastAPI & Keystore Initialization** | Module imports, keystores, SQLite init, Native Host registration, Uvicorn loop | `backend-python/app/main.py` L5–L104 (`lifespan`, `uvicorn.run`); `app/core/security.py` L49–L66 (`NativeBootstrapAuthManager`); `app/salesforce/token_storage.py` L86–L95 (`OAuthTokenStorage`); `app/core/native_messaging.py` L45–L84 (`ensure_native_messaging_registered`) | Python module loader + `uvicorn.run(app, host="127.0.0.1", port=8080)` | 1. Redirects `stdout`/`stderr` to `~/.salesforce-dqm/backend-service.log` when running headless.<br>2. Initializes `bootstrap_manager` (`bootstrap-keystore.properties`, `pairing-keystore.properties`) and deletes any legacy OTP file.<br>3. Initializes `oauth_token_storage` (loads AES master key from `oauth-keystore.properties` and multi-org metadata + encrypted refresh tokens from `oauth-tokens.properties`).<br>4. Attaches `loopback_security_middleware` and mounts all 10 routers.<br>5. Inside `lifespan()`, calls `ensure_native_messaging_registered()` before Uvicorn accepts loopback HTTP requests. |
| **5. Native Messaging Host Registration** | Chrome & Edge manifest + HKCU registry provisioning | `backend-python/app/core/native_messaging.py` L8–L84 (`resolve_native_host_binary`, `ensure_native_messaging_registered`); `installer/setup_app.py` L179–L198 | `setup_app.py` (at install) AND `app/main.py` `lifespan()` (on every backend boot) | Writes `com.digicloud.salesforce_dqm.json` pointing `"path"` to `SalesforceDataQualityManager-NativeHost.exe` and `"allowed_origins": ["chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk/"]`. Registers its path in HKCU `Software\Google\Chrome\NativeMessagingHosts\com.digicloud.salesforce_dqm` and `Software\Microsoft\Edge\NativeMessagingHosts\com.digicloud.salesforce_dqm`. (Chrome/Edge only spawns `NativeHost.exe` on demand when `sendNativeMessage()` is called.) |
| **6. Chrome Extension Initialization** | MV3 Service Worker startup, alarm creation, initial probes | `extension/scripts/background.js` L326–L335 (`chrome.alarms.create`), L1275–L1286 (`onInstalled`, `onStartup`, direct boot) | Chrome browser startup / extension reload / MV3 wake-up | Clears any legacy `pairedClientSecret` from `chrome.storage.local` (`L74`), registers a 30-second health alarm (`dqm_backend_health_alarm`), registers tab/window/runtime listeners, and immediately invokes `probeBackendHealth()` and `checkActiveTabForSalesforce()`. |
| **7. Extension-to-Backend Discovery** | HTTP loopback health probe & exponential backoff | `extension/scripts/background.js` L244–L324 (`probeBackendHealth`, `scheduleNextHealthProbe`); `backend-python/app/api/system.py` L16–L45 (`get_system_health`) | `background.js` boot / `chrome.alarms` / backoff `setTimeout` | Calls `GET http://127.0.0.1:8080/api/system/health` (2.5s `AbortController` timeout). If offline/error: marks `DISCONNECTED`, backs off from `1000ms` (`BACKOFF_MIN_MS`) doubling up to `10000ms` (`BACKOFF_MAX_MS`). When HTTP 200 arrives: tracks `uptimeSeconds` to detect backend restarts, then schedules steady `5000ms` (`HEALTH_POLL_CONNECTED_MS`) polling. |
| **8. Handshake & Authentication** | Native Messaging HMAC assertion + session token exchange | `extension/scripts/background.js` L119–L211 (`sendNativeBootstrapRequest`, `performHandshake`); `backend-python/app/native_host.py` L39–L96 (`main`); `backend-python/app/api/security.py` L22–L93 (`handshake`); `app/core/security.py` L132–L246 | `probeBackendHealth()` when `!activeSessionToken`, or `uptime < lastBackendUptimeSeconds`, or `executeApiRequest()` on HTTP 401 | 1. Extension sends `{ action: "BOOTSTRAP_HANDSHAKE" }` via `chrome.runtime.sendNativeMessage("com.digicloud.salesforce_dqm", ...)`.<br>2. Chrome validates extension ID and spawns `NativeHost.exe chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk/`.<br>3. `native_host.py` reads `bootstrapSecret`, computes `HMAC-SHA256("{extensionId}:{timestamp}:{nonce}")`, returns `{ extensionId, timestamp, nonce, signature }`.<br>4. Extension `POST`s `{ bootstrapAssertion }` to `/api/security/handshake`.<br>5. Backend checks strict `Origin`, `timestamp` skew (`<= 30s`), unused `nonce`, and constant-time HMAC signature (`hmac.compare_digest`), then calls `session_manager.issue_session()`, returning a 256-bit hex `sessionToken` (`expiresInSeconds: 900`). Extension keeps `activeSessionToken` in worker RAM only and broadcasts `CONNECTION_STATE_CHANGED`. |
| **9. Salesforce Connection Status Sync** | Backend OAuth status lookup & silent token refresh | `extension/scripts/background.js` L536–L575 (`syncActiveOrgFromBackend`); `backend-python/app/api/oauth.py` L70–L123 (`get_oauth_status`); `backend-python/app/salesforce/oauth.py` L221–L290 (`ensure_valid_access_token`) | `performHandshake()` (`L180`) or `checkActiveTabForSalesforce()` | Calls `GET /api/oauth/status` with `X-Extension-Session-Token`. If `oauth-tokens.properties` holds an active org with an encrypted refresh token and RAM access token is missing/expired, Python transparently refreshes `access_token` from Salesforce `/services/oauth2/token` and returns `status: "CONNECTED"` (`hasValidAccessToken: true`) or `"CONNECTION_EXPIRED"` / `"DISCONNECTED"`. |
| **10. Org Detection & Active Tab Context** | Non-invasive URL/DOM scanning + backend org matching | `extension/scripts/content.js` L116–L235 (`buildContextSnapshot`, `detectSalesforceContext`); `extension/scripts/background.js` L440–L680 (`checkActiveTabForSalesforce`, `handleSalesforceOrgDetected`); `backend-python/app/api/oauth.py` L204–L212 (`/api/context/detect-org`); `app/salesforce/org_manager.py` L72–L126 (`MultiOrgManager.detect_org`) | `performHandshake()` (`L181`), `chrome.tabs.onActivated`, `chrome.tabs.onUpdated`, `chrome.windows.onFocusChanged`, or content-script `SF_ORG_DETECTED` | Extension inspects active browser tab. If on `*.salesforce.com` / `*.force.com` / `*.cloudforce.com` / `*.salesforce-setup.com`, pings `content.js` (`PING_SF_CONTEXT`) or parses URL fallback (`hostname`, `environment`, `myDomain`, optional public `detectedOrgId`, `sObjectType`, `recordId`, `isLoginPage`, `isLogoutPage`). If authenticated tab, calls `POST /api/context/detect-org`: `MultiOrgManager.detect_org()` matches `detectedOrgId` (15/18-char) or `hostname` MyDomain against `oauth_token_storage`. If matched, sets active org, invalidates stale Global Describe for that org on org switch, validates/refreshes OAuth token, and returns `CONNECTED` or `CONNECTION_EXPIRED`. If unmatched, returns `AUTHORIZATION_REQUIRED`. |

---

## 2. Startup Diagram

```mermaid
sequenceDiagram
    participant Win as Windows Tray (--tray)
    participant Py as Backend EXE (--server-only :8080)
    participant NM as NativeHost.exe (stdio)
    participant BG as Extension background.js
    participant CS as Salesforce Tab content.js
    participant SF as Salesforce OAuth/API

    Win->>Py: start_backend() via CreateProcess / Popen
    Py->>Py: acquire mutex + load keystores + register NativeHost HKCU
    loop Backoff 1s -> 10s (offline) / 5s (healthy)
        BG->>Py: GET /api/system/health
        Py-->>BG: 200 HEALTHY (uptimeSeconds)
    end
    BG->>NM: sendNativeMessage("BOOTSTRAP_HANDSHAKE")
    NM-->>BG: {extensionId, timestamp, nonce, hmacSignature}
    BG->>Py: POST /api/security/handshake (Origin + assertion)
    Py-->>BG: {sessionToken (900s), status: "CONNECTED"}
    BG->>Py: GET /api/oauth/status
    opt RAM access_token missing, encrypted refresh_token present
        Py->>SF: POST /services/oauth2/token (grant_type=refresh_token)
        SF-->>Py: new access_token (kept in RAM)
    end
    Py-->>BG: {status: "CONNECTED" | "CONNECTION_EXPIRED" | "DISCONNECTED"}
    CS->>BG: SF_ORG_DETECTED (hostname, myDomain, sObjectType)
    BG->>Py: POST /api/context/detect-org
    Py-->>BG: {status: "CONNECTED" | "AUTHORIZATION_REQUIRED"}
```

---

## 3. Crucial Distinction Between the Four Connection States

| State Label | What It Actually Means | Source of Truth | Can You Run Live Duplicate Detection? |
|---|---|---|---|
| **1. Backend Running** (`Backend: Running`) | `SalesforceDataQualityManager.exe` is listening on `127.0.0.1:8080` and `GET /api/system/health` returns `service === "salesforce-data-quality-manager"`. (`background.js` L261–L271; `sidepanel.js` L1200–L1205). | `api/system.py` `/api/system/health` | **Not yet** unless the extension also has a valid session token and Salesforce OAuth authorization. |
| **2. Extension Connected** (`backendConnectionState.status === 'CONNECTED'`) | Not only is the backend running, the extension has completed Native Messaging HMAC bootstrap (`POST /api/security/handshake`) and holds a valid 256-bit `X-Extension-Session-Token` in `background.js` RAM (`L165–L177`). | `background.js` `activeSessionToken` + `api/security.py` | **API calls to localhost now succeed**, including Settings & Local Audit/Snapshots, even if Salesforce itself is disconnected. |
| **3. Salesforce Connected** (`Salesforce: Connected`, `activeOrgContext.status === 'CONNECTED'`) | The active org in `oauth-tokens.properties` (either the active browser tab's matched org or the stored active org) has a valid RAM access token OR an encrypted refresh token that passed OAuth refresh (`api/oauth.py` L70–L113; `org_manager.py` L90–L117). | `oauth_token_storage` + `oauth_service.ensure_valid_access_token()` | **Yes** — DQM can call Salesforce REST v60.0 (`/sobjects`, `/describe`, `/query`). Note: a Mock org fixture (`isMock: true`) sets backend OAuth connected locally, while `sidepanel.js` L1111 keeps `isSalesforceConnected = !isMock`. |
| **4. Salesforce Session Authenticated** (`activeTabState.tabAuthenticated === true`) | The **browser tab itself** is on a Salesforce org URL (`*.salesforce.com` / `*.force.com`) and is **not** on a login (`login.salesforce.com`, `/login`, DOM `#login_form`) or logout (`/secur/logout.jsp`) page (`content.js` L124–L141; `background.js` L423). | Browser tab URL + `content.js` DOM check | **By itself, NO!** Because DQM deliberately **never** steals Salesforce browser cookies (`sid`), an authenticated browser tab on an un-authorized org shows `AUTHORIZATION_REQUIRED` until OAuth PKCE completes (`org_manager.py` L119–L126). |
