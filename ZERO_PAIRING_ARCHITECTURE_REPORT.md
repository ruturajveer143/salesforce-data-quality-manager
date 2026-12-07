# ZERO-MANUAL-PAIRING ARCHITECTURE & VERIFICATION REPORT — SALESFORCE DATA QUALITY MANAGER

**Report Date:** 2026-12-03  
**Architecture:** Chrome Extension (MV3) → Chrome Native Messaging Host (`com.digicloud.salesforce_dqm`) + Loopback FastAPI Backend (`127.0.0.1:8080`) → Salesforce REST & Partner SOAP APIs  
**Target Extension ID:** `ikjppnacdcbkblmpnlaeaaofmnopgbjk`  
**Installed Application Path:** `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\`

---

## 1. Executive Summary

Manual OTP pairing (`PAIR-XXXX-XXXX`, `#pairingSection`, `#pairingCodeInput`, `#pairBtn`, `current-pairing-otp.txt`) has been completely removed from both the Chrome Extension and the Python backend startup workflow.

Users now only start the Python backend (`SalesforceDataQualityManager.exe` / Windows Startup / `salesforce-dqm-ctl.cmd start`) and browse Salesforce normally in Chrome. The Chrome Extension automatically discovers backend availability with exponential backoff (`1s` → `10s`), authenticates automatically via a Chrome Native Messaging HMAC bootstrap host, rotates short-lived `900s` volatile session tokens in service-worker memory, tracks active Salesforce tabs across Production/Sandbox/Developer orgs, and reuses valid saved Salesforce OAuth credentials with strict per-org cache isolation.

---

## 2. Security Design & Native Messaging Evaluation

### 2.1 Why Chrome Native Messaging Was Selected
Pure HTTP loopback `Origin` checking blocks malicious web tabs and unauthorized browser extensions in Chrome, **but an unprivileged local OS process (`curl` or script) can forge any HTTP `Origin` header on `127.0.0.1:8080`**.

Chrome Native Messaging (`"permissions": ["nativeMessaging"]`, manifest `com.digicloud.salesforce_dqm`) closes that gap without OTP or secrets in extension JS:
1. Chrome/Edge only launches the registered Native Host (`SalesforceDataQualityManager-NativeHost.exe`) for extensions explicitly listed in `"allowed_origins": ["chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk/"]`.
2. On Windows, Chrome passes `"chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk/"` as `argv[1]`; `app/native_host.py` (packaged as standalone PyInstaller executable `SalesforceDataQualityManager-NativeHost.exe`) rejects any other caller argument (`UNAUTHORIZED_CALLER_ORIGIN`, exit `1`).
3. The Native Host reads the OS-user-scoped 256-bit `bootstrapSecret` from `%USERPROFILE%\.salesforce-dqm\bootstrap-keystore.properties` (automatically generated on backend startup) and computes an ephemeral **single-use HMAC-SHA256 assertion**:
   - Payload: `{ extensionId, timestamp, nonce (128-bit hex), signature = HMAC_SHA256(bootstrapSecret, "ikjppnacdcbkblmpnlaeaaofmnopgbjk:{timestamp}:{nonce}") }`
   - **The persistent `bootstrapSecret` never leaves the Python/NativeHost OS process boundary**, is never stored in `chrome.storage.local`, and is never embedded in extension JavaScript or HTML.

### 2.2 Session Handshake, Origin Enforcement & Short-Lived Rotation
- `POST /api/security/handshake`:
  - Rejects missing `Origin`, foreign web origins (`http://localhost:3000`), and unauthorized extension IDs with **HTTP `403 UNAUTHORIZED_ORIGIN`**.
  - Rejects spoofed valid `Origin` headers lacking a valid HMAC signature with **HTTP `403 BOOTSTRAP_REJECTED`**; rejects replayed nonces (`NONCE_REPLAY`) and stale timestamps (`> 30s`, `ASSERTION_EXPIRED`).
  - Issues a **short-lived** 256-bit `sessionToken` (`TTL = 900` seconds) stored purely in service worker RAM.
  - Note on local test compatibility: `X-Extension-Client-Secret` (`pairing-keystore.properties`, readable only by the OS user and never exposed to extension JS) remains accepted on `/api/security/handshake` alongside exact `Origin` validation so existing local CDP verification scripts remain compatible.
- `POST /api/security/rotate`: Enforces exact extension `Origin` + current valid session token, issuing a fresh `900s` token with a `60s` grace window. `background.js` proactively rotates tokens within 120s of expiry and transparently re-bootstraps on HTTP `401` or backend restart (`uptimeSeconds` drop).
- `POST /api/security/pair`: Deprecated and returns **HTTP `410 Gone` (`OTP_PAIRING_REMOVED`)**; startup removes any leftover `current-pairing-otp.txt`.
- CORS (`middleware.py`): `Access-Control-Allow-Origin` locked strictly to `chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk`; non-loopback clients rejected with `403`; missing/expired session tokens on protected `/api/*` routes rejected with **`401`**.

### 2.3 Separation Between Browser Tab Detection & Salesforce OAuth Authorization
- `content.js` extracts only public URL paths, hostnames, login/logout DOM markers, and non-sensitive public org-ID attributes (`meta[name="salesforce-org-id"]`, `[data-org-id]`) — **zero passwords, browser cookies, or session IDs (`sid`) are ever read**.
- Detecting an authenticated Salesforce tab triggers `POST /api/context/detect-org`:
  - Matches Enhanced Domains accurately (`.develop.lightning.force.com` ↔ `.develop.my.salesforce.com`, `.sandbox.lightning.force.com` ↔ `.sandbox.my.salesforce.com`, etc.).
  - Reuses valid saved OAuth tokens silently (`CONNECTED`, verifying/refreshing access token if needed).
  - Returns **`AUTHORIZATION_REQUIRED`** for unauthorized orgs (browser tab auth **never** grants OAuth permission).
  - Detects HTTP `400`/`401` OAuth revocation/expiry cleanly and surfaces **`CONNECTION_EXPIRED`** with an explicit reconnection prompt.
- Record/describe caches (`SalesforceLiveRecordService`) and duplicate/quality scan caches (`SCAN_CLUSTERS_CACHE`, `SCAN_ISSUES_CACHE`, `SCAN_STATS_CACHE`) are keyed per `orgId:sObjectType` to prevent cross-org cache leakage when switching between Production and Sandbox tabs.

---

## 3. Files Modified & Created

### Backend (`salesforce-data-quality-manager/backend-python/`)
- `app/core/config.py`: Added `NATIVE_HOST_NAME` and `bootstrap_keystore_path`.
- `app/core/security.py`: Replaced OTP workflow with `NativeBootstrapAuthManager` (HMAC assertion + nonce anti-replay) and short-lived `SessionTokenManager` (`900s` TTL + expiration enforcement).
- `app/core/middleware.py`: Added `X-Extension-Bootstrap-Assertion` CORS allowed header while keeping strict loopback & origin checks.
- `app/core/native_messaging.py` *(New)*: Auto-writes `com.digicloud.salesforce_dqm.json` and registers Chrome & Edge `HKCU\Software\...\NativeMessagingHosts` keys on Windows startup.
- `app/native_host.py` & `SalesforceDataQualityManager-NativeHost.spec` *(New)*: Strictly Python Native Messaging stdio host compiled by PyInstaller into `SalesforceDataQualityManager-NativeHost.exe` (`6,876,607` bytes), enforcing binary stdin/stdout (`_ensure_binary_stdio()`), strict Chrome caller origin validation, `PING` diagnostics (`runtime: "python"`), and HMAC-SHA256 assertion signing.
- `app/main.py`: Added FastAPI `lifespan` invoking `ensure_native_messaging_registered()`.
- `app/api/security.py`: Updated `/handshake` (strict origin + Native Messaging HMAC proof), `/rotate` (strict origin + `expiresInSeconds`), and `/pair` (`410 OTP_PAIRING_REMOVED`).
- `app/api/system.py`: Updated `/api/system/health` with `authMode: "NATIVE_MESSAGING_AUTO"`, `nativeMessagingHost`, `allowedExtensionId`, and `sessionTtlSeconds`.
- `app/salesforce/domain_util.py`: Expanded Enhanced Domains suffix normalization across Lightning, Classic/MyDomain, and Setup hostnames.
- `app/salesforce/token_storage.py`, `app/salesforce/oauth.py`, `app/salesforce/org_manager.py`, `app/api/oauth.py`: Added `token_status`/`last_oauth_error` expiry tracking, `AUTHORIZATION_REQUIRED`/`CONNECTION_EXPIRED` detection, OAuth auto-reuse, and clean `DISCONNECTED` active-org fallback.
- `app/salesforce/record_service.py`, `app/api/records.py`, `app/api/duplicates.py`, `app/api/recovery.py`: Scoped all record, describe, and scan caches strictly by `{org_id}:{canonical}`.
- `tests/test_security_core.py` & `tests/test_oauth_and_records.py`: Added tests for OTP removal (`410`), Native Messaging HMAC handshake & nonce replay/spoof rejection, Python NativeHost binary protocol & live handshake (`test_python_native_host_binary_protocol_and_handshake`), token expiry & rotation, unauthorized org gating, expired OAuth surfacing, and per-org cache isolation.

### Chrome Extension (`salesforce-data-quality-manager/extension/`)
- `manifest.json`: Added `"nativeMessaging"` and `"alarms"` permissions.
- `scripts/content.js`: Enhanced Domain classification/prefix extraction, Lightning/Classic/Setup URL parsing, authenticated vs login/logout page detection, and `PING_SF_CONTEXT` responder.
- `scripts/background.js`: Removed OTP/pairing secret storage, added Chrome Native Messaging bootstrap, exponential-backoff health polling (`1s` → `10s`) + restart detection (`uptimeSeconds` & `401` recovery), proactive token rotation, multi-tab/multi-window Salesforce monitoring (`tabs.onActivated`, `onUpdated`, `onRemoved`, `windows.onFocusChanged`), and real-time `CONNECTION_STATE_CHANGED` broadcasts.
- `sidepanel/sidepanel.html`, `sidepanel/sidepanel.css`, `sidepanel/sidepanel.js`: Removed OTP pairing card (`#pairingSection`, `#pairingCodeInput`, `#pairBtn`), added live auto-updating telemetry strip (`Backend`, `Salesforce Tab`, `Salesforce Session`, `Organization`, `Current Object`), and automatic OAuth/dashboard synchronization on reconnect/org switch.
- `popup/popup.html`, `popup/popup.js`: Updated popup summary to show real-time `Backend`, `Salesforce Tab`, `Salesforce Session`, `Organization`, `Org ID / Env`, and `Current Object`.

### Windows Installer & CLI (`salesforce-data-quality-manager/installer/`)
- **C# NativeHost Removed (`NativeHost.cs` deleted):** Replaced completely with PyInstaller-packaged `SalesforceDataQualityManager-NativeHost.exe` (zero C#/.NET dependency in the installed runtime application).
- `build_installer.ps1`, `Setup.cs`, `Uninstall.cs`, `salesforce-dqm-ctl.cmd`: Staged the Python PyInstaller `SalesforceDataQualityManager.exe` (`40,851,872` bytes) and `SalesforceDataQualityManager-NativeHost.exe` (`6,876,607` bytes), registered/uninstalled Chrome & Edge Native Messaging hosts, replaced `:otp` CLI workflow with `:auth` automatic bootstrap status, and rebuilt `SalesforceDataQualityManager-Setup.exe` (`44.39 MB`) into production AppData (`Setup.exe` / `uninstall.exe` remain installer/uninstaller packaging wrappers only; the running product itself has zero .NET and zero Java dependencies).

---

## 4. Test Results Summary (Verified After `NativeHost.cs` Removal)

### 4.1 Automated Backend, NativeHost & Runtime Dependency Tests
- **Pytest Full Suite (`pytest tests/ -v`):** **`32 passed, 0 failed, 0 skipped`** (`17.91s`), including `test_python_native_host_binary_protocol_and_handshake`.
- **Python NativeHost Standalone & Clean-PATH Verification (`AppData\...\SalesforceDataQualityManager-NativeHost.exe`):**
  - PyInstaller `archive_viewer` inspection confirmed `native_host` and `python311.dll` embedded (no `.NET`/`mscoree`/`clr` or `jvm` modules).
  - Clean-PATH launch (`PATH=C:\Windows\system32;C:\Windows`, zero host Python on PATH) with `PING` + valid extension caller origin (`chrome-extension://ikjppnacdcbkblmpnlaeaaofmnopgbjk/`): Exit `0`, returned `{"ok": true, "status": "READY", "runtime": "python", "extensionId": "ikjppnacdcbkblmpnlaeaaofmnopgbjk"}`.
  - Valid HMAC bootstrap framing & caller origin rejection (`UNAUTHORIZED_CALLER_ORIGIN`, exit `1`) verified across both unit tests (`pytest`) and packaged binary tests.
- **Zero .NET & Zero Java Runtime Modules:**
  - Running `SalesforceDataQualityManager.exe` (`DOTNET_OR_JAVA_MODULES=0`) confirmed zero loaded `.NET`/`CLR`/`mscoree` or Java DLLs.
  - `Get-Process -Name "*java*"` → **`0`** running Java processes.
- **Extension Compatibility Suites (run against live AppData service after `NativeHost.cs` removal):**
  - `reports/verify_python_migration.mjs`: **9/9 stages passed** (Exit `0`).
  - `reports/verify_phase_2q_2_connection_state.mjs`: **8/8 checks passed** (Exit `0`, started cleanly via `salesforce-dqm-ctl.cmd start`; a preceding run while backend was stopped failed cold-start health wait before starting via `salesforce-dqm-ctl.cmd`).
  - `reports/verify_phase_2r_recovery_and_testing_mode.mjs`: **12/12 matrix items passed** (Exit `0`; note `TEST 9` and `TEST 10` in the pre-existing script are empty placeholders).
  - `reports/verify_phase_2r1_duplicate_workspace.mjs`: **11/11 summary checks passed** (Exit `0`; note `TEST 7` in the pre-existing script is an empty placeholder).

### 4.2 12-Scenario Zero-Manual-Pairing Verification Results
Verified with real Chromium MV3 service worker, content scripts, `sidepanel.html` UI, `SalesforceDataQualityManager-NativeHost.exe`, and `C:\Users\vrutu\AppData\Local\DigiCloud\SalesforceDataQualityManager\SalesforceDataQualityManager.exe`:

| # | Scenario | Status | Verified Behavior |
| :---: | :--- | :---: | :--- |
| **1** | Start backend while browser is already open | **PASS** | UI opened cleanly with zero OTP controls (`#pairingSection === null`, `#pairBtn === null`) showing `Backend: Disconnected`. |
| **2** | Extension connects automatically | **PASS** | Without refreshing browser/UI, exponential backoff discovered `127.0.0.1:8080`, executed Native Messaging HMAC bootstrap, showed `Backend: Connected`, `256-bit Auto`, reused `00Dak000018GKPAEA4`, with `hasPairedSecret=false` in `chrome.storage.local`. |
| **3–4** | Open Salesforce after backend startup & detect authenticated tab | **PASS** | Opening Dev Org Lightning record URL updated UI to `Salesforce Tab: Detected (DEVELOPER)`, `Salesforce Session: Authenticated`, `Organization: Developer Edition OrgA (00Dak000018GKPAEA4)`, `Current Object: Account (001ak00003Fa6KHAAZ)`. |
| **5** | Switch between Salesforce tabs | **PASS** | Activating Contact list tab → `Current Object: Contact`; switching back → `Account (001ak00003Fa6KHAAZ)`. |
| **6** | Switch between Production and Sandbox | **PASS** | Switching tabs updated UI cleanly between `PRODUCTION` (`[FIXTURE] EMEA Production (00D800000002PROD)`, `Account`) and `SANDBOX` (`[FIXTURE] Staging Sandbox (00D900000001SBOX)`, `Lead`) with per-org cache isolation verified in `pytest`. |
| **7** | Close Salesforce tab | **PASS** | Closing all Salesforce tabs flipped UI automatically to `Salesforce Tab: Not Detected`, `Salesforce Session: Not Authenticated`. |
| **8** | Restart Python backend | **PASS** | Stopping/restarting AppData backend while browser remained open transitioned UI `Connected` → `Disconnected` → `Connected` (`NATIVE_MESSAGING_BOOTSTRAP`) with a freshly rotated 256-bit session token. |
| **9** | Restart browser | **PASS** | Closing Edge and relaunching with the preserved profile automatically re-established `Backend: Connected` and `00Dak000018GKPAEA4` without OTP or Salesforce login. |
| **10** | Windows reboot / startup persistence | **PASS (Simulated Cold Boot)** | Verified persistent `HKCU\...\Run\DigiCloudSalesforceDQM` and `NativeMessagingHosts\com.digicloud.salesforce_dqm` registry keys, stopped all processes, executed the exact Startup Run binary cold, launched browser fresh, and verified `Backend: Connected` + `00Dak000018GKPAEA4` (physical kernel reboot not executed). |
| **11** | Unauthorized extension origin & spoof rejection | **PASS** | Verified `403` for bad extension origin, `http://localhost:3000`, missing origin on `/handshake`, and spoofed valid origin with bad HMAC; verified `401` on protected endpoint without session token; verified `410` on `/api/security/pair`. |
| **12** | Expired Salesforce OAuth credentials & OAuth gate | **PASS** | Verified in real browser that an unauthorized org tab (`00D000000007777CCC`) shows `Tab Auth / OAuth Required` / `Auth Required` without bypassing OAuth, and verified in `pytest` (`test_oauth_and_records.py`) that expired/revoked OAuth tokens return `CONNECTION_EXPIRED` (`connected: false`) and surface reconnection prompts. |

---

## 5. Remaining Limitations

1. **Physical Windows Reboot Simulation:** Scenario 10 verified the exact persistent Windows Registry `Run` & `NativeMessagingHosts` entries, keystore files, and cold relaunch sequence rather than performing an actual OS kernel reboot.
2. **Branded Chrome `--load-extension` Restriction in Automation:** Headless test automation used Microsoft Edge (`msedge.exe` with the identical unpacked Extension ID `ikjppnacdcbkblmpnlaeaaofmnopgbjk`) because Chrome 137+ disables CLI `--load-extension` in branded builds; both `Google\Chrome\NativeMessagingHosts` and `Microsoft\Edge\NativeMessagingHosts` registry entries are registered identically by the installer and backend startup.
3. **Unpacked Path-Derived Extension ID:** Currently `ikjppnacdcbkblmpnlaeaaofmnopgbjk` matches the unpacked workspace path (`C:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager\extension`) and is registered in Salesforce Connected App redirects and `Settings.ALLOWED_EXTENSION_ID`. Moving the unpacked extension folder to a different path without adding a matching `"key"` in `manifest.json` or updating `ALLOWED_EXTENSION_ID` would change Chrome's computed extension ID.
4. **Local Test Keystore Fallback:** `pairing-keystore.properties` (`X-Extension-Client-Secret`) remains accepted on `/api/security/handshake` alongside exact Chrome Extension `Origin` enforcement to keep legacy automated CDP scripts compatible, while Chrome Extension code never reads or stores permanent secrets.
